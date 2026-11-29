# -*- coding: utf-8 -*-
"""版本与更新检查。"""
from __future__ import annotations

import json
import os
import urllib.request

ROOT = os.environ.get("SHOPPULSE_ROOT") or os.path.dirname(os.path.abspath(__file__))
VERSION = "1.7.0"
BUILD = "2026-11-24"
CHANNEL = "stable"
UPDATE_FILE = os.path.join(ROOT, "update.json")


def _tuple(v: str):
    parts = []
    for p in (v or "0").replace("-", ".").split("."):
        try:
            parts.append(int(p))
        except ValueError:
            parts.append(0)
    return tuple(parts + [0, 0, 0])[:4]


def current() -> dict:
    return {"version": VERSION, "build": BUILD, "channel": CHANNEL}


def check(url: str = "") -> dict:
    """读取本地 update.json 或远程 URL，比较版本。"""
    src = url or os.environ.get("SHOPPULSE_UPDATE_URL") or ""
    try:
        if src:
            with urllib.request.urlopen(src, timeout=8) as r:
                info = json.loads(r.read().decode("utf-8"))
        else:
            with open(UPDATE_FILE, "r", encoding="utf-8") as f:
                info = json.load(f)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": "检查更新失败：%s" % exc, "current": current()}
    latest = str(info.get("version") or "")
    available = _tuple(latest) > _tuple(VERSION)
    return {
        "ok": True,
        "current": current(),
        "latest": latest,
        "available": available,
        "notes": info.get("notes") or "",
        "url": info.get("url") or "",
        "sha256": info.get("sha256") or "",
        "released": info.get("released") or "",
    }
