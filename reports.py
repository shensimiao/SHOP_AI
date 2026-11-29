# -*- coding: utf-8 -*-
"""经营报表：按订单/售后退款/商品成本估算收入、成本、费用与利润。"""
from __future__ import annotations

from datetime import datetime, timedelta
from collections import defaultdict

import sync_engine as engine

FREIGHT_PER_ORDER = 3.5
PLATFORM_FEE_RATE = 0.006
FALLBACK_COST_RATE = 0.38


def _norm(s: str) -> str:
    return "".join(ch for ch in (s or "") if ch.isalnum())


def _build_cost_index(products):
    idx = []
    for p in products:
        title = _norm(p.get("title"))
        cost = p.get("cost")
        if title and cost:
            idx.append((title, float(cost), p))
    idx.sort(key=lambda x: len(x[0]), reverse=True)
    return idx


def _match_cost(title, idx):
    t = _norm(title)
    if not t:
        return None, None
    for name, cost, p in idx:
        if name and (name in t or t in name):
            return cost, p
    return None, None


def build(days: int = 30) -> dict:
    days = max(1, min(365, int(days or 30)))
    since = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d")
    store = engine.load_store("orders")
    products = engine.load_product_library()
    idx = _build_cost_index(products)

    summary = {"orders": 0, "revenue": 0.0, "refund": 0.0, "net": 0.0,
               "cost": 0.0, "freight": 0.0, "fee": 0.0, "profit": 0.0}
    by_day = defaultdict(lambda: {"revenue": 0.0, "net": 0.0, "profit": 0.0, "orders": 0})
    by_shop = defaultdict(lambda: {"orders": 0, "revenue": 0.0, "refund": 0.0,
                                   "cost": 0.0, "profit": 0.0})
    by_product = defaultdict(lambda: {"qty": 0, "revenue": 0.0, "cost": 0.0, "profit": 0.0})

    for o in (store.get("items") or {}).values():
        created = str(o.get("created_at") or o.get("paid_at") or "")
        day = created[:10]
        if not day or day < since:
            continue
        amount = float(o.get("amount") or 0)
        status = str(o.get("status_text") or o.get("status") or "")
        refunded = ("退款" in status) or (o.get("status") == "closed")
        refund = amount if refunded else 0.0
        net = 0.0 if refunded else amount
        title = o.get("goods_title") or ""
        cost, _p = _match_cost(title, idx)
        qty = int(o.get("goods_count") or 1)
        if cost is None:
            cost = amount * FALLBACK_COST_RATE
        cost_total = cost * max(1, qty)
        freight = 0.0 if refunded else FREIGHT_PER_ORDER
        fee = round(net * PLATFORM_FEE_RATE, 2)
        profit = net - cost_total - freight - fee

        summary["orders"] += 1
        summary["revenue"] += amount
        summary["refund"] += refund
        summary["net"] += net
        summary["cost"] += cost_total
        summary["freight"] += freight
        summary["fee"] += fee
        summary["profit"] += profit

        d = by_day[day]
        d["orders"] += 1
        d["revenue"] += amount
        d["net"] += net
        d["profit"] += profit

        shop = o.get("shop_name") or "未分配店铺"
        s = by_shop[shop]
        s["orders"] += 1
        s["revenue"] += amount
        s["refund"] += refund
        s["cost"] += cost_total
        s["profit"] += profit

        key = title[:40] or "未命名商品"
        pr = by_product[key]
        pr["qty"] += qty
        pr["revenue"] += amount
        pr["cost"] += cost_total
        pr["profit"] += profit

    def r(x):
        return round(float(x), 2)

    series = []
    for i in range(days):
        day = (datetime.now() - timedelta(days=days - 1 - i)).strftime("%Y-%m-%d")
        v = by_day.get(day, {})
        series.append({"date": day, "revenue": r(v.get("revenue", 0)),
                       "net": r(v.get("net", 0)), "profit": r(v.get("profit", 0)),
                       "orders": v.get("orders", 0)})

    shops = sorted(({"shop": k, "orders": v["orders"], "revenue": r(v["revenue"]),
                     "refund": r(v["refund"]), "cost": r(v["cost"]), "profit": r(v["profit"])}
                    for k, v in by_shop.items()), key=lambda x: x["revenue"], reverse=True)
    products_top = sorted(({"title": k, "qty": v["qty"], "revenue": r(v["revenue"]),
                            "cost": r(v["cost"]), "profit": r(v["profit"])}
                           for k, v in by_product.items()), key=lambda x: x["revenue"], reverse=True)[:15]
    stock_alerts = sorted(({"title": p.get("title"), "stock": p.get("stock", 0),
                            "price": p.get("price"), "shopIds": p.get("shopIds") or []}
                           for p in products if int(p.get("stock") or 0) <= 20),
                          key=lambda x: x["stock"])[:20]

    summary = {k: (r(v) if isinstance(v, float) else v) for k, v in summary.items()}
    summary["margin"] = round(summary["profit"] / summary["net"] * 100, 1) if summary["net"] else 0.0
    return {"days": days, "since": since, "summary": summary, "series": series,
            "shops": shops, "products": products_top, "stock_alerts": stock_alerts}
