"""常驻的 PDD 商家后台浏览器（可见 Edge），供后续多次 attach 操作。

用法：
  py -m pdd_workbench.engine.pdd_web [url] [--stop]
启动后窗口常驻，直到 data/pdd_web.stop 出现（或手动关闭）。
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

from ..browser import jspage
from ..browser.edge import Edge
from ..core import config

PORT = 9605
STOP = config.DATA / "pdd_web.stop"
DEFAULT_URL = "https://mms.pinduoduo.com/goods/list"


def main() -> None:
    url = DEFAULT_URL
    for a in sys.argv[1:]:
        if a.startswith("http"):
            url = a
    STOP.unlink(missing_ok=True)
    edge = Edge(headless=False, port=PORT)
    edge.start()
    try:
        page = edge.page("about:blank")
        try:
            page.send("Emulation.clearDeviceMetricsOverride")
        except Exception:  # noqa: BLE001
            pass
        jspage.inject_cookies(page, "pinduoduo")
        page.goto(url, wait="domcontentloaded", timeout=60)
        page.wait_ready(30)
        page.evaluate("new Promise(r=>setTimeout(r,6000))")
        for _ in range(4):
            try:
                if not page.evaluate(jspage.DISMISS_JS):
                    break
            except Exception:  # noqa: BLE001
                break
            page.evaluate("new Promise(r=>setTimeout(r,1500))")
        print("READY", url, flush=True)
        for _ in range(1800):
            if STOP.exists():
                print("STOP", flush=True)
                break
            time.sleep(1)
    finally:
        edge.stop(keep=True)


if __name__ == "__main__":
    main()
