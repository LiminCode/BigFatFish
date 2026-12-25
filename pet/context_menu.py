# -*- coding: utf-8 -*-
"""右键菜单的装配：按 ``context_menu_template`` 选新 / 旧布局，再装样式和交互。

旧版（legacy）给偏好旧交互的人留着；``pet`` 是动作的宿主，产品里是 ``sprite_menu_facade.SpriteMenuFacade``。
"""
from __future__ import annotations

from PySide6.QtWidgets import QMenu

from .context_menus import build_legacy_menu, build_modern_menu
from .context_menus.menu_styles import (
    apply_modern_menu_style,
    install_modern_check_indicators,
)
from .context_menus.menu_styles.common import install_responsive_menu_style, install_stay_open_interaction

TEMPLATE_IDS = ("legacy", "modern")


def normalize_template_id(template_id) -> str:
    """配置里的菜单模板标识；空的、不认识的一律当 ``modern``。"""
    tid = str(template_id or "").strip().lower()
    return tid if tid in TEMPLATE_IDS else "modern"


def populate_context_menu(menu: QMenu, pet) -> str:
    """把菜单填好；返回用的是哪套布局。"""
    template_id = normalize_template_id(pet.cfg.get("context_menu_template", "modern"))
    if template_id == "legacy":
        build_legacy_menu(menu, pet)
    else:
        apply_modern_menu_style(menu, pet.cfg.get("context_menu_appearance", {}) or {})
        build_modern_menu(menu, pet)
        install_modern_check_indicators(menu)
    install_responsive_menu_style(menu)
    install_stay_open_interaction(menu)
    return template_id
