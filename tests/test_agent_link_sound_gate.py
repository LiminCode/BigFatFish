# -*- coding: utf-8 -*-
"""``agent_link.sound_enabled=false`` 时联动域零声音。

钉在播放漏斗（ClickSoundPool）层：winmm 直放 / Qt 后端任何路径都逃不掉。
"""
from __future__ import annotations

import pytest
from PySide6.QtWidgets import QApplication

from pet import agent_link
from pet.agent_link import AgentLinkManager
from pet.config import Config

app = QApplication.instance() or QApplication([])


class _Win:
    cats = {"acts": ["写代码"], "acts_map": {}}
    idles = ["待机"]
    _bubble_busy_until = 0.0

    def isVisible(self):
        return True

    def mark_activity(self):
        pass

    def request_link_anim(self, name):
        pass

    def request_link_idle(self):
        pass

    def show_bubble(self, *_a, **_kw):
        pass


@pytest.fixture()
def sound_spy(monkeypatch):
    """钉在播放漏斗层：winmm 直放 / Qt 后端 / 系统播放器全部经过这里。"""
    from pet import click_sound
    calls = []
    monkeypatch.setattr(click_sound._pool, "play_sound",
                        lambda path, volume=1.0: calls.append(("pool", path)) or True)
    monkeypatch.setattr(click_sound._pool, "play_with_winmm",
                        lambda path, volume=1.0: calls.append(("winmm", path)) or True)
    monkeypatch.setattr(click_sound._pool, "play_with_qt",
                        lambda path, volume=1.0: calls.append(("qt", path)) or True)
    return calls


def test_link_sounds_silent_when_sound_disabled(tmp_path, monkeypatch, sound_spy):
    """sound_enabled=False：start/done/error 全生命周期零声音（含 winmm 直放路径）。"""
    cfg = Config(base=tmp_path)
    cfg.data["agent_link"].update({
        "sound_enabled": False,
        "sound_start_path": "builtin:agent-start",
        "sound_done_path": "builtin:agent-done",
        "sound_error_path": "builtin:agent-error",
    })
    mgr = AgentLinkManager(_Win(), cfg, min_interval=0.0)
    try:
        mgr._on_agent_state("opencode", "working")     # start 点
        mgr._on_agent_state("opencode", "error")       # error 点
        mgr._on_agent_state("opencode", "idle")
        mgr._fire_done("opencode")                     # done 点
        mgr._on_agent_state("opencode", "attention")
        assert sound_spy == [], f"sound_enabled=false 时联动域必须零声音，实际: {sound_spy}"
    finally:
        mgr.shutdown()


def test_link_sounds_play_through_funnel_when_enabled(tmp_path, monkeypatch, sound_spy):
    """对照组：sound_enabled=True 且路径有效时，声音确实经过同一漏斗（防假绿）。"""
    cfg = Config(base=tmp_path)
    cfg.data["agent_link"].update({"sound_enabled": True, "sound_cooldown_seconds": 0.0})
    sound = tmp_path / "s.wav"
    sound.write_bytes(b"RIFF")
    monkeypatch.setattr(agent_link, "resolve_builtin_sound", lambda _p: sound)
    mgr = AgentLinkManager(_Win(), cfg, min_interval=0.0)
    try:
        mgr._on_agent_state("opencode", "working")
        assert sound_spy, "开关打开时 start 音效必须到达播放漏斗"
    finally:
        mgr.shutdown()
