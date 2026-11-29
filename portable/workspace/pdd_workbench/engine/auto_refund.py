"""小额自动同意退款：带多重硬门禁。

默认 **关闭**。开启后仍有 6 道闸门，任一不满足就只生成待办：

  1. config.auto_refund.enabled == True
  2. 金额 ≤ max_amount
  3. 售后类型 ∈ allowed_types
  4. 售后状态 ∉ forbidden_statuses，且未完结
  5. 当日累计金额 ≤ daily_cap_yuan 且 笔数 ≤ daily_cap_count
  6. 单号未在 actions 表里成功执行过（幂等，防重复退）

默认实现是「干跑」（dry_run=True），只记录将要做什么。
真正执行需要 --execute，且必须存在可用的执行通道（PDD 客户端提权桥）。
"""
from __future__ import annotations

import time

from ..core import config, db
from ..core.logging import log, warn


class Gate:
    """门禁判定结果。"""

    def __init__(self, ok: bool, reason: str = ""):
        self.ok = ok
        self.reason = reason

    def __bool__(self):
        return self.ok

    def __repr__(self):
        return f"Gate({self.ok}, {self.reason!r})"


def evaluate(row: dict, *, today_amount: float, today_count: int) -> Gate:
    cfg = config.get("auto_refund", default={}) or {}
    if not cfg.get("enabled"):
        return Gate(False, "自动同意未开启（config.auto_refund.enabled=false）")

    amount = float(row.get("refund_amount") or 0)
    if amount <= 0:
        return Gate(False, "退款金额为 0 或缺失")
    max_amt = float(cfg.get("max_amount") or 0)
    if amount > max_amt:
        return Gate(False, f"金额 {amount} > 上限 {max_amt}")

    typ = row.get("as_type") or ""
    if typ not in set(cfg.get("allowed_types") or []):
        return Gate(False, f"售后类型「{typ}」不在白名单")

    status = row.get("as_status") or ""
    if status in set(cfg.get("forbidden_statuses") or []):
        return Gate(False, f"状态「{status}」被禁止")
    if any(k in status for k in ("成功", "关闭", "撤销", "已拒绝")):
        return Gate(False, f"状态「{status}」已完结")

    cap_amt = float(cfg.get("daily_cap_yuan") or 0)
    if today_amount + amount > cap_amt:
        return Gate(False, f"触及当日金额上限（已 {today_amount:.2f} + "
                           f"{amount:.2f} > {cap_amt}）")
    cap_cnt = int(cfg.get("daily_cap_count") or 0)
    if today_count + 1 > cap_cnt:
        return Gate(False, f"触及当日笔数上限（{cap_cnt}）")

    no = row.get("aftersale_no")
    done = db.one("SELECT id FROM actions WHERE kind='auto_refund' "
                  "AND target=? AND result='ok'", (no,))
    if done:
        return Gate(False, "该单已自动处理过（幂等保护）")

    return Gate(True, "通过")


def plan(execute: bool = False, executor=None) -> dict:
    """扫描候选单，逐条过门禁；execute=True 时调用 executor 真正执行。

    executor(row) -> (ok: bool, detail: str)
    """
    rows = db.rows(
        "SELECT * FROM pdd_aftersale WHERE "
        "as_status NOT LIKE '%成功%' AND as_status NOT LIKE '%关闭%' "
        "AND as_status NOT LIKE '%撤销%' ORDER BY refund_amount ASC")

    today_amount, today_count = db.today_refund_total()
    approved, rejected = [], []

    for row in rows:
        g = evaluate(row, today_amount=today_amount, today_count=today_count)
        if not g:
            rejected.append({"row": row, "reason": g.reason})
            continue
        amount = float(row.get("refund_amount") or 0)
        if not execute:
            approved.append({"row": row, "reason": "通过（干跑，未执行）"})
            continue
        if executor is None:
            warn("需 --execute 但未提供执行通道（PDD 客户端/后台），改为干跑", "refund")
            approved.append({"row": row, "reason": "通过（无执行通道，未执行）"})
            continue
        try:
            ok, detail = executor(row)
        except Exception as e:  # noqa: BLE001
            ok, detail = False, f"执行异常: {e}"
        db.log_action("auto_refund", row.get("aftersale_no"), amount,
                      "ok" if ok else "fail", detail)
        if ok:
            approved.append({"row": row, "reason": f"已执行: {detail}"})
            today_amount += amount
            today_count += 1
        else:
            rejected.append({"row": row, "reason": f"执行失败: {detail}"})

    log(f"自动退款：通过 {len(approved)} / 拒绝 {len(rejected)}"
        f"（执行={execute}）", "refund")
    return {"approved": approved, "rejected": rejected,
            "today_amount": today_amount, "today_count": today_count,
            "executed": execute}
