# -*- coding: utf-8 -*-
"""把看板的客服商品数据打包到共享目录（宿主机运行）。

共享目录给虚拟机/独立桌面读取，实现「商品/话术/配置」单向实时同步。

用法：
    python tools/cs_bundle_export.py --out "D:\\vm-share\\cs_bundle" --interval 30
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import time
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent

FILES = {
    "商品映射表.json": BASE / "output" / "商品映射表.json",
    "话术库.json": BASE / "data" / "话术库.json",
    "自动回复配置.json": BASE / "data" / "自动回复配置.json",
}


def digest(path: Path) -> str:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()[:16]
    except OSError:
        return ""


def sync_once(out: Path) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    copied = {}
    for name, src in FILES.items():
        if not src.exists():
            continue
        dst = out / name
        d = digest(src)
        if not dst.exists() or digest(dst) != d:
            shutil.copy2(src, dst)
            copied[name] = d
    meta = {
        "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "files": {n: digest(out / n) for n in FILES if (out / n).exists()},
        "copied": copied,
    }
    (out / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    return meta


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True, help="共享目录，例如 D:\\vm-share\\cs_bundle")
    ap.add_argument("--interval", type=int, default=0, help=">0 时循环同步（秒）")
    args = ap.parse_args()
    out = Path(args.out)
    while True:
        meta = sync_once(out)
        print(json.dumps(meta, ensure_ascii=False))
        if args.interval <= 0:
            return 0
        time.sleep(args.interval)


if __name__ == "__main__":
    raise SystemExit(main())
