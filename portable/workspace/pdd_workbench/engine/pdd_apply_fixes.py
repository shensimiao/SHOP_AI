"""对打底裤商品（1023042810286）一次性套用整改项：标题 + 材质 + 成分。

用法：
    py -m pdd_workbench.engine.pdd_apply_fixes            # 干跑（只填不提交）
    py -m pdd_workbench.engine.pdd_apply_fixes --submit   # 填完并点提交

背景（2026-11-11 实测）：
  · PDD 商品编辑在「编辑通过」后会加编辑锁，此时点提交/保存草稿都不发请求，
    埋点为 mms_goods_edit_block_clicked_submit_button；
  · 因此本脚本支持干跑，等锁解除后再加 --submit 执行。
"""
from __future__ import annotations

import json
import sys
import time

from .edge_helper import close
from ..browser import jspage
from ..browser.edge import Edge
from ..core import config

URL = ("https://mms.pinduoduo.com/goods/goods_add/index?"
       "id=205998005156&goods_id=1023042810286&type=edit")
PORT = 9605

NEW_TITLE = "打底裤女外穿秋冬加绒加厚高腰收腹显瘦压力踩脚连裤袜"
MATERIAL = "涤纶"          # 下拉里选「涤纶（聚酯纤维）」
CONTENT = "80"             # 下拉里选「80%（含）-90%（不含）」

FIND_LABEL_INPUT = """
(() => {
  const want = %r;
  let lab = null;
  document.querySelectorAll('label,span,div').forEach(e => {
    if (lab) return;
    const t = (e.textContent || '').trim();
    if (t !== want && t !== '*' + want) return;
    const r = e.getBoundingClientRect();
    if (r.width && r.height && r.y > 400) lab = {x: r.x, y: r.y, w: r.width, h: r.height};
  });
  if (!lab) return 'no-label';
  let best = null;
  document.querySelectorAll('input').forEach(i => {
    const r = i.getBoundingClientRect();
    if (!r.width) return;
    if (Math.abs(r.y + r.height / 2 - (lab.y + lab.h / 2)) > 24) return;
    if (r.x <= lab.x) return;
    if (!best || r.x < best.x) best = {x: Math.round(r.x + r.width / 2), y: Math.round(r.y + r.height / 2)};
  });
  return best ? JSON.stringify(best) : 'no-input';
})()
"""

FIND_SUBMIT = """
(() => {
  const b = Array.from(document.querySelectorAll('button')).find(x => (x.textContent || '').trim() === '提交');
  if (!b) return 'no-btn';
  b.scrollIntoView({block: 'center'});
  const r = b.getBoundingClientRect();
  return JSON.stringify({x: Math.round(r.x + r.width / 2), y: Math.round(r.y + r.height / 2)});
})()
"""


def click(page, x, y):
    page.send("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": x, "y": y, "button": "none"})
    time.sleep(0.15)
    page.send("Input.dispatchMouseEvent", {
        "type": "mousePressed", "x": x, "y": y, "button": "left", "buttons": 1, "clickCount": 1})
    time.sleep(0.1)
    page.send("Input.dispatchMouseEvent", {
        "type": "mouseReleased", "x": x, "y": y, "button": "left", "buttons": 0, "clickCount": 1})


def set_select(page, label: str, text: str) -> str:
    pos = page.evaluate(FIND_LABEL_INPUT % label)
    if not pos.startswith("{"):
        return f"{label}:{pos}"
    d = json.loads(pos)
    click(page, d["x"], d["y"])
    time.sleep(1.0)
    # 优先点弹层里文字匹配的选项；没有再退回键盘选择
    opt = page.evaluate("""
    (() => { const want = %r;
      let hit = null;
      document.querySelectorAll('li,div,span').forEach(e => {
        const t = (e.textContent || '').trim();
        if (hit || !t || t.length > 16 || t.indexOf(want) < 0) return;
        const r = e.getBoundingClientRect();
        if (!r.width || r.height < 12) return;
        hit = {x: Math.round(r.x + r.width / 2), y: Math.round(r.y + r.height / 2)};
      });
      return hit ? JSON.stringify(hit) : null; })()
    """ % text)
    if opt:
        o = json.loads(opt)
        click(page, o["x"], o["y"])
        time.sleep(1.2)
    else:
        for ch in text:
            page.send("Input.dispatchKeyEvent", {"type": "char", "text": ch})
            time.sleep(0.25)
        time.sleep(1.2)
        page.send("Input.dispatchKeyEvent", {"type": "rawKeyDown", "key": "ArrowDown",
                                             "code": "ArrowDown", "windowsVirtualKeyCode": 40})
        time.sleep(0.4)
        page.send("Input.dispatchKeyEvent", {"type": "rawKeyDown", "key": "Enter",
                                             "code": "Enter", "windowsVirtualKeyCode": 13})
        time.sleep(1.4)
    cur = page.evaluate(FIND_LABEL_INPUT % label)
    ok = "false"
    if cur.startswith("{"):
        c = json.loads(cur)
        ok = "ok" if text in (page.evaluate("""
        (() => { const el = document.elementFromPoint(%d, %d);
          return el && el.value ? el.value : ''; })()
        """ % (c["x"], c["y"])) or "") else "check"
    return f"{label}:{text}:{ok}"


def set_title(page, title: str) -> str:
    js = """
    (() => { const i = Array.from(document.querySelectorAll('input'))
        .find(e => (e.placeholder || '').includes('商品标题组成'));
      if (!i) return null;
      i.scrollIntoView({block: 'center'});
      const r = i.getBoundingClientRect();
      return JSON.stringify({x: Math.round(r.x + r.width / 2), y: Math.round(r.y + r.height / 2)}); })()
    """
    pos = page.evaluate(js)
    if not pos:
        return "title:no-input"
    d = json.loads(pos)
    click(page, d["x"], d["y"])
    time.sleep(0.6)
    page.send("Input.dispatchKeyEvent", {"type": "rawKeyDown", "key": "a",
                                         "code": "KeyA", "windowsVirtualKeyCode": 65, "modifiers": 2})
    page.send("Input.dispatchKeyEvent", {"type": "keyUp", "key": "a",
                                         "code": "KeyA", "windowsVirtualKeyCode": 65, "modifiers": 2})
    time.sleep(0.4)
    for ch in title:
        page.send("Input.dispatchKeyEvent", {"type": "char", "text": ch})
        time.sleep(0.04)
    time.sleep(0.8)
    cur = page.evaluate("""(() => { const i = Array.from(document.querySelectorAll('input'))
        .find(e => (e.placeholder || '').includes('商品标题组成')); return i ? i.value : ''; })()""")
    return "title:" + ("ok" if cur == title else "mismatch")


def run(submit: bool = False) -> dict:
    edge = Edge(headless=False, port=PORT)
    edge.start()
    try:
        page = edge.page("about:blank")
        jspage.inject_cookies(page, "pinduoduo")
        page.goto(URL, wait="domcontentloaded", timeout=60)
        time.sleep(6)
        page.wait_ready(30)
        page.evaluate("new Promise(r=>setTimeout(r,6000))")

        steps = [set_title(page, NEW_TITLE),
                 set_select(page, "材质", MATERIAL),
                 set_select(page, "成分含量", CONTENT)]

        # 记录提交前的网络调用，用于判断是否真的发出请求
        page.evaluate("""(() => { window.__w = []; const of = window.fetch;
            window.fetch = function(...a) { window.__w.push('F ' + String(a[0])); return of.apply(this, a); };
            const ox = XMLHttpRequest.prototype.open;
            XMLHttpRequest.prototype.open = function(m, u) { window.__w.push('X ' + m + ' ' + u);
                return ox.apply(this, arguments); }; return 'ok'; })()""")

        out = {"ok": True, "steps": steps, "submitted": False}
        bad = [s for s in steps if not s.endswith(":ok")]
        if bad:
            out["warn"] = f"以下步骤未确认成功，禁止提交：{bad}"
        if submit and bad:
            out.update(ok=False, error="属性未设置成功，拒绝提交以免写入错误值")
            submit = False
        if submit:
            pos = page.evaluate(FIND_SUBMIT)
            if not pos.startswith("{"):
                out.update(ok=False, error=f"submit:{pos}")
            else:
                d = json.loads(pos)
                click(page, d["x"], d["y"])
                time.sleep(10)
                txt = page.evaluate("(document.body.innerText||'')") or ""
                reqs = page.evaluate("JSON.stringify((window.__w||[]).slice(-10))") or "[]"
                out.update(submitted=True, success="提交成功" in txt,
                           url=page.evaluate("location.href")[:120], requests=json.loads(reqs))
        shot = config.SHOTS / f"apply_fixes_{time.strftime('%H%M%S')}.png"
        page.screenshot(str(shot))
        out["shot"] = str(shot)
        return out
    finally:
        close(edge)


if __name__ == "__main__":
    print(json.dumps(run(submit="--submit" in sys.argv), ensure_ascii=False, indent=1))
