"""给 ERP 售后里「有 1688 单号但本地无状态」的那些，去 1688 补查退款状态。

做法沿用已验证的 match.lookup：用发货运单号在 1688 订单列表里搜，
OCR 出该订单的状态与金额。查到的结果落到 data/1688_status.json，
erp_check 会优先读它。
"""
from __future__ import annotations

import json
import time

from ..core import config, db
from ..core.logging import log, warn

STATUS_FILE = config.DATA / "1688_status.json"


def load_status() -> dict:
    try:
        return json.loads(STATUS_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def save_status(d: dict) -> None:
    STATUS_FILE.write_text(json.dumps(d, ensure_ascii=False, indent=1),
                           encoding="utf-8")


def pending(limit: int | None = None) -> list[dict]:
    """ERP 里有 1688 单号、但本地还没有状态的售后。"""
    db.init()
    known = load_status()
    rows = db.rows("SELECT * FROM erp_aftersale WHERE order_1688<>''")
    out = []
    for r in rows:
        oid = (r.get("order_1688") or "").strip()
        if not oid or oid in known:
            continue
        out.append({"aftersale_no": r["aftersale_no"], "order_1688": oid,
                    "tracking": (r.get("tracking_no") or "").strip(),
                    "erp_status": r.get("platform_status") or ""})
    return out[:limit] if limit else out


def refresh(limit: int | None = None, interval: float = 6.0) -> dict:
    """逐笔去 1688 查。没有运单号的只能按订单号打开列表。"""
    from ..browser.edge import Edge
    from ..engine import match

    todo = pending(limit)
    if not todo:
        return {"ok": True, "checked": 0, "note": "没有待查的订单"}

    log(f"开始补查 {len(todo)} 笔 1688 状态", "erpcheck")
    known = load_status()
    edge = Edge(headless=True, port=9570)
    edge.start()
    hit = miss = 0
    try:
        for i, r in enumerate(todo, 1):
            tr = r["tracking"]
            if not tr:
                miss += 1
                log(f"[{i}/{len(todo)}] {r['order_1688']} 无运单号，跳过", "erpcheck")
                continue
            try:
                res = match.lookup(edge, tr)
            except Exception as e:  # noqa: BLE001
                warn(f"{r['order_1688']} 查询失败: {e}", "erpcheck")
                miss += 1
                continue
            if res and str(res.get("order_id")) == r["order_1688"]:
                known[r["order_1688"]] = {
                    "status": res.get("status") or "",
                    "amount": res.get("amount"),
                    "tracking": tr,
                    "src": "refresh",
                    "at": time.strftime("%Y-%m-%d %H:%M:%S"),
                }
                hit += 1
                log(f"[{i}/{len(todo)}] {r['order_1688']} -> {res.get('status')}", "erpcheck")
            else:
                miss += 1
                got = (res or {}).get("order_id")
                log(f"[{i}/{len(todo)}] {r['order_1688']} 未命中（搜到 {got}）", "erpcheck")
            if hit + miss < len(todo):
                time.sleep(interval)
    finally:
        edge.stop()
        save_status(known)

    return {"ok": True, "checked": hit + miss, "hit": hit, "miss": miss,
            "file": str(STATUS_FILE)}
