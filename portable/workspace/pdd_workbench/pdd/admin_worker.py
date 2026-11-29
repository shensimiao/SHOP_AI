"""提权 worker：必须在管理员权限下运行，负责真正发出鼠标/键盘事件。

用法（由 cli client elevate 启动，一次 UAC）：
    python -m pdd_workbench.pdd.admin_worker

协议：轮询 logs/cmd.txt → 执行 → 写 logs/res.txt
存活标志：logs/admin_pid.txt（独立文件，避免被 res.txt 覆盖）
"""
from __future__ import annotations

import ctypes
import json
import os
import sys
import time
from ctypes import wintypes
from pathlib import Path

user32 = ctypes.windll.user32
user32.SetProcessDPIAware()

# 必须和 client.py 用同一个日志目录。之前这里算的是
# <工作区>/logs，而 client.py 用 pdd_workbench/logs，
# 结果 worker 明明就绪、调用方却一直读不到 res.txt。
try:
    import sys as _sys
    _root = str(Path(__file__).resolve().parent.parent.parent)
    if _root not in _sys.path:
        _sys.path.insert(0, _root)
    from ..core import config as _config
    LOGS = _config.LOGS
except Exception:  # noqa: BLE001
    ROOT = Path(__file__).resolve().parent.parent.parent
    LOGS = ROOT / "logs"
LOGS.mkdir(parents=True, exist_ok=True)
CMD = LOGS / "cmd.txt"
RES = LOGS / "res.txt"
PIDF = LOGS / "admin_pid.txt"

VK = {"enter": 0x0D, "esc": 0x1B, "tab": 0x09, "down": 0x28, "up": 0x26,
      "left": 0x25, "right": 0x27, "space": 0x20, "back": 0x08,
      "delete": 0x2E, "f5": 0x74}


def _find_window_by_title(title: str) -> int:
    found = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
    def cb(h, _):
        if not user32.IsWindowVisible(h):
            return True
        n = user32.GetWindowTextLengthW(h)
        if n > 0:
            b = ctypes.create_unicode_buffer(n + 1)
            user32.GetWindowTextW(h, b, n + 1)
            if title in b.value:
                r = ctypes.wintypes.RECT()
                user32.GetWindowRect(h, ctypes.byref(r))
                if r.right - r.left > 600:
                    found.append((h, b.value.strip() == title))
        return True

    user32.EnumWindows(cb, 0)
    if not found:
        return 0
    # 注意两种相反的诉求：
    #   · 微信：DSH 浏览器标题里含「微信监控插件」，且面积更大，必须精确标题优先；
    #   · 拼多多：「拼多多工作台」（客服窗口，1250x790）与
    #     「神思喵袜铺-拼多多工作台」（ERP，1550x1164）并存，ERP 才是目标，
    #     所以按面积优先。
    def area(h):
        r = wintypes.RECT()
        user32.GetWindowRect(h, ctypes.byref(r))
        return (r.right - r.left) * (r.bottom - r.top)

    if title == "微信":
        found.sort(key=lambda it: (it[1], area(it[0])), reverse=True)
    else:
        found.sort(key=lambda it: area(it[0]), reverse=True)
    return found[0][0]


def _find_window() -> int:
    h = _find_window_by_title("拼多多工作台")
    if h:
        _show(h)
    return h


def _show(hwnd) -> int:
    user32.ShowWindow(hwnd, 9)
    user32.SetForegroundWindow(hwnd)
    time.sleep(0.25)
    return hwnd


def _abs(x: int, y: int, hwnd: int | None = None) -> None:
    """窗口内相对坐标 → 屏幕绝对坐标 → 移动光标。"""
    if hwnd is None:
        hwnd = _find_window()
    if not hwnd:
        raise RuntimeError("找不到目标窗口")
    _show(hwnd)
    r = ctypes.wintypes.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(r))
    sx, sy = r.left + int(x), r.top + int(y)
    if not user32.SetCursorPos(sx, sy):
        raise PermissionError(f"SetCursorPos({sx},{sy}) 失败（UIPI）")
    time.sleep(0.12)


def do_click(x, y):
    _abs(x, y)
    user32.mouse_event(0x0002, 0, 0, 0, 0)
    time.sleep(0.05)
    user32.mouse_event(0x0004, 0, 0, 0, 0)
    time.sleep(0.15)
    return {"ok": True, "at": [x, y]}


def do_scroll(x, y, delta, n):
    _abs(x, y)
    for _ in range(int(n)):
        user32.mouse_event(0x0800, 0, 0, int(delta), 0)
        time.sleep(0.12)
    return {"ok": True}


def do_key(vk, n):
    hwnd = _find_window()
    if hwnd:
        _show(hwnd)
    for _ in range(int(n)):
        user32.keybd_event(int(vk), 0, 0, 0)
        time.sleep(0.03)
        user32.keybd_event(int(vk), 0, 0x0002, 0)
        time.sleep(0.06)
    return {"ok": True}


def _set_clipboard(text: str) -> bool:
    """写剪贴板。必须显式声明 argtypes，否则 64 位句柄会被截断。"""
    import ctypes
    from ctypes import wintypes

    u32 = ctypes.windll.user32
    k32 = ctypes.windll.kernel32
    GMEM_MOVEABLE, CF_UNICODETEXT = 0x0002, 13

    k32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    k32.GlobalAlloc.restype = wintypes.HGLOBAL
    k32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    k32.GlobalLock.restype = ctypes.c_void_p
    k32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    u32.OpenClipboard.argtypes = [wintypes.HWND]
    u32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
    u32.SetClipboardData.restype = wintypes.HANDLE

    data = text.encode("utf-16-le") + b"\x00\x00"
    h = k32.GlobalAlloc(GMEM_MOVEABLE, len(data))
    if not h:
        return False
    ptr = k32.GlobalLock(h)
    if not ptr:
        return False
    ctypes.memmove(ptr, data, len(data))
    k32.GlobalUnlock(h)
    if not u32.OpenClipboard(None):
        return False
    u32.EmptyClipboard()
    u32.SetClipboardData(CF_UNICODETEXT, h)
    u32.CloseClipboard()
    return True


def do_type(text: str):
    """输入文字。

    走剪贴板而不是 keybd_event：PDD 客户端是 Qt 自绘控件，
    实测 Unicode 字符注入完全不进输入框（微信当初也是这个毛病，
    最后同样是靠粘贴解决的）。
    """
    hwnd = _find_window()
    if hwnd:
        _show(hwnd)
    if _set_clipboard(text):
        time.sleep(0.25)
        user32.keybd_event(0x11, 0, 0, 0)          # Ctrl down
        user32.keybd_event(0x56, 0, 0, 0)          # V down
        time.sleep(0.08)
        user32.keybd_event(0x56, 0, 0x0002, 0)     # V up
        user32.keybd_event(0x11, 0, 0x0002, 0)     # Ctrl up
        time.sleep(0.3)
        return {"ok": True, "len": len(text), "via": "clipboard"}

    # 兜底：剪贴板不可用时退回字符注入
    KEYEVENTF_UNICODE, KEYEVENTF_KEYUP = 0x0004, 0x0002
    for ch in text:
        user32.keybd_event(0, ord(ch), KEYEVENTF_UNICODE, 0)
        user32.keybd_event(0, ord(ch), KEYEVENTF_UNICODE | KEYEVENTF_KEYUP, 0)
        time.sleep(0.02)
    return {"ok": True, "len": len(text), "via": "keybd_event"}


def _set_clipboard_image(path: str) -> bool:
    """把 PNG 放进剪贴板（CF_DIB）。"""
    import ctypes
    import io
    from ctypes import wintypes
    from PIL import Image

    u32 = ctypes.windll.user32
    k32 = ctypes.windll.kernel32
    GMEM_MOVEABLE, CF_DIB = 0x0002, 8

    k32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    k32.GlobalAlloc.restype = wintypes.HGLOBAL
    k32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    k32.GlobalLock.restype = ctypes.c_void_p
    k32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    u32.OpenClipboard.argtypes = [wintypes.HWND]
    u32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
    u32.SetClipboardData.restype = wintypes.HANDLE

    img = Image.open(path).convert("RGB")
    buf = io.BytesIO()
    img.save(buf, "BMP")
    data = buf.getvalue()[14:]        # 去掉 BITMAPFILEHEADER，剩下就是 DIB

    h = k32.GlobalAlloc(GMEM_MOVEABLE, len(data))
    if not h:
        return False
    ptr = k32.GlobalLock(h)
    if not ptr:
        return False
    ctypes.memmove(ptr, data, len(data))
    k32.GlobalUnlock(h)
    if not u32.OpenClipboard(None):
        return False
    u32.EmptyClipboard()
    u32.SetClipboardData(CF_DIB, h)
    u32.CloseClipboard()
    return True


def do_paste_focus(spec: dict):
    """把文字直接粘到「当前焦点控件」，不做任何点击。

    原生文件对话框（打开/另存为）一弹出，焦点就在文件名输入框里，
    这时点击反而会打乱焦点，只能直接粘贴。
    """
    text = spec.get("text", "")
    if not _set_clipboard(text):
        return {"error": "写剪贴板失败"}
    time.sleep(0.3)
    user32.keybd_event(0x11, 0, 0, 0)
    user32.keybd_event(0x56, 0, 0, 0)
    time.sleep(0.08)
    user32.keybd_event(0x56, 0, 0x0002, 0)
    user32.keybd_event(0x11, 0, 0x0002, 0)
    time.sleep(0.5)
    if spec.get("enter"):
        user32.keybd_event(0x0D, 0, 0, 0)
        time.sleep(0.06)
        user32.keybd_event(0x0D, 0, 0x0002, 0)
        time.sleep(0.6)
    return {"ok": True, "len": len(text), "enter": bool(spec.get("enter"))}


def do_paste_image(spec: dict):
    """把图片粘贴到任意窗口（例如微信输入框）。"""
    title = spec.get("window") or "微信"
    path = spec.get("path") or ""
    hwnd = _find_window_by_title(title)
    if not hwnd:
        return {"error": f"找不到窗口「{title}」"}
    if not path:
        return {"error": "缺少 path"}
    _show(hwnd)
    time.sleep(0.4)
    _abs(int(spec.get("x", 0)), int(spec.get("y", 0)), hwnd)
    user32.mouse_event(0x0002, 0, 0, 0, 0)
    time.sleep(0.08)
    user32.mouse_event(0x0004, 0, 0, 0, 0)
    time.sleep(0.5)

    if not _set_clipboard_image(path):
        return {"error": "设置图片剪贴板失败"}
    time.sleep(0.4)
    user32.keybd_event(0x11, 0, 0, 0)
    user32.keybd_event(0x56, 0, 0, 0)
    time.sleep(0.1)
    user32.keybd_event(0x56, 0, 0x0002, 0)
    user32.keybd_event(0x11, 0, 0x0002, 0)
    time.sleep(0.8)

    if spec.get("enter"):
        user32.keybd_event(0x0D, 0, 0, 0)
        time.sleep(0.06)
        user32.keybd_event(0x0D, 0, 0x0002, 0)
        time.sleep(0.6)
    return {"ok": True, "window": title, "path": path}


def do_paste(spec: dict):
    """向任意窗口的输入框粘贴文字并可选回车。

    为什么要走提权进程：一旦本 worker 在前台，普通权限的 DSH 进程
    连 SetCursorPos 都会被 UIPI 拒绝（实测光标完全动不了），
    所以微信发送也必须借这里的手。
    """
    title = spec.get("window") or "拼多多工作台"
    hwnd = _find_window_by_title(title)
    if not hwnd:
        return {"error": f"找不到窗口「{title}」"}
    _show(hwnd)
    time.sleep(0.4)
    _abs(int(spec.get("x", 0)), int(spec.get("y", 0)), hwnd)
    user32.mouse_event(0x0002, 0, 0, 0, 0)
    time.sleep(0.08)
    user32.mouse_event(0x0004, 0, 0, 0, 0)
    time.sleep(0.5)

    text = spec.get("text", "")
    if not _set_clipboard(text):
        return {"error": "写剪贴板失败"}
    time.sleep(0.25)
    user32.keybd_event(0x11, 0, 0, 0)
    user32.keybd_event(0x56, 0, 0, 0)
    time.sleep(0.08)
    user32.keybd_event(0x56, 0, 0x0002, 0)
    user32.keybd_event(0x11, 0, 0x0002, 0)
    time.sleep(0.6)

    if spec.get("enter"):
        user32.keybd_event(0x0D, 0, 0, 0)
        time.sleep(0.06)
        user32.keybd_event(0x0D, 0, 0x0002, 0)
        time.sleep(0.5)
    return {"ok": True, "window": title, "len": len(text),
            "enter": bool(spec.get("enter"))}


def do_show(title_keyword: str = "拼多多工作台"):
    """把最小化的工作台窗口恢复并置前（普通进程做不到，会被 UIPI 拦）。"""
    import ctypes
    from ctypes import wintypes

    u32 = ctypes.windll.user32
    found = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
    def cb(hwnd, _):
        n = u32.GetWindowTextLengthW(hwnd)
        if n <= 0:
            return True
        buf = ctypes.create_unicode_buffer(n + 1)
        u32.GetWindowTextW(hwnd, buf, n + 1)
        if title_keyword in buf.value:
            found.append(hwnd)
        return True

    u32.EnumWindows(cb, 0)
    if not found:
        return {"error": "没找到窗口"}
    for hwnd in found:
        u32.ShowWindow(hwnd, 9)          # SW_RESTORE
        u32.SetForegroundWindow(hwnd)
        u32.BringWindowToTop(hwnd)
    return {"ok": True, "hwnds": found}


def do_move(x, y):
    _abs(x, y)
    return {"ok": True}


def main() -> int:
    # 单实例
    _kill_stale()
    PIDF.write_text(str(os.getpid()), encoding="utf-8")
    RES.write_text(json.dumps({"ready": True, "pid": os.getpid()}),
                   encoding="utf-8")
    print(f"[admin_worker] 就绪 pid={os.getpid()}", flush=True)

    last_mtime = 0.0
    while True:
        try:
            if CMD.exists():
                mt = CMD.stat().st_mtime
                if mt > last_mtime:
                    last_mtime = mt
                    try:
                        spec = json.loads(CMD.read_text(encoding="utf-8"))
                    except (json.JSONDecodeError, OSError):
                        time.sleep(0.2)
                        continue
                    op = spec.get("op")
                    try:
                        if op == "click":
                            out = do_click(spec["x"], spec["y"])
                        elif op == "scroll":
                            out = do_scroll(spec.get("x", 600), spec.get("y", 900),
                                            spec.get("delta", -200), spec.get("n", 1))
                        elif op == "key":
                            out = do_key(spec["vk"], spec.get("n", 1))
                        elif op == "type":
                            out = do_type(spec.get("text", ""))
                        elif op == "paste_focus":
                            out = do_paste_focus(spec)
                        elif op == "paste_image":
                            out = do_paste_image(spec)
                        elif op == "paste":
                            out = do_paste(spec)
                        elif op == "move":
                            out = do_move(spec["x"], spec["y"])
                        elif op == "show":
                            out = do_show(spec.get("title", "拼多多工作台"))
                        elif op == "quit":
                            RES.write_text(json.dumps({"ready": False}),
                                           encoding="utf-8")
                            return 0
                        else:
                            out = {"error": f"unknown op {op}"}
                    except Exception as e:  # noqa: BLE001
                        out = {"error": f"{e.__class__.__name__}: {e}"}
                    out["cmd"] = spec
                    out["ready"] = True
                    RES.write_text(json.dumps(out, ensure_ascii=False),
                                   encoding="utf-8")
            time.sleep(0.08)
        except KeyboardInterrupt:
            break
        except Exception:  # noqa: BLE001
            time.sleep(0.5)
    return 0


def _kill_stale() -> None:
    try:
        pid = int(PIDF.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return
    k = ctypes.windll.kernel32
    h = k.OpenProcess(0x1000, False, pid)
    if not h:
        return
    code = ctypes.c_ulong(0)
    k.GetExitCodeProcess(h, ctypes.byref(code))
    k.CloseHandle(h)
    if code.value == 259:  # STILL_ACTIVE
        try:
            os.kill(pid, 9)
            time.sleep(0.3)
        except OSError:
            pass


if __name__ == "__main__":
    sys.exit(main())
