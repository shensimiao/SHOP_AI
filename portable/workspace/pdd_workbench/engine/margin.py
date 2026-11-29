"""按订单做毛利对账：PDD 实收 − 1688 采购成本。

数据来源：
  · PDD 侧：pdd_orders.amount（订单金额）+ refund_amount（退款）
  · 1688 侧：erp_aftersale.refund_amount（该单的采购金额，来自 ERP 导出）
营销费用目前没有数据源（在 PDD「推广」模块里），所以这里只算毛差。
"""
from __future__ import annotations

from collections import Counter

import json

from ..core import config, db


def _cost_map() -> dict[str, float]:
    """1688 采购金额：优先用补查缓存，退回匹配详情。

    注意：ERP 导出的「申请退款金额」不能用——那是买家退款额，
    和 PDD 侧同源，拿来当成本会算出一堆 0 毛利。
    """
    out: dict[str, float] = {}
    try:
        d = json.loads((config.DATA / "1688_status.json").read_text(encoding="utf-8"))
        for oid, v in d.items():
            if v.get("amount"):
                out[str(oid)] = float(v["amount"])
    except (OSError, json.JSONDecodeError):
        pass
    try:
        m = json.loads((config.DATA / "1688_match.json").read_text(encoding="utf-8"))
        for v in m.values():
            oid = str(v.get("order_id") or "")
            if oid and oid not in out and v.get("amount"):
                out[oid] = float(v["amount"])
    except (OSError, json.JSONDecodeError):
        pass
    return out


def run() -> dict:
    db.init()
    cost_map = _cost_map()
    erp = db.rows("SELECT * FROM erp_aftersale WHERE order_1688<>''")
    orders = {r["order_no"]: r for r in db.rows("SELECT * FROM pdd_orders")}

    rows = []
    for e in erp:
        ono = (e.get("pdd_order_no") or "").strip()
        o = orders.get(ono)
        if not o:
            continue
        pdd_amt = o.get("amount") or 0.0
        refund = o.get("refund_amount") or 0.0
        cost = cost_map.get(str(e.get("order_1688") or ""))
        rows.append({
            "pdd_order_no": ono,
            "order_1688": e.get("order_1688"),
            "goods": (o.get("goods_name") or "")[:28],
            "pdd_amount": round(pdd_amt, 2),
            "pdd_refund": round(refund, 2),
            "pdd_net": round(pdd_amt - refund, 2),
            "cost_1688": round(cost, 2) if cost is not None else None,
            "gross": round((pdd_amt - refund) - cost, 2) if cost is not None else None,
            "as_status": o.get("status") or "",
        })

    done = [r for r in rows if "成功" in (r["as_status"] or "") or
            "已收货" in (r["as_status"] or "")]
    known = [r for r in rows if r["cost_1688"] is not None]
    total_net = sum(r["pdd_net"] for r in known)
    total_cost = sum(r["cost_1688"] for r in known)
    return {
        "matched": len(rows),
        "with_cost": len(known),
        "missing_cost": len(rows) - len(known),
        "completed": len(done),
        "pdd_net": round(total_net, 2),
        "cost_1688": round(total_cost, 2),
        "gross": round(total_net - total_cost, 2),
        "rows": sorted(rows, key=lambda r: -(r["gross"] or 0)),
    }
