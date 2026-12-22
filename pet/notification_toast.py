# -*- coding: utf-8 -*-
"""我们自己弹的通知：Windows Phone / Metro 风格的卡片，一次叠出好几条（macOS 那样）。

为什么：Windows 一次只弹一条 toast，后面的排队；通知中心里的又要点开才看得到。这里把读到的
（``notification_center.read_toasts``）每条弹成一张卡片，几条同时叠在屏幕一角。

- **摆在哪**：四个角（``corner``）× 哪块屏（``screen``：``primary`` 主屏、``cursor`` 光标所在的屏，
  或者 ``QScreen.name()``，拔掉了就退回主屏）。用屏幕的可用区（让开任务栏）。最新的贴着角，
  旧的往远离角的方向排；放不下或超过 ``max_visible`` 的排队，前面有一张走了就补上。
- **长什么样**：和简报窗口 / 设置页同一套 ``METRO_TOKENS``：方角平铺、无阴影；左边一块强调色的
  方磁贴放应用图标（没有图标就写应用名首字），右边小字大写的应用名 + 时间、标题、两行正文。
  进场像 WP 的 toast 一样绕着靠屏幕边的那条边翻下来；悬停朝光标倾斜（``tilt_transform``）、
  停止倒计时；往屏幕边划走就关掉；点一下发 ``activated``（跳回原应用由调用方做）。
- **同一来源叠成一摞**（``notification_center.source_key``，规则在配置全景「通知」那一组里按应用选：Slack 按
  频道、Chrome 按网站、其他应用按应用）。一摞里每条的标题不一样时（按应用叠的：不同会话 / 不同邮件），卡片标题
  写应用名、每条前面带它自己的标题（``row_label``）；标题都一样时（一个频道）：标题是来源名，下面列最近 3 条「发送人: 消息」，更早的写「还有 N 条」，卡片
  底下露出两层纸边。这个来源再来新消息：更新内容、挪回最靠角的位置、重新倒计时。
  **点一摞 = 展开**（展开着不倒计时）：这一摞的每条消息各占一张小卡片——发送人 + 时间一行，下面正文折行
  显示全文，不省略；整张卡片跟着内容长高，最高到屏幕可用区（上下各让 ``MARGIN``），再多就在标题下面那块里
  用滚轮滚（右边一条细滚动条）。展开后点某张小卡片跳到那条、只拿掉那一条，其余留着；点标题那一块收起。
  关掉 / 划走是整摞。
- **停留**：``seconds`` 秒后自己走；0 = 一直留着，直到用户关掉。
- 每张卡片是一个独立的置顶、不抢焦点的无边框窗口，画在一张缓存的位图上再按动画变换贴出来。
- **置顶要自己守**（实机 2026-11-02「中间空一块」）：Qt 只在建窗时写一次 ``WS_EX_TOPMOST``，带内先后由
  「谁最近被激活 / 显示」决定；卡片从不激活，被最大化的 Electron 窗口（Windows 当它全屏）盖住后再也不自己
  回来，屏幕上就缺一块。每次重排、以及在场期间每隔 ``_TOPMOST_EVERY_MS`` 一次看门狗，把在场的卡按老→新重新
  插回 topmost 带最上（``platform_win._set_windows_topmost``，灵动岛同一招）；有真全屏应用时不插。

纯函数 ``stack_positions`` / ``resolve_screen`` / ``normalize`` / ``wrap_full`` / ``message_blocks`` 不碰窗口，测试直接用。
"""

from __future__ import annotations

import datetime as dt
import logging
import sys

from PySide6.QtCore import (
    Property, QEasingCurve, QObject, QPoint, QPointF, QPropertyAnimation, QRect, QRectF, Qt, QTimer, Signal,
)
from PySide6.QtGui import (
    QColor, QCursor, QFont, QFontMetrics, QGuiApplication, QPainter, QPen, QPixmap, QTextLayout, QTextOption,
    QTransform,
)
from PySide6.QtWidgets import QWidget

from . import notification_center as nc
from .i18n import t
from .settings_theme_qss import METRO_TOKENS
from .settings_widgets import _system_dark, tilt_transform

CORNERS = nc.TOAST_CORNERS
SCREEN_PRIMARY = nc.TOAST_SCREEN_PRIMARY
SCREEN_CURSOR = nc.TOAST_SCREEN_CURSOR
THEMES = ("system", "light", "dark")
SECONDS_RANGE = nc.TOAST_SECONDS_RANGE
MAX_VISIBLE_RANGE = nc.TOAST_MAX_RANGE
DEFAULTS = {**nc.TOAST_DEFAULTS, "theme": "system", "stack": nc.STACK_DEFAULTS}

CARD_WIDTH = 360
MARGIN = 16              # 离屏幕可用区边缘
GAP = 8                  # 卡片之间
_PAD = 12
_TILE = 44               # 左边的应用磁贴
_LOGO = 28
_CLOSE = 24
_TEXT_LEFT = _PAD + _TILE + _PAD
_TEXT_WIDTH = CARD_WIDTH - _TEXT_LEFT - _PAD - _CLOSE // 2
_BODY_LINES = 2
_ROW_H = 19              # 正文 / 对话卡每行的高
_GROUP_ROWS = 3          # 对话卡最多列几条
_LAYER = 4               # 对话卡底下每层纸边露出多少
_MAX_GROUP = 30          # 一组最多记这么多条
_MSG_GAP = 6             # 展开后小卡片之间
_MSG_PAD_X = 10          # 小卡片里文字离左右边
_MSG_PAD_Y = 7           # 小卡片里文字离上下边
_MSG_HEAD_H = 18         # 小卡片第一行：发送人 + 时间
_MSG_SHADOW = 2          # 小卡片底下那道玻璃阴影露出多少
_MSG_WIDTH = CARD_WIDTH - 2 * _PAD
_MSG_TEXT_W = _MSG_WIDTH - 2 * _MSG_PAD_X
_SCROLL_BAR_W = 3        # 展开后内容比视口高时右边的滚动条
_WHEEL_STEP = 3 * _ROW_H  # 滚轮一格滚三行字
_HEADER_H = _PAD + 42    # 标题区（展开时点这里收起）
_MSG_TOP = _HEADER_H + 6  # 展开后第一张小卡片从这开始（让开应用磁贴的下沿）
_ENTER_MS = 280
_LEAVE_MS = 200
_MOVE_MS = 180
_ENTER_DEG = 75.0        # 进场从这个角度翻下来
_SWIPE_FRACTION = 0.35   # 划过卡宽的这么多就算划走
_CLICK_SLOP = 6
_MAX_PENDING = 50       # 排队最多留这么多（更旧的丢掉）
_TILT = (5.0, 8.0)       # 卡片比设置页的磁贴宽，倾斜小一点
_TOPMOST_EVERY_MS = 2000  # 看门狗：在场的卡片每隔这么久重新插回 topmost 带最上
log = logging.getLogger("big-fat-fish")
_FONTS = ["Segoe UI", "Microsoft YaHei UI", "PingFang SC", "sans-serif"]


# ---------------------------------------------------------------- 配置
def normalize(raw) -> dict:
    """弹窗设置：``notifications.toast`` 的规则（``notification_center.normalize_toast``）+ 明暗主题。"""
    data = dict(raw) if isinstance(raw, dict) else {}
    theme = str(data.get("theme") or "").strip()
    return {**nc.normalize_toast(data), "theme": theme if theme in THEMES else DEFAULTS["theme"],
            "stack": nc.normalize_stack(data.get("stack"))}


def raise_topmost(card: QWidget) -> bool:
    """把一张在场的卡重新插到 topmost 带最上（只改 z 序、不动几何、不夺焦点）。
    只在 Windows 上做；有真全屏应用（D3D 全屏 / 演示模式）时不插——别压在游戏上面。"""
    if sys.platform != "win32":
        return False
    try:
        from . import platform_win

        if platform_win._fs_user_busy_state()[0]:
            return False
        return platform_win._set_windows_topmost(int(card.winId()), True)
    except Exception:  # noqa: BLE001 - 置顶失败只是可能被盖住，不影响别的
        log.debug("通知弹窗：重新置顶失败", exc_info=True)
        return False


# ---------------------------------------------------------------- 摆放（纯函数）
def stack_positions(area: QRect, corner: str, width: int, heights: list[int], *,
                    margin: int = MARGIN, gap: int = GAP) -> list[QPoint]:
    """``heights``（最新的在前）各自的左上角。最新的贴着角，之后的往远离角的方向排。

    放不下的不给位置（返回的比 ``heights`` 短）；第一张无论多高都给。
    """
    right = corner.endswith("right")
    bottom = corner.startswith("bottom")
    x = area.right() - margin - width + 1 if right else area.left() + margin
    limit_top, limit_bottom = area.top() + margin, area.bottom() - margin
    positions: list[QPoint] = []
    cursor = area.bottom() - margin + 1 if bottom else limit_top
    for height in heights:
        y = cursor - height if bottom else cursor
        if positions and (y < limit_top if bottom else y + height - 1 > limit_bottom):
            break
        positions.append(QPoint(x, y))
        cursor = y - gap if bottom else y + height + gap
    return positions


def resolve_screen(choice: str, screens, *, primary, cursor=None):
    """按设置挑屏：屏幕名 → 那块屏；``cursor`` → 光标所在；其余（含拔掉了的）→ 主屏。"""
    if choice == SCREEN_CURSOR and cursor is not None:
        return cursor
    for screen in screens:
        if screen.name() == choice:
            return screen
    return primary


def screen_choices(current: str) -> tuple[tuple[str, str], ...]:
    """设置里「弹在哪块屏」此刻能选的屏幕：``((屏幕名, 「2 · 2560×1440」), ...)``，主屏标出来；没名字的和重名的不列
    （存的是屏幕名，认不出是哪一块）。记着的那块屏现在没接上：单列在最后，不偷偷换成主屏。"""
    out: dict[str, str] = {}
    primary = QGuiApplication.primaryScreen()
    for index, screen in enumerate(QGuiApplication.screens()):
        size, name = screen.size(), screen.name().strip()
        if name and name not in out:
            out[name] = f"{index + 1} · {size.width()}×{size.height()}" + (t("settings.notifications.screen_primary_mark") if screen is primary else "")
    if current and current not in (SCREEN_PRIMARY, SCREEN_CURSOR, *out):
        out[current] = t("settings.notifications.screen_missing")
    return tuple(out.items())


def wrap_lines(text: str, font: QFont, width: int, max_lines: int) -> list[str]:
    """把一段字按 ``width`` 折行，最多 ``max_lines`` 行，超出的在最后一行末尾省略。"""
    text = " ".join(str(text or "").split())
    if not text or max_lines <= 0:
        return []
    layout = QTextLayout(text, font)
    layout.beginLayout()
    starts: list[int] = []
    end = 0
    while len(starts) < max_lines:
        line = layout.createLine()
        if not line.isValid():
            break
        line.setLineWidth(width)
        starts.append(line.textStart())
        end = line.textStart() + line.textLength()
    layout.endLayout()
    lines = [text[a:b].strip() for a, b in zip(starts, starts[1:] + [end])]
    if end < len(text):
        lines[-1] = QFontMetrics(font).elidedText(text[starts[-1]:], Qt.TextElideMode.ElideRight, width)
    return lines


def wrap_full(text: str, font: QFont, width: int, first_width: int | None = None) -> list[str]:
    """把一段字按 ``width`` 折行，**全文**都留着（不限行数、不省略）。原文的换行保留成分段，段内空白压成
    一个空格；没有空格的长串（网址）在任意字符处折开。``first_width``：第一行另给的宽度（右边要让出时间）。"""
    option = QTextOption()
    option.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
    lines: list[str] = []
    for paragraph in str(text or "").splitlines():
        paragraph = " ".join(paragraph.split())
        if not paragraph:
            continue
        layout = QTextLayout(paragraph, font)
        layout.setTextOption(option)
        layout.beginLayout()
        while True:
            line = layout.createLine()
            if not line.isValid():
                break
            line.setLineWidth(first_width if first_width is not None and not lines else width)
            lines.append(paragraph[line.textStart():line.textStart() + line.textLength()].strip())
        layout.endLayout()
    return lines


class MessageBlock:
    """展开的一摞里一条消息的小卡片：在内容区里的位置（``top`` 从 0 起）、高度、发送人、时间、折好行的正文。"""

    __slots__ = ("top", "height", "sender", "when", "lines")

    def __init__(self, top: int, height: int, sender: str, when: str, lines: list[str]) -> None:
        self.top, self.height, self.sender, self.when, self.lines = top, height, sender, when, lines


def mixed_titles(notices) -> bool:
    """这一摞里每条的标题是不是不一样（按应用叠的一摞；一个 Slack 频道的一摞标题都一样）。"""
    return len({" ".join(str(getattr(n, "title", "") or "").split()) for n in notices}) > 1


def label_and_message(notice, mixed: bool) -> tuple[str, str]:
    """一摞里一条消息前面加粗的那截和后面的正文。标题都一样的一摞：「发送人」+ 消息（``split_body``）；
    标题不一样的一摞：这条自己的标题 + 整段正文（发送人留在正文里）。"""
    body = getattr(notice, "body", "")
    if not mixed:
        return nc.split_body(body)
    return " ".join(str(getattr(notice, "title", "") or "").split()), str(body or "").strip()


def message_blocks(notices) -> list[MessageBlock]:
    """展开后每条消息排成一张小卡片（最新的在上）。有发送人（或自己的标题，见 ``label_and_message``）：
    第一行「发送人 … 时间」，正文从第二行起占满宽；没有：正文从第一行起，第一行右边让出时间。"""
    plain, small = _font(13), QFontMetrics(_font(11))
    blocks: list[MessageBlock] = []
    top = 0
    mixed = mixed_titles(notices)
    for notice in notices:
        sender, message = label_and_message(notice, mixed)
        created = getattr(notice, "created", 0)
        when = dt.datetime.fromtimestamp(created).strftime("%H:%M") if created else ""
        if sender:
            lines = wrap_full(message, plain, _MSG_TEXT_W)
            text_h = _MSG_HEAD_H + len(lines) * _ROW_H
        else:
            lines = wrap_full(message, plain, _MSG_TEXT_W,
                              first_width=_MSG_TEXT_W - small.horizontalAdvance(when) - 8)
            text_h = max(_MSG_HEAD_H, len(lines) * _ROW_H)
        height = _MSG_PAD_Y + text_h + _MSG_PAD_Y
        blocks.append(MessageBlock(top, height, sender, when, lines))
        top += height + _MSG_GAP
    return blocks


def _blocks_height(blocks: list[MessageBlock]) -> int:
    return blocks[-1].top + blocks[-1].height + _MSG_SHADOW if blocks else 0


def _expanded_height(blocks: list[MessageBlock], max_height: int | None) -> int:
    height = _MSG_TOP + _blocks_height(blocks) + _PAD
    return height if max_height is None else min(height, max(_MSG_TOP + 2 * _ROW_H + _PAD, int(max_height)))


def card_height(notices, expanded: bool = False, max_height: int | None = None) -> int:
    """一张卡片多高。一条：标题一行 + 正文最多两行。一摞：标题 + 最多三行 + 「还有 N 条」+ 底下的纸边；
    展开的一摞：标题 + 每条消息一张全文小卡片（``message_blocks``），没有纸边、没有「还有 N 条」，
    最高到 ``max_height``（屏幕可用区给的上限；超出的在卡片里滚）。收起的卡片不受 ``max_height`` 影响。"""
    notices = list(notices) if isinstance(notices, (list, tuple)) else [notices]
    if len(notices) > 1 and expanded:
        return _expanded_height(message_blocks(notices), max_height)
    if len(notices) <= 1:
        body = len(wrap_lines(getattr(notices[0], "body", "") if notices else "", _font(13), _TEXT_WIDTH,
                              _BODY_LINES))
        return max(_PAD + _TILE + _PAD, _PAD + 16 + 4 + 22 + body * _ROW_H + _PAD)
    rows = min(_GROUP_ROWS, len(notices)) + (1 if len(notices) > _GROUP_ROWS else 0)
    return _PAD + 16 + 4 + 22 + rows * _ROW_H + _PAD + _layers(len(notices)) * _LAYER


def _layers(count: int) -> int:
    return min(2, max(0, count - 1))


def _font(px: int, weight: QFont.Weight = QFont.Weight.Normal, spacing: float = 0.0) -> QFont:
    font = QFont()
    font.setFamilies(_FONTS)
    font.setPixelSize(px)
    font.setWeight(weight)
    if spacing:
        font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, spacing)
    return font


def _tokens(theme: str) -> dict:
    dark = theme == "dark" or (theme != "light" and _system_dark())
    return METRO_TOKENS["dark" if dark else "light"]


# ---------------------------------------------------------------- 一张卡片
class ToastCard(QWidget):
    """一条通知，或同一来源的一组（``notices``，最新的在前）。``clicked(notice)`` 点了哪一条；
    ``leaving_started(reason)`` 开始退场（叠放管理器这时就让出位置）；``finished`` 退场动画走完（之后删掉）。"""

    clicked = Signal(object)
    leaving_started = Signal(str)
    finished = Signal()
    resized = Signal()            # 展开 / 收起 / 换内容后高度变了（叠放管理器重排）

    def __init__(self, notices, *, logo: bytes = b"", corner: str = "top_right", theme: str = "system",
                 seconds: int = DEFAULTS["seconds"], animate: bool = True, max_height: int | None = None) -> None:
        super().__init__(None)
        self.notices = list(notices) if isinstance(notices, (list, tuple)) else [notices]
        self.expanded = False
        self._max_height = max_height       # 展开后最高到这（叠放管理器按屏幕可用区给）；None = 不限
        self._blocks: list[MessageBlock] | None = None      # 展开后的小卡片排版，内容不变就复用
        self._scroll = 0                    # 展开后内容往上滚了多少像素
        self._hover_row = -1
        self._corner = corner
        self._animate = animate
        self._tokens = _tokens(theme)
        self._logo = QPixmap()
        if logo:
            self._logo.loadFromData(logo)
        self._swing = 0.0 if animate else 1.0
        self._leave = 0.0
        self._leaving = ""
        self._hovered = False
        self._tilt_pos: QPoint | None = None
        self._press: QPoint | None = None
        self._drag_dx = 0
        self._cache: QPixmap | None = None
        self._move_anim: QPropertyAnimation | None = None
        self._duration_ms = int(seconds) * 1000
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.expire_now)
        self._remaining_ms = self._duration_ms

        self.setWindowFlags(Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
                            | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.WindowDoesNotAcceptFocus
                            | Qt.WindowType.NoDropShadowWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedSize(CARD_WIDTH, card_height(self.notices))

    @property
    def notice(self):
        """最新的一条。"""
        return self.notices[0]

    def is_group(self) -> bool:
        return len(self.notices) > 1

    def _resize(self, *, notify: bool = True) -> None:
        self._cache = None
        self._blocks = None
        self._hover_row = -1
        height = (_expanded_height(self._message_blocks(), self._max_height) if self.expanded
                  else card_height(self.notices))
        changed = height != self.height()
        if changed:
            self.setFixedSize(CARD_WIDTH, height)
        self._scroll = min(self._scroll, self.scroll_max())
        if changed and notify:
            self.resized.emit()
        self.update()

    def set_max_height(self, limit: int | None) -> None:
        """展开后的高度上限（换屏 / 换角 / 任务栏变了由叠放管理器重给）。不发 ``resized``：调用方正在重排。"""
        if limit != self._max_height:
            self._max_height = limit
            if self.expanded:
                self._resize(notify=False)

    def _message_blocks(self) -> list[MessageBlock]:
        if self._blocks is None:
            self._blocks = message_blocks(self.notices)
        return self._blocks

    def set_notices(self, notices) -> None:
        """这一摞变了（来了新的 / 跳走了一条）：换内容、改高度、重新倒计时（展开着就不倒计时）。"""
        self.notices = list(notices)
        if not self.is_group():
            self.expanded = False
        self._remaining_ms = self._duration_ms
        self._timer.stop()
        if self.isVisible():
            self.start_timer()
        self._resize()

    def set_expanded(self, expanded: bool) -> None:
        """展开（每条一张全文小卡片，一直留着）/ 收起（接着倒计时，从头算）。只有一摞才能展开。"""
        expanded = bool(expanded) and self.is_group()
        if expanded == self.expanded:
            return
        self.expanded = expanded
        self._timer.stop()
        self._remaining_ms = self._duration_ms
        if not expanded:
            self.start_timer()
        self._resize()

    def close_rect(self) -> QRect:
        return QRect(CARD_WIDTH - _PAD // 2 - _CLOSE, _PAD // 2, _CLOSE, _CLOSE)

    def row_count(self) -> int:
        """一摞列出来的条数（一条通知的卡片没有行）：收起最多 ``_GROUP_ROWS``，展开全列。"""
        if not self.is_group():
            return 0
        return len(self.notices) if self.expanded else min(_GROUP_ROWS, len(self.notices))

    def more_count(self) -> int:
        """收起时没列出来的条数（「还有 N 条更早的」）；展开后全列了，是 0。"""
        return max(0, len(self.notices) - _GROUP_ROWS) if self.is_group() and not self.expanded else 0

    def row_rect(self, index: int) -> QRect:
        """第几条。收起：一行字。展开：那条消息的小卡片（按当前滚动位置，可能在视口外）。"""
        if self.expanded:
            block = self._message_blocks()[index]
            return QRect(_PAD, _MSG_TOP + block.top - self._scroll, _MSG_WIDTH, block.height)
        return QRect(_TEXT_LEFT, _HEADER_H + index * _ROW_H, _TEXT_WIDTH, _ROW_H)

    def title_text(self) -> str:
        """卡片标题那一行：这条（这一摞）的标题；一摞里标题不一样时写应用名。"""
        source = self.notice.app if self.is_group() and mixed_titles(self.notices) else self.notice.title
        return " ".join(str(source or "").split())

    def row_label(self, index: int) -> str:
        """一摞里第几条前面加粗的那截：发送人，或（标题不一样的一摞）它自己的标题。"""
        return label_and_message(self.notices[index], mixed_titles(self.notices))[0]

    def row_lines(self, index: int) -> list[str]:
        """展开后第几条消息折好行的正文（全文）。"""
        return list(self._message_blocks()[index].lines)

    def row_at(self, pos: QPoint) -> int:
        if self.expanded and not self.viewport_rect().contains(pos):
            return -1
        for index in range(self.row_count()):
            if self.row_rect(index).contains(pos):
                return index
        return -1

    # ------------------------------------------------------------ 展开后的滚动
    def viewport_rect(self) -> QRect:
        """展开后标题下面放小卡片的那一块（内容比它高就在里面滚）。"""
        return QRect(0, _MSG_TOP, CARD_WIDTH, max(0, self.height() - _MSG_TOP - _PAD))

    def scroll_max(self) -> int:
        if not self.expanded:
            return 0
        return max(0, _blocks_height(self._message_blocks()) - self.viewport_rect().height())

    def scroll_offset(self) -> int:
        return self._scroll

    def scroll_to(self, offset: int) -> None:
        offset = max(0, min(int(offset), self.scroll_max()))
        if offset != self._scroll:
            self._scroll = offset
            self._cache = None
            self._hover_row = self.row_at(self.mapFromGlobal(QCursor.pos())) if self._hovered else -1
            self.update()

    def wheelEvent(self, event) -> None:  # noqa: N802
        if not self.expanded or not self.scroll_max():
            return super().wheelEvent(event)
        pixels = event.pixelDelta().y()
        delta = -pixels if pixels else -event.angleDelta().y() * _WHEEL_STEP / 120.0
        self.scroll_to(self._scroll + round(delta))
        event.accept()
        return None

    # ------------------------------------------------------------ 计时
    def start_timer(self) -> None:
        """倒计时（剩下的时间）；``seconds`` 为 0 或展开着的一摞一直留着，不倒计时。"""
        if self._duration_ms > 0 and not self._hovered and not self._leaving and not self.expanded:
            self._timer.start(max(1, self._remaining_ms))

    def timer_active(self) -> bool:
        return self._timer.isActive()

    def set_hovered(self, hovered: bool) -> None:
        """悬停时停下倒计时（剩下的时间留着），离开后接着倒数。"""
        if hovered == self._hovered:
            return
        self._hovered = hovered
        if hovered:
            if self._timer.isActive():
                self._remaining_ms = max(1500, self._timer.remainingTime())
            self._timer.stop()
        else:
            self._tilt_pos = None
            self.start_timer()
        self.update()

    def expire_now(self) -> None:
        self.dismiss("expired")

    # ------------------------------------------------------------ 动画
    def _get_swing(self) -> float:
        return self._swing

    def _set_swing(self, value: float) -> None:
        self._swing = float(value)
        self.update()

    def _get_leave(self) -> float:
        return self._leave

    def _set_leave(self, value: float) -> None:
        self._leave = float(value)
        self.update()

    swing = Property(float, _get_swing, _set_swing)
    leave = Property(float, _get_leave, _set_leave)

    def _run(self, prop: bytes, start: float, end: float, ms: int, curve, on_done=None) -> None:
        anim = QPropertyAnimation(self, prop, self)
        anim.setDuration(ms)
        anim.setStartValue(start)
        anim.setEndValue(end)
        anim.setEasingCurve(curve)
        if on_done is not None:
            anim.finished.connect(on_done)
        anim.start(QPropertyAnimation.DeletionPolicy.DeleteWhenStopped)

    def appear_at(self, pos: QPoint) -> None:
        self.move(pos)
        self.show()
        if self._animate:
            self._run(b"swing", 0.0, 1.0, _ENTER_MS, QEasingCurve.Type.OutCubic)
        self.start_timer()

    def move_to(self, pos: QPoint) -> None:
        if pos == self.pos() and self._move_anim is None:
            return
        if self._move_anim is not None:
            self._move_anim.stop()
            self._move_anim = None
        if not self._animate or not self.isVisible():
            self.move(pos)
            return
        anim = QPropertyAnimation(self, b"pos", self)
        anim.setDuration(_MOVE_MS)
        anim.setEndValue(pos)
        anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        anim.finished.connect(lambda: setattr(self, "_move_anim", None))
        self._move_anim = anim
        anim.start(QPropertyAnimation.DeletionPolicy.DeleteWhenStopped)

    def set_corner(self, corner: str) -> None:
        self._corner = corner

    def leaving(self) -> bool:
        return bool(self._leaving)

    def park(self) -> None:
        """让出位置但不算走（更新的来了、放不下）：藏起来，剩下的时间留着，回来接着倒数。"""
        if self._timer.isActive():
            self._remaining_ms = max(1500, self._timer.remainingTime())
        self._timer.stop()
        self._hovered = False
        self._tilt_pos = None
        self.hide()

    def dismiss(self, reason: str) -> None:
        """退场：往靠近的那条屏幕边滑出、淡掉。开始时发 ``leaving_started``，走完发 ``finished``。"""
        if self._leaving:
            return
        self._leaving = reason
        self._timer.stop()
        self.leaving_started.emit(reason)
        if self._animate and self.isVisible():
            self._run(b"leave", 0.0, 1.0, _LEAVE_MS, QEasingCurve.Type.InCubic, self._finish)
        else:
            self._finish()

    def _finish(self) -> None:
        self.hide()
        self.finished.emit()

    # ------------------------------------------------------------ 鼠标
    def enterEvent(self, event) -> None:  # noqa: N802
        self.set_hovered(True)
        self._tilt_pos = self.mapFromGlobal(QCursor.pos())
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self.set_hovered(False)
        if self._hover_row >= 0:
            self._hover_row = -1
            self._cache = None
        super().leaveEvent(event)

    def _edge_sign(self) -> int:
        return 1 if self._corner.endswith("right") else -1

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._press = event.position().toPoint()
            self._drag_dx = 0
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        pos = event.position().toPoint()
        if self._press is not None:
            # 只能往屏幕边那一侧拖（反方向拖不动）
            self._drag_dx = max(0, (pos.x() - self._press.x()) * self._edge_sign()) * self._edge_sign()
        if not self._hovered:
            self.set_hovered(True)
        self._tilt_pos = pos
        row = self.row_at(pos) if self.expanded else -1
        if row != self._hover_row:
            self._hover_row = row
            self._cache = None
        self.update()
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() != Qt.MouseButton.LeftButton or self._press is None:
            return super().mouseReleaseEvent(event)
        pos = event.position().toPoint()
        moved = (pos - self._press).manhattanLength()
        self._press = None
        if abs(self._drag_dx) >= CARD_WIDTH * _SWIPE_FRACTION:
            self.dismiss("swiped")
        elif moved <= _CLICK_SLOP:
            self._drag_dx = 0
            if self.close_rect().contains(pos):
                self.dismiss("closed")
            elif not self.is_group():
                self.clicked.emit(self.notice)
            elif not self.expanded:
                self.set_expanded(True)                 # 点一摞：先展开，不跳
            elif pos.y() < _HEADER_H:
                self.set_expanded(False)                # 点标题那一块：收起
            elif (row := self.row_at(pos)) >= 0:
                self.clicked.emit(self.notices[row])
        else:
            self._drag_dx = 0          # 没划够：弹回原位
            self.update()
        return None

    # ------------------------------------------------------------ 画
    def _render(self) -> QPixmap:
        """卡片本身（不带动画变换）画进一张位图，内容不变就复用。"""
        dpr = self.devicePixelRatioF()
        if self._cache is not None and self._cache.devicePixelRatioF() == dpr:
            return self._cache
        tok = self._tokens
        pixmap = QPixmap(int(self.width() * dpr), int(self.height() * dpr))
        pixmap.setDevicePixelRatio(dpr)
        pixmap.fill(Qt.GlobalColor.transparent)
        p = QPainter(pixmap)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing
                         | QPainter.RenderHint.SmoothPixmapTransform)
        layers = _layers(len(self.notices)) if self.is_group() and not self.expanded else 0
        face_h = self.height() - layers * _LAYER
        for k in range(layers, 0, -1):            # 远的先画：一层比一层窄、往下错开
            edge = QRectF(8 * k, face_h - _LAYER + k * _LAYER, self.width() - 16 * k, _LAYER)
            p.fillRect(edge, QColor(tok["tile_hover"]))
            p.setPen(QPen(QColor(tok["field_border"]), 1))
            p.drawRect(edge.adjusted(0.5, -0.5, -0.5, -0.5))
        rect = QRectF(0, 0, self.width(), face_h)
        p.fillRect(rect, QColor(tok["tile"]))
        p.setPen(QPen(QColor(tok["field_border"]), 1))      # 无阴影：浅色桌面上靠一圈细边分开
        p.drawRect(rect.adjusted(0.5, 0.5, -0.5, -0.5))
        self._paint_tile(p, dpr)
        self._paint_header(p)
        if self.is_group() and self.expanded:
            self._paint_blocks(p)
        elif self.is_group():
            self._paint_rows(p)
        else:
            p.setFont(_font(13))
            p.setPen(QColor(tok["text"]))
            for index, line in enumerate(wrap_lines(self.notice.body, _font(13), _TEXT_WIDTH, _BODY_LINES)):
                p.drawText(QRectF(_TEXT_LEFT, _PAD + 42 + index * _ROW_H, _TEXT_WIDTH, _ROW_H),
                           Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, line)
        p.end()
        self._cache = pixmap
        return pixmap

    def _paint_tile(self, p: QPainter, dpr: float) -> None:
        """左边强调色的应用磁贴：应用图标，没有就写应用名首字。"""
        tok = self._tokens
        tile = QRectF(_PAD, _PAD, _TILE, _TILE)
        p.fillRect(tile, QColor(tok["accent"]))
        if not self._logo.isNull():
            logo = self._logo.scaled(int(_LOGO * dpr), int(_LOGO * dpr), Qt.AspectRatioMode.KeepAspectRatio,
                                     Qt.TransformationMode.SmoothTransformation)
            logo.setDevicePixelRatio(dpr)
            size = logo.deviceIndependentSize()
            p.drawPixmap(QRectF(tile.center().x() - size.width() / 2, tile.center().y() - size.height() / 2,
                                size.width(), size.height()), logo, QRectF(logo.rect()))
        else:
            p.setPen(QColor(tok["selected_text"]))
            p.setFont(_font(20, QFont.Weight.Light))
            p.drawText(tile, Qt.AlignmentFlag.AlignCenter, (self.notice.app or "?").strip()[:1].upper())

    def _paint_header(self, p: QPainter) -> None:
        """小字大写的应用名 · 时间（· 一组几条），下面一行标题（Slack：频道名）。"""
        tok, left, width = self._tokens, _TEXT_LEFT, _TEXT_WIDTH
        header = _font(11, QFont.Weight.DemiBold, 1.0)
        p.setFont(header)
        p.setPen(QColor(tok["muted"]))
        when = dt.datetime.fromtimestamp(self.notice.created).strftime("%H:%M") if self.notice.created else ""
        tail = "  ·  ".join(x for x in (when, t("notices.toast.count", n=len(self.notices))
                                        if len(self.notices) > 1 else "") if x)
        tail_w = QFontMetrics(header).horizontalAdvance(tail) + 8
        app_name = QFontMetrics(header).elidedText((self.notice.app or "").upper(), Qt.TextElideMode.ElideRight,
                                                   width - tail_w)
        p.drawText(QRectF(left, _PAD, width, 16), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                   f"{app_name}  ·  {tail}" if tail else app_name)
        title_font = _font(15, QFont.Weight.DemiBold)
        p.setFont(title_font)
        p.setPen(QColor(tok["title"]))
        title = QFontMetrics(title_font).elidedText(self.title_text(), Qt.TextElideMode.ElideRight,
                                                    width - (16 if self.is_group() else 0))
        p.drawText(QRectF(left, _PAD + 20, width, 22), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                   title)
        if self.is_group():
            pen = QPen(QColor(tok["muted"]), 1.4)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(pen)
            cx, cy, d = CARD_WIDTH - _PAD - 6, _PAD + 31, 4.0 if not self.expanded else -4.0
            p.drawLine(QPointF(cx - 5, cy - d / 2), QPointF(cx, cy + d / 2))
            p.drawLine(QPointF(cx, cy + d / 2), QPointF(cx + 5, cy - d / 2))

    def _paint_blocks(self, p: QPainter) -> None:
        """展开的一摞：每条消息一张小卡片（Metro 实色块，比卡面深一档；底下一道半透明的玻璃阴影），
        第一行发送人（加粗）+ 右边时间，下面正文全文。鼠标下那张换成淡强调色。只画视口里的。"""
        tok = self._tokens
        bold, plain, small = _font(13, QFont.Weight.DemiBold), _font(13), _font(11)
        left = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        view = self.viewport_rect()
        shadow = QColor(0, 0, 0, 70 if QColor(tok["tile"]).lightness() < 128 else 26)
        p.save()
        p.setClipRect(view)
        for index, block in enumerate(self._message_blocks()):
            rect = QRectF(self.row_rect(index))
            if rect.bottom() + _MSG_SHADOW < view.top() or rect.top() > view.bottom():
                continue
            p.fillRect(rect.translated(0, _MSG_SHADOW), shadow)
            p.fillRect(rect, QColor(tok["match" if index == self._hover_row else "page"]))
            x, y, width = rect.left() + _MSG_PAD_X, rect.top() + _MSG_PAD_Y, _MSG_TEXT_W
            p.setFont(small)
            p.setPen(QColor(tok["muted"]))
            p.drawText(QRectF(x, y, width, _MSG_HEAD_H), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                       block.when)
            if block.sender:
                room = width - QFontMetrics(small).horizontalAdvance(block.when) - 8
                p.setFont(bold)
                p.setPen(QColor(tok["title"]))
                p.drawText(QRectF(x, y, room, _MSG_HEAD_H), left,
                           QFontMetrics(bold).elidedText(block.sender, Qt.TextElideMode.ElideRight, int(room)))
                y += _MSG_HEAD_H
            p.setFont(plain)
            p.setPen(QColor(tok["text"]))
            for n, line in enumerate(block.lines):
                p.drawText(QRectF(x, y + n * _ROW_H, width, _ROW_H), left, line)
        p.restore()
        reach = self.scroll_max()
        if reach:                # 内容比视口高：右边一条细滚动条，告诉人下面还有
            total = reach + view.height()
            bar_h = max(24.0, view.height() * view.height() / total)
            bar_y = view.top() + (view.height() - bar_h) * self._scroll / reach
            p.fillRect(QRectF(CARD_WIDTH - _SCROLL_BAR_W - 3, bar_y, _SCROLL_BAR_W, bar_h), QColor(tok["muted"]))

    def _paint_rows(self, p: QPainter) -> None:
        """收起的一摞：每条一行「发送人: 消息」（发送人加粗，放不下的省略），超出的写「还有 N 条」。"""
        tok = self._tokens
        bold, plain = _font(13, QFont.Weight.DemiBold), _font(13)
        align = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        mixed = mixed_titles(self.notices)
        for index in range(self.row_count()):
            rect = QRectF(self.row_rect(index))
            sender, message = label_and_message(self.notices[index], mixed)
            x = rect.left()
            if sender:
                label = QFontMetrics(bold).elidedText(sender + ": ", Qt.TextElideMode.ElideRight,
                                                      int(rect.width() * 0.45))
                p.setFont(bold)
                p.setPen(QColor(tok["title"]))
                p.drawText(QRectF(x, rect.top(), rect.width(), rect.height()), align, label)
                x += QFontMetrics(bold).horizontalAdvance(label)
            p.setFont(plain)
            p.setPen(QColor(tok["text"]))
            text = QFontMetrics(plain).elidedText(" ".join(message.split()), Qt.TextElideMode.ElideRight,
                                                  int(rect.right() - x))
            p.drawText(QRectF(x, rect.top(), rect.right() - x, rect.height()), align, text)
        if self.more_count():
            p.setFont(_font(12))
            p.setPen(QColor(tok["muted"]))
            top = self.row_rect(self.row_count() - 1).bottom() + 1
            p.drawText(QRectF(_TEXT_LEFT, top, _TEXT_WIDTH, _ROW_H), align, t("notices.toast.more", n=self.more_count()))

    def _transform(self) -> QTransform:
        w, h = self.width(), self.height()
        transform = QTransform()
        if self._swing < 1.0:
            # 绕靠屏幕边的那条横边翻进来（WP toast 从顶上翻下来）；远端往屏幕里退，不会画出窗口
            hinge_y = h if self._corner.startswith("bottom") else 0
            angle = (1.0 - self._swing) * _ENTER_DEG * (1 if hinge_y == 0 else -1)
            transform.translate(w / 2, hinge_y)
            transform.rotate(angle, Qt.Axis.XAxis, 1024)
            transform.translate(-w / 2, -hinge_y)
        dx = self._drag_dx + self._leave * w * self._edge_sign()
        if dx:
            transform *= QTransform.fromTranslate(dx, 0)
        if (self._hovered and self._tilt_pos is not None and not self._leaving and self._swing >= 1.0
                and not self.expanded):
            transform = tilt_transform(self.rect(), self._tilt_pos, pressed=self._press is not None,
                                       degrees=_TILT) * transform
        return transform

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        opacity = min(1.0, 0.2 + self._swing) * (1.0 - self._leave)
        if self._drag_dx:
            opacity *= 1.0 - min(0.6, abs(self._drag_dx) / CARD_WIDTH)
        p.setOpacity(max(0.0, opacity))
        p.setTransform(self._transform())
        p.drawPixmap(0, 0, self._render())
        if self._hovered and not self._leaving:
            p.setOpacity(1.0)
            p.setPen(QPen(QColor(self._tokens["muted"]), 1.4))
            box = QRectF(self.close_rect()).adjusted(7, 7, -7, -7)
            p.drawLine(box.topLeft(), box.bottomRight())
            p.drawLine(box.topRight(), box.bottomLeft())
        p.end()


# ---------------------------------------------------------------- 叠放
class ToastStack(QObject):
    """管一摞卡片：摆位、排队、补位、换角换屏。

    ``activated(notice)`` 用户点了某条（调用方负责跳回原应用）；``dismissed(notice, reason)``
    一张走了（一组的话是最新那条）：``activated`` / ``closed`` / ``swiped`` / ``expired`` / ``cleared``。
    """

    activated = Signal(object)
    dismissed = Signal(object, str)

    def __init__(self, *, animate: bool = True, parent: QObject | None = None, topmost=None) -> None:
        super().__init__(parent)
        self._animate = animate
        self._topmost = raise_topmost if topmost is None else topmost     # (card) -> bool
        self._watch = QTimer(self)
        self._watch.setInterval(_TOPMOST_EVERY_MS)
        self._watch.timeout.connect(self._assert_topmost)
        self._settings = normalize(None)
        self._entries: list[_Entry] = []            # 在场的 + 排队的，最新的在前
        self._seen: set = set()
        self._screen = None
        self._clearing = False

    # ------------------------------------------------------------ 设置
    @property
    def settings(self) -> dict:
        return dict(self._settings)

    def apply_settings(self, raw: dict) -> None:
        self._settings = normalize({**self._settings, **(raw or {})})
        self._screen = None
        for entry in self._entries:
            if entry.card is not None:
                entry.card.set_corner(self._settings["corner"])
        self._reflow()

    def target_screen(self):
        if self._screen is None:
            choice = self._settings["screen"]
            cursor = QGuiApplication.screenAt(QCursor.pos()) if choice == SCREEN_CURSOR else None
            self._screen = resolve_screen(choice, QGuiApplication.screens(),
                                          primary=QGuiApplication.primaryScreen(), cursor=cursor)
        return self._screen

    # ------------------------------------------------------------ 数据
    def visible_cards(self) -> list[ToastCard]:
        return [e.card for e in self._entries if e.card is not None and e.card.isVisible()]

    def queued_count(self) -> int:
        return sum(1 for e in self._entries if e.card is None or not e.card.isVisible())

    def push(self, notice, logo: bytes = b"") -> bool:
        """弹一条；同一 ``uid`` 只弹一次。返回是否收下。最新的总是马上弹出来，放不下的是最旧的。

        和在场（或排队）的某张同一来源（``source_key``）：并进那张，那张挪到最前。
        """
        uid = getattr(notice, "uid", id(notice))
        if uid in self._seen:
            return False
        self._seen.add(uid)
        if not self._entries:
            self._screen = None          # 「光标所在的屏」按一摞开始时算
        key = nc.source_key(notice, self._settings["stack"]) if isinstance(notice, nc.Notice) else ""
        entry = next((e for e in self._entries if key and e.key == key), None)
        if entry is None:
            entry = _Entry(key, notice, logo)
        else:
            self._entries.remove(entry)
            entry.notices = [notice] + entry.notices[:_MAX_GROUP - 1]
            entry.logo = logo or entry.logo
            if entry.card is not None:
                entry.card.set_notices(entry.notices)
        self._entries.insert(0, entry)
        for dropped in self._entries[_MAX_PENDING:]:
            if dropped.card is not None:          # 弹过、被挤下去藏着的：窗口一起删
                dropped.card.deleteLater()
        del self._entries[_MAX_PENDING:]
        self._reflow()
        return True

    def clear(self) -> None:
        self._clearing = True
        try:
            for entry in list(self._entries):
                if entry.card is not None:
                    entry.card.dismiss("cleared")
            self._entries.clear()
        finally:
            self._clearing = False

    # ------------------------------------------------------------ 摆
    def _make_card(self, entry: "_Entry") -> ToastCard:
        s = self._settings
        card = ToastCard(entry.notices, logo=entry.logo, corner=s["corner"], theme=s["theme"],
                         seconds=s["seconds"], animate=self._animate, max_height=self._height_limit())
        card.clicked.connect(lambda notice, c=card: self._on_clicked(c, notice))
        card.leaving_started.connect(lambda reason, c=card: self._on_leaving(c, reason))
        card.resized.connect(self._reflow)
        card.finished.connect(card.deleteLater)
        return card

    def _height_limit(self) -> int | None:
        """一张卡最高多高：屏幕可用区上下各让出 ``MARGIN``（展开的一摞到这就不再长，改成在里面滚）。"""
        screen = self.target_screen()
        return None if screen is None else screen.availableGeometry().height() - 2 * MARGIN

    def _reflow(self) -> None:
        """前面放得下的（且不超过 ``max_visible``）摆到位，后面的藏起来等位置。"""
        screen = self.target_screen()
        if screen is None:
            return
        limit = self._height_limit()
        for entry in self._entries:
            if entry.card is not None:
                entry.card.set_max_height(limit)
        head = self._entries[:self._settings["max_visible"]]
        positions = stack_positions(screen.availableGeometry(), self._settings["corner"], CARD_WIDTH,
                                    [e.card.height() if e.card is not None else card_height(e.notices) for e in head])
        for entry, pos in zip(head, positions):
            if entry.card is None:
                entry.card = self._make_card(entry)
            if entry.card.isVisible():
                entry.card.move_to(pos)
            else:
                entry.card.appear_at(pos)
        for entry in self._entries[len(positions):]:
            if entry.card is not None and entry.card.isVisible():
                entry.card.park()
        self._assert_topmost()
        if not self._watch.isActive() and self.visible_cards():
            self._watch.start()

    def _assert_topmost(self) -> None:
        """在场的卡按老 → 新重新插回 topmost 带最上（最新的最后插、在最上）；没卡片了看门狗就停。"""
        cards = [e.card for e in self._entries if e.card is not None and e.card.isVisible() and not e.card.leaving()]
        if not cards:
            self._watch.stop()
            return
        for card in reversed(cards):
            self._topmost(card)

    def _on_clicked(self, card: ToastCard, notice) -> None:
        """点了某一条：交给调用方跳过去。一摞里的只拿掉那一条，其余留着；单条的卡片收走。"""
        if card.leaving():
            return
        self.activated.emit(notice)
        entry = next((e for e in self._entries if e.card is card), None)
        if entry is not None and len(entry.notices) > 1:
            entry.notices = [n for n in entry.notices if n is not notice]
            card.set_notices(entry.notices)
            return
        card.dismiss("activated")

    def _on_leaving(self, card: ToastCard, reason: str) -> None:
        self._entries = [e for e in self._entries if e.card is not card]
        self.dismissed.emit(card.notice, reason)
        if not self._clearing:
            self._reflow()


class _Entry:
    """一张卡片的内容：来源键（空 = 不归组）、这一组的通知（最新的在前）、应用图标、卡片（排队时没有）。"""

    __slots__ = ("key", "notices", "logo", "card")

    def __init__(self, key: str, notice, logo: bytes) -> None:
        self.key = key
        self.notices = [notice]
        self.logo = logo
        self.card: ToastCard | None = None
