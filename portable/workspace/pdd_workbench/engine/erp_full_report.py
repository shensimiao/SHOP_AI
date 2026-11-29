"""对「今天导入的那一批」全量售后做 1688 对账并出表。"""
from __future__ import annotations

import json
import time

from pdd_workbench.core import config, db
from pdd_workbench.engine import erp_check, erp_report


def main() -> dict:
    db.init()
    today = db.one("SELECT MAX(imported_at) m FROM erp_aftersale")["m"]
    rows = {r["aftersale_no"]: r
            for r in db.rows("SELECT * FROM erp_aftersale WHERE imported_at=?", (today,))}
    res = erp_check.run()

    kept, skipped = [], 0
    for d in res["detail"]:
        r = rows.get(d["aftersale_no"])
        if not r:
            skipped += 1
            continue
        d = dict(d)
        d["refund"] = float(r.get("refund_amount") or 0)
        d["as_type"] = r.get("as_type") or ""
        d["tracking"] = r.get("tracking_no") or ""
        d["ship_time"] = r.get("ship_time") or ""
        kept.append(d)

    buckets: dict[str, list] = {}
    for d in kept:
        buckets.setdefault(d["bucket"], []).append(d)

    counted = {d["aftersale_no"] for d in kept}
    no_1688 = [r for r in rows.values()
               if not (r.get("order_1688") or "").strip()]
    # 「有单号但没有本地 1688 状态」不进 detail，单独统计
    no_status = [r for r in rows.values()
                 if (r.get("order_1688") or "").strip() and r["aftersale_no"] not in counted]

    summary = {}
    for k, v in buckets.items():
        summary[k] = {"n": len(v), "amount": round(sum(x["refund"] for x in v), 2)}
    summary["无1688单号"] = {
        "n": len(no_1688),
        "amount": round(sum(float(r.get("refund_amount") or 0) for r in no_1688), 2)}
    summary["有单号但无1688状态"] = {
        "n": len(no_status),
        "amount": round(sum(float(r.get("refund_amount") or 0) for r in no_status), 2)}

    ts = time.strftime("%Y%m%d-%H%M")
    out = config.OUT / f"1688全量对账_{ts}.xlsx"
    erp_report.write_excel(out, buckets, no_1688, summary)

    payload = {"ok": True, "rows": len(rows), "detail_rows": len(kept),
               "skipped_other_batches": skipped, "summary": summary,
               "excel": str(out),
               "generated_at": time.strftime("%Y-%m-%d %H:%M:%S")}
    print(json.dumps(payload, ensure_ascii=False, indent=1))
    return payload


if __name__ == "__main__":
    main()
