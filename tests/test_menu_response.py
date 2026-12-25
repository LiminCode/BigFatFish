# -*- coding: utf-8 -*-
"""右键菜单的手感：指到有下级的项，下级马上展开；长菜单能滚动。"""
import time

import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication, QMenu, QProxyStyle, QStyle

from pet.context_menus.menu_styles import apply_modern_menu_style
from pet.context_menus.menu_styles.common import install_responsive_menu_style


class _SlowStyle(QProxyStyle):
    """下级要等一分钟才展开的系统样式：没被我们的样式盖住，测试就等不到它。"""

    def styleHint(self, hint, option=None, widget=None, return_data=None):  # noqa: N802 - Qt API
        if hint == QStyle.StyleHint.SH_Menu_SubMenuPopupDelay:
            return 60_000
        return super().styleHint(hint, option, widget, return_data)


@pytest.fixture
def app():
    app = QApplication.instance() or QApplication([])
    before = app.style().name()
    app.setStyle(_SlowStyle())
    install_responsive_menu_style(app)
    yield app
    app.setStyle(before)


def _hover(menu: QMenu, action) -> None:
    pos = menu.actionGeometry(action).center()
    for step in (0, 1, 2):
        at = pos + QPoint(step, 0)
        QApplication.sendEvent(menu, QMouseEvent(
            QEvent.Type.MouseMove, QPointF(at), QPointF(menu.mapToGlobal(at)),
            Qt.MouseButton.NoButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier))


def test_pointing_at_an_item_opens_its_submenu(app):
    menu = QMenu()
    apply_modern_menu_style(menu, {})
    submenu = menu.addMenu("更多")
    submenu.addAction("一项")
    menu.popup(QPoint(20, 20))
    try:
        app.processEvents()
        _hover(menu, submenu.menuAction())
        deadline = time.monotonic() + 10
        while not submenu.isVisible() and time.monotonic() < deadline:
            app.processEvents()
        assert submenu.isVisible()
    finally:
        menu.close()


def test_long_menus_can_scroll(app):
    menu = QMenu()
    assert menu.style().styleHint(QStyle.StyleHint.SH_Menu_Scrollable, None, menu) == 1
