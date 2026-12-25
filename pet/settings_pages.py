# -*- coding: utf-8 -*-
"""设置窗口的各页：每个能力域放哪些组、每组放哪些行。

控件由 ``settings_pet_controls`` 等建好挂在 ``dialog`` 上，这里只把它们配上标题和说明、摆进页里；
加一行：在它那一组的列表里加一个 ``SettingRow``，
保存那头见 ``settings_form``。

小肥鱼的设置窗口（``config.instance_id`` 非空）只放它自己能设的行，见 ``settings_little_fish``。
"""

from __future__ import annotations

from PySide6.QtWidgets import QVBoxLayout, QWidget

from . import (
    model_services,
    settings_config_backup,
    settings_help,
    settings_little_fish,
    settings_music,
    settings_pet_controls,
    settings_vscode,
)
from .context_menus.registry import MENU_ACTIONS
from .config import DEFAULT_MENU_EASTER_EGG
from .i18n import t
from .settings_dialogue_text import dialogue_label, dialogue_params_hint
from .settings_menu_layout_editor import MenuLayoutEditor
from .settings_moved import moved_row
from .settings_widgets import (
    CollapsibleGroup,
    ModernSelect,
    ResponsiveActionRow,
    SettingRow,
    SettingsSection,
    SettingsTabContainer,
)


def build_domains(dialog) -> dict[str, QWidget]:
    """能力域的中文名 → 那一页的内容；没有东西可放的域不在里面。"""
    domains = {
        "常规": _general(dialog),
        "肥鱼": _pet(dialog),
        "互动": _interaction(dialog),
        "菜单": _menu(dialog),
        # 灵动岛 2026-12-22 整个搬到配置全景（设置表的 island 组），通知同一天（notifications 组）
        "桌面组件": page_content(dialog, [(t("settings.dlg.desktop_capsule_dynamic_island"), [moved_row(dialog, "island")])]),
        "通知": page_content(dialog, [(t("settings.notifications.section"), [moved_row(dialog, "notifications")])]),
        "简报与笔记": _briefing(dialog),
        "自动化与联动": _automation(dialog),
        "语音": _voice(dialog),
    }
    if dialog.include_ai:
        domains["AI 与对话"] = _ai(dialog)
    if settings_little_fish.is_little_fish(dialog.config):
        for name in domains.keys() - settings_little_fish.OWN_DOMAINS:
            domains.pop(name).hide()        # 不进侧栏；控件留着，保存表单还要读
    return domains


def page_content(dialog, sections) -> QWidget:
    """一页（或一个标签页）的内容：若干组竖排。``sections`` 的每一项是 ``(组名, 行)`` 或 ``(组名, 行, 默认收起)``。"""
    content = QWidget(dialog)
    layout = QVBoxLayout(content)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(18)
    for title, rows, *advanced in sections:
        rows = settings_little_fish.own_rows(dialog, rows)
        if rows:
            layout.addWidget(SettingsSection(title, rows, content, advanced=bool(advanced and advanced[0])))
    layout.addStretch(1)
    return content


def _general(dialog) -> QWidget:
    return page_content(dialog, [
        # 语言、窗口与系统（置顶、全屏时隐藏、光标隐藏时穿透、Dock 图标、托盘图标）2026-12-20 搬到配置全景的 general 组
        (t("settings.general.section"), [moved_row(dialog, "general")]),
        (t("settings.dlg.startup"), [
            SettingRow("autostart", t("settings.dlg.start_at_sign"),
                       t("settings.dlg.start_fish_automatically_when_you"), dialog.autostart_check),
        ]),
        (t("settings.config_backup.section"), settings_config_backup.config_backup_rows(dialog)),
    ])


def _pet(dialog) -> QWidget:
    return page_content(dialog, [
        (t("settings.dlg.display"), [
            SettingRow("scale", t("settings.dlg.fish_size"), t("settings.dlg.how_big_fish_appears_desktop"), dialog.scale_combo),
            SettingRow("bubble_text_scale", t("settings.dlg.bubble_text_size"),
                       t("settings.dlg.size_text_bubbles_bubble_font"), dialog.bubble_text_scale_spin),
            SettingRow("pet_opacity", t("settings.dlg.opacity"),
                       t("settings.dlg.overall_transparency_fish_window_100"), dialog.pet_opacity_spin),
        ]),
        (t("settings.dlg.animation_movement"), [
            SettingRow("playback_speed", t("settings.dlg.playback_speed"),
                       t("settings.dlg.how_fast_all_fish_animations"), dialog.speed_select),
            SettingRow("animation_gap", t("settings.dlg.pause_between_actions"),
                       t("settings.dlg.rest_time_between_non_idle"), dialog.gap_spin),
            SettingRow("idle_low_fps", t("settings.dlg.power_saving"),
                       settings_pet_controls.idle_low_fps_hint(), dialog.idle_low_fps_check),
            SettingRow("no_move", t("settings.dlg.stay_put"),
                       t("settings.dlg.pause_fish_automatic_wandering_desktop"), dialog.no_move_check),
        ]),
        (t("settings.dlg.music"), [
            SettingRow("music_sing", t("settings.dlg.sing_along_music"),
                       t("settings.dlg.play_singing_animation_automatically_whe"), dialog.music_sing_check),
            SettingRow("music_lyric", t("settings.dlg.show_lyrics"),
                       t("settings.dlg.show_current_song_lyrics_bubble"), dialog.music_lyric_check),
            SettingRow("music_lyric_lead", t("settings.dlg.lyric_lead_time"),
                       t("settings.dlg.shift_lyrics_relative_audio_positive"), dialog.music_lyric_lead_spin),
            *settings_music.browser_media_rows(dialog),
        ]),
        (t("settings.dlg.drag_fling"), [
            SettingRow("drag_physics", t("settings.dlg.drag_physics"),
                       t("settings.dlg.enable_drag_inertia_gravity_edge"), dialog.drag_physics_check),
            SettingRow("throw_strength", t("settings.dlg.fling_strength"),
                       t("settings.dlg.caps_top_speed_when_fish"), dialog.throw_strength_select),
            SettingRow("slingshot_enabled", t("settings.dlg.slingshot"),
                       t("settings.dlg.while_dragging_fish_right_click"), dialog.slingshot_check),
            SettingRow("lock_position", t("settings.dlg.lock_position"),
                       t("settings.dlg.fish_stays_where_can_t"), dialog.lock_position_check),
            SettingRow("shift_drag", t("settings.dlg.shift_left_drag"),
                       t("settings.dlg.when_you_have_hold_shift"), dialog.shift_drag_check),
        ]),
        (t("settings.dlg.peek_from_edge"), [
            SettingRow("edge_probe", t("settings.dlg.peek_from_edge"),
                       t("settings.dlg.dragged_left_right_screen_edge"), dialog.edge_probe_check),
        ]),
        (t("settings.dlg.spawn_little_fish"), [
            SettingRow("spawn_inherit_size", t("settings.dlg.little_fish_inherit_size"),
                       t("settings.dlg.when_spawned_little_fish_match"), dialog.spawn_inherit_size_check),
            SettingRow("spawn_smaller_than_main", t("settings.dlg.one_size_smaller_than_main"),
                       t("settings.dlg.when_inheriting_size_new_little"), dialog.spawn_smaller_check),
            SettingRow("spawn_scale", t("settings.dlg.little_fish_size"),
                       t("settings.dlg.desktop_size_new_little_fish"), dialog.spawn_scale_combo, stacked=True),
            SettingRow("clear_spawned_pets", t("settings.dlg.close_all_little_fish"),
                       t("settings.dlg.close_every_spawned_little_fish"), dialog.clear_spawned_pets_btn),
        ]),
        # 碰撞音效的开关紧跟碰撞开关，音量随物理参数进「碰撞参数（高级）」（2026-09-17 定稿）
        (t("settings.dlg.multi_fish_collisions"), [
            SettingRow("collision_enabled", t("settings.dlg.collisions"),
                       t("settings.dlg.fish_collide_each_other_physically"), dialog.collision_enabled_check),
            SettingRow("collision_sound_enabled", t("settings.dlg.collision_sound"),
                       t("settings.dlg.play_sound_collisions"), dialog.collision_sound_check),
        ]),
        (t("settings.dlg.collision_parameters_advanced"), [
            SettingRow("collision_restitution", t("settings.dlg.elasticity"),
                       t("settings.dlg.how_much_energy_bounce_keeps"), dialog.collision_restitution_spin),
            SettingRow("collision_friction", t("settings.dlg.friction"),
                       t("settings.dlg.tangential_friction_glancing_hits_0"), dialog.collision_friction_spin),
            SettingRow("collision_mass_scale", t("settings.dlg.mass_multiplier"),
                       t("settings.dlg.weighting_fish_base_mass_0"), dialog.collision_mass_scale_spin),
            SettingRow("collision_impulse_cap", t("settings.dlg.impulse_cap"),
                       t("settings.dlg.most_impulse_single_collision_can"), dialog.collision_impulse_cap_spin),
            SettingRow("collision_sound_volume", t("settings.dlg.collision_volume"),
                       t("settings.dlg.volume_collision_sound"), dialog.collision_sound_volume_spin),
        ], True),
    ])


def _interaction(dialog) -> QWidget:
    """两个同级任务各一个标签：点击与音效、自言自语（周期气泡的台词与配图）。"""
    tabs = SettingsTabContainer(dialog)
    tabs.addTab("click", t("settings.interaction.tab_click"), page_content(dialog, [
        (t("settings.interaction.input"), [
            SettingRow("mouse_through", t("settings.interaction.click_through"),
                       t("settings.interaction.when_fish_ignores_mouse_clicks"), dialog.mouse_through_check),
        ]),
        (t("settings.interaction.click_feedback"), [
            SettingRow("click_sound", t("settings.interaction.click_sound"),
                       t("settings.interaction.play_light_feedback_sound_when"), dialog.click_sound_check),
            SettingRow("click_sound_pack", t("settings.interaction.sound_source"),
                       t("settings.interaction.pick_preset_sound_pack_custom"), dialog.click_sound_picker, stacked=True),
            SettingRow("click_sound_volume", t("settings.interaction.sound_volume"),
                       t("settings.interaction.volume_click_sound"), dialog.click_sound_volume_spin),
            SettingRow("click_sound_preview", t("settings.interaction.preview_sound"),
                       t("settings.interaction.play_currently_selected_click_sound"), dialog.click_sound_preview_btn),
            SettingRow("click_self_talk", t("settings.interaction.self_talk_click"),
                       t("settings.interaction.show_random_self_talk_line"), dialog.click_self_talk_check),
            SettingRow("click_self_talk_speak", t("settings.interaction.read_click_lines_aloud"),
                       t("settings.interaction.when_click_triggers_self_talk"), dialog.click_self_talk_speak_check),
            SettingRow("click_self_talk_precache", t("settings.interaction.pre_cache_lines"),
                       t("settings.interaction.after_saving_synthesize_click_lines"), dialog.self_talk_voice_precache_check),
            SettingRow("click_talk_bindings", t("settings.interaction.lines_click_animations"),
                       t("settings.interaction.give_each_click_animation_its"), dialog.click_talk_bindings_btn),
            SettingRow("golden_spin_click", t("settings.interaction.golden_spin_click"),
                       t("settings.interaction.when_clicking_fish_spins_360"), dialog.golden_spin_click_check),
            SettingRow("golden_spin_direct", t("settings.interaction.spin_without_animation"),
                       t("settings.interaction.when_click_starts_golden_spin"), dialog.golden_spin_direct_check, stacked=True),
        ]),
    ]))
    tabs.addTab("self_talk", t("settings.interaction.tab_self_talk"), page_content(dialog, [
        (t("settings.interaction.self_talk"), [
            SettingRow("self_talk_bubble_style", t("settings.interaction.bubble_style"),
                       t("settings.interaction.bubble_look_position_relative_fish"), dialog.bubble_style_select),
            SettingRow("self_talk", t("settings.interaction.bubble_self_talk"),
                       t("settings.interaction.let_fish_show_random_thought"), dialog.self_talk_check),
            SettingRow("self_talk_duration", t("settings.interaction.display_time"),
                       t("settings.interaction.how_long_each_text_image"), dialog.self_talk_duration_spin),
            SettingRow("self_talk_min", t("settings.interaction.shortest_gap"),
                       t("settings.interaction.shortest_idle_time_between_one"), dialog.min_spin),
            SettingRow("self_talk_max", t("settings.interaction.longest_gap"),
                       t("settings.interaction.longest_idle_time_between_one"), dialog.max_spin),
            SettingRow("self_talk_texts", t("settings.interaction.lines"),
                       t("settings.interaction.one_per_line_leave_blank"), dialog.texts_edit, stacked=True),
            SettingRow("self_talk_images", t("settings.interaction.image_folder"),
                       t("settings.interaction.pick_at_random_from_common"), dialog.self_talk_image_dir_picker, stacked=True),
            SettingRow("self_talk_image_scale", t("settings.interaction.image_size"),
                       t("settings.interaction.scale_images_animations_bubbles_relative"), dialog.self_talk_image_scale_spin),
            SettingRow("self_talk_image_max_edge", t("settings.interaction.image_size_limit"),
                       t("settings.interaction.largest_image_bubble_can_get"), dialog.self_talk_image_max_edge_spin),
            SettingRow("self_talk_image_chance", t("settings.interaction.image_chance"),
                       t("settings.interaction.chance_showing_image_click_timed"), dialog.self_talk_image_chance_spin),
        ]),
    ]))
    return tabs


def _menu(dialog) -> QWidget:
    dialog.menu_template_select = ModernSelect(dialog, width=156)
    dialog.menu_template_select.addItem(t("settings.dlg.new_menu"), "modern")
    dialog.menu_template_select.addItem(t("settings.dlg.legacy_menu"), "legacy")
    dialog.menu_template_select.setCurrentData(str(dialog.config.get("context_menu_template", "modern") or "modern"))
    available = set(MENU_ACTIONS.ids)
    if not dialog.include_ai:
        available.discard("chat")
    dialog.menu_available_actions = frozenset(available)
    enabled = set(available)
    if not dialog.config.get("menu_easter_egg", DEFAULT_MENU_EASTER_EGG).get("enabled", True):
        enabled.discard("ojingjing")
    dialog.menu_layout_editor = MenuLayoutEditor(
        dialog.config.get("context_menu_layout"), dialog, available_actions=available, enabled_actions=enabled)

    tabs = SettingsTabContainer(dialog)
    tabs.addTab("layout", t("settings.dlg.menu_layout"), page_content(dialog, [
        (t("settings.dlg.content_layout"), [
            SettingRow("menu_template", t("settings.dlg.menu_mode"),
                       t("settings.dlg.legacy_menu_only_kept_migration"), dialog.menu_template_select),
            SettingRow("context_menu_layout", t("settings.dlg.menu_layout"),
                       t("settings.dlg.adjust_visibility_order_nesting_edit"), dialog.menu_layout_editor, stacked=True),
        ]),
    ]))
    tabs.addTab("appearance", t("settings.dlg.appearance"), page_content(dialog, [
        (t("settings.dlg.menu_appearance"), [
            SettingRow("menu_theme", t("settings.dlg.color_theme"),
                       t("settings.dlg.follow_system_always_use_light"), dialog.menu_theme_select),
            SettingRow("menu_density", t("settings.dlg.menu_density"),
                       t("settings.dlg.item_height_group_spacing_new"), dialog.menu_density_select),
            SettingRow("menu_radius", t("settings.dlg.corner_radius"),
                       t("settings.dlg.corner_radius_new_right_click"), dialog.menu_radius_select),
            SettingRow("menu_font", t("settings.dlg.ui_font"), t("settings.dlg.font_used_by_new_menu"), dialog.menu_font_select),
            SettingRow("menu_font_size", t("settings.dlg.ui_font_size"),
                       t("settings.dlg.font_size_main_menu_all"), dialog.menu_font_size_select),
            SettingRow("menu_translucent", t("settings.dlg.translucent_menu"),
                       t("settings.dlg.use_translucent_modern_like_floating"), dialog.menu_translucent_check),
            SettingRow("menu_opacity", t("settings.dlg.surface_opacity"),
                       t("settings.dlg.how_much_desktop_shows_through"), dialog.menu_opacity_spin),
        ]),
        (t("settings.dlg.advanced_colors"), [
            SettingRow("light_background", t("settings.dlg.background"),
                       t("settings.dlg.floating_background_light_menu"), dialog.light_background_picker),
            SettingRow("light_foreground", t("settings.dlg.text_color"),
                       t("settings.dlg.main_text_icon_color_light"), dialog.light_foreground_picker),
            SettingRow("light_hover", t("settings.dlg.hover_color"),
                       t("settings.dlg.background_menu_item_under_mouse"), dialog.light_hover_picker),
            SettingRow("dark_background", t("settings.dlg.background"),
                       t("settings.dlg.floating_background_dark_menu"), dialog.dark_background_picker),
            SettingRow("dark_foreground", t("settings.dlg.text_color"),
                       t("settings.dlg.main_text_icon_color_dark"), dialog.dark_foreground_picker),
            SettingRow("dark_hover", t("settings.dlg.hover_color"),
                       t("settings.dlg.background_menu_item_under_mouse"), dialog.dark_hover_picker),
        ], True),
        (t("settings.dlg.easter_egg_entry"), [
            SettingRow("egg_enabled", t("settings.dlg.show_easter_egg"),
                       t("settings.dlg.whether_easter_egg_entry_shows"), dialog.egg_enabled_check),
            SettingRow("egg_title", t("settings.dlg.entry_title"),
                       t("settings.dlg.text_shown_right_round_avatar"), dialog.egg_title_edit),
            SettingRow("egg_hint", t("settings.dlg.right_side_hint"),
                       t("settings.dlg.short_hint_shown_after_mouse"), dialog.egg_hint_edit),
            SettingRow("egg_avatar", t("settings.dlg.avatar_image"),
                       t("settings.dlg.use_absolute_path_common_image"), dialog.egg_avatar_picker),
            SettingRow("egg_image_dir", t("settings.dlg.pop_up_image_folder"),
                       t("settings.dlg.use_absolute_path_each_click"), dialog.egg_image_dir_picker),
        ]),
    ]))
    tabs.setProperty("contentMaxWidth", 1240)
    return tabs


def _ai(dialog) -> QWidget:
    """都搬到配置全景了（2026-12-23），每组一行跳转；模型服务那行翻到使用中的那个（``pet/model_services.py``）。"""
    content = page_content(dialog, [
        (t("settings.dlg.api_list"), [moved_row(dialog, "model_service", group=model_services.blank(),
                                                focus=lambda: model_services.in_use(dialog.config))]),
        (t("settings.chat_persona.section"), [moved_row(dialog, "chat_persona")]),
        (t("settings.chat_look.section"), [moved_row(dialog, "chat_look")]),
        (t("settings.vault.section"), [moved_row(dialog, "vault")]),
    ])
    content.setObjectName("settingsDomain_ai")
    return content


def _briefing(dialog) -> QWidget:
    """定时让 AI 替你读、替你记的功能。都搬到配置全景了，每组一行跳转。"""
    return page_content(dialog, [
        (t("briefing.settings.section"), [moved_row(dialog, "work_briefing")]),
        (t("settings.dlg.slack_watch"), [moved_row(dialog, "slack_watch")]),
        (t("notes.settings.section"), [moved_row(dialog, "work_notes")]),
        (t("personal.settings.section"), [moved_row(dialog, "personal")]),
        (t("distill.settings.section"), [moved_row(dialog, "distill_personal"), moved_row(dialog, "distill_work")]),
    ])


def _voice(dialog) -> QWidget:
    """鱼开口说话（TTS）。都搬到配置全景了。音效不属此域：点击音效在「互动」、碰撞音效在「肥鱼」。"""
    return page_content(dialog, [
        (t("settings.tts.section"), [moved_row(dialog, "tts"), moved_row(dialog, "reading")]),
        (t("settings.dlg.spoken_time"), [moved_row(dialog, "voice_chime")]),
    ])


def _automation(dialog) -> QWidget:
    """顺序：Agent 联动 → VS Code 工作区 → 文案风格与模板 → 这些台词怎么起作用 → 自定义台词 → 待办提醒。"""
    content = QWidget(dialog)
    layout = QVBoxLayout(content)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(18)

    # Agent 联动：提示音效 2026-11-21 搬到配置全景（link_sounds 组），子组里只剩一行跳转
    agent_box = CollapsibleGroup(t("settings.dlg.agent_link"), content, expanded=True)
    agent_box.add_group(t("settings.dlg.sounds"), [moved_row(dialog, "link_sounds")])
    dialog.agent_link_box = agent_box
    layout.addWidget(agent_box)
    layout.addWidget(SettingsSection(t("settings.dlg.vs_code_workspaces"), settings_vscode.workspace_rows(dialog), content))

    layout.addWidget(SettingsSection(t("settings.dlg.voice_style_templates"), [
        SettingRow("dialogue_mode", t("settings.dlg.voice_style"),
                   t("settings.dlg.how_fish_talks_self_talk"), ResponsiveActionRow(dialog.dialogue_mode_select, [dialog.dialogue_adopt_btn])),
        SettingRow("dialogue_scope", t("settings.dlg.lines_custom_mode_only"),
                   t("settings.dlg.who_per_event_lines_below"), dialog.dialogue_scope_select, stacked=True),
        SettingRow("dialogue_template_actions", t("settings.dlg.bubble_text_template_json"),
                   t("settings.dlg.copy_template_every_current_bubble"), dialog.dialogue_template_actions, stacked=True),
    ], content))
    # 固定台词模板 ≠ 对话人设：各自管哪些气泡、存在哪、留空时回退到什么
    dialog.bubble_style_help_section = settings_help.help_section(
        content, "bubble_style_help", t("settings.dlg.bubble_style_help"),
        t("settings.dlg.bubble_style_help_hint"), t("settings.dlg.bubble_style_help_body"))
    layout.addWidget(dialog.bubble_style_help_section)
    # 自定义台词默认收起：不用它的人不该翻过整页文案框；搜索命中时会自动展开
    phrases_box = CollapsibleGroup(t("settings.dlg.custom_lines_per_event"), content)
    phrases_box.add_group(t("settings.dlg.event_bubble_text"), [
        SettingRow(f"dialogue_{key}", dialogue_label(key),
                   t("settings.dlg.leave_blank_use_base_style") + (dialogue_params_hint(key) or t("settings.dlg.none")),
                   edit, stacked=True)
        for key, edit in dialog.dialogue_phrase_edits.items()
    ])
    dialog.dialogue_phrases_box = phrases_box
    settings_pet_controls._apply_dialogue_mode_view(dialog)      # 内置模式 → 折叠框改名并只读显示那套台词
    layout.addWidget(phrases_box)

    layout.addWidget(SettingsSection(t("settings.dlg.do_reminders"), [
        SettingRow("todo_reminder_enabled", t("settings.dlg.do_reminders"),
                   t("settings.dlg.remind_you_time_bubble_desktop"), dialog.todo_reminder_check),
        SettingRow("todo_reminder_lead_minutes", t("settings.dlg.remind_early"),
                   t("settings.dlg.minutes_before_due_time_remind"), dialog.todo_reminder_lead_spin),
    ], content))
    layout.addStretch(1)
    return content
