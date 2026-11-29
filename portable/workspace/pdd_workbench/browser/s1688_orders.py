"""1688 买家订单采集（截图 + OCR）。

为什么用 OCR 而不是 DOM：
  1688 新订单页是虚拟滚动微前端，卡片正文（金额/卖家/状态）
  既不在 XHR 响应里，也不在可访问的 shadow root 里，
  DOM 与 CDP pierce 都拿不全。截图 OCR 反而最稳。

页面每屏约 1 张订单卡片，滚动 800px 抓一次，按订单号去重。
"""
from __future__ import annotations

import re
import time
from pathlib import Path

from ..core.logging import debug, log, warn

ORDER_URL = ("https://air.1688.com/app/ctf-page/trade-order-list/"
             "buyer-order-list.html?page={page}&pageSize={size}")

ORDER_NO_RE = re.compile(r"订单号\s*(\d{15,25})")
DATETIME_RE = re.compile(r"(\d{4}-\d{2}-\d{2})\s*(\d{2}:\d{2}:\d{2})")
MONEY_RE = re.compile(r"[￥¥]\s*(\d+(?:\.\d{1,2})?)")
# 「含运费 2.80 ￥ 16.37 ￥17.08」→ 运费 2.80，总金额 16.37，原价 17.08
TOTAL_RE = re.compile(r"含运费\s*([\d.]+)\s*[￥¥]\s*([\d.]+)(?:\s*[￥¥]\s*([\d.]+))?")
UNIT_RE = re.compile(r"[￥¥]\s*(\d+(?:\.\d{1,2})?)\s*(\d+)\s*(?:退款中|已发货|待收货|待发货|交易成功|交易关闭)")
COMPANY_RE = re.compile(r"([\u4e00-\u9fa5]{2,20}(?:有限公司|股份有限公司|商行|厂|经营部))")

STATUS_WORDS = [
    "退款成功", "退款中", "等待卖家同意", "等待买家退货", "卖家已同意退款",
    "交易关闭", "交易成功", "已确认收货", "待收货", "已发货", "待发货",
    "待付款", "已取消", "部分退款",
]
AS_WORDS = ["退货退款", "仅退款", "未发货退款", "退款"]

# 每屏滚动步长（视口 1000 高，卡片约 320 高，步长 800 可保证不丢行）
SCROLL_STEP = 800


def _ocr_lines(img) -> list[str]:
    """一张图 → 按行合并的文本列表。"""
    from rapidocr_onnxruntime import RapidOCR
    import numpy as np

    global _ENGINE
    try:
        _ENGINE
    except NameError:
        _ENGINE = None
    if _ENGINE is None:
        _ENGINE = RapidOCR()

    res, _ = _ENGINE(np.array(img.convert("RGB")))
    blocks = []
    for box, text, conf in (res or []):
        xs = [p[0] for p in box]
        ys = [p[1] for p in box]
        t = str(text).strip()
        if not t:
            continue
        blocks.append({"t": t, "x": int(min(xs)),
                       "cy": int((min(ys) + max(ys)) / 2)})
    blocks.sort(key=lambda b: b["cy"])

    lines, cur, last = [], [], None
    for b in blocks:
        if last is None or abs(b["cy"] - last) < 14:
            cur.append(b)
        else:
            lines.append(cur)
            cur = [b]
        last = b["cy"]
    if cur:
        lines.append(cur)

    out = []
    for ln in lines:
        ln.sort(key=lambda z: z["x"])
        out.append(" ".join(z["t"] for z in ln))
    return out


def _f(s: str) -> float:
    try:
        return float(s)
    except ValueError:
        return 0.0


def parse_block(lines: list[str]) -> dict | None:
    """一组行（属于同一张订单卡片）→ dict。"""
    text = " ".join(lines)
    m = ORDER_NO_RE.search(text)
    if not m:
        return None
    d: dict = {"order_id": m.group(1), "raw": text[:400]}

    dt = DATETIME_RE.search(text)
    if dt:
        d["created_at"] = f"{dt.group(1)} {dt.group(2)}"

    money = [_f(x) for x in MONEY_RE.findall(text)]

    # 优先按结构解析：含运费 X ￥ 总金额 ￥ 原价
    tm = TOTAL_RE.search(text)
    if tm:
        d["freight"] = _f(tm.group(1))
        d["amount"] = _f(tm.group(2))
        if tm.group(3):
            d["origin_amount"] = _f(tm.group(3))
    else:
        # 兜底：单价 + 运费×数量
        um = UNIT_RE.search(text)
        unit = _f(um.group(1)) if um else (min(money) if money else None)
        qty = int(um.group(2)) if um else 1
        fm = re.search(r"含运费\s*([\d.]+)", text)
        freight = _f(fm.group(1)) if fm else 0.0
        if unit:
            d["freight"] = freight
            d["amount"] = round(unit * qty + freight, 2) if qty > 1 else round(unit + freight, 2)

    um = UNIT_RE.search(text)
    if um:
        d["unit_price"] = _f(um.group(1))
        d["qty"] = int(um.group(2))

    for w in STATUS_WORDS:
        if w in text:
            d["status"] = w
            break
    for w in AS_WORDS:
        if w in text:
            d["as_type"] = w
            break

    comp = COMPANY_RE.search(text)
    if comp:
        d["seller"] = comp.group(1)

    d["refunded"] = ("退款成功" in text) or ("退款中" in text) or \
                    ("部分退款" in text)
    return d


NEXT_PAGE_JS = r"""
(() => {
  // 翻页控件也是 shadow DOM，按「下一页」语义找可见按钮
  const roots = [document];
  for (let i = 0; i < roots.length && roots.length < 300; i++) {
    let els; try { els = roots[i].querySelectorAll('*'); } catch (e) { continue; }
    for (const el of els) if (el.shadowRoot) roots.push(el.shadowRoot);
  }
  const cands = [];
  for (const root of roots) {
    let els; try { els = root.querySelectorAll('button, a, li, span, div'); }
    catch (e) { continue; }
    for (const el of els) {
      const cls = (el.className || '') + '';
      if (!/next|btn-next|pagination-next|icon-next/i.test(cls)) continue;
      const r = el.getBoundingClientRect();
      if (r.width < 6 || r.height < 6) continue;
      const dis = (el.getAttribute && el.getAttribute('disabled')) ||
                  /disabled/i.test(cls);
      cands.push({x: Math.round(r.x + r.width / 2),
                  y: Math.round(r.y + r.height / 2),
                  disabled: !!dis, cls: cls.slice(0, 60)});
    }
  }
  return cands;
})()
"""


def _click_at(page, x: int, y: int) -> None:
    page.send("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": x, "y": y})
    time.sleep(0.1)
    page.send("Input.dispatchMouseEvent",
              {"type": "mousePressed", "x": x, "y": y,
               "button": "left", "clickCount": 1})
    time.sleep(0.1)
    page.send("Input.dispatchMouseEvent",
              {"type": "mouseReleased", "x": x, "y": y,
               "button": "left", "clickCount": 1})


def _next_page(page) -> bool:
    try:
        cands = page.evaluate(NEXT_PAGE_JS) or []
    except Exception:
        return False
    live = [c for c in cands if not c.get("disabled")]
    if not live:
        return False
    c = live[-1]
    _click_at(page, c["x"], c["y"])
    page.evaluate("new Promise(r=>setTimeout(r,4500))")
    return True


def collect(edge, pages: int = 5, page_size: int = 10,
            screens: int = 3) -> list[dict]:
    """抓 1688 买家订单。edge 需已 inject cookies。"""
    from ..browser import jspage

    all_rows: dict[str, dict] = {}
    page = edge.page("about:blank")
    try:
        page.send("Emulation.setDeviceMetricsOverride",
                  {"width": 1600, "height": 1000,
                   "deviceScaleFactor": 1, "mobile": False})
        jspage.inject_cookies(page, "1688")
        page.goto(ORDER_URL.format(page=1, size=page_size),
                  wait="domcontentloaded", timeout=50)
        page.wait_ready(35)
        page.evaluate("new Promise(r=>setTimeout(r,6500))")
        for _ in range(4):
            try:
                k = page.evaluate(jspage.DISMISS_JS) or 0
            except Exception:
                k = 0
            if not k:
                break
            page.evaluate("new Promise(r=>setTimeout(r,1400))")
        page.evaluate("new Promise(r=>setTimeout(r,4000))")

        from PIL import Image
        from ..core import config as _cfg
        shot_dir = _cfg.SHOTS
        shot_dir.mkdir(parents=True, exist_ok=True)

        for p in range(1, pages + 1):
            if p > 1:
                if not _next_page(page):
                    warn(f"第 {p} 页：找不到可用的下一页按钮，停止", "o1688")
                    break
            # 回到列表顶部再逐屏滚
            page.evaluate("window.scrollTo(0, 0)")
            page.evaluate("new Promise(r=>setTimeout(r,1200))")

            lines: list[str] = []
            for s in range(screens):
                shot = shot_dir / f"o1688-p{p}-s{s}.png"
                page.screenshot(str(shot))
                if shot.exists():
                    lines.extend(_ocr_lines(Image.open(shot)))
                page.evaluate("window.scrollBy(0, 800)")
                page.evaluate("new Promise(r=>setTimeout(r,1500))")

            blocks: list[list[str]] = []
            cur: list[str] = []
            for ln in lines:
                if ORDER_NO_RE.search(ln):
                    if cur:
                        blocks.append(cur)
                    cur = [ln]
                elif cur:
                    cur.append(ln)
            if cur:
                blocks.append(cur)

            got = 0
            for b in blocks:
                d = parse_block(b)
                if d and d["order_id"] not in all_rows:
                    all_rows[d["order_id"]] = d
                    got += 1
            log(f"1688 订单第 {p} 页：新增 {got}，累计 {len(all_rows)}", "o1688")
            if got == 0:
                warn(f"第 {p} 页没解析到新订单", "o1688")
    except Exception as e:  # noqa: BLE001
        warn(f"1688 订单采集中断: {e}", "o1688")
    finally:
        try:
            page.close()
        except Exception:
            pass
    return list(all_rows.values())
