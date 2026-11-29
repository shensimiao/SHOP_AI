"""自动导出 ERP「售后单处理」的数据（GUI 控制 + OCR 定位）。

为什么要这么绕：ERP 的「导出数据」是个网页弹层，`elementFromPoint`
拿不到里面的按钮（页面在 closed shadow root 里），键盘 ↓/回车也不认。
所以只能：OCR 找坐标 → 提权 worker 按坐标点。

完整链路：
  导出数据 → （OCR找）提示对话框 → 导出 → 任务生成成功 → 前往下载中心
  → 下载 → 等 xlsx 落盘 → 改成可读名字
"""
from __future__ import annotations

import glob
import os
import shutil
import time
from pathlib import Path

from ..core import config
from ..core.logging import log, warn


def _blocks():
    from ..pdd import client
    return client.ocr_blocks(client.grab(client.find_window(), None))


def _find(text: str, exact: bool = True, ymin: int = 0):
    for b in _blocks():
        t = b["text"].strip()
        if (t == text) if exact else (text in t):
            if b["y"] >= ymin:
                return b
    return None


def _click_block(b, dx: int = 30, dy: int = 8) -> None:
    from ..pdd import client
    client.click(0, b["x"] + dx, b["y"] + dy)


def _downloads() -> set[str]:
    return set(glob.glob(os.path.join(os.path.expanduser("~"), "Downloads", "*")))


def run(timeout: float = 60.0) -> dict:
    """跑一次完整导出，返回落盘文件路径。"""
    from ..pdd import client

    if not client.worker_alive():
        return {"ok": False, "error": "提权 worker 不在线，先跑 client elevate"}

    before = _downloads()

    btn = _find("导出数据")
    if not btn:
        return {"ok": False, "error": "页面上没找到「导出数据」按钮"}
    _click_block(btn, 40, 10)
    time.sleep(2.0)

    # 下拉菜单里选「按售后单导出」
    item = _find("按售后单导出", exact=False)
    if item:
        _click_block(item, 40, 8)
        time.sleep(2.0)

    # 「提示」对话框：点右下角「导出」
    go = None
    for b in _blocks():
        if b["text"].strip() == "导出" and b["y"] > 700:
            go = b
    if go:
        _click_block(go, 10, 10)
        time.sleep(4.0)
    else:
        warn("没看到「提示」对话框，可能直接开始导出了", "erpexport")

    # 「前往下载中心」
    link = _find("前往下载中心", exact=False)
    if link:
        _click_block(link, 30, 8)
        time.sleep(4.0)

    # 下载中心里点第一个「下载」
    dl_done = False
    for _ in range(6):
        img_blocks = _blocks()
        dls = [b for b in img_blocks if b["text"].strip() == "下载"]
        if dls:
            _click_block(dls[0], 8, 8)
            dl_done = True
            break
        time.sleep(2.0)
    if not dl_done:
        warn("下载中心里没看到「下载」链接", "erpexport")

    # 等文件落盘（先出现 .tmp，再改名）
    out = None
    t0 = time.time()
    while time.time() - t0 < timeout:
        time.sleep(1.5)
        new = _downloads() - before
        for p in new:
            if p.endswith(".tmp"):
                continue
            if Path(p).stat().st_size > 2000:
                out = p
                break
        if out:
            break

    if not out:
        # tmp 已经写完但没改名的情况
        tmps = [p for p in (_downloads() - before) if p.endswith(".tmp")]
        if tmps:
            out = tmps[0]

    if not out:
        return {"ok": False, "error": "等了半天没拿到导出文件"}

    dest = config.DATA / "import" / f"erp_aftersale_{time.strftime('%Y%m%d-%H%M')}.xlsx"
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(out, dest)
    log(f"导出文件已保存: {dest}", "erpexport")
    return {"ok": True, "path": str(dest), "raw": out,
            "size": dest.stat().st_size}
