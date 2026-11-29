"""1688 退款售后状态刷新与核对。

为什么要专门做这个：
  列表接口（mtop.1688.trading.dataline.service）里每行的
  ``entryExtension.refundStatus`` 是**滞后**的——28 单全报 waitselleragree，
  但点进详情页看实际状态，有 9 单早就是「等待买家退货」、17 单「已退货待卖家确认」。
  所以「待寄回有几单」这种问题，必须逐单打开退款详情核对。

流程：
  1. 打列表（pageSize=50）拿全部 refundId / 订单号 / 金额 / 卖家
  2. 逐单打开 dispute.1688.com/refund/assureRefundDetail.htm?refundId=...
     读「当前退款状态」与「剩余 X天X小时X分」
  3. 汇总：按状态分组 + 待寄回按剩余时间排序（最紧急在前）
  4. 落 JSON + Excel 到 pdd_workbench/output/

防限流：
  - 默认每单间隔 4.5~7 秒随机
  - 命中滑块（正文出现「请拖动/完成验证」）时调用 human.solve 拟人拖拽过一次，
    仍不过就停在该单并标记 blocked，不硬刷

用法：
    python -m pdd_workbench.cli s1688-status
    python -m pdd_workbench.cli s1688-status --no-detail --limit 10
"""
from __future__ import annotations

import json
import math
import random
import re
import time
from pathlib import Path

from ..core import cdp as C
from ..core import config
from ..core.logging import log, warn

PORT = 9600
LIST_URL = ("https://air.1688.com/app/ctf-page/trade-order-list/buyer-order-list.html"
            "?tradeStatus=dispute&page=1&pageSize=50")
DETAIL_URL = "https://dispute.1688.com/refund/assureRefundDetail.htm?refundId={rid}"
OUT_JSON = config.DATA / "1688_refund_status_scan.json"
OUT_XLSX = Path("pdd_workbench/output/1688退款状态核对.xlsx")

WAIT_RETURN = "等待买家退货"
SOLD_CONFIRM = "买家已退货，等待卖家确认收货"
WAIT_AGREE = "退款协议等待卖家确认"


# ---------------------------------------------------------------- 列表

def fetch_list(port: int = PORT) -> list[dict]:
    """抓退款售后列表（一页 50 条足够覆盖当前规模）。"""
    p = C.connect_page(port, "about:blank")
    p.send("Emulation.setDeviceMetricsOverride", {
        "width": 1600, "height": 900, "deviceScaleFactor": 1, "mobile": False})
    p.send("Network.enable")
    ids: list[str] = []
    p.on("Network.responseReceived",
         lambda ev: ids.append(ev["requestId"])
         if "trading.dataline.service" in ((ev.get("response") or {}).get("url") or "") else None)
    p.goto(LIST_URL)
    time.sleep(12)

    rows: list[dict] = []
    for rid in ids:
        try:
            body = p.send("Network.getResponseBody", {"requestId": rid}).get("body") or ""
            d = json.loads(body)
            if "SUCCESS" not in (d.get("ret") or [""])[0]:
                continue
            got = json.loads(d["data"]["data"]["result"])["data"].get("data") or []
            if len(got) > len(rows):
                rows = got
        except Exception:  # noqa: BLE001
            continue
    try:
        p.close()
    except Exception:  # noqa: BLE001
        pass

    out = []
    for r in rows:
        entries = r.get("orderEntries") or [{}]
        ext = (entries[0].get("entryExtension") or {}) if entries else {}
        out.append({
            "order_id": r.get("idStr") or r.get("id"),
            "refund_id": ext.get("refundId"),
            "amount": round(float(r.get("sumPayment") or 0) / 100, 2),
            "seller": (r.get("sellerInfo") or {}).get("companyName") or "",
            "goods": (entries[0].get("title") or "")[:40] if entries else "",
            "gmt": r.get("gmtCreate"),
            "list_status": r.get("statusLabel"),
            "list_refund_status": ext.get("refundStatus"),
        })
    return out


# ---------------------------------------------------------------- 详情

def _read_detail(p, rid: str, *, solve_captcha: bool = True) -> dict:
    url = DETAIL_URL.format(rid=rid)
    for attempt in range(3):
        p.goto(url)
        time.sleep(5.5)
        txt = p.evaluate("document.body.innerText") or ""
        if "请拖动" in txt or "完成验证" in txt:
            if solve_captcha and attempt == 0:
                try:
                    log("命中滑块验证，尝试拟人拖拽", "s1688status")
                    _drag_slider(p)
                    time.sleep(2.5)
                    txt = p.evaluate("document.body.innerText") or ""
                except Exception as e:  # noqa: BLE001
                    warn(f"滑块处理失败: {e}", "s1688status")
            if "请拖动" in txt or "完成验证" in txt:
                time.sleep(4 + attempt * 4)
                continue
        m = re.search(r"当前退款状态[：:]\s*(.+)", txt)
        left = ""
        m2 = re.search(r"(\d+)天(\d+)小时(\d+)分", txt)
        if m2:
            left = f"{m2.group(1)}天{m2.group(2)}小时{m2.group(3)}分"
        if m:
            status = m.group(1)
            # 同一行后面常跟「您必须在 X天X小时X分内完成退货…」，截掉
            status = re.split(r"您必须|內完成|内完成", status)[0].strip()
            return {"status": status[:40], "left": left, "blocked": False}
        time.sleep(3)
    return {"status": "", "left": "", "blocked": True}


def _viewport_origin(p) -> tuple[int, int]:
    """页面视口左上角在屏幕上的坐标（用于把 CSS 坐标换算成真实鼠标位置）。"""
    try:
        info = json.loads(p.evaluate("""
        (() => JSON.stringify({sx: window.screenX, sy: window.screenY,
          ow: window.outerWidth, oh: window.outerHeight,
          iw: window.innerWidth, ih: window.innerHeight}))()
        """))
    except Exception:  # noqa: BLE001
        return 0, 0
    left = info["sx"] + max(0, (info["ow"] - info["iw"]) // 2)
    top = info["sy"] + max(0, info["oh"] - info["ih"])
    return left, top


def _real_drag(x0: float, y0: float, x1: float, y1: float, steps: int = 30) -> None:
    """真实鼠标拖拽（SetCursorPos + mouse_event），比 CDP 合成事件更难被识别。"""
    import ctypes

    u32 = ctypes.windll.user32
    u32.SetCursorPos(int(x0), int(y0))
    time.sleep(random.uniform(0.10, 0.25))
    u32.mouse_event(0x0002, 0, 0, 0, 0)          # 左键按下
    time.sleep(random.uniform(0.05, 0.12))
    for i in range(1, steps + 1):
        t = i / steps
        e = 0.5 - 0.5 * math.cos(math.pi * t)    # ease-in-out
        x = x0 + (x1 - x0) * e + random.uniform(-1.0, 1.0)
        y = y0 + (y1 - y0) * e + random.uniform(-0.8, 0.8)
        u32.SetCursorPos(int(x), int(y))
        time.sleep(random.uniform(0.012, 0.030))
    time.sleep(random.uniform(0.15, 0.30))
    u32.mouse_event(0x0004, 0, 0, 0, 0)          # 左键抬起


def _real_click(x: float, y: float) -> None:
    import ctypes

    u32 = ctypes.windll.user32
    u32.SetCursorPos(int(x), int(y))
    time.sleep(random.uniform(0.08, 0.18))
    for ev in (0x0002, 0x0004):
        u32.mouse_event(ev, 0, 0, 0, 0)
        time.sleep(random.uniform(0.05, 0.12))


def _drag_slider(p) -> None:
    """用真实鼠标拖 1688 滑块；失败先点框体换新题再试一次。

    点击/拖拽一律走 pdd_workbench.core.mouse（真实鼠标），CDP 只用来读信息。
    """
    from ..core import mouse
    from . import human

    def detect():
        txt = p.evaluate("(document.body.innerText||'')") or ""
        if "请拖动" not in txt and "完成验证" not in txt:
            return None
        hits = json.loads(p.evaluate(human.SLIDER_JS) or "[]")
        track = p.evaluate(human.TRACK_JS)
        if not hits:
            return None
        h = hits[0]
        t = json.loads(track) if track else None
        left, top = mouse.viewport_origin(p)
        x0, y0 = left + h["x"], top + h["y"]
        if t:
            return x0, y0, left + t["x"] + t["w"] - 8, top + t["y"] + t["h"] / 2
        return x0, y0, x0 + 300, y0

    geo = detect()
    if not geo:
        return
    mouse.drag_screen(*geo)
    time.sleep(2.6)
    txt = p.evaluate("(document.body.innerText||'')") or ""
    if "请拖动" not in txt and "完成验证" not in txt:
        return

    # 失败：真实鼠标点一下框体换新题，再拖一次
    left, top = mouse.viewport_origin(p)
    mouse.click_screen(left + 760, top + 500, settle=2.0)
    geo = detect()
    if geo:
        mouse.drag_screen(*geo)


def _minutes(left: str) -> int:
    m = re.match(r"(\d+)天(\d+)小时(\d+)分", left or "")
    if not m:
        return 10 ** 9
    return int(m.group(1)) * 1440 + int(m.group(2)) * 60 + int(m.group(3))


# ---------------------------------------------------------------- 汇总

def summarize(items: list[dict]) -> dict:
    by_status: dict[str, dict] = {}
    for it in items:
        key = it.get("status") or ("扫描受阻" if it.get("blocked") else "未知")
        slot = by_status.setdefault(key, {"count": 0, "amount": 0.0})
        slot["count"] += 1
        slot["amount"] = round(slot["amount"] + float(it.get("amount") or 0), 2)

    waiting = [it for it in items if WAIT_RETURN in (it.get("status") or "")]
    waiting.sort(key=lambda x: _minutes(x.get("left", "")))
    return {
        "total": len(items),
        "amount": round(sum(float(i.get("amount") or 0) for i in items), 2),
        "by_status": by_status,
        "waiting_return": waiting,
        "waiting_return_count": len(waiting),
        "waiting_return_amount": round(sum(float(i.get("amount") or 0) for i in waiting), 2),
        "urgent": [w for w in waiting if _minutes(w.get("left", "")) <= 1440],
        "blocked": [i for i in items if i.get("blocked")],
    }


def _write_xlsx(summary: dict) -> str:
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    ws = wb.active
    ws.title = "待寄回"
    ws.append(["1688订单号", "退款单号", "金额", "卖家", "剩余时限", "商品"])
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="FF6A00")
    for w in summary["waiting_return"]:
        ws.append([w["order_id"], w["refund_id"], w["amount"], w["seller"],
                   w.get("left", ""), w.get("goods", "")])
    for row in ws.iter_rows(min_row=2):
        if _minutes(row[4].value or "") <= 1440:
            for c in row:
                c.fill = PatternFill("solid", fgColor="FDE2E2")
    for idx, width in enumerate([22, 26, 10, 30, 18, 42], start=1):
        ws.column_dimensions[get_column_letter(idx)].width = width

    ws2 = wb.create_sheet("全部明细")
    ws2.append(["1688订单号", "退款单号", "金额", "状态", "剩余时限", "卖家"])
    for it in summary["items_full"]:
        ws2.append([it["order_id"], it["refund_id"], it["amount"],
                    it.get("status", ""), it.get("left", ""), it["seller"]])
    for idx, width in enumerate([22, 26, 10, 34, 18, 30], start=1):
        ws2.column_dimensions[get_column_letter(idx)].width = width

    OUT_XLSX.parent.mkdir(parents=True, exist_ok=True)
    wb.save(OUT_XLSX)
    return str(OUT_XLSX)


def scan(*, port: int = PORT, detail: bool = True, limit: int | None = None,
         throttle: float = 4.5, solve_captcha: bool = True,
         pause_on_captcha: float = 0) -> dict:
    """刷新并核对 1688 退款售后状态。

    pause_on_captcha > 0 时，遇到滑块会停下来等人工处理（最多等这么多秒），
    适合「机器被限流、人就在电脑前」的场景。
    """
    items = fetch_list(port)
    if limit:
        items = items[:limit]
    log(f"列表 {len(items)} 单", "s1688status")

    if detail and items:
        # 注意：详情页不要设 deviceMetricsOverride——真实鼠标拖拽依赖
        # window.innerWidth/outerWidth 与窗口实际尺寸一致来换算屏幕坐标。
        p = C.connect_page(port, "about:blank")
        for i, it in enumerate(items, 1):
            if not it.get("refund_id"):
                it.update(status="", blocked=True)
                continue
            got = _read_detail(p, it["refund_id"], solve_captcha=solve_captcha)
            if got.get("blocked") and pause_on_captcha > 0:
                warn("被滑块拦住，请在弹出的窗口里手动拖一下（最多等 "
                     f"{int(pause_on_captcha)} 秒）", "s1688status")
                deadline = time.time() + pause_on_captcha
                while time.time() < deadline:
                    time.sleep(4)
                    txt = p.evaluate("document.body.innerText") or ""
                    if "请拖动" not in txt and "完成验证" not in txt:
                        got = _read_detail(p, it["refund_id"], solve_captcha=False)
                        break
            it.update(got)
            log(f"[{i}/{len(items)}] {it['order_id']} {got['status'] or '读取失败'}"
                f" {got.get('left', '')}", "s1688status")
            time.sleep(throttle + random.uniform(0, 2.5))
        try:
            p.close()
        except Exception:  # noqa: BLE001
            pass

    summary = summarize(items)
    summary["items_full"] = items
    summary["scanned_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    summary["port"] = port
    summary["xlsx"] = _write_xlsx(summary)
    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    summary["json"] = str(OUT_JSON)

    # 收尾：只留一个 1688 工作标签，避免标签越开越多
    try:
        from ..core import tabs
        summary["tabs"] = tabs.close_stale(port, keep=1, kind="1688")
    except Exception:  # noqa: BLE001
        pass
    return summary
