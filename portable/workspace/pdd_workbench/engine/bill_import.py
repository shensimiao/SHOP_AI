"""把货款账单 CSV 导入 ERP，并确认后台任务状态。

流程（2026-11-10 实测通过）：
    ERP 左侧「报表」→「导入货款账单」
    → 点「导入货款账单明细」→ 弹出面板 → 点「上传文件」
    → 原生文件对话框（焦点在文件名框）→ paste_focus 粘路径 + 回车
    → 提示「导入中，已提交至后台运行」→ 点「查看任务进度」→ 读到「已完成」

两个坑：
  · 原生对话框一弹出，任何点击都会打乱焦点，只能往当前焦点控件直接粘贴
  · OCR 常把「货款」认成「贷款」，所以匹配只认「导入」+「账单明细」两条

窗口尺寸会变（见过 1697x1372 和 1550x1164 两种），所以不用硬编码坐标，
一律先用 OCR 找元素；实在找不到才退到相对比例位置。
"""
from __future__ import annotations

import csv as _csv
import time
from pathlib import Path

from ..core import config
from ..core.logging import log, warn

MENU_REPORT = (40, 420)


def _blocks():
    from ..pdd import client
    return client.ocr_blocks(client.grab(client.find_window(), None))


def _texts(blocks=None):
    blocks = blocks if blocks is not None else _blocks()
    return [(b["text"].strip(), b["x"], b["y"]) for b in blocks]


def _on_import_page(blocks=None) -> bool:
    """判断是否已经在导入页：出现横幅或上传入口即可。"""
    for t, _, _ in _texts(blocks):
        if "导入货款账单后" in t:
            return True
        if "上传文件" in t:
            return True
    return False


def _find(pred, blocks=None):
    for t, x, y in _texts(blocks):
        if pred(t):
            return {"text": t, "x": x, "y": y}
    return None


def _click(b, dx: int = 30, dy: int = 8) -> None:
    from ..pdd import client
    client.click(0, b["x"] + dx, b["y"] + dy)


def _is_import_detail(t: str) -> bool:
    # 「导入货款账单明细」/「导入贷款账单明细」都要能命中
    return "导入" in t and "账单明细" in t


def _goto_import_page() -> bool:
    from ..pdd import client

    blocks = _blocks()
    if _on_import_page(blocks):
        log("已在导入页", "billimport")
        return True

    # 顶部的「导入货款账单」标签也能直达
    tab = _find(lambda t: "导入货款账单" in t and len(t) <= 12, blocks)
    if tab:
        _click(tab, 20, 8)
        time.sleep(3.5)
        if _on_import_page():
            return True

    client.click(0, *MENU_REPORT)
    time.sleep(3.2)
    blocks = _blocks()
    item = _find(lambda t: "账单账单" in t or (t.startswith("导入") and "账单" in t
                                               and len(t) <= 10), blocks)
    if not item:
        warn("左侧没展开报表子菜单", "billimport")
        return False
    _click(item)
    time.sleep(4.5)
    return _on_import_page()


def _find_upload_button(blocks=None):
    """「上传文件」按钮，或「导入…账单明细」主按钮。"""
    b = _find(lambda t: t.strip() == "上传文件", blocks)
    if b:
        return b
    return _find(_is_import_detail, blocks)


def import_csv(csv_path: str, wait_result: float = 45.0) -> dict:
    from ..pdd import client

    p = Path(csv_path)
    if not p.exists():
        return {"ok": False, "error": f"文件不存在: {csv_path}"}
    if not client.worker_alive():
        return {"ok": False, "error": "提权 worker 不在线，先跑 client elevate"}

    if not _goto_import_page():
        return {"ok": False, "error": "没能进入「导入货款账单」页"}

    # 1) 打开导入面板（若「上传文件」还没出现，先点主按钮）
    blocks = _blocks()
    if not _find(lambda t: t.strip() == "上传文件", blocks):
        main = _find(_is_import_detail, blocks)
        if not main:
            return {"ok": False, "error": "找不到导入入口按钮"}
        _click(main, 45, 8)
        time.sleep(3.0)

    # 2) 点「上传文件」
    up = _find(lambda t: t.strip() == "上传文件")
    if not up:
        return {"ok": False, "error": "没出现「上传文件」按钮"}
    _click(up, 25, 8)
    time.sleep(3.5)

    # 3) 文件对话框：往焦点控件直接粘路径 + 回车
    r = client._send({"op": "paste_focus", "text": str(p.resolve()),
                      "enter": True}, timeout=25.0)
    if not r.get("ok"):
        return {"ok": False, "error": r.get("error") or "粘贴路径失败"}
    log(f"已提交 {p.name}，等待后台任务", "billimport")
    time.sleep(6.0)

    # 4) 确认已提交
    joined = " ".join(t for t, _, _ in _texts())
    submitted = ("已提交至后台运行" in joined) or ("导入中" in joined)

    # 5) 看任务状态
    status = ""
    task = _find(lambda t: "查看任务进度" in t)
    if task:
        _click(task, 45, 8)
        time.sleep(4.0)
        deadline = time.time() + wait_result
        while time.time() < deadline:
            j2 = " ".join(t for t, _, _ in _texts())
            if "已完成" in j2:
                status = "已完成"
                break
            if "失败" in j2:
                status = "失败"
                break
            time.sleep(4)
        if not status:
            status = "进行中"

    # 6) 关模态框（不关会挡死后续点击）。位置按窗口比例算，
    #    实测 1697x1372 时在 (1312,619)。
    if "后台任务列表" in " ".join(t for t, _, _ in _texts()):
        w = client.window_rect(client.find_window())[2]
        h = client.window_rect(client.find_window())[3]
        client.click(0, int(w * 0.773), int(h * 0.451))
        time.sleep(1.5)
        log("已关闭后台任务弹窗", "billimport")

    return {"ok": submitted or status == "已完成", "file": p.name,
            "rows": _count_rows(p), "task_status": status or "未知"}


def _count_rows(p: Path) -> int:
    try:
        with open(p, encoding="gbk", errors="replace") as f:
            rows = list(_csv.reader(f))
    except OSError:
        return 0
    for i, r in enumerate(rows):
        if r and r[0].strip() == "商户订单号":
            return len(rows) - i - 1
    return 0
