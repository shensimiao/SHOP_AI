# -*- coding: utf-8 -*-
"""SQLite 文档存储 + 每日备份。

现有模块仍按「读/写一个 JSON 文件」调用；这里按文件名路由到 SQLite，
同时把 JSON 作为可读镜像写回，兼容旧版本和人工查看。
"""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import threading
import time
import zipfile
from datetime import datetime

ROOT = os.environ.get("SHOPPULSE_ROOT") or os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(ROOT, "data")
DB_PATH = os.path.join(DATA, "shoppulse.db")
BACKUP_DIR = os.path.join(DATA, "backups")
LOCK = threading.RLock()

DOC_FILES = {
    "shops": "shops.json",
    "products": "product_library.json",
    "accounts": "accounts.json",
    "orders": "orders.json",
    "aftersales": "aftersales.json",
    "users": "users.json",
    "audit": "audit.json",
    "suppliers": "suppliers.json",
    "purchases": "purchases.json",
    "tickets": "tickets.json",
    "ad_spends": "ad_spends.json",
}
FILE_DOCS = {v: k for k, v in DOC_FILES.items()}


def _conn():
    os.makedirs(DATA, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=15, check_same_thread=False)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    return conn


def init() -> None:
    with LOCK:
        conn = _conn()
        try:
            conn.execute("""CREATE TABLE IF NOT EXISTS documents (
                name TEXT PRIMARY KEY,
                data TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )""")
            conn.execute("""CREATE TABLE IF NOT EXISTS meta (
                key TEXT PRIMARY KEY,
                value TEXT
            )""")
            conn.commit()
            for name, filename in DOC_FILES.items():
                row = conn.execute("SELECT 1 FROM documents WHERE name=?", (name,)).fetchone()
                if row:
                    continue
                path = os.path.join(DATA, filename)
                if not os.path.exists(path):
                    continue
                try:
                    with open(path, "r", encoding="utf-8") as f:
                        obj = json.load(f)
                except (OSError, ValueError):
                    continue
                conn.execute(
                    "INSERT INTO documents(name,data,updated_at) VALUES(?,?,?)",
                    (name, json.dumps(obj, ensure_ascii=False), datetime.now().strftime("%Y-%m-%d %H:%M:%S")))
                conn.commit()
        finally:
            conn.close()


def load_document(name: str, default=None):
    with LOCK:
        conn = _conn()
        try:
            row = conn.execute("SELECT data FROM documents WHERE name=?", (name,)).fetchone()
            if not row:
                return default
            try:
                return json.loads(row[0])
            except ValueError:
                return default
        finally:
            conn.close()


def save_document(name: str, obj) -> None:
    with LOCK:
        conn = _conn()
        try:
            conn.execute(
                "INSERT INTO documents(name,data,updated_at) VALUES(?,?,?) "
                "ON CONFLICT(name) DO UPDATE SET data=excluded.data, updated_at=excluded.updated_at",
                (name, json.dumps(obj, ensure_ascii=False), datetime.now().strftime("%Y-%m-%d %H:%M:%S")))
            conn.commit()
        finally:
            conn.close()
        # JSON 镜像，便于人工查看/旧工具兼容
        filename = DOC_FILES.get(name)
        if filename:
            path = os.path.join(DATA, filename)
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(obj, f, ensure_ascii=False, indent=2)
            os.replace(tmp, path)


def document_for_path(path: str):
    return FILE_DOCS.get(os.path.basename(path))


def _last_backup_date() -> str:
    with LOCK:
        conn = _conn()
        try:
            row = conn.execute("SELECT value FROM meta WHERE key='last_backup'").fetchone()
            return row[0] if row else ""
        finally:
            conn.close()


def _set_last_backup(value: str) -> None:
    with LOCK:
        conn = _conn()
        try:
            conn.execute("INSERT INTO meta(key,value) VALUES('last_backup',?) "
                         "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (value,))
            conn.commit()
        finally:
            conn.close()


def backup() -> dict:
    """打包数据库 + JSON 镜像，保留最近 7 份。"""
    os.makedirs(BACKUP_DIR, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    path = os.path.join(BACKUP_DIR, "shoppulse-%s.zip" % stamp)
    with LOCK:
        files = [DB_PATH] if os.path.exists(DB_PATH) else []
        for filename in DOC_FILES.values():
            p = os.path.join(DATA, filename)
            if os.path.exists(p):
                files.append(p)
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
            for p in files:
                z.write(p, arcname=os.path.basename(p))
    # prune
    backups = sorted(
        (os.path.join(BACKUP_DIR, f) for f in os.listdir(BACKUP_DIR)
         if f.startswith("shoppulse-") and f.endswith(".zip")),
        key=os.path.getmtime, reverse=True)
    for old in backups[7:]:
        try:
            os.remove(old)
        except OSError:
            pass
    _set_last_backup(datetime.now().strftime("%Y-%m-%d"))
    return {"path": path, "bytes": os.path.getsize(path), "at": stamp}


def daily_backup() -> dict | None:
    today = datetime.now().strftime("%Y-%m-%d")
    if _last_backup_date() == today:
        return None
    return backup()


def backup_status() -> dict:
    items = []
    if os.path.isdir(BACKUP_DIR):
        for f in sorted(os.listdir(BACKUP_DIR), reverse=True):
            if f.startswith("shoppulse-") and f.endswith(".zip"):
                p = os.path.join(BACKUP_DIR, f)
                items.append({"name": f, "bytes": os.path.getsize(p),
                              "mtime": datetime.fromtimestamp(os.path.getmtime(p)).strftime("%Y-%m-%d %H:%M")})
    return {"last_date": _last_backup_date(), "dir": BACKUP_DIR, "items": items[:7]}


def restore_backup(name: str) -> dict:
    """从备份 zip 恢复 JSON 文档（不覆盖当前 DB 文件，逐文档写回）。"""
    if not name or os.path.basename(name) != name or not name.endswith(".zip"):
        raise ValueError("备份文件名不合法")
    path = os.path.join(BACKUP_DIR, name)
    if not os.path.exists(path):
        raise ValueError("备份不存在")
    restored = []
    with zipfile.ZipFile(path) as z:
        names = {os.path.basename(n): n for n in z.namelist()}
        for doc, filename in DOC_FILES.items():
            member = names.get(filename)
            if not member:
                continue
            try:
                obj = json.loads(z.read(member).decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                continue
            save_document(doc, obj)
            restored.append(doc)
    if not restored:
        raise ValueError("备份里没有可恢复的数据")
    return {"restored": restored, "from": name}



init()
