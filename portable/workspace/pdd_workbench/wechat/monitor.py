"""微信消息监控（OCR）。

微信 4.x 是 Qt 自绘窗口（class `Qt51514QWindowIcon`，内容在
`MMUIRenderSubWindowHW`），UIA 树里只有一个空 Pane，拿不到任何文本。
所以只能截图 + OCR。

监控策略（不打扰用户）：
  - 不动鼠标、不切会话，只截窗口
  - 盯「会话列表」里目标联系人那一行：名字下方的预览文字一变，就是新消息
  - 同时读头像上的小红点数字，判断是否未读
  - 如果当前打开的正是目标会话，额外把聊天区的文字也记下来

事件写到 data/wechat/inbox.jsonl，最新一条同时写 latest.json。
"""
from __future__ import annotations

import ctypes
import json
import os
import time
from ctypes import wintypes
from datetime import datetime
from pathlib import Path

from ..core import config

OUT = config.DATA / "wechat"
OUT.mkdir(parents=True, exist_ok=True)
INBOX = OUT / "inbox.jsonl"
LATEST = OUT / "latest.json"
STATE = OUT / "state.json"

u32 = ctypes.windll.user32
u32.SetProcessDPIAware()

# 会话列表区域（相对窗口左上角）：挡住头像右半边，避免把红点数字混进来
LIST_BOX = (70, 70, 300, 640)
CONV_BOX = (305, 70, 896, 485)

_ENGINE = None


def _engine():
    global _ENGINE
    if _ENGINE is None:
        from rapidocr_onnxruntime import RapidOCR
        _ENGINE = RapidOCR()
    return _ENGINE


SELECT_FILE = OUT / "window.json"


def selected_title() -> str:
    """监控窗口标题：环境变量 > data/wechat/window.json > 默认「微信」。"""
    env = (os.environ.get("WECHAT_WINDOW_TITLE") or "").strip()
    if env:
        return env
    try:
        data = json.loads(SELECT_FILE.read_text(encoding="utf-8"))
        title = str(data.get("title") or "").strip()
        if title:
            return title
    except Exception:
        pass
    return "微信"


def find_window(title: str | None = None) -> int:
    """找微信主窗口（带标题的那个，不是各种透明辅助窗）。"""
    title = (title or selected_title()).strip()
    found = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
    def cb(hwnd, _):
        n = u32.GetWindowTextLengthW(hwnd)
        if n <= 0:
            return True
        buf = ctypes.create_unicode_buffer(n + 1)
        u32.GetWindowTextW(hwnd, buf, n + 1)
        if buf.value != title and title not in buf.value:
            return True
        # 微信会留下若干同名但已隐藏的幽灵窗口（截图全黑、尺寸更大），
        # 必须只认真实可见的那个，否则会挑到黑窗导致找不到会话。
        if not u32.IsWindowVisible(hwnd):
            return True
        if u32.IsIconic(hwnd):
            return True
        r = wintypes.RECT()
        u32.GetWindowRect(hwnd, ctypes.byref(r))
        w, h = r.right - r.left, r.bottom - r.top
        if w > 500 and h > 400:
            found.append((hwnd, w * h))
        return True

    u32.EnumWindows(cb, 0)
    found.sort(key=lambda x: -x[1])
    return found[0][0] if found else 0


def window_rect(hwnd: int) -> tuple[int, int, int, int]:
    r = wintypes.RECT()
    u32.GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(r))
    return r.left, r.top, r.right, r.bottom


def grab(hwnd: int):
    """抓窗口画面。被遮挡也能抓到（PrintWindow），不激活窗口。"""
    from PIL import Image, ImageGrab

    x1, y1, x2, y2 = window_rect(hwnd)
    img = None
    try:
        import win32gui
        import win32ui

        w, h = x2 - x1, y2 - y1
        hwnd_dc = win32gui.GetWindowDC(hwnd)
        mfc_dc = win32ui.CreateDCFromHandle(hwnd_dc)
        save_dc = mfc_dc.CreateCompatibleDC()
        bmp = win32ui.CreateBitmap()
        bmp.CreateCompatibleBitmap(mfc_dc, w, h)
        save_dc.SelectObject(bmp)
        # 2 = PW_RENDERFULLCONTENT，对 Qt 自绘窗口必须用这个
        u32.PrintWindow(hwnd, save_dc.GetSafeHdc(), 2)
        info = bmp.GetInfo()
        bits = bmp.GetBitmapBits(True)
        img = Image.frombuffer("RGB", (info["bmWidth"], info["bmHeight"]),
                               bits, "raw", "BGRX", 0, 1)
        win32gui.DeleteObject(bmp.GetHandle())
        save_dc.DeleteDC()
        mfc_dc.DeleteDC()
        win32gui.ReleaseDC(hwnd, hwnd_dc)
    except Exception:
        img = None

    if img is None or img.size[0] < 100:
        img = ImageGrab.grab(bbox=(x1, y1, x2, y2), all_screens=True)
    return img


def ocr_lines(img, box) -> list[dict]:
    """OCR 指定区域，返回带坐标的行。"""
    import numpy as np

    crop = img.crop(box)
    # 放大 1.6 倍，小字号识别率明显更好
    crop = crop.resize((int(crop.width * 1.6), int(crop.height * 1.6)))
    res, _ = _engine()(np.array(crop.convert("RGB")))
    out = []
    for b, text, conf in (res or []):
        xs = [p[0] for p in b]
        ys = [p[1] for p in b]
        out.append({
            "text": str(text).strip(),
            "x": int(min(xs) / 1.6) + box[0],
            "y": int((min(ys) + max(ys)) / 2 / 1.6) + box[1],
            "conf": float(conf),
        })
    out.sort(key=lambda d: (d["y"], d["x"]))
    return out


def _red_dot(img, box) -> int:
    """看头像区域有没有未读数（红底白字）。返回红色像素占比。"""
    import numpy as np

    crop = img.crop(box).convert("RGB")
    a = np.array(crop).astype(int)
    r, g, b = a[:, :, 0], a[:, :, 1], a[:, :, 2]
    red = (r > 190) & (g < 90) & (b < 90)
    if a.size == 0:
        return 0
    return round(float(red.mean()) * 100, 2)


def read_chat_list(img, target: str) -> dict | None:
    """在会话列表里找目标联系人，返回它那行的名称/预览/未读。"""
    lines = ocr_lines(img, LIST_BOX)
    # 名称行：横向靠左（x<200），字号相对大
    hit = None
    for ln in lines:
        t = ln["text"].replace(" ", "")
        if target.replace(" ", "") in t:
            hit = ln
            break
    if not hit:
        return None

    # 预览行：在名称下方 8~40px 内、同列
    below = [ln for ln in lines
             if 8 <= ln["y"] - hit["y"] <= 42 and ln["x"] >= hit["x"] - 4]
    below.sort(key=lambda d: d["y"])
    preview = below[0]["text"] if below else ""

    # 头像区域：名称左侧
    avatar = (max(0, hit["x"] - 46), max(0, hit["y"] - 22),
              max(0, hit["x"] - 12), hit["y"] + 22)
    return {"name": hit["text"], "y": hit["y"],
            "preview": preview, "red": _red_dot(img, avatar)}


def read_conversation(img, box=None) -> str:
    """读当前打开的会话区文字（只在该会话是目标联系人时才有意义）。"""
    lines = ocr_lines(img, box or CONV_BOX)
    return " | ".join(ln["text"] for ln in lines if ln["conf"] > 0.5)


def header_name(img) -> str:
    """聊天区顶部的会话标题。"""
    lines = ocr_lines(img, (305, 40, 700, 68))
    return lines[0]["text"] if lines else ""


def _load_state() -> dict:
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def _save_state(st: dict) -> None:
    STATE.write_text(json.dumps(st, ensure_ascii=False, indent=1),
                     encoding="utf-8")


def _log_event(ev: dict) -> None:
    with open(INBOX, "a", encoding="utf-8") as f:
        f.write(json.dumps(ev, ensure_ascii=False) + "\n")
    latest = json.loads(LATEST.read_text(encoding="utf-8")) if LATEST.exists() else []
    if not isinstance(latest, list):
        latest = []
    latest = (latest + [ev])[-20:]
    LATEST.write_text(json.dumps(latest, ensure_ascii=False, indent=1),
                      encoding="utf-8")


SENT_LOG = OUT / "sent.json"


_PUNCT = " \t，。、；：！？,.;:!?「」『』（）()《》\"'"


def _norm(x: str) -> str:
    return "".join(ch for ch in (x or "") if ch not in _PUNCT)


def _sent_records(max_age: float = 1800) -> list[tuple[str, float]]:
    try:
        rows = json.loads(SENT_LOG.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    now = time.time()
    out = []
    for r in rows:
        ts = float(r.get("ts", 0))
        if now - ts < max_age:
            out.append((r.get("text") or "", ts))
    return out


def _looks_like_mine2(text: str, records: list[tuple[str, float]]) -> bool:
    t = _norm(text)
    if len(t) < 3:
        return False
    now = time.time()
    for raw, ts in records:
        ns = _norm(raw)
        if t == ns:
            return True
        if t in ns:
            # 长片段直接算；短片段只有刚发出去的 20 秒内才算——
            # 否则对方发的短句恰好出现在我长消息里会被吃掉
            if len(t) >= 8 or (now - ts) < 20:
                return True
    return False


def _looks_like_mine(text: str, sent: list[str]) -> bool:
    """这条 OCR 文本是不是我自己刚发的。

    必须做「子串包含」而不是前缀比对：微信会把一条长消息折成多行，
    第二行起和原消息开头完全不同（实测我的回复折行后变成
    「OCR模型所以慢了点…」），前缀匹配全部落空，就被当成对方发来的。
    """
    t = _norm(text)
    if len(t) < 4:
        return False
    for s in sent:
        ns = _norm(s)
        # 整条完全相同：短消息也算
        if t == ns:
            return True
        # 只是片段：要求足够长，否则「可以收到吗」这种短句会被误判成
        # 我自己发的（它恰好出现在我发过的长句里）
        if len(t) >= 8 and t in ns:
            return True
    return False


def _sent_texts(max_age: float = 1800) -> list[str]:
    """最近发出的消息正文，用来把自己发的内容排除掉。"""
    try:
        rows = json.loads(SENT_LOG.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    now = time.time()
    return [r["text"] for r in rows
            if now - float(r.get("ts", 0)) < max_age]


def record_sent(text: str) -> None:
    try:
        rows = json.loads(SENT_LOG.read_text(encoding="utf-8"))
        if not isinstance(rows, list):
            rows = []
    except (OSError, json.JSONDecodeError):
        rows = []
    rows.append({"text": text, "ts": time.time()})
    SENT_LOG.write_text(json.dumps(rows[-100:], ensure_ascii=False, indent=1),
                        encoding="utf-8")


def _has_left_avatar(img, y: int) -> bool:
    """消息行左侧有没有头像。

    对方消息固定在左侧 x≈332 有个头像；自己发的靠右，左边是空白。
    这比看文字 x 坐标可靠——长消息气泡会向左撑开，
    实测自己发的长消息文字会从 x≈446 开始，和收到的几乎重合。
    """
    import numpy as np

    box = (318, max(0, y - 18), 358, y + 18)
    crop = img.crop(box).convert("L")
    a = np.array(crop).astype(int)
    if a.size == 0:
        return False
    # 头像区域有明显非背景色（背景接近纯白/浅灰）
    non_bg = (a < 225) & (a > 30)
    return float(non_bg.mean()) > 0.12


def ocr_all(img) -> list[dict]:
    """整窗 OCR 一次，返回全部文本行。

    之前对「会话列表 / 聊天区 / 标题」各裁一次各跑一遍 OCR，
    一轮要 15 秒，5 秒的轮询间隔根本撑不住。整窗跑一次再按坐标
    切区域，同样的信息只要 1 次推理。
    """
    import numpy as np

    crop = img.convert("RGB")
    crop = crop.resize((int(crop.width * 1.3), int(crop.height * 1.3)))
    res, _ = _engine()(np.array(crop))
    out = []
    for b, text, conf in (res or []):
        xs = [p[0] for p in b]
        ys = [p[1] for p in b]
        out.append({
            "text": str(text).strip(),
            "x": int(min(xs) / 1.3),
            "y": int((min(ys) + max(ys)) / 2 / 1.3),
            "conf": float(conf),
        })
    out.sort(key=lambda d: (d["y"], d["x"]))
    return out


def _in(v: int, lo: int, hi: int) -> bool:
    return lo <= v <= hi


def analyze(img) -> dict:
    """一次 OCR 得到标题、消息气泡、会话列表行。"""
    lines = ocr_all(img)
    # 聊天区底边跟着窗口高度走：输入框上沿 ≈ 底边 - 165。
    # 之前写死 486（按 650 高的窗口量的），窗口拉到 815 高以后，
    # 新消息落在 486 以下就直接看不见了——表现是「微信通讯断了」。
    h = img.size[1]
    conv_bottom = max(240, h - 165)

    header = ""
    for ln in lines:
        if _in(ln["y"], 38, 70) and _in(ln["x"], 300, 760) and ln["conf"] > 0.4:
            header = ln["text"]
            break

    msgs = []
    records = _sent_records()
    for ln in lines:
        if not (_in(ln["y"], 72, conv_bottom) and ln["x"] >= 305):
            continue
        t = ln["text"]
        if not t or ln["conf"] < 0.5:
            continue
        if len(t) <= 6 and t.replace(":", "").isdigit():
            continue
        mine = _looks_like_mine2(t, records) if records else False
        if mine:
            d = "out"
        elif _has_left_avatar(img, ln["y"]):
            d = "in"
        else:
            # 没有左侧头像 = 不是对方发的。兜底阈值用 420：
            # 对方文字从 x≈387 起，自己发的长消息折行后从 x≈439 起，
            # 用 480 会把折行尾句误判成对方消息。
            d = "in" if ln["x"] < 420 else "out"
        msgs.append({"text": t, "x": ln["x"], "y": ln["y"], "dir": d})

    return {"header": header, "messages": msgs, "lines": lines}


def poll_once(target: str = "God of Cat", notify: bool = False) -> dict:
    """检查一次。

    优先级：
      1. 当前打开的是目标会话 → 直接读气泡，按头像/已发记录区分收发
      2. 否则退回看会话列表的预览 + 未读红点
    """
    import os as _os
    _dbg = _os.environ.get("WECHAT_DEBUG") == "1"

    def _mark(name):
        if _dbg:
            import sys as _sys
            _sys.stderr.write(f"[stage] {name}\n")
            _sys.stderr.flush()

    _mark("find_start")
    hwnd = find_window()
    _mark(f"find_done:{hwnd}")
    if not hwnd:
        return {"ok": False, "error": "微信主窗口没找到"}

    _mark("grab_start")
    img = grab(hwnd)
    _mark("grab_done")
    info = analyze(img)
    _mark("analyze_done")
    st = _load_state()
    key = target.replace(" ", "")

    open_now = key in (info["header"] or "").replace(" ", "")
    if open_now:
        incoming = [m["text"] for m in info["messages"] if m["dir"] == "in"]
        prev = st.get(key) or {}
        prev_list = prev.get("seen_in")
        seen = list(prev_list or [])

        ev = {"at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
              "contact": target, "chat_open": True}
        if prev_list is None:
            ev.update({"ok": True, "new": False, "note": "首轮基线",
                       "incoming_count": len(incoming)})
            st[key] = {"seen_in": incoming, "at": ev["at"]}
            _save_state(st)
            return ev

        # 用「有序列表的增量」判定新消息，而不是 set 差集：
        # 对方连发两条一样的内容时，set 会把第二条吃掉。
        fresh: list[str] = []
        if len(incoming) >= len(seen) and incoming[:len(seen)] == seen:
            fresh = incoming[len(seen):]
            seen = incoming
        else:
            # 列表被截断或滚动了：按公共前缀取后半段增量
            common = 0
            for a, b in zip(incoming, seen):
                if a != b:
                    break
                common += 1
            fresh = incoming[common:] if len(incoming) > common else []
            seen = incoming

        if fresh:
            ev.update({"ok": True, "new": True, "messages": fresh,
                       "preview": fresh[-1]})
            _log_event(ev)
            if notify:
                _beep()
        else:
            ev.update({"ok": True, "new": False})

        st[key] = {"seen_in": seen, "at": ev["at"]}
        _save_state(st)
        return ev

    # 会话没打开：退回列表预览 + 红点
    row = _row_from_lines(info["lines"], img, target)
    if not row:
        return {"ok": False, "error": f"会话列表里没看到「{target}」"}

    prev = st.get(key) or {}
    sig = f"{row['preview']}|{row['red']}"
    changed = prev.get("sig") is not None and sig != prev.get("sig")
    ev = {"at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
          "contact": target, "chat_open": False, "name": row["name"],
          "preview": row["preview"], "red": row["red"],
          "unread": row["red"] > 0.4}
    if changed and ev["unread"]:
        ev.update({"ok": True, "new": True})
        _log_event(ev)
        if notify:
            _beep()
    else:
        ev.update({"ok": True, "new": False})
    st[key] = {**prev, "sig": sig, "preview": row["preview"],
               "at": ev["at"]}
    _save_state(st)
    return ev


def _row_from_lines(lines: list[dict], img, target: str) -> dict | None:
    hit = None
    for ln in lines:
        if ln["x"] > 300:
            continue
        if target.replace(" ", "") in ln["text"].replace(" ", ""):
            hit = ln
            break
    if not hit:
        return None
    below = [ln for ln in lines
             if 8 <= ln["y"] - hit["y"] <= 42 and ln["x"] >= hit["x"] - 4
             and ln["x"] < 300]
    below.sort(key=lambda d: d["y"])
    preview = below[0]["text"] if below else ""
    avatar = (max(0, hit["x"] - 46), max(0, hit["y"] - 22),
              max(0, hit["x"] - 12), hit["y"] + 22)
    return {"name": hit["text"], "y": hit["y"],
            "preview": preview, "red": _red_dot(img, avatar)}


def _beep() -> None:
    try:
        import winsound
        winsound.MessageBeep(0x00000040)
    except Exception:
        pass


def wait_for_login_ready(timeout: float = 5.0) -> bool:
    t0 = time.time()
    while time.time() - t0 < timeout:
        if find_window():
            return True
        time.sleep(0.5)
    return False
