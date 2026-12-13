# -*- coding: utf-8 -*-
"""语音从哪合成：配置键 ``tts``。

``edge`` = 微软 Edge 朗读的在线接口（edge-tts；免费、不用密钥，但不是官方开放的服务）；
``minimax`` = MiniMax 的付费接口（密钥在系统钥匙串里，见 ``pet/minimax_tts.py``）。
整点报时、节日语音、点击台词朗读、会话「等你」的那一句共用一条语音通道，所以这个选择对它们全体生效。
音色、语速、音量仍是语音报时那几项设置；MiniMax 的音色另选（两边的音色名互不相通）。

不依赖 Qt：配置全景的设置表要在没有 Qt 的进程里导入它。
"""

from __future__ import annotations

from typing import Any

from . import minimax_tts

CONFIG_KEY = "tts"
PROVIDERS = ("edge", "minimax")
DEFAULT_PROVIDER = "edge"
_VOICE_MAX = 128


def normalize(raw: Any) -> dict:
    """读、默认值、校验都是它。认不出的值退回默认；不认识的键不留（密钥永远不该出现在这里）。"""
    raw = raw if isinstance(raw, dict) else {}
    provider = raw.get("provider")
    model = raw.get("minimax_model")
    region = raw.get("minimax_region")
    voice = raw.get("minimax_voice")
    voice = voice.strip()[:_VOICE_MAX] if isinstance(voice, str) else ""
    return {
        "provider": provider if provider in PROVIDERS else DEFAULT_PROVIDER,
        "minimax_model": model if model in minimax_tts.MODELS else minimax_tts.DEFAULT_MODEL,
        "minimax_voice": voice or minimax_tts.DEFAULT_VOICE,
        "minimax_region": region if region in minimax_tts.REGIONS else minimax_tts.DEFAULT_REGION,
    }
