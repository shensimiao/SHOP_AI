# -*- coding: utf-8 -*-
"""按 1688 offerId 给 PDD 已下架商品改价并上架。

用法：
    python tools\\pdd_price_offer.py --offers 123,456 [--ratio 3] [--pages 20]
价格规则：拼单价 = 成本 * ratio + 3.5（SKU 统一价），成本取自 MySQL。
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import pymysql
from pywinauto import Desktop

from pdd_workbench.browser.edge import Edge

DB = dict(host="127.0.0.1", user="root", password="shensimiao", database="shoppulse", charset="utf8mb4")

FILL = """(() => {
  const btn=[...document.querySelectorAll('button')].find(b=>(b.innerText||'').trim()==='提交改价'&&b.getBoundingClientRect().width>0);
  if(!btn) return 'no-btn';
  let root=btn; for(let i=0;i<8&&root;i++) root=root.parentElement;
  const ins=[...root.querySelectorAll('input')].filter(i=>i.placeholder==='请输入'&&i.getBoundingClientRect().width>0);
  if(!ins.length) return 'no-inputs';
  const setter=Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype,'value').set;
  ins.forEach((el,idx)=>{ const v= idx % 2 === 0 ? __T__ : __T1__; const old=el.value; setter.call(el,String(v)); if(el._valueTracker) el._valueTracker.setValue(old); el.dispatchEvent(new Event('input',{bubbles:true})); });
  const all=[...root.querySelectorAll('input')].filter(i=>i.getBoundingClientRect().width>0);
  const ref=all[all.length-1]; const old=ref.value; setter.call(ref,String(__T5__)); if(ref._valueTracker) ref._valueTracker.setValue(old); ref.dispatchEvent(new Event('input',{bubbles:true}));
  const r=btn.getBoundingClientRect(); return JSON.stringify({x:r.x+r.width/2,y:r.y+r.height/2});
})()"""


def costs(offers: list[str]) -> dict:
    c = pymysql.connect(**DB)
    cur = c.cursor()
    out = {}
    fmt = ",".join(["%s"] * len(offers))
    for q in (f"SELECT offer_id,cost FROM sp_products_v3 WHERE offer_id IN ({fmt})",
              f"SELECT offer_id,cost FROM sp_cs_mapping WHERE offer_id IN ({fmt})"):
        try:
            cur.execute(q, offers)
            for oid, cost in cur.fetchall():
                if cost:
                    out[str(oid)] = float(cost)
        except Exception:
            pass
    c.close()
    return out


def confirm(win) -> bool:
    for b in win.descendants(control_type="Button"):
        try:
            if (b.window_text() or "").strip() in ("确认", "确定") and b.is_enabled():
                b.invoke()
                return True
        except Exception:
            continue
    return False


def js_confirm(p) -> bool:
    try:
        return bool(p.evaluate("""(() => {
            const cands = [...document.querySelectorAll('button,span,div')]
              .filter(x => (x.innerText || '').trim() === '确认' && x.getBoundingClientRect().width > 0);
            const el = cands[cands.length - 1];
            if (!el) return false;
            el.click();
            return true;
        })()"""))
    except Exception:
        return False


def edge_win():
    for w in Desktop(backend="uia").windows():
        try:
            t = w.window_text() or ""
            if "Microsoft" in t and "Edge" in t:
                return w
        except Exception:
            continue
    return None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--offers", required=True)
    ap.add_argument("--ratio", type=float, default=3.0)
    ap.add_argument("--pages", type=int, default=20)
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args()

    offers = [x.strip() for x in args.offers.split(",") if x.strip()]
    if args.limit:
        offers = offers[: args.limit]
    cmap = costs(offers)
    todo = [o for o in offers if o in cmap]
    print(json.dumps({"offers": len(offers), "with_cost": len(todo)}, ensure_ascii=False))

    edge = Edge(headless=False, port=9600)
    edge.start()
    p = edge.page("https://mms.pinduoduo.com/goods/goods_list")
    p.wait_ready(40)
    time.sleep(4)
    p.evaluate("""(() => { const els=[...document.querySelectorAll('*')].filter(x=>x.children.length===0 && /已下架/.test(x.innerText||'')); if(els.length) els[0].click(); })()""")
    ready = False
    for _ in range(20):
        time.sleep(1.5)
        txt = p.evaluate("document.body.innerText") or ""
        if "商品编码" in txt:
            ready = True
            break
    print(json.dumps({"tab_ready": ready}, ensure_ascii=False), flush=True)
    win = edge_win()

    done: list[dict] = []
    remain = set(todo)
    for page in range(args.pages):
        rows = p.evaluate("""(() => [...document.querySelectorAll('tr')].map(tr=>{
            const t=(tr.innerText||'').replace(/\\s+/g,' ');
            const m=t.match(/商品编码[:：]\\s*(\\d+)/); if(!m) return null;
            return {offer:m[1]};
        }).filter(Boolean))()""")
        for r in rows:
            oid = r["offer"]
            if oid not in remain:
                continue
            cost = cmap[oid]
            target = round(cost * args.ratio + 3.5, 2)
            p.evaluate("""(() => { const rows=[...document.querySelectorAll('tr')]; for(const tr of rows){ const t=(tr.innerText||''); if(!t.includes(%s)) continue; const a=tr.querySelector('a[data-tracking-viewid=changeprice]'); if(a){ a.click(); return; } } })()""" % json.dumps(oid))
            time.sleep(2.5)
            js = (FILL.replace("__T5__", str(round(target + 5, 2)))
                      .replace("__T1__", str(round(target + 1, 2)))
                      .replace("__T__", str(target)))
            res = p.evaluate(js)
            try:
                pos = json.loads(res)
            except Exception:
                print(oid, "price-skip", res, flush=True)
                continue
            p.send("Input.dispatchMouseEvent", {"type": "mousePressed", "x": pos["x"], "y": pos["y"], "button": "left", "clickCount": 1})
            p.send("Input.dispatchMouseEvent", {"type": "mouseReleased", "x": pos["x"], "y": pos["y"], "button": "left", "clickCount": 1})
            time.sleep(3)
            done.append({"offer": oid, "cost": cost, "price": target, "listed": False})
            remain.discard(oid)
            print(oid, cost, target, "priced", flush=True)
            if not remain:
                break
        if not remain:
            break
        nxt = p.evaluate("""(() => { const b=document.querySelector('li[class*="PGT_next"]'); if(!b || /disabled/.test(b.className)) return false; b.click(); return true; })()""")
        if not nxt:
            break
        time.sleep(3)

    # 第二轮：回列表批量勾选并上架
    if done:
        priced = [d["offer"] for d in done]
        p.goto("https://mms.pinduoduo.com/goods/goods_list")
        p.wait_ready(40)
        time.sleep(4)
        p.evaluate("""(() => { const els=[...document.querySelectorAll('*')].filter(x=>x.children.length===0 && /已下架/.test(x.innerText||'')); if(els.length) els[0].click(); })()""")
        for _ in range(20):
            time.sleep(1.5)
            if "商品编码" in (p.evaluate("document.body.innerText") or ""):
                break
        selected = 0
        for _page in range(args.pages):
            n = p.evaluate("""(() => {
                const targets = %s; let c = 0;
                [...document.querySelectorAll('tr')].forEach(tr => {
                    const t = tr.innerText || '';
                    const m = t.match(/商品编码[:：]\\s*(\\d+)/);
                    if (!m || !targets.includes(m[1])) return;
                    const cb = tr.querySelector('input[type=checkbox]');
                    if (cb && !cb.checked) { cb.click(); c++; }
                });
                return c;
            })()""" % json.dumps(priced))
            selected += int(n or 0)
            nxt = p.evaluate("""(() => { const b=document.querySelector('li[class*="PGT_next"]'); if(!b || /disabled/.test(b.className)) return false; b.click(); return true; })()""")
            if not nxt:
                break
            time.sleep(3)
        print("selected", selected, flush=True)
        p.evaluate("""(() => { const b=[...document.querySelectorAll('button,span,div')].find(x=>(x.innerText||'').trim()==='批量上架' && x.getBoundingClientRect().width>0); if(b) b.click(); })()""")
        time.sleep(1.5)
        ok_confirm = js_confirm(p)
        if not ok_confirm:
            for k in (13,):
                p.send("Input.dispatchKeyEvent", {"type": "keyDown", "windowsVirtualKeyCode": k, "key": "Enter", "code": "Enter"})
                p.send("Input.dispatchKeyEvent", {"type": "keyUp", "windowsVirtualKeyCode": k, "key": "Enter", "code": "Enter"})
            ok_confirm = True
        time.sleep(4)
        t = p.evaluate("document.body.innerText") or ""
        left = sum(1 for o in priced if o in t)
        for d in done:
            d["listed"] = bool(ok_confirm) and d["offer"] not in t
        print(json.dumps({"confirm": ok_confirm, "left_in_list": left}, ensure_ascii=False), flush=True)

    print(json.dumps({"priced": len(done), "listed": sum(1 for d in done if d["listed"]),
                      "left": len(remain), "detail": done}, ensure_ascii=False))
    try:
        import datetime as _dt
        log = Path(__file__).resolve().parent.parent / "output" / "price_log.jsonl"
        with log.open("a", encoding="utf-8") as fh:
            for d in done:
                fh.write(json.dumps({**d, "at": _dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")},
                                    ensure_ascii=False) + "\n")
    except Exception:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
