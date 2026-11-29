"""开一个可见的 Edge，停在 1688 买家订单页，保持窗口存活 —— 供人工/模拟点击下载。

headless 下点「下载」拿不到文件（1688 是 JS 触发的下载，被拦），
所以这里用可见窗口 + 真实鼠标点击把文件落到本地。
"""
from __future__ import annotations

import time
from pathlib import Path

from pdd_workbench.browser import jspage
from pdd_workbench.browser.edge import Edge
from pdd_workbench.core import config

URL = ("https://air.1688.com/app/ctf-page/trade-order-list/"
       "buyer-order-list.html?page=1&pageSize=10")
STOP = Path(__file__).resolve().parent.parent / "data" / "visible_edge.stop"


def main() -> None:
    STOP.unlink(missing_ok=True)
    edge = Edge(headless=False, port=9597)
    edge.start()
    try:
        page = edge.page("about:blank")
        page.send("Emulation.clearDeviceMetricsOverride")
        jspage.inject_cookies(page, "1688")
        page.goto(URL, wait="domcontentloaded", timeout=60)
        page.wait_ready(30)
        page.evaluate("new Promise(r=>setTimeout(r,6000))")
        for _ in range(3):
            try:
                if not page.evaluate(jspage.DISMISS_JS):
                    break
            except Exception:
                break
            page.evaluate("new Promise(r=>setTimeout(r,1200))")
        print("READY", flush=True)
        for _ in range(900):
            if STOP.exists():
                print("STOP", flush=True)
                break
            time.sleep(1)
    finally:
        edge.stop(keep=True)


if __name__ == "__main__":
    main()
