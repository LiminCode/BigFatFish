# -*- coding: utf-8 -*-
"""工作笔记（纯逻辑层 ``pet/work_notes.py``）。

用户 2026-10-15 的需求：随手记一条 Slack 链接 / Jira 链接 / 片段，原文逐字保留；WSL 里的公司
Claude Code 去读那条消息 / 工单，写摘要、定下次提醒；笔记是 Obsidian 风格的 Markdown，存在
公司私有仓库 AI-Base-Memory 的 ``note/`` 目录（本地副本在 Windows，git 从 WSL 跑）。
"""
from __future__ import annotations

import datetime as dt
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from pet import work_notes as wn
from tests.test_vault_sync import _commit_and_push, _git, _write, world  # noqa: F401 - world 是 fixture

NOW = dt.datetime(2026, 10, 15, 19, 40, 0)
SLACK = "https://acme.slack.com/archives/C0123/p1760000000000100"
JIRA = "https://acme.atlassian.net/browse/OPS-1234"


# ---------------------------------------------------------------- 新建一条
def test_a_slack_link_becomes_a_note_with_the_original_kept_verbatim():
    text = f"  {SLACK}\n老板说这个要今天看一下  \n"
    note = wn.new_note(text, NOW)
    assert note.original == text, "原文一个字符都不动"
    assert note.kind == "slack" and note.links == [SLACK]
    assert note.created == "2026-10-15T19:40:00" and note.status == "open"
    assert note.title == "老板说这个要今天看一下", "标题取第一行不是链接的文字"
    assert note.name.startswith("2026-10-15-1940-") and note.name.endswith("老板说这个要今天看一下")
    assert "work/note" in note.tags and "slack" in note.tags


def test_a_jira_link_or_bare_key_is_recognised():
    assert wn.new_note(JIRA, NOW).kind == "jira"
    note = wn.new_note("OPS-1234 需要我评审方案", NOW)
    assert note.kind == "jira" and note.title == "OPS-1234 需要我评审方案"


def test_plain_text_without_links_is_just_text():
    note = wn.new_note("周五前把季度报告发给 Amy", NOW)
    assert note.kind == "text" and note.links == [] and note.title == "周五前把季度报告发给 Amy"


def test_a_link_only_note_gets_a_generic_title():
    assert wn.new_note(SLACK, NOW).title == "Slack 消息"
    assert wn.new_note(JIRA, NOW).title == "Jira OPS-1234"


def test_file_names_are_safe_and_short():
    name = wn.new_note("a/b\\c:d*e?f\"g<h>i|j " + "很长" * 40, NOW).name
    assert not any(ch in name for ch in '/\\:*?"<>|')
    assert len(name) <= 16 + wn.MAX_SLUG_CHARS


# ---------------------------------------------------------------- Markdown 往返
def test_render_and_parse_round_trip_keeps_every_field():
    note = wn.new_note(f"{JIRA}\n等 Bob 回复 \"方案 B\"", NOW)
    note = wn.apply_summary(note, wn.SummaryResult(
        ok=True, summary="OPS-1234 在等 Bob 的回复", details="- 工单状态：In Review\n- 负责人：Bob",
        remind_at="2026-10-16T09:00:00", reason="明早上班先看看 Bob 回了没有", tags=["jira", "ops"]), NOW)
    text = wn.render(note)
    assert text.startswith("---\n") and "\n## 原文\n" in text and "\n## AI 摘要\n" in text and "\n## 提醒\n" in text
    assert note.original.strip() in text
    back = wn.parse(text, note.name)
    assert back == note


def test_parse_tolerates_a_note_edited_by_hand_in_obsidian():
    text = (
        "---\n"
        "created: 2026-10-15T19:40:00\n"
        "title: 手改过的标题\n"
        "kind: text\n"
        "status: done\n"
        "tags:\n  - work/note\n  - 随手\n"
        "---\n"
        "# 手改过的标题\n\n"
        "## 原文\n\n原文第一行\n\n原文第二行 [[某个笔记]] #tag\n\n"
        "## AI 摘要\n\n**一句话**\n\n- 要点 1\n\n"
        "## 提醒\n\n（无）\n"
    )
    note = wn.parse(text, "2026-10-15-1940-x")
    assert note.title == "手改过的标题" and note.status == "done" and note.tags == ["work/note", "随手"]
    assert note.original == "原文第一行\n\n原文第二行 [[某个笔记]] #tag"
    assert note.summary == "一句话" and note.details == "- 要点 1"
    assert note.remind_at == "" and note.links == []


_BY_HAND = (
    "---\n"
    "created: 2026-10-15T19:40:00\n"
    "title: 登录报错\n"
    "aliases: [login, 登录]\n"
    "status: open\n"
    "remind_at: \"\"\n"
    "tags: [work/note, 随手]\n"
    "cssclasses:\n- wide\n"
    "---\n"
    "# 登录报错\n\n"
    "## 原文\n\n有人报了个错\n\n## 复现步骤\n\n1. 点登录\n\n## 提醒\n\n原文里自己的提醒\n\n"
    "## AI 摘要\n\n（还没有总结）\n\n"
    "## 提醒\n\n（无）\n我自己加的一句\n\n"
    "## 我的补充\n\n周三问过了\n"
)


@pytest.mark.parametrize("eol", ["\n", "\r\n"])
def test_writing_a_note_back_keeps_everything_the_user_wrote(tmp_path, eol):
    """原文里可以有「## 」标题；用户在 Obsidian 里加的小节、frontmatter 键、列表写法都留着：每一行原样，只有该变的几行变。"""
    path = tmp_path / "n.md"
    path.write_bytes(_BY_HAND.replace("\n", eol).encode("utf-8"))
    note = wn.load(tmp_path, "n")
    assert note.original == "有人报了个错\n\n## 复现步骤\n\n1. 点登录\n\n## 提醒\n\n原文里自己的提醒"
    assert note.tags == ["work/note", "随手"] and note.summary == ""

    wn.save(tmp_path, wn.snooze(note, 60, NOW))
    wn.save(tmp_path, wn.apply_summary(wn.load(tmp_path, "n"), wn.SummaryResult(
        ok=True, title="登录 500", summary="登录接口报 500", details="- 找人看日志", remind_at="2026-10-16T09:00:00",
        reason="明早看", tags=["bug"], model="m"), NOW))
    wn.save(tmp_path, wn.finish(wn.load(tmp_path, "n")))
    text = path.read_bytes().decode("utf-8")
    assert text.count("\n") == text.count(eol), "换行符没有变成混着的"
    after, before = text.split(eol), _BY_HAND.split("\n")
    gone = [line for line in before if line not in after]
    assert gone == ["title: 登录报错", "status: open", "tags: [work/note, 随手]", "# 登录报错", "（还没有总结）"]
    assert text.replace(eol, "\n").endswith("## AI 摘要\n\n**登录接口报 500**\n\n- 找人看日志\n\n"
                                            "## 提醒\n\n（无）\n我自己加的一句\n\n## 我的补充\n\n周三问过了\n")
    back = wn.load(tmp_path, "n")
    assert (back.title, back.status, back.tags, back.original) == ("登录 500", "done", ["work/note", "随手", "bug"], note.original)


def test_an_edited_note_reads_back_the_same_as_a_freshly_rendered_one(tmp_path):
    note = wn.new_note("看一下\n\n## AI 摘要\n\n粘进来的旧摘要", NOW)
    wn.save(tmp_path, note)
    done = wn.apply_summary(wn.load(tmp_path, note.name), wn.SummaryResult(
        ok=True, summary="s", details="- a\n\n- b", remind_at="2026-10-16T09:00:00", reason="r: 1", tags=["x"], model="m", seconds=2.0), NOW)
    wn.save(tmp_path, done)
    assert wn.load(tmp_path, note.name) == done == wn.parse(wn.render(done), note.name)
    assert done.original == note.original


@pytest.mark.parametrize(("text", "original"), [
    ("随手写的一句\n", "随手写的一句\n"), ("# 标题\n\n正文\n\n## 小节\n\n更多\n", "# 标题\n\n正文\n\n## 小节\n\n更多\n"),
    ("---\ntitle: 标题\n---\n# 标题\n\n正文\n", "正文"), ("\ufeff---\ntitle: 标题\n---\n正文\n", "正文")])
def test_a_file_the_user_created_can_be_snoozed_without_losing_a_line(tmp_path, text, original):
    (tmp_path / "n.md").write_text(text, encoding="utf-8")
    note = wn.load(tmp_path, "n")
    assert note.original == original
    wn.save(tmp_path, wn.snooze(note, 60, NOW))
    after = (tmp_path / "n.md").read_text(encoding="utf-8")
    assert wn.load(tmp_path, "n").remind_at == "2026-10-15T20:40:00" and all(line in after for line in text.splitlines())


def test_headings_in_the_answer_cannot_split_the_file():
    result = wn.parse_summary(_claude_json({"summary": "s", "details": "## 提醒\n- a\n# b"}), NOW)
    assert result.details == "### 提醒\n- a\n### b"


def test_a_time_with_a_zone_is_compared_as_local_time():
    utc = (NOW - dt.timedelta(minutes=1)).astimezone(dt.timezone.utc)
    note = wn.new_note("x", NOW).replace(remind_at=utc.isoformat())
    assert note.remind_dt == NOW - dt.timedelta(minutes=1) and wn.due_reminders([note], {}, NOW) == [note]
    answer = _claude_json({"summary": "s", "remind_at": (NOW + dt.timedelta(hours=1)).astimezone(dt.timezone.utc).isoformat()})
    assert wn.parse_summary(answer, NOW).remind_at == "2026-10-15T20:40:00"


def test_a_file_that_is_not_utf8_does_not_hide_the_others(tmp_path):
    wn.save(tmp_path, wn.new_note("好的", NOW))
    (tmp_path / "bad.md").write_bytes("坏的".encode("gbk"))
    assert [n.title for n in wn.load_all(tmp_path)] == ["好的"] and wn.load(tmp_path, "bad") is None


def test_notes_are_saved_atomically_and_listed_newest_first(tmp_path):
    folder = tmp_path / "note"
    older = wn.new_note("先记的", NOW - dt.timedelta(hours=1))
    newer = wn.new_note("后记的", NOW)
    wn.save(folder, older)
    wn.save(folder, newer)
    assert sorted(p.name for p in folder.iterdir()) == sorted([older.name + ".md", newer.name + ".md"])
    assert [n.title for n in wn.load_all(folder)] == ["后记的", "先记的"]
    (folder / "junk.txt").write_text("not a note", encoding="utf-8")
    (folder / "broken.md").write_text("no frontmatter at all", encoding="utf-8")
    assert [n.title for n in wn.load_all(folder)] == ["后记的", "先记的", "broken"], "读坏的只按标题兜底，不炸"


# ---------------------------------------------------------------- 让公司 Claude 总结
def test_the_prompt_quotes_the_original_and_asks_for_json_only():
    note = wn.new_note(f"{SLACK}\n看一下这个线程", NOW)
    prompt = wn.build_prompt(note, NOW)
    assert note.original in prompt and "2026-10-15 19:40" in prompt
    assert "JSON" in prompt and "remind_at" in prompt and "只读" in prompt
    assert '"title"' in prompt, "用户 2026-10-16：总结回来后标题要换成内容的概括，所以要向 Claude 要一个标题"


def test_the_answer_may_carry_a_title_that_replaces_the_placeholder_one():
    """「Slack 消息」「Steven Lin [6:57 PM]」这类标题区分度不够：总结回来后用 Claude 给的标题；文件名不变。"""
    out = _claude_json({"summary": "s", "title": "  网关仍连 prod：删 prod token 后复查  ", "remind_at": None})
    result = wn.parse_summary(out, NOW)
    assert result.ok and result.title == "网关仍连 prod：删 prod token 后复查"
    assert wn.parse_summary(_claude_json({"summary": "s", "title": "x" * 99}), NOW).title == "x" * wn.MAX_TITLE_CHARS
    assert wn.parse_summary(_claude_json({"summary": "s"}), NOW).title == ""

    note = wn.new_note(f"{SLACK}", NOW)
    assert note.title == "Slack 消息"
    done = wn.apply_summary(note, result, NOW)
    assert done.title == "网关仍连 prod：删 prod token 后复查" and done.name == note.name
    assert wn.parse(wn.render(done), done.name).title == done.title, "新标题进 frontmatter 和一级标题"
    kept = wn.apply_summary(note, wn.SummaryResult(ok=True, summary="s"), NOW)
    assert kept.title == "Slack 消息", "Claude 没给标题就保留原来的"


def _claude_json(payload: dict) -> str:
    return "junk from login shell\n" + json.dumps({"result": json.dumps(payload, ensure_ascii=False),
                                                 "subtype": "success", "num_turns": 5})


def test_a_good_answer_fills_summary_reminder_and_tags():
    out = _claude_json({"summary": "等 Bob 回复", "details": "- 状态 In Review", "remind_at": "2026-10-16T09:00",
                        "reason": "明早看", "tags": ["Jira", " ops ", "", "x" * 50]})
    result = wn.parse_summary(out, NOW)
    assert result.ok and result.summary == "等 Bob 回复" and result.details == "- 状态 In Review"
    assert result.remind_at == "2026-10-16T09:00:00" and result.reason == "明早看"
    assert result.tags == ["jira", "ops", "x" * wn.MAX_TAG_CHARS] and result.turns == 5


def test_model_tokens_and_cost_come_from_the_result_record():
    """用户 2026-10-15：每条笔记要能看到用了哪个模型、多少 token。字段来自 claude -p 的 modelUsage / total_cost_usd。"""
    record = {"result": json.dumps({"summary": "s", "remind_at": None}), "subtype": "success", "num_turns": 2,
              "total_cost_usd": 0.0283158,
              "modelUsage": {"claude-sonnet-5-5": {"inputTokens": 2, "outputTokens": 4, "cacheReadInputTokens": 28278,
                                                   "cacheCreationInputTokens": 6361, "costUSD": 0.0283158}}}
    result = wn.parse_summary(json.dumps(record), NOW)
    assert result.ok and result.model == "claude-sonnet-5-5"
    assert result.tokens_in == 2 + 28278 + 6361 and result.tokens_out == 4 and result.cost_usd == pytest.approx(0.0283158)

    note = wn.apply_summary(wn.new_note("x", NOW), wn.SummaryResult(ok=True, summary="s", model="claude-sonnet-5-5",
                                                                   tokens_in=34641, tokens_out=4, cost_usd=0.0283158,
                                                                   seconds=9.7), NOW)
    back = wn.parse(wn.render(note), note.name)
    assert (back.model, back.tokens_in, back.tokens_out, back.seconds) == ("claude-sonnet-5-5", 34641, 4, 9.7)
    assert back.cost_usd == pytest.approx(0.0283158, abs=1e-6)
    assert "model: claude-sonnet-5-5" in wn.render(note) and "tokens_in: 34641" in wn.render(note)
    assert "tokens_in" not in wn.render(wn.new_note("y", NOW)), "没总结过的不写用量字段"
    assert wn.usage_of({"usage": {"input_tokens": 5, "output_tokens": 7}}) == ("", 5, 7, 0.0), "没有 modelUsage 时退回 usage"


def test_a_reminder_in_the_past_or_malformed_is_dropped():
    assert wn.parse_summary(_claude_json({"summary": "s", "remind_at": "2026-10-15T08:00"}), NOW).remind_at == ""
    assert wn.parse_summary(_claude_json({"summary": "s", "remind_at": "下周吧"}), NOW).remind_at == ""
    assert wn.parse_summary(_claude_json({"summary": "s", "remind_at": None}), NOW).remind_at == ""


def test_failures_are_folded_into_an_error():
    assert "没有返回结果" in wn.parse_summary("", NOW).error
    assert "不是约定的 JSON" in wn.parse_summary(_claude_json_text("随便说两句"), NOW).error
    assert wn.parse_summary(_claude_json({"error": "Slack 读不到"}), NOW).error == "Slack 读不到"


def _claude_json_text(text: str) -> str:
    return json.dumps({"result": text, "subtype": "success"})


def test_summarize_runs_claude_in_wsl_with_read_only_tools_and_the_prompt_on_stdin():
    calls = []

    def run(args, *, input_text=None, timeout=None):
        calls.append((args, input_text, timeout))
        return 0, _claude_json({"summary": "ok", "remind_at": None})

    note = wn.new_note("看看", NOW)
    result = wn.summarize(note, NOW, "sonnet", run=run, clock=iter([10.0, 52.5]).__next__)
    assert result.ok and result.seconds == 42.5
    (args, prompt, timeout), = calls
    assert args[:3] == ["-e", "bash", "-lc"] and " claude -p " in args[-1] and "--tools ''" in args[-1]
    assert "slack_read_thread" in args[-1] and "getJiraIssue" in args[-1] and "slack_send_message" in args[-1]
    assert note.original in prompt and timeout == wn.CLAUDE_TIMEOUT_S


def test_without_wsl_summarize_says_so():
    result = wn.summarize(wn.new_note("x", NOW), NOW, "sonnet", run=lambda *a, **k: (127, ""))
    assert not result.ok and "WSL" in result.error


def test_apply_summary_keeps_the_original_and_records_when():
    note = wn.new_note("原文", NOW)
    done = wn.apply_summary(note, wn.SummaryResult(ok=True, summary="摘要", details="- a", remind_at="2026-10-16T09:00:00",
                                                   reason="r", tags=["jira"]), NOW)
    assert done.original == "原文" and done.summary == "摘要" and done.summarized_at == "2026-10-15T19:40:00"
    assert done.remind_at == "2026-10-16T09:00:00" and done.tags == ["work/note", "jira"]
    failed = wn.apply_summary(note, wn.SummaryResult(error="boom"), NOW)
    assert failed == note, "失败不动笔记"


# ---------------------------------------------------------------- 提醒
def test_due_reminders_are_open_notes_whose_time_has_come_and_not_yet_alerted():
    a = wn.new_note("a", NOW).replace(remind_at="2026-10-15T19:30:00")
    b = wn.new_note("b", NOW).replace(remind_at="2026-10-15T20:00:00")
    c = wn.new_note("c", NOW).replace(remind_at="2026-10-15T19:00:00", status="done")
    d = wn.new_note("d", NOW).replace(remind_at="2026-10-15T19:00:00")
    state = {"alerted": {d.name: "2026-10-15T19:00:00"}}
    assert [n.name for n in wn.due_reminders([a, b, c, d], state, NOW)] == [a.name]
    wn.mark_alerted(state, a)
    assert wn.due_reminders([a, b, c, d], state, NOW) == []
    assert wn.due_reminders([a.replace(remind_at="2026-10-15T19:35:00")], state, NOW), "改了时间就算新的一次"


def test_snooze_and_finish():
    note = wn.new_note("a", NOW).replace(remind_at="2026-10-15T19:30:00")
    later = wn.snooze(note, 60, NOW)
    assert later.remind_at == "2026-10-15T20:40:00" and later.status == "open" and "稍后" in later.reason
    assert wn.finish(note).status == "done" and wn.finish(note).remind_at == ""


# ---------------------------------------------------------------- git（从 WSL 跑）与路径
def test_windows_paths_become_mnt_paths_for_wsl():
    assert wn.wsl_path(r"C:\Users\me\WorkSpace\AI-Base-Memory") == "/mnt/c/Users/me/WorkSpace/AI-Base-Memory"
    assert wn.wsl_path("D:/x y/z") == "/mnt/d/x y/z"
    assert wn.wsl_path("/home/me/repo") == "/home/me/repo"


def _bash() -> str:
    """git 自带的那个 bash；Windows 上 PATH 里的 ``bash`` 可能是 WSL 的，不能用。"""
    if sys.platform != "win32":
        return shutil.which("bash") or ""
    for folder in Path(shutil.which("git") or "").parents:
        if (folder / "bin" / "bash.exe").exists():
            return str(folder / "bin" / "bash.exe")
    return ""


@pytest.fixture
def notes_repo(world):  # noqa: F811
    """笔记仓库的两个克隆，命令真的在 bash 里跑一遍。``sync(...)`` / ``pull()`` 对着 ``world.mine``。"""
    bash = _bash()
    if not bash:
        pytest.skip("没有 bash")

    def run(args, *, input_text=None, timeout=None):
        proc = subprocess.run([bash, "-c", re.sub(r"/mnt/([a-z])/", r"/\1/", args[-1])], capture_output=True, timeout=60)
        return proc.returncode, proc.stdout.decode("utf-8", "replace")

    settings = {"repo_dir": str(world.mine)}
    world.sync_notes = lambda message="note: 加一条": wn.sync(settings, message, run=run)
    world.pull_notes = lambda: wn.pull(settings, run=run)
    return world


def test_sync_commits_only_the_note_folders_and_brings_in_the_remote(notes_repo):
    world = notes_repo
    _commit_and_push(world.cloud, "Notes/b.md", "from the other machine\n")
    _write(world.mine, "note/n.md", "a note\n")                      # slack/ 和 .obsidian/ 都还不存在
    _write(world.mine, "INDEX.md", "# index\nstill writing\n")
    _git(world.mine, "add", "INDEX.md")
    assert world.sync_notes()[0]
    assert world.remote_log()[:2] == ["note: 加一条", "from the cloud"]
    assert _git(world.remote, "show", "--name-only", "--format=", "main") == "note/n.md"
    assert "still writing" in (world.mine / "INDEX.md").read_text(encoding="utf-8") and (world.mine / "Notes/b.md").exists()
    (world.mine / "note/n.md").unlink()
    assert world.sync_notes("note: 删除") == (True, "") and world.remote_log()[0] == "note: 删除"
    assert world.sync_notes() == (True, "") and world.pull_notes() == (True, ""), "没有变化不提交，也不算失败"


def test_a_conflict_in_a_note_is_backed_out_and_the_next_note_is_not_swept_into_it(notes_repo):
    world = notes_repo
    _commit_and_push(world.cloud, "note/n.md", "theirs\n")
    _write(world.mine, "note/n.md", "ours\n")
    for _again in range(2):
        ok, reason = world.sync_notes()
        assert not ok and "冲突" in reason
        assert (world.mine / "note/n.md").read_text(encoding="utf-8") == "ours\n" and not (world.mine / ".git/rebase-merge").exists()
        assert _git(world.mine, "rev-parse", "--abbrev-ref", "HEAD") == "main"
        _write(world.mine, "note/n2.md", "the next note\n")
    assert _git(world.remote, "show", "main:note/n.md") == "theirs"


def test_a_rebase_in_progress_and_a_colliding_edit_stop_the_sync_before_anything_moves(notes_repo):
    world = notes_repo
    _commit_and_push(world.cloud, "Notes/a.md", "line one\nTHEIRS\nline three\n")
    _write(world.mine, "Notes/a.md", "line one\nOURS\nline three\n")
    ok, reason = world.pull_notes()
    assert not ok and "没提交的改动" in reason and "OURS\n" in (world.mine / "Notes/a.md").read_text(encoding="utf-8")
    assert _git(world.mine, "stash", "list") == ""
    _git(world.mine, "commit", "-qam", "ours")
    subprocess.run(["git", "-C", str(world.mine), "pull", "-q", "--rebase"], capture_output=True)
    _write(world.mine, "note/n.md", "a note\n")
    before = _git(world.mine, "status", "--porcelain")
    for ok, reason in (world.sync_notes(), world.pull_notes()):
        assert not ok and "没做完" in reason
    assert _git(world.mine, "status", "--porcelain") == before and (world.mine / ".git/rebase-merge").exists()


def test_sync_reports_git_failures_with_the_tail_of_the_output():
    ok, out = wn.sync({"repo_dir": r"C:\r"}, "m", run=lambda *a, **k: (1, "fatal: could not read from remote"))
    assert not ok and "could not read" in out
    ok, out = wn.sync({"repo_dir": r"C:\r"}, "m", run=lambda *a, **k: (127, ""))
    assert not ok and "WSL" in out


# ---------------------------------------------------------------- Obsidian
def test_obsidian_uri_points_into_the_registered_vault(tmp_path):
    repo = tmp_path / "AI-Base-Memory"
    vaults = {"abc": {"path": str(repo)}, "def": {"path": str(tmp_path / "Other")}}
    note = wn.new_note("x", NOW)
    uri = wn.obsidian_uri(str(repo).upper(), note, vaults)
    assert uri.startswith("obsidian://open?vault=AI-Base-Memory&file=note%2F2026-10-15-1940-")
    assert wn.obsidian_uri(str(tmp_path / "nope"), note, vaults) == "", "没登记成库就给空，让调用方退回打开文件夹"


def test_obsidian_vaults_are_read_from_the_app_config(tmp_path, monkeypatch):
    cfg = tmp_path / "obsidian" / "obsidian.json"
    cfg.parent.mkdir()
    cfg.write_text(json.dumps({"vaults": {"a1": {"path": "C:\\v", "ts": 1}}}), encoding="utf-8")
    monkeypatch.setenv("APPDATA", str(tmp_path))
    assert wn.obsidian_vaults() == {"a1": {"path": "C:\\v", "ts": 1}}
    cfg.write_text("{broken", encoding="utf-8")
    assert wn.obsidian_vaults() == {}


# ---------------------------------------------------------------- 配置
def test_settings_have_safe_defaults(tmp_path, monkeypatch):
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    settings = wn.normalize(None)
    assert settings == {"enabled": True, "repo_dir": str(tmp_path / "WorkSpace" / "AI-Base-Memory"), "model": "sonnet",
                        "effort": "high", "prompt_zh": "", "prompt_en": ""}
    assert wn.normalize({"enabled": 0, "repo_dir": " D:\\x ", "model": "bad model!"}) == {
        "enabled": False, "repo_dir": "D:\\x", "model": "sonnet", "effort": "high", "prompt_zh": "", "prompt_en": ""}
    assert wn.notes_dir(settings) == tmp_path / "WorkSpace" / "AI-Base-Memory" / "note"


@pytest.mark.parametrize("value", ["", None, 5, [], {"repo_dir": ""}])
def test_bad_settings_fall_back_to_defaults(value):
    assert wn.normalize(value)["repo_dir"] == wn.default_repo_dir()
