# -*- coding: utf-8 -*-
"""诊断包：汇总版本/授权/数据量/最近日志，导出 zip，便于远程支持。"""
from __future__ import annotations

import json
import os
import platform
import traceback
import zipfile
from datetime import datetime

ROOT = os.environ.get("SHOPPULSE_ROOT") or os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(ROOT, "data")
LOGS = os.path.join(DATA, "logs")
DIAG = os.path.join(DATA, "diagnostics")
LOG_FILE = os.path.join(LOGS, "server.log")
MAX_LOG = 512 * 1024


def log_error(where: str) -> None:
    os.makedirs(LOGS, exist_ok=True)
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write("\n[%s] %s\n%s\n" % (datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                                          where, traceback.format_exc()))
        if os.path.getsize(LOG_FILE) > 2 * 1024 * 1024:
            with open(LOG_FILE, "r", encoding="utf-8", errors="replace") as f:
                tail = f.read()[-1024 * 1024:]
            with open(LOG_FILE, "w", encoding="utf-8") as f:
                f.write(tail)
    except OSError:
        pass


def _tail(path: str, limit: int = MAX_LOG) -> str:
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            data = f.read()
            return data[-limit:]
    except OSError:
        return ""


def collect(extra: dict | None = None) -> dict:
    os.makedirs(DIAG, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    name = "shoppulse-diagnostics-%s.zip" % stamp
    path = os.path.join(DIAG, name)
    summary = {
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "platform": platform.platform(),
        "python": platform.python_version(),
        "root": ROOT,
        "extra": extra or {},
    }
    audit = {}
    try:
        audit = json.load(open(os.path.join(DATA, "audit.json"), encoding="utf-8"))
    except (OSError, ValueError):
        pass
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("summary.json", json.dumps(summary, ensure_ascii=False, indent=2))
        z.writestr("audit.json", json.dumps(audit, ensure_ascii=False, indent=2))
        log = _tail(LOG_FILE)
        if log:
            z.writestr("server.log", log)
        files = []
        for fn in ("shoppulse.db", "shops.json", "product_library.json", "accounts.json",
                   "orders.json", "aftersales.json", "users.json"):
            p = os.path.join(DATA, fn)
            if os.path.exists(p):
                files.append({"name": fn, "bytes": os.path.getsize(p)})
        z.writestr("files.json", json.dumps(files, ensure_ascii=False, indent=2))
    return {"path": path, "name": name, "bytes": os.path.getsize(path)}


def resolve(name: str) -> str:
    if not name or os.path.basename(name) != name or not name.endswith(".zip"):
        raise ValueError("诊断包文件名不合法")
    p = os.path.join(DIAG, name)
    if not os.path.exists(p):
        raise ValueError("诊断包不存在")
    return p
