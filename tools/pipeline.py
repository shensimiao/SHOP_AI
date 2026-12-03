# -*- coding: utf-8 -*-
"""店脉全流程：1688 选品 → 入库 → 铺货 → 改价上架 → 客服开关 → 自动售后。

用法示例（先小批量验证）：
    python tools\\pipeline.py --keyword 情趣丝袜 --limit 2 --shop 神思喵情趣小店 --platform 拼多多

每个阶段都会落盘 output/pipeline_<时间戳>.json，便于复跑与排错。
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
import urllib.parse
from datetime import datetime
from pathlib import Path

import pymysql

from pdd_workbench.browser.edge import Edge
from pdd_workbench.engine import puhuo_uia

BASE = Path(__file__).resolve().parent.parent
OUT = BASE / "output"
DB = dict(host="127.0.0.1", user="root", password="shensimiao", database="shoppulse", charset="utf8mb4")

CORE = ("丝袜", "连裤袜", "吊带袜", "渔网", "网袜", "长筒袜", "过膝", "开裆", "免脱", "情趣",
        "阳具", "肛塞", "飞机杯", "倒模", "名器", "自慰", "跳蛋", "振动", "后庭", "润滑", "延时")
BAD = ("儿童", "宝宝", "婴", "学生", "老人", "医用", "静脉曲张", "孕妇", "保暖")

JS_CARDS = """(() => {
  const out = {};
  document.querySelectorAll('a[href*="detail.1688.com/offer"]').forEach(a => {
    const m = (a.href || '').match(/offer\\/(\\d+)\\.html/);
    if (!m) return;
    let card = a;
    for (let i = 0; i < 8 && card; i++) {
      if ((card.innerText || '').length > 50) break;
      card = card.parentElement;
    }
    out[m[1]] = (card ? card.innerText : '').replace(/\\s+/g, ' ').slice(0, 200);
  });
  return Object.entries(out);
})()"""

RE_MONEY = None


def now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def ok_title(t: str) -> bool:
    if any(b in t for b in BAD):
        return False
    return any(k in t for k in CORE)


def price_of(text: str) -> float:
    import re
    m = re.search(r"[¥￥]\s*([0-9]+(?:\s*\.\s*[0-9]+)?)", text)
    if not m:
        return 0.0
    try:
        return float(m.group(1).replace(" ", ""))
    except ValueError:
        return 0.0


def stage_select(keyword: str, limit: int, edge: Edge) -> list[dict]:
    url = "https://s.1688.com/selloffer/offer_search.htm?keywords=" + urllib.parse.quote(keyword) + "&charset=utf8"
    p = edge.page(url)
    p.wait_ready(40)
    time.sleep(4)
    cards = dict(p.evaluate(JS_CARDS))
    picked = []
    for oid, text in cards.items():
        if not ok_title(text):
            continue
        picked.append({"offer_id": oid, "title": text[:80], "cost": price_of(text)})
        if len(picked) >= limit:
            break
    return picked


def stage_store(rows: list[dict]) -> int:
    c = pymysql.connect(**DB, autocommit=True)
    cur = c.cursor()
    n = 0
    for r in rows:
        pid = "p-" + r["offer_id"]
        cur.execute(
            """INSERT INTO sp_products_v3(id,source_type,offer_id,title,category,cost,created_at,updated_at)
               VALUES(%s,'1688',%s,%s,'',%s,NOW(),NOW())
               ON DUPLICATE KEY UPDATE title=VALUES(title),cost=VALUES(cost),updated_at=NOW()""",
            (pid, r["offer_id"], r["title"], r["cost"]))
        n += 1
    c.close()
    return n


def stage_push(offers: list[str], shop: str, platform: str) -> dict:
    res = puhuo_uia.push(offers, shop=shop, platform=platform)
    c = pymysql.connect(**DB, autocommit=True)
    cur = c.cursor()
    shop_id = shop_id_of(cur, shop)
    for r in res:
        if not r.get("ok"):
            continue
        pid = "p-" + r["offer_id"]
        lid = f"{shop_id}:{pid}"
        cur.execute(
            """INSERT INTO sp_listings(id,shop_id,product_id,platform_item_id,title,price,stock,status,miwen_supported,listed_at,updated_at)
               VALUES(%s,%s,%s,NULL,'',0,0,'pushed',1,NOW(),NOW())
               ON DUPLICATE KEY UPDATE status='pushed',updated_at=NOW()""",
            (lid, shop_id, pid))
    c.close()
    return {"results": res}


def shop_id_of(cur, shop: str) -> str:
    cur.execute("SELECT id FROM sp_shops_v3 WHERE name=%s", (shop,))
    row = cur.fetchone()
    if row:
        return row[0]
    mapping = {"神思喵情趣小店": "shop-pdd-qingqu", "神思喵神秘小屋": "shop-pdd-shenmi",
               "神思喵袜铺": "shop-pdd-wapu"}
    return mapping.get(shop, "shop-pdd-unknown")


def stage_price(offers: list[str], ratio: float) -> dict:
    cmd = [sys.executable, str(BASE / "tools" / "pdd_price_offer.py"),
           "--offers", ",".join(offers), "--ratio", str(ratio)]
    p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=3600)
    return {"code": p.returncode, "stdout": (p.stdout or "")[-4000:], "stderr": (p.stderr or "")[-2000:]}


def stage_cs() -> dict:
    cfg = Path(r"C:\vm-share\sync\autoreply.json")
    if not cfg.exists():
        return {"ok": False, "error": "no autoreply config"}
    data = json.loads(cfg.read_text(encoding="utf-8"))
    data["enabled"] = True
    data["autoSend"] = True
    data.setdefault("blockedIntents", ["refund", "return", "invoice"])
    cfg.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    return {"ok": True, "enabled": data["enabled"], "autoSend": data["autoSend"], "shops": data.get("shops")}


def stage_aftersale() -> dict:
    p = subprocess.run([sys.executable, str(BASE / "tools" / "sync_1688_refunds.py")],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=900)
    return {"code": p.returncode, "stdout": (p.stdout or "")[-2000:]}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--keyword", default="情趣丝袜")
    ap.add_argument("--limit", type=int, default=2)
    ap.add_argument("--shop", default="神思喵情趣小店")
    ap.add_argument("--platform", default="拼多多")
    ap.add_argument("--ratio", type=float, default=3.0)
    ap.add_argument("--skip", default="", help="逗号分隔：select,store,push,price,cs,aftersale")
    ap.add_argument("--offers", default="", help="跳过选品，直接用这些 offerId")
    ap.add_argument("--push-wait", type=int, default=300, help="铺货后等待逸淘落库秒数")
    args = ap.parse_args()
    skip = {s.strip() for s in args.skip.split(",") if s.strip()}

    OUT.mkdir(exist_ok=True)
    report: dict = {"started_at": now(), "keyword": args.keyword, "shop": args.shop,
                    "platform": args.platform, "limit": args.limit}

    edge = Edge(headless=False, port=9600)
    edge.start()

    if args.offers:
        selected = [{"offer_id": o.strip(), "title": "", "cost": 0.0}
                    for o in args.offers.split(",") if o.strip()]
    elif "select" not in skip:
        selected = stage_select(args.keyword, args.limit, edge)
    else:
        selected = []
    report["selected"] = selected

    if selected and "store" not in skip:
        report["stored"] = stage_store(selected)

    offers = [r["offer_id"] for r in selected]
    if offers and "push" not in skip:
        report["push"] = stage_push(offers, args.shop, args.platform)

    if offers and "price" not in skip:
        pushed_ok = [x["offer_id"] for x in (report.get("push", {}).get("results") or []) if x.get("ok")] or offers
        if pushed_ok:
            if args.push_wait:
                time.sleep(args.push_wait)
            for _attempt in range(2):
                report["price"] = stage_price(pushed_ok, args.ratio)
                out = report["price"].get("stdout") or ""
                if report["price"].get("code") == 0 and '"priced": 0' not in out:
                    break
                time.sleep(120)

    if "cs" not in skip:
        report["cs"] = stage_cs()

    if "aftersale" not in skip:
        report["aftersale"] = stage_aftersale()

    report["finished_at"] = now()
    path = OUT / f"pipeline_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
    path.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({"report": str(path),
                      "selected": len(selected),
                      "push_ok": sum(1 for x in (report.get("push", {}).get("results") or []) if x.get("ok")),
                      "price": report.get("price", {}).get("code"),
                      "cs": report.get("cs", {}).get("ok")}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
