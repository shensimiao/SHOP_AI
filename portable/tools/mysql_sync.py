# -*- coding: utf-8 -*-
"""MySQL 同步 CLI（宿主机推、虚拟机拉）。

宿主机：
    python tools\\mysql_sync.py --push
虚拟机：
    python tools\\mysql_sync.py --pull-cs

配置：data/mysql.json 或环境变量 SHOPPULSE_MYSQL_URL
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

import mysql_store  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--push", action="store_true", help="把看板数据推到 MySQL")
    ap.add_argument("--pull-cs", action="store_true", help="从 MySQL 拉客服映射/话术/配置")
    ap.add_argument("--init", action="store_true", help="只建表")
    ap.add_argument("--status", action="store_true", help="连接状态与行数")
    args = ap.parse_args()

    if args.init:
        conn = mysql_store.connect()
        mysql_store.ensure_schema(conn)
        conn.close()
        print(json.dumps({"ok": True, "schema": "ready"}, ensure_ascii=False))
    if args.push:
        print(json.dumps(mysql_store.push_all(), ensure_ascii=False))
    if args.pull_cs:
        print(json.dumps(mysql_store.pull_cs_bundle(), ensure_ascii=False))
    if args.status or not any((args.init, args.push, args.pull_cs)):
        print(json.dumps(mysql_store.status(), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
