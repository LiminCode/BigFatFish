# -*- coding: utf-8 -*-
"""Gemini 客户端侧栏里的对话：元素表 → 快照 → 看板的行、小鱼的更新。全是假的元素表，不碰真的客户端。"""
from __future__ import annotations

import pytest
from PySide6.QtWidgets import QApplication

from pet import claude_session_history, claude_session_info, client_chats, session_board
from pet import gemini_sessions as gem
from pet.claude_session_jump import JumpResult, Window
from pet.panorama import sessions as page

app = QApplication.instance() or QApplication([])
NOW = 1_797_900_000.0
DAY = 86400.0
A, B, C, D, N = ("%016x" % n for n in (0xA, 0xB, 0xC, 0xD, 0xE))
URL = gem.CHAT_URL


def _shot(ids, opened="", *, generating=False, front=False):
    return {"chats": [(item, "聊 " + item[-1]) for item in ids], "front": front, "pids": {5},
            "open": [{"id": opened, "title": "聊 " + opened[-1], "generating": generating, "front": front}] if opened else []}


def _phases(updates):
    return [(item["sessionId"][-1], item["phase"], item.get("settled", "")) for item in updates]


# ---------------------------------------------------------------- 元素表 → 快照
@pytest.mark.parametrize("url, found", [
    (URL + A, A), (URL + A + "?hl=en", A), ("https://gemini.google.com/u/1/app/" + A, A), ("https://gemini.google.com/gem/coder/" + A, A),
    ("https://gemini.google.com/app", ""), ("https://gemini.google.com/notebook/" + A, ""), ("https://example.com/app/" + A, ""), ("", "")])
def test_only_chat_addresses_count(url, found):
    assert gem.chat_id(url) == found


@pytest.mark.parametrize("name, css, yes", [("Stop response", "", True), ("停止回答", "", True), ("x", "mdc-button send-button stop", True),
                                            ("Send message", "send-button submit", False), ("Stop sharing", "menu", False)])
def test_the_stop_button_means_it_is_answering(name, css, yes):
    shot = gem.digest([(True, [("document", "样例 - Google Gemini", URL + A, ""), ("link", "New chat", "https://gemini.google.com/app", ""),
                               ("link", " 样例\n一 ", URL + A, ""), ("link", "样例二", URL + B, ""), ("button", name, "", css)])])
    assert shot["chats"] == [(A, "样例 一"), (B, "样例二")] and shot["front"]
    assert shot["open"] == [{"id": A, "title": "样例", "generating": yes, "front": True}]


# ---------------------------------------------------------------- 先后 → 时间
@pytest.mark.parametrize("after, up", [
    ([A, B, C, D], []), ([C, A, B, D], [C]), ([B, A, C, D], [B]), ([D, C, A, B], [D, C]),
    ([B, C, D, A], []),                      # A 掉下去了（取消置顶）：别的没动
    ([A, C, D], []), ([D, A], [D])])         # 少了几条不算动
def test_which_chats_moved_up(after, up):
    assert gem.moved_up([A, B, C, D], after) == up


def test_the_first_look_has_no_dates_and_later_moves_do(tmp_path):
    book = gem.GeminiBook(tmp_path / gem.STORE_FILE)
    assert book.merge([(A, "a"), (B, "b")], NOW) == [] and book.get(A)["seen"] == 0
    assert book.merge([(N, "n"), (B, "b"), (A, "a"), (C, "c")], NOW + 5) == [N, B], "上面冒出来的是新的，最后面多加载的一条不是"
    again = gem.GeminiBook(tmp_path / gem.STORE_FILE)
    assert [again.get(item)["seen"] for item in (N, B, A, C)] == [NOW + 5, NOW + 5, 0, 0]
    assert again.merge([], NOW + 9) == [] and len(again) == 4, "侧栏收着：什么都不改"


def test_a_deleted_chat_goes_after_a_day_but_an_unloaded_one_stays():
    book = gem.GeminiBook()
    book.merge([(A, "a"), (B, "b"), (C, "c")], NOW)
    for at in (NOW + 1, NOW + 2 * DAY):
        book.merge([(A, "a"), (C, "c")], at)
    assert not book.get(B)
    for at in (NOW + 3 * DAY, NOW + 9 * DAY):
        book.merge([(A, "a")], at)
    assert book.get(C), "排在最后的可能只是没加载出来"


def test_a_broken_store_is_an_empty_one(tmp_path):
    path = tmp_path / gem.STORE_FILE
    for text in ("", "[]", '{"chats": [1, {"id": "../x"}, {"id": "%s", "seen": "?"}]}' % A):
        path.write_text(text, encoding="utf-8")
        assert gem.read_store(path) == []


# ---------------------------------------------------------------- 小鱼的更新
def _tracker(*ids):
    tracker = gem.GeminiTracker(gem.GeminiBook())
    assert tracker.feed(_shot(ids), now=NOW) == [], "旧对话不生鱼"
    return tracker


def test_answering_makes_a_fish_and_looking_ends_the_wait():
    tracker = _tracker(A, B)
    assert _phases(tracker.feed(_shot([A, B], B, generating=True, front=True), now=NOW + 2)) == [("b", "working", "")]
    assert tracker.busy() and tracker.feed(_shot([B, A], B, generating=True), now=NOW + 4) == []
    assert tracker.feed(_shot([B, A], B), now=NOW + 6) == [], "按钮闪一下不算答完"
    assert _phases(tracker.feed(_shot([B, A], B), now=NOW + 8)) == [("b", "resting", "")]
    assert _phases(tracker.feed(_shot([B, A], B, front=True), now=NOW + 10)) == [("b", "resting", "1")]
    assert tracker.feed(_shot([B, A], A, front=True), now=NOW + 12) == [], "看过了，之后不再变回等"


def test_answer_finished_while_watching_never_waits():
    tracker = _tracker(A)
    tracker.feed(_shot([A], A, generating=True, front=True), now=NOW + 2)
    assert _phases(tracker.feed(_shot([A], A, front=True), now=NOW + 6)) == [("a", "resting", "1")]


def test_the_sidebar_lagging_behind_does_not_wake_other_chats():
    tracker = _tracker(A, B, C)
    tracker.feed(_shot([A, B, C], C, generating=True, front=True), now=NOW + 2)
    assert tracker.feed(_shot([A, B, C], C, generating=True, front=True), now=NOW + 4) == []
    assert tracker.feed(_shot([C, A, B], C, generating=True, front=True), now=NOW + 6) == []


def test_switching_away_mid_answer_gives_up_after_a_minute():
    tracker = _tracker(A, B)
    tracker.feed(_shot([A, B], A, generating=True, front=True), now=NOW + 2)
    assert tracker.feed(_shot([A, B], B, front=True), now=NOW + 30) == []
    assert _phases(tracker.feed(_shot([A, B], B, front=True), now=NOW + 63)) == [("a", "resting", "")]


def test_a_quick_answer_is_seen_from_the_order_only_while_using_the_client():
    tracker = _tracker(A, B)
    tracker.feed(_shot([A, B], front=True), now=NOW + 2)
    assert [phase for _id, phase, _s in _phases(tracker.feed(_shot([N, A, B], front=True), now=NOW + 4))] == ["working"]
    elsewhere = _tracker(A, B)                               # 在手机上聊的：Gemini 不在前台
    elsewhere.feed(_shot([A, B]), now=NOW + 2)
    assert elsewhere.feed(_shot([B, A]), now=NOW + 4) == []


def test_closing_the_client_and_coming_back():
    tracker = _tracker(A, B)
    tracker.feed(_shot([A, B], A, generating=True), now=NOW + 2)
    assert _phases(tracker.feed(None, now=NOW + 4)) == [("a", "gone", "")]
    back = tracker.feed(_shot([A, B]), known=[A, B], now=NOW + 60)
    assert _phases(back) == [("a", "resting", "1")] and back[0]["adopted"] == "1", "B 没有时间，不认领"
    assert _phases(tracker.feed(_shot([A, B]), now=NOW + 4 * DAY)) == [("a", "gone", "")]


def test_polling_slows_down_unless_gemini_is_in_front(tmp_path):
    clock, front, on, reads, seen = [NOW], [0], [True], [], []

    def read():
        reads.append(clock[0])
        return _shot([A], A, generating=len(reads) == 4)

    sessions = gem.GeminiSessions(enabled=lambda: on[0], store=tmp_path / gem.STORE_FILE, read=read, foreground=lambda: front[0],
                                  clock=lambda: clock[0], spawn=lambda work: work())
    sessions.session_update.connect(lambda agent, update: seen.append((agent, update["phase"])))

    def polls(n):
        before = len(reads)
        for _ in range(n):
            clock[0] += 2
            sessions.poll()
            app.processEvents()
        return len(reads) - before

    assert polls(9) == 2, "18 秒里两次"
    front[0] = 5
    assert polls(3) == 3
    front[0] = 0
    assert seen[0] == ("gemini", "working")
    on[0] = False
    polls(1)
    assert seen[-1] == ("gemini", "gone")


# ---------------------------------------------------------------- 看板 / 打开
def test_board_rows_undated_ones_get_their_own_section(tmp_path):
    path = tmp_path / gem.STORE_FILE
    assert session_board.scan_gemini(path) is None, "还没有表：算没问到，不清决定"
    book = gem.GeminiBook(path)
    book.merge([(A, "甲"), (B, "乙"), (C, "丙")], NOW)
    book.touch(C, "", NOW)
    scans = {agent: scan for _switch, agent, scan, _wsl in page.client_scans(path)}
    board = session_board.build(scans["gemini"](), now=NOW + 60)
    assert [(row["session_id"], row["section"]) for row in board["rows"]] == [(C, "recent"), (A, "undated"), (B, "undated")]
    row = page.row_dict(board["rows"][1])
    assert session_board.parse_key(row["key"]) == ("gemini", A)
    assert (row["host"], row["speaker"], row["resume"], row["seen"], row["store"]) == ("gemini", "Gemini", "", "", URL + A)
    assert page.clients_on({"gemini_app": True, "antigravity": False}) == {"gemini_app"}
    assert page.clients_on({"gemini": True}) == set(), "那是用户自己加的自定义联动"


def test_opening_clicks_the_chat_or_falls_back_to_the_web():
    clicked, web = [], []
    result = gem.open_conversation(A, windows=lambda: [Window(7, 5, "Gemini", "gemini.exe")], focus=lambda hwnd: True,
                                   click=lambda hwnd, tail: clicked.append(tail) or True, sleep=lambda s: None, browse=web.append)
    assert result.ok and clicked == ["/" + A] and not web
    assert gem.open_conversation(A, windows=list, launch=lambda: False, sleep=lambda s: None, browse=lambda url: web.append(url) or True).ok
    assert web == [URL + A]


def test_every_client_can_be_opened_and_never_offers_a_claude_command(monkeypatch):
    assert set(client_chats.CLIENTS) == set(claude_session_info.CLIENT_AGENTS)
    detail = claude_session_info.SessionDetail(agent="gemini", session_id=A, entrypoint="gemini")
    entry = claude_session_history.HistoryEntry(agent="gemini", session_id=A, entrypoint="gemini")
    assert detail.resume_command == entry.resume_command == "" and detail.host == entry.host == "gemini"
    assert claude_session_history.default_action(entry) == "client"
    monkeypatch.setitem(client_chats.CLIENTS, "gemini", client_chats.Client("Gemini", lambda sid: JumpResult(True, sid), None))
    opened = []
    run = page.opener(lambda: None, lambda: None, reopen=lambda detail: opened.append((detail.agent, detail.session_id)) or JumpResult(True, ""), spawn=lambda work: work())
    assert run(("gemini", A), {"cwd": ""}) == "started" and opened == [("gemini", A)]


def test_gemini_names_never_reach_the_voice_service():
    """「等你时念一句」念之前要把对话名发给合成服务：Gemini 的一个都不给它。"""
    import inspect

    from pet.app import AppShell

    class Shell:
        waiting_callout_settings = speak_waiting_callout = _waiting_callout_muted = prepare_waiting_sentence = None
        push_next_waiting = waiting_next_enabled = None

        def _claude_session_registry(self):
            return registry

    class Registry:
        sessions_changed = type("Signal", (), {"connect": lambda self, slot: None})()

        def sessions(self):
            return [{"agent": "gemini"}, {"agent": "claude"}]

    registry, shell = Registry(), Shell()
    wire = inspect.unwrap(AppShell._wire_waiting_callout)
    wire(shell)
    assert [item["agent"] for item in shell.waiting_callout._sessions()] == ["claude"]


@pytest.mark.parametrize("agent", claude_session_info.CLIENT_AGENTS)
def test_a_client_chat_without_a_folder_survives_a_restart_of_the_pet(tmp_path, agent):
    """2026-12-21 实机：「最近的对话」丢掉没有目录的行，客户端里的对话都没有目录，重启后一只鱼都没认领回来。"""
    path = tmp_path / "history.json"
    first = claude_session_history.SessionHistory(path)
    first.record(agent, A, title="样例", entrypoint=agent)
    first.record("claude", "00000001-0000-4000-8000-000000000000", title="还不知道目录")
    assert first.save()
    again = claude_session_history.SessionHistory(path)
    again.load()
    assert [entry.key for entry in again.entries()] == [(agent, A)]
