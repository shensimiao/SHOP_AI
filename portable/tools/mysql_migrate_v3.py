# -*- coding: utf-8 -*-
"""MySQL v3：多平台 / 多店铺 / 商品-Listing-SKU / 订单-明细 / 客服 / 指标。"""
from __future__ import annotations

import json
import sys

import pymysql

DB = dict(host="127.0.0.1", user="root", password="shensimiao", database="shoppulse", charset="utf8mb4")

PLATFORMS = [
    ("pdd", "拼多多"), ("douyin", "抖店"), ("taobao", "淘宝"), ("shopee", "虾皮"),
]

DDL = [
    "CREATE TABLE IF NOT EXISTS sp_platforms(code VARCHAR(20) PRIMARY KEY, name VARCHAR(40)) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4",
    """CREATE TABLE IF NOT EXISTS sp_shops_v3(
        id VARCHAR(80) PRIMARY KEY, platform_code VARCHAR(20) NOT NULL, name VARCHAR(160),
        platform_shop_id VARCHAR(80), status VARCHAR(20) DEFAULT 'active', created_at DATETIME,
        UNIQUE KEY uk_platform_shop(platform_code, platform_shop_id), KEY idx_platform(platform_code)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
    """CREATE TABLE IF NOT EXISTS sp_products_v3(
        id VARCHAR(80) PRIMARY KEY, source_type VARCHAR(20) DEFAULT '1688', offer_id VARCHAR(80),
        title VARCHAR(500), category VARCHAR(60), cost DECIMAL(12,2), brand VARCHAR(80),
        created_at DATETIME, updated_at DATETIME, KEY idx_offer(offer_id), KEY idx_source(source_type)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
    """CREATE TABLE IF NOT EXISTS sp_product_skus(
        id VARCHAR(120) PRIMARY KEY, product_id VARCHAR(80) NOT NULL, sku_code VARCHAR(100),
        spec VARCHAR(300), cost DECIMAL(12,2), price DECIMAL(12,2), stock INT,
        UNIQUE KEY uk_product_sku(product_id, sku_code), KEY idx_product(product_id)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
    """CREATE TABLE IF NOT EXISTS sp_listings(
        id VARCHAR(120) PRIMARY KEY, shop_id VARCHAR(80) NOT NULL, product_id VARCHAR(80),
        platform_item_id VARCHAR(80), title VARCHAR(500), price DECIMAL(12,2), stock INT,
        status VARCHAR(30), miwen_supported TINYINT NULL, listed_at DATETIME, updated_at DATETIME,
        UNIQUE KEY uk_shop_item(shop_id, platform_item_id), KEY idx_shop_status(shop_id, status),
        KEY idx_product(product_id)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
    """CREATE TABLE IF NOT EXISTS sp_orders_v3(
        id VARCHAR(120) PRIMARY KEY, shop_id VARCHAR(80) NOT NULL, platform_order_sn VARCHAR(100),
        status VARCHAR(30), amount DECIMAL(12,2), buyer VARCHAR(160), receiver VARCHAR(160),
        created_at DATETIME, updated_at DATETIME,
        UNIQUE KEY uk_shop_order(shop_id, platform_order_sn), KEY idx_shop_created(shop_id, created_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
    """CREATE TABLE IF NOT EXISTS sp_order_items(
        id BIGINT AUTO_INCREMENT PRIMARY KEY, order_id VARCHAR(120), listing_id VARCHAR(120),
        title VARCHAR(500), sku VARCHAR(300), qty INT, price DECIMAL(12,2),
        KEY idx_order(order_id)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
    """CREATE TABLE IF NOT EXISTS sp_aftersales_v3(
        id VARCHAR(160) PRIMARY KEY, shop_id VARCHAR(80), order_id VARCHAR(120),
        type VARCHAR(30), status VARCHAR(40), refund_amount DECIMAL(12,2), reason VARCHAR(300),
        created_at DATETIME, updated_at DATETIME,
        KEY idx_shop_status(shop_id, status), KEY idx_order(order_id)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
    """CREATE TABLE IF NOT EXISTS sp_cs_inbox_v3(
        id BIGINT AUTO_INCREMENT PRIMARY KEY, shop_id VARCHAR(80), msg_key VARCHAR(200) UNIQUE,
        buyer VARCHAR(160), text TEXT, at DATETIME, handled TINYINT DEFAULT 0,
        KEY idx_shop_at(shop_id, at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
    """CREATE TABLE IF NOT EXISTS sp_cs_log_v3(
        id BIGINT AUTO_INCREMENT PRIMARY KEY, shop_id VARCHAR(80), buyer VARCHAR(160),
        question TEXT, reply TEXT, intent VARCHAR(80), sent TINYINT, at DATETIME,
        KEY idx_shop_at(shop_id, at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
    """CREATE TABLE IF NOT EXISTS sp_inventory(
        id VARCHAR(120) PRIMARY KEY, product_id VARCHAR(80), sku_id VARCHAR(120),
        warehouse VARCHAR(80), qty INT, updated_at DATETIME, KEY idx_product(product_id)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
    """CREATE TABLE IF NOT EXISTS sp_suppliers(
        id VARCHAR(80) PRIMARY KEY, name VARCHAR(160), platform VARCHAR(20) DEFAULT '1688',
        contact VARCHAR(120), url VARCHAR(300), updated_at DATETIME
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
    """CREATE TABLE IF NOT EXISTS sp_purchases(
        id VARCHAR(120) PRIMARY KEY, supplier_id VARCHAR(80), order_sn VARCHAR(100),
        amount DECIMAL(12,2), status VARCHAR(30), created_at DATETIME,
        KEY idx_supplier(supplier_id)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
    """CREATE TABLE IF NOT EXISTS sp_ad_spends(
        id VARCHAR(120) PRIMARY KEY, shop_id VARCHAR(80), day DATE, channel VARCHAR(40),
        spend DECIMAL(12,2), gmv DECIMAL(12,2),
        UNIQUE KEY uk_shop_day_channel(shop_id, day, channel)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
    """CREATE TABLE IF NOT EXISTS sp_daily_metrics(
        id VARCHAR(120) PRIMARY KEY, shop_id VARCHAR(80), day DATE,
        orders INT, gmv DECIMAL(12,2), refunds DECIMAL(12,2), visitors INT, conversion DECIMAL(8,4),
        UNIQUE KEY uk_shop_day(shop_id, day)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
    """CREATE TABLE IF NOT EXISTS sp_sync_jobs(
        id BIGINT AUTO_INCREMENT PRIMARY KEY, platform VARCHAR(20), shop_id VARCHAR(80),
        job_type VARCHAR(40), status VARCHAR(20), started_at DATETIME, finished_at DATETIME,
        detail JSON, KEY idx_shop_type(shop_id, job_type)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
]


def main() -> int:
    c = pymysql.connect(**DB, autocommit=True)
    cur = c.cursor()
    for sql in DDL:
        cur.execute(sql)
    for code, name in PLATFORMS:
        cur.execute("INSERT INTO sp_platforms(code,name) VALUES(%s,%s) ON DUPLICATE KEY UPDATE name=VALUES(name)", (code, name))

    # v2 shops -> v3
    cur.execute("SELECT id,name,platform FROM sp_shops")
    shops = cur.fetchall()
    shop_map = {}
    for sid, name, platform in shops:
        code = platform or "pdd"
        v3id = sid
        shop_map[sid] = v3id
        cur.execute("INSERT INTO sp_shops_v3(id,platform_code,name,platform_shop_id,status,created_at) "
                    "VALUES(%s,%s,%s,NULL,'active',NOW()) ON DUPLICATE KEY UPDATE name=VALUES(name)",
                    (v3id, code, name))
    if shops:
        # 旧 shop-1 归到情趣小店
        cur.execute("SELECT id FROM sp_shops_v3 WHERE name='神思喵情趣小店'")
        r = cur.fetchone()
        if r:
            shop_map["shop-1"] = r[0]

    # products -> v3 + listings
    cur.execute("SELECT id,title,category,cost,offer_id FROM sp_products")
    products = cur.fetchall()
    for pid, title, cat, cost, offer in products:
        cur.execute("INSERT INTO sp_products_v3(id,source_type,offer_id,title,category,cost,created_at,updated_at) "
                    "VALUES(%s,'1688',%s,%s,%s,%s,NOW(),NOW()) ON DUPLICATE KEY UPDATE title=VALUES(title),cost=VALUES(cost)",
                    (pid, offer, title, cat, cost))
    cur.execute("SELECT product_id,shop_id,listing_status,price,stock FROM sp_product_shop")
    for pid, sid, st, price, stock in cur.fetchall():
        sid2 = shop_map.get(sid, sid)
        cur.execute("INSERT INTO sp_listings(id,shop_id,product_id,platform_item_id,title,price,stock,status,listed_at,updated_at) "
                    "VALUES(%s,%s,%s,NULL,NULL,%s,%s,%s,NULL,NOW()) ON DUPLICATE KEY UPDATE price=VALUES(price),stock=VALUES(stock),status=VALUES(status)",
                    (f"{sid2}:{pid}", sid2, pid, price, stock, st))

    # orders -> v3 + items
    cur.execute("SELECT order_key,order_sn,shop_id,status,amount,goods_title,tracking_no,created_at FROM sp_orders")
    for key, sn, sid, st, amount, goods, tracking, created in cur.fetchall():
        sid2 = shop_map.get(sid, sid) if sid else None
        oid = f"{sid2 or 'x'}:{sn}"
        cur.execute("INSERT INTO sp_orders_v3(id,shop_id,platform_order_sn,status,amount,created_at,updated_at) "
                    "VALUES(%s,%s,%s,%s,%s,%s,NOW()) ON DUPLICATE KEY UPDATE status=VALUES(status),amount=VALUES(amount)",
                    (oid, sid2, sn, st, amount, created))
        if goods:
            cur.execute("INSERT INTO sp_order_items(order_id,title,qty,price) VALUES(%s,%s,1,%s)", (oid, goods, amount))

    # aftersales
    cur.execute("SELECT `key`,order_sn,shop_id,status_text,refund_amount,created_at FROM sp_aftersales")
    for key, sn, sid, st, amount, created in cur.fetchall():
        sid2 = shop_map.get(sid, sid) if sid else None
        cur.execute("INSERT INTO sp_aftersales_v3(id,shop_id,order_id,status,refund_amount,created_at,updated_at) "
                    "VALUES(%s,%s,NULL,%s,%s,%s,NOW()) ON DUPLICATE KEY UPDATE status=VALUES(status)",
                    (key, sid2, st, amount, created))

    for label, q in [("shops_v3", "SELECT COUNT(*) FROM sp_shops_v3"),
                     ("products_v3", "SELECT COUNT(*) FROM sp_products_v3"),
                     ("listings", "SELECT COUNT(*) FROM sp_listings"),
                     ("orders_v3", "SELECT COUNT(*) FROM sp_orders_v3"),
                     ("order_items", "SELECT COUNT(*) FROM sp_order_items"),
                     ("aftersales_v3", "SELECT COUNT(*) FROM sp_aftersales_v3")]:
        cur.execute(q)
        print(label, cur.fetchone()[0])
    c.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
