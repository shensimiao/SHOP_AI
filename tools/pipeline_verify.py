# -*- coding: utf-8 -*-
"""流水线验收：读取 DB 与最近一次 pipeline 报告，输出各阶段 PASS/FAIL 与证据。

用法：
    python tools\\pipeline_verify.py [--json]
"""
from __future__ import annotations

import argparse
import glob
import json
import sys
from datetime import datetime
from pathlib import Path

import pymysql

BASE = Path(__file__).resolve().parent.parent
OUT = BASE / "output"
DB = dict(host="127.0.0.1", user="root", password="shensimiao", database="shoppulse", charset="utf8mb4")
SYNC = Path(r"C:\vm-share\sync")


def db_counts() -> dict:
    c = pymysql.connect(**DB)
    cur = c.cursor()
    out = {}
    for t in ("sp_products_v3", "sp_listings", "sp_orders_v3", "sp_order_refunds", "sp_cs_mapping"):
        cur.execute(f"SELECT COUNT(*) FROM {t}")
        out[t] = cur.fetchone()[0]
    c.close()
    return out


def all_pipelines() -> list[dict]:
    out = []
    for f in sorted(glob.glob(str(OUT / "pipeline_*.json"))):
        try:
            out.append(json.loads(Path(f).read_text(encoding="utf-8")))
        except Exception:
            continue
    return out


def cs_config() -> dict:
    p = SYNC / "autoreply.json"
    if not p.exists():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return {}


def mapping_rows() -> int:
    p = SYNC / "product_map.json"
    if not p.exists():
        return 0
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        return len(d.get("rows") or [])
    except Exception:
        return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    counts = db_counts()
    pipes = all_pipelines()
    cfg = cs_config()
    rows = mapping_rows()

    selected_total = max((len(p.get("selected") or []) for p in pipes), default=0)
    push_results = [x for p in pipes for x in ((p.get("push") or {}).get("results") or [])]
    pushed_ok = sum(1 for x in push_results if x.get("ok"))
    priced = 0
    for p in pipes:
        price_out = (p.get("price") or {}).get("stdout") or ""
        idx = price_out.rfind('{"priced"')
        if idx >= 0:
            try:
                priced = max(priced, json.loads(price_out[idx:].strip()).get("priced", 0))
            except Exception:
                continue

    listed_ok = 0
    price_records = 0
    price_log = OUT / "price_log.jsonl"
    if price_log.exists():
        for line in price_log.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except Exception:
                continue
            price_records += 1
            if rec.get("listed"):
                listed_ok += 1
    priced = max(priced, price_records)

    stages = [
        {"name": "1. 1688 选品", "ok": selected_total > 0, "detail": f"累计选中 {selected_total} 件"},
        {"name": "2. 入库", "ok": counts["sp_products_v3"] > 0, "detail": f"sp_products_v3={counts['sp_products_v3']}"},
        {"name": "3. 铺货", "ok": pushed_ok > 0, "detail": f"累计成功 {pushed_ok} 件"},
        {"name": "4. 改价", "ok": priced > 0, "detail": f"改价记录 {priced} 条（price_log.jsonl）"},
        {"name": "5. 上架", "ok": listed_ok > 0,
         "detail": ("已上架 " + str(listed_ok) + " 件") if listed_ok else "被类目抽审拦截（情趣小店成人用品需医药健康主营类目）"},
        {"name": "6. 客服自动回复", "ok": bool(cfg.get("enabled") and cfg.get("autoSend")) and rows > 0,
         "detail": f"enabled={cfg.get('enabled')} autoSend={cfg.get('autoSend')} 映射={rows} 条"},
        {"name": "7. 自动售后", "ok": counts["sp_order_refunds"] > 0, "detail": f"sp_order_refunds={counts['sp_order_refunds']}"},
    ]

    payload = {
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "counts": counts,
        "stages": stages,
        "passed": sum(1 for s in stages if s["ok"]),
        "total": len(stages),
    }

    if args.json:
        print(json.dumps(payload, ensure_ascii=True))
        return 0 if payload["passed"] == payload["total"] else 1

    md = [f"# 流水线验收（{payload['generated_at']}）", "",
          f"通过 **{payload['passed']}/{payload['total']}** 个阶段", "",
          "| 阶段 | 结果 | 证据 |", "| --- | --- | --- |"]
    for s in stages:
        md.append(f"| {s['name']} | {'✅ 通过' if s['ok'] else '❌ 未通过'} | {s['detail']} |")
    md += ["", "## 数据快照", "", "```json", json.dumps(counts, ensure_ascii=False, indent=1), "```"]
    out = OUT / f"流水线验收_{datetime.now().strftime('%Y%m%d_%H%M%S')}.md"
    out.write_text("\n".join(md), encoding="utf-8")
    print(f"report={out} passed={payload['passed']}/{payload['total']}")
    return 0 if payload["passed"] == payload["total"] else 1


if __name__ == "__main__":
    sys.exit(main())
