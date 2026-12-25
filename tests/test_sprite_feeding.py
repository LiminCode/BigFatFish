# -*- coding: utf-8 -*-
"""SpriteFeedingController offscreen 单测（4.1c 投喂）。

覆盖：命中 sprite 才 accept（未命中/无 URL ignore）、统计文件同格式落盘、
吃动画经 play_once 一次性播放、气泡接缝静默、dragMove 同判定。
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
from pet.sprite_feeding import SpriteFeedingController

app = QApplication.instance() or QApplication([])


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


def test_dropping_a_folder_measures_it_off_the_gui_thread(tmp_path, monkeypatch):
    """遍历大文件夹要几秒：动画立刻播，统计和气泡等后台量完再到。"""
    shell, _lib, ctrl = _make(tmp_path)
    release = threading.Event()
    measured_on = []
    real = sprite_feeding._measure_path

    def slow_measure(path):
        measured_on.append(threading.current_thread())
        assert release.wait(30)
        return real(path)

    monkeypatch.setattr(sprite_feeding, "_measure_path", slow_measure)
    try:
        folder = tmp_path / "lunch"
        folder.mkdir()
        (folder / "a.txt").write_text("yummy", encoding="utf-8")
        bubbles = []
        ctrl._bubble_cb = lambda files, folders, b, stats: bubbles.append((files, folders, b))
        ctrl.handle_drop(_drop_event(QPointF(shell.sprite.rect().center()), [str(folder)]))

        assert shell.sprite._clip_name == "act1" and bubbles == []
        release.set()
        deadline = time.monotonic() + 30
        while not bubbles and time.monotonic() < deadline:
            app.processEvents()
        assert bubbles == [(0, 1, 5)]
        assert measured_on and threading.current_thread() not in measured_on
    finally:
        release.set()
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
        assert len(said) == 1
        text, kw = said[0]
        assert "啊呜～吃掉 1 个文件" in text
        assert "累计吃掉 1 个文件" in text
        assert kw["subtitle"] == "放心，只是做个样子，文件没有删除或移动哦"
    finally:
        shell._delete_runtime_marker()
