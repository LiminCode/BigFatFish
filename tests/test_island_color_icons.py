# -*- coding: utf-8 -*-
"""灵动岛胶囊的彩色图标（2026-12-23 用户要求）：用量里的 Windows / Ubuntu 用真标志的颜色，
右边每个按钮一块自己颜色的 Metro 磁贴、白色记号；有没看过的东西时角上一个白点。"""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QPointF
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication

from pet import host_icons, island_glyphs
from tests.test_island_metro import _island, _move

app = QApplication.instance() or QApplication([])

BUTTONS = ("briefing", "personal", "bell", "board", "panorama")


@pytest.fixture
def metro(tmp_path, request):
    island = _island(tmp_path, theme=getattr(request, "param", "light"))
    island.set_page_buttons(board=True, panorama=True)
    island.set_personal_state("idle")
    island.set_message_count(0)
    yield island
    island.deleteLater()
    app.processEvents()


@pytest.fixture(params=["font", "no font"])
def glyph_font(request, monkeypatch):
    """两条路都要能画：有图标字体，和没有（退回手绘记号）。"""
    if request.param == "no font":
        monkeypatch.setattr(island_glyphs, "_font", lambda: None)
    island_glyphs.glyph_path.cache_clear()
    yield request.param
    island_glyphs.glyph_path.cache_clear()


def _shot(island) -> QImage:
    image = island.grab().toImage()
    image.setDevicePixelRatio(1.0)
    return image


def _at(island, image: QImage, x: float, y: float) -> QColor:
    scale = image.width() / island.width()
    return image.pixelColor(int(x * scale), int(y * scale))


def _whites(island, image: QImage, rect) -> int:
    return sum(_at(island, image, x, y).lightness() > 235
               for x in range(int(rect.left()) + 1, int(rect.right()) - 1)
               for y in range(int(rect.top()) + 1, int(rect.bottom()) - 1))


@pytest.mark.parametrize("metro", ["light", "dark"], indirect=True)
def test_each_button_is_a_tile_of_its_own_colour_with_a_white_glyph(metro, glyph_font):
    image = _shot(metro)
    blocks = metro.metro_blocks()
    corners = {key: _at(metro, image, blocks[key].left() + 2, blocks[key].bottom() - 2).name() for key in BUTTONS}
    assert corners == island_glyphs.TILE_COLORS, "白天黑夜都是自己的颜色，不跟主题变黑白"
    for key in BUTTONS:
        assert _whites(metro, image, blocks[key]) > 15, f"{key}：上面有白色记号"


def test_a_tile_has_the_colour_of_the_window_it_opens():
    pages = Path(island_glyphs.__file__).parent / "panorama" / "page"
    for key, name in (("briefing", "briefing"), ("personal", "personal"), ("board", "sessions"), ("panorama", "panorama")):
        svg = (pages / f"{name}-icon.svg").read_text(encoding="utf-8")
        assert re.search(r'fill="(#[0-9a-f]{6})"', svg).group(1) == island_glyphs.TILE_COLORS[key], key


def test_unread_is_a_white_dot_in_the_corner(metro, glyph_font):
    del glyph_font
    blocks = metro.metro_blocks()

    def dot(key):
        return _at(metro, _shot(metro), blocks[key].right() - 5.5, blocks[key].top() + 5.5).name()

    for key, mark, clear in (("briefing", lambda: metro.set_briefing_state("unread"), lambda: metro.set_briefing_state("idle")),
                             ("personal", lambda: metro.set_personal_state("unread"), lambda: metro.set_personal_state("idle")),
                             ("bell", lambda: metro.set_message_count(3), lambda: metro.set_message_count(0))):
        assert dot(key) != "#ffffff", key
        mark()
        assert dot(key) == "#ffffff", key
        clear()
        assert dot(key) != "#ffffff", key


def test_the_link_tile_takes_the_colour_of_the_connection(metro, glyph_font):
    del glyph_font
    link = metro.metro_blocks()["link"]
    seen = {}
    for state in ("ok", "bad", "unknown"):
        metro._api_state = state
        metro.update()
        image = _shot(metro)
        assert _at(metro, image, link.left() + 2, link.bottom() - 2).name() == island_glyphs.LINK_TILE_COLORS[state]
        # 只看记号本身：断开时多一道斜杠，不靠颜色也分得清
        seen[state] = [_at(metro, image, x, y).lightness() > 235
                       for x in range(int(link.left()), int(link.right())) for y in range(int(link.top()), int(link.bottom()))]

    def differs(a, b):
        return sum(x != y for x, y in zip(seen[a], seen[b]))

    if island_glyphs.glyph_path("link") is not None:
        assert differs("ok", "unknown") < 5, "同一个记号，底色不同，抗锯齿的边上差一两个像素"
    else:
        # 手绘的链环（``_paint_link_icon``）连通时中间多一横：没有图标字体的机器（Linux / macOS）画的都是它
        assert differs("ok", "unknown") > 10, "没有字体时，连通和还没查过的形状也不同"
        assert differs("bad", "unknown") > 10
    assert differs("ok", "bad") > 15


def test_hovering_a_coloured_tile_makes_it_lighter(metro):
    board = metro.metro_blocks()["board"]
    _move(metro, board.center())
    corner = _at(metro, _shot(metro), board.center().x() - 11, board.center().y() + 11)
    assert corner.lightness() > QColor(island_glyphs.TILE_COLORS["board"]).lightness()


def test_other_styles_use_the_same_glyphs_in_the_text_colour(tmp_path, glyph_font):
    island = _island(tmp_path, style="dark")
    try:
        island.set_page_buttons(board=True, panorama=True)
        image = _shot(island)
        teal = QColor(island_glyphs.TILE_COLORS["board"])
        rect = island.page_button_rect("board")
        pixels = [_at(island, image, x, y) for x in range(int(rect.left()), int(rect.right())) for y in range(8, 36)]
        assert max(p.lightness() for p in pixels) > 120, f"{glyph_font}：画了记号"
        assert all(p.name() != teal.name() for p in pixels), "没有磁贴的样式不上底色"
    finally:
        island.deleteLater()


def test_the_accounts_carry_their_own_logo_colours(metro):
    metro.set_usage_info("Win 2.38M · WSL 1.10M", "", [("windows", "Win", "2.38M"), ("wsl", "WSL", "1.10M")])
    usage = metro.metro_blocks()["usage"]
    image = _shot(metro)
    pixels = [_at(metro, image, x, y) for x in range(int(usage.left()), int(usage.right()))
              for y in range(int(usage.top()), int(usage.bottom()))]
    assert sum(p.name() == "#0078d4" for p in pixels) > 100, "Windows：蓝色四格窗"
    assert sum(p.red() > 200 and 60 < p.green() < 110 and p.blue() < 60 for p in pixels) > 60, "Ubuntu：橙色"


@pytest.mark.parametrize("dpr", [1.0, 1.25, 1.5, 2.0])
def test_the_four_panes_are_equal_and_sharp_at_any_scale(dpr):
    image = island_glyphs.windows_mark(16, dpr).toImage()
    row = [image.pixelColor(x, 1).alpha() for x in range(image.width())]
    assert set(row) == {0, 255}, "没有半透明的糊边"
    left = row.index(0)
    gap = row[left:].index(255)
    assert gap >= 1 and all(row[left + gap:left + gap + left]), "左右两格一样宽"


def test_the_ubuntu_logo_comes_from_the_installed_distribution(tmp_path):
    own = QImage(256, 256, QImage.Format.Format_ARGB32)
    own.fill(QColor("#123456"))
    path = tmp_path / "shortcut.png"
    assert own.save(str(path))
    assert island_glyphs.ubuntu_mark(16, 1.25, str(path)).toImage().pixelColor(10, 10).name() == "#123456"
    for missing in ("", str(tmp_path / "gone.ico")):
        drawn = island_glyphs.ubuntu_mark(16, 1.25, missing).toImage()
        assert drawn.width() == 20 and drawn.pixelColor(0, 0).name() == "#e95420", "没有就画一个橙底的"


@pytest.mark.skipif(sys.platform != "win32", reason="WSL 只在 Windows 上")
def test_only_an_ubuntu_distribution_lends_its_icon(monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", r"C:\local")
    docker = {"id": "{d}", "name": "docker-desktop", "base": r"D:\docker"}
    ubuntu = {"id": "{u}", "name": "Ubuntu-24.04", "base": r"D:\ubuntu"}

    def find(distros, *files):
        return host_icons.wsl_distribution_icon(distros, exists=lambda path: path in files)

    installed, moved = r"C:\local\wsl\{u}\shortcut.ico", r"D:\ubuntu\shortcut.ico"
    assert find([docker, ubuntu], r"C:\local\wsl\{d}\shortcut.ico", installed) == installed
    assert find([docker, ubuntu], moved) == moved
    assert find([docker, ubuntu]) == "" and find([docker], r"D:\docker\shortcut.ico") == ""


def test_marks_and_glyphs_are_made_once(metro, monkeypatch):
    calls = []
    real = island_glyphs.ACCOUNT_MARKS["ubuntu"]
    monkeypatch.setitem(island_glyphs.ACCOUNT_MARKS, "ubuntu", lambda *a: (calls.append(a), real(*a))[1])
    metro._glyph_pixmaps.clear()
    for tokens in ("1", "2", "3"):
        metro.set_usage_info(tokens, "", [("windows", "Win", tokens), ("wsl", "WSL", tokens)])
        _shot(metro)
    _move(metro, QPointF(metro.metro_blocks()["usage"].center()))
    _shot(metro)
    assert len(calls) == 1, "图标文件只读一次，重画不再读"
