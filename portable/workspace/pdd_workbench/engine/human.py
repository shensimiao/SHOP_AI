"""拟人化鼠标操作：带缓动与随机抖动的拖拽，用于过 1688 滑块验证。

用法（需已有 9605 浏览器）：
    py -m pdd_workbench.engine.human --solve
"""
from __future__ import annotations

import json
import math
import random
import sys
import time

from ..core import cdp as C

PORT = 9605


def _page():
    for t in C.list_targets(PORT):
        if t.get("type") == "page" and "1688.com" in (t.get("url") or ""):
            return C.connect_target(PORT, t["id"])
    return None


def human_drag(p, x0: float, y0: float, x1: float, y1: float,
               steps: int = 28, jitter: float = 1.2) -> None:
    """按下 → 缓动移动（带抖动）→ 抬起。"""
    p.send("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": x0, "y": y0, "button": "none"})
    time.sleep(random.uniform(0.08, 0.2))
    p.send("Input.dispatchMouseEvent", {
        "type": "mousePressed", "x": x0, "y": y0, "button": "left", "buttons": 1, "clickCount": 1})
    time.sleep(random.uniform(0.05, 0.12))

    for i in range(1, steps + 1):
        t = i / steps
        # ease-in-out 曲线，更像人手
        e = 0.5 - 0.5 * math.cos(math.pi * t)
        x = x0 + (x1 - x0) * e + random.uniform(-jitter, jitter)
        y = y0 + (y1 - y0) * e + random.uniform(-jitter, jitter)
        p.send("Input.dispatchMouseEvent", {
            "type": "mouseMoved", "x": round(x), "y": round(y),
            "button": "left", "buttons": 1})
        time.sleep(random.uniform(0.012, 0.035))

    time.sleep(random.uniform(0.15, 0.35))
    p.send("Input.dispatchMouseEvent", {
        "type": "mouseReleased", "x": round(x1), "y": round(y1),
        "button": "left", "buttons": 0, "clickCount": 1})
    time.sleep(random.uniform(0.4, 0.8))


SLIDER_JS = """
(() => {
  const hits = [];
  const sel = ['[class*="slide"]', '[class*="drag"]', '[class*="btn_slide"]',
               '[id*="nc_"]', '[class*="nc_"]', 'span', 'div'];
  sel.forEach(s => {
    document.querySelectorAll(s).forEach(e => {
      const t = (e.textContent || '').trim();
      const cls = (e.className || '').toString();
      if (!/slide|drag|btn/i.test(cls) && t !== '>>' && !/滑块|拖动/.test(t)) return;
      const r = e.getBoundingClientRect();
      if (r.width < 20 || r.width > 120 || r.height < 20 || r.height > 120) return;
      const cs = getComputedStyle(e);
      if (cs.display === 'none' || cs.visibility === 'hidden') return;
      hits.push({cls: cls.substring(0, 40), t: t.substring(0, 10),
                 x: Math.round(r.x + r.width / 2), y: Math.round(r.y + r.height / 2),
                 w: Math.round(r.width), h: Math.round(r.height)});
    });
  });
  return JSON.stringify(hits.slice(0, 10));
})()
"""

TRACK_JS = """
(() => {
  let best = null;
  document.querySelectorAll('div,span').forEach(e => {
    const r = e.getBoundingClientRect();
    if (r.width < 200 || r.width > 420) return;
    if (r.height < 20 || r.height > 50) return;
    const cs = getComputedStyle(e);
    if (cs.borderRadius === '0px') return;
    if (!best || r.width > best.w) best = {x: Math.round(r.x), y: Math.round(r.y),
                                           w: Math.round(r.width), h: Math.round(r.height)};
  });
  return best ? JSON.stringify(best) : null;
})()
"""


def solve() -> str:
    p = _page()
    if not p:
        return "没有 1688 页面"
    txt = p.evaluate("(document.body.innerText||'')") or ""
    if "请拖动" not in txt and "完成验证" not in txt:
        return "当前没有滑块验证"

    hits = json.loads(p.evaluate(SLIDER_JS) or "[]")
    track = p.evaluate(TRACK_JS)
    if not hits:
        return f"没定位到滑块手柄 hits={hits} track={track}"
    h = hits[0]
    t = json.loads(track) if track else None

    x0, y0 = h["x"], h["y"]
    if t:
        x1 = t["x"] + t["w"] - 8
        y1 = t["y"] + t["h"] / 2
    else:
        x1 = x0 + 300
        y1 = y0
    human_drag(p, x0, y0, x1, y1)
    time.sleep(2.5)
    after = p.evaluate("(document.body.innerText||'')") or ""
    ok = "请拖动" not in after and "完成验证" not in after
    return f"拖拽 {x0},{y0} → {x1},{y1}；验证{'通过' if ok else '未通过'}（正文 {len(after)} 字符）"


if __name__ == "__main__":
    if "--solve" in sys.argv:
        print(solve())
    else:
        print("用法: --solve")
