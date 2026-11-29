"""在已登录的 9600 浏览器上执行 1688 订单导出（复用现有会话，不另开浏览器）。

用法：py -m pdd_workbench.engine.s1688_export_now [--wait 8]
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

from ..core import cdp as C
from ..core import config
from . import s1688_export as S

PORT = 9600


def orders_page():
    for t in C.list_targets(PORT):
        if "1688.com" in (t.get("url") or "") and t.get("type") == "page":
            return C.connect_target(PORT, t["id"])
    # 没有就新开一个
    return None


def downloads() -> set[str]:
    return S._downloads()


def main(wait_minutes: float = 8.0) -> None:
    page = orders_page()
    if not page:
        print("9600 上没有 1688 页面，先打开订单列表")
        return
    print("page:", page.evaluate("location.href")[:80])

    before = downloads()
    if not page.evaluate(S.CLICK_TEXT_JS % "导出当前条件"):
        print("没找到「导出当前条件」")
        return
    time.sleep(2.5)
    page.evaluate(S.CLICK_TEXT_JS % "查看过往导出报表")
    time.sleep(2.5)

    if not S._ready_recent(page, 10):
        print("生成新报表…")
        page.evaluate(S.CLICK_TEXT_JS % "生成新报表")
        deadline = time.time() + wait_minutes * 60
        while time.time() < deadline:
            time.sleep(20)
            page.evaluate(S.CLICK_TEXT_JS % "刷新")
            time.sleep(3)
            if S._has_ready(page):
                break
        else:
            print(f"等了 {wait_minutes} 分钟未完成")
            return

    for attempt in range(3):
        pos = page.evaluate(S.DOWNLOAD_POS_JS)
        if not pos:
            print("没找到「下载」链接")
            return
        p = json.loads(pos)
        print(f"点下载 @({p['x']:.0f},{p['y']:.0f}) 第{attempt + 1}次")
        S._cdp_click(page, p["x"], p["y"])
        t0 = time.time()
        while time.time() - t0 < 25:
            time.sleep(2.5)
            new = downloads() - before
            done = [f for f in new if f.endswith(".xlsx") and os.path.getsize(f) > 2000]
            if done:
                src = max(done, key=os.path.getmtime)
                dest = Path(config.DATA) / "import" / f"1688_orders_{time.strftime('%Y%m%d-%H%M')}.xlsx"
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(Path(src).read_bytes())
                print("导出文件:", dest, dest.stat().st_size)
                return
        print("这次没反应，重试")
    print("3 次都没拿到文件")


if __name__ == "__main__":
    w = 8.0
    if "--wait" in sys.argv:
        w = float(sys.argv[sys.argv.index("--wait") + 1])
    main(w)
