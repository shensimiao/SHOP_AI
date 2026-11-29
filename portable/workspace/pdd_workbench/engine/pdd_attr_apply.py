"""在「快捷设置属性」页面为单件商品补齐属性并提交。

用法：
    py -m pdd_workbench.engine.pdd_attr_apply 1023042810286 --set 面料俗称=锦纶 腰型=高腰 上市时节=2025年冬季

设计要点：
  · 每次操作都按「标签 → 同行最近输入框」重新定位，因为页面选完一个值会重排；
  · 选值方式：点开输入框 → 逐字输入过滤 → 读取下拉项坐标 → 点选；
  · 提交后可选 --verify，会刷新页面再读一遍值，判断是否真的落库。
"""
from __future__ import annotations

import json
import sys
import time

from ..core import cdp as C

PORT = 9600
URL = "https://mms.pinduoduo.com/goods/goods_list/batch_set_property"

FIND_FIELD = """
(() => {
  const want = %r;
  let lab = null;
  document.querySelectorAll('label,span,div').forEach(e => {
    if (lab) return;
    const t = (e.textContent || '').trim();
    if (t !== want && t !== '重要' + want && t !== '*' + want) return;
    const r = e.getBoundingClientRect();
    if (r.width && r.height && r.height < 60) lab = {x: r.x, y: r.y, h: r.height};
  });
  if (!lab) return 'no-label';
  let best = null;
  document.querySelectorAll('input').forEach(i => {
    const r = i.getBoundingClientRect();
    if (!r.width) return;
    if (Math.abs(r.y + r.height / 2 - (lab.y + lab.h / 2)) > 26) return;
    if (r.x <= lab.x) return;
    const dx = r.x - lab.x;
    if (!best || dx < best.dx) best = {dx: dx, x: Math.round(r.x + r.width / 2),
                                       y: Math.round(r.y + r.height / 2), v: i.value || ''};
  });
  return best ? JSON.stringify(best) : 'no-input';
})()
"""


def page():
    for t in C.list_targets(PORT):
        if "batch_set_property" in (t.get("url") or "") and t.get("type") == "page":
            return C.connect_target(PORT, t["id"])
    return None


def click(p, x, y):
    for typ in ("mouseMoved", "mousePressed", "mouseReleased"):
        p.send("Input.dispatchMouseEvent", {
            "type": typ, "x": x, "y": y, "button": "left",
            "buttons": 1 if typ == "mousePressed" else 0, "clickCount": 1})
        time.sleep(0.2)


def pick(p, label: str, value: str) -> str:
    pos = p.evaluate(FIND_FIELD % label)
    if not pos.startswith("{"):
        return f"{label}:{pos}"
    d = json.loads(pos)
    click(p, d["x"], d["y"])
    time.sleep(1.0)
    for ch in value:
        p.send("Input.dispatchKeyEvent", {"type": "char", "text": ch})
        time.sleep(0.22)
    time.sleep(1.5)
    opts = json.loads(p.evaluate("""
    (() => { const out = [];
      document.querySelectorAll('li,div,span').forEach(e => {
        const t = (e.textContent || '').trim();
        if (t !== %r) return;
        const r = e.getBoundingClientRect();
        if (!r.width || e.children.length) return;
        out.push([Math.round(r.x + r.width / 2), Math.round(r.y + r.height / 2)]); });
      return JSON.stringify(out.slice(0, 4)); })()
    """ % value) or "[]")
    if not opts:
        return f"{label}:no-option"
    click(p, opts[0][0], opts[0][1])
    time.sleep(1.2)
    cur = p.evaluate(FIND_FIELD % label)
    got = json.loads(cur).get("v", "") if cur.startswith("{") else ""
    return f"{label}={got}" + ("" if value in got else " (未确认)")


def main(goods_id: str, pairs: dict[str, str], submit: bool, verify: bool) -> None:
    p = page()
    if not p:
        print("没有快捷设置属性页面，请先打开:", URL)
        return
    # 过滤到目标商品
    p.evaluate("new Promise(r=>setTimeout(r,1500))")
    for label, value in pairs.items():
        print(pick(p, label, value))

    if not submit:
        return
    btn = p.evaluate("""
    (() => { const out = [];
      document.querySelectorAll('button').forEach(b => {
        if ((b.textContent || '').trim() !== '提交') return;
        const r = b.getBoundingClientRect();
        if (!r.width) return;
        out.push([Math.round(r.x + r.width / 2), Math.round(r.y + r.height / 2)]); });
      return JSON.stringify(out.slice(0, 3)); })()
    """)
    pos = json.loads(btn or "[]")
    if not pos:
        print("找不到提交按钮")
        return
    p.evaluate("""(() => { window.__w = []; const of = window.fetch;
        window.fetch = function(...a) { window.__w.push('F ' + String(a[0])); return of.apply(this, a); };
        const ox = XMLHttpRequest.prototype.open;
        XMLHttpRequest.prototype.open = function(m, u) { window.__w.push('X ' + m + ' ' + u);
            return ox.apply(this, arguments); }; return 'ok'; })()""")
    click(p, pos[0][0], pos[0][1])
    time.sleep(7)
    print("请求:", p.evaluate("JSON.stringify((window.__w||[]).slice(-8))")[:400])

    if verify:
        p.evaluate("location.reload()")
        time.sleep(18)
        p.wait_ready(30)
        p.evaluate("new Promise(r=>setTimeout(r,5000))")
        for label in pairs:
            r = p.evaluate(FIND_FIELD % label)
            v = json.loads(r).get("v", "") if r.startswith("{") else r
            print(f"刷新后 {label} = {v}")


if __name__ == "__main__":
    gid = next((a for a in sys.argv[1:] if a.isdigit()), "")
    sets = {}
    if "--set" in sys.argv:
        for kv in sys.argv[sys.argv.index("--set") + 1:]:
            if "=" not in kv:
                break
            k, v = kv.split("=", 1)
            sets[k] = v
    main(gid, sets, "--submit" in sys.argv, "--verify" in sys.argv)
