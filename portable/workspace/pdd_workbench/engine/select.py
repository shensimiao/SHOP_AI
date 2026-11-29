"""选品引擎：1688 商品打分 + 与拼多多售价对比算毛利。

打分维度（0-100，权重可配）：
  sales    销量分     对数缩放，1 万件封顶
  repeat   复购 / 回头率
  quality  品质（SKU 充足度、主图、标题完整度）
  margin   毛利空间（需要知道拼多多售价；不知道时给中性分）
  freight  运费（越低越好，包邮最好）

结论：
  可做    毛利率 >= min_margin_rate
  薄利     15% <= 毛利率 < min_margin_rate
  放弃     毛利率 < 15%
"""
from __future__ import annotations

import json
import math
from datetime import datetime

from ..core import config, db
from ..core.logging import log, warn


def _f(v, d=0.0) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return d


def _pct(v) -> float:
    """'50%' -> 50.0"""
    if v is None:
        return 0.0
    s = str(v).replace("%", "").strip()
    try:
        return float(s)
    except ValueError:
        return 0.0


def sales_score(sold) -> float:
    sold = _f(sold, 0)
    if sold <= 0:
        return 0.0
    return min(100.0, 100.0 * math.log10(1 + sold) / math.log10(10001))


def margin_score(margin_rate) -> float:
    if margin_rate is None:
        return 50.0
    if margin_rate <= 0:
        return 0.0
    if margin_rate >= 50:
        return 100.0
    return min(100.0, margin_rate / 50 * 100)


def freight_score(freight) -> float:
    if freight is None:
        return 70.0
    f = _f(freight)
    if f <= 0:
        return 100.0
    if f <= 3:
        return 90.0
    if f <= 6:
        return 70.0
    if f <= 12:
        return 45.0
    return 20.0


def quality_score(offer: dict) -> float:
    pts, total = 0.0, 0.0

    sku = offer.get("sku_json")
    if isinstance(sku, str):
        try:
            sku = json.loads(sku)
        except json.JSONDecodeError:
            sku = None
    total += 40
    if isinstance(sku, dict):
        skus = sku.get("skus") or []
        with_stock = [s for s in skus
                      if isinstance(s, dict) and _f(s.get("stock"), 0) > 0]
        if with_stock:
            pts += min(40, 10 + len(with_stock) * 3)

    total += 30
    if offer.get("image_url"):
        pts += 20

    total += 30
    title = offer.get("title") or ""
    if len(title) >= 20:
        pts += 18
    elif len(title) >= 10:
        pts += 10
    if any(k in title for k in ("批发", "厂家", "源头", "现货")):
        pts += 12
    return round(min(100.0, pts / total * 100), 1)


def profit(cost: float, freight: float, sell, fee_rate=None) -> dict:
    fee_rate = fee_rate if fee_rate is not None else \
        _f(config.get("select", "pdd_commission_rate", default=0.006))
    landed = round(cost + freight, 2)
    if not sell:
        target = _f(config.get("select", "target_margin_rate", default=30.0)) / 100.0
        suggest = round(landed / (1 - target), 2) if 0 < target < 1 else landed
        return {"landed": landed, "sell": None, "profit": None, "margin": None,
                "suggest_price": suggest, "verdict": "待定价"}
    sell = _f(sell)
    fee = sell * fee_rate
    p = round(sell - landed - fee, 2)
    m = round(p / sell * 100, 1) if sell else 0.0
    th = _f(config.get("select", "min_margin_rate", default=30.0))
    verdict = "可做" if m >= th else ("薄利" if m >= 15 else "放弃")
    return {"landed": landed, "sell": sell, "profit": p, "margin": m,
            "suggest_price": None, "verdict": verdict}


def score_offer(offer: dict, sell_price=None, extra: dict | None = None) -> dict:
    w = config.get("select", "weights", default={}) or {}
    extra = extra or {}
    cost = _f(offer.get("price_min"))
    freight = _f(offer.get("freight"), 0.0)
    pr = profit(cost, freight, sell_price)

    parts = {
        "sales": sales_score(offer.get("sold_count")),
        "repeat": _pct(extra.get("repeat_rate") or offer.get("repeat_rate")),
        "quality": quality_score(offer),
        "margin": margin_score(pr["margin"]),
        "freight": freight_score(freight),
    }
    total_w = sum(_f(w.get(k), 0.2) for k in parts) or 1.0
    score = sum(parts[k] * _f(w.get(k), 0.2) for k in parts) / total_w
    return {
        "offer_id": offer.get("offer_id"),
        "title": (offer.get("title") or "")[:60],
        "supplier": offer.get("supplier"),
        "cost": cost,
        "freight": freight,
        "sold": offer.get("sold_count"),
        "landed": pr["landed"],
        "sell": pr["sell"],
        "profit": pr["profit"],
        "margin": pr["margin"],
        "suggest_price": pr["suggest_price"],
        "verdict": pr["verdict"],
        "score": round(score, 1),
        "parts": {k: round(v, 1) for k, v in parts.items()},
    }


def run(limit: int = 100, sell_prices: dict | None = None) -> list[dict]:
    offers = db.rows("SELECT * FROM offers ORDER BY collected_at DESC LIMIT ?",
                     (limit,))
    if not offers:
        warn("选品库为空，请先跑 `collect detail` 或 `collect import`", "select")
        return []
    sell_prices = sell_prices or {}
    out = []
    for o in offers:
        r = score_offer(o, sell_prices.get(o.get("offer_id")))
        out.append(r)
        row = dict(o)
        row["score"] = r["score"]
        row["score_detail"] = r["parts"]
        db.upsert_offer(row)
    out.sort(key=lambda x: -x["score"])
    log(f"选品打分完成：{len(out)} 个商品", "select")
    return out


DIMENSION_DOC = [
    ("sales", "销量（对数缩放，1 万件封顶）"),
    ("repeat", "复购率 / 回头率"),
    ("quality", "品质（SKU 充足度 / 主图 / 标题完整度）"),
    ("margin", "毛利空间"),
    ("freight", "运费（越低越好，包邮最佳）"),
]


def write_excel(rows: list[dict], path=None) -> str:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    from ..core import config as _cfg

    path = path or (_cfg.OUT / f"选品推荐_{datetime.now():%Y%m%d-%H%M}.xlsx")
    wb = Workbook()
    ws = wb.active
    ws.title = "选品推荐"
    headers = ["排名", "评分", "结论", "商品ID", "标题", "供应商", "成本", "运费",
               "到手成本", "销量", "拼多多售价", "毛利", "毛利率%",
               "建议售价", "销量分", "复购分", "品质分", "毛利分", "运费分"]
    ws.append(headers)
    head_fill = PatternFill("solid", fgColor="4472C4")
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = head_fill
        c.alignment = Alignment(horizontal="center")

    good = PatternFill("solid", fgColor="E2EFDA")
    meh = PatternFill("solid", fgColor="FFF2CC")
    for i, r in enumerate(rows, 1):
        p = r["parts"]
        ws.append([i, r["score"], r["verdict"], r["offer_id"], r["title"],
                   r["supplier"], r["cost"], r["freight"], r["landed"],
                   r["sold"], r["sell"], r["profit"], r["margin"],
                   r["suggest_price"], p["sales"], p["repeat"], p["quality"],
                   p["margin"], p["freight"]])
        fill = good if r["verdict"] == "可做" else (
            meh if r["verdict"] == "薄利" else None)
        if fill:
            for c in ws[ws.max_row]:
                c.fill = fill
    ws.freeze_panes = "C2"
    for i, w in enumerate([6, 8, 8, 16, 46, 22, 8, 8, 10, 10, 12,
                           8, 10, 10, 8, 8, 8, 8, 8], 1):
        ws.column_dimensions[get_column_letter(i)].width = w

    ws2 = wb.create_sheet("评分说明")
    ws2.append(["维度", "含义", "权重"])
    for c in ws2[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = head_fill
    weights = config.get("select", "weights", default={}) or {}
    for key, desc in DIMENSION_DOC:
        ws2.append([key, desc, weights.get(key)])
    ws2.append([])
    ws2.append(["结论口径",
                "可做: 毛利率 >= %.0f%%；薄利: >=15%%；放弃: <15%%"
                % _f(config.get("select", "min_margin_rate", default=30.0)), ""])
    ws2.append(["未定价商品", "按目标毛利率反推建议售价", ""])
    ws2.column_dimensions["A"].width = 14
    ws2.column_dimensions["B"].width = 46
    ws2.column_dimensions["C"].width = 10

    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    log(f"选品报表已生成: {path}", "select")
    return str(path)
