# -*- coding: utf-8 -*-
"""售后订单映射库：以「发货订单」为 key，关联 PDD 售后 / 1688 订单 / 退货面单。

表 sp_aftersale_map(ship_order_sn PK, pdd_order_sn, shop_id, order_1688,
                     aftersale_no, return_express, refund_amount, status, updated_at)
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pymysql

BASE = Path(__file__).resolve().parent.parent
OUT = Path(r"C:\Users\z1137\Documents\deepseek-harness\default-workspace\pdd_workbench\output\1688待退款清单.xlsx")

DDL = """CREATE TABLE IF NOT EXISTS sp_aftersale_map (
    ship_order_sn VARCHAR(120) PRIMARY KEY,
    pdd_order_sn VARCHAR(120),
    shop_id VARCHAR(80),
    order_1688 VARCHAR(100),
    aftersale_no VARCHAR(200),
    return_express VARCHAR(120),
    refund_amount DECIMAL(12,2),
    status VARCHAR(40),
    updated_at DATETIME,
    KEY idx_pdd (pdd_order_sn),
    KEY idx_1688 (order_1688),
    KEY idx_shop (shop_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4"""


def main() -> int:
    c = pymysql.connect(host="127.0.0.1", user="root", password="shensimiao",
                        database="shoppulse", charset="utf8mb4", autocommit=True)
    cur = c.cursor()
    cur.execute(DDL)

    # 1) 已发货订单作为 key（tracking_no 非空）
    cur.execute("""SELECT o.order_sn, o.shop_id, o.tracking_no, o.amount,
                          (SELECT a.`key` FROM sp_aftersales a WHERE a.order_sn=o.order_sn LIMIT 1) AS af
                   FROM sp_orders o WHERE o.tracking_no IS NOT NULL AND o.tracking_no<>''""")
    rows = cur.fetchall()
    n = 0
    for sn, shop, tracking, amount, af in rows:
        cur.execute("INSERT INTO sp_aftersale_map(ship_order_sn,pdd_order_sn,shop_id,order_1688,"
                    "aftersale_no,return_express,refund_amount,status,updated_at) "
                    "VALUES(%s,%s,%s,NULL,%s,NULL,%s,'shipped',NOW()) "
                    "ON DUPLICATE KEY UPDATE shop_id=VALUES(shop_id),aftersale_no=VALUES(aftersale_no),"
                    "refund_amount=VALUES(refund_amount),updated_at=NOW()",
                    (sn, sn, shop, af, amount))
        n += 1
    print("shipped_orders", n)

    # 2) 用 1688 待退款清单补 1688 订单号 / 退货面单（key 用 pdd_order_no）
    try:
        import openpyxl
        wb = openpyxl.load_workbook(OUT, read_only=True)
        ws = wb.active
        header = [c.value for c in next(ws.iter_rows(max_row=1))]
        idx = {str(v): i for i, v in enumerate(header) if v}
        m = 0
        for row in ws.iter_rows(min_row=2, values_only=True):
            if not row or len(row) < 7:
                continue
            pdd_sn = row[6]
            if not pdd_sn:
                continue
            cur.execute("INSERT INTO sp_aftersale_map(ship_order_sn,pdd_order_sn,shop_id,order_1688,"
                        "aftersale_no,return_express,refund_amount,status,updated_at) "
                        "VALUES(%s,%s,NULL,%s,%s,%s,%s,'refund_pending',NOW()) "
                        "ON DUPLICATE KEY UPDATE order_1688=VALUES(order_1688),"
                        "aftersale_no=VALUES(aftersale_no),return_express=VALUES(return_express),"
                        "refund_amount=VALUES(refund_amount),status=VALUES(status),updated_at=NOW()",
                        (pdd_sn, pdd_sn, row[1], row[5], row[3], row[2]))
            m += 1
        print("refund_list", m)
    except FileNotFoundError:
        print("no_refund_xlsx")

    cur.execute("SELECT COUNT(*), SUM(refund_amount) FROM sp_aftersale_map")
    print("total", cur.fetchone())
    c.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
