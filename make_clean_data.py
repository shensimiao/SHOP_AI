# -*- coding: utf-8 -*-
"""把发布目录的 data 替换为干净演示数据（保留授权公钥）。"""
import argparse
import json
import os
import shutil

SRC_DATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")

ap = argparse.ArgumentParser()
ap.add_argument("--target", required=True)
args = ap.parse_args()
target = os.path.abspath(args.target)
os.makedirs(target, exist_ok=True)

# 清空旧数据（保留目录）
for name in os.listdir(target):
    p = os.path.join(target, name)
    if os.path.isdir(p):
        shutil.rmtree(p, ignore_errors=True)
    else:
        try:
            os.remove(p)
        except OSError:
            pass

json.dump([], open(os.path.join(target, "product_library.json"), "w", encoding="utf-8"))
json.dump({"accounts": [], "auto_sync_minutes": 0},
          open(os.path.join(target, "accounts.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=2)
json.dump({"items": {}, "updated_at": ""},
          open(os.path.join(target, "orders.json"), "w", encoding="utf-8"))
json.dump({"items": {}, "updated_at": ""},
          open(os.path.join(target, "aftersales.json"), "w", encoding="utf-8"))
json.dump([
    {"id": "shop-demo", "name": "演示店铺", "platform": "pdd", "status": "正常",
     "sales30d": 0, "orders30d": 0, "pendingShip": 0, "afterSale": 0,
     "rating": 0, "target30d": 0, "expireAt": "", "note": "发布版演示店铺", "createdAt": "2026-01-01"}
], open(os.path.join(target, "shops.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=2)

pub = os.path.join(SRC_DATA, "license_public.pem")
if os.path.exists(pub):
    shutil.copy2(pub, os.path.join(target, "license_public.pem"))

print("clean data ->", target)
