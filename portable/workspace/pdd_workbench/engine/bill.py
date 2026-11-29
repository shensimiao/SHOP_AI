"""PDD 货款账单：导出、下载、解压。

入口在独立的资金站点（cashier.pinduoduo.com），不是商家后台主站：
    /cashier/finance/payment-bills  →  跳转到 /main/bills?tab=4001

导出流程（2026-11-10 实测通过）：
    货款明细导出 标签  →  选日期范围  →  点蓝色「导出」按钮
    →  生成导出任务  →  点「下载账单」  →  zip  →  解压得 GBK 编码 CSV

前置条件：已扫码登录（`cli login`）。
"""
from __future__ import annotations

import csv
import glob
import io
import json
import os
import time
import urllib.request
import zipfile

from ..core import config
from ..core.logging import log, warn

PORT = 9600
BILL_URL = "https://mms.pinduoduo.com/cashier/finance/payment-bills"
# 「导出」蓝色按钮在 1600x1000 视口里的位置（实测）
EXPORT_BTN = (742, 373)


def _attach(port: int = PORT):
    """附着到对账单页；有多个 cashier 标签时优先选 bills 那个，否则导航过去。"""
    from ..core import cdp as C

    try:
        targets = json.load(urllib.request.urlopen(
            f"http://127.0.0.1:{port}/json/list", timeout=5))
    except Exception as e:  # noqa: BLE001
        raise RuntimeError(f"连不上浏览器端口 {port}: {e}") from e

    pages = [t for t in targets if t.get("type") == "page"
             and "cashier.pinduoduo.com" in t.get("url", "")]
    # 资金中心（/main/finance）和对账单（/main/bills）是两个不同标签，
    # 取错了会找不到「货款明细导出」。
    tgt = next((t for t in pages if "bills" in t.get("url", "")), None) \
        or (pages[0] if pages else None)
    if not tgt:
        raise RuntimeError("没找到对账中心标签页，先跑 `cli bill open`")

    page = C.CDP(tgt["webSocketDebuggerUrl"], timeout=30)
    for d in ("Page", "Runtime", "DOM"):
        try:
            page.send(f"{d}.enable")
        except Exception:  # noqa: BLE001
            pass

    # 固定视口，否则布局随窗口大小漂移，坐标全不靠谱。
    # 实测 1600x1000 下「导出」按钮在 (742,373)。
    try:
        page.send("Emulation.setDeviceMetricsOverride",
                  {"width": 1600, "height": 1000,
                   "deviceScaleFactor": 1, "mobile": False})
    except Exception:  # noqa: BLE001
        pass

    # 落错页或布局没稳定就重新加载
    url = page.evaluate("location.href") or ""
    if "bills" not in url:
        log(f"当前是 {url[:50]}，导航到对账单", "bill")
        page.goto(BILL_URL, wait="domcontentloaded", timeout=60)
        time.sleep(8)
    return page


def _click_text(page, text: str, contains: bool = False) -> bool:
    """按文字找到元素，取其中心坐标，用 CDP 真实鼠标事件点它。

    为什么不用 element.click()：这个页面是 React SPA，部分按钮
    只响应真实鼠标事件，el.click() 静默无效。
    contains=True 时按包含匹配，容忍文案前后缀差异。
    """
    cond = ("(e.innerText || '').includes(t)" if contains
            else "(e.innerText || '').trim() === t")
    # 匹配节点可能有很多（页签、正文说明、顶部导航），优先取长得像按钮的，
    # 其次是位置靠下的——顶部导航里也可能含「导出」字样。
    js = ("(() => { const t = %s; const out = []; "
          "[...document.querySelectorAll('button,a,span,div,li')].forEach(e => {"
          "  if (!%s) return;"
          "  const r = e.getBoundingClientRect();"
          "  if (r.width <= 0 || r.height <= 0) return;"
          "  const cls = String(e.className || '');"
          "  const isBtn = e.tagName === 'BUTTON'"
          "    || /btn|button/i.test(cls) || e.getAttribute('role') === 'button';"
          "  out.push({x: r.left + r.width/2, y: r.top + r.height/2,"
          "            btn: isBtn ? 1 : 0});"
          "}); "
          "if (!out.length) return null; "
          "out.sort((a, b) => (b.btn - a.btn) || (b.y - a.y)); "
          "return out[0]; })()"
          % (json.dumps(text), cond))
    pos = page.evaluate(js)
    if not pos:
        return False
    for t in ("mousePressed", "mouseReleased"):
        page.send("Input.dispatchMouseEvent",
                  {"type": t, "x": pos["x"], "y": pos["y"],
                   "button": "left", "clickCount": 1})
        time.sleep(0.08)
    log(f"点击「{text}」@({pos['x']:.0f},{pos['y']:.0f})", "bill")
    return True


def _body_text(page) -> str:
    try:
        return page.evaluate("document.body ? document.body.innerText : ''") or ""
    except Exception:  # noqa: BLE001
        return ""


def _wait_text(page, needle: str, timeout: float = 30.0) -> bool:
    """等页面出现某段文字；超时返回 False。"""
    end = time.time() + timeout
    while time.time() < end:
        if needle in _body_text(page):
            return True
        time.sleep(2)
    return False


def export(days_back: int = 10, timeout: float = 180.0,
           port: int = PORT) -> dict:
    """导出一份货款明细，返回解压后的 CSV 路径。"""
    import datetime as dt

    out_dir = config.DATA / "import"
    out_dir.mkdir(parents=True, exist_ok=True)

    page = _attach(port)
    now = dt.datetime.now()
    start = (now - dt.timedelta(days=days_back)).strftime("%Y-%m-%d") + " 00:00:00"
    end = now.strftime("%Y-%m-%d") + " 23:59:59"
    log(f"导出区间 {start} ~ {end}", "bill")

    for params in ({"behavior": "allow", "downloadPath": str(out_dir)},
                   {"behavior": "allowAndName", "downloadPath": str(out_dir)}):
        try:
            page.send("Page.setDownloadBehavior", params)
            break
        except Exception:  # noqa: BLE001
            continue

    # 1) 切到「货款明细导出」标签
    #    先等页面渲染完，再按包含匹配（文案可能带空格/后缀）
    ready = _wait_text(page, "货款明细", timeout=25)
    if not ready:
        log("页面还没渲染出货款明细，重载一次", "bill")
        page.goto(BILL_URL, wait="domcontentloaded", timeout=60)
        ready = _wait_text(page, "货款明细", timeout=30)
    if not ready:
        return {"ok": False, "error": "对账单页没加载出来"}

    if not (_click_text(page, "货款明细导出", contains=True)
            or _click_text(page, "明细导出", contains=True)):
        warn("没找到「货款明细导出」标签", "bill")
        return {"ok": False, "error": "找不到导出标签"}
    time.sleep(3.0)

    # 2) 点「导出」按钮。优先按文字找（布局会变，硬坐标不可靠），
    #    找不到再用兜底坐标。
    before = set(os.listdir(out_dir))
    # 坐标是 1600x1000 视口下实测的，比按文字找更稳（页面里「导出」字样太多）
    for t in ("mousePressed", "mouseReleased"):
        page.send("Input.dispatchMouseEvent",
                  {"type": t, "x": EXPORT_BTN[0], "y": EXPORT_BTN[1],
                   "button": "left", "clickCount": 1})
        time.sleep(0.08)
    log(f"点击导出按钮 @{EXPORT_BTN}", "bill")
    time.sleep(5.0)

    # 3) 等「下载账单」出现并点击
    deadline = time.time() + timeout
    clicked = False
    while time.time() < deadline:
        if _click_text(page, "下载账单"):
            clicked = True
            break
        time.sleep(3)
    if not clicked:
        return {"ok": False, "error": "导出任务没生成（没等到「下载账单」）"}

    # 4) 等文件落盘
    csv_path = None
    t0 = time.time()
    while time.time() - t0 < timeout:
        time.sleep(2)
        new = set(os.listdir(out_dir)) - before
        zips = [f for f in new if f.endswith(".zip")]
        csvs = [f for f in new if f.endswith(".csv")]
        if csvs:
            csv_path = out_dir / csvs[0]
            break
        for z in zips:
            with zipfile.ZipFile(out_dir / z) as zf:
                zf.extractall(out_dir)
            inner = [n for n in zipfile.ZipFile(out_dir / z).namelist()
                     if n.endswith(".csv")]
            if inner:
                csv_path = out_dir / inner[0]
                break
        if csv_path:
            break
    if not csv_path:
        return {"ok": False, "error": "下载超时"}

    rows = count_rows(csv_path)
    log(f"账单已就绪: {csv_path.name}（{rows} 条）", "bill")
    return {"ok": True, "csv": str(csv_path), "rows": rows,
            "range": f"{start} ~ {end}"}


def count_rows(csv_path) -> int:
    """数一下明细条数（跳过表头前的说明行）。"""
    try:
        with open(csv_path, encoding="gbk", errors="replace") as f:
            rows = list(csv.reader(f))
    except OSError:
        return 0
    for i, r in enumerate(rows):
        if r and r[0].strip() == "商户订单号":
            return len(rows) - i - 1
    return 0


def open_page(port: int = PORT) -> dict:
    """打开对账中心（登录态有效时直接进）。"""
    from ..browser.edge import Edge

    edge = Edge(headless=False, port=port)
    edge.start()
    page = edge.page("about:blank")
    page.goto(BILL_URL, wait="domcontentloaded", timeout=60)
    page.wait_ready(40)
    time.sleep(6)
    url = page.evaluate("location.href")
    return {"ok": "cashier" in (url or ""), "url": url}
