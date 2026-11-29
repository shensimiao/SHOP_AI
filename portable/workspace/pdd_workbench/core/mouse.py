"""真实鼠标控制（唯一允许的「点击」方式）。

约定（店主定的规矩）：
  - CDP 只用来**取信息**：goto / evaluate / Network 抓包 / 读取 DOM。
  - 任何**点击或拖拽**都必须走真实鼠标（SetCursorPos + mouse_event），
    不要用 CDP 的 Input.dispatchMouseEvent——1688/Pdd 的组件能识别合成事件，
    表现是「点了没反应」或滑块永远过不去。

坐标约定：
  CSS 坐标 → 屏幕绝对坐标 = 视口原点 + CSS。
  视口原点 = (screenX + (outerWidth-innerWidth)/2, screenY + (outerHeight-innerHeight))。
  注意：页面不能注入 Emulation.setDeviceMetricsOverride，否则 innerWidth 与窗口实际
  尺寸不一致，换算会偏。
"""
from __future__ import annotations

import ctypes
import json
import math
import random
import time

u32 = ctypes.windll.user32


def viewport_origin(page) -> tuple[int, int]:
    """取页面视口左上角在屏幕上的坐标。"""
    info = json.loads(page.evaluate("""
    (() => JSON.stringify({sx: window.screenX, sy: window.screenY,
      ow: window.outerWidth, oh: window.outerHeight,
      iw: window.innerWidth, ih: window.innerHeight}))()
    """))
    left = info["sx"] + max(0, (info["ow"] - info["iw"]) // 2)
    top = info["sy"] + max(0, info["oh"] - info["ih"])
    return left, top


def click_screen(x: float, y: float, *, settle: float = 0.6) -> None:
    u32.SetCursorPos(int(x), int(y))
    time.sleep(random.uniform(0.08, 0.18))
    for ev in (0x0002, 0x0004):
        u32.mouse_event(ev, 0, 0, 0, 0)
        time.sleep(random.uniform(0.05, 0.12))
    time.sleep(settle)


def click_css(page, x: float, y: float, *, settle: float = 0.6) -> tuple[int, int]:
    """按页面 CSS 坐标点击（内部换算成屏幕坐标 + 真实鼠标）。"""
    left, top = viewport_origin(page)
    sx, sy = left + x, top + y
    click_screen(sx, sy, settle=settle)
    return sx, sy


def drag_screen(x0: float, y0: float, x1: float, y1: float, steps: int = 30) -> None:
    """真实鼠标拖拽（缓动 + 抖动）。"""
    u32.SetCursorPos(int(x0), int(y0))
    time.sleep(random.uniform(0.10, 0.25))
    u32.mouse_event(0x0002, 0, 0, 0, 0)
    time.sleep(random.uniform(0.05, 0.12))
    for i in range(1, steps + 1):
        t = i / steps
        e = 0.5 - 0.5 * math.cos(math.pi * t)
        x = x0 + (x1 - x0) * e + random.uniform(-1.0, 1.0)
        y = y0 + (y1 - y0) * e + random.uniform(-0.8, 0.8)
        u32.SetCursorPos(int(x), int(y))
        time.sleep(random.uniform(0.012, 0.030))
    time.sleep(random.uniform(0.15, 0.30))
    u32.mouse_event(0x0004, 0, 0, 0, 0)


def find_css_rect(page, text: str) -> dict | None:
    """在页面里按文本找元素中心点，返回 CSS 坐标（只读，允许用 evaluate）。"""
    expr = """
    (() => {
      const want = %s;
      let hit = null;
      document.querySelectorAll('button,a,div,span').forEach(e => {
        const t = (e.textContent || '').trim();
        if (t !== want) return;
        const b = e.getBoundingClientRect();
        if (b.width > 10 && b.height > 6) hit = {x: b.x + b.width / 2, y: b.y + b.height / 2,
                                                 w: b.width, h: b.height};
      });
      return hit ? JSON.stringify(hit) : null;
    })()
    """ % json.dumps(text)
    raw = page.evaluate(expr)
    if not raw or raw == "null":
        return None
    try:
        return json.loads(raw) if isinstance(raw, str) else raw
    except json.JSONDecodeError:
        return None
