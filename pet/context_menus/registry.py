"""Action registration and tree rendering for the shared Menu Action Model."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QMenu, QWidgetAction

from ..config import DEFAULT_MENU_EASTER_EGG
from .fun_entry import add_ojingjing_entry
from .icons import custom_file_menu_icon, vector_menu_icon
from .shared import (
    add_action,
    add_agent_link_menu,
    add_autostart,
    add_claude_desktop,
    add_desktop_layout_menu,
    desktop_layout_available,
    add_clear_spawned_pets,
    add_drag_physics,
    add_edge_probe,
    add_golden_spin,
    add_hide_pet,
    add_no_move,
    add_on_top,
    add_page_entry,
    add_lineup_pets,
    add_quit,
    add_rally_pets,
    add_return_corner,
    add_spawn_pet,
    add_submenu,
    add_vscode_workspaces_menu,
    add_wsl_claude_code,
    add_youtube_music,
    build_animation_categories,
    build_character_menu,
    build_size_menu,
    build_speed_menu,
    page_available,
)
from ..i18n import maybe_t, t


#: 动作的中文名（zh 原文；键是内部标识）。显示时经 MENU_ACTIONS.label() 取 menu.action.* 跟随界面语言。
ACTION_LABELS = {
    "ojingjing": "厉害了我的鲸", "chat": "AI 对话",
    "animations_hub": "播放动画", "character": "切换角色", "playback_speed": "播放速率",
    "size": "大小", "drag_physics": "拖动物理", "no_move": "不移动",
    "on_top": "窗口置顶", "autostart": "开机自启",
    "return_corner": "回到右下角", "hide_pet": "隐藏肥鱼",
    "spawn_pet": "生小肥鱼", "clear_spawned_pets": "退出子肥鱼",
    "rally_pets": "护驾", "lineup_pets": "列队",
    "golden_spin": "黄金回旋", "edge_probe": "边缘探头",
    "vscode_workspaces": "VS Code 工作区", "youtube_music": "YouTube Music",
    "claude_desktop": "Claude Desktop", "wsl_claude_code": "Claude Code（WSL）",
    "agent_link": "Agent 联动",
    "desktop_layout": "桌面布局",
    "work_briefing": "工作简报", "personal_briefing": "个人简报", "work_notes": "工作笔记", "slack_watch": "Slack 关注",
    "session_board": "会话看板",
    "memory_distill": "会话记忆蒸馏",
    "todo_panel": "待办提醒",
    "config_panorama": "配置全景",
    "reading_paste": "长文转语音",
    "modern_settings": "肥鱼设置", "quit": "退出",
}


Builder = Callable[[QMenu, object], object]
Availability = Callable[[object], bool]
Enablement = Callable[[object], bool]


ACTION_ICONS = {
    "ojingjing": "pet", "chat": "chat",
    "animations_hub": "play", "character": "character", "playback_speed": "speed",
    "size": "size", "drag_physics": "physics", "no_move": "pause",
    "on_top": "pin", "autostart": "autostart",
    "return_corner": "corner", "hide_pet": "hide",
    "spawn_pet": "spawn", "clear_spawned_pets": "clear",
    "rally_pets": "interaction", "lineup_pets": "interaction",
    "golden_spin": "play", "edge_probe": "corner",
    "vscode_workspaces": "application", "youtube_music": "play",
    "claude_desktop": "sparkle", "wsl_claude_code": "ubuntu",
    "agent_link": "automation",
    "desktop_layout": "screen",
    "work_briefing": "briefing", "personal_briefing": "person", "work_notes": "note", "slack_watch": "slack",
    "session_board": "multi_select",
    "memory_distill": "automation",
    "todo_panel": "todo",
    "config_panorama": "globe",
    "reading_paste": "chat",
    "modern_settings": "settings", "quit": "quit",
    "voice_chime_now": "chat", "voice_chime_toggle": "chat",
    "festival_now": "todo", "festival_toggle": "todo",
}

#: （中文名, 图标值）——中文名是 zh 原文，显示时用 icon_choice_label(值)
CUSTOM_ICON_CHOICES = (
    ("默认图标", "default"), ("无图标", "none"),
    ("对话", "chat"), ("屏幕", "screen"), ("播放", "play"),
    ("角色", "character"), ("速度", "speed"), ("尺寸", "size"),
    ("肥鱼", "pet"), ("交互", "interaction"), ("置顶", "pin"),
    ("隐藏", "hide"), ("应用", "application"), ("余额", "balance"),
    ("清除", "clear"), ("网页", "web"), ("下载", "download"), ("更新", "update"),
    ("自动化", "automation"), ("设置", "settings"), ("待办", "todo"),
)


#: 模板自带子菜单：id →（模板里出现过的中文原名们, 文案键）
SUBMENU_LABEL_KEYS = {
    # 用户在 94b42b7 之前保存的编排里仍是「桌宠控制」，那也是模板原名而不是用户改的名，
    # 同样要跟界面语言走。
    "pet_controls": (("肥鱼控制", "桌宠控制"), "menu.submenu.pet_controls"),
}


def icon_choice_label(value: str) -> str:
    """图标选项在当前语言下的名字。"""
    return t(f"menu.icon.{value}")


@dataclass(frozen=True)
class MenuActionSpec:
    build: Builder
    available: Availability = lambda _pet: True
    enabled: Enablement = lambda _pet: True
    disabled_reason: str = "menu.registry.feature_not_enabled"   # 文案键（或现成文字），显示时 maybe_t


def _callback_available(name: str) -> Availability:
    return lambda pet: callable(getattr(pet, name, None))


def _build_chat(menu, pet):
    return add_action(menu, t("menu.registry.ai_chat"), "chat", pet.on_open_chat, close_on_trigger=True)


def _build_animations(menu, pet):
    submenu = add_submenu(menu, t("menu.registry.play_animation"), "play")
    build_animation_categories(submenu, pet, icons=False, leaf_role_icons=True)
    return submenu


def _build_settings(menu, pet):
    return add_action(menu, t("menu.registry.fish_settings"), "settings", pet.on_open_modern_settings, close_on_trigger=True)


def _build_todo_panel(menu, pet):
    return add_action(menu, t("menu.registry.do_reminders"), "todo", pet.on_open_todo_panel, close_on_trigger=True)


def _build_config_panorama(menu, pet):
    return add_action(menu, t("menu.registry.config_panorama"), "globe", pet.on_open_config_panorama, close_on_trigger=True)


def _build_reading_paste(menu, pet):
    return add_action(menu, t("menu.registry.reading_paste"), "chat", pet.on_open_reading_paste, close_on_trigger=True)


def _build_voice_chime_now(menu, pet):
    return add_action(menu, t("menu.registry.say_time_now"), "chat", pet.on_voice_chime_now, close_on_trigger=True)


def _flag_toggle_spec(key: str, on_label: str, off_label: str, icon: str,
                      callback: str):
    """布尔开关菜单项的规约工厂：按配置当前值翻转标签，点击回回调。

    语音报时开关与节日提醒开关此前逐字同构，这里把「读配置 → 选标签 →
    add_action」收成一处；标签翻转、图标、回调与 close_on_trigger 语义逐点
    不变。注意 `enabled` 只影响展示标签，不影响回调可用性（可用性仍由
    `MenuActionSpec.available` 的 `_callback_available` 判定）。
    """
    def _build(menu, pet):
        cfg = getattr(pet, "cfg", None)
        enabled = bool(cfg.get(key, False)) if cfg is not None else False
        return add_action(
            menu, t(on_label if enabled else off_label), icon,
            getattr(pet, callback), close_on_trigger=True,
        )

    return _build


_build_voice_chime_toggle = _flag_toggle_spec(
    "voice_chime_enabled", "menu.toggle.voice_chime_off", "menu.toggle.voice_chime_on", "chat",
    "on_toggle_voice_chime",
)

_build_festival_toggle = _flag_toggle_spec(
    "festival_reminder_enabled", "menu.toggle.festival_off", "menu.toggle.festival_on", "todo",
    "on_toggle_festival",
)


def _build_festival_now(menu, pet):
    return add_action(menu, t("menu.registry.today_festival"), "todo", pet.on_festival_now, close_on_trigger=True)


class MenuActionRegistry:
    """Resolve capability-aware action IDs and render a resolved menu tree."""

    def __init__(self) -> None:
        self._specs = {
            "ojingjing": MenuActionSpec(
                lambda menu, pet: add_ojingjing_entry(
                    menu, pet.cfg.get("menu_easter_egg", DEFAULT_MENU_EASTER_EGG)
                ),
                enabled=lambda pet: bool(
                    pet.cfg.get("menu_easter_egg", DEFAULT_MENU_EASTER_EGG).get("enabled", True)
                ),
                disabled_reason="menu.registry.easter_egg_entry_turned_off",
            ),
            "chat": MenuActionSpec(_build_chat, _callback_available("on_open_chat")),
            "animations_hub": MenuActionSpec(_build_animations),
            "character": MenuActionSpec(lambda menu, pet: build_character_menu(menu, pet)),
            "playback_speed": MenuActionSpec(lambda menu, pet: build_speed_menu(menu, pet)),
            "size": MenuActionSpec(lambda menu, pet: build_size_menu(menu, pet)),
            "drag_physics": MenuActionSpec(add_drag_physics),
            "no_move": MenuActionSpec(add_no_move),
            "on_top": MenuActionSpec(add_on_top),
            "autostart": MenuActionSpec(lambda menu, pet: add_autostart(menu, pet)),
            "return_corner": MenuActionSpec(add_return_corner),
            "hide_pet": MenuActionSpec(add_hide_pet),
            "spawn_pet": MenuActionSpec(add_spawn_pet, _callback_available("on_spawn_pet")),
            "clear_spawned_pets": MenuActionSpec(
                add_clear_spawned_pets,
                _callback_available("on_clear_spawned_pets"),
            ),
            "rally_pets": MenuActionSpec(
                add_rally_pets,
                _callback_available("on_rally_pets"),
                enabled=lambda pet: bool(getattr(pet, "has_small_pets", False)),
                disabled_reason="menu.registry.no_little_fish_yet",
            ),
            "lineup_pets": MenuActionSpec(
                add_lineup_pets,
                _callback_available("on_lineup_pets"),
                enabled=lambda pet: bool(getattr(pet, "has_small_pets", False)),
                disabled_reason="menu.registry.no_little_fish_yet",
            ),
            "youtube_music": MenuActionSpec(add_youtube_music),
            "claude_desktop": MenuActionSpec(add_claude_desktop),
            "wsl_claude_code": MenuActionSpec(add_wsl_claude_code),
            "vscode_workspaces": MenuActionSpec(add_vscode_workspaces_menu,
                                                _callback_available("open_vscode_workspace")),
            "golden_spin": MenuActionSpec(
                add_golden_spin,
                _callback_available("trigger_golden_spin"),
            ),
            "edge_probe": MenuActionSpec(add_edge_probe),
            "agent_link": MenuActionSpec(add_agent_link_menu),
            "desktop_layout": MenuActionSpec(add_desktop_layout_menu, desktop_layout_available),
            # 浏览器里的页 + 会话记忆蒸馏：壳上挂了控制器才有（shared.PAGE_ENTRIES）
            **{action_id: MenuActionSpec(
                   (lambda menu, pet, action_id=action_id: add_page_entry(menu, pet, action_id)),
                   (lambda pet, action_id=action_id: page_available(pet, action_id)))
               for action_id in ("work_briefing", "personal_briefing", "work_notes", "slack_watch", "session_board",
                                 "memory_distill")},
            "modern_settings": MenuActionSpec(
                _build_settings, _callback_available("on_open_modern_settings")
            ),
            "todo_panel": MenuActionSpec(
                _build_todo_panel, _callback_available("on_open_todo_panel")
            ),
            "config_panorama": MenuActionSpec(
                _build_config_panorama, _callback_available("on_open_config_panorama")
            ),
            "reading_paste": MenuActionSpec(
                _build_reading_paste, _callback_available("on_open_reading_paste")
            ),
            "voice_chime_now": MenuActionSpec(
                _build_voice_chime_now, _callback_available("on_voice_chime_now")
            ),
            "voice_chime_toggle": MenuActionSpec(
                _build_voice_chime_toggle, _callback_available("on_toggle_voice_chime")
            ),
            "festival_now": MenuActionSpec(
                _build_festival_now, _callback_available("on_festival_now")
            ),
            "festival_toggle": MenuActionSpec(
                _build_festival_toggle, _callback_available("on_toggle_festival")
            ),
            "quit": MenuActionSpec(add_quit),
        }

    @property
    def ids(self) -> frozenset[str]:
        return frozenset(self._specs)

    def available_ids(self, pet) -> frozenset[str]:
        return frozenset(
            action_id
            for action_id, spec in self._specs.items()
            if spec.available(pet)
        )

    def enabled_ids(self, pet) -> frozenset[str]:
        return frozenset(
            action_id
            for action_id, spec in self._specs.items()
            if spec.available(pet) and spec.enabled(pet)
        )

    def disabled_reason(self, action_id: str) -> str:
        spec = self._specs.get(action_id)
        return maybe_t(spec.disabled_reason) if spec is not None else t("menu.registry.unavailable_right_now")

    def default_icon(self, action_id: str) -> str:
        return ACTION_ICONS.get(action_id, "")

    def label(self, action_id: str) -> str:
        """动作在当前语言下的名字；表外的 id 原样返回。"""
        return t(f"menu.action.{action_id}") if action_id in ACTION_LABELS else action_id

    def default_label(self, node) -> str:
        """节点不算别名时的名字：模板自带的子菜单（名字还是模板里的中文原文）按界面语言翻译，
        用户自建 / 改过名的子菜单原样；动作节点取 label()。"""
        node_id = str(node.get("id") or "")
        label = str(node.get("label") or "")
        known = SUBMENU_LABEL_KEYS.get(node_id)
        if known is not None and (label == "" or label in known[0]):
            return t(known[1])
        return label or self.label(node_id)

    def icon(self, widget, action_id: str, override=None) -> QIcon:
        """Resolve semantic or local-file presentation with a safe fallback."""
        if isinstance(override, dict) and override.get("kind") == "file":
            custom = custom_file_menu_icon(widget, override)
            if not custom.isNull():
                return custom
            override = None
        if override == "none":
            return QIcon()
        name = str(override or self.default_icon(action_id) or "")
        return vector_menu_icon(widget, name) if name else QIcon()

    def populate(self, menu: QMenu, pet, nodes, *, enabled_actions=None) -> None:
        enabled = frozenset(enabled_actions) if enabled_actions is not None else self.enabled_ids(pet)
        explicit_separators = any(node.get("type") == "separator" for node in nodes)
        previous_section = None
        rendered = 0
        for node in nodes:
            if node.get("type") == "separator":
                if rendered and menu.actions() and not menu.actions()[-1].isSeparator():
                    menu.addSeparator()
                previous_section = None
                continue
            section = node.get("section")
            if (
                not explicit_separators
                and rendered and section and previous_section and section != previous_section
            ):
                menu.addSeparator()
            built = None
            if node.get("type") == "submenu":
                submenu = add_submenu(
                    menu,
                    str(node.get("alias") or self.default_label(node)),
                )
                self.populate(
                    submenu, pet, node.get("children", ()), enabled_actions=enabled,
                )
                built = submenu
                if "icon" in node:
                    submenu.menuAction().setIcon(
                        self.icon(menu, str(node.get("id") or ""), node.get("icon"))
                    )
            else:
                action_id = str(node.get("id") or "")
                spec = self._specs.get(action_id)
                if spec is not None:
                    built = spec.build(menu, pet)
                    action = built.menuAction() if isinstance(built, QMenu) else built
                    alias = str(node.get("alias") or "").strip()
                    if alias and action is not None:
                        action.setText(alias)
                        if isinstance(action, QWidgetAction):
                            widget = action.defaultWidget()
                            setter = getattr(widget, "set_title", None)
                            if callable(setter):
                                setter(alias)
                    if action is not None and "icon" in node:
                        action.setIcon(self.icon(menu, action_id, node.get("icon")))
                    if action is not None and action_id not in enabled:
                        action.setEnabled(False)
                        action.setToolTip(self.disabled_reason(action_id))
                        if isinstance(action, QWidgetAction) and action.defaultWidget() is not None:
                            action.defaultWidget().setEnabled(False)
            rendered += 1
            if section:
                previous_section = section


MENU_ACTIONS = MenuActionRegistry()
