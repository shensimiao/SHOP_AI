"""统一日志：控制台 + 按天滚动文件 + 结构化任务记录。"""
from __future__ import annotations

import json
import os
import sys
import time
import traceback
from datetime import datetime
from pathlib import Path

from . import config

_LEVELS = {"DEBUG": 10, "INFO": 20, "WARN": 30, "ERROR": 40}


def _ensure_utf8() -> None:
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


_ensure_utf8()


def _line(level: str, tag: str, msg: str) -> str:
    return f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {level:<5} {tag:<10} {msg}"


def _log_stream():
    """NDJSON 协议场景下 stdout 必须干净，日志走 stderr。"""
    if os.environ.get("PDD_LOG_STREAM") == "stderr":
        return sys.stderr
    return sys.stdout


def log(msg: str, tag: str = "main", level: str = "INFO") -> None:
    line = _line(level, tag, msg)
    print(line, file=_log_stream(), flush=True)
    try:
        f = config.LOGS / f"{datetime.now():%Y-%m-%d}.log"
        with open(f, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except OSError:
        pass


def debug(msg: str, tag: str = "main") -> None:
    log(msg, tag, "DEBUG")


def warn(msg: str, tag: str = "main") -> None:
    log(msg, tag, "WARN")


def error(msg: str, tag: str = "main", exc: BaseException | None = None) -> None:
    if exc is not None:
        msg = f"{msg} :: {exc.__class__.__name__}: {exc}"
    log(msg, tag, "ERROR")
    if exc is not None:
        try:
            (config.LOGS / "traceback.log").open("a", encoding="utf-8").write(
                f"\n{datetime.now():%Y-%m-%d %H:%M:%S}\n" + "".join(
                    traceback.format_exception(type(exc), exc, exc.__traceback__)))
        except OSError:
            pass


class Timer:
    def __init__(self, label: str, tag: str = "main"):
        self.label, self.tag = label, tag

    def __enter__(self):
        self.t0 = time.time()
        return self

    def __exit__(self, *exc):
        log(f"{self.label} 用时 {time.time() - self.t0:.1f}s", self.tag)
        return False


def record(name: str, payload: dict) -> Path:
    """把一次运行的产物摘要写到 logs/runs/<name>-<ts>.json。"""
    d = config.LOGS / "runs"
    d.mkdir(parents=True, exist_ok=True)
    f = d / f"{name}-{datetime.now():%Y%m%d-%H%M%S}.json"
    f.write_text(json.dumps(payload, ensure_ascii=False, indent=2),
                 encoding="utf-8")
    return f
