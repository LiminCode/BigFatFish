# -*- coding: utf-8 -*-
"""overlay 文件投喂（4.1c）：拖文件喂 sprite。

合成窗是全屏窗（逐像素穿透），拖放事件只在命中 sprite 的非透明区
才会送达——因此落点是 ShellOverlayWindow 的原生 dragEnter/drop 覆写，
命中判定复用 overlay.sprite_at（与穿透同一口径），统计/动画选择复用
file_eater 的模块级纯函数（不复制口径）。

- dragEnter/dragMove：本地文件 URL + 命中 sprite → acceptProposedAction，
  否则 ignore（事件落回下层应用——全屏 overlay 不抢桌面拖放）；
- drop：先收下事件、立刻播吃相关动画（经 behavior.play_once 一次性播放），
  再在工作线程里量大小（拖进来的可能是一整棵目录树，量一遍要好几秒）；量完回到
  GUI 线程写统计（file_eaten_stats.json）、冒气泡（_bubble_cb，缺省静默）。
"""
from __future__ import annotations

import logging
import random
import threading
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QObject, Signal, Slot

from .file_eater import (
    STATS_FILE_NAME,
    STATS_HISTORY_LIMIT,
    _default_stats,
    _load_stats,
    _measure_path,
    _pick_eating_animation,
    _save_stats,
)

logger = logging.getLogger(__name__)


def _local_paths(mime) -> list[str]:
    if not mime.hasUrls():
        return []
    return [url.toLocalFile() for url in mime.urls()
            if url.isLocalFile() and url.toLocalFile()]


#: 在量的那几次投喂。这里持有它们，QObject 才不会在工作线程里被回收。
_MEASURING: set[_Measurement] = set()


class _Measurement(QObject):
    """一次投喂的大小统计：工作线程里量，``done`` 回 GUI 线程。"""

    done = Signal(int, int, object)   # 文件数、文件夹数、字节数（会超过 32 位，用 object）

    def __init__(self, paths: list[str], on_done) -> None:
        super().__init__()
        self._paths = paths
        self._on_done = on_done
        self.done.connect(self._finish)
        _MEASURING.add(self)
        threading.Thread(target=self._run, daemon=True, name="pet-feeding-measure").start()

    def _run(self) -> None:
        files = folders = total = 0
        for raw in self._paths:
            fc, dc, size = _measure_path(Path(raw))
            files, folders, total = files + fc, folders + dc, total + size
        try:
            self.done.emit(files, folders, total)
        except RuntimeError:
            pass                      # 程序正在退出，Qt 对象已经没了

    @Slot(int, int, object)
    def _finish(self, files: int, folders: int, total: int) -> None:
        _MEASURING.discard(self)
        self._on_done(files, folders, total)


class SpriteFeedingController:
    """overlay 投喂控制器：统计 + 吃动画 + 气泡接缝（duck-typed config）。"""

    def __init__(self, overlay, sprite, config, behavior, *, rng=random) -> None:
        self._overlay = overlay
        self._sprite = sprite
        self._config = config
        self._behavior = behavior
        self._rng = rng
        cfg_dir = getattr(config, "dir", None)
        self.stats_path = Path(cfg_dir) / STATS_FILE_NAME if cfg_dir else None
        self._bubble_cb = None  # 4.1c-④ 气泡反馈接缝（shell 接线）

    # ---------------------------------------------------------------- 拖放判定
    def accepts(self, event) -> bool:
        paths = _local_paths(event.mimeData())
        return bool(paths) and self._overlay.sprite_at(event.position()) is not None

    def handle_drag_enter(self, event) -> None:
        if self.accepts(event):
            event.acceptProposedAction()
        else:
            event.ignore()

    def handle_drop(self, event) -> None:
        paths = _local_paths(event.mimeData())
        if not paths or self._overlay.sprite_at(event.position()) is None:
            event.ignore()
            return
        event.acceptProposedAction()
        self._play_eating_animation()
        _Measurement(paths, self._on_measured)

    # ---------------------------------------------------------------- 反馈
    def _on_measured(self, files: int, folders: int, total_bytes: int) -> None:
        stats = self._record(files, folders, files + folders, total_bytes)
        self._show_feedback(files, folders, total_bytes, stats)

    def _record(self, files: int, folders: int, items: int, total_bytes: int) -> dict:
        if self.stats_path is None:
            return _default_stats()
        stats = _load_stats(self.stats_path)
        stats["feed_count"] += 1
        stats["file_count"] += max(0, files)
        stats["folder_count"] += max(0, folders)
        stats["item_count"] += max(0, items)
        stats["total_bytes"] += max(0, total_bytes)
        stats["history"].append({
            "time": datetime.now().isoformat(timespec="seconds"),
            "files": max(0, files),
            "folders": max(0, folders),
            "bytes": max(0, total_bytes),
        })
        del stats["history"][:-STATS_HISTORY_LIMIT]
        _save_stats(self.stats_path, stats)
        return stats

    def _play_eating_animation(self) -> None:
        cats = self._behavior._categories(self._sprite.library)
        name = _pick_eating_animation(list(cats["acts"]))
        if name:
            self._behavior.play_once(self._sprite, name)

    def _show_feedback(self, files: int, folders: int, total_bytes: int,
                       stats: dict) -> None:
        cb = self._bubble_cb
        if callable(cb):
            try:
                cb(files, folders, total_bytes, stats)
            except Exception:
                logger.debug("overlay: 投喂气泡反馈失败", exc_info=True)
