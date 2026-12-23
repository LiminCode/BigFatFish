# -*- coding: utf-8 -*-
"""聊天窗背景主题注册表：每套主题 = 壁纸 + 强调色 + 主体框 + 纱罩。

皮肤资产移植自 dsh 皮肤中心（@linxin666/dsh-client-ui-skin-center）的对应皮肤包，
仅取背景画，配色按其 skin.json 的 accent 适配。
focus: 画面主体框（归一化 x/y/w/h），铺满窗口时保住它。
"""

from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap

THEMES: dict[str, dict] = {
    'whale': {
        'name': '蓝色幻想 · 鲸鱼娘',
        'file': 'whale.jpg',
        'accent': '#4a5fa8',
        'focus': (0.56, 0.04, 0.38, 0.94),  # 主体框（归一化）
        'scrim': (253, 246, 236, 128),
    },
    'whale-v2': {
        'name': '星海鲸裙',
        'file': 'whale-v2.jpg',
        'accent': '#5a7fc8',
        'focus': (0.04, 0.05, 0.42, 0.9),  # 主体框（归一化）
        'scrim': (240, 244, 252, 118),
    },
    'whale-mom': {
        'name': '鲸鱼妈妈',
        'file': 'whale-mom.jpg',
        'accent': '#d9a53c',
        'focus': (0.25, 0.05, 0.5, 0.95),  # 主体框（归一化）：取景偏左，保住对白气泡
        'scrim': (247, 244, 252, 128),
    },
    'whale-song': {
        'name': '鲸吟',
        'file': 'whale-song.jpg',
        'accent': '#4d8fd4',
        'focus': (0.02, 0.05, 0.45, 0.9),  # 主体框（归一化）
        'scrim': (244, 248, 253, 118),
    },
    'furina': {
        'name': '芙宁娜',
        'file': 'furina.jpg',
        'accent': '#4a5fb5',
        'focus': (0.55, 0.1, 0.42, 0.85),  # 主体框（归一化）
        'scrim': (240, 246, 252, 128),
    },
    'harbor': {
        'name': '夕港',
        'file': 'harbor.jpg',
        'accent': '#ff9d5c',
        'focus': (0.45, 0.05, 0.55, 0.95),  # 主体框（归一化）
        'scrim': (253, 244, 236, 138),  # 暮色图偏暗，纱罩略厚
    },
    'cyber-night': {
        'name': '赛博夜城',
        'file': 'cyber-night.jpg',
        'accent': '#00e5ff',
        'focus': (0.25, 0.15, 0.5, 0.7),  # 主体框（归一化）
        'scrim': (10, 14, 28, 110),
    },
    'miku': {
        'name': '电子歌姬',
        'file': 'miku.jpg',
        'accent': '#2e9bff',
        'focus': (0.25, 0.05, 0.5, 0.9),  # 主体框（归一化）
        'scrim': (238, 250, 248, 128),
    },
    'summer': {
        'name': '夏沫琉璃',
        'file': 'summer.jpg',
        'accent': '#2fa5b8',
        'focus': (0.2, 0.2, 0.6, 0.6),  # 主体框（归一化）
        'scrim': (244, 250, 250, 122),
    },
}

def get_theme(key: str) -> dict | None:
    return THEMES.get(key)


def theme_names() -> list[tuple[str, str]]:
    """(key, 显示名) 列表，供设置界面填充下拉框。"""
    return [(key, t['name']) for key, t in THEMES.items()]


def resolve_background_pixmap(config_value: str) -> QPixmap | None:
    """Resolve a built-in theme or an absolute custom image path."""
    value = str(config_value or '').strip()
    if not value:
        return None
    if value.startswith('builtin:'):
        theme = get_theme(value[8:])
        if theme is None:
            return None
        candidates = []
        meipass = getattr(sys, '_MEIPASS', None)
        if meipass:
            candidates.append(Path(meipass) / 'assets' / 'chat' / theme['file'])
        candidates.append(Path(__file__).resolve().parents[2] / 'assets' / 'chat' / theme['file'])
        path = next((candidate for candidate in candidates if candidate.is_file()), None)
    else:
        path = Path(value).expanduser()
    if path is None or not path.is_file():
        return None
    pixmap = QPixmap(str(path))
    return pixmap if not pixmap.isNull() else None


def build_modern_custom_overlay_qss(accent: str, card_opacity: int = 84) -> str:
    """Make the modern workspace surfaces translucent over a custom image."""
    alpha = round(255 * max(10, min(100, int(card_opacity))) / 100)
    return f"""
QFrame#phone-shell, QFrame#chat-main {{ background: transparent; }}
QFrame#deepseek-sidebar {{ background: rgba(248, 250, 253, 218); }}
QFrame#chat-main-header {{ background: rgba(255, 255, 255, 218); }}
QScrollArea#message-scroll,
QScrollArea#message-scroll QWidget#qt_scrollarea_viewport,
QWidget#message-view,
QWidget#message-timeline {{ background: transparent; }}
QFrame#floating-composer {{ background: transparent; }}
QFrame#message-bubble {{ background: transparent; }}
QFrame#message-surface {{
    padding: 12px 16px;
    border: 1px solid rgba(255, 255, 255, 150);
    border-radius: 12px;
    background: rgba(255, 255, 255, {alpha});
}}
QFrame#message-surface[role="user"] {{ background: rgba(235, 242, 252, {alpha}); }}
QFrame#message-surface[state="error"] {{
    border-color: rgba(225, 97, 86, 185);
    background: rgba(255, 239, 237, {alpha});
}}
QFrame#chat-composer {{ background: rgba(255, 255, 255, 232); border-color: {accent}; }}
"""


def scale_background_pixmap(pixmap: QPixmap, width: int, height: int) -> QPixmap:
    """等比放大到铺满窗口，多出来的部分由 ``background_draw_offset`` 决定裁哪边。"""
    return pixmap.scaled(
        max(1, int(width)), max(1, int(height)), Qt.AspectRatioMode.KeepAspectRatioByExpanding,
        Qt.TransformationMode.SmoothTransformation,
    )


def scrim_rgba(theme: dict) -> tuple[int, int, int, int]:
    return theme.get('scrim', (253, 246, 236, 128))


# 无主题（自定义图片背景）时的兜底取景框：画面中央竖条。
DEFAULT_FOCUS = (0.25, 0.0, 0.5, 1.0)


def background_focus_rect(theme: dict | None) -> tuple[float, float, float, float]:
    """背景的主体框（归一化 x/y/w/h）：内置主题用自己的，自定义图片取画面中央。"""
    return tuple((theme or {}).get('focus', DEFAULT_FOCUS))


def background_draw_offset(
    target_x: float, target_y: float, target_w: float, target_h: float,
    scaled_w: float, scaled_h: float,
    focus: tuple[float, float, float, float],
) -> tuple[int, int]:
    """计算背景缩放图的绘制偏移，让主体框完整可见。

    铺满后平移，使 focus 框整体落在窗口内；框比窗口大则居中于主体，
    并始终钳制在图片边界内（不留白边）。
    """
    fx, fy, fw, fh = focus
    sw, sh = scaled_w, scaled_h
    x = target_x + target_w / 2.0 - (fx + fw / 2.0) * sw
    y = target_y + target_h / 2.0 - (fy + fh / 2.0) * sh
    if fw * sw <= target_w:
        x = min(max(x, target_x + target_w - (fx + fw) * sw), target_x - fx * sw)
    if fh * sh <= target_h:
        y = min(max(y, target_y + target_h - (fy + fh) * sh), target_y - fy * sh)
    x = min(max(x, target_x + target_w - sw), float(target_x))
    y = min(max(y, target_y + target_h - sh), float(target_y))
    return int(round(x)), int(round(y))
