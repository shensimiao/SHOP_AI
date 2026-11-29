# -*- coding: utf-8 -*-
"""售后工单：在 PDD 售后单上叠加处理状态、负责人和备注。"""
from __future__ import annotations

from datetime import datetime

import store
import sync_engine as engine

DOC = "tickets"
STATUSES = ["待处理", "处理中", "已解决", "已关闭"]


def _now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _load():
    doc = store.load_document(DOC, None)
    if not isinstance(doc, dict) or not isinstance(doc.get("items"), dict):
        doc = {"items": {}}
    return doc


def _default_status(row):
    text = str(row.get("status_text") or row.get("raw_status") or "")
    if "退款成功" in text or "已关闭" in text:
        return "已解决"
    return "待处理"


def list_tickets(keyword: str = "", status: str = ""):
    doc = _load()
    saved = doc["items"]
    rows = engine.query("aftersales", None, None, None, None, 800)
    out = []
    for r in rows:
        key = r.get("key")
        if not key:
            continue
        t = saved.get(key) or {}
        t_status = t.get("status") or _default_status(r)
        if status and t_status != status:
            continue
        if keyword:
            k = keyword.lower()
            text = " ".join(str(r.get(x) or "") for x in ("order_sn", "goods_title", "aftersale_id", "shop_name"))
            if k not in text.lower():
                continue
        out.append({
            "key": key,
            "order_sn": r.get("order_sn"),
            "aftersale_id": r.get("aftersale_id"),
            "shop": r.get("shop_name"),
            "goods": r.get("goods_title") or "",
            "amount": r.get("refund_amount") or 0,
            "status_text": r.get("status_text") or "",
            "created_at": r.get("created_at") or r.get("first_seen") or "",
            "ticket_status": t_status,
            "assignee": t.get("assignee") or "",
            "note": t.get("note") or "",
            "updated_at": t.get("updated_at") or "",
            "updated_by": t.get("updated_by") or "",
        })
    out.sort(key=lambda x: ({"待处理": 0, "处理中": 1, "已解决": 2, "已关闭": 3}.get(x["ticket_status"], 9),
                            x["created_at"]), reverse=False)
    summary = {s: sum(1 for x in out if x["ticket_status"] == s) for s in STATUSES}
    summary["total"] = len(out)
    return {"items": out, "summary": summary}


def upsert(key: str, status: str, assignee: str = "", note: str = "", user: dict | None = None):
    if not key:
        raise ValueError("工单 key 不能为空")
    if status not in STATUSES:
        raise ValueError("工单状态不合法")
    doc = _load()
    item = doc["items"].get(key) or {}
    item.update({
        "status": status,
        "assignee": str(assignee or ""),
        "note": str(note or ""),
        "updated_at": _now(),
        "updated_by": (user or {}).get("username", ""),
    })
    doc["items"][key] = item
    store.save_document(DOC, doc)
    return {"key": key, **item}
