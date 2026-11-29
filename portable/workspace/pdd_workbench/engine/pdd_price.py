"""PDD 商品价格：红线价批量设置（商家后台 madrid 接口，实测 2026-11-18）。

流程：
  1) POST /madrid/price_manage/query_goods_price_with_page  （每页最多 10）
     {page_num, page_size:10, only_low_price_warn_goods:false, only_red_line_goods:false,
      consult_price_scene_list:[7], source_type:"PriceManagent"}
     -> result.goods_price_info_list[].sku_promo_list[]  {sku_id, group_price(分)}
  2) POST /madrid/red_line_price/batch_save
     {request_source:1, red_line_price_list:[{goods_id, sku_id, threshold_value(分),
      threshold_value_type:3}]}
  3) 回查 has_red_line_price 校验

注意：/madrid/red_line_price/query 只返回已有红线的商品，不能用来发现商品；
发现商品要用上面的 price_manage 列表接口。
"""
from __future__ import annotations

import json
import time

import requests

from ..core import cdp as C
from ..core.logging import log

LIST_API = "https://mms.pinduoduo.com/madrid/price_manage/query_goods_price_with_page"
QUERY_API = "https://mms.pinduoduo.com/madrid/red_line_price/query"
SAVE_API = "https://mms.pinduoduo.com/madrid/red_line_price/batch_save"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/153.0.0.0 Safari/537.36 Edg/153.0.0.0")
HEADERS = {
    "User-Agent": UA,
    "Referer": "https://mms.pinduoduo.com/kit/goods-price-management",
    "Content-Type": "application/json",
}


def cookies(port: int = 9600) -> dict:
    b = C.CDP(C.http_json(port, "/json/version")["webSocketDebuggerUrl"], timeout=20)
    try:
        return {c["name"]: c["value"] for c in b.send("Storage.getCookies", {})["cookies"]
                if "pinduoduo" in (c.get("domain") or "")}
    finally:
        b.close()


def list_goods(port: int = 9600, max_pages: int = 20,
               only_red_line: bool = False) -> list[dict]:
    """价格管理页面里的全部商品（含 SKU 拼单价 group_price，单位分）。"""
    jar = cookies(port)
    out: list[dict] = []
    page = 1
    while page <= max_pages:
        d = requests.post(LIST_API, json={
            "page_num": page, "page_size": 10,
            "only_low_price_warn_goods": False,
            "only_red_line_goods": bool(only_red_line),
            "consult_price_scene_list": [7],
            "source_type": "PriceManagent",
        }, cookies=jar, headers=HEADERS, timeout=40).json()
        if not d.get("success"):
            raise RuntimeError(f"列表接口失败: {d.get('error_msg')}")
        res = d.get("result") or {}
        rows = res.get("goods_price_info_list") or []
        out.extend(rows)
        total = res.get("total") or 0
        if not rows or len(out) >= total:
            break
        page += 1
        time.sleep(0.25)
    return out


def plan(goods: list[dict], ratio: float = 0.99) -> list[dict]:
    items = []
    for g in goods:
        for s in g.get("sku_promo_list") or []:
            price = s.get("group_price") or 0
            if not price:
                continue
            items.append({"goods_id": g["goods_id"], "sku_id": s["sku_id"],
                          "threshold_value": int(round(price * ratio)),
                          "threshold_value_type": 3, "group_price": price,
                          "sku_spec": s.get("sku_spec", "")})
    return items


def save(items: list[dict], port: int = 9600) -> dict:
    body = {"request_source": 1, "red_line_price_list": [
        {"goods_id": int(i["goods_id"]), "sku_id": int(i["sku_id"]),
         "threshold_value": int(i["threshold_value"]), "threshold_value_type": 3}
        for i in items]}
    r = requests.post(SAVE_API, json=body, cookies=cookies(port), headers=HEADERS, timeout=40)
    return r.json()


def apply_ratio(goods_ids: list[int] | None = None, ratio: float = 0.99,
                port: int = 9600, dry_run: bool = False) -> dict:
    """给商品（默认整店）按「拼单价 × ratio」写红线价，并回查校验。"""
    goods = list_goods(port)
    if goods_ids:
        want = {int(g) for g in goods_ids}
        goods = [g for g in goods if int(g["goods_id"]) in want]
    if not goods:
        return {"ok": False, "error": "价格管理里没有商品"}
    items = plan(goods, ratio)
    if dry_run:
        return {"ok": True, "dry_run": True, "goods": len(goods), "skus": len(items),
                "ratio": ratio,
                "sample": [{"goods_id": i["goods_id"], "sku": i["sku_spec"][:20],
                            "group_price": i["group_price"],
                            "redline": i["threshold_value"]} for i in items[:5]]}

    saved, failed = [], []
    by_goods: dict[int, list[dict]] = {}
    for it in items:
        by_goods.setdefault(int(it["goods_id"]), []).append(it)
    for gid, rows in by_goods.items():
        resp = save(rows, port)
        if resp.get("success"):
            saved.append({"goods_id": gid, "skus": len(rows)})
        else:
            failed.append({"goods_id": gid, "resp": resp})
        time.sleep(0.2)

    time.sleep(0.8)
    after = list_goods(port)
    verified = sum(1 for g in after if g.get("has_red_line_price"))
    return {"ok": not failed, "goods": len(goods), "skus": len(items),
            "saved_goods": len(saved), "failed": failed[:5],
            "verified_goods_with_redline": verified, "ratio": ratio}
