# -*- coding: utf-8 -*-
"""灵动岛那一组设置的读、写（设置表里的 ``island``，2026-12-22 从设置窗口「桌面组件」搬来）。不碰 Qt。

除了名字，都存在 ``dynamic_island`` 这一个键里，归一化就是 ``config._clean_dynamic_island_data``。
**名字是例外**：岛上的名字就是当前角色的显示名（``character_aliases[当前角色]``，右键菜单「重命名当前角色…」改的是同一个值），
不另起一个「岛专用名」，免得同一条鱼有两个名字。所以那一项用 ``Setting.outside`` 单独读写。
"""
from __future__ import annotations

from typing import Any

from .i18n import t

CONFIG_KEY = "dynamic_island"
#: 名字在这一组里叫什么（它不在 ``dynamic_island`` 里，不能和那里的键重名）
NAME = "display_name"
#: 和 ``Config.set_character_alias`` 的截断长度一致
NAME_MAX = 24
INFO_MODES = ("time", "usage_today")
#: ``balance`` 仍认、但 2026-10-14 起不再给选，见 ``old_card``
CARD_SOURCES = ("auto", "claude")
STYLES = ("dark", "light", "glass", "metro")
ACCENTS = ("blue", "green", "purple", "pink", "orange")
CLICK_ACTIONS = ("expand", "toggle_pet")
OPACITY_RANGE = (0.4, 1.0)


def normalize(raw: Any) -> dict:
    """``dynamic_island`` 的生效值，外加名字（没给就是空串 = 用默认名）。``config`` 惰性导入：它会带进 Qt。"""
    from .config import _clean_dynamic_island_data

    name = raw.get(NAME) if isinstance(raw, dict) else ""
    return {**_clean_dynamic_island_data(raw), NAME: str(name or "").strip()[:NAME_MAX]}


def _current_character(config) -> str:
    from . import catalog

    return str(config.get("character") or catalog.DEFAULT_CHARACTER)


def read_name(config) -> str:
    aliases = config.get("character_aliases")
    return str((aliases if isinstance(aliases, dict) else {}).get(_current_character(config)) or "").strip()


def write_name(config, name: str) -> None:
    """只动当前角色那一个名字；空 = 恢复默认。不落盘（``set_character_alias`` 会），由写入链路统一存、存不上统一退。"""
    aliases = config.get("character_aliases")
    aliases = dict(aliases) if isinstance(aliases, dict) else {}
    character = _current_character(config)
    if name:
        aliases[character] = name
    else:
        aliases.pop(character, None)
    config.set("character_aliases", aliases)


def old_card(current: Any) -> tuple:
    """「卡片内容」里只有存着它的人才看得见的那一项：服务商余额。"""
    return (("balance", t("settings.island.card_balance")),) if current == "balance" else ()


def chat_available() -> bool:
    """本构建带不带聊天模块（和 ``app.py`` 里 ChatService 的导入守卫同一个判定）：没有它，「隐藏时在岛上提醒」没有气泡可弹。"""
    try:
        from .chat.service import ChatService  # noqa: F401
    except ImportError as exc:
        if str(getattr(exc, "name", "") or "").startswith("pet.chat"):
            return False
        raise
    return True
