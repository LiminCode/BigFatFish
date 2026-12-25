# -*- coding: utf-8 -*-
"""直播捕获兼容模式下气泡作为主窗子内容的回归测试（issue #62）。

开启「直播捕获兼容模式」后，气泡 PetSpeechBubble 不再作为独立 Tool 窗口，
而是临时变成 PetWindow 的子控件：OBS/直播姬只需捕获主窗一个源即可看到气泡。
本文件锁定父/子切换、窗口类型、标题与主窗内放置约束。
"""
from __future__ import annotations


from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from pet.speech_bubble import PetSpeechBubble


def _qapp():
    return QApplication.instance() or QApplication([])


def _window_type_mask(flags):
    return flags & Qt.WindowType.WindowType_Mask


def test_speech_bubble_default_is_independent_tool_window():
    _qapp()
    bubble = PetSpeechBubble()
    try:
        assert bubble.parentWidget() is None
        assert _window_type_mask(bubble.windowFlags()) == Qt.WindowType.Tool
        assert bubble.windowTitle() == ""
    finally:
        bubble.close()
        bubble.deleteLater()
        _qapp().processEvents()
