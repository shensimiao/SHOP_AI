# -*- coding: utf-8 -*-
"""核对袜铺退款订单与 1688 订单的映射关系，输出 Excel。"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

BASE = Path(__file__).resolve().parent.parent
WB_DATA = Path(r"C:\Users\z1137\Documents\deepseek-harness\default-workspace\pdd_workbench\data")
OUT = BASE / "output" / "袜铺_1688退款映射核对.xlsx"
sys.path.insert(0, r"C:\Users\z1137\Documents\deepseek-harness\default-workspace")
try:
    from pdd_workbench.engine.s1688_export_import import load_export
except Exception:  # noqa: BLE001
    load_export = None

aftersales = json.loads((BASE / "data" / "aftersales.json").read_text(encoding="utf-8"))["items"]
match = json.loads((WB_DATA / "1688_match.json").read_text(encoding="utf-8"))
status = json.loads((WB_DATA / "1688_status.json").read_text(encoding="utf-8"))
by_tracking = {}
for oid, s in status.items():
    tr = (s.get("tracking") or "").strip()
    if tr:
        by_tracking[tr] = {"order_id": oid, **s}

by_downstream = {}
if load_export:
    exports = sorted((WB_DATA / "import").glob("1688_orders_*.xlsx"), key=lambda p: p.stat().st_mtime)
    if exports:
        try:
            by_order, _ = load_export(exports[-1])
            for oid, d in by_order.items():
                down = re.sub(r"\D", "", str(d.get("downstream") or ""))
                if down:
                    by_downstream[down] = oid
        except Exception:  # noqa: BLE001
            by_downstream = {}

rows = []
for a in aftersales.values():
    if a.get("shop_name") and "袜铺" not in a["shop_name"]:
        continue
    as_no = a.get("aftersale_id") or ""
    m = match.get(as_no)
    source = ""
    if m:
        source = "售后单直匹配"
        oid = m.get("order_id")
    else:
        tr = (a.get("tracking_no") or "").strip()
        hit = by_tracking.get(tr) if tr else None
        down = re.sub(r"\D", "", str(a.get("order_sn") or ""))
        oid_down = by_downstream.get(down) if down else None
        if hit:
            source = "运单号匹配"
            oid = hit["order_id"]
            m = hit
        elif oid_down:
            source = "下游订单号匹配"
            oid = oid_down
            m = {}
        else:
            source = "未映射"
            oid = ""
            m = {}
    s = status.get(oid, {}) if oid else {}
    pdd_amt = float(a.get("refund_amount") or 0)
    amt = float((s.get("amount") or (m or {}).get("amount") or 0))
    diff = round(pdd_amt - amt, 2) if oid else ""
    pdd_status = a.get("status_text") or ""
    s1688 = s.get("status") or (m or {}).get("status") or ""
    if not oid:
        concl = "未映射"
    else:
        concl = "已映射"
    rows.append({
        "as_no": as_no, "order_sn": a.get("order_sn") or "", "shop": a.get("shop_name") or "",
        "goods": (a.get("goods_title") or "")[:60], "pdd_amt": pdd_amt, "pdd_status": pdd_status,
        "created": a.get("created_at") or a.get("first_seen") or "",
        "oid": oid, "amt": amt, "s1688": s1688, "source": source,
        "diff": diff, "concl": concl,
    })

order = {"未映射": 0, "已映射": 1}
rows.sort(key=lambda x: (order.get(x["concl"], 9), x["created"]))

wb = Workbook()
ws = wb.active
ws.title = "退款映射核对"
headers = ["PDD售后单号", "PDD订单号", "店铺", "商品", "PDD退款", "PDD状态", "申请时间",
           "1688订单号", "1688金额", "1688状态", "映射方式", "金额差异", "核对结论"]
ws.append(headers)
for r in rows:
    ws.append([r["as_no"], r["order_sn"], r["shop"], r["goods"], r["pdd_amt"], r["pdd_status"],
               r["created"], r["oid"], r["amt"], r["s1688"], r["source"], r["diff"], r["concl"]])

fill = PatternFill("solid", fgColor="2F5BFF")
for c in range(1, len(headers) + 1):
    cell = ws.cell(row=1, column=c)
    cell.fill = fill
    cell.font = Font(color="FFFFFF", bold=True, name="微软雅黑", size=10)
colors = {"未映射": "FFF2CC", "金额差异": "FCE4D6", "1688未退成功": "F8CBAD", "状态待确认": "DDEBF7", "一致": "E2EFDA"}
for i, r in enumerate(rows, start=2):
    for c in range(1, len(headers) + 1):
        cell = ws.cell(row=i, column=c)
        cell.font = Font(name="微软雅黑", size=9)
        cell.alignment = Alignment(vertical="center", wrap_text=c in (4,))
    ws.cell(row=i, column=13).fill = PatternFill("solid", fgColor=colors.get(r["concl"], "FFFFFF"))
widths = [26, 22, 14, 34, 10, 16, 18, 22, 10, 14, 14, 10, 14]
for i, w in enumerate(widths, 1):
    ws.column_dimensions[get_column_letter(i)].width = w
ws.freeze_panes = "A2"

ws2 = wb.create_sheet("汇总")
ws2.append(["核对结论", "单数", "金额合计"])
for k in ("未映射", "已映射"):
    sub = [r for r in rows if r["concl"] == k]
    ws2.append([k, len(sub), round(sum(r["pdd_amt"] for r in sub), 2)])
ws2.append(["合计", len(rows), round(sum(r["pdd_amt"] for r in rows), 2)])
for c in range(1, 4):
    ws2.cell(row=1, column=c).fill = fill
    ws2.cell(row=1, column=c).font = Font(color="FFFFFF", bold=True, name="微软雅黑", size=10)
ws2.column_dimensions["A"].width = 18
ws2.column_dimensions["B"].width = 10
ws2.column_dimensions["C"].width = 14

OUT.parent.mkdir(parents=True, exist_ok=True)
wb.save(OUT)

summary = {}
for r in rows:
    summary[r["concl"]] = summary.get(r["concl"], 0) + 1
print(json.dumps({"rows": len(rows), "summary": summary, "out": str(OUT)}, ensure_ascii=False))
