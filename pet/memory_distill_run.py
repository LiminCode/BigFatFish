# -*- coding: utf-8 -*-
"""会话记忆蒸馏——蒸馏这一步：挑候选、读现有记忆、拼提示词、调模型、解析成提案、存进提案库。

两侧共用这一段（公司侧怎么进 WSL 见 ``memory_distill_wsl``）。全是纯函数 + 文件读写；模型调用由调用方注入
（``complete``），测试里用假函数。每日一次 + 手动：``is_due`` 和工作简报同一套「到点、今天没做过、
刚失败过就歇 20 分钟、一天最多 3 次」。

提案（``Proposal``）是对**现有记忆**的变更：add / change / retire，带原话证据；用户逐条接受 / 改 / 拒，
拒的进「别再提」名单（下次拼提示词时告诉模型）。落盘见 ``memory_distill_sink``。
"""
from __future__ import annotations

import dataclasses
import datetime as dt
import hashlib
import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path, PureWindowsPath
from typing import Callable, Iterable

from . import json_store
from . import memory_distill as md
from . import work_briefing as wb
from .i18n import t

STATE_FILE = "distill-state.json"
WORK_STATE_FILE = "distill-state-work.json"      # 公司侧自己的一份：两侧各有各的时刻、各推各的候选游标
PROPOSALS_FILE = "proposals.json"
MAX_ATTEMPTS_PER_DAY = 3
RETRY_AFTER_S = 20 * 60
MAX_CANDIDATES_PER_RUN = 150          # 超了先丢「任务」，再丢最老的
MAX_TEXT_PER_CANDIDATE = 600
MAX_BEFORE_PER_CANDIDATE = 200
MAX_MEMORY_FILE_CHARS = 4000          # 每个 MEMORY.md / CLAUDE.md 最多送这么多
MAX_MEMORY_TOTAL_CHARS = 24000
TIMEOUT_S = 300.0                     # 实测 150 条候选 + high 强度一次 196 s
MAX_TOKENS = 32000                    # 实测默认 16000 几乎全花在思考上，正文被截断

ACTIONS = ("add", "change", "retire")
SCOPES = ("global", "project")
TYPES = ("user", "feedback", "project")
STATUS_PENDING, STATUS_ACCEPTED, STATUS_REJECTED, STATUS_SKIPPED = "pending", "accepted", "rejected", "skipped"
STATUS_EXPIRED = "expired"              # 放太久没审，收起来了；不算拒绝，再说到还会再提
STATUSES = (STATUS_PENDING, STATUS_ACCEPTED, STATUS_REJECTED, STATUS_SKIPPED, STATUS_EXPIRED)

_PRIORITY = {md.TAG_RULE: 0, md.TAG_DECISION: 0, md.TAG_CORRECTION: 1, md.TAG_TASK: 2}
_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL | re.IGNORECASE)
_ITEM_BOUNDARY_RE = re.compile(r"\}\s*,\s*(?=\{)")
_WORKTREE_RE = re.compile(r"[\\/]\.claude[\\/]worktrees[\\/][^\\/]+", re.IGNORECASE)


# ---------------------------------------------------------------- 定时


def is_due(settings: dict, state: dict, now: dt.datetime) -> bool:
    """到点了、今天还没做、也没有刚失败过 / 失败太多次。"""
    if not settings.get("enabled"):
        return False
    hour, minute = (int(part) for part in md.normalize_time(settings.get("daily_at")).split(":"))
    if (now.hour, now.minute) < (hour, minute):
        return False
    today = now.date().isoformat()
    if state.get("done_date") == today:
        return False
    if state.get("attempt_date") == today:
        if int(state.get("attempts") or 0) >= MAX_ATTEMPTS_PER_DAY:
            return False
        if now.timestamp() - float(state.get("last_attempt") or 0.0) < RETRY_AFTER_S:
            return False
    return True


def _state_file(side: str) -> str:
    return WORK_STATE_FILE if side == md.SIDE_WORK else STATE_FILE


def load_state(root: Path | str, side: str = md.SIDE_PERSONAL) -> dict:
    try:
        data = json.loads((Path(root) / _state_file(side)).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def save_state(root: Path | str, state: dict, side: str = md.SIDE_PERSONAL) -> None:
    path = Path(root) / _state_file(side)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def mark_attempt(state: dict, now: dt.datetime) -> dict:
    today = now.date().isoformat()
    attempts = int(state.get("attempts") or 0) + 1 if state.get("attempt_date") == today else 1
    return {**state, "attempt_date": today, "attempts": attempts, "last_attempt": now.timestamp()}


# ---------------------------------------------------------------- 挑候选


#: 比游标早、但上次还没在库里的候选（那次没扫到 WSL），往回找这么多天。只在这个窗口里记「处理过的 id」
LATE_DAYS = 30


def _taken_by(state: dict) -> Callable[[dict], bool]:
    """「这条候选以前那几次处理过了没有」。老的状态文件里没有 ``seen_ids``：只能按时间游标算。"""
    since = str(state.get("last_candidate_time") or "")
    if not isinstance(state.get("seen_ids"), list):
        return lambda row: str(row.get("time") or "") <= since
    seen, floor = set(state["seen_ids"]), _late_floor(since)
    return lambda row: str(row.get("time") or "") <= floor or _row_id(row) in seen


def _row_id(row: dict) -> str:
    return str(row.get("id") or row.get("time") or "")


def _late_floor(since: str) -> str:
    try:
        return (dt.datetime.fromisoformat(since.replace("Z", "+00:00")) - dt.timedelta(days=LATE_DAYS)).isoformat()
    except (ValueError, OverflowError):
        return since


def _mark_taken(rows: Iterable[dict], state: dict, side: str, upto: str) -> dict:
    """这一次处理到 ``upto`` 为止（含）之后的游标 + 窗口内处理过的 id。

    只记时间不够：两边的会话不是同时扫到的，WSL 没在跑的那天，Windows 这边一条更新的候选会把游标推过它们。"""
    cursor = max(upto, str(state.get("last_candidate_time") or ""))
    floor, taken = _late_floor(cursor), _taken_by(state)
    seen = [_row_id(r) for r in rows if r.get("side", md.SIDE_PERSONAL) == side and str(r.get("time") or "") > floor
            and (str(r.get("time") or "") <= upto or taken(r))]
    return {"last_candidate_time": cursor, "seen_ids": seen}


def select_candidates(rows: Iterable[dict], state: dict, *, side: str = md.SIDE_PERSONAL,
                      limit: int = MAX_CANDIDATES_PER_RUN) -> tuple[list[dict], str]:
    """这一侧还没处理过的候选，按时间排；超预算先丢「任务」、再丢最老的。返回 (候选, 最新一条的时间)。"""
    taken = _taken_by(state)
    picked = sorted((r for r in rows if r.get("side", md.SIDE_PERSONAL) == side and not taken(r)),
                    key=lambda r: str(r.get("time") or ""))
    newest = str(picked[-1].get("time") or "") if picked else str(state.get("last_candidate_time") or "")
    if len(picked) > limit:
        keep = sorted(picked, key=lambda r: (_PRIORITY.get(r.get("tag"), 2), -_ts(r)))[:limit]
        picked = sorted(keep, key=lambda r: str(r.get("time") or ""))
    return picked, newest


def _ts(row: dict) -> float:
    try:
        return dt.datetime.fromisoformat(str(row.get("time") or "").replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def _local(stamp: str) -> str:
    try:
        when = dt.datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    except ValueError:
        return stamp[:16]
    return when.astimezone().strftime("%Y-%m-%d %H:%M") if when.tzinfo else when.strftime("%Y-%m-%d %H:%M")


def format_candidates(rows: Iterable[dict]) -> str:
    """给模型看的候选清单，一条一行：时间 | 项目 | 标签 | Claude 说 → 我说。

    项目写主仓库的名字（worktree 也是）：模型会照抄这个名字，``parse_proposals`` 按主仓库对回完整路径。"""
    lines = []
    for row in rows:
        before = " ".join(str(row.get("before") or "").split())[:MAX_BEFORE_PER_CANDIDATE]
        text = " ".join(str(row.get("text") or "").split())[:MAX_TEXT_PER_CANDIDATE]
        head = f"- [{_local(str(row.get('time') or ''))} | {md.posix_home_label(repo_root(str(row.get('project') or '')))} | {row.get('tag') or ''}]"
        lines.append(f"{head} Claude: “{before}” → 我: “{text}”" if before else f"{head} 我: “{text}”")
    return "\n".join(lines)


# ---------------------------------------------------------------- 现有记忆


def repo_root(cwd: str) -> str:
    """worktree（``<仓库>\\.claude\\worktrees\\<名>``）的会话归主仓库——Claude Code 的 memory 目录也是这么归的。"""
    return _WORKTREE_RE.sub("", str(cwd or ""))


def is_project_path(project: str) -> bool:
    """是一个完整目录（Windows 或 POSIX），不是只有名字：只有名字编不出 Claude Code 会读的那个 memory 目录。"""
    return str(project or "").startswith("/") or PureWindowsPath(str(project or "")).is_absolute()


def encode_project_dir(cwd: str) -> str:
    """Claude Code 的目录编码：所有非字母数字换成 ``-``（``C:\\Users\\me\\Pet`` → ``C--Users-me-Pet``）。"""
    return re.sub(r"[^A-Za-z0-9]", "-", repo_root(cwd))


def project_dir(cwd: str, projects_root: Path | str) -> Path:
    """这个 cwd 对应的 ``~/.claude/projects/<编码>``：已有的目录按大小写不敏感匹配（本机同一仓库出现过 ``C--`` 和 ``c--`` 两种）。"""
    root = Path(projects_root)
    wanted = encode_project_dir(cwd)
    try:
        for child in root.iterdir():
            if child.is_dir() and child.name.lower() == wanted.lower():
                return child
    except OSError:
        pass
    return root / wanted


def memory_context(rows: Iterable[dict], *, home: Path | None = None, projects_root: Path | None = None,
                   claude_md: Path | None = None, entries_text: str = "") -> str:
    """送给模型的「现有记忆」：全局 CLAUDE.md（含受管块）、本次候选涉及的每个项目的 MEMORY.md 索引，各有上限。"""
    home = home or Path.home()
    projects_root = projects_root or md.projects_dir(home)
    claude_md = claude_md or (home / ".claude" / "CLAUDE.md")
    parts: list[str] = []
    text = _read(claude_md)
    parts.append(f"### 全局 ~/.claude/CLAUDE.md\n{text or '(空)'}")
    if entries_text:
        parts.append(f"### 已落盘的蒸馏条目\n{entries_text}")
    seen: set[str] = set()
    for row in rows:
        cwd = repo_root(str(row.get("project") or ""))
        key = cwd.lower()
        if not cwd or key in seen:
            continue
        seen.add(key)
        index = _read(project_dir(cwd, projects_root) / "memory" / "MEMORY.md")
        if index:
            parts.append(f"### 项目 {cwd} 的 memory/MEMORY.md\n{index}")
    out = "\n\n".join(parts)
    return out if len(out) <= MAX_MEMORY_TOTAL_CHARS else out[:MAX_MEMORY_TOTAL_CHARS - 1] + "…"


def _read(path: Path, limit: int = MAX_MEMORY_FILE_CHARS) -> str:
    try:
        text = Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return ""
    text = text.strip()
    return text if len(text) <= limit else text[:limit - 1] + "…"


# ---------------------------------------------------------------- 提案


@dataclass
class Proposal:
    id: str
    action: str                       # add / change / retire
    scope: str                        # global / project
    project: str                      # scope=project 时的 cwd（模型给的项目名会被对回候选里的 cwd）
    type: str                         # user / feedback / project
    title: str
    why: str = ""
    how: str = ""
    evidence: list[str] = field(default_factory=list)
    replaces: str = ""
    status: str = STATUS_PENDING
    run_at: str = ""
    reviewed_at: str = ""
    applied: dict = field(default_factory=dict)
    side: str = md.SIDE_PERSONAL      # 哪一侧的候选蒸出来的：决定落到哪（公司侧 → WSL 里的 CLAUDE.md / memory）
    handwritten: str = ""             # 这条和他手写的哪一行说的是同一件事：那行不会自动改，审的时候提醒他

    def to_dict(self) -> dict:
        return dataclasses.asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "Proposal":
        known = {f.name for f in dataclasses.fields(cls)}
        clean = {k: v for k, v in (data or {}).items() if k in known}
        clean.setdefault("id", "")
        clean.setdefault("action", "add")
        clean.setdefault("scope", "global")
        clean.setdefault("project", "")
        clean.setdefault("type", "feedback")
        clean.setdefault("title", "")
        if not isinstance(clean.get("evidence"), list):
            clean["evidence"] = []
        if not isinstance(clean.get("applied"), dict):
            clean["applied"] = {}
        if clean.get("side") not in md.SIDES:
            clean["side"] = md.SIDE_PERSONAL
        return cls(**clean)


def proposal_id(action: str, scope: str, project: str, title: str, side: str = md.SIDE_PERSONAL) -> str:
    """个人侧的算法不变（旧提案的 id 还认得）；公司侧多掺一个侧名，两侧标题相同的提案不撞 id。"""
    key = "|".join((action, scope, project.lower(), " ".join(title.split()).lower()))
    if side != md.SIDE_PERSONAL:
        key = f"{side}|{key}"
    return hashlib.sha1(key.encode("utf-8")).hexdigest()[:10]


def _array_body(text: str) -> str | None:
    """模型输出里数组开始的那一段：优先代码围栏里的，否则第一个 ``[`` 起。没有 ``[`` 返回 None。"""
    body = str(text or "")
    fenced = _FENCE_RE.search(body)
    if fenced:
        body = fenced.group(1)
    elif body.lstrip().startswith("```"):
        body = body.lstrip()[3:]
        body = body[4:] if body.lower().startswith("json") else body
    start = body.find("[")
    return body[start:] if start >= 0 else None


def _recover(body: str) -> tuple[list, int, bool]:
    """整段不是合法 JSON 时一项一项解：解得出的留下；解不出的那项跳到下一个 ``}, {`` 接着解。

    返回 (解出来的项, 丢了几项, 最后一项是不是断在末尾)。一项里碰巧有 ``}, {`` 时会在它中间重试、再失败，
    连着的失败只算一项——宁可少报，不把一项报成几项。"""
    decoder = json.JSONDecoder()
    items: list = []
    dropped, failing, pos = 0, False, 1
    while True:
        while pos < len(body) and (body[pos].isspace() or body[pos] == ","):
            pos += 1
        if pos >= len(body) or body[pos] == "]":
            return items, dropped, False
        try:
            item, pos = decoder.raw_decode(body, pos)
        except ValueError:
            if not failing:
                dropped += 1
            failing = True
            boundary = _ITEM_BOUNDARY_RE.search(body, pos)
            if boundary is None:
                return items, dropped, True
            pos = boundary.end()
            continue
        failing = False
        items.append(item)


def parse_output(text: str) -> tuple[list | None, int, bool]:
    """模型输出里的那个 JSON 数组、丢了几项、最后一项是不是断在末尾。输出被截断、或中间某一项不合法（实机见过标题里
    没转义的引号）时，别的项照样留下；一项都没有就是 None（没按约定输出）。"""
    body = _array_body(text)
    if body is None:
        return None, 0, False
    end = body.rfind("]")
    if end > 0:
        try:
            data = json.loads(body[:end + 1])
            return (data, 0, False) if isinstance(data, list) else (None, 0, False)
        except ValueError:
            pass
    items, dropped, tail_cut = _recover(body)
    return (items or None), dropped, tail_cut


def parse_proposals(data: list, *, projects: Iterable[str] = (), run_at: str = "",
                    side: str = md.SIDE_PERSONAL) -> list[Proposal]:
    """数组里的每一项 → 提案；不合法的项丢掉。``projects`` 是本次候选涉及的 cwd：模型写的项目名对回完整路径。"""
    cwds = {md.posix_home_label(p).lower(): p for p in projects}
    cwds.update({p.lower(): p for p in projects})
    out: list[Proposal] = []
    seen: set[str] = set()
    for item in data:
        if not isinstance(item, dict):
            continue
        action = str(item.get("action") or "add").strip().lower()
        scope = str(item.get("scope") or "global").strip().lower()
        kind = str(item.get("type") or "feedback").strip().lower()
        title = " ".join(str(item.get("title") or "").split())
        if action not in ACTIONS or scope not in SCOPES or not title:
            continue
        project = str(item.get("project") or "").strip()
        if scope == "project":
            project = cwds.get(project.lower(), project)
            if not project:
                scope = "global"
        else:
            project = ""
        evidence = item.get("evidence")
        evidence = [str(e).strip() for e in evidence if str(e).strip()] if isinstance(evidence, list) else (
            [str(evidence).strip()] if evidence else [])
        pid = proposal_id(action, scope, project, title, side)
        if pid in seen:
            continue
        seen.add(pid)
        out.append(Proposal(id=pid, action=action, scope=scope, project=project, type=kind if kind in TYPES else "feedback",
                            title=title, why=str(item.get("why") or "").strip(), how=str(item.get("how") or "").strip(),
                            evidence=evidence, replaces=" ".join(str(item.get("replaces") or "").split()), run_at=run_at,
                            side=side))
    return out


class ProposalStore:
    """``<root>/proposals.json``：所有提案（含审过的）。拒掉的标题就是「别再提」名单。"""

    def __init__(self, root: Path | str) -> None:
        self.path = Path(root) / PROPOSALS_FILE

    def load(self) -> list[Proposal]:
        """文件不存在是空表；在但读不了抛 ``json_store.StoreUnreadable``（历史和「别再提」名单只在这份文件里）。"""
        return [Proposal.from_dict(i) for i in json_store.load_rows(self.path, "items", bare_list=True)]

    def save(self, items: Iterable[Proposal]) -> None:
        json_store.save(self.path, {"items": [p.to_dict() for p in items]})

    def add(self, proposals: list[Proposal]) -> int:
        """并入新提案：和已有同 id 的不重复（过期收起的除外：又提出来就换成新的）；返回真正新增的条数。"""
        with json_store.LOCK:                        # 蒸馏线程在这里加，界面线程同时可能在审（``update``）
            fresh = {p.id for p in proposals}
            items = [p for p in self.load() if p.status != STATUS_EXPIRED or p.id not in fresh]
            known = {p.id for p in items}
            added = 0
            for proposal in proposals:
                if proposal.id in known:
                    continue
                items.append(proposal)
                known.add(proposal.id)
                added += 1
            if added:
                self.save(items)
            return added

    def revive_skipped(self, side: str) -> None:
        """「跳过」是这次不处理、下次还在：这一侧再总结一次时，跳过的回到待审。"""
        with json_store.LOCK:
            items = self.load()
            skipped = [p for p in items if p.status == STATUS_SKIPPED and p.side == side]
            for proposal in skipped:
                proposal.status, proposal.reviewed_at = STATUS_PENDING, ""
            if skipped:
                self.save(items)

    def expire(self, side: str, before: str) -> int:
        """这一侧 ``before``（和 ``run_at`` 同一种本地时间写法）之前提的、还在待审的收起来；返回收了几条。"""
        with json_store.LOCK:
            items = self.load()
            old = [p for p in items if p.status == STATUS_PENDING and p.side == side and p.run_at and p.run_at < before]
            for proposal in old:
                proposal.status = STATUS_EXPIRED
            if old:
                self.save(items)
            return len(old)

    def pending(self) -> list[Proposal]:
        return [p for p in self.load() if p.status == STATUS_PENDING]

    def get(self, pid: str) -> Proposal | None:
        return next((p for p in self.load() if p.id == pid), None)

    def update(self, proposal: Proposal) -> None:
        with json_store.LOCK:
            items = self.load()
            for index, item in enumerate(items):
                if item.id == proposal.id:
                    items[index] = proposal
                    break
            else:
                items.append(proposal)
            self.save(items)

    def dismissed_titles(self, side: str = md.SIDE_PERSONAL) -> list[str]:
        """这一侧拒掉的标题。按侧分：它们会拼进提示词，公司侧的标题不能进个人侧（个人 key）的提示词。"""
        return [p.title for p in self.load() if p.status == STATUS_REJECTED and p.side == side]

    def counts(self) -> dict:
        items = self.load()
        return {status: sum(1 for p in items if p.status == status) for status in STATUSES} | {"total": len(items)}


# ---------------------------------------------------------------- 跑一次


@dataclass
class RunResult:
    ok: bool = False
    error: str = ""
    candidates: int = 0
    proposals: int = 0            # 模型给的
    added: int = 0                # 并入提案库后真正新增的
    model: str = ""
    effort: str = ""
    tokens_in: int = 0
    tokens_out: int = 0
    seconds: float = 0.0
    run_at: str = ""
    truncated: bool = False       # 输出到了 max_tokens，只抢救到了前面几条
    dropped: int = 0              # 模型输出里解不出来、被丢掉的项数（截断的那半项不算）
    resend: bool = False          # 因为丢了项，这批候选下次整批重送
    expired: int = 0              # 放太久没审、这次收起来的旧提案（公司侧）
    side: str = md.SIDE_PERSONAL


def build_prompt(settings: dict, rows: list[dict], memory: str, dismissed: Iterable[str], language: str | None = None) -> str:
    template = md.prompt_template(settings, language)
    dismissed_text = "\n".join(f"- {t}" for t in dismissed) or "(无)"
    return wb.render_template(template, candidates=format_candidates(rows) or "(无)", memory=memory or "(无)",
                              dismissed=dismissed_text)


def run_once(now: dt.datetime, settings: dict, rows: list[dict], state: dict, provider, *,
             store: ProposalStore, complete: Callable, home: Path | None = None,
             entries_text: str = "", clock: Callable[[], float] | None = None, side: str = md.SIDE_PERSONAL,
             memory_fn: Callable[[list[dict]], str] | None = None) -> tuple[RunResult, dict]:
    """阻塞：挑候选 → 拼提示词 → 调模型 → 解析 → 并入提案库。返回 (结果, 新状态)。任何失败折成 ok=False。

    ``side``：只挑这一侧的候选、只带这一侧拒过的标题、提案记上这一侧。调用方按侧给 ``settings``
    （``md.side_settings``）、``complete``（公司侧 = WSL 里的 ``claude -p``）和 ``memory_fn``（公司侧的现有记忆在
    WSL 里，得经 wsl.exe 读）；公司侧没有 ``provider``。"""
    import time

    clock = clock or time.monotonic
    run_at = now.isoformat(timespec="seconds")
    result = RunResult(run_at=run_at, side=side)
    picked, newest = select_candidates(rows, state, side=side)
    result.candidates = len(picked)
    new_state = mark_attempt(state, now)

    def failed(reason: str) -> tuple[RunResult, dict]:
        result.error = reason
        return result, {**new_state, "last_error": reason}

    try:
        store.revive_skipped(side)
        dismissed = store.dismissed_titles(side)
    except OSError as exc:                              # 提案库读不了：先停下，别调了模型又存不进去
        return failed(str(exc))
    if not picked:
        result.ok = True
        new_state = {**new_state, "done_date": now.date().isoformat(), "last_run_at": run_at, "last_error": "",
                     "last_result": {"candidates": 0, "proposals": 0, "added": 0}}
        return result, new_state
    model = str(settings.get("model") or "") or str(getattr(provider, "model", "") or "")
    effort = str(settings.get("effort") or "") or str(getattr(provider, "effort", "") or "")
    result.model, result.effort = model, effort
    projects = sorted({repo_root(str(r.get("project") or "")) for r in picked if r.get("project")})
    memory = memory_fn(picked) if memory_fn is not None else memory_context(picked, home=home, entries_text=entries_text)
    prompt = build_prompt(settings, picked, memory, dismissed)
    started = clock()
    try:
        completion = complete(prompt, "", provider, model=model, effort=effort, timeout=TIMEOUT_S, max_tokens=MAX_TOKENS)
    except Exception as exc:  # noqa: BLE001 - ProviderError 和别的都折成失败原因
        result.seconds = round(clock() - started, 1)
        return failed(str(exc) or type(exc).__name__)
    result.seconds = round(clock() - started, 1)
    result.model = str(getattr(completion, "model", "") or model)
    result.tokens_in = int(getattr(completion, "input_tokens", 0) or 0)
    result.tokens_out = int(getattr(completion, "output_tokens", 0) or 0)
    data, dropped, tail_cut = parse_output(str(getattr(completion, "text", "") or ""))
    if data is None:
        return failed(t("distill.run.bad_json"))
    proposals = parse_proposals(data, projects=projects, run_at=run_at, side=side)
    stop = str(getattr(completion, "stop_reason", "") or "")
    if stop == "max_tokens" and tail_cut:
        dropped -= 1                                    # 末尾那半项是截断，下面有它自己的规则
    result.dropped = dropped
    if stop == "max_tokens" and len(picked) > 1:
        # 输出到顶：模型只写完了前面几条。游标只推到这批的一半，后一半下次重送（提案按 id 去重，重送无害）
        result.truncated = True
        newest = str(picked[len(picked) // 2 - 1].get("time") or "")
    elif dropped and not int(state.get("dropped_streak") or 0):
        # 中间有项解不出来：不知道它讲的是哪几条候选，这批整批再送一次；连着两次都丢就放行，不无限重送
        result.resend = True
    result.proposals = len(proposals)
    try:
        result.added = store.add(proposals)
    except OSError as exc:
        return failed(str(exc))
    result.ok = True
    taken = {} if result.resend else _mark_taken(rows, state, side, newest)
    new_state = {**new_state, **taken, "done_date": now.date().isoformat(), "last_run_at": run_at, "last_error": "",
                 "dropped_streak": 1 if result.resend else 0,
                 "last_result": {"candidates": result.candidates, "proposals": result.proposals, "added": result.added,
                                 "dropped": result.dropped,
                                 "model": result.model, "effort": result.effort, "tokens_in": result.tokens_in,
                                 "tokens_out": result.tokens_out, "seconds": result.seconds}}
    return result, new_state
