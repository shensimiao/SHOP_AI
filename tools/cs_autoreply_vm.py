# -*- coding: utf-8 -*-
"""VM 内自动回复执行器：读工作台会话 → 匹配话术库 → 生成/发送回复。

由宿主机通过 vmrun -interactive 调用，输出一行 JSON。
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

WS = Path(r"C:\shopai\workspace")
sys.path.insert(0, str(WS))

from pdd_workbench.engine import cs_client  # noqa: E402

CFG = WS / "data" / "自动回复配置.json"
SCRIPTS = WS / "data" / "话术库.json"
MAP = WS / "output" / "商品映射表.json"

BLOCKED_DEFAULT = ["refund", "return", "invoice"]


def load(p: Path, default):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return default


def main() -> int:
    dry = "--dry-run" in sys.argv
    cfg = load(CFG, {})
    scripts = load(SCRIPTS, {"intents": []})
    mapping = load(MAP, {"rows": []})

    data = cs_client.read() or {}
    msgs = data.get("messages") or []
    width = (data.get("window") or [1250, 727])[0]

    buyer = [m for m in msgs if isinstance(m, dict) and m.get("text") and m.get("x", 0) < width * 0.55]
    question = ""
    for m in reversed(buyer):
        t = (m.get("text") or "").strip()
        if not t or t.replace(":", "").replace("-", "").isdigit():
            continue
        question = t
        break

    intent = None
    for it in scripts.get("intents") or []:
        keys = it.get("match") or []
        if any(k in question for k in keys):
            intent = it
            break

    product = None
    rows = mapping.get("rows") or []
    for r in rows:
        title = (r.get("pdd_title") or "")[:6]
        if title and title in question:
            product = r
            break
    if product is None and rows:
        product = rows[0]

    reply = None
    if intent:
        reply = intent.get("reply") or ""
        fill = {
            "height": "155-170cm",
            "weight": "40-65kg",
            "title": (product or {}).get("pdd_title", ""),
            "price": (product or {}).get("offer_price", ""),
            "stock": (product or {}).get("offer_stock", ""),
            "shop": cfg.get("shops", [""])[0] if cfg.get("shops") else "",
        }
        for k, v in fill.items():
            reply = reply.replace("{" + k + "}", str(v))
        import re
        reply = re.sub(r"\{[a-zA-Z_]+\}", "", reply).strip()

    blocked = set(cfg.get("blockedIntents") or BLOCKED_DEFAULT)
    blocked_hit = bool(intent and intent.get("key") in blocked)

    result = {
        "question": question,
        "intent": (intent or {}).get("key"),
        "reply": reply,
        "blocked": blocked_hit,
        "dry_run": dry,
        "sent": False,
    }

    if not question:
        result["skip"] = "no-buyer-message"
    elif not reply:
        result["skip"] = "no-intent-match"
    elif blocked_hit:
        result["skip"] = "blocked-intent"
    elif dry or not cfg.get("enabled") or not cfg.get("autoSend"):
        result["skip"] = "dry-run-or-disabled"
    else:
        seen = cfg.setdefault("seen", {})
        shop_key = (cfg.get("shops") or ["default"])[0]
        if seen.get(shop_key) == question:
            result["skip"] = "duplicate"
        else:
            sent = cs_client.send(reply)
            result["sent"] = bool(sent)
            seen[shop_key] = question
            CFG.write_text(json.dumps(cfg, ensure_ascii=False, indent=1), encoding="utf-8")
            time.sleep(0.5)

    out = Path(r"C:\dsh_setup\autoreply.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
