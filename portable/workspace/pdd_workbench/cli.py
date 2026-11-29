"""命令行入口。

  python -m pdd_workbench.cli doctor              环境自检
  python -m pdd_workbench.cli login 1688|pdd      打开浏览器登录并保存 cookie
  python -m pdd_workbench.cli collect detail ID…  抓 1688 详情
  python -m pdd_workbench.cli collect import FILE 从文件导入 1688 商品 ID 并抓详情
  python -m pdd_workbench.cli sync aftersale      同步拼多多售后单（浏览器）
  python -m pdd_workbench.cli sync import FILE    从 JSON/CSV 导入售后单
  python -m pdd_workbench.cli select              选品打分 + 出表
  python -m pdd_workbench.cli distribute          生成铺货草稿 + 出表
  python -m pdd_workbench.cli reconcile           售后对账 + 出表
  python -m pdd_workbench.cli refund              小额自动同意（默认干跑）
  python -m pdd_workbench.cli client elevate      启动提权 worker（客户端自动化用）
  python -m pdd_workbench.cli client scrape       用 OCR 抓客户端售后列表
  python -m pdd_workbench.cli all                 一键：sync → reconcile → select → distribute
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .core import config, db
from .core.logging import error, log, record, warn


# ---------------------------------------------------------------- doctor

def cmd_doctor(args) -> int:
    from .core import cookies
    print("=" * 64)
    print(" 拼多多工作台 · 环境自检")
    print("=" * 64)

    ok = True
    print(f"\n[目录] {config.ROOT}")
    for d in (config.DATA, config.OUT, config.LOGS, config.PROFILES):
        print(f"   {'✓' if d.exists() else '✗'} {d.name}/")

    print("\n[依赖]")
    for mod, pipname, need in [
        ("openpyxl", "openpyxl", True),
        ("PIL", "Pillow", True),
        ("rapidocr_onnxruntime", "rapidocr-onnxruntime", False),
    ]:
        try:
            __import__(mod)
            print(f"   ✓ {mod}")
        except ImportError:
            print(f"   {'✗' if need else '○'} {mod} (pip install {pipname})")
            if need:
                ok = False

    print("\n[Edge]")
    from .browser.edge import find_edge
    exe = find_edge()
    print(f"   {'✓' if exe else '✗'} {exe or '未找到 msedge.exe'}")
    if not exe:
        ok = False

    print("\n[cookie]")
    for site in ("1688", "pinduoduo"):
        ck = cookies.load(site)
        age = cookies.age_hours(site)
        state = "✓ 已登录" if cookies.has_login(site) else "○ 无登录态"
        print(f"   {site:10} {state}  {len(ck)} 条"
              + (f"  保存于 {age:.1f}h 前" if age else ""))
    if not cookies.has_login("1688"):
        warn_ = "   → 运行: python -m pdd_workbench.cli login 1688"
        print(warn_)

    print("\n[拼多多客户端]")
    try:
        from .pdd import client
        hwnd = client.find_window()
        if hwnd:
            x, y, w, h = client.window_rect(hwnd)
            print(f"   ✓ 找到窗口 hwnd={hwnd} {w}x{h} @({x},{y})")
            print(f"   {'✓' if client.worker_alive() else '○'} 提权 worker "
                  f"{'在线' if client.worker_alive() else '未启动'}")
            if not client.worker_alive():
                print("     客户端自动化需: cli client elevate（会弹一次 UAC）")
        else:
            print("   ○ 未找到拼多多工作台窗口（客户端没开）")
    except Exception as e:  # noqa: BLE001
        print(f"   ✗ {e}")

    print("\n[数据库]")
    try:
        db.init()
        for t in ("offers", "pdd_aftersale", "supp_orders", "drafts", "actions"):
            r = db.one(f"SELECT COUNT(*) n FROM {t}")
            print(f"   {t:14} {r['n'] if r else 0:>6} 行")
    except Exception as e:  # noqa: BLE001
        print(f"   ✗ {e}")
        ok = False

    print("\n" + "=" * 64)
    print(" 结论：", "环境就绪" if ok else "有未满足项，见上")
    print("=" * 64)
    return 0 if ok else 1


# ---------------------------------------------------------------- login

def cmd_reconcile(args) -> int:
    """一键对账：登录 → 导出账单 → 导入 ERP → 读利润。"""
    from .engine import full_reconcile as FR
    r = FR.run(days=args.days, notify=not args.no_notify)
    print(json.dumps(r, ensure_ascii=False, indent=1))
    return 0 if r.get("ok") else 1


def cmd_bill(args) -> int:
    from .engine import bill as B
    if args.action == "open":
        print(json.dumps(B.open_page(), ensure_ascii=False))
        return 0
    if args.action == "import":
        from .engine import bill_import as BI
        if not args.file:
            error("需要 --file 指定 CSV")
            return 2
        r = BI.import_csv(args.file)
        print(json.dumps(r, ensure_ascii=False, indent=1))
        return 0 if r.get("ok") else 1

    if args.action == "export":
        r = B.export(days_back=args.days)
        print(json.dumps(r, ensure_ascii=False, indent=1))
        return 0 if r.get("ok") else 1
    return 2


def cmd_profit(args) -> int:
    from .engine import profit as P
    if args.action == "open":
        ok = P.open_report()
        r = P.read() if ok else {"ok": False, "error": "没能打开利润报表"}
    else:
        r = P.read(shot="cli-profit.png")
    print(json.dumps(r, ensure_ascii=False, indent=1))
    return 0 if r.get("ok") else 1


def cmd_login(args) -> int:
    from .browser.edge import Edge, ensure_logged_in
    site = args.site

    if site == "1688":
        url = "https://www.1688.com/"
        logged, login = "我的阿里", "请登录"
    elif site in ("pdd", "pinduoduo"):
        site = "pinduoduo"
        url = "https://mms.pinduoduo.com/"
        logged, login = "商品管理", "登录"
    else:
        error(f"未知站点 {site}")
        return 2

    log(f"打开 {url}（有窗口，请在弹出的窗口里扫码/登录）", "login")
    edge = Edge(headless=False, port=9412)
    edge.start()
    try:
        if site == "pinduoduo":
            # 拼多多的登录态用 cookie 判定更可靠：页面文字会随版本变化，
            # 但 PASS_ID / SUB_PASS_ID 这类鉴权 cookie 名字很稳定。
            # 打开订单页判定：根路径 mms.pinduoduo.com/ 是公开宣传页，
            # 不含 /login 并不代表已登录。只有订单页真的渲染出来才算成功。
            page = edge.page("about:blank")
            probe = "https://mms.pinduoduo.com/orders/list"
            page.goto(probe, wait="domcontentloaded", timeout=60)
            page.wait_ready(35)
            ok = False
            t0 = __import__("time").time()
            while __import__("time").time() - t0 < args.timeout:
                try:
                    txt = page.text() or ""
                except Exception:
                    txt = ""
                if "全部订单" in txt and "扫码登录" not in txt:
                    ok = True
                    break
                __import__("time").sleep(4)
            try:
                page.close()
            except Exception:
                pass
            if not ok:
                warn(f"等了 {int(args.timeout)} 秒还没检测到登录态")
                return 1
        else:
            ok = ensure_logged_in(edge, url, logged, login, interactive=True,
                                  timeout=args.timeout)
            if not ok:
                warn("登录未完成或超时")
                return 1

        cks = edge.cookies()
        from .core import cookies as CK
        f = CK.save(site, cks)
        log(f"已保存 {len(cks)} 条 cookie → {f}", "login")
        return 0
    finally:
        edge.stop()


# ---------------------------------------------------------------- collect

def cmd_collect(args) -> int:
    from .browser.s1688 import Collector, load_offer_ids_from_file
    from .core import cookies as CK
    from .core.http import Blocked

    db.init()
    if not CK.has_login("1688"):
        warn("1688 无登录态，先跑 `cli login 1688`")

    if args.action == "import":
        # 兼容两种写法：collect import x.txt （位置参数）
        #             collect import --file x.txt
        path = args.file or (args.ids[0] if args.ids else "")
        if not path:
            error("需要指定 ID 文件，例如 collect import data/offerids.txt")
            return 2
        ids = load_offer_ids_from_file(path)
        if not ids:
            error(f"从 {path} 没读到商品 ID")
            return 2
        log(f"从文件导入 {len(ids)} 个商品 ID", "collect")
    else:
        ids = args.ids or []
        if not ids:
            error("需要 offer ID，或使用 collect import <file>")
            return 2

    try:
        with Collector() as c:
            rows = c.details(ids)
    except Blocked as e:
        error(f"1688 风控拦截：{e}")
        return 3

    log(f"成功抓取 {len(rows)}/{len(ids)} 个商品", "collect")
    return 0 if rows else 1


# ---------------------------------------------------------------- sync

def cmd_sync(args) -> int:
    db.init()
    if args.target in ("aftersale", "售后"):
        from .browser import pddmms
        from .browser.edge import Edge

        if args.file:
            return _import_aftersale(Path(args.file))

        log("用浏览器同步拼多多售后单", "sync")
        edge = Edge(headless=not args.show, port=9413)
        try:
            edge.start()
            rows = pddmms.collect_via_browser(edge, max_pages=args.pages)
            n = pddmms.save(rows)
            log(f"同步完成，入库 {n} 条", "sync")
            return 0 if n else 1
        finally:
            edge.stop()

    if args.target in ("pdd-orders", "pdd订单", "pdd单"):
        from .browser import importer
        if args.file:
            r = importer.import_pdd_orders(args.file)
            print(f"\n导入 {r['imported']} 条 PDD 订单，其中有运单号 {r.get('with_tracking', 0)} 条")
            print(f"列映射: {sorted(r.get('columns', {}))}")
            return 0 if r["imported"] else 1

        from .browser import pddorder
        from .browser.edge import Edge
        log("用浏览器抓拼多多全部订单", "sync")
        edge = Edge(headless=not args.show, port=9533)
        edge.start()
        try:
            rows = pddorder.collect(edge, 9533)
        finally:
            edge.stop()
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
                "express_co": it.get("shipping_name") or it.get("express_co") or "",
                "receiver": it.get("receive_name") or "",
                "refund_amount": (it.get("refund_amount") or 0) / 100.0
                if it.get("refund_amount") else None,
                "as_status": it.get("after_sales_status") or "",
                "raw": it,
            })
        n = db.upsert_pdd_order(norm)
        with_t = sum(1 for r in norm if r["tracking_no"])
        print(f"\n入库 {n} 条 PDD 订单，其中有运单号 {with_t} 条")
        return 0 if n else 1

    if args.target in ("orders", "1688单", "采购单"):
        from .browser import importer, jspage
        from .browser.edge import Edge

        if args.file:
            importer.import_orders(args.file)
            return 0

        log("用浏览器同步 1688 买家订单/退款", "sync")
        edge = Edge(headless=not args.show, port=9414)
        try:
            edge.start()
            rows = jspage.collect_1688_orders(edge, pages=args.pages)
            n = db.upsert_supp_order(rows)
            log(f"1688 订单入库 {n} 条", "sync")
            if n == 0:
                warn("没抓到订单。1688 订单页是虚拟滚动微前端，"
                     "建议用页面上的「导出当前条件」下载表格，再执行：\n"
                     "  python -m pdd_workbench.cli sync orders --file 导出.xlsx",
                     "sync")
            return 0 if n else 1
        finally:
            edge.stop()

    error(f"未知同步目标 {args.target}")
    return 2


def _import_aftersale(path: Path) -> int:
    from .browser import pddmms
    if not path.exists():
        error(f"文件不存在: {path}")
        return 2
    txt = path.read_text(encoding="utf-8", errors="replace")
    rows: list[dict] = []
    if path.suffix.lower() == ".json":
        data = json.loads(txt)
        if isinstance(data, dict):
            data = data.get("rows") or data.get("data") or []
        rows = data
    elif path.suffix.lower() == ".csv":
        import csv
        import io
        rows = list(csv.DictReader(io.StringIO(txt)))
    else:
        error("只支持 .json / .csv")
        return 2
    n = pddmms.collect_via_client(rows)
    log(f"从文件导入 {n} 条售后单", "sync")
    return 0


# ---------------------------------------------------------------- 三个业务命令

def cmd_select(args) -> int:
    from . import engine
    from .engine import select
    db.init()
    rows = select.run(limit=args.limit)
    if not rows:
        return 1
    if args.excel:
        select.write_excel(rows)
    top = rows[:10]
    print(f"\n{'排名':<4}{'评分':<7}{'结论':<7}{'成本':<8}{'到手':<8}{'销量':<9}标题")
    for i, r in enumerate(top, 1):
        print(f"{i:<4}{r['score']:<7}{r['verdict']:<7}"
              f"{r['cost']:<8}{r['landed']:<8}{str(r['sold'] or '-'):<9}"
              f"{r['title'][:34]}")
    return 0


def cmd_distribute(args) -> int:
    from .engine import distribute
    db.init()
    drafts = distribute.run(limit=args.limit,
                            only_verdict="全部" if args.all else "可做")
    if not drafts:
        return 1
    if args.excel:
        distribute.write_excel(drafts)
    for d in drafts[:10]:
        print(f"  {d['draft_id']}  ¥{d['sell_price']:<8} {d['title'][:40]}")
    return 0


def cmd_reconcile(args) -> int:
    from .engine import reconcile
    db.init()
    result = reconcile.run(window_days=args.days)
    s = result.get("summary") or {}
    if not s.get("total"):
        return 1
    print(f"\n售后单 {s['total']} 条，退款合计 ¥{s['total_refund']}")
    print(f"待处理 {s['pending_n']} 条 (¥{s['pending_amount']})")
    print(f"已匹配 1688 {s['matched_n']} / 金额差异 {s['diff_n']} / "
          f"仅拼多多 {s['pdd_only_n']} / 仅1688 {s['supp_only_n']}")
    if args.excel:
        reconcile.write_excel(result)
    record("reconcile", s)
    return 0


def _now() -> str:
    from datetime import datetime as _dt
    return _dt.now().strftime("%Y-%m-%d %H:%M:%S")


def cmd_match(args) -> int:
    """用 PDD 发货快递单号在 1688 反查订单，建立映射。"""
    from .browser.edge import Edge
    from .engine import match
    db.init()
    edge = Edge(headless=not args.show, port=9472)
    edge.start()
    try:
        r = match.run(edge, limit=args.limit, interval=args.interval,
                      refresh=getattr(args, "refresh", False))
    finally:
        edge.stop()

    print(f"\n匹配完成：命中 {len(r['found'])} 条，未找到 {len(r['missing'])} 条")
    for x in r["found"]:
        cached = "（缓存）" if x.get("cached") else ""
        print(f"  ✓ {x['aftersale_no']}  运单 {x['tracking']}  →  1688 {x['order_id']}"
              f"  ¥{x.get('amount', '-')} {x.get('status', '')} {cached}")
    if r["missing"]:
        print("\n未找到（不要用金额猜，猜错会退错单）：")
        for x in r["missing"]:
            print(f"  ✗ {x['aftersale_no']}  运单 {x['tracking']}")
    print(f"\n映射已保存：{match.MAP_FILE}")
    return 0 if r["found"] else 1


def cmd_refund_submit(args) -> int:
    """在 1688 上自动填表并（可选）提交退款申请。"""
    from .engine import refund_submit, submit_plan
    db.init()
    plan = submit_plan.build()
    targets = [r for r in plan["rows"] if r["priority"] == 1 and r.get("order_1688")]
    if not targets:
        print("没有 P1（可立即发起退款）的单据")
        return 1

    mode = "半自动留窗（我填好，你点提交）" if args.hold else (
        "真正提交" if args.execute else "仅演练（不提交）")
    print(f"\n准备处理 {len(targets)} 单，模式：{mode}")
    for r in targets:
        print(f"  {r['aftersale_no']}  1688={r['order_1688']}  ¥{r['refund']}")

    if args.execute and not args.yes:
        print("\n⚠ 这会真的在 1688 提交退款申请，确认后再加 --yes")
        return 2

    res = refund_submit.run(plan, execute=args.execute, limit=args.limit,
                            hold=args.hold, hold_timeout=args.hold_timeout)
    print(f"\n完成 {len(res['results'])} 单，失败 {len(res['failed'])} 单")
    for r in res["results"]:
        if r.get("skipped"):
            print(f"  - {r['order_id']}  已提交过，跳过")
            continue
        flag = "已提交" if r.get("success") else (
            "已填好（待人工点提交）" if r.get("manual") else "提交未确认")
        amt = r.get("item_amount")
        frt = r.get("freight")
        tot = r.get("total")
        detail = (f"商品{amt}+运费{frt}={tot}" if amt is not None else "")
        print(f"  {'✓' if r.get('success') else '!'} {r['order_id']}  {flag}  {detail}")
    for f in res["failed"]:
        print(f"  ✗ {f['order_id']}  {f['error']}")
    return 0 if not res["failed"] else 1


def cmd_reconcile(args) -> int:
    """一键对账：登录 → 导出账单 → 导入 ERP → 读利润。"""
    from .engine import full_reconcile as FR
    r = FR.run(days=args.days, notify=not args.no_notify)
    print(json.dumps(r, ensure_ascii=False, indent=1))
    return 0 if r.get("ok") else 1


def cmd_bill(args) -> int:
    from .engine import bill as B
    if args.action == "open":
        print(json.dumps(B.open_page(), ensure_ascii=False))
        return 0
    if args.action == "import":
        from .engine import bill_import as BI
        if not args.file:
            error("需要 --file 指定 CSV")
            return 2
        r = BI.import_csv(args.file)
        print(json.dumps(r, ensure_ascii=False, indent=1))
        return 0 if r.get("ok") else 1

    if args.action == "export":
        r = B.export(days_back=args.days)
        print(json.dumps(r, ensure_ascii=False, indent=1))
        return 0 if r.get("ok") else 1
    return 2


def cmd_profit(args) -> int:
    from .engine import profit as P
    if args.action == "open":
        ok = P.open_report()
        r = P.read() if ok else {"ok": False, "error": "没能打开利润报表"}
    else:
        r = P.read(shot="cli-profit.png")
    print(json.dumps(r, ensure_ascii=False, indent=1))
    return 0 if r.get("ok") else 1


def cmd_login(args) -> int:
    from .engine import login as L
    if args.check:
        r = L.check()
        print(json.dumps(r, ensure_ascii=False))
        return 0 if r.get("ok") else 1
    r = L.qr_login(timeout=args.timeout)
    print(json.dumps(r, ensure_ascii=False, indent=1))
    return 0 if r.get("ok") else 1


def cmd_erp(args) -> int:
    """ERP 售后数据：导出 / 导入 / 核对。"""
    from .engine import erp_check, erp_export, erp_import

    if args.action == "export":
        r = erp_export.run()
        print(json.dumps(r, ensure_ascii=False, indent=1))
        return 0 if r.get("ok") else 1

    if args.action == "import":
        if not args.file:
            error("需要 --file 指定导出的 xlsx")
            return 2
        r = erp_import.import_file(args.file)
        print(json.dumps(r, ensure_ascii=False, indent=1))
        return 0 if r.get("imported") else 1

    if args.action == "knowledge":
        from .core import config as _cfg
        f = _cfg.DATA / "erp_knowledge.md"
        print(f.read_text(encoding="utf-8") if f.exists() else "还没有学习记录")
        return 0

    if args.action == "refresh":
        from .engine import erp_refresh
        r = erp_refresh.refresh(limit=args.limit)
        print(json.dumps(r, ensure_ascii=False, indent=1))
        return 0 if r.get("ok") else 1

    if args.action == "check":
        r = erp_check.run()
        print(f"ERP 售后 {r['total']} 条；本地已知 1688 状态 {r['known_1688']} 个订单")
        for k, v in sorted(r["buckets"].items(), key=lambda x: -x[1]):
            print(f"  {k:24} {v}")
        bad = [d for d in r["detail"] if d["bucket"] == "1688已退_ERP未退"]
        if bad:
            print("\n异常（1688已退、ERP未退）:")
            for d in bad:
                print(f"  {d['aftersale_no']} 1688={d['order_1688']}")
        return 0

    return 2


def cmd_attr(args) -> int:
    from .engine import pdd_attr_scan, pdd_attr_suggest, attr_map_1688

    if args.action == "scan":
        pdd_attr_scan.main()
        return 0
    if args.action == "map":
        pdd_attr_suggest.main()
        attr_map_1688.main()
        return 0
    # apply
    from .engine import pdd_attr_apply
    pairs = {}
    for kv in args.set:
        if "=" in kv:
            k, v = kv.split("=", 1)
            pairs[k] = v
    pdd_attr_apply.main(args.goods or "", pairs, args.submit, verify=args.submit)
    return 0


def cmd_refund_list(args) -> int:
    """生成 1688 待退款清单（合并同一 1688 订单）。"""
    from .engine import refund_list

    out = refund_list.build()
    print(json.dumps(out, ensure_ascii=False))
    return 0


def cmd_price(args) -> int:
    """按 ROI 口径算利润与保本价。"""
    from .engine import pricing

    for c in args.costs:
        out = pricing.table(c, args.roi)
        print(json.dumps(out, ensure_ascii=False))
    return 0


def cmd_puhuo_check(args) -> int:
    """核对 1688 铺货结果（默认落在 PDD「已下架」分组）。"""
    from .engine import pdd_puhuo_check as P

    out = P.check(args.offers or None)
    print(json.dumps(out, ensure_ascii=False))
    return 0


def cmd_puhuo(args) -> int:
    """1688 一键铺货（批量）：立即铺货 → 确认店铺 → 立即铺货（单店）。"""
    from .engine import caigou, pdd_puhuo

    offers = list(args.offers or [])
    if getattr(args, "from_selection", False):
        rows = json.loads(caigou.OUT_JSON.read_text(encoding="utf-8")) if caigou.OUT_JSON.exists() else []
        if getattr(args, "only_pdd", False):
            rows = [r for r in rows if r.get("支持拼多多")]
        if not rows:
            error("选品结果为空（先跑 cli sel1688），或 --only-pdd 过滤后为空")
            return 2
        top = max(1, int(getattr(args, "top", 3) or 3))
        picked = [str(r.get("offerId")) for r in rows if r.get("offerId")][:top]
        offers = list(dict.fromkeys(offers + picked))
        log(f"从选品结果取前 {len(picked)} 个 offer 铺货：{', '.join(picked)}", "puhuo")
    if not offers:
        error("没有 offer id：给位置参数，或用 --from-selection")
        return 2

    out = pdd_puhuo.puhuo(
        offers,
        port=args.port,
        hwnd=args.hwnd,
        dry_run=args.dry_run,
    )
    print(json.dumps(out, ensure_ascii=False))
    return 0 if out.get("ok") else 1


def cmd_s1688_status(args) -> int:
    """刷新并核对 1688 退款售后真实状态（逐单开详情页）。"""
    from .engine import s1688_status as S

    out = S.scan(port=args.port, detail=not args.no_detail, limit=args.limit,
                 throttle=args.throttle, solve_captcha=not args.no_solve,
                 pause_on_captcha=args.pause_on_captcha)
    brief = {k: out[k] for k in ("scanned_at", "total", "amount", "by_status",
                                 "waiting_return_count", "waiting_return_amount",
                                 "urgent", "json", "xlsx")}
    print(json.dumps(brief, ensure_ascii=False, indent=1))
    return 0


def cmd_tabs(args) -> int:
    """清理自动化浏览器里遗留的标签页（复用单标签）。"""
    from .core import tabs

    if args.action == "list":
        rows = tabs.pages(args.port)
        print(json.dumps([{"id": t["id"][:8], "url": (t.get("url") or "")[:90]} for t in rows],
                         ensure_ascii=False, indent=1))
        return 0
    out = tabs.close_stale(args.port, keep=args.keep, kind=None if args.all else "1688")
    print(json.dumps(out, ensure_ascii=False))
    return 0


def cmd_sel1688(args) -> int:
    """1688 选品：采购助手（默认）或详情页扩散，按方向打分。"""
    from .engine import caigou, s1688_selection

    source = getattr(args, "source", "caigou")
    if source == "related":
        s1688_selection.main(expand=args.expand, limit=args.max)
        print(json.dumps({"ok": True, "source": "related",
                          "out": "pdd_workbench/output/1688选品结果.xlsx"},
                         ensure_ascii=False))
        return 0
    cats = args.category or list(config.get("caigou", "categories", default=[]) or [])
    r = caigou.run(source=source, platform=args.platform,
                   billboards=tuple(args.billboard or ("hotSale", "trend")),
                   period=args.period, pages=args.pages, size=args.size,
                   shops=args.shops, limit=args.max,
                   keywords=args.keyword or None,
                   categories=cats)
    print(json.dumps(r, ensure_ascii=False, indent=1))
    return 0 if r.get("ok") else 1


def cmd_caigou(args) -> int:
    """1688 采购助手（Edge 插件）状态 / 榜单 / 店铺上新 / 选品库。"""
    from .engine import caigou

    try:
        if args.action == "status":
            r = caigou.status(args.port)
        elif args.action == "rank":
            sess = caigou.Session(args.port)
            items = sess.rank(args.platform, args.billboard, args.period, 1, args.size)
            r = {"ok": True, "count": len(items),
                 "items": [{"title": (i.get("itemSubject") or "")[:50],
                            "week": i.get("itemQuantityByWeek"),
                            "offers": [{"offer_id": m.get("offerId"),
                                        "price": (m.get("skuModel") or [{}])[0].get("skuPrice"),
                                        "plats": "/".join(c.get("name", "") for c in
                                                          (m.get("ciphertext") or []))}
                                       for m in (i.get("puHuoModels") or [])[:3]]}
                           for i in items]}
        elif args.action == "shops":
            sess = caigou.Session(args.port)
            sups = sess.suppliers()
            r = {"ok": True, "count": len(sups),
                 "suppliers": [{"name": s.get("companyName"), "offers": s.get("offerCount"),
                                "member_id": s.get("memberId")} for s in sups[:30]]}
        elif args.action == "cats":
            sess = caigou.Session(args.port)
            cats = sess.categories()
            r = {"ok": True, "count": len(cats),
                 "categories": [{"name": k, "id": v} for k, v in list(cats.items())[:200]]}
        else:  # pool
            sess = caigou.Session(args.port)
            items = sess.pool()
            r = {"ok": True, "count": len(items), "items": items[:50]}
    except caigou.CaigouError as e:
        r = {"ok": False, "error": str(e)}
    print(json.dumps(r, ensure_ascii=False, indent=1))
    return 0 if r.get("ok") else 1



def cmd_pddmap(args) -> int:
    """PDD 商品 ↔ 1688 货源映射表：build / show。"""
    from .engine import pdd_mapping

    if args.action == "build":
        r = pdd_mapping.build(port=args.port, limit=args.limit)
    else:
        data = pdd_mapping.load()
        rows = pdd_mapping.find(args.goods)
        r = {"ok": True, "summary": data.get("summary"), "count": len(rows),
             "rows": rows[: args.limit or 20]}
    print(json.dumps(r, ensure_ascii=False))
    return 0 if r.get("ok") else 1


def cmd_redline(args) -> int:
    """商品价格管理：批量设置红线价（API）。"""
    from .engine import pdd_price

    if args.action == "list":
        rows = pdd_price.list_goods(port=args.port)
        print(json.dumps({"ok": True, "count": len(rows), "rows": rows[:50]},
                         ensure_ascii=False, indent=1))
        return 0
    ids = [int(x) for x in (args.goods or "").split() if x.isdigit()]
    if not ids:
        rows = pdd_price.list_goods(port=args.port)
        ids = [int(r["goods_id"]) for r in rows]
    r = pdd_price.apply_ratio(ids, ratio=args.ratio, port=args.port, dry_run=args.dry_run)
    print(json.dumps(r, ensure_ascii=False))
    return 0 if r.get("ok") else 1



def cmd_session(args) -> int:
    """PDD 商家后台会话（店铺）切换：save / list / switch / current。"""
    from .engine import pdd_session

    if args.action == "login":
        r = pdd_session.login(args.name or "", port=args.port)
    elif args.action == "save":
        r = pdd_session.save(args.name, port=args.port)
    elif args.action == "switch":
        r = pdd_session.switch(args.name, port=args.port)
    elif args.action == "current":
        r = pdd_session.current(port=args.port)
    else:
        r = {"ok": True, "sessions": pdd_session.list_sessions()}
    print(json.dumps(r, ensure_ascii=False))
    return 0 if r.get("ok") else 1


def cmd_s1688(args) -> int:
    """1688 订单一键导出 / 导入 / 全流程对账。"""
    from .engine import reconcile_s1688 as R
    from .engine import s1688_export, s1688_export_import

    if args.action == "export":
        r = s1688_export.run(wait_minutes=args.wait)
    elif args.action == "import":
        if not args.file:
            error("需要 --file 指定导出的 xlsx")
            return 2
        r = s1688_export_import.import_export(args.file)
    else:
        r = R.run(notify=not args.no_notify, wait_minutes=args.wait)
    print(json.dumps(r, ensure_ascii=False, indent=1))
    return 0 if r.get("ok") else 1


def cmd_wechat(args) -> int:
    """微信消息渠道：监控 / 单次检查 / 发送。"""
    from .wechat import channel, monitor

    if args.action == "once":
        import json as _json
        r = monitor.poll_once(args.target, notify=True)
        print(_json.dumps(r, ensure_ascii=False, indent=1))
        return 0 if r.get("ok") else 1

    if args.action == "send":
        if not args.text:
            error("需要 --text 指定要发的内容")
            return 2
        r = channel.send(args.text, target=args.target)
        print(r)
        return 0 if r.get("ok") else 1

    if args.action == "send-image":
        if not args.path:
            error("需要 --path 指定图片")
            return 2
        from .wechat import channel as _ch
        r = _ch.send_image(args.path, target=args.target,
                           caption=args.text or "")
        print(r)
        return 0 if r.get("ok") else 1

    if args.action == "inbox":
        from pathlib import Path
        f = Path(monitor.INBOX)
        if not f.exists():
            print("（还没有消息）")
            return 0
        lines = f.read_text(encoding="utf-8").strip().splitlines()
        for ln in lines[-args.limit:]:
            print(ln)
        return 0

    r = channel.watch(interval=args.interval, target=args.target,
                      until=args.until)
    print("监控结束：", r)
    return 0


def cmd_watch(args) -> int:
    """售后订单自动同步守护（只读，不提交）。"""
    from .engine import watch
    if getattr(args, "once", False):
        import json as _json
        r = watch.one_cycle()
        print(_json.dumps(r, ensure_ascii=False, indent=1)[:1500])
        return 0
    r = watch.run(until=args.until, interval=args.interval,
                  max_cycles=args.cycles)
    print(f"\n守护结束：{r['cycles']} 轮，日志 {r['log']}")
    return 0


def cmd_crosscheck(args) -> int:
    """1688 ↔ PDD 全量订单按运单号对账。"""
    from .engine import crosscheck
    db.init()
    r = crosscheck.run()
    s = r["summary"]
    print(f"\n数据量：PDD订单 {s['pdd_orders']} / PDD售后 {s['pdd_aftersale']} / 1688单 {s['supp_orders']}")
    print(f"  ⚠ 1688已退、PDD没退   {s['异常_1688退PDD没退']} 条")
    print(f"  · PDD已退、1688没退   {s['待补申请_PDD退1688没退']} 条")
    print(f"  → 1688退款中          {s.get('1688处理中', 0)} 条")
    print(f"  ✓ 两边都退            {s['正常闭环']} 条")
    for row in r["rows"]:
        if row["bucket"] == "1688已退_PDD没退":
            print(f"    ⚠ 运单{row['tracking']} 1688={row['order_1688']} "
                  f"{row['status_1688']} ¥{row['amount_1688']} | PDD={row['pdd_order'] or '无'}")

    if getattr(args, "excel", False):
        path = crosscheck.write_excel(r)
        print(f"\n差异表已导出：{path}")
    return 0


def cmd_submit_plan(args) -> int:
    from .engine import submit_plan
    db.init()
    plan = submit_plan.build()
    s = plan["summary"]
    if getattr(args, "json", False):
        print(json.dumps({"ok": True, "summary": s, "rows": plan["rows"],
                          "generated_at": _now()}, ensure_ascii=False))
        return 0

    from .engine.submit_plan import P_META
    print(f"\n1688 退款申请清单（共 {s['total']} 条 / ¥{s['total_amount']}）")
    for p in sorted(P_META):
        label, action = P_META[p]
        print(f"  P{p} {label:<12} {s[f'p{p}_n']:>3} 条  ¥{s[f'p{p}_amount']}   ({action})")

    print("\n【P1 现在就能去 1688 提交退货退款】")
    for r in plan["rows"]:
        if r["priority"] != 1:
            continue
        print(f"  {r['aftersale_no']}  ¥{r['refund']:<7} 1688={r['order_1688']} "
              f"{r['courier'] or '快递?'} {r['tracking']}")
    print("\n【P3 需要发起仅退款】")
    for r in plan["rows"]:
        if r["priority"] != 3:
            continue
        print(f"  {r['aftersale_no']}  ¥{r['refund']:<7} 1688={r['order_1688']} {r['status_1688']}")

    if args.excel:
        print(f"\n清单已导出：{submit_plan.write_excel(plan)}")
    return 0


def cmd_api(args) -> int:
    """给 GUI/插件用的 JSON 输出。只打印 JSON，不打印日志。"""
    import contextlib
    import io

    from .core import config as _cfg

    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf):
            if args.what == "gaps":
                from .engine import gaps
                db.init()
                r = gaps.build()
                payload = {"ok": True, "summary": r["summary"],
                           "groups": r["groups"], "generated_at": _now()}
            elif args.what == "reconcile":
                from .engine import reconcile
                db.init()
                r = reconcile.run()
                payload = {"ok": True, "summary": r.get("summary") or {},
                           "generated_at": _now()}
            elif args.what == "ping":
                payload = {"ok": True, "root": str(_cfg.ROOT),
                           "generated_at": _now()}
            else:
                payload = {"ok": False, "error": f"unknown {args.what}"}
    except Exception as e:  # noqa: BLE001
        payload = {"ok": False, "error": f"{type(e).__name__}: {e}"}
    print(json.dumps(payload, ensure_ascii=False))
    return 0 if payload.get("ok") else 1


def cmd_gaps(args) -> int:
    from .engine import gaps
    db.init()
    result = gaps.build()
    s = result["summary"]
    if getattr(args, "json", False):
        print(json.dumps({"summary": s, "groups": result["groups"],
                          "generated_at": _now()}, ensure_ascii=False))
        return 0
    print(f"\nPDD 售后单 {s['total']} 条，按 1688 该做什么分类：")
    print(f"  A 退货退款·已有退回物流   {s['A_n']:>3} 条  ¥{s['A_amount']}")
    print(f"  B 退货退款·缺退回物流     {s['B_n']:>3} 条  ¥{s['B_amount']}")
    print(f"  C 仅退款/未发货退款       {s['C_n']:>3} 条  ¥{s['C_amount']}")
    print(f"  D 已完结                  {s['D_n']:>3} 条  ¥{s['D_amount']}")
    print(f"\n待处理敞口（A+B）：{s['A_n'] + s['B_n']} 条  ¥{s['waiting_1698']}")

    if result["groups"]["A"]:
        print("\n【可直接去 1688 操作】")
        for x in result["groups"]["A"]:
            print(f"  {x['aftersale_no']}  ¥{x['refund']:<7} 退回单号 {x['return_express']}")

    if result["groups"]["B"]:
        print("\n【等买家寄回】")
        for x in result["groups"]["B"]:
            print(f"  {x['aftersale_no']}  ¥{x['refund']:<7} {x['as_status']}")

    if args.excel:
        path = gaps.write_excel(result)
        print(f"\n明细已导出：{path}")
    return 0


def cmd_refund(args) -> int:
    from .engine import auto_refund
    db.init()
    res = auto_refund.plan(execute=args.execute)
    print(f"\n通过 {len(res['approved'])} 条，拒绝 {len(res['rejected'])} 条")
    print(f"今日已自动退款 ¥{res['today_amount']:.2f} / {res['today_count']} 笔")
    for a in res["approved"][:15]:
        r = a["row"]
        print(f"  ✓ {r['aftersale_no']} ¥{r['refund_amount']} "
              f"{r.get('as_type')} {a['reason']}")
    if not res["approved"]:
        print("  （没有符合全部闸门的单据）")
    for a in res["rejected"][:5]:
        print(f"  ✗ {a['row']['aftersale_no']} {a['reason']}")
    return 0


# ---------------------------------------------------------------- client

def cmd_client(args) -> int:
    from .pdd import client

    if args.action == "elevate":
        import subprocess
        py = sys.executable
        target = "pdd_workbench.pdd.admin_worker"
        log("请求管理员权限启动 worker（会弹一次 UAC）", "client")
        try:
            r = subprocess.run(
                ["powershell", "-NoProfile", "-Command",
                 "Start-Process", "-FilePath", py,
                 "-ArgumentList", f"'-m','{target}'",
                 "-Verb", "RunAs", "-WindowStyle", "Minimized"],
                capture_output=True, text=True, timeout=60)
            if r.returncode != 0:
                error(f"提权失败：{r.stderr or r.stdout}")
                return 1
        except Exception as e:  # noqa: BLE001
            error("提权失败（可能被拒绝）", "client", e)
            return 1
        for _ in range(40):
            import time
            time.sleep(0.5)
            if client.worker_alive():
                log("worker 已就绪", "client")
                return 0
        warn("worker 未就绪，请检查 UAC 是否被拒绝")
        return 1

    if args.action == "show":
        if not client.worker_alive():
            error("提权 worker 不在线，先跑 client elevate")
            return 1
        r = client._send({"op": "show", "title": "拼多多工作台"}, timeout=10)
        print(json.dumps(r, ensure_ascii=False))
        return 0 if r.get("ok") else 1

    if args.action == "click":
        if args.x is None or args.y is None:
            error("需要 --x --y")
            return 2
        if not client.worker_alive():
            error("提权 worker 不在线，先跑 client elevate")
            return 1
        r = client.click(0, args.x, args.y)
        print(json.dumps(r, ensure_ascii=False))
        return 0 if r.get("ok") else 1

    if args.action == "type":
        if not args.text:
            error("需要 --text")
            return 2
        if not client.worker_alive():
            error("提权 worker 不在线，先跑 client elevate")
            return 1
        r = client.type_text(args.text)
        print(json.dumps(r, ensure_ascii=False))
        return 0 if r.get("ok") else 1

    if args.action == "status":
        d = client.diagnose()
        state_cn = {"visible": "窗口可见，可截图",
                    "minimized-to-tray": "进程在跑，但主窗口被最小化到托盘",
                    "not-running": "客户端没启动"}.get(d["state"], d["state"])
        print(f"客户端: {state_cn}")
        for w in d["windows"]:
            flag = "（屏外/最小化）" if w["offscreen"] else ""
            print(f"  hwnd={w['hwnd']} vis={w['visible']} "
                  f"{w['w']}x{w['h']} @({w['x']},{w['y']}) {flag}")
        print(f"worker: {'在线' if client.worker_alive() else '未启动'}")
        if d["state"] == "minimized-to-tray":
            print("\n→ 恢复窗口需要提权（ShowWindow 也被 UIPI 拦），先跑 client elevate")
        return 0

    if args.action == "scrape":
        from .browser import pddmms
        db.init()
        client.goto_aftersale()
        client.query_aftersale()
        rows = client.scrape_list(max_scroll=args.scroll)
        n = pddmms.collect_via_client(rows)
        log(f"客户端抓取入库 {n} 条", "client")
        return 0 if n else 1

    error(f"未知 client 动作 {args.action}")
    return 2


# ---------------------------------------------------------------- all

def cmd_all(args) -> int:
    steps = [("reconcile", cmd_reconcile), ("crosscheck", cmd_crosscheck),
             ("select", cmd_select), ("distribute", cmd_distribute)]
    rc = 0
    for name, fn in steps:
        print(f"\n{'=' * 20} {name} {'=' * 20}")
        ns = argparse.Namespace(limit=args.limit, excel=True, days=args.days,
                                all=False)
        try:
            r = fn(ns)
        except Exception as e:  # noqa: BLE001
            error(f"{name} 失败", name, e)
            r = 1
        rc = rc or r
    return rc


# ---------------------------------------------------------------- main

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="pdd_workbench",
        description="拼多多工作台自动化：售后对账 / 选品 / 铺货")
    sub = p.add_subparsers(dest="cmd")

    d = sub.add_parser("doctor", help="环境自检")
    d.set_defaults(func=cmd_doctor)

    lg = sub.add_parser("login", help="登录并保存 cookie")
    lg.add_argument("site", choices=["1688", "pdd", "pinduoduo"])
    lg.add_argument("--timeout", type=float, default=300)
    lg.set_defaults(func=cmd_login)

    c = sub.add_parser("collect", help="采集 1688 商品")
    c.add_argument("action", choices=["detail", "import"])
    c.add_argument("ids", nargs="*")
    c.add_argument("--file", default="")
    c.set_defaults(func=cmd_collect)

    s = sub.add_parser("sync", help="同步拼多多数据")
    s.add_argument("target", choices=["aftersale", "售后", "orders", "1688单",
                                      "采购单", "pdd-orders", "pdd订单", "pdd单"])
    s.add_argument("--file", default="")
    s.add_argument("--pages", type=int, default=5)
    s.add_argument("--show", action="store_true", help="显示浏览器窗口")
    s.set_defaults(func=cmd_sync)

    se = sub.add_parser("select", help="选品打分")
    se.add_argument("--limit", type=int, default=100)
    se.add_argument("--excel", action="store_true", default=True)
    se.set_defaults(func=cmd_select)

    di = sub.add_parser("distribute", help="生成铺货草稿")
    di.add_argument("--limit", type=int, default=50)
    di.add_argument("--all", action="store_true", help="不过滤毛利")
    di.add_argument("--excel", action="store_true", default=True)
    di.set_defaults(func=cmd_distribute)

    rc = sub.add_parser("reconcile", help="售后对账")
    rc.add_argument("--days", type=int, default=None)
    rc.add_argument("--excel", action="store_true", default=True)
    rc.set_defaults(func=cmd_reconcile)

    rf = sub.add_parser("refund", help="小额自动同意退款")
    rf.add_argument("--execute", action="store_true",
                    help="真正执行（需开启 config.auto_refund.enabled）")
    rf.set_defaults(func=cmd_refund)

    gp = sub.add_parser("gaps", help="售后缺口核对：哪些要去1688补做")
    gp.add_argument("--excel", action="store_true", default=True)
    gp.add_argument("--json", action="store_true", help="输出 JSON")
    gp.set_defaults(func=cmd_gaps)

    api = sub.add_parser("api", help="JSON 接口（给 GUI 插件用）")
    api.add_argument("what", choices=["gaps", "reconcile", "ping"])
    api.set_defaults(func=cmd_api)

    erp = sub.add_parser("erp", help="ERP 售后数据导出/导入/核对")
    erp.add_argument("action",
                     choices=["export", "import", "check", "refresh", "knowledge"])
    erp.add_argument("--limit", type=int, default=None)
    erp.add_argument("--file", default=None)
    erp.set_defaults(func=cmd_erp)

    rc = sub.add_parser("reconcile", help="一键对账（登录→导出→导入→读利润）")
    rc.add_argument("--days", type=int, default=10)
    rc.add_argument("--no-notify", action="store_true",
                    help="不把结果推到微信")
    rc.set_defaults(func=cmd_reconcile)

    s8 = sub.add_parser("s1688", help="1688 订单一键导出/导入/对账")
    s8.add_argument("action", choices=["export", "import", "reconcile"])
    s8.add_argument("--file", default=None)
    s8.add_argument("--wait", type=float, default=9.0,
                    help="等导出生成的最长分钟数（官方提示约 5 分钟）")
    s8.add_argument("--no-notify", action="store_true", help="不推微信")
    s8.set_defaults(func=cmd_s1688)

    at = sub.add_parser("attr", help="商品属性：扫描缺失 / 从1688生成对照表 / 自动填")
    at.add_argument("action", choices=["scan", "map", "apply"])
    at.add_argument("--goods", default=None, help="apply 时指定单个商品ID")
    at.add_argument("--set", nargs="*", default=[], help="apply 时填 属性=值，例如 面料俗称=锦纶")
    at.add_argument("--submit", action="store_true", help="apply 时真的点提交")
    at.set_defaults(func=cmd_attr)

    rl = sub.add_parser("refund-list", help="生成 1688 待退款清单（含正确退货单号）")
    rl.set_defaults(func=cmd_refund_list)

    sl = sub.add_parser("sel1688", help="1688 选品：采购助手榜单/店铺上新（默认）或详情页扩散")
    sl.add_argument("--source", choices=["caigou", "related", "auto"], default="caigou",
                    help="caigou=采购助手（默认），related=旧详情页扩散，auto=失败自动退回")
    sl.add_argument("--platform", default="taobao",
                    help="下游平台，采购助手目前仅 taobao 可用（douyin/pinduoduo 为 disabled）")
    sl.add_argument("--billboard", action="append", choices=["hotSale", "trend"],
                    help="榜单：hotSale 热销榜 / trend 趋势榜，可重复；默认两个都抓")
    sl.add_argument("--period", choices=["week", "month"], default="week", help="榜单周期")
    sl.add_argument("--pages", type=int, default=2, help="每个榜单抓几页（每页 20 条）")
    sl.add_argument("--size", type=int, default=20, help="每页条数")
    sl.add_argument("--shops", type=int, default=8, help="店铺上新取前几个供应商")
    sl.add_argument("--keyword", action="append", help="只看标题含这些关键词的候选，可重复")
    sl.add_argument("--category", action="append",
                    help="类目名或 categoryId（如 女士内衣/男士内衣/家居服 或 1625），可重复")
    sl.add_argument("--port", type=int, default=9600, help="Edge 调试端口，默认 9600")
    sl.add_argument("--expand", type=int, default=8, help="［related 模式］扩散层数")
    sl.add_argument("--max", type=int, default=200, help="最多输出多少条候选")
    sl.set_defaults(func=cmd_sel1688)

    cg = sub.add_parser("caigou", help="1688 采购助手（Edge 插件）：状态/榜单/店铺上新/选品库/类目")
    cg.add_argument("action", choices=["status", "rank", "shops", "pool", "cats"])
    cg.add_argument("--platform", default="taobao", help="下游平台，默认 taobao")
    cg.add_argument("--billboard", default="hotSale", choices=["hotSale", "trend"])
    cg.add_argument("--period", default="week", choices=["week", "month"])
    cg.add_argument("--size", type=int, default=10)
    cg.add_argument("--port", type=int, default=9600)
    cg.set_defaults(func=cmd_caigou)

    ph = sub.add_parser("puhuo-check", help="核对 1688 铺货结果（在 PDD 已下架里找）")
    ph.add_argument("offers", nargs="*", help="1688 offer id，留空则列出全部已下架")
    ph.set_defaults(func=cmd_puhuo_check)

    pu = sub.add_parser("puhuo", help="1688 一键铺货（批量，真实鼠标过确认店铺弹窗）")
    pu.add_argument("offers", nargs="*", help="1688 offer id，可多个；也可用 --from-selection")
    pu.add_argument("--from-selection", action="store_true",
                    help="直接用 output/1688选品结果.json 里得分最高的几个 offer 铺货")
    pu.add_argument("--top", type=int, default=3, help="--from-selection 时取前几个，默认 3")
    pu.add_argument("--only-pdd", action="store_true",
                    help="--from-selection 时只取「支持铺货平台含拼多多」的候选")
    pu.add_argument("--port", type=int, default=9600, help="Edge 调试端口，默认 9600")
    pu.add_argument("--hwnd", type=int, default=None, help="指定 Edge 窗口句柄（默认自动找）")
    pu.add_argument("--dry-run", action="store_true", help="只校验环境，不点任何东西")
    pu.set_defaults(func=cmd_puhuo)

    pm = sub.add_parser("pddmap", help="PDD 商品 ↔ 1688 货源映射表（build / show）")
    pm.add_argument("action", choices=["build", "show"])
    pm.add_argument("--goods", help="show 时只看某个 PDD 商品ID")
    pm.add_argument("--limit", type=int, default=None, help="build 限制条数 / show 返回条数")
    pm.add_argument("--port", type=int, default=9600)
    pm.set_defaults(func=cmd_pddmap)

    rl = sub.add_parser("redline", help="商品价格管理：批量设置红线价")
    rl.add_argument("action", choices=["apply", "list"])
    rl.add_argument("--goods", help="商品ID，空格分隔；缺省取价格管理页面的全部商品")
    rl.add_argument("--ratio", type=float, default=0.99, help="红线价 = 拼单价 × ratio，默认 0.99")
    rl.add_argument("--dry-run", action="store_true")
    rl.add_argument("--port", type=int, default=9600)
    rl.set_defaults(func=cmd_redline)

    se = sub.add_parser("session", help="PDD 商家后台会话（店铺）切换：save/list/switch/current")
    se.add_argument("action", choices=["save", "list", "switch", "current", "login"])
    se.add_argument("name", nargs="?", default=None, help="会话名 / 店铺名（save 默认当前店名，switch 必填）")
    se.add_argument("--name", dest="name_opt", default=None)
    se.add_argument("--port", type=int, default=9600)
    se.set_defaults(func=cmd_session)

    st = sub.add_parser("s1688-status", help="刷新核对 1688 退款售后真实状态（逐单开详情页）")
    st.add_argument("--port", type=int, default=9600, help="Edge 调试端口，默认 9600")
    st.add_argument("--no-detail", action="store_true", help="只拉列表，不逐单开详情（快但状态滞后）")
    st.add_argument("--limit", type=int, default=None, help="只核对前 N 单")
    st.add_argument("--throttle", type=float, default=4.5, help="每单间隔秒，默认 4.5")
    st.add_argument("--no-solve", action="store_true", help="遇到滑块不自动拖拽")
    st.add_argument("--pause-on-captcha", type=float, default=0,
                    help="遇滑块时等待人工处理的最长秒数，默认不等")
    st.set_defaults(func=cmd_s1688_status)

    tb = sub.add_parser("tabs", help="管理自动化浏览器的标签页（list / close）")
    tb.add_argument("action", nargs="?", default="close", choices=["list", "close"])
    tb.add_argument("--port", type=int, default=9600)
    tb.add_argument("--keep", type=int, default=1, help="每个站点保留几个标签，默认 1")
    tb.add_argument("--all", action="store_true", help="同时清理 PDD 标签")
    tb.set_defaults(func=cmd_tabs)

    pr = sub.add_parser("price", help="按推广 ROI 口径算利润/保本价")
    pr.add_argument("costs", nargs="*", type=float, help="采购价，可多个")
    pr.add_argument("--roi", type=float, default=2.0, help="推广 ROI，默认 2.0")
    pr.set_defaults(func=cmd_price)

    bl = sub.add_parser("bill", help="货款账单导出（对账中心）")
    bl.add_argument("action", choices=["open", "export", "import"])
    bl.add_argument("--file", default=None)
    bl.add_argument("--days", type=int, default=10)
    bl.set_defaults(func=cmd_bill)

    pf = sub.add_parser("profit", help="读 ERP 利润报表实时指标")
    pf.add_argument("action", choices=["read", "open"])
    pf.set_defaults(func=cmd_profit)

    lg = sub.add_parser("login", help="PDD 网页扫码登录（二维码推到微信）")
    lg.add_argument("--check", action="store_true", help="只检查登录态")
    lg.add_argument("--timeout", type=float, default=300.0)
    lg.set_defaults(func=cmd_login)

    wx = sub.add_parser("wechat", help="微信消息渠道（监控/发送）")
    wx.add_argument("action",
                    choices=["watch", "once", "send", "status", "inbox",
                             "send-image"])
    wx.add_argument("--target", default="God of Cat", help="联系人名")
    wx.add_argument("--interval", type=float, default=5.0)
    wx.add_argument("--until", default=None, help="跑到几点，HH:MM")
    wx.add_argument("--text", default=None, help="send 用的正文")
    wx.add_argument("--limit", type=int, default=20)
    wx.add_argument("--path", default=None, help="send-image 用的图片路径")
    wx.set_defaults(func=cmd_wechat)

    w = sub.add_parser("watch", help="售后订单自动同步守护（只读）")
    w.add_argument("--until", default="21:00", help="运行到今天的几点，HH:MM")
    w.add_argument("--interval", type=int, default=1800, help="每轮间隔秒数")
    w.add_argument("--cycles", type=int, default=None, help="最多跑几轮")
    w.add_argument("--once", action="store_true", help="只跑一轮，用于自测")
    w.set_defaults(func=cmd_watch)

    cc = sub.add_parser("crosscheck", help="1688↔PDD 按运单号全量对账")
    cc.add_argument("--excel", action="store_true", help="导出差异 Excel")
    cc.set_defaults(func=cmd_crosscheck)

    sp = sub.add_parser("submit-plan", help="1688 退款申请清单（人工照着提交）")
    sp.add_argument("--excel", action="store_true", default=True)
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_submit_plan)

    mt = sub.add_parser("match", help="用发货运单号反查 1688 订单")
    mt.add_argument("--limit", type=int, default=None)
    mt.add_argument("--interval", type=float, default=6.0,
                    help="每次查询间隔秒数（别调太小，1688 敏感）")
    mt.add_argument("--show", action="store_true")
    mt.add_argument("--refresh", action="store_true",
                    help="忽略缓存，重新查 1688 订单状态")
    mt.set_defaults(func=cmd_match)

    rs = sub.add_parser("refund-submit", help="在1688自动填表并提交退款申请")
    rs.add_argument("--execute", action="store_true",
                    help="真正点「提交申请」；不加则只填表截图")
    rs.add_argument("--yes", action="store_true", help="确认执行")
    rs.add_argument("--limit", type=int, default=None)
    rs.add_argument("--hold", action="store_true",
                    help="半自动留窗：填好后不提交，留给你点「提交申请」")
    rs.add_argument("--hold-timeout", type=float, default=300.0,
                    help="每单等待你点击的秒数")
    rs.set_defaults(func=cmd_refund_submit)

    cl = sub.add_parser("client", help="拼多多桌面客户端")
    cl.add_argument("action", choices=["elevate", "status", "scrape",
                                       "click", "type", "show"])
    cl.add_argument("--scroll", type=int, default=40)
    cl.add_argument("--x", type=int, default=None, help="click：窗口内 X")
    cl.add_argument("--y", type=int, default=None, help="click：窗口内 Y")
    cl.add_argument("--text", default=None, help="type：要粘贴的文字")
    cl.set_defaults(func=cmd_client)

    al = sub.add_parser("all", help="一键跑完")
    al.add_argument("--limit", type=int, default=50)
    al.add_argument("--days", type=int, default=None)
    al.set_defaults(func=cmd_all)
    return p


def main(argv: list[str] | None = None) -> int:
    config.load()
    db.init()
    args = build_parser().parse_args(argv)
    if not getattr(args, "func", None):
        build_parser().print_help()
        return 0
    try:
        return args.func(args) or 0
    except KeyboardInterrupt:
        print("\n已中断")
        return 130
    except Exception as e:  # noqa: BLE001
        error("命令执行失败", "cli", e)
        return 1


if __name__ == "__main__":
    sys.exit(main())
