"""1688 采集：搜索、详情、供应商。

为什么走 m.1688.com：
  PC 详情页 (detail.1688.com) 只返回 2KB 的 JS 空壳；
  移动端 (m.1688.com/offer/{id}.html) 是服务端渲染，完整数据在
  `window.__INIT_DATA__` 里，纯 HTTP 就能拿到，无需浏览器。

字段来源：
  /globalData/tempModel        companyName price saledCount offerTitle ...
  /globalData/distributeSkuModel  skuInfoMap（规格×价格×库存）
  /data/<module>/data          price 区间 offerId offerUnit postCategoryId
"""
from __future__ import annotations

import json
import re
import time
from typing import Any, Iterable

from ..core import config, db
from ..core.http import Blocked, Session, quote
from ..core.logging import debug, error, log, warn

DETAIL_M = "https://m.1688.com/offer/{oid}.html"
DETAIL_PC = "https://detail.1688.com/offer/{oid}.html"
SEARCH_M = "https://m.1688.com/page/offerlist.html?keywords={kw}&page={page}"
SEARCH_PC = "https://s.1688.com/selloffer/offer_search.htm?keywords={kw}&beginPage={page}"
OFFER_ID_RE = re.compile(r"offer/(\d{10,})\.html")
_INIT_RE = re.compile(r"window\.__INIT_DATA\s*=\s*")


def _extract_balanced(text: str, start: int) -> str | None:
    """从 start 处的 '{' 开始做括号配对，跳过字符串内容，返回完整 JSON 串。

    必须做配平：`window.__INIT_DATA = {...}` 之后还有别的脚本，
    用贪婪正则会一路吃到文档末尾，JSON 直接解析失败。
    """
    if start >= len(text) or text[start] != "{":
        return None
    depth = 0
    i = start
    n = len(text)
    in_str = False
    quote_ch = ""
    esc = False
    while i < n:
        ch = text[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == quote_ch:
                in_str = False
        else:
            if ch in ('"', "'"):
                in_str = True
                quote_ch = ch
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    return text[start:i + 1]
        i += 1
    return None


def extract_init_data(html: str) -> dict:
    """取出页面里的 window.__INIT_DATA。"""
    m = _INIT_RE.search(html)
    if not m:
        return {}
    raw = _extract_balanced(html, m.end())
    if not raw:
        return {}
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return {}


# ------------------------------------------------------------------ 解析

def _num(v, default=None):
    if v is None:
        return default
    if isinstance(v, (int, float)):
        return float(v)
    m = re.search(r"[\d.]+", str(v))
    try:
        return float(m.group(0)) if m else default
    except ValueError:
        return default


def parse_sold(text) -> int | None:
    """'3300+' / '1.2万' / '已售 800' -> int"""
    if text is None:
        return None
    s = str(text)
    m = re.search(r"([\d.]+)\s*万", s)
    if m:
        return int(float(m.group(1)) * 10000)
    m = re.search(r"([\d,]+)", s)
    if m:
        try:
            return int(m.group(1).replace(",", ""))
        except ValueError:
            return None
    return None


def _walk_find(obj, keys: set) -> dict:
    """在嵌套结构里找到包含目标键的那个 dict（取第一个命中的）。"""
    stack = [obj]
    while stack:
        cur = stack.pop()
        if isinstance(cur, dict):
            if keys & set(cur.keys()):
                return cur
            stack.extend(cur.values())
        elif isinstance(cur, list):
            stack.extend(cur)
    return {}


def parse_detail(html: str, offer_id: str = "") -> dict:
    """从移动端详情页 HTML 抽取结构化商品数据。"""
    data = extract_init_data(html)

    gd = data.get("globalData") or {}
    temp = gd.get("tempModel") or {}
    sku_model = gd.get("distributeSkuModel") or {}
    modules = (data.get("data") or {})

    # 主模块：价格区间 / 单位 / 类目
    main = {}
    for mod in modules.values():
        d = (mod or {}).get("data") or {}
        if isinstance(d, dict) and "offerId" in d:
            main = d
            break
    if not main:
        main = _walk_find(modules, {"offerId", "offerTitle"})

    title = (temp.get("offerTitle") or main.get("offerTitle")
             or (data.get("globalData", {}).get("shareModel", {}) or {}).get("subject")
             or "")
    supplier = temp.get("companyName") or \
        (data.get("globalData", {}).get("shareModel", {}) or {}).get("companyName") or ""

    price_raw = main.get("price") or temp.get("price")
    pmin = pmax = None
    if isinstance(price_raw, str) and "-" in price_raw:
        a, b = price_raw.split("-", 1)
        pmin, pmax = _num(a), _num(b)
    else:
        pmin = pmax = _num(price_raw)
    if pmin is None:
        pmin = pmax = _num(temp.get("price"))

    sold_txt = temp.get("saledCount") or main.get("saledCount")
    if isinstance(sold_txt, (int, float)):
        sold_txt = str(sold_txt)

    # SKU：规格 -> 价格/库存
    skus = []
    for attrs, info in (sku_model.get("skuInfoMap") or {}).items():
        if not isinstance(info, dict):
            continue
        skus.append({
            "spec": str(attrs).replace("&gt;", ">"),
            "price": _num(info.get("price")) or _num(info.get("discountPrice")),
            "stock": info.get("canBookCount"),
            "sku_id": info.get("skuId"),
            "sale": info.get("saleCount"),
        })
    if skus:
        prices = [s["price"] for s in skus if s.get("price")]
        if prices:
            pmin = min(prices) if pmin is None else min(pmin, min(prices))
            pmax = max(prices) if pmax is None else max(pmax, max(prices))

    # 规格维度（颜色/尺码）
    dims = []
    for prop in (sku_model.get("skuProps") or sku_model.get("props") or []):
        if isinstance(prop, dict) and prop.get("prop"):
            dims.append({"name": prop["prop"],
                         "values": [v.get("name") for v in (prop.get("value") or [])
                                    if isinstance(v, dict)]})

    # 运费：页面里常见的三种写法
    freight = None
    for pat in (r"运费[^\d]{0,6}[¥￥]\s*([\d.]+)", r"运费\s*[:：]\s*([\d.]+)"):
        mm = re.search(pat, html)
        if mm:
            freight = _num(mm.group(1))
            break

    return {
        "offer_id": str(main.get("offerId") or offer_id or temp.get("offerId") or ""),
        "title": title.strip(),
        "supplier": supplier.strip(),
        "seller_login": main.get("loginId") or (gd.get("tempModel") or {}).get("loginId") or "",
        "member_id": main.get("sellerMemberId") or "",
        "price_min": pmin,
        "price_max": pmax,
        "unit": main.get("offerUnit") or "",
        "sold_count": parse_sold(sold_txt),
        "sold_text": str(sold_txt or ""),
        "category_id": str(main.get("postCategoryId") or ""),
        "image_url": main.get("defaultOfferImg") or temp.get("defaultOfferImg") or "",
        "sku_json": {"dims": dims, "skus": skus},
        "freight": freight,
        "url": DETAIL_M.format(oid=main.get("offerId") or offer_id),
        "winport_url": main.get("winportUrl") or "",
    }


def extract_offer_ids(html: str) -> list[str]:
    ids = OFFER_ID_RE.findall(html)
    ids += re.findall(r'"offerId"\s*:\s*"?(\d{10,})', html)
    ids += re.findall(r'data-offer-id="(\d{10,})"', html)
    return list(dict.fromkeys(ids))


# ------------------------------------------------------------------ 采集

class Collector:
    def __init__(self, session: Session | None = None):
        self.s = session or Session("1688")
        self._own = session is None

    def close(self):
        if self._own:
            self.s.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False

    # ---- 详情
    def detail(self, offer_id: str, save: bool = True) -> dict | None:
        url = DETAIL_M.format(oid=offer_id)
        try:
            _final, body, _st = self.s.fetch(url)
        except Blocked:
            raise
        except Exception as e:
            error(f"详情抓取失败 {offer_id}", "1688", e)
            return None
        if len(body) < 20000:
            warn(f"{offer_id} 页面过短({len(body)}B)，可能未渲染", "1688")
        d = parse_detail(body, offer_id)
        if not d.get("title"):
            warn(f"{offer_id} 未解析到标题", "1688")
        d["raw_json"] = {"len": len(body)}
        if save and d.get("offer_id"):
            db.upsert_offer(d)
        log(f"详情 {d.get('offer_id')} ¥{d.get('price_min')} "
            f"销量{d.get('sold_count')} {d.get('title')[:24]}", "1688")
        return d

    def details(self, offer_ids: Iterable[str]) -> list[dict]:
        out = []
        for oid in offer_ids:
            try:
                d = self.detail(oid)
            except Blocked as e:
                warn(f"风控中断：{e}", "1688")
                break
            if d:
                out.append(d)
        return out

    # ---- 搜索
    def search(self, keyword: str, pages: int = 1) -> list[str]:
        """返回 offerId 列表。移动端搜索页是 JS 渲染，这里主要靠
        PC 搜索页里的链接 + 兜底解析；拿不到就返回空，交给用户导 ID 文件。"""
        seen: list[str] = []
        for page in range(1, pages + 1):
            for url in (SEARCH_PC.format(kw=quote(keyword), page=page),
                        SEARCH_M.format(kw=quote(keyword), page=page)):
                try:
                    _f, body, _s = self.s.fetch(url)
                except Blocked:
                    raise
                except Exception as e:
                    debug(f"搜索页失败 {url[:60]}: {e}", "1688")
                    continue
                ids = extract_offer_ids(body)
                if ids:
                    seen.extend(ids)
                    log(f"搜索「{keyword}」第{page}页 → {len(ids)} 个商品", "1688")
                    break
            else:
                warn(f"搜索「{keyword}」第{page}页没解析到商品 ID"
                     f"（1688 搜索是 JS 渲染，建议用 ID 文件导入）", "1688")
        return list(dict.fromkeys(seen))

    # ---- 供应商
    def supplier(self, member_id: str) -> dict | None:
        mid = member_id.replace("b2b-", "")
        url = f"https://m.1688.com/page/company.html?memberId={mid}"
        try:
            _f, body, _s = self.s.fetch(url)
        except Exception as e:
            error(f"供应商页失败 {member_id}", "1688", e)
            return None
        return parse_supplier(body, member_id)


def parse_supplier(html: str, member_id: str = "") -> dict:
    data = extract_init_data(html)
    gd = data.get("globalData") or {}
    company = _walk_find(gd, {"companyName"})
    out = {"member_id": member_id,
           "company_name": company.get("companyName") or ""}
    for pat, key in ((r"回头率\s*([\d.]+%)", "repeat_rate"),
                     (r"好评率\s*([\d.]+%)", "good_rate"),
                     (r"(\d+)\s*年(?:诚信通|会员)", "years"),
                     (r"经营模式[：:]\s*(\S{2,10})", "biz_mode"),
                     (r"主营[：:]\s*(\S{2,40})", "main_biz")):
        mm = re.search(pat, html)
        if mm:
            out[key] = mm.group(1)
    return out


def load_offer_ids_from_file(path) -> list[str]:
    """从 txt/csv 里读 offerId（每行一个，或任意文本里提取）。"""
    from pathlib import Path
    p = Path(path)
    if not p.exists():
        return []
    txt = p.read_text(encoding="utf-8", errors="replace")
    ids = re.findall(r"(\d{10,})", txt)
    return list(dict.fromkeys(ids))
