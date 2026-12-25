# -*- coding: utf-8 -*-
"""“小白找不回来”开关的恢复提示回归测试（issue #74）。

macOS 关闭「显示 Dock 图标」后 Dock 入口消失 → 应提示去菜单栏托盘图标恢复。
"""
from __future__ import annotations

from types import SimpleNamespace


from pet.app import PetInstance
from pet.config import Config


class _FakeWin:
    def __init__(self):
        self.bubbles = []
        self.visible = True

    def show_bubble(self, text, **kwargs):
        self.bubbles.append(text)

    def isVisible(self):
        return self.visible


class _FakeTray:
    def __init__(self):
        self.messages = []

    def showMessage(self, title, text, icon, duration_ms):
        self.messages.append((title, text))


def _bare_instance(tmp_path):
    inst = PetInstance.__new__(PetInstance)
    inst.config = Config(base=tmp_path)
    return inst


def test_dock_hidden_recovery_hint_uses_bubble_when_visible(tmp_path, monkeypatch):
    import pet.app as app_mod

    monkeypatch.setattr(app_mod.sys, "platform", "darwin")
    inst = _bare_instance(tmp_path)
    win = _FakeWin()
    inst.shell = SimpleNamespace(win=win, tray=_FakeTray())

    inst._hint_dock_hidden_recovery()

    assert len(win.bubbles) == 1
    assert "显示 Dock 图标" in win.bubbles[0]
    assert "托盘" in win.bubbles[0] or "菜单栏" in win.bubbles[0]


def test_dock_hidden_recovery_hint_uses_tray_when_pet_hidden(tmp_path, monkeypatch):
    import pet.app as app_mod

    monkeypatch.setattr(app_mod.sys, "platform", "darwin")
    inst = _bare_instance(tmp_path)
    win = _FakeWin()
    win.visible = False
    tray = _FakeTray()
    inst.shell = SimpleNamespace(win=win, tray=tray)

    inst._hint_dock_hidden_recovery()

    assert win.bubbles == []
    assert len(tray.messages) == 1
    assert "显示 Dock 图标" in tray.messages[0][1]


def test_dock_hidden_recovery_hint_noop_off_macos(tmp_path, monkeypatch):
    import pet.app as app_mod

    monkeypatch.setattr(app_mod.sys, "platform", "win32")
    inst = _bare_instance(tmp_path)
    win = _FakeWin()
    inst.shell = SimpleNamespace(win=win, tray=_FakeTray())

    inst._hint_dock_hidden_recovery()

    assert win.bubbles == []
    assert inst.shell.tray.messages == []
