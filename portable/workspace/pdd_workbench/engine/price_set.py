"""铺货之后的批量改价：按 ROI 2.0 + 目标毛利 20% 算价，写「修改价格」对话框。

店主口径（2026-11-12）：推广费 = 售价/2（ROI 2.0），退货率 40%，快递 4 元。
价格 = 解 profit(p)/p = 目标毛利，向上取到 x.9。
"""
from __future__ import annotations

import json
import time

from ..core import cdp as C
from ..core.logging import log, warn

MARGIN = 0.20
FREIGHT = 4.0
FEE_RATE = 0.006
RETURN_RATE = 0.40
PORT = 9600


def target_price(cost: float, margin: float = MARGIN) -> float:
    """profit(p) = p(1 - fee - 0.5 - ret*fee) - ret*freight - ret*cost - freight"""
    a = 1 - FEE_RATE - 0.5 - RETURN_RATE * FEE_RATE
    b = RETURN_RATE * FREIGHT + RETURN_RATE * cost + FREIGHT
    p = b / (a - margin)
    # 向上取到 x.9
    return round(int(p) + 0.9, 1)


def plan(rows: list[dict], margin: float = MARGIN) -> list[dict]:
    out = []
    seen = set()
    for r in rows:
        oid = str(r.get("offerId") or "")
        cost = r.get("采购价")
        if not oid or oid in seen or not isinstance(cost, (int, float)) or cost <= 0:
            continue
        seen.add(oid)
        out.append({"offer_id": oid, "title": (r.get("1688标题") or "")[:40],
                    "cost": round(float(cost), 2), "price": target_price(float(cost), margin)})
    return out


# ---------------------------------------------------------------- UI

def _page():
    for t in C.list_targets(PORT):
        if t.get("type") == "page" and "goods_list" in (t.get("url") or ""):
            return C.connect_target(PORT, t["id"])
    return None


def _rows_js() -> str:
    return r"""(() => JSON.stringify([...document.querySelectorAll('tr')].map(tr=>{
      const t=(tr.innerText||'').replace(/\s+/g,' ').trim();
      if(t.length<20) return null;
      const id=(t.match(/ID:\s*(\d+)/)||[])[1]||'';
      const code=(t.match(/商品编码[:：]\s*(\d+)/)||[])[1]||'';
      return {goods_id:id, offer_id:code, text:t.slice(0,120)};
    }).filter(Boolean)))()"""


def snapshot(p) -> list[dict]:
    return json.loads(p.evaluate(_rows_js()) or "[]")


def click_modify_price(p, offer_id: str) -> bool:
    """点某行价格列的「修改价格」。"""
    js = r"""(() => {
      const rows=[...document.querySelectorAll('tr')];
      for(const tr of rows){
        const t=(tr.innerText||'').replace(/\s+/g,' ').trim();
        if(!t.includes('商品编码')) continue;
        const m=t.match(/商品编码[:：]\s*(\d+)/);
        if(!m || m[1]!==%s) continue;
        const btn=[...tr.querySelectorAll('span,a,button,div')].find(e=>{
          if((e.textContent||'').trim()!=='修改价格') return false;
          const b=e.getBoundingClientRect(); return b.width>0&&b.height>0;});
        if(!btn) return 'no-btn';
        btn.click(); return 'clicked';
      }
      return 'no-row';
    })()""" % json.dumps(offer_id)
    return p.evaluate(js) == "clicked"
