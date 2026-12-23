# -*- coding: utf-8 -*-
"""灵动岛卡片里的「消息记录」折叠框（纯界面；数据见 ``message_log``，接线见 AppShell）。

大肥鱼头上冒过的通知气泡都在这里：每条一块卡片（Windows Phone 式平铺：方角、没有描边和阴影，靠底色深浅和 2px 的缝分层），
一行三层：左边是来源图标——来自某个 Claude Code 会话的用那个会话从哪开的图标（VS Code / 终端 /
WSL / Claude 桌面版，和会话小鱼的卡片一样），大肥鱼自己的消息（Slack 总结、提醒）画一条小鱼；
右边第一行是对话标题 + 多久以前，下面两行是气泡正文（有副标题就接在后面），按宽度折好、折到第二行
末尾还放不下就省略，全文在悬停提示里。没看过的卡片左缘一道主题色竖条。

点一行 = 切到那个对话（大肥鱼自己的消息没有可去的地方，点了不动）；右键 = 跳 / 移除 / 清空。
"""

from __future__ import annotations

from PySide6.QtCore import QPoint, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QCursor, QFont, QFontMetrics
from PySide6.QtWidgets import QFrame, QGridLayout, QLabel, QMenu, QPushButton, QScrollArea, QVBoxLayout, QWidget

from .i18n import t

ROW_HEIGHT = 58          # 56 的卡片 + 2 的缝
_ROW_GAP = 2
MAX_VISIBLE_ROWS = 6
_HEADER_HEIGHT = 28
_ROW_PAD_X = 8
_ICON_PX = 16
_ICON_WARM_DELAY_MS = 2500
_ICON_SLOT = 26
_UNREAD_BAR_PX = 3
_SCROLLBAR_PX = 6
_TITLE_PX, _SMALL_PX = 12, 10
_BODY_LINES = 2
_STATUS_MS = 4000
#: 从哪开的 → 图标名（``context_menus.icons``）
HOST_ICONS = {"antigravity": "automation", "gemini": "sparkle", "vscode": "vscode", "desktop": "sparkle", "terminal": "terminal", "wsl": "ubuntu",
              "script": "automation"}
#: 大肥鱼自己的消息（不属于任何会话）用的图标（``context_menus.icons``）
PET_ICON = "pet"
_MENU_SESSION = (("open", "messages.menu.open"), None, ("dismiss", "messages.menu.dismiss"),
                 ("clear", "messages.menu.clear"))
_MENU_PET = (("dismiss", "messages.menu.dismiss"), ("clear", "messages.menu.clear"))


def _font(base: QFont, pixels: int, *, bold: bool = False) -> QFont:
    font = QFont(base)
    font.setPixelSize(pixels)
    font.setBold(bold)
    return font


def style_island_menu(menu: QMenu, primary: str, appearance: dict | None = None) -> None:
    """岛上弹出的菜单套肥鱼右键菜单那套 modern 样式：不透明底，岛是深底就深色、浅底就浅色。

    不这么做的话菜单会继承卡片 ``background: transparent`` 的样式表——透明底白字浮在岛上
    看不清（2026-10-20 用户截图）。``appearance`` 是右键菜单的外观设置（字号 / 密度 / 圆角），
    明暗与透明度在这里定死。
    """
    from .context_menus.menu_styles.modern import apply_modern_menu_style

    dark = QColor(primary).lightness() >= 128          # 浅字 = 深底的岛
    apply_modern_menu_style(menu, {**(appearance or {}), "theme": "dark" if dark else "light",
                                   "translucent": False})


def tile_colors(primary: str) -> tuple[str, str]:
    """(卡片底色, 悬停底色)：按主文字色的明暗判断岛是深底还是浅底。"""
    if QColor(primary).lightness() >= 128:
        return "rgba(255, 255, 255, 18)", "rgba(255, 255, 255, 34)"
    return "rgba(0, 0, 0, 14)", "rgba(0, 0, 0, 26)"


def body_lines(text: str, font, width: int, max_lines: int = _BODY_LINES) -> list[str]:
    """正文按宽度折成最多 ``max_lines`` 行（按字折，CJK 没空格也行）；放不下的末尾省略。"""
    metrics = QFontMetrics(font)
    text = " ".join(str(text or "").split())
    lines: list[str] = []
    while text and len(lines) < max_lines:
        if len(lines) == max_lines - 1 or metrics.horizontalAdvance(text) <= width:
            lines.append(metrics.elidedText(text, Qt.TextElideMode.ElideRight, width))
            break
        cut = len(text)
        while cut > 1 and metrics.horizontalAdvance(text[:cut]) > width:
            cut -= max(1, cut // 8)
        while cut < len(text) and metrics.horizontalAdvance(text[:cut + 1]) <= width:
            cut += 1
        space = text.rfind(" ", max(1, cut - 16), cut)
        if space > 0:
            cut = space
        lines.append(text[:cut].rstrip())
        text = text[cut:].lstrip()
    return lines


def row_body(row: dict) -> str:
    """卡片正文：气泡文案，有副标题就接在后面。"""
    text, subtitle = str(row.get("text") or ""), str(row.get("subtitle") or "")
    return f"{text} · {subtitle}" if text and subtitle else text or subtitle


def row_title(row: dict) -> str:
    """卡片标题：会话的标题；大肥鱼自己的消息写「大肥鱼」。"""
    return str(row.get("title") or "") or t("messages.pet")


class _MessageRow(QFrame):
    """一条消息（一块卡片）。左键 = ``clicked``，右键 = ``menu_requested``。"""

    clicked = Signal(object)
    menu_requested = Signal(object, QPoint)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.key = None
        self._press: QPoint | None = None
        self._icon_kind: tuple[str, str] | None = None
        self.setObjectName("messageRow")
        self.setFixedHeight(ROW_HEIGHT)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, _ROW_GAP)
        outer.setSpacing(0)
        self.tile = QFrame(self)
        self.tile.setObjectName("messageTile")
        self.tile.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        outer.addWidget(self.tile)
        grid = QGridLayout(self.tile)
        grid.setContentsMargins(_ROW_PAD_X, 4, _ROW_PAD_X, 4)
        grid.setHorizontalSpacing(6)
        grid.setVerticalSpacing(1)
        self.icon = QLabel(self.tile)
        self.icon.setFixedSize(_ICON_SLOT, ROW_HEIGHT - _ROW_GAP - 8)
        self.icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.title, self.ago, self.body = QLabel(self.tile), QLabel(self.tile), QLabel(self.tile)
        self.ago.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.body.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        for label in (self.icon, self.title, self.ago, self.body):
            label.setTextFormat(Qt.TextFormat.PlainText)      # 全是外来内容：不当富文本
            label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.title.setFont(_font(self.font(), _TITLE_PX, bold=True))
        self.ago.setFont(_font(self.font(), _SMALL_PX))
        self.body.setFont(_font(self.font(), _SMALL_PX))
        grid.addWidget(self.icon, 0, 0, 2, 1)
        grid.addWidget(self.title, 0, 1)
        grid.addWidget(self.ago, 0, 2)
        grid.addWidget(self.body, 1, 1, 1, 2)
        grid.setColumnStretch(1, 1)

    def set_data(self, row: dict, width: int, *, primary: str, secondary: str) -> None:
        self.key = row.get("key")
        inner = max(40, width - 2 * _ROW_PAD_X - _ICON_SLOT - 6)
        ago = str(row.get("ago") or "")
        ago_width = QFontMetrics(self.ago.font()).horizontalAdvance(ago) + 2
        self.ago.setText(ago)
        self.ago.setFixedWidth(ago_width)
        title = row_title(row)
        self.title.setText(QFontMetrics(self.title.font()).elidedText(
            title, Qt.TextElideMode.ElideRight, max(20, inner - ago_width - 8)))
        self.title.setStyleSheet(f"color: {primary};")
        body = row_body(row)
        self.body.setText("\n".join(body_lines(body, self.body.font(), inner)))
        where, path = str(row.get("where") or ""), str(row.get("path") or "")
        origin = " · ".join(part for part in (where, path) if part)
        self.setToolTip("\n".join(part for part in (title, origin, body) if part))
        self._set_icon(str(row.get("host") or ""), bool(row.get("session")), secondary)
        self.tile.setProperty("unread", bool(row.get("unread")))
        self.tile.style().unpolish(self.tile)
        self.tile.style().polish(self.tile)

    def _set_icon(self, host: str, session: bool, ink: str) -> None:
        kind = (host if session and host in HOST_ICONS else PET_ICON, ink)
        if kind == self._icon_kind:
            return
        self._icon_kind = kind
        if kind[0] == PET_ICON:
            from .context_menus.icons import vector_widget_icon

            self.icon.setPixmap(vector_widget_icon(self, PET_ICON, _ICON_PX, ink).pixmap(QSize(_ICON_PX, _ICON_PX)))
            return
        from .host_icons import host_icon

        # 本机装着的那个程序自己的图标（VS Code / PowerShell / wsl.exe）；没有就是手绘记号
        self.icon.setPixmap(host_icon(self, kind[0], _ICON_PX).pixmap(_ICON_PX, _ICON_PX))

    def mousePressEvent(self, event) -> None:  # noqa: N802
        self._press = event.position().toPoint()
        event.accept()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        press, self._press = self._press, None
        event.accept()
        if press is None or not self.rect().contains(event.position().toPoint()):
            return
        if event.button() == Qt.MouseButton.RightButton:
            self.menu_requested.emit(self.key, event.globalPosition().toPoint())
        elif event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self.key)


class MessagePanel(QWidget):
    """「消息记录」折叠框。"""

    toggled = Signal(bool)
    activated = Signal(object)
    action_requested = Signal(str, object)
    ROW_HEIGHT = ROW_HEIGHT                 # 每行占的高度（岛按屏幕高度算行数预算用）

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._rows: list[dict] = []
        self._row_widgets: list[_MessageRow] = []
        self._open = True
        self._max_visible = MAX_VISIBLE_ROWS
        self._row_budget: int | None = None    # 岛按屏幕高度给的额外上限（见 set_row_budget）
        self._width = 300
        self._colors = {"primary": "#e5eaf5", "secondary": "#a0aabe", "accent": "#40b8ff"}
        self._menu_appearance: dict = {}
        self._menu: QMenu | None = None
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(_ROW_GAP)
        self.header = QPushButton(self)
        self.header.setObjectName("messageHeader")
        self.header.setFixedHeight(_HEADER_HEIGHT)
        self.header.setFont(_font(self.font(), 11, bold=True))
        self.header.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.header.setAutoDefault(False)
        self.header.clicked.connect(self._on_header_clicked)
        layout.addWidget(self.header)
        self.body = QScrollArea(self)
        self.body.setFrameShape(QFrame.Shape.NoFrame)
        self.body.setWidgetResizable(True)
        self.body.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.body.viewport().setAutoFillBackground(False)
        self._list = QWidget(self.body)
        self._list.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self._list_layout = QVBoxLayout(self._list)
        self._list_layout.setContentsMargins(0, 0, 0, 0)
        self._list_layout.setSpacing(0)
        self._list_layout.addStretch(1)
        self.body.setWidget(self._list)
        self.body.hide()
        layout.addWidget(self.body)
        self._status = ""
        self._status_timer = QTimer(self)
        self._status_timer.setSingleShot(True)
        self._status_timer.setInterval(_STATUS_MS)
        self._status_timer.timeout.connect(self._clear_status)
        self._restyle()
        # 来源图标里 VS Code 那个第一次要外壳解包 150 ms：启动稳定后先取好，别卡第一次展开
        QTimer.singleShot(_ICON_WARM_DELAY_MS, self._warm_icons)

    def _warm_icons(self) -> None:
        from .host_icons import warm

        try:
            warm(self, _ICON_PX)
        except Exception:  # noqa: BLE001 - 预热失败没关系，用到时再取
            pass

    # ---------------------------------------------------------------- 外观
    def set_look(self, *, primary: str, secondary: str, accent: str, width: int,
                 menu_appearance: dict | None = None) -> None:
        if menu_appearance is not None:
            self._menu_appearance = dict(menu_appearance)
        colors = {"primary": primary, "secondary": secondary, "accent": accent}
        if colors == self._colors and int(width) == self._width:
            return
        self._colors, self._width = colors, int(width)
        self._restyle()
        self._refill()

    def _restyle(self) -> None:
        c = self._colors
        tile, hover = tile_colors(c["primary"])
        self.setStyleSheet(
            f"QPushButton#messageHeader {{ color: {c['primary']}; background: {tile}; border: none;"
            f" border-radius: 0; text-align: left; padding: 0 {_ROW_PAD_X}px; }}"
            f"QPushButton#messageHeader:hover {{ background: {hover}; }}"
            f"QFrame#messageRow {{ background: transparent; border: none; }}"
            f"QFrame#messageTile {{ background: {tile}; border: none; border-radius: 0;"
            f" border-left: {_UNREAD_BAR_PX}px solid transparent; }}"
            f"QFrame#messageTile:hover {{ background: {hover}; }}"
            f"QFrame#messageTile[unread=\"true\"] {{ border-left: {_UNREAD_BAR_PX}px solid {c['accent']}; }}"
            f"QFrame#messageTile QLabel {{ color: {c['secondary']}; background: transparent; }}"
            f"QScrollArea, QScrollArea > QWidget > QWidget {{ background: transparent; }}"
            f"QScrollBar:vertical {{ background: transparent; width: {_SCROLLBAR_PX}px; margin: 2px 0; }}"
            f"QScrollBar::handle:vertical {{ background: rgba(128, 128, 128, 120); border-radius: 0;"
            f" min-height: 24px; }}"
            f"QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}"
            f"QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}")

    # ---------------------------------------------------------------- 数据
    def row_widgets(self) -> list[_MessageRow]:
        return list(self._row_widgets)

    def set_rows(self, rows) -> None:
        rows = [dict(row) for row in rows or []]
        if rows == self._rows:
            return
        self._rows = rows
        while len(self._row_widgets) > len(rows):
            widget = self._row_widgets.pop()
            self._list_layout.removeWidget(widget)
            widget.setParent(None)
            widget.deleteLater()
        while len(self._row_widgets) < len(rows):
            widget = _MessageRow(self._list)
            widget.clicked.connect(self.activated)
            widget.menu_requested.connect(lambda key, pos: self.popup_row_menu(key, pos))
            self._list_layout.insertWidget(len(self._row_widgets), widget)
            self._row_widgets.append(widget)
        self._refill()

    def set_max_visible(self, count) -> None:
        try:
            count = max(1, int(count))
        except (TypeError, ValueError):
            count = MAX_VISIBLE_ROWS
        if count != self._max_visible:
            self._max_visible = count
            self._refill()

    def set_row_budget(self, rows: int | None) -> None:
        """岛按所在屏幕的高度给的额外上限（``None`` = 不限）：与 ``set_max_visible`` 的配置值取小。

        配置值是用户想露几行，预算是这块屏放得下几行；两者分开存，换到高屏时预算一撤，
        配置的行数原样回来。"""
        budget = None if rows is None else max(1, int(rows))
        if budget != self._row_budget:
            self._row_budget = budget
            self._refill()

    def row_cap(self) -> int:
        """现在最多露几行：配置值与屏幕预算取小。"""
        return self._max_visible if self._row_budget is None else min(self._max_visible, self._row_budget)

    def visible_rows(self) -> int:
        """列表现在实际露出的行数（框折着也按开着算：是「开着时会露几行」）。"""
        return min(len(self._rows), self.row_cap())

    def unbudgeted_rows(self) -> int:
        """不受屏幕预算限制时会露几行（只按配置值）。"""
        return min(len(self._rows), self._max_visible)

    def _refill(self) -> None:
        cap = self.row_cap()
        scroll = len(self._rows) > cap
        width = self._width - (_SCROLLBAR_PX + 2 if scroll else 0)
        for widget, row in zip(self._row_widgets, self._rows):
            widget.set_data(row, width, primary=self._colors["primary"], secondary=self._colors["secondary"])
        self.body.setFixedHeight(min(len(self._rows), cap) * ROW_HEIGHT)
        self.body.setVisible(self._open and bool(self._rows))
        self._update_header()
        self.updateGeometry()

    def _update_header(self) -> None:
        if self._status:
            text = self._status
        else:
            text = t("messages.header.open" if self._open else "messages.header.closed", n=len(self._rows))
        self.header_text = text
        self.header.setToolTip(text)
        self.header.setText(QFontMetrics(self.header.font()).elidedText(
            text, Qt.TextElideMode.ElideRight, max(40, self._width - 2 * _ROW_PAD_X - 4)))

    def retranslate(self) -> None:
        self._refill()

    # ---------------------------------------------------------------- 折叠
    def is_open(self) -> bool:
        return self._open

    def set_open(self, is_open: bool) -> None:
        self._open = bool(is_open)
        self.body.setVisible(self._open and bool(self._rows))
        self._update_header()
        self.updateGeometry()

    def _on_header_clicked(self) -> None:
        self.set_open(not self._open)
        self.toggled.emit(self._open)

    # ---------------------------------------------------------------- 状态行
    def show_status(self, text: str) -> None:
        self._status = str(text or "")
        self._update_header()
        if self._status:
            self._status_timer.start()

    def _clear_status(self) -> None:
        self._status = ""
        self._update_header()

    # ---------------------------------------------------------------- 右键菜单
    def _is_session_row(self, key) -> bool:
        return any(bool(row.get("session")) for row in self._rows if row.get("key") == key)

    def row_menu(self, key) -> QMenu:
        menu = QMenu(self)
        for item in (_MENU_SESSION if self._is_session_row(key) else _MENU_PET):
            if item is None:
                menu.addSeparator()
                continue
            name, text_key = item
            menu.addAction(t(text_key)).triggered.connect(
                lambda _checked=False, name=name: self.action_requested.emit(name, key))
        style_island_menu(menu, self._colors["primary"], self._menu_appearance)
        return menu

    def popup_row_menu(self, key, pos: QPoint) -> None:
        self._menu = self.row_menu(key)
        self._menu.popup(pos)
