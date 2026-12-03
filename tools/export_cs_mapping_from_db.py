# -*- coding: utf-8 -*-
"""从 MySQL 生成客服用的商品映射表（PDD 商品 → 1688 货源）。

VM 里的客服插件不再访问 1688 页面，直接读这份映射。
"""
from __future__ import annotations

import json
import shutil
import sys
from datetime import datetime
from pathlib import Path

import pymysql

BASE = Path(__file__).resolve().parent.parent
OUT = BASE / "output" / "商品映射表.json"
SYNC = Path(r"C:\vm-share\sync\product_map.json")
SHARE = Path(r"C:\vm-share\cs_bundle\商品映射表.json")

DB = dict(host="127.0.0.1", user="root", password="shensimiao", database="shoppulse", charset="utf8mb4")

SQL = """
SELECT COALESCE(NULLIF(l.platform_item_id,''), REPLACE(p.id,'p-','')) AS goods_id,
       COALESCE(NULLIF(l.title,''), p.title) AS pdd_title,
       l.price AS price,
       p.offer_id AS offer_id,
       p.title AS offer_title,
       p.cost AS cost,
       p.category AS category,
       l.stock AS stock,
       l.shop_id AS shop_id
FROM sp_listings l
JOIN sp_products_v3 p ON p.id = l.product_id
WHERE p.offer_id IS NOT NULL AND p.offer_id <> ''
"""


def main() -> int:
    c = pymysql.connect(**DB)
    cur = c.cursor(pymysql.cursors.DictCursor)
    cur.execute(SQL)
    rows = cur.fetchall()
    c.close()

    out: dict[str, dict] = {}
    for r in rows:
        gid = str(r["goods_id"])
        price = float(r["price"] or 0)
        cost = float(r["cost"] or 0)
        out[gid] = {
            "pdd_goods_id": gid,
            "pdd_title": r["pdd_title"],
            "pdd_skus": [{"price": price}],
            "offer_id": str(r["offer_id"]),
            "offer_title": r["offer_title"],
            "offer_cost": cost,
            "offer_price": price,
            "offer_stock": int(r["stock"] or 0),
            "category": r["category"] or "",
            "match_type": "db",
            "score": 1 if cost else 0.8,
        }

    doc = {
        "summary": {
            "rows": len(out),
            "source": "mysql:sp_listings+sp_products_v3",
            "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        },
        "rows": list(out.values()),
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    print({"rows": len(out), "out": str(OUT)})

    for dst in (SYNC, SHARE):
        try:
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(OUT, dst)
            print("copied ->", dst)
        except Exception as exc:  # noqa: BLE001
            print("copy failed", dst, exc)
    return 0


if __name__ == "__main__":
    sys.exit(main())
