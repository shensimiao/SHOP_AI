# -*- coding: utf-8 -*-
"""供应商与采购单：采购下单、在途、入库（自动加库存）。"""
from __future__ import annotations

import random
import time
from datetime import datetime

import store
import inventory
import sync_engine as engine

SUPPLIERS = "suppliers"
PURCHASES = "purchases"
STATUSES = ["待下单", "已下单", "在途", "已入库", "已取消"]


def _now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _load(name):
    doc = store.load_document(name, None)
    if not isinstance(doc, dict) or not isinstance(doc.get("items"), list):
        doc = {"items": []}
    return doc


def _save(name, doc):
    store.save_document(name, doc)


def list_suppliers():
    return _load(SUPPLIERS)["items"]


def save_supplier(data: dict):
    name = str(data.get("name") or "").strip()
    if not name:
        raise ValueError("供应商名称必填")
    doc = _load(SUPPLIERS)
    sid = str(data.get("id") or "")
    item = {
        "id": sid or ("sup-" + str(int(time.time() * 1000))),
        "name": name,
        "contact": str(data.get("contact") or ""),
        "phone": str(data.get("phone") or ""),
        "platform": str(data.get("platform") or "1688"),
        "url": str(data.get("url") or ""),
        "note": str(data.get("note") or ""),
        "created_at": _now(),
    }
    for i, s in enumerate(doc["items"]):
        if s.get("id") == item["id"]:
            item["created_at"] = s.get("created_at") or item["created_at"]
            doc["items"][i] = item
            break
    else:
        doc["items"].append(item)
    _save(SUPPLIERS, doc)
    return item


def delete_supplier(sid: str):
    doc = _load(SUPPLIERS)
    doc["items"] = [s for s in doc["items"] if s.get("id") != sid]
    _save(SUPPLIERS, doc)
    return {"deleted": sid}


def list_purchases():
    return _load(PURCHASES)["items"]


def create_purchase(data: dict, user: dict | None = None):
    items = data.get("items") or []
    if not isinstance(items, list) or not items:
        raise ValueError("至少添加一个采购商品")
    clean = []
    for it in items:
        pid = str(it.get("product_id") or "")
        qty = int(it.get("qty") or 0)
        if not pid or qty <= 0:
            continue
        clean.append({"product_id": pid, "title": it.get("title") or "",
                      "qty": qty, "cost": float(it.get("cost") or 0)})
    if not clean:
        raise ValueError("采购商品数量必须大于 0")
    supplier = str(data.get("supplier_name") or "").strip() or "未指定供应商"
    doc = _load(PURCHASES)
    no = "PO-%s-%04d" % (datetime.now().strftime("%Y%m%d"), random.randint(1, 9999))
    item = {
        "id": "po-" + str(int(time.time() * 1000)),
        "no": no,
        "supplier_id": str(data.get("supplier_id") or ""),
        "supplier_name": supplier,
        "items": clean,
        "status": "待下单",
        "tracking": "",
        "note": str(data.get("note") or ""),
        "created_at": _now(),
        "created_by": (user or {}).get("username", ""),
        "received_at": "",
    }
    doc["items"].append(item)
    _save(PURCHASES, doc)
    return item


def set_status(pid: str, status: str, tracking: str = "", user: dict | None = None):
    if status not in STATUSES:
        raise ValueError("状态不合法")
    doc = _load(PURCHASES)
    target = next((x for x in doc["items"] if x.get("id") == pid), None)
    if not target:
        raise ValueError("采购单不存在")
    if status == "已入库" and target.get("status") != "已入库":
        for it in target.get("items") or []:
            try:
                inventory.adjust(it.get("product_id"), int(it.get("qty") or 0),
                                 "采购入库 %s" % target.get("no"), user)
            except ValueError:
                continue
        target["received_at"] = _now()
    target["status"] = status
    if tracking:
        target["tracking"] = tracking
    _save(PURCHASES, doc)
    return target


def delete_purchase(pid: str):
    doc = _load(PURCHASES)
    doc["items"] = [x for x in doc["items"] if x.get("id") != pid]
    _save(PURCHASES, doc)
    return {"deleted": pid}
