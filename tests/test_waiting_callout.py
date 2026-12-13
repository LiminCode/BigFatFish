# -*- coding: utf-8 -*-
"""会话「等你」的口头提醒：agent 答完 / 停下来等批准之后人没回来，用现有的语音通道念一句。

只在公共面上测：``WaitingCallout.sync()``（接会话登记表的 ``sessions_changed``）、``check()``（定时器的落点）、
纯函数 ``is_away()``，以及 AppShell 上给它接线的那几个入口。时钟、在场探测、发声全部注入——不等真实时间。
"""

from __future__ import annotations

import pytest
from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication

from pet import waiting_callout as wc
from pet.config import Config, _clean_agent_link_data

app = QApplication.instance() or QApplication([])


def _s(sid="A", phase="review", title="改登录", project="web", agent="claude"):
    return {"agent": agent, "sessionId": sid, "phase": phase, "title": title, "project": project}


class _World:
    """一桌替身：会话清单、时钟、人在不在、要不要闭嘴，以及记下念了什么。"""

    def __init__(self, *, enabled=True, seconds=30.0, speak_ok=True):
        self.sessions: list[dict] = []
        self.now = 1000.0
        self.away = True
        self.muted = False
        self.enabled = enabled
        self.seconds = seconds
        self.speak_ok = speak_ok
        self.spoken: list[str] = []
        self.away_limits: list[float] = []
        self.callout = wc.WaitingCallout(
            sessions=lambda: list(self.sessions), settings=lambda: (self.enabled, self.seconds),
            speak=self._speak, away=self._away, muted=lambda: self.muted, clock=lambda: self.now)

    def _speak(self, text):
        self.spoken.append(text)
        return self.speak_ok

    def _away(self, limit):
        self.away_limits.append(limit)
        return self.away

    def set(self, *sessions):
        self.sessions = [dict(s) for s in sessions]
        self.callout.sync()

    def after(self, seconds):
        self.now += seconds
        self.callout.check()


# ---------------------------------------------------------------- 什么时候念

def test_a_session_left_waiting_is_called_out_once():
    """答完 30 秒人没回来 → 念一句对话名 + 等什么；这一次「等你」只念一次，念完定时器停。"""
    world = _World()
    world.set(_s(title="改登录"))
    assert world.callout.is_armed()

    world.after(29)
    assert world.spoken == [], "还没到时间"
    world.after(1)
    assert world.spoken == ["改登录，等你回复"]

    world.after(300)
    assert world.spoken == ["改登录，等你回复"], "同一次等待不重复念"
    assert not world.callout.is_armed(), "没有还没念的，就不再空转"


def test_an_approval_prompt_says_it_is_waiting_for_approval():
    world = _World()
    world.set(_s(phase="waiting", title="迁移数据库"))
    world.after(30)
    assert world.spoken == ["迁移数据库，等你批准"]


def test_nothing_is_said_while_the_human_is_still_there_and_it_catches_them_leaving_later():
    """人还在（在读回答）→ 不念，但留着；之后滑走了，下一次检查就念。在场的阈值就是设置的那个秒数。"""
    world = _World()
    world.away = False
    world.set(_s())

    world.after(30)
    world.after(30)
    assert world.spoken == [] and world.callout.is_armed()
    assert world.away_limits == [30.0, 30.0]

    world.away = True
    world.after(5)
    assert world.spoken == ["改登录，等你回复"]


def test_replying_in_time_cancels_it_and_the_next_finish_starts_over():
    world = _World()
    world.set(_s())
    world.after(20)
    world.set(_s(phase="working"))            # 用户回了，agent 又开始干活
    world.after(60)
    assert world.spoken == [] and not world.callout.is_armed()

    world.set(_s())                           # 又答完了：重新计时
    world.after(29)
    assert world.spoken == []
    world.after(1)
    assert world.spoken == ["改登录，等你回复"]


def test_looking_at_the_session_or_closing_it_cancels_it():
    world = _World()
    world.set(_s("A"), _s("B", title="查日志"))
    world.set(_s("A", phase="resting"))       # A 看过了（落回休息），B 的会话结束了
    world.after(60)
    assert world.spoken == [] and not world.callout.is_armed()


def test_several_waiting_sessions_become_one_sentence():
    """同时到点的合成一句，不排着队一个个念；之后新来的仍然单独念。"""
    world = _World()
    world.set(_s("A", title="甲"), _s("B", phase="waiting", title="乙"))
    world.after(30)
    assert world.spoken == ["2 个对话在等你"]

    world.set(_s("A", title="甲"), _s("B", phase="waiting", title="乙"), _s("C", title="丙"))
    world.after(30)
    assert world.spoken == ["2 个对话在等你", "丙，等你回复"]


def test_do_not_disturb_or_a_hidden_fish_holds_it_back_until_lifted():
    world = _World()
    world.muted = True
    world.set(_s())
    world.after(60)
    assert world.spoken == [] and world.callout.is_armed(), "开会时不念，但没丢"
    assert world.away_limits == [], "闭嘴的时候连在场都不用探"

    world.muted = False
    world.after(5)
    assert world.spoken == ["改登录，等你回复"]


def test_switched_off_it_stays_silent_and_does_not_tick():
    world = _World(enabled=False)
    world.set(_s())
    assert not world.callout.is_armed()
    world.after(60)
    assert world.spoken == []

    world.enabled = True                      # 页面上打开了：设置落盘后壳会再 sync 一次
    world.callout.sync()
    assert world.callout.is_armed()
    world.after(5)
    assert world.spoken == ["改登录，等你回复"], "它已经等了一分多钟"


def test_switching_it_off_stops_the_ticking_at_the_next_check():
    world = _World()
    world.set(_s())
    world.enabled = False
    world.after(30)
    assert world.spoken == [] and not world.callout.is_armed()


def test_the_wait_is_the_configured_number_of_seconds():
    world = _World(seconds=120.0)
    world.set(_s())
    world.after(119)
    assert world.spoken == []
    world.after(1)
    assert world.spoken == ["改登录，等你回复"]


def test_a_failed_speak_is_not_retried_every_tick():
    """语音通道不可用（没装 edge-tts 之类）：试一次就算，别每 5 秒撞一回。"""
    world = _World(speak_ok=False)
    world.set(_s())
    world.after(30)
    world.after(30)
    assert world.spoken == ["改登录，等你回复"] and not world.callout.is_armed()


# ---------------------------------------------------------------- 念什么

def test_an_untitled_session_is_named_by_its_folder_then_generically_never_by_its_id():
    world = _World()
    world.set(_s(title="", project="web"))
    world.after(30)
    assert world.spoken == ["web，等你回复"]

    other = _World()
    other.set(_s(sid="0f3a9c1e-77", title="", project=""))
    other.after(30)
    assert other.spoken == ["有个对话，等你回复"], "十六进制的会话号念出来没人听得懂"


def test_a_long_title_is_cut_for_speech():
    world = _World()
    world.set(_s(title="很" * 200))
    world.after(30)
    (sentence,) = world.spoken
    assert sentence == "很" * wc.NAME_MAX + "，等你回复"


# ---------------------------------------------------------------- 人在不在

@pytest.mark.parametrize("age, process, expected", [
    (45.0, "Code.exe", True),               # 半分多钟没碰键鼠：多半拿着手机
    (2.0, "Code.exe", False),               # 在编辑器里（读回答，或者在跟另一个 agent 说话）
    (2.0, "WindowsTerminal.exe", False),
    (2.0, "claude.exe", False),             # Claude 桌面版
    (2.0, "chrome.exe", True),              # 人在电脑前，但前台是别的
    (2.0, "", True),                        # 前台认不出来（点在桌面上）
    (None, "Code.exe", False),              # 锁屏 / 探测失败：屋里没人，留着等回来再说
])
def test_away_means_idle_or_looking_at_something_that_is_not_an_agent_host(age, process, expected):
    foreground = (lambda: {"process": process}) if process else (lambda: None)
    assert wc.is_away(30.0, input_age=lambda: age, foreground=foreground) is expected


def test_the_foreground_is_not_probed_when_the_input_is_already_idle():
    def boom():
        raise AssertionError("键鼠已经闲着了，不该再去问前台窗口")

    assert wc.is_away(30.0, input_age=lambda: 30.0, foreground=boom) is True


# ---------------------------------------------------------------- 设置：默认、往返、旧配置、夹值

def test_the_two_settings_default_to_off_and_thirty_seconds_and_are_cleaned_on_read():
    clean = _clean_agent_link_data({})
    assert clean["waiting_callout_enabled"] is False and clean["waiting_callout_seconds"] == 30.0

    old = _clean_agent_link_data({"sound_enabled": True})           # 这个功能之前存下的配置
    assert old["waiting_callout_enabled"] is False and old["waiting_callout_seconds"] == 30.0
    assert old["sound_enabled"] is True

    dirty = _clean_agent_link_data({"waiting_callout_enabled": 1, "waiting_callout_seconds": "9999"})
    assert dirty["waiting_callout_enabled"] is True and dirty["waiting_callout_seconds"] == 600.0
    assert _clean_agent_link_data({"waiting_callout_seconds": 0})["waiting_callout_seconds"] == 5.0
    assert _clean_agent_link_data({"waiting_callout_seconds": "abc"})["waiting_callout_seconds"] == 30.0


def test_the_settings_survive_a_save_and_reload(tmp_path):
    cfg = Config(base=tmp_path)
    link = dict(cfg.get("agent_link"))
    link.update({"waiting_callout_enabled": True, "waiting_callout_seconds": 45})
    cfg.set("agent_link", link)
    assert cfg.save()

    again = Config(base=tmp_path).get("agent_link")
    assert again["waiting_callout_enabled"] is True and again["waiting_callout_seconds"] == 45.0


# ---------------------------------------------------------------- AppShell 上的接线

def _shell(tmp_path):
    from pet.app import AppShell

    cfg = Config(base=tmp_path)
    return AppShell(app, cfg, enable_chat=False), cfg


def _enable(cfg, **extra):
    link = dict(cfg.get("agent_link"))
    link.update({"waiting_callout_enabled": True, **extra})
    cfg.set("agent_link", link)


def test_the_shell_reads_the_settings_and_keeps_the_voice_channel_while_it_is_on(tmp_path):
    shell, cfg = _shell(tmp_path)
    assert shell.waiting_callout_settings() == (False, 30.0)
    assert shell._chime_wanted() is False

    _enable(cfg, waiting_callout_seconds=45)
    assert shell.waiting_callout_settings() == (True, 45.0)
    assert shell._chime_wanted() is True, "开着它，保存设置时就不能把语音通道拆掉"


def test_the_shell_speaks_through_the_shared_voice_channel(tmp_path, monkeypatch):
    shell, _cfg = _shell(tmp_path)
    spoken, applied = [], []

    class Channel:
        def is_running(self):
            return False

        def apply_config(self):
            applied.append(True)

        def speak(self, text, *, log_tag=""):
            spoken.append(text)
            return True

    monkeypatch.setattr(shell, "ensure_audio_channel", lambda: Channel())

    assert shell.speak_waiting_callout("改登录，等你回复") is True
    assert spoken == ["改登录，等你回复"]
    assert applied == [True], "通道是为这一句才建的：先读一次用户选的音色 / 音量"
    assert shell.speak_waiting_callout("   ") is False and len(spoken) == 1

    def broken():
        raise RuntimeError("no audio")

    monkeypatch.setattr(shell, "ensure_audio_channel", broken)
    assert shell.speak_waiting_callout("改登录，等你回复") is False


class _Registry(QObject):
    sessions_changed = Signal()

    def __init__(self):
        super().__init__()
        self.rows: list[dict] = []

    def sessions(self):
        return list(self.rows)


def test_the_shell_wires_the_callout_to_the_session_registry(tmp_path, monkeypatch):
    """登记表一变就 sync；设置在页面上打开后（落盘 → 壳收敛配置）不用等下一次会话变化。"""
    shell, cfg = _shell(tmp_path)
    registry = _Registry()
    monkeypatch.setattr(shell, "_claude_session_registry", lambda: registry)

    shell._wire_waiting_callout()
    callout = shell.waiting_callout
    assert callout is not None and not callout.is_armed()

    registry.rows = [_s()]
    registry.sessions_changed.emit()
    assert not callout.is_armed(), "功能关着"

    _enable(cfg)
    shell._sync_waiting_callout()
    assert callout.is_armed()

    registry.rows = []
    registry.sessions_changed.emit()
    assert not callout.is_armed()


def test_without_a_session_registry_there_is_no_callout(tmp_path, monkeypatch):
    shell, _cfg = _shell(tmp_path)
    monkeypatch.setattr(shell, "_claude_session_registry", lambda: None)
    shell._wire_waiting_callout()
    assert shell.waiting_callout is None
    shell._sync_waiting_callout()             # 旧拓扑：没有它也不能炸
