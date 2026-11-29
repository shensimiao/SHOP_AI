"""SQLite 数据层：所有抓取结果落库，支持增量与对账。

表：
  offers        1688 商品（选品库）
  supp_orders   1688 采购/退款单
  pdd_aftersale 拼多多售后单
  pdd_orders    拼多多订单
  drafts        铺货草稿
  actions       所有提交类动作的审计日志
  meta          kv：cookie 时间戳、上次同步等
"""
from __future__ import annotations

import json
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterable

from . import config

DB_FILE = config.DATA / "workbench.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
  k TEXT PRIMARY KEY,
  v TEXT,
  updated_at REAL
);

CREATE TABLE IF NOT EXISTS offers (
  offer_id      TEXT PRIMARY KEY,
  title         TEXT,
  supplier      TEXT,
  seller_login  TEXT,
  member_id     TEXT,
  price_min     REAL,
  price_max     REAL,
  unit          TEXT,
  sold_count    INTEGER,
  sold_text     TEXT,
  category_id   TEXT,
  image_url     TEXT,
  sku_json      TEXT,
  freight       REAL,
  raw_json      TEXT,
  score         REAL,
  score_detail  TEXT,
  collected_at  REAL
);

CREATE TABLE IF NOT EXISTS supp_orders (
  order_id      TEXT PRIMARY KEY,
  offer_id      TEXT,
  title         TEXT,
  amount        REAL,
  status        TEXT,
  refund_amount REAL,
  tracking_no   TEXT,
  buyer_nick    TEXT,
  seller        TEXT,
  as_type       TEXT,
  created_at    TEXT,
  raw_json      TEXT,
  synced_at     REAL
);

CREATE TABLE IF NOT EXISTS pdd_aftersale (
  aftersale_no  TEXT PRIMARY KEY,
  sys_order_no  TEXT,
  pdd_order_no  TEXT,
  refund_amount REAL,
  paid_amount   REAL,
  as_type       TEXT,
  as_status     TEXT,
  goods_status  TEXT,
  ship_express  TEXT,
  return_express TEXT,
  sku           TEXT,
  raw_json      TEXT,
  synced_at     REAL
);

CREATE TABLE IF NOT EXISTS erp_aftersale (
  aftersale_no    TEXT PRIMARY KEY,
  as_status       TEXT,
  platform_status TEXT,
  as_type         TEXT,
  goods_status    TEXT,
  intercept_status TEXT,
  pdd_order_no    TEXT,
  order_1688      TEXT,
  reason          TEXT,
  desc            TEXT,
  seller_memo     TEXT,
  shop            TEXT,
  goods_name      TEXT,
  sku             TEXT,
  express_co      TEXT,
  tracking_no     TEXT,
  ship_time       TEXT,
  apply_time      TEXT,
  refund_amount   REAL,
  qty             REAL,
  imported_at     REAL
);

CREATE TABLE IF NOT EXISTS pdd_orders (
  order_no      TEXT PRIMARY KEY,
  goods_name    TEXT,
  amount        REAL,
  qty           INTEGER,
  status        TEXT,
  ship_time     TEXT,
  tracking_no   TEXT,
  express_co    TEXT,
  receiver      TEXT,
  refund_amount REAL,
  as_status     TEXT,
  raw_json      TEXT,
  synced_at     REAL
);

CREATE TABLE IF NOT EXISTS drafts (
  draft_id      TEXT PRIMARY KEY,
  offer_id      TEXT,
  title         TEXT,
  sell_price    REAL,
  cost          REAL,
  freight       REAL,
  stock         INTEGER,
  images        TEXT,
  sku_json      TEXT,
  status        TEXT,
  created_at    REAL
);

CREATE TABLE IF NOT EXISTS actions (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  kind          TEXT,
  target        TEXT,
  amount        REAL,
  result        TEXT,
  detail        TEXT,
  created_at    REAL
);

CREATE INDEX IF NOT EXISTS idx_as_status ON pdd_aftersale(as_status);
CREATE INDEX IF NOT EXISTS idx_as_sys ON pdd_aftersale(sys_order_no);
CREATE INDEX IF NOT EXISTS idx_off_score ON offers(score DESC);
"""


@contextmanager
def conn():
    c = sqlite3.connect(DB_FILE, timeout=30)
    c.row_factory = sqlite3.Row
    try:
        yield c
        c.commit()
    finally:
        c.close()


def init() -> None:
    with conn() as c:
        c.executescript(SCHEMA)
        _migrate(c)


def _migrate(c) -> None:
    """老库补列（SQLite 不支持 ADD COLUMN IF NOT EXISTS）。"""
    want = {
        "supp_orders": [("seller", "TEXT"), ("as_type", "TEXT")],
        "pdd_aftersale": [("sku", "TEXT")],
        "pdd_orders": [("tracking_no", "TEXT"), ("express_co", "TEXT"),
                       ("receiver", "TEXT"), ("refund_amount", "REAL"),
                       ("as_status", "TEXT")],
    }
    for table, cols in want.items():
        try:
            have = {r[1] for r in c.execute(f"PRAGMA table_info({table})")}
        except Exception:
            continue
        for name, typ in cols:
            if name not in have:
                try:
                    c.execute(f"ALTER TABLE {table} ADD COLUMN {name} {typ}")
                except Exception:
                    pass


# ---------------------------------------------------------------- meta

def set_meta(k: str, v: Any) -> None:
    with conn() as c:
        c.execute("INSERT INTO meta(k,v,updated_at) VALUES(?,?,?) "
                  "ON CONFLICT(k) DO UPDATE SET v=excluded.v, updated_at=excluded.updated_at",
                  (k, json.dumps(v, ensure_ascii=False), time.time()))


def get_meta(k: str, default=None):
    with conn() as c:
        row = c.execute("SELECT v FROM meta WHERE k=?", (k,)).fetchone()
    if not row:
        return default
    try:
        return json.loads(row["v"])
    except (json.JSONDecodeError, TypeError):
        return default


# ---------------------------------------------------------------- upsert

def upsert_offer(d: dict) -> None:
    cols = ["offer_id", "title", "supplier", "seller_login", "member_id",
            "price_min", "price_max", "unit", "sold_count", "sold_text",
            "category_id", "image_url", "sku_json", "freight", "raw_json",
            "score", "score_detail", "collected_at"]
    row = {k: d.get(k) for k in cols}
    for jk in ("sku_json", "raw_json", "score_detail"):
        if row[jk] is not None and not isinstance(row[jk], str):
            row[jk] = json.dumps(row[jk], ensure_ascii=False)
    row["collected_at"] = row["collected_at"] or time.time()
    with conn() as c:
        c.execute(
            f"INSERT INTO offers({','.join(cols)}) VALUES({','.join('?' * len(cols))}) "
            f"ON CONFLICT(offer_id) DO UPDATE SET "
            + ",".join(f"{k}=excluded.{k}" for k in cols if k != "offer_id"),
            [row[k] for k in cols])


def upsert_aftersale(rows: Iterable[dict]) -> int:
    n = 0
    now = time.time()
    with conn() as c:
        for d in rows:
            c.execute(
                "INSERT INTO pdd_aftersale(aftersale_no,sys_order_no,pdd_order_no,"
                "refund_amount,paid_amount,as_type,as_status,goods_status,"
                "ship_express,return_express,sku,raw_json,synced_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(aftersale_no) DO UPDATE SET "
                "sys_order_no=excluded.sys_order_no, refund_amount=excluded.refund_amount,"
                "paid_amount=excluded.paid_amount, as_type=excluded.as_type,"
                "as_status=excluded.as_status, goods_status=excluded.goods_status,"
                "ship_express=excluded.ship_express, return_express=excluded.return_express,"
                "sku=excluded.sku, raw_json=excluded.raw_json, synced_at=excluded.synced_at",
                (d.get("aftersale_no"), d.get("sys_order_no"), d.get("pdd_order_no"),
                 d.get("refund_amount"), d.get("paid_amount"), d.get("as_type"),
                 d.get("as_status"), d.get("goods_status"), d.get("ship_express"),
                 d.get("return_express"), d.get("sku"),
                 json.dumps(d, ensure_ascii=False), now))
            n += 1
    return n


def upsert_supp_order(rows: Iterable[dict]) -> int:
    n = 0
    now = time.time()
    with conn() as c:
        for d in rows:
            # 注意：冲突时要把「补全字段」也更新掉。
            # 先由 DOM 抓取插入的行往往只有单号，后续导入表格才有金额/快递，
            # 只更新部分列会把新数据丢掉。
            c.execute(
                "INSERT INTO supp_orders(order_id,offer_id,title,amount,status,"
                "refund_amount,tracking_no,buyer_nick,seller,as_type,created_at,"
                "raw_json,synced_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(order_id) DO UPDATE SET "
                "offer_id=COALESCE(excluded.offer_id, supp_orders.offer_id),"
                "title=CASE WHEN excluded.title<>'' THEN excluded.title "
                "           ELSE supp_orders.title END,"
                "amount=COALESCE(excluded.amount, supp_orders.amount),"
                "status=CASE WHEN excluded.status<>'' THEN excluded.status "
                "            ELSE supp_orders.status END,"
                "refund_amount=COALESCE(excluded.refund_amount, supp_orders.refund_amount),"
                "tracking_no=CASE WHEN excluded.tracking_no<>'' THEN excluded.tracking_no "
                "                 ELSE supp_orders.tracking_no END,"
                "buyer_nick=CASE WHEN excluded.buyer_nick<>'' THEN excluded.buyer_nick "
                "                ELSE supp_orders.buyer_nick END,"
                "seller=CASE WHEN excluded.seller<>'' THEN excluded.seller "
                "            ELSE supp_orders.seller END,"
                "as_type=CASE WHEN excluded.as_type<>'' THEN excluded.as_type "
                "             ELSE supp_orders.as_type END,"
                "created_at=CASE WHEN excluded.created_at<>'' THEN excluded.created_at "
                "                ELSE supp_orders.created_at END,"
                "raw_json=excluded.raw_json, synced_at=excluded.synced_at",
                (d.get("order_id"), d.get("offer_id"), d.get("title") or "",
                 d.get("amount"), d.get("status") or "", d.get("refund_amount"),
                 d.get("tracking_no") or "", d.get("buyer_nick") or "",
                 d.get("seller") or "", d.get("as_type") or "",
                 d.get("created_at") or "",
                 json.dumps(d, ensure_ascii=False), now))
            n += 1
    return n


def _safe(v):
    """去掉 JSON 里的孤立代理字符（emoji 被截断时会产生），否则 sqlite 写入报错。"""
    if not isinstance(v, str):
        return v
    try:
        return v.encode("utf-8", "replace").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return v.encode("ascii", "replace").decode("ascii")


def upsert_erp_aftersale(rows: Iterable[dict]) -> int:
    n = 0
    now = time.time()
    with conn() as c:
        for d in rows:
            no = _safe(d.get("aftersale_no"))
            if not no:
                continue
            c.execute(
                "INSERT INTO erp_aftersale(aftersale_no,as_status,platform_status,"
                "as_type,goods_status,intercept_status,pdd_order_no,order_1688,"
                "reason,desc,seller_memo,shop,goods_name,sku,express_co,"
                "tracking_no,ship_time,apply_time,refund_amount,qty,imported_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(aftersale_no) DO UPDATE SET "
                "as_status=excluded.as_status, platform_status=excluded.platform_status,"
                "goods_status=excluded.goods_status, tracking_no=excluded.tracking_no,"
                "order_1688=excluded.order_1688, refund_amount=excluded.refund_amount,"
                "imported_at=excluded.imported_at",
                (no, _safe(d.get("as_status")), _safe(d.get("platform_status")),
                 _safe(d.get("as_type")), _safe(d.get("goods_status")),
                 _safe(d.get("intercept_status")), _safe(d.get("pdd_order_no")),
                 _safe(d.get("order_1688")), _safe(d.get("reason")),
                 _safe(d.get("desc")), _safe(d.get("seller_memo")),
                 _safe(d.get("shop")), _safe(d.get("goods_name")),
                 _safe(d.get("sku")), _safe(d.get("express_co")),
                 _safe(d.get("tracking_no")), _safe(d.get("ship_time")),
                 _safe(d.get("apply_time")), d.get("refund_amount"),
                 d.get("qty"), now))
            n += 1
    return n


def upsert_pdd_order(rows: Iterable[dict]) -> int:
    n = 0
    now = time.time()
    with conn() as c:
        for d in rows:
            oid = d.get("order_no")
            if not oid:
                continue
            c.execute(
                "INSERT INTO pdd_orders(order_no,goods_name,amount,qty,status,"
                "ship_time,tracking_no,express_co,receiver,refund_amount,"
                "as_status,raw_json,synced_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(order_no) DO UPDATE SET "
                "goods_name=COALESCE(excluded.goods_name, pdd_orders.goods_name),"
                "amount=COALESCE(excluded.amount, pdd_orders.amount),"
                "status=COALESCE(excluded.status, pdd_orders.status),"
                "ship_time=COALESCE(excluded.ship_time, pdd_orders.ship_time),"
                "tracking_no=CASE WHEN excluded.tracking_no<>'' "
                "  THEN excluded.tracking_no ELSE pdd_orders.tracking_no END,"
                "express_co=CASE WHEN excluded.express_co<>'' "
                "  THEN excluded.express_co ELSE pdd_orders.express_co END,"
                "receiver=CASE WHEN excluded.receiver<>'' "
                "  THEN excluded.receiver ELSE pdd_orders.receiver END,"
                "refund_amount=COALESCE(excluded.refund_amount, pdd_orders.refund_amount),"
                "as_status=CASE WHEN excluded.as_status<>'' "
                "  THEN excluded.as_status ELSE pdd_orders.as_status END,"
                "raw_json=excluded.raw_json, synced_at=excluded.synced_at",
                (_safe(oid), _safe(d.get("goods_name") or ""), d.get("amount"),
                 d.get("qty"), _safe(d.get("status") or ""),
                 _safe(d.get("ship_time") or ""),
                 _safe(d.get("tracking_no") or ""),
                 _safe(d.get("express_co") or ""),
                 _safe(d.get("receiver") or ""), d.get("refund_amount"),
                 _safe(d.get("as_status") or ""),
                 json.dumps(d, ensure_ascii=True, default=str), now))
            n += 1
    return n


def upsert_draft(d: dict) -> None:
    with conn() as c:
        c.execute(
            "INSERT INTO drafts(draft_id,offer_id,title,sell_price,cost,freight,"
            "stock,images,sku_json,status,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(draft_id) DO UPDATE SET sell_price=excluded.sell_price,"
            "title=excluded.title, status=excluded.status",
            (d["draft_id"], d.get("offer_id"), d.get("title"), d.get("sell_price"),
             d.get("cost"), d.get("freight"), d.get("stock"),
             json.dumps(d.get("images") or [], ensure_ascii=False),
             json.dumps(d.get("sku") or [], ensure_ascii=False),
             d.get("status", "draft"), time.time()))


def log_action(kind: str, target: str, amount: float | None,
               result: str, detail: str = "") -> None:
    with conn() as c:
        c.execute("INSERT INTO actions(kind,target,amount,result,detail,created_at) "
                  "VALUES(?,?,?,?,?,?)",
                  (kind, target, amount, result, detail, time.time()))


# ---------------------------------------------------------------- 查询

def rows(sql: str, args: tuple = ()) -> list[dict]:
    with conn() as c:
        return [dict(r) for r in c.execute(sql, args).fetchall()]


def one(sql: str, args: tuple = ()) -> dict | None:
    r = rows(sql, args)
    return r[0] if r else None


def today_refund_total() -> tuple[float, int]:
    import datetime as _dt
    start = _dt.datetime.now().replace(hour=0, minute=0, second=0,
                                       microsecond=0).timestamp()
    r = one("SELECT COALESCE(SUM(amount),0) s, COUNT(*) n FROM actions "
            "WHERE kind='auto_refund' AND result='ok' AND created_at>=?", (start,))
    return (r["s"] or 0.0, r["n"] or 0) if r else (0.0, 0)
