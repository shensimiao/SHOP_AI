"""PDD 网页登录：扫码，二维码直接推到微信。

店主定的规矩：PDD 网页登录一律走扫码，不用账号密码。
所以这里把「起浏览器 → 截二维码 → 发微信 → 等扫码 → 存 cookie」
串成一条命令，避免每次临时写脚本。

用法：
    python -m pdd_workbench.cli login            # 扫码并等登录
    python -m pdd_workbench.cli login --check    # 只检查登录态
"""
from __future__ import annotations

import base64
import time

from ..core import config, cookies
from ..core.logging import log, warn

LOGIN_URL = "https://mms.pinduoduo.com/login"
HOME_URL = "https://mms.pinduoduo.com/home/"


def _logged_in(page) -> bool:
    try:
        url = (page.evaluate("location.href") or "").lower()
        if "login" in url:
            return False
        n = page.evaluate("document.body ? document.body.innerText.length : 0") or 0
        return int(n) > 400
    except Exception:  # noqa: BLE001
        return False


def _grab_qr(page, path) -> bool:
    """截登录卡片里的二维码（canvas）。"""
    box = page.evaluate("""(() => {
      const out = [];
      for (const el of document.querySelectorAll('img,canvas')) {
        const r = el.getBoundingClientRect();
        if (r.width >= 110 && r.width <= 340 && Math.abs(r.width - r.height) < 50) {
          out.push({x: r.left, y: r.top, w: r.width, h: r.height});
        }
      }
      out.sort((a, b) => a.w - b.w);
      return out[0] || null;
    })()""")
    if not box:
        return False
    pad = 24
    page.send("Page.enable")
    data = page.send("Page.captureScreenshot", {
        "format": "png",
        "clip": {"x": max(0, box["x"] - pad), "y": max(0, box["y"] - pad),
                 "width": box["w"] + pad * 2, "height": box["h"] + pad * 2,
                 "scale": 3},
    })
    path.write_bytes(base64.b64decode(data["data"]))
    return True


def _push_to_wechat(path, text: str) -> bool:
    try:
        from ..pdd import client as pc
        from ..wechat import monitor
        if not pc.worker_alive():
            warn("提权 worker 不在线，无法把二维码发微信", "login")
            return False
        pc._send({"op": "paste_image", "window": "微信", "x": 560, "y": 545,
                  "path": str(path), "enter": False}, timeout=25.0)
        time.sleep(1.2)
        pc.paste("微信", 560, 545, text, enter=True)
        monitor.record_sent(text)
        return True
    except Exception as e:  # noqa: BLE001
        warn(f"发二维码失败: {e}", "login")
        return False


def qr_login(notify: bool = True, timeout: float = 300.0,
             resend_every: float = 100.0) -> dict:
    from ..browser.edge import Edge

    edge = Edge(headless=False, port=9600)
    edge.start()
    page = edge.page("about:blank")
    page.goto(LOGIN_URL, wait="domcontentloaded", timeout=60)
    page.wait_ready(30)
    page.evaluate("new Promise(r=>setTimeout(r,3500))")

    qr_path = config.SHOTS / "pdd-qr-login.png"
    sent_at = 0.0
    deadline = time.time() + timeout

    while time.time() < deadline:
        if _logged_in(page):
            cks = edge.cookies()
            f = cookies.save("pinduoduo", cks)
            log(f"扫码登录成功，保存 {len(cks)} 条 cookie → {f}", "login")
            if notify:
                _push_to_wechat_text("PDD 后台登录成功，继续处理货款账单。")
            return {"ok": True, "cookies": len(cks), "file": str(f)}

        # 每 resend_every 秒重发一次二维码（二维码会过期）
        if notify and (time.time() - sent_at > resend_every):
            if _grab_qr(page, qr_path):
                ok = _push_to_wechat(
                    qr_path,
                    "PDD 后台登录二维码：用「拼多多商家版」App 扫一下，2 分钟内有效。")
                if ok:
                    sent_at = time.time()
                    log("二维码已发到微信", "login")
        time.sleep(5)

    warn(f"等了 {timeout:.0f} 秒还没扫码登录", "login")
    return {"ok": False, "error": "扫码超时"}


def _push_to_wechat_text(text: str) -> None:
    try:
        from ..pdd import client as pc
        from ..wechat import monitor
        if pc.worker_alive():
            pc.paste("微信", 560, 545, text, enter=True)
            monitor.record_sent(text)
    except Exception:  # noqa: BLE001
        pass


def check() -> dict:
    """只检查登录态，必要时把二维码推到微信。"""
    from ..browser.edge import Edge
    edge = Edge(headless=False, port=9600)
    edge.start()
    page = edge.page("about:blank")
    page.goto(HOME_URL, wait="domcontentloaded", timeout=60)
    page.wait_ready(30)
    page.evaluate("new Promise(r=>setTimeout(r,3000))")
    ok = _logged_in(page)
    return {"ok": ok, "url": page.evaluate("location.href")}
