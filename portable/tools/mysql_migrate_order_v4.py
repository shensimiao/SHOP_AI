# -*- coding: utf-8 -*-
"""订单库多平台迭代（v4）：订单补平台字段、明细补 SKU、物流独立表。"""
from __future__ import annotations

import sys

import pymysql

DB = dict(host="127.0.0.1", user="root", password="shensimiao", database="shoppulse", charset="utf8mb4")

ALTERS = [
    "ALTER TABLE sp_orders_v3 ADD COLUMN platform_code VARCHAR(20)",
    "ALTER TABLE sp_orders_v3 ADD COLUMN currency VARCHAR(10) DEFAULT 'CNY'",
    "ALTER TABLE sp_orders_v3 ADD COLUMN buyer_id VARCHAR(120)",
    "ALTER TABLE sp_orders_v3 ADD COLUMN receiver_name VARCHAR(160)",
    "ALTER TABLE sp_orders_v3 ADD COLUMN receiver_phone VARCHAR(80)",
    "ALTER TABLE sp_orders_v3 ADD COLUMN receiver_address VARCHAR(500)",
    "ALTER TABLE sp_orders_v3 ADD COLUMN pay_amount DECIMAL(12,2)",
    "ALTER TABLE sp_orders_v3 ADD COLUMN freight DECIMAL(12,2) DEFAULT 0",
    "ALTER TABLE sp_orders_v3 ADD COLUMN discount DECIMAL(12,2) DEFAULT 0",
    "ALTER TABLE sp_orders_v3 ADD COLUMN pay_time DATETIME",
    "ALTER TABLE sp_orders_v3 ADD COLUMN ship_time DATETIME",
    "ALTER TABLE sp_orders_v3 ADD COLUMN platform_status VARCHAR(60)",
    "ALTER TABLE sp_orders_v3 ADD COLUMN source VARCHAR(30) DEFAULT 'pdd'",
    "ALTER TABLE sp_orders_v3 ADD COLUMN raw JSON",
    "ALTER TABLE sp_orders_v3 ADD INDEX idx_platform (platform_code)",
    "ALTER TABLE sp_order_items ADD COLUMN sku_code VARCHAR(100)",
    "ALTER TABLE sp_order_items ADD COLUMN platform_item_id VARCHAR(80)",
    "ALTER TABLE sp_order_items ADD COLUMN refund_status VARCHAR(30)",
]

DDL = [
    """CREATE TABLE IF NOT EXISTS sp_order_logistics (
        id BIGINT AUTO_INCREMENT PRIMARY KEY,
        order_id VARCHAR(120), shop_id VARCHAR(80), express_company VARCHAR(80),
        tracking_no VARCHAR(100), status VARCHAR(40), shipped_at DATETIME, updated_at DATETIME,
        KEY idx_order(order_id), KEY idx_tracking(tracking_no)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
    """CREATE TABLE IF NOT EXISTS sp_order_refunds (
        id VARCHAR(160) PRIMARY KEY, order_id VARCHAR(120), shop_id VARCHAR(80),
        aftersale_no VARCHAR(120), type VARCHAR(30), amount DECIMAL(12,2),
        status VARCHAR(40), reason VARCHAR(300), created_at DATETIME, updated_at DATETIME,
        KEY idx_order(order_id)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
]


def main() -> int:
    c = pymysql.connect(**DB, autocommit=True)
    cur = c.cursor()
    for sql in ALTERS:
        try:
            cur.execute(sql)
        except Exception:
            pass
    for sql in DDL:
        cur.execute(sql)

    # 平台字段回填
    cur.execute("UPDATE sp_orders_v3 o JOIN sp_shops_v3 s ON s.id=o.shop_id "
                "SET o.platform_code=COALESCE(o.platform_code,s.platform_code) "
                "WHERE o.platform_code IS NULL")
    cur.execute("UPDATE sp_orders_v3 SET platform_code='pdd' WHERE platform_code IS NULL")
    cur.execute("UPDATE sp_orders_v3 SET pay_amount=amount WHERE pay_amount IS NULL")
    cur.execute("UPDATE sp_orders_v3 SET platform_status=status WHERE platform_status IS NULL")

    # 物流表回填（从旧 sp_orders 的 tracking_no）
    cur.execute("SELECT order_sn, shop_id, tracking_no FROM sp_orders WHERE tracking_no IS NOT NULL AND tracking_no<>''")
    n = 0
    for sn, shop, tracking in cur.fetchall():
        oid = f"{shop or 'x'}:{sn}"
        cur.execute("INSERT INTO sp_order_logistics(order_id,shop_id,tracking_no,status,updated_at) "
                    "SELECT %s,%s,%s,'shipped',NOW() FROM DUAL WHERE NOT EXISTS "
                    "(SELECT 1 FROM sp_order_logistics WHERE order_id=%s AND tracking_no=%s)",
                    (oid, shop, tracking, oid, tracking))
        n += 1
    print("logistics_backfill", n)

    for label, q in [("orders", "SELECT COUNT(*) FROM sp_orders_v3"),
                     ("with_platform", "SELECT COUNT(*) FROM sp_orders_v3 WHERE platform_code IS NOT NULL"),
                     ("items", "SELECT COUNT(*) FROM sp_order_items"),
                     ("logistics", "SELECT COUNT(*) FROM sp_order_logistics"),
                     ("refunds", "SELECT COUNT(*) FROM sp_order_refunds")]:
        cur.execute(q)
        print(label, cur.fetchone()[0])
    c.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
