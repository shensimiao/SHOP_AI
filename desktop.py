# -*- coding: utf-8 -*-
"""店脉 ShopPulse 桌面客户端入口。

启动本地服务 + 原生窗口（WebView2）。数据目录固定在程序旁边，
DSH 插件能力通过 integrations.py 桥接。
"""
import os
import socket
import sys
import threading
import time

APP_DIR = os.path.dirname(sys.executable) if getattr(sys, "frozen", False) else os.path.dirname(os.path.abspath(__file__))
os.environ["SHOPPULSE_ROOT"] = APP_DIR
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)


def port_open(port=8787):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.3)
        return s.connect_ex(("127.0.0.1", port)) == 0


def main():
    httpd = None
    if not port_open():
        import server
        httpd = server.create_server()
        server.engine.ensure_demo()
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        threading.Thread(target=server.scheduler, daemon=True).start()
        for _ in range(60):
            if port_open():
                break
            time.sleep(0.1)

    import webview
    webview.create_window(
        "店脉 ShopPulse · 多平台店铺看板",
        "http://127.0.0.1:8787",
        width=1480,
        height=940,
        min_size=(1180, 720),
        text_select=True,
    )
    webview.start()
    if httpd:
        httpd.shutdown()


if __name__ == "__main__":
    main()
