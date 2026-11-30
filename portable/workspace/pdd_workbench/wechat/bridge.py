"""微信通道的常驻桥接进程。

由 DSH Host 插件托管：Host 拉起一次，之后通过 stdin/stdout 用 NDJSON 双向通信。

  stdin  ← {"cmd":"send","text":"...","id":1}
         ← {"cmd":"status","id":2}
         ← {"cmd":"quit"}
  stdout → {"type":"ready","target":"God of Cat"}
         → {"type":"poll","ok":true,...}           每轮状态
         → {"type":"message","at":"...","text":"..."}  收到新消息
         → {"type":"sent","id":1,"ok":true,...}    对命令的回应

用常驻进程而不是每轮 spawn 一个 python，原因很直接：OCR 一次要
0.3~0.5 秒，模型加载更贵；常驻可以把模型留在内存里，5 秒一轮也不心疼。
"""
from __future__ import annotations

import json
import os
import sys
import threading
import time

from . import channel, monitor
from ..core.logging import log, warn

_OUT_LOCK = threading.Lock()
_STATE = {"last_poll": None, "window": True, "seen": set()}


def emit(obj: dict) -> None:
    with _OUT_LOCK:
        sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
        sys.stdout.flush()


def _handle_command(line: str) -> None:
    try:
        req = json.loads(line)
    except json.JSONDecodeError:
        return
    cmd = req.get("cmd")
    rid = req.get("id")

    if cmd == "quit":
        emit({"type": "bye", "id": rid})
        raise SystemExit(0)

    if cmd == "status":
        emit({"type": "status", "id": rid, "ok": True,
              "window": _STATE["window"],
              "last_poll": _STATE["last_poll"],
              "seen": len(_STATE["seen"])})
        return

    if cmd == "send":
        text = (req.get("text") or "").strip()
        if not text:
            emit({"type": "sent", "id": rid, "ok": False,
                  "error": "text 为空"})
            return
        try:
            r = channel.send(text, target=req.get("target") or "God of Cat")
        except Exception as e:  # noqa: BLE001
            r = {"ok": False, "error": str(e)[:200]}
        emit({"type": "sent", "id": rid, **r})
        return

    emit({"type": "error", "id": rid, "error": f"未知命令 {cmd}"})


CMD_FILE = monitor.OUT / "cmd.jsonl"
_CMD_POS = {"offset": 0}


def _drain_commands() -> None:
    """从文件信箱读命令。

    不用 stdin 的原因很实在：Windows 上给子进程接一个管道 stdin，
    再在后台线程里阻塞读，会让主线程的 onnxruntime 推理卡死——
    实测 analyze() 30 秒不返回，把 stdin 改成 ignore 后 2.4 秒就完成。
    所以命令改走文件，Host 只需往 cmd.jsonl 追加一行。
    """
    try:
        size = CMD_FILE.stat().st_size
    except OSError:
        return
    if size <= _CMD_POS["offset"]:
        return
    try:
        with open(CMD_FILE, "rb") as f:
            f.seek(_CMD_POS["offset"])
            chunk = f.read(size - _CMD_POS["offset"])
    except OSError:
        return
    _CMD_POS["offset"] = size
    for line in chunk.decode("utf-8", "replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            _handle_command(line)
        except SystemExit:
            raise
        except Exception as e:  # noqa: BLE001
            emit({"type": "error", "error": str(e)[:200]})


def _acquire_single_instance() -> bool:
    """用命名互斥量保证只有一个桥接进程。

    起因：插件重装时旧进程可能还没退干净，两个进程会同时读同一个
    cmd.jsonl，结果同一条命令被执行两遍——实测店主收到了重复的回复。
    """
    try:
        import ctypes

        k32 = ctypes.windll.kernel32
        k32.CreateMutexW.restype = ctypes.c_void_p
        k32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
        k32.GetLastError.restype = ctypes.c_ulong
        handle = k32.CreateMutexW(None, True, "Local\\pdd_wechat_bridge_singleton")
        ERROR_ALREADY_EXISTS = 183
        if k32.GetLastError() == ERROR_ALREADY_EXISTS:
            return False
        _SINGLETON["handle"] = handle
        return True
    except Exception:  # noqa: BLE001
        return True


_SINGLETON: dict = {}


def run(target: str = "God of Cat", interval: float = 5.0) -> int:
    target = channel.selected_target()
    # 从已有信箱末尾开始，避免重放上一次会话的旧命令
    try:
        _CMD_POS["offset"] = CMD_FILE.stat().st_size
    except OSError:
        _CMD_POS["offset"] = 0

    if not _acquire_single_instance():
        emit({"type": "duplicate", "reason": "已有桥接进程在运行"})
        log("已有桥接进程在运行，本进程退出", "wechat-bridge")
        return 0

    # 重启后把历史消息补回去：每次启动都会重建基线，否则面板会清空、
    # agent 也会误以为店主没发过话。
    try:
        if monitor.INBOX.exists():
            for line in monitor.INBOX.read_text(encoding="utf-8").splitlines()[-40:]:
                line = line.strip()
                if not line:
                    continue
                try:
                    ev = json.loads(line)
                except json.JSONDecodeError:
                    continue
                for txt in (ev.get("messages") or [ev.get("preview") or ""]):
                    if txt:
                        emit({"type": "message", "at": ev.get("at"),
                              "from": ev.get("contact") or target,
                              "text": txt, "history": True})
    except OSError as e:
        warn(f"读取历史消息失败: {e}", "wechat-bridge")

    emit({"type": "ready", "target": target, "interval": interval})
    log("微信桥接进程启动", "wechat-bridge")

    try:
        while True:
            try:
                _drain_commands()
            except SystemExit:
                raise
            except Exception as e:  # noqa: BLE001
                emit({"type": "error", "error": f"命令处理失败: {e}"})
            if os.environ.get("WECHAT_DEBUG") == "1":
                emit({"type": "stage", "stage": "before_find"})
            try:
                target = channel.selected_target()
                ev = monitor.poll_once(target)
            except Exception as e:  # noqa: BLE001
                warn(f"poll 失败: {e}", "wechat-bridge")
                ev = {"ok": False, "error": str(e)[:160]}

            _STATE["last_poll"] = ev.get("at")
            _STATE["window"] = bool(ev.get("ok"))

            if not ev.get("ok"):
                emit({"type": "poll", "ok": False,
                      "error": ev.get("error")})
            else:
                emit({"type": "poll", "ok": True,
                      "chat_open": ev.get("chat_open"),
                      "new": ev.get("new")})
                if ev.get("new"):
                    texts = ev.get("messages") or [ev.get("preview") or ""]
                    for t in texts:
                        if t and t not in _STATE["seen"]:
                            _STATE["seen"].add(t)
                            emit({"type": "message", "at": ev.get("at"),
                                  "from": target, "text": t})
            time.sleep(interval)
    except KeyboardInterrupt:
        pass
    return 0


def main() -> int:
    target = "God of Cat"
    interval = 5.0
    args = sys.argv[1:]
    for i, a in enumerate(args):
        if a == "--target" and i + 1 < len(args):
            target = args[i + 1]
        if a == "--interval" and i + 1 < len(args):
            interval = float(args[i + 1])
    return run(target=target, interval=interval)


if __name__ == "__main__":
    raise SystemExit(main())
