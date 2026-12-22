# -*- coding: utf-8 -*-
"""网页要一个本机文件夹或文件时：浏览器给不出真实路径，由肥鱼弹系统的对话框。

弹出来时前台是浏览器，不置顶的话对话框会躲在它后面：挂在一个看不见的置顶小窗上，系统对话框跟着主人置顶。
调用马上返回，挑好了在界面线程上调 ``done(路径)``。一次只开一个（两种合起来算），已经开着就返回 False、什么都不做。
选文件夹点取消什么都不调；选文件点取消、出错也调 ``done("")``——那边有一个请求在等回话（``panorama/actions.pick_island_icon``）。
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Callable

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QCursor, QDesktopServices, QGuiApplication
from PySide6.QtWidgets import QFileDialog, QWidget

log = logging.getLogger(__name__)
_open = False


def open_folder(path: str) -> None:
    """在资源管理器里打开一个文件夹。"""
    QDesktopServices.openUrl(QUrl.fromLocalFile(path))


def ask_folder(title: str, start: str, done: Callable[[str], None], *, choose: Callable[..., str] | None = None) -> bool:
    """``choose(parent, title, start) -> str``：默认系统对话框，测试里替换。"""
    return _ask(lambda host: (choose or QFileDialog.getExistingDirectory)(host, title, start),
                lambda chosen: done(chosen) if chosen else None)


def ask_file(title: str, start: str, name_filter: str, done: Callable[[str], None], *,
             choose: Callable[..., tuple] | None = None) -> bool:
    """``choose(parent, title, start, name_filter) -> (路径, 选中的过滤器)``：默认系统对话框，测试里替换。"""
    return _ask(lambda host: (choose or QFileDialog.getOpenFileName)(host, title, start, name_filter)[0], done)


def _ask(show: Callable[[QWidget], str], answer: Callable[[str], None]) -> bool:
    global _open
    if _open:
        return False
    _open = True

    def run() -> None:
        global _open
        host, chosen = None, ""
        try:
            host = QWidget(None, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint)
            host.resize(1, 1)
            screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
            if screen is not None:
                host.move(screen.availableGeometry().center())
            host.show()
            host.activateWindow()
            chosen = show(host)
        except Exception:  # noqa: BLE001 - 定时器里不许抛
            log.exception("系统的选择对话框出错")
        finally:
            _open = False
            if host is not None:
                host.close()
                host.deleteLater()
        try:
            answer(str(Path(chosen)) if chosen else "")
        except Exception:  # noqa: BLE001
            log.exception("选好之后的处理出错")

    QTimer.singleShot(0, run)
    return True
