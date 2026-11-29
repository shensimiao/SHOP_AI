"""导入 ERP「售后单处理」导出的 Excel。

ERP 导出的是「按售后单」的明细，字段很全，其中两个关键：
  · 发货快递单号  —— 去 1688 搜订单的钥匙
  · 卖家备注      —— 形如「痕丶喵:3316549370239032486」，末尾就是 1688 订单号
"""
from __future__ import annotations

import re
from pathlib import Path

from ..core import config, db
from ..core.logging import log, warn

# 导出文件的列名 → 本地字段
COLS = {
    "aftersale_no": ["售后单号"],
    "as_status": ["售后单状态"],
    # 导出类型不同列名也不同：按商品导出是「平台售后状态」，
    # 按订单导出是「售后状态」（ERPNEW 2026-11-10 实测）。
    "platform_status": ["平台售后状态", "售后状态"],
    "as_type": ["售后类型"],
    "goods_status": ["货物状态"],
    "intercept_status": ["拦截状态", "拦载状态"],
    "pdd_order_no": ["平台订单号"],
    "reason": ["售后原因"],
    "desc": ["售后描述"],
    "seller_memo": ["卖家备注"],
    "shop": ["店铺名称"],
    "goods_name": ["商品名称"],
    "sku": ["规格名称"],
    "express_co": ["发货快递"],
    "tracking_no": ["发货快递单号"],
    "ship_time": ["发货时间"],
    "apply_time": ["申请时间"],
    "refund_amount": ["申请退款金额"],
    "qty": ["申请退货数量"],
}

ORDER_1688_RE = re.compile(r"(\d{15,25})")


def _norm(v) -> str:
    return str(v).strip() if v is not None else ""


def extract_1688_order(memo: str) -> str:
    """从卖家备注里抠出 1688 订单号（备注格式 名:订单号）。"""
    if not memo:
        return ""
    tail = memo.split(":")[-1] if ":" in memo else memo
    m = ORDER_1688_RE.search(tail)
    return m.group(1) if m else ""


def import_file(path: str | Path) -> dict:
    from openpyxl import load_workbook

    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(p)

    wb = load_workbook(p, read_only=False, data_only=True)
    ws = wb.worksheets[0]
    hdr = [str(c.value).strip() if c.value is not None else "" for c in ws[1]]
    idx = {}
    for field, names in COLS.items():
        for n in names:
            if n in hdr:
                idx[field] = hdr.index(n)
                break

    if "aftersale_no" not in idx:
        warn(f"表里没有「售后单号」列，实际列名: {hdr[:12]}", "erp")
        wb.close()
        return {"rows": 0, "imported": 0}

    rows = []
    for r in ws.iter_rows(min_row=2, values_only=True):
        rec = {}
        for field, i in idx.items():
            rec[field] = r[i] if i < len(r) else None
        no = _norm(rec.get("aftersale_no"))
        if not no:
            continue
        rec["aftersale_no"] = no
        rec["order_1688"] = extract_1688_order(_norm(rec.get("seller_memo")))
        try:
            rec["refund_amount"] = float(rec["refund_amount"]) \
                if rec.get("refund_amount") is not None else None
        except (TypeError, ValueError):
            rec["refund_amount"] = None
        rows.append(rec)
    wb.close()

    n = db.upsert_erp_aftersale(rows)
    with_1688 = sum(1 for r in rows if r.get("order_1688"))
    with_track = sum(1 for r in rows if _norm(r.get("tracking_no")))
    log(f"导入 ERP 售后 {n} 条（带 1688 单号 {with_1688}，带运单号 {with_track}）", "erp")
    return {"rows": len(rows), "imported": n,
            "with_1688": with_1688, "with_tracking": with_track}
