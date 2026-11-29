"""核对 1688 铺货结果：在 PDD「已下架」列表里找对应商品。

背景（2026-11-12 实测）：1688 点「立即铺货」成功后，商品不会进草稿箱，
而是默认落到 PDD 商品列表的「已下架」分组；需要人工改价/改库存再上架。

用法：
    py -m pdd_workbench.engine.pdd_puhuo_check 1038639587216
    py -m pdd_workbench.engine.pdd_puhuo_check --all
"""
from __future__ import annotations

import json
import sys
import time

from ..core import cdp as C

PORT = 9600
URL = "https://mms.pinduoduo.com/goods/goods_list"

TABS = """
(() => { const out = [];
  document.querySelectorAll('div,span,a,li').forEach(e => {
    const t = (e.textContent || '').trim();
    const m = t.match(/^(已下架|在售中|草稿箱|发布中|已驳回)\\s*[（(](\\d+)[）)]$/);
    if (!m) return;
    const r = e.getBoundingClientRect();
    if (!r.width) return;
    out.push([m[1], Number(m[2]), Math.round(r.x + r.width / 2), Math.round(r.y + r.height / 2)]);
  });
  const seen = {}, uniq = [];
  out.forEach(o => { if (!seen[o[0]]) { seen[o[0]] = 1; uniq.push(o); } });
  return JSON.stringify(uniq); })()
"""

ROWS = """
(() => { const out = [];
  document.querySelectorAll('tr').forEach(tr => {
    const t = (tr.innerText || '').replace(/\\s+/g, ' ').trim();
    if (t.length < 30) return;
    const id = (t.match(/ID:\\s*(\\d+)/) || [])[1] || '';
    const code = (t.match(/商品编码[:：]\\s*(\\d+)/) || [])[1] || '';
    const price = (t.match(/(\\d+(?:\\.\\d+)?)(?:～(\\d+(?:\\.\\d+)?))?/) || [])[0] || '';
    out.push({ goods_id: id, offer_id: code, text: t.substring(0, 140), price });
  });
  return JSON.stringify(out.slice(0, 50)); })()
"""


def page():
    for t in C.list_targets(PORT):
        if t.get("type") == "page" and "goods_list" in (t.get("url") or ""):
            return C.connect_target(PORT, t["id"])
    return None


def click_tab(p, label: str) -> bool:
    """点分组标签（用 JS click：列表页是普通 React 页，不需要真实鼠标）。"""
    expr = """(() => { const els=[...document.querySelectorAll('div,span,a,li')].filter(e=>{
      const t=(e.textContent||'').trim();
      return new RegExp('^'+%s+'\\\\s*[（(]\\\\d+[）)]$').test(t) && e.getBoundingClientRect().width>0;});
      if(!els.length) return false; els[0].click(); return true; })()""" % json.dumps(label)
    return bool(p.evaluate(expr))


def click(p, x, y):
    for typ in ("mouseMoved", "mousePressed", "mouseReleased"):
        p.send("Input.dispatchMouseEvent", {
            "type": typ, "x": x, "y": y, "button": "left",
            "buttons": 1 if typ == "mousePressed" else 0, "clickCount": 1})
        time.sleep(0.22)


def check(offer_ids: list[str] | None = None) -> dict:
    p = page()
    if not p:
        return {"ok": False, "error": "没有打开 PDD 商品列表页"}
    p.evaluate("location.reload()")
    time.sleep(10)
    p.wait_ready(30)
    p.evaluate("new Promise(r=>setTimeout(r,4000))")

    tabs = {t[0]: t for t in json.loads(p.evaluate(TABS) or "[]")}
    if "已下架" not in tabs:
        return {"ok": False, "error": "没找到「已下架」分组", "tabs": list(tabs)}
    count = tabs["已下架"][1]
    if not click_tab(p, "已下架"):
        _, count, x, y = tabs["已下架"]
        click(p, x, y)
    time.sleep(6)
    rows = json.loads(p.evaluate(ROWS) or "[]")

    if offer_ids:
        rows = [r for r in rows if r["offer_id"] in offer_ids]
    # 过滤表头
    rows = [r for r in rows if r["goods_id"]]
    return {"ok": True, "delisted_total": count, "matched": rows,
            "hint": "逸淘后台铺货约需 5 分钟：刚提交完请等 10 分钟再核对；"
                    "商品落在「已下架」，需改价/改库存后上架"}


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if a.isdigit()]
    print(json.dumps(check(args or None), ensure_ascii=False))
