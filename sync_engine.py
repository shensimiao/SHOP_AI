# -*- coding: utf-8 -*-
"""店脉同步引擎：拼多多 / 抖店 订单与售后拉取、落盘、模拟数据。

纯标准库实现，不依赖第三方包。
真实接口需要平台开放平台的自建应用凭证与店铺授权 access_token。
"""
import hashlib
import hmac
import base64
import csv
import io
import json
import os
import store
import random
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from collections import Counter
from datetime import datetime, timedelta

try:
    from openpyxl import load_workbook
    HAS_OPENPYXL = True
except Exception:  # noqa: BLE001
    HAS_OPENPYXL = False

ROOT = os.environ.get("SHOPPULSE_ROOT") or os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(ROOT, "data")
CONFIG_FILE = os.path.join(DATA_DIR, "accounts.json")
ORDERS_FILE = os.path.join(DATA_DIR, "orders.json")
AFTERSALES_FILE = os.path.join(DATA_DIR, "aftersales.json")

LOCK = threading.RLock()
HTTP_TIMEOUT = 15

PLATFORM_NAMES = {"pdd": "拼多多", "taobao": "淘宝", "douyin": "抖店"}


class SyncError(Exception):
    pass


# ---------------------------------------------------------------- storage
def _ensure():
    os.makedirs(DATA_DIR, exist_ok=True)


def _read(path, default):
    key = store.document_for_path(path)
    if key:
        value = store.load_document(key, None)
        if value is not None:
            return value
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _write(path, obj):
    _ensure()
    key = store.document_for_path(path)
    if key:
        store.save_document(key, obj)
        return
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def now_text():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def load_config():
    cfg = _read(CONFIG_FILE, None)
    if not isinstance(cfg, dict):
        cfg = {}
    cfg.setdefault("accounts", [])
    cfg.setdefault("auto_sync_minutes", 0)
    return cfg


def save_config(cfg):
    _write(CONFIG_FILE, cfg)


def load_store(kind):
    path = ORDERS_FILE if kind == "orders" else AFTERSALES_FILE
    data = _read(path, None)
    if not isinstance(data, dict) or not isinstance(data.get("items"), dict):
        data = {"items": {}, "updated_at": ""}
    return data


def save_store(kind, data):
    data["updated_at"] = now_text()
    _write(ORDERS_FILE if kind == "orders" else AFTERSALES_FILE, data)


PRODUCT_LIBRARY_FILE = os.path.join(DATA_DIR, "product_library.json")
SHOP_LIBRARY_FILE = os.path.join(DATA_DIR, "shops.json")


def load_product_library():
    data = _read(PRODUCT_LIBRARY_FILE, [])
    return data if isinstance(data, list) else []


def save_product_library(items):
    _write(PRODUCT_LIBRARY_FILE, items if isinstance(items, list) else [])


def load_shop_library():
    data = _read(SHOP_LIBRARY_FILE, [])
    return data if isinstance(data, list) else []


def save_shop_library(shops):
    _write(SHOP_LIBRARY_FILE, shops if isinstance(shops, list) else [])


def mask(value, keep=4):
    if not value:
        return ""
    value = str(value)
    if len(value) <= keep * 2:
        return "*" * len(value)
    return value[:keep] + "*" * (len(value) - keep * 2) + value[-keep:]


# ---------------------------------------------------------------- config api
def public_account(acc):
    platform = acc.get("platform", "pdd")
    secrets = acc.get("client_secret") or acc.get("app_secret") or ""
    token = acc.get("access_token") or ""
    return {
        "id": acc.get("id"),
        "platform": platform,
        "name": acc.get("name") or PLATFORM_NAMES.get(platform, platform) + "店铺",
        "local_shop_id": acc.get("local_shop_id") or "",
        "mock": bool(acc.get("mock")),
        "import_only": bool(acc.get("import_only")),
        "enabled": acc.get("enabled", True),
        "days": int(acc.get("days") or 7),
        "app_key": acc.get("app_key") or acc.get("client_id") or "",
        "shop_id": acc.get("shop_id") or "",
        "has_secret": bool(secrets),
        "has_token": bool(token),
        "last_sync": acc.get("last_sync") or "",
        "last_result": acc.get("last_result") or "",
        "last_error": acc.get("last_error") or "",
        "last_warning": acc.get("last_warning") or "",
        "last_count": acc.get("last_count") or 0,
    }


def get_state():
    cfg = load_config()
    orders = load_store("orders")["items"]
    aftersales = load_store("aftersales")["items"]
    counts = {}
    for acc in cfg["accounts"]:
        counts[acc["id"]] = {
            "orders": sum(1 for o in orders.values() if o.get("account_id") == acc["id"]),
            "aftersales": sum(1 for a in aftersales.values() if a.get("account_id") == acc["id"]),
        }
    last = max([a.get("last_sync") or "" for a in cfg["accounts"]] + [""])
    return {
        "accounts": [dict(public_account(a), counts=counts.get(a["id"], {"orders": 0, "aftersales": 0})) for a in cfg["accounts"]],
        "auto_sync_minutes": int(cfg.get("auto_sync_minutes") or 0),
        "last_sync": last,
        "totals": {"orders": len(orders), "aftersales": len(aftersales)},
    }


def save_account(payload):
    platform = str(payload.get("platform") or "").lower()
    if platform not in ("pdd", "taobao", "douyin"):
        raise SyncError("平台只能是 pdd / taobao / douyin")
    name = str(payload.get("name") or "").strip()
    if not name:
        raise SyncError("请填写账号备注名称")
    with LOCK:
        cfg = load_config()
        acc_id = str(payload.get("id") or "").strip()
        acc = next((a for a in cfg["accounts"] if a["id"] == acc_id), None) if acc_id else None
        if acc is None:
            acc = {"id": "acc_" + os.urandom(4).hex(), "created_at": now_text(),
                   "last_sync": "", "last_result": "", "last_error": "", "last_count": 0}
            cfg["accounts"].append(acc)
        acc["platform"] = platform
        acc["name"] = name
        acc["local_shop_id"] = str(payload.get("local_shop_id") or "")
        acc["mock"] = bool(payload.get("mock"))
        acc["enabled"] = bool(payload.get("enabled", True))
        try:
            acc["days"] = max(1, min(30, int(payload.get("days") or 7)))
        except (TypeError, ValueError):
            acc["days"] = 7

        def keep_or_set(field, incoming):
            val = str(incoming or "").strip()
            if val:
                acc[field] = val
        if platform == "pdd":
            keep_or_set("client_id", payload.get("client_id") or payload.get("app_key"))
            keep_or_set("client_secret", payload.get("client_secret") or payload.get("app_secret"))
            keep_or_set("access_token", payload.get("access_token"))
            keep_or_set("shop_id", payload.get("shop_id"))
        else:
            keep_or_set("app_key", payload.get("app_key") or payload.get("client_id"))
            keep_or_set("app_secret", payload.get("app_secret") or payload.get("client_secret"))
            keep_or_set("access_token", payload.get("access_token"))
            keep_or_set("shop_id", payload.get("shop_id"))
        save_config(cfg)
        return public_account(acc)


def delete_account(acc_id):
    with LOCK:
        cfg = load_config()
        cfg["accounts"] = [a for a in cfg["accounts"] if a["id"] != acc_id]
        save_config(cfg)
        for kind in ("orders", "aftersales"):
            data = load_store(kind)
            data["items"] = {k: v for k, v in data["items"].items() if v.get("account_id") != acc_id}
            save_store(kind, data)


def set_auto_sync(minutes):
    with LOCK:
        cfg = load_config()
        try:
            cfg["auto_sync_minutes"] = max(0, min(1440, int(minutes or 0)))
        except (TypeError, ValueError):
            cfg["auto_sync_minutes"] = 0
        save_config(cfg)
        return cfg["auto_sync_minutes"]


# ---------------------------------------------------------------- platform http
def _http(url, data, headers=None):
    req = urllib.request.Request(url, data=data, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT) as resp:
            raw = resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")
        raise SyncError("接口返回 HTTP %s：%s" % (e.code, body[:300]))
    except urllib.error.URLError as e:
        raise SyncError("网络连接失败：%s" % e.reason)
    try:
        return json.loads(raw)
    except ValueError:
        raise SyncError("接口返回非 JSON：%s" % raw[:300])


def pdd_sign(params, secret):
    items = sorted((k, str(v)) for k, v in params.items() if k != "sign" and v is not None)
    raw = secret + "".join(k + v for k, v in items) + secret
    return hashlib.md5(raw.encode("utf-8")).hexdigest().upper()


PDD_GATEWAY = "https://gw-api.pinduoduo.com/api/router"


def pdd_call(acc, api_type, biz):
    client_id = acc.get("client_id")
    secret = acc.get("client_secret")
    token = acc.get("access_token")
    if not client_id or not secret:
        raise SyncError("缺少 client_id / client_secret")
    if not token:
        raise SyncError("缺少 access_token（店铺授权后获得）")
    params = {
        "type": api_type,
        "client_id": client_id,
        "access_token": token,
        "timestamp": str(int(time.time())),
        "data_type": "JSON",
        "version": "V1",
    }
    params.update({k: v for k, v in biz.items() if v is not None})
    params["sign"] = pdd_sign(params, secret)
    body = urllib.parse.urlencode(params).encode("utf-8")
    result = _http(PDD_GATEWAY, body, {"Content-Type": "application/x-www-form-urlencoded;charset=UTF-8"})
    if isinstance(result, dict) and result.get("error_response"):
        err = result["error_response"]
        msg = err.get("error_msg") or err.get("sub_msg") or json.dumps(err, ensure_ascii=False)
        raise SyncError("拼多多接口错误：%s（code=%s）" % (msg, err.get("error_code")))
    return result


def _pdd_rows(result, key):
    if not isinstance(result, dict):
        return [], 0
    resp = result.get(key) or {}
    rows = resp.get("order_list") or resp.get("refund_list") or []
    total = resp.get("total_count") or resp.get("total") or len(rows)
    return rows, int(total or 0)


def pdd_fetch_orders(acc):
    days = int(acc.get("days") or 7)
    end = datetime.now()
    start = end - timedelta(days=days)
    out = []
    page = 1
    while page <= 10:
        biz = {
            "order_status": 5,
            "refund_status": 5,
            "start_confirm_at": start.strftime("%Y-%m-%d %H:%M:%S"),
            "end_confirm_at": end.strftime("%Y-%m-%d %H:%M:%S"),
            "page": page,
            "page_size": 100,
        }
        result = pdd_call(acc, "pdd.order.list.get", biz)
        rows, total = _pdd_rows(result, "order_list_get_response")
        out.extend(normalize_pdd_order(r) for r in rows)
        if not rows or len(out) >= total or len(rows) < 100:
            break
        page += 1
    return out


# 售后增量接口单次窗口最多 30 分钟，向前回看 3 小时（6 次）
PDD_AFTERSALE_WINDOW_MIN = 30
PDD_AFTERSALE_LOOKBACK_HOURS = 3


def _pdd_after_window(acc, start_ts, end_ts, status=None):
    out = []
    page = 1
    while page <= 5:
        biz = {
            "after_sales_type": 1,
            "start_updated_at": int(start_ts),
            "end_updated_at": int(end_ts),
            "page": page,
            "page_size": 100,
        }
        if status is not None:
            biz["after_sales_status"] = status
        result = pdd_call(acc, "pdd.refund.list.increment.get", biz)
        rows, total = _pdd_rows(result, "refund_list_increment_get_response")
        out.extend(normalize_pdd_aftersale(r) for r in rows)
        if not rows or len(rows) < 100 or page * 100 >= total:
            break
        page += 1
    return out


def pdd_fetch_aftersales(acc):
    """售后增量：先尝试不带状态查全部；平台强制要求状态时退回 2/3/7（待商家处理相关）。"""
    end = datetime.now().replace(second=0, microsecond=0)
    start = end - timedelta(hours=PDD_AFTERSALE_LOOKBACK_HOURS)
    merged = {}
    cursor = start
    guard = 0
    fallback = False
    while cursor < end and guard < 12:
        guard += 1
        win_end = min(cursor + timedelta(minutes=PDD_AFTERSALE_WINDOW_MIN), end)
        rows = []
        if not fallback:
            try:
                rows = _pdd_after_window(acc, cursor.timestamp(), win_end.timestamp())
            except SyncError as e:
                msg = str(e)
                if "after_sales_status" in msg or "参数" in msg:
                    fallback = True
                else:
                    raise SyncError("售后台账拉取失败：%s" % e)
        if fallback:
            for st in (2, 3, 7):
                try:
                    rows.extend(_pdd_after_window(acc, cursor.timestamp(), win_end.timestamp(), st))
                except SyncError as e:
                    raise SyncError("售后台账拉取失败（状态 %s）：%s" % (st, e))
        for r in rows:
            merged[r["key"]] = r
        cursor = win_end
    return list(merged.values())


# 淘宝开放平台（TOP）
TAOBAO_GATEWAY = "https://eco.taobao.com/router/rest"


def taobao_sign(params, secret):
    items = sorted((k, str(v)) for k, v in params.items() if k != "sign" and v is not None)
    raw = secret + "".join(k + v for k, v in items) + secret
    return hashlib.md5(raw.encode("utf-8")).hexdigest().upper()


def taobao_call(acc, method, biz):
    app_key = acc.get("app_key")
    secret = acc.get("app_secret")
    token = acc.get("access_token")
    if not app_key or not secret:
        raise SyncError("缺少 app_key / app_secret")
    if not token:
        raise SyncError("缺少 session（淘宝店铺授权后获得的 access_token）")
    params = {
        "method": method,
        "app_key": app_key,
        "session": token,
        "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "format": "json",
        "v": "2.0",
        "sign_method": "md5",
    }
    params.update({k: v for k, v in biz.items() if v is not None})
    params["sign"] = taobao_sign(params, secret)
    body = urllib.parse.urlencode(params).encode("utf-8")
    result = _http(TAOBAO_GATEWAY, body, {"Content-Type": "application/x-www-form-urlencoded;charset=UTF-8"})
    if isinstance(result, dict) and result.get("error_response"):
        err = result["error_response"]
        msg = err.get("sub_msg") or err.get("msg") or json.dumps(err, ensure_ascii=False)
        raise SyncError("淘宝接口错误：%s（code=%s）" % (msg, err.get("code") or err.get("sub_code")))
    return result


def _as_list(v):
    if not v:
        return []
    return v if isinstance(v, list) else [v]


TAOBAO_ORDER_FIELDS = (
    "tid,status,payment,total_fee,created,pay_time,consign_time,end_time,modified,"
    "receiver_name,receiver_state,receiver_city,receiver_district,receiver_address,"
    "buyer_nick,buyer_message,trade_memo,orders.title,orders.num,orders.price,orders.outer_iid,orders.refund_status"
)


def taobao_fetch_orders(acc):
    days = int(acc.get("days") or 7)
    now = datetime.now()
    start = now - timedelta(days=days)
    out = []
    page = 1
    while page <= 20:
        biz = {
            "fields": TAOBAO_ORDER_FIELDS,
            "start_created": start.strftime("%Y-%m-%d %H:%M:%S"),
            "end_created": now.strftime("%Y-%m-%d %H:%M:%S"),
            "page_no": page,
            "page_size": 100,
            "use_has_next": "true",
        }
        result = taobao_call(acc, "taobao.trades.sold.get", biz)
        resp = (result or {}).get("trades_sold_get_response") or {}
        rows = _as_list((resp.get("trades") or {}).get("trade"))
        out.extend(normalize_taobao_order(r) for r in rows)
        total = int(resp.get("total_results") or 0)
        if not rows or len(rows) < 100 or (total and page * 100 >= total):
            break
        page += 1
    return out


TAOBAO_REFUND_FIELDS = (
    "refund_id,tid,status,refund_fee,total_fee,reason,created,modified,desc,order_status"
)


def taobao_fetch_aftersales(acc):
    days = int(acc.get("days") or 7)
    now = datetime.now()
    start = now - timedelta(days=days)
    out = []
    page = 1
    while page <= 20:
        biz = {
            "fields": TAOBAO_REFUND_FIELDS,
            "start_modified": start.strftime("%Y-%m-%d %H:%M:%S"),
            "end_modified": now.strftime("%Y-%m-%d %H:%M:%S"),
            "page_no": page,
            "page_size": 100,
        }
        result = taobao_call(acc, "taobao.refunds.receive.get", biz)
        resp = (result or {}).get("refunds_receive_get_response") or {}
        rows = _as_list((resp.get("refunds") or {}).get("refund"))
        out.extend(normalize_taobao_aftersale(r) for r in rows)
        total = int(resp.get("total_results") or 0)
        if not rows or len(rows) < 100 or (total and page * 100 >= total):
            break
        page += 1
    return out


TAOBAO_ORDER_STATUS = {
    "WAIT_SELLER_SEND_GOODS": ("pending_ship", "待发货"),
    "WAIT_BUYER_PAY": ("pending_pay", "等待买家付款"),
    "TRADE_NO_CREATE_PAY": ("pending_pay", "未付款"),
    "WAIT_BUYER_CONFIRM_GOODS": ("shipped", "已发货"),
    "TRADE_BUYER_SIGNED": ("shipped", "已签收"),
    "TRADE_FINISHED": ("done", "交易成功"),
    "TRADE_CLOSED": ("closed", "交易关闭"),
    "TRADE_CLOSED_BY_TAOBAO": ("closed", "平台关闭"),
}


def normalize_taobao_order(r):
    status, text = TAOBAO_ORDER_STATUS.get(r.get("status"), ("unknown", r.get("status") or "未知"))
    goods = []
    for it in _as_list((r.get("orders") or {}).get("order")):
        goods.append({
            "name": it.get("title") or "",
            "qty": int(it.get("num") or 1),
            "price": _money(it.get("price")),
            "spec": it.get("sku_properties_name") or "",
        })
    receiver = "".join(str(r.get(k) or "") for k in ("receiver_state", "receiver_city", "receiver_district"))
    if r.get("receiver_address"):
        receiver += str(r.get("receiver_address"))
    tid = str(r.get("tid") or "")
    return {
        "key": "taobao:" + tid,
        "platform": "taobao",
        "order_sn": tid,
        "status": status,
        "status_text": text,
        "amount": _money(r.get("payment") or r.get("total_fee")),
        "goods": goods,
        "goods_title": goods[0]["name"] if goods else "",
        "goods_count": sum(g["qty"] for g in goods),
        "receiver": (r.get("receiver_name") or "") + (" · " + receiver if receiver else ""),
        "address": receiver,
        "created_at": r.get("created") or "",
        "paid_at": r.get("pay_time") or "",
        "shipped_at": r.get("consign_time") or "",
        "tracking_no": "",
        "buyer_memo": r.get("buyer_message") or "",
        "raw_status": r.get("status"),
    }


TAOBAO_REFUND_GROUP = {
    "WAIT_SELLER_AGREE": ("pending", "待商家同意"),
    "WAIT_BUYER_RETURN_GOODS": ("pending", "待买家退货"),
    "WAIT_SELLER_CONFIRM_GOODS": ("pending", "待商家确认收货"),
    "WAIT_BUYER_CONFIRM_GOODS": ("processing", "待买家确认"),
    "SELLER_REFUSE_BUYER": ("closed", "卖家拒绝"),
    "REFUND_SUCCESS": ("done", "退款成功"),
    "SUCCESS": ("done", "退款成功"),
    "REFUND_CLOSED": ("closed", "退款关闭"),
    "CLOSED": ("closed", "退款关闭"),
}


def normalize_taobao_aftersale(r):
    raw = str(r.get("status") or "")
    status, text = TAOBAO_REFUND_GROUP.get(raw, ("unknown", raw or "未知"))
    rid = str(r.get("refund_id") or "")
    tid = str(r.get("tid") or "")
    return {
        "key": "taobao:" + tid + ":" + rid,
        "platform": "taobao",
        "aftersale_id": rid,
        "order_sn": tid,
        "type_text": "售后",
        "status": status,
        "status_text": text,
        "refund_amount": _money(r.get("refund_fee")),
        "order_amount": _money(r.get("total_fee")),
        "reason": r.get("reason") or "",
        "goods_title": r.get("desc") or "",
        "created_at": r.get("created") or "",
        "updated_at": r.get("modified") or "",
        "tracking_no": "",
        "raw_status": raw,
    }


# 抖店开放平台 V2
DOUYIN_GATEWAY = "https://openapi-fxg.jinritemai.com"
DOUYIN_ORDER_PATH = "/order/searchList"
DOUYIN_AFTERSALE_PATH = "/afterSale/List"


def douyin_sign(app_key, app_secret, method, param_json, timestamp, version=2):
    pattern = "app_key{}method{}param_json{}timestamp{}v{}".format(
        app_key, method, param_json, timestamp, version)
    raw = app_secret + pattern + app_secret
    return hmac.new(app_secret.encode("utf-8"), raw.encode("utf-8"), hashlib.sha256).hexdigest()


def douyin_call(acc, path, biz):
    app_key = acc.get("app_key")
    secret = acc.get("app_secret")
    token = acc.get("access_token")
    if not app_key or not secret:
        raise SyncError("缺少 app_key / app_secret")
    if not token:
        raise SyncError("缺少 access_token（店铺授权后获得）")
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    param_json = json.dumps(biz, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    method = path.lstrip("/").replace("/", ".")
    sign = douyin_sign(app_key, secret, method, param_json, timestamp)
    query = urllib.parse.urlencode({
        "app_key": app_key,
        "method": method,
        "access_token": token,
        "timestamp": timestamp,
        "v": "2",
        "sign_method": "hmac-sha256",
        "sign": sign,
        "param_json": param_json,
    })
    url = DOUYIN_GATEWAY + path + "?" + query
    result = _http(url, param_json.encode("utf-8"), {
        "Content-Type": "application/json", "Accept": "application/json"})
    if isinstance(result, dict):
        if result.get("err_no") not in (0, None):
            raise SyncError("抖店接口错误：%s（err_no=%s）" % (
                result.get("message") or result.get("sub_msg"), result.get("err_no")))
        if result.get("code") not in (0, 10000, None):
            raise SyncError("抖店接口错误：%s（code=%s）" % (
                result.get("message") or result.get("msg"), result.get("code")))
    return result


def _douyin_data(result):
    return (result or {}).get("data") or {}


def douyin_fetch_orders(acc):
    days = int(acc.get("days") or 7)
    end = datetime.now()
    start = end - timedelta(days=days)
    out = []
    page = 0
    while page < 20:
        biz = {
            "page": page,
            "size": 100,
            "create_time_start": int(start.timestamp()),
            "create_time_end": int(end.timestamp()),
            "order_by": "create_time",
            "order_asc": False,
        }
        if acc.get("shop_id"):
            biz["shop_id"] = acc["shop_id"]
        result = douyin_call(acc, DOUYIN_ORDER_PATH, biz)
        data = _douyin_data(result)
        rows = data.get("shop_order_list") or data.get("order_list") or data.get("orders") or []
        out.extend(normalize_douyin_order(r, acc) for r in rows)
        total = int(data.get("total") or 0)
        if not rows or len(rows) < 100 or (total and (page + 1) * 100 >= total):
            break
        page += 1
    return out


def douyin_fetch_aftersales(acc):
    days = int(acc.get("days") or 7)
    end = datetime.now()
    start = end - timedelta(days=days)
    out = []
    page = 0
    while page < 10:
        biz = {
            "page": page,
            "size": 100,
            "start_time": int(start.timestamp()),
            "end_time": int(end.timestamp()),
        }
        result = douyin_call(acc, DOUYIN_AFTERSALE_PATH, biz)
        data = _douyin_data(result)
        rows = data.get("after_sale_list") or data.get("aftersale_list") or data.get("list") or []
        out.extend(normalize_douyin_aftersale(r, acc) for r in rows)
        total = int(data.get("total") or 0)
        if not rows or len(rows) < 100 or (total and (page + 1) * 100 >= total):
            break
        page += 1
    return out


# ---------------------------------------------------------------- normalize
PDD_ORDER_STATUS = {1: ("pending_ship", "待发货"), 2: ("shipped", "已发货"), 3: ("done", "已签收"),
                    4: ("closed", "已取消"), 5: ("closed", "已取消")}
PDD_AFTER_STATUS = {
    2: ("pending", "买家申请退款，待处理"), 3: ("pending", "退货退款，待处理"),
    4: ("processing", "商家同意退款，退款中"), 5: ("processing", "平台同意退款，退款中"),
    6: ("closed", "驳回退款，待买家处理"), 7: ("pending", "已同意退货，待用户发货"),
    8: ("processing", "平台处理中"), 9: ("closed", "平台拒绝退款，已关闭"),
    10: ("done", "退款成功"), 11: ("closed", "买家撤销"), 12: ("closed", "买家逾期未处理"),
    13: ("closed", "买家逾期超时"), 14: ("pending", "换货补寄待商家处理"),
    15: ("processing", "换货补寄待用户处理"), 16: ("done", "换货补寄成功"),
    17: ("closed", "换货补寄失败"), 18: ("processing", "待用户确认完成"),
    21: ("pending", "待商家同意维修"), 22: ("processing", "待用户确认发货"),
    24: ("closed", "维修关闭"), 25: ("done", "维修成功"), 27: ("processing", "待用户确认收货"),
    31: ("pending", "待用户拒收"), 32: ("pending", "补寄待商家发货"), 33: ("pending", "待商家召回"),
}
PDD_AFTER_TYPE = {1: "全部", 2: "仅退款", 3: "退货退款", 4: "换货", 5: "缺货补寄", 6: "维修"}


def _money(v, cents=False):
    try:
        n = float(v or 0)
    except (TypeError, ValueError):
        n = 0.0
    return round(n / 100.0, 2) if cents else round(n, 2)


def normalize_pdd_order(r):
    status, status_text = PDD_ORDER_STATUS.get(r.get("order_status"), ("unknown", "未知状态"))
    goods = []
    for it in r.get("item_list") or []:
        goods.append({
            "name": it.get("goods_name") or "",
            "qty": int(it.get("goods_count") or 1),
            "price": _money(it.get("goods_price")),
            "spec": it.get("goods_spec") or "",
        })
    sn = r.get("order_sn") or ""
    return {
        "key": "pdd:" + sn,
        "platform": "pdd",
        "order_sn": sn,
        "status": status,
        "status_text": status_text,
        "amount": _money(r.get("pay_amount") or r.get("goods_amount")),
        "goods": goods,
        "goods_title": goods[0]["name"] if goods else "",
        "goods_count": sum(g["qty"] for g in goods),
        "receiver": r.get("receiver_name_mask") or "",
        "address": r.get("address_mask") or "",
        "created_at": r.get("created_time") or "",
        "paid_at": r.get("pay_time") or "",
        "shipped_at": r.get("shipping_time") or "",
        "tracking_no": r.get("tracking_number") or "",
        "buyer_memo": r.get("buyer_memo") or "",
        "raw_status": r.get("order_status"),
    }


def normalize_pdd_aftersale(r):
    status, status_text = PDD_AFTER_STATUS.get(r.get("after_sales_status"), ("unknown", "未知状态"))
    sn = r.get("order_sn") or ""
    aid = str(r.get("id") or "")
    return {
        "key": "pdd:" + sn + ":" + aid,
        "platform": "pdd",
        "aftersale_id": aid,
        "order_sn": sn,
        "type_text": PDD_AFTER_TYPE.get(r.get("after_sales_type"), "售后"),
        "status": status,
        "status_text": status_text,
        "refund_amount": _money(r.get("refund_amount")),
        "order_amount": _money(r.get("order_amount")),
        "reason": r.get("after_sale_reason") or "",
        "goods_title": r.get("goods_name") or "",
        "created_at": r.get("created_time") or "",
        "updated_at": r.get("updated_time") or "",
        "tracking_no": r.get("tracking_number") or "",
        "raw_status": r.get("after_sales_status"),
    }


def normalize_douyin_order(r, acc):
    raw = r.get("order_status")
    if raw in (3,):
        status, text = "shipped", "已发货"
    elif raw in (2, 101):
        status, text = ("pending_ship", "备货中") if raw == 2 else ("shipped", "部分发货")
    elif raw in (5,):
        status, text = "done", "已完成"
    elif raw in (4,):
        status, text = "closed", "已取消"
    elif raw in (1, 105, 103):
        status, text = ("pending_ship", "已支付") if raw == 105 else ("pending_pay", "待支付")
    else:
        status, text = "unknown", r.get("order_status_desc") or "未知状态"
    goods = []
    for it in r.get("sku_order_list") or []:
        goods.append({
            "name": it.get("product_name") or it.get("goods_name") or "",
            "qty": int(it.get("product_count") or it.get("item_num") or 1),
            "price": _money(it.get("price"), cents=True),
            "spec": " / ".join(str(s.get("value")) for s in (it.get("sku_specs") or []) if s),
        })
    sn = str(r.get("order_id") or "")
    addr = r.get("post_addr") or {}
    addr_text = "".join(str((addr.get(k) or {}).get("name") or "") for k in ("province", "city", "town", "street"))
    if addr.get("detail"):
        addr_text += str(addr.get("detail"))
    logistics = r.get("logistics_info") or []
    tracking = logistics[0].get("tracking_no") if logistics else ""
    return {
        "key": "douyin:" + sn,
        "platform": "douyin",
        "order_sn": sn,
        "status": status,
        "status_text": text,
        "amount": _money(r.get("pay_amount") or r.get("order_amount"), cents=True),
        "goods": goods,
        "goods_title": goods[0]["name"] if goods else "",
        "goods_count": sum(g["qty"] for g in goods),
        "receiver": r.get("post_receiver") or "",
        "address": addr_text,
        "created_at": _ts(r.get("create_time")),
        "paid_at": _ts(r.get("pay_time")),
        "shipped_at": _ts(r.get("ship_time")),
        "tracking_no": tracking or "",
        "buyer_memo": r.get("buyer_words") or "",
        "raw_status": raw,
    }


DOUYIN_AFTER_GROUP = {"pending": "待处理", "processing": "处理中", "done": "已完成", "closed": "已关闭", "unknown": "未知"}


def normalize_douyin_aftersale(r, acc):
    aid = str(r.get("aftersale_id") or r.get("after_sale_id") or r.get("id") or "")
    sn = str(r.get("order_id") or r.get("order_sn") or "")
    text = r.get("aftersale_status_desc") or r.get("status_desc") or r.get("status_text") or ""
    low = text
    if any(k in low for k in ("待", "审核中", "申请")):
        status = "pending"
    elif any(k in low for k in ("退款中", "处理中", "退货中")):
        status = "processing"
    elif any(k in low for k in ("成功", "完成")):
        status = "done"
    elif any(k in low for k in ("关闭", "拒绝", "取消", "失败")):
        status = "closed"
    else:
        status = "unknown"
    return {
        "key": "douyin:" + sn + ":" + aid,
        "platform": "douyin",
        "aftersale_id": aid,
        "order_sn": sn,
        "type_text": r.get("aftersale_type_desc") or r.get("type_desc") or "售后",
        "status": status,
        "status_text": text or DOUYIN_AFTER_GROUP[status],
        "refund_amount": _money(r.get("refund_amount") or r.get("apply_refund_amount"), cents=True),
        "order_amount": _money(r.get("order_amount"), cents=True),
        "reason": r.get("reason") or r.get("aftersale_reason") or "",
        "goods_title": r.get("product_name") or r.get("goods_name") or "",
        "created_at": _ts(r.get("create_time")),
        "updated_at": _ts(r.get("update_time")),
        "tracking_no": r.get("tracking_no") or "",
        "raw_status": r.get("aftersale_status") or r.get("status"),
    }


def _ts(v):
    try:
        n = int(v)
        if n > 10 ** 12:
            n //= 1000
        if n > 0:
            return datetime.fromtimestamp(n).strftime("%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError):
        pass
    return str(v or "")


# ---------------------------------------------------------------- mock
MOCK_GOODS = [
    ("日系薄款连裤袜 20D 防勾丝 10 双装", 19.9),
    ("光腿神器加绒打底裤 冬季裸感保暖", 39.9),
    ("法式蕾丝情趣内衣套装 三件套", 69.0),
    ("纯欲风吊带睡裙 冰丝缎面", 59.0),
    ("JK 制服风过膝袜 学院风", 12.9),
    ("猫耳 cos 发箍 仿真毛绒兽耳", 18.8),
    ("无痕冰丝内裤 女士中腰 5 条装", 29.9),
    ("性感镂空网纱睡袍 家居外搭", 79.0),
]
MOCK_BUYERS = ["M*k", "李*", "王*", "张*", "陈*", "刘*", "赵*", "周*"]
MOCK_CITIES = ["上海市浦东新区东方路*号", "浙江省杭州市余杭区文一西路*号", "广东省广州市天河区体育西路*号",
               "江苏省苏州市工业园区星湖街*号", "四川省成都市武侯区天府大道*号"]


def mock_generate(acc):
    seed = int(hashlib.md5(acc["id"].encode()).hexdigest()[:8], 16)
    rnd = random.Random(seed)
    today = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    orders, aftersales = [], []
    for d in range(6, -1, -1):
        day = today - timedelta(days=d)
        n = rnd.randint(5, 9)
        for i in range(n):
            name, price = rnd.choice(MOCK_GOODS)
            qty = 1 if rnd.random() < 0.82 else 2
            created = day + timedelta(hours=rnd.randint(8, 22), minutes=rnd.randint(0, 59))
            if d == 0:
                status, text = ("pending_ship", "待发货") if rnd.random() < 0.75 else ("shipped", "已发货")
            elif d == 1:
                status, text = rnd.choice([("pending_ship", "待发货"), ("shipped", "已发货"), ("shipped", "已发货")])
            elif d <= 3:
                status, text = ("shipped", "已发货") if rnd.random() < 0.65 else ("done", "已签收")
            else:
                status, text = rnd.choice([("done", "已签收"), ("done", "已签收"), ("closed", "已取消")])
            sn = "MK%02d%02d%02d%03d" % (day.month, day.day, (d * 9 + i) % 100, i)
            shop_no = {"pdd": "P", "taobao": "T", "douyin": "D"}.get(acc["platform"], "X")
            sn = shop_no + sn
            orders.append({
                "key": "%s:mock:%s" % (acc["platform"], sn),
                "platform": acc["platform"],
                "order_sn": sn,
                "status": status,
                "status_text": text,
                "amount": round(price * qty + (6 if rnd.random() < 0.2 else 0), 2),
                "goods": [{"name": name, "qty": qty, "price": price, "spec": "均码"}],
                "goods_title": name,
                "goods_count": qty,
                "receiver": rnd.choice(MOCK_BUYERS),
                "address": rnd.choice(MOCK_CITIES),
                "created_at": created.strftime("%Y-%m-%d %H:%M:%S"),
                "paid_at": (created + timedelta(minutes=2)).strftime("%Y-%m-%d %H:%M:%S"),
                "shipped_at": (created + timedelta(hours=8)).strftime("%Y-%m-%d %H:%M:%S") if status in ("shipped", "done") else "",
                "tracking_no": "SF%013d" % rnd.randint(1, 9999999999999) if status in ("shipped", "done") else "",
                "buyer_memo": "",
                "raw_status": status,
            })
            if status == "done" and rnd.random() < 0.18:
                a_status = rnd.choice(["pending", "processing", "done", "closed"])
                texts = {"pending": "退货退款，待商家处理", "processing": "退款中", "done": "退款成功", "closed": "买家撤销"}
                aid = sn + "A"
                aftersales.append({
                    "key": "%s:mock:%s:%s" % (acc["platform"], sn, aid),
                    "platform": acc["platform"],
                    "aftersale_id": aid,
                    "order_sn": sn,
                    "type_text": rnd.choice(["仅退款", "退货退款", "换货"]),
                    "status": a_status,
                    "status_text": texts[a_status],
                    "refund_amount": round(price * qty, 2),
                    "order_amount": round(price * qty, 2),
                    "reason": rnd.choice(["尺码不合适", "商品与描述不符", "不想要了", "质量问题"]),
                    "goods_title": name,
                    "created_at": (created + timedelta(days=1)).strftime("%Y-%m-%d %H:%M:%S"),
                    "updated_at": (created + timedelta(days=1, hours=3)).strftime("%Y-%m-%d %H:%M:%S"),
                    "tracking_no": "" if a_status != "pending" else "YT%013d" % rnd.randint(1, 9999999999999),
                    "raw_status": a_status,
                })
    return orders, aftersales


# ---------------------------------------------------------------- orchestration
def upsert(kind, items, acc):
    allowed = ("key", "platform", "order_sn", "status", "status_text", "amount", "goods", "goods_title",
               "goods_count", "receiver", "address", "created_at", "paid_at", "shipped_at", "tracking_no",
               "buyer_memo", "raw_status", "aftersale_id", "type_text", "refund_amount", "order_amount",
               "reason", "updated_at", "source")
    data = load_store(kind)
    added = 0
    stamp = now_text()
    for it in items:
        clean = {k: it.get(k) for k in allowed if k in it}
        clean["account_id"] = acc["id"]
        clean["shop_name"] = acc["name"]
        clean["synced_at"] = stamp
        key = clean["key"]
        if key not in data["items"]:
            added += 1
        else:
            clean["first_seen"] = data["items"][key].get("first_seen") or stamp
        clean.setdefault("first_seen", stamp)
        data["items"][key] = clean
    save_store(kind, data)
    return added


def sync_account(acc_id):
    cfg = load_config()
    acc = next((a for a in cfg["accounts"] if a["id"] == acc_id), None)
    if not acc:
        return {"ok": False, "account_id": acc_id, "error": "账号不存在"}
    started = time.time()
    warning = ""
    try:
        if acc.get("mock"):
            orders, aftersales = mock_generate(acc)
        elif acc["platform"] == "pdd":
            orders = pdd_fetch_orders(acc)
            try:
                aftersales = pdd_fetch_aftersales(acc)
            except SyncError as e:
                aftersales = []
                warning = "订单已同步，售后未同步：%s" % e
        elif acc["platform"] == "taobao":
            orders = taobao_fetch_orders(acc)
            try:
                aftersales = taobao_fetch_aftersales(acc)
            except SyncError as e:
                aftersales = []
                warning = "订单已同步，售后未同步：%s" % e
        elif acc["platform"] == "douyin":
            orders = douyin_fetch_orders(acc)
            try:
                aftersales = douyin_fetch_aftersales(acc)
            except SyncError as e:
                aftersales = []
                warning = "订单已同步，售后未同步：%s" % e
        else:
            raise SyncError("不支持的平台")
        with LOCK:
            new_o = upsert("orders", orders, acc)
            new_a = upsert("aftersales", aftersales, acc)
            cfg = load_config()
            acc = next((a for a in cfg["accounts"] if a["id"] == acc_id), None)
            if acc:
                acc["last_sync"] = now_text()
                acc["last_result"] = "partial" if warning else "ok"
                acc["last_error"] = ""
                acc["last_warning"] = warning
                acc["last_count"] = len(orders)
                save_config(cfg)
        return {"ok": True, "account_id": acc_id, "platform": acc["platform"], "name": acc["name"],
                "mock": bool(acc.get("mock")), "orders": len(orders), "new_orders": new_o,
                "aftersales": len(aftersales), "new_aftersales": new_a, "warning": warning,
                "elapsed": round(time.time() - started, 1)}
    except Exception as e:
        msg = str(e) or e.__class__.__name__
        with LOCK:
            cfg = load_config()
            acc = next((a for a in cfg["accounts"] if a["id"] == acc_id), None)
            if acc:
                acc["last_sync"] = now_text()
                acc["last_result"] = "error"
                acc["last_error"] = msg[:500]
                acc["last_warning"] = ""
                save_config(cfg)
        return {"ok": False, "account_id": acc_id, "error": msg,
                "platform": acc.get("platform"), "name": acc.get("name")}


def sync_all(acc_id=None):
    cfg = load_config()
    if acc_id:
        targets = [a for a in cfg["accounts"] if a["id"] == acc_id]
    else:
        targets = [a for a in cfg["accounts"] if a.get("enabled", True) and not a.get("import_only")]
    return [sync_account(a["id"]) for a in targets]


# ---------------------------------------------------------------- query
def query(kind, platform=None, account_id=None, status=None, q=None, limit=500):
    data = load_store(kind)["items"].values()
    rows = list(data)
    if platform and platform != "all":
        rows = [r for r in rows if r.get("platform") == platform]
    if account_id and account_id != "all":
        rows = [r for r in rows if r.get("account_id") == account_id]
    if status and status != "all":
        rows = [r for r in rows if r.get("status") == status]
    if q:
        ql = q.lower()

        def hit(r):
            blob = " ".join(str(r.get(k) or "") for k in ("order_sn", "goods_title", "shop_name", "receiver", "reason"))
            return ql in blob.lower()
        rows = [r for r in rows if hit(r)]
    rows.sort(key=lambda r: (r.get("created_at") or "", r.get("updated_at") or ""), reverse=True)
    return rows[:limit]


def summary():
    orders = list(load_store("orders")["items"].values())
    aftersales = list(load_store("aftersales")["items"].values())
    today = datetime.now().strftime("%Y-%m-%d")
    today_orders = [o for o in orders if str(o.get("created_at", "")).startswith(today)]
    return {
        "today_orders": len(today_orders),
        "today_amount": round(sum(float(o.get("amount") or 0) for o in today_orders), 2),
        "pending_ship": sum(1 for o in orders if o.get("status") == "pending_ship"),
        "aftersale_pending": sum(1 for a in aftersales if a.get("status") == "pending"),
        "orders": len(orders),
        "aftersales": len(aftersales),
    }


# ---------------------------------------------------------------- excel / csv import
ORDER_ALIASES = {
    "order_sn": ["订单号", "订单编号", "订单id", "交易订单号", "主订单号", "平台订单号", "订单号码", "ordersn", "order_sn"],
    "status_text": ["订单状态", "订单状态描述", "交易状态", "状态"],
    "amount": ["实付金额", "支付金额", "订单金额", "应付金额", "实收款", "买家实付", "实付"],
    "goods_title": ["商品名称", "商品标题", "宝贝标题", "商品", "品名"],
    "goods_count": ["商品数量", "购买数量", "数量", "件数"],
    "created_at": ["下单时间", "创建时间", "成交时间", "订单创建时间", "下单日期"],
    "paid_at": ["支付时间", "付款时间"],
    "receiver": ["收货人", "收件人", "收货人姓名", "买家昵称", "买家"],
    "address": ["收货地址", "详细地址", "地址"],
    "tracking_no": ["运单号", "快递单号", "物流单号"],
}

AFTER_ALIASES = {
    "aftersale_id": ["售后单号", "售后编号", "退款单号", "售后id", "退款编号"],
    "order_sn": ["订单号", "订单编号", "平台订单号"],
    "status_text": ["售后状态", "退款状态", "售后状态描述", "状态"],
    "refund_amount": ["退款金额", "退款总额", "退款金额(元)", "退款金额（元）"],
    "reason": ["售后原因", "退款原因", "申请原因", "原因"],
    "goods_title": ["商品名称", "商品标题", "商品"],
    "created_at": ["申请时间", "创建时间", "售后创建时间"],
    "updated_at": ["更新时间", "处理时间", "修改时间"],
    "type_text": ["售后类型", "退款类型", "类型"],
}

ALL_ALIASES = {}
for _k, _v in list(ORDER_ALIASES.items()) + list(AFTER_ALIASES.items()):
    ALL_ALIASES.setdefault(_k, set()).update(_v)


def _norm_text(s):
    return re.sub(r"[\s（）()【】\[\]：:、·.,，*＊\-_/]+", "", str(s or "")).lower()


def _cell_value(v):
    if v is None:
        return ""
    if isinstance(v, datetime):
        return v.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(v, float) and v.is_integer():
        return int(v)
    return v


def _cell_text(v):
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v).strip()


def read_table(filename, content_b64):
    try:
        raw = base64.b64decode(content_b64 or "", validate=False)
    except Exception:
        raise SyncError("文件内容解析失败")
    if not raw:
        raise SyncError("文件为空")
    ext = os.path.splitext(str(filename or ""))[1].lower()
    rows = []
    if ext in (".csv", ".txt"):
        text = None
        for enc in ("utf-8-sig", "gb18030", "utf-8"):
            try:
                text = raw.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        if text is None:
            raise SyncError("CSV 编码无法识别，请另存为 UTF-8")
        rows = [list(r) for r in csv.reader(io.StringIO(text))]
    elif ext in (".xlsx", ".xlsm"):
        if not HAS_OPENPYXL:
            raise SyncError("服务端缺少 openpyxl，无法读取 Excel。请先执行：pip install openpyxl")
        try:
            wb = load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
            ws = wb.active
            for row in ws.iter_rows(values_only=True):
                rows.append([_cell_value(c) for c in row])
            wb.close()
        except Exception as e:  # noqa: BLE001
            raise SyncError("Excel 读取失败：%s" % e)
    elif ext == ".xls":
        raise SyncError("不支持旧版 .xls，请在 Excel 里另存为 .xlsx 或 .csv 后再导入")
    else:
        raise SyncError("仅支持 .xlsx / .xlsm / .csv 文件")

    # 去掉全空行
    rows = [r for r in rows if any(_cell_text(c) != "" for c in r)]
    if not rows:
        raise SyncError("文件里没有数据")
    return rows


def _match_score(row):
    score = 0
    for cell in row:
        norm = _norm_text(cell)
        if len(norm) < 2:
            continue
        for aliases in ALL_ALIASES.values():
            if norm in {_norm_text(a) for a in aliases}:
                score += 2
                break
            if any(len(_norm_text(a)) >= 3 and _norm_text(a) in norm for a in aliases):
                score += 1
                break
    return score


def detect_header(rows):
    best_idx, best_score = 0, -1
    for i, row in enumerate(rows[:12]):
        s = _match_score(row)
        if s > best_score:
            best_idx, best_score = i, s
    if best_score < 2:
        raise SyncError("没找到表头（前 12 行里没有订单号 / 退款金额等字段），请确认导出的是订单或售后明细表")
    headers = [_cell_text(c) for c in rows[best_idx]]
    while headers and headers[-1] == "":
        headers.pop()
    return best_idx, headers


def detect_kind(headers):
    text = "".join(_norm_text(h) for h in headers)
    after_signals = sum(1 for k in ("售后单号", "退款单号", "退款金额", "售后状态", "退款状态", "售后原因", "退款原因", "售后类型") if k in text)
    order_signals = sum(1 for k in ("订单号", "实付金额", "支付金额", "下单时间", "订单状态") if k in text)
    return "aftersales" if after_signals > order_signals else "orders"


def build_mapping(headers, kind):
    aliases = AFTER_ALIASES if kind == "aftersales" else ORDER_ALIASES
    mapping = {}
    used = set()
    for field, names in aliases.items():
        found = None
        for name in names:
            n = _norm_text(name)
            for i, h in enumerate(headers):
                if i in used or not h:
                    continue
                nh = _norm_text(h)
                if nh == n or (len(n) >= 3 and n in nh):
                    found = i
                    break
            if found is not None:
                break
        if found is not None:
            mapping[field] = found
            used.add(found)
    return mapping


def _amount(v):
    if isinstance(v, (int, float)):
        return round(float(v), 2)
    s = re.sub(r"[¥￥,，元\s]", "", str(v or ""))
    m = re.search(r"-?\d+(?:\.\d+)?", s)
    return round(float(m.group()), 2) if m else 0.0


def _time_text(v):
    if isinstance(v, datetime):
        return v.strftime("%Y-%m-%d %H:%M:%S")
    s = str(v or "").strip()
    if not s:
        return ""
    if re.fullmatch(r"\d{10,13}", s):
        ts = int(s)
        if ts > 10 ** 12:
            ts //= 1000
        try:
            return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S")
        except (ValueError, OSError):
            return s
    if re.fullmatch(r"\d{5}(\.\d+)?", s):
        try:
            n = float(s)
            if 20000 < n < 80000:
                base = datetime(1899, 12, 30)
                return (base + timedelta(days=n)).strftime("%Y-%m-%d %H:%M:%S")
        except ValueError:
            pass
    s = s.replace("/", "-").replace("T", " ")
    if re.fullmatch(r"\d{4}-\d{1,2}-\d{1,2}", s):
        y, m, d = s.split("-")
        return "%s-%02d-%02d 00:00:00" % (y, int(m), int(d))
    return s


def _order_group(text):
    t = str(text or "")
    if any(k in t for k in ("取消", "关闭", "退款成功")):
        return "closed"
    if any(k in t for k in ("待发货", "备货", "待出库", "待商家发货")):
        return "pending_ship"
    if any(k in t for k in ("已发货", "运输", "待收货", "派送", "已揽收")):
        return "shipped"
    if any(k in t for k in ("已完成", "已签收", "交易成功", "已收货")):
        return "done"
    if any(k in t for k in ("待付款", "未付款", "待支付")):
        return "pending_pay"
    return "unknown"


def _after_group(text):
    t = str(text or "")
    if any(k in t for k in ("成功", "完成", "已退款")):
        return "done"
    if any(k in t for k in ("关闭", "拒绝", "撤销", "取消", "失败")):
        return "closed"
    if any(k in t for k in ("处理中", "退款中", "退货中")):
        return "processing"
    if any(k in t for k in ("待买家",)):
        return "processing"
    if any(k in t for k in ("待", "审核", "申请")):
        return "pending"
    return "unknown"


def _shop_from_rows(rows, headers, start):
    for name in ("店铺名称", "店铺", "店铺名"):
        if name in headers:
            idx = headers.index(name)
            for row in rows[start:start + 30]:
                val = _cell_text(row[idx]) if idx < len(row) else ""
                if val:
                    return val
    return ""


def import_preview(filename, content_b64, kind_hint=""):
    rows = read_table(filename, content_b64)
    header_idx, headers = detect_header(rows)
    kind = kind_hint if kind_hint in ("orders", "aftersales") else detect_kind(headers)
    mapping = build_mapping(headers, kind)
    if not mapping:
        raise SyncError("没识别出可用字段，请检查表头")
    required = "order_sn" if kind == "orders" else "aftersale_id"
    data_rows = rows[header_idx + 1:]
    shop_idx = next((i for i, h in enumerate(headers) if _norm_text(h) in ("店铺名称", "店铺", "店铺名")), None)
    shop_counter = Counter()
    if shop_idx is not None:
        for row in data_rows:
            name = _cell_text(row[shop_idx]) if shop_idx < len(row) else ""
            if name:
                shop_counter[name] += 1
    sample = []
    used_headers = sorted(mapping.items(), key=lambda kv: kv[1])
    for row in data_rows[:3]:
        if not any(_cell_text(c) for c in row):
            continue
        item = {}
        for field, idx in used_headers:
            item[headers[idx]] = _cell_text(row[idx]) if idx < len(row) else ""
        sample.append(item)
    return {
        "kind": kind,
        "kind_label": "售后" if kind == "aftersales" else "订单",
        "headers": headers,
        "mapping": {k: headers[i] for k, i in mapping.items()},
        "missing": [] if required in mapping else [required],
        "total": len(data_rows),
        "sample": sample,
        "shop_hint": _shop_from_rows(rows, headers, header_idx + 1),
        "shops": [{"name": k, "count": v} for k, v in shop_counter.most_common()],
    }


def ensure_import_account(platform, name, local_shop_id=""):
    platform = platform if platform in ("pdd", "taobao", "douyin") else "pdd"
    name = (name or "").strip() or ("%s导入" % PLATFORM_NAMES.get(platform, platform))
    with LOCK:
        cfg = load_config()
        for acc in cfg["accounts"]:
            if acc.get("import_only") and acc.get("platform") == platform and acc.get("name") == name:
                return acc
        acc = {
            "id": "acc_import_" + os.urandom(4).hex(),
            "platform": platform,
            "name": name,
            "local_shop_id": local_shop_id or "",
            "mock": False,
            "import_only": True,
            "enabled": True,
            "days": 0,
            "created_at": now_text(),
            "last_sync": "",
            "last_result": "",
            "last_error": "",
            "last_count": 0,
        }
        cfg["accounts"].append(acc)
        save_config(cfg)
        return acc


def import_commit(filename, content_b64, kind, account_id=None, account_name="", platform="pdd",
                  local_shop_id="", split_by_shop=False, shop_map=None):
    platform = platform if platform in ("pdd", "taobao", "douyin") else "pdd"
    shop_map = shop_map or {}
    rows = read_table(filename, content_b64)
    header_idx, headers = detect_header(rows)
    if kind not in ("orders", "aftersales"):
        kind = detect_kind(headers)
    mapping = build_mapping(headers, kind)
    if ("order_sn" if kind == "orders" else "aftersale_id") not in mapping:
        raise SyncError("缺少%s列，无法导入" % ("订单号" if kind == "orders" else "售后单号"))

    shop_idx = next((i for i, h in enumerate(headers) if _norm_text(h) in ("店铺名称", "店铺", "店铺名")), None)
    shop_hint = _shop_from_rows(rows, headers, header_idx + 1)

    def get(row, field):
        idx = mapping.get(field)
        return row[idx] if idx is not None and idx < len(row) else ""

    items = []
    skipped = 0
    for row in rows[header_idx + 1:]:
        if not any(_cell_text(c) for c in row):
            continue
        shop = _cell_text(row[shop_idx]) if shop_idx is not None and shop_idx < len(row) else ""
        if kind == "orders":
            sn = _cell_text(get(row, "order_sn"))
            if not sn:
                skipped += 1
                continue
            status_text = _cell_text(get(row, "status_text"))
            group = _order_group(status_text)
            qty = int(_amount(get(row, "goods_count")) or 1) or 1
            price = _amount(get(row, "amount"))
            title = _cell_text(get(row, "goods_title"))
            item = {
                "key": "%s:%s" % (platform, sn),
                "platform": platform,
                "order_sn": sn,
                "status": group,
                "status_text": status_text or {"pending_ship": "待发货", "shipped": "已发货", "done": "已完成",
                                               "closed": "已关闭", "pending_pay": "待支付"}.get(group, "未知"),
                "amount": price,
                "goods": [{"name": title, "qty": qty, "price": round(price / qty, 2) if qty else price, "spec": ""}],
                "goods_title": title,
                "goods_count": qty,
                "receiver": _cell_text(get(row, "receiver")),
                "address": _cell_text(get(row, "address")),
                "created_at": _time_text(get(row, "created_at")),
                "paid_at": _time_text(get(row, "paid_at")),
                "shipped_at": "",
                "tracking_no": _cell_text(get(row, "tracking_no")),
                "buyer_memo": "",
                "raw_status": status_text,
                "source": "import",
            }
        else:
            orig_aid = _cell_text(get(row, "aftersale_id"))
            sn = _cell_text(get(row, "order_sn"))
            if not orig_aid and not sn:
                skipped += 1
                continue
            aid = orig_aid or (sn + "-A")
            status_text = _cell_text(get(row, "status_text"))
            group = _after_group(status_text)
            item = {
                "key": "%s:%s:%s" % (platform, sn or aid, aid),
                "platform": platform,
                "aftersale_id": aid,
                "order_sn": sn,
                "type_text": _cell_text(get(row, "type_text")) or "售后",
                "status": group,
                "status_text": status_text or {"pending": "待处理", "processing": "处理中", "done": "已完成",
                                               "closed": "已关闭"}.get(group, "未知"),
                "refund_amount": _amount(get(row, "refund_amount")),
                "order_amount": 0,
                "reason": _cell_text(get(row, "reason")),
                "goods_title": _cell_text(get(row, "goods_title")),
                "created_at": _time_text(get(row, "created_at")),
                "updated_at": _time_text(get(row, "updated_at")) or _time_text(get(row, "created_at")),
                "tracking_no": "",
                "raw_status": status_text,
                "source": "import",
            }
        item["_shop"] = shop
        items.append(item)

    if not items:
        raise SyncError("没有可导入的数据行")

    fixed_acc = None
    if account_id:
        cfg = load_config()
        fixed_acc = next((a for a in cfg["accounts"] if a["id"] == account_id), None)
        if not fixed_acc:
            raise SyncError("归属账号不存在")

    groups = {}
    if fixed_acc:
        groups[fixed_acc["name"]] = items
    elif split_by_shop and shop_idx is not None:
        for item in items:
            name = item.get("_shop") or account_name or shop_hint or ("%s导入" % PLATFORM_NAMES[platform])
            groups.setdefault(name, []).append(item)
    else:
        name = account_name or shop_hint or ("%s导入" % PLATFORM_NAMES[platform])
        groups[name] = items

    results = []
    total_added = 0
    for name, group_items in groups.items():
        for item in group_items:
            item.pop("_shop", None)
        if fixed_acc:
            acc = fixed_acc
        else:
            acc = ensure_import_account(platform, name, shop_map.get(name) or local_shop_id)
        added = upsert(kind, group_items, acc)
        total_added += added
        with LOCK:
            cfg = load_config()
            acc2 = next((a for a in cfg["accounts"] if a["id"] == acc["id"]), None)
            if acc2:
                acc2["last_sync"] = now_text()
                acc2["last_result"] = "ok"
                acc2["last_error"] = ""
                acc2["last_warning"] = ""
                acc2["last_count"] = len(group_items)
                save_config(cfg)
        results.append({
            "account_id": acc["id"],
            "name": acc["name"],
            "total": len(group_items),
            "added": added,
            "updated": len(group_items) - added,
        })

    return {
        "kind": kind,
        "account": public_account(fixed_acc) if fixed_acc else (results[0] if results else {}),
        "accounts": results,
        "total": len(items),
        "added": total_added,
        "updated": len(items) - total_added,
        "skipped": skipped,
    }


# ---------------------------------------------------------------- demo seed
def ensure_demo():
    """第一次运行（还没有 accounts.json）时写入模拟账号并生成演示数据。"""
    with LOCK:
        if os.path.exists(CONFIG_FILE):
            return
        cfg = load_config()
        cfg["accounts"] = [
            {"id": "acc_demo_pdd", "platform": "pdd", "name": "神思喵袜铺（模拟）", "local_shop_id": "shop-1",
             "mock": True, "enabled": True, "days": 7, "created_at": now_text(), "last_sync": "",
             "last_result": "", "last_error": "", "last_count": 0},
            {"id": "acc_demo_taobao", "platform": "taobao", "name": "甜心丝袜馆（模拟）", "local_shop_id": "shop-4",
             "mock": True, "enabled": True, "days": 7, "created_at": now_text(), "last_sync": "",
             "last_result": "", "last_error": "", "last_count": 0},
            {"id": "acc_demo_douyin", "platform": "douyin", "name": "神思喵袜铺·抖店（模拟）", "local_shop_id": "shop-3",
             "mock": True, "enabled": True, "days": 7, "created_at": now_text(), "last_sync": "",
             "last_result": "", "last_error": "", "last_count": 0},
        ]
        save_config(cfg)
    for acc in cfg["accounts"]:
        try:
            sync_account(acc["id"])
        except Exception:
            pass


def clear_data(kind):
    with LOCK:
        if kind in ("orders", "aftersales"):
            save_store(kind, {"items": {}})
        elif kind == "all":
            save_store("orders", {"items": {}})
            save_store("aftersales", {"items": {}})
