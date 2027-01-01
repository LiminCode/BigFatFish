# -*- coding: utf-8 -*-
"""加载记录：Claude Code 每加载一个指令文件报一次（``InstructionsLoaded`` hook），肥鱼记下来，指令清单上显示
「最近的会话实际加载了哪些文件」。

hook 脚本用**真实 shell 进程**测（Windows 走 Git Bash，其余平台走 /bin/sh）。载荷形状取自 2027-01-01 实机抓到的
Claude Code 2.1.310 hook stdin（单行紧凑 JSON、字段顺序如实）。页面用 Qt 自带的 JS 引擎跑 ``instructions.js``。
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from PySide6.QtQml import QJSEngine
from PySide6.QtWidgets import QApplication

from pet import claude_hooks as ch
from pet import i18n
from pet.agent_link import ClaudeCodeMonitor
from pet.panorama import instruction_agent, instruction_loads, instructions, render
from tests.test_panorama_page import FAKE_DOM, _evaluate

SESSION = "0a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d"


@pytest.fixture(autouse=True)
def _chinese():
    i18n.set_language("zh")
    yield
    i18n.set_language("zh")


@pytest.fixture
def engine():
    app = QApplication.instance() or QApplication([])      # 必须是 QApplication：见 test_panorama_page.py 里同名夹具的说明
    js = QJSEngine()
    yield js
    del js, app


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8"))
    return path


# ───────────────────────── hook 脚本（真实 shell） ─────────────────────────

def _shell() -> str | None:
    return ch.find_git_bash() if sys.platform == "win32" else shutil.which("sh")


def _payload(file_path: str, *, session: str = SESSION, reason: str = "session_start", kind: str = "User", **extra) -> str:
    """按 Claude Code 实际字段顺序拼一行 ``InstructionsLoaded`` 的 hook stdin。"""
    body = {"session_id": session, "transcript_path": "C:\\Users\\me\\.claude\\projects\\p\\t.jsonl", "cwd": "C:\\Users\\me\\work\\tomato",
            "hook_event_name": "InstructionsLoaded", "file_path": file_path, "memory_type": kind, "load_reason": reason, **extra}
    return json.dumps(body, separators=(",", ":"), ensure_ascii=False) + "\n"


def _run_hook(tmp_path: Path, stdin: str, *, agent: str = "claude", env: dict | None = None) -> tuple[list[dict], Path]:
    shell = _shell()
    if shell is None:
        pytest.skip("本机没有可用的 sh / Git Bash")
    script = tmp_path / ch.HOOK_SCRIPT_NAME
    ch.write_hook_script(script)
    events = tmp_path / f"{agent}.jsonl"
    loads = ch.loads_file(events)
    command = ch.sh_hook_command(script.as_posix(), loads.as_posix(), agent, ch.LOAD_EVENT)
    proc = subprocess.run([shell, "-c", command], input=stdin.encode("utf-8"), capture_output=True, timeout=60,
                          env={**os.environ, **(env or {})})
    assert proc.returncode == 0, proc.stderr.decode("utf-8", "replace")
    rows = [json.loads(line) for line in loads.read_text(encoding="utf-8").splitlines()] if loads.exists() else []
    return rows, events


def test_a_loaded_file_is_recorded_with_its_path_kind_and_reason_and_nothing_else(tmp_path):
    rows, events = _run_hook(tmp_path, _payload("C:\\Users\\me\\.claude\\CLAUDE.md"))
    assert len(rows) == 1 and not events.exists()                       # 只进加载记录那个文件：会话记账看不到它
    row = rows[0]
    assert set(row) == {"ts", "agent", "sessionId", "file", "type", "reason", "parent", "cwd"}
    assert row["file"] == "C:\\Users\\me\\.claude\\CLAUDE.md" and row["cwd"] == "C:\\Users\\me\\work\\tomato"
    assert (row["type"], row["reason"], row["parent"], row["agent"], row["sessionId"]) == ("User", "session_start", "", "claude", SESSION)
    assert isinstance(row["ts"], (int, float)) and row["ts"] > 1_600_000_000
    assert "transcript" not in json.dumps(row)


def test_an_imported_file_says_who_imported_it(tmp_path):
    stdin = _payload("/home/me/kb/INDEX.md", reason="include", parent_file_path="/home/me/.claude/CLAUDE.md")
    row = _run_hook(tmp_path, stdin, agent="claude_wsl")[0][0]
    assert (row["file"], row["reason"], row["parent"], row["agent"]) == ("/home/me/kb/INDEX.md", "include", "/home/me/.claude/CLAUDE.md", "claude_wsl")


def test_a_path_that_is_not_ascii_survives(tmp_path):
    row = _run_hook(tmp_path, _payload("/home/me/知识库/规则 一.md"))[0][0]
    assert row["file"] == "/home/me/知识库/规则 一.md"


def test_the_pets_own_headless_runs_are_not_recorded(tmp_path):
    rows, _events = _run_hook(tmp_path, _payload("/home/me/.claude/CLAUDE.md"), env={ch.HEADLESS_ENV: "1"})
    assert rows == []


# ───────────────────────── 安装 ─────────────────────────

def _install(tmp_path, monkeypatch) -> dict:
    settings = tmp_path / ".claude" / "settings.json"
    monkeypatch.setattr(ClaudeCodeMonitor, "get_settings_path", lambda: settings)
    events_file = tmp_path / "agent-events" / "claude.jsonl"
    events_file.parent.mkdir(parents=True, exist_ok=True)
    assert ClaudeCodeMonitor.install_hooks(events_file) is True
    return json.loads(settings.read_text(encoding="utf-8"))["hooks"]


def test_the_load_hook_is_installed_with_the_others_and_writes_to_its_own_file(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(ch, "find_git_bash", lambda: r"C:\Git\bin\bash.exe")
    hooks = _install(tmp_path, monkeypatch)
    assert set(hooks) == set(ch.HOOK_EVENTS) | {"InstructionsLoaded"}
    load = hooks["InstructionsLoaded"][-1]["hooks"][0]
    assert load["shell"] == "bash" and "DSH_PET_EVENT=InstructionsLoaded " in load["command"]
    assert "/agent-events/claude.loads.jsonl'" in load["command"] and "\\" not in load["command"]
    assert "/agent-events/claude.jsonl'" in hooks["Stop"][-1]["hooks"][0]["command"]
    assert ch.missing_hook_events({"hooks": hooks}) == []


def test_a_link_without_the_load_hook_is_still_a_whole_link(tmp_path, monkeypatch):
    """加载记录是附加的：以前装的 hooks 没有它，联动照样算通，不报「缺 hooks」。"""
    monkeypatch.setattr(sys, "platform", "linux")
    hooks = _install(tmp_path, monkeypatch)
    hooks.pop("InstructionsLoaded")
    assert ch.missing_hook_events({"hooks": hooks}) == []
    assert "InstructionsLoaded" not in ch.HOOK_EVENTS and ch.EXTRA_HOOK_EVENTS == ("InstructionsLoaded",)


def test_the_powershell_fallback_has_no_load_hook(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(ch, "find_git_bash", lambda: None)
    assert set(_install(tmp_path, monkeypatch)) == set(ch.HOOK_EVENTS)


def test_the_wsl_install_points_the_load_hook_at_the_windows_side_file(tmp_path):
    from tests.test_claude_link import _FakeWsl
    fake = _FakeWsl(json.dumps({"model": "x"}))
    events_file = tmp_path / "agent-events" / "claude_wsl.jsonl"
    events_file.parent.mkdir(parents=True)
    assert ClaudeCodeMonitor.install_wsl_hooks(events_file, runner=fake) == (True, "")
    hooks = json.loads(fake.content)["hooks"]
    command = hooks["InstructionsLoaded"][0]["hooks"][0]["command"]
    assert command.count("/mnt/") == 2 and "/agent-events/claude_wsl.loads.jsonl'" in command and "DSH_PET_AGENT=claude_wsl " in command
    assert "claude_wsl.jsonl'" in hooks["Stop"][0]["hooks"][0]["command"] and "\\" not in command


def test_an_overgrown_log_keeps_its_newest_half_on_a_line_boundary(tmp_path):
    path = tmp_path / "claude.loads.jsonl"
    lines = [json.dumps({"ts": n, "file": "x" * 40}) for n in range(200)]
    path.write_bytes(("\n".join(lines) + "\n").encode("utf-8"))
    size = path.stat().st_size
    assert ch.trim_loads(path, limit=size + 1, keep=size // 2) is False and path.stat().st_size == size     # 没超：不动
    assert ch.trim_loads(path, limit=size - 1, keep=size // 2) is True
    kept = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    assert kept[-1]["ts"] == 199 and 80 <= len(kept) <= 100 and kept[0]["ts"] == 200 - len(kept)
    assert ch.trim_loads(tmp_path / "absent.jsonl") is False


# ───────────────────────── 读记录 ─────────────────────────

def _record(file: str, *, session: str = "s1", ts: float = 1_800_000_000.0, reason: str = "session_start", parent: str = "",
            cwd: str = "/home/me/work/tomato", kind: str = "User") -> str:
    return json.dumps({"ts": ts, "agent": "claude_wsl", "sessionId": session, "file": file, "type": kind, "reason": reason,
                       "parent": parent, "cwd": cwd}, ensure_ascii=False)


def test_records_are_grouped_by_session_newest_first_with_home_written_as_a_tilde(tmp_path):
    path = _write(tmp_path / "claude_wsl.loads.jsonl", "\n".join([
        _record("/home/me/.claude/CLAUDE.md", session="old", ts=1_800_000_000.0),
        _record("/home/me/.claude/CLAUDE.md", session="new", ts=1_800_000_600.0, cwd="/home/me/work/carrot"),
        "this line is broken {",
        _record("/home/me/kb/INDEX.md", session="new", ts=1_800_000_601.0, reason="include", parent="/home/me/.claude/CLAUDE.md"),
        _record("/srv/shared/team.md", session="new", ts=1_800_000_602.0, kind="Project"),
    ]) + "\n")
    out = instruction_loads.summary(path, "/home/me")
    assert [s["id"] for s in out["sessions"]] == ["new", "old"]
    new = out["sessions"][0]
    assert (new["project"], new["cwd"], len(new["at"])) == ("carrot", "~/work/carrot", 16)
    assert [(f["path"], f["reason"], f["parent"], f["type"]) for f in new["files"]] == [
        ("~/.claude/CLAUDE.md", "session_start", "", "User"),
        ("~/kb/INDEX.md", "include", "~/.claude/CLAUDE.md", "User"),
        ("/srv/shared/team.md", "session_start", "", "Project")]
    assert out["seen"]["~/.claude/CLAUDE.md"]["sessions"] == 2 and out["seen"]["~/kb/INDEX.md"]["sessions"] == 1
    assert out["seen"]["~/.claude/CLAUDE.md"]["last"] == new["at"]


def test_windows_paths_are_matched_without_regard_to_case_or_slashes(tmp_path):
    path = _write(tmp_path / "claude.loads.jsonl", _record("c:\\users\\Me\\.claude\\CLAUDE.md", cwd="C:\\Users\\me\\work") + "\n")
    out = instruction_loads.summary(path, "C:\\Users\\me")
    assert out["sessions"][0]["files"][0]["path"] == "~/.claude/CLAUDE.md" and out["sessions"][0]["cwd"] == "~/work"


def test_only_the_tail_of_a_long_log_is_read_and_the_lists_have_ceilings(tmp_path, monkeypatch):
    monkeypatch.setattr(instruction_loads, "MAX_SESSIONS", 3)
    monkeypatch.setattr(instruction_loads, "MAX_FILES", 2)
    rows = [_record(f"/home/me/r{n}.md", session=f"s{n // 4}", ts=1_800_000_000.0 + n) for n in range(40)]
    path = _write(tmp_path / "x.loads.jsonl", "\n".join(rows) + "\n")
    out = instruction_loads.summary(path, "/home/me")
    assert [s["id"] for s in out["sessions"]] == ["s9", "s8", "s7"] and out["total"] == 10
    assert len(out["sessions"][0]["files"]) == 2 and out["sessions"][0]["count"] == 4
    monkeypatch.setattr(instruction_loads, "TAIL_BYTES", len(rows[-1]) * 2 + 10)
    tail = instruction_loads.summary(path, "/home/me")
    assert [s["id"] for s in tail["sessions"]] == ["s9"] and tail["sessions"][0]["count"] == 2       # 半截的第一行不算
    assert instruction_loads.summary(tmp_path / "absent.jsonl", "/home/me") == {"sessions": [], "seen": {}, "total": 0}


# ───────────────────────── 清单上的标注 ─────────────────────────

def _settings_with_load_hook(home: Path, command: str) -> None:
    _write(home / ".claude" / "settings.json", json.dumps({"hooks": {"InstructionsLoaded": [
        {"matcher": "", "hooks": [{"type": "command", "command": command}]}]}}))


def test_the_scan_says_whether_the_load_hook_is_installed_and_where_home_is(tmp_path):
    home = tmp_path / "home"
    _write(home / ".claude" / "CLAUDE.md", "# mine\n")
    assert instruction_agent.instr_scan(str(home))["hook"] is False
    _settings_with_load_hook(home, "echo mine")                                       # 用户自己的命令不算
    assert instruction_agent.instr_scan(str(home))["hook"] is False
    _settings_with_load_hook(home, f"f='/x/{ch.HOOK_SCRIPT_NAME}'; . \"$f\"")
    out = instruction_agent.instr_scan(str(home))
    assert out["hook"] is True and Path(out["home"]) == home
    assert instruction_agent.INSTR_HOOK_MARK == ch.HOOK_SCRIPT_NAME and instruction_agent.INSTR_HOOK_EVENT == ch.LOAD_EVENT
    _write(home / ".claude" / "settings.json", "{ not json")
    assert instruction_agent.instr_scan(str(home))["hook"] is False


def test_each_listed_file_says_how_often_recent_sessions_loaded_it(tmp_path):
    home = tmp_path / "home"
    _write(home / ".claude" / "CLAUDE.md", "# mine\n@~/kb/INDEX.md\n")
    _write(home / "kb" / "INDEX.md", "# index\n")
    _write(home / ".claude" / "rules" / "never.md", "# never loaded\n")
    _settings_with_load_hook(home, f". /x/{ch.HOOK_SCRIPT_NAME}")
    events = tmp_path / "data" / "agent-events"
    base = str(home)
    _write(events / "claude.loads.jsonl", "\n".join([
        _record(f"{base}/.claude/CLAUDE.md", session="a", cwd=base),
        _record(f"{base}/kb/INDEX.md", session="a", ts=1_800_000_001.0, reason="include", cwd=base),
        _record(f"{base}/.claude/CLAUDE.md", session="b", ts=1_800_000_900.0, cwd=base),
    ]) + "\n")
    out = instructions.InstructionReader(home=home, loads_dir=events).read("win")
    rows = {f["path"]: f for f in out["files"]}
    assert (out["hook"], out["agent"], out["loads"]["total"]) == (True, "claude", 2)
    assert rows["~/.claude/CLAUDE.md"]["loaded"]["sessions"] == 2 and rows["~/kb/INDEX.md"]["loaded"]["sessions"] == 1
    assert rows["~/.claude/rules/never.md"]["loaded"] is None
    assert "seen" not in out["loads"] and len(out["loads"]["sessions"]) == 2
    plain = instructions.InstructionReader(home=home).read("win")                     # 没给记录目录：清单照旧，只是没有这一块
    assert plain["loads"] is None and "loaded" not in plain["files"][0]


def test_the_wsl_side_reads_its_own_log_and_uses_the_home_the_distro_reports(tmp_path):
    from tests.test_panorama_instructions import _fake_wsl
    other = tmp_path / "wslhome"
    _write(other / ".claude" / "CLAUDE.md", "# 公司\n")
    events = tmp_path / "data" / "agent-events"
    _write(events / "claude_wsl.loads.jsonl", _record(f"{other.as_posix()}/.claude/CLAUDE.md", cwd=f"{other.as_posix()}/repo") + "\n")
    _write(events / "claude.loads.jsonl", _record("/somewhere/else.md", session="personal") + "\n")
    out = instructions.InstructionReader(home=tmp_path / "winhome", run_wsl=_fake_wsl(other), loads_dir=events).read("wsl")
    assert out["agent"] == "claude_wsl" and out["hook"] is False
    assert out["files"][0]["loaded"]["sessions"] == 1 and [s["id"] for s in out["loads"]["sessions"]] == ["s1"]
    assert out["loads"]["sessions"][0]["project"] == "repo"


# ───────────────────────── 页面 ─────────────────────────

PANEL_ENV = """
var asked = [], posted = [], answers = [], confirms = [], say = true;
function done(value, failed) {
  return {then: function (ok, err) { var h = failed ? err : ok; if (!h) return done(value, failed);
    try { return done(h(value), false); } catch (e) { return done(e, true); } }};
}
function fakeApi(replies) {
  var api = function (path) { asked.push(path); var r = replies[path]; return r === undefined ? done(new Error('gone'), true) : done(r, false); };
  api.post = function (path, body) { posted.push([path, body]); return done({status: 200, body: answers.shift() || {state: 'installed'}}, false); };
  return api;
}
var confirm = function (text) { confirms.push(text); return say; };
var box = document.getElementById('instructions'), handlers = {};
box.addEventListener = function (type, fn) { handlers[type] = fn; };
function press(sel, data) { var el = {dataset: data || {}, disabled: false, textContent: ''};
  handlers.click({target: {closest: function (s) { return s === sel ? el : null; }}}); return el; }
function type(text) { handlers.input({target: {id: 'instr-q', value: text}}); }
"""
SIDES = {"memory": {"sides": [{"id": "wsl", "title": "公司 · WSL"}]}}


def _row(path, **extra) -> dict:
    return {"path": path, "real": "", "origin": "user", "from": "", "line": 0, "depth": 0, "state": "ok", "title": path.rsplit("/", 1)[-1],
            "description": "", "paths": "", "headings": [], "bytes": 6, "lines": 1, "mtime": "2026-01-02 03:04", "text": "# x\n",
            "truncated": False, **extra}


SESSIONS = [{"id": "s2", "at": "2027-01-01 10:00", "cwd": "~/work/carrot", "project": "carrot", "count": 2, "files": [
                {"path": "~/.claude/CLAUDE.md", "type": "User", "reason": "session_start", "parent": "", "at": "2027-01-01 10:00"},
                {"path": "~/kb/INDEX.md", "type": "User", "reason": "include", "parent": "~/.claude/CLAUDE.md", "at": "2027-01-01 10:00"}]},
            {"id": "s1", "at": "2026-12-31 09:00", "cwd": "~/work/<b>tomato</b>", "project": "<b>tomato</b>", "count": 1, "files": [
                {"path": "~/.claude/CLAUDE.md", "type": "User", "reason": "compact", "parent": "", "at": "2026-12-31 09:30"}]}]


def _reply(*, hook=True, sessions=SESSIONS, loads=True) -> dict:
    files = [_row("~/.claude/CLAUDE.md", loaded={"sessions": 2, "last": "2027-01-01 10:00"}),
             _row("~/.claude/rules/never.md", origin="rule", loaded=None),
             _row("~/.claude/rules/only-src.md", origin="rule", paths="src/**", loaded=None)]
    return {"/api/instructions?side=wsl": {"side": "wsl", "agent": "claude_wsl", "files": files, "truncated": False, "hook": hook,
                                           "loads": {"sessions": sessions, "total": len(sessions)} if loads else None}}


def _panel(engine, steps: str, replies: dict) -> dict:
    strings = json.dumps(render.page_strings(), ensure_ascii=False)
    return _evaluate(engine, FAKE_DOM + PANEL_ENV + render.bundle(("util.js", "viewer.js", "repair.js", "instructions.js")) + f"""
        var S = {strings}, G = {json.dumps(SIDES, ensure_ascii=False)};
        var p = instructions(G, S, {{}}, fakeApi({json.dumps(replies, ensure_ascii=False)}));
        var out = {{}};
        {steps}
        return JSON.stringify({{asked: asked, posted: posted, confirms: confirms, body: document.getElementById('instr-body').innerHTML, out: out}});""")


def test_panel_says_which_files_recent_sessions_loaded_and_which_they_did_not(engine):
    body = _panel(engine, "p.open();", _reply())["body"]
    assert "最近 2 个会话里加载过 · 上次 2027-01-01 10:00" in body
    never = body[body.index("~/.claude/rules/never.md"):body.index("~/.claude/rules/only-src.md")]
    assert 'class="warn"' in never and "最近 2 个会话里没有加载记录" in never
    conditional = body[body.index("~/.claude/rules/only-src.md"):body.index("最近的会话")]
    assert "没有加载记录" not in conditional                                           # 带条件的规则本来就不是每次都加载
    assert body.index("~/.claude/rules/only-src.md") < body.index("最近的会话")           # 会话那一块排在文件清单后面


def test_panel_lists_recent_sessions_and_opens_one_to_show_its_files(engine):
    closed = _panel(engine, "p.open();", _reply())["body"]
    assert "2027-01-01 10:00" in closed and "carrot" in closed and "2 个文件" in closed and "被引用" not in closed
    assert "&lt;b&gt;tomato&lt;/b&gt;" in closed and "<b>tomato" not in closed           # 项目名是别人的文字
    opened = _panel(engine, "p.open(); press('[data-session]', {session: 'wsl:0'});", _reply())["body"]
    assert "~/kb/INDEX.md" in opened and "被引用" in opened and "来自 ~/.claude/CLAUDE.md" in opened and "启动时" in opened
    assert "压缩后重新加载" in _panel(engine, "p.open(); press('[data-session]', {session: 'wsl:1'});", _reply())["body"]
    assert "最近的会话" not in _panel(engine, "p.open(); type('x');", _reply())["body"]     # 搜索时只看文件


def test_without_the_hook_the_panel_offers_to_install_it_after_asking(engine):
    out = _panel(engine, "p.open(); out.before = document.getElementById('instr-body').innerHTML;"
                         " out.el = press('[data-action]', {action: 'repair_hooks', agent: 'claude_wsl', side: 'wsl', words: 'instr_hook'});",
                 _reply(hook=False, sessions=[]))
    before = out["out"]["before"]
    assert "还没有装" in before and 'data-action="repair_hooks"' in before and 'data-agent="claude_wsl"' in before
    assert "没有加载记录" not in before                                               # 没装钩子：不能说谁没加载
    assert out["posted"] == [["/api/actions/repair_hooks", {"agent": "claude_wsl"}]]
    assert len(out["confirms"]) == 1 and "settings.json" in out["confirms"][0] and "指令文件" in out["confirms"][0]
    assert len(out["asked"]) == 2, "装好了：重新读一遍"
    refused = _panel(engine, "say = false; p.open(); press('[data-action]', {action: 'repair_hooks', agent: 'claude_wsl', side: 'wsl', words: 'instr_hook'});",
                     _reply(hook=False, sessions=[]))
    assert refused["posted"] == [] and len(refused["asked"]) == 1


def test_with_the_hook_but_no_session_yet_the_panel_says_to_open_one(engine):
    body = _panel(engine, "p.open();", _reply(sessions=[]))["body"]
    assert "新开一个会话" in body and "data-action" not in body and "没有加载记录" not in body
    assert "最近的会话" not in _panel(engine, "p.open();", _reply(loads=False))["body"]   # 服务没带记录：整块不画


@pytest.mark.parametrize("language", ["zh", "en"])
def test_load_log_text_exists_in_both_languages_and_consent_names_what_is_recorded(language):
    i18n.set_language(language)
    strings = render.page_strings()
    for key in ("instr_loaded", "instr_not_loaded", "instr_loads_title", "instr_loads_off", "instr_loads_none", "instr_loads_files",
                "instr_session_show", "instr_from", "instr_reason_session_start", "instr_reason_include", "instr_reason_nested_traversal",
                "instr_reason_path_glob_match", "instr_reason_compact", "instr_hook", "instr_hook_confirm_win", "instr_hook_confirm_wsl",
                "instr_hook_working", "instr_hook_installed", "instr_hook_pending", "instr_hook_failed", "instr_hook_lost"):
        assert strings[key] and "panorama." not in strings[key], key
    word = "指令文件" if language == "zh" else "instruction file"
    for key in ("repair_confirm_win", "repair_confirm_wsl", "instr_hook_confirm_win", "instr_hook_confirm_wsl"):
        assert word in strings[key], key                                             # 同意的那句话里写明会记下加载了哪些指令文件
