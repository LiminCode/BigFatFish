# -*- coding: utf-8 -*-
"""把一个进程已不在的对话重新开起来（零 Qt）。

三个入口都走这一份：冻结的会话小鱼（``session_pet_ui``）、消息记录里点一条（``session_history_service``）、会话看板的
「打开」（``panorama/sessions``）。去哪开由 ``claude_session_history.default_action`` 说了算：

- ``client``：Antigravity / Gemini 的，去它自己的客户端点开；
- ``desktop``：Claude 桌面版开的，按记着的桌面版会话 id 走深链；没记下就把桌面版调出来让用户点。**绝不开终端**——
  那个对话在桌面版里；
- ``vscode``：聚焦 / 打开当时的工作区，再发插件链接（只开文件夹看到的是空的新对话）；
- ``terminal``：其余的，在那个目录开终端 ``claude --resume``。

``SLOW`` 里的要读 VS Code 的窗口记录、碰 WSL 共享，WSL 不回话时一次要等一两分钟：不许在界面线程上做。
"""
from __future__ import annotations

import logging
import subprocess
from typing import Callable

from . import claude_session_history, claude_session_jump
from .claude_session_history import HistoryEntry
from .claude_session_info import SessionDetail
from .claude_session_jump import JumpResult
from .client_chats import CLIENTS
from .i18n import t

log = logging.getLogger(__name__)
SLOW = frozenset({"client", "vscode"})


def popen(argv: list[str]) -> bool:
    try:
        subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,  # noqa: S603
                         stderr=subprocess.DEVNULL, close_fds=True)
        return True
    except OSError:
        log.warning("重开对话：启动 %s 失败", argv[:1], exc_info=True)
        return False


def detail_of(entry: HistoryEntry) -> SessionDetail:
    """「最近的对话」里的一行 → ``reopen`` 要的那几样。"""
    extra: dict = {"host_session": entry.host_session} if entry.host_session else {}
    if entry.workspace:
        extra["workspace"] = dict(entry.workspace)
    return SessionDetail(agent=entry.agent, session_id=entry.session_id, title=entry.title, cwd=entry.cwd,
                         entrypoint=entry.entrypoint, distro=entry.distro, extra=extra)


def reopen(detail: SessionDetail, *, uri: Callable[[str], bool] = claude_session_jump.open_uri,
           raise_app: Callable[[], JumpResult] = claude_session_jump.raise_desktop,
           find_workspace: Callable[..., dict] = claude_session_jump.workspace_from_storage,
           resume_vscode: Callable[[SessionDetail], JumpResult] = claude_session_jump.resume_in_vscode,
           open_client: Callable[[str, str], JumpResult] = lambda agent, session_id: CLIENTS[agent].open(session_id),
           terminal_argv: Callable[..., list[str] | None] = claude_session_history.terminal_resume_argv,
           start: Callable[[list[str]], bool] = popen) -> JumpResult:
    """重开这个对话；返回给用户看的一句话结果。老会话没记工作区时顺路从 VS Code 的状态库找回来，写进
    ``detail.extra["workspace"]``（要不要记进历史由调用方定）。"""
    action = claude_session_history.default_action(detail)
    if action == "client":
        return open_client(detail.agent, detail.session_id)
    if action == "desktop":
        host = str(detail.extra.get("host_session") or "")
        if not host:
            return raise_app()
        ok = bool(uri(claude_session_jump.desktop_uri(host)))
        return JumpResult(ok, t("menu.session.opened_in_desktop") if ok else t("menu.session.couldn_t_open_desktop"))
    if not detail.cwd:
        return JumpResult(False, t("menu.session.no_record"))
    if action == "vscode":
        if not detail.extra.get("workspace"):
            try:
                found = find_workspace(detail.session_id, wsl=detail.is_wsl, distro=detail.distro)
            except Exception:  # noqa: BLE001 - 只是少一条线索
                log.debug("从 VS Code 的状态库找工作区失败", exc_info=True)
                found = {}
            if found:
                detail.extra["workspace"] = found
        return resume_vscode(detail)
    argv = terminal_argv(detail)
    if not argv or not start(argv):
        return JumpResult(False, t("history.result.no_terminal"))
    label = detail.title or claude_session_jump.folder_name(detail.cwd) or detail.session_id[:8]
    return JumpResult(True, t("history.result.resumed", label=label))
