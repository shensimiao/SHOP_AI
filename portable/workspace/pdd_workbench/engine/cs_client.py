"""拼多多工作台客户端客服窗口：读聊天 + 自动发送（OCR + 真实鼠标/键盘）。

布局（工作台 1250×790，2026-11-18 实测）：
  左：会话列表  x 0-320
  中：聊天区    x 330-860，y 330-730
  右：订单/商品详情 x 860-1250
  底部：输入框 y≈735-780，发送按钮 ≈ (797, 757)
"""
from __future__ import annotations

import ctypes
import json
import subprocess
import sys
import time
from pathlib import Path

SKILL = Path(r"C:\Users\z1137\.dsh\skills\pdd-erp-automation\scripts")
if str(SKILL) not in sys.path:
    sys.path.insert(0, str(SKILL))

import pdd_ocr as O  # noqa: E402
import pdd_screen as S  # noqa: E402

u32 = ctypes.windll.user32

CHAT = (330, 330, 860, 730)
INPUT = (600, 640)
SEND_BTN = (798, 768)


def window() -> int:
    return S.find_window("拼多多工作台")


def grab(hwnd: int | None = None):
    hwnd = hwnd or window()
    return S.grab(hwnd, r"C:\Users\z1137\Desktop\sw pdd work\output\client_live.png")


def blocks(img) -> list[dict]:
    return [{"text": b.text, "x": b.x, "y": b.y, "w": b.w, "h": b.h, "conf": round(b.conf, 2)}
            for b in O.ocr_image(img)]


def chat_messages(bl: list[dict]) -> list[dict]:
    """聊天区文字块，按 y 聚合成消息行。"""
    x1, y1, x2, y2 = CHAT
    rows = [b for b in bl if x1 <= b["x"] <= x2 and y1 <= b["y"] <= y2]
    rows.sort(key=lambda b: (b["y"], b["x"]))
    lines: list[dict] = []
    for b in rows:
        if lines and abs(b["y"] - lines[-1]["y"]) <= 8:
            lines[-1]["text"] += b["text"]
            lines[-1]["x"] = min(lines[-1]["x"], b["x"])
        else:
            lines.append({"y": b["y"], "x": b["x"], "text": b["text"]})
    return lines


def read() -> dict:
    hwnd = window()
    if not hwnd:
        return {"ok": False, "error": "未找到「拼多多工作台」窗口，请先打开工作台并停在客服聊天页"}
    u32.ShowWindow(hwnd, 9)
    u32.SetWindowPos(hwnd, -1, 0, 0, 0, 0, 0x0001 | 0x0002)  # HWND_TOPMOST
    u32.SetForegroundWindow(hwnd)
    time.sleep(0.8)
    if u32.GetForegroundWindow() != hwnd:
        u32.SetWindowPos(hwnd, -2, 0, 0, 0, 0, 0x0001 | 0x0002)
        return {"ok": False, "error": "拼多多工作台未能置于前台（可能被其它窗口遮挡），请手动切到工作台客服聊天页再试"}
    img = grab(hwnd)
    u32.SetWindowPos(hwnd, -2, 0, 0, 0, 0, 0x0001 | 0x0002)  # HWND_NOTOPMOST
    bl = blocks(img)
    msgs = chat_messages(bl)
    return {"ok": True, "window": img.size, "blocks": len(bl),
            "messages": msgs[-20:], "shot": r"C:\Users\z1137\Desktop\sw pdd work\output\client_live.png"}



def in_chat_page(bl: list[dict]) -> bool:
    """判断当前是不是客服聊天页：底部要有「发送」按钮 + 输入区。"""
    has_send = any(b["text"].strip() in ("发送", "发送 ") and b["y"] > 700 for b in bl)
    return has_send


def _click(x: int, y: int, settle: float = 0.3) -> None:
    u32.SetCursorPos(int(x), int(y))
    time.sleep(0.15)
    for ev in (0x0002, 0x0004):
        u32.mouse_event(ev, 0, 0, 0, 0)
        time.sleep(0.08)
    time.sleep(settle)


def _set_clipboard(text: str) -> None:
    """用环境变量传文本给 PowerShell，避免命令行转义问题。"""
    import os
    env = {**os.environ, "CS_TXT": text}
    subprocess.run(["powershell", "-NoProfile", "-Command",
                    "Set-Clipboard -Value $env:CS_TXT"], env=env,
                   check=False, timeout=15)


def type_text(text: str) -> None:
    """剪贴板 + Ctrl+V 输入（对 Qt 控件稳定）。"""
    _set_clipboard(text)
    time.sleep(0.3)
    VK_CTRL, VK_V = 0x11, 0x56
    u32.keybd_event(VK_CTRL, 0, 0, 0)
    u32.keybd_event(VK_V, 0, 0, 0)
    time.sleep(0.05)
    u32.keybd_event(VK_V, 0, 2, 0)
    u32.keybd_event(VK_CTRL, 0, 2, 0)


def send(text: str, *, dry_run: bool = False, use_button: bool = False) -> dict:
    """点输入框 → 粘贴 → 发送（dry_run 只填不发）。"""
    hwnd = window()
    if not hwnd:
        return {"ok": False, "error": "找不到拼多多工作台窗口"}
    # 先确认停在客服聊天页，避免把字打到别的页面
    bl = blocks(grab(hwnd))
    if not in_chat_page(bl):
        return {"ok": False, "error": "当前不是客服聊天页（没看到底部「发送」按钮），已取消发送，请把工作台切回聊天页"}
    u32.ShowWindow(hwnd, 9)
    time.sleep(0.3)
    _click(*INPUT)
    time.sleep(0.4)
    type_text(text)
    time.sleep(0.5)
    if dry_run:
        return {"ok": True, "dry_run": True, "typed": text}
    if use_button:
        _click(*SEND_BTN)
    else:
        VK_ENTER = 0x0D
        u32.keybd_event(VK_ENTER, 0, 0, 0)
        u32.keybd_event(VK_ENTER, 0, 2, 0)
    time.sleep(1.0)
    return {"ok": True, "sent": text}


def shop_tabs() -> list[dict]:
    hwnd = window()
    if not hwnd:
        return []
    bl = blocks(grab(hwnd))
    tabs = []
    for b in bl:
        t = (b.get("text") or "").strip()
        if b["y"] < 50 and "神思喵" in t:
            tabs.append({"name": t, "raw": t, "x": b["x"] + b["w"] / 2, "y": 18})
    return tabs


def switch_shop(name: str) -> dict:
    """切换到指定店铺页签并读取当前会话。"""
    hwnd = window()
    if not hwnd:
        return {"ok": False, "error": "未找到拼多多工作台窗口"}
    u32.ShowWindow(hwnd, 9)
    u32.SetForegroundWindow(hwnd)
    time.sleep(0.5)
    tabs = shop_tabs()
    if not tabs:
        return {"ok": False, "error": "未识别到店铺页签"}
    hit = next((t for t in tabs if name and name in t["name"]), None)
    if not hit:
        hit = next((t for t in tabs if t["name"] in name), None)
    if not hit:
        return {"ok": False, "error": f"未找到店铺页签: {name}", "tabs": [t["name"] for t in tabs]}
    ox, oy, _w, _h = S.window_rect(hwnd)
    _click(int(ox + hit["x"]), int(oy + hit["y"]), settle=0.5)
    time.sleep(1.5)
    data = read()
    data["shop"] = hit["name"]
    return data


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "read"
    if cmd == "read":
        print(json.dumps(read(), ensure_ascii=False))
    elif cmd == "switch_shop":
        print(json.dumps(switch_shop(sys.argv[2]), ensure_ascii=False))
    elif cmd == "send":
        text = sys.argv[2]
        dry = "--dry-run" in sys.argv
        print(json.dumps(send(text, dry_run=dry), ensure_ascii=False))
