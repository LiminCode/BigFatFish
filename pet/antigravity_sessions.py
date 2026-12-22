# -*- coding: utf-8 -*-
"""Antigravity 的对话 → 会话小鱼那一层认的逐会话更新（和 Claude Code 通道的 ``session_update`` 同一个形状）。

Claude Code 有 hook 会主动报；Antigravity 没有，这里隔 ``POLL_MS`` 看一眼它的对话库（见 ``antigravity_records``）：

- **没变就不读**：界面线程上只 stat 几个文件（实测 0.03 ms）；变了、有对话在跑、或者满 ``IDLE_READ_S`` 秒才起一次后台读（约 2 ms）。
- **动过才生鱼**（用户 2026-12-21 定）：第一次读到的那些只记个底，不生鱼；之后哪个对话开始回答了才报「工作中」。例外是
  肥鱼以前就给它生过鱼的（``known``，来自「最近的对话」）：客户端还开着就认领回来，不然每次重启它们都会变成冻结的。
- **客户端关了**，它的对话全部报 ``gone``：小鱼按现有规则变成冻结的，保留天数也是同一个设置。
- 回答太短、两次看之间就答完了的，凭「最后一次提问的时间变新了」补报一次工作中再报休息中。

``AntigravityTracker`` 是纯逻辑；``AntigravitySessions`` 是界面线程上的 QObject。提问和回答的正文这里一个字都不读。
"""
from __future__ import annotations

import logging
import os
import sys
import time
from pathlib import Path
from typing import Callable, Iterable

from PySide6.QtCore import QObject, QTimer, Signal

from . import antigravity_records as records
from .off_ui import OffUi

log = logging.getLogger(__name__)

AGENT = records.AGENT
#: 每个数据目录对应的程序：它在跑，那边的对话才算开着
PROCESSES = {"antigravity": "antigravity.exe", "antigravity-cli": "agy.exe"}
_DAY_S = 86400.0


class AntigravityTracker:
    """一次读到的对话表 → 该报出去的更新。``feed`` 之间记着：每个对话最后一次提问的时刻、报过的那些此刻是什么阶段。"""

    def __init__(self) -> None:
        self._asked: dict[str, float] | None = None         # None = 还没有底
        self._live: dict[str, dict] = {}

    def busy(self) -> bool:
        """有对话在跑 / 等批准：等批准写在另一个库里，那几份的 stat 不会变，所以这时每次都要读。"""
        return any(item["phase"] != "resting" for item in self._live.values())

    def feed(self, rows: Iterable[dict], *, running: Iterable[str], known: Iterable[str] = (), now: float, keep_days: float = 3) -> list[dict]:
        rows, running, known = {row["session_id"]: row for row in rows}, set(running), set(known)
        first, before = self._asked is None, self._asked or {}
        self._asked = {session_id: row["asked"] for session_id, row in rows.items()}
        out: list[dict] = []

        def tell(row: dict, phase: str, **extra) -> None:
            session_id = row["session_id"]
            fresh = {"phase": phase, "title": row["title"], "cwd": row["cwd"],
                     "viewed": "1" if phase == "resting" and row["viewed"] >= row["seen"] else ""}
            if self._live.get(session_id) != fresh:
                self._live[session_id] = fresh
                out.append({"sessionId": session_id, "entrypoint": row["entry"], **fresh, **extra})

        for session_id, row in rows.items():
            if row["entry"] not in running:
                continue
            phase = row["state"] if row["state"] in ("working", "waiting") else "resting"
            if phase != "resting":
                tell(row, phase, **({"adopted": "1"} if first else {}))
            elif first:
                if session_id in known and now - row["seen"] < keep_days * _DAY_S:
                    # 提过问、之后又动过 = 它答过了，在等用户回话
                    tell(row, phase, adopted="1", awaited_at=row["seen"] if row["seen"] > row["asked"] > 0 else 0.0)
            elif row["asked"] > before.get(session_id, 0.0) and self._live.get(session_id, {}).get("phase") in (None, "resting"):
                tell(row, "working")
                tell(row, phase)
            elif session_id in self._live:
                tell(row, phase)
        for session_id in list(self._live):
            row = rows.get(session_id)
            settled = row is not None and self._live[session_id]["phase"] == "resting" and now - row["seen"] >= keep_days * _DAY_S
            if row is None or row["entry"] not in running or settled:
                del self._live[session_id]
                out.append({"sessionId": session_id, "phase": "gone"})
        if not running:
            self._asked = None                               # 客户端关了：下次打开重新记底、按 known 认领
        return out


class ProcessWatch:
    """哪几个程序在跑。记住上次找到的进程号，还活着就不把全部进程翻一遍（翻一遍约 14 ms）。"""

    def __init__(self, names: dict[str, str]) -> None:
        self._names, self._pids = dict(names), {}

    def running(self) -> set[str]:
        import psutil

        for entry, pid in list(self._pids.items()):
            try:
                alive = psutil.Process(pid).name().lower() == self._names[entry]
            except psutil.Error:
                alive = False
            if not alive:
                del self._pids[entry]
        missing = {name: entry for entry, name in self._names.items() if entry not in self._pids}
        if missing:
            for process in psutil.process_iter(["name"]):
                entry = missing.get(str(process.info.get("name") or "").lower())
                if entry:
                    self._pids.setdefault(entry, process.pid)
        return set(self._pids)


class AntigravitySessions(QObject):
    """定时看一眼 Antigravity 的对话库，把变化报成 ``session_update(通道, 更新)``。界面线程上建、界面线程上用。"""

    session_update = Signal(str, object)

    POLL_MS = 2000
    #: 库没动静时也隔这么久读一次：客户端开没开着不写在库里
    IDLE_READ_S = 30.0

    def __init__(self, *, enabled: Callable[[], bool], known: Callable[[], Iterable[str]] = tuple, keep_days: Callable[[], float] = lambda: 3,
                 base: Path | str | None = None, read: Callable[..., list] = records.read_rows,
                 running: Callable[[], set] | None = None, clock: Callable[[], float] = time.time,
                 spawn: Callable | None = None, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._enabled, self._known, self._keep_days, self._read, self._clock = enabled, known, keep_days, read, clock
        self._base = str(base or Path.home() / ".gemini")
        self._running = running or ProcessWatch(PROCESSES).running
        self._tracker = AntigravityTracker()
        self._worker = OffUi(self, name="pet-antigravity-read", spawn=spawn)
        self._seen_signature: tuple | None = None
        self._read_at = float("-inf")
        self._timer = QTimer(self)
        self._timer.setInterval(self.POLL_MS)
        self._timer.timeout.connect(self.poll)

    def start(self) -> None:
        self._timer.start()

    def stop(self) -> None:
        self._timer.stop()

    def poll(self) -> None:
        if not self._enabled():
            self._feed([], set())                            # 关掉了：它的小鱼离场，再打开时重新记底
            return
        if self._worker.busy():
            return
        signature, now = records.signature(self._base), self._clock()
        if not any(signature):
            return                                           # 这台机器上没有 Antigravity
        if signature == self._seen_signature and not self._tracker.busy() and now - self._read_at < self.IDLE_READ_S:
            return
        self._seen_signature, self._read_at = signature, now
        self._worker.start(lambda: (self._read(self._base, texts=False), self._running()), self._loaded)

    def _loaded(self, result) -> None:
        if result is not None and self._enabled():
            self._feed(*result)

    def _feed(self, rows: list, running: set) -> None:
        for update in self._tracker.feed(rows, running=running, known=self._known(), now=self._clock(), keep_days=self._keep_days()):
            log.info("Antigravity 对话 session=%s phase=%s", update["sessionId"][:8], update["phase"])
            self.session_update.emit(AGENT, update)


# ---------------------------------------------------------------- 打开一个对话
def _executable() -> str:
    path = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "antigravity", "Antigravity.exe")
    return path if sys.platform == "win32" and os.path.isfile(path) else ""


def _launch() -> bool:
    exe = _executable()
    if not exe:
        return False
    try:
        os.startfile(exe)  # noqa: S606  （用户点了「打开」）
        return True
    except OSError:
        return False


def open_conversation(session_id: str, *, windows=None, focus=None, click=None, launch: Callable[[], bool] = _launch,
                      sleep: Callable[[float], None] = time.sleep, wait_s: float = 20.0):
    """把 Antigravity 调到前台并点开这个对话；没开着就先打开它，等侧栏出来。阻塞，后台线程里调。"""
    from . import chromium_links, claude_session_jump as jump
    from .i18n import t

    windows, focus, click = windows or jump.list_windows, focus or jump.focus_window, click or chromium_links.open_link

    def window():
        return next((item for item in windows() if item.process == PROCESSES["antigravity"]), None)

    target, tries = window(), 2                              # 第一次读可能赶上它刚打开辅助功能树，再来一次
    if target is None:
        if not launch():
            return jump.JumpResult(False, t("session_jump.ui.antigravity_not_found"))
        tries = max(1, int(wait_s))
    clicked = focused = False
    for attempt in range(tries):
        target = target or window()
        if target is not None:
            focused = focused or bool(focus(target.hwnd))
            clicked = bool(click(target.hwnd, "/c/" + session_id))
            if clicked:
                break
        if attempt + 1 < tries:
            sleep(1.0)
    if clicked:
        return jump.JumpResult(True, t("session_jump.ui.antigravity_opened"))
    return jump.JumpResult(focused, t("session_jump.ui.antigravity_pick" if focused else "session_jump.ui.antigravity_not_found"))


def load_detail(detail):
    """详情卡要的那几样：最后一句提问（读记录尾部）。阻塞，后台线程里调。"""
    row = next((item for item in records.read_rows(str(Path.home() / ".gemini")) if item["session_id"] == detail.session_id), None)
    if row is not None:
        detail.title, detail.last_prompt = row["title"] or detail.title, " ".join(row["last_prompt"].split())[:300]
        detail.cwd = detail.cwd or row["cwd"]
    return detail
