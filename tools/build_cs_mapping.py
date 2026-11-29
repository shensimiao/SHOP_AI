# -*- coding: utf-8 -*-
"""构建客服商品映射表：PDD 商品ID → 1688 offer → 商品资料。

数据源：
  pdd_workbench/data/goods_offer_map.json  PDD goods_id -> 1688 offerId
  data/product_library.json                1688 商品标题/成本/售价/库存
输出：
  output/商品映射表.json
"""
from __future__ import annotations

import json
import time
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
WB = Path(r"C:\Users\z1137\Documents\deepseek-harness\default-workspace\pdd_workbench\data")
OUT = BASE / "output" / "商品映射表.json"

goods_map = json.loads((WB / "goods_offer_map.json").read_text(encoding="utf-8"))
lib = json.loads((BASE / "data" / "product_library.json").read_text(encoding="utf-8"))
items = lib["items"] if isinstance(lib, dict) else lib
by_offer = {}
for x in items:
    offer = str((x.get("source") or {}).get("offerId") or "")
    if offer:
        by_offer[offer] = x

rows = []
for gid, offer in goods_map.items():
    p = by_offer.get(str(offer))
    if not p:
        continue
    price = float(p.get("price") or 0)
    rows.append({
        "pdd_goods_id": str(gid),
        "pdd_title": p.get("title") or "",
        "pdd_skus": [{"price": price}] if price else [],
        "offer_id": str(offer),
        "offer_title": p.get("title") or "",
        "offer_cost": float(p.get("cost") or 0),
        "offer_price": price,
        "offer_stock": p.get("stock") or 0,
        "category": p.get("category") or "",
        "match_type": "goods_offer_map",
        "score": 1,
    })

payload = {
    "summary": {
        "rows": len(rows),
        "source": "goods_offer_map + product_library",
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    },
    "rows": rows,
}
OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
print(json.dumps({"ok": True, "rows": len(rows), "out": str(OUT)}, ensure_ascii=False))
