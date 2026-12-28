# -*- coding: utf-8 -*-
"""时间轴页（``/report/activity``）：什么时候跑了什么、对知识库的仓库做了什么，按时间倒序排成一条瀑布流。

配置全景是某一刻的截面；这一页是时间轴。它有两个来源（ADR 0019），在这里按**提交号**对上：

- **运行记录**（``run_journal``）：肥鱼自己跑的每一件事——哪个任务、被什么触发、每步多久、结果；
- **git**：知识库克隆里「远端分支」的提交（``git log @{upstream}``，本地命令，不联网）。两个仓库：个人知识库，和工作知识库
  （AI-Base-Memory，读它的 WSL 克隆和 Obsidian 副本，按提交号合并）。每个提交带正文和改动的文件：推送了什么，展开就看得清。

一次同步在运行记录里写下它推上去的提交号（``pushed_ids``）。对得上的提交挂在那次运行下面；对不上的是别处写的
（云端的会话、别的机器、肥鱼里还没接入运行记录的功能），单独成行。**远端的提交只和上一次核对时一样新**，页面顶上写明是哪一刻。

三种行（``timeline``）：

- ``run``：一次有事可说的运行（办成了、没办成、等用户）；能展开看每步耗时和它推上去的提交；
- ``quiet``：同一个任务连着几次「跑了、没事可做」折成一行——每小时一次的核对不该把真正的变化淹掉；
  折叠不跨天（``outside`` 也是）：一行说的是哪一天的事，看日期小标题就知道；
- ``outside``：别处写的提交，同一个作者连着的几个折成一行，能展开。

页面上方是每个任务此刻的状态（``job_status``）：上次什么时候、结果、最近几次的色块条。

用的是报告页那张外壳：这里把整页内容渲染成 HTML 交出去（``html`` 字段），页面脚本不用认识它。**提交说明、作者名、
报错都是外面来的字，一律转义。** 提交说明只在这一页现读现画，不进运行记录、不落离线快照（报告页本来就不落）。

provider 要起 git，所以标了 ``off_gui``：服务在请求线程上调它，它只回一次界面线程（读克隆目录和主题偏好）。
"""
from __future__ import annotations

import datetime as dt
import html
import re
from pathlib import Path
from typing import Callable

from .. import claude_hooks
from .. import personal_vault as pv
from ..i18n import t
from . import probes

REPORT = "activity"
RUNS = 300          # 最多看最近这么多条运行记录
COMMITS = 200       # 每个仓库最多看远端分支上最近这么多个提交
STRIP = 12          # 每个任务的色块条留最近几次
BODY_LINES = 40     # 一个提交的正文最多留这么多行
PATHS = 50          # 一个提交最多列这么多个文件
GIT_TIMEOUT_S = 20.0
#: 仓库：个人知识库 / 工作知识库（AI-Base-Memory）
VAULT, WORK = "vault", "work"
#: 工作知识库在 WSL 里的克隆：公司侧 Claude 的主目录，固定在这里（公司侧 ``~/.claude/CLAUDE.md`` 里写的就是它）
WORK_CLONE = probes.WORK_CLONE
_RECORD, _FIELD = "\x1e", "\x1f"
_TRAILER = re.compile(r"^\s*Co-Authored-By:", re.IGNORECASE)
_WSL_GIT = 'd=$1; shift; case $d in "~/"*) d=$HOME/${d#"~/"};; esac; exec git -C "$d" "$@"'


def _git_effect(run: dict) -> dict:
    return next((e for e in run.get("effects") or [] if isinstance(e, dict) and e.get("kind") == "git"), {})


# ───────────────────────── 读 git ─────────────────────────

def read_commits(repo_dir: str | Path, *, run: pv.GitRunner = pv.run_git, limit: int = COMMITS, repo: str = VAULT) -> list[dict]:
    """远端分支上最近的提交，新的在前：``{id（前 12 位）, at（本地时间）, author, subject, body（正文各行）, paths（[(状态, 路径)]）,
    files, repo}``。问不出来是空列表。

    ``at`` 用提交时间而不是写作时间：rebase 过的提交，落到远端的那一刻才是它在时间轴上的位置。分隔符写成 git 的
    ``%x1e`` / ``%x1f``，参数全是 ASCII——经 ``wsl.exe`` 传参也原样到达。"""
    code, out = run(repo_dir, ["log", "@{upstream}", f"-n{limit}", "--name-status", "--date=format-local:%Y-%m-%d %H:%M:%S",
                               "--format=%x1e%H%x1f%cd%x1f%an%x1f%s%x1f%b%x1f"], timeout=GIT_TIMEOUT_S)
    if code != 0:
        return []
    commits = []
    for record in out.split(_RECORD)[1:]:
        fields = record.split(_FIELD)
        if len(fields) != 6:
            continue
        body = [line.rstrip() for line in fields[4].strip().splitlines() if not _TRAILER.match(line)]
        while body and not body[-1]:
            body.pop()
        paths = []
        for line in fields[5].splitlines():
            parts = line.split("\t")
            if len(parts) >= 2 and parts[0][:1].isalpha():
                paths.append((parts[0][:1], parts[-1]))
        commits.append({"id": fields[0][:12], "at": fields[1], "author": fields[2], "subject": fields[3], "body": body[:BODY_LINES],
                        "paths": paths[:PATHS], "files": len(paths), "repo": repo})
    return commits


def wsl_git(wsl: Callable[..., tuple[int, str]]) -> pv.GitRunner:
    """在 WSL 里跑 git 的执行器，签名和 ``pv.run_git`` 一样。目录可以写 ``~/...``（在 WSL 里展开）；目录和参数都作为 ``sh`` 的参数传，
    不拼进命令行。"""
    def run(repo_dir, args, *, timeout: float = GIT_TIMEOUT_S, **_options) -> tuple[int, str]:
        return wsl(["-e", "sh", "-c", _WSL_GIT, "sh", str(repo_dir), *args], timeout=timeout)
    return run


def read_work_commits(windows_copy: str, wsl_clone: str, *, run: pv.GitRunner = pv.run_git,
                      wsl: Callable[..., tuple[int, str]] | None = None) -> list[dict]:
    """工作知识库远端分支上的提交，新的在前。它有两个副本推到同一个远端：WSL 克隆（公司侧 Claude 在那里推）和 Windows 上的
    Obsidian 副本（肥鱼推笔记）。各自的远端分支只和各自上次拉取时一样新，所以两边都读、按提交号合并。"""
    found: dict[str, dict] = {}
    if wsl_clone:
        for commit in read_commits(wsl_clone, run=wsl_git(wsl or claude_hooks.run_wsl), repo=WORK):
            found.setdefault(commit["id"], commit)
    if windows_copy and pv.repo_ready(windows_copy):
        for commit in read_commits(windows_copy, run=run, repo=WORK):
            found.setdefault(commit["id"], commit)
    return sorted(found.values(), key=lambda commit: commit["at"], reverse=True)[:COMMITS]


# ───────────────────────── 合并成一条时间轴 ─────────────────────────

def timeline(runs: list[dict], commits: list[dict]) -> list[dict]:
    """运行记录和提交排成一条，新的在前。``runs`` / ``commits`` 都是新的在前。纯函数。"""
    by_id = {commit["id"]: commit for commit in commits}
    pushed_by_fish: set[str] = set()
    items = []
    for run in runs:
        ids = [str(sha) for sha in _git_effect(run).get("pushed_ids") or []]
        pushed_by_fish.update(ids)
        items.append((str(run.get("at") or ""), 0, {"kind": "run", "at": str(run.get("at") or ""), "run": run,
                                                     "commits": [by_id[sha] for sha in ids if sha in by_id]}))
    for commit in commits:
        if commit["id"] not in pushed_by_fish:
            items.append((commit["at"], 1, {"kind": "outside", "at": commit["at"], "since": commit["at"], "author": commit["author"],
                                            "repo": commit.get("repo", VAULT), "commits": [commit]}))
    items.sort(key=lambda item: (item[0], -item[1]), reverse=True)
    rows: list[dict] = []
    for _at, _order, row in items:
        last = rows[-1] if rows else None
        if row["kind"] == "outside":
            if (last and last["kind"] == "outside" and last["author"] == row["author"] and last["repo"] == row["repo"]
                    and last["since"][:10] == row["at"][:10]):
                last["commits"].extend(row["commits"])
                last["since"] = row["at"]
            else:
                rows.append(row)
            continue
        run = row["run"]
        if run.get("result") == "noop" and not _missed(run):
            if last and last["kind"] == "quiet" and last["job"] == run.get("job") and last["since"][:10] == row["at"][:10]:
                last["count"] += 1
                last["since"] = row["at"]
            else:
                rows.append({"kind": "quiet", "at": row["at"], "since": row["at"], "job": run.get("job"), "trigger": run.get("trigger"), "count": 1})
            continue
        rows.append(row)
    return rows


def job_status(runs: list[dict]) -> list[dict]:
    """每个任务此刻的状态，最近跑过的在前：``{job, at, result, runs（一共几次）, strip（最近几次的结果，最新的在右）}``。"""
    jobs: dict[str, dict] = {}
    for run in runs:                                    # 新的在前：第一次见到的就是最近一次
        job = str(run.get("job") or "")
        entry = jobs.setdefault(job, {"job": job, "at": str(run.get("at") or ""), "result": str(run.get("result") or ""), "runs": 0, "strip": []})
        entry["runs"] += 1
        if len(entry["strip"]) < STRIP:
            entry["strip"].insert(0, str(run.get("result") or ""))
    return list(jobs.values())


# ───────────────────────── 说成人话 ─────────────────────────

def _name(prefix: str, key: str) -> str:
    """``activity.<前缀>.<键>`` 的字；字表里没有（还没起名字的任务）就原样显示那个键。"""
    full = f"activity.{prefix}.{key}"
    text = t(full)
    return key if text == full else text


def trigger_name(trigger) -> str:
    """触发原因的字（「定时」「你点的」……）；没登记的原样显示。"""
    return _name("trigger", str(trigger or ""))


def _windows_sentence(effect: dict, result) -> str:
    """桌面布局的一次恢复：「挪 3 · 钉 1 · 本来就在 5 · 2 个没出现 · 1 个挪不成」，只说不是 0 的。挪不了的 Windows 上一句话说完。"""
    if result == "skipped":
        return t("activity.did.windows_unsupported")
    parts = [t(f"activity.did.windows_{key}", n=int(effect.get(key) or 0))
             for key in ("moved", "pinned", "placed", "created", "launched", "missing", "failed") if effect.get(key)]
    return " · ".join(parts) or t("activity.result.noop")


def _missed(run: dict) -> int:
    """解锁后的补查：锁屏期间跳过了几次（别的运行是 0）。这一次就算没有新的也单独占一行，不折进「N 次，没有变化」。"""
    return next((int(e.get("missed") or 0) for e in run.get("effects") or [] if isinstance(e, dict) and e.get("kind") == "found"), 0)


def describe(run: dict) -> str:
    """一次运行做了什么，一句话。"""
    effect, result = _git_effect(run), run.get("result")
    if effect.get("conflicts"):
        return t("activity.did.conflict", n=effect["conflicts"])
    if effect.get("blocked"):
        return t("activity.did.blocked")
    if effect.get("review"):
        return t("activity.did.review", n=effect.get("files", 0), d=effect.get("deletions", 0))
    effects = [e for e in run.get("effects") or [] if isinstance(e, dict)]
    windows = next((e for e in effects if e.get("kind") == "windows"), None)
    if windows is not None:                                 # 桌面布局：挪了几个、钉了几个、没出现的、挪不成的
        return _windows_sentence(windows, result)
    if result == "failed":
        return t("activity.did.failed")
    if _missed(run):                                        # Slack 关注解锁后的补查：跳过几次、新的几条
        new = next(int(e.get("new") or 0) for e in effects if e.get("kind") == "found")
        return t("activity.did.caught_up", n=_missed(run)) + " · " + (t("activity.did.found", n=new) if new else t("activity.did.found_none"))
    if result == "noop":
        return t("activity.result.noop")
    reviewed = next((e for e in effects if e.get("kind") == "reviewed"), None)
    if reviewed is not None:                                # 复习打完分之后的推送：推了几条
        return t("activity.did.reviewed", n=reviewed.get("notes", 0))
    speech = next((e for e in effects if e.get("kind") == "speech"), None)
    if speech is not None:                                  # 长材料朗读：合成了几段、多少字符（按计费口径）、哪个模型
        return t("activity.did.spoke", chunks=speech.get("chunks", 0), chars=speech.get("chars", 0),
                 billed=speech.get("actual") or speech.get("billed", 0), model=speech.get("model") or "?")
    notes = next((e for e in effects if e.get("kind") == "notes"), None)
    extra = next((e for e in effects if e.get("kind") in ("model", "found")), None)
    if notes is not None:                                   # 随手记的整理：整理了几条、还剩几条、用的模型
        model = extra or {}
        text = t("activity.did.organized", n=notes.get("organized", 0))
        if notes.get("left"):
            text += " · " + t("activity.did.inbox_left", n=notes["left"])
        if notes.get("skipped") or notes.get("failed"):
            text += " · " + t("activity.did.held", n=int(notes.get("skipped") or 0) + int(notes.get("failed") or 0))
        return text + " · " + t("activity.did.model_cost", model=model.get("model") or "?",
                                tokens=int(model.get("tokens_in") or 0) + int(model.get("tokens_out") or 0))
    if extra and extra["kind"] == "model":                  # 调模型的功能（简报）：用了哪个模型、多少 token
        return t("activity.did.generated", model=extra.get("model") or "?", tokens=int(extra.get("tokens_in") or 0) + int(extra.get("tokens_out") or 0))
    if extra and extra["kind"] == "found":                  # 去看了一眼的功能（Slack 关注）：新的有几条
        return t("activity.did.found", n=extra.get("new", 0))
    if effect.get("op") == "fetch":
        return t("activity.did.checked", behind=effect.get("behind", 0) or 0, ahead=effect.get("ahead", 0) or 0)
    if effect.get("op") == "sync":
        text = t("activity.did.synced", pulled=effect.get("pulled", 0), pushed=effect.get("pushed", 0))
        return text + (" · " + t("activity.did.committed", n=effect["files"]) if effect.get("files") else "")
    return _name("result", str(result or ""))


def _commit_detail(commit: dict) -> str:
    """提交的正文和改动的文件：推送了什么，展开就看得到。"""
    body = "\n".join(commit.get("body") or [])
    paths = commit.get("paths") or []
    more = commit.get("files", 0) - len(paths)
    parts = f'<pre class="wbody">{html.escape(body)}</pre>' if body else ""
    if paths:
        items = "".join(f'<li><i class="p-{html.escape(status)}">{html.escape(status)}</i>{html.escape(path)}</li>' for status, path in paths)
        items += f'<li class="wmore">{html.escape(t("activity.more_files", n=more))}</li>' if more > 0 else ""
        parts += f'<ul class="wpaths">{items}</ul>'
    return parts


def _commit_list(commits: list[dict]) -> str:
    rows = "".join(f'<li><span class="wt">{html.escape(c["at"][11:16])}</span><code>{html.escape(c["id"][:7])}</code>'
                   f'<span class="ws">{html.escape(c["subject"])}</span><span class="wn">{html.escape(t("activity.files", n=c["files"]))}</span>'
                   f'{_commit_detail(c)}</li>'
                   for c in commits)
    return f'<ul class="wcommits">{rows}</ul>'


def _steps(run: dict) -> str:
    steps = [step for step in run.get("steps") or [] if isinstance(step, dict)]
    if not steps:
        return ""
    bars = "".join(f'<span style="flex:{max(float(step.get("seconds") or 0), 0.05):.2f}">{html.escape(str(step.get("name", "")))} '
                   f'{float(step.get("seconds") or 0):.1f}</span>' for step in steps)
    return f'<div class="wsteps">{bars}</div>'


def _row(row: dict) -> str:
    time = html.escape(row["at"][11:16])
    if row["kind"] == "quiet":
        span = time if row["count"] == 1 else f'{html.escape(row["since"][11:16])}–{time}'
        return (f'<div class="wrow quiet"><span class="wt">{span}</span><span class="who fish">{html.escape(_name("trigger", str(row["trigger"])))}</span>'
                f'<span class="wm">{html.escape(_name("job", str(row["job"])))} · {html.escape(t("activity.quiet", n=row["count"]))}</span></div>')
    if row["kind"] == "outside":
        count = len(row["commits"])
        files = sum(c["files"] for c in row["commits"])
        what = row["commits"][0]["subject"] if count == 1 else t("activity.outside", n=count)
        return (f'<details class="wrow outside"><summary><span class="wt">{time}</span><span class="who other">{html.escape(row["author"])}</span>'
                f'<span class="wm"><span class="wrepo repo-{html.escape(row["repo"])}">{html.escape(_name("repo", row["repo"]))}</span> {html.escape(what)}</span>'
                f'<span class="we">{html.escape(t("activity.files", n=files))}</span></summary>{_commit_list(row["commits"])}</details>')
    run = row["run"]
    result = str(run.get("result") or "")
    head = (f'<span class="wt">{time}</span><span class="who fish">{html.escape(_name("trigger", str(run.get("trigger"))))}</span>'
            f'<span class="wm">{html.escape(_name("job", str(run.get("job"))))} · <span class="r-{html.escape(result)}">{html.escape(describe(run))}</span></span>'
            f'<span class="we">{html.escape(t("activity.seconds", n=run.get("seconds", 0)))}</span>')
    error = f'<p class="werr">{html.escape(str(run["error"]))}</p>' if run.get("error") else ""
    body = _steps(run) + (_commit_list(row["commits"]) if row["commits"] else "") + error
    if not body:
        return f'<div class="wrow run">{head}</div>'
    return f'<details class="wrow run"><summary>{head}</summary>{body}</details>'


def render(rows: list[dict], jobs: list[dict]) -> str:
    """整页内容的 HTML：上面每个任务一行状态，下面按天分组的瀑布流。没有东西可画返回空串。"""
    if not rows and not jobs:
        return ""
    parts = []
    if jobs:
        def strip(job: dict) -> str:
            return "".join(f'<i class="s-{html.escape(result)}" title="{html.escape(_name("result", result))}"></i>' for result in job["strip"])

        lines = "".join(
            f'<div class="wjob"><span class="wm">{html.escape(_name("job", job["job"]))}</span>'
            f'<span class="r-{html.escape(job["result"])}">{html.escape(_name("result", job["result"]))}</span>'
            f'<span class="wt">{html.escape(job["at"][5:16])}</span><span class="wstrip">{strip(job)}</span>'
            f'<span class="we">{html.escape(t("activity.runs", n=job["runs"]))}</span></div>' for job in jobs)
        parts.append(f'<section class="wjobs"><h3>{html.escape(t("activity.jobs_title"))}</h3>{lines}</section>')
    day = ""
    for row in rows:
        if row["at"][:10] != day:
            day = row["at"][:10]
            parts.append(f'<h3 class="wday">{html.escape(day)}</h3>')
        parts.append(_row(row))
    return f'<div class="waterfall">{"".join(parts)}</div>'


# ───────────────────────── provider ─────────────────────────

def provider(journal, context: Callable[[], dict], on_gui: Callable[[Callable[[], object]], object], *,
             run: pv.GitRunner = pv.run_git, wsl: Callable[..., tuple[int, str]] | None = None) -> Callable[[], dict]:
    """时间轴页的 provider。``context()`` 在界面线程上跑（经 ``on_gui``），给 ``{repo_dir, work_repo_dir, theme}``；其余都在调用它的
    那条线程上（请求线程）：读运行记录、个人知识库一次 ``git log``、工作知识库两次（WSL 克隆 + Obsidian 副本）。读不到的仓库就不画它的提交。"""
    def build() -> dict:
        ctx = on_gui(context)
        repo_dir = str(ctx.get("repo_dir") or "")
        runs = journal.read(RUNS)
        commits = read_commits(repo_dir, run=run) if repo_dir and pv.repo_ready(repo_dir) else []
        work = read_work_commits(str(ctx.get("work_repo_dir") or ""), str(ctx.get("work_clone", WORK_CLONE) or ""), run=run, wsl=wsl)
        rows = timeline(runs, sorted(commits + work, key=lambda commit: commit["at"], reverse=True))
        outside = sum(len(row["commits"]) for row in rows if row["kind"] == "outside")
        checked = ""
        if commits:
            code, branch = run(repo_dir, ["rev-parse", "--abbrev-ref", "HEAD"], timeout=GIT_TIMEOUT_S)
            stamp, _failed = pv.remote_contact(Path(repo_dir), branch.strip() if code == 0 else "")
            checked = dt.datetime.fromtimestamp(stamp).strftime("%Y-%m-%d %H:%M") if stamp else ""
        return {
            "id": REPORT, "title": t("activity.title"), "theme": ctx.get("theme") or "dark", "available": True,
            "summary": t("activity.summary", runs=len(runs), outside=outside) if rows else "",
            "generated": t("activity.as_of", when=checked) if checked else "", "usage": [],
            "html": render(rows, job_status(runs)), "sections": [], "busy": False, "busy_text": "", "empty_text": t("activity.empty"),
            "error": "", "action": None, "actions": [], "composer": None, "details": [], "settings_focus": "",
        }

    from .render import own_window            # render → sources → 本模块：放在顶上是循环导入

    build.off_gui = True
    return own_window(build, "activity-icon.svg", lambda: t("activity.title"))
