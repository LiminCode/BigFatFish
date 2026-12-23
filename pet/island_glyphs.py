# -*- coding: utf-8 -*-
"""灵动岛胶囊上的彩色图标：右边那排按钮的 Windows Phone 式记号，和「今日用量」里两个账号的标志。

记号来自 Windows 自带的图标字体 **Segoe MDL2 Assets**（Windows Phone / Windows 10 那一套线条图标）。
只从本机的字体文件里读轮廓，不把字体放进仓库；没有这个文件（非 Windows、被删）就返回 ``None``，
由调用方退回手绘的那套。用 ``QRawFont`` 直接读这一个文件而不是按族名点字体：不经过字体库，
拿到的是矢量轮廓，磁贴倾斜时边缘不糊。
"""
from __future__ import annotations

import functools
import os
import sys
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath, QPen, QPixmap, QRawFont, QTransform

_FONT_FILE = "segmdl2.ttf"
_FONT_PX = 100.0         # 取轮廓用的字号，之后按需要缩
#: 按钮 → (字符, 画多大, 加粗多少)。线条记号在 28 px 的磁贴上偏细，描一圈细边补一点；实心的不用
_GLYPHS = {
    "link": ("\ue71b", 17.0, 0.5),          # Link
    "briefing": ("\uf000", 17.0, 0.3),      # KnowledgeArticle：一页字
    "personal": ("\uea8c", 17.0, 0.0),      # ContactSolid
    "bell": ("\uea8f", 17.0, 0.6),          # Ringer
    "board": ("\ue8f2", 17.0, 0.5),         # ChatBubbles
    "panorama": ("\ue909", 17.0, 0.0),      # World
}
#: Metro 磁贴的底色。有自己那张页面的四个与页面的任务栏图标（``panorama/page/*-icon.svg``）同色：
#: 点哪块颜色的磁贴，任务栏上就多出哪个颜色的窗口
TILE_COLORS = {"briefing": "#c9822b", "personal": "#7a5cc2", "bell": "#cf5577",
               "board": "#2a8a80", "panorama": "#3f76c4"}
#: 连接磁贴的底色随体检结论走
LINK_TILE_COLORS = {"ok": "#4a9e5c", "bad": "#d0484d", "unknown": "#7b8794"}
_WINDOWS_BLUE = "#0078d4"
_UBUNTU_ORANGE = "#e95420"


@functools.lru_cache(maxsize=1)
def _font() -> QRawFont | None:
    if sys.platform != "win32":
        return None
    path = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts" / _FONT_FILE
    if not path.is_file():
        return None
    font = QRawFont(str(path), _FONT_PX)
    return font if font.isValid() else None


@functools.lru_cache(maxsize=None)
def glyph_path(key: str) -> QPainterPath | None:
    """这个按钮的记号轮廓，中心在原点；没有图标字体、或字体里没有这个字符时是 ``None``。"""
    font = _font()
    if font is None or key not in _GLYPHS:
        return None
    char, px, _weight = _GLYPHS[key]
    indexes = font.glyphIndexesForString(char)
    outline = font.pathForGlyph(indexes[0]) if indexes and indexes[0] else QPainterPath()
    if outline.isEmpty():
        return None
    centre = outline.boundingRect().center()
    scale = px / _FONT_PX
    return QTransform().scale(scale, scale).translate(-centre.x(), -centre.y()).map(outline)


def paint_glyph(painter: QPainter, key: str, cx: float, cy: float, ink: QColor) -> bool:
    """以 (cx, cy) 为中心画这个按钮的记号；没有可用的字体返回 False，什么也不画。"""
    path = glyph_path(key)
    if path is None:
        return False
    weight = _GLYPHS[key][2]
    painter.save()
    painter.translate(cx, cy)
    painter.setPen(QPen(ink, weight) if weight else Qt.PenStyle.NoPen)
    painter.setBrush(ink)
    painter.drawPath(path)
    painter.restore()
    return True


def paint_unread_dot(painter: QPainter, rect: QRectF, fill: QColor) -> None:
    """磁贴右上角的未读点：白点，外面留一圈磁贴底色，压在记号上也分得开。"""
    centre = QPointF(rect.right() - 5.5, rect.top() + 5.5)
    painter.setPen(Qt.PenStyle.NoPen)
    for color, radius in ((fill, 5.4), (QColor(255, 255, 255), 3.7)):
        painter.setBrush(color)
        painter.drawEllipse(centre, radius, radius)


def _canvas(size: int, dpr: float) -> QPixmap:
    pixmap = QPixmap(max(1, round(size * dpr)), max(1, round(size * dpr)))
    pixmap.fill(Qt.GlobalColor.transparent)
    return pixmap


def windows_mark(size: int, dpr: float) -> QPixmap:
    """Windows 的蓝色四格窗。按设备像素取整画，四格一样大、边缘不发虚。"""
    pixmap = _canvas(size, dpr)
    edge = pixmap.width()
    gap = max(1, round(edge * 0.08))
    if (edge - gap) % 2:
        gap += 1
    pane = (edge - gap) // 2
    painter = QPainter(pixmap)
    for x in (0, pane + gap):
        for y in (0, pane + gap):
            painter.fillRect(x, y, pane, pane, QColor(_WINDOWS_BLUE))
    painter.end()
    pixmap.setDevicePixelRatio(dpr)
    return pixmap


def ubuntu_mark(size: int, dpr: float, icon_file: str | None = None) -> QPixmap:
    """Ubuntu 的橙色标志：用本机 WSL 发行版自带的图标；没有就画橙底白色的一环三点。"""
    from . import host_icons

    path = host_icons.wsl_distribution_icon() if icon_file is None else icon_file
    image = _largest_image(path) if path else QImage()
    edge = max(1, round(size * dpr))
    if not image.isNull():
        pixmap = QPixmap.fromImage(image.scaled(edge, edge, Qt.AspectRatioMode.KeepAspectRatio,
                                                Qt.TransformationMode.SmoothTransformation))
    else:
        from .context_menus.icons import vector_widget_icon

        pixmap = _canvas(size, dpr)
        pixmap.fill(QColor(_UBUNTU_ORANGE))
        ring = vector_widget_icon(host_icons.probe_widget(1.0), "ubuntu", edge, "#ffffff").pixmap(edge, edge)
        painter = QPainter(pixmap)
        painter.drawPixmap(0, 0, ring)
        painter.end()
    pixmap.setDevicePixelRatio(dpr)
    return pixmap


def _largest_image(path: str) -> QImage:
    """图标文件里最大的那一张（缩小比放大清楚）；读不了返回空图。"""
    from PySide6.QtGui import QImageReader

    reader = QImageReader(path)
    best = QImage()
    for index in range(max(1, reader.imageCount())):
        reader.jumpToImage(index)
        image = reader.read()
        if image.width() > best.width():
            best = image
    return best


#: 用量磁贴里按账号画的标志：记号名 → 怎么画
ACCOUNT_MARKS = {"windows": windows_mark, "ubuntu": ubuntu_mark}
