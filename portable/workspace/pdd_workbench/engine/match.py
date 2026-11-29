"""PDD 售后单 ↔ 1688 采购单 匹配。

依据（已实测）：1688 订单列表支持 `&keywords=<运单号>` 查询，
用 PDD 售后单里的「发货快递」单号即可反查对应的 1688 订单。

验证记录：
  keywords=YT0723680656462 → 共查询到1个订单 → 3316534359207032486

注意：
  - 必须去掉 tradeStatus 过滤，否则已交易成功/已退款的历史单搜不到；
  - 每次查询之间要限速，1688 对高频访问敏感；
  - 搜不到就是搜不到（可能不是通过该账号下单，或单号被平台改写），
    不要用金额猜，猜错会退错单。
"""
from __future__ import annotations

import json
import re
import time
from datetime import datetime

from ..core import config, db
from ..core.logging import log, warn

LIST = ("https://air.1688.com/app/ctf-page/trade-order-list/"
        "buyer-order-list.html?page=1&pageSize=10&keywords={kw}")

ORDER_NO_RE = re.compile(r"订单号\s*(\d{15,25})")
MONEY_RE = re.compile(r"[¥￥]\s*(\d+(?:\.\d{1,2})?)")
DATE_RE = re.compile(r"(\d{4}-\d{2}-\d{2})\s+(\d{2}:\d{2}:\d{2})")

MAP_FILE = config.DATA / "1688_map.json"


def load_map() -> dict:
    if MAP_FILE.exists():
        try:
            return json.loads(MAP_FILE.read_text(encoding="utf-8")) or {}
        except (OSError, json.JSONDecodeError):
            return {}
    return {}


def save_map(m: dict) -> None:
    tmp = MAP_FILE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(m, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(MAP_FILE)


def clean_tracking(v: str | None) -> str:
    if not v:
        return ""
    m = re.search(r"([A-Za-z]{0,4}\d{8,})", str(v))
    return m.group(1) if m else ""


def _ocr_lines(img) -> list[str]:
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
    for box, text, _c in (res or []):
        xs = [p[0] for p in box]
        ys = [p[1] for p in box]
        t = str(text).strip()
        if t:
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


def lookup(edge, tracking: str, shots_dir=None) -> dict | None:
    """用运单号在 1688 反查订单；返回 {order_id, amount, created_at, ...} 或 None。"""
    from ..browser import jspage

    page = edge.page("about:blank")
    try:
        page.send("Emulation.setDeviceMetricsOverride",
                  {"width": 1600, "height": 1000,
                   "deviceScaleFactor": 1, "mobile": False})
        jspage.inject_cookies(page, "1688")
        page.goto(LIST.format(kw=tracking), wait="domcontentloaded", timeout=50)
        page.wait_ready(30)
        page.evaluate("new Promise(r=>setTimeout(r,6000))")
        for _ in range(4):
            try:
                k = page.evaluate(jspage.DISMISS_JS) or 0
            except Exception:
                k = 0
            if not k:
                break
            page.evaluate("new Promise(r=>setTimeout(r,1200))")
        page.evaluate("new Promise(r=>setTimeout(r,2500))")

        shot = (shots_dir or config.SHOTS) / f"match-{tracking}.png"
        page.screenshot(str(shot))
        from PIL import Image
        lines = _ocr_lines(Image.open(shot))
        text = " ".join(lines)

        nums = list(dict.fromkeys(ORDER_NO_RE.findall(text)))
        if not nums:
            return None
        if len(nums) > 1:
            warn(f"{tracking} 命中 {len(nums)} 个订单，取第一个并标记待确认", "match")
        oid = nums[0]

        d: dict = {"order_id": oid, "tracking": tracking,
                   "candidates": len(nums)}
        money = [float(x) for x in MONEY_RE.findall(text)]
        if money:
            d["amount"] = max(money)
        dt = DATE_RE.search(text)
        if dt:
            d["created_at"] = f"{dt.group(1)} {dt.group(2)}"
        for s in ("退款成功", "退款中", "交易关闭", "交易成功", "待收货",
                  "已发货", "待发货", "已确认收货"):
            if s in text:
                d["status"] = s
                break
        return d
    finally:
        try:
            page.close()
        except Exception:
            pass


def run(edge, limit: int | None = None, interval: float = 6.0,
        refresh: bool = False) -> dict:
    """批量匹配。edge 由调用方启动（复用登录态）。"""
    rows = db.rows(
        "SELECT aftersale_no, ship_express, refund_amount FROM pdd_aftersale "
        "WHERE ship_express IS NOT NULL AND ship_express<>'' "
        "ORDER BY refund_amount DESC")
    if limit:
        rows = rows[:limit]

    mapping = load_map()
    found, missing = [], []

    for i, r in enumerate(rows, 1):
        as_no = r["aftersale_no"]
        tr = clean_tracking(r["ship_express"])
        if not tr:
            continue
        if as_no in mapping and not refresh:
            found.append({"aftersale_no": as_no, "order_id": mapping[as_no],
                          "tracking": tr, "cached": True})
            continue
        try:
            hit = lookup(edge, tr)
        except Exception as e:  # noqa: BLE001
            warn(f"{as_no} 查询失败: {e}", "match")
            hit = None
        if hit:
            mapping[as_no] = hit["order_id"]
            found.append({"aftersale_no": as_no, **hit})
            log(f"[{i}/{len(rows)}] {as_no} 运单 {tr} → 1688 {hit['order_id']} "
                f"¥{hit.get('amount')} {hit.get('status','')}", "match")
        else:
            missing.append({"aftersale_no": as_no, "tracking": tr})
            log(f"[{i}/{len(rows)}] {as_no} 运单 {tr} → 未找到", "match")
        save_map(mapping)
        if i < len(rows):
            time.sleep(interval)

    log(f"匹配完成：命中 {len(found)}，未找到 {len(missing)}", "match")
    return {"found": found, "missing": missing, "map": mapping,
            "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S")}
