# -*- coding: utf-8 -*-
"""会话看板页：服务端（扫描的缓存、provider、动作、「打开」、VS Code 标签页索引）和页面脚本（QJSEngine + 假 DOM）。

纪律：不起 wsl.exe、不读真机的 ``~/.claude`` 和 VS Code 状态库（都是注入的假函数 / 临时目录）；不开窗口、不起进程；样例文字中性。
"""
from __future__ import annotations

import datetime as dt
import functools
import json
import os
import re
import sqlite3

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtQml import QJSEngine
from PySide6.QtWidgets import QApplication

from pet import claude_session_jump, i18n, session_reopen
from pet.claude_session_jump import JumpResult
from pet import session_board as sb
from pet.panorama import actions, render, sessions
from tests.test_panorama_page import FAKE_BROWSER, FAKE_DOM, _evaluate

app = QApplication.instance() or QApplication([])
NOW = 1_800_000_000.0
DAY = 86400.0
SID = ["0000000%d-0000-4000-8000-000000000000" % i for i in range(8)]
WSL, WIN = "claude_wsl", "claude"


@pytest.fixture(autouse=True)
def _chinese():
    i18n.set_language("zh")
    yield
    i18n.set_language("zh")


def _scanned(sid, age_days, *, agent=WSL, title="", prompt="", reply="", branch="main", cwd="/home/dev/code/alpha", entry="claude-vscode"):
    return {"agent": agent, "session_id": sid, "cwd": cwd, "entrypoint": entry, "git_branch": branch, "title": title,
            "last_prompt": prompt, "last_reply": reply, "seen": NOW - age_days * DAY, "size": 3 * 1024 * 1024, "path": f"/home/dev/.claude/projects/x/{sid}.jsonl",
            "distro": "Ubuntu"}


def _on_gui(work):
    return work()


# ───────────────────────── 扫描的缓存 ─────────────────────────

def test_the_scanner_caches_for_a_while_and_keeps_the_wsl_rows_when_wsl_does_not_answer():
    clock, calls = [100.0], {"local": 0, "wsl": 0}
    wsl_answers = [[_scanned(SID[1], 1)], None, []]

    def local():
        calls["local"] += 1
        return [_scanned(SID[0], 1, agent=WIN, cwd="C:\\code\\a", entry="cli")]

    def wsl():
        calls["wsl"] += 1
        return wsl_answers.pop(0)

    scanner = sessions.BoardScanner(local=local, wsl=wsl, tabs=lambda: {SID[1]: {"label": "w", "open": True}}, clock=lambda: clock[0], ttl=20.0)
    first = scanner.read(with_wsl=True)
    assert [row["session_id"] for row in first["sessions"]] == [SID[0], SID[1]] and first["wsl"] == "ok" and first["asked"] == [WIN, WSL]
    assert scanner.read(with_wsl=True) is first and calls == {"local": 1, "wsl": 1}, "缓存还新：不重扫"
    assert scanner.row((WSL, SID[1]))["session_id"] == SID[1] and scanner.row((WSL, SID[5])) is None
    clock[0] += 30
    second = scanner.read(with_wsl=True)
    assert second["wsl"] == "failed" and second["asked"] == [WIN], "这次没问到 WSL"
    assert [row["session_id"] for row in second["sessions"]] == [SID[0], SID[1]], "WSL 那一侧沿用上一次的"
    scanner.invalidate()
    third = scanner.read(with_wsl=True)
    assert third["wsl"] == "ok" and [row["session_id"] for row in third["sessions"]] == [SID[0]], "这次问到了：那边确实一个都没有"
    assert sessions.BoardScanner(local=local, wsl=wsl, tabs=dict).read(with_wsl=False)["wsl"] == "off"


def test_a_scan_that_blows_up_is_only_a_missing_column():
    def boom():
        raise RuntimeError("format changed")

    scan = sessions.BoardScanner(local=boom, wsl=boom, tabs=boom).read(with_wsl=True)
    assert scan["sessions"] == [] and scan["tabs"] == {} and scan["wsl"] == "failed" and scan["asked"] == []


# ───────────────────────── provider ─────────────────────────

def _context(**over):
    base = {"theme": "light", "live": {}, "decisions": {}, "workspaces": {}, "wsl": True}
    return lambda: {**base, **over}


def test_the_page_data_lists_every_conversation_in_sections_with_readable_fields():
    rows = [_scanned(SID[0], 0.01, title="PROJ-12 fix the parser", prompt="why does it fail?", reply="It fails on empty input; fixed."),
            _scanned(SID[1], 20, title="old chat"),
            _scanned(SID[2], 1, agent=WIN, cwd="C:\\code\\beta", entry="cli", title="local work")]
    scanner = sessions.BoardScanner(local=lambda: [rows[2]], wsl=lambda: rows[:2], tabs=lambda: {SID[1]: {"label": "multi", "open": True}})
    live = {(WSL, SID[0]): {"phase": "review", "since": NOW - 60}}
    build = sessions.provider(scanner, _context(live=live), _on_gui, now=lambda: NOW)
    assert build.off_gui is True and build.page == "sessions"
    data = build()
    assert data["title"] == "会话看板" and data["theme"] == "light" and data["available"] is True and data["wsl"] == "ok"
    assert data["total"] == 3 and data["counts"] == {"attention": 1, "recent": 1, "stale": 1} and data["tabs_open"] == 1
    assert [section["id"] for section in data["sections"]] == ["attention", "recent", "stale"]
    assert data["sections"][0]["title"] == "等你" and data["sections"][2]["title"] == "超过 7 天没动"
    assert data["park"] == [{"days": 1, "label": "明天"}, {"days": 3, "label": "3 天后"}, {"days": 7, "label": "下周"}]
    waiting = data["sections"][0]["rows"][0]
    assert waiting["key"] == f"{WSL}:{SID[0]}" and waiting["title"] == "PROJ-12 fix the parser" and waiting["topic"] == "PROJ-12"
    assert waiting["phase"] == "review" and waiting["phase_text"] == "等你回复" and waiting["live"] is True and waiting["side"] == "wsl"
    assert waiting["where"] == "VS Code 插件 · WSL" and waiting["prompt"] == "why does it fail?" and waiting["resume"] == f"claude --resume {SID[0]}"
    assert waiting["reply"] == "It fails on empty input; fixed." and data["sections"][2]["rows"][0]["reply"] == ""
    assert waiting["store"].endswith(f"{SID[0]}.jsonl") and waiting["size"] == "3.0 MB"
    stale = data["sections"][2]["rows"][0]
    assert stale["phase_text"] == "没开着" and stale["days"] == 20 and stale["workspace"] == "multi" and stale["tab"] == "open"
    assert stale["seen"] == f"{dt.datetime.fromtimestamp(NOW - 20 * DAY):%Y-%m-%d %H:%M:%S}"
    local = data["sections"][1]["rows"][0]
    assert local["side"] == "win" and local["where"] == "终端" and local["folder"] == "beta" and local["topic"] == "beta"


def test_a_working_session_that_went_silent_is_listed_under_waiting_on_you_in_its_own_words():
    scanner = sessions.BoardScanner(local=list, wsl=lambda: [_scanned(SID[0], 0.5, title="stuck on a dialog"), _scanned(SID[1], 0.5, title="busy")],
                                    tabs=dict)
    live = {(WSL, SID[0]): {"phase": "working", "since": NOW - 0.6 * DAY}, (WSL, SID[1]): {"phase": "working", "since": NOW - 30}}
    data = sessions.provider(scanner, _context(live=live), _on_gui, now=lambda: NOW)()
    assert data["counts"] == {"attention": 1, "working": 1}
    stuck, busy = data["sections"][0]["rows"][0], data["sections"][1]["rows"][0]
    assert stuck["title"] == "stuck on a dialog" and stuck["phase"] == "stalled" and stuck["phase_text"] == "没动静，可能在等你"
    assert stuck["live"] is True
    assert busy["phase"] == "working" and busy["phase_text"] == "工作中"
    i18n.set_language("en")
    try:
        assert sessions.row_dict(sb.build([_scanned(SID[0], 0.5)], now=NOW, live={(WSL, SID[0]): live[(WSL, SID[0])]})["rows"][0])["phase_text"] \
            == "Quiet; may be waiting on you"
    finally:
        i18n.set_language("zh")
    with open(os.path.join(os.path.dirname(sessions.__file__), "page", "sessions.css"), encoding="utf-8") as handle:
        assert ".ph-stalled" in handle.read(), "页面按 ph-<phase> 上色：服务给的每个值都得有样式"


def test_lapsed_and_orphaned_decisions_are_settled_on_the_gui_thread_only_when_there_is_something_to_settle():
    a, b, gone = (WSL, SID[0]), (WSL, SID[1]), (WSL, SID[7])
    scanner = sessions.BoardScanner(local=list, wsl=lambda: [_scanned(SID[0], 9, prompt="new one"), _scanned(SID[1], 9)], tabs=dict)
    settled = []
    decisions = {a: {"state": "done", "until": 0.0, "note": "", "at": NOW - DAY, "sig": sb.digest("old one")},
                 b: {"state": "parked", "until": NOW + DAY, "note": "later", "at": NOW - DAY, "sig": ""},
                 gone: {"state": "done", "until": 0.0, "note": "", "at": NOW - 99 * DAY, "sig": ""}}
    build = sessions.provider(scanner, _context(decisions=decisions), _on_gui, now=lambda: NOW,
                              settle=lambda reopened, keep, asked: settled.append((reopened, sorted(keep), asked)))
    data = build()
    assert settled == [([a], sorted([a, b]), [WIN, WSL])]
    assert data["counts"] == {"stale": 1, "parked": 1}
    parked = data["sections"][1]["rows"][0]
    assert parked["state"] == "parked" and parked["phase_text"] == "搁置中" and parked["note"] == "later"
    assert parked["until"] == f"{dt.datetime.fromtimestamp(NOW + DAY):%m-%d}"
    quiet = []
    sessions.provider(scanner, _context(decisions={b: decisions[b]}), _on_gui, now=lambda: NOW, settle=lambda *args: quiet.append(args))()
    assert quiet == [], "没有要改的就不回界面线程"


def test_settling_clears_the_lapsed_ones_and_forgets_only_what_an_answering_side_no_longer_has(tmp_path):
    store = sb.BoardDecisions(tmp_path / sb.BOARD_FILE)
    a, b, wsl_gone, win_gone = (WSL, SID[0]), (WSL, SID[1]), (WSL, SID[2]), (WIN, SID[3])
    for key in (a, b, wsl_gone, win_gone):
        store.mark(key, sb.STATE_DONE)
    store.set_note(a, "keep this")
    sessions.settle_decisions(lambda: store)([a], [a, b], [WIN])
    assert store.get(a)["state"] == "" and store.get(a)["note"] == "keep this" and store.get(b)["state"] == "done"
    assert store.get(wsl_gone)["state"] == "done" and store.get(win_gone) == {}, "WSL 没问到：它那边扫不到的也不忘"
    sessions.settle_decisions(lambda: None)([a], [], [WIN, WSL])            # 没接决定：不出错


def test_the_live_and_workspace_adapters_read_the_fish_layer_and_the_history():
    class _Pets:
        def sessions(self):
            return [{"agent": WSL, "sessionId": SID[0], "phase": "working", "title": "t", "project": "p"}, {"agent": "", "sessionId": ""}]

        def describe(self, key):
            return {"cwd": "/home/dev/code/alpha", "entrypoint": "claude-vscode"}

        def since(self, key):
            return NOW - 5

    assert sessions.live_sessions(_Pets()) == {(WSL, SID[0]): {"phase": "working", "title": "t", "since": NOW - 5,
                                                                "cwd": "/home/dev/code/alpha", "entrypoint": "claude-vscode"}}
    assert sessions.live_sessions(None) == {}

    class _Entry:
        def __init__(self, key, workspace):
            self.key, self.workspace = key, workspace

    class _History:
        def entries(self):
            return [_Entry((WSL, SID[0]), {"label": "multi", "target": "/w/multi.code-workspace"}), _Entry((WSL, SID[1]), {})]

    assert sessions.known_workspaces(_History()) == {(WSL, SID[0]): "multi"} and sessions.known_workspaces(None) == {}


# ───────────────────────── 动作 ─────────────────────────

@pytest.fixture
def board(tmp_path):
    rows = [_scanned(SID[0], 9, prompt="the last question"), _scanned(SID[1], 9)]
    scanner = sessions.BoardScanner(local=list, wsl=lambda: rows, tabs=dict)
    scanner.read(with_wsl=True)
    store = sb.BoardDecisions(tmp_path / sb.BOARD_FILE, clock=lambda: NOW)
    log = {"dismissed": [], "after": 0, "jumps": []}

    def jump(key, row):
        log["jumps"].append((key, (row or {}).get("session_id")))
        return "started" if row else "missing"

    act = sessions.board_action(lambda: store, scanner, jump=jump, dismiss=log["dismissed"].append,
                                after=lambda: log.__setitem__("after", log["after"] + 1), now=lambda: NOW)
    return act, store, scanner, log


def test_done_park_and_keep_mark_many_rows_remember_the_last_prompt_and_send_the_fish_away(board):
    act, store, _scanner, log = board
    a, b = f"{WSL}:{SID[0]}", f"{WSL}:{SID[1]}"
    assert act({"op": "done", "keys": [a, b]}) == {"op": "done", "state": "done", "n": 2}
    assert store.get((WSL, SID[0])) == {"state": "done", "until": 0.0, "note": "", "at": NOW, "sig": sb.digest("the last question")}
    assert store.get((WSL, SID[1]))["sig"] == "" and log["dismissed"] == [(WSL, SID[0]), (WSL, SID[1])] and log["after"] == 1
    assert act({"op": "park", "keys": [a], "days": 3}) == {"op": "park", "state": "done", "n": 1}
    until = dt.datetime.fromtimestamp(store.get((WSL, SID[0]))["until"])
    expected = (dt.datetime.fromtimestamp(NOW) + dt.timedelta(days=3)).date()
    assert store.get((WSL, SID[0]))["state"] == "parked" and (until.date(), until.hour, until.minute) == (expected, 8, 0), "到期在那天早上"
    assert act({"op": "keep", "keys": [a, b]}) == {"op": "keep", "state": "done", "n": 2} and len(store) == 0 and log["after"] == 3


def test_done_sticks_for_a_conversation_whose_transcript_sits_in_two_project_folders(tmp_path):
    """同一个会话 ID 的记录在两个项目目录里都有（Claude 桌面版：worktree 目录里一份旧的，主目录里一份新的）。
    扫描新的在前，表按第一份（新的）算「最后一句提问」；点「完成」时也必须按这一份记，不然一重做就当成「又被用了」，记号当场作废。"""
    newer = _scanned(SID[0], 0.5, agent=WIN, cwd="C:\\code\\app", prompt="clean up merged worktrees", title="workflow")
    older = _scanned(SID[0], 3, agent=WIN, cwd="C:\\code\\app\\.claude\\worktrees\\idle-age", prompt="an earlier question", title="workflow")
    scanner = sessions.BoardScanner(local=lambda: [newer, older], wsl=list, tabs=dict)
    store = sb.BoardDecisions(tmp_path / "board.json", clock=lambda: NOW)
    settled = []

    def settle(reopened, keep, asked):
        settled.append(reopened)
        store.clear(reopened)

    build = sessions.provider(scanner, lambda: {**_context()(), "decisions": store.snapshot()}, _on_gui, now=lambda: NOW, settle=settle)
    assert build()["counts"] == {"recent": 1}
    act = sessions.board_action(lambda: store, scanner, jump=lambda *a: "", now=lambda: NOW)
    assert act({"op": "done", "keys": [f"{WIN}:{SID[0]}"]})["n"] == 1
    assert store.get((WIN, SID[0]))["sig"] == sb.digest("clean up merged worktrees"), "按表上那一份（新的）记"
    data = build()
    assert data["counts"] == {"done": 1} and settled == [], "记号算数：这一行进了「完成」，没有被当成又用过"
    assert scanner.row((WIN, SID[0]))["last_prompt"] == "clean up merged worktrees"


def test_an_unreadable_mark_file_is_reported_and_left_alone(board, tmp_path):
    act, store, _scanner, log = board
    path = tmp_path / sb.BOARD_FILE
    path.write_bytes(b'{"sessions": [')
    store.load()
    for body in ({"op": "done", "keys": [f"{WSL}:{SID[0]}"]}, {"op": "note", "key": f"{WSL}:{SID[0]}", "text": "x"}):
        assert act(body) == {"op": body["op"], "state": "unreadable"}
    sessions.settle_decisions(lambda: store)([], [], [WSL])
    assert path.read_bytes() == b'{"sessions": [' and log["dismissed"] == [] and log["after"] == 0


def test_note_jump_rescan_and_refresh(board):
    act, store, scanner, log = board
    a = f"{WSL}:{SID[0]}"
    assert act({"op": "note", "key": a, "text": "  ask for review  "}) == {"op": "note", "state": "saved"}
    assert store.get((WSL, SID[0]))["note"] == "ask for review" and log["after"] == 1
    assert act({"op": "jump", "key": a}) == {"op": "jump", "state": "started"}
    assert act({"op": "jump", "key": f"{WIN}:{SID[6]}"}) == {"op": "jump", "state": "missing"}
    assert log["jumps"] == [((WSL, SID[0]), SID[0]), ((WIN, SID[6]), None)] and log["after"] == 1, "去看一眼不重做页面"
    cached = scanner.read(with_wsl=True)
    assert act({"op": "refresh"}) == {"op": "refresh", "state": "refreshed"} and scanner.read(with_wsl=True) is cached
    assert act({"op": "rescan"}) == {"op": "rescan", "state": "started"} and scanner.read(with_wsl=True) is not cached
    assert log["after"] == 3


def test_the_favourite_action_sets_and_clears_the_mark_and_redoes_the_page(board):
    act, store, _scanner, log = board
    a = f"{WSL}:{SID[0]}"
    assert act({"op": "fav", "key": a, "on": True}) == {"op": "fav", "state": "saved"}
    assert store.get((WSL, SID[0]))["fav"] is True and log["after"] == 1 and log["dismissed"] == [], "收藏不赶走它的小鱼"
    assert act({"op": "fav", "key": a, "on": False}) == {"op": "fav", "state": "saved"} and len(store) == 0 and log["after"] == 2
    for body, code in (({"op": "fav", "key": a}, "bad_on"), ({"op": "fav", "key": a, "on": 1}, "bad_on"),
                       ({"op": "fav", "keys": [a, a], "on": True}, "bad_key"), ({"op": "fav", "on": True}, "bad_key")):
        with pytest.raises(actions.ActionError) as err:
            act(body)
        assert err.value.code == code and err.value.status == 400
    assert len(store) == 0 and log["after"] == 2


def test_the_page_data_has_a_favourites_section_and_says_which_rows_are_starred():
    scanned = [_scanned(SID[0], 0.5, title="waiting and starred"), _scanned(SID[1], 20, title="old and starred"), _scanned(SID[2], 1, title="plain")]
    live = {(WSL, SID[0]): {"phase": "review", "since": NOW - 60}}
    star = {"state": "", "until": 0.0, "note": "", "at": NOW, "sig": "", "fav": True}
    rows = sb.build(scanned, now=NOW, live=live, decisions={(WSL, SID[0]): dict(star), (WSL, SID[1]): dict(star)})["rows"]
    data = sessions.page_data(rows, theme="dark", scan={"wsl": "ok"}, now=NOW)
    assert [(section["id"], section["title"]) for section in data["sections"]] == [("attention", "等你"), ("fav", "收藏"), ("recent", "最近 3 天")]
    assert data["sections"][1]["hint"].startswith("你收藏的对话") and data["counts"] == {"attention": 1, "fav": 1, "recent": 1}
    assert [(row["title"], row["fav"]) for section in data["sections"] for row in section["rows"]] == [
        ("waiting and starred", True), ("old and starred", True), ("plain", False)]


def test_a_row_has_a_favourite_button_and_a_starred_row_wears_a_star(engine):
    report = _report()
    plain = report["sections"][0]["rows"][0]
    assert plain["fav"] is False
    strings = json.loads(render.report_payload(report, page="sessions"))["strings"]
    script = (render.bundle(render.SESSIONS_MODULES).split("(function () {\n  if (typeof document")[0] +
              f"\nvar S = {json.dumps(strings)}, row = {json.dumps(plain)};"
              "\nvar starred = JSON.parse(JSON.stringify(row)); starred.fav = true;"
              "\nvar finished = JSON.parse(JSON.stringify(starred)); finished.state = 'done';"
              "\nreturn JSON.stringify({plain: rowHtml(row, S, {now: 0}), starred: rowHtml(starred, S, {now: 0}), finished: rowHtml(finished, S, {now: 0})});")
    out = _evaluate(engine, script)
    assert '<button class="btn ghost" data-op="fav">收藏</button>' in out["plain"] and 'class="star"' not in out["plain"] and " fav" not in out["plain"].split(">")[0]
    assert '<button class="btn ghost" data-op="fav">取消收藏</button>' in out["starred"]
    assert out["starred"].count('<span class="star" title="已收藏">★</span>') == 1, "收藏的行在标题前有一颗星：它去了别的栏也认得出"
    assert out["starred"].index('class="star"') < out["starred"].index('class="name"') and " fav" in out["starred"].split(">")[0]
    assert 'data-op="fav">取消收藏</button>' in out["finished"], "标了完成的行也能取消收藏"

    saved = '{"status": 200, "data": {"op": "fav", "state": "saved"}}'
    clicked = _page(engine, [_payload(report), HANG, saved], f"\nclick('board', 'fav', '{plain['key']}');")
    assert clicked["requests"][-1] == {"path": "/api/actions/session_board", "method": "POST", "body": {"op": "fav", "key": plain["key"], "on": True}}
    assert clicked["dom"]["status"] == "记下了" and clicked["dom"]["statusClass"] == "status ok"
    i18n.set_language("en")
    english = json.loads(render.report_payload(_report(), page="sessions"))["strings"]
    assert (english["sessions_fav"], english["sessions_unfav"], english["sessions_fav_mark"]) == ("Favourite", "Unfavourite", "Favourite")


def test_bad_requests_are_refused_before_anything_changes(board, tmp_path):
    act, store, _scanner, log = board
    a = f"{WSL}:{SID[0]}"
    for body, code in (({"op": "nope"}, "bad_op"), ("not a dict", "bad_op"), ({"op": "done", "keys": []}, "bad_key"),
                       ({"op": "done", "keys": [a, "claude:../../x"]}, "bad_key"), ({"op": "note", "keys": [a, a], "text": "x"}, "bad_key"),
                       ({"op": "jump"}, "bad_key"), ({"op": "park", "keys": [a], "days": 2}, "bad_days"),
                       ({"op": "park", "keys": [a], "days": True}, "bad_days"), ({"op": "done", "keys": [a] * 501}, "too_many")):
        with pytest.raises(actions.ActionError) as err:
            act(body)
        assert err.value.code == code and err.value.status == 400
    assert len(store) == 0 and log == {"dismissed": [], "after": 0, "jumps": []}
    with pytest.raises(actions.ActionError) as gone:
        sessions.board_action(lambda: None, sessions.BoardScanner(local=list, wsl=list, tabs=dict), jump=lambda *a: "")({"op": "rescan"})
    assert gone.value.status == 503


# ───────────────────────── 「打开」 ─────────────────────────

def _opener(log, *, pets=None, fish_actions=None, find=None, spawn=lambda work: work()):
    def terminal_argv(detail):
        log.append(("argv", detail.agent, detail.cwd))
        return ["wt", "-d", detail.cwd]

    reopen = functools.partial(
        session_reopen.reopen,
        find_workspace=lambda sid, **kw: log.append(("find", sid, kw)) or {"label": "multi", "target": "/w/m.code-workspace"},
        resume_vscode=lambda detail: log.append(("vscode", detail.session_id, detail.cwd, dict(detail.extra))) or JumpResult(True, ""),
        raise_app=lambda: log.append(("desktop",)) or JumpResult(True, ""), terminal_argv=terminal_argv,
        start=lambda argv: log.append(("popen", argv)) or True)
    return sessions.opener(lambda: pets, lambda: fish_actions, reopen=reopen, find=find, spawn=spawn)


def test_a_session_the_fish_layer_knows_goes_through_its_own_jump():
    class _Pets:
        def describe(self, key):
            return {"phase": "resting"} if key == (WSL, SID[0]) else None

    class _FishActions:
        def __init__(self):
            self.keys = []

        def jump_key(self, key):
            self.keys.append(key)
            return True

    log, fish = [], _FishActions()
    run = _opener(log, pets=_Pets(), fish_actions=fish)
    assert run((WSL, SID[0]), _scanned(SID[0], 1)) == "started" and fish.keys == [(WSL, SID[0])] and log == []
    assert run((WSL, SID[1]), _scanned(SID[1], 40)) == "started" and fish.keys == [(WSL, SID[0])], "它不认识的：按扫到的那一行重开"
    assert [item[0] for item in log] == ["find", "vscode"]


def test_older_conversations_reopen_where_they_were_started():
    log = []
    run = _opener(log)
    assert run((WSL, SID[0]), _scanned(SID[0], 40, title="t")) == "started"
    assert log == [("find", SID[0], {"wsl": True, "distro": "Ubuntu"}),
                   ("vscode", SID[0], "/home/dev/code/alpha", {"workspace": {"label": "multi", "target": "/w/m.code-workspace"}})]
    log.clear()
    assert run((WIN, SID[1]), _scanned(SID[1], 40, agent=WIN, cwd="C:\\code\\a", entry="claude-desktop")) == "started"
    assert log == [("desktop",)], "桌面版开的不落到终端"
    log.clear()
    assert run((WIN, SID[2]), _scanned(SID[2], 40, agent=WIN, cwd="C:\\code\\a", entry="cli")) == "started"
    assert log == [("argv", WIN, "C:\\code\\a"), ("popen", ["wt", "-d", "C:\\code\\a"])]
    assert run((WIN, SID[3]), None) == "missing" and run((WIN, SID[3]), _scanned(SID[3], 1, cwd="")) == "missing"


def test_opening_a_row_before_the_first_scan_scans_and_then_reopens_it():
    """肥鱼刚重启、第一遍扫描还没做完，开着的页面上点了「打开」：不是「不知道在哪个目录」，扫完再开。"""
    log, scans, later = [], [], []

    def wsl():
        scans.append("wsl")
        return [_scanned(SID[0], 40, title="t")]

    scanner = sessions.BoardScanner(local=list, wsl=wsl, tabs=dict)
    run = _opener(log, find=sessions.row_finder(scanner, lambda: {"wsl": True}), spawn=later.append)
    assert run((WSL, SID[0]), scanner.row((WSL, SID[0]))) == "started" and scans == [], "扫描不许占着界面线程"
    later.pop()()
    assert scans == ["wsl"] and [item[0] for item in log] == ["find", "vscode"] and log[1][1] == SID[0]
    assert run((WSL, SID[5]), scanner.row((WSL, SID[5]))) == "missing" and later == [], "扫过了还没有的：当场说"


def test_a_row_the_first_scan_does_not_find_is_logged_and_opens_nothing(caplog):
    log = []
    scanner = sessions.BoardScanner(local=list, wsl=list, tabs=dict)
    run = _opener(log, find=sessions.row_finder(scanner, lambda: {"wsl": True}))
    with caplog.at_level("WARNING"):
        assert run((WSL, SID[0]), None) == "started"
    assert log == [] and SID[0][:8] in caplog.text


# ───────────────────────── VS Code 的标签页索引 ─────────────────────────

def _state_db(folder, *, uri, tabs="", plugin="", workspace=False):
    folder.mkdir(parents=True)
    meta = {"workspace": uri} if workspace else {"folder": uri}
    (folder / "workspace.json").write_text(json.dumps(meta), encoding="utf-8")
    connection = sqlite3.connect(folder / "state.vscdb")
    connection.execute("CREATE TABLE ItemTable (key TEXT PRIMARY KEY, value BLOB)")
    connection.execute("INSERT INTO ItemTable VALUES (?, ?)", ("memento/workbench.parts.editor", tabs))
    connection.execute("INSERT INTO ItemTable VALUES (?, ?)", ("Anthropic.claude-code", plugin))
    connection.commit()
    connection.close()


def test_the_tab_index_says_which_window_still_holds_a_conversation_as_a_tab(tmp_path):
    storage = tmp_path / "Code" / "User" / "workspaceStorage"
    _state_db(storage / "a", uri="vscode-remote://wsl%2Bubuntu/home/dev/code/alpha", tabs=f'{{"id":"{SID[0]}"}}', plugin=f"{SID[0]} {SID[1]}")
    _state_db(storage / "b", uri="vscode-remote://wsl%2Bubuntu/home/dev/ws/multi-repo.code-workspace", workspace=True,
              tabs=f'["{SID[1]}"]', plugin=SID[2])
    _state_db(storage / "old", uri="file:///c%3A/code/gamma", tabs=f'["{SID[3]}"]')
    os.utime(storage / "old" / "state.vscdb", (NOW - 90 * DAY, NOW - 90 * DAY))
    for name in ("a", "b"):
        os.utime(storage / name / "state.vscdb", (NOW - 60, NOW - 60))
    (storage / "junk").mkdir()
    found = claude_session_jump.storage_sessions(appdata=tmp_path, now=NOW)
    assert found[SID[0]] == {"label": "alpha", "open": True, "stamp": NOW - 60}
    assert found[SID[1]]["label"] == "multi-repo" and found[SID[1]]["open"] is True, "标签页压过「只在插件状态里出现过」"
    assert found[SID[2]] == {"label": "multi-repo", "open": False, "stamp": NOW - 60}
    assert SID[3] not in found, "太久没动过的窗口不看"
    assert claude_session_jump.storage_sessions(appdata=tmp_path / "nowhere", now=NOW) == {}


# ───────────────────────── 页面脚本 ─────────────────────────

@pytest.fixture(scope="module")
def engine():
    js = QJSEngine()
    yield js
    del js


SESSIONS_DOM = """
document.documentElement.dataset = {};
location.pathname = '/report/sessions';
location.origin = 'http://127.0.0.1:1';
var handlers = {}, confirms = [], confirmAnswer = true;
var confirm = function (text) { confirms.push(text); return confirmAnswer; };
var localStore = {};
var localStorage = {getItem: function (k) { return k in localStore ? localStore[k] : null; }, setItem: function (k, v) { localStore[k] = String(v); }};
['board', 'chips', 'facets', 'search', 'rescan', 'next', 'theme'].forEach(function (id) {
  document.getElementById(id).addEventListener = function (type, fn) { handlers[id + ':' + type] = fn; };
});
// 假的「在画出来的行里找」：按 board 里的标记给出每一行，记下谁被滚到眼前、谁拿到了焦点（moved）
var moved = [];
document.getElementById('board').querySelectorAll = function (selector) {
  var html = document.getElementById('board').innerHTML, found = [], pattern = /data-key="([^"]+)"/g, hit;
  if (selector !== '[data-key]') return found;
  while ((hit = pattern.exec(html))) (function (key) {
    found.push({dataset: {key: key}, scrollIntoView: function (how) { moved.push({scroll: key, block: how && how.block}); },
      querySelector: function (inner) { return {focus: function () { moved.push({focus: key, on: inner}); }}; }});
  })(hit[1]);
  return found;
};
var dom = function () { var el = document.getElementById; return {title: el('title').textContent, counts: el('counts').textContent,
  next: {hidden: el('next').hidden, text: el('next').textContent, tip: el('next').title},
  board: el('board').innerHTML, chips: el('chips').innerHTML, facets: el('facets').innerHTML, empty: el('empty').textContent, emptyHidden: el('empty').hidden,
  status: el('status').textContent, statusClass: el('status').className, foot: el('foot').textContent,
  search: el('search').placeholder, rescan: el('rescan').textContent, lost: el('lost').hidden,
  theme: document.documentElement.dataset.theme, themeBtn: {text: el('theme').textContent, tip: el('theme').title}}; };
var click = function (where, op, key, extra) {
  var data = {op: op}, k;
  for (k in (extra || {})) data[k] = extra[k];
  handlers[where + ':click']({target: {closest: function (sel) {
    return sel === '[data-key]' ? (key ? {dataset: {key: key}} : null) : {disabled: false, dataset: data}; }}});
};
var search = function (text) { document.getElementById('search').value = text; handlers['search:input'](); };
var delays = [];
setTimeout = function (fn, ms) { if (_calmTimer(fn, ms)) return; timers.push(fn); delays.push(ms); };
"""

A, B, C, D = (f"{WSL}:{SID[i]}" for i in range(4))


def _report() -> dict:
    scanned = [_scanned(SID[0], 0.01, title="PROJ-12 fix the parser", prompt="why <b> fails?", reply="found it: <i> was unescaped"),
               _scanned(SID[1], 9, title="PROJ-12 follow up"),
               _scanned(SID[2], 30, title="old chat", cwd="/home/dev/code/beta"), _scanned(SID[3], 40, title="finished thing")]
    live = {(WSL, SID[0]): {"phase": "review", "since": NOW - 60}}
    decisions = {(WSL, SID[1]): {"state": "", "until": 0.0, "note": "rerun the tests", "at": NOW, "sig": ""},
                 (WSL, SID[3]): {"state": "done", "until": 0.0, "note": "", "at": NOW, "sig": ""}}
    rows = sb.build(scanned, now=NOW, live=live, decisions=decisions, tabs={SID[1]: {"label": "multi", "open": True}})["rows"]
    return sessions.page_data(rows, theme="dark", scan={"wsl": "ok"}, now=NOW)


def _payload(report: dict, revision: int = 1) -> str:
    return '{"status": 200, "data": ' + render.report_payload(report, revision=revision, page="sessions").decode("utf-8") + "}"


def _page(engine, responses: list[str], steps: str = "", before: str = "") -> dict:
    setup = SESSIONS_DOM + "location.hash = '#tok-1';\nresponses = [" + ",".join(responses) + "];\n" + before
    return _evaluate(engine, FAKE_DOM + FAKE_BROWSER + setup + render.bundle(render.SESSIONS_MODULES) + steps +
                     "\nreturn JSON.stringify({dom: dom(), confirms: confirms, delays: delays, stored: localStore, moved: moved, requests: requests.map(function (r) { return {path: r.path, "
                     "method: r.method, body: r.body ? JSON.parse(r.body) : undefined}; })});")


HANG = '{"hang": true}'


def test_the_board_paints_sections_rows_and_a_header(engine):
    out = _page(engine, [_payload(_report()), HANG])
    dom = out["dom"]
    assert [r["path"] for r in out["requests"]] == ["/api/report/sessions", "/api/report/sessions?after=1"]
    assert dom["title"] == "会话看板" and dom["counts"] == "共 4 个对话 · 等你 1 · 超过 7 天没动 2 · 编辑器里还存着 1 个标签页"
    assert dom["search"].startswith("搜标题") and dom["rescan"] == "重新扫描" and dom["emptyHidden"] is True and dom["lost"] is True
    board = dom["board"]
    assert board.index('data-section="attention"') < board.index('data-section="stale"') < board.index('data-section="done"')
    assert "▾ 等你" in board and "▾ 超过 7 天没动" in board and "▸ 完成" in board
    assert 'data-key="' + A + '"' in board and "PROJ-12 fix the parser" in board and "等你回复" in board
    assert "why &lt;b&gt; fails?" in board and "<b> fails" not in board, "提问原文一律转义"
    assert "<b>Claude：</b>found it: &lt;i&gt; was unescaped" in board, "Claude 最后说的那句跟在提问下面，同样转义"
    assert board.index("why &lt;b&gt; fails?") < board.index("found it:"), "先提问、后回答"
    assert "<b>下一步：</b>rerun the tests" in board and "标签页还在" in board and "这一栏全部标完成" in board
    assert "finished thing" not in board, "「完成」那一栏默认折着"
    assert 'data-topic="PROJ-12"' in dom["chips"] and "<i>2</i>" in dom["chips"], "出现两次的主题才上片"
    assert "对话的内容存在" in dom["foot"] and "扫的" in dom["foot"]


def test_buttons_post_the_triage_actions(engine):
    done = '{"status": 200, "data": {"op": "done", "state": "done", "n": 1}}'
    out = _page(engine, [_payload(_report()), HANG, done], f"\nclick('board', 'done', '{B}');")
    assert out["requests"][-1] == {"path": "/api/actions/session_board", "method": "POST", "body": {"op": "done", "keys": [B]}}
    assert out["dom"]["status"] == "已改 1 个" and out["dom"]["statusClass"] == "status ok"
    menu = _page(engine, [_payload(_report()), HANG], f"\nclick('board', 'park-menu', '{B}');")["dom"]["board"]
    assert 'data-op="park" data-days="3"' in menu and "下周" in menu
    parked = _page(engine, [_payload(_report()), HANG, done], f"\nclick('board', 'park-menu', '{B}'); click('board', 'park', '{B}', {{days: '7'}});")
    assert parked["requests"][-1]["body"] == {"op": "park", "keys": [B], "days": 7} and 'data-op="park"' not in parked["dom"]["board"]
    missing = '{"status": 200, "data": {"op": "jump", "state": "missing"}}'
    jump = _page(engine, [_payload(_report()), HANG, missing], f"\nclick('board', 'jump', '{C}');")
    assert jump["requests"][-1]["body"] == {"op": "jump", "key": C} and jump["dom"]["statusClass"] == "status bad"
    assert jump["dom"]["status"].startswith("不知道这个对话在哪个目录")
    rescan = _page(engine, [_payload(_report()), HANG, '{"status": 200, "data": {"op": "rescan", "state": "started"}}'],
                   "\nhandlers['rescan:click']();")
    assert rescan["requests"][-1]["body"] == {"op": "rescan"} and rescan["dom"]["status"] == "正在办…"
    lost = _page(engine, [_payload(_report()), HANG], f"\nclick('board', 'keep', '{B}');")
    assert lost["dom"]["statusClass"] == "status bad" and lost["requests"][-1]["body"] == {"op": "keep", "keys": [B]}


def _running_report(quiet_for: float = 300.0) -> dict:
    """一张有一行「在跑」的表：那个对话的记录已经静了 ``quiet_for`` 秒。"""
    rows = sb.build([_scanned(SID[4], quiet_for / DAY, title="long job"), _scanned(SID[2], 30, title="old chat")], now=NOW,
                    live={(WSL, SID[4]): {"phase": "working", "since": NOW - 3600}})["rows"]
    return sessions.page_data(rows, theme="dark", scan={"wsl": "ok"}, now=NOW)


def test_an_open_board_asks_again_when_a_running_row_is_due_to_count_as_quiet(engine):
    # 人不在的时候什么都不变：没有会话换阶段，页面也一直在前台。不自己要一份，停在弹窗上的那一行会一直留在「在跑」。
    report = _running_report()
    wait = report["recheck"]
    assert wait == int(sb.QUIET_WORKING_S - 300) + 2 and _report()["recheck"] == 0
    refreshed = '{"status": 200, "data": {"op": "refresh", "state": "refreshed"}}'
    due = _page(engine, [_payload(report), HANG, refreshed], "\ntimers[timers.length - 1]();")
    assert due["delays"] == [wait * 1000]
    assert due["requests"][-1] == {"path": "/api/actions/session_board", "method": "POST", "body": {"op": "refresh"}}
    assert due["dom"]["status"] == "", "自己要的那一份不在状态栏上说话"
    hidden = _page(engine, [_payload(report), HANG, refreshed], "\ndocument.visibilityState = 'hidden'; timers[timers.length - 1]();")
    assert len(hidden["requests"]) == 2, "藏着的标签页不要：回到前台时它本来就会要一份"
    newer = _page(engine, [_payload(report), _payload(_running_report(600.0), revision=2), HANG, refreshed], "\ntimers[0]();")
    assert newer["delays"] == [wait * 1000, (wait - 300) * 1000] and len(newer["requests"]) == 3, "来了新的一份：旧闹钟作废"
    assert _page(engine, [_payload(_report()), HANG])["delays"] == [], "没有在跑的行就不定闹钟"


def test_the_whole_stale_column_can_be_marked_done_after_a_confirm(engine):
    done = '{"status": 200, "data": {"op": "done", "state": "done", "n": 2}}'
    out = _page(engine, [_payload(_report()), HANG, done], "\nclick('board', 'all-done', '', {section: 'stale'});")
    assert out["confirms"] == ["把这 2 个对话都标成完成？对话记录不会删，随时能从「完成」那一栏拿回来。"]
    assert out["requests"][-1]["body"] == {"op": "done", "keys": [B, C]}
    refused = _page(engine, [_payload(_report()), HANG], "\nconfirmAnswer = false; click('board', 'all-done', '', {section: 'stale'});")
    assert len(refused["requests"]) == 2, "点了取消：什么都不发"
    narrowed = _page(engine, [_payload(_report()), HANG, done], "\nsearch('old chat'); click('board', 'all-done', '', {section: 'stale'});")
    assert narrowed["requests"][-1]["body"] == {"op": "done", "keys": [C]}, "只标筛出来的那些"


def test_filters_folding_and_the_detail_are_the_pages_own_view(engine):
    topic = _page(engine, [_payload(_report()), HANG], "\nclick('chips', 'topic', '', {topic: 'PROJ-12'});")["dom"]
    assert "PROJ-12 follow up" in topic["board"] and "old chat" not in topic["board"] and "全部主题" in topic["chips"]
    assert "1 / 2" in topic["board"], "栏头写着筛出来几条、一共几条"
    nothing = _page(engine, [_payload(_report()), HANG], "\nsearch('zzz');")["dom"]
    assert nothing["board"] == "" and nothing["emptyHidden"] is False and nothing["empty"] == "没有符合筛选的对话。"
    by_reply = _page(engine, [_payload(_report()), HANG], "\nsearch('unescaped');")["dom"]["board"]
    assert "PROJ-12 fix the parser" in by_reply and "old chat" not in by_reply, "搜索也看 Claude 最后说的那句"
    found_done = _page(engine, [_payload(_report()), HANG], "\nsearch('FINISHED');")["dom"]["board"]
    assert "finished thing" in found_done, "搜索时折着的栏也打开"
    unfolded = _page(engine, [_payload(_report()), HANG], "\nclick('board', 'fold', '', {section: 'done'});")["dom"]["board"]
    assert "finished thing" in unfolded and 'data-op="keep"' in unfolded
    opened = _page(engine, [_payload(_report()), HANG], f"\nclick('board', 'toggle', '{C}');")["dom"]["board"]
    assert "/home/dev/code/beta" in opened and f"claude --resume {SID[2]}" in opened and "记录文件" in opened and "3.0 MB" in opened
    assert 'data-op="copy"' in opened


def test_writing_a_next_step_survives_a_repaint_and_saves_on_enter(engine):
    saved = '{"status": 200, "data": {"op": "note", "state": "saved"}}'
    editing = _page(engine, [_payload(_report()), HANG], f"\nclick('board', 'note-edit', '{B}');")["dom"]["board"]
    assert 'id="note-in"' in editing and 'value="rerun the tests"' in editing and 'data-op="note-save"' in editing
    steps = (f"\nclick('board', 'note-edit', '{C}'); document.getElementById('note-in').value = 'ask <who> owns it'; search('old');"
             "\nvar midway = document.getElementById('board').innerHTML;"
             "\n_docListeners.keydown({key: 'Enter', target: {id: 'note-in'}, preventDefault: function () {}});")
    out = _page(engine, [_payload(_report()), HANG, saved], steps + "\ndocument.getElementById('status').dataset.midway = midway;")
    assert out["requests"][-1]["body"] == {"op": "note", "key": C, "text": "ask <who> owns it"}
    assert out["dom"]["status"] == "记下了" and 'id="note-in"' not in out["dom"]["board"]
    kept = _page(engine, [_payload(_report()), HANG], f"\nclick('board', 'note-edit', '{C}'); document.getElementById('note-in').value = 'half typed';"
                 " search('old');")["dom"]["board"]
    assert 'value="half typed"' in kept, "重画（筛选、服务推来新数据）不丢正在打的字"
    cancelled = _page(engine, [_payload(_report()), HANG], f"\nclick('board', 'note-edit', '{C}');"
                      "\n_docListeners.keydown({key: 'Escape', target: {id: 'note-in'}, preventDefault: function () {}});")
    assert 'id="note-in"' not in cancelled["dom"]["board"] and len(cancelled["requests"]) == 2


def test_a_repaint_leaves_the_focus_where_it_is_and_the_caret_where_it_was(engine):
    """开着「下一步」输入框时搜索、来新数据都会重画：只有正在这个框里打字才把焦点和光标还给它。"""
    watch = (f"\nvar note = document.getElementById('note-in'), carets = []; note.focus = function () {{ carets.push('focus'); }};"
             f"\nnote.setSelectionRange = function (from, to) {{ carets.push([from, to]); }}; click('board', 'note-edit', '{B}');")
    said = "\ndocument.getElementById('status').textContent = JSON.stringify(carets);"
    page = [_payload(_report()), HANG]
    opened = _page(engine, page, watch + said)["dom"]["status"]
    assert json.loads(opened) == ["focus", [15, 15]], "刚打开：光标在末尾"
    searching = _page(engine, page, watch + "\ncarets = []; document.activeElement = document.getElementById('search'); search('o');" + said)
    assert json.loads(searching["dom"]["status"]) == [] and 'id="note-in"' in searching["dom"]["board"], "人在搜索框里：不抢焦点"
    typing = _page(engine, page, watch + "\ncarets = []; note.value = 'rerun the tests'; note.selectionStart = 5; note.selectionEnd = 9;"
                   "\ndocument.activeElement = note; search('o');" + said)
    assert json.loads(typing["dom"]["status"]) == ["focus", [5, 9]]


def test_new_data_waits_for_an_unfinished_ime_word_in_the_next_step_box(engine):
    """拼音打到一半时重画，输入框换成新的，那个字就没了：等这个词上了屏再画。"""
    newer = _report()
    newer["sections"][0]["rows"][0]["title"] = "renamed meanwhile"
    steps = (f"\nclick('board', 'note-edit', '{B}'); var asked = [];"
             "\n_docListeners.compositionstart({target: {id: 'note-in'}});"
             "\nresponses.push(" + _payload(newer, 2) + "); responses.push({hang: true});\ntick();"
             "\nasked.push(document.getElementById('board').innerHTML.indexOf('renamed meanwhile') >= 0);"
             "\n_docListeners.compositionend({target: {id: 'note-in'}});"
             "\nasked.push(document.getElementById('board').innerHTML.indexOf('renamed meanwhile') >= 0);"
             "\ndocument.getElementById('status').textContent = JSON.stringify(asked);")
    out = _page(engine, [_payload(_report()), '{"status": 204}'], steps)
    assert json.loads(out["dom"]["status"]) == [False, True]


def test_a_row_says_how_long_ago_and_a_parked_one_says_until_when(engine):
    report = _report()
    row = report["sections"][1]["rows"][0]
    strings = json.loads(render.report_payload(report, page="sessions"))["strings"]
    seen = dt.datetime.strptime(row["seen"], "%Y-%m-%d %H:%M:%S")
    script = (render.bundle(render.SESSIONS_MODULES).split("(function () {\n  if (typeof document")[0] +
              f"\nvar S = {json.dumps(strings)}, row = {json.dumps(row)};"
              f"\nvar now = new Date({seen.year}, {seen.month - 1}, {seen.day}, {seen.hour}, {seen.minute}, {seen.second}).getTime() + 3 * 86400000 + 5000;"
              "\nvar parked = JSON.parse(JSON.stringify(row)); parked.state = 'parked'; parked.until = '12-31';"
              "\nreturn JSON.stringify({plain: rowHtml(row, S, {now: now}), parked: rowHtml(parked, S, {now: now}),"
              " topics: topTopics([{id: 'stale', rows: [{topic: 'a'}, {topic: 'b'}, {topic: 'b'}]}, {id: 'done', rows: [{topic: 'a'}]}], 5),"
              " match: [sessionMatches(row, 'FOLLOW', ''), sessionMatches(row, '', 'other'), sessionMatches(row, 'nope', '')]});")
    out = _evaluate(engine, script)
    assert '<span class="ago">3 天前</span>' in out["plain"] and '<span class="ago">到 12-31</span>' in out["parked"]
    assert 'data-op="keep"' in out["parked"] and 'data-op="done"' not in out["parked"]
    assert out["topics"] == [{"topic": "b", "count": 2}] and out["match"] == [True, False, False]


def test_the_shell_and_assets_are_served_and_every_string_exists_in_both_languages():
    shell = render.report_shell("sessions")
    assert '<script type="module" src="/sessions.js"></script>' in shell and 'id="board"' in shell and 'id="search"' in shell
    for name in render.SESSIONS_STYLES + render.SESSIONS_MODULES:
        assert render.asset(name)
    server_keys = (["sessions.title", "sessions.note"] + [f"sessions.section.{name}" for name in sb.SECTIONS]
                   + [f"sessions.hint.{name}" for name in sb.SECTIONS] + [f"sessions.park.d{days}" for days in sb.PARK_CHOICES]
                   + [f"sessions.state.{name}" for name in ("due", "done", "parked", "closed")] + ["menu.action.session_board"])
    for language in ("zh", "en"):
        table = i18n.table(language)
        assert [key for key in render.SESSIONS_KEYS if not str(table.get(f"panorama.ui.{key}") or "").strip()] == []
        assert [key for key in server_keys if not str(table.get(key) or "").strip()] == []
    i18n.set_language("en")
    data = _report()
    assert data["title"] == "Session board" and data["sections"][0]["title"] == "Waiting on you" and data["park"][0]["label"] == "Tomorrow"


def test_the_board_window_has_its_own_icon_for_the_taskbar():
    """Chrome / Edge 的 --app 窗口拿页面的图标当任务栏图标；没有图标时是一个地球，认不出是哪扇窗。"""
    from xml.etree import ElementTree

    shell = render.report_shell("sessions")
    assert '<link rel="icon" type="image/svg+xml" href="/sessions-icon.svg">' in shell
    assert render.ASSETS["sessions-icon.svg"] == "image/svg+xml"
    svg = ElementTree.fromstring(render.asset("sessions-icon.svg"))
    assert svg.tag == "{http://www.w3.org/2000/svg}svg" and svg.get("viewBox") == "0 0 32 32"
    assert "currentColor" not in render.asset("sessions-icon.svg").decode("utf-8"), "任务栏里没有字色，颜色要写死"
    assert "sessions-icon.svg" not in render.report_shell("report"), "别的页面不带看板的图标"


def test_hierarchy_and_colour_topics_wear_a_stable_tone_and_the_prompt_is_labelled(engine):
    report = _report()
    row = report["sections"][0]["rows"][0]
    strings = json.loads(render.report_payload(report, page="sessions"))["strings"]
    script = (render.bundle(render.SESSIONS_MODULES).split("(function () {\n  if (typeof document")[0] +
              f"\nvar S = {json.dumps(strings)}, row = {json.dumps(row)};"
              "\nvar names = ['PROJ-12', 'BigFatFish', 'alice', 'oncall', 'api-core', 'gateway', 'license', 'probe'];"
              "\nreturn JSON.stringify({html: rowHtml(row, S, {now: 0}), tone: topicTone(row.topic), again: topicTone(row.topic),"
              " tones: names.map(topicTone), blank: topicTone('')});")
    out = _evaluate(engine, script)
    assert out["tone"] == out["again"] and all(0 <= tone < 8 for tone in out["tones"]) and len(set(out["tones"])) >= 4, "同一主题同一个色，八个色铺得开"
    assert f'class="chip topic tone-{out["tone"]}"' in out["html"], "行里的主题片带色"
    assert '<div class="say"><b>你：</b>' in out["html"], "提问带「你：」，和「Claude：」那行分得开"
    board = _page(engine, [_payload(_report()), HANG])["dom"]
    assert f'class="chip topic tone-{out["tone"]}"' in board["chips"], "顶上那排片和行里同一个主题同一个色"
    with open(os.path.join(os.path.dirname(sessions.__file__), "page", "sessions.css"), encoding="utf-8") as handle:
        css = handle.read()
    assert [n for n in range(8) if f".tone-{n}" not in css] == [], "八个主题色都有样式"
    assert [name for name in sb.SECTIONS if f".sec-{name}" not in css] == [], "每一栏都有自己的颜色"


def test_icons_tiles_and_code_source_wsl_tab_and_phase_wear_icons_and_paths_read_as_code(engine):
    desk = sessions.row_dict(sb.build([_scanned(SID[4], 1, agent=sb.LOCAL_AGENT, entry="claude-desktop")],
                                      now=NOW)["rows"][0])
    assert desk["host"] == "desktop" and desk["host_text"] == "Claude 桌面版" and desk["side"] == "win"
    report = _report()
    row = report["sections"][0]["rows"][0]
    assert row["host"] == "vscode" and row["host_text"] == "VS Code 插件" and row["side"] == "wsl", "来源和 WSL 分开给，页面各配各的图标"
    row["tab"] = "open"
    strings = json.loads(render.report_payload(report, page="sessions"))["strings"]
    script = (render.bundle(render.SESSIONS_MODULES).split("(function () {\n  if (typeof document")[0] +
              f"\nvar S = {json.dumps(strings)}, row = {json.dumps(row)};"
              "\nvar resting = JSON.parse(JSON.stringify(row)); resting.phase = 'resting';"
              "\nvar waiting = JSON.parse(JSON.stringify(row)); waiting.phase = 'waiting';"
              "\nvar done = JSON.parse(JSON.stringify(row)); done.state = 'done'; done.phase = '';"
              "\nreturn JSON.stringify({html: rowHtml(row, S, {now: 0}), open: rowHtml(row, S, {now: 0, open: true}),"
              " resting: rowHtml(resting, S, {now: 0}), waiting: rowHtml(waiting, S, {now: 0}), done: rowHtml(done, S, {now: 0})});")
    out = _evaluate(engine, script)
    html = out["html"]
    assert 'ic-shield' in html and 'ic-check' in out["done"], "阶段带图标，状态（完成 / 搁置）优先"
    assert 'ic-sleep' in out["resting"] and 'ic-ask' in out["waiting"], "休息中是睡觉的 Zz，等你回复是问号"
    assert '<span class="src h-vscode">' in html and 'ic-vscode' in html and "VS Code 插件</span>" in html, "来源：图标 + 名字"
    assert 'class="wsl"' in html and 'ic-wsl' in html and 'ic-tab' in html, "WSL、标签页还在各带图标"
    assert '<div class="tile ask">' in html and '<div class="tile reply">' in html and "<b>Claude：</b>found it" in html, "提问和 Claude 那段各在一块磁贴里"
    opened = out["open"]
    for value in ("/home/dev/code/alpha", f"claude --resume {SID[0]}", "main"):
        assert f"<code>{value}</code>" in opened, f"路径 / 命令 / 分支用代码格式：{value}"
    assert "<code>why &lt;b&gt; fails?</code>" not in opened and "<dd>why &lt;b&gt; fails?" in opened, "提问是话，不用代码格式"
    for icon in ("ic-folder", "ic-branch", "ic-file", "ic-terminal", "ic-user"):
        assert icon in opened, f"详情每一项带图标：{icon}"
    with open(os.path.join(os.path.dirname(sessions.__file__), "page", "sessions.css"), encoding="utf-8") as handle:
        css = handle.read()
    assert ".tile" in css and ".ic{" in css


def _mixed_report() -> dict:
    """来源、系统、阶段、标签页各不相同的五个对话：一个桌面版、两个 WSL 里的 VS Code、一个 WSL 终端、一个本机 VS Code。"""
    scanned = [_scanned(SID[0], 0.01, agent=sb.LOCAL_AGENT, entry="claude-desktop", title="desk work", cwd="C:\\code\\a"),
               _scanned(SID[1], 0.02, title="vsc one"), _scanned(SID[2], 2, title="vsc two"),
               _scanned(SID[3], 3, title="shell job", entry="cli"),
               _scanned(SID[4], 4, agent=sb.LOCAL_AGENT, title="win vsc", cwd="C:\\code\\b")]
    live = {(sb.LOCAL_AGENT, SID[0]): {"phase": "resting", "since": NOW - 60}, (WSL, SID[1]): {"phase": "working", "since": NOW - 60}}
    rows = sb.build(scanned, now=NOW, live=live, tabs={SID[1]: {"label": "w", "open": True}, SID[4]: {"label": "w", "open": True}})["rows"]
    return sessions.page_data(rows, theme="dark", scan={"wsl": "ok"}, now=NOW)


def _facet(facets: str, group: str, value: str) -> str:
    match = re.search(r'<button class="chip f[^"]*"[^>]*data-facet="%s" data-value="%s"[^>]*>(.*?)</button>' % (group, value), facets)
    return match.group(0) if match else ""


def test_the_filter_bar_narrows_by_source_system_state_and_tab_and_remembers_the_choice(engine):
    def topic_count(chips):
        found = re.search(r'data-topic="w">w<i>(\d+)</i>', chips)
        return int(found.group(1)) if found else 0

    out = _page(engine, [_payload(_mixed_report()), HANG])["dom"]
    facets = out["facets"]
    for label in ("来源", "系统", "状态", "标签页"):
        assert f'<span class="fl">{label}</span>' in facets, f"四组筛选都在：{label}"
    assert "VS Code 插件<i>3</i>" in _facet(facets, "host", "vscode") and "Claude 桌面版<i>1</i>" in _facet(facets, "host", "desktop")
    assert "<i>1</i>" in _facet(facets, "host", "terminal"), "WSL 终端和本机终端算一种来源"
    assert "WSL<i>3</i>" in _facet(facets, "side", "wsl") and "Windows<i>2</i>" in _facet(facets, "side", "win")
    assert "休息中<i>1</i>" in _facet(facets, "phase", "rest") and "在干活<i>1</i>" in _facet(facets, "phase", "run")
    assert "没开着<i>3</i>" in _facet(facets, "phase", "off") and _facet(facets, "phase", "wait") == "", "没有的选项不画"
    assert "还在<i>2</i>" in _facet(facets, "tab", "open") and "不在<i>3</i>" in _facet(facets, "tab", "closed")
    assert "ic-vscode" in _facet(facets, "host", "vscode") and "ic-wsl" in _facet(facets, "side", "wsl") and "ic-sleep" in _facet(facets, "phase", "rest")
    assert 'data-op="facet-clear"' not in facets, "没选东西时没有「清除」"

    one = _page(engine, [_payload(_mixed_report()), HANG], "\nclick('facets', 'facet', '', {facet: 'host', value: 'vscode'});")
    board, facets = one["dom"]["board"], one["dom"]["facets"]
    assert "vsc one" in board and "win vsc" in board and "desk work" not in board and "shell job" not in board
    assert 'aria-pressed="true"' in _facet(facets, "host", "vscode") and 'data-op="facet-clear"' in facets
    assert "WSL<i>2</i>" in _facet(facets, "side", "wsl"), "别的组的数字按已选的筛过"
    assert "zero" in _facet(facets, "phase", "rest") and "zero" not in _facet(facets, "phase", "run"), "点了会一个不剩的选项淡下去"
    assert "Claude 桌面版<i>1</i>" in _facet(facets, "host", "desktop"), "同一组的数字不受本组影响：再点就是「或」"
    assert json.loads(one["stored"]["sessions-facets"]) == {"host": ["vscode"]}, "选了什么记在本机，重开页面还在"
    wsl_only = _page(engine, [_payload(_mixed_report()), HANG], "\nclick('facets', 'facet', '', {facet: 'side', value: 'wsl'});")["dom"]["chips"]
    assert topic_count(_page(engine, [_payload(_mixed_report()), HANG])["dom"]["chips"]) == 2 and topic_count(wsl_only) == 0, \
        "主题片也只数筛出来的那些（剩一个就不上片）"

    either = _page(engine, [_payload(_mixed_report()), HANG], "\nclick('facets', 'facet', '', {facet: 'host', value: 'vscode'});"
                   "\nclick('facets', 'facet', '', {facet: 'host', value: 'desktop'});")["dom"]["board"]
    assert "desk work" in either and "vsc two" in either and "shell job" not in either, "同一组里是「或」"
    both = _page(engine, [_payload(_mixed_report()), HANG], "\nclick('facets', 'facet', '', {facet: 'host', value: 'vscode'});"
                 "\nclick('facets', 'facet', '', {facet: 'tab', value: 'open'});")["dom"]["board"]
    assert "vsc one" in both and "win vsc" in both and "vsc two" not in both, "组和组之间是「且」"
    off = _page(engine, [_payload(_mixed_report()), HANG], "\nclick('facets', 'facet', '', {facet: 'host', value: 'vscode'});"
                "\nclick('facets', 'facet', '', {facet: 'host', value: 'vscode'});")
    assert "desk work" in off["dom"]["board"] and json.loads(off["stored"]["sessions-facets"]) == {}, "再点一次取消"
    cleared = _page(engine, [_payload(_mixed_report()), HANG], "\nclick('facets', 'facet', '', {facet: 'side', value: 'wsl'});"
                    "\nclick('facets', 'facet-clear', '');")["dom"]
    assert "desk work" in cleared["board"] and 'aria-pressed="true"' not in cleared["facets"]

    remembered = _page(engine, [_payload(_mixed_report()), HANG], before="localStore['sessions-facets'] = JSON.stringify({phase: ['rest']});\n")["dom"]
    assert "desk work" in remembered["board"] and "vsc one" not in remembered["board"], "重开页面按上次选的筛"
    broken = _page(engine, [_payload(_mixed_report()), HANG], before="localStore['sessions-facets'] = '{nope';\n")["dom"]
    assert "vsc one" in broken["board"] and "desk work" in broken["board"], "存的东西坏了就当没选"


def test_a_filter_with_only_one_kind_present_is_not_offered_and_the_folded_columns_stay_folded(engine):
    out = _page(engine, [_payload(_report()), HANG])["dom"]
    assert 'data-facet="host"' not in out["facets"] and 'data-facet="side"' not in out["facets"], "只有一种来源 / 系统：这组不画"
    assert 'data-facet="tab"' in out["facets"]
    picked = _page(engine, [_payload(_report()), HANG], "\nclick('facets', 'facet', '', {facet: 'tab', value: 'closed'});")["dom"]["board"]
    assert "old chat" in picked and "PROJ-12 follow up" not in picked
    assert "finished thing" not in picked and "▸ 完成" in picked, "筛选是常开的看法：折着的栏照样折着，只在栏头写筛出几条"


def test_the_vs_code_source_wears_its_own_blue_and_logo():
    with open(os.path.join(os.path.dirname(sessions.__file__), "page", "sessions.css"), encoding="utf-8") as handle:
        css = handle.read()
    assert "--vscode:#007acc" in css.lower() and ".src.h-vscode{" in css and ".ic-vscode{fill:currentColor;stroke:none" in css


def test_windows_wsl_and_the_desktop_app_wear_their_own_colours_and_marks(engine):
    report = _mixed_report()
    strings = json.loads(render.report_payload(report, page="sessions"))["strings"]
    rows = [row for section in report["sections"] for row in section["rows"]]
    desk = next(row for row in rows if row["host"] == "desktop")
    wsl = next(row for row in rows if row["side"] == "wsl")
    script = (render.bundle(render.SESSIONS_MODULES).split("(function () {\n  if (typeof document")[0] +
              f"\nvar S = {json.dumps(strings)}, desk = {json.dumps(desk)}, wsl = {json.dumps(wsl)};"
              "\nreturn JSON.stringify({desk: rowHtml(desk, S, {now: 0}), wsl: rowHtml(wsl, S, {now: 0}),"
              " facets: facetsHtml([{id: 'recent', rows: [desk, wsl]}], S, '', '', {})});")
    out = _evaluate(engine, script)
    assert 'class="ic ic-wsl"' in out["wsl"] and 'class="bd"' in out["wsl"] and 'class="rg"' in out["wsl"], "WSL：Ubuntu 的橙底圆环"
    assert "ic-desktop" in out["desk"] and "ic-windows" in out["facets"]
    with open(os.path.join(os.path.dirname(sessions.__file__), "page", "sessions.css"), encoding="utf-8") as handle:
        css = handle.read()
    assert "--ubuntu:#e95420" in css and "--win:" in css
    assert ".ic-windows{fill:currentColor;stroke:none;color:var(--win)}" in css, "Windows：Win11 的四块蓝"
    assert ".ic-wsl .bd{fill:var(--ubuntu)}" in css and ".ic-desktop{color:var(--claude)}" in css, "Claude 桌面版：Claude 的橙色星芒"
    for chip, colour in (("f-side-win", "--win"), ("f-side-wsl", "--ubuntu"), ("f-host-desktop", "--claude")):
        assert f".chip.{chip}.on{{background:var({colour});color:#fff}}" in css, f"选中的筛选片是各自的颜色：{chip}"


def test_a_quiet_working_row_is_counted_under_waiting_in_the_filter_bar_like_the_section_it_sits_in(engine):
    scanned = [_scanned(SID[0], 0.5, title="stuck on a dialog"), _scanned(SID[1], 0.5, title="busy")]
    scanner = sessions.BoardScanner(local=list, wsl=lambda: scanned, tabs=dict)
    live = {(WSL, SID[0]): {"phase": "working", "since": NOW - 0.6 * DAY}, (WSL, SID[1]): {"phase": "working", "since": NOW - 30}}
    report = sessions.provider(scanner, _context(live=live), _on_gui, now=lambda: NOW)()
    facets = _page(engine, [_payload(report), HANG])["dom"]["facets"]
    assert "等你<i>1</i>" in _facet(facets, "phase", "wait"), "在「等你」那栏的行，筛选里也算等你"
    assert "在干活<i>1</i>" in _facet(facets, "phase", "run"), "真在干活的那一个还是在干活"
    narrowed = _page(engine, [_payload(report), HANG], "\nclick('facets', 'facet', '', {facet: 'phase', value: 'wait'});")["dom"]["board"]
    assert "stuck on a dialog" in narrowed and "busy" not in narrowed


# ───────────────────────── 等你的行在流动、等得最久的是「下一个」 ─────────────────────────

STUCK, ASKED, APPROVE, DUE, BUSY, OLD = f"{WSL}:{SID[0]}", f"{WSL}:{SID[1]}", f"{WIN}:{SID[2]}", f"{WSL}:{SID[3]}", f"{WSL}:{SID[4]}", f"{WSL}:{SID[5]}"


def _waiting_report() -> dict:
    """「等你」那一栏四行：没动静的（等得最久）、等回复的、等批准的（刚开始等）、搁置到期的；另有一行在跑、一行早就没动。"""
    scanned = [_scanned(SID[0], (sb.QUIET_WORKING_S + 600) / DAY, title="stuck on a dialog"), _scanned(SID[1], 1, title="asked a question"),
               _scanned(SID[2], 1, agent=WIN, cwd="C:\\code\\beta", entry="cli", title="wants approval"),
               _scanned(SID[3], 9, title="snooze came due"), _scanned(SID[4], 1, title="busy"), _scanned(SID[5], 30, title="old chat")]
    live = {(WSL, SID[0]): {"phase": "working", "since": NOW - 3 * 3600}, (WSL, SID[1]): {"phase": "review", "since": NOW - 300},
            (WIN, SID[2]): {"phase": "waiting", "since": NOW - 60}, (WSL, SID[4]): {"phase": "working", "since": NOW - 5}}
    decisions = {(WSL, SID[3]): {"state": "parked", "until": NOW - 3600, "note": "", "at": NOW - 5 * DAY, "sig": ""}}
    rows = sb.build(scanned, now=NOW, live=live, decisions=decisions)["rows"]
    return sessions.page_data(rows, theme="dark", scan={"wsl": "ok"}, now=NOW)


def _row_classes(board: str) -> dict:
    return {key: classes.split() for classes, key in re.findall(r'<div class="(row[^"]*)" data-key="([^"]+)"', board)}


def test_the_page_data_says_which_rows_hold_a_claude_up_and_in_what_order():
    report = _waiting_report()
    assert [section["id"] for section in report["sections"]] == ["attention", "working", "stale"]
    ranks = {row["key"]: row["wait"] for section in report["sections"] for row in section["rows"]}
    assert ranks == {STUCK: 1, ASKED: 2, APPROVE: 3, DUE: 0, BUSY: 0, OLD: 0}, "名次是服务排的：1 = 等得最久，0 = 没有 Claude 停着等"


def test_waiting_cards_flow_and_only_the_longest_waiting_one_is_next(engine):
    out = _page(engine, [_payload(_waiting_report()), HANG])["dom"]
    classes = _row_classes(out["board"])
    assert [key for key, names in classes.items() if "flow" in names] == [APPROVE, ASKED, STUCK], "等批准、等回复、没动静的都在流动；栏里照旧新的在前"
    assert "flow" not in classes[DUE] and "st-due" in classes[DUE], "搁置到期的没有 Claude 停着等：只有原来的色条"
    assert "flow" not in classes[BUSY] and "flow" not in classes[OLD]
    assert [key for key, names in classes.items() if "run" in names] == [BUSY], "在跑的行有自己的效果；没动静的那行算等你，不算在跑"
    assert [key for key, names in classes.items() if "next" in names] == [STUCK], "「下一个」只有一行：等得最久的"
    assert out["board"].count('<span class="nx">下一个</span>') == 1 and out["board"].count('class="nx"') == 1
    assert out["board"].index('<span class="nx">') < out["board"].index("stuck on a dialog"), "记号在那一行的标题前面"
    assert out["next"] == {"hidden": False, "text": "下一个 ↓", "tip": "等你最久的那个对话：点一下滚到它那一行"}

    narrowed = _page(engine, [_payload(_waiting_report()), HANG], "\nsearch('approval');")["dom"]
    assert [key for key, names in _row_classes(narrowed["board"]).items() if "next" in names] == [APPROVE], "筛掉了等得最久的：轮到筛出来的里面排最前的"
    assert narrowed["next"]["hidden"] is False
    none_shown = _page(engine, [_payload(_waiting_report()), HANG], "\nsearch('old chat');")["dom"]
    assert none_shown["next"]["hidden"] is True and 'class="nx"' not in none_shown["board"], "筛出来的里面没有在等的：顶上那个钮收起来"
    quiet = _page(engine, [_payload(_running_report()), HANG])["dom"]
    assert quiet["next"]["hidden"] is True and " flow" not in quiet["board"] and 'class="nx"' not in quiet["board"], "没有人在等：没有哪一行在呼吸"


def test_a_row_only_wears_the_next_mark_when_the_page_says_so(engine):
    report = _waiting_report()
    row = next(row for row in report["sections"][0]["rows"] if row["key"] == STUCK)
    assert row["wait"] == 1 and row["phase"] == "stalled"
    strings = json.loads(render.report_payload(report, page="sessions"))["strings"]
    script = (render.bundle(render.SESSIONS_MODULES).split("(function () {\n  if (typeof document")[0] +
              f"\nvar S = {json.dumps(strings)}, row = {json.dumps(row)}, sections = {json.dumps(report['sections'])};"
              "\nvar calm = JSON.parse(JSON.stringify(row)); calm.wait = 0;"
              "\nvar busy = JSON.parse(JSON.stringify(calm)); busy.phase = 'working';"
              "\nvar shelved = JSON.parse(JSON.stringify(busy)); shelved.state = 'parked';"
              "\nreturn JSON.stringify({next: rowHtml(row, S, {now: 0, next: true}), flow: rowHtml(row, S, {now: 0}), calm: rowHtml(calm, S, {now: 0}),"
              " busy: rowHtml(busy, S, {now: 0}), shelved: rowHtml(shelved, S, {now: 0}),"
              " first: nextKey(sections), filtered: nextKey(sections, function (r) { return r.side === 'win'; }),"
              " nobody: nextKey(sections, function () { return false; }), empty: nextKey([]), missing: nextKey(undefined)});")
    out = _evaluate(engine, script)
    assert 'class="row ph-stalled flow next"' in out["next"] and '<span class="nx">下一个</span>' in out["next"]
    assert 'class="row ph-stalled flow"' in out["flow"] and 'class="nx"' not in out["flow"], "流动看这一行自己，「下一个」看页面给的"
    layers = '<i class="fx fx-edge" aria-hidden="true"></i><i class="fx fx-fill" aria-hidden="true"></i>'
    assert out["flow"].count(layers) == 1 and out["next"].count(layers) == 1 and out["flow"].count('class="fx ') == 2, "呼吸的两层是行里两个空元素"
    assert 'class="row ph-stalled"' in out["calm"] and 'class="fx' not in out["calm"], "没有效果的行不多带元素"
    edges = "".join(f'<i class="fx fx-{side}" aria-hidden="true"></i>' for side in ("top", "right", "bottom"))
    assert 'class="row ph-working run"' in out["busy"] and out["busy"].count(edges) == 1 and out["busy"].count('class="fx ') == 3, \
        "在跑的行：上、右、下三条边各一个空元素（左边是原来的色条）"
    assert " run" not in out["shelved"] and 'class="fx' not in out["shelved"], "搁置了的不亮：用户说过现在不管它"
    assert out["first"] == STUCK and out["filtered"] == APPROVE and out["nobody"] == "" and out["empty"] == "" and out["missing"] == ""
    i18n.set_language("en")
    english = json.loads(render.report_payload(_waiting_report(), page="sessions"))["strings"]
    assert english["sessions_next"] == "Next" and english["sessions_next_go"] == "Next ↓" and english["sessions_next_tip"].startswith("The conversation")


def test_the_next_control_scrolls_to_the_card_and_focuses_its_open_button_only_when_clicked(engine):
    jump = '[data-op="jump"]'
    refreshed = _page(engine, [_payload(_waiting_report()), _payload(_waiting_report(), revision=2), HANG], "\nsearch('a'); search('');")
    assert len(refreshed["requests"]) == 3 and refreshed["moved"] == [], "来了新数据、换了筛选都重画，但不替人滚屏、不抢焦点"
    clicked = _page(engine, [_payload(_waiting_report()), HANG], "\nhandlers['next:click']();")
    assert clicked["moved"] == [{"scroll": STUCK, "block": "center"}, {"focus": STUCK, "on": jump}], "点了才滚过去，焦点落在那一行的「打开」上"
    assert len(clicked["requests"]) == 2, "只是带路：不发请求"
    folded = _page(engine, [_payload(_waiting_report()), HANG], "\nclick('board', 'fold', '', {section: 'attention'});"
                   "\nvar gone = document.getElementById('board').innerHTML.indexOf('stuck on a dialog') < 0;"
                   "\nif (gone) handlers['next:click']();")
    assert "stuck on a dialog" in folded["dom"]["board"] and "▾ 等你" in folded["dom"]["board"], "那一栏折着：先打开"
    assert folded["moved"] == [{"scroll": STUCK, "block": "center"}, {"focus": STUCK, "on": jump}]
    narrowed = _page(engine, [_payload(_waiting_report()), HANG], "\nsearch('approval'); handlers['next:click']();")
    assert narrowed["moved"][0] == {"scroll": APPROVE, "block": "center"}, "带去的是页面上标着「下一个」的那一行"
    nobody = _page(engine, [_payload(_running_report()), HANG], "\nhandlers['next:click']();")
    assert nobody["moved"] == []


def _css_block(css: str, opener: str) -> str:
    """``opener``（以 ``{`` 结尾）开头的那一块里的内容，按括号配对取。"""
    start = css.index(opener) + len(opener)
    depth, at = 1, start
    while depth:
        depth += {"{": 1, "}": -1}.get(css[at], 0)
        at += 1
    return css[start:at - 1]


def test_the_effects_only_move_compositor_properties_shift_no_layout_and_stand_still_for_reduced_motion():
    with open(os.path.join(os.path.dirname(sessions.__file__), "page", "sessions.css"), encoding="utf-8") as handle:
        css = handle.read()
    frames = {name: _css_block(css, f"@keyframes {name}{{") for name in re.findall(r"@keyframes ([\w-]+)\{", css)}
    assert len(frames) >= 3, "呼吸的两层和边框上的流动各有自己的动画"
    for name, body in frames.items():
        assert set(re.findall(r"([a-z-]+):", body)) <= {"transform", "opacity"}, f"{name} 只动合成器上的属性：不重排、不重画"
    used = set(re.findall(r"animation:([\w-]+) ", css))
    assert used == set(frames), "每个动画都有人用，用到的都有定义"
    running = re.findall(r"animation:([\w-]+ [^;}]*)", css)
    assert len(running) == 8 and all(" infinite" in value for value in running), "一直在动，不是闪一下就停"
    assert all(" var(--sync,0s)" in value for value in running), \
        "每个动画都从「这一拍走到哪了」接着走（写在简写里：单写 animation-delay 会被后面的简写盖回 0）"
    assert not any("steps(" in value for value in running), "连续地动：限成每秒 30 步，在真屏幕上看得出一格一格"
    periods = [float(seconds) for seconds in re.findall(r"animation:[\w-]+ ([\d.]+)s ", css)]
    assert len(periods) == 8 and all((12 / seconds).is_integer() for seconds in periods), "周期都整除 12 秒（sessions.js 的 FLOW_BEAT_MS）：重画接得上拍"
    flow, both = _css_block(css, ".row.flow{"), _css_block(css, ".fx{")
    assert "position:absolute" in both and "pointer-events:none" in both, "效果是盖在行上的空元素：不占位置、不挡点击"
    assert not re.search(r"::(?:before|after)[^{}]*\{[^}]*animation:[\w-]+ ", css), \
        "动画不放在伪元素上：Chrome 会为它每秒在主线程重算十几次样式（实测），真元素不会"
    for rule in (flow, _css_block(css, ".row.flow.next{"), _css_block(css, ".row.flow,.row.run{")):
        assert not re.search(r"(?:^|;)(?:padding|margin|border(?:-\w+)?-width|border|width|height|font[\w-]*):", rule), "不改行的尺寸：不挪版面"
    assert "var(--warn)" in flow and "var(--next)" in _css_block(css, ".row.flow.next{"), "两种颜色：等你是琥珀，「下一个」是另一个色"
    assert ".nx{" in css and ".next-go{" in css
    speeds = dict(re.findall(r"((?:\.next )?\.fx-edge)\{[^}]*animation:[\w-]+ ([\d.]+)s", css))
    assert float(speeds[".next .fx-edge"]) < float(speeds[".fx-edge"]), "「下一个」的节奏更快"

    lines = _css_block(css, ".fx-top,.fx-bottom{"), _css_block(css, ".fx-right{")
    assert "height:2px" in lines[0] and "width:2px" in lines[1] and all("var(--run)" in line for line in lines), \
        "在跑的行只在边框上流动：三条 2 px 的淡绿线，行的底色不变"
    assert css.count(".row.run") == 1 and "background" not in _css_block(css, ".row.flow,.row.run{"), "在跑的行没有自己的底色"

    star, title = _css_block(css, "\n.star{"), _css_block(css.replace("\r\n", "\n"), "\n.name{")
    assert int(re.search(r"font-size:(\d+)px", star).group(1)) > int(re.search(r"font-size:(\d+)px", title).group(1)) >= 17, \
        "收藏的星比标题的字还大：原来 15 px，夹在标题前看不见"
    assert "animation:star-twinkle " in star and "display:inline-block" in star and "text-shadow:" in star, \
        "星在闪（行内元素要成块才转得动、放得大），外面一圈光是静态的：动画停了也还亮着"
    gold = _css_block(css, ".row.fav:not(.st-done):not(.st-parked) .name{")
    assert "background-clip:text" in gold and "var(--star)" in gold and "var(--star-hi)" in gold and "color:transparent" in gold, \
        "收藏的对话标题是金色的渐变字；标了完成 / 搁置的不上色（那两栏的标题本来就是淡的）"
    assert css.count("--star-hi:") == 2, "深色、浅色各有一份高光色"

    still = _css_block(css, "@media (prefers-reduced-motion:reduce){")
    outside = css.replace(still, "")
    moving = {selector.strip() for selectors in re.findall(r"([^{}/]+)\{[^{}]*animation:[\w-]+ ", outside) for selector in selectors.split(",")}
    stopped = {selector.strip() for selector in re.search(r"([^{}]+)\{animation:none\}", still).group(1).split(",")}
    assert ".star" in moving, "收藏的星也在动：同样要能停"
    assert len(moving) == 8 and moving <= stopped, \
        "不要动效的人：每条带动画的规则都按原样的选择器点名停掉（只写 .fx-edge 的话，更具体的 .next .fx-edge 还在动）"
    assert "inset 0 0 0 2px var(--next)" in _css_block(outside, ".next .fx-edge{"), "「下一个」的框是静态样式：动画停了它还在"
    assert "var(--warn)" in _css_block(outside, ".row.flow{") and "var(--next)" in _css_block(outside, ".row.flow.next{"), \
        "停下来以后两种还分得开：底色和色条是静态样式，不在动画里"


def test_the_board_has_its_own_light_dark_switch_that_sticks_on_this_machine(engine):
    tip = "只换这张看板的明暗，记在这台机器上；肥鱼别的窗口不变"
    follows = _page(engine, [_payload(_report()), HANG])
    assert follows["dom"]["theme"] == "dark" and "sessions-theme" not in follows["stored"], "没点过：跟肥鱼「外观」里的主题"
    assert follows["dom"]["themeBtn"] == {"text": "浅色", "tip": tip}, "钮上写的是点了会换成什么"
    bright = _page(engine, [_payload(dict(_report(), theme="light")), HANG])["dom"]
    assert bright["theme"] == "light" and bright["themeBtn"]["text"] == "深色"

    clicked = _page(engine, [_payload(_report()), HANG], "\nhandlers['theme:click']();")
    assert clicked["dom"]["theme"] == "light" and clicked["dom"]["themeBtn"]["text"] == "深色"
    assert clicked["stored"]["sessions-theme"] == "light" and len(clicked["requests"]) == 2, "记在本机，不发请求：这不是肥鱼的设置"
    back = _page(engine, [_payload(_report()), HANG], "\nhandlers['theme:click'](); handlers['theme:click']();")
    assert back["dom"]["theme"] == "dark" and back["stored"]["sessions-theme"] == "dark"

    kept = _page(engine, [_payload(dict(_report(), theme="light")), HANG], before="localStore['sessions-theme'] = 'dark';")
    assert kept["dom"]["theme"] == "dark" and kept["dom"]["themeBtn"]["text"] == "浅色", "点过的算数：重开页面、来新数据都不被肥鱼的主题盖回去"
    early = _page(engine, [HANG], before="localStore['sessions-theme'] = 'light';")
    assert early["dom"]["theme"] == "light", "数据还没到就先按记着的上色：不先闪一下别的颜色"
    odd = _page(engine, [_payload(_report()), HANG], before="localStore['sessions-theme'] = 'blue';")
    assert odd["dom"]["theme"] == "dark", "记着的不是深色 / 浅色：当没记过"


def test_the_shell_has_the_theme_switch_and_its_words_exist_in_both_languages():
    assert re.search(r'<button class="[^"]*btn[^"]*" id="theme"></button>', render.report_shell("sessions"))
    for key in ("sessions_theme_dark", "sessions_theme_light", "sessions_theme_tip"):
        assert key in render.SESSIONS_KEYS
    i18n.set_language("en")
    english = json.loads(render.report_payload(_report(), page="sessions"))["strings"]
    assert english["sessions_theme_dark"] == "Dark" and english["sessions_theme_light"] == "Light" and english["sessions_theme_tip"].startswith("Only this board")


def test_the_shell_has_the_next_control_and_its_words_exist_in_both_languages():
    shell = render.report_shell("sessions")
    assert re.search(r'<button class="[^"]*next-go[^"]*" id="next" hidden></button>', shell), "顶上那个钮：没数据时藏着"
    for key in ("sessions_next", "sessions_next_go", "sessions_next_tip"):
        assert key in render.SESSIONS_KEYS
        assert all(str(i18n.table(language).get(f"panorama.ui.{key}") or "").strip() for language in ("zh", "en"))


# ───────────────────────── 别家客户端：图标、谁说的 ─────────────────────────

def test_other_clients_use_their_own_icon_and_name(engine):
    key, icon = ("antigravity", SID[5]), "data:image/png;base64,QUJD"
    scanned = [{**_scanned(SID[5], 0.01, agent="antigravity", title="t", reply="done", entry="antigravity"), "distro": ""}]
    rows = sb.build(scanned, now=NOW)["rows"]
    def board(icons):  # noqa: E306
        report = sessions.page_data(rows, theme="dark", scan={"wsl": "off"}, now=NOW, icons=icons)
        return _page(engine, [_payload(report), HANG])["dom"]["board"]
    shown = board({"antigravity": icon, "gemini": ""})
    assert sb.key_text(key) in shown and shown.count(f'<img class="ic app" src="{icon}" alt="">') == 2, "来源标签和回答那块各一个"
    assert 'class="tile reply other"' in shown and "<b>Antigravity：</b>done" in shown and "Claude：" not in shown
    for icons in ({}, {"antigravity": 'https://example.com/a.png" onerror="x'}):
        assert "<img" not in board(icons) and "ic-antigravity" in board(icons), "没取到、不像图片的：画自己的记号"


def test_a_page_left_open_across_an_update_reloads_itself(engine):
    """2026-12-21：肥鱼更新重启后，开着的看板拿新数据配旧脚本，把 Antigravity 的回答标成了 Claude。"""
    first, second = _payload(_report(), 1), _payload(_report(), 2)
    newer = second.replace(f'"code":"{render.code_stamp()}"', '"code":"another"')
    assert newer != second
    look = "\nlocalStore.reloads = String(reloads);"
    assert _page(engine, [first, second, HANG], look)["stored"]["reloads"] == "0"
    out = _page(engine, [first, newer, HANG], look)
    assert out["stored"]["reloads"] == "1" and len(out["requests"]) == 2, "要重新载入了：不再挂新的请求"
    busy = "document.activeElement = {tagName: 'INPUT', value: 'half a sentence'};\n"
    assert _page(engine, [first, newer, HANG], look, before=busy)["stored"]["reloads"] == "0", "正在打字：先照旧显示"
