"""抓 1688「退款售后」页签下的全部订单（含运单号）。

用途：反向核对的 1688 侧数据源——只有拿到这些订单的运单号，
才能和拼多多订单按运单号对齐，找出「1688 已退、PDD 没退」。
"""
from __future__ import annotations

import re
import time

from ..core import config, db
from ..core.logging import log, warn

URL = ("https://air.1688.com/app/ctf-page/trade-order-list/"
       "buyer-order-list.html?page=1&pageSize=10")

ORDER_NO_RE = re.compile(r"订单号\s*(\d{15,25})")
TRACK_RE = re.compile(r"(?:物流信息|运单号|快递)[：:\s]*([A-Za-z]{0,4}\d{8,})")
TRACK_ANY = re.compile(r"\b([A-Za-z]{2}\d{10,}|\d{12,18})\b")
MONEY_RE = re.compile(r"[￥¥]\s*(\d+(?:\.\d{1,2})?)")
DATE_RE = re.compile(r"(\d{4}-\d{2}-\d{2})\s+(\d{2}:\d{2}:\d{2})")


def _ocr_lines(page, path) -> list[str]:
    from PIL import Image
    from rapidocr_onnxruntime import RapidOCR
    import numpy as np

    global _ENGINE
    try:
        _ENGINE
    except NameError:
        _ENGINE = None
    if _ENGINE is None:
        _ENGINE = RapidOCR()
    page.screenshot(str(path))
    res, _ = _ENGINE(np.array(Image.open(path).convert("RGB")))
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


def parse_cards(lines: list[str]) -> list[dict]:
    """同一订单的文本可能分散在多行，按「订单号」切块。"""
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

    out = []
    for b in blocks:
        text = " ".join(b)
        m = ORDER_NO_RE.search(text)
        if not m:
            continue
        d = {"order_id": m.group(1), "raw": text[:400]}
        t = TRACK_RE.search(text)
        if not t:
            cands = TRACK_ANY.findall(text)
            if cands:
                d["tracking_no"] = cands[0]
        else:
            d["tracking_no"] = t.group(1)
        money = [float(x) for x in MONEY_RE.findall(text)]
        if money:
            d["amount"] = max(money)
        dt = DATE_RE.search(text)
        if dt:
            d["created_at"] = f"{dt.group(1)} {dt.group(2)}"
        for s in ("退款成功", "退款中", "等待卖家同意", "交易关闭", "待收货",
                  "交易成功", "已发货"):
            if s in text:
                d["status"] = s
                break
        out.append(d)
    return out


def collect_refund_tab(edge, port: int, screens: int = 3) -> list[dict]:
    from ..browser import jspage

    page = edge.page("about:blank")
    try:
        page.send("Emulation.setDeviceMetricsOverride",
                  {"width": 1600, "height": 1000,
                   "deviceScaleFactor": 1, "mobile": False})
        jspage.inject_cookies(page, "1688")
        page.goto(URL, wait="domcontentloaded", timeout=55)
        page.wait_ready(32)
        page.evaluate("new Promise(r=>setTimeout(r,7000))")
        for _ in range(4):
            k = page.evaluate(jspage.DISMISS_JS) or 0
            if not k:
                break
            page.evaluate("new Promise(r=>setTimeout(r,1200))")
        page.evaluate("new Promise(r=>setTimeout(r,3000))")

        # 点「退款售后」页签：取面积最小的匹配元素（避免点到容器）
        clicked = page.evaluate(r"""
        (() => {
          const cands = [];
          for (const el of document.querySelectorAll('*')) {
            const t = (el.innerText || '').trim();
            if (!t.startsWith('退款售后')) continue;
            if (t.length > 14) continue;
            const r = el.getBoundingClientRect();
            if (r.width < 10 || r.height < 5) continue;
            cands.push({el, area: r.width * r.height});
          }
          if (!cands.length) return null;
          cands.sort((a, b) => a.area - b.area);
          cands[0].el.click();
          return 'ok';
        })()
        """)
        log(f"点击退款售后页签: {clicked}", "refundtab")
        page.evaluate("new Promise(r=>setTimeout(r,8000))")

        shots = config.SHOTS
        shots.mkdir(parents=True, exist_ok=True)
        lines: list[str] = []
        for s in range(screens):
            lines.extend(_ocr_lines(page, shots / f"refundtab-{s}.png"))
            page.evaluate("window.scrollBy(0, 800)")
            page.evaluate("new Promise(r=>setTimeout(r,1800))")

        return parse_cards(lines)
    finally:
        try:
            page.close()
        except Exception:
            pass
