"""把 ERP 里「1688 待收货、但买家已退款」的订单，去 1688 发起退款。

与 submit_plan 的区别：这批单的售后记录在 erp_aftersale 表里，不在
pdd_aftersale，所以不能用 submit_plan 的 P1 列表，这里单独组单。
"""
from __future__ import annotations

import time

from ..core import config, db
from ..core.logging import log, warn
from . import refund_submit as R


def targets() -> list[dict]:
    """待提交的 1688 订单（按订单号去重）。"""
    db.init()
    from . import erp_check

    r = erp_check.run()
    rows = {x["aftersale_no"]: x for x in db.rows("SELECT * FROM erp_aftersale")}
    seen: dict[str, dict] = {}
    for d in r["detail"]:
        if d["bucket"] != "ERP已退_1688未退":
            continue
        if "待收货" not in (d["status_1688"] or ""):
            continue
        oid = d["order_1688"]
        row = rows.get(d["aftersale_no"]) or {}
        if oid in seen:
            seen[oid]["refunds"].append(row.get("refund_amount") or 0)
            continue
        seen[oid] = {
            "order_1688": oid,
            "aftersale_no": d["aftersale_no"],
            "goods_status": row.get("goods_status") or "",
            "tracking": row.get("tracking_no") or "",
            "refunds": [row.get("refund_amount") or 0],
        }
    return list(seen.values())


def submit(limit: int | None = None, execute: bool = True,
           interval: float = 6.0, skip: set[str] | None = None) -> dict:
    items = targets()
    if skip:
        items = [i for i in items if i["order_1688"] not in skip]
    if limit:
        items = items[:limit]
    if not items:
        return {"ok": True, "count": 0, "note": "没有需要提交的订单"}

    log(f"待提交 {len(items)} 单 1688 退款（模式={'提交' if execute else '演练'}）", "erpsubmit")
    from ..browser.edge import Edge
    from . import refund_submit as R

    results = []
    edge = Edge(headless=True, port=9483)
    edge.start()
    try:
        for i, it in enumerate(items, 1):
            goods = it["goods_status"]
            # 店主决定「放弃运费」：一律不填运费。
            # 退款原因用「无理由退货」——实测只有它不需要上传凭证；
            # 「质量问题」要求举证，而凭证上传控件在 closed shadow root 里够不着，
            # 表单填得再对也提交不出去。
            fill = False
            log(f"[{i}/{len(items)}] {it['order_1688']} 货物状态「{goods}」"
                f" → {'填' if fill else '不填'}退运费", "erpsubmit")
            try:
                rep = R.submit_one(
                    edge, 9483, it["order_1688"],
                    execute=execute,
                    shots_prefix=f"erp-{i:02d}-{it['order_1688']}",
                    reason="无理由退货",
                    desc="用户退货退款",
                    fill_freight=fill,
                )
                results.append({**it, **rep})
            except R.AlreadySubmitted as e:
                results.append({**it, "ok": True, "skipped": str(e)})
            except Exception as e:  # noqa: BLE001
                warn(f"{it['order_1688']} 提交失败: {e}", "erpsubmit")
                results.append({**it, "ok": False, "error": str(e)[:200]})
            if i < len(items):
                time.sleep(interval)
    finally:
        edge.stop()

    # submit_one 返回的是 success，不是 ok——之前按 ok 统计导致报 0
    ok_n = sum(1 for r in results
               if r.get("success") or r.get("ok") or r.get("skipped"))
    return {"ok": ok_n == len(results), "count": len(results), "submitted": ok_n,
            "results": results}
