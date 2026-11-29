"""Edge 浏览器驱动：启动/复用带调试端口的 Edge，暴露页面级便捷方法。

为什么用 Edge 而不是 Playwright 的 Chromium：
  某些受限环境下 Chromium 的 mojo/renderer 通道会被拒绝（FATAL platform_channel），
  而系统 Edge 能正常起来；CDP 本身不依赖 Playwright 的 driver 管道。
"""
from __future__ import annotations

import json
import os
import subprocess
import time
from pathlib import Path
from typing import Any

from ..core import config
from ..core import cdp as C
from ..core.logging import debug, log, warn

EDGE_CANDIDATES = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\Edge\Application\msedge.exe"),
]

DEFAULT_PROFILE = config.PROFILES / "edge"
DEFAULT_PORT = 9411
# 1688 官方采购助手（解包版，随仓库走）：启动时 --load-extension 挂上
EXT_DIR = config.ROOT / "vendor" / "ext" / "1688caigou"


def extension_args() -> list[str]:
    """返回要加载的扩展参数；目录不存在就跳过（不影响其它功能）。"""
    try:
        wanted = config.get("browser", "extensions", default=None)
    except Exception:  # noqa: BLE001
        wanted = None
    dirs: list[Path] = []
    if wanted:
        dirs = [config.path_of(p) for p in wanted]
    elif EXT_DIR.exists():
        dirs = [EXT_DIR]
    dirs = [d for d in dirs if d.exists()]
    if not dirs:
        return []
    return ["--load-extension=" + ",".join(str(d) for d in dirs)]


def find_edge() -> str | None:
    for p in EDGE_CANDIDATES:
        if Path(p).exists():
            return p
    return None


def port_alive(port: int) -> bool:
    try:
        C.http_json(port, "/json/version", timeout=2)
        return True
    except Exception:
        return False


class Edge:
    """带持久化 profile 的 Edge 实例。

    headless=True 用于后台抓数；headless=False 用于需要人工扫码登录的场景。
    """

    def __init__(self, *, profile: Path | None = None, port: int = DEFAULT_PORT,
                 headless: bool = True, visible_size: str = "1600,1000"):
        self.profile = Path(profile or DEFAULT_PROFILE)
        self.port = port
        self.headless = headless
        self.size = visible_size
        self.proc: subprocess.Popen | None = None
        self._log = None

    # ------------------------------------------------------------ 生命周期
    def start(self, timeout: float = 45.0) -> "Edge":
        if port_alive(self.port):
            log(f"复用已在运行的 Edge (port {self.port})", "edge")
            return self
        exe = find_edge()
        if not exe:
            raise RuntimeError("找不到 msedge.exe，请确认已安装 Edge")
        self.profile.mkdir(parents=True, exist_ok=True)
        args = [exe,
                "--remote-debugging-port=%d" % self.port,
                "--remote-allow-origins=*",
                "--user-data-dir=%s" % self.profile,
                "--no-first-run", "--no-default-browser-check",
                "--disable-features=msEdgeSidebarV2",
                "--window-size=%s" % self.size]
        args.extend(extension_args())
        if self.headless:
            args.append("--headless=new")
            args.append("--disable-gpu")
        args.append("about:blank")
        logf = config.LOGS / "edge.log"
        self._log = open(logf, "ab")
        self.proc = subprocess.Popen(args, stdout=self._log,
                                     stderr=self._log,
                                     creationflags=getattr(subprocess,
                                                           "CREATE_NO_WINDOW", 0))
        C.wait_devtools(self.port, timeout=timeout)
        log(f"Edge 已启动 (pid {self.proc.pid}, port {self.port}, "
            f"headless={self.headless})", "edge")
        return self

    def stop(self, keep: bool = False) -> None:
        if keep:
            return
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        if self._log:
            self._log.close()

    def __enter__(self):
        return self.start()

    def __exit__(self, *exc):
        self.stop()
        return False

    # ------------------------------------------------------------ 页面
    def page(self, url: str = "about:blank") -> "C.CDP":
        p = C.connect_page(self.port, url)
        p.send("Emulation.setDeviceMetricsOverride", {
            "width": 1600, "height": 1000, "deviceScaleFactor": 1, "mobile": False})
        return p

    def attach(self, target_id: str) -> "C.CDP":
        return C.connect_target(self.port, target_id)

    def targets(self) -> list[dict]:
        return C.list_targets(self.port)

    def pages(self) -> list[dict]:
        return [t for t in C.list_targets(self.port)
                if t.get("type") == "page" and t.get("webSocketDebuggerUrl")]

    def find_page(self, needle: str) -> dict | None:
        for t in self.pages():
            if needle in (t.get("url") or ""):
                return t
        return None

    # ------------------------------------------------------------ 便捷
    def fetch_via_page(self, url: str, wait: float = 1.2,
                       timeout: float = 45.0) -> tuple[str, str]:
        """用浏览器打开 URL 并取 (html, text)。适合 JS 渲染页。"""
        p = self.page(url)
        try:
            p.wait_ready(timeout=timeout)
            if wait:
                p.evaluate(f"new Promise(r=>setTimeout(r,{int(wait*1000)}))")
            return p.html(), p.text()
        finally:
            try:
                p.close()
            except Exception:
                pass

    def cookies(self, urls: list[str] | None = None) -> list[dict]:
        """读浏览器 cookie（用于导出成 HTTP 会话可用的快照）。"""
        browser = C.CDP(C.http_json(self.port, "/json/version")
                        ["webSocketDebuggerUrl"], timeout=20)
        try:
            params = {}
            if urls:
                params["urls"] = urls
            res = browser.send("Storage.getCookies", params)
            out = []
            for c in res.get("cookies", []):
                out.append({
                    "name": c.get("name"), "value": c.get("value"),
                    "domain": c.get("domain"), "path": c.get("path", "/"),
                    "secure": bool(c.get("secure")),
                    "expires": c.get("expires", -1),
                    "httpOnly": bool(c.get("httpOnly")),
                })
            return out
        finally:
            browser.close()


def ensure_logged_in(edge: "Edge", url: str, marker_logged: str,
                     marker_login: str, *, interactive: bool = True,
                     timeout: float = 300.0) -> bool:
    """打开 url 检查登录态；未登录时提示人工操作并轮询。"""
    p = edge.page(url)
    p.wait_ready(30)
    p.evaluate("new Promise(r=>setTimeout(r,2500))")
    body = p.text()
    if marker_logged in body:
        log("登录态有效", "edge")
        p.close()
        return True
    if marker_login not in body and marker_logged not in body:
        warn("未识别到登录标记，继续等待", "edge")
    if not interactive:
        p.close()
        return False
    log("需要登录：请在弹出的浏览器窗口里完成扫码/登录", "edge")
    t0 = time.time()
    while time.time() - t0 < timeout:
        time.sleep(3)
        try:
            body = p.text()
        except Exception:
            break
        if marker_logged in body:
            log("检测到登录成功", "edge")
            p.close()
            return True
    p.close()
    return False
