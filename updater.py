# -*- coding: utf-8 -*-
"""自动更新：下载安装包、校验 SHA256、启动安装程序。"""
from __future__ import annotations

import hashlib
import os
import subprocess
import threading
import time
import urllib.parse
import urllib.request
from datetime import datetime

ROOT = os.environ.get("SHOPPULSE_ROOT") or os.path.dirname(os.path.abspath(__file__))
UPDATES_DIR = os.path.join(ROOT, "data", "updates")
MAX_BYTES = 300 * 1024 * 1024
_state = {"status": "idle", "progress": 0, "path": "", "error": "", "version": "", "at": ""}
_lock = threading.Lock()


def _set(**kw):
    with _lock:
        _state.update(kw)
        _state["at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def status() -> dict:
    with _lock:
        return dict(_state)


def _valid_url(url: str) -> bool:
    p = urllib.parse.urlparse(url or "")
    return p.scheme in ("https", "http") and bool(p.netloc)


def download(url: str, sha256: str = "", version: str = "") -> dict:
    if not _valid_url(url):
        raise ValueError("下载地址不合法")
    with _lock:
        if _state.get("status") == "downloading":
            return dict(_state)
    os.makedirs(UPDATES_DIR, exist_ok=True)
    name = "shoppulse-%s-setup.exe" % (version or time.strftime("%Y%m%d%H%M%S"))
    name = "".join(c for c in name if c.isalnum() or c in ".-_")
    target = os.path.join(UPDATES_DIR, name)
    _set(status="downloading", progress=0, path="", error="", version=version)

    def worker():
        tmp = target + ".part"
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "ShopPulse-Updater"})
            with urllib.request.urlopen(req, timeout=30) as r, open(tmp, "wb") as f:
                total = int(r.headers.get("Content-Length") or 0)
                got = 0
                h = hashlib.sha256()
                while True:
                    chunk = r.read(256 * 1024)
                    if not chunk:
                        break
                    got += len(chunk)
                    if got > MAX_BYTES:
                        raise ValueError("安装包超过 300MB，已中止")
                    h.update(chunk)
                    f.write(chunk)
                    if total:
                        _set(progress=min(99, int(got * 100 / total)))
            digest = h.hexdigest().lower()
            if sha256 and digest != sha256.lower():
                raise ValueError("SHA256 校验失败")
            os.replace(tmp, target)
            _set(status="done", progress=100, path=target)
        except Exception as exc:  # noqa: BLE001
            try:
                if os.path.exists(tmp):
                    os.remove(tmp)
            except OSError:
                pass
            _set(status="error", error=str(exc)[:200])

    threading.Thread(target=worker, daemon=True).start()
    return status()


def apply(path: str) -> dict:
    p = os.path.abspath(path or "")
    if not p.startswith(os.path.abspath(UPDATES_DIR) + os.sep) or not os.path.exists(p):
        raise ValueError("安装包路径不合法")
    if not p.lower().endswith(".exe"):
        raise ValueError("只支持 exe 安装包")
    subprocess.Popen([p, "/SILENT", "/CLOSEAPPLICATIONS", "/RESTARTAPPLICATIONS"],
                     close_fds=True)
    return {"started": True, "path": p}
