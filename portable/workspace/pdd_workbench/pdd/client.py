"""拼多多桌面客户端（pddwebworkbench.exe）自动化：截图 + OCR + 提权输入。

⚠ 前提：客户端以 High 完整性运行，普通进程的输入会被 UIPI 静默丢弃。
必须先用 `python -m pdd_workbench.cli client elevate` 起一个管理员 worker
（会弹一次 UAC）。若无法提权，本模块会明确报错而不是"静默失败"。
"""
from __future__ import annotations

import ctypes
import json
import time
from ctypes import wintypes
from pathlib import Path

from ..core import config
from ..core.logging import debug, error, log, warn

user32 = ctypes.windll.user32
user32.SetProcessDPIAware()

_LOGS = config.LOGS
CMD = _LOGS / "cmd.txt"
RES = _LOGS / "res.txt"
PIDF = _LOGS / "admin_pid.txt"


# ---------------------------------------------------------------- 窗口

class RECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


def find_window(title: str | None = None) -> int:
    title = title or config.get("pdd_client", "window_title",
                                default="拼多多工作台")
    found = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
    def _cb(hwnd, _):
        if not user32.IsWindowVisible(hwnd):
            return True
        n = user32.GetWindowTextLengthW(hwnd)
        if n <= 0:
            return True
        buf = ctypes.create_unicode_buffer(n + 1)
        user32.GetWindowTextW(hwnd, buf, n + 1)
        if title in buf.value:
            r = RECT()
            user32.GetWindowRect(hwnd, ctypes.byref(r))
            # 过滤掉只有几十像素的悬浮窗
            if (r.right - r.left) > 600:
                found.append(hwnd)
        return True

    user32.EnumWindows(_cb, 0)
    if not found:
        return 0
    # 同时存在「拼多多工作台」(客服，1250x790) 与
    # 「神思喵袜铺-拼多多工作台」(ERP，1550x1164) 时，要取真正的主窗口 →
    # 按面积从大到小排，ERP 会胜出。
    def _area(hwnd):
        r = RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(r))
        return (r.right - r.left) * (r.bottom - r.top)

    found.sort(key=_area, reverse=True)
    return found[0]


def diagnose() -> dict:
    """诊断客户端窗口状态。

    不能只报「未找到窗口」——实测客户端可能正在运行，但主窗口被最小化到
    托盘（坐标 -32000,-32000、尺寸 160x28），find_window 会因为尺寸过滤
    返回 0，看起来像没开。这种情况和「真的没启动」处理方式完全不同。
    """
    title = config.get("pdd_client", "window_title", default="拼多多工作台")
    out = {"running": False, "windows": [], "state": "unknown", "hwnd": 0}

    @ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
    def _cb(hwnd, _):
        n = user32.GetWindowTextLengthW(hwnd)
        if n <= 0:
            return True
        buf = ctypes.create_unicode_buffer(n + 1)
        user32.GetWindowTextW(hwnd, buf, n + 1)
        if title not in buf.value:
            return True
        x, y, w, h = window_rect(hwnd)
        out["windows"].append({
            "hwnd": hwnd, "visible": bool(user32.IsWindowVisible(hwnd)),
            "x": x, "y": y, "w": w, "h": h,
            "title": buf.value,
            "offscreen": x <= -30000 or y <= -30000,
        })
        return True

    user32.EnumWindows(_cb, 0)

    if not out["windows"]:
        out["state"] = "not-running"
        return out

    out["running"] = True
    big = [w for w in out["windows"] if w["w"] > 600 and not w["offscreen"]]
    if big:
        out["hwnd"] = big[0]["hwnd"]
        out["state"] = "visible"
    else:
        out["state"] = "minimized-to-tray"
    return out


def window_rect(hwnd: int) -> tuple[int, int, int, int]:
    r = RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(r))
    return r.left, r.top, r.right - r.left, r.bottom - r.top


def activate(hwnd: int) -> bool:
    user32.ShowWindow(hwnd, 9)
    ok = bool(user32.SetForegroundWindow(hwnd))
    time.sleep(0.4)
    return ok


def grab(hwnd: int, path: str | Path | None = None):
    from PIL import ImageGrab
    x, y, w, h = window_rect(hwnd)
    img = ImageGrab.grab(bbox=(x, y, x + w, y + h), all_screens=True)
    if path:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        img.save(str(path))
    return img


def scale() -> tuple[float, float]:
    """把参考布局 (1271x1372) 映射到实际窗口。"""
    hwnd = find_window()
    if not hwnd:
        return 1.0, 1.0
    _x, _y, w, h = window_rect(hwnd)
    rw = float(config.get("pdd_client", "ref_width", default=1271))
    rh = float(config.get("pdd_client", "ref_height", default=1372))
    return (w / rw if rw else 1.0), (h / rh if rh else 1.0)


# ---------------------------------------------------------------- OCR

def ocr_blocks(img) -> list:
    """RapidOCR；返回带坐标的块列表。"""
    try:
        from rapidocr_onnxruntime import RapidOCR
    except ImportError as e:
        raise RuntimeError(
            "缺少 OCR 依赖：pip install rapidocr_onnxruntime onnxruntime") from e
    import numpy as np
    global _ENGINE
    try:
        _ENGINE
    except NameError:
        _ENGINE = None
    if _ENGINE is None:
        _ENGINE = RapidOCR()
    arr = np.array(img.convert("RGB"))
    res, _ = _ENGINE(arr)
    out = []
    for box, text, conf in (res or []):
        xs = [p[0] for p in box]
        ys = [p[1] for p in box]
        out.append({
            "text": str(text).strip(),
            "x": int(min(xs)), "y": int(min(ys)),
            "w": int(max(xs) - min(xs)), "h": int(max(ys) - min(ys)),
            "cx": int((min(xs) + max(xs)) / 2),
            "cy": int((min(ys) + max(ys)) / 2),
            "conf": float(conf),
        })
    out.sort(key=lambda b: (b["y"], b["x"]))
    return out


def find_block(blocks: list, needle: str) -> dict | None:
    for b in blocks:
        if needle in b["text"]:
            return b
    return None


# ---------------------------------------------------------------- 提权桥

def _pid_alive(pid: int) -> bool:
    """用 OpenProcess + GetExitCodeProcess 判断进程是否还活着。

    不能只信 res.txt 的 ready 字段：worker 退出后那个文件还留在原地，
    会把「已死」误判成「在线」，随后 paste() 白等 20 秒超时
    （微信发消息因此从 5 秒变成 30 秒，2026-11-13 实测）。
    """
    import ctypes

    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    STILL_ACTIVE = 259
    k32 = ctypes.windll.kernel32
    h = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not h:
        return False
    try:
        code = ctypes.c_ulong(0)
        if not k32.GetExitCodeProcess(h, ctypes.byref(code)):
            return False
        return code.value == STILL_ACTIVE
    finally:
        k32.CloseHandle(h)


def worker_alive() -> bool:
    try:
        if not PIDF.exists():
            return False
        pid = int(PIDF.read_text(encoding="utf-8").strip() or "0")
    except (OSError, ValueError):
        return False
    if not pid or not _pid_alive(pid):
        return False
    try:
        return json.loads(RES.read_text(encoding="utf-8")).get("ready", False)
    except (OSError, json.JSONDecodeError):
        return False


def _send(spec: dict, timeout: float = 15.0) -> dict:
    old = RES.stat().st_mtime if RES.exists() else 0
    CMD.write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
    t0 = time.time()
    while time.time() - t0 < timeout:
        time.sleep(0.12)
        try:
            if RES.exists() and RES.stat().st_mtime > old:
                d = json.loads(RES.read_text(encoding="utf-8"))
                if d.get("cmd") == spec:
                    return d
        except (json.JSONDecodeError, OSError):
            pass
    return {"error": "timeout"}


class InputBlocked(RuntimeError):
    pass


def require_worker() -> None:
    if not worker_alive():
        raise InputBlocked(
            "拼多多客户端运行在 High 完整性，普通进程输入会被 UIPI 丢弃。\n"
            "请先运行：  python -m pdd_workbench.cli client elevate\n"
            "（会弹一次 UAC，同意后本会话内所有点击/输入都可用）")


def paste(window: str, rel_x: float, rel_y: float, text: str,
          enter: bool = False) -> dict:
    """让提权 worker 往任意窗口的输入框粘贴文字。

    DSH 自己发按键会被 UIPI 拦（worker 在前台时连光标都动不了），
    所以微信问候这类操作也统一走这里。
    """
    require_worker()
    return _send({"op": "paste", "window": window,
                  "x": int(rel_x), "y": int(rel_y),
                  "text": text, "enter": bool(enter)}, timeout=20.0)


def click(hwnd: int, rel_x: float, rel_y: float, settle: float = 1.0) -> dict:
    """窗口内相对坐标点击；需要提权 worker。"""
    require_worker()
    x, y = int(rel_x), int(rel_y)
    r = _send({"op": "click", "x": x, "y": y})
    if r.get("error") == "timeout":
        raise InputBlocked("管理员 worker 无响应，请重启 client elevate")
    time.sleep(settle)
    return r


def click_screen(rel_x: float, rel_y: float, settle: float = 1.0) -> dict:
    """用参考布局坐标（1271x1372）点击，自动按实际窗口缩放。"""
    hwnd = find_window()
    if not hwnd:
        raise RuntimeError("找不到拼多多工作台窗口")
    sx, sy = scale()
    return click(hwnd, rel_x * sx, rel_y * sy, settle)


def scroll(delta: int, n: int = 1, rel_x: float = 600,
           rel_y: float = 900, settle: float = 0.8) -> dict:
    require_worker()
    sx, sy = scale()
    r = _send({"op": "scroll", "delta": delta, "n": n,
               "x": int(rel_x * sx), "y": int(rel_y * sy)})
    time.sleep(settle)
    return r


def key(vk: int, n: int = 1, settle: float = 0.5) -> dict:
    require_worker()
    r = _send({"op": "key", "vk": vk, "n": n})
    time.sleep(settle)
    return r


def type_text(text: str, settle: float = 0.8) -> dict:
    require_worker()
    r = _send({"op": "type", "text": text})
    time.sleep(settle)
    return r


VK_ENTER, VK_ESC, VK_TAB, VK_DOWN, VK_UP = 0x0D, 0x1B, 0x09, 0x28, 0x26


# ---------------------------------------------------------------- 售后抓取

def goto_aftersale() -> bool:
    """左侧「售后」→「售后管理」。坐标基于 1271x1372 布局。"""
    log("打开售后管理", "client")
    click_screen(55, 223, settle=1.2)
    click_screen(108, 141, settle=1.8)
    return True


def query_aftersale() -> bool:
    log("点击查询", "client")
    click_screen(124, 567, settle=2.5)
    return True


def scrape_list(max_scroll: int = 40, total_hint: int | None = None) -> list[dict]:
    """滚动抓列表；按售后单号去重；与页面总数核对。"""
    from ..browser.pddmms import parse_row_text

    hwnd = find_window()
    if not hwnd:
        raise RuntimeError("找不到拼多多工作台窗口")
    activate(hwnd)

    seen: dict[str, dict] = {}
    stagnant = 0
    for i in range(max_scroll):
        shot = config.SHOTS / f"list-{i:02d}.png"
        img = grab(hwnd, shot)
        blocks = ocr_blocks(img)
        # 把同一行的块拼成一行文本
        lines: dict[int, list] = {}
        for b in blocks:
            key_y = round(b["cy"] / 12)
            lines.setdefault(key_y, []).append(b)
        added = 0
        for _k, grp in sorted(lines.items()):
            grp.sort(key=lambda z: z["x"])
            text = " ".join(z["text"] for z in grp)
            if "SH" not in text and "FH" not in text:
                continue
            d = parse_row_text(text)
            no = d.get("aftersale_no")
            if no and no not in seen:
                seen[no] = d
                added += 1
        log(f"第{i + 1}屏：新增 {added}，累计 {len(seen)}", "client")
        if added == 0:
            stagnant += 1
            if stagnant >= 2:
                break
        else:
            stagnant = 0
        scroll(-230, 1, rel_y=1000, settle=1.0)

    if total_hint and len(seen) != total_hint:
        warn(f"抓到 {len(seen)} 条，页面显示 {total_hint} 条，可能漏抓", "client")
    return list(seen.values())
