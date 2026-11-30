# -*- coding: utf-8 -*-
"""扫码登录二维码统一转发到微信。"""
from __future__ import annotations

from pathlib import Path


def push_qr(path: str | Path, caption: str = "请扫码登录（2 分钟内有效）") -> dict:
    from . import channel
    return channel.send_image(str(path), caption=caption)
