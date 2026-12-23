# -*- coding: utf-8 -*-
"""语音从哪合成：配置键 ``tts``。

``edge`` = 微软 Edge 朗读的在线接口（edge-tts；免费、不用密钥，但不是官方开放的服务）；
``minimax`` = MiniMax 的付费接口（密钥在系统钥匙串里，见 ``pet/minimax_tts.py``）。
整点报时、点击台词朗读、会话「等你」的那一句共用一条语音通道，所以这个选择对它们全体生效。
声音的几个参数也在这个键下（原来是顶层的 ``voice_chime_voice / rate / pitch / volume``，加载时搬过来，见
``LEGACY_KEYS``）：``edge_voice`` 和 ``pitch`` 只对 edge-tts 生效，``rate`` 和 ``volume`` 两边都用；
MiniMax 的音色另选 ``minimax_voice``（两边的音色名互不相通）。

同一个键下还有长材料朗读（``pet/reading.py``，ADR 0025）的三项：朗读目录、朗读缓存的上限、朗读库多大时提醒。
朗读**总是**用 MiniMax（音色 / 模型 / 平台就是上面那三项），不管 ``provider`` 选的是谁——那个选择只管肥鱼自己出声。
``minimax_voice`` 是默认音色；朗读的每次请求可以另带一个（页面上选），``paste_voice`` / ``inbox_voice`` 记的是上次选的。

不依赖 Qt：配置全景的设置表要在没有 Qt 的进程里导入它。归一化是纯的：朗读目录只当一段文字收下，盘符在不在、
文件夹有没有，到用的时候才看（``reading.locate``）。
"""

from __future__ import annotations

from typing import Any

from . import minimax_tts
from .i18n import t
from .voice_chime import clean_pitch, clean_rate, clean_voice, clean_volume

CONFIG_KEY = "tts"
PROVIDERS = ("edge", "minimax")
DEFAULT_PROVIDER = "edge"
_VOICE_MAX = 128
#: 新键 → 搬家前的顶层配置键
LEGACY_KEYS = (("edge_voice", "voice_chime_voice"), ("rate", "voice_chime_rate"), ("pitch", "voice_chime_pitch"),
               ("volume", "voice_chime_volume"))
#: 朗读库放哪：用户特意生成的音频，仓库和知识库之外的一个普通文件夹（收件箱是它下面的 inbox）
DEFAULT_READING_DIR = "D:\\Reading"
_DIR_MAX = 260
#: 朗读缓存（复习笔记的音频，肥鱼自己管）最多占多少 MB：超了从最旧的删起
READING_CACHE_MB_RANGE = (50, 5000)
DEFAULT_READING_CACHE_MB = 300
#: 朗读库超过多少 GB 就在页面和全景上提醒（只提醒，永远不替用户删）
READING_WARN_GB_RANGE = (1, 500)
DEFAULT_READING_WARN_GB = 5


#: MiniMax 内置音色 → 界面上的名字（文案键）
VOICE_KEYS = {voice: "settings.tts.voice." + voice.split("_", 1)[1].lower() for voice in minimax_tts.VOICES}


def voice_name(voice: str) -> str:
    """一个 MiniMax 音色写给人看叫什么：内置的有名字，自己克隆的就是 voice_id。"""
    return t(VOICE_KEYS[voice]) if voice in VOICE_KEYS else voice


def clean_voice_id(value: Any) -> str:
    """配置或页面请求里的 MiniMax 音色：去首尾空白、限长，不是文字算没给（空串 = 用设置里的默认音色）。"""
    return value.strip()[:_VOICE_MAX].strip() if isinstance(value, str) else ""


def _whole(value: Any, default: int, bounds: tuple[int, int]) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    try:
        return max(bounds[0], min(bounds[1], int(value)))
    except (OverflowError, ValueError):                 # inf / nan
        return default


def normalize(raw: Any) -> dict:
    """读、默认值、校验都是它。认不出的值退回默认；不认识的键不留（密钥永远不该出现在这里）。"""
    raw = raw if isinstance(raw, dict) else {}
    provider = raw.get("provider")
    model = raw.get("minimax_model")
    region = raw.get("minimax_region")
    folder = raw.get("reading_dir")
    folder = folder.strip()[:_DIR_MAX].strip() if isinstance(folder, str) else ""
    pasted = raw.get("paste_dir")
    pasted = pasted.strip()[:_DIR_MAX].strip() if isinstance(pasted, str) else ""
    last_model = raw.get("paste_model")
    return {
        "provider": provider if provider in PROVIDERS else DEFAULT_PROVIDER,
        "minimax_model": model if model in minimax_tts.MODELS else minimax_tts.DEFAULT_MODEL,
        "minimax_voice": clean_voice_id(raw.get("minimax_voice")) or minimax_tts.DEFAULT_VOICE,
        "minimax_region": region if region in minimax_tts.REGIONS else minimax_tts.DEFAULT_REGION,
        "edge_voice": clean_voice(raw.get("edge_voice")),
        "rate": clean_rate(raw.get("rate")),
        "pitch": clean_pitch(raw.get("pitch")),
        "volume": clean_volume(raw.get("volume")),
        "reading_dir": folder or DEFAULT_READING_DIR,
        "reading_cache_mb": _whole(raw.get("reading_cache_mb"), DEFAULT_READING_CACHE_MB, READING_CACHE_MB_RANGE),
        "reading_warn_gb": _whole(raw.get("reading_warn_gb"), DEFAULT_READING_WARN_GB, READING_WARN_GB_RANGE),
        # 朗读页「长文转语音」上次用的目录和模型；空 = 还没用过，跟着朗读目录和上面的模型
        "paste_dir": pasted,
        "paste_model": last_model if last_model in minimax_tts.MODELS else "",
        # 朗读的两张页上次给请求带的音色；空 = 跟着 minimax_voice
        "paste_voice": clean_voice_id(raw.get("paste_voice")),
        "inbox_voice": clean_voice_id(raw.get("inbox_voice")),
    }
