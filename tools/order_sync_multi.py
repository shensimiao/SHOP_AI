# -*- coding: utf-8 -*-
"""多平台订单统一入仓：把各平台订单 JSON 归一化写入 sp_orders_v3 / items / logistics。

用法：
    python tools\order_sync_multi.py --platform douyin --file orders.json [--dry-run]
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime

import pymysql

DB = dict(host="127.0.0.1", user="root", password="shensimiao", database="shoppulse", charset="utf8mb4")
PLATFORMS = ("pdd", "douyin", "taobao", "shopee")


def _dt(v):
    if not v:
        return None
    s = str(v).replace("T", " ")[:19]
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            continue
    return None


def normalize(platform: str, row: dict, shop_id: str) -> dict:
    if platform not in PLATFORMS:
        raise ValueError("unsupported platform: " + platform)
    return {
        "id": f"{shop_id}:{row.get('order_sn')}",
        "shop_id": shop_id,
        "platform_code": platform,
        "platform_order_sn": str(row.get("order_sn") or ""),
        "status": row.get("status") or "unknown",
        "platform_status": row.get("platform_status") or row.get("status") or "",
        "amount": row.get("amount") or 0,
        "pay_amount": row.get("pay_amount") or row.get("amount") or 0,
        "freight": row.get("freight") or 0,
        "discount": row.get("discount") or 0,
        "currency": row.get("currency") or ("CNY" if platform != "shopee" else "SGD"),
        "buyer_id": row.get("buyer_id"),
        "receiver_name": row.get("receiver_name"),
        "receiver_phone": row.get("receiver_phone"),
        "receiver_address": row.get("receiver_address"),
        "created_at": _dt(row.get("created_at")),
        "pay_time": _dt(row.get("pay_time")),
        "ship_time": _dt(row.get("ship_time")),
        "source": row.get("source") or platform,
        "raw": json.dumps(row, ensure_ascii=False),
    }


def upsert(platform: str, rows: list[dict], dry_run: bool = False) -> dict:
    c = pymysql.connect(**DB, autocommit=True)
    cur = c.cursor()
    n = 0
    for row in rows:
        shop_id = str(row.get("shop_id") or "")
        if not shop_id:
            continue
        rec = normalize(platform, row, shop_id)
        n += 1
        if dry_run:
            continue
        cur.execute("""INSERT INTO sp_orders_v3
            (id,shop_id,platform_code,platform_order_sn,status,platform_status,amount,pay_amount,
             freight,discount,currency,buyer_id,receiver_name,receiver_phone,receiver_address,
             created_at,pay_time,ship_time,source,raw)
            VALUES(%(id)s,%(shop_id)s,%(platform_code)s,%(platform_order_sn)s,%(status)s,%(platform_status)s,
             %(amount)s,%(pay_amount)s,%(freight)s,%(discount)s,%(currency)s,%(buyer_id)s,%(receiver_name)s,
             %(receiver_phone)s,%(receiver_address)s,%(created_at)s,%(pay_time)s,%(ship_time)s,%(source)s,%(raw)s)
            ON DUPLICATE KEY UPDATE status=VALUES(status),platform_status=VALUES(platform_status),
             amount=VALUES(amount),pay_amount=VALUES(pay_amount),ship_time=VALUES(ship_time),raw=VALUES(raw)""", rec)
        for it in row.get("items") or []:
            cur.execute("""INSERT INTO sp_order_items(order_id,title,qty,price,sku_code,platform_item_id,refund_status)
                VALUES(%s,%s,%s,%s,%s,%s,%s)""",
                        (rec["id"], it.get("title"), it.get("qty") or 1,
                         it.get("price") or 0, it.get("sku_code"), it.get("platform_item_id"), it.get("refund_status")))
        lg = row.get("logistics") or {}
        if lg.get("tracking_no"):
            cur.execute("""INSERT INTO sp_order_logistics(order_id,shop_id,express_company,tracking_no,status,shipped_at,updated_at)
                VALUES(%s,%s,%s,%s,%s,%s,NOW())""",
                        (rec["id"], shop_id, lg.get("express_company"), lg.get("tracking_no"),
                         lg.get("status") or "shipped", _dt(lg.get("shipped_at"))))
    c.close()
    return {"platform": platform, "rows": n, "dry_run": dry_run}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--platform", required=True, choices=PLATFORMS)
    ap.add_argument("--file", required=True)
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    rows = json.load(open(a.file, encoding="utf-8-sig"))
    if isinstance(rows, dict):
        rows = rows.get("orders") or []
    print(upsert(a.platform, rows, dry_run=a.dry_run))
    return 0


if __name__ == "__main__":
    sys.exit(main())
