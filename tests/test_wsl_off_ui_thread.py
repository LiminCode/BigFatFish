# -*- coding: utf-8 -*-
"""会碰 ``\\\\wsl.localhost`` 共享的几处界面动作：WSL 不回话时一次要等一两分钟，不能在界面线程上等。

三处：设置页「VS Code 工作区」的目录提示、「最近的对话」里一行的动作（用 VS Code 打开 / 打开文件夹）、
会话小鱼的「打开项目文件夹」（那一条在 ``test_session_pet_details.py``，要用那边的壳）。

纪律：读不完的替身停在事件上，不用固定的 sleep；等待都给宽预算。不碰真的 WSL。
"""
from __future__ import annotations

import threading
import time

import shiboken6
from PySide6.QtWidgets import QApplication, QLineEdit

from pet.claude_session_history import SessionHistory
from pet.claude_session_jump import JumpResult
from pet.off_ui import OffUi
from pet.session_history_service import SessionHistoryActions

app = QApplication.instance() or QApplication([])

WIDE = 20.0
MAIN = threading.get_ident()
SID = "11111111-aaaa-4bbb-8ccc-000000000001"


def _pump(predicate, budget_s: float = WIDE) -> bool:
    deadline = time.monotonic() + budget_s
    while time.monotonic() < deadline:
        app.processEvents()
        if predicate():
            return True
    return False


class _Stuck:
    """读不完的东西：进去就停在 ``release`` 上，像对着不回话的 WSL 共享。记下是哪个线程进来的。"""

    def __init__(self, answer=True):
        self.answer, self.calls, self.threads = answer, [], []
        self.entered, self.release, self.left = threading.Event(), threading.Event(), threading.Event()

    def __call__(self, *args):
        self.calls.append(args)
        self.threads.append(threading.get_ident())
        self.entered.set()
        try:
            assert self.release.wait(WIDE), "测试忘了放行"
            return self.answer
        finally:
            self.left.set()


# ---------------------------------------------------------------- 小工具本身

def test_work_runs_on_another_thread_and_the_result_comes_back_on_this_one():
    runner, got = OffUi(), []
    assert runner.start(lambda: threading.get_ident(), lambda ident: got.append((ident, threading.get_ident())))
    assert _pump(lambda: bool(got))
    worker, receiver = got[0]
    assert worker != MAIN and receiver == MAIN
    assert not runner.busy()


def test_a_second_start_while_the_first_is_stuck_is_refused_and_starts_nothing():
    runner, stuck, got = OffUi(), _Stuck("late"), []
    try:
        assert runner.start(stuck, got.append) and stuck.entered.wait(WIDE)
        before = threading.active_count()
        for _ in range(10):
            assert runner.start(lambda: got.append("不该跑"), got.append) is False
        assert threading.active_count() == before and runner.busy() and got == []
    finally:
        stuck.release.set()
    assert _pump(lambda: got == ["late"])
    assert runner.start(lambda: "next", got.append) and _pump(lambda: got == ["late", "next"]), "回来之后又能用"


def test_work_that_raises_reports_the_fallback_and_frees_the_runner():
    runner, got = OffUi(), []

    def boom():
        raise RuntimeError("share is gone")

    assert runner.start(boom, got.append, on_error="没做成")
    assert _pump(lambda: got == ["没做成"]) and not runner.busy()


def test_a_result_that_arrives_after_the_owner_is_gone_is_dropped_quietly():
    runner, stuck, got = OffUi(), _Stuck(), []
    assert runner.start(stuck, got.append) and stuck.entered.wait(WIDE)
    shiboken6.delete(runner)             # 设置窗关了 / 应用在退出
    stuck.release.set()
    assert stuck.left.wait(WIDE)
    app.processEvents()
    assert got == []


# ---------------------------------------------------------------- 最近的对话

def _entry(agent="claude", **fields):
    store = SessionHistory(None)
    store.record(agent, SID, **fields)
    return store.entries()[0]


def _click(acts, entry, said):
    acts.activate_later(entry, said.append)


def test_reopening_in_vscode_from_the_message_log_does_not_wait_for_the_share():
    stuck, said = _Stuck(JumpResult(True, "重开了")), []
    acts = SessionHistoryActions(stuck)
    try:
        _click(acts, _entry("claude_wsl", cwd="/home/u/work", distro="Ubuntu", entrypoint="claude-vscode"), said)
        assert stuck.entered.wait(WIDE), "确实去开了"
        assert stuck.threads[0] != MAIN and said == [], "界面线程已经回来了，那边还没回话"
    finally:
        stuck.release.set()
    assert _pump(lambda: said == ["重开了"])


def test_another_slow_action_while_one_is_stuck_says_so_and_a_terminal_still_opens_at_once():
    stuck, said = _Stuck(JumpResult(True, "重开了")), []
    acts = SessionHistoryActions(lambda detail: stuck(detail) if detail.entrypoint == "claude-vscode" else JumpResult(True, "终端"))
    slow = _entry("claude_wsl", cwd="/home/u/work", distro="Ubuntu", entrypoint="claude-vscode")
    try:
        _click(acts, slow, said)
        assert stuck.entered.wait(WIDE)
        _click(acts, slow, said)
        assert len(said) == 1 and "WSL" in said[0], "当场说明，不攒着等它回话时一起发作"
        _click(acts, _entry(cwd="C:\\work\\api", entrypoint="cli"), said)
        assert said[1:] == ["终端"] and len(stuck.calls) == 1
    finally:
        stuck.release.set()
    assert _pump(lambda: len(said) == 3)


# ---------------------------------------------------------------- 设置页的目录提示

def _row(exists, text=""):
    from pet import settings_vscode

    edit = QLineEdit()
    edit.setText(text)
    row = settings_vscode._row_with_check("probe", "标题", "平常的提示", edit, edit, exists)
    return edit, row


def test_building_the_settings_row_does_not_wait_for_the_directory_check():
    stuck = _Stuck(False)
    try:
        edit, row = _row(stuck, "/home/u/workspace")       # 建这一行 = 打开设置页
        assert row.hint_label.text() == "平常的提示", "还没问到：先不说「打不开」"
        assert stuck.entered.wait(WIDE) and stuck.threads[0] != MAIN
    finally:
        stuck.release.set()
    assert _pump(lambda: "打不开" in row.hint_label.text())
    edit.clear()
    assert row.hint_label.text() == "平常的提示", "清空了就没什么可查的"


def test_typing_while_a_check_is_stuck_asks_once_more_for_the_latest_text_only():
    stuck = _Stuck(True)
    try:
        edit, row = _row(stuck, "/a")
        assert stuck.entered.wait(WIDE)
        for text in ("/ab", "/abc", "/abcd"):
            edit.setText(text)                               # 每敲一个字都会进来一次
        assert stuck.calls == [("/a",)], "卡着的时候不再起新的检查"
    finally:
        stuck.release.set()
    assert _pump(lambda: len(stuck.calls) == 2)
    assert stuck.calls == [("/a",), ("/abcd",)], "回来之后只补问最新的那一次"
    assert _pump(lambda: row.hint_label.text() == "平常的提示")


def test_a_directory_that_exists_keeps_the_normal_hint_and_one_that_does_not_says_so():
    answers = {"/there": True, "/nowhere": False}
    edit, row = _row(lambda text: answers[text], "/there")
    assert row.hint_label.text() == "平常的提示"
    edit.setText("/nowhere")
    assert _pump(lambda: "打不开" in row.hint_label.text())
    edit.setText("/there")
    assert _pump(lambda: row.hint_label.text() == "平常的提示")
