"""PDD 商家后台会话（店铺）切换：cookie 快照保存 / 切换。

原理：
  拼多多商家后台的登录态在 cookie 里（PASS_ID 等，域 .pinduoduo.com）。
  每个店铺登录一次后，把该域的 cookie 存成快照；之后切换店铺 = 清掉当前
  pinduoduo cookie、写入目标快照、刷新页面。不用每次扫码。

用法：
  python -m pdd_workbench.cli session save            # 保存当前店铺（自动读店名）
  python -m pdd_workbench.cli session save --name 神秘小屋
  python -m pdd_workbench.cli session list
  python -m pdd_workbench.cli session switch 袜铺
  python -m pdd_workbench.cli session current
"""
from __future__ import annotations

import json
import time
from pathlib import Path

from ..core import cdp as C
from ..core import config

DIR = config.DATA / "pdd_sessions"
DOMAIN_KEY = "pinduoduo.com"


def _browser(port: int = 9600):
    return C.CDP(C.http_json(port, "/json/version")["webSocketDebuggerUrl"], timeout=25)


def _page(port: int = 9600, url_hint: str = "mms.pinduoduo.com"):
    for t in C.list_targets(port):
        if t.get("type") == "page" and url_hint in (t.get("url") or ""):
            return C.connect_target(port, t["id"])
    return None


def shop_name(port: int = 9600) -> str:
    """读右上角店铺名（读不到返回空）。"""
    p = _page(port)
    if not p:
        return ""
    try:
        name = p.evaluate("""(() => {
          const el=document.querySelector('.user-name-name');
          if(el) return el.textContent.trim();
          const m=(document.body.innerText||'').match(/神思喵[^\\s\\n]{1,8}/);
          return m? m[0] : '';
        })()""")
    except Exception:  # noqa: BLE001
        name = ""
    finally:
        p.close()
    return name or ""


def capture(port: int = 9600) -> list[dict]:
    b = _browser(port)
    try:
        cookies = b.send("Storage.getCookies", {}).get("cookies", [])
    finally:
        b.close()
    keep = []
    for c in cookies:
        dom = (c.get("domain") or "").lstrip(".")
        if DOMAIN_KEY in dom:
            keep.append({k: c.get(k) for k in
                         ("name", "value", "domain", "path", "secure", "httpOnly",
                          "expires", "session")})
    return keep


def save(name: str | None = None, port: int = 9600) -> dict:
    DIR.mkdir(parents=True, exist_ok=True)
    actual = shop_name(port)
    label = (name or actual or "unnamed").replace("/", "_")
    cookies = capture(port)
    if not cookies:
        return {"ok": False, "error": "没有抓到 pinduoduo cookie（未登录？）"}
    f = DIR / f"{label}.json"
    f.write_text(json.dumps({"shop": actual or label,
                             "saved_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                             "cookies": cookies}, ensure_ascii=False, indent=1),
                 encoding="utf-8")
    return {"ok": True, "name": label, "shop": actual, "cookies": len(cookies),
            "file": str(f)}


def list_sessions() -> list[dict]:
    out = []
    if not DIR.exists():
        return out
    for f in sorted(DIR.glob("*.json")):
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            continue
        out.append({"name": f.stem, "shop": d.get("shop"), "saved_at": d.get("saved_at"),
                    "cookies": len(d.get("cookies") or [])})
    return out


def switch(name: str, port: int = 9600) -> dict:
    f = DIR / f"{name}.json"
    if not f.exists():
        return {"ok": False, "error": f"没有这个会话快照: {name}",
                "available": [s["name"] for s in list_sessions()]}
    d = json.loads(f.read_text(encoding="utf-8"))
    cookies = d.get("cookies") or []

    b = _browser(port)
    try:
        # 先清掉当前 pinduoduo cookie，避免两套登录态打架
        cur = b.send("Storage.getCookies", {}).get("cookies", [])
        for c in cur:
            if DOMAIN_KEY in (c.get("domain") or ""):
                try:
                    b.send("Storage.deleteCookies", {"name": c["name"],
                                                     "domain": c["domain"],
                                                     "path": c.get("path") or "/"})
                except Exception:  # noqa: BLE001
                    pass
        payload = []
        for c in cookies:
            item = {"name": c["name"], "value": c["value"],
                    "domain": c.get("domain") or ".pinduoduo.com",
                    "path": c.get("path") or "/",
                    "secure": bool(c.get("secure")), "httpOnly": bool(c.get("httpOnly"))}
            if c.get("expires") and float(c["expires"]) > 0:
                item["expires"] = float(c["expires"])
            payload.append(item)
        res = b.send("Storage.setCookies", {"cookies": payload})
    finally:
        b.close()

    # 切完必须回到商家后台页面（登录页不会自动跳），否则读不到店铺名
    p = _page(port)
    if p:
        try:
            p.evaluate("location.href='https://mms.pinduoduo.com/goods/goods_list'")
        except Exception:  # noqa: BLE001
            pass
        p.close()
    time.sleep(9)
    now = shop_name(port)
    if not now:
        # 再等一轮（后台首屏有时慢）
        time.sleep(6)
        now = shop_name(port)
    ok = (not res.get("success") is False) and (not d.get("shop") or now == d.get("shop"))
    return {"ok": bool(ok), "switched_to": d.get("shop"), "now": now,
            "cookies": len(payload)}



# ---------------------------------------------------------------- 扫码切换

def _logout(port: int = 9600) -> bool:
    p = _page(port)
    if not p:
        return False
    try:
        p.evaluate("location.href='https://mms.pinduoduo.com/goods/goods_list'")
        time.sleep(6)
        p.evaluate("(() => {const el=document.querySelector('.user-info-top'); if(el) el.click(); return 1;})()")
        time.sleep(1.0)
        ok = p.evaluate("""(() => {const el=document.querySelector('.logout');
          if(!el) return false; el.click(); return true;})()""")
        time.sleep(4)
    finally:
        p.close()
    return bool(ok)


def _capture_qr(port: int = 9600, out: Path | None = None, timeout: float = 40) -> str:
    """截登录二维码（带静区放大），返回文件路径。"""
    import base64
    p = _page(port, "mms.pinduoduo.com")
    if not p:
        return ""
    try:
        r = "null"
        t0 = time.time()
        while time.time() - t0 < timeout:
            time.sleep(1.5)
            r = p.evaluate("""(() => {const c=[...document.querySelectorAll('canvas')].find(e=>{
              const b=e.getBoundingClientRect(); return b.width>100 && b.height>100;});
              if(!c) return 'null';
              const b=c.getBoundingClientRect();
              return JSON.stringify({x:b.x,y:b.y,w:b.width,h:b.height});})()""")
            if r and r != "null":
                break
        if not r or r == "null":
            return ""
        box = json.loads(r)
        pad = 40
        shot = p.send("Page.captureScreenshot", {"format": "png", "clip": {
            "x": box["x"] - pad, "y": box["y"] - pad,
            "width": box["w"] + pad * 2, "height": box["h"] + pad * 2, "scale": 3}})
        path = out or (config.OUT / "pdd_login_qr.png")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(base64.b64decode(shot["data"]))
        return str(path)
    finally:
        p.close()


def login(shop: str = "", port: int = 9600, timeout: float = 240,
          notify: bool = True) -> dict:
    """方案1：退出当前账号 → 发二维码到微信 → 等扫码 → 保存快照。"""
    _logout(port)
    qr = _capture_qr(port)
    if not qr:
        return {"ok": False, "error": "没截到登录二维码"}
    if notify:
        try:
            from ..wechat import channel
            channel.send_image(qr, caption=f"请用「{shop or '目标店铺'}」账号扫码登录，约 2 分钟有效")
        except Exception as e:  # noqa: BLE001
            pass
    t0 = time.time()
    name = ""
    while time.time() - t0 < timeout:
        time.sleep(6)
        name = shop_name(port)
        if name:
            break
    if not name:
        return {"ok": False, "error": "等待扫码超时", "qr": qr}
    saved = save(name, port=port)
    return {"ok": True, "shop": name, "qr": qr, "saved": saved}

def current(port: int = 9600) -> dict:
    name = shop_name(port)
    matched = [s for s in list_sessions() if s.get("shop") == name]
    return {"ok": bool(name), "shop": name, "saved": matched}
