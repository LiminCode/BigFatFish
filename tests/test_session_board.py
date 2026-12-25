# -*- coding: utf-8 -*-
"""会话看板的纯逻辑：扫描输出的解析、本机扫描、决定的落盘、归类。

纪律：不起 wsl.exe（runner 是假的）、不读真机的 ``~/.claude``（home 指到临时目录）；样例文字中性。
"""
from __future__ import annotations

import datetime as dt
import json
import os

import pytest

from pet import json_store
from pet import session_board as sb

SID_A = "11111111-2222-4333-8444-555555555555"
SID_B = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
SID_C = "99999999-8888-4777-8666-555555555555"
NOW = 1_800_000_000.0
DAY = 86400.0


def _wsl_block(sid: str, seen: float, *, title="", custom="", prompt="", cwd="/home/dev/code/alpha", branch="main", size=2048) -> str:
    tail = [f'"gitBranch":"{branch}"']
    if title:
        tail.append(f'"aiTitle":"{title}"')
    if custom:
        tail.append(f'"customTitle":"{custom}"')
    if prompt:
        tail.append(f'"lastPrompt":"{prompt}"')
    return "\n".join([f"@@file {seen} {size} /home/dev/.claude/projects/-home-dev-code-alpha/{sid}.jsonl",
                      '"entrypoint":"claude-vscode"', f'"cwd":"{cwd}"', f'"gitBranch":"{branch}"', "@@tail", *tail])


# ───────────────────────── 扫描 ─────────────────────────

def test_the_wsl_scan_output_becomes_one_row_per_transcript_with_the_users_title_winning():
    text = "\n".join(["@@distro Ubuntu-24.04",
                      _wsl_block(SID_A, NOW - 60, title="Auto title", custom="My name", prompt='say \\"hi\\" twice\\nplease'),
                      _wsl_block(SID_B, NOW - 5 * DAY, title="Only auto", cwd="/home/dev/code/beta", branch="feature/x"),
                      "@@file not-a-number 1 /x/y.jsonl", '"cwd":"/ignored"'])
    rows = sb.parse_wsl_scan(text)
    assert [row["session_id"] for row in rows] == [SID_A, SID_B]
    first = rows[0]
    assert first["agent"] == "claude_wsl" and first["distro"] == "Ubuntu-24.04" and first["cwd"] == "/home/dev/code/alpha"
    assert first["title"] == "My name" and first["last_prompt"] == 'say "hi" twice please' and first["entrypoint"] == "claude-vscode"
    assert first["seen"] == NOW - 60 and first["size"] == 2048 and first["path"].endswith(f"{SID_A}.jsonl")
    assert rows[1]["title"] == "Only auto" and rows[1]["git_branch"] == "feature/x" and rows[1]["last_prompt"] == ""


def test_a_prompt_cut_in_the_middle_of_an_escape_still_reads_and_long_ones_are_capped():
    cut = _wsl_block(SID_A, NOW, prompt="tail of a long question \\u4e")[:-1]     # 截断落在一个转义的中间，收尾的引号也没了
    row = sb.parse_wsl_scan("@@distro d\n" + cut)[0]
    assert row["last_prompt"] == "tail of a long question"
    long_row = sb.parse_wsl_scan("@@distro d\n" + _wsl_block(SID_A, NOW, prompt="x" * 800))[0]
    assert len(long_row["last_prompt"]) == sb.PROMPT_MAX


def test_scan_wsl_tells_no_answer_apart_from_no_sessions():
    calls = []

    def runner(args, **_kw):
        calls.append(args)
        return 0, "@@distro Ubuntu\n" + _wsl_block(SID_A, NOW, title="T")

    assert [row["session_id"] for row in sb.scan_wsl(runner=runner, days=30, limit=50)] == [SID_A]
    assert calls[0][:3] == ["-e", "sh", "-c"] and calls[0][-2:] == ["30", "50"]
    assert sb.scan_wsl(runner=lambda args, **_kw: (0, "@@distro Ubuntu\n")) == []
    assert sb.scan_wsl(runner=lambda args, **_kw: (1, "")) is None, "wsl.exe 没回话：None，不是「一个都没有」"


def _transcript(path, *, cwd, title="", custom="", prompt="", mtime=NOW):
    lines = [{"type": "user", "cwd": cwd, "entrypoint": "cli", "gitBranch": "main", "message": {"content": "hello"}}]
    if title:
        lines.append({"type": "ai-title", "aiTitle": title})
    if custom:
        lines.append({"type": "custom-title", "customTitle": custom})
    if prompt:
        lines.append({"type": "last-prompt", "lastPrompt": prompt})
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(line) for line in lines) + "\n", encoding="utf-8")
    os.utime(path, (mtime, mtime))


def test_the_local_scan_reads_recent_transcripts_newest_first_and_skips_old_and_foreign_files(tmp_path):
    projects = tmp_path / ".claude" / "projects"
    _transcript(projects / "C--code-alpha" / f"{SID_A}.jsonl", cwd="C:\\code\\alpha", title="Alpha work", prompt="next step?", mtime=NOW - 10)
    _transcript(projects / "C--code-beta" / f"{SID_B}.jsonl", cwd="c:\\code\\beta", title="auto", custom="Beta renamed", mtime=NOW - 2 * DAY)
    _transcript(projects / "C--code-old" / f"{SID_C}.jsonl", cwd="C:\\code\\old", mtime=NOW - 200 * DAY)
    _transcript(projects / "C--code-alpha" / "agent-notes.jsonl", cwd="C:\\code\\alpha", mtime=NOW)
    rows = sb.scan_local(tmp_path, now=NOW)
    assert [row["session_id"] for row in rows] == [SID_A, SID_B]
    assert rows[0]["agent"] == "claude" and rows[0]["cwd"] == "C:\\code\\alpha" and rows[0]["title"] == "Alpha work"
    assert rows[0]["last_prompt"] == "next step?" and rows[0]["entrypoint"] == "cli" and rows[0]["size"] > 0
    assert rows[1]["title"] == "Beta renamed" and rows[1]["cwd"] == "C:\\code\\beta", "盘符归一成大写"
    assert sb.scan_local(tmp_path / "nowhere", now=NOW) == []


def _say(text, **over):
    """主对话里 Claude 的一条文字（真的记录一条只放一个内容块）。"""
    return {"type": "assistant", "isSidechain": False, "message": {"role": "assistant", "model": "m",
                                                                   "content": [{"type": "text", "text": text}]}, **over}


def test_the_last_reply_is_claudes_last_words_on_the_main_thread(tmp_path):
    path = tmp_path / ".claude" / "projects" / "C--code-alpha" / f"{SID_A}.jsonl"
    _transcript(path, cwd="C:\\code\\alpha", title="Alpha work", mtime=NOW - 60)
    turn = [_say("an earlier answer"),
            {"type": "user", "message": {"role": "user", "content": [{"type": "text", "text": "go on"}]}},
            _say("**Pushed** the `fix`.\n\n## Next\n- watch the   run"),
            {"type": "assistant", "isSidechain": False, "message": {"role": "assistant", "content": [{"type": "tool_use", "name": "Bash"}]}},
            {"type": "user", "message": {"role": "user", "content": [{"type": "tool_result", "content": [{"type": "text", "text": "tool output"}]}]}},
            _say("a subagent talking", isSidechain=True),
            _say("API Error: overloaded", isApiErrorMessage=True),
            _say("No response requested.", message={"role": "assistant", "model": "<synthetic>",
                                                    "content": [{"type": "text", "text": "No response requested."}]}),
            {"type": "last-prompt", "lastPrompt": "go on"}]
    with open(path, "a", encoding="utf-8") as handle:
        handle.write("\n".join(json.dumps(line, separators=(",", ":")) for line in turn) + "\n")
    os.utime(path, (NOW - 60, NOW - 60))
    row = sb.scan_local(tmp_path, now=NOW)[0]
    assert row["last_reply"] == "Pushed the fix. Next - watch the run", "主对话里最后一段文字；子代理、出错、补位的不算；去掉 Markdown 记号"

    long = tmp_path / "long"
    _transcript(long / ".claude" / "projects" / "C--code-alpha" / f"{SID_A}.jsonl", cwd="C:\\code\\alpha", mtime=NOW - 60)
    with open(long / ".claude" / "projects" / "C--code-alpha" / f"{SID_A}.jsonl", "a", encoding="utf-8") as handle:
        handle.write(json.dumps(_say("y" * 2000), separators=(",", ":")) + "\n")
    assert len(sb.scan_local(long, now=NOW)[0]["last_reply"]) == sb.REPLY_MAX
    assert sb.scan_local(tmp_path / "nothing-said", now=NOW) == []


def _ask(text, **over):
    """用户在主对话里说的一句。"""
    return {"type": "user", "isSidechain": False, "message": {"role": "user", "content": text}, **over}


_TOOL_USE = {"type": "assistant", "isSidechain": False, "message": {"role": "assistant", "content": [{"type": "tool_use", "name": "Bash"}]}}
_TOOL_RESULT = {"type": "user", "message": {"role": "user", "content": [{"type": "tool_result", "content": [{"type": "text", "text": "tool output"}]}]}}


def _awaiting(tmp_path, records) -> bool:
    path = tmp_path / ".claude" / "projects" / "C--code-alpha" / f"{SID_A}.jsonl"
    _transcript(path, cwd="C:\\code\\alpha", mtime=NOW - 60)
    with open(path, "a", encoding="utf-8") as handle:
        handle.write("\n".join(json.dumps(line, separators=(",", ":"), ensure_ascii=False) for line in records) + "\n")
    os.utime(path, (NOW - 60, NOW - 60))
    return sb.scan_local(tmp_path, now=NOW)[0]["awaiting"]


def test_a_record_says_whether_claude_spoke_last_on_the_main_thread(tmp_path):
    turn = [_ask("fix the parser"), _TOOL_USE, _TOOL_RESULT, _say("Fixed. Shall I push?")]
    assert _awaiting(tmp_path / "a", turn) is True, "Claude 答完了、用户还没回"
    assert _awaiting(tmp_path / "b", turn + [_ask("yes, push")]) is False, "用户已经回了"
    assert _awaiting(tmp_path / "c", turn + [_ask("yes"), _TOOL_USE, _TOOL_RESULT]) is False, "回了、Claude 还没说话"
    assert _awaiting(tmp_path / "d", [_ask("hello")]) is False and _awaiting(tmp_path / "e", []) is False, "Claude 还没说过话"
    after = [_TOOL_USE, _TOOL_RESULT,                                         # 工具结果是 user 类型的记录，但不是用户在说话
             _say("a subagent talking", isSidechain=True), _ask("a subagent's prompt", isSidechain=True),
             _ask("<local-command-caveat>Caveat</local-command-caveat>", isMeta=True),
             _ask("<command-name>/context</command-name>"), _ask("<local-command-stdout>ok</local-command-stdout>"),
             _ask("This session is being continued", isCompactSummary=True),
             {"type": "last-prompt", "lastPrompt": "fix the parser"}, {"type": "ai-title", "aiTitle": "T"}]
    assert _awaiting(tmp_path / "f", turn + after) is True, "子代理、工具结果、斜杠命令、簿记行都不算用户回了"
    assert _awaiting(tmp_path / "g", turn + [_ask("[Request interrupted by user]")]) is False, "用户打断过：最后动手的是他"
    errors = [_say("API Error: overloaded", isApiErrorMessage=True),
              _say("No response requested.", message={"role": "assistant", "model": "<synthetic>", "content": [{"type": "text", "text": "x"}]})]
    assert _awaiting(tmp_path / "h", [_ask("go")] + errors) is False, "出错提示和补位的那条不算 Claude 答了"
    assert _awaiting(tmp_path / "i", turn + [_ask('quote "type":"assistant" and "type":"text","text":"x" in a prompt')]) is False, \
        "提问里出现这些字样：记录里它们是转义过的，不会被认成结构"


def test_the_wsl_scan_reports_the_same_two_line_numbers_and_applies_the_same_rules():
    waiting = _wsl_block(SID_A, NOW, title="T") + '\n"replyLine":"41"\n"userLine":"37"'
    replied = _wsl_block(SID_B, NOW, title="T") + '\n"replyLine":"41"\n"userLine":"44"'
    silent = _wsl_block(SID_C, NOW, title="T") + '\n"replyLine":"0"\n"userLine":"3"'
    rows = sb.parse_wsl_scan("@@distro d\n" + "\n".join([waiting, replied, silent, _wsl_block(SID_A[:-1] + "0", NOW), ]))
    assert [row["awaiting"] for row in rows] == [True, False, False, False], "没有这两行（旧脚本、坏掉的块）当不在等"
    script = sb.WSL_SCAN_SCRIPT
    assert 'replyLine' in script and 'userLine' in script
    for mark in sb.NOT_A_PROMPT + sb.NOT_A_REPLY + ('"isSidechain":true',):
        assert mark in script, f"两边认的是同一套规矩：{mark} 在发行版里的脚本里也有"


def test_an_open_resting_conversation_whose_record_ends_with_claude_is_waiting_for_a_reply():
    sids = [f"0000000{i}-0000-4000-8000-000000000000" for i in range(6)]
    key = lambda i: ("claude_wsl", sids[i])  # noqa: E731
    scanned = [dict(_scanned(sids[0], 12, title="open, answered long ago"), awaiting=True),
               dict(_scanned(sids[1], 0.5, title="open, answered recently"), awaiting=True),
               dict(_scanned(sids[2], 1, title="open, the user spoke last"), awaiting=False),
               dict(_scanned(sids[3], 1, title="closed, answered"), awaiting=True),
               dict(_scanned(sids[4], 2, title="open, answered, marked done", prompt="q"), awaiting=True),
               dict(_scanned(sids[5], 2, title="open, answered, parked"), awaiting=True)]
    live = {key(i): {"phase": "resting", "since": NOW - 5} for i in (0, 1, 2, 4, 5)}
    decisions = {key(4): {"state": "done", "until": 0.0, "note": "", "at": NOW, "sig": sb.digest("q")},
                 key(5): {"state": "parked", "until": NOW + DAY, "note": "", "at": NOW, "sig": ""}}
    out = sb.build(scanned, now=NOW, live=live, decisions=decisions)
    rows = {row["title"]: row for row in out["rows"]}
    old, fresh = rows["open, answered long ago"], rows["open, answered recently"]
    assert (old["phase"], old["section"], old["wait"]) == ("review", "attention", 1), "等得最久的是「下一个」：按记录里最后活动的时刻算"
    assert (fresh["phase"], fresh["section"], fresh["wait"]) == ("review", "attention", 2)
    assert round(old["age_days"]) == 12, "起点是最后那条记录的时刻，不是肥鱼认领它的时刻"
    assert (rows["open, the user spoke last"]["phase"], rows["open, the user spoke last"]["section"]) == ("resting", "recent")
    assert (rows["closed, answered"]["phase"], rows["closed, answered"]["section"]) == ("", "recent"), "没开着的不算：只看开着的对话"
    assert rows["open, answered, marked done"]["section"] == "done" and rows["open, answered, parked"]["section"] == "parked", \
        "标了完成 / 搁置的不回来：他说过现在不管"
    assert out["reopened"] == [], "按记录算出来的等你回复不让决定作废"
    seen = sb.build(scanned[:1], now=NOW, live={key(0): {"phase": "review", "since": NOW - 30}})["rows"][0]
    assert seen["phase"] == "review" and round(seen["age_days"], 3) == round(30 / DAY, 3), "小鱼那一层自己报的等你回复照旧：起点是回合结束的时刻"


def test_one_record_can_be_asked_whether_it_is_waiting_for_a_reply_and_since_when(tmp_path):
    """认领一个开着的对话时问的：最后说话的是 Claude → 最后那条记录的时刻；不是、读不了 → 0。"""
    path = tmp_path / ".claude" / "projects" / "C--code-alpha" / f"{SID_A}.jsonl"
    _transcript(path, cwd="C:\\code\\alpha", mtime=NOW - 60)
    stamped = dict(_say("Fixed. Shall I push?"), timestamp=_iso(NOW - 4000))
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(_ask("fix it"), separators=(",", ":")) + "\n" + json.dumps(stamped, separators=(",", ":")) + "\n")
    os.utime(path, (NOW - 60, NOW - 60))
    assert sb.awaiting_since_local(path) == NOW - 4000, "不是文件的修改时间"
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(_ask("yes"), separators=(",", ":")) + "\n")
    assert sb.awaiting_since_local(path) == 0.0, "用户回了"
    assert sb.awaiting_since_local(tmp_path / "nowhere.jsonl") == 0.0 and sb.awaiting_since_local("") == 0.0


def test_wsl_records_are_asked_in_one_call_and_only_by_well_formed_ids():
    calls = []

    def runner(argv):
        calls.append(argv)
        waiting = _wsl_block(SID_A, NOW - 60) + f'\n"timestamp":"{_iso(NOW - 4000)}"\n"replyLine":"9"\n"userLine":"4"'
        replied = _wsl_block(SID_B, NOW - 60) + '\n"replyLine":"9"\n"userLine":"12"'
        return 0, "@@distro d\n" + waiting + "\n" + replied

    assert sb.awaiting_since_wsl([SID_A, SID_B, "../../etc", "x; rm -rf"], runner=runner) == {SID_A: NOW - 4000, SID_B: 0.0}
    assert len(calls) == 1 and calls[0][-2:] == [SID_A, SID_B], "一次 wsl.exe 问完；不像会话 ID 的不往里传"
    assert "replyLine" in calls[0][3] and "userLine" in calls[0][3], "用的是同一段规矩"
    assert sb.awaiting_since_wsl([], runner=runner) == {} and len(calls) == 1, "没有要问的就不起 wsl.exe"
    assert sb.awaiting_since_wsl([SID_A], runner=lambda argv: (1, "")) == {}, "没问到：当都不在等"


def test_the_wsl_scan_reads_the_last_reply_too():
    block = _wsl_block(SID_A, NOW, title="T") + '\n"lastReply":"**Done**: tests \\"green\\"\\nnext: merge"'
    assert sb.parse_wsl_scan("@@distro d\n" + block)[0]["last_reply"] == 'Done: tests "green" next: merge'
    assert sb.parse_wsl_scan("@@distro d\n" + _wsl_block(SID_A, NOW))[0]["last_reply"] == ""


def test_a_unicode_line_separator_inside_a_reply_does_not_cut_the_record():
    line = json.dumps({"type": "assistant", "message": {"model": "m", "content": [{"type": "text", "text": "one\u2028two"}]}}, ensure_ascii=False)
    assert sb.last_reply(line).split() == ["one", "two"]
    script = sb.WSL_SCAN_SCRIPT
    assert '"lastReply":' in script and '"isSidechain":true' in script and '"isApiErrorMessage":true' in script, \
        "发行版里那一段只挑主对话里 Claude 自己的文字"


def _iso(stamp: float) -> str:
    return dt.datetime.fromtimestamp(stamp, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.") + "000Z"


def test_the_last_activity_is_the_last_dated_record_not_the_files_modification_time(tmp_path):
    # 开着的会话空闲时也往记录里追加不带时间的簿记行，文件的修改时间跟着变新；最后一次真的动是最后一条带时间的记录。
    block = _wsl_block(SID_A, NOW - 3600, title="idle for weeks") + f'\n"timestamp":"{_iso(NOW - 15 * DAY)}"'
    assert sb.parse_wsl_scan("@@distro d\n" + block)[0]["seen"] == NOW - 15 * DAY
    for odd in (_iso(NOW + DAY), "yesterday", ""):
        row = sb.parse_wsl_scan("@@distro d\n" + _wsl_block(SID_A, NOW - 3600) + f'\n"timestamp":"{odd}"')[0]
        assert row["seen"] == NOW - 3600, "比修改时间还晚、认不出来、没有：用修改时间"
    assert '"timestamp":"20' in sb.WSL_SCAN_SCRIPT, "发行版里那一段也得把时间挑出来"

    path = tmp_path / ".claude" / "projects" / "C--code-alpha" / f"{SID_A}.jsonl"
    _transcript(path, cwd="C:\\code\\alpha", title="Alpha work", mtime=NOW - 60)
    turn = [{"type": "user", "timestamp": _iso(NOW - 9 * DAY), "message": {"content": 'quoted: {"timestamp":"2099-01-01T00:00:00.000Z"}'}},
            {"type": "assistant", "timestamp": _iso(NOW - 8 * DAY), "message": {"content": "done"}},
            {"type": "bookkeeping", "note": "no time on this one"}]
    with open(path, "a", encoding="utf-8") as handle:
        handle.write("\n".join(json.dumps(line, separators=(",", ":")) for line in turn) + "\n")   # 真的记录是紧凑写法
    os.utime(path, (NOW - 60, NOW - 60))
    assert sb.scan_local(tmp_path, now=NOW)[0]["seen"] == NOW - 8 * DAY, "引用在消息文字里的时间不算（那里的引号是转义过的）"


# ───────────────────────── 决定 ─────────────────────────

def test_decisions_survive_a_restart_and_keep_the_note_when_the_state_is_cleared(tmp_path):
    path = tmp_path / sb.BOARD_FILE
    clock = [NOW]
    store = sb.BoardDecisions(path, clock=lambda: clock[0])
    a, b = ("claude_wsl", SID_A), ("claude", SID_B)
    assert store.mark(a, sb.STATE_DONE, sig="abc") is True and store.mark(a, sb.STATE_DONE, sig="abc") is False
    assert store.mark(b, sb.STATE_PARKED, until=NOW + 3 * DAY) is True
    assert store.set_note(b, "  ask for   review\n") is True and store.set_note(b, "ask for review") is False
    assert store.mark(a, "bogus") is False and store.mark(("", ""), sb.STATE_DONE) is False

    again = sb.BoardDecisions(path)
    again.load()
    assert again.get(a) == {"state": "done", "until": 0.0, "note": "", "at": NOW, "sig": "abc"}
    assert again.get(b)["state"] == "parked" and again.get(b)["until"] == NOW + 3 * DAY and again.get(b)["note"] == "ask for review"
    assert again.clear([a, b, ("claude", SID_C)]) == 2
    assert again.get(a) == {} and again.get(b) == {"state": "", "until": 0.0, "note": "ask for review", "at": again.get(b)["at"], "sig": ""}
    assert again.set_note(b, "") is True and len(again) == 0
    raw = path.read_text(encoding="utf-8")
    assert json.loads(raw) == {"version": 1, "sessions": []}


def test_a_favourite_mark_is_kept_through_done_park_keep_and_notes_and_leaves_no_empty_entry(tmp_path):
    path = tmp_path / sb.BOARD_FILE
    store = sb.BoardDecisions(path, clock=lambda: NOW)
    a, b = ("claude_wsl", SID_A), ("claude", SID_B)
    assert store.set_fav(a, True) is True and store.set_fav(a, True) is False, "已经收藏了：没有变化"
    assert store.get(a) == {"state": "", "until": 0.0, "note": "", "at": NOW, "sig": "", "fav": True}
    assert store.set_fav(("", ""), True) is False and store.set_fav(b, False) is False, "没收藏过的取消收藏：不留一条空的"
    assert store.mark(a, sb.STATE_DONE, sig="abc") is True and store.get(a)["fav"] is True, "标完成不丢收藏"
    assert store.clear([a]) == 1 and store.get(a) == {"state": "", "until": 0.0, "note": "", "at": NOW, "sig": "", "fav": True}, \
        "放回「继续」：决定去掉，收藏留着"
    assert store.set_note(a, "ask for review") is True and store.set_note(a, "") is True and store.get(a)["fav"] is True, "删掉下一步不丢收藏"
    assert store.mark(b, sb.STATE_PARKED, until=NOW + DAY) is True and "fav" not in store.get(b), "没收藏的行，记下来的样子和以前一样"

    again = sb.BoardDecisions(path)
    again.load()
    assert again.get(a)["fav"] is True and "fav" not in again.get(b), "重启后还在"
    assert again.set_fav(a, False) is True and again.get(a) == {}, "取消收藏、又没有别的记号：整条去掉"
    assert again.set_fav(b, True) is True and again.set_fav(b, False) is True and again.get(b)["state"] == "parked", "还有别的记号：只去掉收藏"
    assert again.set_fav(a, True) is True and again.prune([], agents=["claude", "claude_wsl"]) == 1 and set(again.snapshot()) == {a}, \
        "扫不到了的对话：决定忘掉，收藏留着（它掉出了扫描的范围，再被用到时还是收藏）"


def test_a_favourite_has_its_own_section_below_working_but_its_status_comes_first():
    assert sb.SECTIONS.index("working") < sb.SECTIONS.index("fav") < sb.SECTIONS.index("recent")
    where = lambda **kw: sb.section_of(**{"state": "", "phase": "", "age_days": 1.0, "fav": True, **kw})  # noqa: E731
    assert where() == "fav" and where(phase="resting") == "fav" and where(age_days=200.0) == "fav", "多久没动都留在收藏栏"
    assert where(phase="waiting") == "attention" and where(phase="review") == "attention" and where(stalled=True, phase="working") == "attention"
    assert where(phase="working") == "working" and where(state=sb.STATE_DUE) == "attention", "在等你、在跑：去那两栏"
    assert where(state=sb.STATE_DONE) == "done" and where(state=sb.STATE_PARKED) == "parked", "标了完成 / 搁置：听后说的那个"
    assert sb.section_of(state="", phase="", age_days=1.0) == "recent", "没收藏的照旧"

    sids = [f"0000000{i}-0000-4000-8000-000000000000" for i in range(4)]
    scanned = [_scanned(sids[0], 0.1, title="starred and waiting"), _scanned(sids[1], 30, title="starred and old"),
               _scanned(sids[2], 2, title="starred and idle"), _scanned(sids[3], 1, title="plain")]
    live = {("claude_wsl", sids[0]): {"phase": "review", "since": NOW - 30}}
    star = {"state": "", "until": 0.0, "note": "", "at": NOW, "sig": "", "fav": True}
    decisions = {("claude_wsl", sid): dict(star) for sid in sids[:3]}
    out = sb.build(scanned, now=NOW, live=live, decisions=decisions)
    assert [(row["title"], row["section"], row["fav"]) for row in out["rows"]] == [
        ("starred and waiting", "attention", True), ("starred and idle", "fav", True), ("starred and old", "fav", True),
        ("plain", "recent", False)], "收藏栏里新的在前；在等你的那个带着收藏记号去了「等你」"
    assert out["reopened"] == [] and out["rows"][0]["wait"] == 1, "只有收藏、没有决定：不算「决定作废」；照样算在等"


def test_pruning_never_touches_a_side_that_did_not_answer(tmp_path):
    store = sb.BoardDecisions(tmp_path / sb.BOARD_FILE)
    local, wsl, gone = ("claude", SID_A), ("claude_wsl", SID_B), ("claude", SID_C)
    for key in (local, wsl, gone):
        store.mark(key, sb.STATE_DONE)
    assert store.prune([local], agents=["claude"]) == 1, "WSL 没问到：它那一侧的决定原样留着"
    assert set(store.snapshot()) == {local, wsl}
    assert store.prune([local], agents=["claude", "claude_wsl"]) == 1 and set(store.snapshot()) == {local}


def test_foreign_rows_are_ignored(tmp_path):
    path = tmp_path / sb.BOARD_FILE
    path.write_text('{"sessions": [{"agent": "claude", "session_id": "../x", "state": "done"}, 7, {"agent": "other", "session_id": "'
                    + SID_A + '", "state": "done"}]}', encoding="utf-8")
    store = sb.BoardDecisions(path)
    store.load()
    assert len(store) == 0


def test_a_damaged_file_is_kept_and_nothing_is_saved_over_it(tmp_path):
    path = tmp_path / sb.BOARD_FILE
    a, b = ("claude", SID_A), ("claude", SID_B)
    first = sb.BoardDecisions(path)
    first.mark(a, sb.STATE_DONE)
    good = path.read_bytes()
    path.write_bytes(good[:-9])
    store = sb.BoardDecisions(path)
    store.load()
    assert len(store) == 0
    for change in (lambda: store.mark(b, sb.STATE_DONE), lambda: store.set_note(b, "x"), lambda: store.set_fav(b, True),
                   lambda: store.clear([a]), lambda: store.prune([], ["claude"])):
        with pytest.raises(json_store.StoreUnreadable):
            change()
    assert path.read_bytes() == good[:-9] and len(list(tmp_path.glob("session-board.json.corrupt-*"))) == 1
    path.write_bytes(good)                              # 只是一时没读到 / 用户把它修好了：下一次改动时重新读
    assert store.mark(b, sb.STATE_DONE) is True and set(store.snapshot()) == {a, b}


# ───────────────────────── 归类 ─────────────────────────

def test_a_topic_is_the_ticket_then_the_workspace_then_the_folder():
    assert sb.topic_of("PROJ-1234 fix the parser", "main", "ws", "alpha") == "PROJ-1234"
    assert sb.topic_of("fix the parser", "feature/proj-77-parser", "ws", "alpha") == "PROJ-77"
    assert sb.topic_of("explain SHA-256 and ISO-8601", "release-2026-11", "ws", "alpha") == "ws", "技术名词不是工单号"
    assert sb.topic_of("just a chat", "", "", "alpha") == "alpha" and sb.topic_of("", "", "", "") == ""
    assert sb.parse_key(f"claude_wsl:{SID_A}") == ("claude_wsl", SID_A)
    assert sb.parse_key("claude:../../etc") is None and sb.parse_key(f"other:{SID_A}") is None and sb.parse_key(None) is None


def _scanned(sid, age_days, *, agent="claude_wsl", title="", prompt="", branch="main", cwd="/home/dev/code/alpha"):
    return {"agent": agent, "session_id": sid, "cwd": cwd, "entrypoint": "claude-vscode", "git_branch": branch, "title": title,
            "last_prompt": prompt, "seen": NOW - age_days * DAY, "size": 1000, "path": f"/p/{sid}.jsonl", "distro": "Ubuntu"}


def test_rows_fall_into_sections_by_who_must_act_and_how_long_they_have_been_quiet():
    sids = [f"0000000{i}-0000-4000-8000-000000000000" for i in range(7)]
    scanned = [_scanned(sids[0], 0.1, title="waiting one"), _scanned(sids[1], 0.2, title="busy one"),
               _scanned(sids[2], 1, title="fresh"), _scanned(sids[3], 5, title="this week"), _scanned(sids[4], 20, title="old"),
               _scanned(sids[5], 30, title="parked one"), _scanned(sids[6], 40, title="finished")]
    live = {("claude_wsl", sids[0]): {"phase": "review", "since": NOW - 30}, ("claude_wsl", sids[1]): {"phase": "working", "since": NOW - 5},
            ("claude_wsl", sids[2]): {"phase": "resting", "since": NOW - DAY}}
    decisions = {("claude_wsl", sids[5]): {"state": "parked", "until": NOW + DAY, "note": "after the release", "at": NOW - DAY, "sig": ""},
                 ("claude_wsl", sids[6]): {"state": "done", "until": 0.0, "note": "", "at": NOW - DAY, "sig": ""}}
    out = sb.build(scanned, now=NOW, live=live, decisions=decisions)
    assert [(row["title"], row["section"]) for row in out["rows"]] == [
        ("waiting one", "attention"), ("busy one", "working"), ("fresh", "recent"), ("this week", "week"), ("old", "stale"),
        ("parked one", "parked"), ("finished", "done")]
    assert out["reopened"] == []
    parked = out["rows"][5]
    assert parked["state"] == "parked" and parked["until"] == NOW + DAY and parked["note"] == "after the release"
    assert out["rows"][0]["live"] is True and out["rows"][4]["live"] is False and round(out["rows"][4]["age_days"]) == 20


def test_an_open_but_idle_session_keeps_the_age_of_its_last_activity():
    # 肥鱼一启动就把开着的会话认领成「休息中」，那个阶段的起点是认领的时刻，不是这个对话上次动的时刻。
    idle, busy, asked = (("claude_wsl", f"0000000{i}-0000-4000-8000-000000000000") for i in range(3))
    scanned = [_scanned(idle[1], 20, title="idle"), _scanned(busy[1], 20, title="busy"), _scanned(asked[1], 20, title="asked")]
    live = {idle: {"phase": "resting", "since": NOW - 60}, busy: {"phase": "working", "since": NOW - 60},
            asked: {"phase": "review", "since": NOW - 60}}
    rows = {row["title"]: row for row in sb.build(scanned, now=NOW, live=live)["rows"]}
    assert rows["idle"]["section"] == "stale" and rows["idle"]["seen"] == NOW - 20 * DAY and round(rows["idle"]["age_days"]) == 20
    assert rows["idle"]["live"] is True, "还开着这件事照旧看得出来"
    assert rows["busy"]["section"] == "working" and rows["busy"]["seen"] == NOW - 60, "在跑的：这一回合的起点就是最近一次活动"
    assert rows["asked"]["section"] == "attention" and rows["asked"]["seen"] == NOW - 60


def test_a_session_marked_working_but_silent_for_long_is_waiting_on_the_user():
    # 一个停在「等用户点一下」的弹窗上的工具调用不发任何 hook：肥鱼那一层一直当它在干活，对话记录却一条新的都没有。
    quiet, slow, fresh, unseen, idle = (("claude_wsl", f"0000000{i}-0000-4000-8000-000000000000") for i in range(5))
    limit = sb.QUIET_WORKING_S
    assert limit > 10 * 60, "前台命令最长能跑 10 分钟，这条线得在它之外"
    scanned = [_scanned(quiet[1], (limit + 60) / DAY, title="quiet"), _scanned(slow[1], (limit - 60) / DAY, title="slow"),
               _scanned(fresh[1], 20, title="fresh"), _scanned(idle[1], 20, title="idle")]
    hours_ago = NOW - 4 * 3600
    live = {quiet: {"phase": "working", "since": hours_ago}, slow: {"phase": "working", "since": hours_ago},
            fresh: {"phase": "working", "since": NOW - 60}, unseen: {"phase": "working", "since": hours_ago, "title": "unseen"},
            idle: {"phase": "resting", "since": hours_ago}}
    rows = {row["title"]: row for row in sb.build(scanned, now=NOW, live=live)["rows"]}
    assert rows["quiet"]["section"] == "attention" and rows["quiet"]["stalled"] is True
    assert rows["quiet"]["phase"] == "working" and round(NOW - rows["quiet"]["seen"]) == limit + 60, "阶段和时间照实给，只是换了一栏"
    assert rows["slow"]["section"] == "working" and rows["slow"]["stalled"] is False, "一条命令本来就可能跑这么久"
    assert rows["fresh"]["section"] == "working" and rows["fresh"]["stalled"] is False, "这一回合刚开始"
    assert rows["unseen"]["section"] == "working" and rows["unseen"]["stalled"] is False, "没扫到记录就没有凭据说它没动静"
    assert rows["idle"]["section"] == "stale" and rows["idle"]["stalled"] is False


def test_the_board_knows_when_the_next_working_row_will_count_as_quiet():
    # 一直挂着的看板靠它定闹钟：不然要等别的会话换阶段，那一行才从「在跑」换到「等你」。
    soon, later, unseen, stuck = (("claude_wsl", f"0000000{i}-0000-4000-8000-000000000000") for i in range(4))
    limit = sb.QUIET_WORKING_S
    scanned = [_scanned(soon[1], (limit - 60) / DAY, title="soon"), _scanned(later[1], 120 / DAY, title="later"),
               _scanned(stuck[1], (limit + 60) / DAY, title="stuck"), _scanned(SID_A, 5, title="closed")]
    working = {"phase": "working", "since": NOW - 4 * 3600}
    live = {soon: working, later: working, unseen: {**working, "title": "unseen"}, stuck: working}
    rows = sb.build(scanned, now=NOW, live=live)["rows"]
    wait = sb.next_quiet_check(rows, now=NOW)
    assert 60 < wait <= 63, "最早越线的那一行还差 60 秒；多等一两秒，到点时它确实已经越线"
    again = sb.build(scanned, now=NOW + wait, live={soon: working, later: working})["rows"]
    assert {row["title"]: row["stalled"] for row in again}["soon"] is True
    others = [row for row in rows if row["title"] in ("unseen", "stuck", "closed")]
    assert len(others) == 3 and sb.next_quiet_check(others, now=NOW) == 0, "没扫到记录的、已经算没动静的、没开着的：都不用等"
    assert sb.next_quiet_check([], now=NOW) == 0


def test_rows_that_hold_a_claude_up_are_ranked_by_how_long_they_have_waited():
    # 页面靠这个名次让「等你」的行流动、把等得最久的那一行标成「下一个」：谁算在等人、谁先谁后，只在这里定。
    asked, approve, stuck, due, snoozed, busy, napping, closed = (("claude_wsl", f"0000000{i}-0000-4000-8000-000000000000") for i in range(8))
    limit = sb.QUIET_WORKING_S
    scanned = [_scanned(asked[1], 1, title="asked"), _scanned(approve[1], 1, title="approve"),
               _scanned(stuck[1], (limit + 600) / DAY, title="stuck"), _scanned(due[1], 9, title="due"),
               _scanned(snoozed[1], 9, title="snoozed"), _scanned(busy[1], 1, title="busy"), _scanned(napping[1], 2, title="napping"),
               _scanned(closed[1], 2, title="closed")]
    live = {asked: {"phase": "review", "since": NOW - 300}, approve: {"phase": "waiting", "since": NOW - 60},
            stuck: {"phase": "working", "since": NOW - 3 * 3600}, snoozed: {"phase": "review", "since": NOW - 5 * 3600},
            busy: {"phase": "working", "since": NOW - 5}, napping: {"phase": "resting", "since": NOW - 60}}
    decisions = {due: {"state": "parked", "until": NOW - 6 * 3600, "note": "", "at": NOW - 5 * DAY, "sig": ""},
                 snoozed: {"state": "parked", "until": NOW + DAY, "note": "", "at": NOW - DAY, "sig": ""}}
    rows = sb.build(scanned, now=NOW, live=live, decisions=decisions)["rows"]
    by_title = {row["title"]: row for row in rows}
    assert {title: row["wait"] for title, row in by_title.items()} == {
        "stuck": 1, "asked": 2, "approve": 3, "due": 0, "snoozed": 0, "busy": 0, "napping": 0, "closed": 0}
    assert round(NOW - by_title["stuck"]["seen"]) == limit + 600, "没动静的：从记录不再有新行的那一刻算起"
    assert by_title["asked"]["seen"] == NOW - 300 and by_title["approve"]["seen"] == NOW - 60, "等回复 / 等批准：从换到那个阶段算起"
    assert by_title["due"]["section"] == "attention", "搁置到期的也在「等你」那一栏，但没有 Claude 停着等：不排名次"
    assert by_title["snoozed"]["section"] == "parked", "用户说了过几天再看的：它在等也不排"
    assert sb.waiting_order(rows) == [stuck, asked, approve] == sb.waiting_order(list(reversed(rows)))
    assert sb.waiting_order([]) == [] and all(row["wait"] == 0 for row in sb.build(scanned, now=NOW)["rows"])


def test_rows_that_started_waiting_at_the_same_moment_keep_one_order_whatever_the_scan_order():
    one, two, three = ("claude_wsl", SID_B), ("claude", SID_B), ("claude", SID_A)
    scanned = [_scanned(SID_B, 1), _scanned(SID_B, 1, agent="claude", cwd="C:\\code\\a"), _scanned(SID_A, 1, agent="claude", cwd="C:\\code\\a")]
    live = {key: {"phase": "review", "since": NOW - 120} for key in (one, two, three)}
    expected = [three, two, one]                    # 同一刻开始等：按通道、再按会话 ID
    for order in (scanned, scanned[::-1], [scanned[1], scanned[2], scanned[0]]):
        rows = sb.build(order, now=NOW, live=live)["rows"]
        assert sb.waiting_order(rows) == expected
        assert {(row["agent"], row["session_id"]): row["wait"] for row in rows} == {three: 1, two: 2, one: 3}


def test_a_decision_lapses_when_the_conversation_moves_again_and_a_parked_one_comes_due():
    a, b, c, d = (("claude_wsl", sid) for sid in (SID_A, SID_B, SID_C, "12345678-0000-4000-8000-000000000000"))
    scanned = [_scanned(SID_A, 10, prompt="a new question"), _scanned(SID_B, 10, prompt="same question"),
               _scanned(SID_C, 10), _scanned(d[1], 10)]
    decisions = {a: {"state": "done", "until": 0.0, "note": "keep me", "at": NOW - DAY, "sig": sb.digest("the old question")},
                 b: {"state": "done", "until": 0.0, "note": "", "at": NOW - DAY, "sig": sb.digest("same question")},
                 c: {"state": "parked", "until": NOW - 60, "note": "", "at": NOW - 5 * DAY, "sig": ""},
                 d: {"state": "done", "until": 0.0, "note": "", "at": NOW - DAY, "sig": ""}}
    out = sb.build(scanned, now=NOW, live={d: {"phase": "working", "since": NOW - 1}}, decisions=decisions)
    rows = {(row["agent"], row["session_id"]): row for row in out["rows"]}
    assert rows[a]["state"] == "" and rows[a]["section"] == "stale" and rows[a]["note"] == "keep me", "又问了新问题：完成作废，那句话还在"
    assert rows[b]["state"] == "done" and rows[b]["section"] == "done"
    assert rows[c]["state"] == "due" and rows[c]["section"] == "attention", "搁置到期：回到最上面"
    assert rows[d]["state"] == "" and rows[d]["section"] == "working"
    assert sorted(out["reopened"]) == sorted([a, d])


def test_tabs_workspaces_and_live_only_sessions_are_merged_in():
    key = ("claude_wsl", SID_A)
    out = sb.build([_scanned(SID_A, 1, title="t")], now=NOW, tabs={SID_A: {"label": "multi-repo", "open": True}},
                   workspaces={}, live={("claude", SID_B): {"phase": "working", "title": "brand new", "since": NOW - 3,
                                                            "cwd": "C:\\code\\gamma", "entrypoint": "cli"}})
    rows = {(row["agent"], row["session_id"]): row for row in out["rows"]}
    assert rows[key]["workspace"] == "multi-repo" and rows[key]["tab_open"] is True and rows[key]["topic"] == "multi-repo"
    fresh = rows[("claude", SID_B)]
    assert fresh["title"] == "brand new" and fresh["section"] == "working" and fresh["folder"] == "gamma" and fresh["path"] == ""
    named = sb.build([_scanned(SID_A, 1)], now=NOW, tabs={SID_A: {"label": "from-tab", "open": False}}, workspaces={key: "from-history"})
    assert named["rows"][0]["workspace"] == "from-history", "「最近的对话」里记着的工作区压过状态库猜的"


def test_a_conversation_in_a_claude_worktree_belongs_to_its_repository():
    assert sb.project_of("claude", "C:\\code\\gamma\\.claude\\worktrees\\quick-fix-1a2b3c") == "gamma"
    assert sb.project_of("claude_wsl", "/home/dev/code/alpha/.claude/worktrees/feature-x/") == "alpha"
    assert sb.project_of("claude_wsl", "/home/dev/code/alpha") == "alpha" and sb.project_of("claude", "") == ""
    out = sb.build([_scanned(SID_A, 1, cwd="/home/dev/code/alpha/.claude/worktrees/feature-x")], now=NOW)
    assert out["rows"][0]["topic"] == "alpha" and out["rows"][0]["folder"] == "feature-x"
