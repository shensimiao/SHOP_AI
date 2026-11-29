"""抓全拼多多订单（含售后状态），落库到 pdd_orders。

做法：监听页面自己发出的 `mangkhut/mms/recentOrderList` 响应并翻页。
不使用自己拼 fetch —— 该接口需要 anti-content 签名，外部调用会被拒（40002）。

翻页的两个坑：
  1. 页签「全部订单」点击后不一定立刻生效 → 必须校验条数并重试
  2. 分页器在内部滚动容器底部，window.scrollTo 滚不到 → 用滚轮事件
"""
from __future__ import annotations

import json
import time

from ..core import config, db
from ..core.logging import log, warn

TARGET = 'recentOrderList'
URL = 'https://mms.pinduoduo.com/orders/list'


def _wheel_down(page, x=800, y=600, times=3):
    for _ in range(times):
        page.send('Input.dispatchMouseEvent',
                  {'type': 'mouseWheel', 'x': x, 'y': y,
                   'deltaX': 0, 'deltaY': 600})
        time.sleep(0.6)


def _click_tab(page):
    """点「全部订单」页签。

    坑：页签栏容器的 innerText 也以「全部订单」开头，直接 startsWith 会点到
    整个容器（什么都不会发生）。所以按面积取最小的那个元素。
    """
    return page.evaluate(r"""
    (() => {
      const cands = [];
      for (const el of document.querySelectorAll('*')) {
        const t = (el.innerText || '').trim();
        if (!t.startsWith('全部订单')) continue;
        if (t.length > 20) continue;
        const r = el.getBoundingClientRect();
        if (r.width < 10 || r.height < 5) continue;
        cands.push({el, area: r.width * r.height});
      }
      if (!cands.length) return null;
      cands.sort((a, b) => a.area - b.area);
      cands[0].el.click();
      return 'ok';
    })()
    """)


CLICK_PAGE_JS = (
    "(n) => { const want = String(n); const c = [];"
    " for (const el of document.querySelectorAll('*')) {"
    "  const t = (el.innerText || '').trim(); if (t !== want) continue;"
    "  const r = el.getBoundingClientRect();"
    "  if (r.width < 5 || r.height < 5 || r.width > 80 || r.y < 200) continue;"
    "  c.push({el, y: r.y, x: r.x}); }"
    " if (!c.length) return null;"
    " c.sort((a, b) => b.y - a.y); c[0].el.click();"
    " return {x: Math.round(c[0].x), y: Math.round(c[0].y)}; }"
)


def _click_page_number(page, n: int):
    # 注意：本项目的 CDP.evaluate 只接受表达式字符串，不接受参数，
    # 所以这里把页码直接编进表达式。
    return page.evaluate(f"({CLICK_PAGE_JS})({n})")


def collect(edge, port: int, max_pages: int = 12) -> list[dict]:
    from ..browser import jspage

    resp, orders = [], {}
    page = edge.page('about:blank')
    try:
        page.send('Emulation.setDeviceMetricsOverride',
                  {'width': 1600, 'height': 1000, 'deviceScaleFactor': 1,
                   'mobile': False})
        jspage.inject_cookies(page, 'pinduoduo')
        page.send('Network.enable')

        def on_resp(params):
            try:
                r = params.get('response') or {}
                if TARGET in (r.get('url') or ''):
                    resp.append(params['requestId'])
            except Exception:
                pass

        page.on('Network.responseReceived', on_resp)
        page.goto(URL, wait='domcontentloaded', timeout=55)
        page.wait_ready(35)
        page.evaluate("new Promise(r=>setTimeout(r,12000))")

        st = {'seen': 0}

        def harvest() -> int:
            added = 0
            while st['seen'] < len(resp):
                rid = resp[st['seen']]
                st['seen'] += 1
                try:
                    d = json.loads(page.send('Network.getResponseBody',
                                             {'requestId': rid}
                                             ).get('body') or '{}')
                except Exception:
                    continue
                for it in (d.get('result') or {}).get('pageItems') or []:
                    sn = it.get('order_sn')
                    if sn and sn not in orders:
                        orders[sn] = it
                        added += 1
            return added

        # 切到全部订单，失败就重试
        for attempt in range(3):
            tab = _click_tab(page)
            page.evaluate("new Promise(r=>setTimeout(r,9000))")
            harvest()
            log(f"切全部订单 第{attempt+1}次: tab={tab} 累计={len(orders)}", "pddorder")
            if len(orders) > 15:
                break

        if not orders:
            warn("一条订单都没抓到", "pddorder")
            return []

        for n in range(2, max_pages + 1):
            pos = _click_page_number(page, n)
            if not pos:
                _wheel_down(page, times=4)
                page.evaluate("new Promise(r=>setTimeout(r,1200))")
                pos = _click_page_number(page, n)
            if not pos:
                log(f"第{n}页：页码按钮不可达，结束", "pddorder")
                break
            page.evaluate("new Promise(r=>setTimeout(r,9000))")
            before = len(orders)
            harvest()
            log(f"第{n}页 累计 {len(orders)} (+{len(orders) - before})", "pddorder")
            if len(orders) == before:
                break

        return list(orders.values())
    finally:
        try:
            page.close()
        except Exception:
            pass
