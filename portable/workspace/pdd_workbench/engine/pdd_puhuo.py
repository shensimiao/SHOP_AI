"""1688 一键铺货（批量）。

链路（2026-11 实测唯一可行的路径）：
    详情页「立即铺货」→ 「确认店铺」弹窗 → 勾选店铺 → 「立即铺货（单店）」→ 成功弹窗
铺货成功后商品落在 PDD 商品列表的「已下架」分组，需要再改价改库存才能上架。

为什么必须「CDP 合成点击 + 真实鼠标」混用：
  - 详情页那个「立即铺货」按钮用 CDP ``Input.dispatchMouseEvent`` 能点开弹窗；
  - 但弹窗是第三方（逸淘分销）iframe，CDP 合成事件点不动里面的复选框和按钮，
    必须用真实鼠标（mouse_event）打到屏幕坐标上；
  - 真实鼠标依赖窗口位置，所以每次运行先按标题找 Edge 窗口、取窗口原点，
    布局参数（按钮相对窗口的坐标）存在 ``data/puhuo_layout.json``，可校准。
"""
from __future__ import annotations

import ctypes
import json
import os
import time
from ctypes import wintypes
from pathlib import Path

from ..core import cdp as C
from ..core import config
from ..core.logging import log, warn

PORT = 9600
LAYOUT_FILE = config.DATA / "puhuo_layout.json"
SHOTS = config.SHOTS / "puhuo"
# 没有「立即铺货」按钮 = 该货源不支持铺货：记录下来跳过，不阻塞后续批次
SKIP_FILE = config.DATA / "puhuo_skipped.json"


def record_skip(oid: str, reason: str, title: str = "") -> None:
    """记录跳过的商品（同一 offer 只留一条，更新时间与原因）。"""
    rows: list[dict] = []
    try:
        rows = json.loads(SKIP_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        rows = []
    rows = [r for r in rows if str(r.get("offer_id")) != str(oid)]
    rows.append({"offer_id": str(oid), "reason": reason, "title": title,
                 "at": time.strftime("%Y-%m-%d %H:%M:%S")})
    SKIP_FILE.parent.mkdir(parents=True, exist_ok=True)
    SKIP_FILE.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")

DEFAULT_LAYOUT = {
    # 全部是「窗口内相对坐标（px）」，窗口在 1600×1000、Edge 100% 缩放下实测
    "checkbox": [1037, 248],     # 店铺卡片复选框
    "apply": [1155, 934],        # 「立即铺货（单店）」
    "close": [973, 590],         # 成功弹窗「关闭」
    "btn_probe": [1100, 934],    # 主按钮纯色区（判断弹窗是否已开）
    "modal_probe": [1300, 420],  # 弹窗内空白（判断弹窗是否已开）
    "dialog_probe": [750, 470],  # 成功弹窗正文（判断是否提交成功）
}

u32 = ctypes.windll.user32


# ---------------------------------------------------------------- 布局/窗口

def layout() -> dict:
    cfg = dict(DEFAULT_LAYOUT)
    try:
        cfg.update(json.loads(LAYOUT_FILE.read_text(encoding="utf-8")))
    except (OSError, json.JSONDecodeError):
        pass
    return cfg


def save_layout(data: dict) -> Path:
    LAYOUT_FILE.parent.mkdir(parents=True, exist_ok=True)
    LAYOUT_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    return LAYOUT_FILE


def find_edge_window(title_hint: str = "Microsoft Edge") -> int:
    """找最大的可见 Edge 主窗口（带商品详情页的那个）。"""
    found = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
    def cb(hwnd, _):
        if not u32.IsWindowVisible(hwnd) or u32.IsIconic(hwnd):
            return True
        n = u32.GetWindowTextLengthW(hwnd)
        if n <= 0:
            return True
        buf = ctypes.create_unicode_buffer(n + 1)
        u32.GetWindowTextW(hwnd, buf, n + 1)
        # Edge 标题里带零宽空格（Microsoft\u200bEdge），必须先清掉再比
        title = buf.value.replace("\u200b", "").lower()
        if title_hint.lower() not in title:
            return True
        r = wintypes.RECT()
        u32.GetWindowRect(hwnd, ctypes.byref(r))
        w, h = r.right - r.left, r.bottom - r.top
        if w > 900 and h > 600:
            found.append((hwnd, w * h))
        return True

    u32.EnumWindows(cb, 0)
    found.sort(key=lambda x: -x[1])
    return found[0][0] if found else 0


def window_origin(hwnd: int) -> tuple[int, int]:
    r = wintypes.RECT()
    u32.GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(r))
    return r.left, r.top


def _grab(hwnd: int):
    """PrintWindow 取窗内画面（被遮挡也能取到）。"""
    from PIL import Image

    import win32gui
    import win32ui

    x1, y1, x2, y2 = win32gui.GetWindowRect(hwnd)
    w, h = x2 - x1, y2 - y1
    hdc = win32gui.GetWindowDC(hwnd)
    mfc = win32ui.CreateDCFromHandle(hdc)
    save = mfc.CreateCompatibleDC()
    bmp = win32ui.CreateBitmap()
    bmp.CreateCompatibleBitmap(mfc, w, h)
    save.SelectObject(bmp)
    u32.PrintWindow(hwnd, save.GetSafeHdc(), 2)
    info = bmp.GetInfo()
    bits = bmp.GetBitmapBits(True)
    img = Image.frombuffer("RGB", (info["bmWidth"], info["bmHeight"]), bits, "raw", "BGRX", 0, 1)
    win32gui.DeleteObject(bmp.GetHandle())
    save.DeleteDC()
    mfc.DeleteDC()
    win32gui.ReleaseDC(hwnd, hdc)
    return img


def _is_orange(rgb) -> bool:
    r, g, b = rgb
    return r > 200 and 90 < g < 195 and b < 170 and (r - b) > 60 and (r - g) > 40


def _is_light(rgb) -> bool:
    r, g, b = rgb
    return r > 235 and g > 235 and b > 235


def _click(origin: tuple[int, int], local: list[int], delay: float = 0.3) -> None:
    u32.SetCursorPos(origin[0] + int(local[0]), origin[1] + int(local[1]))
    time.sleep(0.25)
    for ev in (0x0002, 0x0004):
        u32.mouse_event(ev, 0, 0, 0, 0)
        time.sleep(0.1)
    time.sleep(delay)


def _walk_roots_js(body: str) -> str:
    """包一层：先收集 document + 所有（嵌套）shadowRoot，再执行 body。"""
    return ("""(() => {
  const roots=[document];
  for(let i=0;i<roots.length && roots.length<300;i++){
    roots[i].querySelectorAll('*').forEach(e=>{ if(e.shadowRoot) roots.push(e.shadowRoot); });
  }
  const __roots = roots;
""" + body + "\n})()")


def _js_click_apply(p) -> bool:
    """JS 点「立即铺货」打开确认店铺抽屉。

    为什么不再用真实鼠标：这个按钮在首屏之外，滚动量/窗口偏移稍有变化就点空；
    而抽屉本身是 shoelace 自绘组件（shadow DOM），坐标更容易漂。
    JS 点击 + DOM 断言可以逐步校验，失败不会产生「点了但没开」的误判。
    """
    js = _walk_roots_js(r"""
  let hit=null;
  for(const r of __roots){
    for(const e of r.querySelectorAll('div,button,a,span')){
      const t=(e.innerText||'').trim();
      if(t!=='立即铺货') continue;
      const b=e.getBoundingClientRect();
      if(b.width>10 && b.height>8) hit=e;
    }
  }
  if(!hit) return 'no-button';
  hit.scrollIntoView({block:'center'});
  hit.click();
  return 'clicked';
""")
    return p.evaluate(js) == "clicked"


def _drawer_open(p) -> bool:
    js = _walk_roots_js(r"""
  for(const r of __roots){
    for(const e of r.querySelectorAll('*')){
      if((e.textContent||'').trim()!=='确认店铺') continue;
      const b=e.getBoundingClientRect();
      if(b.width>0 && b.height>0) return true;
    }
  }
  return false;
""")
    return bool(p.evaluate(js))


def _pick_shop(p) -> dict:
    """勾选店铺复选框，返回 {ok, checked, shops}。"""
    target = os.environ.get("PUHUO_SHOP_NAME", "").strip()
    if target:
        js = _walk_roots_js(r"""
  const target = __TARGET__;
  const boxes=[];
  for(const r of __roots){ r.querySelectorAll('sl-checkbox').forEach(e=>boxes.push(e)); }
  for(const box of boxes){
    let n=box, label='';
    for(let i=0;i<4 && n;i++){
      const t=(n.innerText||'').trim();
      if(t){ label=t; break; }
      n=n.parentElement;
    }
    if(label.includes(target)){
      box.click();
      return JSON.stringify({ok:true, checked:!!box.checked, n:boxes.length, shop:target, label:label.slice(0,40)});
    }
  }
  return JSON.stringify({ok:false, reason:'shop-not-found', n:boxes.length, target:target});
""".replace("__TARGET__", json.dumps(target, ensure_ascii=False)))
        try:
            return json.loads(p.evaluate(js) or "{}")
        except json.JSONDecodeError:
            return {"ok": False}
    js = _walk_roots_js(r"""
  const boxes=[];
  for(const r of __roots){ r.querySelectorAll('sl-checkbox').forEach(e=>boxes.push(e)); }
  if(!boxes.length) return JSON.stringify({ok:false, reason:'no-checkbox'});
  boxes[0].click();
  return JSON.stringify({ok:true, checked: !!boxes[0].checked, n: boxes.length});
""")
    try:
        return json.loads(p.evaluate(js) or "{}")
    except json.JSONDecodeError:
        return {"ok": False}


def _submit_drawer(p) -> bool:
    js = _walk_roots_js(r"""
  let btn=null;
  for(const r of __roots){
    for(const e of r.querySelectorAll('sl-button,button')){
      const t=(e.innerText||'').trim();
      if(t.startsWith('立即铺货')) { const b=e.getBoundingClientRect(); if(b.width>0) btn=e; }
    }
  }
  if(!btn) return 'no-submit';
  btn.click();
  return 'clicked:'+((btn.innerText||'').trim());
""")
    return str(p.evaluate(js)).startswith("clicked")


def _wait_success(p, timeout: float = 15.0) -> bool:
    js = _walk_roots_js(r"""
  for(const r of __roots){ if((r.textContent||'').includes('铺货成功')) return true; }
  return false;
""")
    t0 = time.time()
    while time.time() - t0 < timeout:
        if p.evaluate(js):
            return True
        time.sleep(1.0)
    return False


def _close_success(p) -> None:
    js = _walk_roots_js(r"""
  for(const r of __roots){
    for(const e of r.querySelectorAll('sl-button,button')){
      if((e.innerText||'').trim()==='关闭'){ e.click(); return true; }
    }
  }
  return false;
""")
    try:
        p.evaluate(js)
    except Exception:  # noqa: BLE001
        pass


def _close_drawer(p) -> None:
    js = _walk_roots_js(r"""
  for(const r of __roots){
    for(const e of r.querySelectorAll('sl-icon-button,button,[class*=close]')){
      const b=e.getBoundingClientRect();
      if(b.width>0 && b.height>0 && (e.getAttribute('label')||'').includes('关闭')) { e.click(); return true; }
    }
  }
  return false;
""")
    try:
        p.evaluate(js)
    except Exception:  # noqa: BLE001
        pass


def _cdp_click_apply(p) -> bool:
    """兼容旧路径：真实鼠标点「立即铺货」（未使用，保留给手工调试）。"""
    from ..core import mouse

    rect = mouse.find_css_rect(p, "立即铺货")
    if not rect:
        return False
    try:
        p.evaluate("""(() => {
          const els=[...document.querySelectorAll('div,button,a,span')].filter(e=>{
            const t=(e.innerText||'').trim(); const r=e.getBoundingClientRect();
            return t==='立即铺货' && r.width>10 && r.height>8;});
          if (els[0]) els[0].scrollIntoView({block:'center', behavior:'instant'});
        })()""")
    except Exception:  # noqa: BLE001
        pass
    time.sleep(0.6)
    rect = mouse.find_css_rect(p, "立即铺货") or rect
    if not rect or rect["y"] > 980 or rect["y"] < 0:
        return False
    mouse.click_css(p, rect["x"], rect["y"], settle=0.9)
    return True


def _page(port: int):
    for t in C.list_targets(port):
        if t.get("type") == "page" and "detail.1688.com" in (t.get("url") or ""):
            return C.connect_target(port, t["id"])
    tgt = C.open_target(port, "about:blank")
    return C.connect_target(port, tgt["id"])


def puhuo_one(p, hwnd: int, oid: str, cfg: dict, *, shot_dir: Path | None = None) -> dict:
    """给单个 offer 铺货，返回 {offer_id, ok, step}。"""
    origin = window_origin(hwnd)
    rec = {"offer_id": oid, "ok": False, "step": ""}
    # 必须把目标标签页切到前台：真实鼠标点的是「当前可见页」，
    # 多标签时如果不 bringToFront，点击会落到别的标签上（实测 modal-timeout）。
    try:
        p.send("Page.bringToFront")
        time.sleep(0.4)
    except Exception:  # noqa: BLE001
        pass
    p.goto(f"https://detail.1688.com/offer/{oid}.html")
    time.sleep(4.0)
    if "一键登录" in (p.text() or ""):
        try:
            from . import s1688_qr
            rec["qr"] = s1688_qr.run()
        except Exception as exc:  # noqa: BLE001
            rec["qr_error"] = str(exc)[:120]
        rec["step"] = "login-required"
        return rec
    if not _js_click_apply(p):
        rec["step"] = "no-button"
        return rec

    # 等抽屉出现（跨 shadow DOM 找可见的「确认店铺」）
    drawer = False
    for _ in range(12):
        time.sleep(1.0)
        if _drawer_open(p):
            drawer = True
            break
    if shot_dir:
        _grab(hwnd).save(shot_dir / f"{oid}_modal.png")
    if not drawer:
        rec["step"] = "modal-timeout"
        return rec

    shop = _pick_shop(p)
    time.sleep(0.6)
    if shot_dir:
        _grab(hwnd).save(shot_dir / f"{oid}_checked.png")
    if not shop.get("ok") or not shop.get("checked"):
        rec["step"] = "checkbox-miss"
        rec["shops"] = shop.get("n")
        return rec

    if not _submit_drawer(p):
        rec["step"] = "no-submit"
        return rec

    ok = _wait_success(p, timeout=18)
    if shot_dir:
        _grab(hwnd).save(shot_dir / f"{oid}_result.png")
    rec["ok"] = bool(ok)
    rec["step"] = "submitted" if ok else "no-dialog"
    if ok:
        _close_success(p)
        time.sleep(0.6)
        _close_drawer(p)
    return rec


def puhuo(offer_ids: list[str], *, port: int = PORT, hwnd: int | None = None,
          dry_run: bool = False, timeout_each: int = 90) -> dict:
    """批量铺货。返回 {"ok": bool, "results": [...]}。"""
    if not offer_ids:
        return {"ok": False, "error": "没有 offer id"}

    if not C.http_json(port, "/json/version", timeout=2):
        return {"ok": False, "error": f"devtools {port} 不可达：先启动带 --remote-debugging-port={port} 的 Edge 并登录 1688"}

    if dry_run:
        return {"ok": True, "dry_run": True, "offers": offer_ids}

    win = hwnd or find_edge_window()
    if not win:
        return {"ok": False, "error": "没找到 Edge 窗口（需要可见、非最小化）"}

    cfg = layout()
    SHOTS.mkdir(parents=True, exist_ok=True)
    # 窗口必须在最前（真实鼠标需要）：最小化/被遮挡都会点空
    try:
        if u32.IsIconic(win):
            u32.ShowWindow(win, 9)  # SW_RESTORE
        u32.SetForegroundWindow(win)
        time.sleep(0.6)
    except Exception:  # noqa: BLE001
        pass
    p = _page(port)
    results = []
    for oid in offer_ids:
        try:
            rec = puhuo_one(p, win, oid, cfg, shot_dir=SHOTS)
        except Exception as e:  # noqa: BLE001
            rec = {"offer_id": oid, "ok": False, "step": f"error: {str(e)[:80]}"}
        results.append(rec)
        if rec["step"] == "no-button":
            record_skip(oid, "no-button（详情页没有「立即铺货」按钮，货源不支持铺货）")
        log(f"铺货 {oid}: {rec['step']}", "puhuo")

    ok_n = sum(1 for r in results if r["ok"])
    skip_n = sum(1 for r in results if r["step"] == "no-button")
    return {"ok": ok_n + skip_n == len(results), "submitted": ok_n,
            "skipped": skip_n, "total": len(results),
            "results": results,
            "skip_file": str(SKIP_FILE) if skip_n else None,
            "hint": "「铺货成功」只代表提交给逸淘；逸淘分销在后台铺货约 5 分钟，"
                    "请等 10 分钟后再用 puhuo-check 核对 PDD「已下架」，不要立刻查。"}
