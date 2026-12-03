# -*- coding: utf-8 -*-
"""宿主机调用 VM 里的自动回复执行器。

用法：
    python tools\\cs_auto_reply.py            # 生成并发送（按配置）
    python tools\\cs_auto_reply.py --dry-run  # 只生成建议
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
VMRUN = r"C:\Program Files (x86)\VMware\VMware Workstation\vmrun.exe"
VMX = r"C:\Users\z1137\Documents\Virtual Machines\客服\客服.vmx"
GUEST = ["-gu", "z1137", "-gp", "shensimiao"]
PY = r"C:\Program Files\Python310\python.exe"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    script = BASE / "tools" / "cs_autoreply_vm.py"
    subprocess.run([VMRUN, "-T", "ws", *GUEST, "copyFileFromHostToGuest", VMX,
                    str(script), r"C:\cs_autoreply_vm.py"], check=False, capture_output=True)

    arg = " --dry-run" if args.dry_run else ""
    cmd = f'/c ""{PY}" C:\\cs_autoreply_vm.py{arg}"'
    subprocess.run([VMRUN, "-T", "ws", *GUEST, "runProgramInGuest", VMX, "-interactive",
                    r"C:\Windows\System32\cmd.exe", cmd], check=False, capture_output=True, timeout=180)

    out = BASE / "_autoreply_result.json"
    subprocess.run([VMRUN, "-T", "ws", *GUEST, "copyFileFromGuestToHost", VMX,
                    r"C:\dsh_setup\autoreply.json", str(out)], check=False, capture_output=True)
    text = out.read_text(encoding="utf-8", errors="replace") if out.exists() else ""
    print(json.dumps({"raw": text[-1500:]}, ensure_ascii=True))
    try:
        data = json.loads(text.strip().splitlines()[-1])
    except Exception:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
