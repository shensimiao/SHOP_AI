"""定价测算：按 PDD 推广 ROI 口径（推广费 = 售价 / ROI）算利润与保本价。

店主口径（2026-11-12）：推广费一般按商品销售价的一半计算，即 ROI 2.0。

用法：
    py -m pdd_workbench.engine.pricing 5.5 6.5 --roi 2.0
    py -m pdd_workbench.engine.pricing 5.5 --prices 39.9 44.9 49.9
"""
from __future__ import annotations

import sys

FREIGHT = 4.0        # 快递
FEE_RATE = 0.006     # 技术服务费
RETURN_RATE = 0.40   # 退货率（丝袜类保守值）


def profit(price: float, cost: float, roi: float = 2.0,
           freight: float = FREIGHT, fee: float = FEE_RATE,
           ret: float = RETURN_RATE, goods_loss: float = 1.0) -> float:
    ad = price / roi
    gross = price - cost - freight - fee * price - ad
    loss = ret * (freight + fee * price + goods_loss * cost)
    return round(gross - loss, 2)


def breakeven(cost: float, roi: float = 2.0) -> float:
    lo, hi = 1.0, 2000.0
    for _ in range(80):
        mid = (lo + hi) / 2
        if profit(mid, cost, roi) < 0:
            lo = mid
        else:
            hi = mid
    return round(hi, 1)


def table(cost: float, roi: float = 2.0, prices: list[float] | None = None) -> dict:
    prices = prices or [29.9, 34.9, 39.9, 44.9, 49.9, 59.9, 69.9]
    return {
        "cost": cost, "roi": roi, "breakeven": breakeven(cost, roi),
        "rows": [{"price": p, "profit": profit(p, cost, roi),
                  "margin": round(profit(p, cost, roi) / p * 100, 1)} for p in prices],
    }


if __name__ == "__main__":
    import json

    args = sys.argv[1:]
    roi = 2.0
    if "--roi" in args:
        roi = float(args[args.index("--roi") + 1])
        args = args[:args.index("--roi")] + args[args.index("--roi") + 2:]
    prices = None
    if "--prices" in args:
        i = args.index("--prices")
        prices = [float(x) for x in args[i + 1:] if not x.startswith("-")]
        args = args[:i]
    costs = [float(a) for a in args if not a.startswith("-")] or [5.5]
    for c in costs:
        print(json.dumps(table(c, roi, prices), ensure_ascii=False))
