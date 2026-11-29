"""1688 ↔ 拼多多 全量订单对账（按运单号）。

目的：找出「1688 已退款、但拼多多没有给买家退款」的订单——这类单钱退到了
我们的 1688 账户，但买家那边没退，属于必须人工确认的异常（可能是漏处理，
也可能是供应商单方面退款）。

匹配键：发货物流运单号。代发订单里，1688 供应商直发买家，
两边的运单号是同一个。

四象限：
  1688已退 + PDD已退  → 正常闭环
  1688已退 + PDD没退  → ⚠ 异常，钱在我们这
  1688没退 + PDD已退  → 待去 1688 补申请（已有 submit-plan 处理）
  两边都没退          → 在途，正常
"""
from __future__ import annotations

import re
from datetime import datetime

from ..core import config, db
from ..core.logging import warn

TRACK_RE = re.compile(r"([A-Za-z]{0,4}\d{8,})")

REFUNDED_1688 = ("退款成功", "退款完成", "已退款")
REFUNDING_1688 = ("退款中", "等待卖家同意", "等待商家", "售后中")


def norm_tracking(v) -> str:
    if not v:
        return ""
    m = TRACK_RE.search(str(v))
    return m.group(1).upper() if m else ""


def load_pdd() -> list[dict]:
    return db.rows("SELECT * FROM pdd_orders")


def load_pdd_aftersale() -> list[dict]:
    return db.rows("SELECT * FROM pdd_aftersale")


def load_1688() -> list[dict]:
    """1688 侧：已入库的订单 + 匹配详情里的状态。"""
    import json
    rows = {r["order_id"]: dict(r) for r in db.rows("SELECT * FROM supp_orders")}

    f = config.DATA / "1688_match.json"
    if f.exists():
        try:
            details = json.loads(f.read_text(encoding="utf-8")) or {}
        except (OSError, json.JSONDecodeError):
            details = {}
        for as_no, d in details.items():
            oid = d.get("order_id")
            if not oid:
                continue
            # 关键：匹配详情里带运单号，必须带过来，否则 1688 侧没有
            # 运单号索引，整个对账会变成空集。
            track = d.get("tracking") or ""
            if oid not in rows:
                rows[oid] = {"order_id": oid, "status": d.get("status", ""),
                             "amount": d.get("amount"),
                             "created_at": d.get("created_at", ""),
                             "tracking_no": track}
            else:
                rows[oid].setdefault("status", d.get("status", ""))
                if track and not (rows[oid].get("tracking_no") or ""):
                    rows[oid]["tracking_no"] = track
    return list(rows.values())


def pdd_status_text(p: dict | None) -> str:
    """PDD 的 as_status 是数字码，报告里要给人看，优先用订单状态文本。"""
    if not p:
        return ""
    if p.get("kind") == "aftersale":
        return p.get("as_status") or ""
    return (p.get("status") or p.get("aftersale_status")
            or (f"售后码 {p.get('as_status')}" if p.get("as_status") else ""))


def status_1688(s: str | None) -> str:
    s = s or ""
    if any(k in s for k in REFUNDED_1688):
        return "refunded"
    if any(k in s for k in REFUNDING_1688):
        return "refunding"
    return "open"


def run() -> dict:
    pdd_orders = load_pdd()
    aftersales = load_pdd_aftersale()
    supp = load_1688()

    if not pdd_orders and not aftersales:
        warn("没有任何拼多多订单数据，先同步 PDD 订单", "cross")

    # 拼多多侧：以「订单状态」为准，售后单只作为补充。
    # 教训：售后单是从 ERP 页面抓的快照，可能比订单状态旧；
    # 让售后单覆盖订单会导致「明明已退款」被误判成没退。
    pdd_by_track: dict[str, dict] = {}
    for o in pdd_orders:
        t = norm_tracking(o.get("tracking_no"))
        if t:
            pdd_by_track[t] = {"kind": "order", **o}
    for a in aftersales:
        t = norm_tracking(a.get("ship_express"))
        if not t:
            continue
        cur = pdd_by_track.get(t)
        if cur:
            cur["aftersale_status"] = a.get("as_status")
            cur["aftersale_no"] = a.get("aftersale_no")
        else:
            pdd_by_track[t] = {"kind": "aftersale", **a}

    # 1688 侧按运单号
    supp_by_track: dict[str, dict] = {}
    for s in supp:
        t = norm_tracking(s.get("tracking_no"))
        if t:
            supp_by_track[t] = s

    rows: list[dict] = []

    # 1) 以 1688 为主，找「1688 已退、PDD 没有」的
    for t, s in supp_by_track.items():
        st = status_1688(s.get("status"))
        p = pdd_by_track.get(t)
        pdd_refunded = False
        if p:
            parts = [p.get("status") or "", p.get("as_status") or "",
                     p.get("aftersale_status") or ""]
            pst = " ".join(parts)
            pdd_refunded = ("退款成功" in pst) or bool(p.get("refund_amount"))

        if st == "refunded" and not pdd_refunded:
            rows.append({
                "bucket": "1688已退_PDD没退",
                "tracking": t,
                "order_1688": s.get("order_id"),
                "status_1688": s.get("status"),
                "amount_1688": s.get("amount"),
                "pdd_order": (p or {}).get("order_no") or (p or {}).get("pdd_order_no") or "",
                "pdd_status": pdd_status_text(p),
                "note": "1688 已退款但拼多多没有对应退款，需人工确认",
            })
        elif st == "refunding":
            rows.append({"bucket": "1688退款中", "tracking": t,
                         "order_1688": s.get("order_id"),
                         "status_1688": s.get("status"),
                         "amount_1688": s.get("amount"),
                         "pdd_order": (p or {}).get("order_no", ""),
                         "pdd_status": pdd_status_text(p),
                         "note": "1688 退款处理中，跟进即可，勿重复提交"})
        elif st == "refunded" and pdd_refunded:
            rows.append({"bucket": "两边都退", "tracking": t,
                         "order_1688": s.get("order_id"),
                         "status_1688": s.get("status"),
                         "amount_1688": s.get("amount"),
                         "pdd_order": (p or {}).get("order_no", ""),
                         "pdd_status": pdd_status_text(p),
                         "note": "正常闭环"})

    # 2) 以 PDD 售后为主，找「PDD 已退、1688 没退」的
    for t, p in pdd_by_track.items():
        if p["kind"] != "aftersale":
            continue
        if "成功" not in (p.get("as_status") or ""):
            continue
        s = supp_by_track.get(t)
        # 退款成功/退款中 都算「1688 这边已在处理」，不需要补申请
        if s and status_1688(s.get("status")) in ("refunded", "refunding"):
            continue
        rows.append({
            "bucket": "PDD已退_1688没退",
            "tracking": t,
            "order_1688": (s or {}).get("order_id", ""),
            "status_1688": (s or {}).get("status", ""),
            "amount_1688": (s or {}).get("amount"),
            "pdd_order": p.get("pdd_order_no") or "",
            "pdd_status": pdd_status_text(p),
            "note": "PDD 已退款，1688 未退，需补申请" if s else "PDD 已退款，但找不到对应 1688 单",
        })

    from collections import Counter
    cnt = Counter(r["bucket"] for r in rows)
    summary = {
        "total": len(rows),
        "异常_1688退PDD没退": cnt.get("1688已退_PDD没退", 0),
        "待补申请_PDD退1688没退": cnt.get("PDD已退_1688没退", 0),
        "正常闭环": cnt.get("两边都退", 0),
        "1688处理中": cnt.get("1688退款中", 0),
        "pdd_orders": len(pdd_orders),
        "pdd_aftersale": len(aftersales),
        "supp_orders": len(supp),
    }
    return {"rows": rows, "summary": summary,
            "at": datetime.now().strftime("%Y-%m-%d %H:%M:%S")}


BUCKETS = [
    ("1688已退_PDD没退", "⚠ 1688已退·PDD没退", "1688 退回来的钱，但买家没收到退款，需人工确认"),
    ("PDD已退_1688没退", "PDD已退·1688没退", "自己掏钱赔了，能补申请就补"),
    ("1688退款中", "1688退款中", "1688 已受理，跟进即可"),
    ("两边都退", "✓ 两边都退", "正常闭环"),
]


def write_excel(result: dict, path=None) -> str:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    path = path or (config.OUT /
                    f"运单核对_{datetime.now():%Y%m%d-%H%M}.xlsx")
    wb = Workbook()
    head_fill = PatternFill("solid", fgColor="4472C4")
    fills = {
        "1688已退_PDD没退": PatternFill("solid", fgColor="F8CBAD"),
        "PDD已退_1688没退": PatternFill("solid", fgColor="FFF2CC"),
        "1688退款中": PatternFill("solid", fgColor="DDEBF7"),
        "两边都退": PatternFill("solid", fgColor="E2EFDA"),
    }
    HEADERS = ["运单号", "1688订单号", "1688状态", "1688金额",
               "PDD订单号", "PDD状态", "说明"]

    s = result["summary"]
    ws = wb.active
    ws.title = "汇总"
    ws.append(["项", "数量", "含义"])
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = head_fill
    for key, label, meaning in BUCKETS:
        field = {"1688已退_PDD没退": "异常_1688退PDD没退",
                 "PDD已退_1688没退": "待补申请_PDD退1688没退",
                 "1688退款中": "1688处理中",
                 "两边都退": "正常闭环"}[key]
        ws.append([label, s[field], meaning])
    ws.append([])
    ws.append(["数据量", "", f"PDD订单 {s['pdd_orders']} / "
                             f"PDD售后 {s['pdd_aftersale']} / 1688单 {s['supp_orders']}"])
    ws.append(["生成时间", "", result.get("at", "")])
    for col, w in (("A", 24), ("B", 10), ("C", 70)):
        ws.column_dimensions[col].width = w

    for key, label, _meaning in BUCKETS:
        sub = [r for r in result["rows"] if r["bucket"] == key]
        sheet = wb.create_sheet(label[:28])
        sheet.append(HEADERS)
        for c in sheet[1]:
            c.font = Font(bold=True, color="FFFFFF")
            c.fill = head_fill
            c.alignment = Alignment(horizontal="center")
        for r in sub:
            sheet.append([r["tracking"], r["order_1688"], r["status_1688"],
                          r["amount_1688"], r["pdd_order"], r["pdd_status"],
                          r["note"]])
            for c in sheet[sheet.max_row]:
                c.fill = fills[key]
        sheet.freeze_panes = "A2"
        for i, w in enumerate([22, 22, 12, 10, 24, 22, 52], 1):
            sheet.column_dimensions[get_column_letter(i)].width = w

    ws2 = wb.create_sheet("说明")
    for row in [
        ["项", "说明"],
        ["匹配键", "发货物流运单号。1688 代发订单由供应商直发买家，两边运单号相同。"],
        ["⚠ 1688已退·PDD没退", "供应商把钱退给我们了，但拼多多没给买家退款。要么漏处理，"
                              "要么供应商单方面退款——两种都要人工确认。"],
        ["PDD已退·1688没退", "我们赔给买家了，但没向供应商要回来。VT 开头的运单多为自发货，"
                            "没有 1688 采购单，属于正常情况。"],
        ["覆盖范围", "只覆盖已入库的 1688 订单。1688「退款售后」页签目前无法自动枚举，"
                    "如需全量请先导出 1688 订单表再导入。"],
    ]:
        ws2.append(row)
    ws2.column_dimensions["A"].width = 26
    ws2.column_dimensions["B"].width = 96

    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    from ..core.logging import log
    log(f"运单核对表已生成: {path}", "cross")
    return str(path)
