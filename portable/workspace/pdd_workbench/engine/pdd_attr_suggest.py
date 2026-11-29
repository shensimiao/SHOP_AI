"""根据商品标题为缺失属性生成建议值（只读，不写后台）。

输出 attr_missing_73_suggest.csv：商品ID / 名称 / 缺失项 / 建议值 / 依据，
供人工在「快捷设置属性」页面照填。

用法：py -m pdd_workbench.engine.pdd_attr_suggest
"""
from __future__ import annotations

import csv
import json
import re
from pathlib import Path

SRC = Path("pdd_workbench/data/attr_missing_all.json")
OUT = Path("pdd_workbench/data/attr_missing_73_suggest.csv")

# 规则：字段 -> (判定函数, 说明)
def _has(t: str, *kws: str) -> bool:
    return any(k in t for k in kws)


def suggest_fabric(title: str) -> tuple[str, str]:
    if _has(title, "打底裤", "鲨鱼裤", "芭比裤"):
        return "涤纶（聚酯纤维）", "1688 同款面料为涤纶（打底裤类）"
    return "锦纶", "丝袜/连裤袜主流为锦纶，需人工确认"


def suggest_thickness(title: str) -> tuple[str, str]:
    if _has(title, "加绒", "加厚", "秋冬", "保暖"):
        return "加厚", "标题含 加绒/加厚/秋冬"
    if _has(title, "超薄", "8D", "薄款", "极薄", "油亮", "油光"):
        return "薄款", "标题含 超薄/8D/薄款"
    return "常规", "标题无厚薄线索"


def suggest_height(title: str) -> tuple[str, str]:
    if _has(title, "连裤", "打底裤", "连裤袜", "九分"):
        return "连裤", "标题含 连裤/打底裤"
    if _has(title, "过膝", "长筒", "大腿"):
        return "长筒", "标题含 过膝/长筒"
    if _has(title, "短袜", "船袜", "中筒"):
        return "中筒", "标题含 短袜/中筒"
    return "连裤", "默认连裤，需人工确认"


def suggest_gender(_: str) -> tuple[str, str]:
    return "女", "本店商品均为女款"


def suggest_crotch(title: str) -> tuple[str, str]:
    if _has(title, "开裆"):
        return "开裆", "标题含 开裆"
    if _has(title, "免脱", "T裆", "t裆"):
        return "T裆", "标题含 免脱/T裆"
    return "普通裆", "标题无裆位线索"


def suggest_style(title: str) -> tuple[str, str]:
    if _has(title, "蕾丝", "花边"):
        return "蕾丝", "标题含 蕾丝/花边"
    if _has(title, "提花", "竖条", "条纹", "豹纹", "印花"):
        return "提花", "标题含 提花/条纹/豹纹"
    return "纯色", "标题无线索，默认纯色"


def suggest_layers(_: str) -> tuple[str, str]:
    return "单层", "常规丝袜为单层"


def suggest_needles(_: str) -> tuple[str, str]:
    return "", "针数需按实际生产参数填，无法从标题判断"


def suggest_waist(title: str) -> tuple[str, str]:
    if _has(title, "高腰"):
        return "高腰", "标题含 高腰"
    return "", "无法判断"


def suggest_length(title: str) -> tuple[str, str]:
    if _has(title, "九分"):
        return "九分裤", "标题含 九分"
    if _has(title, "打底裤", "长裤"):
        return "长裤", "打底裤默认长裤"
    return "", "无法判断"


def suggest_season(title: str) -> tuple[str, str]:
    if _has(title, "秋冬", "加绒", "加厚"):
        return "2025年冬季", "秋冬款"
    return "", "无法判断"


RULES = {
    "面料俗称": suggest_fabric,
    "厚薄": suggest_thickness,
    "筒高": suggest_height,
    "适用性别": suggest_gender,
    "裆位款式": suggest_crotch,
    "服装款式细节": suggest_style,
    "层数": suggest_layers,
    "针数": suggest_needles,
    "腰型": suggest_waist,
    "裤长": suggest_length,
    "上市时节": suggest_season,
}


def main() -> None:
    rows = json.loads(SRC.read_text(encoding="utf-8"))
    seen, uniq = set(), []
    for r in rows:
        if r["goods_id"] in seen:
            continue
        seen.add(r["goods_id"])
        uniq.append(r)

    out = []
    for r in uniq:
        title = r["title"]
        sug = {}
        for m in r["missing"]:
            fn = RULES.get(m)
            if fn:
                val, why = fn(title)
                sug[m] = (val, why)
            else:
                sug[m] = ("", "无规则")
        out.append({"goods_id": r["goods_id"], "title": title,
                    "missing": r["missing"], "suggest": sug})

    with OUT.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["商品ID", "商品名称", "缺失属性", "建议值", "依据 / 待确认"])
        for o in out:
            for m in o["missing"]:
                val, why = o["suggest"][m]
                w.writerow([o["goods_id"], o["title"], m, val, why])
    print("商品数:", len(out))
    print("输出:", OUT)
    for o in out[:5]:
        print(o["goods_id"], o["title"][:20],
              {m: o["suggest"][m][0] for m in o["missing"]})


if __name__ == "__main__":
    main()
