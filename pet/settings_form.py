# -*- coding: utf-8 -*-
"""设置窗口的表单 ↔ 配置：把控件上的值收成一个字典，保存时只写用户在这扇窗里动过的项。

窗口开着的时候右键菜单、配置全景也在改设置，控件还停在打开时的旧值上；整张表写回去会把那些改动
盖掉（直接关窗也会保存，所以什么都没动也会盖）。做法：窗口建好、每次存成之后各收一次表单
（``dialog._form_saved``），保存时拿它当底，和现在的表单、刚重读的配置做三方合并。

从 ``modern_settings_dialog`` 拆出来放这里，是因为那个文件有行数预算。
"""

from __future__ import annotations

from . import autostart as autostart_mod
from . import settings_config_backup, settings_vscode
from .config import DEFAULT_SELF_TALK_TEXTS, merge_changes
from .fun_image_popup import oijingjing_image_path, store_fun_asset
from .menu_layout import load_default_menu_layout


def collect(dialog) -> dict:
    """控件上现在的值：``{配置键: 值}``。只读控件，不碰配置。"""
    d = dialog
    talk_range = (d.min_spin.value(), d.max_spin.value())
    texts = [line.strip()[:120] for line in d.texts_edit.toPlainText().splitlines() if line.strip()]
    layout = d.menu_layout_editor.value()
    form = {
        "scale": float(d.scale_combo.currentData()),
        "spawn_inherit_size": d.spawn_inherit_size_check.isChecked(),
        "spawn_smaller_than_main": d.spawn_smaller_check.isChecked(),
        "spawn_scale": float(d.spawn_scale_combo.currentData()),
        "spawn_inherit_dynamic_island": d.spawn_inherit_dynamic_island_check.isChecked(),
        "no_move": d.no_move_check.isChecked(),
        "mouse_through": d.mouse_through_check.isChecked(),
        "drag_physics": d.drag_physics_check.isChecked(),
        "throw_strength": str(d.throw_strength_select.currentData() or "standard"),
        "slingshot_enabled": d.slingshot_check.isChecked(),
        "collision_enabled": d.collision_enabled_check.isChecked(),
        "collision_restitution": d.collision_restitution_spin.value(),
        "collision_friction": d.collision_friction_spin.value(),
        "collision_mass_scale": d.collision_mass_scale_spin.value(),
        "collision_impulse_cap": d.collision_impulse_cap_spin.value(),
        "collision_sound_enabled": d.collision_sound_check.isChecked(),
        "collision_sound_volume": float(d.collision_sound_volume_spin.value()) / 100.0,
        "lock_position": d.lock_position_check.isChecked(),
        "shift_drag": d.shift_drag_check.isChecked(),
        "pet_opacity": int(d.pet_opacity_spin.value()),
        "click_sound_enabled": d.click_sound_check.isChecked(),
        "click_sound_pack": d.click_sound_picker.value(),
        "click_sound_volume": float(d.click_sound_volume_spin.value()) / 100.0,
        "click_show_self_talk": d.click_self_talk_check.isChecked(),
        "self_talk_speak_enabled": d.click_self_talk_speak_check.isChecked(),
        "self_talk_voice_precache_enabled": d.self_talk_voice_precache_check.isChecked(),
        "music_sing_enabled": d.music_sing_check.isChecked(),
        "music_lyric_enabled": d.music_lyric_check.isChecked(),
        "music_lyric_lead_seconds": float(d.music_lyric_lead_spin.value()),
        "golden_spin_on_click": d.golden_spin_click_check.isChecked(),
        "golden_spin_direct": d.golden_spin_direct_check.isChecked(),
        "edge_probe_enabled": d.edge_probe_check.isChecked(),
        "playback_speed": float(d.speed_select.currentData()),
        "animation_gap_seconds": d.gap_spin.value(),
        "idle_low_fps_enabled": d.idle_low_fps_check.isChecked(),
        "self_talk_enabled": d.self_talk_check.isChecked(),
        "self_talk_bubble_style": d.bubble_style_select.currentData(),
        "self_talk_min_interval": min(talk_range),
        "self_talk_max_interval": max(talk_range),
        "self_talk_duration_seconds": d.self_talk_duration_spin.value(),
        "self_talk_texts": texts or list(DEFAULT_SELF_TALK_TEXTS),
        "self_talk_image_dir": d.self_talk_image_dir_picker.text(),
        "self_talk_image_scale": d.self_talk_image_scale_spin.value(),
        "self_talk_image_max_edge": d.self_talk_image_max_edge_spin.value(),
        "self_talk_image_chance": d.self_talk_image_chance_spin.value(),
        "bubble_text_scale": d.bubble_text_scale_spin.value(),
        "dialogue_mode": str(d.dialogue_mode_select.currentData() or "legacy"),
        "dialogue_phrases": _dialogue_phrases(d),
        # 记住上次编辑层：下次打开设置直接回到该 Agent 专属层（未知值回落全局）
        "dialogue_last_scope": str(getattr(d, "_dialogue_scope", "") or ""),
        "todo_reminder_enabled": d.todo_reminder_check.isChecked(),
        "todo_reminder_lead_minutes": int(d.todo_reminder_lead_spin.value()),
        "context_menu_appearance": {
            "theme": d.menu_theme_select.currentData(),
            "density": d.menu_density_select.currentData(),
            "corner_radius": d.menu_radius_select.currentData(),
            "ui_font": d.menu_font_select.currentData(),
            "ui_font_size": d.menu_font_size_select.currentData(),
            "translucent": d.menu_translucent_check.isChecked(),
            "opacity": d.menu_opacity_spin.value(),
            "light_background": d.light_background_picker.text(),
            "light_foreground": d.light_foreground_picker.text(),
            "light_hover": d.light_hover_picker.text(),
            "dark_background": d.dark_background_picker.text(),
            "dark_foreground": d.dark_foreground_picker.text(),
            "dark_hover": d.dark_hover_picker.text(),
        },
        "context_menu_template": d.menu_template_select.currentData(),
        # 和内置默认一样就存 None = 没有覆写
        "context_menu_layout": None if layout.get("nodes") == load_default_menu_layout().get("nodes", []) else layout,
        "menu_easter_egg": {
            "enabled": d.egg_enabled_check.isChecked(),
            "title": d.egg_title_edit.text(),
            "hint": d.egg_hint_edit.text(),
            # 内置 assets 内的路径归一化回相对值，保持 portable（目录移动后仍可用）
            "avatar": store_fun_asset(d.egg_avatar_picker.text(), oijingjing_image_path()),
            "image_dir": store_fun_asset(d.egg_image_dir_picker.text(), oijingjing_image_path().parent),
        },
        "config_backup": settings_config_backup.form_settings(d),
        "vscode_workspaces": settings_vscode.form_settings(d),
    }
    if getattr(d, "music_browser_media_check", None) is not None:       # 只有 Windows 上有这一行
        form["music_browser_media_enabled"] = d.music_browser_media_check.isChecked()
    return form


def _dialogue_phrases(dialog) -> dict:
    """台词的两层：``{"global": 全局, "agents": {Agent: 只属于它的}}``，空的层不留。"""
    dialog._dialogue_flush_scope()
    agents = {str(scope): dialog._dialogue_scope_values(str(scope)) for scope in dialog._dialogue_scope_buffer if scope}
    return {"global": dialog._dialogue_scope_values(""), "agents": {k: v for k, v in agents.items() if v}}


def write_changes(dialog, form: dict) -> None:
    """把 ``form`` 里相对 ``dialog._form_saved`` 动过的项写进 ``dialog.config``（不落盘）。"""
    config, base = dialog.config, dialog._form_saved
    phrases = config.get("dialogue_phrases") or {}
    layered = "global" in phrases or "agents" in phrases
    current = {key: config.get(key) for key in form}
    current["dialogue_phrases"] = phrases if layered else {"global": phrases, "agents": {}}
    for key, value in merge_changes(base, form, current).items():
        if value == current[key]:
            continue
        if key == "dialogue_phrases" and not layered and not value["agents"]:
            value = value["global"]         # 旧的单层存法：没有 Agent 专属台词就还按单层存
        config.set(key, value)
    # 自启的真相在系统里，这个键只记「用户要不要」：没动过开关就跟着系统现在的状态走
    toggled = dialog.autostart_check.isChecked() != dialog._autostart_initial
    config.set("autostart_wanted", dialog.autostart_check.isChecked() if toggled else autostart_mod.is_enabled())
