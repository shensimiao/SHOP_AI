# -*- coding: utf-8 -*-
"""把拼多多店铺「在售中」商品同步为看板商品库。

用法（在店脉看板目录执行，需 Edge 9600 已登录对应店铺）：
    python tools/sync_pdd_shop_products.py \
        --shop-id shop-pdd-qingqu --shop-name 神思喵情趣小店 --port 9600

规则：
  * 只同步「在售中」页签，逐页抓取；
  * 该店铺原有的商品记录会被本次在售列表整体替换（下架/驳回的不再保留在店铺商品库）；
  * 已存在同 1688 货号的商品会保留成本、分类，只更新标题/售价/库存/状态；
  * 写 SQLite（看板真正读取的数据源）并同步 JSON 镜像。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from datetime import datetime
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))
sys.path.insert(0, r"C:\Users\z1137\Documents\deepseek-harness\default-workspace")

import store  # noqa: E402
from pdd_workbench.browser.edge import Edge  # noqa: E402
from pdd_workbench.engine import price_set  # noqa: E402

PAGE_LIMIT = 30


def parse_row(row: dict) -> dict | None:
    offer = str(row.get("offer_id") or "")
    text = row.get("text") or ""
    if not offer or " ID:" not in text:
        return None
    title = text.split(" ID:")[0].strip()
    tail = text.split("商品编码:")[-1]
    price_part = tail.split("修改价格")[0]
    prices = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", price_part)]
    price = min(prices) if prices else 0
    m = re.search(r"修改库存\s*(\d+)", text)
    stock = int(m.group(1)) if m else 0
    return {"offer_id": offer, "goods_id": row.get("goods_id") or "", "title": title,
            "price": price, "stock": stock}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--shop-id", required=True)
    ap.add_argument("--shop-name", required=True)
    ap.add_argument("--port", type=int, default=9600)
    ap.add_argument("--page-limit", type=int, default=PAGE_LIMIT)
    args = ap.parse_args()

    edge = Edge(headless=False, port=args.port)
    edge.start()
    page = edge.page("https://mms.pinduoduo.com/goods/goods_list")
    page.wait_ready(40)
    time.sleep(5)
    if "扫码登录" in (page.text() or ""):
        print("ERROR: 拼多多未登录，请先扫码")
        return 2

    page.evaluate("""(() => {
      for (const el of document.querySelectorAll('*')) {
        if (el.children.length === 0 && (el.innerText || '').trim().startsWith('在售中')) {
          el.click(); return true;
        }
      }
      return false;
    })()""")
    time.sleep(3)

    scraped = {}
    for no in range(1, args.page_limit + 1):
        if no > 1:
            ok = page.evaluate("""(() => {
              const li = [...document.querySelectorAll('li')].find(
                x => (x.innerText || '').trim() === String(%d) && x.offsetParent);
              if (li) { li.click(); return true; }
              return false;
            })()""" % no)
            if not ok:
                break
            time.sleep(3)
        rows = price_set.snapshot(page)
        got = 0
        for row in rows:
            item = parse_row(row)
            if item:
                scraped[item["offer_id"]] = item
                got += 1
        print("page %d: %d" % (no, got), flush=True)
        if got == 0:
            break

    items = store.load_document("products", [])
    if isinstance(items, dict):
        items = items.get("items", [])
    existing = {str((x.get("source") or {}).get("offerId")): x for x in items
                if (x.get("source") or {}).get("offerId")}
    kept = [x for x in items if args.shop_id not in (x.get("shopIds") or [])]

    added = updated = 0
    for offer, row in scraped.items():
        old = existing.get(offer)
        if old and args.shop_id in (old.get("shopIds") or []):
            item = old
            item["title"] = row["title"] or item.get("title")
            item["price"] = row["price"] or item.get("price")
            item["stock"] = row["stock"]
            item["status"] = "on_sale"
            updated += 1
        else:
            item = {
                "id": "p-" + offer, "title": row["title"], "emoji": "🔞",
                "category": "情趣用品" if "情趣" in args.shop_name else "商品",
                "source": {"type": "1688", "offerId": offer, "supplier": ""},
                "cost": (old or {}).get("cost", 0),
                "price": row["price"], "stock": row["stock"], "status": "on_sale",
                "shopIds": [args.shop_id],
            }
            added += 1
        ids = item.get("shopIds") or []
        if args.shop_id not in ids:
            ids.append(args.shop_id)
        item["shopIds"] = ids
        kept.append(item)

    store.save_document("products", kept)
    print(json.dumps({"shop": args.shop_name, "scraped": len(scraped),
                      "added": added, "updated": updated,
                      "library_total": len(kept),
                      "synced_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S")},
                     ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
