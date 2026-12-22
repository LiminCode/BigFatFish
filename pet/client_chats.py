# -*- coding: utf-8 -*-
"""对话住在自己桌面客户端里的那几家（Antigravity、Gemini）：叫什么名字、怎么点开一个对话、详情从哪补。

看板、小鱼、「最近的对话」都按通道来这里查，不各自写一遍「是不是 Antigravity」。"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from . import antigravity_sessions, gemini_sessions


@dataclass(frozen=True)
class Client:
    name: str
    open: Callable              # (会话ID) → JumpResult；阻塞
    load_detail: Callable       # (SessionDetail) → SessionDetail；阻塞


CLIENTS = {
    antigravity_sessions.AGENT: Client("Antigravity", antigravity_sessions.open_conversation, antigravity_sessions.load_detail),
    gemini_sessions.AGENT: Client("Gemini", gemini_sessions.open_conversation, gemini_sessions.load_detail),
}
