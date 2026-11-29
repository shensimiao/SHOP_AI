"""从 ERP「售后单处理」列表里抓售后单号 + 订单编号。

列表里「发货物流信息」列被截断成 `圆通YT072...`，拿不到完整运单号；
但最右列的两个编号是完整的，先抓这两个，再用本地库里的映射补运单号。
"""
from __future__ import annotations

import json
import re
import time

from ..core import config

SH_RE = re.compile(r"售后单号[：:]\s*(SH\d{10,})")
ORDER_RE = re.compile(r"订单编号[：:]\s*([\d\-]{10,})")


def parse_page(blocks: list[dict]) -> list[dict]:
    """从一页 OCR 结果里配对 售后单号 ↔ 订单编号。"""
    shs = []
    orders = []
    for b in blocks:
        t = b["text"]
        for m in SH_RE.finditer(t):
            shs.append({"no": m.group(1), "y": b["y"]})
        for m in ORDER_RE.finditer(t):
            orders.append({"no": m.group(1), "y": b["y"]})

    out = []
    for s in shs:
        # 同一行的订单编号 y 会略低几像素
        cand = [o for o in orders if -30 <= o["y"] - s["y"] <= 40]
        cand.sort(key=lambda o: abs(o["y"] - s["y"]))
        out.append({
            "aftersale_no": s["no"],
            "order_no": cand[0]["no"] if cand else "",
        })
    return out


def grab_current(fill_meta: bool = True) -> list[dict]:
    from ..pdd import client

    hwnd = client.find_window()
    img = client.grab(hwnd, None)
    blocks = client.ocr_blocks(img)
    rows = parse_page(blocks)

    if fill_meta and rows:
        # 顺带把货物状态、售后类型、原因带上
        states = [b for b in blocks if b["text"].strip() in
                  ("买家已签收", "买家退货在途", "买家已退货", "待商家收货",
                   "退款成功", "已退款", "交易关闭")]
        types = [b for b in blocks if "退货退款" in b["text"] or "仅退款" in b["text"]]
        for r in rows:
            sh_y = next((b["y"] for b in blocks
                         if r["aftersale_no"] in b["text"]), None)
            if sh_y is None:
                continue
            near = [s for s in states if abs(s["y"] - sh_y) <= 60]
            if near:
                r["goods_status"] = near[0]["text"].strip()
            nt = [t for t in types if abs(t["y"] - sh_y) <= 60]
            if nt:
                r["as_type"] = nt[0]["text"].strip()
    return rows


def collect_all(max_steps: int = 20) -> list[dict]:
    """滚动整个列表，把 99 条售后单全部抓下来。

    表格比窗口高，只能一屏一屏滚。用售后单号去重。
    """
    from ..pdd import client

    seen: dict[str, dict] = {}
    # 先滚回顶部
    for _ in range(15):
        client._send({"op": "scroll", "x": 900, "y": 900, "delta": 600, "n": 3},
                     timeout=8.0)
        time.sleep(0.25)
    time.sleep(1.2)

    for step in range(max_steps):
        rows = grab_current()
        new = 0
        for r in rows:
            if r["aftersale_no"] not in seen:
                seen[r["aftersale_no"]] = r
                new += 1
        print(f"  第 {step + 1} 屏: 本屏 {len(rows)} 条，新增 {new}，累计 {len(seen)}")
        if new == 0 and step > 2:
            break
        client._send({"op": "scroll", "x": 900, "y": 900, "delta": -520, "n": 3},
                     timeout=8.0)
        time.sleep(1.6)
    return list(seen.values())


def save(rows: list[dict], name: str = "erp_aftersale") -> str:
    p = config.DATA / f"{name}.json"
    p.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    return str(p)
