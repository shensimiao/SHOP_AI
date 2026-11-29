# -*- coding: utf-8 -*-
"""发行方工具：生成密钥对、签发授权码、批量签发、吊销、查看状态。"""
import argparse
import csv
import json

import license as lic


def _issue(plan, days, machine):
    key = lic.new_key(plan, days, machine)
    try:
        payload = lic.parse_key(key)
        lic.record(payload, key)
    except Exception:
        pass
    return key


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("init", help="生成密钥对（私钥不要随安装包发布）")
    p = sub.add_parser("issue", help="签发授权码")
    p.add_argument("--plan", default="pro", choices=list(lic.PLANS))
    p.add_argument("--days", type=int, default=365)
    p.add_argument("--machine", default="auto", help="机器码；auto=当前机器，空字符串=不绑定")

    b = sub.add_parser("batch", help="按 CSV 批量签发（列：name,machine,plan,days）")
    b.add_argument("--file", required=True)
    b.add_argument("--plan", default="pro")
    b.add_argument("--days", type=int, default=365)

    r = sub.add_parser("revoke", help="吊销授权码")
    r.add_argument("--id", required=True)

    sub.add_parser("list", help="列出已签发授权码")
    sub.add_parser("status", help="查看本机授权状态")

    args = ap.parse_args()
    if args.cmd == "init":
        lic.ensure_keys()
        print("公钥:", lic.PUBLIC_KEY_FILE)
        print("私钥:", lic.PRIVATE_KEY_FILE)
        print("机器码:", lic.machine_id())
        return
    if args.cmd == "issue":
        machine = lic.machine_id() if args.machine == "auto" else args.machine
        key = _issue(args.plan, args.days, machine)
        print(key)
        print(json.dumps({"plan": args.plan, "days": args.days, "machine": machine},
                         ensure_ascii=False))
        return
    if args.cmd == "batch":
        rows = []
        with open(args.file, "r", encoding="utf-8-sig", newline="") as f:
            for row in csv.DictReader(f):
                plan = (row.get("plan") or args.plan).strip()
                days = int(row.get("days") or args.days)
                machine = (row.get("machine") or "").strip()
                key = _issue(plan, days, machine)
                rows.append({"name": row.get("name") or "", "machine": machine,
                             "plan": plan, "days": days, "key": key})
        out = args.file.rsplit(".", 1)[0] + "_keys.csv"
        with open(out, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=["name", "machine", "plan", "days", "key"])
            w.writeheader()
            w.writerows(rows)
        print("已签发 %d 个，输出：%s" % (len(rows), out))
        return
    if args.cmd == "revoke":
        ids = lic.revoke(args.id)
        print(json.dumps({"revoked": ids}, ensure_ascii=False, indent=2))
        return
    if args.cmd == "list":
        print(json.dumps(lic.registry(), ensure_ascii=False, indent=2))
        return
    print(json.dumps(lic.status(), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
