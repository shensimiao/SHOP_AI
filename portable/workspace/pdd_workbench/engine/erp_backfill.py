"""给 ERP 售后里「没有 1688 单号」的单据，用发货快递单号去 1688 反查补号。

只读查询，不改任何业务状态；命中后回写 erp_aftersale.order_1688 与
data/1688_status.json，让 erp_check 能把它纳入对账。
"""
from __future__ import annotations

import json
import sys
import time

from pdd_workbench.core import config, db
from pdd_workbench.core.logging import log, warn
from pdd_workbench.engine import erp_refresh, match


def main(limit: int = 10, interval: float = 6.0) -> dict:
    db.init()
    rows = db.rows("""SELECT aftersale_no, tracking_no, refund_amount, platform_status
                      FROM erp_aftersale
                      WHERE order_1688='' AND tracking_no<>''
                      ORDER BY refund_amount DESC""")
    if limit:
        rows = rows[:limit]
    log(f"待补号 {len(rows)} 笔", "backfill")
    if not rows:
        return {"ok": True, "checked": 0}

    from pdd_workbench.browser.edge import Edge

    edge = Edge(headless=True, port=9581)
    edge.start()
    known = erp_refresh.load_status()
    hit = miss = 0
    try:
        for i, r in enumerate(rows, 1):
            tr = match.clean_tracking(r["tracking_no"])
            if not tr:
                miss += 1
                continue
            try:
                res = match.lookup(edge, tr)
            except Exception as e:  # noqa: BLE001
                warn(f"{r['aftersale_no']} 查询失败: {e}", "backfill")
                miss += 1
                continue
            if res and res.get("order_id"):
                oid = str(res["order_id"])
                with db.conn() as c:
                    c.execute("UPDATE erp_aftersale SET order_1688=? "
                              "WHERE aftersale_no=?", (oid, r["aftersale_no"]))
                known[oid] = {"status": res.get("status") or "",
                              "amount": res.get("amount"),
                              "tracking": tr,
                              "src": "backfill",
                              "at": time.strftime("%Y-%m-%d %H:%M:%S")}
                hit += 1
                log(f"[{i}/{len(rows)}] {r['aftersale_no']} 运单{tr} -> 1688 {oid} "
                    f"{res.get('status')} ¥{res.get('amount')}", "backfill")
            else:
                miss += 1
                log(f"[{i}/{len(rows)}] {r['aftersale_no']} 运单{tr} 未找到", "backfill")
            if i < len(rows):
                time.sleep(interval)
    finally:
        erp_refresh.save_status(known)
        edge.stop()

    out = {"ok": True, "checked": len(rows), "hit": hit, "miss": miss}
    print(json.dumps(out, ensure_ascii=False))
    return out


if __name__ == "__main__":
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 10
    main(limit=n)
