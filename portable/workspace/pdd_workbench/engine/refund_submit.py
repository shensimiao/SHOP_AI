"""在 1688 上自动填写并提交退款申请。

流程（全部靠 OCR 定位 + 坐标点击 + 键盘输入，不依赖 DOM 选择器，
因为 1688 的控件大量位于 closed shadow root）：

  1. 打开 ?orderIds=<1688单号> 精确过滤到那一单
  2. 点「申请退款」→ 新标签打开 apply-refund.html
  3. 校验表单上的订单号 == 预期单号（硬门禁，防退错单）
  4. 选「退货退款」→ 下一步
  5. 退款原因选「质量问题」
  6. 退款金额 + 退运费 凑成「已付金额」
  7. 截图 → 默认停在这里（dry-run）
  8. --execute 才点「提交申请」

安全阀：
  - 默认 dry-run，只填不交
  - 订单号不匹配一律中止
  - 退款总额超过已付金额一律中止
  - 每一步都留截图
"""
from __future__ import annotations

import re
import time
from datetime import datetime

from ..core import config
from ..core.logging import log, warn

LIST = ("https://air.1688.com/app/ctf-page/trade-order-list/buyer-order-list.html"
        "?tradeStatus=waitbuyerreceive&page=1&pageSize=10&orderIds={oid}")

# 不再注入 deviceMetrics：真实鼠标点击依赖 innerWidth 与窗口真实尺寸一致
VIEWPORT = None


class SubmitError(RuntimeError):
    pass


class AlreadySubmitted(SubmitError):
    """该单已经有售后记录，不需要再提交。"""


def _ocr(page, path):
    from PIL import Image
    from rapidocr_onnxruntime import RapidOCR
    import numpy as np

    global _ENGINE
    try:
        _ENGINE
    except NameError:
        _ENGINE = None
    if _ENGINE is None:
        _ENGINE = RapidOCR()
    page.screenshot(str(path))
    res, _ = _ENGINE(np.array(Image.open(path).convert("RGB")))
    items = []
    for box, text, _c in (res or []):
        xs = [p[0] for p in box]
        ys = [p[1] for p in box]
        t = str(text).strip()
        if t:
            items.append({"t": t, "x": int((min(xs) + max(xs)) / 2),
                          "y": int((min(ys) + max(ys)) / 2)})
    return items


def _click(page, x, y, settle=0.7):
    """按 CSS 坐标点击——一律用真实鼠标（CDP 合成点击会被 1688 组件吞掉）。"""
    from ..core import mouse

    mouse.click_css(page, x, y, settle=settle)


def _find(items, text, exact=True, ymin=0, ymax=99999):
    for it in items:
        if ymin <= it["y"] <= ymax:
            if (it["t"] == text) if exact else (text in it["t"]):
                return it
    return None


def _wait_for(page, text, *, shot_path, exact=True, timeout=20.0,
              ymin=0, ymax=99999):
    """轮询等某个文字出现。

    1688 的页面是分批渲染的：底部操作栏常常比主体晚几秒才出现，
    单次 OCR 会漏掉「下一步」「提交申请」，所以必须轮询。
    """
    t0 = time.time()
    last = []
    while time.time() - t0 < timeout:
        last = _ocr(page, shot_path)
        hit = _find(last, text, exact=exact, ymin=ymin, ymax=ymax)
        if hit:
            return hit, last
        page.evaluate("new Promise(r=>setTimeout(r,1000))")
    return None, last


def _press_delete(page):
    for t in ("keyDown", "keyUp"):
        page.send("Input.dispatchKeyEvent",
                  {"type": t, "key": "Delete", "code": "Delete",
                   "windowsVirtualKeyCode": 46})
        time.sleep(0.05)


def _type(page, text):
    page.send("Input.insertText", {"text": text})
    time.sleep(0.3)


def _ocr_region(path, box, scale: float = 2.2):
    """裁剪 + 放大后再 OCR。

    1688 的橙色主按钮是白字橙底，整页 OCR 会把它读成乱码
    （实测「下一步」被读成 "1L"，置信度 0.61）。放大后能稳定识别。
    """
    from PIL import Image
    from rapidocr_onnxruntime import RapidOCR
    import numpy as np

    global _ENGINE
    try:
        _ENGINE
    except NameError:
        _ENGINE = None
    if _ENGINE is None:
        _ENGINE = RapidOCR()

    im = Image.open(path).convert("RGB")
    x0, y0, x1, y1 = box
    crop = im.crop((x0, y0, min(x1, im.width), min(y1, im.height)))
    crop = crop.resize((int(crop.width * scale), int(crop.height * scale)),
                       Image.LANCZOS)
    res, _ = _ENGINE(np.array(crop))
    out = []
    for b, text, _c in (res or []):
        xs = [p[0] for p in b]
        ys = [p[1] for p in b]
        t = str(text).strip()
        if t:
            out.append({"t": t,
                        "x": int(min(xs) / scale) + x0,
                        "y": int(min(ys) / scale) + y0})
    return out


def _find_button(page, text, *, shot_path, timeout=25.0):
    """先整页 OCR；找不到就放大底部操作栏再找一次。"""
    t0 = time.time()
    items = []
    while time.time() - t0 < timeout:
        items = _ocr(page, shot_path)
        hit = _find(items, text)
        if hit:
            return hit, items

        from PIL import Image as _I
        try:
            w, h = _I.open(shot_path).size
        except Exception:
            w, h = 1600, 1100
        for box in ((0, int(h * 0.72), w, h),
                    (int(w * 0.45), int(h * 0.72), w, h)):
            for it in _ocr_region(shot_path, box):
                if it["t"] == text or text in it["t"]:
                    return {"t": text, "x": it["x"], "y": it["y"]}, items
        page.evaluate("new Promise(r=>setTimeout(r,900))")
    return None, items


def _select_all(page):
    for t in ("keyDown", "keyUp"):
        page.send("Input.dispatchKeyEvent",
                  {"type": t, "modifiers": 2, "key": "a", "code": "KeyA",
                   "windowsVirtualKeyCode": 65})
        time.sleep(0.05)


def _money(s):
    m = re.search(r"([\d]+(?:\.\d{1,2})?)", str(s).replace(",", ""))
    return float(m.group(1)) if m else None


_NUM_ONLY = re.compile(r"^[￥¥]?\s*(\d+(?:\.\d{1,2})?)$")


def _value_near(items, lab, *, xmin=0, xmax=99999, ytol=32):
    """找标签同一行右侧的金额。

    不能要求值里带「￥」：实测 OCR 会把输入框内的 ￥ 丢掉，
        (221, 234) '*退款金额'   (220, 338) '27.25'
    所以只按「纯数字（允许带￥）」匹配，并取 y 最近的那个。
    """
    if not lab:
        return None
    cands = []
    for it in items:
        if it is lab:
            continue
        if not (xmin <= it["x"] <= xmax):
            continue
        if not _NUM_ONLY.match(it["t"].strip()):
            continue
        dy = abs(it["y"] - lab["y"])
        if dy <= ytol:
            cands.append((dy, it))
    if not cands:
        return None
    cands.sort(key=lambda z: z[0])
    return _money(cands[0][1]["t"])


def _hold_until_done(form, order_id, report, shots, tag, timeout):
    """等用户手动点「提交申请」。

    判定：连续两次 OCR 都读不到「提交申请」→ 认为已离开表单页。
    超时则保留窗口不关闭，返回 waiting，由用户自己决定。
    """
    t0 = time.time()
    gone = 0
    while time.time() - t0 < timeout:
        time.sleep(3)
        try:
            txt = " ".join(it["t"] for it in
                           _ocr(form, shots / f"{tag}-hold.png"))
        except Exception:
            report.update({"executed": True, "success": True, "manual": True,
                           "note": "窗口已关闭，视为已完成"})
            log(f"[已关闭] {order_id}", "submit")
            return report
        if "提交申请" not in txt:
            gone += 1
            if gone >= 2:
                report.update({"executed": True, "success": True, "manual": True,
                               "after_shot": str(shots / f"{tag}-hold.png")})
                log(f"[提交成功] {order_id} 用户已手动提交", "submit")
                return report
        else:
            gone = 0
    report.update({"executed": False, "success": False, "manual": True,
                   "note": f"等待 {int(timeout)} 秒仍未提交，窗口保持打开"})
    warn(f"[超时未提交] {order_id} 窗口仍开着，可继续手动提交", "submit")
    return report


def _fill_description(form, text, items, shot_path):
    """填写「补充描述和凭证」。

    定位方式：优先点占位符「请输入」，退而求其次点「补充描述和凭证」标签下方。
    文本框是普通 textarea（不在 shadow 里），点中后 Input.insertText 就能写进去。
    """
    if not text:
        return ""
    text = text[:200]                      # 平台限 200 字

    target = None
    for it in items:
        if it["t"] == "请输入":
            target = it
            break
    if target is None:
        lab = None
        for it in items:
            if "补充描述" in it["t"]:
                lab = it
                break
        if lab:
            target = {"x": lab["x"], "y": lab["y"] + 55}

    if target is None:
        # 最后一招：扫一遍整页找「请输入」
        for it in _ocr_region(shot_path, (0, 400, 1000, 900)):
            if it["t"] == "请输入":
                target = it
                break

    if target is None:
        return ""

    _click(form, target["x"], target["y"], 0.6)
    time.sleep(0.3)
    _type(form, text)
    form.evaluate("new Promise(r=>setTimeout(r,800))")
    return text


def _select_self_send(form, items) -> bool:
    """把「退货方式」切到「自行寄回」。

    radio 是个 DIV，点文字没用（实测无反应）。`document.elementFromPoint`
    能穿透 closed shadow root 拿到真实节点。

    关键坑：硬猜 dx 很容易打到左边「上门取件」卡片的边缘（两张卡片相邻），
    那样只是把已选中的默认项又点了一次，看着"成功"其实没换。
    所以这里横向扫描，只认 class 含 official-logistics-item 的节点。
    """
    ss = _find(items, "自行寄回")
    if not ss:
        return False
    for dx in range(40, 168, 8):
        x, y = ss["x"] - dx, ss["y"]
        try:
            cls = form.evaluate(
                f"(() => {{ const el = document.elementFromPoint({x}, {y});"
                f" return el ? (el.className || '').toString() : ''; }})()") or ""
        except Exception:
            continue
        if "official-logistics-item" not in cls:
            continue
        try:
            form.evaluate(
                f"(() => {{ const el = document.elementFromPoint({x}, {y});"
                f" if (el) el.click(); }})()")
        except Exception:
            continue
        time.sleep(1.2)
        try:
            cur = form.evaluate(
                f"(() => {{ const el = document.elementFromPoint({x}, {y});"
                f" return el ? (el.className || '').toString() : ''; }})()") or ""
        except Exception:
            cur = ""
        if "checked" in cur:
            return True
    return False


def should_fill_freight(goods_status: str | None) -> bool:
    """是否填写「退运费」。

    业务规则（用户口径）：
      - 发货物流仍在运输中  → 填运费（运费能要回来）
      - 买家已签收          → 不填运费（货已送达，运费不退）

    「买家退货*」说明买家先签收才可能退货，同样按已签收处理。
    只有「含签收」或「含退货」两种才不填，其余（未揽件/发货在途/
    拦截退回在途）都填。
    """
    g = goods_status or ""
    if "签收" in g:
        return False
    if "退货" in g:
        return False
    return True


def _click_element(form, x, y) -> str:
    """用 elementFromPoint 点真实节点，返回元素标签。

    「提交申请」是个 <Q-BUTTON> 自定义元素。CDP 的坐标点击（Input.dispatchMouseEvent）
    会被它吞掉——同一个坐标对「下一步」有效，对提交无效。
    但 `document.elementFromPoint` 能穿透 closed shadow root 拿到 Q-BUTTON 本体，
    直接 `.click()` 就能触发。实测：点完后 12 秒离开表单，订单转为「退款中」。
    """
    try:
        return form.evaluate(
            f"(() => {{ const el = document.elementFromPoint({x}, {y});"
            f" if (!el) return ''; el.click();"
            f" return el.tagName; }})()") or ""
    except Exception:
        return ""


def _open_form(edge, port, page, order_id):
    from ..core import cdp as C
    before = {t["id"] for t in C.list_targets(port)}
    # 优先用 shadow DOM 深搜拿“申请退款”真实坐标，OCR 会受滚动影响
    rect = page.evaluate("""(() => {
      const seen = new Set();
      function walk(root) {
        if (!root || seen.has(root)) return null;
        seen.add(root);
        for (const el of root.querySelectorAll('*')) {
          const t = (el.innerText || '').trim();
          if (t === '申请退款') {
            const r = el.getBoundingClientRect();
            if (r.width > 0 && r.height > 0) return {x:r.x+r.width/2, y:r.y+r.height/2};
          }
          if (el.shadowRoot) {
            const got = walk(el.shadowRoot);
            if (got) return got;
          }
        }
        return null;
      }
      return walk(document);
    })()""")
    if rect:
        _click(page, rect["x"], rect["y"], 1.0)
    else:
        items = _ocr(page, config.SHOTS / f"rf-{order_id}-list.png")
        btn = _find(items, "申请退款")
        if not btn:
            raise AlreadySubmitted("列表页没有「申请退款」按钮，该单可能已提交过售后")
        _click(page, btn["x"], btn["y"], 1.0)
    for _ in range(24):
        time.sleep(0.5)
        new = [t for t in C.list_targets(port)
               if t["id"] not in before and t.get("type") == "page"]
        if new:
            f = C.connect_target(port, new[0]["id"])
            f.wait_ready(30)
            f.evaluate("new Promise(r=>setTimeout(r,6000))")
            return f
    # 部分账号的退款表单在同一个标签页打开
    try:
        url = page.evaluate("location.href") or ""
    except Exception:
        url = ""
    if "apply-refund" in url or "refund" in url:
        page.evaluate("new Promise(r=>setTimeout(r,4000))")
        return page
    # 兼容 DOM 文本可读的页面
    try:
        text = page.evaluate("document.body ? document.body.innerText : ''") or ""
    except Exception:
        text = ""
    if "退款信息" in text or "退货退款" in text:
        page.evaluate("new Promise(r=>setTimeout(r,4000))")
        return page
    raise SubmitError("没有打开退款申请页")


def _close_assistant(page) -> bool:
    """关掉 1688 采购助手欢迎弹窗（按钮在 shadow DOM，坐标会变）。"""
    try:
        rect = page.evaluate("""(() => {
          const seen = new Set();
          function walk(root) {
            if (!root || seen.has(root)) return null;
            seen.add(root);
            for (const el of root.querySelectorAll('*')) {
              const t = (el.innerText || '').trim();
              if (t === '我知道了') {
                const r = el.getBoundingClientRect();
                if (r.width > 0 && r.height > 0) return {x:r.x+r.width/2, y:r.y+r.height/2};
              }
              if (el.shadowRoot) {
                const got = walk(el.shadowRoot);
                if (got) return got;
              }
            }
            return null;
          }
          return walk(document);
        })()""")
        if not rect:
            return False
        page.send("Input.dispatchMouseEvent", {
            "type": "mousePressed", "x": rect["x"], "y": rect["y"], "button": "left", "clickCount": 1})
        page.send("Input.dispatchMouseEvent", {
            "type": "mouseReleased", "x": rect["x"], "y": rect["y"], "button": "left", "clickCount": 1})
        time.sleep(1.5)
        return True
    except Exception:
        return False


def submit_one(edge, port: int, order_id: str, *, execute: bool = False,
               reason: str = "质量问题", shots_prefix: str = "",
               hold: bool = False, hold_timeout: float = 300.0,
               desc: str = "", self_send: bool = True,
               fill_freight: bool = True) -> dict:
    """对单个 1688 订单发起退款申请。返回执行报告。"""
    from ..browser import jspage

    tag = shots_prefix or order_id
    shots = config.SHOTS
    shots.mkdir(parents=True, exist_ok=True)
    # 留窗模式超时后，表单标签页必须保留，否则用户没东西可点
    keep_open = False

    page = edge.page("about:blank")
    try:
        jspage.inject_cookies(page, "1688")
        page.goto(LIST.format(oid=order_id), wait="domcontentloaded", timeout=50)
        page.wait_ready(30)
        page.evaluate("new Promise(r=>setTimeout(r,6000))")
        for _ in range(4):
            try:
                k = page.evaluate(jspage.DISMISS_JS) or 0
            except Exception:
                k = 0
            if not k:
                break
            page.evaluate("new Promise(r=>setTimeout(r,1200))")
        page.evaluate("new Promise(r=>setTimeout(r,2500))")
        # 关闭 1688 采购助手欢迎弹窗：它会盖住订单卡片，OCR 找不到“申请退款”
        _close_assistant(page)

        items = _ocr(page, shots / f"{tag}-01-list.png")
        seen = [it["t"] for it in items if re.fullmatch(r"\d{15,25}", it["t"])]
        if seen and order_id not in seen:
            raise SubmitError(f"列表里出现的订单号 {seen[:2]} 与预期 {order_id} 不符")

        form = _open_form(edge, port, page, order_id)
        try:
            items = _ocr(form, shots / f"{tag}-02-form.png")

            # 硬门禁：表单上的订单号必须一致
            order_txt = [it["t"] for it in items if re.fullmatch(r"\d{15,25}", it["t"])]
            if order_id not in order_txt:
                raise SubmitError(f"表单订单号校验失败：页面显示 {order_txt[:2]}，"
                                  f"预期 {order_id}")

            # 已付金额：右侧「订单详情」里，取同一行最近的那个 ￥ 值。
            # 不能用「第一个 y 差 <12 的」，OCR 的行高抖动会把「运费」读进来。
            lab = _find(items, "已付金额")
            paid = _value_near(items, lab, xmin=1150)
            if paid is None:
                raise SubmitError("读不到「已付金额」，中止")

            # 选「退货退款」
            opt, items = _wait_for(form, "退货退款",
                                   shot_path=shots / f"{tag}-02b-opt.png")
            if not opt:
                raise SubmitError("找不到「退货退款」选项")
            _click(form, opt["x"], opt["y"], 1.0)

            nxt, items = _find_button(form, "下一步",
                                      shot_path=shots / f"{tag}-03-sel.png")
            if not nxt:
                raise SubmitError("找不到「下一步」")
            _click(form, nxt["x"], nxt["y"], 1.0)
            form.evaluate("new Promise(r=>setTimeout(r,5000))")

            _, items = _wait_for(form, "退款信息",
                                 shot_path=shots / f"{tag}-04-step2.png")

            # 退款原因
            cur = _find(items, "无理由退货")
            if cur and reason != "无理由退货":
                _click(form, cur["x"], cur["y"], 1.2)
                form.evaluate("new Promise(r=>setTimeout(r,1800))")
                items2 = _ocr(form, shots / f"{tag}-05-reason.png")
                pick = _find(items2, reason)
                if not pick:
                    raise SubmitError(f"退款原因里找不到「{reason}」")
                _click(form, pick["x"], pick["y"], 1.0)
                items = _ocr(form, shots / f"{tag}-06-after-reason.png")

            # 退款金额（默认是商品金额，保持不动），退运费补到"已付金额"
            # 标签在页面上是「*退款金额」，但 OCR 常把星号读掉或加空格，
            # 所以只按「退款金额」做包含匹配。
            lab = _find(items, "退款金额", exact=False)
            amount = _value_near(items, lab, xmin=200, xmax=700)
            if amount is None:
                raise SubmitError("读不到「退款金额」")

            freight = round(paid - amount, 2)
            max_freight = None
            for i, it in enumerate(items):
                if "最多" in it["t"] and it["t"].startswith("最多￥"):
                    v = _money(it["t"])
                    if v and (max_freight is None or v > max_freight):
                        max_freight = v
            if max_freight is not None:
                freight = min(freight, max_freight)

            # 已签收的单不填运费：货已送到，运费不该退。
            # 而且实测「在退运费里打字」会让提交按钮点不动，不填反而更顺。
            if not fill_freight:
                freight = 0.0

            lab = _find(items, "退运费", exact=False)
            field = None
            if lab:
                cands = [it for it in items
                         if abs(it["y"] - lab["y"]) < 14 and "￥" in it["t"]
                         and it["t"] != lab["t"]]
                if cands:
                    field = cands[0]

            if freight > 0:
                if field:
                    _click(form, field["x"], field["y"], 0.5)
                    _select_all(form)
                    _type(form, f"{freight:.2f}")
                    form.evaluate("new Promise(r=>setTimeout(r,1200))")
                else:
                    warn("没定位到退运费输入框，保留 0", "submit")
            elif field:
                # 已签收的单不填运费：页面默认会把运费算进合计，
                # 只是「不输入」清不掉它，必须主动全选删除。
                _click(form, field["x"], field["y"], 0.5)
                _select_all(form)
                _press_delete(form)
                form.evaluate("new Promise(r=>setTimeout(r,1200))")
                log("已清空页面默认运费", "submit")

            # 退货方式切到「自行寄回」（买家已经寄回，不需要平台上门取件）
            self_send_ok = False
            if self_send:
                self_send_ok = _select_self_send(form, items)
                if self_send_ok:
                    log("退货方式已切换为「自行寄回」", "submit")
                else:
                    warn("「自行寄回」没选上，保持默认的上门取件", "submit")

            # 补充描述：默认自动填写（内容由调用方按 PDD 售后单生成）。
            # 这一步放在金额之后、提交之前，不影响金额校验。
            desc_filled = ""
            if desc:
                desc_filled = _fill_description(
                    form, desc, items, shots / f"{tag}-07a-desc.png")
                if not desc_filled:
                    warn("补充描述没填上（找不到输入框），其余照常", "submit")

            btn, items = _find_button(form, "提交申请",
                                      shot_path=shots / f"{tag}-07-filled.png")
            if not btn:
                raise SubmitError("找不到「提交申请」按钮")

            # 提交前硬校验：
            #   - 要退运费时，合计必须等于已付金额
            #   - 不退运费（已签收）时，合计必须等于商品金额
            expect = paid if fill_freight else amount
            total_txt = None
            for it in items:
                if "申请退款" in it["t"] and "￥" in it["t"]:
                    total_txt = _money(it["t"].split("￥")[-1])
                    break
            if total_txt is None:
                for it in _ocr_region(shots / f"{tag}-07-filled.png",
                                      (0, 950, 1600, 1100)):
                    if "申请退款" in it["t"]:
                        total_txt = _money(it["t"].split("￥")[-1])
                        break
            if total_txt is None:
                raise SubmitError("读不到底部申请退款合计，无法校验，中止")
            if abs(total_txt - expect) > 0.011:
                raise SubmitError(
                    f"退款合计 ¥{total_txt} 与预期 ¥{expect} 不一致"
                    f"（{'含运费' if fill_freight else '已签收不退运费'}），中止")

            report = {
                "order_id": order_id,
                "paid": paid,
                "item_amount": amount,
                "freight": freight,
                "total": total_txt,
                "reason": reason,
                "desc": desc_filled,
                "executed": False,
                "shot": str(shots / f"{tag}-07-filled.png"),
            }

            if hold:
                # 半自动留窗：表单填好后不点提交，把窗口留给用户，
                # 轮询到「提交申请」消失（= 用户点了）就进入下一单。
                log(f"[待提交] {order_id} 已填好：商品 {amount} + 运费 {freight} "
                    f"= {total_txt}（已付 {paid}）。请在打开的窗口里点「提交申请」",
                    "submit")
                rep = _hold_until_done(form, order_id, report, shots, tag,
                                       hold_timeout)
                keep_open = not rep.get("success")
                return rep

            if not execute:
                log(f"[dry-run] {order_id} 已填好：商品 {amount} + 运费 {freight} "
                    f"= {total_txt}（已付 {paid}），校验通过，未提交", "submit")
                return report

            # 提交：只点一次，然后长轮询。
            # 教训：之前"点一次等 8 秒就判定失败"是错的——1688 提交后
            # 页面跳转要 10~30 秒，误判会导致反复点击。这里改成
            # 单击一次 + 最多等 60 秒，期间绝不重复点。
            b, _ = _find_button(form, "提交申请",
                                shot_path=shots / f"{tag}-08-before-click.png")
            if not b:
                raise SubmitError("找不到「提交申请」按钮")

            # 先失焦：刚在「退运费」输入框里打完字，焦点还在输入框，
            # 第一下点击会被拿去失焦，提交按钮收不到。
            # 注意别点 (760,640)——那正好在「补充描述」文本框里，等于没失焦。
            _click(form, 200, 110, 0.8)
            time.sleep(0.8)

            tag = _click_element(form, b["x"], b["y"])
            if not tag:
                _click(form, b["x"], b["y"], 1.0)      # 兜底：坐标点击
            debug_log = tag or "coordinate-click"

            submitted = False
            deadline = time.time() + 60
            while time.time() < deadline:
                time.sleep(4)
                try:
                    txt_now = " ".join(
                        it["t"] for it in
                        _ocr(form, shots / f"{tag}-08-wait.png"))
                except Exception:
                    submitted = True          # 页面已经关了/跳走了
                    break
                if "提交申请" not in txt_now:
                    submitted = True
                    break

            after = _ocr(form, shots / f"{tag}-09-after-submit.png")
            txt = " ".join(it["t"] for it in after)
            if not submitted:
                report.update({"executed": True, "success": False,
                               "after_shot": str(shots / f"{tag}-09-after-submit.png")})
                warn(f"[提交未确认] {order_id} 等了 60 秒仍停在表单，请人工确认",
                     "submit")
                return report

            ok = any(k in txt for k in ("提交成功", "申请成功", "已提交", "等待卖家",
                                        "退款申请", "退款信息")) and "失败" not in txt
            report.update({"executed": True, "success": ok,
                           "self_send": self_send_ok,
                "fill_freight": fill_freight,
                           "submit_via": debug_log,
                           "after_shot": str(shots / f"{tag}-09-after-submit.png")})
            if ok:
                log(f"[提交成功] {order_id} 商品 {amount} + 运费 {freight} "
                    f"= {total_txt}", "submit")
            else:
                warn(f"[结果未知] {order_id} 请查看截图 {report['after_shot']}", "submit")
            return report
        finally:
            if not keep_open:
                try:
                    form.close()
                except Exception:
                    pass
    finally:
        if not keep_open:
            try:
                page.close()
            except Exception:
                pass


def build_desc(row: dict) -> str:
    """按 PDD 售后单生成「补充描述和凭证」的默认文案。"""
    from ..core import config as _cfg
    if not _cfg.get("submit", "desc_enabled", default=True):
        return ""
    tpl = _cfg.get("submit", "desc_template", default=None) or (
        "买家在拼多多申请{kind}，平台已退款¥{refund}。"
        "本单为1688代发，现申请退货退款，退回物流：{courier}{tracking}。")
    kind = row.get("as_type") or "退货退款"
    tracking = row.get("tracking") or ""
    courier = row.get("courier") or ""
    # courier_of() 认不出快递时会返回「（数字单号，按实际快递选择）」这类提示，
    # 那是给人看的，不能写进正文。
    if courier.startswith("（"):
        courier = ""
    if not tracking:
        s = tpl.replace("，退回物流：{courier}{tracking}", "").replace(
            "退回物流：{courier}{tracking}", "")
        tpl = s
        courier = tracking = ""
    try:
        return tpl.format(kind=kind, refund=row.get("refund", ""),
                          courier=courier, tracking=tracking,
                          aftersale_no=row.get("aftersale_no", ""),
                          sku=row.get("sku", ""))[:200]
    except (KeyError, IndexError, ValueError):
        return (f"买家在拼多多申请{kind}，平台已退款¥{row.get('refund','')}。"
                f"本单为1688代发，现申请退货退款。")[:200]


def run(plan: dict, *, execute: bool = False, limit: int | None = None,
        interval: float = 5.0, hold: bool = False,
        hold_timeout: float = 300.0) -> dict:
    """对 submit-plan 里 P1（即刻可做）的订单批量执行。"""
    from ..browser.edge import Edge

    targets = [r for r in plan["rows"]
               if r["priority"] == 1 and r.get("order_1688")]
    if limit:
        targets = targets[:limit]

    mode = "半自动留窗" if hold else ("提交" if execute else "演练")
    log(f"待处理 {len(targets)} 单，模式={mode}", "submit")
    results, failed = [], []
    edge = Edge(headless=not hold, port=9483)
    edge.start()
    try:
        for i, r in enumerate(targets, 1):
            oid = r["order_1688"]
            try:
                goods = None
                try:
                    from ..core import db as _db
                    _db.init()
                    got = _db.one("SELECT goods_status FROM pdd_aftersale "
                                  "WHERE aftersale_no=?", (r["aftersale_no"],))
                    goods = (got or {}).get("goods_status")
                except Exception:
                    goods = None
                fill_frt = should_fill_freight(goods)
                if not fill_frt:
                    log(f"{oid} 货物状态「{goods}」→ 已签收，不填退运费", "submit")
                rep = submit_one(edge, 9483, oid, execute=execute,
                                 shots_prefix=f"{i:02d}-{oid}",
                                 hold=hold, hold_timeout=hold_timeout,
                                 desc=build_desc(r), fill_freight=fill_frt)
                rep["goods_status"] = goods
                rep["aftersale_no"] = r["aftersale_no"]
                results.append(rep)
            except AlreadySubmitted as e:
                log(f"[{i}/{len(targets)}] {oid} 跳过：{e}", "submit")
                results.append({"order_id": oid, "aftersale_no": r["aftersale_no"],
                                "executed": True, "success": True, "skipped": True,
                                "note": str(e)})
            except Exception as e:  # noqa: BLE001
                warn(f"[{i}/{len(targets)}] {oid} 失败: {e}", "submit")
                failed.append({"order_id": oid, "aftersale_no": r["aftersale_no"],
                               "error": str(e)})
            if i < len(targets):
                time.sleep(interval)
    finally:
        # 半自动模式下若还有没提交完的单，窗口必须留着让用户点，
        # 不能像自动模式那样退出就关浏览器。
        pending = [r for r in results
                   if r.get("manual") and not r.get("success")]
        keep = hold and bool(pending)
        try:
            from ..core import tabs
            tabs.close_stale(port, keep=1, kind="1688")
        except Exception:  # noqa: BLE001
            pass
        edge.stop(keep=keep)
        if keep:
            log(f"浏览器保持打开，{len(pending)} 单等你点「提交申请」；"
                f"点完可以直接关窗口", "submit")

    return {"results": results, "failed": failed,
            "executed": execute, "kept_open": hold and bool(
                [r for r in results if r.get("manual") and not r.get("success")]),
            "at": datetime.now().strftime("%Y-%m-%d %H:%M:%S")}
