"""标签页管理：复用单个工作标签、用完即关，避免浏览器被几十个标签撑爆。

背景：1688/PDD 的自动化如果每步都 ``connect_page``（= 开新标签），跑几轮就是
几十上百个标签，既拖慢浏览器，也提高风控命中率。

约定：
  - 需要页面做只读操作时，优先 ``work_page(port, kind)``：复用同类页面，导航过去；
  - 临时页面用完调用 ``close_page(port, target_id)``；
  - 收尾用 ``close_stale(port, keep=1)`` 清掉遗留的 1688/PDD 标签。
"""
from __future__ import annotations

import time

from . import cdp as C

S1688_HINTS = ("1688.com", "alicdn.com")
PDD_HINTS = ("mms.pinduoduo.com",)


def pages(port: int = 9600) -> list[dict]:
    try:
        return [t for t in C.list_targets(port) if t.get("type") == "page"]
    except Exception:  # noqa: BLE001
        return []


def _match(url: str, hints: tuple[str, ...]) -> bool:
    return any(h in (url or "") for h in hints)


def work_page(port: int, kind: str = "1688", url: str = "about:blank"):
    """复用同类标签（没有就新建），导航到 url，返回 CDP。"""
    hints = S1688_HINTS if kind == "1688" else PDD_HINTS
    for t in pages(port):
        if _match(t.get("url") or "", hints):
            p = C.connect_target(port, t["id"])
            p.goto(url)
            return p
    p = C.connect_page(port, url)
    return p


def close_page(port: int, target_id: str) -> bool:
    """关标签。/json/close 返回纯文本，不能用 http_json 解析，这里直接 urllib。"""
    import urllib.request

    for base in (f"http://127.0.0.1:{port}", f"http://localhost:{port}"):
        try:
            urllib.request.urlopen(f"{base}/json/close/{target_id}", timeout=5).read()
            return True
        except Exception:  # noqa: BLE001
            continue
    return False


def close_stale(port: int = 9600, keep: int = 1, kind: str | None = None) -> dict:
    """关掉多余的 1688/PDD 标签，保留每个域最新的 keep 个。"""
    hints = S1688_HINTS if kind in (None, "1688") else PDD_HINTS
    if kind is None:
        groups = [S1688_HINTS, PDD_HINTS]
    elif kind == "1688":
        groups = [S1688_HINTS]
    else:
        groups = [PDD_HINTS]

    closed = 0
    for grp in groups:
        cands = [t for t in pages(port) if _match(t.get("url") or "", grp)]
        for t in cands[keep:]:
            if close_page(port, t["id"]):
                closed += 1
            time.sleep(0.15)
    return {"closed": closed, "remaining": len(pages(port))}
