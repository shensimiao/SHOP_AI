"""1688 订单一键导出 + 下载（可见浏览器 + 真实鼠标点击）。

为什么必须这么绕（2026-11-11 实测）：
  · headless 下点「下载」拿不到文件：1688 用 JS 触发下载，被浏览器拦；
  · 纯 JS `el.click()` 也不行：没有用户手势（user activation），下载照样被拦；
  · 所以：可见 Edge + CDP 取按钮精确坐标 + ctypes 真实鼠标点击。

导出是异步的：生成后要等约 5 分钟（官方提示），回来点「刷新」直到状态变「导出成功」。
两次导出间隔需 ≥5 分钟，历史只保留 30 天。
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import glob
import os
import time
from pathlib import Path

from ..core import cdp as C
from ..core import config
from ..core.logging import log, warn

URL = ("https://air.1688.com/app/ctf-page/trade-order-list/"
       "buyer-order-list.html?page=1&pageSize=10")

CLICK_TEXT_JS = """
(() => {
  const want = %r;
  let hit = null;
  const walk = (root) => {
    if (hit) return;
    for (const el of root.querySelectorAll('*')) {
      if (el.shadowRoot) walk(el.shadowRoot);
      if (hit) return;
      if ((el.textContent || '').trim() === want) hit = el;
    }
  };
  walk(document);
  if (!hit) return null;
  hit.click();
  return 'clicked';
})()
"""

# 取「下载」链接的屏幕坐标：视口偏移 = 窗口内边距 + 浏览器 chrome 高度
DOWNLOAD_POS_JS = """
(() => {
  const cands = [];
  const walk = (root) => {
    for (const el of root.querySelectorAll('*')) {
      if (el.shadowRoot) walk(el.shadowRoot);
      if ((el.textContent || '').trim() !== '下载') continue;
      const r = el.getBoundingClientRect();
      if (!r.width || !r.height) continue;
      let node = el, ok = false, guard = 0;
      while (node && guard++ < 8) {
        if ((node.textContent || '').includes('导出成功')) { ok = true; break; }
        node = node.parentElement;
      }
      if (!ok) continue;
      cands.push({ x: r.x + r.width / 2, y: r.y + r.height / 2 });
    }
  };
  walk(document);
  if (!cands.length) return null;
  // 弹窗里最新一条记录在最上面，取最靠上的
  cands.sort((a, b) => a.y - b.y);
  return JSON.stringify({ ...cands[0], count: cands.length });
})()
"""


def _cdp_click(page, x: float, y: float) -> None:
    """用 CDP 发可信鼠标事件。

    为什么不用 ctypes 真实鼠标：实测在副屏窗口上 SetCursorPos+mouse_event
    点击会被丢弃（窗口未激活时第一次点击只做激活，且 dialog 可能刚好重绘），
    而 CDP 的 Input.dispatchMouseEvent 带用户手势，下载不会被浏览器拦。
    """
    for typ in ("mouseMoved", "mousePressed", "mouseReleased"):
        page.send("Input.dispatchMouseEvent", {
            "type": typ, "x": x, "y": y, "button": "left", "clickCount": 1,
        })
        time.sleep(0.15)


def _real_click(x: int, y: int) -> None:
    """真实鼠标点击（Edge 是普通权限进程，非提权也能点）。"""
    u32 = ctypes.windll.user32
    u32.SetProcessDPIAware()
    if not u32.SetCursorPos(int(x), int(y)):
        raise RuntimeError(f"SetCursorPos({x},{y}) 失败")
    time.sleep(0.25)
    u32.mouse_event(0x0002, 0, 0, 0, 0)
    time.sleep(0.08)
    u32.mouse_event(0x0004, 0, 0, 0, 0)


def _downloads() -> set[str]:
    d = os.path.join(os.path.expanduser("~"), "Downloads")
    return set(glob.glob(os.path.join(d, "*.xlsx")) + glob.glob(os.path.join(d, "*.crdownload")))


def run(out_dir: Path | None = None, wait_minutes: float = 9.0,
        reuse_recent: float = 10.0) -> dict:
    """生成（或复用刚生成的）导出 → 下载 → 落盘到 data/import。"""
    from .edge_helper import open_orders_page  # 延迟导入，避免循环

    out_dir = out_dir or (config.DATA / "import")
    out_dir.mkdir(parents=True, exist_ok=True)

    before = _downloads()
    edge, page = open_orders_page()
    try:
        if not page.evaluate(CLICK_TEXT_JS % "导出当前条件"):
            return {"ok": False, "error": "没找到「导出当前条件」按钮"}
        time.sleep(2.5)

        # 先看有没有刚导出的现成结果，避免撞 5 分钟间隔限制
        page.evaluate(CLICK_TEXT_JS % "查看过往导出报表")
        time.sleep(2.5)
        if not _ready_recent(page, reuse_recent):
            log("没有现成导出，生成新报表", "s1688")
            page.evaluate(CLICK_TEXT_JS % "生成新报表")
            deadline = time.time() + wait_minutes * 60
            while time.time() < deadline:
                time.sleep(20)
                page.evaluate(CLICK_TEXT_JS % "刷新")
                time.sleep(3)
                if _has_ready(page):
                    break
            else:
                return {"ok": False, "error": f"等了 {wait_minutes} 分钟导出仍未完成"}

        for attempt in range(3):
            pos = page.evaluate(DOWNLOAD_POS_JS)
            if not pos:
                return {"ok": False, "error": "没找到「下载」链接"}
            import json

            p = json.loads(pos)
            log(f"点下载 @viewport({p['x']:.0f},{p['y']:.0f}) 第{attempt + 1}次", "s1688")
            _cdp_click(page, p["x"], p["y"])

            t0 = time.time()
            while time.time() - t0 < 25:
                time.sleep(2.5)
                new = _downloads() - before
                done = [f for f in new if f.endswith(".xlsx")
                        and os.path.getsize(f) > 2000]
                if done:
                    src = max(done, key=os.path.getmtime)
                    dest = out_dir / f"1688_orders_{time.strftime('%Y%m%d-%H%M')}.xlsx"
                    Path(dest).write_bytes(Path(src).read_bytes())
                    log(f"导出文件: {dest}", "s1688")
                    return {"ok": True, "path": str(dest), "raw": src,
                            "size": Path(dest).stat().st_size}
            warn(f"第 {attempt + 1} 次点下载没反应", "s1688")
        return {"ok": False, "error": "点了下载但没拿到文件（已重试 3 次）"}
    finally:
        from .edge_helper import close

        close(edge)


def _has_ready(page) -> bool:
    txt = page.text() or ""
    return "导出成功" in txt


def _ready_recent(page, minutes: float) -> bool:
    """最近 N 分钟内有没有已成功的导出（有就直接复用，省 5 分钟）。"""
    import re
    from datetime import datetime

    txt = page.text() or ""
    if "导出成功" not in txt:
        return False
    stamps = re.findall(r"(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})", txt)
    if not stamps:
        return False
    newest = max(stamps)
    try:
        dt = datetime.strptime(newest, "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return False
    age_min = (datetime.now() - dt).total_seconds() / 60.0
    if age_min <= minutes:
        log(f"复用 {newest} 的导出（{age_min:.0f} 分钟前）", "s1688")
        return True
    return False
