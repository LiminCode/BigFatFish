# -*- coding: utf-8 -*-
"""「最近的对话」的记录接在哪：OverlayShell 里服务的生灭与配置开关、右键菜单的开关。

灵动岛上那张列表 2026-12-23 起没有了（会话看板替掉它，见 ``test_island_page_buttons``）；记录本身留着——
冻结的小鱼、消息记录的跳转、看板的工作区都查它。
"""

from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication, QMenu

from pet.claude_session_history import HISTORY_FILE, SessionHistory
from pet.config import APP_DIR_NAME, Config
from pet.context_menus import shared as menu_shared
from pet.session_history_service import SessionHistoryService
from tests.test_overlay_spawn import _make_persistent_shell

app = QApplication.instance() or QApplication([])

SID_A = "11111111-aaaa-4bbb-8ccc-000000000001"


# ---------------------------------------------------------------- OverlayShell

@pytest.fixture
def overlay_shell(tmp_path):
    shell, _made = _make_persistent_shell(tmp_path)
    try:
        yield shell
    finally:
        shell._delete_runtime_marker()


def test_overlay_shell_owns_a_history_service_backed_by_the_config_dir(overlay_shell, tmp_path):
    service = overlay_shell.session_history
    assert isinstance(service, SessionHistoryService)
    service.on_session_update("claude", {"sessionId": SID_A, "phase": "working", "cwd": "C:\\work\\api"})
    overlay_shell._flush_session_history()               # 退出步骤
    saved = SessionHistory(Path(tmp_path) / APP_DIR_NAME / HISTORY_FILE)
    saved.load()
    assert [e.cwd for e in saved.entries()] == ["C:\\work\\api"]


def test_history_can_be_switched_off_and_limits_follow_the_config(overlay_shell):
    service = overlay_shell.session_history
    service.on_session_update("claude", {"sessionId": SID_A, "phase": "working", "cwd": "C:\\a"})
    data = dict(overlay_shell._config.get("agent_link"))
    data.update(session_history_days=3, session_history_max=5)
    overlay_shell._config.set("agent_link", data)
    assert len(service.entries()) == 1
    assert (service.store.max_age_days, service.store.max_entries) == (3, 5)

    data["session_history"] = False
    overlay_shell._config.set("agent_link", data)
    assert service.entries() == []


@pytest.mark.parametrize("raw, expected", [
    ({}, (True, 7, 30)),
    ({"session_history": 0, "session_history_days": "3", "session_history_max": 999}, (False, 3, 200)),
    ({"session_history_days": 0, "session_history_max": "x"}, (True, 1, 30)),
])
def test_history_config_is_normalised(tmp_path, raw, expected):
    cfg = Config(base=tmp_path)
    data = dict(cfg.get("agent_link"))
    data.update(raw)
    cfg.set("agent_link", data)
    cfg.save()
    link = Config(base=tmp_path).get("agent_link")
    assert (link["session_history"], link["session_history_days"], link["session_history_max"]) == expected


# ---------------------------------------------------------------- 开关入口

class _MenuPet:
    def __init__(self, cfg, *, with_toggle: bool) -> None:
        self.cfg = cfg
        self.toggled: list = []
        if with_toggle:
            self.toggle_session_history = self.toggled.append

    def toggle_agent_link(self, *_args) -> None:
        pass


def _menu_actions(pet) -> dict:
    menu = QMenu()
    menu_shared.add_agent_link_menu(menu, pet)
    submenu = menu.actions()[0].menu()
    pet.keep_alive = (menu, submenu)
    return {a.text(): a for a in submenu.actions() if not a.isSeparator()}


def test_agent_link_menu_has_the_switch_only_where_the_feature_exists(tmp_path):
    assert "记录最近的对话" not in _menu_actions(_MenuPet(Config(base=tmp_path), with_toggle=False))

    pet = _MenuPet(Config(base=tmp_path), with_toggle=True)
    action = _menu_actions(pet)["记录最近的对话"]
    assert action.isCheckable() and action.isChecked() is True
    action.trigger()
    assert pet.toggled == [False]


def test_facade_toggle_persists_and_announces_the_change(overlay_shell):
    from pet.sprite_menu_facade import SpriteMenuFacade

    seen = []
    overlay_shell.session_history.changed.connect(lambda: seen.append(1))
    SpriteMenuFacade(overlay_shell).toggle_session_history(False)
    assert overlay_shell._config.get("agent_link")["session_history"] is False
    assert seen == [1], "关掉后冻结的小鱼要立刻离场"


# ---------------------------------------------------------------- 保留天数 / 条数

def test_the_row_count_of_the_removed_list_is_dropped_from_old_configs(tmp_path):
    cfg = Config(base=tmp_path)
    cfg.set("agent_link", {**cfg.get("agent_link"), "session_history_rows": 12})
    cfg.save()
    assert "session_history_rows" not in Config(base=tmp_path).get("agent_link")


def test_limits_changed_elsewhere_rescan_when_the_shell_refreshes(overlay_shell):
    """保留天数 / 条数在配置全景「最近的对话」那组里改：壳的 ``refresh_settings`` 发一次变化，真变了才重扫一遍 transcript。"""
    service = overlay_shell.session_history
    seen, scans = [], []
    service.changed.connect(lambda: seen.append(1))
    service.rescan = lambda force=False: scans.append(force)
    overlay_shell.refresh_settings()
    assert seen == [1] and scans == [], "限额没变：不用重扫"
    overlay_shell._config.set("agent_link", {**overlay_shell._config.get("agent_link"), "session_history_days": 3})
    overlay_shell.refresh_settings()
    assert seen == [1, 1] and scans == [True]
    overlay_shell.refresh_settings()
    assert scans == [True], "限额没再变：不重扫"


def test_each_conversation_says_where_it_lives():
    """消息记录里的来源图标靠这个字段：VS Code / 本机终端 / WSL 终端 / 脚本。"""
    from pet.claude_session_history import HistoryEntry

    def host(**over):
        return HistoryEntry(**{"agent": "claude", "session_id": "x", **over}).host

    assert host(entrypoint="claude-vscode") == "vscode"
    assert host(agent="claude_wsl", entrypoint="claude-vscode") == "vscode", "WSL 里的 VS Code 仍是 VS Code"
    assert host(entrypoint="cli") == "terminal"
    assert host(agent="claude_wsl", entrypoint="cli") == "wsl"
    assert host(agent="claude_wsl") == "wsl"
    assert host(entrypoint="sdk-cli") == "script"
    assert host() == ""
