"""PDD 商品 ↔ 1688 货源映射表：抓商品列表 → 用商品编码（=1688 offerId）核验标题。

用法：
    python -m pdd_workbench.cli pddmap build
    python -m pdd_workbench.cli pddmap show --limit 10
"""
from __future__ import annotations

import difflib
import json
import re
import time

from ..core import cdp as C
from ..core import config
from ..core.logging import log

OUT_JSON = config.OUT / "商品映射表.json"
OUT_XLSX = config.OUT / "商品映射表.xlsx"

ROWS_JS = r"""(() => JSON.stringify([...document.querySelectorAll('tr')].map(tr=>{
  const t=(tr.innerText||'').replace(/\s+/g,' ').trim();
  if(t.length<20) return null;
  const id=(t.match(/ID:\s*(\d+)/)||[])[1]||'';
  const code=(t.match(/商品编码[:：]\s*(\d+)/)||[])[1]||'';
  return id? {goods_id:id, code, text:t.slice(0,100)} : null;
}).filter(Boolean)))()"""


def _page(port: int = 9600):
    for t in C.list_targets(port):
        if t.get("type") == "page" and "goods_list" in (t.get("url") or ""):
            return C.connect_target(port, t["id"])
    tgt = C.open_target(port, "https://mms.pinduoduo.com/goods/goods_list")
    time.sleep(10)
    return C.connect_target(port, tgt["id"])


def scrape_goods(port: int = 9600, max_pages: int = 30) -> list[dict]:
    p = _page(port)
    p.send("Page.bringToFront")
    time.sleep(1)
    p.evaluate("""(() => {const els=[...document.querySelectorAll('div,span,a,li')].filter(e=>{
      const t=(e.textContent||'').trim();
      return /^全部\\s*[（(]\\d+[）)]$/.test(t) && e.getBoundingClientRect().width>0;});
      if(els.length) els[0].click();})()""")
    time.sleep(5)
    out: dict[str, dict] = {}
    try:
        page = 1
        while page <= max_pages:
            for r in json.loads(p.evaluate(ROWS_JS) or "[]"):
                out[r["goods_id"]] = r
            page += 1
            nxt = p.evaluate("""(() => {const el=[...document.querySelectorAll('[class*=pagerItem]')].find(e=>{
              const t=(e.innerText||'').trim(); return t===String(%d) && !e.className.includes('Active');});
              if(!el) return 'none'; el.click(); return 'ok';})()""" % page)
            if nxt != "ok":
                break
            time.sleep(3)
    finally:
        p.close()
    return list(out.values())


def clean_title(text: str) -> str:
    t = (text or "").split(" ID:")[0]
    return re.sub(r"商品编码[:：].*$", "", t).strip()


def build(port: int = 9600, limit: int | None = None) -> dict:
    from . import s1688_detail as D

    goods = scrape_goods(port)
    if limit:
        goods = goods[:limit]
    rows = []
    for i, g in enumerate(goods, 1):
        title = clean_title(g["text"])
        code = g.get("code") or ""
        rec = {"pdd_goods_id": g["goods_id"], "pdd_title": title, "pdd_code": code,
               "match_type": "", "score": 0.0, "offer_id": "", "offer_title": ""}
        if code:
            try:
                info = D.fetch(code)
                ot = (info.get("title") or "").replace(" - 阿里巴巴", "").strip()
                score = difflib.SequenceMatcher(None, title, ot).ratio()
                rec.update({"offer_id": code, "offer_title": ot, "score": round(score, 3),
                            "match_type": "code" if score >= 0.5 else "code-low-sim"})
            except Exception as e:  # noqa: BLE001
                rec["match_type"] = "code-fetch-fail"
                rec["error"] = str(e)[:60]
        else:
            rec["match_type"] = "no-code"
        rows.append(rec)
        log(f"[{i}/{len(goods)}] {g['goods_id']} {rec['match_type']}", "pddmap")

    mapped = [r for r in rows if r["match_type"].startswith("code")]
    summary = {"total": len(rows), "mapped": len(mapped),
               "no_code": sum(1 for r in rows if r["match_type"] == "no-code"),
               "fetch_fail": sum(1 for r in rows if r["match_type"] == "code-fetch-fail"),
               "low_sim": sum(1 for r in rows if r["match_type"] == "code-low-sim"),
               "avg_score": round(sum(r["score"] for r in mapped) / max(1, len(mapped)), 3),
               "at": time.strftime("%Y-%m-%d %H:%M:%S")}
    OUT_JSON.write_text(json.dumps({"summary": summary, "rows": rows},
                                   ensure_ascii=False, indent=1), encoding="utf-8")
    try:
        from openpyxl import Workbook
        wb = Workbook(); ws = wb.active; ws.title = "商品映射"
        ws.append(["PDD商品ID", "PDD标题", "商品编码", "匹配方式", "相似度", "1688 offerId", "1688标题"])
        for r in rows:
            ws.append([r["pdd_goods_id"], r["pdd_title"][:50], r["pdd_code"],
                       r["match_type"], r["score"], r["offer_id"], r["offer_title"][:50]])
        for col, w in zip("ABCDEFG", (16, 44, 16, 14, 8, 16, 44)):
            ws.column_dimensions[col].width = w
        wb.save(OUT_XLSX)
    except Exception as e:  # noqa: BLE001
        log(f"xlsx 生成失败: {e}", "pddmap")
    return {"ok": True, **summary, "json": str(OUT_JSON), "xlsx": str(OUT_XLSX)}


def load() -> dict:
    if not OUT_JSON.exists():
        return {"summary": {}, "rows": []}
    return json.loads(OUT_JSON.read_text(encoding="utf-8"))


def find(goods_id: str | None = None) -> list[dict]:
    rows = load().get("rows") or []
    if goods_id:
        return [r for r in rows if r["pdd_goods_id"] == str(goods_id)]
    return rows
