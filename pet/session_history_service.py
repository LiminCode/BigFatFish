# -*- coding: utf-8 -*-
"""最近的对话：接线层（GUI 线程上的 QObject）。

``SessionHistoryService`` 把三件事接到 ``claude_session_history.SessionHistory`` 上：

- 实时记录：订阅两个 Claude Code 通道的逐会话更新（与会话小鱼同一个信号，但各记
  各的——小鱼关着、超出上限的会话照样记）；
- 回填：后台线程扫 ``~/.claude/projects``（开了 WSL 联动才扫发行版里的那份——
  起 wsl.exe 会把虚拟机拉起来），结果经信号排队回 GUI 线程并入；
- 落盘：有变化后延时几秒写一次，退出时 ``flush``。

记录没有自己的列表界面（灵动岛上那张 2026-12-23 起由会话看板替掉）：冻结的小鱼、消息记录的跳转、
看板的工作区都查它。

``SessionHistoryActions`` 从界面线程上重开一条记录（消息记录里点一条）；怎么重开在 ``session_reopen``。
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Callable

from PySide6.QtCore import QObject, QTimer, Signal, Slot

from . import claude_session_history as history_mod
from .i18n import t
from . import claude_session_info, claude_session_jump, session_reopen
from .off_ui import OffUi
from .claude_session_history import HistoryEntry, SessionHistory

log = logging.getLogger(__name__)

AGENT_KEYS = ("claude", "claude_wsl")


def _default_scan_local(**kwargs) -> list:
    return history_mod.scan_local(**kwargs)


def _default_scan_wsl(**kwargs) -> list:
    return history_mod.scan_wsl(**kwargs)


def _spawn_thread(target: Callable[[], None]) -> None:
    threading.Thread(target=target, daemon=True, name="pet-session-history-scan").start()


class SessionHistoryService(QObject):
    """最近开过的会话：记录、回填、落盘（见模块说明）。"""

    changed = Signal()                  # 记录变了：小鱼的名册重新核对
    _scanned = Signal(object)           # worker 线程 → GUI 线程（跨线程自动排队）
    _workspace_found = Signal(object, object)   # (key, 工作区记录)：worker 线程 → GUI 线程

    SAVE_DELAY_MS = 3_000
    RESCAN_MIN_INTERVAL_S = 60.0
    STARTUP_SCAN_DELAY_MS = 5_000
    #: 同一个活着的 VS Code 会话隔这么久再认一次它开在哪个工作区（状态库是隔一阵才落盘的；
    #: 用户也可能把文件夹加进 / 移出工作区）
    WORKSPACE_RECHECK_S = 600.0

    def __init__(self, store: SessionHistory, *, enabled: Callable[[], bool] = lambda: True,
                 wsl_enabled: Callable[[], bool] = lambda: False,
                 limits: Callable[[], tuple] | None = None,
                 scan_local: Callable | None = None, scan_wsl: Callable | None = None,
                 spawn: Callable | None = None, clock: Callable[[], float] = time.monotonic,
                 resolve_workspace: Callable | None = None,
                 parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._store = store
        self._enabled = enabled
        self._wsl_enabled = wsl_enabled
        self._limits = limits
        self._scan_local = scan_local
        self._scan_wsl = scan_wsl
        self._spawn = spawn or _spawn_thread
        self._clock = clock
        self._resolve_workspace = resolve_workspace or _default_resolve_workspace
        self._workspace_checked: dict[tuple[str, str], float] = {}
        self._scanning = False
        self._last_scan: float | None = None
        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(self.SAVE_DELAY_MS)
        self._save_timer.timeout.connect(self._save)
        self._startup_timer = QTimer(self)
        self._startup_timer.setSingleShot(True)
        self._startup_timer.setInterval(self.STARTUP_SCAN_DELAY_MS)
        self._startup_timer.timeout.connect(self.rescan)
        self._scanned.connect(self._on_scanned)
        self._workspace_found.connect(self.note_workspace)

    def start(self) -> None:
        """读入上次的记录，稍后做第一次回填（不和启动抢时间）。"""
        self._store.load()
        self._startup_timer.start()

    def _apply_limits(self) -> None:
        if self._limits is not None:
            self._store.configure(*self._limits())

    def refresh(self) -> None:
        """开关 / 上限变了：让用它的地方重新取一次。"""
        self.changed.emit()

    @property
    def store(self) -> SessionHistory:
        return self._store

    # ---------------------------------------------------------------- 读取
    def entries(self) -> list[HistoryEntry]:
        self._apply_limits()
        return self._store.entries() if self._enabled() else []

    def find(self, key) -> HistoryEntry | None:
        key = tuple(key)
        return next((entry for entry in self._store.entries() if entry.key == key), None)

    # ---------------------------------------------------------------- 实时记录
    def attach(self, manager) -> None:
        """订阅联动管理器里两个 Claude Code 通道的逐会话更新。"""
        monitors = getattr(manager, "monitors", None) or {}
        for key in AGENT_KEYS:
            signal = getattr(monitors.get(key), "session_update", None)
            if signal is not None:
                signal.connect(self.on_session_update)

    @Slot(str, object)
    def on_session_update(self, agent_key, update) -> None:
        if not isinstance(update, dict) or not self._enabled():
            return
        fields = {name: str(update.get(name) or "")
                  for name in ("cwd", "title", "project", "entrypoint", "host_session")}
        key = (str(agent_key), str(update.get("sessionId") or ""))
        if self._store.record(*key, **fields):
            self._touched()
        self._maybe_resolve_workspace(key, update)

    # ---------------------------------------------------------------- VS Code 工作区
    def _maybe_resolve_workspace(self, key: tuple[str, str], update: dict) -> None:
        """VS Code 插件里活着的会话：隔一阵认一次它开在哪个工作区，记下来（冻结后按它重开）。
        读 VS Code 的几个小文件，放后台线程。"""
        entry = self.find(key)
        if (entry is None or entry.entrypoint != claude_session_info.ENTRY_VSCODE or not entry.cwd
                or str(update.get("phase") or "") == "gone"):
            return
        now = self._clock()
        last = self._workspace_checked.get(key)
        if last is not None and now - last < self.WORKSPACE_RECHECK_S:
            return
        self._workspace_checked[key] = now
        detail = claude_session_info.SessionDetail(
            agent=entry.agent, session_id=entry.session_id, cwd=entry.cwd, entrypoint=entry.entrypoint,
            distro=entry.distro, extra={"start_cwd": str(update.get("start_cwd") or "")})
        resolve = self._resolve_workspace

        def run() -> None:
            try:
                found = resolve(detail)
            except Exception:  # noqa: BLE001 - VS Code 的记录读坏了只是少一条线索
                log.debug("最近的对话：认 VS Code 工作区失败", exc_info=True)
                return
            if found:
                try:
                    self._workspace_found.emit(key, found)
                except RuntimeError:
                    pass  # 应用正在退出

        try:
            self._spawn(run)
        except Exception:  # noqa: BLE001
            log.debug("最近的对话：启动认工作区的线程失败", exc_info=True)

    @Slot(object, object)
    def note_workspace(self, key, workspace) -> bool:
        """记下（或更新）一个会话的 VS Code 工作区（详情卡认出来的、后台认出来的、从 VS Code 状态库
        找回来的都走这里）。有变化就安排落盘。"""
        if not self._store.note_workspace(tuple(key), workspace):
            return False
        self._save_timer.start()
        return True

    # ---------------------------------------------------------------- 回填
    def rescan(self, *, force: bool = False) -> bool:
        """后台扫一遍最近的 transcript。返回是否真的发起了（在途 / 刚扫过 / 关着 = False）。"""
        if not self._enabled() or self._scanning:
            return False
        now = self._clock()
        if not force and self._last_scan is not None and now - self._last_scan < self.RESCAN_MIN_INTERVAL_S:
            return False
        self._last_scan = now
        self._scanning = True
        self._apply_limits()
        days = self._store.max_age_days
        with_wsl = bool(self._wsl_enabled())
        scan_local = self._scan_local or _default_scan_local
        scan_wsl = self._scan_wsl or _default_scan_wsl

        def run() -> None:
            found: list = []
            for scan in (scan_local, scan_wsl) if with_wsl else (scan_local,):
                try:
                    found.extend(scan(max_age_days=days))
                except Exception:  # noqa: BLE001 - transcript 是 Claude Code 的内部格式，随时可能变
                    log.debug("最近的对话：回填扫描失败", exc_info=True)
            try:
                self._scanned.emit(found)
            except RuntimeError:
                pass  # 应用正在退出：本对象已销毁

        try:
            self._spawn(run)
        except Exception:  # noqa: BLE001 - 起线程失败也要放开忙标志
            log.exception("最近的对话：启动回填线程失败")
            self._scanning = False
            return False
        return True

    def _on_scanned(self, found) -> None:
        self._scanning = False
        if self._store.merge(found or []):
            self._touched()

    def _touched(self) -> None:
        self._save_timer.start()
        self.changed.emit()

    # ---------------------------------------------------------------- 落盘
    def _save(self) -> None:
        self._store.save()

    def flush(self) -> None:
        """有没写的就立刻写（退出时）。"""
        self._startup_timer.stop()
        if self._save_timer.isActive():
            self._save_timer.stop()
            self._store.save()


def _default_resolve_workspace(detail) -> dict:
    """这个（活着的）VS Code 会话开在哪个工作区（读 VS Code 自己的记录）；认不出就是空。"""
    return dict(claude_session_jump.attach_workspace(detail).extra.get("workspace") or {})


# ---------------------------------------------------------------- 点一行
class SessionHistoryActions:
    """回到一个记下来的对话（``session_reopen.reopen``），那句给用户看的话经 ``done`` 在界面线程上给回来。"""

    def __init__(self, reopen: Callable = session_reopen.reopen) -> None:
        self._off_ui: OffUi | None = None
        self._reopen = reopen

    def activate_later(self, entry: HistoryEntry, done: Callable[[str], None]) -> None:
        """界面线程上用这个。快的（终端、桌面版）当场做完；``session_reopen.SLOW`` 里的放后台线程，一次只做一件，
        上一件还没回来就当场说明，不排队。"""
        detail = session_reopen.detail_of(entry)
        if history_mod.default_action(entry) not in session_reopen.SLOW:
            done(self._reopen(detail).message)
            return
        if self._off_ui is None:
            self._off_ui = OffUi(name="pet-session-history-action")
        if not self._off_ui.start(lambda: self._reopen(detail).message, done, on_error=t("menu.session.couldn_t_jump_there")):
            done(t("history.status.busy"))
