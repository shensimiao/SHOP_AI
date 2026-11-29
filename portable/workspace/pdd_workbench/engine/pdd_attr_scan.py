"""扫描「快捷设置属性」页面：列出每件在售商品缺失的重要属性。

只读，不提交任何修改。

用法：
    py -m pdd_workbench.engine.pdd_attr_scan            # 扫描当前页
    py -m pdd_workbench.engine.pdd_attr_scan --all      # 逐页扫完（每页 20）
"""
from __future__ import annotations

import csv
import json
import sys
import time
from pathlib import Path

from ..core import config
from ..core import cdp as C

PORT = 9600
URL = "https://mms.pinduoduo.com/goods/goods_list/batch_set_property"

EXTRACT = """
(() => {
  const cards = [];
  document.querySelectorAll('div').forEach(el => {
    const txt = el.innerText || '';
    const m = txt.match(/ID:\\s*(\\d{10,})/);
    if (!m) return;
    // 只取卡片根节点：包含 ID 且包含至少一个“重要”
    if (!/重要/.test(txt)) return;
    if (el.querySelector('div') && txt.length > 400) return;
    cards.push({goods_id: m[1], text: txt});
  });
  // 去重
  const seen = {}, out = [];
  cards.forEach(c => { if (!seen[c.goods_id]) { seen[c.goods_id] = 1; out.push(c); } });
  return JSON.stringify(out.slice(0, 30));
})()
"""


def page():
    for t in C.list_targets(PORT):
        if "batch_set_property" in (t.get("url") or "") and t.get("type") == "page":
            return C.connect_target(PORT, t["id"])
    return None


def parse_card(text: str) -> dict:
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    title = lines[0] if lines else ""
    attrs = []
    cur = None
    for l in lines[1:]:
        if l.startswith("重要") or l.startswith("必填") or l.startswith("全部"):
            name = l.replace("重要", "").replace("必填", "").replace("全部", "").strip()
            cur = {"name": name, "value": ""}
            attrs.append(cur)
        elif cur is not None and not cur["value"] and l not in ("提交", "请选择"):
            cur["value"] = l
    return {"title": title, "attrs": attrs}


def main(scan_all: bool = False) -> None:
    p = page()
    if not p:
        print("没有快捷设置属性页面，请先打开:", URL)
        return
    p.evaluate("new Promise(r=>setTimeout(r,3000))")
    raw = json.loads(p.evaluate(EXTRACT) or "[]")
    rows = []
    for c in raw:
        info = parse_card(c["text"])
        missing = [a["name"] for a in info["attrs"] if not a["value"]]
        rows.append({"goods_id": c["goods_id"], "title": info["title"],
                     "missing": missing,
                     "attrs": {a["name"]: a["value"] for a in info["attrs"]}})
    print(f"本页商品 {len(rows)} 件")
    for r in rows[:10]:
        print(f"  {r['goods_id']} 缺{len(r['missing'])}项 {r['title'][:24]} → {r['missing']}")

    out = Path(config.DATA) / f"attr_missing_{time.strftime('%Y%m%d-%H%M')}.json"
    out.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    csv_path = out.with_suffix(".csv")
    with csv_path.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["商品ID", "标题", "缺失属性数", "缺失属性", "已有属性"])
        for r in rows:
            w.writerow([r["goods_id"], r["title"], len(r["missing"]),
                        "/".join(r["missing"]),
                        "; ".join(f"{k}={v}" for k, v in r["attrs"].items() if v)])
    print("JSON:", out)
    print("CSV:", csv_path)


if __name__ == "__main__":
    main("--all" in sys.argv)
