"""JS 页面采集：把 HTTP 侧保存的 cookie 注入 Edge，再抓 JS 渲染的页面。

用途：1688 买家订单/退款列表、拼多多后台列表这类 SPA 页面，
纯 HTTP 只能拿到空壳，必须让浏览器执行 JS。

关键点：不依赖用户重新登录——直接复用 `data/cookies/*.json` 里的登录态。
"""
from __future__ import annotations

import json
import re
import time
from typing import Callable

from ..core import cookies as CK
from ..core.logging import debug, log, warn
from .edge import Edge

ORDER_LIST_URL = ("https://air.1688.com/app/ctf-page/trade-order-list/"
                  "buyer-order-list.html?page=1&pageSize=10")

# 新手引导遮罩：会挡住列表，必须先关掉
DISMISS_JS = r"""
(() => {
  const words = ['跳过', '我知道了', '关闭', '稍后再说', '不再提示'];
  let n = 0;
  const nodes = Array.from(document.querySelectorAll(
    'button, a, span, div, [class*="close"], [class*="skip"]'));
  for (const el of nodes) {
    const t = (el.innerText || '').trim();
    if (!t || t.length > 8) continue;
    if (!words.some(w => t === w || t.includes(w))) continue;
    try { el.click(); n++; } catch (e) {}
  }
  // 顺手关掉带 × 的弹层
  for (const el of document.querySelectorAll('[class*="close-icon"], [class*="modal-close"]')) {
    try { el.click(); n++; } catch (e) {}
  }
  return n;
})()
"""


def inject_cookies(page, site: str) -> int:
    """把 cookie 注入当前浏览器上下文（通过 Network.setCookie）。"""
    items = CK.load(site)
    n = 0
    for c in items:
        dom = c.get("domain") or ""
        if not dom:
            continue
        params = {
            "name": c["name"],
            "value": c["value"],
            "domain": dom,
            "path": c.get("path") or "/",
            "secure": bool(c.get("secure", True)),
        }
        if c.get("httpOnly"):
            params["httpOnly"] = True
        exp = c.get("expires", -1)
        if isinstance(exp, (int, float)) and exp > 0:
            params["expires"] = exp
        try:
            r = page.send("Network.setCookie", params)
            if r.get("success"):
                n += 1
        except Exception:
            pass
    return n


EXTRACT_ROW_JS = r"""
(() => {
  // 收集 document + 所有（嵌套）shadowRoot，然后把每个 root 的 textContent
  // 整体吐出来，Python 侧按「订单号」切卡片。
  // 不用 innerText：shadow DOM 内 innerText 拿不全；不用元素猜结构：太脆。
  const roots = [document];
  for (let i = 0; i < roots.length && roots.length < 500; i++) {
    let els;
    try { els = roots[i].querySelectorAll('*'); } catch (e) { continue; }
    for (const el of els) {
      if (el.shadowRoot) roots.push(el.shadowRoot);
    }
  }

  const chunks = [];
  for (const root of roots) {
    let t = '';
    try { t = root.textContent || ''; } catch (e) { continue; }
    if (t && t.trim()) chunks.push(t.replace(/\s+/g, ' ').trim());
  }

  // iframe 里也捞一遍（同源时）
  try {
    for (const f of document.querySelectorAll('iframe, frame')) {
      const d = f.contentDocument;
      if (!d) continue;
      const t = (d.body && d.body.textContent) || '';
      if (t.trim()) chunks.push(t.replace(/\s+/g, ' ').trim());
    }
  } catch (e) {}

  return chunks;
})()
"""

FRAME_TEXT_JS = "(() => document.body ? document.body.innerText : '')()"


def _frame_contexts(page) -> list[tuple[str, int]]:
    """返回 [(frameId, executionContextId)]，覆盖所有 frame（含跨域）。"""
    out: list[tuple[str, int]] = []
    try:
        tree = page.send("Page.getFrameTree")
    except Exception:
        return out

    frame_ids: list[str] = []

    def walk(node):
        f = node.get("frame") or {}
        if f.get("id"):
            frame_ids.append(f["id"])
        for ch in node.get("childFrames") or []:
            walk(ch)

    walk(tree.get("frameTree") or {})

    # 已知上下文
    ctx_by_frame: dict[str, int] = {}
    try:
        page.send("Runtime.enable")
        import time as _t
        _t.sleep(0.3)
    except Exception:
        pass
    # 用 createIsolatedWorld 确保每个 frame 都有可用上下文
    for fid in frame_ids:
        try:
            res = page.send("Page.createIsolatedWorld",
                            {"frameId": fid, "worldName": "wb-scrape"})
            cid = res.get("executionContextId")
            if cid:
                ctx_by_frame[fid] = cid
        except Exception:
            continue
    out = list(ctx_by_frame.items())
    return out


def _eval_in(page, expr: str, context_id: int | None = None):
    params = {"expression": expr, "returnByValue": True,
              "awaitPromise": True, "userGesture": True}
    if context_id is not None:
        params["contextId"] = context_id
    res = page.send("Runtime.evaluate", params)
    if res.get("exceptionDetails"):
        return None
    return (res.get("result") or {}).get("value")


def extract_everywhere(page, expr: str = EXTRACT_ROW_JS) -> list[str]:
    """在所有 frame 里执行提取脚本并合并结果（跨域也算）。"""
    results: list[str] = []
    seen: set[str] = set()
    contexts = _frame_contexts(page)
    if not contexts:
        val = _eval_in(page, expr)
        return list(val or [])
    for _fid, cid in contexts:
        try:
            val = _eval_in(page, expr, cid)
        except Exception:
            continue
        for r in (val or []):
            if r and r not in seen:
                seen.add(r)
                results.append(r)
    return results


def all_frames_text(page) -> str:
    parts: list[str] = []
    contexts = _frame_contexts(page)
    if not contexts:
        try:
            return page.text()
        except Exception:
            return ""
    for _fid, cid in contexts:
        try:
            t = _eval_in(page, FRAME_TEXT_JS, cid)
        except Exception:
            continue
        if t:
            parts.append(t)
    return "\n".join(parts)


def fetch_rows(edge: Edge, site: str, url: str, *, wait_ms: int = 4000,
               scroll: int = 0, ready_marker: str | None = None,
               timeout: float = 45.0, dismiss: bool = True) -> list[str]:
    """注入 cookie → 打开页面 → 关遮罩 → 等加载 → 取所有行文本。"""
    page = edge.page("about:blank")
    try:
        n = inject_cookies(page, site)
        log(f"注入 {n} 条 {site} cookie", "jspage")
        page.goto(url, wait="domcontentloaded", timeout=timeout)
        page.wait_ready(timeout)
        page.evaluate(f"new Promise(r=>setTimeout(r,{wait_ms}))")

        if dismiss:
            for _ in range(3):
                try:
                    killed = page.evaluate(DISMISS_JS) or 0
                except Exception:
                    killed = 0
                if not killed:
                    break
                page.evaluate("new Promise(r=>setTimeout(r,1200))")

        if ready_marker:
            t0 = time.time()
            while time.time() - t0 < 20:
                if ready_marker in page_text(page):
                    break
                page.evaluate("new Promise(r=>setTimeout(r,1000))")

        for _ in range(scroll):
            page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
            page.evaluate("new Promise(r=>setTimeout(r,1200))")

        rows = extract_everywhere(page)
        body = page_text(page)
        if "登录" in body[:400] and len(rows) < 3:
            warn(f"{site} 页面疑似未登录，请先 `cli login {site}`", "jspage")
        log(f"页面返回 {len(rows)} 行", "jspage")
        return rows
    finally:
        try:
            page.close()
        except Exception:
            pass


def page_text(page) -> str:
    """含 iframe（含跨域）的正文。"""
    try:
        t = all_frames_text(page)
    except Exception:
        t = ""
    if len(t) < 50:
        try:
            t2 = page.text()
            if len(t2) > len(t or ""):
                t = t2
        except Exception:
            pass
    return t or ""


# ------------------------------------------------------------------ 解析

AMOUNT_RE = re.compile(r"[¥￥]\s*([\d,]+\.?\d*)")
ORDER_NO_RE = re.compile(r"\b(\d{15,25})\b")
DATE_RE = re.compile(r"(\d{4}-\d{2}-\d{2})\s+(\d{2}:\d{2}:\d{2})")
MEMBER_NO_RE = re.compile(r"订单号\s*(\d{15,25})")
SELLER_RE = re.compile(r"([\u4e00-\u9fa5A-Za-z0-9（）()]{2,30}"
                       r"(?:有限公司|股份公司|商行|工厂|厂|经营部|贸易行))")

# 订单状态词组，按平台实际文案维护
ORDER_STATUS = [
    "交易关闭", "退款成功", "退款中", "等待卖家同意", "等待买家退货",
    "卖家已同意退款", "交易成功", "已确认收货", "待收货", "已发货",
    "待发货", "待付款", "已取消",
]
AS_TYPES = ["退货退款", "仅退款", "未发货退款", "退款"]


def parse_order_row(text: str) -> dict:
    """从一行订单文本里抠字段。"""
    d: dict = {"raw": text[:300]}

    m = MEMBER_NO_RE.search(text)
    if m:
        d["order_id"] = m.group(1)
    else:
        nums = ORDER_NO_RE.findall(text)
        if nums:
            d["order_id"] = max(nums, key=len)

    amounts = [_f(a) for a in AMOUNT_RE.findall(text)]
    if amounts:
        d["amount"] = amounts[0]
        if len(amounts) > 1:
            # 一行里通常有「原价 / 实付」，实付是较小的那个
            d["amount"] = min(amounts)
            d["refund_amount"] = amounts[-1] if len(amounts) > 1 else None

    m = DATE_RE.search(text)
    if m:
        d["created_at"] = f"{m.group(1)} {m.group(2)}"

    for k in ORDER_STATUS:
        if k in text:
            d["status"] = k
            break
    for k in AS_TYPES:
        if k in text:
            d["as_type"] = k
            break

    m = SELLER_RE.search(text)
    if m:
        d["seller"] = m.group(1)

    # 商品名：含中文且长度适中、排除状态词的那一段
    for seg in re.split(r"\s{2,}|[|｜]", text):
        seg = seg.strip()
        if len(seg) >= 8 and re.search(r"[\u4e00-\u9fa5]{6,}", seg):
            if not any(k in seg for k in ORDER_STATUS) and "订单号" not in seg:
                d["title"] = seg[:80]
                break
    return d


def _f(s: str) -> float:
    try:
        return float(str(s).replace(",", ""))
    except ValueError:
        return 0.0


CARD_SPLIT_RE = re.compile(r"(?=订单号\s*\d{10,})")


def split_cards(blob: str) -> list[str]:
    """把整页文本按「订单号 xxx」切成一张张订单卡片。

    页面文本用 \\x01 分隔文本节点，这里先还原成空格。
    """
    text = blob.replace("\x01", " ")
    text = re.sub(r"\s+", " ", text)
    parts = [p.strip() for p in CARD_SPLIT_RE.split(text) if p.strip()]
    # 卡片正文应包含金额或状态，过滤掉纯导航碎片
    out = []
    for p in parts:
        if not MEMBER_NO_RE.search(p):
            continue
        if len(p) < 30:
            continue
        out.append(p[:1200])
    return out


PAGE_PARAM = "page"


def _page_url(page: int, page_size: int = 10) -> str:
    base = ("https://air.1688.com/app/ctf-page/trade-order-list/"
            "buyer-order-list.html")
    return f"{base}?page={page}&pageSize={page_size}"


def collect_1688_orders(edge: Edge, pages: int = 1,
                        page_size: int = 10) -> list[dict]:
    """抓 1688 买家订单（含退款/售后）。"""
    out: list[dict] = []
    for p in range(1, pages + 1):
        raw = fetch_rows(edge, "1688", _page_url(p, page_size), scroll=2)
        cards: list[str] = []
        for blob in raw:
            cards.extend(split_cards(blob))
        for c in cards:
            d = parse_order_row(c)
            if d.get("order_id"):
                out.append(d)
        log(f"1688 订单第 {p} 页：{len(cards)} 张卡片", "jspage")
        if not cards:
            break
    seen, uniq = set(), []
    for d in out:
        if d["order_id"] in seen:
            continue
        seen.add(d["order_id"])
        uniq.append(d)
    return uniq
