# -*- coding: utf-8 -*-
"""1688 扫码登录：打开登录页、二维码发微信、轮询登录结果。"""
from __future__ import annotations

import base64
import json
import time
from pathlib import Path

from ..browser.edge import Edge
from ..wechat import qr

OUT = Path(__file__).resolve().parents[1] / "data" / "qr"
OUT.mkdir(parents=True, exist_ok=True)
DETAIL = "https://detail.1688.com/offer/975405079167.html"


def _logged_in(p) -> bool:
    try:
        text = p.text() or ""
    except Exception:
        return False
    return "一键登录" not in text and "登录查看全部规格" not in text


def status(port: int = 9600) -> dict:
    edge = Edge(headless=False, port=port)
    edge.start()
    p = edge.page(DETAIL)
    p.wait_ready(40)
    time.sleep(3)
    return {"ok": True, "logged_in": _logged_in(p)}


def login(port: int = 9600, timeout: int = 240) -> dict:
    edge = Edge(headless=False, port=port)
    edge.start()
    check = edge.page(DETAIL)
    check.wait_ready(40)
    time.sleep(3)
    if _logged_in(check):
        return {"ok": True, "logged_in": True, "already": True}

    p = edge.page("https://login.1688.com/member/signin.htm")
    p.wait_ready(40)
    time.sleep(5)
    p.send("Page.enable")
    shot = p.send("Page.captureScreenshot", {"format": "png"})
    path = OUT / ("1688_login_%s.png" % time.strftime("%Y%m%d-%H%M%S"))
    path.write_bytes(base64.b64decode(shot["data"]))
    pushed = qr.push_qr(path, "1688 登录二维码：请用 1688/淘宝 App 扫码，扫完自动继续")

    deadline = time.time() + timeout
    while time.time() < deadline:
        time.sleep(5)
        if _logged_in(check):
            return {"ok": True, "logged_in": True, "qr": str(path), "push": pushed}
    return {"ok": False, "logged_in": False, "qr": str(path), "push": pushed,
            "error": "timeout"}


if __name__ == "__main__":
    import sys
    if len(sys.argv) > 1 and sys.argv[1] == "status":
        print(json.dumps(status(), ensure_ascii=False))
    else:
        print(json.dumps(login(), ensure_ascii=False))
