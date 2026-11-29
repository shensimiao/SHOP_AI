"""从 1688 商品详情页抓取参数，用于补齐 PDD 商品属性。

复用已登录的 Edge（9600 端口），逐个打开 detail.1688.com/offer/{id}.html，
解析「参数」区（键值成对），输出 JSON。

用法：
    py -m pdd_workbench.engine.s1688_detail 765102670923 748578256367
    py -m pdd_workbench.engine.s1688_detail --from-csv pdd_workbench/data/attr_missing_73_suggest.csv
"""
from __future__ import annotations

import csv
import json
import sys
import time
import urllib.request
from pathlib import Path

from ..core import cdp as C

PORT = 9600
OUT = Path("pdd_workbench/data/s1688_params.json")

# 页面参数区里我们关心的键
KEYS = ["主面料成分", "主面料成分含量", "面料名称", "面料", "材质", "成分含量",
        "厚薄", "裤长", "裤型", "款式", "弹力", "功能", "图案", "流行元素",
        "上市年份/季节", "是否一体裤", "是否开裆", "裆位", "针数", "层数",
        "适用性别", "品牌", "货号", "颜色"]


def new_tab(url: str) -> str:
    req = urllib.request.Request(
        f"http://127.0.0.1:{PORT}/json/new?about:blank", method="PUT")
    t = json.loads(urllib.request.urlopen(req, timeout=15).read())
    return t["id"]


def close_tab(tid: str) -> None:
    try:
        urllib.request.urlopen(f"http://127.0.0.1:{PORT}/json/close/{tid}", timeout=5).read()
    except Exception:
        pass


DOM_PARAMS = """
(() => {
  const out = {};
  document.querySelectorAll('li').forEach(li => {
    const ps = li.querySelectorAll('p');
    if (ps.length !== 2) return;
    const k = (ps[0].textContent || '').trim();
    const v = (ps[1].textContent || '').trim();
    if (k && v && k.length < 20) out[k] = v;
  });
  document.querySelectorAll('tr').forEach(tr => {
    const td = tr.querySelectorAll('td');
    if (td.length !== 2) return;
    const k = (td[0].textContent || '').trim();
    const v = (td[1].textContent || '').trim();
    if (k && v && k.length < 20) out[k] = v;
  });
  return JSON.stringify(out);
})()
"""


def parse_params(text: str) -> dict:
    """兜底：从纯文本里解析键值（DOM 解析失败时用）。"""
    lines = [l.strip().replace("\t", "") for l in text.splitlines()]
    out = {}
    for i, line in enumerate(lines):
        key = line.rstrip(":")
        if key in KEYS and i + 1 < len(lines):
            val = lines[i + 1].strip()
            if val and val not in KEYS and len(val) < 60:
                out.setdefault(key, val)
    return out


def fetch(offer_id: str, reuse_tab: str | None = None) -> dict:
    tid = reuse_tab or new_tab("")
    p = C.connect_target(PORT, tid)
    try:
        p.goto(f"https://detail.1688.com/offer/{offer_id}.html",
               wait="domcontentloaded", timeout=60)
        time.sleep(7)
        p.wait_ready(30)
        p.evaluate("new Promise(r=>setTimeout(r,2500))")
        text = p.evaluate("(document.body.innerText||'')") or ""
        title = p.evaluate("document.title") or ""
        try:
            params = json.loads(p.evaluate(DOM_PARAMS) or "{}")
        except Exception:
            params = {}
        if not params:
            params = parse_params(text)
        return {"offer_id": offer_id, "title": title[:80],
                "params": params, "raw_len": len(text)}
    finally:
        if not reuse_tab:
            close_tab(tid)


def main(ids: list[str]) -> None:
    data = {}
    if OUT.exists():
        try:
            data = json.loads(OUT.read_text(encoding="utf-8"))
        except Exception:
            data = {}
    for i, oid in enumerate(ids, 1):
        if oid in data and data[oid].get("params"):
            print(f"[{i}/{len(ids)}] {oid} 已有缓存")
            continue
        try:
            r = fetch(oid)
            data[oid] = r
            pr = r["params"]
            print(f"[{i}/{len(ids)}] {oid} 参数{len(pr)}项 "
                  f"面料={pr.get('面料名称','?')} 成分={pr.get('主面料成分','?')}")
        except Exception as e:  # noqa: BLE001
            print(f"[{i}/{len(ids)}] {oid} 失败: {str(e)[:60]}")
        OUT.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    print("保存:", OUT, "共", len(data), "个 offer")


if __name__ == "__main__":
    args = sys.argv[1:]
    if "--from-csv" in args:
        path = args[args.index("--from-csv") + 1]
        ids = []
        with open(path, encoding="utf-8-sig") as f:
            for row in csv.DictReader(f):
                gid = row.get("商品ID") or ""
                ids.append(gid)
        print("CSV 商品ID 数:", len(ids))
    else:
        ids = [a for a in args if a.isdigit()]
    if not ids:
        print("没有 offer id")
    else:
        main(ids)
