"""微信渠道：常驻监控 + 发送回复。

监控后台每 5 秒 OCR 一次会话列表，有新消息就写进 data/wechat/inbox.jsonl。
同时用 sessions 的定时提醒把 agent 唤醒去看 inbox，这样人不在电脑前也能收到。
"""
from __future__ import annotations

import json
import os
import time
from datetime import datetime

from . import monitor
from ..core.logging import log, warn

TARGET_FILE = monitor.OUT / "target.json"


def selected_target() -> str:
    """当前目标联系人：环境变量 > data/wechat/target.json > God of Cat。"""
    env = (os.environ.get("WECHAT_TARGET") or "").strip()
    if env:
        return env
    try:
        data = json.loads(TARGET_FILE.read_text(encoding="utf-8"))
        t = str(data.get("target") or "").strip()
        if t:
            return t
    except Exception:
        pass
    return "God of Cat"

# 基准布局：微信窗口 906x650 时量的坐标（旧常量就是按这个尺寸实测的）。
# 窗口被拉大/缩小后旧常量会点偏（点到聊天区里，粘贴不上），所以统一换算。
_BASE_W, _BASE_H = 906, 650


def _geom(hwnd: int) -> dict:
    """按当前窗口尺寸换算输入框/发送按钮/聊天区的坐标。"""
    x1, y1, x2, y2 = monitor.window_rect(hwnd)
    w, h = x2 - x1, y2 - y1
    w = max(w, _BASE_W)
    h = max(h, _BASE_H)

    def sx(x: float) -> int:  # 左侧会话列表宽度固定，右侧按剩余宽度等比
        return int(305 + (x - 305) * (w - 305) / (_BASE_W - 305))

    def sy(y: float) -> int:  # 纵向以窗口底边为基准
        return int(h - (_BASE_H - y))

    return {
        "w": w, "h": h,
        "input": (sx(560), sy(545)),
        "send_box": (sx(806), sy(586), sx(890), sy(622)),
        "input_box": (305, sy(430), w - 16, sy(645)),
        "conv_box": (305, 70, w - 10, sy(485)),
    }


def watch(interval: float = 5.0, target: str = "God of Cat",
          until: str | None = None) -> dict:
    """常驻监控。until='21:00' 表示跑到当天该时刻。"""
    deadline = None
    if until:
        hh, mm = (int(x) for x in until.split(":"))
        now = datetime.now()
        deadline = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if deadline <= now:
            deadline = deadline.replace(day=now.day + 1)

    log(f"微信监控启动：目标「{target}」，每 {interval}s 一次", "wechat")
    rounds = 0
    misses = 0
    last_err = None

    while True:
        if deadline and datetime.now() >= deadline:
            log("到达截止时间，监控结束", "wechat")
            break
        rounds += 1
        try:
            r = monitor.poll_once(target)
            if not r.get("ok"):
                misses += 1
                if r.get("error") != last_err:
                    warn(f"监控异常: {r.get('error')}", "wechat")
                    last_err = r.get("error")
            else:
                misses = 0
                last_err = None
                if r.get("new"):
                    tag = "新消息" if r.get("prev_preview") != "" else "基线"
                    log(f"[{tag}] {r['preview'][:60]} 未读={r.get('red')}", "wechat")
        except Exception as e:  # noqa: BLE001
            warn(f"监控循环出错: {e}", "wechat")
        time.sleep(interval)

    return {"rounds": rounds}


def send(text: str, target: str | None = None) -> dict:
    """往当前打开的会话发一条消息。

    两条硬性约束：
      1. 聊天区顶部必须确认是目标联系人，避免发错人
      2. 用「剪贴板 + Ctrl+V」而不是 SendInput 逐字输入 —— 实测
         微信的 Qt 输入框收不到 SendInput 的 Unicode 字符（输入框
         一直停在占位符状态），但粘贴能正常进去。
    """
    target = (target or "").strip()
    target = selected_target() if target in ("", "God of Cat") else target
    import ctypes
    from ctypes import wintypes

    import os as _os
    _t0 = time.time()

    def _dbg(msg: str) -> None:
        if _os.environ.get("WECHAT_SEND_DEBUG") == "1":
            print(f"[send {time.time() - _t0:5.2f}s] {msg}",
                  file=__import__("sys").stderr, flush=True)

    hwnd = monitor.find_window()
    if not hwnd:
        return {"ok": False, "error": "微信窗口没找到"}

    g = _geom(hwnd)
    _dbg(f"geom w={g['w']} h={g['h']} input={g['input']}")

    img = monitor.grab(hwnd)
    hdr = monitor.header_name(img).replace(" ", "")
    _dbg(f"header={hdr!r}")
    if target.replace(" ", "") not in hdr:
        return {"ok": False,
                "error": f"当前打开的是「{hdr}」，不是目标联系人，拒绝发送"}

    # 优先走提权 worker：它一旦在前台，本进程连 SetCursorPos 都会被
    # UIPI 拒绝（实测光标完全不动），自己发必然失败。
    # 注意：worker 一旦成功就绝不能继续往下走。
    # 之前校验那步抛异常会被 except 吞掉，接着又跑一遍老路径，
    # 结果同一条消息发了两遍。
    worker_done = False
    worker_result = None
    try:
        from ..pdd import client as _pc
        if _pc.worker_alive():
            r = _pc.paste("微信", g["input"][0], g["input"][1], text, enter=True)
            if r.get("ok"):
                worker_done = True
                monitor.record_sent(text)
                worker_result = {"ok": True, "via": "worker"}
    except Exception:  # noqa: BLE001
        worker_done = False

    if worker_done:
        try:
            time.sleep(1.2)
            conv = monitor.read_conversation(monitor.grab(hwnd), g["conv_box"])
            mid = len(text) // 2
            probe = (text[mid:mid + 8] or text[:8]).strip()
            worker_result["sent"] = bool(probe) and probe in conv
            worker_result["conversation_tail"] = conv[-160:]
        except Exception:  # noqa: BLE001
            worker_result["sent"] = None
        return worker_result

    x1, y1, _x2, _y2 = monitor.window_rect(hwnd)
    ix, iy = x1 + g["input"][0], y1 + g["input"][1]
    _dbg("worker 分支已跳过")

    u32 = ctypes.windll.user32
    k32 = ctypes.windll.kernel32

    # 强制前台：SetForegroundWindow 单独调用经常被前台锁挡掉
    fg = u32.GetForegroundWindow()
    tid_fg = u32.GetWindowThreadProcessId(fg, None)
    tid_me = k32.GetCurrentThreadId()
    u32.AttachThreadInput(tid_me, tid_fg, True)
    u32.ShowWindow(wintypes.HWND(hwnd), 9)
    u32.SetForegroundWindow(wintypes.HWND(hwnd))
    u32.BringWindowToTop(wintypes.HWND(hwnd))
    u32.AttachThreadInput(tid_me, tid_fg, False)
    time.sleep(0.8)
    _dbg("前台已切换")

    u32.SetCursorPos(ix, iy)
    time.sleep(0.25)
    for ev in (0x0002, 0x0004):
        u32.mouse_event(ev, 0, 0, 0, 0)
        time.sleep(0.12)
    time.sleep(0.5)
    _dbg("已点输入框")

    # 输入框是多行的，正文一长首行就被顶到更上面。所以校验区域留足高度，
    # 并且用「粘贴前后是否变化」判断，不要拿正文前 8 个字比对——
    # 折行后前缀可能根本不在同一行。
    box = g["input_box"]
    before = [ln["text"] for ln in monitor.ocr_lines(monitor.grab(hwnd), box)]
    _dbg("before OCR 完成")

    # 注意：这里只能由下面的循环粘贴一次。之前这里先贴一遍、循环里 attempt 0
    # 又贴一遍，店主每条回复都收到重复内容（2026-11-13 实测修复）。
    ok_paste = False
    after_lines = before
    for attempt in range(3):
        if attempt:
            _clear_input()
            time.sleep(0.4)
        _set_clipboard(text)
        time.sleep(0.3)
        _chord(0x11, 0x56)          # Ctrl+V
        time.sleep(0.8)
        # 主判据：输入框有内容时右下角「发送」按钮会从灰变绿。
        # 用颜色判断比 OCR 快一个数量级（OCR 单次 1~3s，颜色 0.2s），
        # 也避开了 OCR 把正文认错导致的「其实贴上了却判成失败 → 重贴」。
        if _send_button_green(hwnd, g["send_box"]):
            ok_paste = True
            after_lines = []
            _dbg(f"attempt{attempt}: green ok")
            break
        _dbg(f"attempt{attempt}: not green, fallback OCR")
        after_lines = [ln["text"] for ln in monitor.ocr_lines(monitor.grab(hwnd), box)]
        joined = "".join(after_lines)
        probe = text[len(text) // 2:len(text) // 2 + 6].strip() or text[:6]
        if (after_lines != before and probe in joined) or (
            after_lines != before and any("语音输入" not in t for t in after_lines)
        ):
            ok_paste = True
            break
        # 重新点一次输入框，确保焦点在
        u32.SetCursorPos(ix, iy)
        time.sleep(0.15)
        for ev in (0x0002, 0x0004):
            u32.mouse_event(ev, 0, 0, 0, 0)
            time.sleep(0.1)
        time.sleep(0.4)

    if not ok_paste:
        return {"ok": False, "error": "粘贴失败（剪贴板可能被占用）",
                "box": after_lines[:6]}
    _dbg("pasted")

    # 发出去之前先记账：监控侧据此把自己的消息从「收到」里排除，
    # 否则会自我循环（我回一条 → 被当新消息 → 再回一条）
    monitor.record_sent(text)

    _press_enter()
    time.sleep(1.2)
    _dbg("enter pressed")

    conv = monitor.read_conversation(monitor.grab(hwnd), g["conv_box"])
    _dbg(f"conversation read len={len(conv)}")
    # 长消息会被折成好几行，任何固定位置的长片段都可能跨行断裂。
    # 所以取多个 6 字短片段，命中任意一个就算发出去了。
    probes = []
    n = len(text)
    for frac in (0.1, 0.3, 0.5, 0.7, 0.9):
        i = min(n - 1, max(0, int(n * frac)))
        seg = text[i:i + 6].strip()
        if len(seg) >= 4:
            probes.append(seg)
    hit = [p for p in probes if p in conv]
    return {"ok": True, "sent": bool(hit),
            "probes": probes, "hits": hit,
            "conversation_tail": conv[-160:]}


def _set_clipboard(text: str) -> None:
    """用 ctypes 写剪贴板（避免起一个 powershell 进程）。

    注意：必须显式声明 argtypes/restype，否则 64 位句柄会被当成
    32 位 int 传递，报 OverflowError: int too long to convert。
    """
    import ctypes
    from ctypes import wintypes

    u32 = ctypes.windll.user32
    k32 = ctypes.windll.kernel32

    GMEM_MOVEABLE = 0x0002
    CF_UNICODETEXT = 13

    k32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    k32.GlobalAlloc.restype = wintypes.HGLOBAL
    k32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    k32.GlobalLock.restype = ctypes.c_void_p
    k32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    k32.GlobalUnlock.restype = wintypes.BOOL

    u32.OpenClipboard.argtypes = [wintypes.HWND]
    u32.OpenClipboard.restype = wintypes.BOOL
    u32.EmptyClipboard.restype = wintypes.BOOL
    u32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
    u32.SetClipboardData.restype = wintypes.HANDLE
    u32.CloseClipboard.restype = wintypes.BOOL

    data = text.encode("utf-16-le") + b"\x00\x00"
    h = k32.GlobalAlloc(GMEM_MOVEABLE, len(data))
    if not h:
        return
    p = k32.GlobalLock(h)
    if not p:
        return
    ctypes.memmove(p, data, len(data))
    k32.GlobalUnlock(h)

    if not u32.OpenClipboard(None):
        return
    u32.EmptyClipboard()
    u32.SetClipboardData(CF_UNICODETEXT, h)
    u32.CloseClipboard()


def _chord(mod_vk: int, key_vk: int) -> None:
    import ctypes

    u32 = ctypes.windll.user32
    u32.keybd_event(mod_vk, 0, 0, 0)
    u32.keybd_event(key_vk, 0, 0, 0)
    ctypes.windll.user32.keybd_event(key_vk, 0, 2, 0)
    u32.keybd_event(mod_vk, 0, 2, 0)


def _clear_input() -> None:
    """清空微信输入框（Ctrl+A 再 Delete），用于粘贴重试前防止重复贴入。"""
    _chord(0x11, 0x41)          # Ctrl+A
    time.sleep(0.2)
    _press_key(0x2E)            # VK_DELETE


def _send_button_green(hwnd: int, box=(806, 586, 890, 622)) -> bool:
    """右下角「发送」按钮是否变绿（= 输入框里有内容）。

    微信输入框为空时按钮是浅灰描边，有内容才填成 #07C160 绿。
    取按钮中部一小块统计绿像素占比，比 OCR 快且不受文字识别误差影响。
    """
    try:
        img = monitor.grab(hwnd).convert("RGB").crop(box)
    except Exception:  # noqa: BLE001
        return False
    px = list(img.getdata())
    if not px:
        return False
    green = sum(1 for r, g, b in px if g > 110 and g - r > 40 and g - b > 25)
    # 实测：有文字时绿像素约 38%，空输入框 0%。阈值取 0.20 留足余量。
    return green / len(px) > 0.20


def _press_key(vk: int) -> None:
    import ctypes

    u32 = ctypes.windll.user32
    u32.keybd_event(vk, 0, 0, 0)
    u32.keybd_event(vk, 0, 2, 0)


def _press_enter() -> None:
    import ctypes

    user32 = ctypes.windll.user32
    VK_RETURN = 0x0D
    user32.keybd_event(VK_RETURN, 0, 0, 0)
    ctypes.windll.user32.keybd_event(VK_RETURN, 0, 2, 0)


def _set_clipboard_image(path: str) -> bool:
    """把图片放进剪贴板（CF_DIB），用于无提权 worker 时贴图。"""
    import io

    import win32clipboard
    from PIL import Image

    img = Image.open(path).convert('RGB')
    buf = io.BytesIO()
    img.save(buf, 'BMP')
    data = buf.getvalue()[14:]      # 去掉 14 字节 BMP 文件头，剩下 DIB
    win32clipboard.OpenClipboard()
    try:
        win32clipboard.EmptyClipboard()
        win32clipboard.SetClipboardData(win32clipboard.CF_DIB, data)
    finally:
        win32clipboard.CloseClipboard()
    return True


def send_image(path: str, target: str = "God of Cat",
               caption: str = "") -> dict:
    """把图片发到微信。

    有提权 worker 时走 worker；没有就走本进程的「剪贴板 + Ctrl+V」。
    微信是普通权限进程，本进程贴图是可行的（PDD 客户端才必须走 worker）。
    """
    from pathlib import Path

    import ctypes
    from ctypes import wintypes

    from ..pdd import client as pc

    p = Path(path)
    if not p.exists():
        return {"ok": False, "error": f"文件不存在: {path}"}

    hwnd = monitor.find_window()
    if not hwnd:
        return {"ok": False, "error": "微信窗口没找到"}
    hdr = monitor.header_name(monitor.grab(hwnd)).replace(" ", "")
    if target.replace(" ", "") not in hdr:
        return {"ok": False, "error": f"当前是「{hdr}」，不是目标联系人"}

    if pc.worker_alive():
        r = pc._send({"op": "paste_image", "window": "微信", "x": 560, "y": 545,
                      "path": str(p), "enter": bool(caption)}, timeout=30.0)
        if r.get("ok"):
            if caption:
                time.sleep(1.2)
                pc.paste("微信", 560, 545, caption, enter=True)
                monitor.record_sent(caption)
            return {"ok": True, "path": str(p), "caption": caption, "via": "worker"}
        # worker 失败就继续走本进程

    x1, y1, _x2, _y2 = monitor.window_rect(hwnd)
    ix, iy = x1 + 560, y1 + 545
    u32 = ctypes.windll.user32
    k32 = ctypes.windll.kernel32
    fg = u32.GetForegroundWindow()
    tid_fg = u32.GetWindowThreadProcessId(fg, None)
    tid_me = k32.GetCurrentThreadId()
    u32.AttachThreadInput(tid_me, tid_fg, True)
    u32.ShowWindow(wintypes.HWND(hwnd), 9)
    u32.SetForegroundWindow(wintypes.HWND(hwnd))
    u32.BringWindowToTop(wintypes.HWND(hwnd))
    u32.AttachThreadInput(tid_me, tid_fg, False)
    time.sleep(0.8)
    u32.SetCursorPos(ix, iy)
    time.sleep(0.2)
    for ev in (0x0002, 0x0004):
        u32.mouse_event(ev, 0, 0, 0, 0)
        time.sleep(0.1)
    time.sleep(0.4)

    _set_clipboard_image(str(p))
    time.sleep(0.3)
    _chord(0x11, 0x56)
    time.sleep(1.5)
    _press_enter()
    time.sleep(1.5)
    monitor.record_sent("[图片]")

    if caption:
        time.sleep(0.8)
        res = send(caption, target=target)
        return {"ok": res.get("ok", False), "path": str(p), "caption": caption,
                "via": "local", "caption_result": res}
    return {"ok": True, "path": str(p), "via": "local"}
