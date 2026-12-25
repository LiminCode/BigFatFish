# -*- coding: utf-8 -*-
"""后台常驻门控：overlay 拓扑不起进程级共享全屏 watcher。

它的扇出目标是 sprite 世界的壳，而该壳**刻意不暴露** ``_watch_required`` /
``_cursor_hidden_passthrough_enabled`` / ``auto_hide_fullscreen``（overlay 自持
``FullscreenCursorWatcher``）——``_any_wants()`` 恒 False → 常驻线程每秒空醒。

装配口径：真 AppShell + 真 Config + 真共享子系统，真 ``AppShell.start()``；
只有"起肥鱼"那一层（建窗口/合成窗、托盘、会话结束探测器、灵动岛、可选服务）
置空——与 ``tests/test_desktop_pet_features.py`` 的 ``owner.start()`` 同款边界。
"""
from __future__ import annotations

import os
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

import pet.app as app_mod
import pet.overlay_shell as overlay_shell_mod
from pet.app import AppShell
from pet.config import Config

app = QApplication.instance() or QApplication([])


class _StubWin:
    """legacy 窗替身：只提供共享全屏 watcher 自省需要的读取面。"""

    def __init__(self, *, watch: bool = True):
        self._watch = watch
        self.auto_hide_fullscreen = False

    def _watch_required(self):
        return self._watch

    def _cursor_hidden_passthrough_enabled(self):
        return False

    def isVisible(self):
        return True


class _StubOverlayShell:
    """overlay 壳替身：真实壳不暴露 ``_watch_required`` 一族（sprite 世界自持）。"""

    def __init__(self, qapp, instance, **kwargs):
        self.qapp = qapp
        self.instance = instance
        self.kwargs = kwargs
        self.started = 0

    def start(self):
        self.started += 1


def _start_shell(tmp_path, monkeypatch, *, topology="legacy",
                 win=None, ui_stub=True):
    """真 AppShell.start()（"起肥鱼"那一层置空）。

    默认显式走 ``legacy`` 拓扑：不建 OverlayShell / 素材库（起肥鱼那一层），
    与本文件被测的事（共享全屏 watcher 门、应用链计数）无关；
    overlay 分支专门由 ``test_overlay_topology_skips_shared_fullscreen_watcher``
    用壳替身覆盖。
    """
    monkeypatch.setenv("PET_RENDER_TOPOLOGY", topology)
    config = Config(base=tmp_path)
    assert config.save()  # 落盘：外部变更监视的前提
    shell = AppShell(app, config)
    if ui_stub:
        shell.instance._create_ui = lambda cid: None
        shell.instance._apply_spawn_offset = lambda: None
        shell.instance._sync_animation_prewarm = lambda: None
        shell.instance._refresh_chat_windows = lambda: None
        shell._sync_dynamic_island = lambda: None
        shell._install_session_watcher = lambda: None
        shell._sync_todo_service = lambda: None
        shell._sync_chime_service = lambda: None
    if win is not None:
        shell.instance.win = win
    monkeypatch.setattr(app_mod.QTimer, "singleShot", lambda *a, **k: None)
    shell.start()
    return shell


def _pump(seconds: float) -> None:
    """有界泵事件循环（不赌时序：只用来让已排队的信号/定时器跑完）。"""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.01)


def _save_external(config) -> None:
    """外部保存（有界重试）。

    Windows 上 ``os.replace`` 偶发被瞬时占用拒绝（``Config.save`` 内部只 warning
    一次级失败；同族测试 ``test_config_watcher_reloads_and_applies_external_change``
    同样见过），失败时文件未替换 → 重试是同一件事的第二次尝试，不是时间赌注。
    """
    deadline = time.monotonic() + 10.0
    while time.monotonic() < deadline:
        if config.save():
            return
        time.sleep(0.05)
    raise AssertionError("外部保存重试 10s 仍失败（Config.save 返回 False）")


# ---------------------------------------------------------------- 共享全屏 watcher
def test_overlay_topology_skips_shared_fullscreen_watcher(tmp_path, monkeypatch):
    """overlay 拓扑：进程级共享全屏 watcher 不启线程（壳自持探测）。"""
    monkeypatch.setattr(overlay_shell_mod, "OverlayShell", _StubOverlayShell)
    shell = _start_shell(tmp_path, monkeypatch, topology="overlay")
    assert shell._overlay_shell is not None, "用例前置：overlay 壳已接管"
    fs = shell._shared.fs
    assert fs._thread is None, "overlay 拓扑下共享全屏 watcher 不得起线程"


def test_legacy_topology_still_starts_shared_fullscreen_watcher(tmp_path, monkeypatch):
    """legacy 拓扑逐位不变：有窗需要时照常起共享探测线程。"""
    shell = _start_shell(tmp_path, monkeypatch, topology="legacy",
                         win=_StubWin())
    fs = shell._shared.fs
    assert fs._thread is not None and fs._thread.is_alive()
    assert fs._any_wants() is True, "legacy 窗 _watch_required 为真时必须真探测"
    fs.stop()
    fs._thread.join(timeout=5.0)


# ---------------------------------------------------------------- 一次保存一次应用
def test_one_settings_save_applies_external_change_exactly_once(tmp_path, monkeypatch):
    """一次外部设置保存 → 恰好一次 _apply_external_config_change。"""
    shell = _start_shell(tmp_path, monkeypatch, win=_StubWin())
    applies: list[int] = []
    shell._apply_external_config_change = lambda: applies.append(1)
    external = Config(base=tmp_path)
    external.set("animation_gap_seconds", 7.0)
    _save_external(external)

    deadline = time.monotonic() + 10.0
    while time.monotonic() < deadline and not applies:
        app.processEvents()
        time.sleep(0.02)
    _pump(0.8)  # 去抖窗口（300ms）之后的余量：不得出现第二次
    assert len(applies) == 1, f"一次保存触发了 {len(applies)} 次应用链"
    assert shell.config.get("animation_gap_seconds") == 7.0
