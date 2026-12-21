import pytest

from pet.menu_layout import (
    load_default_menu_layout,
    materialize_implicit_separators,
    resolve_menu_layout,
)


def test_modern_default_v1_has_compact_root_and_safety_actions():
    layout = load_default_menu_layout("modern-default-v1")

    assert layout["schema_version"] == 1
    assert layout["layout_id"] == "modern-default-v1"
    assert [node["id"] for node in layout["nodes"]] == [
        "ojingjing",
        "default.separator-profile",
        "rally_pets",
        "lineup_pets",
        "default.separator-fleet",
        "work_briefing",
        "personal_briefing",
        "work_notes",
        "slack_watch",
        "session_board",
        "config_panorama",
        "default.separator-pages",
        "chat",
        "todo_panel",
        "memory_distill",
        "reading_paste",
        "default.separator-interaction",
        "vscode_workspaces",
        "youtube_music",
        "claude_desktop",
        "wsl_claude_code",
        "default.separator-playback",
        "pet_controls",
        "default.separator-pet",
        "agent_link",
        "desktop_layout",
        "voice_chime_now",
        "voice_chime_toggle",
        "festival_now",
        "festival_toggle",
        "default.separator-tools",
        "modern_settings",
        "quit",
    ]
    assert layout["nodes"][-2:] == [
        {"type": "action", "id": "modern_settings", "visible": True, "section": "system"},
        {"type": "action", "id": "quit", "visible": True, "section": "system"},
    ]


def test_legacy_section_boundaries_become_editable_separator_nodes():
    upgraded = materialize_implicit_separators({
        "schema_version": 1,
        "layout_id": "user",
        "nodes": [
            {"type": "action", "id": "chat", "visible": True, "section": "one"},
            {"type": "action", "id": "look_screen", "visible": True, "section": "two"},
        ],
    })

    assert [node["type"] for node in upgraded["nodes"]] == [
        "action", "separator", "action"
    ]
    assert upgraded["nodes"][1]["id"] == "user.separator-1"


def test_invalid_layout_falls_back_to_minimum_safe_menu():
    result = resolve_menu_layout(
        {
            "schema_version": 1,
            "layout_id": "user",
            "nodes": [
                {"type": "action", "id": "quit", "visible": True},
                {"type": "action", "id": "quit", "visible": True},
            ],
        },
        registered_actions={"modern_settings", "quit"},
        available_actions={"modern_settings", "quit"},
    )

    assert result.source == "fallback"
    assert result.diagnostics == ("duplicate-action:quit",)
    assert result.nodes == (
        {"type": "action", "id": "modern_settings", "visible": True},
        {"type": "action", "id": "quit", "visible": True},
    )


def test_user_layout_filters_hidden_unavailable_and_empty_submenus():
    result = resolve_menu_layout(
        {
            "schema_version": 1,
            "layout_id": "user",
            "nodes": [
                {"type": "action", "id": "chat", "visible": False},
                {"type": "action", "id": "look_screen", "visible": True},
                {
                    "type": "submenu",
                    "id": "pet_controls",
                    "label": "肥鱼控制",
                    "visible": True,
                    "children": [
                        {"type": "action", "id": "no_move", "visible": True},
                        {"type": "action", "id": "mouse_through", "visible": True},
                    ],
                },
                {
                    "type": "submenu",
                    "id": "empty_tools",
                    "label": "空工具",
                    "visible": True,
                    "children": [
                        {"type": "action", "id": "balance", "visible": False}
                    ],
                },
                {"type": "action", "id": "modern_settings", "visible": True},
                {"type": "action", "id": "quit", "visible": True},
            ],
        },
        registered_actions={
            "chat",
            "look_screen",
            "no_move",
            "mouse_through",
            "balance",
            "modern_settings",
            "quit",
        },
        available_actions={"no_move", "modern_settings", "quit"},
    )

    assert result.source == "user"
    assert result.diagnostics == ()
    assert result.nodes == (
        {
            "type": "submenu",
            "id": "pet_controls",
            "label": "肥鱼控制",
            "visible": True,
            "children": (
                {"type": "action", "id": "no_move", "visible": True},
            ),
        },
        {"type": "action", "id": "modern_settings", "visible": True},
        {"type": "action", "id": "quit", "visible": True},
    )


def test_layout_preserves_alias_icon_and_explicit_separator_nodes():
    result = resolve_menu_layout(
        {
            "schema_version": 1,
            "layout_id": "user",
            "nodes": [
                {
                    "type": "action",
                    "id": "chat",
                    "visible": True,
                    "alias": "和鲸鱼聊聊",
                    "icon": "screen",
                },
                {"type": "separator", "id": "user.separator-1", "visible": True},
                {"type": "action", "id": "modern_settings", "visible": True},
                {"type": "action", "id": "quit", "visible": True},
            ],
        },
        registered_actions={"chat", "modern_settings", "quit"},
        available_actions={"chat", "modern_settings", "quit"},
    )

    assert result.nodes[0] == {
        "type": "action",
        "id": "chat",
        "visible": True,
        "alias": "和鲸鱼聊聊",
        "icon": "screen",
    }
    assert result.nodes[1] == {
        "type": "separator",
        "id": "user.separator-1",
        "visible": True,
    }


def test_runtime_feature_state_does_not_filter_menu_layout_actions():
    from pet.context_menus.registry import MENU_ACTIONS

    class Config:
        def get(self, key, default=None):
            if key == "menu_easter_egg":
                return {"enabled": False}
            return default

    class Pet:
        cfg = Config()
        on_open_chat = lambda self: None
        on_show_balance = lambda self, parent=None: None
        on_open_modern_settings = lambda self: None
        on_spawn_pet = lambda self: None
        on_rally_pets = lambda self: None
        has_small_pets = False

    pet = Pet()
    assert {"ojingjing", "rally_pets"} <= MENU_ACTIONS.available_ids(pet)
    assert {"ojingjing", "rally_pets"}.isdisjoint(MENU_ACTIONS.enabled_ids(pet))


def test_runtime_menu_renders_alias_icon_separator_and_disabled_item():
    from PySide6.QtWidgets import QApplication, QMenu

    from pet.context_menus.registry import MENU_ACTIONS

    class Config:
        def get(self, key, default=None):
            return default

    class Pet:
        cfg = Config()
        on_open_chat = lambda self: None
        on_open_modern_settings = lambda self: None
        on_rally_pets = lambda self: None
        has_small_pets = False
        request_quit = lambda self: None

    app = QApplication.instance() or QApplication([])
    menu = QMenu()
    nodes = (
        {"type": "action", "id": "chat", "alias": "和鲸鱼聊聊", "icon": "screen"},
        {"type": "separator", "id": "user.separator-1"},
        {"type": "action", "id": "rally_pets"},
    )
    MENU_ACTIONS.populate(menu, Pet(), nodes)

    actions = menu.actions()
    assert actions[0].text() == "和鲸鱼聊聊"
    assert not actions[0].icon().isNull()
    assert actions[1].isSeparator()
    assert actions[2].text() == "护驾"
    assert not actions[2].isEnabled()
    assert actions[2].toolTip() == "还没有小肥鱼"
    menu.close()
    app.processEvents()


def test_menu_editor_customizes_alias_icon_separator_and_shows_runtime_state():
    from PySide6.QtWidgets import QApplication

    from pet.context_menus.registry import MENU_ACTIONS
    from pet.modern_settings_dialog import MenuLayoutEditor

    app = QApplication.instance() or QApplication([])
    editor = MenuLayoutEditor(
        None,
        available_actions=MENU_ACTIONS.ids,
        enabled_actions=MENU_ACTIONS.ids - {"rally_pets"},
    )

    assert [editor.tree.headerItem().text(index) for index in range(3)] == [
        "菜单项", "状态", "位置",
    ]
    rally = editor.item_for_action("rally_pets")
    assert rally is not None
    assert rally.text(1) == "已停用"
    assert rally.flags() & __import__("PySide6").QtCore.Qt.ItemFlag.ItemIsEnabled

    editor.set_item_alias("chat", "和鲸鱼聊聊")
    editor.set_item_icon("chat", "screen")
    editor.insert_separator(after_action_id="chat")

    nodes = editor.value()["nodes"]
    chat_index = next(index for index, node in enumerate(nodes) if node.get("id") == "chat")
    assert nodes[chat_index]["alias"] == "和鲸鱼聊聊"
    assert nodes[chat_index]["icon"] == "screen"
    assert nodes[chat_index + 1]["type"] == "separator"
    editor.close()
    app.processEvents()


def test_layout_restores_required_settings_and_exit_actions():
    result = resolve_menu_layout(
        {
            "schema_version": 1,
            "layout_id": "user",
            "nodes": [
                {"type": "action", "id": "chat", "visible": True},
                {"type": "action", "id": "modern_settings", "visible": False},
            ],
        },
        registered_actions={"chat", "modern_settings", "quit"},
        available_actions={"chat", "modern_settings", "quit"},
    )

    assert result.source == "normalized"
    assert result.diagnostics == (
        "required-action-restored:modern_settings",
        "required-action-restored:quit",
    )
    assert [node["id"] for node in result.nodes if node["type"] != "separator"] == [
        "chat",
        "modern_settings",
        "quit",
    ]


def test_missing_user_layout_resolves_versioned_default():
    registered = {
        "ojingjing",
        "chat",
        "animations_hub",
        "character",
        "playback_speed",
        "size",
        "vscode_workspaces",
        "youtube_music",
        "claude_desktop",
        "wsl_claude_code",
        "drag_physics",
        "no_move",
        "mouse_through",
        "on_top",
        "autostart",
        "return_corner",
        "hide_pet",
        "spawn_pet",
        "clear_spawned_pets",
        "rally_pets",
        "lineup_pets",
        "golden_spin",
        "edge_probe",
        "agent_link",
        "desktop_layout",
        "todo_panel",
        "config_panorama",
        "work_briefing",
        "personal_briefing",
        "work_notes",
        "slack_watch",
        "session_board",
        "memory_distill",
        "reading_paste",
        "voice_chime_now",
        "voice_chime_toggle",
        "festival_now",
        "festival_toggle",
        "modern_settings",
        "quit",
    }

    result = resolve_menu_layout(
        None,
        registered_actions=registered,
        available_actions=registered,
    )

    assert result.source == "default"
    assert result.diagnostics == ()
    assert [node["id"] for node in result.nodes if node["type"] != "separator"] == [
        "ojingjing",
        "rally_pets",
        "lineup_pets",
        "work_briefing",
        "personal_briefing",
        "work_notes",
        "slack_watch",
        "session_board",
        "config_panorama",
        "chat",
        "todo_panel",
        "memory_distill",
        "reading_paste",
        "vscode_workspaces",
        "youtube_music",
        "claude_desktop",
        "wsl_claude_code",
        "pet_controls",
        "agent_link",
        "desktop_layout",
        "modern_settings",
        "quit",
    ]
    # 报时/节日四项在默认模板里 visible: false（2026-09-19 起默认不上菜单，
    # 用户可在菜单编辑器自行加回），resolve 后被过滤，不出现在渲染结果里。
    assert all(
        item not in {node.get("id") for node in result.nodes}
        for item in ("voice_chime_now", "voice_chime_toggle", "festival_now", "festival_toggle")
    )


def test_config_persists_menu_layout_override_without_copying_default(tmp_path):
    from pet.config import Config

    config = Config(tmp_path)
    assert config.get("context_menu_layout") is None

    override = {
        "schema_version": 1,
        "layout_id": "user",
        "nodes": [
            {"type": "action", "id": "modern_settings", "visible": True},
            {"type": "action", "id": "quit", "visible": True},
        ],
    }
    config.set("context_menu_layout", override)
    config.save()

    restored = Config(tmp_path)
    assert restored.get("context_menu_layout") == override


def test_saved_layout_drops_removed_mouse_through_action(tmp_path):
    """2026-09-23：右键菜单去掉「鼠标穿透」，旧布局里的残留节点载入时就地清掉。

    渲染层本来就会丢弃未注册 id（只影响当次显示），但菜单编辑器没有「删除菜单项」
    操作，会把残留节点按「此平台不可用」一直回存下去；入口收敛必须在配置层收口，
    否则旧布局里会永久留着一条幽灵菜单项。
    """
    from pet.config import Config

    config = Config(tmp_path)
    config.set("context_menu_layout", {
        "schema_version": 1,
        "layout_id": "user",
        "nodes": [
            {"type": "action", "id": "modern_settings", "visible": True},
            {
                "type": "submenu", "id": "pet_controls", "label": "肥鱼控制", "visible": True,
                "children": [
                    {"type": "action", "id": "no_move", "visible": True},
                    {"type": "action", "id": "mouse_through", "visible": True},
                ],
            },
            {"type": "action", "id": "quit", "visible": True},
        ],
    })
    config.save()

    nodes = Config(tmp_path).get("context_menu_layout")["nodes"]
    assert [node["id"] for node in nodes] == ["modern_settings", "pet_controls", "quit"]
    assert [child["id"] for child in nodes[1]["children"]] == ["no_move"]


def test_menu_registry_no_longer_registers_mouse_through():
    """入口收敛：右键菜单注册表里不再有「鼠标穿透」，开关只留在设置页与托盘菜单。"""
    from pet.context_menus.registry import MENU_ACTIONS, ACTION_ICONS, ACTION_LABELS

    assert "mouse_through" not in MENU_ACTIONS.ids
    assert "mouse_through" not in ACTION_LABELS
    assert "mouse_through" not in ACTION_ICONS


def test_unknown_schema_uses_safe_fallback_with_migration_diagnostic():
    result = resolve_menu_layout(
        {
            "schema_version": 99,
            "layout_id": "future",
            "nodes": [{"type": "action", "id": "chat", "visible": True}],
        },
        registered_actions={"chat", "modern_settings", "quit"},
        available_actions={"chat", "modern_settings", "quit"},
    )

    assert result.source == "fallback"
    assert result.diagnostics == ("unsupported-schema:99",)
    assert [node["id"] for node in result.nodes] == ["modern_settings", "quit"]


def test_default_layout_populates_real_qmenu_hierarchy(monkeypatch):
    import sys
    from PySide6.QtGui import QPixmap
    from PySide6.QtWidgets import QApplication, QMenu

    from pet import catalog
    from pet.context_menu import populate_context_menu
    from pet.context_menus import shared

    class FakeConfig:
        values = {
            "context_menu_template": "modern",
            "context_menu_layout": None,
            "context_menu_appearance": {"theme": "light"},
            "character": "shenshen",
            "on_top": True,
            "agent_link": {},
            "music_lyric_enabled": True,
        }

        def get(self, key, default=None):
            return self.values.get(key, default)

        def set(self, key, value):
            self.values[key] = value

        def save(self):
            return None

    class FakePet:
        cfg = FakeConfig()
        on_open_chat = lambda self: None
        on_show_balance = lambda self, parent=None: None
        on_open_modern_settings = lambda self: None
        on_spawn_pet = lambda self: None
        idles = ["待机"]
        turns = moves = clicks = acts = []
        playback_speed = scale = 1.0
        drag_physics = no_move = mouse_through = False

        def icon_pixmap(self, size=64):
            pixmap = QPixmap(size, size)
            pixmap.fill()
            return pixmap

        def __getattr__(self, _name):
            return lambda *args, **kwargs: None

    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(shared.autostart_mod, "is_enabled", lambda: False)
    monkeypatch.setattr(catalog, "list_available_characters", lambda: ["shenshen"])
    menu = QMenu()

    populate_context_menu(menu, FakePet())

    root = [action.text() for action in menu.actions() if not action.isSeparator()]
    # 浏览器里的四张页 + 会话记忆蒸馏：这个假宠没挂控制器，整项不出现；配置全景（第五张页）在第一组
    expected_root = [
        "厉害了我的鲸",
        "护驾",
        "列队",
        "配置全景",
        "AI 对话",
        "待办提醒",
        "长文转语音",
        "VS Code 工作区",
        "YouTube Music",
        "Claude Desktop",
        "Claude Code（WSL）",
        "肥鱼控制",
        "Agent 联动",
        "肥鱼设置",
        "退出",
    ]
    # 报时/节日四项默认不在菜单上（模板 visible: false，2026-09-19 起）
    assert root == expected_root
    rendered = ["|" if action.isSeparator() else action.text() for action in menu.actions()]
    expected_rendered = [
        "厉害了我的鲸", "|",
        "护驾", "列队", "|",
        "配置全景", "|",
        "AI 对话", "待办提醒", "长文转语音", "|",
        "VS Code 工作区", "YouTube Music",
        "Claude Desktop", "Claude Code（WSL）", "|",
        "肥鱼控制", "|",
        "Agent 联动", "|",
        "肥鱼设置", "退出",
    ]
    # （报时/节日四项默认 visible: false，不渲染）
    assert rendered == expected_rendered
    pet_controls = next(action.menu() for action in menu.actions() if action.text() == "肥鱼控制")
    assert [action.text() for action in pet_controls.actions() if not action.isSeparator()] == [
        "播放动画",
        "切换角色",
        "播放速率",
        "大小",
        "拖动物理",
        "不移动",
        "窗口置顶",
        "开机自启",
        "回到右下角",
        "隐藏肥鱼",
        "生小肥鱼",
        "退出子肥鱼",
        "黄金回旋",
        "边缘探头",
    ]
    # 「工具与帮助」（最后只剩「GitHub 项目页」）2026-11-18 整个删掉
    assert all(action.text() != "工具与帮助" for action in menu.actions())
    menu.close()
    app.processEvents()


def test_settings_menu_editor_commits_visibility_draft(tmp_path, monkeypatch):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication

    from pet import modern_settings_dialog as settings_mod
    from pet.config import Config
    from pet.context_menus.registry import MENU_ACTIONS
    from pet.modern_settings_dialog import ModernSettingsDialog

    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(settings_mod.autostart_mod, "is_enabled", lambda: False)
    config = Config(tmp_path)
    dialog = ModernSettingsDialog(config, include_ai=False)

    sidebar_labels = [dialog.sidebar.item(i).text() for i in range(dialog.sidebar.count())]
    assert "菜单" in sidebar_labels
    chat_item = dialog.menu_layout_editor.item_for_action("chat")
    assert chat_item is not None
    chat_item.setCheckState(0, Qt.CheckState.Unchecked)
    assert Config(tmp_path).get("context_menu_layout") is None
    dialog.save_exit_button.click()

    restored = Config(tmp_path)
    result = resolve_menu_layout(
        restored.get("context_menu_layout"),
        registered_actions=MENU_ACTIONS.ids,
        available_actions=MENU_ACTIONS.ids,
    )
    assert "chat" not in [node["id"] for node in result.nodes]
    app.processEvents()


def test_settings_menu_editor_moves_action_into_submenu_without_dragging(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication

    from pet import modern_settings_dialog as settings_mod
    from pet.config import Config
    from pet.modern_settings_dialog import ModernSettingsDialog

    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(settings_mod.autostart_mod, "is_enabled", lambda: False)
    dialog = ModernSettingsDialog(Config(tmp_path), include_ai=False)
    editor = dialog.menu_layout_editor
    editor.tree.setCurrentItem(editor.item_for_action("playback_speed"))
    editor.move_menu.aboutToShow.emit()
    next(action for action in editor.move_menu.actions() if action.data() == "pet_controls").trigger()
    dialog.save_exit_button.click()

    nodes = Config(tmp_path).get("context_menu_layout")["nodes"]
    pet_controls = next(node for node in nodes if node["id"] == "pet_controls")
    assert [child["id"] for child in pet_controls["children"]][-1] == "playback_speed"
    app.processEvents()


def test_menu_editor_reorders_and_promotes_actions_with_button_controls():
    from PySide6.QtWidgets import QApplication

    from pet.modern_settings_dialog import MenuLayoutEditor

    app = QApplication.instance() or QApplication([])
    editor = MenuLayoutEditor(None)
    root_ids = [node["id"] for node in editor.value()["nodes"]]
    editor.tree.setCurrentItem(editor.item_for_action("chat"))
    editor.move_down_action.trigger()
    reordered_ids = [node["id"] for node in editor.value()["nodes"]]
    chat_index = root_ids.index("chat")
    assert reordered_ids[chat_index : chat_index + 2] == ["todo_panel", "chat"], "往下挪一格：越过待办提醒"

    promoted = editor.item_for_action("drag_physics")
    editor.tree.setCurrentItem(promoted)
    editor.move_menu.aboutToShow.emit()
    next(action for action in editor.move_menu.actions() if action.data() == "__root__").trigger()

    assert promoted.parent() is None
    assert editor.value()["nodes"][-1]["id"] == "drag_physics"
    assert editor.preview.topLevelItem(editor.preview.topLevelItemCount() - 1).text(0) == "拖动物理"
    editor.close()
    app.processEvents()


def test_menu_editor_reset_restores_the_versioned_default():
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication

    from pet.modern_settings_dialog import MenuLayoutEditor

    app = QApplication.instance() or QApplication([])
    editor = MenuLayoutEditor(None)
    editor.item_for_action("chat").setCheckState(0, Qt.CheckState.Unchecked)
    editor.tree.setCurrentItem(editor.item_for_action("drag_physics"))
    editor.move_menu.aboutToShow.emit()
    next(action for action in editor.move_menu.actions() if action.data() == "__root__").trigger()

    editor.reset_action.trigger()

    assert editor.value()["nodes"] == load_default_menu_layout()["nodes"]
    editor.close()
    app.processEvents()


def test_settings_menu_editor_creates_named_submenu(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication, QInputDialog

    from pet import modern_settings_dialog as settings_mod
    from pet.config import Config
    from pet.modern_settings_dialog import ModernSettingsDialog

    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(settings_mod.autostart_mod, "is_enabled", lambda: False)
    monkeypatch.setattr(QInputDialog, "getText", lambda *args, **kwargs: ("常用操作", True))
    dialog = ModernSettingsDialog(Config(tmp_path), include_ai=False)

    dialog.menu_layout_editor.new_submenu_action.trigger()

    user_submenus = [
        node for node in dialog.menu_layout_editor.value()["nodes"]
        if node["type"] == "submenu" and node["id"].startswith("user.")
    ]
    assert [(node["label"], node["children"]) for node in user_submenus] == [
        ("常用操作", [])
    ]
    dialog.reject()
    app.processEvents()


def test_menu_editor_confirms_before_deleting_submenu_and_preserves_children(monkeypatch):
    from PySide6.QtWidgets import QApplication, QMessageBox

    from pet.menu_layout import load_default_menu_layout
    from pet.modern_settings_dialog import MenuLayoutEditor

    app = QApplication.instance() or QApplication([])
    layout = load_default_menu_layout()
    chat = next(node for node in layout["nodes"] if node["id"] == "chat")
    layout["nodes"].remove(chat)
    layout["nodes"].insert(1, {
        "type": "submenu", "id": "user.work", "label": "工作",
        "visible": True, "children": [chat],
    })
    editor = MenuLayoutEditor(layout)
    submenu = editor.tree.topLevelItem(1)
    editor.tree.setCurrentItem(submenu)

    monkeypatch.setattr(
        QMessageBox, "question",
        lambda *args, **kwargs: QMessageBox.StandardButton.Cancel,
    )
    editor.delete_submenu_action.trigger()
    assert any(node["id"] == "user.work" for node in editor.value()["nodes"])

    monkeypatch.setattr(
        QMessageBox, "question",
        lambda *args, **kwargs: QMessageBox.StandardButton.Yes,
    )
    editor.delete_submenu_action.trigger()
    nodes = editor.value()["nodes"]
    assert all(node["id"] != "user.work" for node in nodes)
    assert nodes[1]["id"] == "chat"
    editor.close()
    app.processEvents()


def test_menu_editor_removes_submenu_after_its_last_item_moves_out():
    from PySide6.QtWidgets import QApplication

    from pet.menu_layout import load_default_menu_layout
    from pet.modern_settings_dialog import MenuLayoutEditor

    app = QApplication.instance() or QApplication([])
    layout = load_default_menu_layout()
    chat = next(node for node in layout["nodes"] if node["id"] == "chat")
    layout["nodes"].remove(chat)
    layout["nodes"].insert(1, {
        "type": "submenu", "id": "user.work", "label": "工作",
        "visible": True, "children": [chat],
    })
    editor = MenuLayoutEditor(layout)
    editor.tree.setCurrentItem(editor.item_for_action("chat"))
    editor.move_menu.aboutToShow.emit()
    root_action = next(
        action for action in editor.move_menu.actions()
        if action.text() == "根菜单"
    )
    root_action.trigger()

    nodes = editor.value()["nodes"]
    assert all(node["id"] != "user.work" for node in nodes)
    assert any(node["id"] == "chat" for node in nodes)
    editor.close()
    app.processEvents()


def test_menu_editor_drag_model_cleanup_removes_the_emptied_source_submenu():
    from PySide6.QtWidgets import QApplication

    from pet.menu_layout import load_default_menu_layout
    from pet.modern_settings_dialog import MenuLayoutEditor

    app = QApplication.instance() or QApplication([])
    layout = load_default_menu_layout()
    chat = next(node for node in layout["nodes"] if node["id"] == "chat")
    layout["nodes"].remove(chat)
    layout["nodes"].insert(1, {
        "type": "submenu", "id": "user.drag", "label": "拖拽来源",
        "visible": True, "children": [chat],
    })
    editor = MenuLayoutEditor(layout)
    submenu = editor.tree.topLevelItem(1)
    moved = submenu.takeChild(0)
    editor.tree.addTopLevelItem(moved)
    app.processEvents()

    assert all(node["id"] != "user.drag" for node in editor.value()["nodes"])
    assert any(node["id"] == "chat" for node in editor.value()["nodes"])
    editor.close()
    app.processEvents()


def test_user_layout_rejects_nested_submenus_beyond_one_level():
    result = resolve_menu_layout(
        {
            "schema_version": 1,
            "layout_id": "user",
            "nodes": [{
                "type": "submenu",
                "id": "user.outer",
                "label": "外层",
                "visible": True,
                "children": [{
                    "type": "submenu",
                    "id": "user.inner",
                    "label": "内层",
                    "visible": True,
                    "children": [
                        {"type": "action", "id": "chat", "visible": True}
                    ],
                }],
            }],
        },
        registered_actions={"chat", "modern_settings", "quit"},
        available_actions={"chat", "modern_settings", "quit"},
    )

    assert result.source == "fallback"
    assert result.diagnostics == ("submenu-depth-exceeded:user.inner",)
    assert [node["id"] for node in result.nodes] == ["modern_settings", "quit"]


def test_settings_sidebar_uses_stable_domains_and_owns_representative_rows(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication

    from pet import modern_settings_dialog as settings_mod
    from pet.config import Config
    from pet.modern_settings_dialog import ModernSettingsDialog, SettingRow

    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(settings_mod.autostart_mod, "is_enabled", lambda: False)
    dialog = ModernSettingsDialog(Config(tmp_path), include_ai=True)
    # 2026-09-19 新增「文件识别」域（拖文件解读，settings_file_interpret）。
    expected = ["常规", "肥鱼", "互动", "菜单", "桌面组件", "通知", "AI 与对话", "简报与笔记", "自动化与联动", "语音"]
    assert [dialog.sidebar.item(i).text() for i in range(dialog.sidebar.count())] == expected

    def owner(setting_id):
        row = dialog.findChild(SettingRow, f"settingRow_{setting_id}")
        return next(expected[index] for index in range(dialog.pages.count()) if dialog.pages.widget(index).isAncestorOf(row))

    assert owner("mouse_through") == "互动"
    # 台词自动预缓存必须留在「互动」域的「点击反馈」组：它的 setting_id 用 click_
    # 前缀才会被 claim_prefix("click_") 认领，否则掉进「待分类（开发期）」——这正是
    # 本功能第一版踩过的坑（全量测试因此红了一条）。
    assert owner("click_self_talk_precache") == "互动"
    # 配图概率属于「自言自语」组（必须是显式 claim 的成员，否则掉进「待分类」）。
    assert owner("self_talk_image_chance") == "互动"
    assert owner("menu_theme") == "菜单"
    assert owner("dynamic_island_enabled") == "桌面组件"
    assert owner("api_url") == "AI 与对话"
    assert owner("voice_chime_moved") == "语音"
    assert owner("music_lyric") == "肥鱼"
    assert "待分类（开发期）" not in [
        label.text() for label in dialog.findChildren(settings_mod.QLabel)
    ]
    dialog.reject()
    app.processEvents()


def test_voice_chime_and_festival_moved_to_panorama_leave_one_jump_row_each(tmp_path, monkeypatch):
    """语音报时、节日提醒 2026-12-20 搬到配置全景（ADR 0014：一项设置一个编辑入口）：设置窗口里这两组的控件
    一个不剩，「语音」域里各留一行「搬到配置全景了」，按钮经指令通道请主进程打开配置全景并翻到那一组；
    这扇窗保存时不再写 voice_chime_* / festival_* 的任何一个键（页面刚改的值不会被盖回去）。"""
    from PySide6.QtWidgets import QApplication

    from pet import modern_settings_dialog as settings_mod
    from pet import overlay_settings_command as command
    from pet import settings_table
    from pet.config import Config
    from pet.modern_settings_dialog import ModernSettingsDialog, SettingRow

    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(settings_mod.autostart_mod, "is_enabled", lambda: False)
    config = Config(tmp_path)
    dialog = ModernSettingsDialog(config, include_ai=True)
    try:
        labels = [dialog.sidebar.item(i).text() for i in range(dialog.sidebar.count())]
        voice_page = dialog.pages.widget(labels.index("语音"))
        names = {row.objectName() for row in dialog.findChildren(SettingRow)}
        assert {n for n in names if n.startswith(("settingRow_voice_chime", "settingRow_festival"))} == \
            {"settingRow_voice_chime_moved", "settingRow_festival_moved"}
        assert not hasattr(dialog, "voice_chime_page") and not hasattr(dialog, "festival_page")
        sent = []
        monkeypatch.setattr(command, "write_command", lambda directory, name, **extra: sent.append((name, extra)) or True)
        for group_id in ("tts", "voice_chime", "festival"):
            row = dialog.findChild(SettingRow, f"settingRow_{group_id}_moved")
            assert row is not None and voice_page.isAncestorOf(row), group_id
            getattr(dialog, f"{group_id}_open_panorama").click()
        assert sent == [(command.CMD_OPEN_PANORAMA, {"focus": group_id}) for group_id in ("tts", "voice_chime", "festival")]

        # 另一头（页面）刚把这两组改了：这扇窗保存时不许把它们写回自己打开时的旧值
        owned = [key for group_id in ("voice_chime", "festival") for key in settings_table.group(group_id).normalize({})]
        written = []
        original = config.set
        monkeypatch.setattr(config, "set", lambda key, value: (written.append(key), original(key, value))[1])
        assert dialog._write_config()
        assert written and not set(written) & set(owned)
    finally:
        dialog.reject()
        app.processEvents()


def test_language_and_window_settings_moved_to_panorama_leave_one_jump_row(tmp_path, monkeypatch):
    """语言、窗口与系统 2026-12-20 搬到配置全景（general 组）：「常规」域里这几项的控件一个不剩，留一行跳转；
    这扇窗保存时不再写那 7 个顶层键；照旧名字搜（「窗口置顶」「托盘图标」）落到跳转行上。开机自启、配置备份还在这里。"""
    from PySide6.QtWidgets import QApplication

    from pet import modern_settings_dialog as settings_mod
    from pet import overlay_settings_command as command
    from pet import settings_table
    from pet.config import Config
    from pet.modern_settings_dialog import ModernSettingsDialog, SettingRow

    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(settings_mod.autostart_mod, "is_enabled", lambda: False)
    config = Config(tmp_path)
    dialog = ModernSettingsDialog(config, include_ai=True)
    try:
        labels = [dialog.sidebar.item(i).text() for i in range(dialog.sidebar.count())]
        general_page = dialog.pages.widget(labels.index("常规"))
        names = {row.objectName() for row in dialog.findChildren(SettingRow)}
        gone = {"ui_language", "on_top", "auto_hide_fullscreen", "cursor_hidden_passthrough", "stream_capture", "dock_icon",
                "tray_icon"}
        assert not {f"settingRow_{key}" for key in gone} & names
        for attribute in ("ui_language_select", "on_top_check", "auto_hide_fullscreen_check", "cursor_hidden_passthrough_check",
                          "stream_capture_check", "dock_icon_check", "tray_icon_picker"):
            assert not hasattr(dialog, attribute), attribute
        row = dialog.findChild(SettingRow, "settingRow_general_moved")
        assert row is not None and general_page.isAncestorOf(row) and "语言、窗口与系统" in row.hint_label.text()
        for kept in ("settingRow_autostart", "settingRow_config_backup_auto"):
            assert general_page.isAncestorOf(dialog.findChild(SettingRow, kept)), kept
        sent = []
        monkeypatch.setattr(command, "write_command", lambda directory, name, **extra: sent.append((name, extra)) or True)
        dialog.general_open_panorama.click()
        assert sent == [(command.CMD_OPEN_PANORAMA, {"focus": "general"})]

        for query in ("窗口置顶", "托盘图标", "全屏时自动隐藏"):
            dialog.search_edit.setText(query)
            app.processEvents()
            assert dialog.sidebar.currentItem().text() == "常规", query
            assert [r.objectName() for r in dialog._search_matches] == ["settingRow_general_moved"], query
        dialog.search_edit.setText("界面语言")          # 别的域里也有带「语言」的行，这里只要求跳转行在命中里
        app.processEvents()
        assert "settingRow_general_moved" in [r.objectName() for r in dialog._search_matches]
        dialog.search_edit.setText("")

        owned = list(settings_table.group("general").normalize({}))
        written = []
        original = config.set
        monkeypatch.setattr(config, "set", lambda key, value: (written.append(key), original(key, value))[1])
        assert dialog._write_config()
        assert written and not set(written) & set(owned)
    finally:
        dialog.reject()
        app.processEvents()


def test_searching_a_moved_voice_setting_by_its_old_name_lands_on_the_jump_row(tmp_path, monkeypatch):
    """搜「报时频率」这类搬走了的设置名：跳到「语音」域里那一组的跳转行（搜索别名 = 那一组每一项的标题）。"""
    from PySide6.QtWidgets import QApplication

    from pet import modern_settings_dialog as settings_mod
    from pet.config import Config
    from pet.modern_settings_dialog import ModernSettingsDialog

    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(settings_mod.autostart_mod, "is_enabled", lambda: False)
    dialog = ModernSettingsDialog(Config(tmp_path), include_ai=True)
    try:
        for query, row_name in (("报时频率", "settingRow_voice_chime_moved"), ("提醒方式", "settingRow_festival_moved"),
                                ("语速", "settingRow_tts_moved")):
            dialog.search_edit.setText(query)
            app.processEvents()
            assert dialog.sidebar.currentItem().text() == "语音", query
            assert [row.objectName() for row in dialog._search_matches] == [row_name], query
        assert dialog.search_status.text() == "1/1 · 设置在哪"
    finally:
        dialog.reject()
        app.processEvents()


def _section_of(dialog, settings_mod, setting_id):
    """返回某个设置行所属的 SettingsSection（域重构后行会被 reparent 进共享卡片）。"""
    from pet.modern_settings_dialog import SettingRow

    row = dialog.findChild(SettingRow, f"settingRow_{setting_id}")
    assert row is not None, f"{setting_id} 行必须存在"
    parent = row.parentWidget()
    while parent is not None and not isinstance(parent, settings_mod.SettingsSection):
        parent = parent.parentWidget()
    assert parent is not None, f"{setting_id} 必须落在某个 SettingsSection 内"
    return parent


def _section_title(section) -> str:
    if section.toggle is not None:  # 高级组（默认收起）标题在 disclosure 按钮上
        return section.toggle.text()
    from pet import modern_settings_dialog as settings_mod

    label = section.findChild(settings_mod.QLabel, "sectionTitle")
    assert label is not None
    return label.text()


def test_voice_domain_owns_only_tts_rows(tmp_path, monkeypatch):
    """「语音」域按 2026-09-17 定稿口径只收鱼开口说话（TTS）类设置：声音、语音报时、节日提醒三组——
    2026-12-20 起三组都在配置全景上改，这里每组只剩一行跳转。

    音效类不属此域：点击音效回「互动 · 点击反馈」、碰撞音效回「肥鱼」碰撞组
    （见下面两个用例），Agent 提示音效仍留在 Agent 联动折叠框。
    """
    from PySide6.QtWidgets import QApplication

    from pet import modern_settings_dialog as settings_mod
    from pet.config import Config
    from pet.modern_settings_dialog import ModernSettingsDialog, SettingRow

    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(settings_mod.autostart_mod, "is_enabled", lambda: False)
    dialog = ModernSettingsDialog(Config(tmp_path), include_ai=True)
    try:
        labels = [dialog.sidebar.item(i).text() for i in range(dialog.sidebar.count())]
        voice_page = dialog.pages.widget(labels.index("语音"))
        automation_page = dialog.pages.widget(labels.index("自动化与联动"))

        all_rows = dialog.findChildren(SettingRow)
        moved = [r for r in all_rows if r.objectName() in ("settingRow_tts_moved", "settingRow_voice_chime_moved",
                                                          "settingRow_festival_moved")]
        assert len(moved) == 3
        for item in moved:
            assert voice_page.isAncestorOf(item), f"{item.objectName()} 必须在「语音」域"
            assert not automation_page.isAncestorOf(item), f"{item.objectName()} 仍残留在「自动化与联动」域"
        assert set(voice_page.findChildren(SettingRow)) == set(moved), "「语音」域里除了三行跳转没有别的行"

        section_titles = [
            label.text()
            for label in voice_page.findChildren(settings_mod.QLabel, "sectionTitle")
        ]
        assert section_titles == ["语音", "语音报时", "节日提醒"]

        # 音效类三组都不在「语音」域（各自回原功能分组，行本身仍照常存在）。
        for setting_id in (
            "click_sound",
            "click_sound_pack",
            "click_sound_volume",
            "click_sound_preview",
            "collision_sound_enabled",
            "collision_sound_volume",
        ):
            voice_row = dialog.findChild(SettingRow, f"settingRow_{setting_id}")
            assert voice_row is not None, f"{setting_id} 行必须存在"
            assert not voice_page.isAncestorOf(voice_row), (
                f"{setting_id} 是音效类，不该落在「语音」域"
            )
        assert "待分类（开发期）" not in [
            label.text() for label in dialog.findChildren(settings_mod.QLabel)
        ]
    finally:
        dialog.reject()
        app.processEvents()


def test_click_sound_rows_return_to_interaction_click_feedback(tmp_path, monkeypatch):
    """点击音效 4 行回「互动 · 点击反馈」，且保持原有行顺序（在 click_self_talk 之前）。

    整组走 click_ 前缀认领（与 HEAD 一致，本批未动认领规则本身）；域归属必须
    唯一——不能同时被「语音」域或「待分类（开发期）」收走。
    """
    from PySide6.QtWidgets import QApplication

    from pet import modern_settings_dialog as settings_mod
    from pet.config import Config
    from pet.modern_settings_dialog import ModernSettingsDialog

    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(settings_mod.autostart_mod, "is_enabled", lambda: False)
    dialog = ModernSettingsDialog(Config(tmp_path), include_ai=True)
    try:
        labels = [dialog.sidebar.item(i).text() for i in range(dialog.sidebar.count())]
        interaction_page = dialog.pages.widget(labels.index("互动"))
        voice_page = dialog.pages.widget(labels.index("语音"))

        section = _section_of(dialog, settings_mod, "click_sound")
        assert _section_title(section) == "点击反馈"
        assert interaction_page.isAncestorOf(section)
        names = [r.objectName() for r in section.rows]
        assert names[:4] == [
            "settingRow_click_sound",
            "settingRow_click_sound_pack",
            "settingRow_click_sound_volume",
            "settingRow_click_sound_preview",
        ], "点击音效 4 行必须整组回到「点击反馈」且保持原顺序"
        assert names.index("settingRow_click_self_talk") > 3, (
            "点击音效 4 行原本排在 click_self_talk 之前"
        )
        # click_ 前缀里另有余额 / 点击台词绑定，同样留在「互动」。
        for setting_id in ("click_talk_bindings",):
            keep_row = dialog.findChild(settings_mod.SettingRow, f"settingRow_{setting_id}")
            assert keep_row is not None, f"{setting_id} 行必须存在"
            assert interaction_page.isAncestorOf(keep_row), f"{setting_id} 必须留在「互动」域"
        for item in section.rows:
            assert not voice_page.isAncestorOf(item), f"{item.objectName()} 不该落在「语音」域"
    finally:
        dialog.reject()
        app.processEvents()


def test_collision_sound_rows_return_to_pet_collision_groups(tmp_path, monkeypatch):
    """碰撞音效 2 行回「肥鱼」：开关紧随碰撞开关（多开碰撞组），音量随物理参数进
    「碰撞参数（高级）」；「语音」域不再持有。"""
    from PySide6.QtWidgets import QApplication

    from pet import modern_settings_dialog as settings_mod
    from pet.config import Config
    from pet.modern_settings_dialog import ModernSettingsDialog

    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(settings_mod.autostart_mod, "is_enabled", lambda: False)
    dialog = ModernSettingsDialog(Config(tmp_path), include_ai=True)
    try:
        labels = [dialog.sidebar.item(i).text() for i in range(dialog.sidebar.count())]
        pet_page = dialog.pages.widget(labels.index("肥鱼"))
        voice_page = dialog.pages.widget(labels.index("语音"))

        primary = _section_of(dialog, settings_mod, "collision_sound_enabled")
        assert _section_title(primary) == "多开碰撞"
        assert pet_page.isAncestorOf(primary)
        assert [r.objectName() for r in primary.rows] == [
            "settingRow_collision_enabled",
            "settingRow_collision_sound_enabled",
        ], "碰撞音效开关必须紧跟在碰撞开关之后"

        advanced = _section_of(dialog, settings_mod, "collision_sound_volume")
        assert _section_title(advanced) == "碰撞参数（高级）"
        assert advanced.toggle is not None, "碰撞参数是高级折叠组"
        assert "settingRow_collision_sound_volume" in [
            r.objectName() for r in advanced.rows
        ]

        for setting_id in ("collision_sound_enabled", "collision_sound_volume"):
            item = dialog.findChild(settings_mod.SettingRow, f"settingRow_{setting_id}")
            assert item is not None, f"{setting_id} 行必须存在"
            assert pet_page.isAncestorOf(item)
            assert not voice_page.isAncestorOf(item), f"{setting_id} 不该落在「语音」域"
    finally:
        dialog.reject()
        app.processEvents()


def test_agent_sound_settings_moved_to_panorama_leave_one_jump_row_in_agent_link_fold(tmp_path, monkeypatch):
    """Agent 提示音效 2026-11-21 搬到配置全景（settings_table 的 link_sounds 组，ADR 0014）：设置窗口里那 6 行控件
    一行不剩，原处只有一行「搬到配置全景了」（settingRow_link_sounds_moved），仍在「自动化与联动」的 Agent 联动折叠框内，
    不随「语音」域搬家；保存时这扇窗不再写 agent_link（页面改的值不会被盖回去）。"""
    from PySide6.QtWidgets import QApplication

    from pet import modern_settings_dialog as settings_mod
    from pet.config import Config
    from pet.modern_settings_dialog import ModernSettingsDialog, SettingRow

    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(settings_mod.autostart_mod, "is_enabled", lambda: False)
    config = Config(tmp_path)
    config.data["agent_link"]["sound_enabled"] = True
    config.data["agent_link"]["sound_done_path"] = "builtin:agent-bell"
    config.save()
    dialog = ModernSettingsDialog(config, include_ai=True)
    try:
        labels = [dialog.sidebar.item(i).text() for i in range(dialog.sidebar.count())]
        voice_page = dialog.pages.widget(labels.index("语音"))
        automation_page = dialog.pages.widget(labels.index("自动化与联动"))
        group_titles = [
            section.findChild(settings_mod.QLabel, "sectionTitle").text()
            for section in dialog.agent_link_box.groups
        ]
        assert "提示音效" in group_titles
        for setting_id in ("agent_sound_enabled", "agent_sound_start", "agent_sound_done", "agent_sound_error",
                           "agent_sound_volume", "agent_sound_cooldown"):
            assert dialog.findChild(SettingRow, f"settingRow_{setting_id}") is None, f"{setting_id} 已搬走，不该再有这一行"
        row = dialog.findChild(SettingRow, "settingRow_link_sounds_moved")
        assert row is not None and dialog.agent_link_box.isAncestorOf(row) and automation_page.isAncestorOf(row)
        assert not voice_page.isAncestorOf(row)
        assert dialog.link_sounds_open_panorama is not None
        before = dict(config.get("agent_link"))
        dialog._save_only()
        app.processEvents()
        after = Config(tmp_path).get("agent_link")
        assert after["sound_enabled"] is True and after["sound_done_path"] == "builtin:agent-bell" and after == before
    finally:
        dialog.reject()
        app.processEvents()


def test_sound_and_festival_search_jump_to_owning_domains(tmp_path, monkeypatch):
    """搜索按「语音」定稿口径跳域：点击音效 → 互动、碰撞音效 → 肥鱼、
    节日提醒 / 语音报时 → 语音（搬到配置全景后命中的是那一组的跳转行）、Agent 提示音 → 自动化与联动。"""
    from PySide6.QtWidgets import QApplication

    from pet import modern_settings_dialog as settings_mod
    from pet.config import Config
    from pet.modern_settings_dialog import ModernSettingsDialog

    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(settings_mod.autostart_mod, "is_enabled", lambda: False)
    dialog = ModernSettingsDialog(Config(tmp_path), include_ai=True)
    try:
        # (查询词, 应跳到的域, 命中行是否应可见)：只有「碰撞参数（高级）」里的行
        # 藏在默认收起的 disclosure 后面（搜索不展开 disclosure），其余行可见。
        cases = (
            ("点击音效", "互动", True),
            ("音效音源", "互动", True),
            ("试听音效", "互动", True),
            ("click_sound_volume", "互动", True),
            ("碰撞音效", "肥鱼", True),
            ("碰撞音量", "肥鱼", False),
            ("报时频率", "语音", True),
            ("节日提醒", "语音", True),
            ("提醒次数", "语音", True),
            ("link_sounds_moved", "自动化与联动", True),
        )
        for query, domain, should_be_visible in cases:
            dialog.search_edit.setText(query)
            app.processEvents()
            assert dialog.sidebar.currentItem().text() == domain, (
                f"搜索「{query}」必须跳到「{domain}」域"
            )
            page = dialog.pages.widget(dialog.sidebar.currentRow())
            match = dialog._search_matches[dialog._search_index]
            assert page.isAncestorOf(match), f"搜索「{query}」命中的行不在「{domain}」域"
            if should_be_visible:
                assert match.isVisibleTo(page), (
                    f"搜索「{query}」命中的行在「{domain}」域里不可见"
                )
    finally:
        dialog.reject()
        app.processEvents()


def test_menu_domain_uses_in_page_task_tabs_without_changing_sidebar(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication

    from pet import modern_settings_dialog as settings_mod
    from pet.config import Config
    from pet.modern_settings_dialog import ModernSettingsDialog, SettingRow, SettingsTabContainer

    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(settings_mod.autostart_mod, "is_enabled", lambda: False)
    dialog = ModernSettingsDialog(Config(tmp_path), include_ai=True)

    expected_sidebar = ["常规", "肥鱼", "互动", "菜单", "桌面组件", "通知", "AI 与对话", "简报与笔记", "自动化与联动", "语音"]
    assert [dialog.sidebar.item(i).text() for i in range(dialog.sidebar.count())] == expected_sidebar
    tabs = dialog.pages.widget(3).findChild(SettingsTabContainer, "settingsTaskTabs")
    assert tabs is not None
    assert tabs.keys() == ("layout", "appearance")
    assert tabs.labels() == ("菜单编排", "外观")

    layout_row = dialog.findChild(SettingRow, "settingRow_context_menu_layout")
    appearance_row = dialog.findChild(SettingRow, "settingRow_menu_theme")
    assert tabs.key_for_descendant(layout_row) == "layout"
    assert tabs.key_for_descendant(appearance_row) == "appearance"
    assert dialog.findChild(SettingRow, "settingRow_quick_launch_apps") is None
    dialog.reject()
    app.processEvents()


def test_runtime_toggles_refresh_menu_status_without_rewriting_tree(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication

    from pet import modern_settings_dialog as settings_mod
    from pet.config import Config
    from pet.modern_settings_dialog import ModernSettingsDialog

    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(settings_mod.autostart_mod, "is_enabled", lambda: False)
    dialog = ModernSettingsDialog(Config(tmp_path), include_ai=True)
    before = dialog.menu_layout_editor.value()["nodes"]

    dialog.egg_enabled_check.setChecked(False)
    app.processEvents()

    assert dialog.menu_layout_editor.item_for_action("ojingjing").text(1) == "已停用"
    assert dialog.menu_layout_editor.value()["nodes"] == before
    dialog.reject()
    app.processEvents()


def test_advanced_setting_groups_use_single_collapsed_disclosure_layer(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication, QToolButton

    from pet import modern_settings_dialog as settings_mod
    from pet.config import Config
    from pet.modern_settings_dialog import (
        ModernSettingsDialog,
        SettingsDisclosureHeader,
        SettingsSection,
    )

    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(settings_mod.autostart_mod, "is_enabled", lambda: False)
    dialog = ModernSettingsDialog(Config(tmp_path), include_ai=True)

    color_toggle = next(
        button for button in dialog.findChildren(SettingsDisclosureHeader)
        if button.text() == "高级配色"
    )
    assert not dialog.findChildren(QToolButton, "advancedSectionToggle")
    color_section = color_toggle.parentWidget()
    assert isinstance(color_section, SettingsSection)
    assert color_section.card.isHidden()
    assert not color_toggle.isChecked()

    color_toggle.click()

    assert not color_section.card.isHidden()
    assert color_toggle.isChecked()
    dialog.reject()
    app.processEvents()


def test_ai_settings_content_expands_to_the_shared_page_width(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication

    from pet import modern_settings_dialog as settings_mod
    from pet.config import Config
    from pet.modern_settings_dialog import ModernSettingsDialog

    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(settings_mod.autostart_mod, "is_enabled", lambda: False)
    dialog = ModernSettingsDialog(Config(tmp_path), include_ai=True)
    dialog.resize(1100, 760)
    dialog.sidebar.setCurrentRow([name for name, _icon in settings_mod.SETTINGS_DOMAIN_NAV].index("AI 与对话"))
    dialog.show()
    app.processEvents()

    ai_domain = dialog.findChild(settings_mod.QWidget, "settingsDomain_ai")
    assert ai_domain is not None
    assert ai_domain.width() >= ai_domain.parentWidget().width() - 2
    assert not dialog.ai_page.isVisible()
    dialog.reject()
    app.processEvents()


def test_settings_visual_hierarchy_uses_shared_product_tokens(tmp_path, monkeypatch):
    from PySide6.QtCore import QSize
    from PySide6.QtWidgets import QApplication

    from pet import modern_settings_dialog as settings_mod
    from pet.config import Config
    from pet.modern_settings_dialog import ModernSettingsDialog, SettingRow

    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(settings_mod.autostart_mod, "is_enabled", lambda: False)
    dialog = ModernSettingsDialog(Config(tmp_path), include_ai=True)
    dialog.show()
    app.processEvents()

    assert dialog.findChild(settings_mod.QFrame, "sidebarPane").width() == 200
    assert dialog.sidebar.iconSize() == QSize(18, 18)
    page_title = dialog.pages.currentWidget().findChild(settings_mod.QLabel, "pageTitle")
    section_title = dialog.pages.currentWidget().findChild(settings_mod.QLabel, "sectionTitle")
    row = dialog.findChild(SettingRow, "settingRow_autostart")
    assert page_title.font().pixelSize() == 30          # Metro：大而轻的页标题（2026-10-14）
    assert page_title.font().weight() <= 400
    assert section_title.font().pixelSize() == 15
    assert row.label.font().pixelSize() == 13
    assert row.label.font().weight() == 500
    assert row.hint_label.font().pixelSize() == 12
    dialog.reject()
    app.processEvents()


def test_wide_settings_title_tracks_the_centered_page_content(tmp_path, monkeypatch):
    from PySide6.QtCore import QPoint
    from PySide6.QtWidgets import QApplication, QScrollArea

    from pet import modern_settings_dialog as settings_mod
    from pet.config import Config
    from pet.modern_settings_dialog import ModernSettingsDialog

    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(settings_mod.autostart_mod, "is_enabled", lambda: False)
    dialog = ModernSettingsDialog(Config(tmp_path), include_ai=True)
    dialog.resize(1600, 900)
    dialog.show()
    app.processEvents()

    page = dialog.pages.currentWidget()
    title = page.findChild(settings_mod.QLabel, "pageTitle")
    scroll = page.findChild(QScrollArea, "settingsScroll")
    content = scroll.widget()
    assert title.mapTo(page, QPoint(0, 0)).x() == content.mapTo(page, QPoint(0, 0)).x()

    dialog.resize(720, 700)
    app.processEvents()
    assert title.mapTo(page, QPoint(0, 0)).x() == content.mapTo(page, QPoint(0, 0)).x()
    dialog.reject()
    app.processEvents()


def test_setting_rows_name_and_describe_their_controls_for_accessibility(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication

    from pet import modern_settings_dialog as settings_mod
    from pet.config import Config
    from pet.modern_settings_dialog import ModernSettingsDialog, SettingRow

    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(settings_mod.autostart_mod, "is_enabled", lambda: False)
    dialog = ModernSettingsDialog(Config(tmp_path), include_ai=True)
    row = dialog.findChild(SettingRow, "settingRow_autostart")

    assert row.label.buddy() is row.control
    assert row.label.wordWrap()
    assert row.control.accessibleName() == row.label.text()
    assert row.control.accessibleDescription() == row.hint_label.text()
    assert "QPushButton:focus" in dialog.styleSheet()

    dialog.reject()
    app.processEvents()


def test_setting_row_stacks_a_wide_control_before_copy_becomes_unreadable():
    from PySide6.QtWidgets import QApplication, QPushButton

    from pet.modern_settings_dialog import SettingRow

    app = QApplication.instance() or QApplication([])
    control = QPushButton("宽控件")
    control.setFixedWidth(340)
    row = SettingRow(
        "responsive",
        "跨平台同步与自动恢复策略的超长本地化标题示例",
        "说明文字必须保持可读。",
        control,
    )
    row.resize(500, 180)
    row.show()
    app.processEvents()

    assert control.y() > row.label.y() + row.label.height()
    assert row.property("responsiveStacked") is True

    row.resize(900, 180)
    app.processEvents()

    assert control.x() > row.label.x()
    assert row.property("responsiveStacked") is False
    row.close()
    app.processEvents()


def test_compact_ai_provider_controls_stay_inside_their_setting_row(tmp_path, monkeypatch):
    from PySide6.QtCore import QPoint
    from PySide6.QtGui import QFontInfo
    from PySide6.QtWidgets import QApplication, QScrollArea

    from pet import modern_settings_dialog as settings_mod
    from pet.config import Config
    from pet.modern_settings_dialog import ModernSettingsDialog, SettingRow

    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(settings_mod.autostart_mod, "is_enabled", lambda: False)
    dialog = ModernSettingsDialog(Config(tmp_path), include_ai=True)
    dialog.resize(720, 760)
    dialog.sidebar.setCurrentRow([name for name, _icon in settings_mod.SETTINGS_DOMAIN_NAV].index("AI 与对话"))
    for control in (
        dialog.ai_page.provider_combo,
        dialog.ai_page.add_provider_btn,
        dialog.ai_page.delete_provider_btn,
    ):
        font = control.font()
        font.setPixelSize(17)
        control.setFont(font)
    if not QFontInfo(dialog.ai_page.add_provider_btn.font()).family():
        dialog.reject()
        pytest.skip("Windows 的 offscreen 平台没有字体，每个字都量成方块，宽度没有意义（Linux / mac CI 照测）")
    dialog.ai_page.add_provider_btn.setText("添加新的 Provider")
    dialog.ai_page.delete_provider_btn.setText("删除当前 Provider")
    dialog.show()
    dialog.resize(721, 760)
    app.processEvents()
    dialog.resize(720, 760)
    app.processEvents()

    row = dialog.findChild(SettingRow, "settingRow_provider_list")
    provider_controls = dialog.ai_page.provider_combo.parentWidget()
    left = provider_controls.mapTo(row, QPoint(0, 0)).x()
    assert left >= 16
    assert left + provider_controls.width() <= row.width() - 16
    scroll = row.parentWidget()
    while scroll is not None and not isinstance(scroll, QScrollArea):
        scroll = scroll.parentWidget()
    assert scroll is not None
    row_left = row.mapTo(scroll.viewport(), QPoint(0, 0)).x()
    assert row_left >= 0
    assert row_left + row.width() <= scroll.viewport().width()
    dialog.reject()
    app.processEvents()


def test_responsive_action_row_can_stack_wide_actions_vertically():
    from PySide6.QtWidgets import QApplication, QPushButton

    from pet.modern_settings_dialog import ModernSelect, ResponsiveActionRow

    app = QApplication.instance() or QApplication([])
    primary = ModernSelect(width=230)
    first = QPushButton("第一个很长的本地化操作")
    second = QPushButton("第二个很长的本地化操作")
    first.setMinimumWidth(260)
    second.setMinimumWidth(260)
    row = ResponsiveActionRow(primary, [first, second])
    row.setFixedWidth(454)
    row.resize(454, 180)
    row.show()
    app.processEvents()

    assert row.minimumSizeHint().width() <= 260
    assert row.property("responsiveMode") == "compact"
    assert first.y() < second.y()
    assert first.geometry().right() <= row.rect().right()
    assert second.geometry().right() <= row.rect().right()
    row.close()
    app.processEvents()


def test_responsive_action_row_inline_mode_does_not_reserve_compact_height():
    from PySide6.QtWidgets import QApplication, QPushButton

    from pet.modern_settings_dialog import ModernSelect, ResponsiveActionRow

    app = QApplication.instance() or QApplication([])
    primary = ModernSelect(width=230)
    first = QPushButton("新增")
    second = QPushButton("删除")
    row = ResponsiveActionRow(primary, [first, second])
    row.setFixedWidth(800)
    row.show()
    app.processEvents()

    expected_height = max(
        widget.minimumHeight() or widget.minimumSizeHint().height()
        for widget in (primary, first, second)
    )
    assert row.property("responsiveMode") == "inline"
    assert row.minimumSizeHint().height() == expected_height
    row.close()
    app.processEvents()


def test_settings_domains_use_semantic_sidebar_icons():
    from pet.modern_settings_dialog import SETTINGS_DOMAIN_NAV

    assert SETTINGS_DOMAIN_NAV == (
        ("常规", "settings"),
        ("肥鱼", "pet"),
        ("互动", "interaction"),
        ("菜单", "application"),
        ("桌面组件", "island"),
        ("通知", "bell"),
        ("AI 与对话", "chat"),
        ("简报与笔记", "briefing"),
        ("自动化与联动", "automation"),
        ("语音", "sound"),
    )


def test_settings_menu_page_persists_legacy_compatibility_mode(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication

    from pet import modern_settings_dialog as settings_mod
    from pet.config import Config
    from pet.modern_settings_dialog import ModernSettingsDialog

    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(settings_mod.autostart_mod, "is_enabled", lambda: False)
    dialog = ModernSettingsDialog(Config(tmp_path), include_ai=False)

    dialog.menu_template_select.setCurrentData("legacy")
    dialog.save_exit_button.click()

    assert Config(tmp_path).get("context_menu_template") == "legacy"
    app.processEvents()


def test_saving_unchanged_default_menu_keeps_layout_override_empty(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication

    from pet import modern_settings_dialog as settings_mod
    from pet.config import Config
    from pet.modern_settings_dialog import ModernSettingsDialog

    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(settings_mod.autostart_mod, "is_enabled", lambda: False)
    dialog = ModernSettingsDialog(Config(tmp_path), include_ai=False)

    dialog.save_exit_button.click()

    assert Config(tmp_path).get("context_menu_layout") is None
    app.processEvents()


def test_missing_default_resource_returns_minimum_safe_menu(monkeypatch):
    import pet.menu_layout as layout_mod

    monkeypatch.setattr(
        layout_mod,
        "load_default_menu_layout",
        lambda: (_ for _ in ()).throw(OSError("missing resource")),
    )

    result = layout_mod.resolve_menu_layout(
        None,
        registered_actions={"modern_settings", "quit"},
        available_actions={"modern_settings", "quit"},
    )

    assert result.source == "fallback"
    assert result.diagnostics == ("default-layout-unavailable",)
    assert [node["id"] for node in result.nodes] == ["modern_settings", "quit"]


def test_menu_preview_uses_resolver_and_omits_empty_submenu(tmp_path, monkeypatch):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication

    from pet import modern_settings_dialog as settings_mod
    from pet.config import Config
    from pet.modern_settings_dialog import ModernSettingsDialog

    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(settings_mod.autostart_mod, "is_enabled", lambda: False)
    dialog = ModernSettingsDialog(Config(tmp_path), include_ai=False)
    editor = dialog.menu_layout_editor
    controls = next(
        editor.tree.topLevelItem(i)
        for i in range(editor.tree.topLevelItemCount())
        if (editor.tree.topLevelItem(i).data(0, Qt.ItemDataRole.UserRole) or {}).get("id") == "pet_controls"
    )
    for index in range(controls.childCount()):
        controls.child(index).setCheckState(0, Qt.CheckState.Unchecked)

    preview_labels = [
        editor.preview.topLevelItem(i).text(0)
        for i in range(editor.preview.topLevelItemCount())
    ]
    assert "肥鱼控制" not in preview_labels
    dialog.reject()
    app.processEvents()


def test_menu_preview_refreshes_after_tree_shape_changes():
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication

    from pet.modern_settings_dialog import MenuLayoutEditor

    app = QApplication.instance() or QApplication([])
    editor = MenuLayoutEditor(None)
    controls = next(
        editor.tree.topLevelItem(index)
        for index in range(editor.tree.topLevelItemCount())
        if (
            editor.tree.topLevelItem(index).data(0, Qt.ItemDataRole.UserRole) or {}
        ).get("id")
        == "pet_controls"
    )
    action = controls.child(0)
    action_label = action.text(0)

    controls.removeChild(action)
    editor.tree.addTopLevelItem(action)
    app.processEvents()

    preview_roots = [
        editor.preview.topLevelItem(index)
        for index in range(editor.preview.topLevelItemCount())
    ]
    preview_controls = next(item for item in preview_roots if item.text(0) == "肥鱼控制")
    assert action_label in [item.text(0) for item in preview_roots]
    assert action_label not in [
        preview_controls.child(index).text(0)
        for index in range(preview_controls.childCount())
    ]
    editor.close()
    app.processEvents()


def test_menu_preview_and_runtime_qmenu_share_the_same_layout_structure():
    from copy import deepcopy

    from PySide6.QtWidgets import QApplication, QMenu

    from pet.context_menus.modern import build_modern_menu
    from pet.context_menus.registry import MENU_ACTIONS
    from pet.modern_settings_dialog import MenuLayoutEditor

    layout = deepcopy(load_default_menu_layout())
    layout["layout_id"] = "user"
    visible_root_ids = {"chat", "pet_controls", "modern_settings", "quit"}
    for node in layout["nodes"]:
        node["visible"] = node["id"] in visible_root_ids
        if node["id"] == "pet_controls":
            node["label"] = "常用肥鱼操作"
            for child in node["children"]:
                child["visible"] = child["id"] == "drag_physics"

    class FakeConfig:
        def get(self, key, default=None):
            values = {
                "context_menu_layout": layout,
                "menu_easter_egg": {"enabled": False},
            }
            return values.get(key, default)

    class FakePet:
        cfg = FakeConfig()
        drag_physics = False
        on_open_chat = lambda self: None
        on_open_modern_settings = lambda self: None
        set_drag_physics = lambda self, _enabled: None
        request_quit = lambda self: None

    def preview_shape(parent):
        return [
            (
                parent.child(index).text(0),
                preview_shape(parent.child(index)),
            )
            for index in range(parent.childCount())
            if parent.child(index).text(0) != "────────"
        ]

    def runtime_shape(menu, nodes):
        actions = [action for action in menu.actions() if not action.isSeparator()]
        assert len(actions) == len(nodes)
        return [
            (
                action.text(),
                runtime_shape(action.menu(), node["children"])
                if node.get("type") == "submenu"
                else [],
            )
            for action, node in zip(actions, nodes)
        ]

    app = QApplication.instance() or QApplication([])
    editor = MenuLayoutEditor(layout, available_actions=MENU_ACTIONS.ids)
    runtime_menu = QMenu()
    build_modern_menu(runtime_menu, FakePet(), {})
    resolved = resolve_menu_layout(
        layout,
        registered_actions=MENU_ACTIONS.ids,
        available_actions=MENU_ACTIONS.available_ids(FakePet()),
    )

    assert preview_shape(editor.preview.invisibleRootItem()) == runtime_shape(
        runtime_menu, resolved.nodes
    )
    runtime_menu.close()
    editor.close()
    app.processEvents()


def test_menu_editor_switches_between_stacked_and_split_layouts():
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication

    from pet.modern_settings_dialog import MenuLayoutEditor

    app = QApplication.instance() or QApplication([])
    editor = MenuLayoutEditor(None)
    editor.resize(560, 420)
    editor.show()
    app.processEvents()
    assert editor.findChild(type(editor.split), "menuEditorSplit").orientation() == Qt.Orientation.Vertical
    assert editor.tree.isColumnHidden(2)

    editor.resize(900, 420)
    app.processEvents()
    assert editor.split.orientation() == Qt.Orientation.Horizontal
    assert not editor.tree.isColumnHidden(2)
    editor.close()
    app.processEvents()


def test_menu_editor_uses_settings_cards_instead_of_native_table_chrome():
    from PySide6.QtWidgets import QApplication, QHeaderView

    from pet.modern_settings_dialog import MenuLayoutEditor

    app = QApplication.instance() or QApplication([])
    editor = MenuLayoutEditor(None)
    editor.resize(900, 520)
    editor.show()
    app.processEvents()

    assert editor.tree.objectName() == "menuLayoutTree"
    assert editor.tree.uniformRowHeights()
    assert editor.tree.indentation() == 18
    assert all(
        editor.tree.header().sectionResizeMode(column) == QHeaderView.ResizeMode.Interactive
        for column in range(3)
    )
    assert not editor.tree.header().stretchLastSection()
    assert editor.tree.columnWidth(2) == 92
    assert editor.preview.header().isHidden()
    assert editor.preview.uniformRowHeights()
    assert editor.preview.indentation() == 18
    assert editor.findChild(
        type(editor.preview_label), "menuLayoutPreviewLabel"
    ).text() == "实时菜单预览"

    editor.close()
    app.processEvents()


def test_wide_menu_editor_expands_and_groups_commands_into_dropdowns(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication

    from pet import modern_settings_dialog as settings_mod
    from pet.config import Config
    from pet.modern_settings_dialog import ModernSettingsDialog

    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(settings_mod.autostart_mod, "is_enabled", lambda: False)
    dialog = ModernSettingsDialog(Config(tmp_path), include_ai=True)
    menu_index = next(
        index for index in range(dialog.sidebar.count())
        if dialog.sidebar.item(index).text() == "菜单"
    )
    dialog.sidebar.setCurrentRow(menu_index)
    dialog.resize(1600, 1000)
    dialog.show()
    app.processEvents()

    editor = dialog.menu_layout_editor
    assert editor.width() >= 1100
    assert editor.tree.height() >= 320
    assert editor.editor_label.text() == "菜单结构"
    assert editor.preview_label.text() == "实时菜单预览"
    grouped = (
        (editor.order_button, "排序"),
        (editor.move_button, "移动到"),
        (editor.submenu_button, "插入"),
        (editor.customize_button, "自定义"),
        (editor.more_button, "更多"),
    )
    assert all(button.text() == label for button, label in grouped)
    assert all(button.popupMenu() is not None for button, _label in grouped)

    dialog.resize(720, 700)
    app.processEvents()
    assert editor.split.orientation() == settings_mod.Qt.Orientation.Vertical
    dialog.reject()
    app.processEvents()


def test_menu_editor_compact_action_bar_keeps_every_button_reachable():
    from PySide6.QtCore import QPoint
    from PySide6.QtWidgets import QApplication

    from pet.modern_settings_dialog import MenuLayoutEditor

    app = QApplication.instance() or QApplication([])
    editor = MenuLayoutEditor(None)
    editor.resize(420, 620)
    editor.show()
    app.processEvents()
    assert editor.width() <= 420

    buttons = (
        editor.order_button,
        editor.move_button,
        editor.submenu_button,
        editor.customize_button,
        editor.more_button,
    )
    assert all(button.isVisible() for button in buttons)
    assert all(
        button.mapTo(editor, QPoint(0, 0)).x() + button.width() <= editor.width()
        for button in buttons
    )
    assert len({button.mapTo(editor, QPoint(0, 0)).y() for button in buttons}) == 3
    editor.close()
    app.processEvents()


def test_non_windows_settings_does_not_create_orphan_windows_control(tmp_path, monkeypatch):
    import sys

    from PySide6.QtWidgets import QApplication

    from pet import modern_settings_dialog as settings_mod
    from pet.config import Config
    from pet.modern_settings_dialog import ModernSettingsDialog

    if sys.platform == "win32":
        return
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(settings_mod.autostart_mod, "is_enabled", lambda: False)
    dialog = ModernSettingsDialog(Config(tmp_path), include_ai=True)

    assert dialog.cursor_hidden_passthrough_check is None
    dialog.reject()
    app.processEvents()


def test_compact_settings_menu_action_bar_fits_scroll_viewport(tmp_path, monkeypatch):
    from PySide6.QtCore import QPoint
    from PySide6.QtWidgets import QApplication, QScrollArea

    from pet import modern_settings_dialog as settings_mod
    from pet.config import Config
    from pet.modern_settings_dialog import ModernSettingsDialog

    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(settings_mod.autostart_mod, "is_enabled", lambda: False)
    dialog = ModernSettingsDialog(Config(tmp_path), include_ai=True)
    dialog.sidebar.setCurrentRow(3)
    dialog.resize(1100, 700)
    dialog.show()
    app.processEvents()
    dialog.resize(720, 700)
    app.processEvents()
    editor = dialog.menu_layout_editor
    scroll = editor.parentWidget()
    while scroll is not None and not isinstance(scroll, QScrollArea):
        scroll = scroll.parentWidget()
    assert scroll is not None

    for button in (
        editor.order_button,
        editor.move_button,
        editor.submenu_button,
        editor.customize_button,
        editor.more_button,
    ):
        left = button.mapTo(scroll.viewport(), QPoint(0, 0)).x()
        assert left >= 0
        assert left + button.width() <= scroll.viewport().width()
        dialog_left = button.mapTo(dialog, QPoint(0, 0)).x()
        assert dialog_left + button.width() <= dialog.width()
    dialog.reject()
    app.processEvents()


def test_menu_editor_keeps_recovery_actions_visible_but_movable(tmp_path, monkeypatch):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication

    from pet import modern_settings_dialog as settings_mod
    from pet.config import Config
    from pet.modern_settings_dialog import ModernSettingsDialog

    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(settings_mod.autostart_mod, "is_enabled", lambda: False)
    dialog = ModernSettingsDialog(Config(tmp_path), include_ai=False)
    for action_id in ("modern_settings", "quit"):
        item = dialog.menu_layout_editor.item_for_action(action_id)
        assert item.checkState(0) == Qt.CheckState.Checked
        assert not item.flags() & Qt.ItemFlag.ItemIsUserCheckable
        assert item.flags() & Qt.ItemFlag.ItemIsDragEnabled
    dialog.reject()
    app.processEvents()


def test_menu_editor_actions_cannot_accept_dropped_children():
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication

    from pet.modern_settings_dialog import MenuLayoutEditor

    app = QApplication.instance() or QApplication([])
    editor = MenuLayoutEditor(None)

    action = editor.item_for_action("chat")
    assert action.flags() & Qt.ItemFlag.ItemIsDragEnabled
    assert not action.flags() & Qt.ItemFlag.ItemIsDropEnabled

    editor.close()
    app.processEvents()


def test_menu_editor_refuses_to_nest_one_submenu_inside_another():
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication

    from pet.modern_settings_dialog import MenuLayoutEditor

    app = QApplication.instance() or QApplication([])
    editor = MenuLayoutEditor({
        "schema_version": 1, "layout_id": "user", "nodes": [
            {"type": "submenu", "id": "pet_controls", "label": "肥鱼控制", "visible": True,
             "children": [{"type": "action", "id": "no_move", "visible": True}]},
            {"type": "submenu", "id": "user.group-1", "label": "别的组", "visible": True,
             "children": [{"type": "action", "id": "todo_panel", "visible": True}]},
            {"type": "action", "id": "quit", "visible": True},
        ],
    })
    root = editor.tree.invisibleRootItem()
    source = next(
        root.child(index)
        for index in range(root.childCount())
        if (root.child(index).data(0, Qt.ItemDataRole.UserRole) or {}).get("id") == "pet_controls"
    )
    editor.tree.setCurrentItem(source)
    editor.move_menu.aboutToShow.emit()
    next(action for action in editor.move_menu.actions() if action.data() == "user.group-1").trigger()

    assert source.parent() is None
    editor.close()
    app.processEvents()


def test_removed_action_is_ignored_with_migration_diagnostic():
    result = resolve_menu_layout(
        {
            "schema_version": 1,
            "layout_id": "user",
            "nodes": [
                {"type": "action", "id": "retired_action", "visible": True},
                {"type": "action", "id": "chat", "visible": True},
                {"type": "action", "id": "modern_settings", "visible": True},
                {"type": "action", "id": "quit", "visible": True},
            ],
        },
        registered_actions={"chat", "modern_settings", "quit"},
        available_actions={"chat", "modern_settings", "quit"},
    )

    assert result.source == "normalized"
    assert result.diagnostics == ("unknown-action:retired_action",)
    assert [node["id"] for node in result.nodes] == ["chat", "modern_settings", "quit"]


def test_user_layout_gains_future_default_action_without_losing_custom_order(
    monkeypatch,
):
    import pet.menu_layout as layout_mod

    monkeypatch.setattr(
        layout_mod,
        "load_default_menu_layout",
        lambda: {
            "schema_version": 1,
            "layout_id": "modern-default-v1",
            "nodes": [
                {
                    "type": "submenu",
                    "id": "pet_controls",
                    "label": "肥鱼控制",
                    "visible": True,
                    "children": [
                        {"type": "action", "id": "drag_physics", "visible": True},
                        {"type": "action", "id": "future_action", "visible": True},
                        {"type": "action", "id": "no_move", "visible": True},
                    ],
                },
                {"type": "action", "id": "modern_settings", "visible": True},
                {"type": "action", "id": "quit", "visible": True},
            ],
        },
    )
    result = resolve_menu_layout(
        {
            "schema_version": 1,
            "layout_id": "user",
            "nodes": [
                {
                    "type": "submenu",
                    "id": "pet_controls",
                    "label": "我的肥鱼操作",
                    "visible": True,
                    "children": [
                        {"type": "action", "id": "no_move", "visible": True},
                        {"type": "action", "id": "drag_physics", "visible": False},
                    ],
                },
                {"type": "action", "id": "modern_settings", "visible": True},
                {"type": "action", "id": "quit", "visible": True},
            ],
        },
        registered_actions={
            "drag_physics",
            "future_action",
            "no_move",
            "modern_settings",
            "quit",
        },
        available_actions={
            "drag_physics",
            "future_action",
            "no_move",
            "modern_settings",
            "quit",
        },
    )

    assert result.source == "normalized"
    assert result.diagnostics == ("default-action-added:future_action",)
    controls = result.nodes[0]
    assert controls["label"] == "我的肥鱼操作"
    assert [child["id"] for child in controls["children"]] == [
        "no_move",
        "future_action",
    ]


def test_menu_editor_exposes_future_default_action_for_customization(monkeypatch):
    from PySide6.QtWidgets import QApplication

    import pet.menu_layout as layout_mod
    from pet.modern_settings_dialog import MenuLayoutEditor

    monkeypatch.setattr(
        layout_mod,
        "load_default_menu_layout",
        lambda: {
            "schema_version": 1,
            "layout_id": "modern-default-v1",
            "nodes": [
                {"type": "action", "id": "chat", "visible": True},
                {"type": "action", "id": "todo_panel", "visible": True},
                {"type": "action", "id": "modern_settings", "visible": True},
                {"type": "action", "id": "quit", "visible": True},
            ],
        },
    )
    app = QApplication.instance() or QApplication([])
    editor = MenuLayoutEditor(
        {
            "schema_version": 1,
            "layout_id": "user",
            "nodes": [
                {"type": "action", "id": "chat", "visible": True},
                {"type": "action", "id": "modern_settings", "visible": True},
                {"type": "action", "id": "quit", "visible": True},
            ],
        },
        available_actions={"chat", "todo_panel", "modern_settings", "quit"},
    )

    assert editor.item_for_action("todo_panel") is not None
    assert [node["id"] for node in editor.value()["nodes"]] == [
        "chat",
        "todo_panel",
        "modern_settings",
        "quit",
    ]
    editor.close()
    app.processEvents()


def test_settings_rejects_invalid_nested_menu_draft_before_writing(tmp_path, monkeypatch):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication, QMessageBox, QTreeWidgetItem

    from pet import modern_settings_dialog as settings_mod
    from pet.config import Config
    from pet.modern_settings_dialog import ModernSettingsDialog

    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(settings_mod.autostart_mod, "is_enabled", lambda: False)
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: warnings.append(args[2]))
    dialog = ModernSettingsDialog(Config(tmp_path), include_ai=False)
    outer = next(
        dialog.menu_layout_editor.tree.topLevelItem(i)
        for i in range(dialog.menu_layout_editor.tree.topLevelItemCount())
        if (dialog.menu_layout_editor.tree.topLevelItem(i).data(0, Qt.ItemDataRole.UserRole) or {}).get("id") == "pet_controls"
    )
    nested = QTreeWidgetItem(["非法内层", ""])
    nested.setData(0, Qt.ItemDataRole.UserRole, {"type": "submenu", "id": "user.invalid", "section": None})
    nested.setCheckState(0, Qt.CheckState.Checked)
    outer.addChild(nested)

    dialog._save()

    assert dialog.result() == 0
    assert Config(tmp_path).get("context_menu_layout") is None
    assert warnings and "菜单布局" in warnings[0]
    dialog.reject()
    app.processEvents()
# --- Settings menu customization regressions (2026-09-03) ---


def test_settings_action_popups_share_the_modern_select_visual_tokens():
    from PySide6.QtWidgets import QApplication

    from pet.context_menus.registry import MENU_ACTIONS
    from pet.modern_settings_dialog import MenuLayoutEditor

    app = QApplication.instance() or QApplication([])
    editor = MenuLayoutEditor(None, available_actions=MENU_ACTIONS.ids)
    menus = [
        editor.order_menu, editor.move_menu, editor.submenu_menu,
        editor.customize_menu, editor.more_menu,
    ]
    assert all(menu.objectName() == "SettingsPopup" for menu in menus)
    assert all("border-radius: 0" in menu.styleSheet() for menu in menus), "Metro：弹出面板也是方角"
    assert all("padding: 6px" in menu.styleSheet() for menu in menus)
    assert all("min-height: 22px" in menu.styleSheet() for menu in menus)
    editor.close()
    app.processEvents()


def test_action_popups_use_the_exact_same_popup_surface_as_menu_mode():
    from PySide6.QtWidgets import QApplication

    from pet.context_menus.registry import MENU_ACTIONS
    from pet.modern_settings_dialog import MenuLayoutEditor, ModernSelect

    app = QApplication.instance() or QApplication([])
    select = ModernSelect(width=156)
    select.addItem("新版菜单", "modern")
    select.addItem("旧版兼容菜单", "legacy")
    select.show()
    select.showPopup()
    app.processEvents()
    editor = MenuLayoutEditor(None, available_actions=MENU_ACTIONS.ids)

    reference = select._popup
    assert reference is not None
    for popup in (editor.order_menu, editor.customize_menu):
        assert popup.objectName() == reference.objectName()
        assert popup.styleSheet() == reference.styleSheet()
        assert popup.property("settingsPopup") is True

    reference.close()
    select.close()
    editor.close()
    app.processEvents()


def test_menu_editor_header_columns_are_user_resizable():
    from PySide6.QtWidgets import QApplication, QHeaderView

    from pet.modern_settings_dialog import MenuLayoutEditor

    app = QApplication.instance() or QApplication([])
    editor = MenuLayoutEditor(None)
    editor.resize(1000, 560)
    editor.show()
    app.processEvents()

    header = editor.tree.header()
    assert all(
        header.sectionResizeMode(index) == QHeaderView.ResizeMode.Interactive
        for index in range(3)
    )
    assert not header.sectionsMovable()
    original = editor.tree.columnWidth(0)
    header.resizeSection(0, original + 48)
    app.processEvents()
    assert editor.tree.columnWidth(0) == original + 48
    assert "拖动表头" in editor.editor_hint.text()
    editor.close()
    app.processEvents()


def test_settings_tabs_are_a_vertical_accordion_of_full_width_tiles():
    """2026-10-14 起页内任务不再是左右的分段标签，而是上下折叠的磁贴表头（Windows Phone）：
    表头占满宽度、一次只开一页、点别的表头就切过去。"""
    from PySide6.QtWidgets import QApplication, QWidget

    from pet.modern_settings_dialog import SettingsTabContainer
    from pet.settings_widgets import SettingsDisclosureHeader

    app = QApplication.instance() or QApplication([])
    tabs = SettingsTabContainer()
    pages = []
    for key, label in (("layout", "菜单编排"), ("launcher", "快捷启动"), ("appearance", "外观")):
        page = QWidget()
        pages.append(page)
        tabs.addTab(key, label, page)
    tabs.resize(900, 420)
    tabs.show()
    app.processEvents()

    headers = tabs.headers()
    assert len(headers) == 3 and all(isinstance(h, SettingsDisclosureHeader) for h in headers)
    assert all(h.width() == tabs.width() for h in headers), "表头是满宽的磁贴"
    assert [h.isChecked() for h in headers] == [True, False, False]
    assert [p.isVisibleTo(tabs) for p in pages] == [True, False, False], "一次只开一页"
    assert all(h.property("navigationStyle") == "accordion" for h in headers)
    headers[2].click()
    app.processEvents()
    assert tabs.currentKey() == "appearance"
    assert [p.isVisibleTo(tabs) for p in pages] == [False, False, True]
    assert headers[2].accessibleName().startswith("收起") and headers[0].accessibleName().startswith("展开")
    headers[2].click()                                   # 点开着的那块：保持打开，不会整页空掉
    assert tabs.currentKey() == "appearance" and headers[2].isChecked()
    tabs.close()
    app.processEvents()


def test_action_menu_button_matches_selector_popup_geometry_and_anchor():
    from PySide6.QtCore import QPoint
    from PySide6.QtWidgets import QApplication, QWidgetAction

    from pet.modern_settings_dialog import MenuLayoutEditor, ModernSelect, SettingsMenuButton

    app = QApplication.instance() or QApplication([])
    select = ModernSelect(width=240)
    select.addItem("新版菜单", "modern")
    select.addItem("旧版兼容菜单", "legacy")
    select.move(40, 40)
    select.show()
    select.showPopup()
    app.processEvents()
    selector_popup = select._popup
    assert selector_popup is not None

    editor = MenuLayoutEditor(None)
    editor.resize(1000, 560)
    editor.show()
    app.processEvents()
    button = editor.order_button
    assert isinstance(button, SettingsMenuButton)
    assert button.menu() is None  # no native indicator/anchoring path
    button.showPopup()
    app.processEvents()
    popup = button.popupMenu()

    assert popup.width() >= button.width()
    assert popup.pos() == button.mapToGlobal(QPoint(0, button.height() + 4))
    assert popup.property("settingsPopup") == selector_popup.property("settingsPopup")
    assert not any(isinstance(action, QWidgetAction) for action in selector_popup.actions())
    assert popup.actionGeometry(popup.actions()[0]).height() == selector_popup.actionGeometry(
        selector_popup.actions()[0]
    ).height()
    popup.close()
    selector_popup.close()
    editor.close()
    select.close()
    app.processEvents()


def test_menu_editor_uses_three_responsive_toolbar_and_panel_modes():
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication

    from pet.modern_settings_dialog import MenuLayoutEditor

    app = QApplication.instance() or QApplication([])
    editor = MenuLayoutEditor(None)
    editor.show()

    editor.resize(1000, 600)
    app.processEvents()
    assert editor.property("layoutMode") == "wide"
    assert editor.split.orientation() == Qt.Orientation.Horizontal
    assert max(button.width() for button in editor.toolbar_buttons) <= 132
    assert editor.toolbar_layout.itemAtPosition(0, 4) is not None

    editor.resize(680, 700)
    app.processEvents()
    assert editor.property("layoutMode") == "medium"
    assert editor.split.orientation() == Qt.Orientation.Vertical
    assert editor.toolbar_layout.itemAtPosition(1, 1) is not None
    assert editor.toolbar_layout.itemAtPosition(1, 2) is None

    editor.resize(430, 760)
    app.processEvents()
    assert editor.property("layoutMode") == "compact"
    assert editor.tree.isColumnHidden(2)
    assert editor.toolbar_layout.itemAtPosition(2, 0) is not None
    assert editor.editor_hint.isHidden()
    editor.close()
    app.processEvents()


def test_alias_keeps_original_name_in_editor_but_runtime_uses_alias_only():
    from PySide6.QtWidgets import QApplication, QMenu

    from pet.context_menus.registry import MENU_ACTIONS
    from pet.modern_settings_dialog import MenuLayoutEditor

    class Pet:
        on_open_chat = lambda self: None

    app = QApplication.instance() or QApplication([])
    editor = MenuLayoutEditor(None, available_actions=MENU_ACTIONS.ids)
    editor.resize(900, 520)
    editor.show()
    app.processEvents()
    editor.set_item_alias("chat", "和鲸鱼聊聊")
    item = editor.item_for_action("chat")
    assert item.text(0) == "和鲸鱼聊聊（AI 对话）"
    assert editor.tree.header().sectionSize(0) > editor.tree.header().sectionSize(2)
    preview = [
        editor.preview.topLevelItem(index).text(0)
        for index in range(editor.preview.topLevelItemCount())
    ]
    assert "和鲸鱼聊聊" in preview
    assert item.text(0) not in preview
    menu = QMenu()
    MENU_ACTIONS.populate(menu, Pet(), ({
        "type": "action", "id": "chat", "alias": "和鲸鱼聊聊",
    },), enabled_actions={"chat"})
    assert [action.text() for action in menu.actions()] == ["和鲸鱼聊聊"]
    editor.close()
    menu.close()
    app.processEvents()


def test_custom_file_icon_is_validated_persisted_and_supports_fit_modes(tmp_path):
    from PIL import Image
    from PySide6.QtWidgets import QApplication, QMenu

    from pet.context_menus.icons import custom_file_menu_icon
    from pet.context_menus.registry import MENU_ACTIONS
    from pet.menu_layout import resolve_menu_layout
    from pet.modern_settings_dialog import MenuLayoutEditor, custom_icon_file_error

    icon_path = tmp_path / "wide icon.png"
    Image.new("RGBA", (80, 32), (20, 120, 220, 255)).save(icon_path)
    invalid_path = tmp_path / "not-image.txt"
    invalid_path.write_text("not an image", encoding="utf-8")
    app = QApplication.instance() or QApplication([])
    editor = MenuLayoutEditor(None, available_actions=MENU_ACTIONS.ids)
    assert custom_icon_file_error(icon_path) == ""
    assert custom_icon_file_error(invalid_path)
    assert editor.set_item_file_icon("chat", icon_path, "contain") is True
    chat = next(node for node in editor.value()["nodes"] if node.get("id") == "chat")
    assert chat["icon"] == {
        "kind": "file", "path": str(icon_path.resolve()), "display": "contain",
    }
    assert not editor.item_for_action("chat").icon(0).isNull()
    resolved = resolve_menu_layout(
        editor.value(),
        registered_actions=MENU_ACTIONS.ids,
        available_actions=MENU_ACTIONS.ids,
    )
    resolved_chat = next(node for node in resolved.nodes if node.get("id") == "chat")
    assert resolved_chat["icon"] == chat["icon"]
    menu = QMenu()
    MENU_ACTIONS.populate(menu, type("Pet", (), {"on_open_chat": lambda self: None})(),
                          (resolved_chat,), enabled_actions={"chat"})
    assert not menu.actions()[0].icon().isNull()
    contain = custom_file_menu_icon(menu, chat["icon"], 18).pixmap(18, 18).toImage()
    assert contain.pixelColor(9, 0).alpha() == 0
    assert editor.set_item_file_icon("chat", icon_path, "cover") is True
    chat = next(node for node in editor.value()["nodes"] if node.get("id") == "chat")
    assert chat["icon"]["display"] == "cover"
    cover = custom_file_menu_icon(menu, chat["icon"], 18).pixmap(18, 18).toImage()
    assert cover.pixelColor(9, 0).alpha() > 0
    assert {action.text() for action in editor.icon_display_menu.actions()} == {
        "完整显示", "裁切填满",
    }
    editor.close()
    menu.close()
    app.processEvents()


def test_pending_preview_refresh_is_cancelled_when_editor_destroyed():
    """回归：编辑器 C++ 对象销毁后，遗留的预览刷新不得再触碰已销毁的子控件。

    原实现用静态 ``QTimer.singleShot(0, self._flush_preview_refresh)``：它无法
    取消、也不随编辑器一起销毁；窗口关闭（C++ 对象已删除）后回调仍会执行
    ``_on_changed``，并在 ``self.tree.blockSignals(True)`` 抛
    ``RuntimeError: Internal C++ object (QTreeWidget) already deleted``。
    全量套件里这个残留回调由后续无关测试的 ``processEvents()`` 引爆
    （test_agent_link_threads / test_webm_clip_broker_feed 观测到）。

    owner 侧修法：改成父对象为自身的成员单次 timer（随对象销毁）+ 有效性闸门。
    """
    import shiboken6
    from PySide6.QtWidgets import QApplication

    from pet.modern_settings_dialog import MenuLayoutEditor

    app = QApplication.instance() or QApplication([])
    editor = MenuLayoutEditor(None)
    editor._schedule_preview_refresh()
    assert editor._preview_refresh_pending is True
    shiboken6.delete(editor)  # 同步销毁：等价于窗口关闭后 C++ 对象消失
    app.processEvents()  # 不得抛 RuntimeError（旧实现此处必红）


def _stylesheet_font_family(sheet: str) -> str:
    for line in sheet.splitlines():
        stripped = line.strip()
        if stripped.startswith("font-family:"):
            return stripped[len("font-family:"):].rstrip(";").strip()
    raise AssertionError("modern 菜单样式表里没有 font-family")


def test_system_font_stack_matches_platform():
    """右键菜单 font-family 必须是**单族**，且该族要覆盖菜单里的中文。

    2026-09-28 真 Qt(Windows 6.11) 分步实测：`QFontDatabase` 的族枚举本身只要 ~16MB，
    但只要拿一个「请求族覆盖不了待测文本」或「多族列表」的 QFont 去测量中文文本，
    Qt 就会为缺失字形做回退搜索而枚举整个字体库，把 C:\\Windows\\Fonts 的 528 个字体
    文件（~831MB）映射进进程——菜单弹出一次后 msyh.ttc 37.6MB、StaticCache.dat 19.2MB、
    simhei/arial 等常驻，RSS +70~150MB 不回。旧 macOS 栈、新 Windows 三族栈、
    单族但不存在（或覆盖不了中文）三种写法都会触发，所以这里只允许单族。
    """
    import sys
    from pet.context_menus.menu_styles.common import SYSTEM_FONT_STACK
    from pet.context_menus.menu_styles.modern import modern_menu_stylesheet

    sheet = modern_menu_stylesheet({"theme": "light"})
    assert SYSTEM_FONT_STACK in sheet
    family = _stylesheet_font_family(sheet)
    if sys.platform == "win32":
        # 单族 + 覆盖中文，两个条件缺一都会触发枚举（实测）
        assert "," not in family, f"多族 font-family 会触发全字体库枚举: {family}"
        assert "Microsoft YaHei" in family
    elif sys.platform == "darwin":
        # macOS 未实机验证，多族栈按原样保留，这里只锁住「没被顺手改掉」
        assert "SF Pro Text" in family

    # 用户自选字体也必须收敛成单族，否则挑了自定义字体的人重新踩同一个坑
    custom = _stylesheet_font_family(
        modern_menu_stylesheet({"theme": "light", "ui_font": "Consolas"})
    )
    assert "," not in custom, f"自选字体被拼成多族: {custom}"
    assert "Consolas" in custom


def test_animation_controls_live_in_the_fish_controls_submenu_not_the_root():
    """2026-11-18：播放动画 / 切换角色 / 播放速率 / 大小都是控制角色动画的、不常用，收进「肥鱼控制」最上面一组，
    用分隔线和原来的控制项隔开。编排只许一层子菜单，所以是并进去，不是再套一层。
    护驾 / 列队 2026-11-21 收进来过，2026-11-25 用户说天天用，又搬回根菜单，紧跟彩蛋自成一组（排在五张页前面）。"""
    from PySide6.QtWidgets import QApplication, QMenu

    from pet.context_menu import populate_context_menu

    grouped = ["animations_hub", "character", "playback_speed", "size"]
    layout = load_default_menu_layout("modern-default-v1")
    root_ids = [node["id"] for node in layout["nodes"]]
    assert not set(grouped) & set(root_ids)
    assert root_ids[:5] == ["ojingjing", "default.separator-profile", "rally_pets", "lineup_pets", "default.separator-fleet"], (
        "护驾 / 列队在根菜单紧跟彩蛋、自成一组")
    controls = next(node for node in layout["nodes"] if node["id"] == "pet_controls")
    child_ids = [child["id"] for child in controls["children"]]
    assert not {"rally_pets", "lineup_pets"} & set(child_ids), "不在子菜单里留第二份"
    assert child_ids[:4] == grouped and controls["children"][4]["type"] == "separator"
    assert child_ids[5:] == ["drag_physics", "no_move", "on_top", "autostart", "return_corner", "hide_pet",
                             "spawn_pet", "clear_spawned_pets", "golden_spin", "edge_probe"], "原来的控制项一个不少、顺序不变"

    class FakePet:
        cfg = type("Cfg", (), {"get": lambda self, key, default=None: default})()
        idles = turns = moves = clicks = acts = []
        playback_speed = scale = 1.0
        drag_physics = no_move = False
        on_open_chat = on_open_modern_settings = None

        def __getattr__(self, name):
            return lambda *args, **kwargs: None

    app = QApplication.instance() or QApplication([])
    menu = QMenu()
    populate_context_menu(menu, FakePet())
    root = [action.text() for action in menu.actions() if not action.isSeparator()]
    assert not {"播放动画", "切换角色", "播放速率", "大小"} & set(root)
    rendered_root = ["|" if action.isSeparator() else action.text() for action in menu.actions()]
    assert rendered_root[1:5] == ["|", "护驾", "列队", "|"]
    controls_menu = next(action.menu() for action in menu.actions() if action.text() == "肥鱼控制")
    rendered = ["|" if action.isSeparator() else action.text() for action in controls_menu.actions()]
    assert rendered[:5] == ["播放动画", "切换角色", "播放速率", "大小", "|"]
    assert all(controls_menu.actions()[i].menu() is not None for i in range(0, 4)), "四项照旧各带自己的下一级"
    menu.close()
    app.processEvents()


def test_a_saved_layout_keeps_animation_controls_where_the_user_put_them():
    """改默认树只影响没存过编排的人：用户编排里已有的动作照用户自己的位置，不会被搬进「肥鱼控制」。"""
    from pet.context_menus.registry import MENU_ACTIONS

    saved = {"schema_version": 1, "layout_id": "user", "nodes": [
        {"type": "action", "id": "animations_hub", "visible": True},
        {"type": "action", "id": "size", "visible": True},
        {"type": "submenu", "id": "pet_controls", "label": "肥鱼控制", "visible": True,
         "children": [{"type": "action", "id": "no_move", "visible": True}]},
        {"type": "action", "id": "modern_settings", "visible": True},
        {"type": "action", "id": "quit", "visible": True},
    ]}
    result = resolve_menu_layout(saved, registered_actions=MENU_ACTIONS.ids, available_actions=MENU_ACTIONS.ids)
    root = [node["id"] for node in result.nodes]
    assert root[:2] == ["animations_hub", "size"]
    controls = next(node for node in result.nodes if node["id"] == "pet_controls")
    assert not {"animations_hub", "size"} & {child["id"] for child in controls["children"]}
