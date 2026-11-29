# -*- coding: utf-8 -*-
"""本地多用户与权限：PBKDF2 密码、HMAC 无状态 token、角色分级、审计日志。"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
import uuid
from datetime import datetime

import store

USERS_DOC = "users"
AUDIT_DOC = "audit"
META_SECRET = "auth_secret"
META_REQUIRED = "auth_required"

ROLES = {
    "owner": {"name": "老板", "level": 40},
    "admin": {"name": "管理员", "level": 30},
    "operator": {"name": "运营", "level": 20},
    "viewer": {"name": "只读", "level": 10},
}
TOKEN_TTL = 7 * 24 * 3600


def _now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _b64e(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def _b64d(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _secret() -> bytes:
    conn = store._conn()
    try:
        row = conn.execute("SELECT value FROM meta WHERE key=?", (META_SECRET,)).fetchone()
        if row and row[0]:
            return row[0].encode("utf-8")
        value = secrets.token_hex(32)
        conn.execute("INSERT INTO meta(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                     (META_SECRET, value))
        conn.commit()
        return value.encode("utf-8")
    finally:
        conn.close()


def _hash(password: str, salt: str) -> str:
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt), 120000).hex()


def _load_users():
    doc = store.load_document(USERS_DOC, None)
    if not isinstance(doc, dict) or not isinstance(doc.get("users"), list):
        doc = {"users": []}
    if not doc["users"]:
        salt = secrets.token_hex(16)
        doc["users"].append({
            "id": "u-" + uuid.uuid4().hex[:8],
            "username": "admin",
            "name": "店主",
            "role": "owner",
            "salt": salt,
            "password_hash": _hash("admin123", salt),
            "enabled": True,
            "must_change_password": True,
            "created_at": _now(),
            "last_login": "",
        })
        store.save_document(USERS_DOC, doc)
    return doc


def _save_users(doc):
    store.save_document(USERS_DOC, doc)


def public_user(u):
    return {k: u.get(k) for k in ("id", "username", "name", "role", "enabled", "created_at", "last_login", "must_change_password")}


def role_level(role):
    return ROLES.get(role, {}).get("level", 0)


def list_users():
    return [public_user(u) for u in _load_users()["users"]]


def find_user(username=None, uid=None):
    for u in _load_users()["users"]:
        if username and u["username"] == username:
            return u
        if uid and u["id"] == uid:
            return u
    return None


def _token(uid: str) -> str:
    payload = json.dumps({"uid": uid, "exp": int(time.time()) + TOKEN_TTL}).encode("utf-8")
    sig = hmac.new(_secret(), payload, hashlib.sha256).digest()
    return _b64e(payload) + "." + _b64e(sig)


def verify(token: str):
    if not token or "." not in token:
        return None
    raw_b64, sig_b64 = token.split(".", 1)
    try:
        raw = _b64d(raw_b64)
        sig = _b64d(sig_b64)
    except Exception:  # noqa: BLE001
        return None
    if not hmac.compare_digest(hmac.new(_secret(), raw, hashlib.sha256).digest(), sig):
        return None
    try:
        payload = json.loads(raw.decode("utf-8"))
    except ValueError:
        return None
    if int(payload.get("exp") or 0) < time.time():
        return None
    u = find_user(uid=payload.get("uid"))
    if not u or not u.get("enabled", True):
        return None
    return public_user(u)


def login(username: str, password: str):
    doc = _load_users()
    u = next((x for x in doc["users"] if x["username"] == (username or "").strip()), None)
    if not u or not u.get("enabled", True):
        raise ValueError("账号或密码错误")
    if not hmac.compare_digest(_hash(password or "", u["salt"]), u["password_hash"]):
        raise ValueError("账号或密码错误")
    u["last_login"] = _now()
    _save_users(doc)
    audit(public_user(u), "login", "")
    return {"token": _token(u["id"]), "user": public_user(u)}


def create_user(username, password, name, role):
    username = (username or "").strip()
    if not username or not password or len(password) < 6:
        raise ValueError("用户名必填，密码至少 6 位")
    if role not in ROLES:
        raise ValueError("角色不合法")
    doc = _load_users()
    if any(u["username"] == username for u in doc["users"]):
        raise ValueError("用户名已存在")
    salt = secrets.token_hex(16)
    u = {
        "id": "u-" + uuid.uuid4().hex[:8],
        "username": username,
        "name": name or username,
        "role": role,
        "salt": salt,
        "password_hash": _hash(password, salt),
        "enabled": True,
        "must_change_password": False,
        "created_at": _now(),
        "last_login": "",
    }
    doc["users"].append(u)
    _save_users(doc)
    return public_user(u)


def update_user(uid, changes: dict):
    doc = _load_users()
    for u in doc["users"]:
        if u["id"] != uid:
            continue
        if "name" in changes and changes["name"]:
            u["name"] = str(changes["name"])
        if "role" in changes and changes["role"] in ROLES:
            u["role"] = changes["role"]
        if "enabled" in changes:
            u["enabled"] = bool(changes["enabled"])
        if changes.get("password"):
            if len(str(changes["password"])) < 6:
                raise ValueError("密码至少 6 位")
            u["salt"] = secrets.token_hex(16)
            u["password_hash"] = _hash(str(changes["password"]), u["salt"])
            u["must_change_password"] = False
        _save_users(doc)
        return public_user(u)
    raise ValueError("用户不存在")


def change_password(uid: str, old: str, new: str):
    if not new or len(new) < 6:
        raise ValueError("新密码至少 6 位")
    doc = _load_users()
    u = next((x for x in doc["users"] if x["id"] == uid), None)
    if not u:
        raise ValueError("用户不存在")
    if not hmac.compare_digest(_hash(old or "", u["salt"]), u["password_hash"]):
        raise ValueError("原密码不正确")
    u["salt"] = secrets.token_hex(16)
    u["password_hash"] = _hash(new, u["salt"])
    u["must_change_password"] = False
    _save_users(doc)
    return public_user(u)


def delete_user(uid, operator_id=""):
    doc = _load_users()
    target = next((u for u in doc["users"] if u["id"] == uid), None)
    if not target:
        raise ValueError("用户不存在")
    if target["role"] == "owner" and sum(1 for u in doc["users"] if u["role"] == "owner" and u.get("enabled")) <= 1:
        raise ValueError("至少保留一个老板账号")
    if uid == operator_id:
        raise ValueError("不能删除自己")
    doc["users"] = [u for u in doc["users"] if u["id"] != uid]
    _save_users(doc)
    return {"deleted": uid}


def auth_required() -> bool:
    conn = store._conn()
    try:
        row = conn.execute("SELECT value FROM meta WHERE key=?", (META_REQUIRED,)).fetchone()
        return bool(row and row[0] == "1")
    finally:
        conn.close()


def set_required(value: bool):
    conn = store._conn()
    try:
        conn.execute("INSERT INTO meta(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                     (META_REQUIRED, "1" if value else "0"))
        conn.commit()
    finally:
        conn.close()


def audit(user, action, detail=""):
    doc = store.load_document(AUDIT_DOC, None)
    if not isinstance(doc, dict) or not isinstance(doc.get("items"), list):
        doc = {"items": []}
    doc["items"].append({"at": _now(), "user": (user or {}).get("username", ""),
                         "role": (user or {}).get("role", ""), "action": action,
                         "detail": str(detail)[:200]})
    doc["items"] = doc["items"][-500:]
    store.save_document(AUDIT_DOC, doc)
