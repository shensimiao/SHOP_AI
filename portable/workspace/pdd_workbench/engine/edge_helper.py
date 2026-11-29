"""打开/关闭 1688 订单页的可见 Edge（导出下载用）。"""
from __future__ import annotations

import time
from pathlib import Path

from ..browser import jspage
from ..browser.edge import Edge
from ..core import config

URL = ("https://air.1688.com/app/ctf-page/trade-order-list/"
       "buyer-order-list.html?page=1&pageSize=10")
STOP = config.DATA / "visible_edge.stop"


def open_orders_page(port: int = 9599, wait: float = 6.0):
    STOP.unlink(missing_ok=True)
    edge = Edge(headless=False, port=port)
    edge.start()
    page = edge.page("about:blank")
    try:
        page.send("Emulation.clearDeviceMetricsOverride")
    except Exception:  # noqa: BLE001
        pass
    jspage.inject_cookies(page, "1688")
    page.goto(URL, wait="domcontentloaded", timeout=60)
    page.wait_ready(30)
    page.evaluate(f"new Promise(r=>setTimeout(r,{int(wait*1000)}))")
    for _ in range(3):
        try:
            if not page.evaluate(jspage.DISMISS_JS):
                break
        except Exception:  # noqa: BLE001
            break
        page.evaluate("new Promise(r=>setTimeout(r,1200))")
    return edge, page


def close(edge) -> None:
    try:
        edge.stop()
    except Exception:  # noqa: BLE001
        pass
