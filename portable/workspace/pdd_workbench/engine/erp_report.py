"""生成 1688 ↔ PDD(ERP) 对账报告。

输出：
  · 控制台摘要
  · pdd_workbench/output/1688对账_<ts>.xlsx
"""
from __future__ import annotations

import json
import time

from pdd_workbench.core import config, db
from pdd_workbench.engine import erp_check

REfundED = ("退款成功", "已退款", "退款完成")


def main() -> dict:
    db.init()
    rows = {r["aftersale_no"]: r for r in db.rows("SELECT * FROM erp_aftersale")}
    st = erp_check.load_1688_status()
    res = erp_check.run()

    detail = []
    for d in res["detail"]:
        r = rows.get(d["aftersale_no"]) or {}
        d = dict(d)
        d["refund"] = float(r.get("refund_amount") or 0)
        d["as_type"] = r.get("as_type") or ""
        d["tracking"] = r.get("tracking_no") or ""
        d["ship_time"] = r.get("ship_time") or ""
        detail.append(d)

    buckets: dict[str, list] = {}
    for d in detail:
        buckets.setdefault(d["bucket"], []).append(d)

    no_1688 = [r for r in rows.values() if not (r.get("order_1688") or "").strip()]

    summary = {}
    for k, v in buckets.items():
        summary[k] = {"n": len(v), "amount": round(sum(x["refund"] for x in v), 2)}
    summary["无1688单号"] = {"n": len(no_1688),
                          "amount": round(sum(float(r.get("refund_amount") or 0)
                                             for r in no_1688), 2)}

    ts = time.strftime("%Y%m%d-%H%M")
    out = config.OUT / f"1688对账_{ts}.xlsx"
    write_excel(out, buckets, no_1688, summary)

    payload = {"ok": True, "total": res["total"], "summary": summary,
               "excel": str(out), "generated_at": time.strftime("%Y-%m-%d %H:%M:%S")}
    print(json.dumps(payload, ensure_ascii=False, indent=1))
    return payload


def write_excel(path, buckets, no_1688, summary) -> None:
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill

    wb = Workbook()
    ws = wb.active
    ws.title = "汇总"
    ws.append(["分类", "条数", "申请退款金额"])
    bold = Font(bold=True)
    for c in ws[1]:
        c.font = bold
    order = ["ERP已退_1688未退", "1688已退_ERP未退", "两边都没退", "两边都退",
             "有1688单号但本地无状态", "无1688单号"]
    for k in order:
        v = summary.get(k) or {"n": 0, "amount": 0}
        ws.append([k, v["n"], v["amount"]])
    ws.column_dimensions["A"].width = 24
    ws.column_dimensions["B"].width = 10
    ws.column_dimensions["C"].width = 16

    heads = ["售后单号", "1688订单号", "运单号", "ERP状态", "1688状态",
             "售后类型", "退款金额", "发货时间"]
    red = PatternFill("solid", fgColor="FFF2CC")

    for key in order:
        data = buckets.get(key)
        if not data:
            continue
        name = key[:31]
        s = wb.create_sheet(name)
        s.append(heads)
        for c in s[1]:
            c.font = bold
        for d in data:
            s.append([d["aftersale_no"], d["order_1688"], d["tracking"],
                      d["erp_status"], d["status_1688"], d["as_type"],
                      d["refund"], d["ship_time"]])
        if key == "ERP已退_1688未退":
            for row in s.iter_rows(min_row=2):
                for c in row:
                    c.fill = red
        widths = [22, 21, 18, 20, 14, 10, 10, 20]
        for i, w in enumerate(widths, 1):
            s.column_dimensions[chr(64 + i)].width = w
        s.freeze_panes = "A2"

    s = wb.create_sheet("缺1688单号")
    s.append(["售后单号", "平台订单号", "卖家备注", "售后类型", "ERP状态",
              "退款金额", "运单号", "发货时间"])
    for c in s[1]:
        c.font = bold
    for r in sorted(no_1688, key=lambda x: -(float(x.get("refund_amount") or 0))):
        s.append([r["aftersale_no"], r["pdd_order_no"], r["seller_memo"],
                  r["as_type"], r["platform_status"],
                  float(r.get("refund_amount") or 0), r["tracking_no"],
                  r["ship_time"]])
    for i, w in enumerate([22, 22, 26, 10, 22, 10, 18, 20], 1):
        s.column_dimensions[chr(64 + i)].width = w

    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)


if __name__ == "__main__":
    main()
