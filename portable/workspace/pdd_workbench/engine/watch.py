"""售后订单自动同步守护（试运行）。

每隔 N 秒做一轮：
  1. 抓拼多多全部订单（含售后状态）
  2. 对已匹配的 1688 订单刷新状态（只刷未完结的，省时间也省风控额度）
  3. 跑运单核对
  4. 把结果追加到 logs/watch-YYYYMMDD.log，并在 logs/snapshots/ 留一份快照

**只读**：不做任何提交动作（不点同意退款、不提交 1688 售后）。
任何异常都记日志后继续下一轮，不让一个错误把整晚的守护停掉。
"""
from __future__ import annotations

import json
import time
from datetime import datetime, timedelta

from ..core import config, db
from ..core.logging import log, warn

SNAP_DIR = config.LOGS / "snapshots"
SNAP_DIR.mkdir(parents=True, exist_ok=True)


def _log_path() -> "object":
    return config.LOGS / f"watch-{datetime.now():%Y%m%d}.log"


def _append(msg: str) -> None:
    line = f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {msg}"
    print(line, flush=True)
    try:
        with open(_log_path(), "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


def pdd_login_ok() -> bool:
    """用 HTTP 探一下后台是否还认得我们。

    登录态失效时 /orders/list 会 302 到 /login/?redirectUrl=...
    这比等浏览器抓完再发现空结果快得多。
    """
    from ..core.http import Session

    try:
        with Session("pinduoduo", min_interval=0, max_pages=10) as s:
            final, body, _st = s.fetch(
                "https://mms.pinduoduo.com/orders/list",
                check_block=False)
        # 未登录时返回的是登录页壳（约 6KB，含「扫码登录」）
        if "/login" in final or "扫码登录" in body:
            return False
        return len(body) > 20000
    except Exception:  # noqa: BLE001
        return False


def _sync_orders() -> dict:
    from ..browser import pddorder
    from ..browser.edge import Edge

    if not pdd_login_ok():
        return {"error": "login_expired",
                "hint": "拼多多后台登录态失效，需要重新扫码：cli login pdd"}

    edge = Edge(headless=True, port=9533)
    edge.start()
    try:
        rows = pddorder.collect(edge, 9533)
    finally:
        edge.stop()

    if not rows:
        return {"error": "empty_result",
                "hint": "抓到 0 条，可能是登录态掉了或页面结构变了"}


    norm = []
    for it in rows:
        norm.append({
            "order_no": it.get("order_sn"),
            "goods_name": it.get("goods_name"),
            "amount": (it.get("order_amount") or 0) / 100.0 if it.get("order_amount") else None,
            "qty": it.get("goods_number"),
            "status": it.get("order_status_str"),
            "ship_time": str(it.get("shipping_time") or ""),
            "tracking_no": it.get("tracking_number") or "",
            "express_co": it.get("shipping_name") or "",
            "receiver": it.get("receive_name") or "",
            "refund_amount": (it.get("refund_amount") or 0) / 100.0
            if it.get("refund_amount") else None,
            "as_status": it.get("after_sales_status") or "",
            "raw": it,
        })
    before = db.one("SELECT COUNT(*) n FROM pdd_orders")["n"]
    db.upsert_pdd_order(norm)
    after = db.one("SELECT COUNT(*) n FROM pdd_orders")["n"]
    return {"fetched": len(norm), "before": before, "after": after,
            "with_tracking": sum(1 for r in norm if r["tracking_no"])}


def _refresh_1688(limit: int = 20) -> dict:
    """只刷新还没有最终结果的 1688 单。"""
    from ..browser.edge import Edge
    from ..engine import match

    details = {}
    try:
        details = json.loads(
            (config.DATA / "1688_match.json").read_text(encoding="utf-8")) or {}
    except (OSError, json.JSONDecodeError):
        details = {}

    final = {"退款成功", "交易关闭", "已退款"}
    pending = [k for k, v in details.items()
               if (v.get("status") or "") not in final]
    if not pending:
        return {"checked": 0, "note": "全部已完结"}

    # 临时把已完结的写回，保证 match 不会重复查
    by_tracking = {}
    for as_no in pending[:limit]:
        d = details.get(as_no) or {}
        if d.get("tracking"):
            by_tracking[as_no] = d["tracking"]

    edge = Edge(headless=True, port=9472)
    edge.start()
    changed = []
    try:
        for as_no, tr in by_tracking.items():
            try:
                hit = match.lookup(edge, tr)
            except Exception as e:  # noqa: BLE001
                warn(f"{as_no} 刷新失败: {e}", "watch")
                continue
            if not hit:
                continue
            old = (details.get(as_no) or {}).get("status")
            new = hit.get("status")
            details[as_no] = {**details.get(as_no, {}), **hit,
                              "refreshed_at": datetime.now().strftime(
                                  "%Y-%m-%d %H:%M:%S")}
            if old != new:
                changed.append({"aftersale_no": as_no, "from": old, "to": new})
            time.sleep(6)
    finally:
        edge.stop()

    (config.DATA / "1688_match.json").write_text(
        json.dumps(details, ensure_ascii=False, indent=1), encoding="utf-8")
    return {"checked": len(by_tracking), "changed": changed}


def one_cycle() -> dict:
    from ..engine import crosscheck

    db.init()
    out = {"at": datetime.now().strftime("%Y-%m-%d %H:%M:%S")}
    try:
        out["orders"] = _sync_orders()
    except Exception as e:  # noqa: BLE001
        warn(f"订单同步失败: {e}", "watch")
        out["orders"] = {"error": str(e)}

    if (out["orders"] or {}).get("error") == "login_expired":
        warn("拼多多登录态失效，本轮跳过订单同步（已入库数据仍用于核对）", "watch")

    try:
        out["refresh1688"] = _refresh_1688()
    except Exception as e:  # noqa: BLE001
        warn(f"1688 刷新失败: {e}", "watch")
        out["refresh1688"] = {"error": str(e)}

    try:
        r = crosscheck.run()
        out["crosscheck"] = r["summary"]
    except Exception as e:  # noqa: BLE001
        warn(f"核对失败: {e}", "watch")
        out["crosscheck"] = {"error": str(e)}

    snap = SNAP_DIR / f"snap-{datetime.now():%Y%m%d-%H%M%S}.json"
    try:
        snap.write_text(json.dumps(out, ensure_ascii=False, indent=1),
                        encoding="utf-8")
    except OSError:
        pass
    out["snapshot"] = str(snap)
    return out


def run(until: str = "21:00", interval: int = 1800,
        max_cycles: int | None = None) -> dict:
    now = datetime.now()
    hh, mm = (int(x) for x in until.split(":"))
    deadline = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
    if deadline <= now:
        raise ValueError(f"截止时间 {until} 已过，请给一个未来的时间")

    _append(f"=== 守护启动 · 每 {interval//60} 分钟一轮 · 截止 {deadline:%Y-%m-%d %H:%M} ===")
    cycles = 0
    while datetime.now() < deadline:
        if max_cycles is not None and cycles >= max_cycles:
            break
        cycles += 1
        _append(f"--- 第 {cycles} 轮开始 ---")
        try:
            r = one_cycle()
            o = r.get("orders") or {}
            c = r.get("crosscheck") or {}
            g = r.get("refresh1688") or {}
            if "error" in o:
                _append(f"  订单同步失败: {o['error'][:80]}")
            else:
                _append(f"  订单 {o['after']} 条（本轮抓到 {o['fetched']}，"
                        f"有运单 {o['with_tracking']}）")
            _append(f"  1688 刷新 {g.get('checked', 0)} 单，状态变化 "
                    f"{len(g.get('changed') or [])} 条")
            for ch in (g.get("changed") or []):
                _append(f"    {ch['aftersale_no']}: {ch['from']} → {ch['to']}")
            if "error" not in c:
                _append(f"  核对：异常 {c.get('异常_1688退PDD没退', 0)} / "
                        f"待补 {c.get('待补申请_PDD退1688没退', 0)} / "
                        f"退款中 {c.get('1688处理中', 0)} / "
                        f"闭环 {c.get('正常闭环', 0)}")
        except Exception as e:  # noqa: BLE001
            _append(f"  本轮异常: {e}")

        remain = (deadline - datetime.now()).total_seconds()
        if remain <= 0:
            break
        sleep_s = min(interval, remain)
        _append(f"  休眠 {int(sleep_s)} 秒")
        time.sleep(sleep_s)

    _append(f"=== 守护结束 · 共 {cycles} 轮 ===")
    return {"cycles": cycles, "log": str(_log_path())}
