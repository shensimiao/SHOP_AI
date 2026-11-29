# -*- coding: utf-8 -*-
"""推广费用与 ROI：手工登记广告花费，按店铺/渠道对比收入。"""
from __future__ import annotations

import time
from datetime import datetime, timedelta

import store
import reports

DOC = "ad_spends"
CHANNELS = ["拼多多推广", "全站推广", "多多搜索", "场景推广", "直播推广", "其他"]


def _load():
    doc = store.load_document(DOC, None)
    if not isinstance(doc, dict) or not isinstance(doc.get("items"), list):
        doc = {"items": []}
    return doc


def _save(doc):
    store.save_document(DOC, doc)


def add(data: dict, user: dict | None = None):
    amount = float(data.get("amount") or 0)
    if amount <= 0:
        raise ValueError("花费必须大于 0")
    date = str(data.get("date") or "")[:10]
    if not date:
        date = datetime.now().strftime("%Y-%m-%d")
    doc = _load()
    item = {
        "id": "ad-" + str(int(time.time() * 1000)),
        "date": date,
        "shop": str(data.get("shop") or "未分配店铺"),
        "channel": str(data.get("channel") or "其他"),
        "amount": round(amount, 2),
        "note": str(data.get("note") or ""),
        "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "created_by": (user or {}).get("username", ""),
    }
    doc["items"].append(item)
    _save(doc)
    return item


def delete(sid: str):
    doc = _load()
    doc["items"] = [x for x in doc["items"] if x.get("id") != sid]
    _save(doc)
    return {"deleted": sid}


def summary(days: int = 30):
    days = max(1, min(365, int(days or 30)))
    since = (datetime.now() - timedelta(days=days - 1)).strftime("%Y-%m-%d")
    rows = [x for x in _load()["items"] if str(x.get("date") or "") >= since]
    total = round(sum(float(x.get("amount") or 0) for x in rows), 2)

    report = reports.build(days)
    revenue_by_shop = {s["shop"]: s["revenue"] for s in report.get("shops") or []}
    spend_by_shop = {}
    spend_by_channel = {}
    for x in rows:
        amt = float(x.get("amount") or 0)
        spend_by_shop[x.get("shop") or "未分配店铺"] = spend_by_shop.get(x.get("shop") or "未分配店铺", 0) + amt
        spend_by_channel[x.get("channel") or "其他"] = spend_by_channel.get(x.get("channel") or "其他", 0) + amt

    shops = []
    for name in sorted(set(list(spend_by_shop) + list(revenue_by_shop))):
        spend = round(spend_by_shop.get(name, 0), 2)
        revenue = round(revenue_by_shop.get(name, 0), 2)
        shops.append({"shop": name, "spend": spend, "revenue": revenue,
                      "roi": round(revenue / spend, 2) if spend else None,
                      "acos": round(spend / revenue * 100, 1) if revenue else None})
    channels = [{"channel": k, "spend": round(v, 2)} for k, v in
                sorted(spend_by_channel.items(), key=lambda kv: kv[1], reverse=True)]
    revenue = round(sum(revenue_by_shop.values()), 2)
    return {
        "days": days, "since": since,
        "summary": {
            "spend": total,
            "revenue": revenue,
            "roi": round(revenue / total, 2) if total else None,
            "acos": round(total / revenue * 100, 1) if revenue else None,
            "orders": report.get("summary", {}).get("orders", 0),
        },
        "spends": sorted(rows, key=lambda x: (x.get("date"), x.get("created_at")), reverse=True),
        "shops": shops,
        "channels": channels,
    }
