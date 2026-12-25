# -*- coding: utf-8 -*-
"""会话记忆蒸馏——落盘：接受了的提案写到以后的 Claude 一定会读的地方，并镜像进知识库。

三个落点（用户 2026-10-30 拍板）：

1. **全局**：``~/.claude/CLAUDE.md`` 里一个**受管区块**（起止注释标记）。机器只改块内，块外一个字不动；
   每次改之前把整个文件备份到候选库目录下的 ``backups/``。
2. **项目**：那个项目的 ``~/.claude/projects/<编码>/memory/`` 目录——一条一个文件（``distill-<id>.md``，
   和我手写的记忆同一种 frontmatter），``MEMORY.md`` 加一行索引。worktree 的会话归主仓库。
3. **镜像**：个人知识库 AI-Base 里的 ``User/Claude Memory.md``，整篇由条目库重新生成，commit + push。

条目库 ``entries.json`` 是唯一真相：CLAUDE.md 的块和知识库里的那篇都是从它渲染出来的，所以 change / retire
能真的改掉旧内容，而不是往后追加。
"""
from __future__ import annotations

import contextlib
import dataclasses
import datetime as dt
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable

from . import json_store
from . import memory_distill as md
from . import memory_distill_run as run
from .i18n import t
from . import personal_vault as pv

ENTRIES_FILE = "entries.json"
WORK_ENTRIES_FILE = "entries-work.json"
BACKUP_DIR = "backups"
BLOCK_START = "<!-- big-fat-fish:memory-distill:start -->"
BLOCK_END = "<!-- big-fat-fish:memory-distill:end -->"
VAULT_NOTE = "User/Claude Memory.md"
WORK_VAULT_DIR = "memory"                         # 公司侧知识库副本（AI-Base-Memory）里放这篇的目录
WORK_VAULT_NOTE = f"{WORK_VAULT_DIR}/Claude Memory.md"
_VAULT_INTRO = "同一份内容写在 `~/.claude/CLAUDE.md` 的受管块（全局）和各项目的 memory 目录（项目）里，这篇是镜像，供回看与检索。"
WORK_VAULT_INTRO = ("这些是公司侧的条目：同一份内容写在 WSL 里 `~/.claude/CLAUDE.md` 的受管块（全局）和 WSL 里各项目的 "
                    "memory 目录（项目）里，这篇是镜像，供回看与检索。")
INDEX_FILE = "MEMORY.md"
FILE_PREFIX = "distill-"
MAX_DESCRIPTION = 120


class Refused(ValueError):
    """这个文件不敢动（受管块的标记不成对、不是 UTF-8）：一个字节都没写；消息是给人看的原因。"""


@dataclass
class Entry:
    id: str
    scope: str
    project: str
    type: str
    title: str
    why: str = ""
    how: str = ""
    evidence: list[str] = field(default_factory=list)
    accepted_at: str = ""
    updated_at: str = ""
    retired: bool = False
    retired_at: str = ""
    history: list[str] = field(default_factory=list)      # 改过它的提案 id

    def to_dict(self) -> dict:
        return dataclasses.asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "Entry":
        known = {f.name for f in dataclasses.fields(cls)}
        clean = {k: v for k, v in (data or {}).items() if k in known}
        for name in ("id", "scope", "project", "type", "title"):
            clean.setdefault(name, "")
        if not isinstance(clean.get("evidence"), list):
            clean["evidence"] = []
        if not isinstance(clean.get("history"), list):
            clean["history"] = []
        return cls(**clean)

    @property
    def file_name(self) -> str:
        return f"{FILE_PREFIX}{self.id}.md"

    @property
    def description(self) -> str:
        text = " ".join((self.how or self.why or self.title).split())
        return text if len(text) <= MAX_DESCRIPTION else text[:MAX_DESCRIPTION - 1] + "…"


class EntriesStore:
    """``<root>/entries.json``：接受了的条目（含作废的，留历史）。公司侧另有一份 ``entries-work.json``——
    个人侧的 CLAUDE.md 块和知识库那篇都是从条目库整篇渲染的，两侧的条目不能放在一个文件里。"""

    def __init__(self, root: Path | str, side: str = md.SIDE_PERSONAL) -> None:
        self.side = side
        self.path = Path(root) / (WORK_ENTRIES_FILE if side == md.SIDE_WORK else ENTRIES_FILE)

    def load(self) -> list[Entry]:
        """文件不存在是空表；在但读不了抛 ``json_store.StoreUnreadable``——当成空的，下一次保存就把整份条目清了。"""
        return [Entry.from_dict(i) for i in json_store.load_rows(self.path, "items", bare_list=True)]

    def save(self, items: Iterable[Entry]) -> None:
        json_store.save(self.path, {"items": [e.to_dict() for e in items]})

    def active(self, scope: str | None = None, project: str | None = None) -> list[Entry]:
        items = [e for e in self.load() if not e.retired]
        if scope is not None:
            items = [e for e in items if e.scope == scope]
        if project is not None:
            items = [e for e in items if e.project.lower() == project.lower()]
        return items

    def find(self, title: str, scope: str, project: str) -> Entry | None:
        """按标题找（同作用域、同项目；大小写与空白不敏感）；change / retire 用。"""
        wanted = " ".join(str(title or "").split()).lower()
        if not wanted:
            return None
        for entry in self.active(scope, run.repo_root(project) if scope == "project" else ""):
            if " ".join(entry.title.split()).lower() == wanted:
                return entry
        return None

    def apply(self, proposal: run.Proposal, now: dt.datetime) -> tuple[Entry | None, Entry | None]:
        """把一条接受了的提案并进条目库。返回 (现在这条, 之前那条或 None)；retire 找不到旧条目时返回 (None, None)。"""
        stamp = now.isoformat(timespec="seconds")
        items = self.load()
        previous = self.find(proposal.replaces or proposal.title, proposal.scope, proposal.project)
        if proposal.action == "retire":
            if previous is None:
                return None, None
            for index, entry in enumerate(items):
                if entry.id == previous.id:
                    items[index] = dataclasses.replace(entry, retired=True, retired_at=stamp,
                                                       history=[*entry.history, proposal.id])
                    self.save(items)
                    return items[index], previous
            return None, None
        if proposal.action == "change" and previous is not None:
            for index, entry in enumerate(items):
                if entry.id == previous.id:
                    items[index] = dataclasses.replace(
                        entry, title=proposal.title, why=proposal.why or entry.why, how=proposal.how or entry.how,
                        type=proposal.type or entry.type, evidence=[*entry.evidence, *proposal.evidence][-6:],
                        updated_at=stamp, history=[*entry.history, proposal.id])
                    self.save(items)
                    return items[index], previous
        entry = Entry(id=proposal.id, scope=proposal.scope, project=run.repo_root(proposal.project), type=proposal.type,
                      title=proposal.title, why=proposal.why, how=proposal.how, evidence=list(proposal.evidence),
                      accepted_at=stamp, updated_at=stamp, history=[proposal.id])
        for index, old in enumerate(items):
            if old.id == entry.id:                   # 同一条再接受一次（上次只落成一半，或作废过又提出来）：换掉，不多出一条
                items[index] = dataclasses.replace(entry, history=[*old.history, proposal.id])
                self.save(items)
                return items[index], old
        items.append(entry)
        self.save(items)
        return entry, None


# ---------------------------------------------------------------- 全局 CLAUDE.md 受管块


def _one_line(text: str) -> str:
    """放进受管块里的字：收成一行，注释起头拆开——条目里引用了起止标记时，块不会在半路被当成结束。"""
    return " ".join(str(text or "").split()).replace("<!--", "<! --")


def render_block(entries: Iterable[Entry]) -> str:
    """受管块全文（含起止标记）。没有条目也留着空块，这样下次知道往哪写。

    末尾的「更新」写的是条目最后一次变化的时刻，不是写文件的时刻：内容没变，渲染出来就逐字相同，不必再写一次。"""
    lines = [BLOCK_START,
             "## 会话里定下的规矩（大肥鱼「会话记忆蒸馏」维护，每条经本人审核；要改请在肥鱼里改，别直接编辑这一段）"]
    changed = ""
    for entry in entries:
        if entry.scope != "global":
            continue
        changed = max(changed, entry.updated_at, entry.retired_at)
        if entry.retired:
            continue
        line = f"- **{_one_line(entry.title)}**"
        if entry.how:
            line += f" — {_one_line(entry.how)}"
        tail = []
        if entry.why:
            tail.append(_one_line(entry.why))
        if entry.evidence:
            tail.append(f"依据：{_one_line(entry.evidence[0])}")
        if tail:
            line += f"（{'；'.join(tail)}）"
        lines.append(line)
    if changed:
        lines.append(f"<!-- 更新：{changed[:16].replace('T', ' ')} -->")
    lines.append(BLOCK_END)
    return "\n".join(lines)


def _newline(text: str) -> str:
    """这个文件用的换行：多数是 CRLF 就跟着用 CRLF。"""
    return "\r\n" if text.count("\r\n") * 2 > text.count("\n") else "\n"


def splice_block(original: str, block: str) -> str:
    """把受管块放进 CLAUDE.md：已有就原位替换，没有就追加到末尾（空一行）。块外一个字不动。

    标记只认「一个起、后面一个止」或「一个都没有」。别的样子（少一个、反了、有两块）说不清哪些字是用户写的，
    抛 ``Refused``：猜错就会删掉用户自己的内容。"""
    newline = _newline(original)
    block = block.replace("\n", newline)
    start, end = original.find(BLOCK_START), original.find(BLOCK_END)
    if start < 0 and end < 0:
        gap = "" if not original or original.endswith(newline * 2) else newline if original.endswith("\n") else newline * 2
        return original + gap + block + newline
    if original.count(BLOCK_START) != 1 or original.count(BLOCK_END) != 1 or end < start:
        raise Refused(t("distill.sink.block_damaged"))
    return original[:start] + block + original[end + len(BLOCK_END):]


def _read_exact(path: Path) -> str:
    """文件全文，换行原样保留；不存在是空串。不是 UTF-8 就抛 ``Refused``：解不出的字节写回去会变样。"""
    try:
        return path.read_bytes().decode("utf-8")
    except FileNotFoundError:
        return ""
    except UnicodeDecodeError as exc:
        raise Refused(t("distill.sink.not_utf8", path=path)) from exc


def back_up(folder: Path | str | None, prefix: str, original: str, now: dt.datetime) -> None:
    """改之前把整个文件逐字节留一份。同一秒里的第二次改动：留着更早的那份。"""
    if folder is None or not original:
        return
    backup = Path(folder) / f"{prefix}{now:%Y%m%d-%H%M%S}.bak"
    backup.parent.mkdir(parents=True, exist_ok=True)
    if not backup.exists():
        backup.write_bytes(original.encode("utf-8"))


def write_claude_md(path: Path | str, entries: Iterable[Entry], *, backup_dir: Path | str | None = None,
                    now: dt.datetime | None = None) -> bool:
    """改之前整文件备份到 ``backup_dir``；内容没变就不写。返回写没写。"""
    path = Path(path)
    original = _read_exact(path)
    updated = splice_block(original, render_block(entries))
    if updated == original:
        return False
    back_up(backup_dir, "CLAUDE.md.", original, now or dt.datetime.now())
    path.parent.mkdir(parents=True, exist_ok=True)
    json_store.replace_bytes(path, updated.encode("utf-8"))
    return True


# ---------------------------------------------------------------- 项目 memory 目录


def render_memory_file(entry: Entry) -> str:
    """和我手写的记忆同一种样子：frontmatter（name / description / metadata.type）+ 正文 + Why + How。"""
    body = [f"---\nname: {entry.file_name[:-3]}\ndescription: {entry.description}\nmetadata:\n  type: {entry.type or 'feedback'}\n"
            f"  source: big-fat-fish memory-distill\n---\n", entry.title, ""]
    if entry.why:
        body += [f"**Why:** {entry.why}", ""]
    if entry.how:
        body += [f"**How to apply:** {entry.how}", ""]
    if entry.evidence:
        body += ["依据（原话）：", *[f"- {e}" for e in entry.evidence], ""]
    if entry.updated_at:
        body.append(f"（{entry.updated_at[:10]} 由会话记忆蒸馏写入，经本人审核）")
    return "\n".join(body).rstrip() + "\n"


def write_project_entry(memory_dir: Path | str, entry: Entry) -> Path:
    """写（或重写）``distill-<id>.md``，并在 MEMORY.md 里放一行索引（已有就替换那行）。"""
    folder = Path(memory_dir)
    index = _read_exact(folder / INDEX_FILE)             # 先读：读不了就什么都不写
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / entry.file_name
    json_store.replace_bytes(path, render_memory_file(entry).encode("utf-8"))
    _update_index(folder, index, entry, remove=False)
    return path


def remove_project_entry(memory_dir: Path | str, entry: Entry) -> bool:
    folder = Path(memory_dir)
    index = _read_exact(folder / INDEX_FILE)
    path = folder / entry.file_name
    existed = path.exists()
    if existed:
        path.unlink()
    _update_index(folder, index, entry, remove=True)
    return existed


def index_text(text: str, entry: Entry, *, remove: bool) -> str:
    """MEMORY.md 的新全文：这条条目的那行索引原位换掉（没有就加在末尾），``remove`` 时拿掉。别的行逐字节不动。"""
    newline = _newline(text)
    mark = f"]({entry.file_name})"
    wanted = f"- [{entry.title}]({entry.file_name}) — {entry.description}"
    out: list[str] = []
    placed = remove
    for line in text.split("\n"):
        if line.startswith("- [") and mark in line:
            if not placed:
                out.append(wanted + ("\r" if line.endswith("\r") else ""))
                placed = True
            continue
        out.append(line)
    updated = "\n".join(out)
    if placed:
        return updated
    return updated + ("" if not updated or updated.endswith("\n") else newline) + wanted + newline


def _update_index(folder: Path, text: str, entry: Entry, *, remove: bool) -> None:
    updated = index_text(text, entry, remove=remove)
    if updated != text:
        json_store.replace_bytes(folder / INDEX_FILE, updated.encode("utf-8"))


# ---------------------------------------------------------------- 知识库镜像


def render_vault_note(entries: Iterable[Entry], now: dt.datetime, *, intro: str = _VAULT_INTRO) -> str:
    """知识库里那篇：全局一节、每个项目一节；作废的单列在最后。整篇重新生成。``intro``：说明条目落在哪的那句。"""
    items = list(entries)
    lines = ["---", "updated: " + now.strftime("%Y-%m-%d %H:%M"), "source: 大肥鱼 · 会话记忆蒸馏", "---", "",
             "# Claude Memory", "",
             "我在 Claude Code 里说过的话，经大肥鱼每日蒸馏、我逐条审核后留下的记忆条目。",
             intro, ""]
    lines += ["## 全局", ""]
    lines += [_note_line(e) for e in items if not e.retired and e.scope == "global"] or ["（还没有）"]
    projects = sorted({e.project for e in items if not e.retired and e.scope == "project"}, key=str.lower)
    for project in projects:
        lines += ["", f"## 项目 `{project}`", ""]
        lines += [_note_line(e) for e in items if not e.retired and e.scope == "project" and e.project == project]
    retired = [e for e in items if e.retired]
    if retired:
        lines += ["", "## 已作废", ""]
        lines += [f"- ~~{e.title}~~（{e.retired_at[:10]}）" for e in retired]
    return "\n".join(lines).rstrip() + "\n"


def _note_line(entry: Entry) -> str:
    line = f"- **{entry.title}**"
    if entry.how:
        line += f" — {entry.how}"
    if entry.why:
        line += f"  \n  为什么：{entry.why}"
    if entry.evidence:
        line += f"  \n  依据：{entry.evidence[0]}"
    line += f"  \n  （{(entry.updated_at or entry.accepted_at)[:10]}）"
    return line


def write_vault_note(repo_dir: Path | str, entries: Iterable[Entry], now: dt.datetime, *, note: str = VAULT_NOTE,
                     intro: str = _VAULT_INTRO) -> Path:
    path = Path(repo_dir) / note
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render_vault_note(entries, now, intro=intro), encoding="utf-8", newline="\n")
    return path


def sync_vault(repo_dir: Path | str, now: dt.datetime, *, run_git: pv.GitRunner = pv.run_git, token: str = "") -> tuple[bool, str]:
    """add → 有变化才 commit → pull --rebase → push（和随手记同一条路）。阻塞，放线程里。"""
    return pv.sync_path(repo_dir, VAULT_NOTE, f"claude memory: {now:%Y-%m-%d %H:%M}", run=run_git, token=token)


# ---------------------------------------------------------------- 一条提案落到所有地方


@dataclass
class Applied:
    entry_id: str = ""
    claude_md: bool = False           # 全局块改了
    project_file: str = ""            # 写 / 删的项目 memory 文件
    removed: bool = False
    vault_written: bool = False
    error: str = ""
    side: str = md.SIDE_PERSONAL      # 写到了哪一侧（公司侧 = WSL 里的文件）

    def to_dict(self) -> dict:
        return dataclasses.asdict(self)


def accept(proposal: run.Proposal, now: dt.datetime, entries: EntriesStore,
           outcome: Applied) -> tuple[Entry | None, Entry | None, list[Entry]]:
    """（两侧共用）把提案并进条目库。返回 (现在这条, 之前那条, 并进去之前的整份条目)；没并成时第一项是 None，
    原因写在 ``outcome.error``，条目库没动。"""
    if proposal.scope == "project" and proposal.action != "retire" and not run.is_project_path(proposal.project):
        outcome.error = t("distill.sink.unknown_project", project=proposal.project)     # 编不出 Claude Code 会读的目录
        return None, None, []
    try:
        before = entries.load()
        entry, previous = entries.apply(proposal, now)
    except OSError as exc:
        outcome.error = str(exc)
        return None, None, []
    if entry is None:
        outcome.error = t("distill.sink.no_previous", title=proposal.replaces or proposal.title)
        return None, None, before
    outcome.entry_id = entry.id
    return entry, previous, before


def undo(entries: EntriesStore, before: list[Entry], outcome: Applied, exc: Exception) -> None:
    """（两侧共用）某一步没写成：报原因、条目库退回这次之前。已经写成的文件不回滚——它们从条目库渲染，下次整块重写。"""
    with contextlib.suppress(OSError):          # 连退回都写不了：同一条再接受时按 id 换掉，也不会多出一条
        entries.save(before)
    outcome.error = str(exc) or type(exc).__name__
    outcome.claude_md = outcome.vault_written = False


def apply_proposal(proposal: run.Proposal, now: dt.datetime, *, entries: EntriesStore, home: Path | None = None,
                   projects_root: Path | None = None, claude_md: Path | None = None, backup_dir: Path | None = None,
                   vault_dir: str | Path = "", mirror: bool = True,
                   project_dir_for: Callable[[str], Path] | None = None) -> Applied:
    """接受了的提案 → 条目库 → CLAUDE.md 受管块 / 项目 memory 文件 → 知识库那篇（只写文件；推送另起线程）。

    任何一步没成：报原因、条目库退回这次之前的样子，提案由调用方留在待审里。"""
    home = home or Path.home()
    projects_root = projects_root or (home / ".claude" / "projects")
    claude_md = claude_md or (home / ".claude" / "CLAUDE.md")
    outcome = Applied()
    entry, previous, before = accept(proposal, now, entries, outcome)
    if entry is None:
        return outcome
    try:
        all_entries = entries.load()
        if entry.scope == "global" or (previous is not None and previous.scope == "global"):
            outcome.claude_md = write_claude_md(claude_md, all_entries, backup_dir=backup_dir, now=now)
        if entry.scope == "project":
            folder = (project_dir_for or (lambda cwd: run.project_dir(cwd, projects_root)))(entry.project) / "memory"
            if entry.retired:
                outcome.removed = remove_project_entry(folder, entry)
                outcome.project_file = str(folder / entry.file_name)
            else:
                outcome.project_file = str(write_project_entry(folder, entry))
        if mirror and vault_dir and Path(vault_dir).is_dir():
            write_vault_note(vault_dir, all_entries, now)
            outcome.vault_written = True
    except (OSError, ValueError) as exc:
        undo(entries, before, outcome, exc)
    return outcome
