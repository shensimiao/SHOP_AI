"""售后对账引擎：拼多多售后单 ↔ 1688 采购/退款单。

匹配策略（从强到弱）：
  1. 系统订单号 FH... 直接相等
  2. 平台订单号相等（去掉多余分隔符）
  3. 发货快递单号相等
  4. 同 SKU + 金额在容差内 + 时间在窗口内（弱匹配，需人工复核）

输出差异分类：
  已闭环        两边都有，金额一致
  金额不符      两边都有，退款金额差异超容差
  缺 1688 侧    拼多多退了，1688 没记录（可能自己承担）
  缺拼多多侧    1688 退了，拼多多没售后单（漏登）
  待处理       拼多多售后单还没完结
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Iterable

from ..core import config, db
from ..core.logging import log, warn

TOL = config.get("reconcile", "amount_tolerance", default=0.02)
PENDING_STATUS = set(config.get("reconcile", "pending_statuses",
                                default=["等待买家退货", "买家已退货，待商家处理"]))
PENDING_TYPES = set(config.get("reconcile", "pending_types",
                               default=["退款", "退货退款"]))


def _f(v, default=0.0) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _norm_order(s: str | None) -> str:
    if not s:
        return ""
    return "".join(ch for ch in str(s) if ch.isalnum())


def load_pdd_aftersale() -> list[dict]:
    return db.rows("SELECT * FROM pdd_aftersale")


def load_supp() -> list[dict]:
    return db.rows("SELECT * FROM supp_orders")


def match(pdd_rows: list[dict], supp_rows: list[dict]) -> dict:
    """返回 {"matched": [...], "pdd_only": [...], "supp_only": [...], "diff_amount": [...]}"""
    by_sys = {}
    by_order = {}
    by_track = {}
    for s in supp_rows:
        if s.get("order_id"):
            by_sys.setdefault(_norm_order(s["order_id"]), s)
        if s.get("tracking_no"):
            by_track[_norm_order(s["tracking_no"])] = s
        for k in ("buyer_nick", "title"):
            pass

    matched, pdd_only, supp_only, diff = [], [], [], []
    used_supp: set[str] = set()

    for a in pdd_rows:
        sys_no = _norm_order(a.get("sys_order_no"))
        hit = by_sys.get(sys_no)
        if not hit and a.get("pdd_order_no"):
            hit = by_order.get(_norm_order(a["pdd_order_no"]))
        if not hit and a.get("ship_express"):
            hit = by_track.get(_norm_order(a["ship_express"]))

        if hit:
            used_supp.add(hit["order_id"])
            refund = _f(a.get("refund_amount"))
            s_refund = _f(hit.get("refund_amount")) or _f(hit.get("amount"))
            delta = round(refund - s_refund, 2)
            rec = {"pdd": a, "supp": hit, "delta": delta}
            if abs(delta) > TOL:
                diff.append(rec)
                matched.append(rec)
            else:
                matched.append(rec)
        else:
            pdd_only.append(a)

    for s in supp_rows:
        if s["order_id"] not in used_supp:
            supp_only.append(s)

    return {"matched": matched, "pdd_only": pdd_only,
            "supp_only": supp_only, "diff_amount": diff}


def classify(row: dict) -> dict:
    """给每条拼多多售后单打上处理分类。"""
    status = row.get("as_status") or ""
    typ = row.get("as_type") or ""
    pending = (status in PENDING_STATUS) or (
        typ in PENDING_TYPES and "成功" not in status)
    return {
        "aftersale_no": row.get("aftersale_no"),
        "sys_order_no": row.get("sys_order_no"),
        "pdd_order_no": row.get("pdd_order_no"),
        "refund": _f(row.get("refund_amount")),
        "paid": _f(row.get("paid_amount")),
        "type": typ,
        "status": status,
        "goods": row.get("goods_status"),
        "sku": row.get("sku"),
        "ship": row.get("ship_express"),
        "return": row.get("return_express"),
        "pending": pending,
        "auto_candidate": is_auto_candidate(row),
    }


def is_auto_candidate(row: dict) -> bool:
    """是否落入「小额自动同意」的可执行范围（仅判定，不执行）。"""
    cfg_enabled = config.get("auto_refund", "enabled", default=False)
    if not cfg_enabled:
        return False
    amount = _f(row.get("refund_amount"))
    if amount <= 0 or amount > _f(config.get("auto_refund", "max_amount", default=10.0)):
        return False
    typ = row.get("as_type") or ""
    status = row.get("as_status") or ""
    if typ not in set(config.get("auto_refund", "allowed_types",
                                default=["退款", "未发货退款"])):
        return False
    if status in set(config.get("auto_refund", "forbidden_statuses",
                               default=["买家已退货，待商家处理", "退货退款"])):
        return False
    # 已退成功的不再处理
    if "成功" in status or "关闭" in status or "撤销" in status:
        return False
    return True


def run(window_days: int | None = None) -> dict:
    pdd_rows = load_pdd_aftersale()
    if not pdd_rows:
        warn("库里没有拼多多售后单，请先跑 `sync aftersale`", "reconcile")
        return {"total": 0, "matched": [], "pdd_only": [], "supp_only": [],
                "diff_amount": [], "summary": {}}

    if window_days:
        cutoff = (datetime.now() - timedelta(days=window_days)).strftime("%Y%m%d")
        pdd_rows = [r for r in pdd_rows
                    if (r.get("aftersale_no") or "")[2:8] >= cutoff[2:8]]

    supp_rows = load_supp()
    m = match(pdd_rows, supp_rows)

    classified = [classify(r) for r in pdd_rows]
    pending = [c for c in classified if c["pending"]]
    candidates = [c for c in classified if c["auto_candidate"]]

    by_key: dict[tuple, dict] = {}
    for c in classified:
        k = (c["type"], c["status"])
        d = by_key.setdefault(k, {"type": c["type"], "status": c["status"],
                                  "n": 0, "amount": 0.0})
        d["n"] += 1
        d["amount"] = round(d["amount"] + c["refund"], 2)

    summary = {
        "total": len(classified),
        "total_refund": round(sum(c["refund"] for c in classified), 2),
        "pending_n": len(pending),
        "pending_amount": round(sum(c["refund"] for c in pending), 2),
        "auto_candidates": len(candidates),
        "matched_n": len(m["matched"]),
        "diff_n": len(m["diff_amount"]),
        "pdd_only_n": len(m["pdd_only"]),
        "supp_only_n": len(m["supp_only"]),
        "groups": sorted(by_key.values(), key=lambda x: -x["n"]),
    }
    log(f"对账完成：{summary['total']} 单 / ¥{summary['total_refund']}，"
        f"待处理 {summary['pending_n']}，金额差异 {summary['diff_n']}", "reconcile")
    return {**m, "classified": classified, "pending": pending,
            "candidates": candidates, "summary": summary}


# ------------------------------------------------------------------ 报表

def write_excel(result: dict, path=None) -> str:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    from ..core import config as _cfg

    path = path or (_cfg.OUT / f"售后对账_{datetime.now():%Y%m%d-%H%M}.xlsx")
    wb = Workbook()
    head_font = Font(bold=True, color="FFFFFF")
    head_fill = PatternFill("solid", fgColor="4472C4")
    warn_fill = PatternFill("solid", fgColor="FFF2CC")
    bad_fill = PatternFill("solid", fgColor="F8CBAD")

    def sheet(title: str, headers: list[str], rows: list[list], widths=None):
        ws = wb.create_sheet(title)
        ws.append(headers)
        for c in ws[1]:
            c.font = head_font
            c.fill = head_fill
            c.alignment = Alignment(horizontal="center", vertical="center")
        for r in rows:
            ws.append(r)
        ws.freeze_panes = "A2"
        for i, h in enumerate(headers, 1):
            w = (widths or {}).get(h) or max(10, min(38, len(str(h)) * 2 + 8))
            ws.column_dimensions[get_column_letter(i)].width = w
        return ws

    s = result.get("summary") or {}

    ws = wb.active
    ws.title = "汇总"
    ws.append(["指标", "数值"])
    for c in ws[1]:
        c.font = head_font
        c.fill = head_fill
    for k, v in [
        ("售后单总数", s.get("total", 0)),
        ("退款金额合计", s.get("total_refund", 0)),
        ("待处理单数", s.get("pending_n", 0)),
        ("待处理金额", s.get("pending_amount", 0)),
        ("小额可自动同意", s.get("auto_candidates", 0)),
        ("已匹配1688", s.get("matched_n", 0)),
        ("金额差异条数", s.get("diff_n", 0)),
        ("仅拼多多有", s.get("pdd_only_n", 0)),
        ("仅1688有", s.get("supp_only_n", 0)),
    ]:
        ws.append([k, v])
    ws.column_dimensions["A"].width = 22
    ws.column_dimensions["B"].width = 16

    sheet("待处理明细",
          ["售后单号", "系统订单号", "退款金额", "实收", "类型", "状态",
           "货物状态", "SKU", "发货快递", "自动可执行"],
          [[c["aftersale_no"], c["sys_order_no"], c["refund"], c["paid"],
            c["type"], c["status"], c["goods"], c["sku"], c["ship"],
            "是" if c["auto_candidate"] else ""]
           for c in result.get("pending", [])])

    groups = s.get("groups") or []
    sheet("类型状态汇总", ["售后类型", "状态", "数量", "金额"],
          [[g["type"], g["status"], g["n"], g["amount"]] for g in groups])

    sheet("全部售后单",
          ["售后单号", "系统订单号", "平台订单号", "退款金额", "实收金额",
           "售后类型", "售后状态", "货物状态", "SKU", "发货快递", "退回快递"],
          [[c["aftersale_no"], c["sys_order_no"], c["pdd_order_no"], c["refund"],
            c["paid"], c["type"], c["status"], c["goods"], c["sku"],
            c["ship"], c["return"]] for c in result.get("classified", [])])

    diff = result.get("diff_amount") or []
    ws = sheet("金额差异", ["售后单号", "系统订单号", "拼多多退款", "1688退款", "差额"],
               [[r["pdd"].get("aftersale_no"), r["pdd"].get("sys_order_no"),
                 _f(r["pdd"].get("refund_amount")),
                 _f(r["supp"].get("refund_amount")) or _f(r["supp"].get("amount")),
                 r["delta"]] for r in diff])
    for row in ws.iter_rows(min_row=2):
        for c in row:
            c.fill = bad_fill

    ws = sheet("仅拼多多有", ["售后单号", "系统订单号", "退款金额", "状态"],
               [[r.get("aftersale_no"), r.get("sys_order_no"),
                 _f(r.get("refund_amount")), r.get("as_status")]
                for r in result.get("pdd_only", [])])
    for row in ws.iter_rows(min_row=2):
        for c in row:
            c.fill = warn_fill

    sheet("说明", ["项", "说明"], [
        ["数据来源", "拼多多售后单=官方ERP抓取；1688单=采购/退款记录"],
        ["匹配顺序", "系统订单号 FH → 平台订单号 → 快递单号"],
        ["金额容差", f"±{TOL} 元，超出记为金额差异"],
        ["待处理定义", "状态 ∈ " + "、".join(sorted(PENDING_STATUS))],
        ["自动同意", "默认关闭；开启后仅对 金额≤阈值 且 类型在白名单 的单据生效"],
        ["重要", "本表只是核对结果，任何退款动作都需人工确认或显式开启自动策略"],
    ], widths={"项": 16, "说明": 90})

    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    log(f"报表已生成: {path}", "reconcile")
    return str(path)
