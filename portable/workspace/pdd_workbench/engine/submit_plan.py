"""1688 退款申请提交清单（按 1688 实际状态决策）。

决策表（PDD 状态 × 1688 状态）：

| PDD 售后           | 1688 订单状态 | 结论                 |
|--------------------|---------------|----------------------|
| 任意               | 退款成功      | 已闭环，不用动       |
| 任意               | 退款中        | 1688 处理中，跟进    |
| 退货退款·有退回单号 | 待收货/交易成功 | **立即发起退货退款** |
| 退货退款·缺退回单号 | 待收货/交易成功 | 等买家寄回再提交     |
| 仅退款/未发货退款   | 待收货/交易成功 | **发起仅退款**       |
| 任意               | 未匹配到      | 人工确认（可能自发货）|

匹配依据是发货快递单号（见 engine/match.py）。
"""
from __future__ import annotations

import json
import re
from datetime import datetime

from ..core import config, db
from ..core.logging import log

COURIER = {
    "YT": "圆通速递", "JT": "极兔速递", "SF": "顺丰速运", "YD": "韵达快递",
    "ZTO": "中通快递", "STO": "申通快递", "JD": "京东物流", "DBL": "德邦快递",
    "EMS": "EMS",
}

REASON_RETURN = "商品质量问题（与买家协商一致退货退款）"
REASON_REFUND = "买家未收到货/协商一致退款"

# 优先级：1 立即 2 等退货 3 仅退款 4 跟进中 5 已闭环 6 待人工确认
P_META = {
    1: ("需发起退款", "立即提交退货退款"),
    2: ("等买家寄回", "拿到退回单号后再提交"),
    3: ("需发起仅退款", "确认1688未退后提交仅退款"),
    4: ("1688处理中", "跟进即可，勿重复提交"),
    5: ("已闭环", "1688 已退款成功"),
    6: ("待人工确认", "未匹配到1688单，可能自发货"),
}


def courier_of(tracking: str) -> str:
    if not tracking:
        return ""
    up = tracking.upper()
    for prefix in sorted(COURIER, key=len, reverse=True):
        if up.startswith(prefix):
            return COURIER[prefix]
    return "（数字单号，按实际快递选择）" if tracking.isdigit() else ""


def order_link(order_id: str) -> str:
    return ("https://air.1688.com/app/ctf-page/trade-order-list/buyer-order-list.html"
            f"?tradeStatus=waitbuyerreceive&page=1&pageSize=10&orderIds={order_id}")


def load_details() -> dict:
    f = config.DATA / "1688_match.json"
    if not f.exists():
        return {}
    try:
        return json.loads(f.read_text(encoding="utf-8")) or {}
    except (OSError, json.JSONDecodeError):
        return {}


def load_mapping() -> dict:
    """兼容旧的简版映射文件。"""
    f = config.DATA / "1688_map.json"
    if not f.exists():
        return {}
    try:
        return json.loads(f.read_text(encoding="utf-8")) or {}
    except (OSError, json.JSONDecodeError):
        return {}


def _decide(pdd_group: str, pdd_type: str, status1688: str,
            matched: bool) -> int:
    if not matched:
        return 6
    s = status1688 or ""
    if "退款成功" in s:
        return 5
    if "退款中" in s or "等待商家" in s:
        return 4
    # 1688 尚未退款
    if pdd_group == "A":
        return 1
    if pdd_group == "B":
        return 2
    if pdd_group == "C":
        return 3
    if pdd_group == "D":
        # PDD 售后已完结（钱已退给买家），1688 却还没退 —— 这就是净损失，
        # 必须去补申请，不能当作"无需处理"。
        return 1
    return 6


def build() -> dict:
    from .gaps import build as gaps_build, clean_express

    g = gaps_build()
    details = load_details()
    mapping = load_mapping()

    rows: list[dict] = []
    for key in "ABCD":
        for item in g["groups"][key]:
            no = item["aftersale_no"]
            det = details.get(no) or {}
            oid = det.get("order_id") or mapping.get(no) or ""
            s1688 = det.get("status") or ""
            matched = bool(oid)
            prio = _decide(key, item.get("as_type") or "", s1688, matched)

            track = clean_express(item["return_express"])
            kind = item.get("as_type") or ""
            if kind == "退货退款":
                kind_label = "退货退款" if track else "退货退款（待买家寄回）"
            else:
                kind_label = kind or "仅退款"

            rows.append({
                "priority": prio,
                "pdd_group": key,
                "kind": kind_label,
                "aftersale_no": no,
                "sys_order_no": item["sys_order_no"],
                "refund": item["refund"],
                "tracking": track,
                "courier": courier_of(track),
                "sku": item.get("sku") or "",
                "pdd_status": item.get("as_status") or "",
                "order_1688": oid,
                "status_1688": s1688,
                "amount_1688": det.get("amount"),
                "reason": REASON_RETURN if kind == "退货退款" else REASON_REFUND,
                "link": order_link(oid) if oid else "",
            })

    rows.sort(key=lambda r: (r["priority"], -r["refund"]))

    def agg(p):
        sub = [r for r in rows if r["priority"] == p]
        return len(sub), round(sum(r["refund"] for r in sub), 2)

    summary = {"total": len(rows),
               "total_amount": round(sum(r["refund"] for r in rows), 2)}
    for p in P_META:
        n, amt = agg(p)
        summary[f"p{p}_n"] = n
        summary[f"p{p}_amount"] = amt

    log(f"提交清单：立即 {summary['p1_n']} 条 ¥{summary['p1_amount']}；"
        f"等退货 {summary['p2_n']}；仅退款 {summary['p3_n']}；"
        f"跟进 {summary['p4_n']}；已闭环 {summary['p5_n']}；"
        f"待确认 {summary['p6_n']}", "submit")
    return {"rows": rows, "summary": summary}


def write_excel(plan: dict, path=None) -> str:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    path = path or (config.OUT / f"1688退款申请清单_{datetime.now():%Y%m%d-%H%M}.xlsx")
    wb = Workbook()
    head_fill = PatternFill("solid", fgColor="C2410C")
    fills = {
        1: PatternFill("solid", fgColor="FCE4D6"),
        2: PatternFill("solid", fgColor="FFF2CC"),
        3: PatternFill("solid", fgColor="DDEBF7"),
        4: PatternFill("solid", fgColor="EDEDED"),
        5: PatternFill("solid", fgColor="E2EFDA"),
        6: PatternFill("solid", fgColor="F8CBAD"),
    }
    HEADERS = ["优先级", "结论", "售后类型", "PDD售后单号", "系统订单号", "退款金额",
               "退回快递单号", "快递公司", "1688订单号", "1688状态", "1688金额",
               "PDD状态", "1688退款原因（建议）", "1688直达链接"]

    def sheet(title, sub_rows):
        ws = wb.create_sheet(title)
        ws.append(HEADERS)
        for c in ws[1]:
            c.font = Font(bold=True, color="FFFFFF")
            c.fill = head_fill
            c.alignment = Alignment(horizontal="center", vertical="center")
        for r in sub_rows:
            ws.append([r["priority"], P_META[r["priority"]][0], r["kind"],
                       r["aftersale_no"], r["sys_order_no"], r["refund"],
                       r["tracking"], r["courier"], r["order_1688"],
                       r["status_1688"], r["amount_1688"], r["pdd_status"],
                       r["reason"], r["link"]])
            for c in ws[ws.max_row]:
                c.fill = fills[r["priority"]]
        ws.freeze_panes = "A2"
        for i, w in enumerate([7, 14, 20, 24, 20, 10, 22, 20, 22, 12, 10, 22, 32, 44], 1):
            ws.column_dimensions[get_column_letter(i)].width = w
        return ws

    s = plan["summary"]
    rows = plan["rows"]

    ws = wb.active
    ws.title = "汇总"
    ws.append(["项", "结论", "单数", "退款金额"])
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = head_fill
    for p in sorted(P_META):
        label, action = P_META[p]
        ws.append([f"P{p}", label, s[f"p{p}_n"], s[f"p{p}_amount"]])
    ws.append([])
    ws.append(["合计", "", s["total"], s["total_amount"]])
    for col, w in (("A", 8), ("B", 16), ("C", 10), ("D", 12)):
        ws.column_dimensions[col].width = w

    sheet("① 立即发起退款", [r for r in rows if r["priority"] == 1])
    sheet("② 等买家寄回", [r for r in rows if r["priority"] == 2])
    sheet("③ 发起仅退款", [r for r in rows if r["priority"] == 3])
    sheet("④ 1688处理中", [r for r in rows if r["priority"] == 4])
    sheet("⑤ 已闭环", [r for r in rows if r["priority"] == 5])
    sheet("⑥ 待人工确认", [r for r in rows if r["priority"] == 6])

    ws2 = wb.create_sheet("操作说明")
    for row in [
        ["项", "说明"],
        ["匹配依据", "PDD 售后单的「发货快递」= 1688 的运单号。1688 列表支持 "
                     "&keywords=<运单号> 查询，命中即唯一订单。"],
        ["为什么 VT 开头的匹配不到", "VT 前缀的运单在 1688 查无此单，通常是自发货（仓库直发），"
                                    "没有对应的 1688 采购单，也就没有可退的钱。"],
        ["判断逻辑", "PDD 状态 × 1688 状态 决定动作；1688 已退款成功的直接归入已闭环。"],
        ["直达链接怎么用", "点开即精确过滤到那一单；再点「申请退款」。链接由 orderIds= 参数生成。"],
        ["注意", "两条 PDD 售后单可能指向同一个 1688 订单（一次采购分多单发），"
                 "这种情况只提交一次，不要重复退。"],
    ]:
        ws2.append(row)
    ws2.column_dimensions["A"].width = 26
    ws2.column_dimensions["B"].width = 104

    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    log(f"提交清单已生成: {path}", "submit")
    return str(path)
