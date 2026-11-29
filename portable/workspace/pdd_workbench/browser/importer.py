"""表格导入：1688 导出的采购/退款明细 → supp_orders。

为什么推荐导出而不是抓 DOM：
  1688 订单页是虚拟滚动的微前端（Shadow DOM + 懒渲染），
  DOM 抓取拿不稳「金额/卖家/状态」这些卡片正文。
  页面自带「导出所选订单 / 导出当前条件」，导出的表格才是权威数据。

支持 .xlsx / .xls(需 xlrd) / .csv，列名做模糊匹配。
"""
from __future__ import annotations

import csv
import io
import re
from pathlib import Path

from ..core import db
from ..core.logging import log, warn

# 目标字段 ← 可能的列名（模糊包含匹配，按顺序优先）
COLUMN_ALIASES: dict[str, list[str]] = {
    "order_id": ["订单号", "订单编号", "交易订单号", "主订单号"],
    "title": ["货品名称", "商品名称", "产品名称", "商品标题", "品名"],
    "amount": ["总金额", "订单金额", "实付金额", "付款金额", "金额"],
    "refund_amount": ["退款金额", "退款总额", "已退金额"],
    "status": ["订单状态", "交易状态", "状态"],
    "as_type": ["售后类型", "退款类型"],
    "tracking_no": ["物流单号", "运单号", "快递单号"],
    "seller": ["卖家", "卖家名称", "供应商", "店铺名称"],
    "buyer_nick": ["下单账号", "买家", "买家昵称"],
    "created_at": ["下单时间", "创建时间", "订单创建时间"],
    "qty": ["数量", "购买数量"],
    "unit_price": ["单价"],
}

# 拼多多后台导出的列名（与 1688 差异很大，单独一份）
PDD_COLUMN_ALIASES: dict[str, list[str]] = {
    "order_no": ["订单号", "订单编号", "订单sn"],
    "goods_name": ["商品", "商品名称", "商品标题", "货品名称"],
    "amount": ["订单金额", "实收金额", "应付金额", "商品金额", "订单总额"],
    "refund_amount": ["退款金额", "已退款金额"],
    "tracking_no": ["快递单号", "运单号", "物流单号", "快递编号"],
    "express_co": ["快递公司", "物流公司", "配送方式", "快递"],
    "status": ["订单状态", "订单状态描述"],
    "as_status": ["售后状态", "退款状态"],
    "ship_time": ["发货时间", "揽收时间"],
    "receiver": ["收货人", "收件人", "收货人姓名"],
    "qty": ["商品数量", "购买数量", "数量"],
    "created_at": ["下单时间", "成交时间", "订单创建时间"],
}


def _norm_header(h: str) -> str:
    return re.sub(r"[\s\r\n\t()（）:：]", "", str(h or ""))


def _map_columns(headers: list[str],
                 aliases_map: dict[str, list[str]] | None = None) -> dict[str, int]:
    """返回 {目标字段: 列索引}。"""
    aliases_map = aliases_map or COLUMN_ALIASES
    norm = [_norm_header(h) for h in headers]
    out: dict[str, int] = {}
    used: set[int] = set()
    for field, aliases in aliases_map.items():
        for alias in aliases:
            a = _norm_header(alias)
            for i, h in enumerate(norm):
                if i in used or not h:
                    continue
                if h == a:
                    out[field] = i
                    used.add(i)
                    break
                if a in h or h in a:
                    out[field] = i
                    used.add(i)
                    break
            if field in out:
                break
    return out


def _money(v):
    if v is None or v == "":
        return None
    s = str(v).replace("¥", "").replace("￥", "").replace(",", "").strip()
    m = re.search(r"-?\d+(?:\.\d+)?", s)
    return float(m.group(0)) if m else None


def _read_table(path: Path) -> tuple[list[str], list[list]]:
    """返回 (headers, rows)。"""
    suf = path.suffix.lower()
    if suf in (".xlsx", ".xlsm"):
        from openpyxl import load_workbook
        wb = load_workbook(path, read_only=True, data_only=True)
        ws = wb.active
        rows = list(ws.iter_rows(values_only=True))
        wb.close()
        if not rows:
            return [], []
        # 找到表头行：第一行里非空单元格 >= 3
        hi = 0
        for i, r in enumerate(rows[:10]):
            if sum(1 for c in r if c not in (None, "")) >= 3:
                hi = i
                break
        headers = [str(c) if c is not None else "" for c in rows[hi]]
        body = [list(r) for r in rows[hi + 1:]]
        return headers, body

    if suf == ".csv":
        raw = path.read_bytes()
        for enc in ("utf-8-sig", "gb18030", "utf-8", "latin-1"):
            try:
                text = raw.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        else:
            text = raw.decode("utf-8", "replace")
        # 自动识别分隔符
        try:
            dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t")
        except csv.Error:
            dialect = csv.excel
        rows = list(csv.reader(io.StringIO(text), dialect))
        if not rows:
            return [], []
        headers = rows[0]
        return headers, rows[1:]

    raise ValueError(f"不支持的表格格式: {path.suffix}（用 .xlsx 或 .csv）")


def import_orders(path: str | Path) -> dict:
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(p)

    headers, rows = _read_table(p)
    if not headers:
        warn("表格是空的", "import")
        return {"rows": 0, "imported": 0}

    col = _map_columns(headers)
    if "order_id" not in col:
        warn(f"没找到「订单号」列，实际列名: {headers[:12]}", "import")
        return {"rows": len(rows), "imported": 0}

    out: list[dict] = []
    for r in rows:
        def get(field):
            i = col.get(field)
            if i is None or i >= len(r):
                return None
            v = r[i]
            return v.strip() if isinstance(v, str) else v

        oid = get("order_id")
        if not oid:
            continue
        oid = str(oid).strip()
        if not re.fullmatch(r"\d{6,30}", oid):
            # 有些导出带前导符或科学计数
            m = re.search(r"\d{6,30}", oid)
            if not m:
                continue
            oid = m.group(0)

        out.append({
            "order_id": oid,
            "title": str(get("title") or "")[:200],
            "amount": _money(get("amount")),
            "refund_amount": _money(get("refund_amount")),
            "status": str(get("status") or ""),
            "as_type": str(get("as_type") or ""),
            "tracking_no": str(get("tracking_no") or ""),
            "seller": str(get("seller") or ""),
            "buyer_nick": str(get("buyer_nick") or ""),
            "created_at": str(get("created_at") or ""),
            "raw_json": {"source": p.name, "columns": headers},
        })

    n = db.upsert_supp_order(out)
    log(f"导入 {n} 条 1688 订单（列映射: {sorted(col)}）", "import")
    return {"rows": len(rows), "imported": n, "columns": col}


def import_pdd_orders(path: str | Path) -> dict:
    """导入拼多多后台导出的订单表（含运单号），供反向核对使用。"""
    from ..core import db

    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(p)

    headers, rows = _read_table(p)
    if not headers:
        warn("表格是空的", "import")
        return {"rows": 0, "imported": 0, "columns": {}}

    col = _map_columns(headers, PDD_COLUMN_ALIASES)
    if "order_no" not in col:
        warn(f"没找到「订单号」列，实际列名: {headers[:14]}", "import")
        return {"rows": len(rows), "imported": 0, "columns": col}

    out = []
    for r in rows:
        def get(field):
            i = col.get(field)
            if i is None or i >= len(r):
                return None
            v = r[i]
            return v.strip() if isinstance(v, str) else v

        ono = get("order_no")
        if not ono:
            continue
        ono = str(ono).strip()
        if not re.fullmatch(r"[\d\-]{6,40}", ono):
            m = re.search(r"\d[\d\-]{5,39}", ono)
            if not m:
                continue
            ono = m.group(0)

        out.append({
            "order_no": ono,
            "goods_name": str(get("goods_name") or "")[:200],
            "amount": _money(get("amount")),
            "refund_amount": _money(get("refund_amount")),
            "tracking_no": str(get("tracking_no") or "").strip(),
            "express_co": str(get("express_co") or "").strip(),
            "status": str(get("status") or "").strip(),
            "as_status": str(get("as_status") or "").strip(),
            "ship_time": str(get("ship_time") or "").strip(),
            "receiver": str(get("receiver") or "").strip(),
            "qty": get("qty"),
        })

    n = db.upsert_pdd_order(out)
    with_track = sum(1 for d in out if d["tracking_no"])
    log(f"导入拼多多订单 {n} 条（有运单号 {with_track} 条）", "import")
    return {"rows": len(rows), "imported": n, "with_tracking": with_track,
            "columns": col}


def import_aftersale_table(path: str | Path) -> int:
    """导入拼多多后台导出的售后表格。"""
    from ..browser import pddmms

    p = Path(path)
    headers, rows = _read_table(p)
    if not headers:
        return 0
    col = _map_columns(headers)
    items = []
    for r in rows:
        def get(field):
            i = col.get(field)
            if i is None or i >= len(r):
                return None
            v = r[i]
            return v.strip() if isinstance(v, str) else v

        as_no = get("order_id")
        items.append({
            "aftersale_no": str(as_no or "").strip(),
            "sys_order_no": str(get("tracking_no") or ""),
            "refund_amount": _money(get("refund_amount")),
            "paid_amount": _money(get("amount")),
            "as_type": str(get("as_type") or get("status") or ""),
            "as_status": str(get("status") or ""),
            "sku": str(get("title") or "")[:40],
        })
    return pddmms.collect_via_client(items)
