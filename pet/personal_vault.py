# -*- coding: utf-8 -*-
"""个人助理的纯逻辑（零 Qt、不依赖 ``pet.chat``）：配置键、AI-Base 本地克隆、Windows git、Obsidian。

和工作笔记（``work_notes.py``）的差别：仓库是**个人**知识库 AI-Base 的本地克隆，git 直接用 Windows 的
``git.exe``（不经 WSL——那边登录的是公司账号），推送用肥鱼钥匙串里的 GitHub Token（和知识库同步 / GitHub
连接器共用的那一个），Token 只经环境变量交给 git，不进命令行。

随手记不经 AI：``capture_inbox`` 写进 ``0-Inbox/`` 一条一个文件，然后 ``sync_path`` 提交、拉取、推送。
提交说明只有日期时间，不带正文；本模块也不记录正文到日志。

``config.py`` 在导入时就要用 ``normalize``，所以这里不能导入 ``pet.chat``（钥匙串 Token 的读取是惰性导入）。
"""
from __future__ import annotations

import base64
import os
import re
import shutil
import subprocess
import sys
import threading
from pathlib import Path
from typing import Callable
from urllib.parse import quote

from . import bounded_process
from . import work_briefing as wb
from . import work_notes as wn
from .i18n import t

CONFIG_KEY = "personal"
#: 钥匙串里 GitHub Token 的条目名：同步、随手记推送、配置备份和聊天连接器共用这一个
GITHUB_TOKEN_REF = "connector/github"
#: 克隆里放公司知识库镜像的那个顶层目录（WSL 那边的 git 钩子单向写进来）
WORK_MIRROR_DIR = "4-Work"
OLD_COPY_DIR = "knowledge-base"
DEFAULT_TIME = "08:30"
#: 没在 PATH 里时的 Git for Windows 默认位置
GIT_FALLBACK = r"C:\Program Files\Git\cmd\git.exe"
GIT_TIMEOUT_S = 120.0
#: 退到 Git Credential Manager 时它可能弹浏览器登录：给足时间
FIRST_PUSH_TIMEOUT_S = 240.0
#: 只问远端、不动工作区的 fetch：有人在页面上等结果
FETCH_TIMEOUT_S = 30.0
EFFORT_LEVELS = ("low", "medium", "high", "xhigh", "max")
#: 设置页模型下拉里的几个常用名；留空 = 跟「AI 对话」里的模型一致
MODEL_CHOICES = ("claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5", "claude-fable-5-1")
TIME_CHOICES = ("07:00", "07:30", "08:00", "08:30", "09:00", "09:30", "10:00", "20:00", "21:00")

_AUTH_FAILED_MARKS = ("403", "401", "authentication failed", "could not read username", "permission denied",
                      "invalid username or token", "terminal prompts disabled")
#: ``.git`` 下面的这些东西在，说明克隆正处在某个操作的半截
_HALFWAY = (("rebase-merge", "in_progress"), ("rebase-apply", "in_progress"), ("MERGE_HEAD", "in_progress"),
            ("CHERRY_PICK_HEAD", "in_progress"), ("REVERT_HEAD", "in_progress"), ("index.lock", "locked"))
#: 个人知识库的克隆上一次只跑一条 git：随手记、整理、复习、个人简报的拉取、定时同步、会话记忆的镜像共用这一把
VAULT_LOCK = threading.Lock()

GitRunner = Callable[..., "tuple[int, str]"]


# ---------------------------------------------------------------- 配置

def default_repo_dir() -> str:
    base = os.environ.get("USERPROFILE") or str(Path.home())
    return os.path.join(base, "Github", "AI-Base")


def normalize_model(value) -> str:
    """空 = 跟聊天设置；否则只认模型名该有的字符。"""
    model = str(value or "").strip()
    return model if wb._MODEL_RE.fullmatch(model) else ""


def normalize_time(value) -> str:
    """同工作简报的写法，但退回的是这里的默认 08:30。"""
    match = wb._TIME_RE.fullmatch(str(value if value is not None else ""))
    if not match:
        return DEFAULT_TIME
    hour, minute = int(match.group(1)), int(match.group(2) or 0)
    return f"{hour:02d}:{minute:02d}" if hour < 24 and minute < 60 else DEFAULT_TIME


def normalize_effort(value) -> str:
    effort = str(value or "").strip().lower()
    return effort if effort in EFFORT_LEVELS else ""


def normalize(value) -> dict:
    data = value if isinstance(value, dict) else {}
    repo_dir = str(data.get("repo_dir") or "").strip() or default_repo_dir()
    return {
        "enabled": data.get("enabled", False) is True,
        "repo_dir": repo_dir,
        "time": normalize_time(data.get("time")),
        "model": normalize_model(data.get("model")),
        "effort": normalize_effort(data.get("effort")),
    }


def repo_ready(repo_dir: str | Path) -> bool:
    return bool(str(repo_dir or "")) and (Path(repo_dir) / ".git").exists()


def _mtime(path: Path) -> float | None:
    try:
        return path.stat().st_mtime
    except OSError:
        return None


def remote_contact(folder: Path, branch: str) -> tuple[float | None, bool]:
    """这个克隆上一次真的碰到远端是什么时候（时间戳，不知道是 ``None``），以及最近一次 fetch 是不是没连上。只看文件，不起进程。

    - ``.git/FETCH_HEAD``：每次 fetch / pull 都重写。**fetch 失败时 git 把它清空、修改时间照样更新**（本机 git 2.55 实测，
      本地路径和 https 都一样），所以只有非空的才算数；空的 = 最近一次没连上。
    - ``.git/logs/refs/remotes/origin/<分支>``：远端分支在本地的记录每动一次追加一行——push 成功也会动它，而 push 不写
      FETCH_HEAD。旁边的 ``origin/HEAD`` 是 clone 时写的：刚克隆下来、还没 fetch 过的，就按克隆那一刻算。
      几个里取最晚的。

    ``.git`` 不是目录（工作树、子模块）时两个都找不到，如实答不知道。
    """
    git_dir = folder / ".git"
    fetch_head = git_dir / "FETCH_HEAD"
    try:
        stat = fetch_head.stat()
        fetched, failed = (stat.st_mtime, False) if stat.st_size else (None, True)
    except OSError:
        fetched, failed = None, False
    remote_logs = git_dir / "logs" / "refs" / "remotes" / "origin"
    moved = _mtime(remote_logs / branch) if branch else None
    times = [stamp for stamp in (fetched, moved, _mtime(remote_logs / "HEAD")) if stamp is not None]
    return (max(times) if times else None), failed


# ---------------------------------------------------------------- 以前给聊天下载的那份副本（ADR 0032）

def _old_copy(config_dir: str | Path) -> list[Path]:
    root = Path(config_dir) / OLD_COPY_DIR
    try:
        return [p for p in root.iterdir() if p.name in ("current", "state.json") or p.name.startswith(("incoming-", "retired-", "state."))]
    except OSError:
        return []


def has_old_copy(config_dir: str | Path) -> bool:
    return bool(_old_copy(config_dir))


def remove_old_copy(config_dir: str | Path) -> None:
    """删掉肥鱼以前下载的 zip 副本（不会再更新，也没有必要在磁盘上多留一份）。只删它自己写的那几样，别的留着。"""
    for path in _old_copy(config_dir):
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path, ignore_errors=True)
        else:
            path.unlink(missing_ok=True)
    try:
        (Path(config_dir) / OLD_COPY_DIR).rmdir()       # 只有空了才删得掉
    except OSError:
        pass


# ---------------------------------------------------------------- Windows git

def git_exe() -> str | None:
    if sys.platform != "win32":
        return shutil.which("git")
    found = shutil.which("git")
    if found:
        return found
    return GIT_FALLBACK if Path(GIT_FALLBACK).exists() else None


def run_git(repo_dir: str | Path, args: list[str], *, timeout: float = GIT_TIMEOUT_S,
            env: dict | None = None) -> tuple[int, str]:
    """在克隆目录里跑一条 git，返回 (返回码, stdout+stderr)。任何失败折成非零返回码；没有 git 是 127。"""
    exe = git_exe()
    if not exe:
        return 127, ""
    full_env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", **(env or {})}
    try:
        code, out = bounded_process.run([exe, "-C", str(repo_dir), *args], env=full_env, timeout=timeout)
    except subprocess.TimeoutExpired:
        return 1, t("vault.git.timeout", seconds=int(timeout))
    except OSError as exc:
        return 1, f"{type(exc).__name__}: {exc}"
    return code, out.decode("utf-8", "replace")


def head(repo_dir: str | Path) -> str:
    """当前提交号的前 12 位；问不出来是空串。"""
    code, out = run_git(repo_dir, ["rev-parse", "HEAD"])
    return out.strip()[:12] if code == 0 else ""


def halfway(repo_dir: str | Path) -> str:
    """克隆是不是正处在某个操作的半截：``in_progress``（用户的 rebase / merge 还没做完）、``locked``（别的 git 正在动它）、
    空串。只看文件，不起进程。"""
    git_dir = Path(repo_dir) / ".git"
    return next((reason for name, reason in _HALFWAY if (git_dir / name).exists()), "")


def _halfway_reason(repo_dir: str | Path) -> str:
    state = halfway(repo_dir)
    return t(f"vault.git.{state}") if state else ""


def token_env(token: str) -> dict:
    """把 Token 作为 HTTP 头交给 git（环境变量，不进 argv / 不写文件），并关掉凭据助手免得它抢着问。"""
    token = str(token or "").strip()
    if not token:
        return {}
    basic = base64.b64encode(f"x-access-token:{token}".encode("utf-8")).decode("ascii")
    return {
        "GIT_CONFIG_COUNT": "2",
        "GIT_CONFIG_KEY_0": "credential.helper", "GIT_CONFIG_VALUE_0": "",
        "GIT_CONFIG_KEY_1": "http.https://github.com/.extraheader", "GIT_CONFIG_VALUE_1": f"Authorization: Basic {basic}",
    }


def github_token() -> str:
    """钥匙串里的 GitHub Token（与知识库同步 / 连接器共用）；没装 ``pet.chat`` 或没存过就是空。"""
    try:
        from .chat.connectors import stored_token
    except Exception:  # noqa: BLE001 - 不带聊天的打包变体
        return ""
    try:
        return str(stored_token() or "")
    except Exception:  # noqa: BLE001
        return ""


def describe_token_scopes(token: str, *, opener=None) -> str:
    """Token 的权限范围（给失败文案用）：classic PAT 回 ``X-OAuth-Scopes``；细粒度 Token 没有这个头。"""
    if not token:
        return ""
    import urllib.request

    opener = opener or urllib.request.urlopen
    req = urllib.request.Request("https://api.github.com/user",
                                 headers={"Authorization": f"Bearer {token}", "User-Agent": "big-fat-fish"})
    try:
        with opener(req, timeout=15) as response:
            scopes = response.headers.get("X-OAuth-Scopes")
    except Exception:  # noqa: BLE001
        return ""
    return str(scopes or "").strip() or "fine-grained"


def _auth_failed(out: str) -> bool:
    lowered = str(out or "").lower()
    return any(mark in lowered for mark in _AUTH_FAILED_MARKS)


def _remote(repo_dir, args: list[str], *, run: GitRunner, token: str, scopes=describe_token_scopes) -> tuple[int, str]:
    """要碰远端的命令：先用钥匙串 Token；被拒就让普通 git（Git Credential Manager）再试一次。"""
    if token:
        code, out = run(repo_dir, args, env=token_env(token))
        if code == 0 or not _auth_failed(out):
            return code, out
        hint = scopes(token)
        code, out = run(repo_dir, args, timeout=FIRST_PUSH_TIMEOUT_S)
        if code != 0:
            out = f"{out}\n[token scopes: {hint or '?'}]"
        return code, out
    return run(repo_dir, args, timeout=FIRST_PUSH_TIMEOUT_S)


def rebase_upstream(repo_dir: str | Path, *options: str, run: GitRunner = run_git) -> tuple[bool, int, str]:
    """把本地提交接到远端的新提交后面，返回 (成了?, 几个文件冲突, 报错)。没成就撤回到动手之前；只撤自己起的这次 rebase，
    所以调用前先看 ``halfway``。"""
    code, out = run(repo_dir, ["rebase", "-q", *options, "@{upstream}"])
    if code == 0:
        return True, 0, ""
    conflicts = [line for line in run(repo_dir, ["diff", "--name-only", "--diff-filter=U"])[1].splitlines() if line.strip()]
    if halfway(repo_dir) == "in_progress":
        run(repo_dir, ["rebase", "--abort"])
    return False, len(conflicts), out.strip()[-300:]


def _snapshot(repo_dir: str | Path, run: GitRunner) -> str:
    """已跟踪文件里没提交的改动，做成一个悬空提交（``git stash create``：不动工作区，也不进 stash 列表）；没有改动是空串。"""
    code, out = run(repo_dir, ["stash", "create"])
    match = re.search(r"^[0-9a-f]{40,64}$", out, re.MULTILINE) if code == 0 else None
    return match.group(0) if match else ""


def pull(repo_dir: str | Path, *, run: GitRunner = run_git, token: str = "") -> tuple[bool, str]:
    """拉远端（Obsidian / 网页端可能写过）：fetch，落后才 rebase。返回 (成了?, 为什么没成)。

    三种情况什么都不动、只报原因：用户自己的 rebase / merge 还没做完；没提交的改动和远端的新改动撞在同一处（先在对象库里
    试合一次，``git merge-tree``，不碰工作区）；本地提交和远端冲突（撤回自己起的那次 rebase）。别的没提交的改动先藏起来、
    接上之后放回。"""
    blocked = _halfway_reason(repo_dir)
    if blocked:
        return False, blocked
    code, out = _remote(repo_dir, ["fetch", "-q"], run=run, token=token)
    if code != 0:
        return False, out.strip()[-300:]
    if upstream_state(repo_dir, run=run)["behind"] == 0:
        return True, ""
    blocked = _halfway_reason(repo_dir)             # fetch 那几秒里用户可能自己动了手
    if blocked:
        return False, blocked
    edits = _snapshot(repo_dir, run)
    if edits and run(repo_dir, ["merge-tree", "--write-tree", "@{upstream}", edits])[0] == 1:
        return False, t("vault.git.collides")
    ok, conflicts, reason = rebase_upstream(repo_dir, "--autostash", run=run)
    if not ok:
        return False, t("vault.git.conflict", n=conflicts) if conflicts else reason
    if edits and run(repo_dir, ["ls-files", "-u"])[1].strip():      # 试合之后又被改了：藏起来的那份没能放回
        return False, t("vault.git.stash_kept")
    return True, ""


def fetch(repo_dir: str | Path, *, run: GitRunner = run_git, token: str = "", timeout: float = FETCH_TIMEOUT_S) -> tuple[bool, str]:
    """只问一次远端、不动工作区和本地分支（配置全景的「现在核对」）：之后「领先 / 落后几个提交」才是此刻的。

    每次尝试最多等 ``timeout`` 秒（Token 一次，被拒后凭据助手一次），比推送短得多：点的人在等按钮上的结果。
    没连上时 git 会把 ``FETCH_HEAD`` 清空——探针靠这个认出「最近一次没连上」（``panorama.probes.remote_contact``）。"""
    def capped(folder, args, **options):
        return run(folder, args, **{**options, "timeout": min(options.get("timeout", timeout), timeout)})

    code, out = _remote(repo_dir, ["fetch", "-q"], run=capped, token=token)
    return code == 0, "" if code == 0 else out.strip()[-300:]


def upstream_state(repo_dir: str | Path, *, run: GitRunner = run_git) -> dict:
    """本地记得的远端分支此刻指向哪（提交号前 12 位）、本地比它落后 / 领先几个提交。两条本地命令，不联网。

    fetch 前后各问一次，就知道这次 fetch 带回了什么（运行记录里那条 ``git`` 效果）。问不出来（没有上游、不是克隆）
    时 ``head`` 是空串、两个数是 ``None``——问不出来不等于没有差距。"""
    code, out = run(repo_dir, ["rev-parse", "@{upstream}"])
    head = out.strip()[:12] if code == 0 else ""
    code, out = run(repo_dir, ["rev-list", "--left-right", "--count", "@{upstream}...HEAD"])
    counts = out.split() if code == 0 else []
    if len(counts) == 2 and all(count.isdigit() for count in counts):
        return {"head": head, "behind": int(counts[0]), "ahead": int(counts[1])}
    return {"head": head, "behind": None, "ahead": None}


def sync_path(repo_dir: str | Path, rel_path: str | list[str], message: str, *, run: GitRunner = run_git,
              token: str = "", removed: list[str] | tuple = ()) -> tuple[bool, str]:
    """仓库里的一个或几个文件：add → 有变化才 commit → 拉取 → push（随手记、随手记的整理、复习、会话记忆镜像共用）。
    只提交这几个文件：用户自己暂存着的别的东西留在暂存区。用户的 rebase / merge 还没做完时什么都不动，返回原因。

    ``removed``：这次删掉的文件（随手记整理完，收件箱那条和它的图）。用 ``rm --cached --ignore-unmatch`` 记下删除：
    git 从没见过的路径（还没提交过就被整理掉的）不算错。"""
    blocked = _halfway_reason(repo_dir)
    if blocked:
        return False, blocked
    paths = [rel_path] if isinstance(rel_path, str) else list(rel_path)
    if paths:
        code, out = run(repo_dir, ["add", "--", *paths])
        if code != 0:
            return False, out.strip()[-300:]
    if removed:
        code, out = run(repo_dir, ["rm", "--cached", "-q", "--ignore-unmatch", "--", *removed])
        if code != 0:
            return False, out.strip()[-300:]
    if paths or removed:
        code, out = run(repo_dir, ["diff", "--cached", "--name-only", "--no-renames", "-z", "--", *paths, *removed])
        if code != 0:
            return False, out.strip()[-300:]
        changed = [name for name in out.split("\0") if name]
        if changed:
            code, out = run(repo_dir, ["commit", "-q", "-m", message, "--", *changed])
            if code != 0:
                return False, out.strip()[-300:]
    ok, reason = pull(repo_dir, run=run, token=token)
    if not ok:
        return False, reason
    code, out = _remote(repo_dir, ["push", "-q"], run=run, token=token)
    return code == 0, "" if code == 0 else out.strip()[-300:]


# ---------------------------------------------------------------- Obsidian

def obsidian_vault_uri(repo_dir: str | Path, vaults: dict | None = None) -> str:
    """克隆目录已登记成 Obsidian 库 → 打开它的 INDEX.md 的地址；没登记返回空。

    用 ``path=`` 而不是 ``vault=``：Drive 上那份旧库的名字也叫 AI-Base，按名字会打开错的那个。"""
    vaults = wn.obsidian_vaults() if vaults is None else vaults
    wanted = wn._norm(str(repo_dir))
    for vault in vaults.values():
        vault_path = str(vault.get("path") or "") if isinstance(vault, dict) else ""
        if vault_path and wn._norm(vault_path) == wanted:
            target = Path(repo_dir) / "INDEX.md"
            return "obsidian://open?path=" + quote(str(target if target.exists() else Path(repo_dir)), safe="")
    return ""

