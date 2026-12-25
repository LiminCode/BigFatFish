# -*- coding: utf-8 -*-
"""小肥鱼（``--instance slot-N``）的设置窗口：只放真的能给这一只单独设的行。

小肥鱼的窗口写的是它自己的 ``config-slot-N.json``，而运行中的肥鱼只从那里取
``overlay_slot_settings.PER_SLOT_SETTING_KEYS`` 和 ``collision_enabled``；别的键（透明度、鼠标穿透、
菜单、台词、备份……）一律按主配置走，写进去也没人读。所以那些行不出现，每页标题下留一句话指到主肥鱼的设置。

``OWN_ROWS`` 和上面那组键一致，由 ``tests/test_settings_little_fish.py`` 守着。
"""

from __future__ import annotations

from PySide6.QtWidgets import QWidget

from .config import _read_json_dict
from .settings_widgets import SettingRow

#: 行 id → 它改的配置键（「试听」不改设置，用的是同一组音效）
OWN_ROWS = {
    "scale": "scale",
    "bubble_text_scale": "bubble_text_scale",
    "playback_speed": "playback_speed",
    "drag_physics": "drag_physics",
    "throw_strength": "throw_strength",
    "collision_enabled": "collision_enabled",
    "collision_sound_enabled": "collision_sound_enabled",
    "collision_sound_volume": "collision_sound_volume",
    "click_sound": "click_sound_enabled",
    "click_sound_pack": "click_sound_pack",
    "click_sound_volume": "click_sound_volume",
    "click_sound_preview": "click_sound_pack",
    "click_self_talk": "click_show_self_talk",
    "click_self_talk_speak": "self_talk_speak_enabled",
    "self_talk_bubble_style": "self_talk_bubble_style",
    "self_talk": "self_talk_enabled",
    "self_talk_duration": "self_talk_duration_seconds",
    "self_talk_min": "self_talk_min_interval",
    "self_talk_max": "self_talk_max_interval",
    "self_talk_texts": "self_talk_texts",
    "self_talk_images": "self_talk_image_dir",
    "self_talk_image_scale": "self_talk_image_scale",
    "self_talk_image_max_edge": "self_talk_image_max_edge",
    "self_talk_image_chance": "self_talk_image_chance",
}

#: 有这些行的能力域；其余的域整页不出现
OWN_DOMAINS = frozenset({"肥鱼", "互动"})

#: 窗口自己的语言和明暗也只有一份，跟主肥鱼走
_SHARED_LOOK_KEYS = ("ui_language", "context_menu_appearance")


def is_little_fish(config) -> bool:
    return bool(config.instance_id)


def follow_main_look(config) -> None:
    """小肥鱼的配置文件里那份语言和主题是出生时抄的，主肥鱼后来改了它不会跟着变：开窗时换成主配置现在的。"""
    main = _read_json_dict(config.dir / "config.json") or {}
    for key in _SHARED_LOOK_KEYS:
        if key in main:
            config.set(key, main[key])


def own_rows(dialog, rows: list[SettingRow]) -> list[SettingRow]:
    """这扇窗该放的行。主肥鱼：原样；小肥鱼：放不了的行收进一个藏着的容器（保存表单还要读它们的控件）。"""
    if not is_little_fish(dialog.config):
        return rows
    kept = []
    for row in rows:
        if row.setting_id in OWN_ROWS:
            kept.append(row)
        else:
            row.setParent(_shelf(dialog))
    return kept


def _shelf(dialog) -> QWidget:
    shelf = dialog.findChild(QWidget, "hiddenSettingRows")
    if shelf is None:
        shelf = QWidget(dialog)
        shelf.setObjectName("hiddenSettingRows")
        shelf.hide()
    return shelf
