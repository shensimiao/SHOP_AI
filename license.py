# -*- coding: utf-8 -*-
"""店脉授权与试用：离线授权码（Ed25519 签名）+ 14 天试用。

授权码格式：SP-<base64url(payload)>.<base64url(signature)>
payload: {id, plan, expires, machine, seats, issued}
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import platform
import time
import uuid
from datetime import datetime, timedelta

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

ROOT = os.environ.get("SHOPPULSE_ROOT") or os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(ROOT, "data")
LICENSE_FILE = os.path.join(DATA, "license.json")
PUBLIC_KEY_FILE = os.path.join(DATA, "license_public.pem")
PRIVATE_KEY_FILE = os.path.join(DATA, "license_private.pem")
REGISTRY_FILE = os.path.join(DATA, "licenses.json")
REVOKED_FILE = os.path.join(DATA, "revoked.json")

PLANS = {
    "trial": {"name": "试用版", "shops": 2, "users": 1, "days": 14},
    "basic": {"name": "基础版", "shops": 3, "users": 1, "days": 365},
    "pro": {"name": "专业版", "shops": 10, "users": 3, "days": 365},
    "enterprise": {"name": "旗舰版", "shops": 99, "users": 20, "days": 365},
}


def _b64e(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def _b64d(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def machine_id() -> str:
    raw = "|".join([
        str(uuid.getnode()),
        platform.node(),
        os.environ.get("COMPUTERNAME", ""),
        os.environ.get("PROCESSOR_IDENTIFIER", ""),
    ])
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16].upper()


def ensure_keys() -> None:
    """首次运行生成密钥对；发布时只带 public，不要把 private 打进安装包。"""
    os.makedirs(DATA, exist_ok=True)
    if os.path.exists(PRIVATE_KEY_FILE) and os.path.exists(PUBLIC_KEY_FILE):
        return
    private = Ed25519PrivateKey.generate()
    public = private.public_key()
    with open(PRIVATE_KEY_FILE, "wb") as f:
        f.write(private.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption()))
    with open(PUBLIC_KEY_FILE, "wb") as f:
        f.write(public.public_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PublicFormat.SubjectPublicKeyInfo))


def _public_key() -> Ed25519PublicKey:
    ensure_keys()
    with open(PUBLIC_KEY_FILE, "rb") as f:
        return serialization.load_pem_public_key(f.read())


def new_key(plan: str, days: int, machine: str = "", license_id: str = "") -> str:
    """用本地私钥签发授权码（仅店主/发行方使用）。"""
    ensure_keys()
    plan = plan if plan in PLANS else "pro"
    payload = {
        "id": license_id or ("SP-" + uuid.uuid4().hex[:10].upper()),
        "plan": plan,
        "expires": (datetime.now() + timedelta(days=int(days))).strftime("%Y-%m-%d"),
        "machine": machine or "",
        "seats": PLANS[plan]["users"],
        "issued": datetime.now().strftime("%Y-%m-%d"),
    }
    with open(PRIVATE_KEY_FILE, "rb") as f:
        private = serialization.load_pem_private_key(f.read(), password=None)
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    sig = private.sign(raw)
    return "SP-%s.%s" % (_b64e(raw), _b64e(sig))


def parse_key(key: str) -> dict:
    key = (key or "").strip()
    if not key.startswith("SP-") or "." not in key:
        raise ValueError("授权码格式不正确")
    body = key[3:]
    raw_b64, sig_b64 = body.split(".", 1)
    raw = _b64d(raw_b64)
    sig = _b64d(sig_b64)
    try:
        _public_key().verify(sig, raw)
    except Exception as exc:  # noqa: BLE001
        raise ValueError("授权码签名无效") from exc
    payload = json.loads(raw.decode("utf-8"))
    if payload.get("id") in _revoked():
        raise ValueError("授权码已被吊销")
    exp = payload.get("expires") or ""
    if exp and exp < datetime.now().strftime("%Y-%m-%d"):
        raise ValueError("授权码已过期（%s）" % exp)
    mid = machine_id()
    if payload.get("machine") and payload["machine"].upper() != mid:
        raise ValueError("授权码绑定的是另一台机器（%s）" % payload["machine"])
    payload["machine_match"] = True
    return payload


def _load() -> dict:
    if not os.path.exists(LICENSE_FILE):
        return {}
    try:
        with open(LICENSE_FILE, "r", encoding="utf-8") as f:
            return json.load(f) or {}
    except Exception:  # noqa: BLE001
        return {}


def _save(data: dict) -> None:
    os.makedirs(DATA, exist_ok=True)
    with open(LICENSE_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def _revoked() -> set:
    try:
        with open(REVOKED_FILE, "r", encoding="utf-8") as f:
            return set(json.load(f) or [])
    except (OSError, ValueError):
        return set()


def record(payload: dict, key: str) -> None:
    try:
        with open(REGISTRY_FILE, "r", encoding="utf-8") as f:
            items = json.load(f) or []
    except (OSError, ValueError):
        items = []
    items.append({
        "id": payload.get("id"), "plan": payload.get("plan"),
        "machine": payload.get("machine"), "expires": payload.get("expires"),
        "issued": payload.get("issued"), "key": key,
        "recorded_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    })
    with open(REGISTRY_FILE, "w", encoding="utf-8") as f:
        json.dump(items, f, ensure_ascii=False, indent=2)


def registry() -> list:
    try:
        with open(REGISTRY_FILE, "r", encoding="utf-8") as f:
            return json.load(f) or []
    except (OSError, ValueError):
        return []


def revoke(license_id: str) -> list:
    ids = _revoked()
    ids.add(license_id)
    with open(REVOKED_FILE, "w", encoding="utf-8") as f:
        json.dump(sorted(ids), f, ensure_ascii=False, indent=2)
    return sorted(ids)


def _trial() -> dict:
    data = _load()
    if data.get("mode") == "trial" and data.get("started_at"):
        return data
    data = {
        "mode": "trial",
        "started_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "machine": machine_id(),
        "key": "",
        "plan": "trial",
    }
    _save(data)
    return data


def status() -> dict:
    mid = machine_id()
    data = _load()
    if data.get("mode") == "licensed" and data.get("key"):
        try:
            payload = parse_key(data["key"])
            exp = payload.get("expires") or ""
            left = (datetime.strptime(exp, "%Y-%m-%d") - datetime.now()).days if exp else 0
            plan = payload.get("plan") or "pro"
            return {
                "active": left >= 0,
                "mode": "licensed",
                "plan": plan,
                "plan_name": PLANS.get(plan, {}).get("name", plan),
                "expires": exp,
                "days_left": max(0, left),
                "machine": mid,
                "license_id": payload.get("id", ""),
                "limits": PLANS.get(plan, {}),
            }
        except Exception as exc:  # noqa: BLE001
            return {"active": False, "mode": "invalid", "error": str(exc), "machine": mid,
                    "plan": "trial", "plan_name": "试用版", "days_left": 0, "limits": PLANS["trial"]}

    trial = _trial()
    started = trial.get("started_at", "")
    try:
        used = (datetime.now() - datetime.strptime(started, "%Y-%m-%d %H:%M:%S")).days
    except ValueError:
        used = 0
    left = max(0, PLANS["trial"]["days"] - used)
    return {
        "active": left > 0,
        "mode": "trial",
        "plan": "trial",
        "plan_name": "试用版",
        "started_at": started,
        "expires": (datetime.strptime(started, "%Y-%m-%d %H:%M:%S")
                    + timedelta(days=PLANS["trial"]["days"])).strftime("%Y-%m-%d")
        if started else "",
        "days_left": left,
        "machine": mid,
        "limits": PLANS["trial"],
    }


def activate(key: str) -> dict:
    payload = parse_key(key)
    _save({
        "mode": "licensed",
        "key": key.strip(),
        "plan": payload.get("plan", "pro"),
        "machine": machine_id(),
        "activated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    })
    return status()
