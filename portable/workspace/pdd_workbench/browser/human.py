# -*- coding: utf-8 -*-
"""拟人化鼠标/键盘：贝塞尔轨迹、随机延迟、分段滚动。"""
from __future__ import annotations

import math
import random
import time


def pause(a: float = 0.25, b: float = 0.9) -> None:
    time.sleep(random.uniform(a, b))


def _bezier(p0, p1, p2, p3, t):
    u = 1 - t
    x = u ** 3 * p0[0] + 3 * u ** 2 * t * p1[0] + 3 * u * t ** 2 * p2[0] + t ** 3 * p3[0]
    y = u ** 3 * p0[1] + 3 * u ** 2 * t * p1[1] + 3 * u * t ** 2 * p2[1] + t ** 3 * p3[1]
    return x, y


def move(page, x: float, y: float, steps: int | None = None) -> None:
    """从当前位置沿贝塞尔轨迹移动到 (x,y)。"""
    try:
        cur = page.evaluate("({x: window.__mx || 0, y: window.__my || 0})")
        sx, sy = float(cur.get("x", 0)), float(cur.get("y", 0))
    except Exception:
        sx, sy = 0.0, 0.0
    if steps is None:
        steps = random.randint(18, 34)
    c1 = (sx + (x - sx) * random.uniform(0.15, 0.45) + random.randint(-40, 40),
          sy + (y - sy) * random.uniform(0.0, 0.2) + random.randint(-40, 40))
    c2 = (sx + (x - sx) * random.uniform(0.55, 0.85) + random.randint(-40, 40),
          sy + (y - sy) * random.uniform(0.8, 1.0) + random.randint(-40, 40))
    for i in range(1, steps + 1):
        t = i / steps
        t = t * t * (3 - 2 * t)  # ease-in-out
        px, py = _bezier((sx, sy), c1, c2, (x, y), t)
        page.send("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": int(px), "y": int(py), "buttons": 0})
        time.sleep(random.uniform(0.004, 0.016))
    try:
        page.evaluate("(() => { window.__mx = %s; window.__my = %s; })()" % (int(x), int(y)))
    except Exception:
        pass


def click(page, x: float, y: float, button: str = "left") -> None:
    move(page, x, y)
    pause(0.12, 0.35)
    page.send("Input.dispatchMouseEvent", {"type": "mousePressed", "x": int(x), "y": int(y), "button": button, "clickCount": 1})
    time.sleep(random.uniform(0.06, 0.14))
    page.send("Input.dispatchMouseEvent", {"type": "mouseReleased", "x": int(x), "y": int(y), "button": button, "clickCount": 1})
    pause(0.2, 0.6)


def scroll(page, x: float, y: float, delta: int = 480) -> None:
    move(page, x, y)
    pause(0.1, 0.3)
    total = abs(delta)
    sign = 1 if delta > 0 else -1
    while total > 0:
        step = min(total, random.randint(80, 160))
        page.send("Input.dispatchMouseEvent", {"type": "mouseWheel", "x": int(x), "y": int(y), "deltaX": 0, "deltaY": sign * step})
        total -= step
        time.sleep(random.uniform(0.03, 0.09))


def type_text(page, text: str, per_char=(0.04, 0.12)) -> None:
    for ch in text:
        page.send("Input.insertText", {"text": ch})
        time.sleep(random.uniform(*per_char))
