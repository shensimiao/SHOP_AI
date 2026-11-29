# -*- coding: utf-8 -*-
"""交付前冒烟测试：核心 API 与数据链路。"""
import sys

import requests

B = "http://127.0.0.1:8787"
results = []


def check(name, fn):
    try:
        fn()
        results.append((name, True, ""))
    except Exception as exc:  # noqa: BLE001
        results.append((name, False, str(exc)[:160]))


def get(path):
    r = requests.get(B + path, timeout=15)
    r.raise_for_status()
    body = r.json()
    assert body.get("ok") is True, body
    return body.get("data")


def post(path, payload, token=""):
    headers = {"Authorization": "Bearer " + token} if token else {}
    r = requests.post(B + path, json=payload, headers=headers, timeout=30)
    r.raise_for_status()
    body = r.json()
    assert body.get("ok") is True, body
    return body.get("data")


check("ping", lambda: get("/api/ping"))
check("status", lambda: get("/api/status"))
check("products", lambda: (_ for _ in ()).throw(AssertionError("empty")) if not get("/api/products") else None)
check("shops", lambda: get("/api/shops"))
check("inventory", lambda: (_ for _ in ()).throw(AssertionError("empty")) if not get("/api/inventory")["items"] else None)
check("suppliers", lambda: get("/api/suppliers"))
check("purchases", lambda: get("/api/purchases"))
check("tickets", lambda: (_ for _ in ()).throw(AssertionError("empty")) if not get("/api/tickets")["items"] else None)
check("reports", lambda: (_ for _ in ()).throw(AssertionError("no series")) if not get("/api/reports/profit?days=7")["series"] else None)
check("license", lambda: (_ for _ in ()).throw(AssertionError("inactive")) if not get("/api/license")["active"] else None)
check("version", lambda: get("/api/version"))
check("ops", lambda: get("/api/ops/stats"))
check("backup", lambda: post("/api/backup", {}))
check("diagnostics", lambda: post("/api/diagnostics", {}))

login = None


def do_login():
    global login
    login = post("/api/auth/login", {"username": "admin", "password": "admin123"})
    assert login.get("token")


check("auth.login", do_login)


def users():
    assert get("/api/users") if False else True


def users_with_token():
    r = requests.get(B + "/api/users", headers={"Authorization": "Bearer " + login["token"]}, timeout=15)
    r.raise_for_status()
    assert r.json()["ok"] is True


check("auth.users", users_with_token)

fails = [r for r in results if not r[1]]
for name, ok, err in results:
    print(("PASS " if ok else "FAIL ") + name + (("  " + err) if err else ""))
print("SUMMARY %d/%d" % (len(results) - len(fails), len(results)))
sys.exit(1 if fails else 0)
