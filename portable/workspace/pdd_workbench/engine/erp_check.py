"""用 ERP 的售后数据核对 1688 侧状态。

ERP 每条售后带着 1688 订单号（藏在卖家备注里），所以能直接和
1688 那边的退款状态做四象限比对，不必再靠运单号猜。
"""
from __future__ import annotations

import json
from collections import Counter

from ..core import config, db

ERP_REFUNDED = ("退款成功", "已退款", "退款完成")
ERP_CLOSED = ("已关闭", "已取消")

# 1688 导出里的订单状态文案和搜索页 OCR 出来的不一样，统一归一化，
# 否则「待收货 / 退款中」这类分组会漏。实测导出用的是「等待买家确认收货」。
STATUS_ALIASES = (
    ("等待买家确认收货", "待收货"),
    ("等待卖家发货", "待发货"),
    ("退款成功", "退款成功"),
    ("退款中", "退款中"),
    ("退款关闭", "退款关闭"),
    ("交易关闭", "交易关闭"),
    ("交易成功", "交易成功"),
)


def normalize_status(raw: str) -> str:
    s = (raw or "").strip()
    if not s:
        return s
    for needle, label in STATUS_ALIASES:
        if needle in s:
            return label
    return s


def load_1688_status() -> dict[str, dict]:
    """1688 订单号 → {status, amount, tracking}。

    优先级：补查结果 > 匹配详情 > 争议卡片。
    """
    out: dict[str, dict] = {}
    try:
        refreshed = json.loads(
            (config.DATA / "1688_status.json").read_text(encoding="utf-8"))
        for oid, d in refreshed.items():
            out[str(oid)] = {"status": d.get("status") or "",
                             "amount": d.get("amount"),
                             "tracking": d.get("tracking") or "",
                             "src": "refresh"}
    except (OSError, json.JSONDecodeError):
        pass
    try:
        m = json.loads((config.DATA / "1688_match.json").read_text(encoding="utf-8"))
        for as_no, d in m.items():
            oid = str(d.get("order_id") or "")
            if oid:
                out[oid] = {"status": d.get("status") or "",
                            "amount": d.get("amount"),
                            "tracking": d.get("tracking") or "",
                            "src": "match"}
    except (OSError, json.JSONDecodeError):
        pass
    try:
        cards = json.loads(
            (config.DATA / "1688_dispute_waitBuyerSend.json").read_text(encoding="utf-8"))
        for c in cards:
            oid = str(c.get("order_id") or "")
            if not oid:
                continue
            title = c.get("title") or ""
            cur = out.get(oid) or {}
            out[oid] = {**cur, "status": cur.get("status") or title,
                        "amount": cur.get("amount") or
                        (float(c.get("apply_goods_fee") or 0) / 100.0),
                        "src": "dispute"}
    except (OSError, json.JSONDecodeError):
        pass
    for d in out.values():
        d["status"] = normalize_status(d.get("status") or "")
    return out


def run() -> dict:
    db.init()
    rows = db.rows("SELECT * FROM erp_aftersale")
    st1688 = load_1688_status()

    buckets = Counter()
    detail = []
    for r in rows:
        oid = (r.get("order_1688") or "").strip()
        erp_status = (r.get("platform_status") or r.get("as_status") or "")
        goods = r.get("goods_status") or ""
        s = st1688.get(oid) if oid else None
        s1688 = (s or {}).get("status") or ""

        if not oid:
            buckets["无1688单号"] += 1
            continue
        if not s:
            buckets["有1688单号但本地无状态"] += 1
            continue

        refunded_1688 = any(k in s1688 for k in ERP_REFUNDED)
        refunded_erp = any(k in erp_status for k in ERP_REFUNDED)

        if refunded_1688 and refunded_erp:
            b = "两边都退"
        elif refunded_1688 and not refunded_erp:
            b = "1688已退_ERP未退"
        elif not refunded_1688 and refunded_erp:
            b = "ERP已退_1688未退"
        else:
            b = "两边都没退"
        buckets[b] += 1
        detail.append({
            "aftersale_no": r["aftersale_no"],
            "order_1688": oid,
            "erp_status": erp_status,
            "goods_status": goods,
            "status_1688": s1688,
            "bucket": b,
        })

    return {"total": len(rows), "buckets": dict(buckets), "detail": detail,
            "known_1688": len(st1688)}
