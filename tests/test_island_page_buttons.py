# -*- coding: utf-8 -*-
"""灵动岛胶囊最右边的「会话看板」「配置全景」两个图标（2026-12-23，替掉卡片里的「最近的对话」）：
排在铃铛右边、各占一格、点一下打开那张页而不展开卡片；没接看板的拓扑只有全景。"""
from __future__ import annotations

import os
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QHelpEvent, QMouseEvent
from PySide6.QtWidgets import QApplication, QToolTip

from pet import i18n
from tests.test_island_messages import _island

app = QApplication.instance() or QApplication([])


@pytest.fixture(params=["dark", "metro"])
def island(tmp_path, request):
    island = _island(tmp_path)
    island.config.set("dynamic_island", {**island._cfg, "style": request.param})
    island.refresh_from_config()
    yield island
    i18n.set_language("zh")
    island.deleteLater()
    app.processEvents()


def _click(island, pos: QPointF) -> None:
    event = QMouseEvent(QEvent.Type.MouseButtonRelease, pos, island.mapToGlobal(pos.toPoint()).toPointF(),
                        Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier)
    island._dragging = False
    island.mouseReleaseEvent(event)


def test_the_two_page_icons_sit_right_of_the_bell_and_take_their_own_slots(island):
    base = island._capsule_width()
    assert island.page_button_rect("board") is None and island.page_button_rect("panorama") is None
    island.set_briefing_state("idle")
    island.set_personal_state("idle")
    island.set_message_count(0)
    island.set_page_buttons(board=True, panorama=True)
    rects = [island.briefing_button_rect(), island.personal_button_rect(), island.message_button_rect(),
             island.page_button_rect("board"), island.page_button_rect("panorama")]
    for left, right in zip(rects, rects[1:]):
        assert left.right() <= right.left() + 0.01, "从左到右：简报 · 个人 · 铃铛 · 看板 · 全景，可点区不重叠"
    assert rects[-1].right() <= island.width(), "最后一个没画出胶囊"

    island.set_page_buttons(board=False, panorama=True)
    assert island.page_button_rect("board") is None
    assert island.page_button_rect("panorama").left() == pytest.approx(rects[3].left()), "没有看板时全景顶上它的位置"
    island.set_page_buttons(board=False, panorama=False)
    island.set_briefing_state("hidden")
    island.set_personal_state("hidden")
    island.set_message_count(None)
    assert island._capsule_width() == base


def test_a_click_asks_for_that_page_and_does_not_open_the_card(island):
    asked = []
    island.session_board_requested.connect(lambda: asked.append("board"))
    island.panorama_requested.connect(lambda: asked.append("panorama"))
    island.set_page_buttons(board=True, panorama=True)
    _click(island, island.page_button_rect("board").center())
    _click(island, island.page_button_rect("panorama").center())
    assert asked == ["board", "panorama"] and island.mode == "normal"


def test_hovering_says_which_page_it_is_in_the_current_language(island, monkeypatch):
    said = []
    monkeypatch.setattr(QToolTip, "showText", lambda _pos, text, *_rest: said.append(text))
    island.set_page_buttons(board=True, panorama=True)

    def hover(key):
        pos = island.page_button_rect(key).center().toPoint()
        app.sendEvent(island, QHelpEvent(QEvent.Type.ToolTip, pos, island.mapToGlobal(pos)))

    hover("board")
    hover("panorama")
    i18n.set_language("en")
    hover("board")
    hover("panorama")
    assert said == ["会话看板", "配置全景", "Session board", "Config panorama"]


def test_showing_the_icons_repaints_the_cached_capsule(island):
    island.grab()
    before = island._content_cache_key
    island.set_page_buttons(board=True, panorama=False)
    island.grab()
    with_board = island._content_cache_key
    island.set_page_buttons(board=False, panorama=True)
    island.grab()
    assert len({before, with_board, island._content_cache_key}) == 3, "同宽的两种摆法也要重画"


def test_the_card_has_no_recent_conversations_box_any_more(island):
    assert not hasattr(island, "_history_panel") and not hasattr(island, "set_session_history")


# ---------------------------------------------------------------- AppShell

def test_the_app_shows_the_board_icon_only_where_the_board_is_wired(tmp_path):
    from tests.test_island_shell_wiring import _make_shell, _teardown_shell

    shell = _make_shell(tmp_path)
    try:
        shell._sync_dynamic_island()
        assert shell.island.page_button_rect("board") is None, "旧 PetWindow 拓扑没有看板"
        assert shell.island.page_button_rect("panorama") is not None

        opened = []
        shell._overlay_shell = SimpleNamespace(
            session_board=SimpleNamespace(open_window=lambda: opened.append("board")))
        shell._push_island_page_buttons()
        shell.open_config_panorama = lambda focus="": opened.append(("panorama", focus))
        _click(shell.island, shell.island.page_button_rect("board").center())
        assert opened == ["board"]
    finally:
        shell._overlay_shell = None
        _teardown_shell(shell)


def test_wiring_the_board_after_the_island_exists_adds_its_icon(tmp_path):
    """岛可能先建好、看板后接上：接上那一刻图标就要出来，不等下一次配置应用。"""
    from tests.test_island_shell_wiring import _FakeSessionRegistry, _make_shell, _teardown_shell

    shell = _make_shell(tmp_path)
    try:
        shell._sync_dynamic_island()
        shell._overlay_shell = SimpleNamespace(session_pets=_FakeSessionRegistry([]))
        shell._wire_session_board()
        assert shell.island.page_button_rect("board") is not None
    finally:
        shell._overlay_shell = None
        _teardown_shell(shell)


def test_the_panorama_icon_opens_the_panorama_without_a_focus(tmp_path, monkeypatch):
    from pet.app import AppShell
    from tests.test_island_shell_wiring import _make_shell, _teardown_shell

    opened = []
    monkeypatch.setattr(AppShell, "open_config_panorama", lambda self, focus="": opened.append(focus))
    shell = _make_shell(tmp_path)
    try:
        shell._sync_dynamic_island()
        _click(shell.island, shell.island.page_button_rect("panorama").center())
        assert opened == [""], "整张图，不翻到某一组设置"
    finally:
        _teardown_shell(shell)
