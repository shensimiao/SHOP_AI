"""导入 1688「导出当前条件」的 Excel，补齐订单号与 1688 退款状态。

关键发现（2026-11-11 实测）：1688 买家订单导出里有「物流公司 / 运单号」两列，
所以可以按运单号把 PDD 售后单直接 join 到 1688 订单，不必一单单去搜。
"""
from __future__ import annotations

import json
import time
from pathlib import Path

from pdd_workbench.core import config, db
from pdd_workbench.core.logging import log

STATUS_FILE = config.DATA / "1688_status.json"

COLS = {
    "order_id": ["订单编号"],
    "status": ["订单状态"],
    "tracking": ["运单号"],
    "express": ["物流公司"],
    "amount": ["实付款(元)"],
    "pay_time": ["订单付款时间"],
    "downstream": ["下游订单号"],
    "title": ["货品标题"],
}


def _norm(v) -> str:
    return str(v).strip() if v is not None else ""


def load_export(path: str | Path) -> tuple[dict, dict]:
    """返回 (按订单号, 按运单号)。一个订单多行货品时按订单聚合。"""
    from openpyxl import load_workbook

    wb = load_workbook(path, data_only=True)
    ws = wb.worksheets[0]
    hdr = [str(c.value).strip() if c.value is not None else "" for c in ws[1]]
    idx = {}
    for field, names in COLS.items():
        for n in names:
            if n in hdr:
                idx[field] = hdr.index(n)
                break
    if "order_id" not in idx:
        wb.close()
        raise RuntimeError(f"没有「订单编号」列，实际列名: {hdr[:8]}")

    by_order: dict[str, dict] = {}
    by_tracking: dict[str, str] = {}
    for r in ws.iter_rows(min_row=2, values_only=True):
        oid = _norm(r[idx["order_id"]] if idx["order_id"] < len(r) else "")
        if not oid:
            continue
        tracking = _norm(r[idx["tracking"]]) if "tracking" in idx else ""
        cur = by_order.get(oid) or {"order_id": oid, "status": "", "tracking": "",
                                    "express": "", "amount": 0.0, "pay_time": "",
                                    "downstream": ""}
        if "status" in idx:
            cur["status"] = _norm(r[idx["status"]]) or cur["status"]
        if "amount" in idx:
            try:
                cur["amount"] = max(cur["amount"],
                                    float(str(r[idx["amount"]] or 0)))
            except (TypeError, ValueError):
                pass
        if "pay_time" in idx:
            cur["pay_time"] = cur["pay_time"] or _norm(r[idx["pay_time"]])
        if "downstream" in idx:
            cur["downstream"] = cur["downstream"] or _norm(r[idx["downstream"]])
        if tracking:
            cur["tracking"] = tracking
        by_order[oid] = cur
        if tracking:
            by_tracking[tracking] = oid
    wb.close()
    return by_order, by_tracking


def import_export(path: str | Path) -> dict:
    db.init()
    by_order, by_track = load_export(path)

    # 1) 更新 1688 状态库（erp_check 优先读它）
    try:
        known = json.loads(STATUS_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        known = {}
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    for oid, d in by_order.items():
        known[oid] = {"status": d["status"], "amount": d["amount"],
                      "tracking": d["tracking"], "src": "export", "at": now}
    STATUS_FILE.write_text(json.dumps(known, ensure_ascii=False, indent=1),
                           encoding="utf-8")

    # 2) 用运单号给 ERP 售后补 1688 订单号
    filled = 0
    for r in db.rows("SELECT aftersale_no, tracking_no FROM erp_aftersale WHERE order_1688=''"):
        tr = (r.get("tracking_no") or "").strip()
        oid = by_track.get(tr)
        if not oid:
            continue
        with db.conn() as c:
            c.execute("UPDATE erp_aftersale SET order_1688=? WHERE aftersale_no=?",
                      (oid, r["aftersale_no"]))
        filled += 1

    out = {"ok": True, "orders": len(by_order), "trackings": len(by_track),
           "backfilled": filled, "status_file": str(STATUS_FILE)}
    log(f"1688 导出导入：订单 {len(by_order)}、运单 {len(by_track)}、补号 {filled}", "s1688")
    return out


if __name__ == "__main__":
    import sys

    p = sys.argv[1] if len(sys.argv) > 1 else str(
        config.DATA / "import" / "1688_orders_20261111-1456.xlsx")
    print(json.dumps(import_export(p), ensure_ascii=False))
