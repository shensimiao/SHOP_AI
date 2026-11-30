# -*- coding: utf-8 -*-
"""在虚拟机/独立桌面运行：从共享目录拉取客服商品数据。

共享目录由宿主机 `tools/cs_bundle_export.py` 写入，本脚本单向导入到本机工作区：
    output/商品映射表.json
    data/话术库.json
    data/自动回复配置.json

用法：
    python tools/cs_bundle_import.py --src "\\\\VMware-host\\Shared Folders\\cs_bundle" --workspace "C:\\dsh\\default-workspace" --interval 15
"""
from __future__ import annotations

import argparse
import json
import shutil
import time
from pathlib import Path

MAP = {
    "商品映射表.json": ("output", "商品映射表.json"),
    "话术库.json": ("data", "话术库.json"),
    "自动回复配置.json": ("data", "自动回复配置.json"),
}


def load_meta(src: Path) -> dict:
    try:
        return json.loads((src / "meta.json").read_text(encoding="utf-8"))
    except Exception:
        return {}


def sync_once(src: Path, workspace: Path) -> dict:
    meta = load_meta(src)
    copied = {}
    for name, (sub, target) in MAP.items():
        s = src / name
        if not s.exists():
            continue
        d = workspace / sub / target
        d.parent.mkdir(parents=True, exist_ok=True)
        if not d.exists() or d.stat().st_size != s.stat().st_size or d.read_bytes() != s.read_bytes():
            shutil.copy2(s, d)
            copied[name] = True
    return {"from": str(src), "to": str(workspace), "copied": copied,
            "bundle_time": meta.get("updated_at"), "at": time.strftime("%Y-%m-%d %H:%M:%S")}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", required=True)
    ap.add_argument("--workspace", required=True)
    ap.add_argument("--interval", type=int, default=0)
    args = ap.parse_args()
    src = Path(args.src)
    ws = Path(args.workspace)
    while True:
        try:
            print(json.dumps(sync_once(src, ws), ensure_ascii=False))
        except Exception as exc:  # noqa: BLE001
            print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        if args.interval <= 0:
            return 0
        time.sleep(args.interval)


if __name__ == "__main__":
    raise SystemExit(main())
