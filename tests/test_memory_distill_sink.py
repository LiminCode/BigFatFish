# -*- coding: utf-8 -*-
"""会话记忆蒸馏·第二期——落盘：条目库、CLAUDE.md 受管块、项目 memory 目录、知识库镜像、一条提案落到所有地方。

全在 tmp 目录里；git 用假 runner。
"""
from __future__ import annotations

import datetime as dt
import os
from pathlib import Path

import pytest

from pet import json_store
from pet import memory_distill_run as run
from pet import memory_distill_sink as sink
from pet import personal_vault as pv

NOW = dt.datetime(2026, 10, 31, 21, 40)
PET = r"C:\Users\me\Github\Pet"


def _proposal(title: str, *, action: str = "add", scope: str = "global", project: str = "", replaces: str = "",
              why: str = "因为", how: str = "这样用", evidence=("2026-10-30 Pet：原话",), kind: str = "feedback") -> run.Proposal:
    return run.Proposal(id=run.proposal_id(action, scope, project, title), action=action, scope=scope, project=project,
                        type=kind, title=title, why=why, how=how, evidence=list(evidence), replaces=replaces)


# ---------------------------------------------------------------- 条目库


def test_entries_add_change_retire(tmp_path):
    store = sink.EntriesStore(tmp_path)
    entry, previous = store.apply(_proposal("回复用中文"), NOW)
    assert previous is None and entry.title == "回复用中文" and entry.accepted_at.startswith("2026-10-31T21:40")
    changed, old = store.apply(_proposal("回复用中文，术语保留英文", action="change", replaces="回复用中文", why="", evidence=("新证据",)), NOW)
    assert old.id == entry.id and changed.id == entry.id, "change 保留原 id"
    assert changed.title == "回复用中文，术语保留英文" and changed.why == "因为", "没给 why 就留旧的"
    assert changed.evidence == ["2026-10-30 Pet：原话", "新证据"] and len(changed.history) == 2
    assert len(store.active()) == 1
    orphan, _ = store.apply(_proposal("新标题", action="change", replaces="不存在"), NOW)
    assert orphan.id != entry.id and len(store.active()) == 2, "change 找不到旧条目就当 add"
    retired, _ = store.apply(_proposal("回复用中文，术语保留英文", action="retire"), NOW)
    assert retired.retired and retired.retired_at and len(store.active()) == 1
    assert store.apply(_proposal("没有的", action="retire"), NOW) == (None, None)
    assert store.find("新标题", "global", "") is not None and store.find("新标题", "project", PET) is None


# ---------------------------------------------------------------- CLAUDE.md 受管块


def test_claude_md_block_is_spliced_in_place_and_the_rest_is_untouched(tmp_path):
    path = tmp_path / "CLAUDE.md"
    original = "## 我自己写的\n- 保持原样\n"
    path.write_text(original, encoding="utf-8")
    store = sink.EntriesStore(tmp_path)
    store.apply(_proposal("回复用中文"), NOW)
    store.apply(_proposal("项目里的", scope="project", project=PET), NOW)
    assert sink.write_claude_md(path, store.load(), backup_dir=tmp_path / "bak", now=NOW)
    text = path.read_text(encoding="utf-8")
    assert text.startswith(original + "\n" + sink.BLOCK_START)
    assert "- **回复用中文** — 这样用（因为；依据：2026-10-30 Pet：原话）" in text
    assert "项目里的" not in text, "项目条目不进全局块"
    assert text.rstrip().endswith(sink.BLOCK_END)
    assert list((tmp_path / "bak").glob("CLAUDE.md.*.bak"))[0].read_text(encoding="utf-8") == original
    assert not sink.write_claude_md(path, store.load(), backup_dir=tmp_path / "bak", now=NOW), "没变不写"
    store.apply(_proposal("回复用中文", action="retire"), NOW)
    assert sink.write_claude_md(path, store.load(), now=NOW)
    text2 = path.read_text(encoding="utf-8")
    assert text2.startswith(original + "\n" + sink.BLOCK_START) and "回复用中文" not in text2
    assert text2.count(sink.BLOCK_START) == 1 and text2.count(sink.BLOCK_END) == 1
    assert sink.splice_block("", "B") == "B\n" and sink.splice_block("x\n" + sink.BLOCK_START + "old" + sink.BLOCK_END + "\ny\n", "B") == "x\nB\ny\n"


DAMAGED = {
    "没有结束标记": "mine\n" + sink.BLOCK_START + "\n- old\nmy text after\n",
    "没有开始标记": "mine\n- old\n" + sink.BLOCK_END + "\nmy text after\n",
    "标记反了": "mine\n" + sink.BLOCK_END + "\nmy text\n" + sink.BLOCK_START + "\n",
    "两块": ("mine\n" + sink.BLOCK_START + "\n- a\n" + sink.BLOCK_END + "\nmy text\n") * 2,
}


@pytest.mark.parametrize("original", DAMAGED.values(), ids=DAMAGED.keys())
def test_a_damaged_block_is_refused_and_nothing_is_written(tmp_path, original):
    path = tmp_path / "home" / ".claude" / "CLAUDE.md"
    path.parent.mkdir(parents=True)
    path.write_bytes(original.encode("utf-8"))
    entries = sink.EntriesStore(tmp_path / "store")
    for _ in range(2):                                  # 以前第一次追加一整块，第二次把中间用户写的字删掉
        done = sink.apply_proposal(_proposal("回复用中文"), NOW, entries=entries, home=tmp_path / "home",
                                   backup_dir=tmp_path / "bak")
        assert "CLAUDE.md" in done.error and not done.claude_md
        assert path.read_bytes() == original.encode("utf-8") and entries.load() == []


def test_markers_and_newlines_inside_an_entry_cannot_end_the_block(tmp_path):
    path = tmp_path / "CLAUDE.md"
    store = sink.EntriesStore(tmp_path)
    store.apply(_proposal("别动 " + sink.BLOCK_END, why="第一行\n第二行", how=sink.BLOCK_START, evidence=(f"原话\n{sink.BLOCK_END}",)), NOW)
    assert sink.write_claude_md(path, store.load(), now=NOW)
    text = path.read_text(encoding="utf-8")
    assert text.count(sink.BLOCK_START) == 1 and text.count(sink.BLOCK_END) == 1
    assert "第一行 第二行" in text and len(text.splitlines()) == 5, "一条一行：起、标题、条目、时间、止"
    store.apply(_proposal("第二条"), NOW)
    assert sink.write_claude_md(path, store.load(), now=NOW) and "- **第二条**" in path.read_text(encoding="utf-8")


def test_everything_outside_the_block_and_the_backup_are_byte_identical(tmp_path):
    path, bak = tmp_path / "CLAUDE.md", tmp_path / "bak"
    before, after = "# mine\r\n- one\r\n\r\n\r\n".encode(), "\r\ntail \u2028 line\n\n\n".encode()
    path.write_bytes(before)
    store = sink.EntriesStore(tmp_path)
    store.apply(_proposal("第一条"), NOW)
    assert sink.write_claude_md(path, store.load(), backup_dir=bak, now=NOW)
    first = path.read_bytes()
    assert first.startswith(before + sink.BLOCK_START.encode()) and b"\r\n- **" in first and b"\n" not in first.replace(b"\r\n", b"")
    path.write_bytes(first + after)
    store.apply(_proposal("第二条"), NOW)
    assert sink.write_claude_md(path, store.load(), backup_dir=bak, now=NOW)
    text = path.read_bytes()
    assert text.startswith(before + sink.BLOCK_START.encode()) and text.endswith(sink.BLOCK_END.encode() + b"\r\n" + after)
    backups = [p.read_bytes() for p in bak.glob("CLAUDE.md.*.bak")]
    assert before in backups, "同一秒改两次：最早那份原文留着、逐字节一致"


def test_an_unchanged_block_is_not_rewritten_later(tmp_path):
    path, bak = tmp_path / "CLAUDE.md", tmp_path / "bak"
    path.write_text("mine\n", encoding="utf-8")
    store = sink.EntriesStore(tmp_path)
    store.apply(_proposal("第一条"), NOW)
    assert sink.write_claude_md(path, store.load(), backup_dir=bak, now=NOW)
    assert not sink.write_claude_md(path, store.load(), backup_dir=bak, now=NOW + dt.timedelta(days=3))
    assert len(list(bak.iterdir())) == 1


# ---------------------------------------------------------------- 条目库读不了 / 落盘失败


def test_an_unreadable_store_is_never_overwritten(tmp_path, monkeypatch):
    home = tmp_path / "home"
    entries = sink.EntriesStore(tmp_path / "store")
    kwargs = dict(entries=entries, home=home, backup_dir=tmp_path / "bak")
    sink.apply_proposal(_proposal("第一条"), NOW, **kwargs)
    good, block = entries.path.read_bytes(), (home / ".claude" / "CLAUDE.md").read_bytes()

    def denied(self, *args, **kw):
        if self == entries.path:
            raise PermissionError(13, "locked")
        return real(self, *args, **kw)

    real = Path.read_bytes
    with monkeypatch.context() as patch:                # 读一次没读到（杀毒、同步软件占着）
        patch.setattr(Path, "read_bytes", denied)
        done = sink.apply_proposal(_proposal("第二条"), NOW, **kwargs)
    assert "entries.json" in done.error and entries.path.read_bytes() == good

    for broken in (good[:-20], b"", b'{"other": 1}'):   # 断电写了半截 / 空的 / 形状不对
        entries.path.write_bytes(broken)
        os.utime(entries.path, ns=(10**18, 10**18))     # Windows 的改动时间一格十几毫秒：先后坏成两种样子，时间可以一模一样
        for _ in range(2):
            done = sink.apply_proposal(_proposal("第二条"), NOW, **kwargs)
            assert "entries.json" in done.error and entries.path.read_bytes() == broken
        assert any(p.read_bytes() == broken for p in entries.path.parent.glob("entries.json.corrupt-*"))
        with pytest.raises(json_store.StoreUnreadable):
            entries.load()
    assert (home / ".claude" / "CLAUDE.md").read_bytes() == block, "已经写进 CLAUDE.md 的规矩一条没少"


@pytest.mark.parametrize("scope, broken", [("global", "CLAUDE.md"), ("project", "MEMORY.md")])
def test_a_failed_accept_is_rolled_back_and_the_retry_leaves_one_entry(tmp_path, scope, broken):
    home = tmp_path / "home"
    memory = home / ".claude" / "projects" / run.encode_project_dir(PET) / "memory"
    memory.mkdir(parents=True)
    path = home / ".claude" / "CLAUDE.md" if scope == "global" else memory / "MEMORY.md"
    entries = sink.EntriesStore(tmp_path / "store")
    kwargs = dict(entries=entries, home=home, backup_dir=tmp_path / "bak")
    proposal = _proposal("第一条", scope=scope, project=PET if scope == "project" else "")
    path.write_bytes("自己写的\n".encode("gbk"))          # 不是 UTF-8：解不出来就不碰
    done = sink.apply_proposal(proposal, NOW, **kwargs)
    assert broken in done.error and not done.claude_md and entries.load() == []
    assert path.read_bytes() == "自己写的\n".encode("gbk")
    path.write_text("自己写的\n", encoding="utf-8")
    assert sink.apply_proposal(proposal, NOW, **kwargs).error == ""
    assert sink.apply_proposal(proposal, NOW, **kwargs).error == ""
    assert [e.id for e in entries.load()] == [proposal.id], "同一条再接受一次也只有一条"
    assert path.read_text(encoding="utf-8").count("第一条") == 1


# ---------------------------------------------------------------- 项目 memory 目录


@pytest.mark.parametrize("title", ["use [WIP] tag", "plain"])
def test_the_index_line_is_replaced_in_place_and_other_lines_stay_byte_identical(tmp_path, title):
    index = tmp_path / "MEMORY.md"
    entry = sink.Entry(id="abc123", scope="project", project=PET, type="feedback", title=title, how="one")
    head, tail = "- [mine](a.md) \u2028 x\r\n".encode(), b"\x0c- [b](b.md)\r\n\r\n"
    index.write_bytes(head)
    sink.write_project_entry(tmp_path, entry)
    index.write_bytes(index.read_bytes() + tail)
    entry.how = "two"
    sink.write_project_entry(tmp_path, entry)
    line = f"- [{title}](distill-abc123.md) — two\r\n".encode()
    assert index.read_bytes() == head + line + tail
    sink.remove_project_entry(tmp_path, entry)
    assert index.read_bytes() == head + tail


def test_project_entry_file_and_index_line(tmp_path):
    memory = tmp_path / "memory"
    memory.mkdir()
    (memory / "MEMORY.md").write_text("- [旧的](old.md) — 手写的\n", encoding="utf-8")
    store = sink.EntriesStore(tmp_path)
    entry, _ = store.apply(_proposal("原始候选库放本地", scope="project", project=PET, kind="project"), NOW)
    path = sink.write_project_entry(memory, entry)
    assert path.name == f"distill-{entry.id}.md"
    text = path.read_text(encoding="utf-8")
    assert text.startswith(f"---\nname: distill-{entry.id}\ndescription: 这样用\nmetadata:\n  type: project\n")
    assert "原始候选库放本地\n\n**Why:** 因为\n\n**How to apply:** 这样用\n\n依据（原话）：\n- 2026-10-30 Pet：原话" in text
    index = (memory / "MEMORY.md").read_text(encoding="utf-8")
    assert index == f"- [旧的](old.md) — 手写的\n- [原始候选库放本地](distill-{entry.id}.md) — 这样用\n"
    sink.write_project_entry(memory, entry)
    assert (memory / "MEMORY.md").read_text(encoding="utf-8").count("distill-") == 1, "重写不重复索引"
    assert sink.remove_project_entry(memory, entry) and not path.exists()
    assert (memory / "MEMORY.md").read_text(encoding="utf-8") == "- [旧的](old.md) — 手写的\n"
    assert not sink.remove_project_entry(memory, entry)


# ---------------------------------------------------------------- 知识库镜像


def test_vault_note_is_regenerated_from_entries_and_synced(tmp_path):
    store = sink.EntriesStore(tmp_path)
    store.apply(_proposal("回复用中文"), NOW)
    store.apply(_proposal("候选库放本地", scope="project", project=PET), NOW)
    gone, _ = store.apply(_proposal("老规矩"), NOW)
    store.apply(_proposal("老规矩", action="retire"), NOW)
    vault = tmp_path / "vault"
    path = sink.write_vault_note(vault, store.load(), NOW)
    assert path == vault / "User" / "Claude Memory.md"
    text = path.read_text(encoding="utf-8")
    assert text.startswith("---\nupdated: 2026-10-31 21:40\n")
    assert "## 全局\n\n- **回复用中文** — 这样用" in text and f"## 项目 `{PET}`\n\n- **候选库放本地**" in text
    assert "## 已作废\n\n- ~~老规矩~~（2026-10-31）" in text
    calls: list[list[str]] = []

    def git(repo_dir, args, **_kw):
        calls.append(args)
        return (0, args[-1] + "\0") if args[0] == "diff" else (0, "")

    ok, reason = sink.sync_vault(vault, NOW, run_git=git, token="tok")
    assert ok and reason == ""
    assert calls[0] == ["add", "--", "User/Claude Memory.md"] and calls[2][:3] == ["commit", "-q", "-m"]
    assert calls[2][3:] == ["claude memory: 2026-10-31 21:40", "--", "User/Claude Memory.md"] and calls[-1] == ["push", "-q"]
    assert pv.sync_path(vault, ["0-Inbox/a.md"], "capture: x", run=git, token="") == (True, ""), "随手记还走同一条路"
    assert ["add", "--", "0-Inbox/a.md"] in calls


# ---------------------------------------------------------------- 一条提案落到所有地方


def test_apply_proposal_writes_every_target(tmp_path):
    home = tmp_path / "home"
    (home / ".claude").mkdir(parents=True)
    (home / ".claude" / "CLAUDE.md").write_text("mine\n", encoding="utf-8")
    projects = home / ".claude" / "projects"
    (projects / "c--Users-me-Github-Pet" / "memory").mkdir(parents=True)
    vault = tmp_path / "vault"
    vault.mkdir()
    entries = sink.EntriesStore(tmp_path / "store")
    kwargs = dict(entries=entries, home=home, backup_dir=tmp_path / "store" / "backups", vault_dir=vault)

    done = sink.apply_proposal(_proposal("回复用中文"), NOW, **kwargs)
    assert done.claude_md and done.project_file == "" and done.vault_written and done.error == ""
    assert sink.BLOCK_START in (home / ".claude" / "CLAUDE.md").read_text(encoding="utf-8")
    assert (vault / "User" / "Claude Memory.md").exists()

    done = sink.apply_proposal(_proposal("候选库放本地", scope="project", project=PET + r"\.claude\worktrees\w1"), NOW, **kwargs)
    assert Path(done.project_file).parent == projects / "c--Users-me-Github-Pet" / "memory", "worktree 归主仓库，目录大小写不敏感"
    assert Path(done.project_file).exists() and not done.claude_md

    done = sink.apply_proposal(_proposal("候选库放本地", action="retire", scope="project", project=PET), NOW, **kwargs)
    assert done.removed and not Path(done.project_file).exists()
    missing = sink.apply_proposal(_proposal("没这条", action="retire"), NOW, **kwargs)
    assert missing.error.startswith("没找到") and missing.entry_id == ""

    quiet = sink.apply_proposal(_proposal("不镜像"), NOW, **{**kwargs, "mirror": False})
    assert quiet.claude_md and not quiet.vault_written
