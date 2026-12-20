# -*- coding: utf-8 -*-
"""两个语音来源此刻通不通：最近一次结果（只在内存里），和「现在检查」做的那两次探测。

结果从两处来：真的合成过一句（语音通道、长材料朗读），和配置全景上的「现在检查」。**不定时探、打开页面也不探**——
没试过就是没试过，页面照实说。进程一退就忘：它只回答「这一次开着肥鱼以来行不行」，没有什么要从硬盘上恢复的。

不依赖 Qt；``record`` 和 ``snapshot`` 任何线程都能调。
"""
from __future__ import annotations

import asyncio
import threading
import time

from . import edge_tts_endpoint, minimax_tts

MINIMAX = "minimax"
EDGE = "edge"
SOURCES = (MINIMAX, EDGE)
#: 检查时合成的那一个字。MiniMax 按字符计费：一个汉字算两个，检查一次约万分之一美元
PROBE_TEXT = "好"
PROBE_TIMEOUT_S = 20.0

_lock = threading.Lock()
_last: dict[str, dict] = {}


def record(source: str, ok: bool, *, code: int = 0, detail: str = "", clock=time.time) -> None:
    """记下一次结果。``code`` 是 MiniMax 的错误码；``detail`` 是给人看的短说明（里面不许带密钥和正文）。"""
    if source not in SOURCES:
        return
    row = {"ok": bool(ok), "code": int(code or 0), "detail": str(detail or "")[:120], "at": float(clock())}
    with _lock:
        _last[source] = row


def snapshot() -> dict[str, dict]:
    """``{来源: {ok, code, detail, at}}``；这次开着肥鱼以来没试过的来源不在里面。"""
    with _lock:
        return {source: dict(row) for source, row in _last.items()}


def reset() -> None:
    """忘掉记过的（测试用）。"""
    with _lock:
        _last.clear()


def check_minimax(settings: dict, *, key: str, synth=None) -> bool:
    """按当前的平台 / 模型 / 音色真合成一个字：密钥、余额、模型、音色有一样不对都会在这里露出来。会联网。"""
    synth = synth or minimax_tts.synthesize
    try:
        synth(PROBE_TEXT, api_key=key, model=settings["minimax_model"], voice_id=settings["minimax_voice"],
              region=settings["minimax_region"], timeout=PROBE_TIMEOUT_S)
    except minimax_tts.MiniMaxError as exc:
        record(MINIMAX, False, code=exc.code, detail=exc.message)
        return False
    except Exception as exc:  # noqa: BLE001 - 检查失败就是检查失败，不往外抛
        record(MINIMAX, False, code=minimax_tts.NETWORK, detail=type(exc).__name__)
        return False
    record(MINIMAX, True)
    return True


async def _edge_audio(text: str, voice: str) -> int:
    import edge_tts

    size = 0
    async for chunk in edge_tts.Communicate(text, voice).stream():
        if chunk.get("type") == "audio":
            size += len(chunk.get("data") or b"")
    return size


def _probe_edge(voice: str) -> int:
    """合成一个字，返回收到多少字节音频。**不能只拉音色表**：合成端点握手被拒时音色表照样正常（见 edge_tts_endpoint）。"""
    def once() -> int:
        return asyncio.run(asyncio.wait_for(_edge_audio(PROBE_TEXT, voice), timeout=PROBE_TIMEOUT_S))

    try:
        return once()
    except Exception as exc:  # noqa: BLE001
        if not (edge_tts_endpoint.is_rejected(exc) and edge_tts_endpoint.switch()):
            raise
        return once()


def check_edge(voice: str, *, probe=None) -> bool:
    """微软的免费接口此刻出不出声。会联网。"""
    try:
        size = (probe or _probe_edge)(voice)
    except ImportError:
        record(EDGE, False, detail="edge-tts 没装")
        return False
    except Exception as exc:  # noqa: BLE001
        status = getattr(exc, "status", None)
        record(EDGE, False, detail=f"{type(exc).__name__} {status}".replace(" None", ""))
        return False
    if not size:
        record(EDGE, False, detail="没有返回音频")
        return False
    record(EDGE, True)
    return True
