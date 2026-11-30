# -*- coding: utf-8 -*-
"""1688 扫码登录：打开登录页，截图二维码并转发微信。"""
from __future__ import annotations

import base64
import json
import time
from pathlib import Path

from ..browser.edge import Edge
from ..wechat import qr

OUT = Path(__file__).resolve().parents[1] / "data" / "qr"
OUT.mkdir(parents=True, exist_ok=True)


def run(port: int = 9600) -> dict:
    edge = Edge(headless=False, port=port)
    edge.start()
    p = edge.page("https://login.1688.com/member/signin.htm")
    p.wait_ready(40)
    time.sleep(5)
    p.send("Page.enable")
    shot = p.send("Page.captureScreenshot", {"format": "png"})
    path = OUT / ("1688_login_%s.png" % time.strftime("%Y%m%d-%H%M%S"))
    path.write_bytes(base64.b64decode(shot["data"]))
    sent = qr.push_qr(path, "1688 登录二维码：请用 1688/淘宝 App 扫码，扫完回「登录好了」")
    return {"ok": True, "path": str(path), "sent": sent}


if __name__ == "__main__":
    print(json.dumps(run(), ensure_ascii=False))
