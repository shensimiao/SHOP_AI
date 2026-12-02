# -*- coding: utf-8 -*-
"""看板 MySQL 模块：把店铺/商品/订单/售后/客服映射同步到 MySQL。

用途：
  1. 宿主机看板把数据推到 MySQL；
  2. 虚拟机/独立桌面的客服插件从 MySQL 拉取商品映射、话术库、自动回复配置；
  3. 多机共享同一份商品/订单数据，替代共享目录。

配置（优先级）：
  - 环境变量 SHOPPULSE_MYSQL_URL，形如 mysql://user:pass@host:3306/db
  - 或 data/mysql.json：
      {"host":"127.0.0.1","port":3306,"user":"shoppulse",
       "password":"***","database":"shoppulse","charset":"utf8mb4"}
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path
from urllib.parse import urlparse

import pymysql
from pymysql.cursors import DictCursor

BASE = Path(__file__).resolve().parent
DATA = BASE / "data"
CONFIG_FILE = DATA / "mysql.json"
MAPPING_FILE = BASE / "output" / "商品映射表.json"
SCRIPTS_FILE = DATA / "话术库.json"
AUTO_FILE = DATA / "自动回复配置.json"

DDL = [
    """CREATE TABLE IF NOT EXISTS sp_shops (
        id VARCHAR(80) PRIMARY KEY, name VARCHAR(160), platform VARCHAR(30),
        updated_at DATETIME) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
    """CREATE TABLE IF NOT EXISTS sp_products (
        id VARCHAR(80) PRIMARY KEY, title VARCHAR(500), category VARCHAR(40),
        cost DECIMAL(12,2), price DECIMAL(12,2), stock INT, status VARCHAR(30),
        shop_ids JSON, offer_id VARCHAR(60), updated_at DATETIME,
        KEY idx_offer (offer_id)) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
    """CREATE TABLE IF NOT EXISTS sp_orders (
        order_key VARCHAR(120) PRIMARY KEY, order_sn VARCHAR(80), shop_name VARCHAR(160),
        status VARCHAR(30), amount DECIMAL(12,2), goods_title VARCHAR(500),
        tracking_no VARCHAR(80), created_at DATETIME, updated_at DATETIME,
        KEY idx_shop (shop_name), KEY idx_sn (order_sn)) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
    """CREATE TABLE IF NOT EXISTS sp_aftersales (
        `key` VARCHAR(160) PRIMARY KEY, order_sn VARCHAR(80), shop_name VARCHAR(160),
        status_text VARCHAR(80), refund_amount DECIMAL(12,2), created_at DATETIME,
        updated_at DATETIME, KEY idx_shop (shop_name)) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
    """CREATE TABLE IF NOT EXISTS sp_cs_mapping (
        goods_id VARCHAR(80) PRIMARY KEY, pdd_title VARCHAR(500), offer_id VARCHAR(60),
        offer_title VARCHAR(500), price DECIMAL(12,2), cost DECIMAL(12,2),
        stock INT, updated_at DATETIME, KEY idx_offer (offer_id)) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
    """CREATE TABLE IF NOT EXISTS sp_kv (
        k VARCHAR(80) PRIMARY KEY, v LONGTEXT, updated_at DATETIME) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
    """CREATE TABLE IF NOT EXISTS sp_sync_meta (
        id INT PRIMARY KEY, last_sync_at DATETIME, detail JSON) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
]



V2_DDL = [
    "CREATE TABLE IF NOT EXISTS sp_product_shop (product_id VARCHAR(80) NOT NULL, shop_id VARCHAR(80) NOT NULL, listing_status VARCHAR(30), price DECIMAL(12,2), stock INT, updated_at DATETIME, PRIMARY KEY(product_id, shop_id)) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4",
    "CREATE TABLE IF NOT EXISTS sp_cs_scripts (intent VARCHAR(80) PRIMARY KEY, keywords JSON, reply TEXT, version INT DEFAULT 1, updated_at DATETIME) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4",
    "CREATE TABLE IF NOT EXISTS sp_cs_auto_config (k VARCHAR(80) PRIMARY KEY, v TEXT, updated_at DATETIME) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4",
    "CREATE TABLE IF NOT EXISTS sp_cs_inbox (id BIGINT AUTO_INCREMENT PRIMARY KEY, shop_id VARCHAR(80), msg_key VARCHAR(160) UNIQUE, buyer VARCHAR(160), text TEXT, at DATETIME, handled TINYINT DEFAULT 0, KEY idx_shop_at(shop_id, at)) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4",
    "CREATE TABLE IF NOT EXISTS sp_cs_log (id BIGINT AUTO_INCREMENT PRIMARY KEY, shop_id VARCHAR(80), buyer VARCHAR(160), question TEXT, reply TEXT, intent VARCHAR(80), sent TINYINT, at DATETIME, KEY idx_shop_at(shop_id, at)) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4",
]

V2_ALTERS = [
    "ALTER TABLE sp_shops ADD COLUMN pdd_shop_id VARCHAR(80)",
    "ALTER TABLE sp_shops ADD COLUMN status VARCHAR(20) DEFAULT 'active'",
    "ALTER TABLE sp_shops ADD COLUMN created_at DATETIME",
    "ALTER TABLE sp_orders ADD COLUMN shop_id VARCHAR(80)",
    "ALTER TABLE sp_orders ADD INDEX idx_shop_id(shop_id)",
    "ALTER TABLE sp_aftersales ADD COLUMN shop_id VARCHAR(80)",
    "ALTER TABLE sp_aftersales ADD INDEX idx_shop_id(shop_id)",
    "ALTER TABLE sp_cs_mapping ADD COLUMN product_id VARCHAR(80)",
]

SEED_SHOPS = [
    ("shop-pdd-qingqu", "神思喵情趣小店"),
    ("shop-pdd-wapu", "神思喵袜铺"),
    ("shop-pdd-shenmi", "神思喵神秘小屋"),
]


def load_config() -> dict:
    url = os.environ.get("SHOPPULSE_MYSQL_URL", "").strip()
    if url:
        u = urlparse(url)
        return {"host": u.hostname or "127.0.0.1", "port": u.port or 3306,
                "user": u.username or "root", "password": u.password or "",
                "database": (u.path or "/shoppulse").lstrip("/") or "shoppulse",
                "charset": "utf8mb4"}
    if CONFIG_FILE.exists():
        return json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
    return {}


def connect(cfg: dict | None = None):
    cfg = cfg or load_config()
    if not cfg:
        raise RuntimeError("未配置 MySQL：请在 data/mysql.json 或 SHOPPULSE_MYSQL_URL 中设置")
    return pymysql.connect(host=cfg.get("host", "127.0.0.1"), port=int(cfg.get("port", 3306)),
                           user=cfg.get("user", "root"), password=cfg.get("password", ""),
                           database=cfg.get("database", "shoppulse"), charset="utf8mb4",
                           cursorclass=DictCursor, autocommit=True, connect_timeout=8)


def ensure_schema(conn) -> None:
    with conn.cursor() as cur:
        for sql in DDL:
            cur.execute(sql)
        for sql in V2_ALTERS:
            try:
                cur.execute(sql)
            except Exception:
                pass
        for sql in V2_DDL:
            cur.execute(sql)
        for sid, name in SEED_SHOPS:
            cur.execute("INSERT INTO sp_shops(id,name,platform,status,created_at) "
                        "VALUES(%s,%s,'pdd','active',NOW()) ON DUPLICATE KEY UPDATE name=VALUES(name)",
                        (sid, name))


def _load_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def _items(doc):
    if isinstance(doc, dict) and "items" in doc:
        return doc["items"]
    return doc or []


def push_all() -> dict:
    """把当前看板数据推到 MySQL。"""
    import store

    conn = connect()
    ensure_schema(conn)
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    counts = {}

    shops = _items(store.load_document("shops", []))
    products = _items(store.load_document("products", []))
    orders = store.load_document("orders", {})
    orders = orders.get("items", orders) if isinstance(orders, dict) else orders
    aftersales = store.load_document("aftersales", {})
    aftersales = aftersales.get("items", aftersales) if isinstance(aftersales, dict) else aftersales
    mapping = _load_json(MAPPING_FILE, {}).get("rows", [])

    with conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO sp_shops(id,name,platform,updated_at) VALUES(%s,%s,%s,%s) "
            "ON DUPLICATE KEY UPDATE name=VALUES(name),platform=VALUES(platform),updated_at=VALUES(updated_at)",
            [(str(s.get("id")), s.get("name"), s.get("platform") or "pdd", now) for s in shops])
        counts["shops"] = len(shops)

        cur.executemany(
            "INSERT INTO sp_products(id,title,category,cost,price,stock,status,shop_ids,offer_id,updated_at) "
            "VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON DUPLICATE KEY UPDATE "
            "title=VALUES(title),category=VALUES(category),cost=VALUES(cost),price=VALUES(price),"
            "stock=VALUES(stock),status=VALUES(status),shop_ids=VALUES(shop_ids),offer_id=VALUES(offer_id),updated_at=VALUES(updated_at)",
            [(str(p.get("id")), (p.get("title") or "")[:500], p.get("category"), p.get("cost") or 0,
              p.get("price") or 0, int(p.get("stock") or 0), p.get("status"),
              json.dumps(p.get("shopIds") or [], ensure_ascii=False),
              str((p.get("source") or {}).get("offerId") or "") or None, now) for p in products])
        counts["products"] = len(products)

        cur.executemany(
            "INSERT INTO sp_orders(order_key,order_sn,shop_name,status,amount,goods_title,tracking_no,created_at,updated_at) "
            "VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s) ON DUPLICATE KEY UPDATE "
            "status=VALUES(status),amount=VALUES(amount),goods_title=VALUES(goods_title),"
            "tracking_no=VALUES(tracking_no),updated_at=VALUES(updated_at)",
            [(k, o.get("order_sn"), o.get("shop_name"), o.get("status"), o.get("amount") or 0,
              (o.get("goods_title") or "")[:500], o.get("tracking_no") or "", o.get("created_at") or None, now)
             for k, o in (orders or {}).items()])
        counts["orders"] = len(orders or {})

        cur.executemany(
            "INSERT INTO sp_aftersales(`key`,order_sn,shop_name,status_text,refund_amount,created_at,updated_at) "
            "VALUES(%s,%s,%s,%s,%s,%s,%s) ON DUPLICATE KEY UPDATE status_text=VALUES(status_text),"
            "refund_amount=VALUES(refund_amount),updated_at=VALUES(updated_at)",
            [(k, a.get("order_sn"), a.get("shop_name"), a.get("status_text"),
              a.get("refund_amount") or 0, a.get("created_at") or None, now)
             for k, a in (aftersales or {}).items()])
        counts["aftersales"] = len(aftersales or {})

        cur.executemany(
            "INSERT INTO sp_cs_mapping(goods_id,pdd_title,offer_id,offer_title,price,cost,stock,updated_at) "
            "VALUES(%s,%s,%s,%s,%s,%s,%s,%s) ON DUPLICATE KEY UPDATE pdd_title=VALUES(pdd_title),"
            "offer_id=VALUES(offer_id),offer_title=VALUES(offer_title),price=VALUES(price),cost=VALUES(cost),"
            "stock=VALUES(stock),updated_at=VALUES(updated_at)",
            [(str(r.get("pdd_goods_id")), (r.get("pdd_title") or "")[:500], str(r.get("offer_id") or ""),
              (r.get("offer_title") or "")[:500], r.get("offer_price") or 0, r.get("offer_cost") or 0,
              int(r.get("offer_stock") or 0), now) for r in mapping])
        counts["mapping"] = len(mapping)

        kv = {"scripts": _load_json(SCRIPTS_FILE, {}), "auto": _load_json(AUTO_FILE, {})}
        cur.executemany(
            "INSERT INTO sp_kv(k,v,updated_at) VALUES(%s,%s,%s) ON DUPLICATE KEY UPDATE v=VALUES(v),updated_at=VALUES(updated_at)",
            [(k, json.dumps(v, ensure_ascii=False), now) for k, v in kv.items()])

        cur.execute("UPDATE sp_orders o JOIN sp_shops s ON s.name=o.shop_name SET o.shop_id=s.id")
        cur.execute("UPDATE sp_aftersales a JOIN sp_shops s ON s.name=a.shop_name SET a.shop_id=s.id")
        cur.execute("UPDATE sp_cs_mapping m JOIN sp_products p ON p.offer_id=m.offer_id "
                    "SET m.product_id=p.id WHERE m.product_id IS NULL")
        cur.execute("INSERT IGNORE INTO sp_product_shop(product_id,shop_id,listing_status,price,stock,updated_at) "
                    "SELECT p.id, jt.sid, p.status, p.price, p.stock, NOW() FROM sp_products p, "
                    "JSON_TABLE(p.shop_ids, '$[*]' COLUMNS(sid VARCHAR(80) PATH '$')) jt")
        cur.execute("INSERT INTO sp_sync_meta(id,last_sync_at,detail) VALUES(1,%s,%s) "
                    "ON DUPLICATE KEY UPDATE last_sync_at=VALUES(last_sync_at),detail=VALUES(detail)",
                    (now, json.dumps(counts, ensure_ascii=False)))
    conn.close()
    return {"ok": True, "at": now, "counts": counts}


def pull_cs_bundle() -> dict:
    """从 MySQL 拉客服数据，写入本机工作区（虚拟机用）。"""
    conn = connect()
    ensure_schema(conn)
    with conn.cursor() as cur:
        cur.execute("SELECT goods_id,pdd_title,offer_id,offer_title,price,cost,stock FROM sp_cs_mapping")
        rows = cur.fetchall()
        cur.execute("SELECT k,v FROM sp_kv")
        kv = {r["k"]: json.loads(r["v"]) for r in cur.fetchall()}
    conn.close()

    mapping = {"summary": {"rows": len(rows), "source": "mysql",
                           "generated_at": time.strftime("%Y-%m-%d %H:%M:%S")},
               "rows": [{"pdd_goods_id": r["goods_id"], "pdd_title": r["pdd_title"],
                         "pdd_skus": [{"price": float(r["price"] or 0)}] if r["price"] else [],
                         "offer_id": r["offer_id"], "offer_title": r["offer_title"],
                         "offer_price": float(r["price"] or 0), "offer_cost": float(r["cost"] or 0),
                         "offer_stock": r["stock"], "match_type": "mysql", "score": 1} for r in rows]}
    (BASE / "output").mkdir(exist_ok=True)
    MAPPING_FILE.write_text(json.dumps(mapping, ensure_ascii=False, indent=1), encoding="utf-8")
    if "scripts" in kv:
        SCRIPTS_FILE.write_text(json.dumps(kv["scripts"], ensure_ascii=False, indent=2), encoding="utf-8")
    if "auto" in kv:
        AUTO_FILE.write_text(json.dumps(kv["auto"], ensure_ascii=False, indent=2), encoding="utf-8")
    return {"ok": True, "mapping": len(rows), "kv": list(kv)}


def list_aftersale_map(limit: int = 200) -> dict:
    """售后订单映射库：以发货订单号为 key。"""
    conn = connect()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT ship_order_sn,pdd_order_sn,shop_id,order_1688,aftersale_no,"
                        "return_express,refund_amount,status,updated_at FROM sp_aftersale_map "
                        "ORDER BY updated_at DESC LIMIT %s", (int(limit),))
            rows = cur.fetchall()
        out = []
        for r in rows:
            r = dict(r)
            if r.get("refund_amount") is not None:
                r["refund_amount"] = float(r["refund_amount"])
            if r.get("updated_at") is not None:
                r["updated_at"] = str(r["updated_at"])
            out.append(r)
        return {"ok": True, "count": len(out), "rows": out}
    finally:
        conn.close()


def list_orders(platform: str | None = None, limit: int = 200) -> dict:
    conn = connect()
    try:
        with conn.cursor() as cur:
            sql = ("SELECT id,shop_id,platform_code,platform_order_sn,status,platform_status,"
                   "amount,pay_amount,freight,discount,created_at,ship_time "
                   "FROM sp_orders_v3")
            args = []
            if platform:
                sql += " WHERE platform_code=%s"
                args.append(platform)
            sql += " ORDER BY created_at DESC LIMIT %s"
            args.append(int(limit))
            cur.execute(sql, args)
            rows = []
            for r in cur.fetchall():
                r = dict(r)
                for k in ("amount", "pay_amount", "freight", "discount"):
                    if r.get(k) is not None:
                        r[k] = float(r[k])
                for k in ("created_at", "ship_time"):
                    if r.get(k) is not None:
                        r[k] = str(r[k])
                rows.append(r)
        return {"ok": True, "platform": platform or "all", "count": len(rows), "rows": rows}
    finally:
        conn.close()


def list_refunds(limit: int = 200) -> dict:
    conn = connect()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT id,order_id,aftersale_no,type,amount,status,reason,updated_at "
                        "FROM sp_order_refunds ORDER BY updated_at DESC LIMIT %s", (int(limit),))
            rows = []
            for r in cur.fetchall():
                r = dict(r)
                for k in ("amount",):
                    if r.get(k) is not None:
                        r[k] = float(r[k])
                if r.get("updated_at") is not None:
                    r["updated_at"] = str(r["updated_at"])
                rows.append(r)
        return {"ok": True, "count": len(rows), "rows": rows}
    finally:
        conn.close()


def status() -> dict:
    try:
        conn = connect()
        ensure_schema(conn)
        with conn.cursor() as cur:
            counts = {}
            for t in ("sp_shops", "sp_products", "sp_orders", "sp_aftersales", "sp_cs_mapping"):
                cur.execute(f"SELECT COUNT(*) AS n FROM {t}")
                counts[t] = cur.fetchone()["n"]
            cur.execute("SELECT last_sync_at,detail FROM sp_sync_meta WHERE id=1")
            meta = cur.fetchone() or {}
        conn.close()
        return {"ok": True, "configured": True, "connected": True, "counts": counts,
                "last_sync_at": str(meta.get("last_sync_at") or "")}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "configured": bool(load_config()), "connected": False, "error": str(exc)[:300]}
