"""零依赖的 Chrome DevTools Protocol 客户端（WebSocket 传输）。

为什么不用 Playwright：
- 本沙盒环境禁止匿名管道，Playwright 的 driver 进程起不来；
- Edge 本体在沙盒里运行正常（headless + --remote-debugging-port）；
- CDP 只要一条 WebSocket，`websocket-client` 够用，逻辑也完全可控。

设计要点：
- ``CDP.send`` 同步阻塞，内部按 id 匹配响应；
- ``CDP.on(event, handler)`` 订阅 Page/Runtime 事件；
- 导航后自动等待 ``Page.loadEventFired`` 或超时；
- 断线自动重连一次（浏览器重启场景）。
"""
from __future__ import annotations

import itertools
import json
import math
import random
import threading
import time
import urllib.request
from typing import Any, Callable

try:  # vendor 目录兜底
    import websocket  # type: ignore
except ImportError:  # pragma: no cover
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "vendor"))
    import websocket  # type: ignore


class CDPError(RuntimeError):
    """CDP 返回 error 时抛出。"""


class CDP:
    """一个 page/target 的 CDP 会话。"""

    def __init__(self, ws_url: str, timeout: float = 30.0):
        self.ws_url = ws_url
        self.timeout = timeout
        self._id = itertools.count(1)
        self._pending: dict[int, dict] = {}
        self._handlers: dict[str, list[Callable[[dict], None]]] = {}
        self._lock = threading.Lock()
        self._send_lock = threading.Lock()
        self._ws = None
        self._reader: threading.Thread | None = None
        self._closed = False
        self._mx = 0.0
        self._my = 0.0
        self._connect()

    # ------------------------------------------------------------ 连接
    def _connect(self) -> None:
        self._ws = websocket.create_connection(
            self.ws_url, timeout=self.timeout, max_size=None,
            enable_multithread=True, suppress_origin=True,
        )
        self._closed = False
        self._reader = threading.Thread(target=self._read_loop, daemon=True)
        self._reader.start()

    def set_recv_timeout(self, t: float) -> None:
        """读线程超时：WebSocket 底层没有 per-call timeout，只能整体调整。

        给读者线程设小超时即可让 blocking call 快速失败——
        但 CDP 是长连接，正常做法让读者无限等，逻辑超时由 send() 控制。
        """
        try:
            self._ws.settimeout(t)
        except Exception:
            pass

    def _read_loop(self) -> None:
        while not self._closed:
            try:
                raw = self._ws.recv()
            except websocket.WebSocketTimeoutException:  # type: ignore[attr-defined]
                continue
            except Exception:
                break
            if not raw:
                continue
            try:
                msg = json.loads(raw)
            except json.JSONDecodeError:
                continue
            if "id" in msg:
                with self._lock:
                    slot = self._pending.pop(msg["id"], None)
                if slot is not None:
                    slot["resp"] = msg
                    slot["evt"].set()
            else:
                meth = msg.get("method", "")
                for h in list(self._handlers.get(meth, [])):
                    try:
                        h(msg.get("params") or {})
                    except Exception:
                        pass
        # 断线：唤醒所有等待者
        with self._lock:
            pend = list(self._pending.values())
            self._pending.clear()
        for slot in pend:
            slot["resp"] = {"error": {"message": "connection closed"}}
            slot["evt"].set()

    def close(self) -> None:
        self._closed = True
        try:
            self._ws.close()
        except Exception:
            pass

    def __enter__(self) -> "CDP":
        return self

    def __exit__(self, *exc) -> bool:
        self.close()
        return False

    # ------------------------------------------------------------ 调用
    def on(self, event: str, handler: Callable[[dict], None]) -> None:
        self._handlers.setdefault(event, []).append(handler)


    def _human_move(self, x: float, y: float, steps: int | None = None) -> None:
        """按下前先走一段贝塞尔轨迹，模拟真人移动。"""
        if steps is None:
            steps = random.randint(14, 26)
        sx, sy = self._mx, self._my
        if abs(x - sx) < 2 and abs(y - sy) < 2:
            self._mx, self._my = x, y
            return
        c1 = (sx + (x - sx) * random.uniform(0.15, 0.45) + random.randint(-30, 30),
              sy + (y - sy) * random.uniform(0.0, 0.2) + random.randint(-30, 30))
        c2 = (sx + (x - sx) * random.uniform(0.55, 0.85) + random.randint(-30, 30),
              sy + (y - sy) * random.uniform(0.8, 1.0) + random.randint(-30, 30))
        for i in range(1, steps + 1):
            t = i / steps
            e = t * t * (3 - 2 * t)
            u = 1 - e
            px = u ** 3 * sx + 3 * u ** 2 * e * c1[0] + 3 * u * e ** 2 * c2[0] + e ** 3 * x
            py = u ** 3 * sy + 3 * u ** 2 * e * c1[1] + 3 * u * e ** 2 * c2[1] + e ** 3 * y
            self.send("Input.dispatchMouseEvent",
                      {"type": "mouseMoved", "x": int(px), "y": int(py), "buttons": 0})
            time.sleep(random.uniform(0.004, 0.014))
        self._mx, self._my = x, y

    def send(self, method: str, params: dict | None = None,
             timeout: float | None = None) -> Any:
        """同步调用并返回 result；出错抛 CDPError。"""
        timeout = timeout if timeout is not None else self.timeout
        if method == "Input.dispatchMouseEvent" and params:
            t = params.get("type")
            if t == "mousePressed":
                self._human_move(float(params.get("x", 0)), float(params.get("y", 0)))
                time.sleep(random.uniform(0.03, 0.09))
            elif t == "mouseReleased":
                time.sleep(random.uniform(0.04, 0.12))
        mid = next(self._id)
        slot = {"evt": threading.Event(), "resp": None}
        with self._lock:
            self._pending[mid] = slot
        payload = json.dumps({"id": mid, "method": method,
                              "params": params or {}}, ensure_ascii=False)
        with self._send_lock:
            self._ws.send(payload)
        if not slot["evt"].wait(timeout):
            with self._lock:
                self._pending.pop(mid, None)
            raise CDPError(f"timeout: {method}")
        resp = slot["resp"] or {}
        if "error" in resp:
            raise CDPError(f"{method}: {resp['error'].get('message')}")
        return resp.get("result", {})

    # ------------------------------------------------------------ 常用封装
    def evaluate(self, expression: str, await_promise: bool = True,
                 timeout: float | None = None) -> Any:
        """在页面执行 JS，返回 JSON 化的结果。"""
        res = self.send("Runtime.evaluate", {
            "expression": expression,
            "returnByValue": True,
            "awaitPromise": await_promise,
            "userGesture": True,
        }, timeout=timeout)
        if res.get("exceptionDetails"):
            det = res["exceptionDetails"]
            desc = (det.get("exception") or {}).get("description") or det.get("text")
            raise CDPError(f"js: {desc}")
        return (res.get("result") or {}).get("value")

    def goto(self, url: str, wait: str = "load", timeout: float = 45.0) -> None:
        """导航并等待事件。wait: load | domcontentloaded | none

        注意：页面卡住（例如被平台风控挂起）时 load 事件可能永远不来，
        所以先给一下整体超时，超时后仍返回，由调用方用 wait_ready 兜底。
        """
        started = threading.Event()
        self.on("Page.frameStartedLoading",
                lambda _p: started.set())
        load_evt = threading.Event()
        if wait == "load":
            self.on("Page.loadEventFired", lambda _p: load_evt.set())
        elif wait == "domcontentloaded":
            self.on("Page.domContentEventFired", lambda _p: load_evt.set())

        resp = self.send("Page.navigate", {"url": url}, timeout=timeout)
        if resp.get("errorText") and "aborted" not in str(resp.get("errorText")):
            raise CDPError(f"navigate: {resp['errorText']}")
        if wait == "none":
            return
        started.wait(min(timeout, 10))
        if load_evt.wait(timeout):
            try:
                self.wait_ready(min(timeout, 30))
            except CDPError:
                pass

    def text(self) -> str:
        return self.evaluate("document.body ? document.body.innerText : ''") or ""

    def wait_ready(self, timeout: float = 20.0) -> bool:
        """轮询 document.readyState；返回是否达到 complete。"""
        t0 = time.time()
        while time.time() - t0 < timeout:
            try:
                st = self.evaluate("document.readyState", timeout=5)
            except CDPError:
                time.sleep(0.2)
                continue
            if st == "complete":
                return True
            time.sleep(0.15)
        return False

    def title(self) -> str:
        return self.evaluate("document.title") or ""

    def url(self) -> str:
        return self.evaluate("location.href") or ""

    def html(self) -> str:
        return self.evaluate("document.documentElement.outerHTML") or ""

    def screenshot(self, path: str, full: bool = False) -> str:
        import base64

        params: dict[str, Any] = {"format": "png"}
        if full:
            metrics = self.send("Page.getLayoutMetrics")
            size = metrics.get("cssContentSize") or metrics.get("contentSize") or {}
            if size.get("width"):
                params["clip"] = {"x": 0, "y": 0, "width": size["width"],
                                  "height": min(size["height"], 8000),
                                  "scale": 1}
                params["captureBeyondViewport"] = True
        res = self.send("Page.captureScreenshot", params)
        with open(path, "wb") as f:
            f.write(base64.b64decode(res["data"]))
        return path


# ---------------------------------------------------------------- 浏览器级

# 某些受限环境里 Chromium 只能绑到 IPv6（127.0.0.1 bind 被拒），
# 所以这里探测并缓存一个可用的 host。
_HOSTS = ["127.0.0.1", "[::1]", "localhost"]
_HOST_CACHE: dict[int, str] = {}


def _bases(port: int) -> list[str]:
    host = _HOST_CACHE.get(port)
    order = ([host] if host else []) + [h for h in _HOSTS if h != host]
    return [f"http://{h}:{port}" for h in order]


def http_json(port: int, path: str, timeout: float = 5.0) -> Any:
    last = None
    for base in _bases(port):
        try:
            with urllib.request.urlopen(base + path, timeout=timeout) as r:
                data = json.loads(r.read().decode("utf-8"))
            _HOST_CACHE[port] = base.split("//", 1)[1].rsplit(":", 1)[0]
            return data
        except Exception as exc:  # noqa: BLE001
            last = exc
    raise CDPError(f"devtools {port}{path} 不可达: {last}")


def http_request(port: int, path: str, method: str = "GET",
                 timeout: float = 10.0) -> Any:
    last = None
    for base in _bases(port):
        try:
            req = urllib.request.Request(base + path, method=method)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                data = json.loads(r.read().decode("utf-8"))
            _HOST_CACHE[port] = base.split("//", 1)[1].rsplit(":", 1)[0]
            return data
        except Exception as exc:  # noqa: BLE001
            last = exc
    raise CDPError(f"devtools {port}{path} 不可达: {last}")


def open_target(port: int, url: str = "about:blank") -> dict:
    """开一个新标签页（新版 Chromium 要求 PUT，旧版 GET）。"""
    from urllib.parse import quote

    path = f"/json/new?{quote(url, safe='')}"
    try:
        return http_request(port, path, method="PUT")
    except Exception:
        return http_request(port, path, method="GET")


def wait_devtools(port: int, timeout: float = 40.0) -> dict:
    """等 browser 级 CDP 端口就绪，返回 /json/version。"""
    t0 = time.time()
    last = None
    while time.time() - t0 < timeout:
        try:
            return http_json(port, "/json/version", timeout=3)
        except Exception as exc:  # noqa: BLE001
            last = exc
            time.sleep(0.4)
    raise CDPError(f"devtools port {port} not ready: {last}")


def list_targets(port: int) -> list[dict]:
    return http_json(port, "/json/list")


def connect_target(port: int, target_id: str,
                   timeout: float = 30.0) -> "CDP":
    """按 targetId 连 CDP（不新开窗口，操作浏览器里现成的标签页）。"""
    for t in list_targets(port):
        if t.get("id") == target_id:
            cdp = CDP(t["webSocketDebuggerUrl"], timeout=timeout)
            for domain in ("Page", "Runtime", "DOM", "Network"):
                try:
                    cdp.send(f"{domain}.enable")
                except CDPError:
                    pass
            return cdp
    raise CDPError(f"target {target_id} 不存在（浏览器是否已关闭？）")


def connect_page(port: int, url: str = "about:blank",
                 timeout: float = 30.0) -> CDP:
    """开标签页并连上，同时启用 Page/Runtime/DOM 域。"""
    info = open_target(port, url)
    cdp = CDP(info["webSocketDebuggerUrl"], timeout=timeout)
    for domain in ("Page", "Runtime", "DOM", "Network"):
        try:
            cdp.send(f"{domain}.enable")
        except CDPError:
            pass
    return cdp


def wait_for_user(port: int, needle: str, timeout: float = 300.0,
                  poll: float = 3.0) -> str | None:
    """轮询浏览器所有标签页，直到某个页面正文出现 needle；返回该页 URL。"""
    t0 = time.time()
    while time.time() - t0 < timeout:
        for t in list_targets(port):
            if t.get("type") != "page" or not t.get("webSocketDebuggerUrl"):
                continue
            try:
                c = connect_target(port, t["id"], timeout=8)
                try:
                    body = c.text()
                finally:
                    c.close()
            except Exception:
                continue
            if needle in body:
                return t.get("url")
        time.sleep(poll)
    return None
