# -*- coding: utf-8 -*-
"""扫码登录二维码统一转发到微信。

微信图片通道不稳定时，同时发一条局域网图片链接作为兜底。
"""
from __future__ import annotations

import functools
import socket
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

_SERVER = {"started": False, "port": 8899}


def _lan_ip() -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        if ip and not ip.startswith("127."):
            return ip
    except Exception:
        pass
    try:
        for ip in socket.gethostbyname_ex(socket.gethostname())[2]:
            if ip.startswith("192.168.") and not ip.startswith("192.168.192."):
                return ip
    except Exception:
        pass
    return "127.0.0.1"


def _ensure_server(directory: Path) -> None:
    if _SERVER["started"]:
        return
    handler = functools.partial(SimpleHTTPRequestHandler, directory=str(directory))
    try:
        httpd = ThreadingHTTPServer(("0.0.0.0", _SERVER["port"]), handler)
    except OSError:
        _SERVER["started"] = True
        return
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    _SERVER["started"] = True


def push_qr(path: str | Path, caption: str = "请扫码登录（2 分钟内有效）") -> dict:
    from . import channel

    p = Path(path)
    sent = channel.send_image(str(p), caption=caption)
    link = ""
    try:
        _ensure_server(p.parent)
        link = f"http://{_lan_ip()}:{_SERVER['port']}/{p.name}"
        channel.send(f"{caption}\n{link}", target=None)
    except Exception as exc:  # noqa: BLE001
        return {"image": sent, "link": link, "link_error": str(exc)[:120]}
    return {"image": sent, "link": link, "ok": True}
