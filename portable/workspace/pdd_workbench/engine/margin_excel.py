"""导出毛利对账 Excel。"""
from __future__ import annotations

from datetime import datetime

from ..core import config
from . import margin


def write_excel(path=None) -> str:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    r = margin.run()
    path = path or (config.OUT / f"毛利对账_{datetime.now():%Y%m%d-%H%M}.xlsx")

    wb = Workbook()
    ws = wb.active
    ws.title = "汇总"
    head = PatternFill("solid", fgColor="4472C4")
    ws.append(["项", "数值"])
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = head
    ws.append(["可对账订单", r["matched"]])
    ws.append(["有采购价", r["with_cost"]])
    ws.append(["缺采购价", r["missing_cost"]])
    ws.append(["PDD 实收合计", round(r["pdd_net"], 2)])
    ws.append(["1688 成本合计", round(r["cost_1688"], 2)])
    ws.append(["毛差", round(r["gross"], 2)])
    ws.append(["毛利率", f"{(r['gross'] / r['pdd_net'] * 100):.1f}%" if r["pdd_net"] else "-"])
    ws.append(["说明", "未含营销费用（推广消耗暂无数据源）"])
    ws.column_dimensions["A"].width = 18
    ws.column_dimensions["B"].width = 44

    sh = wb.create_sheet("明细")
    cols = ["PDD订单号", "1688单号", "商品", "PDD实收", "1688成本", "毛利", "订单状态"]
    sh.append(cols)
    for c in sh[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = head
        c.alignment = Alignment(horizontal="center")
    for x in r["rows"]:
        sh.append([x["pdd_order_no"], x["order_1688"], x["goods"],
                   x["pdd_net"], x["cost_1688"], x["gross"], x["as_status"]])
        if (x["gross"] or 0) < 0:
            for c in sh[sh.max_row]:
                c.fill = PatternFill("solid", fgColor="F8CBAD")
    sh.freeze_panes = "A2"
    for i, w in enumerate([24, 22, 32, 11, 11, 11, 18], 1):
        sh.column_dimensions[get_column_letter(i)].width = w

    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    return str(path)
