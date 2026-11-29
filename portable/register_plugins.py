# -*- coding: utf-8 -*-
"""把本地插件注册到 DSH profile。"""
import argparse
import json
import shutil
import time
from pathlib import Path

MAP = {
    "@local/pdd-aftersale-sync": "pdd-plugin",
    "@local/pdd-cs": "pdd-cs-plugin",
    "@local/pdd-login": "pdd-login-plugin",
    "@local/pdd-publish": "pdd-publish-plugin",
    "@local/wechat-channel": "wechat-plugin",
}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workspace", required=True)
    ap.add_argument("--profile", required=True)
    args = ap.parse_args()
    ws = Path(args.workspace)
    pkg_path = Path(args.profile) / "package.json"
    if not pkg_path.exists():
        print("WARN: 未找到", pkg_path, "，跳过 profile 注册")
        return
    shutil.copy2(pkg_path, pkg_path.with_name(
        pkg_path.name + ".bak-portable-" + time.strftime("%Y%m%d%H%M%S")))
    data = json.loads(pkg_path.read_text(encoding="utf-8"))
    deps = data.setdefault("dependencies", {})
    dsh = data.setdefault("dsh", {})
    profile = dsh.setdefault("profile", {})
    bundles = profile.setdefault("bundles", [])
    for name, folder in MAP.items():
        deps[name] = "link:" + str((ws / folder).resolve()).replace("\\", "/")
        if name not in bundles:
            bundles.append(name)
    pkg_path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("已注册插件:", ", ".join(MAP))


if __name__ == "__main__":
    main()
