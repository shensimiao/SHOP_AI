"""把拼多多买家的退回运单号自动填回 1688 的「待寄回退货」。

链路：1688 退款单 → 退款单上的 orderId → 拼多多售后单 → 退回运单号 → 填写表单

1688 数据来自 `s1688_dispute`（抓 dispute 接口），比截图 OCR 可靠得多；
表单在 closed shadow root 里，只能靠 CDP 坐标点击 + Input.insertText 输入。
"""
from __future__ import annotations

import json
import re
import time

from ..core import config, db
from ..core.logging import log, warn

# 快递公司名映射：拼多多给的是运单号前缀，1688 要填公司名
COURIER = {
    "YT": "圆通速递", "JT": "极兔速递", "ZTO": "中通快递", "STO": "申通快递",
    "YD": "韵达快递", "SF": "顺丰速运", "JD": "京东快递", "EMS": "EMS",
    "DBL": "德邦快递", "YTO": "圆通速递",
}


def guess_courier(tracking: str) -> str:
    """判断快递公司。

    规则（店主确认过）：纯数字运单号 = EMS。
    1688 的物流公司是下拉选择，号码本身不会反查公司，
    所以必须靠前缀或这条规则。
    """
    t = (tracking or "").upper().strip()
    if not t:
        return ""
    if re.fullmatch(r"\d{8,}", t):
        return "EMS"
    m = re.match(r"([A-Z]{2,4})(\d{8,})", t)
    if m:
        return COURIER.get(m.group(1), "")
    return ""


def build_plan() -> list[dict]:
    """拼接 1688 卡片 + 拼多多退回物流，产出可填写的清单。"""
    db.init()
    cards = json.loads(
        (config.DATA / "1688_dispute_waitBuyerSend.json").read_text(encoding="utf-8"))
    match = json.loads((config.DATA / "1688_match.json").read_text(encoding="utf-8"))

    order2as: dict[str, list[str]] = {}
    for as_no, d in match.items():
        oid = str(d.get("order_id") or "")
        if oid:
            order2as.setdefault(oid, []).append(as_no)

    as_rows = {r["aftersale_no"]: r for r in db.rows("SELECT * FROM pdd_aftersale")}

    out = []
    for c in cards:
        oid = str(c["order_id"])
        as_list = order2as.get(oid) or []
        as_no = as_list[0] if as_list else ""
        ret = (as_rows.get(as_no, {}).get("return_express") or "")
        ret = ret.replace("编辑", "").strip()
        out.append({
            "refund_id": c["refund_id"],
            "order_id": oid,
            "title": c.get("title") or "",
            "goods": c.get("goods") or "",
            "amount": (float(c.get("apply_goods_fee") or 0)) / 100.0,
            "aftersale_no": as_no,
            "return_express": ret,
            "courier": guess_courier(ret),
            "ready": bool(ret),
            "buttons": c.get("buttons") or [],
        })
    return out


def _norm(s: str) -> str:
    return re.sub(r"[\s，。、；：！？,.;:!?「」（）()]", "", s or "")


def submit_one(page, card: dict, dry_run: bool = True) -> dict:
    """在一张卡片上点「自行寄回」，填物流公司 + 运单号。"""
    from . import refund_submit as R

    if not card["ready"]:
        return {"ok": False, "error": "缺拼多多退回运单号"}

    # 1) 找这张卡片的「自行寄回」按钮：靠退款单号定位它所在的行
    items = R._ocr(page, config.SHOTS / f"card-{card['refund_id'][-6:]}.png")
    tq = next((i for i in items if card["refund_id"] in i["t"]), None)
    if not tq:
        return {"ok": False, "error": "页面上没找到这张卡片的退款单号"}
    # 按钮在同一张卡片的右侧、比单号略低
    cands = [i for i in items
             if i["t"] == "自行寄回" and i["y"] > tq["y"] - 10]
    if not cands:
        return {"ok": False, "error": "没找到「自行寄回」按钮"}
    # 取纵向最接近的那一个
    btn = min(cands, key=lambda i: abs(i["y"] - tq["y"]))
    R._click(page, btn["x"], btn["y"])
    page.evaluate("new Promise(r=>setTimeout(r,4000))")

    # 2) 表单：物流公司 / 退货运单号
    items = R._ocr(page, config.SHOTS / f"form-{card['refund_id'][-6:]}.png")
    lab_co = next((i for i in items if "物流公司" in i["t"]), None)
    lab_no = next((i for i in items if "退货运单号" in i["t"]), None)
    if not (lab_co and lab_no):
        return {"ok": False, "error": "表单没打开（找不到物流公司/退货运单号）"}

    # 输入框从标签右侧约 85px 起。之前用 +60/+70 落到了标签区，
    # 结果焦点还停在「物流公司」，运单号被输入进公司名里。
    def _field(lab):
        return (lab["x"] + 105, lab["y"] - 6)

    R._click(page, *_field(lab_co))
    R._type(page, card["courier"] or "圆通速递")
    time.sleep(1.2)

    # 物流公司是「搜索 + 下拉选择」控件：光按回车不算选中，
    # 必须点下拉里那一项，否则提交不生效（EMS 两笔就是这么失败的，
    # 而极兔、圆通因为按回车时恰好命中了第一项才成功）。
    opts = R._ocr(page, config.SHOTS / f"drop-{card['refund_id'][-6:]}.png")
    want = (card["courier"] or "圆通速递").replace("速递", "").replace("快递", "")
    pick = None
    for o in opts:
        if o["y"] <= lab_co["y"] + 8 or o["x"] < lab_co["x"] + 40:
            continue
        if want and want in o["t"]:
            pick = o
            break
    if pick:
        R._click(page, pick["x"], pick["y"])
        log(f"  选中下拉项「{pick['t']}」", "returnfill")
        time.sleep(0.8)
    else:
        page.send("Input.dispatchKeyEvent", {"type": "keyDown", "key": "Enter",
                                             "code": "Enter", "windowsVirtualKeyCode": 13})
        page.send("Input.dispatchKeyEvent", {"type": "keyUp", "key": "Enter",
                                             "code": "Enter", "windowsVirtualKeyCode": 13})
        time.sleep(0.6)

    R._click(page, *_field(lab_no))
    R._type(page, card["return_express"])

    # 退货说明：占位符写「内容在2-200字之间」，很可能是必填，
    # 空着点提交会被静默拦下（实测卡片仍留在待寄回列表）
    lab_desc = next((i for i in items if "退货说明" in i["t"]), None)
    if lab_desc:
        R._click(page, *_field(lab_desc))
        # 店主定的默认文案是「用户退货退款」，但只写这句提交不生效
        # （实测卡片仍留在待寄回）。带上运单号后第一次提交是成功的，
        # 所以以默认文案开头、后面补运单号。
        R._type(page, f"用户退货退款，退回运单号 {card['return_express']}")
    page.send("Input.dispatchKeyEvent", {"type": "keyDown", "key": "Tab",
                                         "code": "Tab", "windowsVirtualKeyCode": 9})
    page.send("Input.dispatchKeyEvent", {"type": "keyUp", "key": "Tab",
                                         "code": "Tab", "windowsVirtualKeyCode": 9})
    time.sleep(0.6)

    time.sleep(0.8)
    page.screenshot(str(config.SHOTS / f"filled-{card['refund_id'][-6:]}.png"))

    items = R._ocr(page, config.SHOTS / f"verify-{card['refund_id'][-6:]}.png")
    co_line = next((i["t"] for i in items if "极兔" in i["t"] or "圆通" in i["t"]
                    or "中通" in i["t"] or "申通" in i["t"] or "韵达" in i["t"]), "")
    has_number_in_co = bool(re.search(r"\d{8,}", co_line))
    tracking_ok = any(card["return_express"] in i["t"] for i in items)
    if has_number_in_co or not tracking_ok:
        return {"ok": False,
                "error": "填写校验不通过",
                "courier_field": co_line[:40],
                "tracking_found": tracking_ok}

    if dry_run:
        return {"ok": True, "filled": True, "dry_run": True,
                "courier": card["courier"], "tracking": card["return_express"]}

    # 3) 提交
    items = R._ocr(page, config.SHOTS / f"submit-{card['refund_id'][-6:]}.png")
    go = next((i for i in items if "确认退货凭证" in i["t"]), None)
    if not go:
        return {"ok": False, "error": "找不到提交按钮", "filled": True}
    R._click(page, go["x"], go["y"])
    page.evaluate("new Promise(r=>setTimeout(r,6000))")
    return {"ok": True, "submitted": True,
            "courier": card["courier"], "tracking": card["return_express"]}


def run(refund_ids: list[str] | None = None, dry_run: bool = True,
        limit: int = 1) -> dict:
    from ..browser.edge import Edge
    from ..browser import jspage

    plan = build_plan()
    todo = [c for c in plan if c["ready"]]
    if refund_ids:
        todo = [c for c in todo if c["refund_id"] in refund_ids]
    todo = todo[:limit]

    if not todo:
        return {"ok": False, "error": "没有可填写的卡片"}

    url = ("https://air.1688.com/app/ctf-page/trade-order-list/"
           "buyer-order-list.html?page=1&pageSize=10"
           "&default-view=afterSaleException&tab=afterSales&subTab=waitBuyerSend")

    edge = Edge(headless=True, port=9565)
    edge.start()
    results = []
    try:
        page = edge.page("about:blank")
        page.send("Emulation.setDeviceMetricsOverride",
                  {"width": 1600, "height": 1000,
                   "deviceScaleFactor": 1, "mobile": False})
        jspage.inject_cookies(page, "1688")
        page.goto(url, wait="domcontentloaded", timeout=55)
        page.wait_ready(32)
        page.evaluate("new Promise(r=>setTimeout(r,12000))")
        for _ in range(3):
            k = page.evaluate(jspage.DISMISS_JS) or 0
            if not k:
                break
            page.evaluate("new Promise(r=>setTimeout(r,1000))")

        for card in todo:
            # 每笔都重新打开列表：提交成功后卡片会从「待寄回」里消失，
            # 页面不刷新的话后面几笔按坐标就找不到自己的退款单号了。
            try:
                page.goto(url, wait="domcontentloaded", timeout=55)
                page.wait_ready(30)
                page.evaluate("new Promise(r=>setTimeout(r,9000))")
                for _ in range(3):
                    k = page.evaluate(jspage.DISMISS_JS) or 0
                    if not k:
                        break
                    page.evaluate("new Promise(r=>setTimeout(r,900))")
            except Exception as e:  # noqa: BLE001
                warn(f"刷新页面失败: {e}", "returnfill")

            log(f"填 {card['refund_id']} → {card['courier'] or '?'} {card['return_express']}",
                "returnfill")
            if not card["courier"]:
                results.append({**card, "ok": False,
                                "error": "运单号无法判断快递公司，需人工确认"})
                continue
            try:
                results.append({**card, **submit_one(page, card, dry_run=dry_run)})
            except Exception as e:  # noqa: BLE001
                results.append({**card, "ok": False, "error": str(e)[:200]})
            time.sleep(2)
    finally:
        edge.stop()

    return {"ok": all(r.get("ok") for r in results),
            "count": len(results), "results": results}
