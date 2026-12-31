# -*- coding: utf-8 -*-
"""会话看板在 AppShell 里的接线：菜单入口挂到壳上、给页面的上下文、标完成时小鱼离场、会话变化时重做开着的页面。

用 ``AppShell.__new__`` 的最小桩（不走重型 __init__），壳和本机服务都是替身；后台线程用事件同步，不用固定 sleep。
"""
from __future__ import annotations

import os
import threading
import time
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication

from pet import session_board as sb
from pet.app import AppShell
from pet.config import Config

app = QApplication.instance() or QApplication([])
SID = "11111111-2222-4333-8444-555555555555"
KEY = ("claude_wsl", SID)


class _Pets(QObject):
    sessions_changed = Signal()

    def __init__(self):
        super().__init__()
        self.dismissed = []
        self.sprite = object()

    def sessions(self):
        return [{"agent": KEY[0], "sessionId": SID, "phase": "review", "title": "a title", "project": "alpha"}]

    def describe(self, key):
        return {"cwd": "/home/dev/code/alpha", "entrypoint": "claude-vscode"} if tuple(key) == KEY else None

    def since(self, key):
        return 123.0

    def sprite_of(self, key):
        return self.sprite if tuple(key) == KEY else None

    def dismiss_key(self, key):
        self.dismissed.append(tuple(key))


class _Service:
    def __init__(self):
        self.watched = False
        self.refreshed = threading.Event()
        self.names = []

    def report_watched(self, name):
        return self.watched

    def refresh_report(self, name):
        self.names.append(name)
        self.refreshed.set()

    def wait_for(self, count, timeout=30.0):
        """等到重做过 ``count`` 次（各在各的后台线程上）：轮询状态，不猜时间。"""
        deadline = time.monotonic() + timeout
        while len(self.names) < count and time.monotonic() < deadline:
            time.sleep(0.01)
        return sorted(self.names)


def _shell(tmp_path):
    shell = AppShell.__new__(AppShell)
    shell.config = Config(base=tmp_path)
    shell.app = app
    pets = _Pets()
    shell._overlay_shell = SimpleNamespace(session_pets=pets, session_history=None, session_actions=None)
    return shell, pets


def test_the_entry_is_mounted_on_the_shell_and_opens_the_board(tmp_path):
    shell, _pets = _shell(tmp_path)
    opened = []
    shell._open_report = lambda name, **_kw: opened.append(name) or True
    shell._wire_session_board()
    shell._overlay_shell.session_board.open_window()
    assert opened == ["sessions"]
    bare = AppShell.__new__(AppShell)
    bare._wire_session_board()                                # 没有 overlay 壳（旧拓扑）：什么都不做，也不出错


def test_the_context_carries_live_sessions_decisions_and_the_wsl_switch(tmp_path):
    shell, _pets = _shell(tmp_path)
    shell.config.set("agent_link", {**(shell.config.get("agent_link") or {}), "claude_wsl": True})
    shell._session_board_decisions().mark(KEY, sb.STATE_DONE, sig="abc")
    context = shell._session_board_context()
    assert context["live"] == {KEY: {"phase": "review", "title": "a title", "since": 123.0, "cwd": "/home/dev/code/alpha",
                                     "entrypoint": "claude-vscode"}}
    assert context["decisions"][KEY]["state"] == "done" and context["workspaces"] == {} and context["wsl"] is True
    assert context["theme"] in ("dark", "light")
    assert (shell.config.dir / sb.BOARD_FILE).is_file(), "决定落在数据目录里"
    assert shell._session_board_decisions() is shell._session_board_decisions(), "整个进程一份"


def test_marking_a_row_done_closes_the_conversation_for_the_fish_layer_by_key(tmp_path):
    """按键，不是按鱼：超上限、没有鱼的会话标了完成，小鱼那一层也要知道（它不再算等你回复、重启后不恢复）。"""
    shell, pets = _shell(tmp_path)
    shell._session_board_dismiss(KEY)
    shell._session_board_dismiss(("claude", "no-fish-for-this-one"))
    assert pets.dismissed == [KEY, ("claude", "no-fish-for-this-one")]


def test_an_open_board_is_redone_off_the_gui_thread_when_sessions_change(tmp_path):
    shell, pets = _shell(tmp_path)
    shell._open_report = lambda name, **_kw: True
    shell._wire_session_board()
    shell._refresh_session_board(force=True)                  # 还没建本机服务（从没开过页面）：什么都不做
    service = shell._panorama_service = _Service()
    shell._refresh_session_board()
    assert not service.refreshed.is_set(), "没有页面在前台看：不白做"
    shell._refresh_session_board(force=True)
    assert service.refreshed.wait(10) and service.names == ["sessions"], "页面上点了按钮：不管它在不在前台都重做"
    service.refreshed.clear()
    service.watched = True
    pets.sessions_changed.emit()
    timer = shell._session_board_timer
    assert timer.isActive() and timer.isSingleShot(), "一次提问连着来几条更新：攒一下再重做"
    timer.stop()
    timer.timeout.emit()
    # 同一声变化也重做工单页（它上面「相关的对话」跟着变）；两页各在各的线程上，先后不定
    assert service.wait_for(3) == ["sessions", "sessions", "work_tickets"]
