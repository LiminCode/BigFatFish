# -*- coding: utf-8 -*-
"""联动气泡的来源标注：``_show_link_bubble`` / 提醒带 ``origin``（通道 + 最近一条记录的会话）。"""
from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from pet.agent_link import AgentLinkManager
from pet.config import Config
from tests.link_host import LinkHost

app = QApplication.instance() or QApplication([])


class _WideWin(LinkHost):
    def __init__(self) -> None:
        self.bubbles: list[tuple[str, dict | None]] = []
        self.alerts: list[tuple[str, dict]] = []

    def show_bubble(self, text, duration_ms=3000, origin=None, **_kw):
        self.bubbles.append((text, origin))

    def show_alert(self, text, **kwargs):
        self.alerts.append((text, kwargs))


def _manager(tmp_path, win):
    return AgentLinkManager(win, Config(base=tmp_path), min_interval=0.0)


def test_link_bubble_carries_the_channel_and_the_session_of_the_latest_record(tmp_path):
    win = _WideWin()
    mgr = _manager(tmp_path, win)
    try:
        mgr._show_link_bubble("Claude Code 开始干活啦～", important=True, agent_key="claude")
        mgr._remember_dialogue_record("claude", {"event": "Stop", "sessionId": "sess-1"})
        mgr._show_link_bubble("Claude Code 干完活啦", important=True, agent_key="claude")
        mgr._remember_dialogue_record("claude_wsl", {"event": "Stop", "sessionId": "sess-wsl"})
        mgr._show_link_bubble("WSL 那边停了", important=True, agent_key="claude_wsl")
        mgr._show_link_bubble("全局提示", important=True)
        assert win.bubbles == [
            ("Claude Code 开始干活啦～", {"agent": "claude", "session_id": "", "name": "Claude Code"}),
            ("Claude Code 干完活啦", {"agent": "claude", "session_id": "sess-1", "name": "Claude Code"}),
            ("WSL 那边停了", {"agent": "claude_wsl", "session_id": "sess-wsl", "name": "Claude Code (WSL)"}),
            ("全局提示", None),
        ]
        assert mgr._bubble_origin("claude", "explicit")["session_id"] == "explicit", "给了会话 id 就用给的"
    finally:
        mgr.shutdown()


def test_an_approval_alert_carries_its_session(tmp_path):
    win = _WideWin()
    mgr = _manager(tmp_path, win)
    try:
        mgr._on_approval_request("claude", {"approvalId": "a1", "sessionId": "sess-7"})
        (_text, kwargs), = win.alerts
        assert kwargs["origin"] == {"agent": "claude", "session_id": "sess-7", "name": "Claude Code"}
        assert kwargs["alert_type"] == "approval" and kwargs["priority"] == 0
    finally:
        mgr.shutdown()
