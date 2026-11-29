"""1688 官方采购助手（Edge 插件）选品数据源。

为什么用这个源：
  采购助手是 1688 官方插件，`代发下游榜单` 已经把「下游平台热销商品 + 可铺货的
  1688 货源（offerId / 标题 / 采购价 / 48h 揽收 / 支持哪些平台）」一次性算好。
  比之前「详情页相关推荐扩散」稳定得多，也不再依赖 1688 搜索列表能否渲染。

实现方式（实测 2026-11-17）：
  插件页面 https://air.1688.com/kapp/1688-pc-front/procurement-center/...
  背后的 mtop 接口可以用页面同一份登录态直接调：
    POST https://h5api.m.1688.com/h5/<api>/1.0/
    sign = md5(token & t & appKey & data)   token 来自 cookie _m_h5_tk
  所以这里不点 UI，只从运行中的 Edge（带采购助手 + 已登录 1688）里取
  cookie/token，然后按同样签名调接口 —— 数据与插件页面完全一致。

依赖：
  - 带调试端口的 Edge（默认 9600），已登录 1688，且装了采购助手
    （edge.py 启动时用 --load-extension 自动带上 vendor/ext/1688caigou）。

用法：
  py -m pdd_workbench.cli sel1688 --source caigou
  py -m pdd_workbench.cli caigou status|rank|shops|pool
"""
from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path

import requests

from ..core import cdp as C
from ..core import config
from ..core.logging import log, warn

APP_KEY = "12574478"
H5API = "https://h5api.m.1688.com/h5/{api}/1.0/"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/153.0.0.0 Safari/537.36 Edg/153.0.0.0")
ORIGIN = "https://air.1688.com"

RANK_API = "mtop.alibaba.cbu.business.thread.rank.query"
SHOP_LIST_API = "mtop.1688.pc.plugin.shop.publish.list.get"
SHOP_RECORD_API = "mtop.1688.pc.plugin.shop.publish.record.get"
POOL_API = "mtop.1688.pc.plugin.selection.pool.query"
MENU_API = "mtop.alibaba.cbu.business.thread.filter.menus"

OUT_JSON = config.OUT / "1688选品结果.json"
OUT_XLSX = config.OUT / "1688选品结果.xlsx"

# 采购方向：情趣丝袜 / 二次元 cosplay / 马油亮面丝（沿用店主口径）
NICHE = ["cos", "Cos", "COS", "二次元", "情趣", "开裆", "免脱", "马油", "油亮", "油光",
         "光面", "丝滑", "吊带", "镂空", "蕾丝", "连裤袜", "打底裤", "打底袜", "包芯丝",
         "天鹅绒", "jk", "JK", "制服", "袜"]
STRONG = ("cos", "COS", "二次元", "情趣", "马油", "油亮", "开裆", "免脱")

PLATFORMS = {"taobao": "淘宝", "douyin": "抖音", "pinduoduo": "拼多多"}
BILLBOARDS = {"hotSale": "热销榜", "trend": "趋势榜"}
PERIODS = {"week": "7天", "month": "30天"}


class CaigouError(RuntimeError):
    pass


# ---------------------------------------------------------------- 会话

def _browser_cookies(port: int) -> list[dict]:
    version = C.http_json(port, "/json/version", timeout=3)
    browser = C.CDP(version["webSocketDebuggerUrl"], timeout=20)
    try:
        return browser.send("Storage.getCookies", {}).get("cookies", [])
    finally:
        browser.close()


class Session:
    """采购助手 mtop 会话：cookie + _m_h5_tk。"""

    def __init__(self, port: int = 9600):
        self.port = port
        self.cookies: dict[str, str] = {}
        self.token = ""
        self.member_id = ""
        self.refresh()

    def refresh(self) -> None:
        try:
            cookies = _browser_cookies(self.port)
        except Exception as e:  # noqa: BLE001
            raise CaigouError(
                f"连不上调试端口 {self.port}：先启动带采购助手的 Edge 并登录 1688（{e}）")
        self.cookies = {c["name"]: c["value"] for c in cookies
                        if "1688" in (c.get("domain") or "") or "taobao" in (c.get("domain") or "")}
        tokens = [c["value"] for c in cookies
                  if c["name"] == "_m_h5_tk" and "1688" in (c.get("domain") or "")]
        if not tokens:
            raise CaigouError("拿不到 _m_h5_tk：请先在 Edge 里打开 air.1688.com 采购助手页面刷新一次")
        self.token = tokens[0].split("_")[0]
        if not any(c["name"] in ("__cn_logon__", "unb") for c in cookies):
            warn("1688 登录态可能已失效，采购助手数据会返回空", "caigou")

    def call(self, api: str, data: dict, *, retry: bool = True) -> dict:
        body = json.dumps(data, ensure_ascii=False)
        t = str(int(time.time() * 1000))
        sign = hashlib.md5(f"{self.token}&{t}&{APP_KEY}&{body}".encode()).hexdigest()
        params = {"jsv": "2.7.2", "appKey": APP_KEY, "t": t, "sign": sign,
                  "api": api, "v": "1.0", "type": "originaljson",
                  "dataType": "json", "timeout": "20000"}
        try:
            r = requests.post(H5API.format(api=api), params=params,
                              data={"data": body}, cookies=self.cookies,
                              headers={"User-Agent": UA, "Origin": ORIGIN,
                                       "Referer": ORIGIN + "/"}, timeout=25)
            payload = r.json()
        except Exception as e:  # noqa: BLE001
            raise CaigouError(f"{api} 请求失败：{e}")
        ret = (payload.get("ret") or [""])[0]
        if not ret.startswith("SUCCESS"):
            if retry and ("TOKEN" in ret or "SESSION" in ret):
                log(f"{api} 登录态过期，刷新 cookie 重试", "caigou")
                self.refresh()
                return self.call(api, data, retry=False)
            raise CaigouError(f"{api} 返回出错：{ret}")
        return payload.get("data") or {}

    # ------------------------------------------------------------ 数据
    def rank(self, platform: str = "taobao", billboard: str = "hotSale",
             period: str = "week", page: int = 1, size: int = 20,
             category: str | int | None = None) -> list[dict]:
        if platform not in PLATFORMS:
            raise CaigouError(f"不支持的平台 {platform}（采购助手目前只有 taobao 可选，"
                              "douyin/pinduoduo 在页面里是 disabled）")
        inner: dict = {"pageSize": size, "sourcePlatform": platform,
                       "conditionWeekOrMonth": period, "current": page,
                       "billboardName": billboard}
        if category not in (None, ""):
            inner["categoryId"] = str(category)
        data = self.call(RANK_API, {"businessThreadParamStr": json.dumps(inner, ensure_ascii=False)})
        return data.get("data") or []

    def menus(self) -> dict:
        inner = json.dumps({"key": "normal", "parentCategoryId": 0,
                            "billboardName": "hotSaleTrend"}, ensure_ascii=False)
        return self.call(MENU_API, {"filterMenuRequestStr": inner})

    def categories(self) -> dict[str, str]:
        """类目名 → categoryId（采购助手类目树）。"""
        out: dict[str, str] = {}

        def walk(node) -> None:
            if isinstance(node, dict):
                label, value = node.get("label"), node.get("value")
                if label and value is not None:
                    out[str(label)] = str(value)
                for v in node.values():
                    walk(v)
            elif isinstance(node, list):
                for v in node:
                    walk(v)

        walk(self.menus())
        return out

    def suppliers(self, date_str: str | None = None) -> list[dict]:
        d = (date_str or time.strftime("%Y%m%d"))
        return (self.call(SHOP_LIST_API, {"dateStr": d}) or {}).get("data") or []

    def supplier_offers(self, member_id: str, date_str: str | None = None) -> list[dict]:
        d = (date_str or time.strftime("%Y%m%d"))
        data = self.call(SHOP_RECORD_API, {"dateStr": d, "memberId": member_id})
        return data.get("data") or []

    def pool(self) -> list[dict]:
        data = self.call(POOL_API, {"platform": [], "groupId": -1})
        return data.get("result") or []


# ---------------------------------------------------------------- 归一/打分

def _num(value, default=0.0) -> float:
    try:
        return float(str(value).replace("%", "").replace(",", ""))
    except (TypeError, ValueError):
        return default


def _price(models: list[dict]) -> float | None:
    prices = []
    for m in models:
        for sku in (m.get("skuModel") or []):
            p = _num(sku.get("skuPrice"), 0)
            if p > 0:
                prices.append(p)
    return min(prices) if prices else None


def _platforms(models: list[dict]) -> list[str]:
    out = []
    for m in models:
        for c in (m.get("ciphertext") or []):
            name = (c.get("name") or "").strip()
            if name and name not in out:
                out.append(name)
    return out


def normalize(item: dict, *, platform: str, billboard: str, period: str) -> list[dict]:
    """一条下游榜单商品 → 每个可铺货货源一行（offer 维度去重在 collect 里做）。"""
    models = item.get("puHuoModels") or []
    title = (item.get("itemSubject") or "").strip()
    rows = []
    if not models:
        return [{"下游标题": title, "采购价": None, "offerId": ""}]
    price = _price(models)
    for m in models:
        plats = _platforms([m])
        pickup = _num((m.get("label") or {}).get("pickup_48h"), 0)
        rows.append({
            "来源": "采购助手·下游榜单",
            "平台": PLATFORMS.get(platform, platform),
            "榜单": BILLBOARDS.get(billboard, billboard),
            "周期": PERIODS.get(period, period),
            "下游标题": title,
            "下游周销量": item.get("itemQuantityByWeek"),
            "下游月销量": item.get("itemQuantityByMonth"),
            "周增幅": item.get("itemQuantityIncRateByWeek"),
            "offerId": str(m.get("offerId") or ""),
            "1688标题": (m.get("offerName") or "").strip(),
            "采购价": _num((m.get("skuModel") or [{}])[0].get("skuPrice"), 0) or price,
            "最低价": price,
            "48h揽收": pickup,
            "支持铺货平台": "/".join(plats),
            "支持拼多多": any("拼多多" in p for p in plats),
            "货源图": m.get("imageUrl") or "",
            "下游图": item.get("itemImageUrl") or "",
            "详情链接": f"https://detail.1688.com/offer/{m.get('offerId')}.html"
                        if m.get("offerId") else "",
        })
    return rows


def normalize_supplier_offer(offer: dict, supplier: dict) -> dict:
    """店铺上新货源 → 行。"""
    price = offer.get("price") or offer.get("skuPrice") or offer.get("minPrice")
    oid = str(offer.get("offerId") or offer.get("id") or "")
    title = (offer.get("subject") or offer.get("offerName") or offer.get("title") or "").strip()
    return {
        "来源": "采购助手·店铺上新",
        "平台": "1688",
        "榜单": "供应商新品",
        "周期": "",
        "下游标题": title,
        "下游周销量": offer.get("saleQuantity") or offer.get("bookedCount"),
        "下游月销量": None,
        "周增幅": None,
        "offerId": oid,
        "1688标题": title,
        "采购价": _num(price, 0) or None,
        "最低价": _num(price, 0) or None,
        "48h揽收": _num(supplier.get("pickupRate"), 0),
        "支持铺货平台": "",
        "支持拼多多": False,
        "货源图": offer.get("imageUrl") or "",
        "下游图": "",
        "供应商": supplier.get("companyName") or "",
        "详情链接": f"https://detail.1688.com/offer/{oid}.html" if oid else "",
    }


def score(row: dict) -> int:
    """店主口径：降退货率优先 + 采购价 ≤20 + 支持一件代发/铺货。"""
    s = 0
    title = (row.get("1688标题") or "") + " " + (row.get("下游标题") or "")
    for kw in NICHE:
        if kw in title:
            s += 2 if kw in STRONG else 1
    price = row.get("采购价")
    if isinstance(price, (int, float)) and price > 0:
        if 3 <= price <= 12:
            s += 3
        elif price <= 20:
            s += 1
        elif price > 35:
            s -= 2
    if row.get("支持拼多多"):
        s += 3
    pickup = row.get("48h揽收") or 0
    if pickup >= 90:
        s += 2
    elif pickup >= 70:
        s += 1
    if isinstance(row.get("下游周销量"), (int, float)) and row["下游周销量"] >= 10000:
        s += 2
    if row.get("供应商"):
        s += 1
    return s


# ---------------------------------------------------------------- 采集

def collect(source: str = "caigou", *, port: int = 9600, platform: str = "taobao",
            billboards: tuple[str, ...] = ("hotSale", "trend"), period: str = "week",
            pages: int = 1, size: int = 20, shops: int = 8,
            keywords: list[str] | None = None, limit: int = 200,
            categories: list[str] | None = None) -> list[dict]:
    """采集候选：source=caigou|related|auto。"""
    if source == "related":
        from . import s1688_selection as S
        return S.collect_related(expand=pages, limit=limit)

    rows: list[dict] = []
    try:
        sess = Session(port)
        if source in ("caigou", "auto"):
            cats = [c for c in (categories or []) if str(c)]
            if cats:
                index = sess.categories()
                cat_ids: list[str | None] = []
                for c in cats:
                    c = str(c).strip()
                    if c.isdigit():
                        cat_ids.append(c)
                    elif c in index:
                        cat_ids.append(index[c])
                    else:
                        warn(f"采购助手类目里没有「{c}」，已忽略", "caigou")
                cat_ids = cat_ids or [None]
            else:
                cat_ids = [None]
            for bb in billboards:
                for cid in cat_ids:
                    for pg in range(1, max(1, pages) + 1):
                        for item in sess.rank(platform, bb, period, pg, size, cid):
                            rows.extend(normalize(item, platform=platform,
                                                  billboard=bb, period=period))
            # 店铺上新：只看最新一天，逐个供应商取其新品
            seen_supplier = 0
            for sup in sess.suppliers():
                if seen_supplier >= shops:
                    break
                mid = sup.get("memberId")
                if not mid:
                    continue
                seen_supplier += 1
                try:
                    for off in sess.supplier_offers(mid):
                        rows.append(normalize_supplier_offer(off, sup))
                except CaigouError as e:
                    warn(f"店铺上新 {sup.get('companyName')}: {e}", "caigou")
    except CaigouError as e:
        if source == "auto":
            warn(f"采购助手不可用，退回详情页扩散：{e}", "caigou")
            from . import s1688_selection as S
            return S.collect_related(expand=pages, limit=limit)
        raise

    # offer 维度去重，保留分最高的行
    best: dict[str, dict] = {}
    for r in rows:
        key = r.get("offerId") or (r.get("1688标题") or "")[:40]
        if not key:
            continue
        if key not in best:
            best[key] = r
        else:
            if (r.get("下游周销量") or 0) > (best[key].get("下游周销量") or 0):
                best[key] = r
    out = []
    kws = [k for k in (keywords or []) if k]
    for r in best.values():
        if kws:
            hay = (r.get("1688标题") or "") + " " + (r.get("下游标题") or "")
            if not any(k in hay for k in kws):
                continue
        r["score"] = score(r)
        out.append(r)
    out.sort(key=lambda x: (-x["score"], -(x.get("下游周销量") or 0)))
    return out[:limit]


# ---------------------------------------------------------------- 输出

HEADERS = ["得分", "来源", "平台", "榜单", "下游标题", "下游周销量", "1688标题",
           "offerId", "采购价", "48h揽收", "支持铺货平台", "供应商", "详情链接"]


def write(rows: list[dict], xlsx: Path = OUT_XLSX, js: Path = OUT_JSON) -> dict:
    xlsx.parent.mkdir(parents=True, exist_ok=True)
    js.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Alignment, Font, PatternFill
    except Exception as e:  # noqa: BLE001
        return {"ok": True, "count": len(rows), "json": str(js), "xlsx": None,
                "note": f"openpyxl 不可用：{e}"}

    wb = Workbook()
    ws = wb.active
    ws.title = "选品候选"
    ws.append(HEADERS)
    for c in ws[1]:
        c.font = Font(bold=True)
        c.fill = PatternFill("solid", fgColor="DDEBF7")
    for r in rows:
        ws.append([r.get("score"), r.get("来源"), r.get("平台"), r.get("榜单"),
                   (r.get("下游标题") or "")[:60], r.get("下游周销量"),
                   (r.get("1688标题") or "")[:60], r.get("offerId"), r.get("采购价"),
                   r.get("48h揽收"), r.get("支持铺货平台"), r.get("供应商"),
                   r.get("详情链接")])
    for col, w in zip("ABCDEFGHIJKLM", (6, 20, 8, 10, 46, 11, 46, 16, 9, 9, 22, 26, 46)):
        ws.column_dimensions[col].width = w
    for row in ws.iter_rows(min_row=2):
        for c in row:
            c.alignment = Alignment(vertical="center")
    wb.save(xlsx)
    return {"ok": True, "count": len(rows), "json": str(js), "xlsx": str(xlsx)}


def run(source: str = "caigou", *, port: int = 9600, platform: str = "taobao",
        billboards: tuple[str, ...] = ("hotSale", "trend"), period: str = "week",
        pages: int = 1, size: int = 20, shops: int = 8, limit: int = 200,
        keywords: list[str] | None = None,
        categories: list[str] | None = None) -> dict:
    rows = collect(source, port=port, platform=platform, billboards=billboards,
                   period=period, pages=pages, size=size, shops=shops,
                   keywords=keywords, limit=limit, categories=categories)
    meta = write(rows)
    log(f"采购助手选品：{meta['count']} 条 → {meta.get('xlsx') or meta['json']}", "caigou")
    return {"ok": True, "source": source, "platform": platform,
            "categories": categories or [],
            "count": meta["count"], "xlsx": meta.get("xlsx"), "json": meta["json"],
            "top": [{k: r.get(k) for k in ("score", "1688标题", "offerId", "采购价",
                                           "支持铺货平台")} for r in rows[:10]]}


def status(port: int = 9600) -> dict:
    """检查采购助手是否就绪（浏览器/登录/接口）。"""
    out: dict = {"ok": False, "port": port}
    try:
        out["devtools"] = bool(C.http_json(port, "/json/version", timeout=3))
    except Exception as e:  # noqa: BLE001
        out["error"] = f"调试端口不可达：{e}"
        return out
    try:
        sess = Session(port)
        out["token"] = bool(sess.token)
        out["logged_in"] = any(k in sess.cookies for k in ("__cn_logon__", "unb"))
        items = sess.rank("taobao", "hotSale", "week", 1, 5)
        out["rank_ok"] = len(items) > 0
        out["sample"] = (items[0].get("itemSubject") or "")[:40] if items else ""
        out["pool_count"] = len(sess.pool())
        out["platforms"] = PLATFORMS
        out["ok"] = out["rank_ok"]
    except CaigouError as e:
        out["error"] = str(e)
    return out
