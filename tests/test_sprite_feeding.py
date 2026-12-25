# -*- coding: utf-8 -*-
"""SpriteFeedingController offscreen 单测（4.1c 投喂）。

覆盖：命中 sprite 才 accept（未命中/无 URL ignore）、统计文件同格式落盘、
吃动画经 play_once 一次性播放、量大小不占 GUI 线程、统计写不进也不报错。
"""
from __future__ import annotations

import json
import os
import threading
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


from PySide6.QtCore import QMimeData, QPointF, Qt, QUrl
from PySide6.QtGui import QDragEnterEvent, QDropEvent
from PySide6.QtWidgets import QApplication

import tests.test_sprite_menu_facade as fac
from pet import sprite_feeding
from pet.file_eater import format_bytes
from pet.sprite_feeding import SpriteFeedingController

app = QApplication.instance() or QApplication([])


def _pump_until(cond, timeout_s: float = 10.0) -> None:
    """事件泵：量大小在工作线程，结果经 queued 信号回来。"""
    deadline = time.monotonic() + timeout_s
    while not cond():
        assert time.monotonic() < deadline, "事件泵超时"
        QApplication.processEvents()
        time.sleep(0.005)


def _drop_event(pos: QPointF, paths: list[str]):
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(p) for p in paths])
    event = QDropEvent(pos, Qt.DropAction.CopyAction, mime,
                       Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    event._mime_ref = mime  # QDropEvent 不持有 mime 所有权：Python 侧保活
    return event


def _drag_enter(pos: QPointF, paths: list[str]):
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(p) for p in paths])
    event = QDragEnterEvent(pos.toPoint(), Qt.DropAction.CopyAction, mime,
                            Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    event._mime_ref = mime
    return event


def _make(tmp_path, config_values=None):
    shell, lib = fac._make_shell(tmp_path, config_values)
    # 生产里首帧上屏后命中图才存在；测试同步重建一帧（等同首个 paint）
    shell.sprite.bind_clip("idle1")
    shell.sprite._rebuild_pixmap()
    ctrl = SpriteFeedingController(shell.overlay, shell.sprite,
                                   shell._config, shell.behavior)
    return shell, lib, ctrl


def test_accept_only_over_sprite(tmp_path):
    shell, _lib, ctrl = _make(tmp_path)
    try:
        (tmp_path / "a.txt").write_text("x", encoding="utf-8")
        over = QPointF(shell.sprite.rect().center())
        away = QPointF(10, 10)  # sprite 在右下角，(10,10) 必空
        e1 = _drag_enter(over, [str(tmp_path / "a.txt")])
        ctrl.handle_drag_enter(e1)
        assert e1.isAccepted()
        e2 = _drag_enter(away, [str(tmp_path / "a.txt")])
        ctrl.handle_drag_enter(e2)
        assert not e2.isAccepted()
        e3 = _drag_enter(over, [])          # 无 URL
        ctrl.handle_drag_enter(e3)
        assert not e3.isAccepted()
    finally:
        shell._delete_runtime_marker()


def test_drop_records_stats_and_plays_eat_anim(tmp_path):
    shell, lib, ctrl = _make(tmp_path)
    try:
        f1 = tmp_path / "snack.txt"
        f1.write_text("yummy", encoding="utf-8")
        bubbles = []
        ctrl._bubble_cb = lambda files, folders, b, stats: bubbles.append((files, folders, b))
        event = _drop_event(QPointF(shell.sprite.rect().center()), [str(f1)])
        ctrl.handle_drop(event)
        assert event.isAccepted()
        _pump_until(lambda: bubbles)
        # 统计文件同格式落盘
        stats = json.loads((tmp_path / "file_eaten_stats.json").read_text(encoding="utf-8"))
        assert stats["feed_count"] == 1
        assert stats["file_count"] == 1
        assert stats["total_bytes"] == 5
        # 吃动画一次性播放（acts 池的 act1 被选中）
        assert shell.sprite._clip_name == "act1"
        assert lib._clips["act1"].started is True
        assert bubbles == [(1, 0, 5)]
    finally:
        shell._delete_runtime_marker()


def test_drop_ignored_away_from_sprite(tmp_path):
    shell, _lib, ctrl = _make(tmp_path)
    try:
        f1 = tmp_path / "snack.txt"
        f1.write_text("yummy", encoding="utf-8")
        event = _drop_event(QPointF(10, 10), [str(f1)])
        ctrl.handle_drop(event)
        assert not event.isAccepted()
        assert not (tmp_path / "file_eaten_stats.json").exists()
    finally:
        shell._delete_runtime_marker()


def test_feeding_bubble_text_format(tmp_path):
    """投喂气泡文案（file_eater._show_feedback 同格式）经 shell 回调落到 follower。"""
    shell, _lib, _ctrl = _make(tmp_path)
    try:
        said = []
        shell._bubble_follower.say = lambda text, **kw: said.append((text, kw)) or True
        f1 = tmp_path / "snack.txt"
        f1.write_text("yummy", encoding="utf-8")
        ctrl = shell._feeding
        event = _drop_event(QPointF(shell.sprite.rect().center()), [str(f1)])
        ctrl.handle_drop(event)
        _pump_until(lambda: said)
        assert len(said) == 1
        text, kw = said[0]
        assert "啊呜～吃掉 1 个文件" in text
        assert "累计吃掉 1 个文件" in text
        assert kw["subtitle"] == "放心，只是做个样子，文件没有删除或移动哦"
    finally:
        shell._delete_runtime_marker()


def test_drop_does_not_wait_for_measuring(tmp_path, monkeypatch):
    """拖进来的可能是一整棵目录树：先收下、先播动画，大小在工作线程里慢慢量。"""
    shell, _lib, ctrl = _make(tmp_path)
    release = threading.Event()
    measured_on = []

    def slow_measure(_path):
        measured_on.append(threading.get_ident())
        assert release.wait(20.0)
        return 0, 1, 4096

    monkeypatch.setattr(sprite_feeding, "_measure_path", slow_measure)
    bubbles = []
    ctrl._bubble_cb = lambda files, folders, b, stats: bubbles.append(
        (files, folders, b, stats["folder_count"], threading.get_ident()))
    try:
        event = _drop_event(QPointF(shell.sprite.rect().center()), [str(tmp_path)])
        ctrl.handle_drop(event)              # 量大小还卡着，这里已经返回
        assert event.isAccepted()
        assert shell.sprite._clip_name == "act1"
        assert bubbles == []

        release.set()
        _pump_until(lambda: bubbles)
        assert bubbles == [(0, 1, 4096, 1, threading.get_ident())]   # 回到 GUI 线程
        assert threading.get_ident() not in measured_on
    finally:
        release.set()
        shell._delete_runtime_marker()


def test_unwritable_stats_do_not_break_feeding(tmp_path):
    """统计目录建不出来（同名文件挡着）：照样吃、照样冒气泡。"""
    shell, _lib, ctrl = _make(tmp_path)
    try:
        blocker = tmp_path / "blocker"
        blocker.write_text("x", encoding="utf-8")
        ctrl.stats_path = blocker / "sub" / "file_eaten_stats.json"
        bubbles = []
        ctrl._bubble_cb = lambda files, folders, b, stats: bubbles.append((files, b))
        ctrl.handle_drop(_drop_event(
            QPointF(shell.sprite.rect().center()), [str(blocker)]))
        _pump_until(lambda: bubbles)
        assert bubbles == [(1, 1)]
    finally:
        shell._delete_runtime_marker()


def test_format_bytes_has_human_readable_units():
    assert format_bytes(0) == "0 B"
    assert format_bytes(1023) == "1023 B"
    assert format_bytes(2048) == "2.0 KB"
    assert format_bytes(3 * 1024 * 1024) == "3.0 MB"
    assert format_bytes(4 * 1024 * 1024 * 1024) == "4.0 GB"
