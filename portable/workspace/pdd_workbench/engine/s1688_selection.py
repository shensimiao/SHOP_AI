"""1688 选品：从现有供应商关系扩散，抓取候选商品详情并按方向打分。

因为 1688 搜索列表在自动化下不渲染，改为「详情页相关推荐」扩散法：
  种子（我们已在售的 60 个 offer）→ 每个详情页的相关 offer → 逐个抓详情

用法：
    py -m pdd_workbench.engine.s1688_selection --expand 8 --max 120
"""
from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path

from . import s1688_detail as D

OUT = Path("pdd_workbench/output/1688选品结果.json")
SEEDS = Path("pdd_workbench/data/offers.txt")

# 实际使用的浏览器端口（当前主会话是 9605；s1688_detail 默认 9600）
PORT = 9605
D.PORT = PORT

# 采购方向关键词（来自店主：情趣丝袜 / 二次元cosplay / 马油等光面丝）
NICHE = ["cos", "Cos", "COS", "二次元", "情趣", "情趣内衣", "开裆", "免脱", "马油",
         "油亮", "油光", "光面", "丝滑", "吊带", "镂空", "蕾丝", "连裤袜", "打底裤",
         "包芯丝", "天鹅绒", "jk", "JK", "制服"]

JSON_DETAIL = """
(() => {
  const out = {};
  const t = (document.title || '').replace(' - 阿里巴巴', '').trim();
  out.title = t;
  const body = document.body.innerText || '';
  const flat = body.replace(/\\s+/g, '');
  const pm = flat.match(/[¥￥]([\\d.]+)~/);
  const pm2 = flat.match(/~[¥￥]([\\d.]+)/);
  if (pm) out.price_min = parseFloat(pm[1]);
  if (pm2) out.price_max = parseFloat(pm2[1]);
  const sm = body.match(/([\\u4e00-\\u9fa5]{2,12}(?:有限公司|针织厂|服饰|袜业|工厂|商行))/);
  if (sm) out.supplier = sm[1];
  const sold = body.match(/成交\\s*([\\d.]+)\\s*万?\\s*笔/);
  if (sold) out.sold = sold[1];
  out.dropship = /一件代发/.test(body);
  out.free_ship = /包邮/.test(body);
  out.seven = /7天无理由/.test(body);
  out.one_size = /均码/.test(body);
  return JSON.stringify(out);
})()
"""

RELATED = """
(() => { const ids = new Set();
  document.querySelectorAll('a').forEach(a => {
    const m = (a.href || '').match(/offer\\/(\\d+)\\.html/);
    if (m) ids.add(m[1]); });
  return JSON.stringify([...ids]); })()
"""


def collect(seed_ids: list[str], expand: int, limit: int) -> list[dict]:
    cand: dict[str, dict] = {}
    queue = list(dict.fromkeys(seed_ids))
    done: set[str] = set()

    while queue and len(done) < limit:
        oid = queue.pop(0)
        if oid in done:
            continue
        done.add(oid)
        try:
            r = D.fetch(oid)
        except Exception as e:  # noqa: BLE001
            print(f"  跳过 {oid}: {str(e)[:40]}")
            continue
        tid = D.new_tab("")
        p = D.C.connect_target(D.PORT, tid)
        try:
            p.goto(f"https://detail.1688.com/offer/{oid}.html", wait="domcontentloaded", timeout=60)
            time.sleep(6)
            p.wait_ready(25)
            meta = json.loads(p.evaluate(JSON_DETAIL) or "{}")
            rel = json.loads(p.evaluate(RELATED) or "[]")
        except Exception:
            meta, rel = {}, []
        finally:
            D.close_tab(tid)

        prm = r.get("params") or {}
        item = {"offer_id": oid, "title": meta.get("title") or r.get("title", ""),
                "price_min": meta.get("price_min"), "price_max": meta.get("price_max"),
                "supplier": meta.get("supplier", ""), "sold": meta.get("sold", ""),
                "fabric": prm.get("面料名称", ""), "material": prm.get("主面料成分", ""),
                "thickness": prm.get("厚薄", ""), "style": prm.get("款式") or prm.get("裤型", "")}
        cand[oid] = item
        print(f"[{len(done)}] {oid} ¥{item['price_min']} {item['title'][:26]}")

        if len(done) < expand and rel:
            for x in rel:
                if x not in done and x not in queue:
                    queue.append(x)
    return list(cand.values())


def score(it: dict) -> int:
    """店主口径：降退货率优先 + 采购价 ≤20 + 支持一件代发。"""
    t = it.get("title", "") or ""
    s = 0
    for kw in NICHE:
        if kw in t:
            s += 2 if kw in ("cos", "COS", "二次元", "情趣", "马油", "油亮", "开裆") else 1
    p = it.get("price_min")
    if isinstance(p, (int, float)):
        if 3 <= p <= 12:
            s += 3
        elif p <= 20:
            s += 1
        elif p > 35:
            s -= 2
    if it.get("material") or it.get("fabric"):
        s += 1
    # 降退货率相关
    if it.get("one_size"):
        s += 3          # 均码：尺码纠纷大幅减少
    if it.get("seven"):
        s += 1          # 7天无理由
    if it.get("free_ship"):
        s += 1
    if it.get("dropship"):
        s += 2          # 一件代发，供应链稳定
    else:
        s -= 3          # 不支持一件代发直接降权
    return s


def collect_related(expand: int = 8, limit: int = 120) -> list[dict]:
    """老路子（详情页相关推荐扩散），返回与 caigou 一致的扁平行。"""
    seeds = [x.strip() for x in SEEDS.read_text(encoding="utf-8").splitlines() if x.strip()]
    items = collect(seeds, expand, limit)
    rows = []
    for it in items:
        rows.append({
            "来源": "详情页扩散（旧）",
            "平台": "1688",
            "榜单": "",
            "下游标题": it.get("title", ""),
            "下游周销量": None,
            "offerId": it.get("offer_id", ""),
            "1688标题": it.get("title", ""),
            "采购价": it.get("price_min"),
            "48h揽收": None,
            "支持铺货平台": "一件代发" if it.get("dropship") else "",
            "支持拼多多": False,
            "供应商": it.get("supplier", ""),
            "详情链接": f"https://detail.1688.com/offer/{it.get('offer_id')}.html",
        })
    return rows


def main(expand: int = 8, limit: int = 120) -> None:
    seeds = [x.strip() for x in SEEDS.read_text(encoding="utf-8").splitlines() if x.strip()]
    print("种子:", len(seeds), " 扩散:", expand, " 上限:", limit)
    items = collect(seeds, expand, limit)
    for it in items:
        it["score"] = score(it)
    items.sort(key=lambda x: -x["score"])
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(items, ensure_ascii=False, indent=1), encoding="utf-8")
    print("候选:", len(items), "→", OUT)

    try:
        from openpyxl import Workbook
        from openpyxl.styles import Font, PatternFill
        wb = Workbook(); ws = wb.active; ws.title = "选品候选"
        hdr = ["得分", "offer_id", "标题", "最低价", "最高价", "供应商", "面料", "成分", "厚薄", "成交", "链接"]
        ws.append(hdr)
        for c in ws[1]:
            c.font = Font(bold=True); c.fill = PatternFill("solid", fgColor="DDEBF7")
        for it in items[:200]:
            ws.append([it["score"], it["offer_id"], it["title"][:60], it["price_min"],
                       it["price_max"], it["supplier"], it["fabric"], it["material"],
                       it["thickness"], it["sold"], f"https://detail.1688.com/offer/{it['offer_id']}.html"])
        for col, w in zip("ABCDEFGHIJK", (6, 16, 46, 9, 9, 22, 12, 18, 8, 9, 46)):
            ws.column_dimensions[col].width = w
        xlsx = OUT.with_suffix(".xlsx")
        wb.save(xlsx)
        print("Excel:", xlsx)
    except Exception as e:  # noqa: BLE001
        print("Excel 生成失败:", e)


if __name__ == "__main__":
    exp, lim = 8, 120
    if "--expand" in sys.argv:
        exp = int(sys.argv[sys.argv.index("--expand") + 1])
    if "--max" in sys.argv:
        lim = int(sys.argv[sys.argv.index("--max") + 1])
    main(exp, lim)
