"""铺货：1688 商品 → 拼多多上架草稿。

产出的是**草稿表 + 上架素材包**，不会提交到拼多多后台。
理由：上架涉及标题合规、类目资质、价格带策略，自动提交风险高；
草稿表可以直接用拼多多后台的「批量导入」功能上传。

每个商品生成：
  - 标题（清洗 + 截断 + 关键词保留）
  - 售价（成本 × 系数，带利润下限保护）
  - 库存
  - 主图 URL 列表（拼多多导入要求图片可公网访问）
  - SKU 表（规格 → 价格/库存）
"""
from __future__ import annotations

import json
import re
from datetime import datetime

from ..core import config, db
from ..core.logging import log, warn

# 广告/极限词，拼多多会驳回
BANNED = ["最", "第一", "顶级", "极致", "唯一", "独家", "冠军", "国家级",
          "全网最低", "秒杀", "清仓", "甩卖", "特价", "正品保证", "假一赔十"]


def clean_title(title: str, max_len: int | None = None) -> str:
    max_len = max_len or config.get("distribute", "title_max_len", default=60)
    t = re.sub(r"\s+", "", title or "")
    t = re.sub(r"[【】\[\]（）()]", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    # 去掉明显是批发的词，保留商品属性
    t = re.sub(r"(批发|一件代发|厂家直销|源头厂家|现货供应)", "", t)
    for w in BANNED:
        t = t.replace(w, "")
    t = re.sub(r"\s+", " ", t).strip()
    return t[:max_len]


def norm_freight(freight) -> float:
    """运费缺失时用默认值兜底。

    1688 详情页的运费经常解析不到（不在 __INIT_DATA__ 里），
    按 0 算会得出亏本的售价——代发订单运费是真实成本，必须兜底。
    """
    f = float(freight or 0)
    if f <= 0:
        f = float(config.get("distribute", "default_freight", default=2.8))
    return f


def calc_price(cost: float, freight: float) -> float:
    factor = float(config.get("distribute", "price_factor", default=1.45))
    min_profit = float(config.get("distribute", "min_profit_yuan", default=3.0))
    landed = cost + norm_freight(freight)
    by_factor = landed * factor
    by_profit = landed + min_profit
    price = max(by_factor, by_profit)
    # 拼多多习惯 xx.x9
    return round(price, 1) if price < 100 else round(price)


def _load_json(v):
    if isinstance(v, (dict, list)):
        return v
    if isinstance(v, str) and v.strip():
        try:
            return json.loads(v)
        except json.JSONDecodeError:
            return None
    return None


def build_draft(offer: dict) -> dict | None:
    oid = offer.get("offer_id")
    if not oid:
        return None
    cost = float(offer.get("price_min") or 0)
    if cost <= 0:
        warn(f"{oid} 没有价格，跳过", "distribute")
        return None
    freight = norm_freight(offer.get("freight"))
    sell = calc_price(cost, freight)
    stock = int(config.get("distribute", "default_stock", default=200))

    sku = _load_json(offer.get("sku_json")) or {}
    dims = sku.get("dims") or []
    skus = sku.get("skus") or []
    out_skus = []
    for s in skus:
        if not isinstance(s, dict):
            continue
        sp = s.get("price")
        out_skus.append({
            "spec": s.get("spec"),
            "cost": sp,
            "price": calc_price(float(sp or cost), freight),
            "stock": min(stock, int(s.get("stock") or stock)
                         if isinstance(s.get("stock"), (int, float)) else stock),
        })
    if not out_skus:
        out_skus = [{"spec": "默认", "cost": cost, "price": sell, "stock": stock}]

    images = []
    if offer.get("image_url"):
        images.append(offer["image_url"])
    # 主图换大图尺寸
    images = [re.sub(r"_\d+x\d+(?:q\d+)?\.jpg", ".jpg", u) for u in images]

    return {
        "draft_id": f"D{oid}",
        "offer_id": oid,
        "title": clean_title(offer.get("title") or ""),
        "sell_price": sell,
        "cost": cost,
        "freight": freight,
        "stock": stock,
        "images": images,
        "sku": out_skus,
        "dims": dims,
        "supplier": offer.get("supplier"),
        "source_url": f"https://detail.1688.com/offer/{oid}.html",
        "status": "draft",
    }


def run(limit: int = 50, min_score: float | None = None,
        only_verdict: str | None = "可做") -> list[dict]:
    sql = "SELECT * FROM offers"
    cond, args = [], []
    if min_score is not None:
        cond.append("COALESCE(score,0) >= ?")
        args.append(min_score)
    if cond:
        sql += " WHERE " + " AND ".join(cond)
    sql += " ORDER BY COALESCE(score,0) DESC LIMIT ?"
    args.append(limit)

    offers = db.rows(sql, tuple(args))
    if not offers:
        warn("没有可铺货的商品，请先 collect + select", "distribute")

    out = []
    for o in offers:
        d = build_draft(o)
        if not d:
            continue
        if only_verdict and only_verdict != "全部":
            # 依据毛利判定过滤
            from .select import profit
            pr = profit(d["cost"], d["freight"], None)
            if pr["verdict"] == "放弃":
                continue
        db.upsert_draft(d)
        out.append(d)
    log(f"生成铺货草稿 {len(out)} 条", "distribute")
    return out


def write_excel(drafts: list[dict], path=None) -> str:
    """拼多多批量导入友好的格式：一行一个 SKU。"""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    from ..core import config as _cfg

    path = path or (_cfg.OUT / f"铺货草稿_{datetime.now():%Y%m%d-%H%M}.xlsx")
    wb = Workbook()

    ws = wb.active
    ws.title = "上架草稿"
    headers = ["草稿ID", "商品标题", "商品编码", "规格", "成本价", "售价",
               "库存", "主图", "供应商", "1688链接", "状态"]
    ws.append(headers)
    head_fill = PatternFill("solid", fgColor="4472C4")
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = head_fill
        c.alignment = Alignment(horizontal="center", vertical="center")

    for d in drafts:
        for s in d["sku"]:
            ws.append([d["draft_id"], d["title"], f"{d['offer_id']}-{s['spec']}",
                       s["spec"], s["cost"], s["price"], s["stock"],
                       d["images"][0] if d["images"] else "",
                       d["supplier"], d["source_url"], d["status"]])
    ws.freeze_panes = "A2"
    for i, w in enumerate([16, 52, 22, 18, 9, 9, 8, 60, 22, 42, 8], 1):
        ws.column_dimensions[get_column_letter(i)].width = w

    ws2 = wb.create_sheet("商品汇总")
    ws2.append(["草稿ID", "标题", "成本", "运费", "售价", "毛利", "毛利率%",
                "SKU数", "主图"])
    for c in ws2[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = head_fill
    for d in drafts:
        landed = round(d["cost"] + d["freight"], 2)
        p = round(d["sell_price"] - landed, 2)
        m = round(p / d["sell_price"] * 100, 1) if d["sell_price"] else 0
        ws2.append([d["draft_id"], d["title"], d["cost"], d["freight"],
                    d["sell_price"], p, m, len(d["sku"]),
                    d["images"][0] if d["images"] else ""])
    for i, w in enumerate([16, 52, 9, 9, 9, 9, 10, 8, 60], 1):
        ws2.column_dimensions[get_column_letter(i)].width = w

    ws3 = wb.create_sheet("使用说明")
    for row in [
        ["步骤", "说明"],
        ["1", "先在拼多多后台「商品管理 → 发布商品」确认类目与资质要求"],
        ["2", "把「上架草稿」表按你的类目模板调整列名，或用后台「批量导入」"],
        ["3", "主图必须是公网可访问的 URL；如需下载请用 --download-images"],
        ["4", "标题已自动清洗极限词，但仍需人工复核（品牌/材质/功效宣称）"],
        ["5", "售价 = max(到手成本×系数, 到手成本+最低毛利)，可在 config.json 调整"],
        ["注意", "本工具不自动提交审核，所有上架动作由你在后台完成"],
    ]:
        ws3.append(row)
    ws3.column_dimensions["A"].width = 10
    ws3.column_dimensions["B"].width = 86

    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    log(f"铺货草稿已生成: {path}", "distribute")
    return str(path)
