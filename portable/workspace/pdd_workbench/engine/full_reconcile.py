"""一键对账：登录 → 导出货款账单 → 导入 ERP → 读利润报表。

把四个已验证的步骤串起来，避免每次分步调用：
    1. login.check()      检查登录态，失效就扫码（二维码推微信）
    2. bill.export()      对账中心导出账单 → 解压 CSV
    3. bill_import.import_csv()   CSV 上传进 ERP → 等后台任务
    4. profit.open_report() + read()  读净利五项

任何一步失败就停在那一步并说明原因，不继续往下跑——
登录没过就别指望导出，导出没拿到文件就别去上传。

注意：不要和 engine/reconcile.py 混淆，那个是「售后单 ↔ 1688」的核对引擎，
这里是「账单 → ERP → 利润」的财务链路。
"""
from __future__ import annotations

import time

from ..core import config
from ..core.logging import log, warn

SUMMARY_FILE = config.DATA / "last_reconcile.json"


def run(days: int = 10, login_timeout: float = 300.0,
        notify: bool = True) -> dict:
    from . import bill, bill_import, login, profit

    steps: list[dict] = []

    # ---- 1. 登录态 ----
    try:
        st = login.check()
    except Exception as e:  # noqa: BLE001
        st = {"ok": False, "error": str(e)[:200]}
    if not st.get("ok"):
        log("登录失效，转去扫码", "reconcile")
        lr = login.qr_login(notify=True, timeout=login_timeout)
        steps.append({"step": "登录", "ok": bool(lr.get("ok")), **lr})
        if not lr.get("ok"):
            return _finish(steps, ok=False, stop="登录失败", notify=notify)
    else:
        steps.append({"step": "登录", "ok": True, "note": "已有登录态"})

    # ---- 2. 导出账单 ----
    ex = bill.export(days_back=days)
    steps.append({"step": "导出账单", "ok": bool(ex.get("ok")), **ex})
    if not ex.get("ok"):
        return _finish(steps, ok=False,
                       stop=f"导出失败：{ex.get('error')}", notify=notify)
    csv_path = ex["csv"]

    # ---- 3. 导入 ERP ----
    im = bill_import.import_csv(csv_path)
    steps.append({"step": "导入ERP", "ok": bool(im.get("ok")), **im})
    if not im.get("ok"):
        return _finish(steps, ok=False,
                       stop=f"导入失败：{im.get('error')}", notify=notify)

    # ---- 4. 读利润报表 ----
    time.sleep(3)
    opened = profit.open_report()
    pr = (profit.read(shot="reconcile-profit.png") if opened
          else {"ok": False, "error": "没能打开利润报表"})
    steps.append({"step": "读利润", "ok": bool(pr.get("ok")), **pr})

    return _finish(steps, ok=bool(pr.get("ok")), stop=None, notify=notify)


def _finish(steps: list[dict], ok: bool, stop: str | None,
            notify: bool) -> dict:
    values = next((s.get("values") for s in steps
                   if s.get("step") == "读利润" and s.get("values")), {})
    result = {"ok": ok, "steps": steps, "values": values, "stopped_at": stop}
    try:
        import json
        SUMMARY_FILE.write_text(
            json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    except OSError:
        pass

    if notify:
        try:
            from ..wechat import channel
            channel.send(_summary(result))
        except Exception as e:  # noqa: BLE001
            warn(f"对账结果推微信失败: {e}", "reconcile")
    return result


def _summary(r: dict) -> str:
    lines = ["【一键对账结果】"]
    for s in r["steps"]:
        mark = "✓" if s.get("ok") else "✗"
        extra = ""
        if s["step"] == "导出账单" and s.get("rows"):
            extra = f"（{s['rows']} 条明细）"
        elif s["step"] == "导入ERP" and s.get("task_status"):
            extra = f"（任务 {s['task_status']}）"
        lines.append(f"{mark} {s['step']}{extra}")
    v = r.get("values") or {}
    if v:
        lines.append("")
        lines.append("利润报表：")
        for k in ("退款金额", "收入", "成本", "费用", "利润"):
            if k in v:
                lines.append(f"  {k} {v[k]} 元")
    if r.get("stopped_at"):
        lines.append("")
        lines.append(f"停在：{r['stopped_at']}")
    return "\n".join(lines)
