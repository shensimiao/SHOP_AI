"""用 1688 详情页参数生成 PDD 属性填报对照表。

输入：
  data/s1688_params.json        1688 参数（engine/s1688_detail.py 产出）
  data/goods_offer_map.json     PDD 商品ID → 1688 offer id
  data/attr_missing_all.json    每件商品缺失的属性
输出：
  data/attr_fill_from_1688.csv  商品ID / 名称 / 缺失属性 / 1688原值 / 建议PDD值 / 说明

用法：py -m pdd_workbench.engine.attr_map_1688
"""
from __future__ import annotations

import csv
import json
from pathlib import Path

DATA = Path("pdd_workbench/data")
OUT = DATA / "attr_fill_from_1688.csv"

# 面料：把 1688 的多种写法归一到 PDD 下拉可选值
FABRIC_RULES = [
    (("锦纶", "尼龙", "聚酰胺", "包芯丝"), "锦纶"),
    (("涤纶", "聚酯", "不倒绒", "针织布", "天鹅绒"), "涤纶（聚酯纤维）"),
    (("腈纶",), "腈纶"),
    (("粘纤", "粘胶", "优可丝", "莫代尔"), "粘纤"),
    (("氨纶",), "氨纶"),
    (("棉",), "棉"),
]


def norm_fabric(*vals: str) -> tuple[str, str]:
    for v in vals:
        if not v or v == "?":
            continue
        for keys, target in FABRIC_RULES:
            if any(k in v for k in keys):
                # 成分优先：成分里出现聚酯就别判成锦纶
                return target, v
    return "", "1688 未提供可识别面料"


def norm_thickness(v: str) -> tuple[str, str]:
    if not v:
        return "", "1688 未提供"
    if "超薄" in v:
        return "超薄", v
    if "加厚" in v or "超厚" in v:
        return "加厚", v
    if "厚" in v:
        return "厚", v
    if "薄" in v:
        return "薄", v
    if "中" in v:
        return "常规", v
    return "", v


def norm_height(p: dict) -> tuple[str, str]:
    pool = " ".join(str(p.get(k, "")) for k in ("裤型", "款式", "筒高", "名称"))
    if any(k in pool for k in ("连裤", "连袜", "紧身", "一体")):
        return "连裤", pool.strip()[:20]
    if any(k in pool for k in ("过膝", "长筒", "高筒")):
        return "长筒", pool.strip()[:20]
    return "", "1688 未提供裤型"


def norm_season(v: str) -> tuple[str, str]:
    if not v:
        return "", "1688 未提供"
    if "冬" in v:
        return "2025年冬季", f"1688={v}（PDD 仅到 2025 年）"
    if "秋" in v:
        return "2025年秋季", f"1688={v}"
    if "春" in v:
        return "2025年春季", f"1688={v}"
    if "夏" in v:
        return "2025年夏季", f"1688={v}"
    return "", v


def norm_style(p: dict) -> tuple[str, str]:
    pool = " ".join(str(p.get(k, "")) for k in ("图案", "流行元素", "服装款式细节"))
    if "蕾丝" in pool:
        return "蕾丝", pool.strip()[:20]
    if "提花" in pool or "条纹" in pool or "豹纹" in pool:
        return "提花", pool.strip()[:20]
    if "纯色" in pool:
        return "纯色", pool.strip()[:20]
    return "", pool.strip()[:20] or "1688 未提供"


def norm_crotch(p: dict) -> tuple[str, str]:
    pool = " ".join(str(v) for v in p.values())
    if "开裆" in pool:
        return "开裆", "1688 颜色/款式含开裆"
    if "免脱" in pool or "T裆" in pool or "t裆" in pool:
        return "T裆", "1688 含免脱/T裆"
    return "普通裆", "1688 未见开裆描述"


def main() -> None:
    params = json.loads((DATA / "s1688_params.json").read_text(encoding="utf-8"))
    gmap = json.loads((DATA / "goods_offer_map.json").read_text(encoding="utf-8"))
    missing = json.loads((DATA / "attr_missing_all.json").read_text(encoding="utf-8"))

    seen, uniq = set(), []
    for r in missing:
        if r["goods_id"] in seen:
            continue
        seen.add(r["goods_id"])
        uniq.append(r)

    rows = []
    for r in uniq:
        gid = r["goods_id"]
        oid = gmap.get(gid, "")
        p = (params.get(oid) or {}).get("params", {})
        for attr in r["missing"]:
            raw, sug, note = "", "", ""
            if attr == "面料俗称":
                sug, note = norm_fabric(str(p.get("主面料成分", "")),
                                        str(p.get("面料名称", "")))
                raw = f"{p.get('主面料成分','')}/{p.get('面料名称','')}"
            elif attr == "厚薄":
                sug, note = norm_thickness(str(p.get("厚薄", "")))
                raw = str(p.get("厚薄", ""))
            elif attr in ("筒高",):
                sug, note = norm_height(p)
                raw = str(p.get("裤型", "") or p.get("款式", ""))
            elif attr == "上市时节":
                sug, note = norm_season(str(p.get("上市年份/季节", "")))
                raw = str(p.get("上市年份/季节", ""))
            elif attr == "适用性别":
                sug, note = "女", "1688 参数/本店均为女款"
                raw = str(p.get("适用性别", ""))
            elif attr == "服装款式细节":
                sug, note = norm_style(p)
                raw = f"{p.get('图案','')}/{p.get('流行元素','')}"
            elif attr in ("裆位款式",):
                sug, note = norm_crotch(p)
                raw = str(p.get("是否一体裤", ""))
            elif attr == "层数":
                sug, note = "单层", "常规丝袜单层"
            elif attr == "腰型":
                sug, note = "高腰", "1688/标题为高腰款"
            elif attr == "裤长":
                sug, note = "长裤", str(p.get("裤长", ""))
                raw = str(p.get("裤长", ""))
            elif attr == "材质":
                sug, note = norm_fabric(str(p.get("主面料成分", "")))
                raw = str(p.get("主面料成分", ""))
            elif attr == "针数":
                sug, note = "", "1688 无针数参数，需按生产实际填"
            else:
                note = "无映射规则"
            rows.append([gid, r["title"], attr, raw.strip("/"), sug, note])

    with OUT.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["商品ID", "商品名称", "缺失属性", "1688原值", "建议PDD值", "说明"])
        w.writerows(rows)
    filled = sum(1 for r in rows if r[4])
    print(f"行数 {len(rows)}，其中有建议值 {filled} 行")
    print("输出:", OUT)
    for r in rows[:8]:
        print(r[2], "|", r[3][:24], "→", r[4], "|", r[5][:20])


if __name__ == "__main__":
    main()
