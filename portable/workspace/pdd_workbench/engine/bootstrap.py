"""扫码接力 + 守护，一个进程全包。

用途：拼多多后台的登录态会过期，而过期后必须人工扫码。
所以把「等登录」和「跑守护」合成一个进程：

  1. 自己开一个可见的 Edge 停在订单页
  2. 轮询页面：出现「全部订单」= 已登录
  3. 登录成功后保存 cookie、关掉窗口，立刻开始守护
  4. 守护跑到 --until 指定时间

用户只需要在窗口里扫一次码，什么时候扫都行，扫完自动开工。
"""
from __future__ import annotations

import time
from datetime import datetime

from ..core import config, cookies
from ..core.logging import log, warn
from . import watch

ORDERS = "https://mms.pinduoduo.com/orders/list"


def _open_login_window():
    """开一个可见 Edge 停在订单页（未登录时就是扫码页）。"""
    from ..browser.edge import Edge

    edge = Edge(headless=False, port=9412)
    edge.start()
    page = edge.page("about:blank")
    page.send("Emulation.setDeviceMetricsOverride",
              {"width": 1500, "height": 950,
               "deviceScaleFactor": 1, "mobile": False})
    page.goto(ORDERS, wait="domcontentloaded", timeout=60)
    return edge, page


def _logged_in(page) -> bool:
    try:
        txt = page.text() or ""
    except Exception:
        return False
    return ("全部订单" in txt) and ("扫码登录" not in txt)


def wait_and_run(until: str = "21:00") -> int:
    hh, mm = (int(x) for x in until.split(":"))
    now = datetime.now()
    deadline = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
    if deadline <= now:
        print(f"截止时间 {until} 已过")
        return 2

    log(f"打开扫码窗口，最晚等到 {deadline:%H:%M}；扫码后自动开始守护", "bootstrap")

    # 快速路径：登录态还有效就直接跑，不开窗口打扰用户
    try:
        if watch.pdd_login_ok():
            log("登录态仍有效，直接开始守护（不弹窗）", "bootstrap")
            r = watch.run(until=until, interval=1800)
            print("守护结束：", r)
            return 0
    except Exception as e:  # noqa: BLE001
        warn(f"登录态探测失败，转人工扫码: {e}", "bootstrap")

    edge = page = None
    try:
        edge, page = _open_login_window()
    except Exception as e:  # noqa: BLE001
        warn(f"打开窗口失败: {e}", "bootstrap")
        return 1

    try:
        while datetime.now() < deadline:
            if _logged_in(page):
                cks = edge.cookies()
                f = cookies.save("pinduoduo", cks)
                log(f"已登录，保存 {len(cks)} 条 cookie → {f}", "bootstrap")
                break
            time.sleep(5)
        else:
            warn("等到截止时间仍未登录，退出", "bootstrap")
            return 1
    finally:
        try:
            edge.stop()
        except Exception:
            pass

    time.sleep(3)
    r = watch.run(until=until, interval=1800)
    print("守护结束：", r)
    return 0


def main(argv: list[str] | None = None) -> int:
    import sys as _sys

    args = list(argv if argv is not None else _sys.argv[1:])
    until, interval = "21:00", 1800
    for i, a in enumerate(args):
        if a == "--until" and i + 1 < len(args):
            until = args[i + 1]
    return wait_and_run(until=until)


if __name__ == "__main__":
    import sys

    raise SystemExit(main())
