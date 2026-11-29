"""售后缺口核对：PDD 售后单 → 1688 需要补做什么。

业务场景：
  拼多多给买家退款了，但 1688 上对应的采购单还没发起同款售后，
  这部分钱要自己承担。本模块把「该去 1688 操作什么」列清楚：

  分类：
    A 退货退款-有退回物流   → 可直接在 1688 发起退货退款，附退回单号
    B 退货退款-缺退回物流   → 先向买家索要退货单号
    C 仅退款               → 未发货退款/仅退款，去 1688 发起仅退款
    D 已闭环               → 1688 侧已有退款记录

  与 1688 的对应关系靠人工确认（1688 不索引拼多多订单号），
  因此输出的是「待办清单 + 确认列」，不是自动结论。
"""
from __future__ import annotations

import re
from datetime import datetime

from ..core import db
from ..core.logging import log

# OCR 会把「编辑」按钮一起读进来
_NOISE = re.compile(r"(编辑|复制|查看详情|收起|展开)\s*$")


def clean_express(v: str | None) -> str:
    """清洗快递单号：去掉 OCR 带进来的「编辑」等按钮文字。

    只认「字母前缀 + 8 位以上数字」的形态；认不出就返回空，
    不要把「收货仓库」这种界面文案当成单号。
    """
    if not v:
        return ""
    s = str(v).strip()
    m = re.search(r"([A-Za-z]{0,4}\d{8,})", s)
    return m.group(1) if m else ""


def classify(row: dict) -> str:
    """四类：

    A 退货退款·有退回物流·未完结  → 可直接去 1688 发起退货退款
    B 退货退款·缺退回物流·未完结  → 等买家寄回
    C 仅退款 / 未发货退款          → 去 1688 发起仅退款（不受完结状态影响）
    D 退货退款·已完结              → 不用再动

    注意 C 优先于完结判断：仅退款订单即使 PDD 已退成功，
    仍要确认 1688 那边有没有同步退，否则这笔钱是自己承担的。
    """
    typ = row.get("as_type") or ""
    status = row.get("as_status") or ""
    ret = clean_express(row.get("return_express"))

    if typ in ("退款", "未发货退款"):
        return "C"

    if any(k in status for k in ("退款成功", "已关闭", "已撤销", "已拒绝")):
        return "D"

    if ret:
        return "A"
    return "B"


def build() -> dict:
    rows = db.rows("SELECT * FROM pdd_aftersale ORDER BY refund_amount DESC")
    groups: dict[str, list[dict]] = {"A": [], "B": [], "C": [], "D": []}

    for r in rows:
        g = classify(r)
        groups[g].append({
            "aftersale_no": r.get("aftersale_no"),
            "sys_order_no": r.get("sys_order_no"),
            "pdd_order_no": r.get("pdd_order_no"),
            "refund": float(r.get("refund_amount") or 0),
            "paid": float(r.get("paid_amount") or 0),
            "as_type": r.get("as_type"),
            "as_status": r.get("as_status"),
            "goods_status": r.get("goods_status"),
            "sku": r.get("sku") or "",
            "return_express": clean_express(r.get("return_express")),
            "ship_express": clean_express(r.get("ship_express")),
            "action_1688": _action_text(g, r),
            "group": g,
        })

    total_pending = sum(x["refund"] for x in groups["A"] + groups["B"])
    summary = {
        "total": len(rows),
        "A_n": len(groups["A"]), "A_amount": round(sum(x["refund"] for x in groups["A"]), 2),
        "B_n": len(groups["B"]), "B_amount": round(sum(x["refund"] for x in groups["B"]), 2),
        "C_n": len(groups["C"]), "C_amount": round(sum(x["refund"] for x in groups["C"]), 2),
        "D_n": len(groups["D"]), "D_amount": round(sum(x["refund"] for x in groups["D"]), 2),
        "waiting_1698": round(total_pending, 2),
    }
    log(f"缺口核对：A {summary['A_n']} / B {summary['B_n']} / "
        f"C {summary['C_n']} / D {summary['D_n']}", "gaps")
    return {"groups": groups, "summary": summary}


def _action_text(g: str, r: dict) -> str:
    if g == "A":
        return "去1688发起退货退款，退回单号=" + clean_express(r.get("return_express"))
    if g == "B":
        return "等待买家退货；拿到退货单号后去1688发起退货退款"
    if g == "C":
        typ = r.get("as_type") or ""
        st = r.get("as_status") or ""
        if "成功" in st:
            return f"PDD已{typ}成功，确认1688是否也已退；未退则去1688发起{typ}"
        return f"去1688发起{typ if typ == '未发货退款' else '仅退款'}"
    return "已完结，无需操作"


def write_excel(result: dict, path=None) -> str:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    from ..core import config as _cfg

    path = path or (_cfg.OUT / f"售后缺口核对_{datetime.now():%Y%m%d-%H%M}.xlsx")
    wb = Workbook()
    head_fill = PatternFill("solid", fgColor="4472C4")
    fills = {
        "A": PatternFill("solid", fgColor="FCE4D6"),
        "B": PatternFill("solid", fgColor="FFF2CC"),
        "C": PatternFill("solid", fgColor="DDEBF7"),
        "D": PatternFill("solid", fgColor="E2EFDA"),
    }

    def head(ws, headers, widths):
        ws.append(headers)
        for c in ws[1]:
            c.font = Font(bold=True, color="FFFFFF")
            c.fill = head_fill
            c.alignment = Alignment(horizontal="center", vertical="center")
        ws.freeze_panes = "A2"
        for i, w in enumerate(widths, 1):
            ws.column_dimensions[get_column_letter(i)].width = w

    def sheet(title, key):
        ws = wb.create_sheet(title)
        head(ws, ["售后单号", "系统订单号", "退款金额", "实收", "类型", "状态",
                  "货物状态", "退回快递单号", "发货快递", "1688 操作"],
             [24, 20, 10, 9, 11, 22, 13, 22, 20, 52])
        for x in result["groups"][key]:
            ws.append([x["aftersale_no"], x["sys_order_no"], x["refund"], x["paid"],
                       x["as_type"], x["as_status"], x["goods_status"],
                       x["return_express"], x["ship_express"], x["action_1688"]])
            for c in ws[ws.max_row]:
                c.fill = fills[key]
        return ws

    s = result["summary"]
    ws = wb.active
    ws.title = "汇总"
    ws.append(["分类", "含义", "单数", "退款金额"])
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = head_fill
    for k, label in [
        ("A", "退货退款·已有退回物流（可立即去1688操作）"),
        ("B", "退货退款·缺退回物流（等买家寄回）"),
        ("C", "仅退款 / 未发货退款（确认1688是否已退）"),
        ("D", "退货退款·已完结（无需操作）"),
    ]:
        ws.append([k, label, s[f"{k}_n"], s[f"{k}_amount"]])
    ws.append([])
    ws.append(["合计", f"PDD 售后单 {s['total']} 条", s["total"],
               round(s["A_amount"] + s["B_amount"] + s["C_amount"] + s["D_amount"], 2)])
    ws.append(["退货退款敞口", "A+B 合计", s["A_n"] + s["B_n"], s["waiting_1698"]])
    for col, w in (("A", 12), ("B", 46), ("C", 10), ("D", 12)):
        ws.column_dimensions[col].width = w

    sheet("A-有退回物流可操作", "A")
    sheet("B-缺退回物流", "B")
    sheet("C-仅退款待确认", "C")
    sheet("D-已完结", "D")

    ws2 = wb.create_sheet("说明")
    for row in [
        ["项", "说明"],
        ["数据来源", "拼多多官方 ERP 售后管理快照（49 条）"],
        ["分类口径", "A=退货退款且有退回快递单号；B=退货退款但还没退货单号；"
                     "C=仅退款/未发货退款（可能PDD已退，需确认1688）；D=退货退款已完结"],
        ["为什么不能自动匹配1688", "1688 不索引拼多多订单号（下游订单号搜索无结果），"
                                  "1688 订单列表也无法可靠翻页枚举；"
                                  "两边只能靠金额+日期+商品人工对应"],
        ["1688 侧现状", "退款售后标签下仅 4 笔退款中；待收货 149 笔"],
        ["建议", "A 类 8 条可直接拿着退回单号去 1688 发起退货退款；"
                 "B 类等买家寄回；C 类逐条确认 1688 是否已退"],
    ]:
        ws2.append(row)
    ws2.column_dimensions["A"].width = 22
    ws2.column_dimensions["B"].width = 100

    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    log(f"缺口核对表已生成: {path}", "gaps")
    return str(path)

