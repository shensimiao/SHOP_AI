# -*- coding: utf-8 -*-
"""MySQL v2 迁移：补店铺主数据、shop_id、product_shop、客服表。"""
from __future__ import annotations

import json
import sys

import pymysql

SHOPS = [
    ("shop-pdd-qingqu", "神思喵情趣小店"),
    ("shop-pdd-wapu", "神思喵袜铺"),
    ("shop-pdd-shenmi", "神思喵神秘小屋"),
]

DDL = [
    "CREATE TABLE IF NOT EXISTS sp_product_shop ("
    "product_id VARCHAR(80) NOT NULL, shop_id VARCHAR(80) NOT NULL,"
    "listing_status VARCHAR(30), price DECIMAL(12,2), stock INT,"
    "updated_at DATETIME, PRIMARY KEY(product_id, shop_id)) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4",
    "CREATE TABLE IF NOT EXISTS sp_cs_scripts ("
    "intent VARCHAR(80) PRIMARY KEY, keywords JSON, reply TEXT, version INT DEFAULT 1,"
    "updated_at DATETIME) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4",
    "CREATE TABLE IF NOT EXISTS sp_cs_auto_config ("
    "k VARCHAR(80) PRIMARY KEY, v TEXT, updated_at DATETIME) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4",
    "CREATE TABLE IF NOT EXISTS sp_cs_inbox ("
    "id BIGINT AUTO_INCREMENT PRIMARY KEY, shop_id VARCHAR(80), msg_key VARCHAR(160) UNIQUE,"
    "buyer VARCHAR(160), text TEXT, at DATETIME, handled TINYINT DEFAULT 0,"
    "KEY idx_shop_at(shop_id, at)) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4",
    "CREATE TABLE IF NOT EXISTS sp_cs_log ("
    "id BIGINT AUTO_INCREMENT PRIMARY KEY, shop_id VARCHAR(80), buyer VARCHAR(160),"
    "question TEXT, reply TEXT, intent VARCHAR(80), sent TINYINT, at DATETIME,"
    "KEY idx_shop_at(shop_id, at)) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4",
]

ALTERS = [
    "ALTER TABLE sp_shops ADD COLUMN pdd_shop_id VARCHAR(80)",
    "ALTER TABLE sp_shops ADD COLUMN status VARCHAR(20) DEFAULT 'active'",
    "ALTER TABLE sp_shops ADD COLUMN created_at DATETIME",
    "ALTER TABLE sp_orders ADD COLUMN shop_id VARCHAR(80)",
    "ALTER TABLE sp_orders ADD INDEX idx_shop_id(shop_id)",
    "ALTER TABLE sp_aftersales ADD COLUMN shop_id VARCHAR(80)",
    "ALTER TABLE sp_aftersales ADD INDEX idx_shop_id(shop_id)",
    "ALTER TABLE sp_cs_mapping ADD COLUMN product_id VARCHAR(80)",
]


def main() -> int:
    c = pymysql.connect(host="127.0.0.1", user="root", password="shensimiao",
                        database="shoppulse", charset="utf8mb4", autocommit=True)
    cur = c.cursor()
    for sql in ALTERS:
        try:
            cur.execute(sql)
        except Exception:
            pass
    for sql in DDL:
        cur.execute(sql)

    now = "NOW()"
    for sid, name in SHOPS:
        cur.execute("INSERT INTO sp_shops(id,name,platform,status,created_at) "
                    "VALUES(%s,%s,'pdd','active',NOW()) ON DUPLICATE KEY UPDATE name=VALUES(name)",
                    (sid, name))
    # 只按名称补 shop_id，不改名称
    cur.execute("UPDATE sp_orders o JOIN sp_shops s ON s.name=o.shop_name SET o.shop_id=s.id")
    cur.execute("UPDATE sp_aftersales a JOIN sp_shops s ON s.name=a.shop_name SET a.shop_id=s.id")

    # 商品-店铺关系从 shop_ids JSON 拆出
    cur.execute("SELECT id,shop_ids,price,stock,status FROM sp_products")
    rows = cur.fetchall()
    ps = []
    for pid, shop_ids, price, stock, status in rows:
        try:
            ids = json.loads(shop_ids) if isinstance(shop_ids, str) else (shop_ids or [])
        except Exception:
            ids = []
        for sid in ids:
            ps.append((pid, sid, status, price, stock))
    if ps:
        cur.executemany(
            "INSERT INTO sp_product_shop(product_id,shop_id,listing_status,price,stock,updated_at) "
            "VALUES(%s,%s,%s,%s,%s,NOW()) ON DUPLICATE KEY UPDATE listing_status=VALUES(listing_status),"
            "price=VALUES(price),stock=VALUES(stock),updated_at=NOW()", ps)

    # 映射挂到商品（按 offer_id）
    cur.execute("UPDATE sp_cs_mapping m JOIN sp_products p ON p.offer_id=m.offer_id "
                "SET m.product_id=p.id WHERE m.product_id IS NULL")

    for label, q in [
        ("shops", "SELECT COUNT(*) FROM sp_shops"),
        ("orders_with_shop", "SELECT COUNT(*) FROM sp_orders WHERE shop_id IS NOT NULL"),
        ("orders", "SELECT COUNT(*) FROM sp_orders"),
        ("product_shop", "SELECT COUNT(*) FROM sp_product_shop"),
        ("mapping_linked", "SELECT COUNT(*) FROM sp_cs_mapping WHERE product_id IS NOT NULL"),
    ]:
        cur.execute(q)
        print(label, cur.fetchone()[0])
    c.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
