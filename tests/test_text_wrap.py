# -*- coding: utf-8 -*-
"""折行（``pet/text_wrap.py``）与用它的桌面通知气泡。"""
from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QFont, QFontMetrics
from PySide6.QtWidgets import QApplication

from pet import desktop_notify
from pet.text_wrap import wrap_lines

app = QApplication.instance() or QApplication([])


def _font() -> QFont:
    font = QFont()
    font.setPixelSize(13)
    return font


def _widths(lines) -> list[int]:
    return [QFontMetrics(_font()).horizontalAdvance(line) for line in lines]


def test_the_last_line_is_elided_when_the_text_does_not_fit():
    lines = wrap_lines("word " * 200, _font(), 200, 2)
    assert len(lines) == 2 and lines[-1].endswith("…") and max(_widths(lines)) <= 200
    assert wrap_lines("short", _font(), 200, 2) == ["short"]
    assert wrap_lines("", _font(), 200, 2) == []


def test_a_long_address_is_broken_and_elided_like_any_other_text():
    lines = wrap_lines("https://example.com/" + "a" * 400, _font(), 200, 2)
    assert len(lines) == 2 and lines[-1].endswith("…") and max(_widths(lines)) <= 200


def test_without_a_limit_every_character_stays():
    text = "中文一段没有空格的长文字" * 12 + " https://example.com/" + "x" * 200
    lines = wrap_lines(text, _font(), 200)
    assert "".join("".join(lines).split()) == "".join(text.split())
    assert max(_widths(lines)) <= 200, "没有空格的长串也折开，不超宽"
    assert max(_widths(wrap_lines(text, _font(), 200, first_width=120))[:1]) <= 120


def test_paragraphs_stay_apart_and_the_rest_joins_the_elided_line():
    assert wrap_lines("one\n\n two  words", _font(), 200) == ["one", "two words"]
    lines = wrap_lines("one\ntwo\nthree", _font(), 200, 2)
    assert lines[0] == "one" and lines[1].startswith("two three"), "第二行后面还有：接着写，放不下才省略"


def test_a_desktop_notification_shows_two_lines_of_a_long_message():
    long = desktop_notify.DesktopNotification("提醒", "word " * 60)
    try:
        assert len(long.message_lines()) == 2 and long.message_lines()[1].endswith("…")
        fm = long.fontMetrics()
        image = long.grab().toImage()
        scale = image.height() / long.height()
        top = 12 + 2 * fm.height() + 2                       # 第二行的位置
        background = image.pixelColor(int(8 * scale), int(top * scale)).lightness()
        inked = [x for x in range(16, long.width() - 16) for y in range(top, top + fm.height())
                 if abs(image.pixelColor(int(x * scale), int(y * scale)).lightness() - background) > 40]
        assert inked, "第二行真的画出来了"
    finally:
        long.close()
        long.deleteLater()
