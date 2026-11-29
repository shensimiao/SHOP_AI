# -*- coding: utf-8 -*-
"""拼多多商家后台扫码登录：完整二维码 → 微信 → 等扫码 → 保存 cookie。

由 @local/pdd-login 插件的 pdd_qr_login 工具调用。
二维码必须能被 OpenCV 解码才会发送，避免截到半张。
"""
import argparse
import base64
import json
import os
import sys
import time
from pathlib import Path

import cv2
import numpy as np

PROJECT = os.environ.get("PDD_PROJECT_DIR") or r"C:\Users\z1137\Documents\deepseek-harness\default-workspace"
if PROJECT not in sys.path:
    sys.path.insert(0, PROJECT)

from pdd_workbench.browser.edge import Edge  # noqa: E402
from pdd_workbench.core import cookies  # noqa: E402
from pdd_workbench.wechat.channel import send_image  # noqa: E402

LOGIN_URL = "https://mms.pinduoduo.com/login"
QR_JS = """(() => {
  const out = [];
  for (const el of document.querySelectorAll('img,canvas')) {
    const r = el.getBoundingClientRect();
    if (r.width >= 105 && r.width <= 300 && r.height >= 100 && r.height <= 300
        && Math.abs(r.width - r.height) < 80) {
      out.push({x:r.x, y:r.y, w:r.width, h:r.height, tag:el.tagName});
    }
  }
  out.sort((a,b) => a.w - b.w);
  return out[0] || null;
})()"""


def log(msg):
    print(msg, file=sys.stderr, flush=True)


def logged_in(page):
    try:
        url = (page.evaluate("location.href") or "").lower()
        if "login" in url:
            return False
        n = page.evaluate("document.body ? document.body.innerText.length : 0") or 0
        return int(n) > 400
    except Exception:
        return False


def click_refresh(page):
    try:
        return page.evaluate("""(() => {
          for (const el of document.querySelectorAll('button,span,div,a')) {
            const t = (el.innerText || '').trim();
            if (t === '点击刷新') {
              const r = el.getBoundingClientRect();
              if (r.width > 0 && r.height > 0) { el.click(); return true; }
            }
          }
          return false;
        })()""")
    except Exception:
        return False


def decode(path):
    img = cv2.imdecode(np.frombuffer(path.read_bytes(), np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        return ""
    det = cv2.QRCodeDetector()
    try:
        value, _pts, _ = det.detectAndDecode(img)
        if value:
            return value
    except Exception:
        pass
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    for scale in (2, 3):
        big = cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
        for flag in (0, cv2.THRESH_BINARY):
            candidate = big if flag == 0 else cv2.threshold(big, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)[1]
            try:
                value, _pts, _ = det.detectAndDecode(candidate)
                if value:
                    return value
            except Exception:
                continue
    return ""


def capture(page, out_path, pad=42, scale=4):
    box = page.evaluate(QR_JS)
    if not box:
        return None, "找不到二维码元素"
    side = max(box["w"], box["h"]) + pad * 2
    cx = box["x"] + box["w"] / 2
    cy = box["y"] + box["h"] / 2
    x = max(0, cx - side / 2)
    y = max(0, cy - side / 2)
    viewport = page.evaluate("({w: innerWidth, h: innerHeight})") or {"w": 1600, "h": 1000}
    if x + side > viewport["w"]:
        x = max(0, viewport["w"] - side)
    if y + side > viewport["h"]:
        y = max(0, viewport["h"] - side)
    clip = {"x": x, "y": y, "width": side, "height": side, "scale": scale}
    data = page.send("Page.captureScreenshot", {"format": "png", "clip": clip})
    out_path.write_bytes(base64.b64decode(data["data"]))
    value = decode(out_path)
    if value:
        return value, ""
    # 放宽留白再试一次，仍然失败就不发
    side2 = side + 36
    x2 = max(0, cx - side2 / 2)
    y2 = max(0, cy - side2 / 2)
    if x2 + side2 > viewport["w"]:
        x2 = max(0, viewport["w"] - side2)
    if y2 + side2 > viewport["h"]:
        y2 = max(0, viewport["h"] - side2)
    data = page.send("Page.captureScreenshot", {
        "format": "png",
        "clip": {"x": x2, "y": y2, "width": side2, "height": side2, "scale": scale},
    })
    out_path.write_bytes(base64.b64decode(data["data"]))
    value = decode(out_path)
    return (value, "") if value else (None, "二维码截取不完整或无法解码")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--timeout", type=float, default=240)
    ap.add_argument("--port", type=int, default=9600)
    ap.add_argument("--target", default="God of Cat")
    ap.add_argument("--no-send", action="store_true")
    args = ap.parse_args()

    edge = Edge(headless=False, port=args.port)
    edge.start()
    page = edge.page(LOGIN_URL)
    page.wait_ready(40)
    time.sleep(5)

    if logged_in(page):
        cks = edge.cookies()
        f = cookies.save("pinduoduo", cks)
        print(json.dumps({"ok": True, "already": True, "cookies": len(cks), "file": str(f)},
                         ensure_ascii=False), flush=True)
        return

    out_dir = Path(PROJECT) / "output"
    out_dir.mkdir(parents=True, exist_ok=True)
    qr_path = out_dir / "pdd-qr-login.png"

    deadline = time.time() + max(60, min(300, args.timeout))
    sent_at = 0.0
    last_error = ""

    while time.time() < deadline:
        if logged_in(page):
            cks = edge.cookies()
            f = cookies.save("pinduoduo", cks)
            try:
                from pdd_workbench.wechat.channel import send
                send("拼多多后台登录成功，登录态已保存。", args.target)
            except Exception:
                pass
            print(json.dumps({"ok": True, "cookies": len(cks), "file": str(f)},
                             ensure_ascii=False), flush=True)
            return

        # 二维码失效时先点刷新
        if click_refresh(page):
            time.sleep(3)

        need_send = args.no_send or (time.time() - sent_at > 95)
        if need_send:
            value, err = capture(page, qr_path)
            if not value:
                last_error = err or "二维码解码失败"
                click_refresh(page)
                time.sleep(2.5)
                continue
            if args.no_send:
                print(json.dumps({
                    "ok": True, "dry_run": True, "qr": str(qr_path),
                    "decoded": value[:120], "bytes": qr_path.stat().st_size,
                }, ensure_ascii=False), flush=True)
                return
            sent = send_image(str(qr_path), args.target,
                              "拼多多后台登录二维码（已校验完整）：用「拼多多商家版」App 扫一下，2 分钟内有效。")
            sent_at = time.time()
            if not sent.get("ok"):
                print(json.dumps({
                    "ok": False, "error": f"二维码已生成但发微信失败：{sent.get('error')}",
                    "qr": str(qr_path),
                }, ensure_ascii=False), flush=True)
                return
            log("二维码已发送微信")

        for _ in range(22):
            time.sleep(3)
            if logged_in(page):
                cks = edge.cookies()
                f = cookies.save("pinduoduo", cks)
                try:
                    from pdd_workbench.wechat.channel import send
                    send("拼多多后台登录成功，登录态已保存。", args.target)
                except Exception:
                    pass
                print(json.dumps({"ok": True, "cookies": len(cks), "file": str(f)},
                                 ensure_ascii=False), flush=True)
                return

    print(json.dumps({"ok": False, "error": f"扫码超时（{int(args.timeout)} 秒），二维码未完成登录",
                      "detail": last_error[:200]}, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
