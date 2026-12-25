# -*- coding: utf-8 -*-
"""一次外部设置保存只触发一次应用链（真 AppShell + 真 Config + 真 watcher，起肥鱼那一层用壳替身）。"""
from __future__ import annotations

import os
import time
from unittest.mock import MagicMock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

import pet.app as app_mod
import pet.overlay_shell as overlay_shell_mod
from pet.app import AppShell
from pet.config import Config

app = QApplication.instance() or QApplication([])


class _StubOverlayShell:
    """``AppShell.start()`` 只需要构造得出、能 start 的壳。"""

    def __init__(self, qapp, instance, **kwargs):
        self.session_ending = self.session_resumed = MagicMock()

    def start(self):
        pass


def _start_shell(tmp_path, monkeypatch):
    """真 AppShell.start()，只有"起肥鱼"那一层（合成窗、灵动岛、可选服务）置空。"""
    config = Config(base=tmp_path)
    assert config.save()  # 落盘：外部变更监视的前提
    shell = AppShell(app, config)
    for name in ("_sync_dynamic_island", "_sync_todo_service", "_sync_chime_service"):
        setattr(shell, name, lambda: None)
    monkeypatch.setattr(overlay_shell_mod, "OverlayShell", _StubOverlayShell)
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


# ---------------------------------------------------------------- 一次保存一次应用
def test_one_settings_save_applies_external_change_exactly_once(tmp_path, monkeypatch):
    """一次外部设置保存 → 恰好一次 _apply_external_config_change。"""
    shell = _start_shell(tmp_path, monkeypatch)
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
