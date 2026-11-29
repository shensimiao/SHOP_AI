"""生成 1688 待退款清单：PDD 已退货退款、但 1688 侧还没退的单据。

数据源：
  · gaps.build() 的 A 组（退货退款·已有退回物流），口径与 cli gaps 一致
  · erp_aftersale 补 1688 订单号（按 aftersale_no 关联）

注意字段区别（踩过的坑）：
  · return_express = 买家退回给我们的单号 → 1688 申请时填这个
  · ship_express   = 我们从 PDD 发货给买家的单号 → 不是退货单号，别填错

输出：pdd_workbench/output/1688待退款清单.xlsx
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill

DB = Path("pdd_workbench/data/workbench.db")
OUT = Path("pdd_workbench/output/1688待退款清单.xlsx")


def _order_1688_map(numbers: list[str]) -> dict[str, str]:
    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row
    cur = con.cursor()
    out = {}
    for n in numbers:
        r = cur.execute("select order_1688 from erp_aftersale where aftersale_no=?", (n,)).fetchone()
        if r and r["order_1688"]:
            out[n] = r["order_1688"]
    con.close()
    return out


def collect() -> list[dict]:
    from . import gaps

    result = gaps.build()
    rows = (result.get("groups") or {}).get("A") or []
    omap = _order_1688_map([str(r.get("aftersale_no")) for r in rows])

    merged: dict[str, dict] = {}
    for r in rows:
        k = omap.get(str(r.get("aftersale_no")))
        if not k:
            continue
        amt = float(r.get("refund") or 0)
        if k in merged:
            m = merged[k]
            m["amount"] = round(m["amount"] + amt, 2)
            m["aftersale_no"] += " / " + str(r.get("aftersale_no"))
        else:
            merged[k] = {
                "order_1688": k,
                "amount": amt,
                "return_express": r.get("return_express") or "",
                "ship_express": r.get("ship_express") or "",
                "reason": r.get("as_status") or "",
                "aftersale_no": str(r.get("aftersale_no")),
                "pdd_order_no": r.get("pdd_order_no") or "",
                "goods_status": r.get("goods_status") or "",
                "sku": r.get("sku") or "",
            }
    return list(merged.values())


def reason_for_1688(pdd_reason: str) -> str:
    if "尺码" in pdd_reason:
        return "尺码不符"
    if "质量" in pdd_reason:
        return "质量问题"
    return "不想要了"


def build() -> dict:
    items = collect()
    if not items:
        return {"ok": False, "error": "没有待退款的 1688 订单"}

    wb = Workbook()
    ws = wb.active
    ws.title = "1688退款申请"
    hdr = ["序号", "1688订单号", "退款金额", "退货物流单号", "申请原因",
           "PDD售后单号", "PDD订单号", "货物状态", "发货单号(勿填)"]
    ws.append(hdr)
    for c in ws[1]:
        c.font = Font(bold=True)
        c.fill = PatternFill("solid", fgColor="DDEBF7")
        c.alignment = Alignment(horizontal="center")
    for i, it in enumerate(items, 1):
        ws.append([i, it["order_1688"], it["amount"], it["return_express"],
                   reason_for_1688(it["reason"]), it["aftersale_no"],
                   it["pdd_order_no"], it["goods_status"], it["ship_express"]])
    for col, w in zip("ABCDEFGHI", (6, 24, 11, 20, 12, 44, 26, 14, 20)):
        ws.column_dimensions[col].width = w
    ws.append([])
    ws.append(["合计", "", round(sum(i["amount"] for i in items), 2), "", "",
               f"共 {len(items)} 笔"])
    OUT.parent.mkdir(parents=True, exist_ok=True)
    wb.save(OUT)
    return {"ok": True, "count": len(items),
            "total": round(sum(i["amount"] for i in items), 2),
            "path": str(OUT), "items": items}


if __name__ == "__main__":
    import json

    print(json.dumps(build(), ensure_ascii=False))
