from pdd_workbench.core import db
from pdd_workbench.engine import erp_check

db.init()
rows = {r["aftersale_no"]: r for r in db.rows("SELECT * FROM erp_aftersale")}
st = erp_check.load_1688_status()

wait_recv, refunding = [], []
for d in erp_check.run()["detail"]:
    if d["bucket"] != "ERP已退_1688未退":
        continue
    r = rows[d["aftersale_no"]]
    item = dict(
        aftersale=d["aftersale_no"], oid=d["order_1688"],
        st1688=d["status_1688"], erp=r.get("platform_status"),
        amount=float(r.get("refund_amount") or 0),
        tracking=r.get("tracking_no") or "",
        shipped=(r.get("ship_time") or "")[:10],
        goods=(r.get("goods_name") or "")[:18],
    )
    (wait_recv if "待收货" in (d["status_1688"] or "") else refunding).append(item)

wait_recv.sort(key=lambda x: -x["amount"])
refunding.sort(key=lambda x: -x["amount"])

print(f"== 1688「待收货」，需先确认收货 {len(wait_recv)} 单 ¥{sum(i['amount'] for i in wait_recv):.2f}")
for i in wait_recv:
    print(f"  {i['oid']}  ¥{i['amount']:<7} 运单{i['tracking']} 发货{i['shipped']}  PDD单{i['aftersale']}")
print(f"\n== 1688「退款中」，等供应商 {len(refunding)} 单 ¥{sum(i['amount'] for i in refunding):.2f}")
for i in refunding:
    print(f"  {i['oid']}  ¥{i['amount']:<7} 运单{i['tracking']}  PDD单{i['aftersale']}")
