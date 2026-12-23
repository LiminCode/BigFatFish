# -*- coding: utf-8 -*-
"""聊天连接器（GitHub）此刻通不通：最近一次失败记在内存里。

连接器的服务器连不上、或 Token 被拒时，Claude API 把**整条请求**打回 400——和 GitHub 无关的话也答不上来。
所以 ``AnthropicProvider.stream`` 遇到它就去掉连接器重发，并在这里记一笔：``RETRY_AFTER_S`` 内同一个 Token 不再
每条消息都先撞一次 400。换了 Token 立刻重试（按 Token 记，不按服务器记）。

**不定时探、不落盘**：没聊过就是没试过，进程一退就忘。不留 Token 原文，只留指纹。不依赖 Qt，任何线程都能调。
"""
from __future__ import annotations

import hashlib
import threading
import time

REJECTED = "rejected"        # Token 被拒：要换
FAILED = "failed"            # 连不上，或接口变了：换 Token 没用
#: 失败过之后多久再带着同一个 Token 试一次
RETRY_AFTER_S = 600.0

_clock = time.monotonic
_lock = threading.Lock()
_last: dict[str, dict] = {}


def _mark(token: str) -> str:
    return hashlib.sha256(str(token or "").encode("utf-8")).hexdigest()


def is_connector_error(message: str) -> bool:
    """这条 API 报错说的是不是连接器。只有字样可认：消息里带着出错的参数名。"""
    return "mcp_servers" in str(message or "")


def failed(token: str, message: str) -> str:
    """记下一次失败，返回是哪一种。"""
    # 实测原文：「Authentication error while communicating with MCP server. …」。只认这几个词：参数名 authorization_token 里也有 auth
    kind = REJECTED if any(word in str(message or "").lower() for word in ("authentication", "unauthorized", "forbidden")) else FAILED
    with _lock:
        told = _last.get(_mark(token), {}).get("told", False)
        _last[_mark(token)] = {"kind": kind, "at": _clock(), "told": told}
    return kind


def worked(token: str) -> None:
    with _lock:
        _last.pop(_mark(token), None)


def problem(token: str) -> str:
    """这个 Token 最近一次用下来有什么毛病：``rejected`` / ``failed`` / 空串（通了，或还没试过）。"""
    with _lock:
        return _last.get(_mark(token), {}).get("kind", "")


def resting(token: str) -> str:
    """刚失败过、这条消息先别带它：返回是哪一种毛病；可以带就返回空串。"""
    with _lock:
        row = _last.get(_mark(token))
        return row["kind"] if row and _clock() - row["at"] < RETRY_AFTER_S else ""


def tell_once(token: str) -> bool:
    """要不要在回答末尾告诉用户：同一个 Token 坏着的这段时间里只说一次。"""
    with _lock:
        row = _last.get(_mark(token))
        if row is None or row["told"]:
            return False
        row["told"] = True
        return True


def reset() -> None:
    """忘掉记过的（测试用）。"""
    with _lock:
        _last.clear()
