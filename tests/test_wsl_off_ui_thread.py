# -*- coding: utf-8 -*-
"""会碰 ``\\\\wsl.localhost`` 共享的几处界面动作：WSL 不回话时一次要等一两分钟，不能在界面线程上等。

三处：设置页「VS Code 工作区」的目录提示、「最近的对话」里一行的动作（用 VS Code 打开 / 打开文件夹）、
会话小鱼的「打开项目文件夹」（那一条在 ``test_session_pet_details.py``，要用那边的壳）。

纪律：读不完的替身停在事件上，不用固定的 sleep；等待都给宽预算。不碰真的 WSL。
"""
from __future__ import annotations

import inspect
import threading
import time

import shiboken6
from PySide6.QtWidgets import QApplication, QLineEdit

from pet.claude_session_history import SessionHistory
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


def _actions(**over):
    copied = []
    wiring = dict(
        popen=lambda argv: True, open_vscode=lambda detail: True, open_path=lambda path: True, copy=copied.append,
        which=lambda name: "C:\\wt.exe" if name == "wt" else None, wsl="C:\\wsl.exe",
        find_workspace=lambda *a, **k: {})
    acts = SessionHistoryActions(**{**wiring, **over})
    acts.copied = copied
    return acts


def test_opening_a_wsl_folder_from_the_list_does_not_wait_for_the_share():
    stuck, said = _Stuck(True), []
    acts = _actions(open_path=stuck)
    try:
        acts.run_later("folder", _entry("claude_wsl", cwd="/home/u/work", distro="Ubuntu"), said.append)
        assert stuck.entered.wait(WIDE), "确实去开了"
        assert stuck.threads[0] != MAIN and said == [], "界面线程已经回来了，共享还没回话"
        assert stuck.calls == [("\\\\wsl.localhost\\Ubuntu\\home\\u\\work",)]
    finally:
        stuck.release.set()
    assert _pump(lambda: said == [""]), "打开了：没有要说的"


def test_opening_in_vscode_from_the_list_does_not_wait_either_and_the_fallback_message_still_arrives():
    stuck, said = _Stuck(False), []                 # code 命令没开成：读 VS Code 的窗口记录那一步卡着
    acts = _actions(open_vscode=stuck)
    try:
        acts.activate_later(_entry(cwd="C:\\work\\api", entrypoint="claude-vscode"), said.append)
        assert stuck.entered.wait(WIDE) and stuck.threads[0] != MAIN and said == []
    finally:
        stuck.release.set()
    assert _pump(lambda: bool(said)) and "code" in said[0], "退到打开文件夹，并说清楚为什么"


def test_another_slow_action_while_one_is_stuck_says_so_instead_of_queueing():
    stuck, said = _Stuck(True), []
    acts = _actions(open_path=stuck)
    entry = _entry("claude_wsl", cwd="/home/u/work", distro="Ubuntu")
    try:
        acts.run_later("folder", entry, said.append)
        assert stuck.entered.wait(WIDE)
        acts.run_later("folder", entry, said.append)
        acts.run_later("vscode", entry, said.append)
        assert len(said) == 2 and said[0] == said[1] and "WSL" in said[0], "当场说明，不攒着等它回话时一起发作"
        assert len(stuck.calls) == 1
    finally:
        stuck.release.set()
    assert _pump(lambda: len(said) == 3)


def test_quick_actions_still_answer_at_once_even_while_a_slow_one_is_stuck():
    stuck, said = _Stuck(True), []
    acts = _actions(open_path=stuck)
    entry = _entry("claude_wsl", cwd="/home/u/work", distro="Ubuntu")
    try:
        acts.run_later("folder", entry, lambda text: None)
        assert stuck.entered.wait(WIDE)
        acts.run_later("copy_path", entry, said.append)       # 剪贴板只能在界面线程上碰
        acts.run_later("terminal", entry, said.append)
        assert acts.copied == ["/home/u/work"] and len(said) == 2 and "复制" in said[0] and "终端" in said[1]
    finally:
        stuck.release.set()
        assert stuck.left.wait(WIDE)


def test_a_workspace_found_on_the_way_is_noted_back_on_the_ui_thread():
    """老会话没记工作区：从 VS Code 的状态库找回来的那份要记进历史——历史只能在界面线程上改。"""
    noted, said, where = [], [], []
    found = {"target": "C:\\work\\api", "label": "api"}

    def find(session_id, **kw):
        where.append(threading.get_ident())
        return dict(found)

    acts = _actions(find_workspace=find, note_workspace=lambda key, ws: noted.append((key, ws, threading.get_ident())))
    acts.run_later("vscode", _entry(cwd="C:\\work\\api", entrypoint="claude-vscode"), said.append)
    assert _pump(lambda: bool(said))
    assert where and where[0] != MAIN, "找是在后台找的"
    assert noted == [(("claude", SID), found, MAIN)]
    assert "api" in said[0]


def test_the_island_and_the_frozen_fish_use_the_non_blocking_entry_points():
    """界面上的三个调用点不许再直接调 ``run`` / ``activate``：那两个是会等的。"""
    from pet import app as app_mod
    from pet import session_pet_ui

    shell = inspect.getsource(app_mod)
    assert "_history_actions().activate(" not in shell and "_history_actions().run(" not in shell
    assert shell.count("_history_actions().activate_later(") == 2 and shell.count("_history_actions().run_later(") == 1
    fish = inspect.getsource(session_pet_ui)
    assert "_history_runner().run(" not in fish and "_history_runner().run_later(" in fish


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
