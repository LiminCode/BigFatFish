# -*- coding: utf-8 -*-
"""Antigravity 的对话：读它的对话库、变成小鱼认的更新、进会话看板。库用真实的表结构现搭，不碰开发机上的那一份。"""
from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication

from pet import antigravity_records as records
from pet import antigravity_sessions as ags
from pet import claude_session_history, claude_session_info, client_chats, session_board, session_reopen
from pet.claude_session_jump import JumpResult
from pet.panorama import sessions as page

app = QApplication.instance() or QApplication([])
NOW = 1_797_900_000.0
A, B, C = ("%08d-ed32-4a67-ba4c-0123456789ab" % n for n in (1, 2, 3))


def _stamp(at: float) -> str:
    import datetime as dt
    return dt.datetime.fromtimestamp(at, dt.timezone.utc).strftime("%Y-%m-%d %H:%M:%S") + ".6011545+00:00"


class Home:
    """一份假的 ``~/.gemini``。"""

    def __init__(self, base: Path, entry: str = "antigravity") -> None:
        self.base, self.entry, self.root = base, entry, base / entry
        (self.root / "conversations").mkdir(parents=True)
        (self.root / "annotations").mkdir()
        with self._db() as db:
            db.execute("CREATE TABLE conversation_summaries (conversation_id text PRIMARY KEY, title text, preview text, status text,"
                       " not_fully_idle numeric, last_modified_time datetime, last_user_input_time datetime, workspace_uris text,"
                       " parent_conversation_id text, app_data_dir text)")
            db.execute("CREATE TABLE conversations_fts (conversation_id, archived)")

    def _db(self):
        return sqlite3.connect(self.root / records.SUMMARIES)

    def put(self, session_id, *, title="标题", status="IDLE", seen=NOW, asked=NOW - 10, parent="", folder="", busy=0, archived=0,
            steps=(3,), viewed=0, says=()):
        with self._db() as db:
            db.execute("REPLACE INTO conversation_summaries VALUES (?,?,?,?,?,?,?,?,?,?)",
                       (session_id, title, title, "CASCADE_RUN_STATUS_" + status, busy, _stamp(seen),
                        _stamp(asked) if asked else "0001-01-01 00:00:00+00:00", folder, parent, self.entry))
            db.execute("INSERT INTO conversations_fts VALUES (?, ?)", (session_id, archived))
        path = self.root / "conversations" / f"{session_id}.db"
        path.unlink(missing_ok=True)
        db = sqlite3.connect(path)
        db.execute("CREATE TABLE steps (idx integer PRIMARY KEY, status integer)")
        db.executemany("INSERT INTO steps VALUES (?, ?)", list(enumerate(steps)))
        db.commit()
        db.close()
        if viewed:
            (self.root / "annotations" / f"{session_id}.pbtxt").write_text(
                f'title:"标题"  last_user_view_time:{{seconds:{int(viewed)} nanos:1}}', encoding="utf-8")
        logs = self.root / "brain" / session_id / ".system_generated" / "logs"
        logs.mkdir(parents=True, exist_ok=True)
        (logs / "transcript.jsonl").write_text("\n".join(json.dumps(step) for step in says), encoding="utf-8")


@pytest.fixture
def home(tmp_path):
    return Home(tmp_path / ".gemini")


ASK = {"type": "USER_INPUT", "content": "<USER_REQUEST>\n帮我下载\n</USER_REQUEST>\n<ADDITIONAL_METADATA>别显示</ADDITIONAL_METADATA>"}
SAY = {"type": "PLANNER_RESPONSE", "content": "装好了"}


# ---------------------------------------------------------------- 读
def test_reads_what_each_chat_is_and_whether_it_runs(home):
    home.put(A, says=[ASK, SAY], folder='["file:///c%3A/Users/me/My%20Repo"]', viewed=NOW + 5)
    home.put(B, status="RUNNING", seen=NOW - 1, steps=(3, 2), says=[SAY, ASK])
    home.put(C, status="RUNNING", seen=NOW - 2, steps=(9, 2))
    rows = {row["session_id"]: row for row in records.read_rows(str(home.base), now=NOW)}
    assert [rows[key]["state"] for key in (A, B, C)] == ["idle", "working", "waiting"]
    assert (rows[A]["last_prompt"], rows[A]["last_reply"], rows[A]["awaiting"]) == ("帮我下载", "装好了", True)
    assert rows[B]["awaiting"] is False
    assert rows[A]["cwd"] == "c:/Users/me/My Repo" and rows[A]["viewed"] == NOW + 5
    assert rows[A]["seen"] == pytest.approx(NOW + 0.6011545, abs=0.01)


def test_background_task_still_counts_as_running(home):
    home.put(A, busy=1)
    assert records.read_rows(str(home.base), now=NOW)[0]["state"] == "working"


def test_subagents_archived_and_old_chats_are_left_out(home):
    home.put(A, parent=C)
    home.put(B, archived=1)
    home.put(C, seen=NOW - 91 * 86400)
    assert records.read_rows(str(home.base), now=NOW) == []


def test_a_broken_or_missing_database_is_just_no_rows(tmp_path):
    assert records.read_rows(str(tmp_path)) == [] and not any(records.signature(str(tmp_path)))
    (tmp_path / "antigravity").mkdir()
    (tmp_path / "antigravity" / records.SUMMARIES).write_bytes(b"not a database at all")
    assert records.read_rows(str(tmp_path)) == []


def test_reading_never_writes_to_the_database(home):
    home.put(A)
    before = {p: p.stat().st_mtime_ns for p in home.base.rglob("*") if p.is_file()}
    records.read_rows(str(home.base), now=NOW)
    assert {p: p.stat().st_mtime_ns for p in home.base.rglob("*") if p.is_file()} == before


def test_the_reader_runs_alone_the_way_wsl_runs_it(home):
    """WSL 那一侧把这个文件从标准输入喂给 python3：它不能依赖肥鱼的任何东西，输出是一行 ASCII。"""
    home.put(A, seen=__import__("time").time(), says=[ASK])

    def runner(args, *, input_text):
        assert args == ["-e", "python3", "-"]
        source = input_text.replace('os.path.expanduser("~/.gemini")', repr(str(home.base)))
        done = subprocess.run([sys.executable, "-I", "-"], input=source.encode("utf-8"), capture_output=True)
        return done.returncode, done.stdout.decode("ascii")

    row, = session_board.scan_antigravity_wsl(runner=runner)
    assert (row["agent"], row["session_id"], row["last_prompt"]) == ("antigravity_wsl", A, "帮我下载")
    assert session_board.scan_antigravity_wsl(runner=lambda *a, **k: (1, "")) is None


# ---------------------------------------------------------------- 变成更新
def _row(session_id=A, state="idle", *, seen=NOW, asked=NOW - 10, viewed=0.0, entry="antigravity", title="标题"):
    return {"session_id": session_id, "title": title, "cwd": "", "entry": entry, "state": state, "seen": seen, "asked": asked, "viewed": viewed}


def _feed(tracker, *rows, running=("antigravity",), known=(), now=NOW):
    return [(u["sessionId"], u["phase"]) for u in tracker.feed(rows, running=running, known=known, now=now)]


def test_old_chats_do_not_become_fish_but_a_moving_one_does():
    tracker = ags.AntigravityTracker()
    assert _feed(tracker, _row(A), _row(B)) == []
    assert _feed(tracker, _row(A, "working", asked=NOW), _row(B)) == [(A, "working")] and tracker.busy()
    assert _feed(tracker, _row(A, "waiting", asked=NOW), _row(B)) == [(A, "waiting")]
    assert _feed(tracker, _row(A, asked=NOW), _row(B)) == [(A, "resting")] and not tracker.busy()
    assert _feed(tracker, _row(A, asked=NOW), _row(B)) == []


def test_an_answer_that_fits_between_two_looks_is_still_reported():
    tracker = ags.AntigravityTracker()
    _feed(tracker, _row(A, asked=NOW - 99))
    assert _feed(tracker, _row(A, asked=NOW - 1)) == [(A, "working"), (A, "resting")]


def test_an_old_conversation_that_was_only_opened_is_not_a_new_question():
    """只读最近几天动过的对话：很久以前的那个被点开、又读得到了，它没有新提问，不生鱼。"""
    tracker = ags.AntigravityTracker()
    _feed(tracker, _row(B))
    assert _feed(tracker, _row(B), _row(A, asked=NOW - 30 * 86400, seen=NOW)) == []
    assert _feed(tracker, _row(B), _row(A, asked=NOW - 1, seen=NOW)) == [(A, "working"), (A, "resting")]


def test_after_a_restart_only_chats_that_had_a_fish_come_back():
    tracker = ags.AntigravityTracker()
    update, = tracker.feed([_row(A), _row(B)], running={"antigravity"}, known={A}, now=NOW)
    assert (update["sessionId"], update["phase"], update["adopted"], update["awaited_at"]) == (A, "resting", "1", NOW)
    assert _feed(ags.AntigravityTracker(), _row(A, seen=NOW - 4 * 86400), known=[A]) == []


def test_closing_the_client_takes_its_chats_away_and_reopening_starts_over():
    tracker = ags.AntigravityTracker()
    _feed(tracker, _row(A, "working"))
    assert _feed(tracker, _row(A), running=()) == [(A, "gone")]
    assert _feed(tracker, _row(A, asked=NOW + 50, seen=NOW + 60)) == []          # 重新记底，不当成刚提的问


def test_a_quiet_chat_leaves_after_the_keep_days():
    tracker = ags.AntigravityTracker()
    _feed(tracker, _row(A, "working"))
    _feed(tracker, _row(A))
    assert _feed(tracker, _row(A), now=NOW + 3 * 86400) == [(A, "gone")]


def test_looking_at_the_answer_is_passed_on_once():
    tracker = ags.AntigravityTracker()
    _feed(tracker, _row(A, "working"))
    _feed(tracker, _row(A))
    assert tracker.feed([_row(A, viewed=NOW + 1)], running={"antigravity"}, now=NOW)[0]["viewed"] == "1"
    assert _feed(tracker, _row(A, viewed=NOW + 9)) == []


# ---------------------------------------------------------------- 定时看一眼
def _service(home, clock, reads, **kwargs):
    def read(base, *, texts, days):
        reads.append((texts, days))
        return records.read_rows(base, texts=texts, days=days, now=NOW)

    service = ags.AntigravitySessions(enabled=kwargs.pop("enabled", lambda: True), base=home.base, read=read, running=lambda: {"antigravity"},
                                      clock=lambda: clock[0], spawn=lambda work: work(), **kwargs)
    service.told = []
    service.session_update.connect(lambda agent, update: service.told.append((agent, update["sessionId"], update["phase"])))
    return service


def test_an_unchanged_database_is_not_read_again(home):
    home.put(A)
    clock, reads = [NOW], []
    service = _service(home, clock, reads)
    for _ in range(5):
        service.poll()
        clock[0] += 2
    assert reads == [(False, 4)]                              # 只读了一次，没读正文，也只看保留天数以内的
    clock[0] += ags.AntigravitySessions.IDLE_READ_S
    service.poll()
    assert len(reads) == 2
    home.put(A, status="RUNNING", asked=NOW, seen=NOW + 1)
    service.poll()
    service.poll()                                            # 在跑的时候每次都读：等批准写在别的库里
    assert len(reads) == 4 and service.told == [("antigravity", A, "working")]


def test_turning_it_off_takes_the_fish_away(home):
    home.put(A, status="RUNNING")
    on = [True]
    service = _service(home, [NOW], [], enabled=lambda: on[0])
    service.poll()
    on[0] = False
    service.poll()
    assert service.told == [("antigravity", A, "working"), ("antigravity", A, "gone")]


# ---------------------------------------------------------------- 打开
def _window(process="antigravity.exe"):
    from pet.claude_session_jump import Window
    return Window(7, 1, "x", process)


def test_opening_clicks_that_very_chat():
    clicked = []
    result = ags.open_conversation(A, windows=lambda: [_window("chrome.exe"), _window()], focus=lambda hwnd: True,
                                   click=lambda hwnd, tail: clicked.append((hwnd, tail)) or True, sleep=lambda s: None)
    assert result.ok and clicked == [(7, "/c/" + A)]


def test_opening_starts_the_client_when_it_is_closed_and_waits_for_the_sidebar():
    windows, clicks = [[], [], [_window()], [_window()]], [False, True]
    result = ags.open_conversation(A, windows=lambda: windows.pop(0) if windows else [_window()], focus=lambda hwnd: True,
                                   click=lambda hwnd, tail: clicks.pop(0), launch=lambda: True, sleep=lambda s: None)
    assert result.ok and not clicks
    assert not ags.open_conversation(A, windows=list, focus=None, click=None, launch=lambda: False, sleep=lambda s: None).ok


# ---------------------------------------------------------------- 看板
def test_board_rows_and_their_marks(home):
    home.put(A, says=[ASK, SAY], seen=__import__("time").time())
    scan = session_board.scan_antigravity(home.base.parent)
    board = session_board.build(scan, now=scan[0]["seen"] + 60)
    row = page.row_dict(board["rows"][0])
    assert row["key"] == f"antigravity:{A}" and session_board.parse_key(row["key"]) == ("antigravity", A)
    assert (row["host"], row["speaker"], row["side"], row["resume"]) == ("antigravity", "Antigravity", "win", "")
    assert (row["prompt"], row["reply"]) == ("帮我下载", "装好了")


def test_scanner_only_asks_clients_that_are_on_and_keeps_rows_it_could_not_refresh():
    answers = {"n": 0}

    def wsl():
        answers["n"] += 1
        return [{"agent": "antigravity_wsl", "session_id": A}] if answers["n"] == 1 else None

    scanner = page.BoardScanner(local=list, wsl=list, tabs=dict, ttl=0,
                                clients=(("antigravity", "antigravity", lambda: [{"agent": "antigravity", "session_id": B}], False),
                                         ("antigravity", "antigravity_wsl", wsl, True)))
    assert scanner.read(with_wsl=True)["sessions"] == []
    on = frozenset({"antigravity"})
    first, second = (scanner.read(with_wsl=True, clients=on) for _ in range(2))
    assert len(first["sessions"]) == len(second["sessions"]) == 2
    assert "antigravity_wsl" in first["asked"] and "antigravity_wsl" not in second["asked"]   # 没问到：不许清它的决定
    assert [row["agent"] for row in scanner.read(with_wsl=False, clients=on)["sessions"]] == ["antigravity"]


def test_board_open_goes_to_the_client_even_without_a_folder():
    opened = []
    run = page.opener(lambda: None, lambda: None, reopen=lambda detail: opened.append((detail.agent, detail.session_id)) or JumpResult(True, ""),
                      spawn=lambda work: work())
    assert run(("antigravity", A), {"cwd": ""}) == "started" and opened == [("antigravity", A)]


# ---------------------------------------------------------------- 详情 / 最近的对话
def test_no_claude_resume_command_is_ever_offered():
    detail = claude_session_info.SessionDetail(agent="antigravity", session_id=A, entrypoint="antigravity")
    entry = claude_session_history.HistoryEntry(agent="antigravity", session_id=A, entrypoint="antigravity")
    assert detail.resume_command == "" and entry.host == detail.host == "antigravity"
    assert claude_session_history.default_action(entry) == "client"
    cli = claude_session_info.SessionDetail(agent="antigravity_wsl", session_id=A, entrypoint="antigravity-cli")
    assert cli.resume_command == f"agy --resume {A}" and cli.is_wsl


def test_reopening_goes_to_the_client(monkeypatch):
    monkeypatch.setitem(client_chats.CLIENTS, "antigravity",
                        client_chats.Client("Antigravity", lambda session_id: JumpResult(True, "开了 " + session_id), None))
    entry = claude_session_history.HistoryEntry(agent="antigravity", session_id=A)
    result = session_reopen.reopen(session_reopen.detail_of(entry), start=lambda _argv: pytest.fail("不该开终端"))
    assert result.message == "开了 " + A
