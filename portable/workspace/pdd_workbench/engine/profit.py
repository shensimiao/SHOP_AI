"""读 ERP 利润报表的实时指标。

来源：真实 ERP（不是帮助中心）→ 左侧报表 → 第二个「利润报表」

指标：退款金额 / 收入(销售-退款) / 成本 / 费用 / 利润(收入-成本-费用)

注意两个坑（都踩过）：
  · 「后台任务列表」是模态弹窗，会挡死后续点击，操作前先关掉（× 在 1312,619）
  · 帮助中心也有个「利润报表统计」，那是文档页，没有数据
"""
from __future__ import annotations

import re

from ..core import config
from ..core.logging import log, warn

# 1697x1372 布局下左侧「报表」与子项的位置
MENU_REPORT = (40, 424)
MODAL_CLOSE = (1312, 619)

NUM_RE = re.compile(r"(-?\d+(?:\.\d+)?)\s*元?")
PLAIN_NUM_RE = re.compile(r"^(-?\d+(?:\.\d+)?)$")


def _blocks():
    from ..pdd import client
    return client.ocr_blocks(client.grab(client.find_window(), None))


def close_modal() -> bool:
    """关掉「后台任务列表」之类挡住点击的模态框。"""
    from ..pdd import client
    txt = " ".join(b["text"] for b in _blocks())
    if "后台任务列表" not in txt:
        return False
    client.click(0, *MODAL_CLOSE)
    log("已关闭后台任务弹窗", "profit")
    import time
    time.sleep(2.0)
    return True


def _click_text(text: str, xmax: int = 300) -> bool:
    from ..pdd import client
    for b in _blocks():
        if b["text"].strip() == text and b["x"] < xmax:
            client.click(0, b["x"] + 30, b["y"] + 6)
            return True
    return False


def open_report() -> bool:
    """报表 → 利润报表（取第二个，那个才是实时报表）。"""
    import time
    from ..pdd import client

    close_modal()
    client.click(0, *MENU_REPORT)
    time.sleep(3.2)
    items = [b for b in _blocks() if 70 < b["x"] < 240 and 130 < b["y"] < 800]
    targets = [b for b in items if b["text"].strip() == "利润报表"]
    if not targets:
        warn("左侧没展开报表子菜单", "profit")
        return False
    t = targets[-1]
    client.click(0, t["x"] + 30, t["y"] + 6)
    time.sleep(7.0)
    return True


# 利润报表的列锚点（1697x1372 布局，实测）
# 指标名在 y≈569，数值在 y≈594，每个指标一列
COLUMNS = {
    "退款金额": 170,
    "收入": 429,
    "成本": 690,
    "费用": 950,
    "利润": 1209,
}
LABEL_Y = 569
VALUE_DY = (12, 45)      # 数值相对标签的纵向偏移范围
VALUE_DX = 90            # 横向容差


def _num(text: str) -> float | None:
    """从 OCR 文本里抠数字。注意 OCR 常把 0 认成字母 O。"""
    t = text.strip().replace("O", "0").replace("o", "0")
    t = t.replace("，", "").replace(",", "")
    m = re.search(r"(-?\d+(?:\.\d+)?)", t)
    return float(m.group(1)) if m else None


def read(shot: str | None = None) -> dict:
    """按列锚点读五个指标，比按标签找更稳。"""
    from ..pdd import client
    blocks = _blocks()
    txt = " ".join(b["text"] for b in blocks)
    if "利润" not in txt:
        return {"ok": False, "error": "当前页不是利润报表"}

    out: dict[str, float] = {}
    for name, cx in COLUMNS.items():
        # 找该列下方 12~45px 内的数值，取最靠近的
        cands = []
        for b in blocks:
            if abs(b["x"] - cx) > VALUE_DX:
                continue
            dy = b["y"] - LABEL_Y
            if not (VALUE_DY[0] <= dy <= VALUE_DY[1]):
                continue
            v = _num(b["text"])
            if v is not None:
                cands.append((dy, v))
        if cands:
            cands.sort()
            out[name] = cands[0][1]

    if shot:
        client.grab(client.find_window(), config.SHOTS / shot)

    ok = len(out) >= 4
    return {"ok": ok, "values": out,
            "raw_hint": "" if ok else txt[:150]}
