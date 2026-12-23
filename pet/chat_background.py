# -*- coding: utf-8 -*-
"""「交流方式」那一组设置的默认值和清洗，外加对话背景此刻能选哪几个（2026-12-23 从设置窗口搬到配置全景）。

四项都是 config.json 的顶层键，消费者没动：背景和两个不透明度是 ``chat/widgets.py``，系统通知是对话窗口、待办提醒和
肥鱼自己的几句提示。默认值和 ``Config`` 里的那几行一致（``tests/test_settings_chat_look_group.py`` 守着）。

背景的值：空 = 纯色；``builtin:<主题>``；否则是图片的绝对路径。自己的图片由肥鱼弹系统对话框挑（``image_shelf``），
副本放在配置目录的 ``FOLDER``。设置窗口时代手填的路径原样有效。

``normalize_settings`` 不碰 Qt；要 Qt 的两样（收图、主题名单）惰性导入。
"""
from __future__ import annotations

BACKGROUND = "modern_chat_background"
OPACITY_KEYS = {"modern_chat_background_opacity": 100, "modern_chat_card_opacity": 84}
OPACITY_RANGE = (10, 100)
NOTIFY = "system_notifications_enabled"
THEME_PREFIX = "builtin:"
#: 配置目录下放背景副本的子目录
FOLDER = "chat-backgrounds"
#: 副本的最长边（像素）：4K 屏上铺满半屏多的窗口也够清楚
MAX_EDGE = 2560

_shelf = None


def shelf():
    global _shelf
    if _shelf is None:
        from .image_shelf import ImageShelf

        _shelf = ImageShelf(FOLDER, "background", MAX_EDGE, photos=True)
    return _shelf


def forget() -> None:
    shelf().forget()


def _opacity(value, default: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        number = default
    return max(OPACITY_RANGE[0], min(OPACITY_RANGE[1], number))


def normalize_settings(raw) -> dict:
    """顶层键 → 生效值。读不出来的用默认值；别的顶层键不进来。"""
    raw = raw if isinstance(raw, dict) else {}
    notify = raw.get(NOTIFY)
    return {BACKGROUND: str(raw.get(BACKGROUND) or "").strip(),
            **{key: _opacity(raw.get(key), default) for key, default in OPACITY_KEYS.items()},
            NOTIFY: True if notify is None else bool(notify)}


def kind(value: str) -> str:
    """``plain`` / ``theme`` / ``custom``：磁贴上只说是哪一种，不写路径。"""
    return "plain" if not value else "theme" if value.startswith(THEME_PREFIX) else "custom"


def choices(current) -> tuple:
    """除了纯色，此刻还能选什么（设置表的 ``live_choices``）：内置主题、现在用着的图、刚挑的图。"""
    from pathlib import Path

    from .chat.themes import theme_names
    from .i18n import t

    themes = [(f"{THEME_PREFIX}{key}", name) for key, name in theme_names()]
    mine = shelf().values(current, *(value for value, _name in themes))
    return (*themes, *((value, t("settings.chat_look.my_image" if Path(value).expanduser().is_file() else "settings.chat_look.image_missing"))
                       for value in mine))
