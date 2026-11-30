# -*- coding: utf-8 -*-
"""1688 铺货：CDP 开抽屉 + pywinauto/UIA 真实点击（勾店铺 + 立即铺货）。"""
from __future__ import annotations

import json
import time

from pywinauto import Desktop

from ..browser.edge import Edge

SHOP = "神思喵情趣小店"


def _edge_window():
    best = None
    for w in Desktop(backend="uia").windows():
        try:
            title = w.window_text() or ""
            pid = w.process_id()
        except Exception:
            continue
        if "Microsoft" in title and "Edge" in title:
            return w
        if "Edge" in title:
            best = best or w
    return best


def _find_shop_checkbox(win):
    """在抽屉里找目标店铺那一行的 checkbox。"""
    try:
        texts = win.descendants(control_type="Text")
    except Exception:
        return None
    target_y = None
    for t in texts:
        try:
            if (t.window_text() or "").strip() == SHOP:
                target_y = t.rectangle().top
                break
        except Exception:
            continue
    if target_y is None:
        return None
    best = None
    for cb in win.descendants(control_type="CheckBox"):
        try:
            r = cb.rectangle()
        except Exception:
            continue
        if abs(r.top - target_y) < 40 and r.width() < 30:
            if best is None or abs(r.top - target_y) < abs(best[1] - target_y):
                best = (cb, r.top)
    return best[0] if best else None


def _footer_button(win, name="立即铺货"):
    for b in win.descendants(control_type="Button"):
        try:
            r = b.rectangle()
            if r.width() > 200 and r.top > 1150 and b.is_enabled():
                return b
        except Exception:
            continue
    return None


def push_one(p, win, oid: str) -> dict:
    p.goto("https://detail.1688.com/offer/%s.html" % oid)
    p.wait_ready(30)
    time.sleep(4)
    btn = p.evaluate("""(() => { const seen=new Set(); function walk(root){ if(!root||seen.has(root)) return null; seen.add(root); for(const el of root.querySelectorAll('*')){ const t=(el.innerText||'').trim(); if(t==='立即铺货'){ el.scrollIntoView({block:'center'}); const r=el.getBoundingClientRect(); if(r.width>0) return {x:r.x+r.width/2,y:r.y+r.height/2}; } if(el.shadowRoot){const g=walk(el.shadowRoot); if(g) return g;} } return null;} return walk(document);})()""")
    if not btn:
        return {"ok": False, "step": "no-button"}
    p.send("Input.dispatchMouseEvent", {"type": "mousePressed", "x": btn["x"], "y": btn["y"], "button": "left", "clickCount": 1})
    p.send("Input.dispatchMouseEvent", {"type": "mouseReleased", "x": btn["x"], "y": btn["y"], "button": "left", "clickCount": 1})
    time.sleep(3)
    cb = _find_shop_checkbox(win)
    if not cb:
        return {"ok": False, "step": "no-checkbox"}
    cb.toggle()
    time.sleep(0.6)
    foot = _footer_button(win)
    if not foot:
        return {"ok": False, "step": "no-footer"}
    foot.invoke()
    time.sleep(6)
    txt = ""
    try:
        txt = win.window_text() or ""
    except Exception:
        pass
    shot_ok = "铺货成功" in txt
    return {"ok": shot_ok, "step": "submitted" if shot_ok else "submitted-unknown"}


def push(offer_ids: list[str], port: int = 9600) -> list[dict]:
    edge = Edge(headless=False, port=port)
    edge.start()
    p = edge.page("about:blank")
    win = _edge_window()
    if not win:
        return [{"ok": False, "step": "no-edge-window"}]
    out = []
    for oid in offer_ids:
        try:
            out.append({"offer_id": oid, **push_one(p, win, oid)})
        except Exception as exc:  # noqa: BLE001
            out.append({"offer_id": oid, "ok": False, "error": str(exc)[:120]})
    return out


if __name__ == "__main__":
    import sys

    ids = sys.argv[1:]
    print(json.dumps(push(ids), ensure_ascii=False))
