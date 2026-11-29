"""HTTP 传输层：带 cookie、限速、重试、风控识别的会话。

1688 的风控判定写在 `is_blocked()`：命中即停止，不尝试绕过。
"""
from __future__ import annotations

import gzip
import io
import json
import random
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from typing import Any

from . import config, cookies
from .logging import debug, log, warn

BLOCK_MARKERS = ("拖动下方滑块", "请拖动", "验证码拦截", "baxia", "punish",
                 "亲，请完成验证", "访问受限")


class Blocked(RuntimeError):
    """被风控拦截：必须停下，交给人工处理。"""


class Session:
    """一个站点一个 Session；串行、限速、带重试。"""

    def __init__(self, site: str, *, min_interval: float | None = None,
                 max_pages: int | None = None, timeout: float | None = None,
                 retries: int | None = None):
        self.site = site
        self.jar, self.cookies = cookies.make_jar(site)
        self.min_interval = (min_interval if min_interval is not None
                             else config.get("http", "min_interval_sec", default=3.0))
        self.max_pages = (max_pages if max_pages is not None
                          else config.get("http", "max_pages_per_session", default=40))
        self.timeout = (timeout if timeout is not None
                        else config.get("http", "timeout_sec", default=25))
        self.retries = (retries if retries is not None
                        else config.get("http", "retries", default=2))
        self._opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(self.jar))
        self._last = 0.0
        self.pages = 0
        self.blocked = False
        self.log: list[dict] = []

    # ------------------------------------------------------------ 基础
    def _throttle(self) -> None:
        gap = time.time() - self._last
        wait = self.min_interval - gap
        if wait > 0:
            time.sleep(wait + random.uniform(0, 0.4))

    def fetch(self, url: str, *, referer: str | None = None,
              headers: dict | None = None, allow_redirect: bool = True,
              check_block: bool = True) -> tuple[str, str, int]:
        """返回 (final_url, body_text, status)。"""
        if self.blocked:
            raise Blocked("本次会话已被风控拦截，请停止并稍后再试")
        if self.pages >= self.max_pages:
            raise RuntimeError(
                f"已达单次会话页面上限 {self.max_pages}，请分批运行（保护账号）")

        h = {
            "User-Agent": cookies.UA,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "zh-CN,zh;q=0.9",
            "Accept-Encoding": "gzip, deflate",
            "Connection": "keep-alive",
        }
        if referer:
            h["Referer"] = referer
        if headers:
            h.update(headers)

        last_err = None
        for attempt in range(self.retries + 1):
            self._throttle()
            req = urllib.request.Request(url, headers=h)
            try:
                with self._opener.open(req, timeout=self.timeout) as r:
                    raw = r.read()
                    enc = (r.headers.get("Content-Encoding") or "").lower()
                    if "gzip" in enc:
                        raw = gzip.GzipFile(fileobj=io.BytesIO(raw)).read()
                    elif "deflate" in enc:
                        raw = zlib.decompress(raw)
                    body = raw.decode("utf-8", "replace")
                    final = r.geturl()
                    status = r.status
                self._last = time.time()
                self.pages += 1
                if check_block:
                    self._check(final, body)
                self.log.append({"url": url, "status": status, "len": len(body),
                                 "t": time.strftime("%H:%M:%S")})
                debug(f"GET {status} {len(body)}B {url}", self.site)
                return final, body, status
            except urllib.error.HTTPError as e:
                self._last = time.time()
                last_err = e
                if e.code in (429, 403):
                    self.blocked = True
                    raise Blocked(f"HTTP {e.code}：疑似风控，已停止") from e
                if e.code >= 500 and attempt < self.retries:
                    time.sleep(2 * (attempt + 1))
                    continue
                raise
            except (urllib.error.URLError, TimeoutError, OSError) as e:
                self._last = time.time()
                last_err = e
                if attempt < self.retries:
                    warn(f"重试 {attempt + 1}/{self.retries}: {e}", self.site)
                    time.sleep(2 * (attempt + 1))
                    continue
                raise
        raise RuntimeError(f"请求失败: {url} :: {last_err}")

    @staticmethod
    def _check(final_url: str, body: str) -> None:
        low = body[:8000]
        if "punish" in final_url or "_____tmd_____" in final_url:
            raise Blocked(f"被重定向到验证页: {final_url[:120]}")
        for m in BLOCK_MARKERS:
            if m in low:
                raise Blocked(f"页面出现风控标记「{m}」，已停止")

    def get_text(self, url: str, **kw) -> str:
        return self.fetch(url, **kw)[1]

    def get_json(self, url: str, **kw) -> Any:
        body = self.fetch(url, **kw)[1]
        try:
            return json.loads(body)
        except json.JSONDecodeError:
            # 有些接口返回 JSONP
            i, j = body.find("{"), body.rfind("}")
            if i >= 0 and j > i:
                return json.loads(body[i:j + 1])
            raise

    def close(self) -> None:
        log(f"会话结束：{self.pages} 次请求", self.site)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False


def quote(s: str) -> str:
    return urllib.parse.quote(s, safe="")
