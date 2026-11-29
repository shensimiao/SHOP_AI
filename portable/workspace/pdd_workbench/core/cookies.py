"""Cookie 存储：从浏览器导出 / 手工粘贴 / 本地快照。

设计原则：
- 不破解、不注入、不模拟登录动作。cookie 由用户自己登录后导出。
- 支持三种来源，优先级从高到低：
    1. data/cookies/<site>.json  （Playwright/cookie-editor 导出的数组）
    2. data/cookies/<site>.txt   （`name=value; name2=value2` 原始串）
    3. 环境变量 PDDWB_COOKIE_<SITE>
"""
from __future__ import annotations

import json
import os
import re
import time
from http.cookiejar import Cookie, CookieJar
from pathlib import Path

from . import config
from .logging import warn

CK_DIR = config.DATA / "cookies"

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/153.0.0.0 Safari/537.36 Edg/153.0.0.0")

_DEFAULT_DOMAIN = {
    "1688": ".1688.com",
    "pinduoduo": ".pinduoduo.com",
}


def _norm(cookies: list[dict]) -> list[dict]:
    out = []
    for c in cookies:
        if not isinstance(c, dict) or "name" not in c:
            continue
        exp = c.get("expires", c.get("expirationDate", -1))
        if isinstance(exp, str):
            try:
                exp = float(exp)
            except ValueError:
                exp = -1
        out.append({
            "name": c["name"],
            "value": str(c.get("value", "")),
            "domain": c.get("domain") or "",
            "path": c.get("path") or "/",
            "secure": bool(c.get("secure", True)),
            "expires": exp if isinstance(exp, (int, float)) else -1,
            "httpOnly": bool(c.get("httpOnly", c.get("httponly", False))),
        })
    return out


def _parse_raw(raw: str, domain: str) -> list[dict]:
    out = []
    for part in re.split(r";\s*", raw.strip()):
        if "=" not in part:
            continue
        k, v = part.split("=", 1)
        k, v = k.strip(), v.strip()
        if not k:
            continue
        out.append({"name": k, "value": v, "domain": domain,
                    "path": "/", "secure": True, "expires": -1})
    return out


def load(site: str) -> list[dict]:
    """读取某站点的 cookie 列表。site: 1688 | pinduoduo"""
    CK_DIR.mkdir(parents=True, exist_ok=True)
    default_dom = _DEFAULT_DOMAIN.get(site, "")

    env = os.environ.get(f"PDDWB_COOKIE_{site.upper()}")
    if env:
        return _parse_raw(env, default_dom)

    js = CK_DIR / f"{site}.json"
    if js.exists():
        try:
            d = json.loads(js.read_text(encoding="utf-8"))
            arr = d.get("cookies") if isinstance(d, dict) else d
            got = _norm(arr or [])
            if got:
                return got
        except (OSError, json.JSONDecodeError) as e:
            warn(f"cookie json 解析失败: {e}", "cookie")

    txt = CK_DIR / f"{site}.txt"
    if txt.exists():
        try:
            return _parse_raw(txt.read_text(encoding="utf-8"), default_dom)
        except OSError:
            pass

    # 兜底：旧项目留下的快照
    legacy = config.ROOT.parent / "pdd-assistant" / "data" / "1688-cookies.json"
    if site == "1688" and legacy.exists():
        try:
            d = json.loads(legacy.read_text(encoding="utf-8"))
            arr = d.get("cookies") if isinstance(d, dict) else d
            got = _norm(arr or [])
            if got:
                warn(f"使用旧快照 cookie: {legacy}", "cookie")
                save(site, got)
                return got
        except (OSError, json.JSONDecodeError):
            pass
    return []


def save(site: str, cookies: list[dict]) -> Path:
    CK_DIR.mkdir(parents=True, exist_ok=True)
    f = CK_DIR / f"{site}.json"
    tmp = f.with_suffix(".json.tmp")
    tmp.write_text(json.dumps({"saved_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                               "cookies": cookies},
                              ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(f)
    try:
        os.chmod(f, 0o600)
    except OSError:
        pass
    return f


def domain_of(c: dict, site: str) -> str:
    dom = c.get("domain") or _DEFAULT_DOMAIN.get(site, "")
    return dom


def make_jar(site: str) -> tuple[CookieJar, list[dict]]:
    """构造 CookieJar；返回 (jar, cookies)。"""
    cookies = load(site)
    jar = CookieJar()
    for c in cookies:
        dom = domain_of(c, site)
        if not dom:
            continue
        exp = c.get("expires", -1)
        expires = int(exp) if isinstance(exp, (int, float)) and exp > 0 else None
        jar.set_cookie(Cookie(
            version=0, name=c["name"], value=c["value"], port=None,
            port_specified=False, domain=dom, domain_specified=dom.startswith("."),
            domain_initial_dot=dom.startswith("."), path=c.get("path") or "/",
            path_specified=True, secure=bool(c.get("secure", True)),
            expires=expires, discard=expires is None, comment=None,
            comment_url=None, rest={}, rfc2109=False))
    return jar, cookies


def has_login(site: str) -> bool:
    """粗略判断是否有登录态 cookie。"""
    names = {c["name"] for c in load(site)}
    if site == "1688":
        return "__cn_logon__" in names or ("unb" in names and "cookie2" in names)
    if site == "pinduoduo":
        return any(n in names for n in ("PASS_ID", "SUB_PASS_ID", "mms_b84d1838"))
    return bool(names)


def age_hours(site: str) -> float | None:
    f = CK_DIR / f"{site}.json"
    if not f.exists():
        return None
    try:
        d = json.loads(f.read_text(encoding="utf-8"))
        ts = d.get("saved_at")
        if not ts:
            return None
        import datetime as dt
        t = dt.datetime.strptime(ts, "%Y-%m-%d %H:%M:%S")
        return (dt.datetime.now() - t).total_seconds() / 3600
    except Exception:
        return None
