# -*- coding: utf-8 -*-
"""桌面布局的 Qt 侧：三件事在哪个线程做、什么时候做、结果怎么回界面线程（规则在 ``desktop_layout``，Win32 在 ``desktop_layout_backend``）。

- **保存当前布局** / **从当前窗口添加**（``save_now``）：后台读窗口、桌面和 VS Code 的 ``storage.json``，起草规则；
  回到界面线程由 ``saved`` 交给应用写进配置。只读，挪不了窗口的 Windows 上也能用；
- **立即恢复**（``restore_now``）：后台补齐桌面（建 / 改名）、按规则挪一遍、再读一遍核对挪成了没有；
- **启动后恢复**（``start``）：肥鱼起来 ``STARTUP_DELAY_MS`` 后开始，每 ``TICK_MS`` 看一眼，看 ``watch_minutes`` 分钟。
  窗口冒出来一个放一个；过了 ``LAUNCH_AFTER_SECONDS`` 还没出现的、开了「启动没出现的」，按规则启动一次。看完记一行运行记录。

后台只做 Win32 和起进程，不碰任何 Qt 对象；结果一律经排队信号 ``_done`` 回界面线程（AGENTS.md：Qt 对象留在自己的线程上）。
同一时刻只跑一件事（``busy``）：监视的一轮还没回来就跳过这一拍，手点的回 ``busy``。帮手第一次用时编译、试一次（``probe``），
试成了整个进程复用。试不过 = 这台 Windows 的内部接口对不上（或刚登录、系统还没就绪）：恢复停着、保存照常，下一次恢复时再试。
手点的在结果里说；启动后的监视由 ``unsupported`` 冒一次气泡。

信号 ``started(手动?)`` / ``finished(Report, 手动?)`` 和别的定时服务同一个样子，运行记录直接接在上面（``run_recording``）。
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtWidgets import QApplication

from . import desktop_layout as dl
from . import desktop_layout_backend as backend

log = logging.getLogger(__name__)
_NO_WINDOW = 0x08000000


def _spawn_thread(target: Callable[[], None]) -> None:
    threading.Thread(target=target, daemon=True, name="pet-desktop-layout").start()


def _session_ending() -> bool:
    """Windows 正在关机 / 注销：这时起的进程会弹 0xc0000142 卡住关机（docs/architecture.md「会话结束冻结」），帮手也不起。"""
    try:
        from .webm_clip import session_ending

        return session_ending()
    except Exception:  # noqa: BLE001
        return False


def vscode_storage_path() -> Path:
    return Path(os.environ.get("APPDATA", "")) / "Code" / "User" / "globalStorage" / "storage.json"


def read_vscode_workspaces() -> list[dl.Workspace]:
    try:
        return dl.vscode_workspaces(json.loads(vscode_storage_path().read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return []


def launch(rule: dict) -> bool:
    """按规则启动一个没出现的程序：有 ``vscode_uri`` 用 ``code --folder-uri`` / ``--file-uri``，否则跑 ``launch``。"""
    try:
        if rule["vscode_uri"]:
            code = shutil.which("code")
            if not code:
                return False
            subprocess.Popen(dl.vscode_open_args(code, rule["vscode_uri"]), creationflags=_NO_WINDOW,  # noqa: S603
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return True
        command = rule["launch"]
        if not command:
            return False
        if os.path.isfile(command):
            os.startfile(command)                      # noqa: S606 - 用户自己在规则里写的程序
        else:
            subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,  # noqa: S603
                             stderr=subprocess.DEVNULL)
        return True
    except (OSError, ValueError):
        log.warning("桌面布局：启动 %s 失败", rule.get("process"), exc_info=True)
        return False


@dataclass
class Report:
    """一次恢复（手点的或启动后那一整段监视）的结果。名字是给人看的：VS Code 的是工作区名，其余是「进程 · 关键字」。"""
    kind: str = "restore"                 # restore / watch
    state: str = "ok"                     # ok / noop / failed / skipped（这台 Windows 挪不了）
    moved: int = 0
    pinned: int = 0
    placed: int = 0
    created: int = 0
    renamed: int = 0
    launched: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)
    unknown: list[str] = field(default_factory=list)
    error: str = ""
    seconds: float = 0.0

    @property
    def ok(self) -> bool:
        return self.state in ("ok", "noop")


def rule_name(rule: dict) -> str:
    if dl.is_vscode(rule["process"]) and rule["title"]:
        return rule["title"]
    return f"{rule['process']} · {rule['title']}" if rule["title"] else rule["process"]


def _settle(report: Report) -> None:
    if report.state == "skipped":
        return
    if report.failed or report.error:
        report.state = "failed"
    elif report.moved or report.pinned or report.created or report.renamed or report.launched:
        report.state = "ok"
    else:
        report.state = "noop"


class DesktopLayoutService(QObject):
    started = Signal(bool)
    finished = Signal(object, bool)              # (Report, 手动?)
    saved = Signal(object, bool)                 # (dl.Saved 或 None, 是「保存」而不是「添加」)
    unsupported = Signal(str)                    # 这台 Windows 挪不了窗口（原因只进日志，给人看的话由应用说）
    _done = Signal(int, str, object, bool)       # (代数, 哪件事, 结果, 手动?)

    STARTUP_DELAY_MS = 5_000
    TICK_MS = 3_000

    def __init__(self, config, *, probe: Callable[[], backend.Backend] | None = None, spawn: Callable | None = None,
                 clock: Callable[[], float] | None = None, workspaces: Callable[[], list[dl.Workspace]] | None = None,
                 start_app: Callable[[dict], bool] | None = None, default_name: Callable[[int], str] | None = None,
                 windows: Callable[[], list[dl.Window]] | None = None,
                 desktops: Callable[[], list[backend.Desktop]] | None = None, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._config = config
        self._probe = probe or (lambda: backend.probe(Path(config.dir)))
        self._spawn = spawn or _spawn_thread
        self._clock = clock or time.monotonic
        self._workspaces = workspaces or read_vscode_workspaces
        self._start_app = start_app or launch
        self._default_name = default_name or (lambda n: f"Desktop {n}")
        self._read_windows = windows or backend.windows          # 保存只读：不用编译帮手
        self._read_desktops = desktops or backend.desktops
        self._backend: backend.Backend | None = None
        self._backend_lock = threading.Lock()
        self._said_unsupported = False
        self._generation = 0
        self._busy = False
        self._watch: dl.Watch | None = None
        self._watch_report: Report | None = None
        self._watch_first = False
        self._tick = QTimer(self)
        self._tick.timeout.connect(self._watch_tick)
        self._done.connect(self._on_done)
        app = QApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self.stop)

    # ---------------------------------------------------------- 读
    def settings(self) -> dict:
        return dl.normalize(self._config.get(dl.CONFIG_KEY))

    @property
    def busy(self) -> bool:
        return self._busy

    @property
    def watching(self) -> bool:
        return self._watch is not None

    def _get_backend(self) -> backend.Backend:
        """（后台线程）第一次用时编译并试一次帮手，试成了之后复用；没试成的不记，下一次再试。"""
        with self._backend_lock:
            if self._backend is not None:
                return self._backend
            source = self._probe()
            if source.can_move:
                self._backend = source
            return source

    # ---------------------------------------------------------- 什么时候做
    def start(self) -> None:
        """肥鱼起来时调：开着「启动后恢复」、有规则，就过几秒开始监视。"""
        settings = self.settings()
        if settings["restore_on_startup"] and settings["rules"]:
            QTimer.singleShot(self.STARTUP_DELAY_MS, self.begin_watch)

    def begin_watch(self) -> bool:
        settings = self.settings()
        if self._watch is not None or not settings["rules"]:
            return False
        self._watch = dl.Watch(settings, self._clock())
        self._watch_report = Report(kind="watch")
        self._watch_first = True
        self.started.emit(False)
        self._tick.start(self.TICK_MS)
        self._watch_tick()
        return True

    def stop(self) -> None:
        self._tick.stop()
        self._generation += 1
        self._busy = False
        self._watch = None
        self._watch_report = None

    def save_now(self, *, update: bool = True) -> str:
        """「保存当前布局」（``update``）/「从当前窗口添加」：started / busy。"""
        if self._busy:
            return "busy"
        settings = self.settings()
        return self._launch("save", lambda: self._save(settings, update), manual=update)

    def restore_now(self) -> str:
        """「立即恢复」：started / busy / empty（还没有规则）。"""
        if self._busy:
            return "busy"
        settings = self.settings()
        if not settings["rules"]:
            return "empty"
        self.started.emit(True)
        return self._launch("restore", lambda: self._restore(settings), manual=True)

    # ---------------------------------------------------------- 后台
    def _launch(self, what: str, work: Callable[[], object], *, manual: bool) -> str:
        self._busy = True
        generation = self._generation

        def run() -> None:
            try:
                result = work()
            except Exception as exc:  # noqa: BLE001 - 线程不许带病退出
                log.exception("桌面布局：%s 出错", what)
                result = None if what == "save" else Report(state="failed", error=f"{type(exc).__name__}: {exc}")
            try:
                self._done.emit(generation, what, result, manual)
            except RuntimeError:
                pass  # 应用正在退出

        try:
            self._spawn(run)
        except Exception:  # noqa: BLE001
            log.exception("桌面布局：启动后台线程失败")
            self._busy = False
            return "failed"
        return "started"

    def _save(self, settings: dict, update: bool) -> dl.Saved:
        desktops = self._read_desktops()
        return dl.save(settings, self._read_windows(), [d.name for d in desktops], [d.id for d in desktops],
                       self._workspaces(), self._default_name, update=update)

    def _ready(self, report: Report) -> backend.Backend | None:
        if _session_ending():
            report.state, report.error = "skipped", "session ending"
            return None
        source = self._get_backend()
        if not source.can_move:
            report.state, report.error = "skipped", source.reason
            return None
        return source

    def _ensure_desktops(self, source: backend.Backend, settings: dict, report: Report) -> list[str]:
        current = source.read_desktops()
        create, renames = dl.desktop_ops([d.name for d in current], settings["desktops"])
        if create:
            names = settings["desktops"][len(current):]
            source.helper.create(["" if dl.is_default_name(name) else name for name in names])
            renames = [(index, name) for index, name in renames if index < len(current)]
        if renames:
            source.helper.rename(renames)
        after = source.read_desktops()
        report.created += max(0, len(after) - len(current))
        report.renamed += sum(1 for index, name in renames if index < len(after) and after[index].name == name)
        return [d.id for d in after]

    def _apply(self, source: backend.Backend, moves: list[tuple[dl.Window, int]], pins: list[dl.Window],
               ids: list[str], settings: dict, claims: dict[int, int], report: Report) -> None:
        """挪、钉，再用公开接口读一遍核对。挪不成的记进 ``failed``。"""
        if not moves and not pins:
            return
        source.helper.unpin([window.hwnd for window, _target in moves if window.pinned])
        result = source.helper.move([(window.hwnd, target) for window, target in moves], [window.hwnd for window in pins])
        if not result.ok:
            report.error = result.output
        now = {window.hwnd: window for window in source.read_windows()}
        rules = settings["rules"]
        for window, target in moves:
            after = now.get(window.hwnd)
            if after is not None and not after.pinned and target < len(ids) and after.desktop == ids[target]:
                report.moved += 1
            elif after is not None:
                report.failed.append(rule_name(rules[claims[window.hwnd]]))
        for window in pins:
            after = now.get(window.hwnd)
            if after is not None and after.pinned:
                report.pinned += 1
            elif after is not None:
                report.failed.append(rule_name(rules[claims[window.hwnd]]))

    def _restore(self, settings: dict) -> Report:
        began, report = self._clock(), Report()
        source = self._ready(report)
        if source is None:
            return report
        ids = self._ensure_desktops(source, settings, report)
        result = dl.plan(source.read_windows(), settings, ids)
        report.placed = len(result.placed)
        self._apply(source, result.moves, result.pins, ids, settings, result.claims, report)
        report.missing = [rule_name(settings["rules"][index]) for index in result.missing]
        report.unknown = [rule_name(settings["rules"][index]) for index in result.unknown]
        report.seconds = round(self._clock() - began, 2)
        _settle(report)
        return report

    def _watch_pass(self, watch: dl.Watch, report: Report, first: bool) -> Report:
        source = self._ready(report)
        if source is None:
            return report
        ids = self._ensure_desktops(source, watch.settings, report) if first else [d.id for d in source.read_desktops()]
        moves, pins, launches = watch.step(source.read_windows(), ids, self._clock())
        self._apply(source, moves, pins, ids, watch.settings, watch.claims, report)
        for index in launches:
            rule = watch.settings["rules"][index]
            if self._start_app(rule):
                report.launched.append(rule_name(rule))
        return report

    # ---------------------------------------------------------- 监视的一拍
    def _watch_tick(self) -> None:
        watch, report = self._watch, self._watch_report
        if watch is None or report is None:
            self._tick.stop()
            return
        if watch.done(self._clock()) or report.state == "skipped":
            self._finish_watch()
            return
        if self._busy:
            return
        first, self._watch_first = self._watch_first, False
        self._launch("watch", lambda: self._watch_pass(watch, report, first), manual=False)

    def _finish_watch(self) -> None:
        watch, report = self._watch, self._watch_report
        self._tick.stop()
        self._watch, self._watch_report = None, None
        if watch is None or report is None:
            return
        report.placed = watch.placed
        if report.state != "skipped":
            seen = set(watch.seen)
            report.missing = [rule_name(rule) for index, rule in enumerate(watch.settings["rules"]) if index not in seen]
        report.seconds = round(self._clock() - watch.started, 1)
        _settle(report)
        log.info("桌面布局：启动后的监视结束：挪 %d · 钉 %d · 本来就在 %d · 没出现 %d · 失败 %d · 启动 %d%s", report.moved,
                 report.pinned, report.placed, len(report.missing), len(report.failed), len(report.launched),
                 f"（{report.error[:120]}）" if report.error else "")
        self.finished.emit(report, False)

    # ---------------------------------------------------------- 回到界面线程
    def _on_done(self, generation: int, what: str, result, manual: bool) -> None:
        if generation != self._generation:
            return
        self._busy = False
        if what == "save":
            self.saved.emit(result, manual)
            return
        if what == "watch":
            if isinstance(result, Report) and result.state == "skipped":
                if result.error != "session ending" and not self._said_unsupported:
                    self._said_unsupported = True
                    self.unsupported.emit(result.error)
                self._finish_watch()
            return
        log.info("桌面布局：立即恢复：%s · 挪 %d · 钉 %d · 本来就在 %d · 没出现 %d · 失败 %d · %.1f 秒", result.state, result.moved,
                 result.pinned, result.placed, len(result.missing), len(result.failed), result.seconds)
        self.finished.emit(result, manual)
