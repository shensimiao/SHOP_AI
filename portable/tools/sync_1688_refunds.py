# -*- coding: utf-8 -*-
"""把 1688 退款状态同步进 sp_order_refunds（以订单+售后为键）。"""
from __future__ import annotations

import sys
from datetime import datetime

import pymysql

from pdd_workbench.engine import submit_plan

DB = dict(host="127.0.0.1", user="root", password="shensimiao", database="shoppulse", charset="utf8mb4")


def main() -> int:
    plan = submit_plan.build()
    rows = plan.get("rows") or []
    c = pymysql.connect(**DB, autocommit=True)
    cur = c.cursor()
    n = 0
    for r in rows:
        oid = r.get("order_1688")
        if not oid:
            continue
        status = str(r.get("status_1688") or r.get("status1688") or "")
        af = r.get("aftersale_no") or r.get("refund_id") or ""
        key = f"{oid}:{af}"
        cur.execute("""INSERT INTO sp_order_refunds(id,order_id,aftersale_no,type,amount,status,reason,created_at,updated_at)
            VALUES(%s,%s,%s,'refund',%s,%s,%s,NOW(),NOW())
            ON DUPLICATE KEY UPDATE status=VALUES(status),amount=VALUES(amount),updated_at=NOW()""",
                    (key, oid, af, r.get("amount") or 0, status or "unknown",
                     (r.get("reason") or "")[:300]))
        n += 1
    cur.execute("SELECT COUNT(*) FROM sp_order_refunds")
    total = cur.fetchone()[0]
    c.close()
    print({"synced": n, "refunds_total": total, "at": datetime.now().isoformat(timespec="seconds")})
    return 0


if __name__ == "__main__":
    sys.exit(main())
