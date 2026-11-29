# -*- coding: utf-8 -*-
"""多店铺扫描：列出拼多多工作台各店铺页签、超时提醒、最后一条买家消息（只读，不回复）。"""
from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path

from . import cs_client as C

S = C.S
SYSTEM_RE = re.compile(r"服务用语|了解更多|机器人|快捷回复|请输入|点击左侧|窗口最大化|商品推荐|查询消费者|小额打款|小额收款|已读|未读|^发送$|^\d{4}年|^新新")


def _window_local_to_screen(hwnd: int, x: float, y: float) -> tuple[int, int]:
    ox, oy, _w, _h = S.window_rect(hwnd)
    return int(ox + x), int(oy + y)


def scan() -> dict:
    hwnd = C.window()
    if not hwnd:
        return {"ok": False, "error": "未找到拼多多工作台窗口"}
    C.u32.ShowWindow(hwnd, 9)
    C.u32.SetForegroundWindow(hwnd)
    time.sleep(0.6)

    img = C.grab(hwnd)
    blocks = C.blocks(img)
    tabs = []
    for b in blocks:
        t = (b.get("text") or "").strip()
        if b["y"] < 50 and "神思喵" in t:
            clean = re.sub(r"\d+$", "", t)
            tabs.append({"name": clean, "raw": t, "x": b["x"] + b["w"] / 2, "y": 18})
    if not tabs:
        return {"ok": False, "error": "未识别到店铺页签", "blocks": [b["text"] for b in blocks[:20]]}

    result = []
    for tab in tabs:
        sx, sy = _window_local_to_screen(hwnd, tab["x"], tab["y"])
        C._click(sx, sy, settle=0.4)
        time.sleep(1.6)
        shot = C.grab(hwnd)
        bl = C.blocks(shot)
        msgs = C.chat_messages(bl)
        buyer = [m for m in msgs if (m.get("x") or 0) < 620 and (m.get("text") or "").strip()
                 and not SYSTEM_RE.search(m["text"])]
        timeout = ""
        best = 9999
        for b in bl:
            text = b.get("text") or ""
            if b["y"] < 50 and "超时" in text:
                d = abs((b["x"] + b["w"] / 2) - tab["x"])
                if d < best:
                    best = d
                    timeout = text
        result.append({
            "shop": tab["name"],
            "timeout": timeout,
            "last_buyer": (buyer[-1]["text"] if buyer else ""),
            "recent": [m["text"] for m in buyer[-3:]],
        })

    # 恢复第一个页签
    first = tabs[0]
    sx, sy = _window_local_to_screen(hwnd, first["x"], first["y"])
    C._click(sx, sy, settle=0.3)
    return {"ok": True, "at": time.strftime("%Y-%m-%d %H:%M:%S"), "shops": result}


if __name__ == "__main__":
    print(json.dumps(scan(), ensure_ascii=False, indent=1))
