"""系统地「点着学」拼多多官方 ERP：逐个菜单点开，OCR 记录功能与按钮。

思路：ERP 是自绘页面，没有可读的 DOM/无障碍树，唯一能拿到的就是
截图 + OCR。所以学习流程就是机械地：点菜单 → 等渲染 → 截图 → OCR
→ 把文字块按位置整理成结构 → 存 JSON。

产出：
  data/erp_learn.json      结构化的学习结果
  shots/learn/<模块>.png    每个模块的截图
"""
from __future__ import annotations

import json
import re
import time

from ..core import config
from ..core.logging import log, warn

LEARN_FILE = config.DATA / "erp_learn.json"
SHOT_DIR = config.SHOTS / "learn"

# 左侧一级菜单（ERP 内），y 是当前窗口布局下的近似值，实际按 OCR 定位
TOP_MENUS = ["订单", "售后", "采购", "库存", "报表", "商品", "设置", "教程"]

SKIP_WORDS = ("首页", "官方ERP", "回到客户端", "存到桌面", "多店铺设置",
              "搜索功能", "可关联200家店铺", "刷新")


def _load() -> dict:
    try:
        return json.loads(LEARN_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"modules": {}, "updated_at": ""}


def _save(d: dict) -> None:
    d["updated_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    LEARN_FILE.parent.mkdir(parents=True, exist_ok=True)
    LEARN_FILE.write_text(json.dumps(d, ensure_ascii=False, indent=1),
                          encoding="utf-8")


def _find(text: str, xmax: int = 120):
    from ..pdd import client
    img = client.grab(client.find_window(), None)
    for b in client.ocr_blocks(img):
        if b["text"].strip() == text and b["x"] <= xmax:
            return b
    return None


def _snapshot(name: str) -> dict:
    """截一屏，返回结构化描述。"""
    from ..pdd import client
    SHOT_DIR.mkdir(parents=True, exist_ok=True)
    hwnd = client.find_window()
    img = client.grab(hwnd, SHOT_DIR / f"{name}.png")
    blocks = client.ocr_blocks(img)

    texts = []
    for b in blocks:
        t = b["text"].strip()
        if not t or t in SKIP_WORDS:
            continue
        texts.append({"t": t, "x": b["x"], "y": b["y"]})

    # 左侧二级菜单（缩进在 x 60~200 之间）
    sub = [t["t"] for t in texts if 60 <= t["x"] <= 210 and 120 < t["y"] < 700]
    # 页面标题（顶部 tab 区）
    tabs = [t["t"] for t in texts if t["y"] < 120 and t["x"] > 90]
    # 按钮样式的短词（2~6 字，且不在最左侧）
    buttons = []
    for t in texts:
        s = t["t"]
        if 2 <= len(s) <= 6 and t["x"] > 200 and not re.search(r"\d", s):
            if s not in buttons:
                buttons.append(s)

    return {"tabs": tabs[:8], "submenu": sub[:16], "buttons": buttons[:40],
            "text_count": len(texts),
            "shot": str(SHOT_DIR / f"{name}.png")}


def learn_module(menu: str) -> dict:
    """点开一个一级菜单，展开子菜单，逐项点开记录。"""
    from ..pdd import client

    b = _find(menu)
    if not b:
        warn(f"找不到菜单「{menu}」", "erp-learn")
        return {"error": "menu-not-found"}

    client.click(0, b["x"] + 8, b["y"] + 8)
    time.sleep(3.0)

    home = _snapshot(f"{menu}-主页面")
    log(f"[{menu}] 主页 OCR {home['text_count']} 块，子菜单 {home['submenu']}", "erp-learn")

    subs = {}
    for name in home["submenu"][:10]:
        if len(name) < 2 or len(name) > 8:
            continue
        sb = _find(name, xmax=220)
        if not sb:
            continue
        client.click(0, sb["x"] + 6, sb["y"] + 6)
        time.sleep(2.5)
        subs[name] = _snapshot(f"{menu}-{name}")
        log(f"[{menu}] 子项「{name}」已记录", "erp-learn")
        # 回到该模块主页，准备点下一个子项
        mb = _find(menu)
        if mb:
            client.click(0, mb["x"] + 8, mb["y"] + 8)
            time.sleep(2.0)

    return {"home": home, "sub": subs}


def learn_all(only: list[str] | None = None) -> dict:
    data = _load()
    menus = only or TOP_MENUS
    for i, m in enumerate(menus, 1):
        if m in data["modules"] and not only:
            log(f"[{i}/{len(menus)}] {m} 已学过，跳过", "erp-learn")
            continue
        log(f"[{i}/{len(menus)}] 开始学 {m}", "erp-learn")
        try:
            data["modules"][m] = learn_module(m)
        except Exception as e:  # noqa: BLE001
            warn(f"{m} 学习失败: {e}", "erp-learn")
            data["modules"][m] = {"error": str(e)[:200]}
        _save(data)
    return {"modules": len(data["modules"]), "file": str(LEARN_FILE)}


def progress() -> dict:
    d = _load()
    done = [k for k, v in d.get("modules", {}).items() if "error" not in v]
    return {"done": done, "total": len(TOP_MENUS),
            "remaining": [m for m in TOP_MENUS if m not in done],
            "file": str(LEARN_FILE), "updated_at": d.get("updated_at")}
