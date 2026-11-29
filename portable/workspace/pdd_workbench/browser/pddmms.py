"""拼多多售后/订单采集：优先走官方 ERP 网页（与桌面客户端同源）。

两条通道：
  A. 浏览器通道（推荐）：官方 ERP 就是 mms.pinduoduo.com，
     用 Edge 打开、复用登录态，从页面/接口拿数据。
  B. 桌面客户端通道：pddwebworkbench.exe，截图+OCR。
     需要目标进程是 High 完整性 → 提权桥（scripts/admin_worker.py）。

本模块只负责「把数据变成统一 dict」，通道由调用方选。
"""
from __future__ import annotations

import json
import re
import time
from datetime import datetime, timedelta

from ..core import config, db
from ..core.logging import log, warn

ERP_HOME = "https://mms.pinduoduo.com/"
AFTERSALE_URL = ("https://mms.pinduoduo.com/aftersale/list"
                 "?tab=all&pageSize=50&page=1")
ORDER_URL = "https://mms.pinduoduo.com/orders/list?pageSize=50&page=1"

# ---------------------------------------------------------------- 字段归一

FIELD_MAP = {
    "售后单号": "aftersale_no",
    "aftersaleNo": "aftersale_no",
    "afterSalesNo": "aftersale_no",
    "系统订单号": "sys_order_no",
    "订单编号": "sys_order_no",
    "orderSn": "pdd_order_no",
    "平台订单号": "pdd_order_no",
    "订单号": "pdd_order_no",
    "退款金额": "refund_amount",
    "申请退款": "refund_amount",
    "refundAmount": "refund_amount",
    "实收金额": "paid_amount",
    "实收": "paid_amount",
    "售后类型": "as_type",
    "afterSalesType": "as_type",
    "售后状态": "as_status",
    "afterSalesStatus": "as_status",
    "货物状态": "goods_status",
    "goodsStatus": "goods_status",
    "发货快递": "ship_express",
    "退回快递": "return_express",
    "sku": "sku",
}


def _money(v):
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).replace("¥", "").replace("￥", "").replace(",", "").strip()
    m = re.search(r"-?\d+(?:\.\d+)?", s)
    return float(m.group(0)) if m else None


def normalize(raw: dict) -> dict:
    """任意来源的原始 dict → 标准字段。"""
    out = {}
    for k, v in raw.items():
        key = FIELD_MAP.get(k) or FIELD_MAP.get(str(k).strip()) or k
        out[key] = v
    for k in ("refund_amount", "paid_amount"):
        if k in out:
            out[k] = _money(out[k])
    # 单号清洗：OCR 常把「复制」图标识别成多余字符
    if out.get("aftersale_no"):
        m = re.match(r"(SH\d{16,24})", str(out["aftersale_no"]))
        if m:
            out["aftersale_no"] = m.group(1)
    if out.get("sys_order_no"):
        m = re.match(r"(FH\d{10,24})", str(out["sys_order_no"]))
        if m:
            out["sys_order_no"] = m.group(1)
    return out


# ---------------------------------------------------------------- 浏览器通道

EXTRACT_JS = r"""
(() => {
  const out = [];
  const seen = new Set();
  // 1) 常见表格结构
  document.querySelectorAll('table tbody tr, .table-row, [class*="tr-"]').forEach(tr => {
    const txt = (tr.innerText || '').replace(/\s+/g, ' ').trim();
    if (!txt || txt.length < 20) return;
    if (!/SH\d{10,}/.test(txt) && !/FH\d{10,}/.test(txt)) return;
    if (seen.has(txt)) return;
    seen.add(txt);
    out.push({__text: txt});
  });
  return out;
})()
"""


def collect_via_browser(edge, page: int = 1, size: int = 50,
                        max_pages: int = 5) -> list[dict]:
    """用浏览器打开售后列表，抓页面里的行文本，再交给 parse_row_text。"""
    rows: list[dict] = []
    p = None
    try:
        p = edge.page(ERP_HOME)
        p.wait_ready(30)
        p.evaluate("new Promise(r=>setTimeout(r,3000))")
        body = p.text()
        if "登录" in body and "售后" not in body:
            warn("拼多多后台未登录，请先运行 `login pdd`", "pdd")
            return []

        for pg in range(page, page + max_pages):
            url = (f"https://mms.pinduoduo.com/aftersale/list"
                   f"?tab=all&pageSize={size}&page={pg}")
            try:
                p.goto(url, wait="domcontentloaded", timeout=40)
            except Exception as e:
                warn(f"第{pg}页导航失败: {e}", "pdd")
                break
            p.evaluate("new Promise(r=>setTimeout(r,3500))")
            got = p.evaluate(EXTRACT_JS) or []
            if not got:
                if pg == page:
                    warn("没抓到列表行，页面结构可能变了（或需要登录）", "pdd")
                break
            for g in got:
                d = parse_row_text(g["__text"])
                if d.get("aftersale_no"):
                    rows.append(d)
            log(f"售后第{pg}页 +{len(got)} 行", "pdd")
            if len(got) < size * 0.5:
                break
    finally:
        if p:
            try:
                p.close()
            except Exception:
                pass
    return rows


ROW_PATTERNS = {
    "aftersale_no": r"(SH\d{16,24})",
    "sys_order_no": r"(FH\d{10,24})",
    "pdd_order_no": r"(\d{6}-\d{10,})",
    "return_express": r"(?:退回|退货)[^\d]{0,8}([A-Z]{2}\d{10,})",
    "ship_express": r"([A-Z]{2}\d{10,})",
}


def parse_row_text(text: str) -> dict:
    """从一行 OCR/页面文本里抠字段。"""
    d: dict = {}
    for k, pat in ROW_PATTERNS.items():
        m = re.search(pat, text)
        if m:
            d[k] = m.group(1)
    # 金额：取「退款」附近或最后一个 ¥ 值
    m = re.search(r"退款[^\d¥￥]{0,6}[¥￥]?\s*([\d.]+)", text)
    if m:
        d["refund_amount"] = _money(m.group(1))
    else:
        amounts = re.findall(r"[¥￥]\s*([\d.]+)", text)
        if amounts:
            d["refund_amount"] = _money(amounts[-1])
    for t in ("未发货退款", "退货退款", "换货", "仅退款", "补寄"):
        if t in text:
            d["as_type"] = t
            break
    for s in ("等待买家退货", "买家已退货，待商家处理", "退款成功",
              "待商家处理", "已关闭", "买家已签收", "未揽件", "买家退货在途"):
        if s in text:
            d["as_status" if "退款成功" in s or "等待" in s or "待商家" in s
                or "已关闭" in s else "goods_status"] = s
    return normalize(d)


def save(rows: list[dict]) -> int:
    if not rows:
        return 0
    n = db.upsert_aftersale(rows)
    db.set_meta("pdd_aftersale_synced_at",
                datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    log(f"入库 {n} 条售后单", "pdd")
    return n


# ---------------------------------------------------------------- 客户端 OCR 通道

def collect_via_client(ocr_rows: list[dict]) -> int:
    """接收已经 OCR 解析好的行（由 pdd.client 模块产出）。"""
    norm = [normalize(r) for r in ocr_rows]
    norm = [r for r in norm if r.get("aftersale_no")]
    return save(norm)
