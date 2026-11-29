"""采集 1688 售后卡片（结构化）。

背景：air.1688.com 订单页是 web component（根节点 APP-ROOT，closed shadow root），
文字点击和 elementFromPoint 都拿不到按钮，OCR 也只能看个大概。
但页面本身会调 `mtop.1688.dispute.dataline.service`，返回的 JSON 里有
refundId / orderId / 金额 / 可点按钮 —— 比截图猜靠谱得多。

用法：
    python -m pdd_workbench.engine.s1688_dispute dump --sub waitBuyerSend
"""
from __future__ import annotations

import json
import re
import time

from ..core import config
from ..core.logging import log

BASE = ("https://air.1688.com/app/ctf-page/trade-order-list/"
        "buyer-order-list.html?page=1&pageSize=10"
        "&default-view=afterSaleException&tab=afterSales&subTab={sub}")

SUBTABS = {
    "waitBuyerSend": "待寄回退货",
    "modify": "商家拒绝待修改",
    "abnormal": "退货物异常",
}


def collect(edge, sub: str = "waitBuyerSend", port: int = 9563) -> list[dict]:
    """打开售后异常视图，截获所有 dispute 接口响应并合并卡片。"""
    from ..browser import jspage

    url = BASE.format(sub=sub)
    ids: list[str] = []
    page = edge.page("about:blank")
    try:
        page.send("Emulation.setDeviceMetricsOverride",
                  {"width": 1600, "height": 1000,
                   "deviceScaleFactor": 1, "mobile": False})
        jspage.inject_cookies(page, "1688")
        page.send("Network.enable")

        def on_resp(p):
            try:
                u = ((p.get("response") or {}).get("url") or "")
                if "dispute.dataline.service" in u:
                    ids.append(p["requestId"])
            except Exception:
                pass

        page.on("Network.responseReceived", on_resp)
        page.goto(url, wait="domcontentloaded", timeout=55)
        page.wait_ready(32)
        page.evaluate("new Promise(r=>setTimeout(r,14000))")

        cards: dict[str, dict] = {}
        for rid in ids:
            try:
                body = page.send("Network.getResponseBody",
                                 {"requestId": rid}).get("body") or ""
                d = json.loads(body)
            except Exception:
                continue
            blocks = ((d.get("data") or {}).get("data") or {}).get("cardBlocks") or []
            for b in blocks:
                rid_ = b.get("refundId")
                if rid_:
                    cards[rid_] = b

        out = []
        for rid_, b in cards.items():
            g = b.get("refundGoodsDetail") or {}
            btns = [x.get("name") for x in (b.get("clickButtonList") or [])]
            out.append({
                "refund_id": rid_,
                "order_id": str(b.get("orderId") or ""),
                "title": b.get("titleType") or "",
                "goods": (g.get("auctionTitle") or "")[:60],
                "seller": g.get("sellerName") or "",
                "apply_goods_fee": g.get("applyGoodsFee"),
                "apply_post_fee": g.get("applyPostFee"),
                "buttons": btns,
                "timeout": b.get("options") or {},
                "detail_url": b.get("detailUrl") or "",
            })
        log(f"采集到 {len(out)} 张售后卡片（{SUBTABS.get(sub, sub)}）", "1688dispute")
        return out
    finally:
        try:
            page.close()
        except Exception:
            pass


def dump(sub: str = "waitBuyerSend", out_file: str | None = None) -> str:
    from ..browser.edge import Edge

    edge = Edge(headless=True, port=9564)
    edge.start()
    try:
        rows = collect(edge, sub=sub)
    finally:
        edge.stop()
    path = out_file or (config.DATA / f"1688_dispute_{sub}.json")
    path.write_text(json.dumps(rows, ensure_ascii=False, indent=1),
                    encoding="utf-8")
    log(f"已保存 {path}", "1688dispute")
    return str(path)
