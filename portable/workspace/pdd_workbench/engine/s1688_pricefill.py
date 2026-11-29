"""给已抓到的选品候选补价格（只补 price_min/price_max，不重新扩散）。

用法：py -m pdd_workbench.engine.s1688_pricefill [--limit 90]
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

from . import s1688_detail as D

OUT = Path("pdd_workbench/output/1688选品结果.json")
PORT = 9605
D.PORT = PORT

PRICE_JS = """
(() => {
  const body = (document.body.innerText || '').replace(/\\s+/g, '');
  const a = body.match(/[¥￥]([\\d.]+)~/);
  const b = body.match(/~[¥￥]([\\d.]+)/);
  return JSON.stringify({min: a ? parseFloat(a[1]) : null, max: b ? parseFloat(b[1]) : null});
})()
"""


def main(limit: int = 90) -> None:
    items = json.loads(OUT.read_text(encoding="utf-8"))
    todo = [it for it in items if it.get("price_min") is None][:limit]
    print("待补价格:", len(todo))

    for i, it in enumerate(todo, 1):
        oid = it["offer_id"]
        tid = D.new_tab("")
        p = D.C.connect_target(PORT, tid)
        try:
            p.goto(f"https://detail.1688.com/offer/{oid}.html", wait="domcontentloaded", timeout=60)
            time.sleep(6)
            p.wait_ready(25)
            pr = json.loads(p.evaluate(PRICE_JS) or "{}")
            it["price_min"] = pr.get("min")
            it["price_max"] = pr.get("max")
            print(f"[{i}/{len(todo)}] {oid} ¥{it['price_min']}~{it['price_max']}")
        except Exception as e:  # noqa: BLE001
            print(f"[{i}/{len(todo)}] {oid} 失败 {str(e)[:40]}")
        finally:
            D.close_tab(tid)
        if i % 10 == 0:
            OUT.write_text(json.dumps(items, ensure_ascii=False, indent=1), encoding="utf-8")

    OUT.write_text(json.dumps(items, ensure_ascii=False, indent=1), encoding="utf-8")
    have = sum(1 for it in items if it.get("price_min") is not None)
    print("补完，有价格:", have, "/", len(items))


if __name__ == "__main__":
    n = 90
    if "--limit" in sys.argv:
        n = int(sys.argv[sys.argv.index("--limit") + 1])
    main(n)
