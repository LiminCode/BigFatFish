# -*- coding: utf-8 -*-
"""会话记忆蒸馏——抽取：把我在 Claude Code 里说过的话（决定、偏好、纠正）从 transcript 抽进本地候选库。

用户 2026-10-30 的想法：每个会话里他发的消息里藏着决定和偏好，要收起来、定期总结、让以后的 Claude 都遵守。
设计评审定下的几条（都不在代码里看得出来，写在这）：

- **不另做记录**：Claude Code 自己把每条消息落在 ``~/.claude/projects/<目录编码>/<会话>.jsonl``，这里只增量读。
  ``~/.claude/history.jsonl`` 桌面版 / VS Code 不写，不能当源。
- **公司 / 个人按目录分，不按入口分**：实测桌面版开的 WSL 会话也存在 Windows 这边的 ``projects/ssh-*/`` 里，
  入口写的是 ``claude-desktop``；所以 POSIX 路径一律算公司侧，Windows 路径落在「公司目录」下也算。
  分流在抽取时就打上 ``side``，蒸馏按侧各走各的账号，公司侧的话**根本不进**个人 key。
- **原始候选库放本地、不进 git**，按本地日期一天一个文件，滚动保留 90 天（git 里「滚动删除」删不掉历史）。
- 规则打标不用模型：``rule``（说了「以后 / always」）/ ``decision``（AskUserQuestion 的回答、「决定 / 就用」）/
  ``correction``（紧跟我动作后的否定）/ ``task``（其余，低优先级）。

本文件全是纯函数和文件读写，没有 Qt；阻塞的 ``CandidateStore.refresh`` 由调用方放后台线程。
"""
from __future__ import annotations

import dataclasses
import datetime as dt
import hashlib
import json
import logging
import os
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Iterable

from . import work_briefing as wb
from .secret_mask import mask

log = logging.getLogger("big-fat-fish")

CONFIG_KEY = "memory_distill"
STORE_DIR = "memory-distill"             # <配置目录>/memory-distill/
CANDIDATES_DIR = "candidates"
CURSORS_FILE = "cursors.json"
DEFAULT_KEEP_DAYS = 90
KEEP_DAYS_RANGE = (1, 3650)              # 候选保留天数能取的范围（配置全景照抄给页面看）
TIME_CHOICES = ("20:00", "21:00", "21:30", "22:00", "23:00")     # 每日蒸馏时刻的常用值；任何 HH:MM 都收
DEFAULT_DAILY_AT = "21:30"
#: 公司侧每周哪天总结（``dt.date.weekday()`` 的顺序）、看最近多少天
WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
DEFAULT_WEEKDAY = "fri"
DEFAULT_WORK_WINDOW_DAYS = 30
WORK_WINDOW_RANGE = (7, 90)
DEFAULT_MODEL = ""                       # 空 = 跟「AI 对话」里的模型一致（个人助理同一约定）
#: 设置页模型下拉里的几个常用名
MODEL_CHOICES = ("claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5", "claude-fable-5-1")
#: 公司侧走 WSL 里的 Claude Code（``claude -p --model <名>``），认的是它的别名；默认和工作简报 / 笔记一样
WORK_DEFAULT_MODEL = wb.DEFAULT_MODEL
WORK_MODEL_CHOICES = ("sonnet", "opus", "haiku")
MAX_BEFORE_CHARS = 500                   # 「我问了什么」只留这么多
MAX_TEXT_CHARS = 4000                    # 用户一条话超过这个长度（多半是粘贴）只留开头

SIDE_PERSONAL = "personal"
SIDE_WORK = "work"
SIDES = (SIDE_PERSONAL, SIDE_WORK)
#: 为什么算这一侧（给页面解释用）：WSL 路径 / 在公司目录下 / 都不是
REASON_WSL = "wsl"
REASON_WORK_ROOT = "work_root"
REASON_PERSONAL = "personal"

TAG_RULE = "rule"
TAG_DECISION = "decision"
TAG_CORRECTION = "correction"
TAG_TASK = "task"
TAGS = (TAG_RULE, TAG_DECISION, TAG_CORRECTION, TAG_TASK)

#: 系统往 user 记录里塞的块：整段剥掉，剩下的才是用户的话
_INJECTED_BLOCK_RE = re.compile(
    r"<(system-reminder|task-notification|ide_opened_file|ide_selection|local-command-caveat|local-command-stdout|"
    r"local-command-stderr|command-name|command-message|command-args|browser_instruction|bash-input|bash-stdout|"
    r"bash-stderr|create-pr-command|side-sessions-event|ci-monitor-event|pasted_content)\b[^>]*>.*?</\1>",
    re.DOTALL)
_INJECTED_TAG_RE = re.compile(r"</?[a-z][a-z0-9_-]{1,40}(?:\s[^>]*)?>", re.IGNORECASE)
#: 只贴了图 / 粘贴块时客户端替进去的占位行（「[Image: source: …]」「[Pasted text #1 +12 lines]」）
_ATTACHMENT_LINE_RE = re.compile(r"^\s*\[(Image|Pasted text)[^\]]*\]\s*$", re.IGNORECASE | re.MULTILINE)
#: 定时任务 / 监视器发来的消息以方括号标签开头（「[Ticket watch]」「[Request interrupted by user]」）
_BRACKET_PREFIX_RE = re.compile(r"^\s*\[[^\]\n]{1,60}\]")
#: 上下文压缩后客户端替用户发的摘要（不是人敲的，里面还满是 always / never）
_CONTINUATION_RE = re.compile(r"^\s*This session is being continued from a previous conversation", re.IGNORECASE)
_ACKS = frozenset({
    "ok", "okay", "k", "y", "yes", "yep", "sure", "go", "go ahead", "continue", "proceed", "done", "thanks", "thx",
    "好", "好的", "嗯", "行", "可以", "继续", "是", "是的", "对", "对的", "没问题", "谢谢", "收到", "开始", "做吧", "去吧",
})
_RULE_RE = re.compile(
    r"(以后|从现在起|从今往后|今后|往后|一律|永远|都要|记住|别再|不要再|不许|规矩|规则|约定|默认都|每次都|"
    r"from now on|going forward|in (?:the )?future|always|never|remember|every time|as a rule|by default|"
    r"do not .{0,30}anymore|don'?t .{0,30}anymore|no longer)", re.IGNORECASE)
_DECISION_RE = re.compile(
    r"(^\s*(决定|同意|就用|选|用|就按|按|定了|定为|还是用)|不用\s*\S+\s*了?\s*[，,]?\s*用|"
    r"^\s*(let'?s go with|go with|let'?s use|we'?ll use|use|pick|choose|decision|decided|agreed|i'?ll take|option [a-z0-9])\b)",
    re.IGNORECASE)
_CORRECTION_RE = re.compile(
    r"(不对|不是这|不是我要|错了|弄错|搞错|改回|撤回|撤销|回退|别这样|不要这|不用这|不该|太大了|太小了|太长了|"
    r"not what i|that'?s wrong|wrong|don'?t|do not|instead|revert|undo|too (?:big|small|large|long)|"
    r"shouldn'?t|should not|stop)", re.IGNORECASE)

_HUMAN_ORIGINS = frozenset({"human", "typed"})


# ---------------------------------------------------------------- 分流与判噪


def default_work_root() -> str:
    """公司目录的默认值：用户的 ``WorkSpace``（AI-Base-Memory 副本、公司仓库都在那）。"""
    return str(Path.home() / "WorkSpace")


def side_reason(cwd: str, work_roots: Iterable[str]) -> str:
    """这条话算哪一侧、为什么：

    - ``wsl``：cwd 是 POSIX 路径（``/home/...``）——会话跑在 WSL 里，那里登录的是公司账号 → 公司侧；
    - ``work_root``：Windows 路径落在设置里某个「公司目录」之下（按路径段比，``WorkSpaceX`` 不算 ``WorkSpace`` 下面）→ 公司侧；
    - ``personal``：都不是 → 个人侧。

    只看会话的工作目录，不看入口、不看内容：桌面版开的 WSL 会话入口也写 ``claude-desktop``，分不出来。"""
    path = str(cwd or "").strip()
    if not path:
        return REASON_PERSONAL
    if path.startswith("/"):
        return REASON_WSL
    try:
        parts = tuple(p.lower() for p in PureWindowsPath(path).parts)
    except (TypeError, ValueError):
        return REASON_PERSONAL
    for root in work_roots:
        root_parts = tuple(p.lower() for p in PureWindowsPath(str(root)).parts)
        if root_parts and parts[:len(root_parts)] == root_parts:
            return REASON_WORK_ROOT
    return REASON_PERSONAL


def classify_side(cwd: str, work_roots: Iterable[str]) -> str:
    return SIDE_PERSONAL if side_reason(cwd, work_roots) == REASON_PERSONAL else SIDE_WORK


def clean_text(raw: str) -> str:
    """剥掉系统注入的块与标签，收紧空白；剩下的是用户自己敲的。"""
    text = _INJECTED_BLOCK_RE.sub("", str(raw or ""))
    text = _INJECTED_TAG_RE.sub("", text)
    text = _ATTACHMENT_LINE_RE.sub("", text)
    lines = [line.rstrip() for line in text.splitlines()]
    return "\n".join(line for line in lines if line.strip()).strip()


def is_noise(text: str) -> bool:
    """空话、斜杠命令、系统标签打头的、只是一声「好」的——不进候选。"""
    body = str(text or "").strip()
    if not body or body.startswith("/") or body.startswith("<"):
        return True
    if _BRACKET_PREFIX_RE.match(body) or _CONTINUATION_RE.match(body):
        return True
    return body.lower().rstrip("。.!！~") in _ACKS


def tag_for(text: str) -> str:
    """规则 > 决定 > 纠正 > 任务。只看文字，不用模型。"""
    body = str(text or "")
    if _RULE_RE.search(body):
        return TAG_RULE
    if _DECISION_RE.search(body):
        return TAG_DECISION
    if _CORRECTION_RE.search(body):
        return TAG_CORRECTION
    return TAG_TASK


def is_human_turn(record: dict) -> bool:
    """主链上、人敲的 user 记录。定时任务 / 子会话回传 / 同伴消息都有 ``origin.kind`` 或 ``turnOrigin`` 标记。"""
    if record.get("type") != "user" or record.get("isSidechain"):
        return False
    origin = record.get("origin")
    if isinstance(origin, dict) and origin.get("kind") not in (None, "human"):
        return False
    turn = record.get("turnOrigin")
    return turn is None or turn in _HUMAN_ORIGINS


def _text_blocks(content) -> list[str]:
    if isinstance(content, str):
        return [content]
    if isinstance(content, list):
        return [str(block.get("text") or "") for block in content
                if isinstance(block, dict) and block.get("type") == "text"]
    return []


def _has_tool_result(content) -> bool:
    return isinstance(content, list) and any(isinstance(b, dict) and b.get("type") == "tool_result" for b in content)


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit - 1] + "…"


# ---------------------------------------------------------------- 抽取


@dataclass
class Candidate:
    id: str                       # user 记录的 uuid（去重键）
    time: str                     # 记录时间，ISO（UTC）
    side: str                     # personal / work
    project: str                  # cwd
    session_id: str
    entrypoint: str
    branch: str
    before: str                   # 我上一条正文（截断）——「Claude 问了什么」
    text: str                     # 用户的话（或「问 → 答」）
    tag: str
    question: str = ""            # AskUserQuestion 的问题
    answer: str = ""

    def to_json(self) -> str:
        return json.dumps(dataclasses.asdict(self), ensure_ascii=False)


@dataclass
class ScanState:
    """一个 transcript 的游标：读到哪个字节、文件多大、开头指纹（文件被整个重写时认得出）、
    上一条 assistant 正文（跨次扫描还记得「问了什么」）。"""
    offset: int = 0
    size: int = 0
    before: str = ""
    head: str = ""

    def to_dict(self) -> dict:
        return {"offset": self.offset, "size": self.size, "before": self.before, "head": self.head}

    @classmethod
    def from_dict(cls, data) -> "ScanState":
        data = data if isinstance(data, dict) else {}
        try:
            return cls(offset=max(0, int(data.get("offset", 0))), size=max(0, int(data.get("size", 0))),
                       before=str(data.get("before") or ""), head=str(data.get("head") or ""))
        except (TypeError, ValueError):
            return cls()


def _ask_answers(record: dict) -> list[tuple[str, str]]:
    """AskUserQuestion 的 tool_result 记录自带 ``toolUseResult.answers``（问 → 答），不用回头找 tool_use。"""
    result = record.get("toolUseResult")
    if not isinstance(result, dict):
        return []
    answers = result.get("answers")
    if not isinstance(answers, dict):
        return []
    return [(str(q).strip(), str(a).strip()) for q, a in answers.items() if str(q).strip() and str(a).strip()]


def _candidate_from(record: dict, *, text: str, tag: str, before: str, work_roots: Iterable[str],
                    suffix: str = "", question: str = "", answer: str = "", side: str | None = None) -> Candidate:
    cwd = str(record.get("cwd") or "")
    return Candidate(
        id=str(record.get("uuid") or "") + suffix, time=str(record.get("timestamp") or ""),
        side=side or classify_side(cwd, work_roots), project=cwd, session_id=str(record.get("sessionId") or ""),
        entrypoint=str(record.get("entrypoint") or ""), branch=str(record.get("gitBranch") or ""),
        before=before, text=text, tag=tag, question=question, answer=answer)


def extract(text: str, *, work_roots: Iterable[str], state: ScanState | None = None,
            side: str | None = None) -> tuple[list[Candidate], ScanState]:
    """从 transcript 全文（或其前缀）抽候选。``state`` 是上次读到的位置：只处理新字节、只处理以换行结尾的整行。
    ``side`` 给了就不再按 cwd 判：这份 transcript 来自哪一侧调用方已经知道（WSL 里的一律公司侧）。

    公司侧的字在这里就打码（``secret_mask``），之后存的、发的、当依据写出去的都是打过码的；客户端自动插进来的
    （``isMeta``，例如技能说明）也不要。个人侧照原样。"""
    state = state or ScanState()
    data = text.encode("utf-8")
    end = data.rfind(b"\n", state.offset) + 1
    if end <= state.offset:
        return [], ScanState(offset=state.offset, size=len(data), before=state.before)
    work_roots = tuple(work_roots)
    before = state.before
    found: list[Candidate] = []
    for raw in data[state.offset:end].decode("utf-8", errors="replace").split("\n"):
        if not raw.strip():
            continue
        try:
            record = json.loads(raw)
        except ValueError:
            continue
        if not isinstance(record, dict) or record.get("isSidechain"):
            continue
        kind = record.get("type")
        content = (record.get("message") or {}).get("content") if isinstance(record.get("message"), dict) else None
        work = (side or classify_side(str(record.get("cwd") or ""), work_roots)) == SIDE_WORK
        if work and record.get("isMeta"):
            continue
        tidy = mask if work else str
        if kind == "assistant":
            spoken = clean_text("\n".join(_text_blocks(content)))
            if spoken:
                before = _clip(tidy(spoken), MAX_BEFORE_CHARS)         # 先打码再截：截断会把一串密钥切成认不出的半截
            continue
        if kind != "user":
            continue
        if _has_tool_result(content):
            for index, (question, answer) in enumerate(_ask_answers(record)):
                question, answer = tidy(question), tidy(answer)
                found.append(_candidate_from(record, text=f"{question} → {answer}", tag=TAG_DECISION, before=before,
                                             work_roots=work_roots, suffix=f"#{index}" if index else "",
                                             question=question, answer=answer, side=side))
            continue
        if not is_human_turn(record):
            continue
        spoken = tidy(clean_text("\n".join(_text_blocks(content))))
        if is_noise(spoken):
            continue
        found.append(_candidate_from(record, text=_clip(spoken, MAX_TEXT_CHARS), tag=tag_for(spoken), before=before,
                                     work_roots=work_roots, side=side))
    return found, ScanState(offset=end, size=len(data), before=before)


# ---------------------------------------------------------------- 候选库


def projects_dir(home: Path | None = None) -> Path:
    """Claude Code 的 transcript 根目录 ``~/.claude/projects``。"""
    return (home or Path.home()) / ".claude" / "projects"


def iter_transcripts(roots: Iterable[Path]) -> Iterable[Path]:
    for root in roots:
        try:
            yield from sorted(Path(root).glob("*/*.jsonl"))
        except OSError:
            continue


HEAD_BYTES = 256
#: WSL 里的 transcript 在游标表里的键前缀（后面跟 ``<项目目录>/<会话>.jsonl``）。不用 UNC 路径当键：
#: 清理游标时本机文件会 ``exists()`` 一下，UNC 在发行版没起来时一 stat 就卡。
REMOTE_PREFIX = "wsl:"


@dataclass(frozen=True)
class RemoteListing:
    """另一处（WSL 默认发行版）的 transcript 清单：在那边一次 ``find`` 列出来的 (相对路径, 字节数)。

    ``root`` 是能从本机读到那些文件的目录（``\\\\wsl.localhost\\<发行版>\\home\\<用户>\\.claude\\projects``）。
    有了大小，没变的文件连打开都不用——经共享逐个打开 91 个文件实测要 2.5 s，列清单只要 0.1 s。"""
    root: str
    files: tuple[tuple[str, int], ...] = ()
    side: str = SIDE_WORK


def _fingerprint(data: bytes) -> str:
    return hashlib.sha1(data).hexdigest()[:16]


def _local_day(stamp: str) -> str:
    try:
        when = dt.datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    except ValueError:
        return dt.date.today().isoformat()
    if when.tzinfo is None:
        when = when.replace(tzinfo=dt.timezone.utc)
    return when.astimezone().date().isoformat()


class CandidateStore:
    """本地候选库：``<root>/candidates/<本地日期>.jsonl`` + ``<root>/cursors.json``。不进 git。"""

    def __init__(self, root: Path, *, keep_days: int = DEFAULT_KEEP_DAYS) -> None:
        self.root = Path(root)
        self.keep_days = max(1, int(keep_days))
        self.candidates_dir = self.root / CANDIDATES_DIR
        self.cursors_path = self.root / CURSORS_FILE
        self.last_refresh: str = ""
        self._known: set[str] | None = None      # 一次 refresh 里已在库的候选 id（用到才读）

    # -- 游标 --
    def load_cursors(self) -> dict[str, ScanState]:
        try:
            data = json.loads(self.cursors_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        if not isinstance(data, dict):
            return {}
        files = data.get("files") if isinstance(data.get("files"), dict) else data
        self.last_refresh = str(data.get("last_refresh") or "") if "files" in data else ""
        return {str(k): ScanState.from_dict(v) for k, v in files.items()}

    def save_cursors(self, cursors: dict[str, ScanState]) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        payload = {"last_refresh": self.last_refresh, "files": {k: v.to_dict() for k, v in cursors.items()}}
        tmp = self.cursors_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, self.cursors_path)

    # -- 抽取 --
    def refresh(self, roots: Iterable[Path], *, work_roots: Iterable[str], remote: RemoteListing | None = None) -> int:
        """增量扫所有 transcript，新候选追加进当天文件；返回新增条数。阻塞：读文件。

        ``remote``：WSL 那边的清单（这一轮没问 / 没问到就是 None——那边的游标原样留着，下次接着读）。"""
        cursors = self.load_cursors()
        work_roots = tuple(work_roots)
        self._known: set[str] | None = None
        added = 0
        seen: set[str] = set()
        for path in iter_transcripts(roots):
            key = str(path)
            seen.add(key)
            try:
                size = path.stat().st_size
            except OSError:
                continue
            added += self._scan(path, key, size, cursors, work_roots=work_roots)
        if remote is not None:
            base = Path(remote.root)
            for rel, size in remote.files:
                key = REMOTE_PREFIX + rel
                seen.add(key)
                if size == cursors.get(key, ScanState()).offset:
                    continue                                          # 没长：不打开（那是一次经共享的往返）
                added += self._scan(base.joinpath(*rel.split("/")), key, size, cursors, work_roots=work_roots,
                                    side=remote.side)
        for key in list(cursors):
            if key in seen:
                continue
            if key.startswith(REMOTE_PREFIX):
                if remote is not None:                                # 列过清单、里面没有它了才清；没列就不知道
                    cursors.pop(key)
            elif not Path(key).exists():
                cursors.pop(key)
        self._known = None
        self.last_refresh = dt.datetime.now().astimezone().isoformat(timespec="seconds")
        self.save_cursors(cursors)
        return added

    def _scan(self, path: Path, key: str, size: int, cursors: dict[str, ScanState], *, work_roots: tuple[str, ...],
              side: str | None = None) -> int:
        """读一个 transcript 的新字节、把没见过的候选存下、推进它的游标；返回新增条数。读不了就什么都不动。"""
        state = cursors.get(key, ScanState())
        try:
            with path.open("rb") as handle:
                head = _fingerprint(handle.read(HEAD_BYTES))
                if size < state.offset or head != state.head:         # 变短或开头变了 = 文件被重写：从头再来
                    state = ScanState()
                if size == state.offset:
                    cursors[key] = ScanState(offset=state.offset, size=size, before=state.before, head=head)
                    return 0
                handle.seek(state.offset)
                chunk = handle.read()
        except OSError:
            return 0
        found, tail = extract(chunk.decode("utf-8", errors="replace"), work_roots=work_roots,
                              state=ScanState(offset=0, size=0, before=state.before), side=side)
        cursors[key] = ScanState(offset=state.offset + tail.offset, size=size, before=tail.before, head=head)
        if not found:
            return 0
        if self._known is None:
            # 同一条记录会从两处读到（桌面版开的 WSL 会话在 Windows 的 projects/ssh-* 和 WSL 里各有一份），
            # 被重写的文件也会整份重扫：按记录 id 只存一次。有新候选时才读一遍库。
            self._known = {str(row.get("id") or "") for row in self.read_all()}
        fresh = []
        for item in found:
            if item.id and item.id in self._known:
                continue
            self._known.add(item.id)
            fresh.append(item)
        if fresh:
            self.append(fresh)
        return len(fresh)

    def append(self, candidates: Iterable[Candidate]) -> None:
        self.candidates_dir.mkdir(parents=True, exist_ok=True)
        by_day: dict[str, list[Candidate]] = {}
        for item in candidates:
            by_day.setdefault(_local_day(item.time), []).append(item)
        for day, items in by_day.items():
            with (self.candidates_dir / f"{day}.jsonl").open("a", encoding="utf-8", newline="\n") as handle:
                for item in items:
                    handle.write(item.to_json() + "\n")

    # -- 读 --
    def day_files(self) -> list[Path]:
        try:
            return sorted(p for p in self.candidates_dir.glob("*.jsonl") if _DAY_RE.fullmatch(p.stem))
        except OSError:
            return []

    def read_day(self, day: str) -> list[dict]:
        path = self.candidates_dir / f"{day}.jsonl"
        rows: list[dict] = []
        try:
            with path.open(encoding="utf-8") as handle:
                for line in handle:
                    try:
                        row = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(row, dict):
                        rows.append(row)
        except OSError:
            pass
        return rows

    def read_all(self) -> list[dict]:
        rows: list[dict] = []
        for path in self.day_files():
            rows.extend(self.read_day(path.stem))
        return rows

    # -- 清理与统计 --
    def prune(self, *, today: dt.date | None = None) -> list[str]:
        """删掉早于保留期的日文件；返回删掉的日期。"""
        today = today or dt.date.today()
        cutoff = today - dt.timedelta(days=self.keep_days)
        removed: list[str] = []
        for path in self.day_files():
            try:
                if dt.date.fromisoformat(path.stem) < cutoff:
                    path.unlink()
                    removed.append(path.stem)
            except (ValueError, OSError):
                continue
        return removed

    def stats(self) -> dict:
        files = self.day_files()
        today = dt.date.today().isoformat()
        total = today_count = 0
        by_side: Counter = Counter()
        by_tag: Counter = Counter()
        for path in files:
            rows = self.read_day(path.stem)
            total += len(rows)
            if path.stem == today:
                today_count = len(rows)
            by_side.update(r.get("side", SIDE_PERSONAL) for r in rows)
            by_tag.update(r.get("tag", TAG_TASK) for r in rows)
        cursors = self.load_cursors()
        return {"total": total, "today": today_count, "days": len(files), "files": len(cursors),
                "files_remote": sum(1 for key in cursors if key.startswith(REMOTE_PREFIX)),
                "by_side": dict(by_side), "by_tag": dict(by_tag), "last_refresh": self.last_refresh,
                "first_day": files[0].stem if files else "", "root": str(self.root)}


_DAY_RE = re.compile(r"\d{4}-\d{2}-\d{2}")


# ---------------------------------------------------------------- 配置


def _normalize_roots(value) -> list[str]:
    """公司目录列表：只认字符串列表（配置手写成一个字符串算写错，退回默认）。"""
    if not isinstance(value, list):
        return [default_work_root()]
    roots = [str(item).strip() for item in value if isinstance(item, str) and str(item).strip()]
    return roots or [default_work_root()]


def _normalize_days(value, default: int = DEFAULT_KEEP_DAYS, bounds: tuple[int, int] = KEEP_DAYS_RANGE) -> int:
    try:
        days = int(value)
    except (TypeError, ValueError):
        return default
    low, high = bounds
    return days if low <= days <= high else default


_TIME_RE = re.compile(r"\s*(\d{1,2})(?::(\d{2}))?\s*")


def normalize_time(value) -> str:
    """``7:05`` / ``21`` → ``HH:MM``；不是一个时刻就退回默认（和工作简报同一套写法，默认值不同）。"""
    match = _TIME_RE.fullmatch(str(value if value is not None else ""))
    if not match:
        return DEFAULT_DAILY_AT
    hour, minute = int(match.group(1)), int(match.group(2) or 0)
    return f"{hour:02d}:{minute:02d}" if hour < 24 and minute < 60 else DEFAULT_DAILY_AT


def normalize(value) -> dict:
    """配置节 ``memory_distill``：开关、保留天数、公司目录、每日时刻、模型 / effort / 提示词。"""
    data = value if isinstance(value, dict) else {}
    model = str(data.get("model") or "").strip()
    return {
        "enabled": bool(data.get("enabled", False)),
        "keep_days": _normalize_days(data.get("keep_days", DEFAULT_KEEP_DAYS)),
        "work_roots": _normalize_roots(data.get("work_roots")),
        "daily_at": normalize_time(data.get("daily_at", DEFAULT_DAILY_AT)),
        "model": model if model and wb.normalize_model(model) == model else DEFAULT_MODEL,   # 空 = 跟 AI 对话一致
        "effort": wb.normalize_effort(data.get("effort", wb.EFFORT)),
        "prompt_zh": wb.normalize_text(data.get("prompt_zh")),
        "prompt_en": wb.normalize_text(data.get("prompt_en")),
        "mirror_to_vault": bool(data.get("mirror_to_vault", True)),      # 接受的条目镜像进 AI-Base
        "scan_wsl": bool(data.get("scan_wsl", True)),                    # 抽取时也扫 WSL 默认发行版里的会话（第三期）
        # 公司侧（第三期）：候选只交给 WSL 里的公司账号蒸馏，时刻 / 模型 / 强度 / 提示词和个人侧分开存
        "work_distill": bool(data.get("work_distill", True)),
        "work_weekday": data.get("work_weekday") if data.get("work_weekday") in WEEKDAYS else DEFAULT_WEEKDAY,
        "work_daily_at": normalize_time(data.get("work_daily_at", DEFAULT_DAILY_AT)),
        "work_window_days": _normalize_days(data.get("work_window_days"), DEFAULT_WORK_WINDOW_DAYS, WORK_WINDOW_RANGE),
        "work_model": wb.normalize_model(data.get("work_model") or WORK_DEFAULT_MODEL),   # 会拼进 shell 命令
        "work_effort": wb.normalize_effort(data.get("work_effort", wb.EFFORT)),
        "work_prompt_zh": wb.normalize_text(data.get("work_prompt_zh")),
        "work_prompt_en": wb.normalize_text(data.get("work_prompt_en")),
        "work_mirror_to_vault": bool(data.get("work_mirror_to_vault", True)),   # 公司侧条目镜像进 AI-Base-Memory
    }


def side_settings(settings: dict, side: str) -> dict:
    """蒸馏这一步按侧看到的设置：公司侧把 ``work_*`` 那几项换到通用的键上（``daily_at`` / ``model`` / ``effort`` /
    ``prompt_*``），``enabled`` = 总开关开着且公司侧总结开着；另有个人侧没有的 ``weekday`` / ``window_days``。个人侧原样。"""
    if side != SIDE_WORK:
        return dict(settings)
    return {**settings,
            "enabled": bool(settings.get("enabled")) and bool(settings.get("work_distill", True)),
            "weekday": settings.get("work_weekday", DEFAULT_WEEKDAY),
            "window_days": settings.get("work_window_days", DEFAULT_WORK_WINDOW_DAYS),
            "daily_at": settings.get("work_daily_at", DEFAULT_DAILY_AT),
            "model": settings.get("work_model", WORK_DEFAULT_MODEL),
            "effort": settings.get("work_effort", wb.EFFORT),
            "prompt_zh": settings.get("work_prompt_zh", ""),
            "prompt_en": settings.get("work_prompt_en", "")}


def store_root(config_dir: Path) -> Path:
    return Path(config_dir) / STORE_DIR


def posix_home_label(path: str) -> str:
    """给页面看的短项目名：Windows 路径取最后一段，POSIX 也取最后一段。"""
    if not path:
        return ""
    return (PurePosixPath(path) if path.startswith("/") else PureWindowsPath(path)).name or path


# ---------------------------------------------------------------- 蒸馏提示词（明文摆在设置里，能改）

_PROMPTS = {
    "zh": """你在整理一个人在 Claude Code 里说过的话，目的是提炼出以后每个会话都该遵守的记忆条目。

下面是今天的候选（每条有：时间、项目、标签、Claude 当时说了什么、这个人说了什么），以及现有的记忆文件全文。

候选：
{candidates}

现有记忆：
{memory}

之前被我拒掉的提案（别再提同样的）：
{dismissed}

请输出一份对现有记忆的变更提案，JSON 数组，每项：
{"action": "add|change|retire", "scope": "global|project", "project": "", "type": "user|feedback|project",
 "title": "一句话", "why": "为什么", "how": "怎么用", "evidence": ["日期 项目：原话"], "replaces": "被改 / 作废的条目标题"}

规则：
- 明说了「以后 / 从现在起 / always / never」的，一条就算；没明说的习惯，至少在两个不同会话里出现才算。
- 一次性的任务指令（「这个 PR 用 X」）不升级成规则。
- 已经写在现有记忆里、而且今天没有被纠正的，不要重复提。
- 今天纠正了现有记忆里某条的，提 change 并引用原话。
- 没有可提的就输出 []。""",
    "en": """You are distilling what one person said in Claude Code into memory entries that every later session should follow.

Below are today's candidates (each with time, project, tag, what Claude had said, what the person said) and the full text of the existing memory files.

Candidates:
{candidates}

Existing memory:
{memory}

Proposals I rejected before (do not propose these again):
{dismissed}

Output a change proposal against the existing memory as a JSON array; each item:
{"action": "add|change|retire", "scope": "global|project", "project": "", "type": "user|feedback|project",
 "title": "one sentence", "why": "why", "how": "how to apply", "evidence": ["date project: quote"], "replaces": "title of the entry changed / retired"}

Rules:
- An explicit "from now on / always / never" counts once; an unstated habit needs at least two different sessions.
- One-off task instructions ("use X for this PR") do not become rules.
- Do not repeat what the existing memory already says unless it was corrected today.
- If today corrected an existing entry, propose a change and quote the words.
- Output [] when there is nothing to propose.""",
}


def default_prompt_template(language: str | None = None) -> str:
    """内置提示词（按界面语言）；用户在设置里改过就用他的（``prompt_zh`` / ``prompt_en``）。占位符
    ``{candidates}`` / ``{memory}`` / ``{dismissed}`` 由 ``memory_distill_run.build_prompt`` 填。"""
    return _PROMPTS[wb.prompt_language(language)]


def prompt_template(settings: dict, language: str | None = None) -> str:
    language = wb.prompt_language(language)
    return settings.get(f"prompt_{language}") or default_prompt_template(language)


__all__ = [name for name in dir() if not name.startswith("_")]
