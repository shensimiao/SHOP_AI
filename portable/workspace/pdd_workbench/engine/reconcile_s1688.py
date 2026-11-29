"""一条命令跑完 1688 对账：导出 → 下载 → 导入 → 对账 → 出表 → 推微信。"""
from __future__ import annotations

import json
import time

from ..core.logging import log, warn
from . import erp_full_report, s1688_export, s1688_export_import


def _summary_text(rep: dict) -> str:
    s = rep.get("summary") or {}
    get = lambda k: s.get(k) or {"n": 0, "amount": 0}
    a, b, c = get("ERP已退_1688未退"), get("两边都没退"), get("无1688单号")
    d, e = get("两边都退"), get("有单号但无1688状态")
    return (
        f"【1688对账 {time.strftime('%m-%d %H:%M')}】\n"
        f"ERP 售后 {rep.get('rows', 0)} 单\n"
        f"· 1688 没退：{a['n']} 单 ¥{a['amount']}\n"
        f"· 两边都没退（在途）：{b['n']} 单 ¥{b['amount']}\n"
        f"· 已闭环：{d['n']} 单 ¥{d['amount']}\n"
        f"· 对不清（无1688单号）：{c['n']} 单 ¥{c['amount']}\n"
        f"· 有单号无状态：{e['n']} 单\n"
        f"明细：{rep.get('excel', '')}"
    )


def run(notify: bool = True, wait_minutes: float = 9.0) -> dict:
    steps = []
    t0 = time.time()

    exp = s1688_export.run(wait_minutes=wait_minutes)
    steps.append({"step": "1688导出", **exp})
    if not exp.get("ok"):
        return {"ok": False, "steps": steps, "stopped_at": "1688导出"}

    imp = s1688_export_import.import_export(exp["path"])
    steps.append({"step": "导入1688", **imp})

    rep = erp_full_report.main()
    steps.append({"step": "对账出表", "ok": True, "excel": rep.get("excel"),
                  "rows": rep.get("rows")})

    text = _summary_text(rep)
    if notify:
        try:
            from ..wechat import channel
            r = channel.send(text)
            steps.append({"step": "推送微信", "ok": bool(r.get("ok")),
                          "sent": bool(r.get("sent"))})
        except Exception as e:  # noqa: BLE001
            warn(f"推微信失败: {e}", "reconcile")
            steps.append({"step": "推送微信", "ok": False, "error": str(e)})

    return {"ok": True, "elapsed_sec": round(time.time() - t0, 1),
            "steps": steps, "summary": rep.get("summary"),
            "excel": rep.get("excel"), "message": text}


if __name__ == "__main__":
    import sys

    print(json.dumps(run(notify="--no-notify" not in sys.argv),
                     ensure_ascii=False, indent=1))
