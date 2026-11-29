"""店铺实时看板数据（网页版 mms 为准）：商品分组数量 / 红线价覆盖 / 映射表。

输出单行 JSON，供插件路由 /pdd-cs/board 使用。
"""
from __future__ import annotations

import json
import re
import sys
import time

from . import pdd_price
from ..core import cdp as C
from ..core import config

REQUEST_TIMEOUT = 15


def _goods_page(port: int = 9600):
    for t in C.list_targets(port):
        if t.get("type") == "page" and "goods_list" in (t.get("url") or ""):
            return C.connect_target(port, t["id"])
    return None


def counts(port: int = 9600) -> dict:
    """从商品列表页读各分组数量（不刷新页面，直接读 DOM）。"""
    p = _goods_page(port)
    if not p:
        return {"ok": False, "error": "没有打开商品列表页"}
    try:
        raw = p.evaluate("""JSON.stringify([...document.querySelectorAll('div,span,a,li')].map(e=>{
          const t=(e.textContent||'').trim();
          const m=t.match(/^(全部|在售中|已下架|已售罄|发布中|已驳回|草稿箱)\\s*[（(](\\d+)[）)]$/);
          return m && e.getBoundingClientRect().width>0 ? [m[1], Number(m[2])] : null;
        }).filter(Boolean))""")
    finally:
        p.close()
    out: dict[str, int] = {}
    for k, v in json.loads(raw or "[]"):
        out.setdefault(k, v)
    return {"ok": True, "counts": out}


def redline(port: int = 9600) -> dict:
    try:
        goods = pdd_price.list_goods(port)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": str(e)[:120]}
    total = len(goods)
    covered = sum(1 for g in goods if g.get("has_red_line_price"))
    return {"ok": True, "goods": total, "covered": covered}


def mapping() -> dict:
    path = config.OUT / "商品映射表.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {"ok": False, "error": "无映射表"}
    s = data.get("summary") or {}
    return {"ok": True, "total": s.get("total"), "mapped": s.get("mapped"),
            "avg_score": s.get("avg_score"), "at": s.get("at")}


def main() -> None:
    out = {"at": time.strftime("%Y-%m-%d %H:%M:%S")}
    try:
        c = counts()
        out["status"] = c
    except Exception as e:  # noqa: BLE001
        out["status"] = {"ok": False, "error": str(e)[:120]}
    try:
        out["redline"] = redline()
    except Exception as e:  # noqa: BLE001
        out["redline"] = {"ok": False, "error": str(e)[:120]}
    out["mapping"] = mapping()
    out["ok"] = True
    print(json.dumps(out, ensure_ascii=False))


if __name__ == "__main__":
    main()
