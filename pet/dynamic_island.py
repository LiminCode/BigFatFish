# -*- coding: utf-8 -*-
"""独立灵动岛胶囊窗口。

- 常驻顶层小窗，可显示图标、名称、信息槽、状态区（Claude Code 会话计数 + API 连接图标：
  绿 = 对话 API 可用，红 = 不可用）；
- 支持拖拽、四边停靠半隐藏（收成细条、鼠标靠近滑出）、位置持久化；
- 单击胶囊按 ``click_action`` 展开卡片（余额/最近消息/快捷按钮）或切换肥鱼显隐；
  肥鱼隐藏时也一样（卡片上的「显示肥鱼」是恢复入口）；
- 信息槽二选一：当前时间，或今日用量（Claude Code 今天用掉的 token，见 claude_usage）；
- 事件动效（``event_effects``）：AI 回复/余额刷新时位移弹跳 +
  表面轻压 + 短暂呼吸，静止时完全无定时器开销；
- ``bump()`` 供碰撞系统调用：被撞时表面压扁回弹（史莱姆果冻形变只作用于
  胶囊外形，文字图标保持锐利）+ 按撞击方向轻微踢动；
- 外观：黑/白/玻璃质感自绘 + 背景不透明度 + 主题色（五级）。
"""
from __future__ import annotations

import logging
import math
import sys
import time

from PySide6.QtCore import (
    QEvent, QPoint, QPointF, QRect, QRectF, QSize, Qt, QTimer, Signal,
)
from PySide6.QtGui import (
    QColor, QFont, QFontMetrics, QGuiApplication, QLinearGradient, QPainter, QPainterPath,
    QPen, QPixmap, QRegion, QTextLayout, QTextOption,
)
from PySide6.QtWidgets import (
    QApplication, QHBoxLayout, QLabel, QPushButton, QToolTip, QVBoxLayout, QWidget,
)

from . import catalog, island_glyphs
from .i18n import t

logger = logging.getLogger(__name__)

_CAPSULE_HEIGHT = 44
_CAPSULE_INSET = 6  # 胶囊绘制内缩：给果冻形变/悬停放大/踢动留出窗口内余量
_EDGE_MARGIN = 16
_DOCK_THRESHOLD = 40
# 工作区某一边比物理屏边向内缩进超过这么多像素，就当这一边被任务栏 /
# 系统面板占住（Windows 任务栏 ≥ 40、macOS 菜单栏 24、MyDockFinder ≥ 30）；
# 1~2px 的误差不算，免得自动隐藏任务栏的保留带夺走一条边
_PANEL_MIN_INSET = 8
_STRIP_THICKNESS = 16
_STRIP_SIDE = 64  # 左右停靠时竖条的长度
_CARD_WIDTH = 340
_CARD_HEIGHT = 148
_CARD_MARGIN_X = 16          # 卡片内容的左右内边距
_CARD_HEADLINE_LINES = 2     # 标题行最多折几行
_CARD_DETAIL_LINES = 3       # 详情行最多折几行（再多就省略，悬停看全文）
_CARD_MESSAGE_LINES = 2      # 最近消息最多折几行
_CARD_AUTO_COLLAPSE_MS = 15_000
_CARD_FIT_MIN_ROWS = 2       # 卡片放不下时「消息记录」最少还露几行（多出的在框里滚动）
_CARD_SCREEN_MARGIN = 16     # 展开的卡片离工作区上下边至少留这么多
_DOCK_BACK_MS = 800
_BREATHE_AFTER_EVENT_S = 5.0

# 弹簧参数：位移踢动（kick）、受击倾斜（tilt）、果冻形变（squish）
_KICK_STIFFNESS = 210.0
_KICK_DAMPING = 17.0
_SCALE_STIFFNESS = 170.0
_SCALE_DAMPING = 15.0
_TILT_STIFFNESS = 120.0
_TILT_DAMPING = 10.0
_TILT_MAX_DEG = 3.5
_SCALE_MIN = 0.97
_SCALE_MAX = 1.03
# 史莱姆形变：只作用于胶囊外形（背景/描边/阴影），文字图标绝不参与变换——
# 形变的是"表面"，内容保持锐利（1.0=休息态，<1 压扁，弹簧回摆产生果冻抖动）
_SQUISH_STIFFNESS = 150.0
_SQUISH_DAMPING = 8.5
_SQUISH_MIN = 0.85
_SQUISH_MAX = 1.12
# 受击速度上限：单次最强撞击（bump 的 strength 封顶 3.0）注入 -3.45 / ±39，
# 就是这两个上界的来源。连撞叠加不得越过它——越过只是把弹簧顶在形变钳位
# （_SQUISH_MIN）与 ±_TILT_MAX_DEG 倾斜钳位上反复过冲：形状不再变化（像素零
# 变化），_animating() 却长期为真，半透明顶层窗每 16ms 空转整窗重绘（实测连撞
# 60 次 _squish_v 累到 -207、同向连打 _tilt_v 累到 109，均无界）。
_SQUISH_V_MAX = 3.5
_TILT_V_MAX = 40.0
# bump 动效的动画时间上限（s）：从最后一次撞击起算，到点强制收尾归零。连撞把
# 弹簧顶在钳位上时"阈值判据"可能长期为真，上限是收敛的硬保证（按动画时间累计，
# 不是墙钟——停表期间的墙钟不计入）。
_BUMP_ANIM_MAX_S = 0.9
_ANIM_TICK_MS = 16  # ~60fps，仅动画活跃时运行，静止零开销

_DOCK_EDGES = ("none", "top", "bottom", "left", "right")

# 主题色预设（设置页可换）：图标底圈 / 事件闪光 / 停靠描边共用
_ACCENT_PRESETS = {
    "blue": "#40b8ff",
    "green": "#30a46c",
    "purple": "#9b7bff",
    "pink": "#ff7ab8",
    "orange": "#ffa94d",
}
_DEFAULT_ACCENT = "blue"

# 图标模式："auto"=鱼本体头像位图（默认）；"img:<路径>"=用户自定义图片；
# 其他字符串=文字/emoji 图标（用户主动选择，愿意付 emoji 字体栈的一次性税）。
_ICON_AUTO = "auto"
_ICON_IMG_PREFIX = "img:"
_ICON_PIXMAP_PX = 22  # 头像画进 26px 底圈内的尺寸
_ICON_STRIP_PX = 16  # 左右停靠细条里的头像尺寸

# 状态区：API 连接图标（自绘「链接」，不走 emoji 字体栈）+ 会话计数
_LINK_ICON_W = 18
_LINK_ICON_H = 10
# 「工作简报」按钮：连接图标右边的一个小文档图标（见 set_briefing_state）
_BRIEF_ICON_W = 13
_BRIEF_ICON_H = 15
_BRIEF_GAP = 10
_BRIEF_UNREAD_COLOR = QColor("#3b8fe8")
_BRIEF_TOOLTIPS = {"idle": "island.briefing.idle", "unread": "island.briefing.unread"}   # i18n 键
# 「个人助理」按钮：简报图标右边的一个小人形（见 set_personal_state）；有没看过的个人简报时换成紫色并带圆点
_PERSON_ICON_W = 13
_PERSON_ICON_H = 15
_PERSON_UNREAD_COLOR = QColor("#9b6ef3")
_PERSON_TOOLTIPS = {"idle": "island.personal.idle", "unread": "island.personal.unread"}
# 「消息记录」按钮：简报图标右边的一个小铃铛（见 set_message_count）；有新的时换成琥珀色并带角标
_BELL_ICON_W = 14
_BELL_ICON_H = 15
_BELL_UNREAD_COLOR = QColor("#e8a33b")
# 打开浏览器页的两个按钮：会话看板、配置全景（见 set_page_buttons），排在最右边。（名字, 记号名, 悬停说明的 i18n 键），
# 叫法与右键菜单里那两项相同；记号名是没有图标字体时的退路（平时画的见 island_glyphs）
_PAGE_ICON_PX = 16
_PAGE_BUTTONS = (("board", "multi_select", "menu.action.session_board"),
                 ("panorama", "globe", "menu.registry.config_panorama"))
_PAGE_GLYPHS = {key: glyph for key, glyph, _text in _PAGE_BUTTONS}
# Metro 样式（style="metro"）：方角平条，每个图标一块方磁贴，磁贴之间留缝；悬停的那块朝光标倾斜
_METRO_BLOCK = 28        # 磁贴边长（胶囊条高 32，上下各留 2）
_METRO_GAP = 3           # 相邻两块磁贴之间的缝
_METRO_TEXT_GAP = 8      # 磁贴与文字、文字与文字之间
_METRO_PAD = 2           # 条的左右内边距
# 磁贴倾斜：设置页大磁贴的 ±4° / 900px 视距放到 28px 的小块上不到 1px，看不出来；小块要更大的角度、更近的视点
_METRO_TILT_DEG = (24.0, 34.0)       # 悬停, 按下（为 28px 方块调的；更大的磁贴按长边等比缩小，见 metro_tilt_params）
_METRO_TILT_DISTANCE = 80.0
#: 用量分账号时账号键 → 标志名（island_glyphs.ACCOUNT_MARKS：Windows 蓝色四格窗 / Ubuntu 橙色标志）
_ACCOUNT_GLYPHS = {"windows": "windows", "wsl": "ubuntu"}
_ACCOUNT_ICON_PX = 16
_ACCOUNT_ICON_GAP = 4        # 标志与数字之间
_ACCOUNT_SEG_GAP = 10        # 两个账号之间
_TOPMOST_WATCH_MS = 2000     # 置顶看门狗周期（与通知卡片同一口径）
#: Metro 的玻璃阴影：条底下几层半透明黑（外扩 px, 下移 px, 不透明度），最远伸到窗口的内缩余量（6px）为止；
#: 磁贴四周一圈更紧的（外扩 px, 不透明度），不超过磁贴与条边的 2px 间距
_METRO_BAR_SHADOW = ((1, 1, 64), (2, 2, 36), (4, 2, 16))
_METRO_BLOCK_SHADOW = ((1, 48), (2, 24))


def metro_tilt_params(rect, degrees: tuple[float, float] = _METRO_TILT_DEG,
                      distance: float = _METRO_TILT_DISTANCE, base: int = _METRO_BLOCK) -> tuple[tuple[float, float], float]:
    """这块磁贴该用的倾斜角与透视视点：角度按长边 / 方块边长反比缩小、视点等比拉远。

    同一组角度在 28px 方块上是「轻轻一压」，在 150px 的用量磁贴上边缘会抬起十几像素、整块乱晃
    （2026-11-05 用户反馈）。按长边反比缩角，边缘的位移就与方块相当；视点随之拉远，透视收敛
    的程度也和方块一样。方块本身（长边 ≤ 基准）原样返回。
    """
    longest = max(rect.width(), rect.height(), base)
    scale = longest / float(base)
    return (degrees[0] / scale, degrees[1] / scale), distance * scale
_PLACEHOLDER_KEYS = {"island.balance.placeholder": "余额 --", "island.tier.placeholder": "余额峰谷 --",
                     "island.usage.placeholder": "--"}


def _all_placeholder_texts(key: str) -> set[str]:
    """这个占位键在各语言里的写法（判断「现在显示的还是占位值」用）。"""
    from . import i18n

    return {i18n.table(code).get(key, "") for code in i18n.LANGUAGES} - {""}
_API_STATUS_COLORS = {
    "ok": QColor(80, 220, 120),        # 对话 API 可用
    "bad": QColor(229, 72, 77),        # Key 无效 / 没权限 / 端点不通
    "unknown": QColor(130, 140, 155),  # 还没查过，或此版本没有 AI 对话
}
# 会话计数的字色：工作中绿、等待中橙（最需要人管）、待回复蓝，其余用次文字色
_SESSION_COUNT_COLORS = {"working": "#30a46c", "waiting": "#dc8a24", "review": "#3b8fe8"}


def spring_step(
    value: float, velocity: float, target: float, dt: float,
    stiffness: float = _KICK_STIFFNESS, damping: float = _KICK_DAMPING,
) -> tuple[float, float]:
    """阻尼弹簧积分一步（半隐式欧拉），返回新的 (value, velocity)。

    dt 由调用方按真实帧间隔传入（钳到 50ms 防切后台后爆炸）。
    """
    dt = max(0.0, min(float(dt), 0.05))
    accel = (target - value) * stiffness - velocity * damping
    velocity += accel * dt
    value += velocity * dt
    return value, velocity


def ease_out_cubic(t: float) -> float:
    t = max(0.0, min(1.0, float(t)))
    return 1.0 - (1.0 - t) ** 3


def dockable_edges(available: QRect, screen_rect: QRect | None,
                   min_inset: int = _PANEL_MIN_INSET) -> frozenset[str]:
    """可停靠的边：工作区边与物理屏边重合的那几边。

    任务栏 / 系统面板把工作区从某一边顶进来，那条工作区边就不是屏幕边缘——
    岛收成细条贴在任务栏上沿没有意义，用户要的是把岛**放在任务栏上面**。
    ``screen_rect`` 为 None（拿不到物理屏几何）时四边都算，保持旧行为。
    """
    if screen_rect is None:
        return frozenset(_DOCK_EDGES[1:])
    insets = {
        "top": available.top() - screen_rect.top(),
        "bottom": screen_rect.bottom() - available.bottom(),
        "left": available.left() - screen_rect.left(),
        "right": screen_rect.right() - available.right(),
    }
    return frozenset(edge for edge, inset in insets.items() if inset < min_inset)


def dock_edge_for(
    rect: QRect, available: QRect, threshold: int = _DOCK_THRESHOLD,
    edges: frozenset[str] | None = None,
) -> str:
    """按窗口矩形到屏幕可用区四边的距离判定停靠边，都不近则 "none"。

    四边等权、取最近者——顶部被系统栏/MyDockFinder 占用时用户可靠左右下。
    ``edges`` 限定参与判定的边（``dockable_edges`` 的结果）：被任务栏占住
    的边不参与，岛贴着它松手就按"不停靠"落位。None = 四边都参与。
    """
    distances = {
        "top": abs(rect.top() - available.top()),
        "bottom": abs(available.bottom() - rect.bottom()),
        "left": abs(rect.left() - available.left()),
        "right": abs(available.right() - rect.right()),
    }
    if edges is not None:
        distances = {edge: d for edge, d in distances.items() if edge in edges}
    if not distances:
        return "none"
    edge, distance = min(distances.items(), key=lambda item: item[1])
    return edge if distance <= threshold else "none"


def strip_rect_for(rect: QRect, edge: str, available: QRect) -> QRect:
    """停靠后的细条矩形：上下停靠压扁高度，左右停靠收成短竖条。

    左右竖条按参考矩形的真实几何中心（top + height//2）纵向居中，不用
    QRect::center()——它对偶数尺寸向下取整差 1px，与滑出方向（_target_rect
    的整数居中公式）不对称，滑出/收回每循环细条累计上漂 1px。
    """
    if edge in ("top", "bottom"):
        y = available.top() if edge == "top" else available.bottom() - _STRIP_THICKNESS + 1
        return QRect(rect.left(), y, rect.width(), _STRIP_THICKNESS)
    if edge in ("left", "right"):
        x = available.left() if edge == "left" else available.right() - _STRIP_THICKNESS + 1
        length = min(_STRIP_SIDE, available.height())
        center_y = rect.top() + rect.height() // 2
        y = max(available.top(), min(center_y - length // 2,
                                     available.bottom() - length + 1))
        return QRect(x, y, _STRIP_THICKNESS, length)
    return QRect(rect)


def wrap_elided(text: str, font: QFont, width: int, max_lines: int) -> list[str]:
    """把文本按宽度折成至多 ``max_lines`` 行，每一行都不超过 ``width``；
    还放不下的部分在最后一行用省略号收尾。

    QLabel 自带的换行只在词边界断（一长串英文 / 路径照样溢出），也不会省略，
    所以逐行排版后把结果交给它原样显示。
    """
    width = max(1, int(width))
    option = QTextOption()
    option.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
    segments: list[str] = []
    for paragraph in str(text or "").split("\n"):
        layout = QTextLayout(paragraph, font)
        layout.setTextOption(option)
        layout.beginLayout()
        while True:
            line = layout.createLine()
            if not line.isValid():
                break
            line.setLineWidth(width)
            segment = paragraph[line.textStart():line.textStart() + line.textLength()]
            if segment.strip():
                segments.append(segment)
        layout.endLayout()
        if segments:
            segments[-1] += " "      # 段落之间：省略时接成一行要留个空
    max_lines = max(1, int(max_lines))
    if len(segments) > max_lines:
        tail = "".join(segments[max_lines - 1:]).strip()
        segments[max_lines - 1:] = [QFontMetrics(font).elidedText(tail, Qt.TextElideMode.ElideRight, width)]
    return [segment.strip() for segment in segments]


def _clamp_into(rect: QRect, bounds: QRect) -> QRect:
    """把矩形整块挪进 bounds（比 bounds 大时贴 bounds 的左上）。"""
    x = max(bounds.left(), min(rect.x(), bounds.right() - rect.width() + 1))
    y = max(bounds.top(), min(rect.y(), bounds.bottom() - rect.height() + 1))
    return QRect(QPoint(x, y), rect.size())


def _cfg_dict(config) -> dict:
    value = config.get("dynamic_island", {})
    return value if isinstance(value, dict) else {}


def _native_reassert_topmost(window) -> bool:
    """Windows：把窗口原生重插到 topmost 带最上（不激活/不移动/不改大小）。

    非 Windows 一律返回 ``False``，调用方回退 Qt ``raise_()``——macOS 的
    NSWindow level 与 Windows 的 topmost 带不是一回事，"重申后是否真的最上"
    在 macOS 上**未验证**（Linux 同理）。
    """
    if sys.platform != "win32":
        return False
    try:
        from .platform_win import _set_windows_topmost

        return bool(_set_windows_topmost(int(window.winId()), True))
    except Exception:
        logger.debug("灵动岛原生置顶重申失败", exc_info=True)
        return False


def _native_topmost_hold_off() -> bool:
    """看门狗该不该歇着（真全屏 / 系统外壳的面在前台）；非 Windows 恒 False。"""
    if sys.platform != "win32":
        return False
    try:
        from .platform_win import topmost_hold_off

        return bool(topmost_hold_off())
    except Exception:
        return False


class DynamicIsland(QWidget):
    """胶囊形态的独立灵动岛窗口。"""

    clicked = Signal()  # click_action == "toggle_pet" 时的单击（旧行为）
    toggle_pet_requested = Signal()
    open_chat_requested = Signal()
    open_settings_requested = Signal()
    card_expanded = Signal()  # 卡片展开（AppShell 借此静默刷新余额）
    briefing_requested = Signal()  # 点了胶囊最右边的「工作简报」按钮
    personal_requested = Signal()  # 点了「个人助理」按钮（简报图标右边的小人形）
    usage_dashboard_requested = Signal()  # 点了信息槽里的「今日用量」数字（近 7 天仪表盘）
    connections_requested = Signal()  # 点了连接图标：列出全部模型服务和各自的连接状态
    session_board_requested = Signal()  # 点了「会话看板」图标
    panorama_requested = Signal()  # 点了「配置全景」图标
    # 「消息记录」：点了胶囊上的铃铛（卡片已展开并把消息框打开）/ 点了一条 / 右键菜单选了一项 / 折叠或展开了
    messages_requested = Signal()
    message_activated = Signal(object)
    message_action = Signal(str, object)
    message_toggled = Signal(bool)

    def __init__(self, config, parent=None):
        super().__init__(parent)
        self.config = config
        self._cfg = _cfg_dict(config)
        self.setObjectName("dynamic-island")
        flags = (
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setWindowFlags(flags)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        if hasattr(Qt.WidgetAttribute, "WA_MacAlwaysShowToolWindow"):
            self.setAttribute(Qt.WidgetAttribute.WA_MacAlwaysShowToolWindow, True)

        self._drag_offset: QPoint | None = None
        self._dragging = False
        self._press_global: QPoint | None = None
        self._balance_tier_text = t("island.tier.placeholder")
        self._balance_text = t("island.balance.placeholder")
        self._pet_visible = True
        self._agent_active = False
        self._api_state = "unknown"
        self._api_detail = ""
        self._briefing_state = "hidden"   # hidden 不画 / idle / unread 有一份没看过的
        self._personal_state = "hidden"   # 同上，「个人助理」
        self._page_buttons: tuple[str, ...] = ()   # 此刻显示哪几个开页图标（_PAGE_BUTTONS 的名字，按那张表的顺序）
        self._message_count: int | None = None   # None 不画铃铛；0 安静；>0 有这么多条新的
        # 信息槽「今日用量」：文案与悬停说明由 claude_usage_monitor 喂进来
        self._usage_text = t("island.usage.placeholder")
        self._usage_detail = ""
        self._usage_segments: tuple[tuple[str, str, str], ...] = ()   # 分账号：(账号键, 短名, 数字)
        self._glyph_pixmaps: dict[tuple, QPixmap] = {}
        self._session_counts: list[tuple[str, str]] = []
        self._last_message = ""
        # 几何变化回调（果冻墙碰撞体挂这里跟踪拖拽/停靠滑动）：AppShell 注入。
        self.on_geometry_changed = None
        # 肥鱼聚合可见性回调（碰撞体据此挂起/恢复）：AppShell 注入。
        self.on_pet_visibility_changed = None

        # ---- 模式与动效状态（静止时全部为稳态，_anim_timer 不运行）----
        self._mode = "normal"  # normal / docked / expanded
        self._hover_peek = False  # 停靠状态下鼠标靠近的临时滑出
        # 展开卡片前胶囊的左上角：收起回到这里（卡片放不下被 _clamp_rect 顶走的位置不算数）
        self._rest_anchor: QPoint | None = None
        # 卡片开在胶囊上方（岛靠屏幕下半部分时）：胶囊画在窗口底部、_card_box 放在上面。
        # 只在 expand_card 决定；收起动画期间仍按它画，动画完才回到「胶囊在顶」
        self._card_above = False
        # 展开 / 收起的「揭示式」动画：窗口一次到位（两头矩形的并集），逐帧只改画面上露出的那块
        # （_reveal_rect，全局坐标）和卡片容器的遮罩。层叠窗逐帧改顶边会先按旧位图显示一帧，
        # 胶囊看着上下跳（2026-11-07 用户反馈「向上展开时位置不稳定」）
        self._geo_reveal = False
        self._reveal_rect: QRect | None = None
        # 位移弹跳（px）：事件下压回弹 / 受击定向踢动，绘制时整数化保持文字锐利
        self._kick_x = 0.0
        self._kick_y = 0.0
        self._kick_vx = 0.0
        self._kick_vy = 0.0
        self._tilt = 0.0
        self._tilt_v = 0.0
        # 果冻形变（史莱姆表面浮动）：只调制胶囊外形，不碰文字
        self._squish = 1.0
        self._squish_v = 0.0
        self._scale = 1.0  # 只做 ±3% 微缩放辅助（大缩放会糊文字，已弃用）
        self._scale_v = 0.0
        self._breathe_until = 0.0
        self._hover_scale_target = 1.0
        # bump 动效剩余动画时间（s）：每次撞击重置（见 _BUMP_ANIM_MAX_S）
        self._bump_anim_left = 0.0
        # 图标位图状态（icon="auto"/"img:<路径>" 时用；emoji 模式不碰）
        self._icon_provider = None  # 头像取图回调，AppShell 注入
        self._icon_pixmap_cache: QPixmap | None = None
        self._icon_img_failed = False  # img: 加载失败也记住，免每帧重试磁盘 IO
        self._icon_pixmap_token = 0  # 头像换代计数：内容层缓存按它判失效
        # 内容层位图缓存（paintEvent 的文字绘制是实测大头，见 _content_cache）
        self._content_pixmap: QPixmap | None = None
        self._content_cache_key: tuple | None = None
        # Metro：鼠标停在哪块磁贴上（倾斜它）、光标在哪、是不是按着
        self._metro_hover: str | None = None
        self._metro_hover_pos: QPoint | None = None
        self._metro_pressed = False
        self.setMouseTracking(True)     # 不按键也收移动事件（Metro 磁贴悬停倾斜；别的样式直接忽略）
        self._geo_from: QRect | None = None
        self._geo_to: QRect | None = None
        self._geo_t = 0.0

        self._anim_timer = QTimer(self)
        self._anim_timer.setInterval(_ANIM_TICK_MS)
        self._anim_timer.timeout.connect(self._on_anim_tick)
        self._anim_last = 0.0

        self._dock_back_timer = QTimer(self)
        self._dock_back_timer.setSingleShot(True)
        self._dock_back_timer.setInterval(_DOCK_BACK_MS)
        self._dock_back_timer.timeout.connect(self._dock_back)

        self._card_collapse_timer = QTimer(self)
        self._card_collapse_timer.setSingleShot(True)
        self._card_collapse_timer.setInterval(_CARD_AUTO_COLLAPSE_MS)
        self._card_collapse_timer.timeout.connect(self.collapse_card)

        self._build_card()

        self._info_timer = QTimer(self)
        self._info_timer.setInterval(30_000)
        self._info_timer.timeout.connect(self._refresh)
        self._info_timer.start()

        # 置顶看门狗（见 _watch_topmost）：可见期间每 2 s 看一眼有没有被别的窗盖住，盖住才重插。
        # 探测与「该不该歇着」都可注入（测试用假 z 序）。
        self._topmost_watch = QTimer(self)
        self._topmost_watch.setInterval(_TOPMOST_WATCH_MS)
        self._topmost_watch.timeout.connect(self._watch_topmost)
        self._occlusion_probe = self._native_occluder
        self._shell_in_front = _native_topmost_hold_off
        self._last_occluder = ""

        # 置顶保活接线（见 reassert_topmost）：本进程窗口被激活 = 某个 topmost
        # 窗（聊天窗/设置窗/岛气泡/托盘菜单 popup）刚插到岛上面，这是零轮询里
        # 最精确的时机信号；Qt < 6.5 无 focusWindowChanged 时由
        # applicationStateChanged(Active) 覆盖"本进程回到前台"那一半。
        app = QApplication.instance()
        if app is not None:
            focus_changed = getattr(app, "focusWindowChanged", None)
            if focus_changed is not None:
                focus_changed.connect(self._on_own_window_focused)
            app.applicationStateChanged.connect(self._on_application_state_changed)

        self._apply_position()

    # ------------------------------------------------------------ 模式/配置
    @property
    def mode(self) -> str:
        return self._mode

    @property
    def dock_edge(self) -> str:
        # 「靠边半隐藏」总开关关着时，存储的停靠边视为无——停靠判定/细条
        # 绘制/碰撞跳过等所有读取处统一走"不停靠"，不留死状态（开关再开
        # 时存储的边恢复生效）
        if not self._edge_dock_enabled():
            return "none"
        return str(self._cfg.get("dock_edge") or "none")

    def _click_action(self) -> str:
        return str(self._cfg.get("click_action") or "expand")

    def _event_effects_enabled(self) -> bool:
        return bool(self._cfg.get("event_effects", True))

    def _edge_dock_enabled(self) -> bool:
        return bool(self._cfg.get("edge_dock", True))

    @staticmethod
    def _dockable_edges(screen) -> frozenset[str]:
        """当前屏上可停靠的边（任务栏 / 系统面板占住的那一侧除外）。"""
        if screen is None:
            return dockable_edges(QRect(), None)
        return dockable_edges(screen.availableGeometry(), screen.geometry())

    def _opacity(self) -> float:
        """背景不透明度倍率（0.4~1.0），设置页可调；非法值回退 1.0。"""
        try:
            value = float(self._cfg.get("opacity", 1.0))
        except (TypeError, ValueError):
            return 1.0
        return max(0.4, min(1.0, value))

    def _accent_color(self) -> QColor:
        key = str(self._cfg.get("accent") or _DEFAULT_ACCENT)
        return QColor(_ACCENT_PRESETS.get(key, _ACCENT_PRESETS[_DEFAULT_ACCENT]))

    # ------------------------------------------------------------ 对外
    def reassert_topmost(self) -> bool:
        """把岛重新插到 topmost 带最上（置顶保活入口）。

        为什么需要：岛带 ``WindowStaysOnTopHint``（Windows = ``WS_EX_TOPMOST``）
        但 ``WindowDoesNotAcceptFocus``（= ``WS_EX_NOACTIVATE``）**从不被激活**，
        而 Windows 的 topmost 带内先后由"谁最近被激活/显示"决定——任何被激活的
        topmost 窗（本进程聊天窗/设置窗/岛对话气泡，或第三方置顶工具）都会盖在
        岛上面；Windows 又不提供"你被盖住了"的通知，岛不主动重申就永远回不来
        （Qt 也只在 flags 变化时写一次 ``WS_EX_TOPMOST``，``show()`` 对已可见的
        窗口是 no-op，所以"设置里保存一次"并不会把它顶回去）。

        触发点全部事件驱动或复用既有通道，不新增定时器/线程：
        ``showEvent``、本进程窗口被激活（前台/焦点信号）、单击岛、
        既有信息刷新心跳（``_refresh``：30s 心跳 + 余额/配置刷新各一次）。
        隐藏态直接返回 False——可见与否由用户决定，隐藏即静默。
        """
        if not self.isVisible():
            return False
        if QApplication.activePopupWidget() is not None:
            # 本进程有 Popup 开着（岛上列表的右键菜单）：它本来就在岛上面（Qt 给 Popup 加
            # WS_EX_TOPMOST），这时重申只会把岛插回菜单之上、把菜单挡住（2026-10-20 用户截图 +
            # 实机探针：弹菜单让应用变前台、焦点落到 Popup，两条路各重申一次）。
            return False
        if any(widget.isVisible() and widget.property("coversIsland") for widget in QApplication.topLevelWidgets()):
            # 本进程有说好了要盖在岛上的窗口（近 7 天仪表盘：岛离屏幕顶边太近时贴顶盖住岛）。
            # 它被激活时这里不能把岛顶回去，否则岛挡在磁贴中间（2026-10-24 实机截图）
            return False
        if _native_reassert_topmost(self):
            return True
        # 非 Windows（macOS / Linux **未验证**）：Qt 层 raise_() 兜底
        self.raise_()
        return True

    def _on_own_window_focused(self, window) -> None:
        """本进程有窗口被激活 → 把岛顶回去（``focusWindowChanged``）。

        只接本进程侧的信号：``focusWindowChanged`` 只报告本进程的窗口，
        焦点落到别的应用时它带 ``None``（Qt 语义：焦点移出本应用）——那种情况
        属于"外部应用抢到前台"，不重申（见 ``_on_application_state_changed``）。
        """
        if window is None:
            return
        if window.type() == Qt.WindowType.Popup:
            # 本进程弹出的菜单（岛上「最近的对话」/「消息记录」的右键菜单）：它本来就在岛上面
            # （Qt 给 Popup 加 WS_EX_TOPMOST），这时重申只会把岛插回菜单之上、把菜单挡住
            # （2026-10-20 用户截图 + 实机探针）。它不是「别的 topmost 窗盖住了岛」。
            return
        self.reassert_topmost()

    def _on_application_state_changed(self, state) -> None:
        """本进程成为前台（Active）才重申；失去前台不动作。

        外部应用抢到前台（开始菜单、全屏游戏、第三方置顶工具）时重申会让岛
        反过来盖住系统级置顶面，与 legacy「全屏应用会暂时盖住肥鱼」同口径。
        """
        if state == Qt.ApplicationState.ApplicationActive:
            self.reassert_topmost()

    def _native_occluder(self) -> tuple[bool, str]:
        """Windows：z 序里有没有别的可见窗口压在岛上面 → (是否, 那个窗口的类名)；非 Windows 恒 (False, "")。"""
        if sys.platform != "win32":
            return False, ""
        try:
            from .platform_win import occluder_above

            klass = occluder_above(int(self.winId()))
        except Exception:
            logger.debug("灵动岛遮挡探测失败", exc_info=True)
            return False, ""
        return bool(klass), klass

    def _watch_topmost(self) -> None:
        """看门狗：只在真被别的窗盖住时重申置顶。

        事件驱动的重申（见 reassert_topmost）只认得本进程的激活；第三方 topmost 窗（最大化的 Electron
        被 Windows 当成全屏、置顶工具、别的应用的提示浮层）盖上来时没有任何事件，岛最迟要等 30 s 心跳。
        这里每 2 s 看一眼 z 序：没人压着就什么都不做（不碰 SetWindowPos，不和别人抢）；真全屏、
        或系统外壳的面（开始菜单 / 任务栏弹出层）在前台时也歇着。
        """
        if not self.isVisible():
            return
        if self._shell_in_front():
            return
        covered, klass = self._occlusion_probe()
        if not covered:
            self._last_occluder = ""
            return
        if self.reassert_topmost() and klass != self._last_occluder:
            self._last_occluder = klass
            logger.info("灵动岛被 %s 盖住，重新置顶", klass or "?")

    def set_icon_provider(self, fn) -> None:
        """注入"鱼本体头像"取图回调（AppShell 提供：取首个肥鱼窗的当前帧图标）。

        回调返回 QPixmap 或 None（帧尚未就绪，岛侧下次重建内容层时重试）。
        注入即作废已缓存头像/内容层：换形象后要立刻取到新头像。
        """
        self._icon_provider = fn if callable(fn) else None
        self._clear_icon_cache()
        self.update()

    def set_balance_info(self, tier_text: str, balance_text: str) -> None:
        self._balance_tier_text = str(tier_text or t("island.tier.placeholder"))
        self._balance_text = str(balance_text or t("island.balance.placeholder"))
        self._sync_card_labels()
        self._refresh()

    def set_pet_visible(self, visible: bool) -> None:
        self._pet_visible = bool(visible)
        callback = self.on_pet_visibility_changed
        if callable(callback):
            try:
                callback(bool(visible))
            except Exception:
                pass
        self._sync_card_labels()
        self.update()

    def set_api_status(self, state: str, detail: str = "") -> None:
        """对话 API 的体检结论（``api_key_monitor``）：ok 绿色连通 / bad 红色断开 /
        unknown 灰色。``detail`` 是悬停提示——红了得说得出为什么。"""
        state = state if state in _API_STATUS_COLORS else "unknown"
        self._api_detail = str(detail or "")
        self._sync_tooltip()
        if state != self._api_state:
            self._api_state = state
            self.update()

    def set_briefing_state(self, state: str) -> None:
        """「工作简报」按钮：``hidden`` 不显示（没有这个功能时）/ ``idle`` / ``unread``
        （有一份还没看过的：换成蓝色并带一个小圆点）。画在连接图标右边，自己占一格。"""
        state = state if state in _BRIEF_TOOLTIPS else "hidden"
        if state != self._briefing_state:
            self._briefing_state = state
            self._sync_card_labels()    # 胶囊宽度变了：卡片文字按新宽度重排
            self._refresh()

    def briefing_tooltip(self) -> str:
        key = _BRIEF_TOOLTIPS.get(self._briefing_state)
        return t(key) if key else ""

    def set_personal_state(self, state: str) -> None:
        """「个人助理」按钮：``hidden`` / ``idle`` / ``unread``（有一份没看过的个人简报：紫色加圆点）。排在简报图标右边。"""
        state = state if state in _PERSON_TOOLTIPS else "hidden"
        if state != self._personal_state:
            self._personal_state = state
            self._sync_card_labels()
            self._refresh()

    def personal_tooltip(self) -> str:
        key = _PERSON_TOOLTIPS.get(self._personal_state)
        return t(key) if key else ""

    def set_message_count(self, count: int | None) -> None:
        """「消息记录」铃铛：``None`` 不显示（没接消息记录——旧 PetWindow 拓扑）；``0`` 安静；``>0`` 有这么多条新的
        （换成琥珀色并带角标）。画在简报图标右边（简报不显示时顶上它的位置）。"""
        count = None if count is None else max(0, int(count))
        if count != self._message_count:
            self._message_count = count
            self._sync_card_labels()
            self._refresh()

    def message_tooltip(self) -> str:
        if self._message_count is None:
            return ""
        if self._message_count > 0:
            return t("island.messages.unread", n=self._message_count)
        return t("island.messages.idle")

    def set_page_buttons(self, *, board: bool, panorama: bool) -> None:
        """「会话看板」「配置全景」两个开页图标各显不显示（没接看板的拓扑只有全景）。排在铃铛右边，没有未读态。"""
        wanted = {"board": board, "panorama": panorama}
        shown = tuple(key for key, _glyph, _text in _PAGE_BUTTONS if wanted[key])
        if shown != self._page_buttons:
            self._page_buttons = shown
            self._sync_card_labels()
            self._refresh()

    def _toolbar_buttons(self) -> list[tuple[str, int]]:
        """状态区右边那排小按钮此刻有哪些，从左到右：[(名字, 图标宽)]。胶囊宽度、图标位置、可点区、
        Metro 磁贴都从这一份来——加一个按钮只改这里和画它的地方。"""
        buttons = []
        if self._briefing_state != "hidden":
            buttons.append(("briefing", _BRIEF_ICON_W))
        if self._personal_state != "hidden":
            buttons.append(("personal", _PERSON_ICON_W))
        if self._message_count is not None:
            buttons.append(("bell", _BELL_ICON_W))
        return buttons + [(key, _PAGE_ICON_PX) for key in self._page_buttons]

    def _toolbar_left(self) -> float:
        """状态区右边那排小按钮的起点。排法与 ``_content_cache`` 逐项一致。"""
        icon, name, info, status = self._visible_parts()
        fm = self.fontMetrics()
        x = _CAPSULE_INSET + 13.0
        if icon:
            x += 26 + 8
        if name:
            x += fm.horizontalAdvance(self._character_name()) + 8
        if info:
            x += fm.horizontalAdvance(self._info_text()) + 8
        if status:
            for _tone, text in self._session_counts:
                x += fm.horizontalAdvance(text) + 8
            x += _LINK_ICON_W + _BRIEF_GAP
        return x

    def _toolbar_icon_left(self, wanted: str) -> float | None:
        """那排按钮里某一个的图标左边界；不显示返回 None。"""
        x = self._toolbar_left()
        for key, icon_w in self._toolbar_buttons():
            if key == wanted:
                return x
            x += icon_w + _BRIEF_GAP
        return None

    @staticmethod
    def _button_rect(left: float | None, icon_w: int, width: float) -> QRectF | None:
        """按钮的可点区域：图标左右各延半个间距（相邻两个按钮正好不重叠），整条胶囊高度。"""
        if left is None:
            return None
        right = min(width, left + icon_w + _BRIEF_GAP / 2)
        return QRectF(left - _BRIEF_GAP / 2, 0, right - (left - _BRIEF_GAP / 2), _CAPSULE_HEIGHT)

    def _toolbar_button_rect(self, key: str) -> QRectF | None:
        """按钮的可点区域（比图标大一圈，整条胶囊高度）；不显示返回 None。"""
        if self._metro():
            return self._metro_hit_rect(key)
        return self._button_rect(self._toolbar_icon_left(key), dict(self._toolbar_buttons()).get(key, 0), float(self.width()))

    def briefing_button_rect(self) -> QRectF | None:
        return self._toolbar_button_rect("briefing")

    def personal_button_rect(self) -> QRectF | None:
        return self._toolbar_button_rect("personal")

    def message_button_rect(self) -> QRectF | None:
        return self._toolbar_button_rect("bell")

    def page_button_rect(self, key: str) -> QRectF | None:
        """``board`` / ``panorama`` 图标的可点区域。"""
        return self._toolbar_button_rect(key)

    def _button_hit(self, rect: QRectF | None, pos) -> bool:
        if self._mode == "docked" and not self._hover_peek:
            return False  # 停靠成细条时胶囊没画出来
        return rect is not None and rect.contains(self._capsule_point(pos))

    def _briefing_hit(self, pos) -> bool:
        return self._button_hit(self.briefing_button_rect(), pos)

    def _message_hit(self, pos) -> bool:
        return self._button_hit(self.message_button_rect(), pos)

    def _personal_hit(self, pos) -> bool:
        return self._button_hit(self.personal_button_rect(), pos)

    def _page_hit(self, pos) -> str | None:
        """这一点落在哪个开页图标上。"""
        return next((key for key in self._page_buttons if self._button_hit(self.page_button_rect(key), pos)), None)

    def link_rect(self) -> QRectF | None:
        """连接图标的可点区域（左右各延半个间距，整条胶囊高度）；不显示状态时返回 None。"""
        if self._metro():
            return self._metro_hit_rect("link")
        if not self._visible_parts()[3]:
            return None
        left = self._toolbar_left() - _BRIEF_GAP - _LINK_ICON_W   # 排法与 _content_cache 一致
        return self._button_rect(left, _LINK_ICON_W, float(self.width()))

    def _link_hit(self, pos) -> bool:
        return self._button_hit(self.link_rect(), pos)

    # ------------------------------------------------------------ Metro 样式
    def _metro(self) -> bool:
        return str(self._cfg.get("style") or "") == "metro"

    def _metro_tokens(self) -> dict:
        """Metro 的颜色：设置页同一套令牌，白天 / 黑夜跟「外观」里的主题（system / light / dark）。"""
        from .settings_theme_qss import METRO_TOKENS
        from .settings_widgets import _system_dark

        theme = str((self.config.get("context_menu_appearance") or {}).get("theme") or "system")
        dark = theme == "dark" or (theme != "light" and _system_dark())
        return METRO_TOKENS["dark" if dark else "light"]

    def _metro_layout(self) -> tuple[list[tuple[str, str, QRectF]], int]:
        """Metro 胶囊从左到右摆什么：[(名字, "block" 或 "text", 矩形)], 总宽。

        磁贴与磁贴之间留 ``_METRO_GAP`` 的缝，挨着文字的留 ``_METRO_TEXT_GAP``。只在 Metro 下用；
        别的样式仍按 ``_capsule_width`` / ``_toolbar_left`` 原来的排法。
        """
        icon, name, info, status = self._visible_parts()
        fm = self.fontMetrics()
        items: list[tuple[str, str, QRectF]] = []
        block_y = (_CAPSULE_HEIGHT - _METRO_BLOCK) / 2.0
        x = float(_CAPSULE_INSET + _METRO_PAD)

        def place(key: str, kind: str, width: float) -> None:
            nonlocal x
            if items:
                x += _METRO_GAP if kind == "block" and items[-1][1] == "block" else _METRO_TEXT_GAP
            rect = QRectF(x, block_y, width, _METRO_BLOCK) if kind == "block" else QRectF(x, 0, width, _CAPSULE_HEIGHT)
            items.append((key, kind, rect))
            x += width

        if icon:
            place("icon", "block", _METRO_BLOCK)
        if name:
            place("name", "text", fm.horizontalAdvance(self._character_name()))
        if info:
            text_w = fm.horizontalAdvance(self._info_text())
            if self._info_mode() == "usage_today":
                place("usage", "block", self._usage_block_width())
            else:
                place("time", "text", text_w)
        if status:
            for index, (_tone, text) in enumerate(self._session_counts):
                place(f"count{index}", "text", fm.horizontalAdvance(text))
            place("link", "block", _METRO_BLOCK)
        for key, _icon_w in self._toolbar_buttons():
            place(key, "block", _METRO_BLOCK)
        width = round(x) + _METRO_PAD + _CAPSULE_INSET
        return items, max(120, width)

    def metro_blocks(self) -> dict[str, QRectF]:
        """Metro 下每块磁贴的矩形（窗口坐标）；别的样式返回空。"""
        if not self._metro():
            return {}
        return {key: rect for key, kind, rect in self._metro_layout()[0] if kind == "block"}

    def _metro_hit_rect(self, key: str) -> QRectF | None:
        """磁贴的可点区：左右各延半道缝（相邻两块正好不重叠），整条胶囊高度。"""
        rect = self.metro_blocks().get(key)
        if rect is None:
            return None
        return QRectF(rect.left() - _METRO_GAP / 2, 0, rect.width() + _METRO_GAP, _CAPSULE_HEIGHT)

    def metro_hover(self) -> str | None:
        """鼠标正停在哪块磁贴上（Metro 以外恒为 None）。"""
        return self._metro_hover

    def metro_tilt(self, key: str):
        """这块磁贴现在的倾斜变换：鼠标下的那块朝光标倾斜（按下更明显），别的是恒等变换。"""
        from PySide6.QtGui import QTransform

        from .settings_widgets import tilt_transform

        rect = self.metro_blocks().get(key)
        if rect is None or key != self._metro_hover or self._metro_hover_pos is None:
            return QTransform()
        degrees, distance = metro_tilt_params(rect.toAlignedRect())
        return tilt_transform(rect.toAlignedRect(), self._metro_hover_pos, pressed=self._metro_pressed,
                              degrees=degrees, distance=distance)

    def _metro_block_at(self, pos) -> str | None:
        if self._mode == "docked" and not self._hover_peek:
            return None
        point = self._capsule_point(pos)
        for key, rect in self.metro_blocks().items():
            if rect.contains(point):
                return key
        return None

    def _card_is_above(self) -> bool:
        """胶囊此刻画在窗口底部吗：卡片开在上方，且卡片还开着或收起动画还没走完。"""
        return self._card_above and (self._mode == "expanded" or self._geo_to is not None)

    def _capsule_top(self) -> int:
        """胶囊那 44px 在窗口里的纵向起点：卡片在上方时是窗口底部，否则 0。"""
        panel = self._panel_rect()
        return max(0, panel.bottom() - _CAPSULE_HEIGHT + 1) if self._card_is_above() else panel.top()

    def _panel_rect(self) -> QRect:
        """此刻画出来的那块（窗口坐标）：揭示动画中是虚拟矩形的纵向范围（横向用整窗——胶囊内容按
        整窗宽排好，不随中途宽度变），否则整窗。卡片底板、胶囊位置、卡片遮罩都按它。"""
        if self._reveal_rect is not None:
            return QRect(0, self._reveal_rect.top() - self.y(), self.width(), self._reveal_rect.height())
        return self.rect()

    def _sync_reveal_mask(self) -> None:
        """揭示动画中只露出虚拟矩形盖住的那部分卡片内容（子控件不受父窗 paintEvent 裁剪，用遮罩）。"""
        panel = self._panel_rect()
        top = panel.top() if self._card_is_above() else panel.top() + _CAPSULE_HEIGHT
        visible = QRect(0, top - self._card_box.y(), self.width(), max(0, panel.height() - _CAPSULE_HEIGHT))
        if visible.height() <= 0:
            visible = QRect(0, -2, 1, 1)        # 空区域在 Qt 里等于「不遮」，用窗外 1px 表示「全遮」
        self._card_box.setMask(QRegion(visible))

    def _clear_geo_anim(self) -> None:
        self._geo_from = None
        self._geo_to = None
        self._geo_reveal = False
        if self._reveal_rect is not None:
            self._reveal_rect = None
            self._card_box.clearMask()

    def _capsule_point(self, pos) -> QPointF:
        """窗口坐标 → 胶囊坐标（按钮矩形 / 磁贴矩形都按胶囊在顶算）。"""
        return QPointF(pos) - QPointF(0, self._capsule_top())

    def _set_metro_hover(self, key: str | None, pos: QPoint | None) -> None:
        if key is None:
            pos = None
        if (key, pos) != (self._metro_hover, self._metro_hover_pos):
            self._metro_hover, self._metro_hover_pos = key, pos
            if key is None:
                self._metro_pressed = False
            self.update()

    def usage_segment_glyphs(self) -> list[tuple[str, str]]:
        """Metro 用量磁贴里按账号画的几段：[(记号名, 数字)]；记号名空 = 画「短名 数字」文字。

        非 Metro（别的样式没有磁贴可画记号）或没有分段（一个账号就是一个数）时为空列表，照旧画整段文字。
        """
        if not self._metro() or not self._usage_segments:
            return []
        return [(_ACCOUNT_GLYPHS[key], tokens) if key in _ACCOUNT_GLYPHS else ("", f"{label} {tokens}")
                for key, label, tokens in self._usage_segments]

    def _usage_block_width(self) -> float:
        """用量磁贴的宽：整段文字 + 16，或分账号时「记号 + 数字」各段之和。"""
        fm = self.fontMetrics()
        glyphs = self.usage_segment_glyphs()
        if not glyphs:
            return max(_METRO_BLOCK, fm.horizontalAdvance(self._info_text()) + 16)
        width = sum((_ACCOUNT_ICON_PX + _ACCOUNT_ICON_GAP if glyph else 0) + fm.horizontalAdvance(text)
                    for glyph, text in glyphs)
        return width + _ACCOUNT_SEG_GAP * (len(glyphs) - 1) + 16

    def _account_mark(self, name: str) -> QPixmap:
        """账号标志（Windows / Ubuntu）的位图，自带颜色，按 (名字, 缩放) 缓存。"""
        dpr = float(self.devicePixelRatioF() or 1.0)
        key = ("account", name, dpr)
        if key not in self._glyph_pixmaps:
            self._glyph_pixmaps[key] = island_glyphs.ACCOUNT_MARKS[name](_ACCOUNT_ICON_PX, dpr)
        return self._glyph_pixmaps[key]

    def _glyph_pixmap(self, glyph: str, ink: QColor, size: int) -> QPixmap:
        """手绘记号的位图（没有图标字体时开页图标用它），按 (记号, 颜色, 尺寸, 缩放) 缓存。"""
        from .context_menus.icons import vector_widget_icon

        dpr = float(self.devicePixelRatioF() or 1.0)
        key = (glyph, ink.name(), size, dpr)
        pm = self._glyph_pixmaps.get(key)
        if pm is None:
            icon = vector_widget_icon(self, glyph, size, ink.name())
            pm = icon.pixmap(QSize(size, size), dpr)
            self._glyph_pixmaps[key] = pm
        return pm

    def _paint_usage_segments(self, painter: QPainter, rect: QRectF, ink: QColor) -> None:
        """分账号的用量：居中排「记号 数字   记号 数字」。"""
        fm = painter.fontMetrics()
        glyphs = self.usage_segment_glyphs()
        x = rect.center().x() - (self._usage_block_width() - 16) / 2.0
        cy = rect.center().y()
        painter.setPen(ink)
        for index, (glyph, text) in enumerate(glyphs):
            if index:
                x += _ACCOUNT_SEG_GAP
            if glyph:
                dpr = float(self.devicePixelRatioF() or 1.0)     # 对齐到设备像素，四格窗的边才利落
                painter.drawPixmap(QPointF(round(x * dpr) / dpr, round((cy - _ACCOUNT_ICON_PX / 2.0) * dpr) / dpr),
                                   self._account_mark(glyph))
                x += _ACCOUNT_ICON_PX + _ACCOUNT_ICON_GAP
            width = fm.horizontalAdvance(text)
            painter.drawText(QRectF(x, rect.top(), width + 2, rect.height()),
                             Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, text)
            x += width

    def usage_rect(self) -> QRectF | None:
        """信息槽「今日用量」数字的可点区域（左右各延 4px，整条胶囊高度）；信息槽不显示用量时返回 None。"""
        if self._metro():
            return self._metro_hit_rect("usage")
        icon, name, info, _status = self._visible_parts()
        if not info or self._info_mode() != "usage_today":
            return None
        fm = self.fontMetrics()
        x = _CAPSULE_INSET + 13.0                          # 排法与 _content_cache 逐项一致
        if icon:
            x += 26 + 8
        if name:
            x += fm.horizontalAdvance(self._character_name()) + 8
        return QRectF(x - 4, 0, fm.horizontalAdvance(self._info_text()) + 8, _CAPSULE_HEIGHT)

    def _usage_hit(self, pos) -> bool:
        return self._button_hit(self.usage_rect(), pos)

    def event(self, event) -> bool:  # noqa: N802
        # 悬停在简报 / 个人助理 / 消息记录 / 看板 / 全景按钮上时说出它是什么；别处仍是整条胶囊的那条提示（API 体检结论）
        if event.type() == QEvent.Type.ToolTip:
            if self._briefing_hit(event.pos()):
                QToolTip.showText(event.globalPos(), self.briefing_tooltip(), self)
                return True
            if self._personal_hit(event.pos()):
                QToolTip.showText(event.globalPos(), self.personal_tooltip(), self)
                return True
            if self._message_hit(event.pos()):
                QToolTip.showText(event.globalPos(), self.message_tooltip(), self)
                return True
            page = self._page_hit(event.pos())
            if page is not None:
                text = t(next(text_key for key, _glyph, text_key in _PAGE_BUTTONS if key == page))
                QToolTip.showText(event.globalPos(), text, self)
                return True
            if self._link_hit(event.pos()):
                text = "\n".join(line for line in (self._api_detail, t("island.connections.hint")) if line)
                QToolTip.showText(event.globalPos(), text, self)
                return True
        return super().event(event)

    def set_usage_info(self, text: str, detail: str = "", segments=None) -> None:
        """信息槽用量的文案（「2.38M」/「Win 2.38M · WSL 1.10M」）、悬停说明（各类 token 的明细）与
        分账号的分段 ``[(账号键, 短名, 数字), ...]``（Metro 下按账号画记号；一个账号时为空）。"""
        text = str(text or t("island.usage.placeholder"))
        segments = tuple((str(key), str(label), str(tokens)) for key, label, tokens in (segments or ()))
        changed = (text, segments) != (self._usage_text, self._usage_segments)
        self._usage_text, self._usage_detail, self._usage_segments = text, str(detail or ""), segments
        self._sync_tooltip()
        if changed and self._info_mode() == "usage_today":
            self._refresh()

    def _sync_tooltip(self) -> None:
        """悬停提示：API 体检结论；信息槽显示用量时再加一行用量明细。"""
        lines = [self._api_detail]
        if self._info_mode() == "usage_today":
            lines += [self._usage_detail, t("island.usage.dashboard_hint")]
        self.setToolTip("\n".join(line for line in lines if line))

    def set_session_counts(self, counts) -> None:
        """Claude Code 会话计数（``[(阶段, "2 工作中"), ...]``），画在连接图标左边；
        空 = 不显示、不占宽度。"""
        counts = [(str(tone), str(text)) for tone, text in (counts or []) if str(text)]
        if counts != self._session_counts:
            self._session_counts = counts
            self._sync_card_labels()    # 胶囊宽度变了：卡片文字按新宽度重排
            self._refresh()

    def set_agent_active(self, active: bool) -> None:
        """dsh/agent 工作状态：上升沿弹一下提示开工（谁在忙看会话计数）。"""
        active = bool(active)
        rising = active and not self._agent_active
        self._agent_active = active
        if rising:
            self._bounce(impulse=3.0)
        self.update()

    def set_last_message(self, text: str) -> None:
        """记录最近一条 AI 消息（展开卡片里显示摘要）。"""
        self._last_message = str(text or "").strip()
        self._sync_card_labels()

    def notify_event(self, kind: str = "generic") -> None:
        """事件动效入口：reply / balance / generic。尊重 event_effects 开关。"""
        if not self._event_effects_enabled():
            return
        impulse = {"reply": 5.0, "balance": 3.5}.get(kind, 3.0)
        self._bounce(impulse=impulse)
        if kind == "reply":
            self._breathe_until = time.monotonic() + _BREATHE_AFTER_EVENT_S
            self._ensure_anim_timer()

    def bump(self, strength: float = 1.0, dir_x: float = 0.0, dir_y: float = 0.0) -> None:
        """被肥鱼撞到（果冻墙→水波感）：撞击点荡开涟漪 + 轻微定向踢动。

        dir_x/dir_y 为岛被顶着的方向（单位向量，由碰撞侧从对方 dv 取反得到）；
        位移与形变只作用于绘制层，窗口几何不动（岛的位置永远由用户拖拽决定）。
        """
        if not self._event_effects_enabled():
            return
        strength = max(0.2, min(float(strength), 3.0))
        # 史莱姆受击：表面压扁（弹簧回摆出果冻抖动）+ 轻微定向踢动/倾斜。
        # 踢动速度钳制：窗口只有 44px 高，多鱼同撞叠加时位移超窗会被裁掉
        squish_v = self._squish_v - 1.15 * strength
        self._squish_v = max(-_SQUISH_V_MAX, min(_SQUISH_V_MAX, squish_v))
        self._kick_vx = max(-150.0, min(150.0, self._kick_vx + float(dir_x) * 110.0 * strength))
        self._kick_vy = max(-150.0, min(150.0, self._kick_vy + float(dir_y) * 110.0 * strength))
        tilt_v = self._tilt_v + 13.0 * strength * (1 if dir_x >= 0 else -1)
        self._tilt_v = max(-_TILT_V_MAX, min(_TILT_V_MAX, tilt_v))
        # 单次撞击动效的动画时间上限从这一击重新起算（连撞 = 每击各有一段动画，
        # 但最后一击之后最多再跑 _BUMP_ANIM_MAX_S）
        self._bump_anim_left = _BUMP_ANIM_MAX_S
        self._ensure_anim_timer()

    def refresh_from_config(self) -> None:
        old_edge = self.dock_edge
        old_icon = self._icon_spec()
        self._cfg = _cfg_dict(self.config)
        self._relabel_placeholders()
        self._sync_tooltip()             # 信息槽换了内容：提示里要不要带用量跟着变
        self._sync_card_labels()
        # 头像必须跟着刷新作废：provider 取的是**当前形象**的帧，而角色热切换
        # 只调 refresh_from_config（不动 island 配置），不换缓存就一直挂旧头像
        if self._icon_image_mode() or self._icon_spec() != old_icon:
            self._clear_icon_cache()
        if self.dock_edge != old_edge:
            self._apply_position()
        # 「靠边半隐藏」被关闭时已停靠的岛要复位回正常形态——否则一直是
        # 16px 细条贴边（碰撞结算也随停靠跳过而长期失效）
        if not self._edge_dock_enabled() and self._mode == "docked":
            self._mode = "normal"
            self._hover_peek = False
            self._apply_fixed_size()
            self._apply_position()
        self._refresh()

    def _relabel_placeholders(self) -> None:
        """语言换了：还是占位值的几处（余额 -- / 今日 --）按新语言重写；有真实数据的不动。"""
        placeholders = {t_zh: key for key, t_zh in _PLACEHOLDER_KEYS.items()}
        for attr, key in (("_balance_text", "island.balance.placeholder"),
                          ("_balance_tier_text", "island.tier.placeholder"),
                          ("_usage_text", "island.usage.placeholder")):
            if placeholders.get(getattr(self, attr)) == key or getattr(self, attr) in _all_placeholder_texts(key):
                setattr(self, attr, t(key))

    def _refresh(self) -> None:
        """内容变化后立即重算尺寸、夹回屏幕并重绘。"""
        # 复用既有刷新通道重申置顶（30s 信息心跳 + 余额/配置刷新各一次）：系统
        # 事件（explorer 重启/DPI 变更/休眠唤醒，QTBUG-30359）或别的 topmost 窗
        # 抢走带顶后，最迟一个周期内自行回到最上——不为此新增定时器
        self.reassert_topmost()
        if self._mode == "docked" and not self._hover_peek:
            self.update()
            return
        self._update_size()
        self._clamp_to_screen()
        self.update()

    # ------------------------------------------------------------ 卡片
    def _build_card(self) -> None:
        """展开卡片：标题行 + 详情行（会话汇总或余额/峰谷）+ 最近消息 + 三个快捷按钮。默认隐藏。"""
        self._card_box = QWidget(self)
        self._card_box.setObjectName("dynamic-island-card")
        # 卡片底板由窗口 paintEvent 统一绘制（圆角连续），控件容器自身透明
        self._card_box.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self._card_box.setStyleSheet("background: transparent;")
        layout = QVBoxLayout(self._card_box)
        layout.setContentsMargins(_CARD_MARGIN_X, 6, _CARD_MARGIN_X, 12)
        layout.setSpacing(4)
        self._card_balance_label = QLabel(self._card_box)
        self._card_tier_label = QLabel(self._card_box)
        self._card_message_label = QLabel(self._card_box)
        # 三行文字都是外来内容（会话标题 / 余额文案 / AI 回复）：按纯文本原样显示
        # （带尖括号不当富文本），折行由 wrap_elided 排好（见 _sync_card_labels）
        for label in (self._card_balance_label, self._card_tier_label,
                      self._card_message_label):
            label.setTextFormat(Qt.TextFormat.PlainText)
        for label in (self._card_balance_label, self._card_tier_label,
                      self._card_message_label):
            layout.addWidget(label)
        # 「消息记录」：没接消息记录（旧 PetWindow 拓扑）时整个不出现（见 set_messages）
        from .island_message_panel import MessagePanel

        self._message_panel = MessagePanel(self._card_box)
        self._message_panel.hide()
        self._message_panel.toggled.connect(self._on_message_toggled)
        self._message_panel.activated.connect(self.message_activated)
        self._message_panel.action_requested.connect(self.message_action)
        layout.addWidget(self._message_panel)
        layout.addSpacing(2)
        button_row = QHBoxLayout()
        button_row.setSpacing(8)
        self._card_toggle_btn = QPushButton(t("island.card.toggle"), self._card_box)
        self._card_chat_btn = QPushButton(t("island.card.chat"), self._card_box)
        self._card_settings_btn = QPushButton(t("island.card.settings"), self._card_box)
        self._card_toggle_btn.clicked.connect(self._on_card_toggle)
        self._card_chat_btn.clicked.connect(self._on_card_chat)
        self._card_settings_btn.clicked.connect(self._on_card_settings)
        for btn in (self._card_toggle_btn, self._card_chat_btn,
                    self._card_settings_btn):
            button_row.addWidget(btn)
        layout.addLayout(button_row)
        self._card_box.hide()
        self._sync_card_labels()

    def _sync_card_labels(self) -> None:
        if not hasattr(self, "_card_box"):
            return
        _bg, primary, secondary = self._style_palette()
        primary_hex = primary.name() if isinstance(primary, QColor) else "#e5eaf5"
        menu_appearance = dict(self.config.get("context_menu_appearance") or {})   # 字号 / 密度跟右键菜单
        secondary_hex = secondary.name() if isinstance(secondary, QColor) else "#a0aabe"
        accent_hex = self._accent_color().name()
        self._card_balance_label.setStyleSheet(
            f"color: {primary_hex}; font-weight: bold; font-size: 14px;")
        self._card_tier_label.setStyleSheet(f"color: {secondary_hex}; font-size: 11px;")
        self._card_message_label.setStyleSheet(f"color: {secondary_hex}; font-size: 11px;")
        # 按钮：圆角 8px、描边跟随主题色、悬停加亮；不用系统默认灰按钮
        button_style = (
            f"QPushButton {{ color: {primary_hex}; background: transparent;"
            f" border: 1px solid {accent_hex}; border-radius: 8px;"
            f" padding: 4px 10px; font-size: 12px; }}"
            f"QPushButton:hover {{ background: {accent_hex}; color: #ffffff; }}"
            f"QPushButton:pressed {{ background: {secondary_hex}; }}"
        )
        if self._metro():
            # Metro：方角、2px 描边、粗体；悬停浅底，按下反色（和设置页按钮同一口径）
            tokens = self._metro_tokens()
            button_style = (
                f"QPushButton {{ color: {tokens['text']}; background: transparent;"
                f" border: 2px solid {tokens['outline']}; border-radius: 0;"
                f" padding: 3px 10px; font-size: 12px; font-weight: 600; }}"
                f"QPushButton:hover {{ background: {tokens['tile_hover']}; }}"
                f"QPushButton:pressed {{ background: {tokens['outline']}; color: {tokens['page']}; }}"
            )
        for btn in (self._card_toggle_btn, self._card_chat_btn,
                    self._card_settings_btn):
            btn.setStyleSheet(button_style)
        # 标题行 / 详情行：放不下就折行（卡片随之长高，见 _card_height），绝不让文字
        # 从卡片右边溢出；折到上限还放不下才省略，全文挂在悬停提示上
        self._message_panel.set_look(primary=primary_hex, secondary=secondary_hex, accent=accent_hex, menu_appearance=menu_appearance,
                                    width=self._card_width() - 2 * _CARD_MARGIN_X)
        self._message_panel.retranslate()      # 语言可能刚换过；没换时只是重填一遍文字
        text_width = self._card_width() - 2 * _CARD_MARGIN_X - 2
        for label, text, max_lines in (
                (self._card_balance_label, self._balance_text, _CARD_HEADLINE_LINES),
                (self._card_tier_label, self._balance_tier_text, _CARD_DETAIL_LINES),
                (self._card_message_label, self._last_message or t("island.ui.no_recent_messages"), _CARD_MESSAGE_LINES)):
            label.ensurePolished()      # 字号来自样式表：排版前要先落到 font() 上
            lines = wrap_elided(text, label.font(), text_width, max_lines)
            label.setText("\n".join(lines))
            if label is not self._card_message_label:   # 最近消息在聊天窗里看全文，不挂提示
                label.setToolTip(text if lines and lines[-1].endswith("…") else "")
        self._card_toggle_btn.setText(t("island.card.hide_pet") if self._pet_visible else t("island.card.show_pet"))
        self._card_chat_btn.setText(t("island.card.chat"))          # 语言可能刚换过
        self._card_settings_btn.setText(t("island.card.settings"))

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if hasattr(self, "_card_box"):
            self._card_box.setGeometry(
                0, 0 if self._card_is_above() else _CAPSULE_HEIGHT, self.width(),
                max(0, self.height() - _CAPSULE_HEIGHT))

    def _on_card_toggle(self) -> None:
        self.toggle_pet_requested.emit()
        self.collapse_card()

    def _on_card_chat(self) -> None:
        self.open_chat_requested.emit()
        self.collapse_card()

    def _on_card_settings(self) -> None:
        self.open_settings_requested.emit()
        self.collapse_card()

    def expand_card(self) -> None:
        """展开卡片（单击胶囊的默认行为）。停靠状态先滑出再展开。"""
        if self._mode == "expanded":
            self.collapse_card()
            return
        self._dock_back_timer.stop()
        # 记住胶囊现在的位置：卡片比屏幕剩余高度高时 _clamp_rect 会把整块窗口顶到屏幕
        # 顶边（实机卡片高 1182、屏高 1280，几乎在哪展开都会被顶走），收起要回到这里，
        # 不能留在卡片被推到的地方（2026-11-06 用户报「岛不见了」）。停靠态展开的收回
        # 细条，由 _target_rect 的停靠分支自己算，不记。
        self._rest_anchor = QPoint(self.pos()) if self._mode == "normal" else None
        self._mode = "expanded"
        self._hover_peek = False
        # 单击展开时鼠标多半已在岛内（enterEvent 已把悬停放大目标置 1.02），
        # 展开态禁用整窗缩放，目标拉回 1.0（见 paintEvent 截边说明）
        self._hover_scale_target = 1.0
        self._card_box.show()
        self._sync_card_labels()
        self._fit_card_to_screen()
        self._card_above = self._prefers_card_above()
        self._animate_to(self._target_rect(), reveal=self.dock_edge == "none")
        self._sync_collapse_timer()
        self.card_expanded.emit()

    # ------------------------------------------------------------ 消息记录
    def set_messages(self, rows, *, is_open: bool | None = None, visible: bool = True) -> None:
        """卡片里的「消息记录」折叠框：``rows`` 见 ``island_message_panel``；``visible=False``
        （没接消息记录）整个不出现。"""
        panel = self._message_panel
        panel.set_rows(rows)
        if is_open is not None:
            panel.set_open(is_open)
        panel.setVisible(bool(visible))
        self._sync_collapse_timer()
        self._refresh()

    def show_message_status(self, text: str) -> None:
        self._message_panel.show_status(text)

    def _on_message_toggled(self, is_open: bool) -> None:
        self._sync_collapse_timer()
        self._refresh()
        self.message_toggled.emit(bool(is_open))

    def _on_bell_clicked(self) -> None:
        """点了胶囊上的铃铛：展开卡片、把消息框打开（已展开时只开消息框），再告诉 app。"""
        if self._mode != "expanded":
            self.expand_card()
        if not self._message_panel.is_open():
            self._message_panel.set_open(True)
            self._on_message_toggled(True)
        self.messages_requested.emit()

    def _sync_collapse_timer(self) -> None:
        """卡片的自动收起计时：「消息记录」开着时不计（用户正在列表里找）。"""
        if self._mode != "expanded":
            return
        if self._message_panel.is_open() and not self._message_panel.isHidden():
            self._card_collapse_timer.stop()
        else:
            self._card_collapse_timer.start()

    def collapse_card(self, *, animate: bool = True) -> None:
        """收起卡片；配置为停靠边时收回细条。拖拽起手时 animate=False
        （动画会与拖拽抢几何，直接把窗拽回停靠位）。"""
        if self._mode != "expanded":
            return
        self._card_collapse_timer.stop()
        self._card_box.hide()
        self._mode = "docked" if self.dock_edge != "none" else "normal"
        self._hover_peek = False
        anchor, self._rest_anchor = self._rest_anchor, None
        if anchor is not None and self._mode == "normal":
            # 回展开前的胶囊位置（屏幕布局可能变了，仍夹一次），而不是 _target_rect
            # 按当前左上角——那是卡片被顶到的位置
            target = self._clamp_rect(QRect(anchor, self._rest_size()))
        else:
            target = self._target_rect()
        if animate:
            self._animate_to(target, reveal=self._mode == "normal")
        else:
            self._clear_geo_anim()
            self._set_free_geometry(target)
            self._apply_fixed_size()

    # ------------------------------------------------------------ 动效核心
    def _bounce(self, impulse: float = 4.0) -> None:
        """事件弹跳：下压几像素再弹簧回位（整数位移，文字不糊）+ 表面轻压。"""
        self._kick_y = 1.5 + min(float(impulse), 5.0)
        self._kick_vy = 0.0
        self._squish_v -= impulse * 0.14
        self._scale_v += impulse * 0.06
        self._ensure_anim_timer()

    def _ensure_anim_timer(self) -> None:
        # 隐藏即休眠：隐藏态不被后台事件（AI 回复/余额刷新）拉起 60fps
        # 动画定时器空转；showEvent 恢复时会重刷新并重启动效
        if not self.isVisible():
            return
        if not self._anim_timer.isActive():
            self._anim_last = time.monotonic()
            self._anim_timer.start()

    def _animating(self) -> bool:
        if self._geo_to is not None:
            return True
        if self._mode == "expanded":
            # 展开卡片态：paintEvent 把 kick/呼吸平移、tilt/scale 整窗变换全丢
            # （贴边底板被位移或 >1 缩放硬切的实机修复，见 paintEvent），
            # ``_squished_capsule_rect`` 又冻结 squish——上面这些通道收敛到任何
            # 值都不改变一个像素，不能当"动画活跃"判据。否则每次 bump（岛被宠
            # 撞）/余额弹跳都在半透明顶层窗上白跑 ~1s 的 60fps 重绘（实机每帧
            # 一次窗口合成）。几何动画（_geo_to，展开/收起滑移）照常驱动重绘。
            return False
        # 阈值 = 感知量级（44px 高胶囊）：|squish-1| 0.01 → 0.44px 形变、
        # |squish_v| 0.06 → 0.2px 振速、|tilt_v| 3.0 → 0.27°（约 0.6px 边缘位移）。
        # 低于它仍是"动画"的话，每次撞击都要把半透明顶层窗多画几十帧不可见的
        # 尾巴（实测单次撞击的静音耗时 0.88s → 0.61s，见同目录探针记录）。
        return (
            abs(self._kick_x) > 0.3 or abs(self._kick_y) > 0.3
            or abs(self._kick_vx) > 5.0 or abs(self._kick_vy) > 5.0
            or abs(self._squish - 1.0) > 0.01 or abs(self._squish_v) > 0.06
            or abs(self._scale - self._hover_scale_target) > 0.001
            or abs(self._scale_v) > 0.005
            or abs(self._tilt) > 0.05
            or abs(self._tilt_v) > 3.0
            or time.monotonic() < self._breathe_until
        )

    def _settle_bump_animation(self) -> None:
        """把 bump 动效通道（踢动/形变/倾斜）连同速度一起归零。

        只碰 bump 自己驱动的通道：``_scale``/``_scale_v`` 归事件弹跳
        （``_bounce``）与悬停放大，不在撞击动效的收尾范围内（否则会硬切悬停
        放大 / 事件弹跳的中间帧）。
        """
        self._kick_x = self._kick_y = 0.0
        self._kick_vx = self._kick_vy = 0.0
        self._squish, self._squish_v = 1.0, 0.0
        self._tilt, self._tilt_v = 0.0, 0.0

    def _on_anim_tick(self) -> None:
        now = time.monotonic()
        dt = now - (self._anim_last or now)
        self._anim_last = now

        # bump 动效的动画时间上限（按动画时间累计，停表期间的墙钟不计入）：
        # 连撞把弹簧顶在钳位上时阈值判据可能长期为真，到点强制收尾归零。
        if self._bump_anim_left > 0.0:
            self._bump_anim_left = max(0.0, self._bump_anim_left - dt)
            if self._bump_anim_left == 0.0:
                self._settle_bump_animation()

        # 几何滑移（停靠/展开）：定时插值，ease-out
        if self._geo_to is not None and self._geo_from is not None:
            self._geo_t = min(1.0, self._geo_t + dt / 0.18)
            k = ease_out_cubic(self._geo_t)
            rect = QRect(
                round(self._geo_from.x() + (self._geo_to.x() - self._geo_from.x()) * k),
                round(self._geo_from.y() + (self._geo_to.y() - self._geo_from.y()) * k),
                round(self._geo_from.width() + (self._geo_to.width() - self._geo_from.width()) * k),
                round(self._geo_from.height() + (self._geo_to.height() - self._geo_from.height()) * k),
            )
            if self._geo_reveal:
                self._reveal_rect = rect           # 窗口不动，只改画面上露出的那块
                self._sync_reveal_mask()
            else:
                self._set_free_geometry(rect)
            if self._geo_t >= 1.0:
                final = self._geo_to
                self._clear_geo_anim()
                self._set_free_geometry(final)
                self._set_free_geometry(self._target_rect())

        # 位移踢动回位 / 微缩放 / 受击倾斜 / 果冻形变回弹
        self._kick_x, self._kick_vx = spring_step(
            self._kick_x, self._kick_vx, 0.0, dt)
        self._kick_y, self._kick_vy = spring_step(
            self._kick_y, self._kick_vy, 0.0, dt)
        self._scale, self._scale_v = spring_step(
            self._scale, self._scale_v, self._hover_scale_target, dt,
            stiffness=_SCALE_STIFFNESS, damping=_SCALE_DAMPING)
        self._scale = max(_SCALE_MIN, min(_SCALE_MAX, self._scale))
        self._tilt, self._tilt_v = spring_step(
            self._tilt, self._tilt_v, 0.0, dt,
            stiffness=_TILT_STIFFNESS, damping=_TILT_DAMPING)
        # 倾斜状态钳位：paintEvent 早就把绘制钳到 ±_TILT_MAX_DEG，不钳状态时
        # 连撞共振能把振幅泵到十几度——弹簧在"画不出来"的幅度里来回，速度随之
        # 无界（实测同向连打 _tilt_v 109），_animating() 的阈值判据随之失效。
        # 与 ``_squish`` 的状态钳位同口径（区别只是那里钳在 _on_anim_tick 前段）。
        self._tilt = max(-_TILT_MAX_DEG, min(_TILT_MAX_DEG, self._tilt))
        self._squish, self._squish_v = spring_step(
            self._squish, self._squish_v, 1.0, dt,
            stiffness=_SQUISH_STIFFNESS, damping=_SQUISH_DAMPING)
        self._squish = max(_SQUISH_MIN, min(_SQUISH_MAX, self._squish))
        # 踢动位移钳制在窗口内（±5px）：弹簧过冲也不画出界被裁
        self._kick_x = max(-5.0, min(5.0, self._kick_x))
        self._kick_y = max(-5.0, min(5.0, self._kick_y))
        if not self._animating():
            # 停表即收尾：连速度一起归零（残留速度会让下一次动画起步时凭空
            # 抖一下，也是 _animating() 判据失效的温床）
            self._settle_bump_animation()
            self._scale = 1.0 if self._hover_scale_target == 1.0 else self._hover_scale_target
            self._bump_anim_left = 0.0
            self._anim_timer.stop()
        self.update()

    def _finish_animations(self) -> None:
        """立即跳到所有动画终点（测试与即需布局用）。"""
        self._anim_timer.stop()
        if self._geo_to is not None:
            # 先落到几何动画的终点再按模式重算：终点不一定是「当前左上角 + 尺寸」
            # （收起卡片回的是展开前的位置），直接重算会把它丢掉
            self._set_free_geometry(self._geo_to)
        self._clear_geo_anim()
        self._kick_x = self._kick_y = 0.0
        self._kick_vx = self._kick_vy = 0.0
        self._squish = 1.0
        self._squish_v = 0.0
        self._scale = 1.0
        self._scale_v = 0.0
        self._tilt = 0.0
        self._tilt_v = 0.0
        self._breathe_until = 0.0
        self._bump_anim_left = 0.0
        self._hover_scale_target = 1.0
        self._set_free_geometry(self._target_rect())
        self.update()

    def _animate_to(self, target: QRect, *, reveal: bool = False) -> None:
        """几何动画到 target。``reveal``：窗口立刻摆到两头矩形的并集、逐帧只改画面（展开 / 收起用），
        不逐帧移动 / 改尺寸——顶边逐帧上移的层叠窗会先按旧位图显示一帧，胶囊看着上下跳。"""
        if target == self.geometry() and not self._anim_timer.isActive():
            self._set_free_geometry(target)
            return
        self._clear_geo_anim()
        self._geo_from = self.geometry()
        self._geo_to = target
        self._geo_t = 0.0
        self._geo_reveal = reveal
        if reveal:
            self._reveal_rect = QRect(self._geo_from)
            self._set_free_geometry(self._geo_from.united(target))
            self._sync_reveal_mask()           # 第一帧前就遮住，不让整块卡片先闪一下
        self._ensure_anim_timer()

    def _emit_geometry_changed(self) -> None:
        callback = self.on_geometry_changed
        if callable(callback):
            try:
                callback()
            except Exception:
                pass

    def _set_free_geometry(self, rect: QRect) -> None:
        """动画期间解除固定尺寸直接摆几何；到位后由 _apply_fixed_size 锁定。"""
        self.setMinimumSize(0, 0)
        self.setMaximumSize(16777215, 16777215)
        self.setGeometry(rect)
        self._emit_geometry_changed()

    # ------------------------------------------------------------ 内部
    def _visible_parts(self) -> tuple[bool, bool, bool, bool]:
        c = self._cfg
        icon = bool(c.get("show_icon", True))
        name = bool(c.get("show_name", True))
        info = bool(c.get("show_info", True))
        status = bool(c.get("show_status", True))
        if not (icon or name or info or status):
            info = True
        return icon, name, info, status

    def _info_mode(self) -> str:
        """信息槽显示什么：``usage_today``（今日用量）或 ``time``（当前时间）。

        旧配置里的 ``balance_tier`` / ``balance`` / ``custom`` 已去掉，一律按时间。
        """
        return "usage_today" if str(self._cfg.get("info_mode") or "") == "usage_today" else "time"

    def _info_text(self) -> str:
        if self._info_mode() == "usage_today":
            return self._usage_text
        from PySide6.QtCore import QTime

        return QTime.currentTime().toString("HH:mm")

    def _character_name(self) -> str:
        """与右键菜单 / 聊天窗同一个显示名：用户起的名 → manifest name → 角色 id。

        每帧绘制（内容缓存键）都会调到这里：别名是内存里的字典读，照旧每次现取
        （菜单改名不用等刷新）；manifest 名要读盘解析 JSON，按角色 id 记住。
        """
        character_id = str(self.config.get("character", catalog.DEFAULT_CHARACTER))
        alias = self.config.character_alias(character_id)
        if alias:
            return alias
        cached = getattr(self, "_default_name_cache", None)
        if cached is None or cached[0] != character_id:
            cached = (character_id, catalog.character_display_name(character_id))
            self._default_name_cache = cached
        return cached[1]

    def _icon_spec(self) -> str:
        """图标配置原值（auto / img:<路径> / 文字或 emoji）。"""
        return str(self._cfg.get("icon") or _ICON_AUTO).strip()

    def _icon_image_mode(self) -> bool:
        """当前图标是否走图片路径（auto / img:）——只有文字模式才允许画字符。"""
        spec = self._icon_spec()
        return spec == _ICON_AUTO or spec.startswith(_ICON_IMG_PREFIX)

    def _clear_icon_cache(self) -> None:
        """丢弃头像位图与内容层位图；换代计数自增让缓存 key 必然失配。"""
        self._icon_pixmap_cache = None
        self._icon_img_failed = False
        self._icon_pixmap_token += 1
        self._content_pixmap = None
        self._content_cache_key = None

    def _icon_text(self) -> str:
        """文字/emoji 模式画在底圈里的字符（用户主动选择才走这条路）。

        默认 icon="auto" 不经过这里：进程内第一次用 QPainter/QLabel 画 emoji
        字符会触发 DirectWrite 彩色 emoji 字体栈加载，实测定案一次性 +33.6MB
        私有内存（纯文字窗口 61.5MB → 画一个 🐳 后 95.1MB，且与 emoji 个数
        无关）。空值兜底也不再回 "🐳"，避免隐形地重新付这笔税。
        """
        return str(self._cfg.get("icon") or "").strip()[:8]

    def _icon_pixmap(self) -> QPixmap | None:
        """图片模式的图标位图；文字/emoji 模式返回 None。

        auto：provider 命中缓存直接返回；未命中才回调取图，成功即缓存，失败
        （帧未就绪）不缓存——下次重建内容层时重试。
        img:：读文件并缓存，**失败结果也缓存**（否则每帧都去碰磁盘）。
        """
        spec = self._icon_spec()
        if spec.startswith(_ICON_IMG_PREFIX):
            if self._icon_pixmap_cache is not None:
                return self._icon_pixmap_cache
            if self._icon_img_failed:
                return None
            path = spec[len(_ICON_IMG_PREFIX):].strip()
            pm = QPixmap(path) if path else QPixmap()
            if pm.isNull():
                self._icon_img_failed = True
                logger.warning("灵动岛自定义图标加载失败：%s", path)
                return None
            self._icon_pixmap_cache = pm
            self._icon_pixmap_token += 1
            return pm
        if spec != _ICON_AUTO or not callable(self._icon_provider):
            return None
        if self._icon_pixmap_cache is not None:
            return self._icon_pixmap_cache
        try:
            pm = self._icon_provider()
        except Exception:
            logger.exception("灵动岛头像回调失败")
            return None
        if not isinstance(pm, QPixmap) or pm.isNull():
            return None
        self._icon_pixmap_cache = pm
        self._icon_pixmap_token += 1
        return pm

    def _icon_pixmap_scaled(self, logical_px: float) -> QPixmap | None:
        """头像按逻辑尺寸出图（乘 DPR + SmoothTransformation，防 hi-dpi 糊）。"""
        pm = self._icon_pixmap()
        if pm is None:
            return None
        dpr = self.devicePixelRatioF()
        edge = max(1, round(logical_px * dpr))
        scaled = pm.scaled(edge, edge, Qt.AspectRatioMode.KeepAspectRatio,
                           Qt.TransformationMode.SmoothTransformation)
        scaled.setDevicePixelRatio(dpr)
        return scaled

    def _capsule_width(self) -> int:
        if self._metro():
            return self._metro_layout()[1]
        icon, name, info, status = self._visible_parts()
        fm = self.fontMetrics()
        # 左右边距各 16px，让连接图标到右边界的距离与图标到左边界的距离一致。
        width = 32
        if icon:
            width += 28 + 8
        if name:
            width += fm.horizontalAdvance(self._character_name()) + 8
        if info:
            width += fm.horizontalAdvance(self._info_text()) + 8
        if status:
            for _tone, text in self._session_counts:
                width += fm.horizontalAdvance(text) + 8
            width += _LINK_ICON_W
        width += sum(_BRIEF_GAP + icon_w for _key, icon_w in self._toolbar_buttons())
        return max(120, width + _CAPSULE_INSET * 2)

    def _update_size(self) -> None:
        if self._mode == "expanded":
            self._fit_card_to_screen()       # 内容变了 / 换屏了：行数预算跟着重算
        size = self._rest_size()
        if self._geo_to is not None and self._geo_from is not None:
            # 几何动画进行中（展开 / 收起的 180 ms）：只改终点，不直落。展开一发 card_expanded，
            # app 就回推数据 → _refresh → 这里；此前直接 setFixedSize 到终点尺寸，整块卡片闪现
            # 一帧再从中途接着滑（真机探针 +31 ms 565 高、+68 ms 回到 305），看着一卡一卡
            to = self._geo_to
            anchored = QRect(QPoint(to.x(), to.bottom() - size.height() + 1), size) \
                if self._card_is_above() else QRect(to.topLeft(), size)
            self._geo_to = self._clamp_rect(anchored)
            if self._geo_reveal:
                self._set_free_geometry(self._geo_from.united(self._geo_to))
            return
        self._set_free_geometry(self._anchored_rect(size))
        self._apply_fixed_size()

    def _rest_size(self) -> QSize:
        width = self._capsule_width()
        if self._mode == "expanded":
            return QSize(max(width, _CARD_WIDTH), _CAPSULE_HEIGHT + self._card_height())
        return QSize(width, _CAPSULE_HEIGHT)

    def _anchored_rect(self, size: QSize) -> QRect:
        """按当前位置摆 size 大小的窗口：卡片在上方时锚定胶囊底边（窗口往上长），否则锚定左上角。"""
        if self._card_is_above():
            return QRect(QPoint(self.x(), self.geometry().bottom() - size.height() + 1), size)
        return QRect(self.pos(), size)

    def _prefers_card_above(self) -> bool:
        """展开时卡片开在胶囊上方还是下方：哪个方向夹屏后胶囊挪得少就用哪个（相同取向下）。

        岛在任务栏上点开，卡片往下长要把整块窗口顶上去 1100 多像素（胶囊飞到屏幕上半部分，动画
        一卡一卡）；往上长胶囊原地不动。向下的候选按工作区夹（卡片不盖任务栏），向上的候选按整块
        物理屏夹（胶囊本来就可以在任务栏上，卡片在它上面、整块在工作区里）。停靠态由 _target_rect
        的停靠分支决定方向，这里不管。
        """
        if self.dock_edge != "none":
            return False
        capsule, size = self.geometry(), self._rest_size()
        below = QRect(capsule.topLeft(), size)
        above = QRect(QPoint(capsule.x(), capsule.bottom() - size.height() + 1), size)
        screen = self._current_screen()
        if screen is not None:
            below = _clamp_into(below, screen.availableGeometry())
            above = _clamp_into(above, self._placement_bounds(screen))
        return abs(above.bottom() - capsule.bottom()) < abs(below.top() - capsule.top())

    def _card_width(self) -> int:
        """展开后的窗口宽度：卡片最窄 ``_CARD_WIDTH``，胶囊更宽时跟胶囊走。"""
        return max(self._capsule_width(), _CARD_WIDTH)

    def _card_height(self) -> int:
        """卡片高度：默认 ``_CARD_HEIGHT``；标题 / 详情折成多行时按内容长高。"""
        # 三行文字都是排好的显式多行（不靠 QLabel 自动换行），布局的 sizeHint 就是真实所需
        return max(_CARD_HEIGHT, self._card_box.layout().sizeHint().height())

    def _fit_card_to_screen(self) -> None:
        """展开的卡片要整块放进所在屏幕的工作区：放不下先压「消息记录」的可见行数。

        预算 = 工作区高度 − 上下各 _CARD_SCREEN_MARGIN − 胶囊。先算「不限行数」时卡片会有多高（现高 +
        被预算压掉的行），超出多少就少露几行，最少 _CARD_FIT_MIN_ROWS 行（多出的在框里滚动）；到底还放不下
        就只能这样，_clamp_rect 兜底。放得下的屏预算撤掉、行数原样回来，所以换屏也跟着变。框折着、没有行时
        不用管：折着不占高度，打开时 _on_message_toggled → _refresh 会再算。按 ROW_HEIGHT 直接算、不逐步
        重排——面板每改一次预算都要重填全部行，预算不变时这里只是一次 sizeHint + 整数算术。
        """
        screen = self._current_screen()
        if screen is None or not hasattr(self, "_card_box"):
            return
        panel = self._message_panel
        if panel.isHidden() or not panel.is_open() or panel.visible_rows() <= 0:
            return
        budget = screen.availableGeometry().height() - 2 * _CARD_SCREEN_MARGIN - _CAPSULE_HEIGHT
        wanted = panel.unbudgeted_rows()
        excess = self._card_height() + (wanted - panel.visible_rows()) * panel.ROW_HEIGHT - budget
        drop = max(0, math.ceil(excess / panel.ROW_HEIGHT))
        rows = max(min(_CARD_FIT_MIN_ROWS, wanted), wanted - drop)
        panel.set_row_budget(None if rows >= wanted else rows)

    def _apply_fixed_size(self) -> None:
        size = self._rest_size()
        if self._mode == "docked" and not self._hover_peek:
            edge = self.dock_edge
            if edge in ("top", "bottom"):
                size = QSize(size.width(), _STRIP_THICKNESS)
            elif edge in ("left", "right"):
                size = QSize(_STRIP_THICKNESS, _STRIP_SIDE)
        self.setFixedSize(size)

    @staticmethod
    def _placement_bounds(screen) -> QRect:
        """岛可以摆在哪：整块物理屏幕，包括任务栏 / 系统面板占着的那一条。

        岛是置顶窗，盖在任务栏上面是用户明确要的摆法（2026-11-05）；此前三处夹取都按工作区算，
        拖进任务栏区域就被推回去。停靠判定仍按工作区（见 dockable_edges），两者不冲突。
        """
        return screen.geometry()

    def _clamp_bounds(self, screen) -> QRect:
        """夹取用的边界：胶囊按 _placement_bounds（可以盖在任务栏上）；展开的卡片是阅读面，按工作区
        夹——不盖任务栏，和 _fit_card_to_screen 的高度上限同一口径。"""
        if self._mode == "expanded" and not self._card_above:
            return screen.availableGeometry()
        return self._placement_bounds(screen)

    def _clamp_rect(self, rect: QRect) -> QRect:
        screen = self._current_screen()
        if screen is None:
            return rect
        return _clamp_into(rect, self._clamp_bounds(screen))

    def _target_rect(self) -> QRect:
        """当前模式下的目标矩形（停靠细条 / 滑出预览 / 正常胶囊 / 展开卡片）。"""
        size = self._rest_size()
        edge = self.dock_edge
        screen = self._current_screen()
        if self._mode == "docked" and not self._hover_peek and screen is not None:
            # 参考矩形锚定当前窗口的真实几何中心，而不是"细条左上角 +
            # 胶囊尺寸"：动画收尾（_on_anim_tick 到位后的重算、
            # _finish_animations、showEvent）调用本函数时窗口已是 64 高
            # 细条，旧拼法的中心凭空高出 (64-44)/2 = 10px，每次收回/停靠
            # 动画结束细条就上跳一截，反复悬停累计上窜
            rect = QRect(self.pos(), size)
            rect.moveTop(self.y() + self.height() // 2 - size.height() // 2)
            return strip_rect_for(rect, edge, screen.availableGeometry())
        if edge != "none" and self._mode in ("docked", "expanded") \
                and screen is not None:
            # 从停靠边向内展开：顶/底锚定该边，左右以细条纵向中心展开
            available = screen.availableGeometry()
            rect = QRect(self.pos(), size)
            if edge == "top":
                rect.moveTop(available.top())
            elif edge == "bottom":
                rect.moveBottom(available.bottom())
            elif edge == "left":
                rect.moveLeft(available.left())
                rect.moveTop(self.y() + self.height() // 2 - size.height() // 2)
            elif edge == "right":
                rect.moveRight(available.right())
                rect.moveTop(self.y() + self.height() // 2 - size.height() // 2)
            return self._clamp_rect(rect)
        return self._clamp_rect(self._anchored_rect(size))

    def _screen_at(self, point: QPoint):
        """按给定全局坐标选屏；落在多屏空洞（错位拼接）时回退主屏。"""
        return QGuiApplication.screenAt(point) or QGuiApplication.primaryScreen()

    def _current_screen(self):
        screen = self._screen_at(self.pos())
        return screen

    def _apply_position(self) -> None:
        self._update_size()
        screen = self._current_screen()
        available = screen.availableGeometry() if screen is not None else None
        stale_edge = self.dock_edge
        if stale_edge != "none" and stale_edge not in self._dockable_edges(screen):
            # 存着的停靠边落在任务栏 / 系统面板占住的那一侧（本修法之前存下的，
            # 或任务栏换了边 / 岛换了屏）：按不停靠复位并落盘，否则岛一启动就
            # 收成细条贴在任务栏上沿
            logger.info("灵动岛存储的停靠边 %s 被任务栏/系统面板占住，复位为不停靠",
                        stale_edge)
            self._save_dock_edge("none")
            if self._mode == "docked":
                self._mode = "normal"
                self._hover_peek = False
                self._apply_fixed_size()
        x = self._cfg.get("x")
        y = self._cfg.get("y")
        if isinstance(x, (int, float)) and isinstance(y, (int, float)):
            pos = QPoint(int(x), int(y))
        else:
            pos = (
                QPoint(available.right() - self.width() - _EDGE_MARGIN,
                       available.top() + _EDGE_MARGIN)
                if available else QPoint(100, 100)
            )
        self.move(pos)
        self._clamp_to_screen()
        if self._mode == "expanded":
            # 卡片开着时设置页改了位置：收起落在新位置，不回展开前的旧位置
            self._rest_anchor = QPoint(pos)
            # 新位置可能在别的屏上：卡片高度按那块屏重算再夹一次
            self._update_size()
            self._clamp_to_screen()
        # 展开卡片态不被停靠劫持：卡片是用户当前的交互焦点，设置保存触发的
        # 位置应用不能把 _mode 改成 docked（卡片会留在 16px 细条上收不起来）；
        # 收起时 collapse_card 会按 dock_edge 自行决定是否停靠
        if self.dock_edge != "none" and self._mode != "expanded":
            self._mode = "docked"
            self._hover_peek = False
            target = self._target_rect()
            self._set_free_geometry(target)
            self._apply_fixed_size()

    def _clamp_to_screen(self) -> None:
        if self._mode == "docked" and not self._hover_peek:
            return
        screen = self._current_screen()
        if screen is None:
            return
        bounds = self._clamp_bounds(screen)
        x = max(bounds.left(), min(self.x(), bounds.right() - self.width() + 1))
        y = max(bounds.top(), min(self.y(), bounds.bottom() - self.height() + 1))
        if (x, y) != (self.x(), self.y()):
            self.move(x, y)
            # 位置校正也要通知碰撞体重提交，否则碰撞体留在旧位置
            self._emit_geometry_changed()

    def _save_position(self) -> None:
        island = dict(self._cfg)
        island["x"] = self.x()
        island["y"] = self.y()
        self._cfg = island
        self.config.set("dynamic_island", island)
        self.config.save()

    def _save_dock_edge(self, edge: str) -> None:
        island = dict(self._cfg)
        island["dock_edge"] = edge if edge in _DOCK_EDGES else "none"
        self._cfg = island
        self.config.set("dynamic_island", island)
        self.config.save()

    # ------------------------------------------------------------ 绘制
    def _style_palette(self):
        """返回 (背景, 主文字色, 次文字色)。背景可为 QColor 或 QLinearGradient。

        所有风格的 alpha 都乘上不透明度设置。
        """
        opacity = self._opacity()
        style = str(self._cfg.get("style") or "dark")
        if style == "metro":
            tokens = self._metro_tokens()
            page = QColor(tokens["page"])
            page.setAlpha(round(255 * opacity))
            return page, QColor(tokens["title"]), QColor(tokens["muted"])
        if style == "light":
            return (QColor(255, 255, 255, round(242 * opacity)),
                    QColor(31, 35, 40), QColor(107, 114, 128))
        if style == "glass":
            gradient = QLinearGradient(0, 0, 0, self.height())
            gradient.setColorAt(0.0, QColor(255, 255, 255, round(196 * opacity)))
            gradient.setColorAt(0.5, QColor(230, 242, 255, round(150 * opacity)))
            gradient.setColorAt(1.0, QColor(255, 255, 255, round(210 * opacity)))
            return gradient, QColor(35, 45, 60), QColor(90, 105, 125)
        return (QColor(28, 30, 38, round(235 * opacity)),
                QColor(235, 238, 245), QColor(160, 170, 190))

    def _keyline_color(self) -> QColor:
        """深色底上的 1px 分界描边（暗壁纸下把胶囊轮廓勾出来）。"""
        style = str(self._cfg.get("style") or "dark")
        if style in ("light", "glass"):
            return QColor(0, 0, 0, 28)
        return QColor(255, 255, 255, 52)

    @staticmethod
    def _readable_card_background(background):
        """展开卡片底板：alpha 钳到下限 215。

        胶囊透明度设置只该影响胶囊本体（不挡视线）；卡片是阅读界面，
        跟着透明化会让余额/消息直接糊在壁纸上（实机反馈）。QColor 与
        glass 的 QLinearGradient 两种背景分别钳制。
        """
        if isinstance(background, QLinearGradient):
            clamped = QLinearGradient(background)
            for pos, color in background.stops():
                c = QColor(color)
                c.setAlpha(max(c.alpha(), 215))
                clamped.setColorAt(pos, c)
            return clamped
        c = QColor(background)
        c.setAlpha(max(c.alpha(), 215))
        return c

    def _status_color(self) -> QColor:
        """连接图标（停靠细条里是圆点）的颜色：只表达对话 API 的状态。"""
        return QColor(_API_STATUS_COLORS[self._api_state])

    def _paint_link_tile(self, painter: QPainter, cx: float, cy: float) -> None:
        """Metro 的连接图标：白色链环画在状态色的磁贴上；断开时多一道斜杠，不靠颜色也分得清。"""
        ink = QColor(255, 255, 255)
        if not island_glyphs.paint_glyph(painter, "link", cx, cy, ink):
            self._paint_link_icon(painter, cx - _LINK_ICON_W / 2.0, cy - _LINK_ICON_H / 2.0, ink)
        elif self._api_state == "bad":
            for color, width in ((QColor(island_glyphs.LINK_TILE_COLORS["bad"]), 4.4), (ink, 1.6)):
                painter.setPen(QPen(color, width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                painter.drawLine(QPointF(cx + 5.5, cy - 7.5), QPointF(cx - 5.5, cy + 7.5))

    def _paint_link_icon(self, painter: QPainter, x: float, y: float, ink: QColor | None = None) -> None:
        """「链接」图标：两个半环；连通时中间一横，断开时换成一道斜杠。

        形状也跟着状态变——红绿色弱的人不靠颜色也分得清。
        """
        w, h, stroke = float(_LINK_ICON_W), float(_LINK_ICON_H), 1.8
        top, bottom, mid = y + stroke / 2, y + h - stroke / 2, y + h / 2
        diameter = h - stroke
        path = QPainterPath()
        path.moveTo(x + w * 0.40, top)
        path.arcTo(QRectF(x + stroke / 2, top, diameter, diameter), 90, 180)
        path.lineTo(x + w * 0.40, bottom)
        path.moveTo(x + w * 0.60, top)
        path.arcTo(QRectF(x + w - stroke / 2 - diameter, top, diameter, diameter), 90, -180)
        path.lineTo(x + w * 0.60, bottom)
        if self._api_state == "ok":
            path.moveTo(x + w * 0.32, mid)
            path.lineTo(x + w * 0.68, mid)
        elif self._api_state == "bad":
            path.moveTo(x + w * 0.62, y - 2)
            path.lineTo(x + w * 0.38, y + h + 2)
        pen = QPen(ink or self._status_color(), stroke)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(path)

    def _paint_briefing_icon(self, painter: QPainter, x: float, y: float, color: QColor, *, plain: bool = False) -> None:
        """「工作简报」图标：一页纸，上面三行字；有没看过的那份时右上角多一个圆点。"""
        w, h, stroke = float(_BRIEF_ICON_W), float(_BRIEF_ICON_H), 1.5
        unread = self._briefing_state == "unread" and not plain   # plain：Metro 由磁贴角上的点表达未读
        pen = QPen(_BRIEF_UNREAD_COLOR if unread else color, stroke)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(QRectF(x + stroke / 2, y + stroke / 2, w - stroke, h - stroke), 2.5, 2.5)
        pen.setWidthF(1.2)
        painter.setPen(pen)
        for fraction, right in ((0.30, w - 3.6), (0.50, w - 3.6), (0.70, w * 0.55)):
            painter.drawLine(QPointF(x + 3.6, y + h * fraction), QPointF(x + right, y + h * fraction))
        if unread:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(_BRIEF_UNREAD_COLOR)
            painter.drawEllipse(QPointF(x + w - 0.5, y + 0.5), 3.0, 3.0)

    def _paint_personal_icon(self, painter: QPainter, x: float, y: float, color: QColor, *, plain: bool = False) -> None:
        """「个人助理」图标：一个小人（圆头 + 肩弧）；有没看过的个人简报时换紫色，右上角一个圆点。"""
        w, h, stroke = float(_PERSON_ICON_W), float(_PERSON_ICON_H), 1.5
        unread = self._personal_state == "unread" and not plain
        pen = QPen(_PERSON_UNREAD_COLOR if unread else color, stroke)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawEllipse(QPointF(x + w / 2, y + 4.0), 3.0, 3.0)
        shoulders = QPainterPath()
        shoulders.moveTo(x + 1.0, y + h - 1.0)
        shoulders.arcTo(QRectF(x + 1.0, y + h * 0.52, w - 2.0, (h - 1.0 - h * 0.52) * 2), 180, -180)
        painter.drawPath(shoulders)
        if unread:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(_PERSON_UNREAD_COLOR)
            painter.drawEllipse(QPointF(x + w - 0.5, y + 0.5), 3.0, 3.0)

    def _paint_bell_icon(self, painter: QPainter, x: float, y: float, color: QColor, *, plain: bool = False) -> None:
        """「消息记录」图标：一只铃铛（钟体 + 底边 + 小铃舌）；有新的时换琥珀色，右上角一个实心角标。"""
        w, h, stroke = float(_BELL_ICON_W), float(_BELL_ICON_H), 1.5
        unread = bool(self._message_count) and not plain
        pen = QPen(_BELL_UNREAD_COLOR if unread else color, stroke)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        body = QPainterPath()
        top, shoulder, rim = y + 1.5, y + h * 0.42, y + h - 3.6
        body.moveTo(x + 1.2, rim)
        body.lineTo(x + 2.6, rim - 2.2)
        body.lineTo(x + 2.6, shoulder)
        body.arcTo(QRectF(x + 2.6, top, w - 5.2, (shoulder - top) * 2), 180, -180)
        body.lineTo(x + w - 2.6, rim - 2.2)
        body.lineTo(x + w - 1.2, rim)
        body.closeSubpath()
        painter.drawPath(body)
        painter.drawLine(QPointF(x + w / 2 - 1.8, y + h - 1.2), QPointF(x + w / 2 + 1.8, y + h - 1.2))
        if unread:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(_BELL_UNREAD_COLOR)
            painter.drawEllipse(QPointF(x + w - 1.0, y + 1.0), 3.0, 3.0)

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        # 展开卡片时跳过一切整窗变换（kick 平移/呼吸/倾斜/缩放）：卡片底板
        # 贴窗口边缘绘制，任何位移或 >1 缩放都会把它顶出窗口被硬切（截边
        # 实机反馈；kick 来自展开后的余额刷新弹跳，是必然路径）
        if self._mode == "expanded":
            tilt, scale = 0.0, 1.0
        else:
            # 动效变换：整数位移（文字锐利）+ 呼吸微浮动
            kick_x = round(self._kick_x)
            kick_y = round(self._kick_y)
            if time.monotonic() < self._breathe_until:
                kick_y += round(1.5 * math.sin(time.monotonic() * 2.6))
            if kick_x or kick_y:
                painter.translate(kick_x, kick_y)
            tilt = max(-_TILT_MAX_DEG, min(_TILT_MAX_DEG, self._tilt))
            scale = max(_SCALE_MIN, min(_SCALE_MAX, self._scale))
        if tilt or scale != 1.0:
            cx = self.width() / 2.0
            cy = min(self.height(), _CAPSULE_HEIGHT) / 2.0
            painter.translate(cx, cy)
            painter.rotate(tilt)
            painter.scale(scale, scale)
            painter.translate(-cx, -cy)

        if self._mode == "docked" and not self._hover_peek:
            self._paint_strip(painter)
        else:
            self._paint_capsule(painter)
        painter.end()

    def _squished_capsule_rect(self) -> tuple[QRectF, float]:
        """果冻形变后的胶囊绘制矩形（内缩 _CAPSULE_INSET 留形变余量）。

        只返回外形的几何——文字/图标不在这里面变换，保持锐利。
        squish<1 时竖向压扁、横向鼓出（面积大致守恒），绕胶囊中心形变。
        """
        base = QRectF(_CAPSULE_INSET, _CAPSULE_INSET,
                      self.width() - _CAPSULE_INSET * 2,
                      _CAPSULE_HEIGHT - _CAPSULE_INSET * 2)
        # 展开卡片态冻结形变（与整窗变换禁用同口径）：squish 鼓出会把
        # 贴边底板两侧的胶囊圆角削掉（实测 342.8px > 340px 窗口宽）
        squish = 1.0 if self._mode == "expanded" else \
            max(_SQUISH_MIN, min(_SQUISH_MAX, self._squish))
        if abs(squish - 1.0) < 0.002:
            return base, base.height() / 2.0
        sy = squish
        sx = 1.0 + (1.0 - sy) * 0.3  # 竖压横鼓（权重打折，鼓出不超出内缩余量）
        w, h = base.width() * sx, base.height() * sy
        cx, cy = base.center().x(), base.center().y()
        return QRectF(cx - w / 2.0, cy - h / 2.0, w, h), h / 2.0

    def _paint_strip(self, painter: QPainter) -> None:
        """停靠细条：圆角条 + 靠屏侧主题色亮线 + 状态点（竖条加图标）。"""
        rect = QRectF(0, 0, self.width(), self.height())
        radius = 0.0 if self._metro() else min(rect.width(), rect.height()) / 2.0   # Metro：方角
        background, primary, _secondary = self._style_palette()
        opacity = self._opacity()
        if isinstance(background, QColor):
            base = QColor(background)
            base.setAlpha(min(255, round(210 * opacity)))
        else:
            base = QColor(255, 255, 255, round(210 * opacity))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(base)
        painter.drawRoundedRect(rect, radius, radius)

        # 靠屏一侧的 2px 亮线（深壁纸上也能一眼找到细条）
        accent = QColor(self._accent_color())
        accent.setAlpha(220)
        painter.setBrush(accent)
        edge = self.dock_edge
        if edge == "top":
            painter.drawRoundedRect(QRectF(6, 0, rect.width() - 12, 2), 1, 1)
        elif edge == "bottom":
            painter.drawRoundedRect(QRectF(6, rect.height() - 2, rect.width() - 12, 2), 1, 1)
        elif edge == "left":
            painter.drawRoundedRect(QRectF(0, 6, 2, rect.height() - 12), 1, 1)
        elif edge == "right":
            painter.drawRoundedRect(QRectF(rect.width() - 2, 6, 2, rect.height() - 12), 1, 1)

        dot_size = 8
        painter.setBrush(self._status_color())
        if edge in ("left", "right"):
            # 竖条：上方角色图标、下方状态点。头像走 drawPixmap（不碰文字栈）；
            # emoji 文字模式维持原小字号（11px）防裁切；auto 模式 provider 没
            # 就绪就只留状态点，绝不回退去画 🐳（那等于白付 33MB 税额）
            icon_pm = self._icon_pixmap_scaled(_ICON_STRIP_PX)
            if icon_pm is not None:
                painter.drawPixmap(
                    QPointF((rect.width() - _ICON_STRIP_PX) / 2.0, 8.0), icon_pm)
            elif not self._icon_image_mode():
                painter.setPen(primary if isinstance(primary, QColor) else QColor(31, 35, 40))
                icon_font = painter.font()
                icon_font.setPixelSize(11)
                painter.setFont(icon_font)
                fm = painter.fontMetrics()
                painter.drawText(
                    QRectF(0, 8, rect.width(), fm.height()),
                    Qt.AlignmentFlag.AlignCenter, self._icon_text())
                painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(self._status_color())
            painter.drawEllipse(QRectF(
                (rect.width() - dot_size) / 2, rect.height() - dot_size - 8,
                dot_size, dot_size))
        else:
            painter.drawEllipse(QRectF(
                (rect.width() - dot_size) / 2, (rect.height() - dot_size) / 2,
                dot_size, dot_size))

    def _content_cache(self) -> QPixmap:
        """内容层（图标/名称/信息/状态区）的缓存位图。

        为什么缓存（拖岛扫鱼实测定案）：paintEvent 均值 6.2ms，大头是 CJK
        文字的 shaping/回退字体解析；而内容只在刷新（时间跳变/余额刷新/
        配置变更）时变化，拖拽/弹簧期间逐帧重画纯属浪费。缓存后每帧一次
        blit（亚毫秒）。blit 走同一 painter 的整窗变换（kick 为整数平移，
        文字锐利口径不变）；squish 只调制胶囊外形、本来就不碰内容层。
        key 覆盖所有影响像素的输入（可见项/文本/颜色/字体/DPR/宽度），
        任一变化自动重建，无需显式失效钩子（头像换代走 _icon_pixmap_token）。
        """
        icon, name, info, status = self._visible_parts()
        _background, primary_color, secondary_color = self._style_palette()
        info_color = secondary_color
        dpr = self.devicePixelRatioF()
        key = (
            icon, name, info, status,
            self._icon_text() if icon else "",
            self._character_name() if name else "",
            self._info_text() if info else "",
            self._accent_color().name() if icon else "",
            primary_color.name() if name else "",
            info_color.name() if info else "",
            (self._api_state, tuple(self._session_counts), secondary_color.name()) if status else (),
            (self._briefing_state, secondary_color.name()),
            self._personal_state,
            self._message_count,
            self._page_buttons,
            self.font().toString(), dpr, self.width(),
        )
        if self._content_pixmap is not None and self._content_cache_key == key:
            return self._content_pixmap
        # 内容层的命中路径不问 provider（否则拖拽期间每帧取图），只有重建时才问。
        # auto 模式 provider 返回 None 时也不写进 key，于是"没头像"的内容层照样
        # 命中缓存，等下次真正重建（时间/余额/配置变化）时再重试取图。
        icon_pm = self._icon_pixmap_scaled(_ICON_PIXMAP_PX) if icon else None
        if icon_pm is not None:
            key = key + (self._icon_pixmap_token,)
            if self._content_pixmap is not None and self._content_cache_key == key:
                return self._content_pixmap
        pm = QPixmap(max(1, round(self.width() * dpr)),
                     max(1, round(_CAPSULE_HEIGHT * dpr)))
        pm.setDevicePixelRatio(dpr)
        pm.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pm)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setFont(self.font())
        x = _CAPSULE_INSET + 13.0
        painter.setPen(Qt.PenStyle.NoPen)
        if icon:
            painter.setBrush(self._accent_color())
            painter.drawEllipse(QRectF(x, (_CAPSULE_HEIGHT - 26) / 2, 26, 26))
            if icon_pm is not None:
                # 头像居中画进底圈：drawPixmap 不碰文字/emoji 字体栈
                painter.drawPixmap(
                    QPointF(x + (26 - _ICON_PIXMAP_PX) / 2.0,
                            (_CAPSULE_HEIGHT - _ICON_PIXMAP_PX) / 2.0),
                    icon_pm)
            elif not self._icon_image_mode():
                painter.setPen(QColor(255, 255, 255))
                fm = self.fontMetrics()
                painter.drawText(
                    QRectF(x, (_CAPSULE_HEIGHT - fm.height()) / 2 - 1, 26, fm.height()),
                    Qt.AlignmentFlag.AlignCenter,
                    self._icon_text(),
                )
                painter.setPen(Qt.PenStyle.NoPen)
            # auto 模式 provider 没就绪：只画底圈，绝不回退画 🐳（那是白付
            # 一次 33MB 的 DirectWrite 彩色 emoji 字体栈税）
            x += 26 + 8
        painter.setPen(primary_color)
        if name:
            text = self._character_name()
            painter.drawText(
                QRectF(x, 0, self.fontMetrics().horizontalAdvance(text), _CAPSULE_HEIGHT),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                text,
            )
            x += self.fontMetrics().horizontalAdvance(text) + 8
        if info:
            info_text = self._info_text()
            painter.setPen(info_color)
            painter.drawText(
                QRectF(x, 0, self.fontMetrics().horizontalAdvance(info_text), _CAPSULE_HEIGHT),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                info_text,
            )
            x += self.fontMetrics().horizontalAdvance(info_text) + 8
        if status:
            for tone, text in self._session_counts:
                painter.setPen(QColor(_SESSION_COUNT_COLORS[tone]) if tone in _SESSION_COUNT_COLORS
                               else secondary_color)
                advance = self.fontMetrics().horizontalAdvance(text)
                painter.drawText(
                    QRectF(x, 0, advance, _CAPSULE_HEIGHT),
                    Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                    text,
                )
                x += advance + 8
            self._paint_link_icon(painter, x, (_CAPSULE_HEIGHT - _LINK_ICON_H) / 2)
        for button, icon_w in self._toolbar_buttons():
            self._paint_toolbar_icon(painter, button, self._toolbar_icon_left(button) + icon_w / 2.0,
                                     _CAPSULE_HEIGHT / 2.0, secondary_color)
        painter.end()
        self._content_pixmap = pm
        self._content_cache_key = key
        return pm

    def _unread_color(self, key: str) -> QColor | None:
        """这个按钮有没看过的东西时的颜色（非 Metro 样式用）；没有返回 None。"""
        if key == "briefing" and self._briefing_state == "unread":
            return _BRIEF_UNREAD_COLOR
        if key == "personal" and self._personal_state == "unread":
            return _PERSON_UNREAD_COLOR
        return _BELL_UNREAD_COLOR if key == "bell" and self._message_count else None

    def _paint_toolbar_icon(self, painter: QPainter, key: str, cx: float, cy: float, ink: QColor, *, plain: bool = False) -> None:
        """那排小按钮里的一个，以 (cx, cy) 为中心。有图标字体就画那一套，没有退回下面手绘的。

        ``plain``：Metro 由磁贴角上的点表达未读，图标本身不变色、不带圆点。"""
        unread = None if plain else self._unread_color(key)
        if island_glyphs.paint_glyph(painter, key, cx, cy, unread or ink):
            if unread is not None:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(unread)
                painter.drawEllipse(QPointF(cx + 6.5, cy - 6.5), 3.0, 3.0)
            return
        if key == "briefing":
            self._paint_briefing_icon(painter, cx - _BRIEF_ICON_W / 2.0, cy - _BRIEF_ICON_H / 2.0, ink, plain=plain)
        elif key == "personal":
            self._paint_personal_icon(painter, cx - _PERSON_ICON_W / 2.0, cy - _PERSON_ICON_H / 2.0, ink, plain=plain)
        elif key == "bell":
            self._paint_bell_icon(painter, cx - _BELL_ICON_W / 2.0, cy - _BELL_ICON_H / 2.0, ink, plain=plain)
        elif key in _PAGE_GLYPHS:
            painter.drawPixmap(QPointF(cx - _PAGE_ICON_PX / 2.0, cy - _PAGE_ICON_PX / 2.0),
                               self._glyph_pixmap(_PAGE_GLYPHS[key], ink, _PAGE_ICON_PX))

    def _paint_metro_block(self, painter: QPainter, key: str, rect: QRectF, tokens: dict) -> None:
        """一块 Metro 磁贴：实色方块 + 居中的图标 / 文字。按钮各有自己的底色、白色图标，悬停提亮；
        有没看过的东西时右上角一个白点。连接磁贴的底色随体检结论走。"""
        hovered = key == self._metro_hover
        fill = QColor(tokens["tile_hover" if hovered else "tile"])
        ink = QColor(tokens["text"])
        own = island_glyphs.LINK_TILE_COLORS[self._api_state] if key == "link" else island_glyphs.TILE_COLORS.get(key)
        if key == "icon":
            fill = self._accent_color()
        elif own is not None:
            fill, ink = QColor(own).lighter(112 if hovered else 100), QColor(255, 255, 255)
        painter.save()
        if hovered:
            painter.setTransform(self.metro_tilt(key), True)
        painter.setPen(Qt.PenStyle.NoPen)
        # 磁贴四周一圈玻璃阴影（跟着倾斜一起变换，悬停的那块阴影也跟着歪）
        for spread, alpha in _METRO_BLOCK_SHADOW:
            painter.setBrush(QColor(0, 0, 0, alpha))
            painter.drawRect(rect.adjusted(-spread, -spread, spread, spread))
        painter.setBrush(fill)
        painter.drawRect(rect)
        cx, cy = rect.center().x(), rect.center().y()
        if key == "icon":
            icon_pm = self._icon_pixmap_scaled(_ICON_PIXMAP_PX)
            if icon_pm is not None:
                painter.drawPixmap(QPointF(cx - _ICON_PIXMAP_PX / 2.0, cy - _ICON_PIXMAP_PX / 2.0), icon_pm)
            elif not self._icon_image_mode():
                painter.setPen(QColor(255, 255, 255))
                painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, self._icon_text())
        elif key == "usage":
            if self.usage_segment_glyphs():
                self._paint_usage_segments(painter, rect, ink)
            else:
                painter.setPen(ink)
                painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, self._info_text())
        elif key == "link":
            self._paint_link_tile(painter, cx, cy)
        else:
            self._paint_toolbar_icon(painter, key, cx, cy, ink, plain=True)
            if self._unread_color(key) is not None:
                island_glyphs.paint_unread_dot(painter, rect, fill)
        painter.restore()

    def _metro_content_cache(self) -> QPixmap:
        """Metro 的内容层缓存：文字 + 除了「鼠标下那块」以外的所有磁贴。

        鼠标下的那块要跟着光标倾斜，由 ``_paint_capsule`` 每帧现画；缓存键里带着它是哪块，
        光标在块内移动不重建缓存（只重画那一块）。
        """
        tokens = self._metro_tokens()
        _background, primary, secondary = self._style_palette()
        items, _width = self._metro_layout()
        dpr = self.devicePixelRatioF()
        key = ("metro", tuple((k, kind, rect.getRect()) for k, kind, rect in items), self._metro_hover,
               self._character_name(), self._info_text(), self._usage_segments, tuple(self._session_counts),
               self._api_state,
               self._briefing_state, self._personal_state, self._message_count, self._page_buttons, tuple(sorted(tokens.items())),
               self._accent_color().name(), self._icon_text(), self.font().toString(), dpr, self.width(),
               self._icon_pixmap_token)
        if self._content_pixmap is not None and self._content_cache_key == key:
            return self._content_pixmap
        pm = QPixmap(max(1, round(self.width() * dpr)), max(1, round(_CAPSULE_HEIGHT * dpr)))
        pm.setDevicePixelRatio(dpr)
        pm.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pm)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setFont(self.font())
        tones = {f"count{i}": tone for i, (tone, _text) in enumerate(self._session_counts)}
        for k, kind, rect in items:
            if kind == "block":
                if k != self._metro_hover:
                    self._paint_metro_block(painter, k, rect, tokens)
                continue
            if k == "name":
                painter.setPen(primary)
                text = self._character_name()
            elif k == "time":
                painter.setPen(secondary)
                text = self._info_text()
            else:
                tone = tones.get(k, "")
                painter.setPen(QColor(_SESSION_COUNT_COLORS[tone]) if tone in _SESSION_COUNT_COLORS else secondary)
                text = self._session_counts[int(k[5:])][1]
            painter.drawText(rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, text)
        painter.end()
        self._content_pixmap = pm
        self._content_cache_key = key
        return pm

    def _paint_metro_capsule(self, painter: QPainter) -> None:
        """Metro：方角平条（无描边）+ 条底下一圈玻璃阴影，卡片底板也是方角；鼠标下的那块磁贴现画并倾斜。

        阴影跟着果冻形变后的条走；展开卡片时条贴在底板上，不画（与圆角样式同口径）。
        """
        background, _p, _s = self._style_palette()
        if self._mode == "expanded":
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(self._readable_card_background(background))
            painter.drawRect(QRectF(self._panel_rect()))
        painter.save()
        painter.translate(0, self._capsule_top())       # 卡片在上方时胶囊画在窗口底部
        rect, _radius = self._squished_capsule_rect()
        painter.setPen(Qt.PenStyle.NoPen)
        if self._mode != "expanded":
            for spread, dy, alpha in _METRO_BAR_SHADOW:
                painter.setBrush(QColor(0, 0, 0, alpha))
                painter.drawRect(rect.adjusted(-spread, -spread + dy, spread, spread + dy))
        painter.setBrush(background)
        painter.drawRect(rect)
        painter.drawPixmap(0, 0, self._metro_content_cache())
        key = self._metro_hover
        rect = self.metro_blocks().get(key) if key else None
        if key and rect is not None:
            self._paint_metro_block(painter, key, rect, self._metro_tokens())
        painter.restore()

    def _paint_capsule(self, painter: QPainter) -> None:
        if self._metro():
            self._paint_metro_capsule(painter)
            return
        # 展开时先画卡片底板（胶囊下方一整块，圆角连续；内容区遵守同心圆角）
        if self._mode == "expanded":
            panel = QRectF(self._panel_rect())
            background, _p, _s = self._style_palette()
            # 卡片底板走可读性钳制（不随胶囊透明度降下去）
            background = self._readable_card_background(background)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(0, 0, 0, 40))
            painter.drawRoundedRect(panel.translated(0, 2), 18, 18)
            painter.setBrush(background)
            painter.drawRoundedRect(panel, 18, 18)
            painter.setPen(QPen(self._keyline_color(), 1))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(panel.adjusted(0.5, 0.5, -0.5, -0.5), 17.5, 17.5)

        # 胶囊外形：内缩 _CAPSULE_INSET + 果冻形变（只有外形参与 squish）
        painter.save()
        painter.translate(0, self._capsule_top())       # 卡片在上方时胶囊画在窗口底部
        rect, radius = self._squished_capsule_rect()

        # 柔和阴影：底层半透明圆角矩形（跟随形变）
        if self._mode != "expanded":
            shadow = rect.translated(0, 2)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(0, 0, 0, 46))
            painter.drawRoundedRect(shadow, radius, radius)

        # 胶囊主体（白色 / 黑色 / 玻璃质感）；内容层已下沉到 _content_cache，
        # 主/次文字色在这里不再使用
        background, _primary_color, _secondary_color = self._style_palette()
        painter.setBrush(background)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawRoundedRect(rect, radius, radius)
        style = str(self._cfg.get("style") or "dark")
        if style == "glass":
            # 玻璃高光描边，强化“液化玻璃”边缘
            painter.setPen(QPen(QColor(255, 255, 255, 130), 1))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), radius - 0.5, radius - 0.5)
        else:
            # 深色底 key line：在暗壁纸上把轮廓勾出来
            painter.setPen(QPen(self._keyline_color(), 1))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), radius - 0.5, radius - 0.5)

        # 内容层（图标/名称/信息/状态区）：缓存位图 blit——文字逐帧重画是
        # 实测大头（见 _content_cache）；内容绝不参与形变，口径与原"按未
        # 形变静止位绘制"一致
        painter.drawPixmap(0, 0, self._content_cache())
        painter.restore()

    # ------------------------------------------------------------ 显隐休眠
    def hideEvent(self, event) -> None:  # noqa: N802
        """隐藏即休眠：信息轮询/动效/停靠收回/卡片自动收起全部停表，
        隐藏态零定时器空转。"""
        super().hideEvent(event)
        self._info_timer.stop()
        self._topmost_watch.stop()
        self._anim_timer.stop()
        self._dock_back_timer.stop()
        self._card_collapse_timer.stop()

    def showEvent(self, event) -> None:  # noqa: N802
        """重新显示：恢复信息轮询并立即刷新（沉睡期间的内容变化补上），
        几何直接归位（隐藏可能打断了停靠/展开动画）。"""
        super().showEvent(event)
        self._finish_animations()
        self._info_timer.start()
        self._topmost_watch.start()
        self._refresh()
        # 原生窗口此刻已就绪；再延迟一拍重申一次 topmost——show 期间 Qt 还在
        # 收尾窗口排序，它可能覆盖同步那次（口径同 legacy window.py showEvent）
        QTimer.singleShot(0, self, self.reassert_topmost)

    # ------------------------------------------------------------ 悬停
    def enterEvent(self, event) -> None:  # noqa: N802
        # 展开卡片时不悬停放大（整窗缩放会截掉贴边的卡片底板，见 paintEvent）；Metro 不整体放大，
        # 改为鼠标下的那块磁贴倾斜
        self._hover_scale_target = 1.0 if self._mode == "expanded" or self._metro() else 1.02
        if self._mode == "docked" and not self._hover_peek:
            self._dock_back_timer.stop()
            self._hover_peek = True
            self._animate_to(self._target_rect())
        self._ensure_anim_timer()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hover_scale_target = 1.0
        self._set_metro_hover(None, None)
        if self._mode == "docked" and self._hover_peek:
            self._dock_back_timer.start()
        self._ensure_anim_timer()
        super().leaveEvent(event)

    def _dock_back(self) -> None:
        if self._mode == "docked" and self._hover_peek:
            self._hover_peek = False
            self._animate_to(self._target_rect())

    # ------------------------------------------------------------ 鼠标
    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            # 点岛 = 用户明确要它在前（legacy「点击把窗口带回置顶组最前」口径，
            # 只改 z 序不抢键盘焦点）
            self.reassert_topmost()
            self._press_global = event.globalPosition().toPoint()
            # 抓取偏移按**胶囊**的左上角算、并夹进胶囊范围：卡片开在上方时窗口左上角是卡片顶，拖拽
            # 起手先收起、再 move(光标 − 偏移)，按窗口左上角算胶囊会往上跳一个卡片高；按在卡片身体
            # 上起拖，收起后只剩胶囊，让它来到光标下而不是离光标一个卡片远
            offset = self._press_global - (self.pos() + QPoint(0, self._capsule_top()))
            self._drag_offset = QPoint(max(0, min(self._capsule_width() - 1, offset.x())),
                                      max(0, min(_CAPSULE_HEIGHT - 1, offset.y())))
            self._dragging = False
            if self._metro_hover is not None:
                self._metro_pressed = True      # 按下：那块磁贴倾斜得更明显
                self.update()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._press_global is None or event.buttons() & Qt.MouseButton.LeftButton == 0:
            if self._metro():                   # 悬停：鼠标下的那块磁贴朝光标倾斜
                pos = self._capsule_point(event.position())
                key = self._metro_block_at(event.position())
                self._set_metro_hover(key, pos.toPoint() if key else None)
            return
        global_pos = event.globalPosition().toPoint()
        if not self._dragging and (global_pos - self._press_global).manhattanLength() >= QApplication.startDragDistance():
            self._dragging = True
            # 起拖先清几何插值状态（滑出/停靠/归位动画的目标）：否则动画
            # 每 16ms 把窗口拽回目标位，与拖拽 move() 互抢（不跟手/60Hz
            # 抖动，且期间碰撞结算被 _geo_to 守卫全程跳过）。注意不停动画
            # 表：_on_anim_tick 只在 _geo_to 非 None 时插值几何，停表会把
            # squish/kick 弹簧冻在中途
            self._clear_geo_anim()
            self._set_metro_hover(None, None)   # 拖起来就不再倾斜
            if self._mode == "expanded":
                self.collapse_card(animate=False)  # 拖拽起手直接落位，不播收起动画
            if self._mode == "docked":
                # 拖出停靠：进入正常模式跟随光标
                self._mode = "normal"
                self._hover_peek = False
                self._apply_fixed_size()
        if self._dragging and self._drag_offset is not None:
            self.move(global_pos - self._drag_offset)
            self._emit_geometry_changed()
            event.accept()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() != Qt.MouseButton.LeftButton:
            return
        # 选屏按**松手光标**的全局位置，不按窗口左上角：跨屏拖拽的触发带恰等于
        # 抓取偏移量——光标刚过屏缝松手时左上角仍在原屏，按左上角选屏会把整窗
        # 夹回原屏边缘（夹取距离 0 → 就近判定停靠）并落回原屏，用户看到的是
        # "拖过去又弹回来"（issue #154）。光标在哪块屏，岛就落在哪块屏。
        # 心跳 _clamp_to_screen 仍按窗口左上角：跨缝中途夹回所在屏是保守合理
        # 行为，不动。
        screen = self._screen_at(event.globalPosition().toPoint())
        available = screen.availableGeometry() if screen is not None else None
        if not self._dragging:
            if self._mode == "docked" and not self._hover_peek:
                # 细条单击 = 滑出预览（不停留展开卡片，保持轻量）
                self._hover_peek = True
                self._animate_to(self._target_rect())
                self._dock_back_timer.start()
            elif self._briefing_hit(event.position()):
                self.briefing_requested.emit()
            elif self._personal_hit(event.position()):
                self.personal_requested.emit()
            elif self._message_hit(event.position()):
                self._on_bell_clicked()
            elif (page := self._page_hit(event.position())) is not None:
                (self.session_board_requested if page == "board" else self.panorama_requested).emit()
            elif self._usage_hit(event.position()):
                self.usage_dashboard_requested.emit()
            elif self._link_hit(event.position()):
                self.connections_requested.emit()
            elif self._click_action() == "toggle_pet":
                self.clicked.emit()
            else:
                # 肥鱼隐藏时也照常展开卡片（Claude Code 会话、消息记录都在这里），
                # 恢复肥鱼的入口是卡片上的「显示肥鱼」。此前隐藏时单击改弹岛对话
                # 气泡，卡片就点不开了（2026-10-11 按用户要求去掉这条路由）。
                self.expand_card()
        else:
            # 先夹回屏幕再判定停靠：拖出屏外的落点按夹后位置算距离。夹的是整块物理屏
            # （岛可以盖在任务栏上），停靠距离仍按工作区算
            if screen is not None:
                bounds = self._placement_bounds(screen)
                x = max(bounds.left(), min(self.x(), bounds.right() - self.width() + 1))
                y = max(bounds.top(), min(self.y(), bounds.bottom() - self.height() + 1))
                self.move(x, y)
            edge = "none"
            if available is not None and self._edge_dock_enabled():
                # 任务栏 / 系统面板占住的那一边不参与：岛贴着任务栏上沿松手
                # 就停在那儿当完整胶囊，而不是收成细条
                edges = self._dockable_edges(screen)
                edge = dock_edge_for(self.geometry(), available, edges=edges)
                rect = self.geometry()
                logger.info(
                    "灵动岛拖拽落点 (%d,%d)：距四边 top=%d bottom=%d left=%d right=%d"
                    "（阈值 %d，可停靠 %s）→ dock=%s",
                    rect.x(), rect.y(),
                    abs(rect.top() - available.top()),
                    abs(available.bottom() - rect.bottom()),
                    abs(rect.left() - available.left()),
                    abs(available.right() - rect.right()),
                    _DOCK_THRESHOLD, "/".join(sorted(edges)) or "-", edge)
            self._save_dock_edge(edge)
            self._save_position()
            if edge != "none":
                self._mode = "docked"
                self._hover_peek = False
                self._animate_to(self._target_rect())
            elif self._mode == "docked":
                self._mode = "normal"
                self._animate_to(self._target_rect())
        self._press_global = None
        self._drag_offset = None
        self._dragging = False
        if self._metro_pressed:
            self._metro_pressed = False
            self.update()
        self._emit_geometry_changed()
        event.accept()

    # ------------------------------------------------------------ 测试钩子
    def _debug_state(self) -> dict:
        """测试用快照：模式/停靠边/几何动画是否活跃。"""
        return {
            "mode": self._mode,
            "dock_edge": self.dock_edge,
            "hover_peek": self._hover_peek,
            "card_above": self._card_is_above(),
            "animating": self._anim_timer.isActive(),
            "card_visible": self._card_box.isVisible(),
        }
