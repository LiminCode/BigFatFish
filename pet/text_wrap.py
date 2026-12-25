# -*- coding: utf-8 -*-
"""把一段字按宽度折行：岛的卡片与消息行、通知弹窗、桌面通知气泡、会话小鱼的卡片共用这一个。

QLabel 自带的换行只在词边界断（一长串英文 / 路径照样溢出），也不会省略，所以逐行排版后把结果原样画出来。
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QFontMetrics, QTextLayout, QTextOption


def wrap_lines(text: str, font: QFont, width: int, max_lines: int | None = None, *,
               first_width: int | None = None) -> list[str]:
    """折成一行行，每行不超过 ``width``；没有空格的长串（网址、路径）在任意字符处折开。

    原文的换行保留成分段，段内空白压成一个空格。``max_lines``：最多几行，放不下的接在最后一行末尾省略；
    不给就全文都留着。``first_width``：第一行另给的宽度。
    """
    width = max(1, int(width))
    option = QTextOption()
    option.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
    paragraphs = [p for p in (" ".join(part.split()) for part in str(text or "").splitlines()) if p]
    lines: list[str] = []
    for index, paragraph in enumerate(paragraphs):
        rest = paragraphs[index + 1:]
        layout = QTextLayout(paragraph, font)
        layout.setTextOption(option)
        layout.beginLayout()
        while (line := layout.createLine()).isValid():
            line.setLineWidth(first_width if first_width is not None and not lines else width)
            start, end = line.textStart(), line.textStart() + line.textLength()
            if max_lines is not None and len(lines) >= max_lines - 1 and (rest or end < len(paragraph)):
                tail = " ".join([paragraph[start:], *rest])
                return [*lines, QFontMetrics(font).elidedText(tail, Qt.TextElideMode.ElideRight, width)]
            lines.append(paragraph[start:end].strip())
        layout.endLayout()
    return lines
