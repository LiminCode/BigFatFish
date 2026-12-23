# -*- coding: utf-8 -*-
"""灵动岛的图标：用户挑的图怎么收、此刻能选哪几个（2026-10-20 要的，2026-12-22 起在配置全景上改）。

收图、清旧副本、只许选列出来的那几张，都在 ``image_shelf.ImageShelf``。这里只有岛自己的部分：

- 副本缩到 ``MAX_EDGE``：岛不用常驻一张几十 MB 的大图；
- 旧配置里的 emoji（下拉框时代选的）不动它就原样留着，岛照旧会画。

配置值沿用岛早就认的 ``img:<路径>``（``dynamic_island._ICON_IMG_PREFIX``）。
"""
from __future__ import annotations

from .i18n import t
from .image_shelf import ImageShelf

#: 配置目录下放图标副本的子目录
ICON_DIR = "island-icons"
#: 副本的最长边（像素）。岛里图标画 22 逻辑像素，200% 缩放也只要 44
MAX_EDGE = 128
AUTO = "auto"
IMG_PREFIX = "img:"

SHELF = ImageShelf(ICON_DIR, "icon", MAX_EDGE, prefix=IMG_PREFIX)
forget = SHELF.forget


def choices(current) -> tuple:
    """除了默认头像，此刻还能选什么（设置表的 ``live_choices``）。"""
    return tuple((value, _words(value)) for value in SHELF.values(current, AUTO))


def _words(value: str) -> str:
    if not value.startswith(IMG_PREFIX):
        return t("settings.island_icon.emoji")
    return t("settings.island_icon.custom" if SHELF.path_of(value).is_file() else "settings.island_icon.missing")
