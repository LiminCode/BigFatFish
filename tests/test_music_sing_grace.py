# -*- coding: utf-8 -*-
"""后台音乐检测 → 唱歌动画的宽限期行为测试。

回归点：``is_music_playing`` 看的是音频峰值，歌曲的前奏/间奏/轻声段会让
峰值瞬时跌破阈值。此前一检测到静音就退出唱歌，表现为「唱着唱着主动退出」。
现要求：只有**持续静音**超过宽限期才真的退出。
"""
from __future__ import annotations

import gc
import sys
from types import SimpleNamespace

import pytest

from pet import music_detect, window_alerts


class _FakeCfg:
    def __init__(self, grace=None):
        self._grace = grace

    def get(self, key, default=None):
        if key == "music_sing_grace_seconds":
            return self._grace if self._grace is not None else default
        return default


class _FakeHost:
    """最小宿主：只提供 check_music_sing 会碰到的属性。"""

    _music_sing_enabled = True
    _dragging = False

    def __init__(self, grace=None):
        self.cfg = _FakeCfg(grace)
        self._music_sing_active = False
        self.switches: list[str] = []

    def isVisible(self):
        return True

    def _is_one_shot_playing(self):
        return False

    def _switch(self, name):
        self.switches.append(name)


def test_starts_singing_when_music_plays(monkeypatch):
    monkeypatch.setattr(music_detect, "is_music_playing", lambda: True)
    host = _FakeHost()
    window_alerts.check_music_sing(host)

    from pet.catalog import SING_ANIM

    assert host._music_sing_active is True
    assert host.switches == [SING_ANIM]


def test_brief_silence_does_not_stop_singing(monkeypatch):
    """瞬时静音（间奏/轻声段）不应打断唱歌。"""
    state = {"playing": True}
    monkeypatch.setattr(music_detect, "is_music_playing", lambda: state["playing"])
    host = _FakeHost()
    window_alerts.check_music_sing(host)
    assert host._music_sing_active is True

    state["playing"] = False
    window_alerts.check_music_sing(host)
    assert host._music_sing_active is True, "瞬时静音不该退出唱歌"
    window_alerts.check_music_sing(host)
    assert host._music_sing_active is True


def test_silence_timer_resets_when_music_resumes(monkeypatch):
    """静音后又恢复出声：静音计时清零，仍在唱歌。"""
    state = {"playing": True}
    monkeypatch.setattr(music_detect, "is_music_playing", lambda: state["playing"])
    host = _FakeHost()
    window_alerts.check_music_sing(host)

    state["playing"] = False
    window_alerts.check_music_sing(host)
    assert getattr(host, "_music_sing_silent_since", None) is not None

    state["playing"] = True
    window_alerts.check_music_sing(host)
    assert host._music_sing_silent_since is None
    assert host._music_sing_active is True


def test_long_silence_does_stop_singing(monkeypatch):
    """持续静音超过宽限期后才退出。"""
    state = {"playing": True}
    monkeypatch.setattr(music_detect, "is_music_playing", lambda: state["playing"])
    host = _FakeHost(grace=1.0)
    window_alerts.check_music_sing(host)
    assert host._music_sing_active is True

    state["playing"] = False
    window_alerts.check_music_sing(host)          # 起算静音
    # 把起点往前拨，模拟已静音超过宽限期（不依赖真实等待）
    host._music_sing_silent_since -= 5.0
    window_alerts.check_music_sing(host)
    assert host._music_sing_active is False


def test_grace_seconds_defaults_and_clamps():
    assert (
        window_alerts.music_sing_grace_seconds(_FakeHost())
        == window_alerts.MUSIC_SING_GRACE_SECONDS
    )
    # 非法值回退默认
    assert (
        window_alerts.music_sing_grace_seconds(_FakeHost(grace="abc"))
        == window_alerts.MUSIC_SING_GRACE_SECONDS
    )
    # 低于下限会被抬到 1 秒，避免退化成"瞬时静音即退出"
    assert window_alerts.music_sing_grace_seconds(_FakeHost(grace=0.1)) == 1.0
    # 正常值原样返回
    assert window_alerts.music_sing_grace_seconds(_FakeHost(grace=8)) == 8.0


def test_disabled_switch_stops_immediately(monkeypatch):
    """关掉开关要立刻停，不受宽限期影响。"""
    monkeypatch.setattr(music_detect, "is_music_playing", lambda: True)
    host = _FakeHost()
    window_alerts.check_music_sing(host)
    assert host._music_sing_active is True

    host._music_sing_enabled = False
    window_alerts.check_music_sing(host)
    assert host._music_sing_active is False


# ---------------------------------------------------------------- 电平表


class _Meter:
    def __init__(self, peak):
        self.peak = peak

    def GetPeakValue(self):  # noqa: N802 - 对齐 COM 接口
        if isinstance(self.peak, Exception):
            raise self.peak
        return self.peak


def _devices(monkeypatch, *meters):
    """依次「打开」这几个输出设备；返回打开过几次。"""
    opened = []

    def open_meter():
        opened.append(1)
        return meters[min(len(opened), len(meters)) - 1]

    monkeypatch.setattr(music_detect.sys, "platform", "win32")
    monkeypatch.setattr(music_detect, "_open_meter", open_meter)
    monkeypatch.setattr(music_detect, "_meter", None)
    monkeypatch.setattr(music_detect, "session_vetoed", lambda: False)
    return opened


def test_no_detection_off_windows(monkeypatch):
    monkeypatch.setattr(music_detect.sys, "platform", "linux")
    assert music_detect.is_music_playing() is False


def test_a_lost_output_device_is_replaced_by_the_current_one(monkeypatch):
    """耳机拔了，旧设备的电平读不出来：下一次换成当前的输出设备，不能从此不唱歌。"""
    opened = _devices(monkeypatch, _Meter(OSError("device invalidated")), _Meter(0.5))
    assert music_detect.is_music_playing() is False
    assert music_detect.is_music_playing() is True and len(opened) == 2


def test_the_default_output_device_is_looked_up_again_now_and_then(monkeypatch):
    """默认输出换了而旧设备还在（插上耳机）：隔一会儿重新找一次，平时复用同一个。"""
    now = [100.0]
    monkeypatch.setattr(music_detect.time, "monotonic", lambda: now[0])
    opened = _devices(monkeypatch, _Meter(0.0), _Meter(0.5))
    assert music_detect.is_music_playing() is False and music_detect.is_music_playing() is False
    assert len(opened) == 1
    now[0] += music_detect.METER_REOPEN_SECONDS
    assert music_detect.is_music_playing() is True and len(opened) == 2


@pytest.mark.skipif(sys.platform != "win32", reason="Core Audio 只有 Windows 有")
def test_dropping_a_level_meter_gives_back_exactly_what_it_took(monkeypatch):
    """电平表每分钟换一个：旧的多还一次引用，就是在释放已经没了的对象，整只肥鱼会崩（2026-12-25 崩过）。"""
    comtypes = pytest.importorskip("comtypes")
    audio = pytest.importorskip("pycaw.pycaw")

    class FakeMeter(comtypes.COMObject):
        _com_interfaces_ = [audio.IAudioMeterInformation]

    fake = FakeMeter()
    held = fake.QueryInterface(comtypes.IUnknown)
    held.AddRef()
    before = held.AddRef()          # 多垫两份：旧写法多还的那一次落在这上面，不会真把它释放掉

    class Device:
        def Activate(self, *_args):
            return fake.QueryInterface(comtypes.IUnknown)

    monkeypatch.setattr(audio.AudioUtilities, "GetSpeakers", staticmethod(lambda: SimpleNamespace(_dev=Device())))
    meter = music_detect._open_meter()
    assert meter is not None
    del meter
    gc.collect()

    assert held.AddRef() == before + 1
    for _ in range(3):
        held.Release()
