# -*- coding: utf-8 -*-
"""库存管理与出入库流水。"""
from __future__ import annotations

from datetime import datetime

import store
import sync_engine as engine

LOG_DOC = "stock_logs"


def _now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def list_items(keyword: str = "", low_only: bool = False, threshold: int = 20):
    items = []
    for p in engine.load_product_library():
        stock = int(p.get("stock") or 0)
        if low_only and stock > threshold:
            continue
        if keyword:
            k = keyword.lower()
            if k not in str(p.get("title") or "").lower() and k not in str(p.get("id") or "").lower():
                continue
        items.append({
            "id": p.get("id"), "title": p.get("title"), "category": p.get("category"),
            "cost": p.get("cost"), "price": p.get("price"), "stock": stock,
            "status": p.get("status"), "shopIds": p.get("shopIds") or [],
            "updatedAt": p.get("updatedAt") or "",
        })
    items.sort(key=lambda x: (x["stock"], x["title"] or ""))
    return items


def adjust(product_id: str, delta: int, reason: str = "", user: dict | None = None):
    delta = int(delta)
    if delta == 0:
        raise ValueError("调整数量不能为 0")
    products = engine.load_product_library()
    target = next((p for p in products if p.get("id") == product_id), None)
    if not target:
        raise ValueError("商品不存在")
    before = int(target.get("stock") or 0)
    after = before + delta
    if after < 0:
        raise ValueError("库存不能小于 0（当前 %d）" % before)
    target["stock"] = after
    target["updatedAt"] = datetime.now().isoformat(timespec="seconds")
    engine.save_product_library(products)

    doc = store.load_document(LOG_DOC, None)
    if not isinstance(doc, dict) or not isinstance(doc.get("items"), list):
        doc = {"items": []}
    doc["items"].append({
        "at": _now(), "product_id": product_id, "title": target.get("title"),
        "before": before, "delta": delta, "after": after,
        "reason": str(reason or "")[:100],
        "user": (user or {}).get("username", ""),
    })
    doc["items"] = doc["items"][-1000:]
    store.save_document(LOG_DOC, doc)
    return {"product": {"id": product_id, "stock": after}, "before": before, "after": after}


def logs(limit: int = 100):
    doc = store.load_document(LOG_DOC, {"items": []}) or {"items": []}
    return (doc.get("items") or [])[-int(limit):][::-1]
