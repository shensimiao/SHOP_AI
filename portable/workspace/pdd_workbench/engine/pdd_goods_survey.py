"""批量巡检在售商品的属性填写情况（只读）。

打开每个在售商品的编辑页，读出属性区各字段的值与空/禁用状态，
产出 CSV + JSON，供人工按清单补全（自动化点不开自定义下拉）。

用法：py -m pdd_workbench.engine.pdd_goods_survey --limit 5
"""
from __future__ import annotations

import csv
import json
import sys
import time
from pathlib import Path

from ..core import config
from ..core import cdp as C

PORT = 9600          # 复用已登录的浏览器会话
LABELS = ["品牌", "重要面料俗称", "材质", "成分含量", "是否加绒", "腰型",
          "流行元素", "裤长", "上市时节", "功能", "商品货号"]

EXTRACT = """
(() => {
  const labels = %s;
  const rows = [];
  labels.forEach(w => {
    let lab = null;
    document.querySelectorAll('label,span,div').forEach(e => {
      if (lab) return;
      const t = (e.textContent || '').trim();
      if (t !== w && t !== '*' + w && t !== '重要' + w) return;
      const r = e.getBoundingClientRect();
      if (r.width && r.height && r.height < 60) lab = {x: r.x, y: r.y, h: r.height};
    });
    if (!lab) { rows.push([w, null, null, null]); return; }
    let best = null;
    document.querySelectorAll('input').forEach(i => {
      const r = i.getBoundingClientRect();
      if (!r.width) return;
      if (Math.abs(r.y + r.height / 2 - (lab.y + lab.h / 2)) > 26) return;
      if (r.x <= lab.x) return;
      const dx = r.x - lab.x;
      if (!best || dx < best.dx) best = {dx: dx, v: i.value || '', dis: !!i.disabled};
    });
    rows.push([w, best ? best.v : null, best ? best.dis : null, null]);
  });
  return JSON.stringify(rows);
})()
"""

TITLE = """
(() => { const i = Array.from(document.querySelectorAll('input'))
    .find(e => (e.placeholder || '').includes('商品标题组成'));
  return i ? i.value : ''; })()
"""


def pages():
    return [t for t in C.list_targets(PORT)
            if t.get("type") == "page" and "mms.pinduoduo.com" in (t.get("url") or "")]


def list_page():
    for t in pages():
        if "goods_list" in (t.get("url") or ""):
            return C.connect_target(PORT, t["id"])
    return None


def edit_page():
    for t in pages():
        if "goods_add" in (t.get("url") or ""):
            return C.connect_target(PORT, t["id"]), t
    return None, None


def main(limit: int | None = None) -> None:
    lp = list_page()
    if not lp:
        print("没有商品列表页，先在 9600 端口打开 goods_list")
        return
    rows = json.loads(lp.evaluate("""
    (() => { const out = []; document.querySelectorAll('tr').forEach(tr => {
        const a = Array.from(tr.querySelectorAll('a,span,div,button'))
          .find(e => (e.textContent || '').trim() === '编辑');
        const m = (tr.innerText || '').match(/ID:\\s*(\\d+)/);
        if (a && m) out.push({goods_id: m[1]}); });
      return JSON.stringify(out); })()
    """) or "[]")
    print("待巡检商品:", len(rows))
    if limit:
        rows = rows[:limit]

    out_rows = []
    for i, r in enumerate(rows, 1):
        gid = r["goods_id"]
        url = f"https://mms.pinduoduo.com/goods/goods_add/index?goods_id={gid}&type=edit"
        lp.goto(url, wait="domcontentloaded", timeout=60)
        time.sleep(5)
        lp.wait_ready(25)
        lp.evaluate("new Promise(r=>setTimeout(r,3500))")
        try:
            title = lp.evaluate(TITLE) or ""
            attrs = json.loads(lp.evaluate(EXTRACT % json.dumps(LABELS)) or "[]")
        except Exception as e:  # noqa: BLE001
            print(f"[{i}] {gid} 读取失败: {e}")
            continue
        empty = [a[0] for a in attrs if not a[1]]
        disabled = [a[0] for a in attrs if a[2]]
        out_rows.append({"goods_id": gid, "title": title,
                         "values": {a[0]: a[1] for a in attrs},
                         "empty": empty, "disabled": disabled})
        print(f"[{i}/{len(rows)}] {gid} 空:{len(empty)} 禁用:{len(disabled)} {title[:22]}")

    out = Path(config.DATA) / f"goods_attr_survey_{time.strftime('%Y%m%d-%H%M')}.json"
    out.write_text(json.dumps(out_rows, ensure_ascii=False, indent=1), encoding="utf-8")
    csv_path = out.with_suffix(".csv")
    with csv_path.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["商品ID", "标题"] + LABELS + ["空字段", "禁用字段"])
        for r in out_rows:
            w.writerow([r["goods_id"], r["title"]]
                       + [r["values"].get(k, "") for k in LABELS]
                       + ["/".join(r["empty"]), "/".join(r["disabled"])])
    print("JSON:", out)
    print("CSV:", csv_path)


if __name__ == "__main__":
    n = None
    if "--limit" in sys.argv:
        n = int(sys.argv[sys.argv.index("--limit") + 1])
    main(limit=n)
