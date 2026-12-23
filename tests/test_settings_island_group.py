# -*- coding: utf-8 -*-
"""「桌面组件」域（灵动岛）搬到配置全景（2026-12-22，设置表里的 ``island`` 组）。

这一组带来三样设置表原来没有的东西：

- **存在别的键里的一项**（``Setting.outside``）：岛上的名字其实是当前角色的显示名（``character_aliases``），页面上仍和岛的别的项排在一起；
- **不给改的键不算进版本**：岛拖一下位置就变，不能因此把页面判成过期、丢掉用户刚点的那一下；
- **一串依赖**：岛关着时，挂在「显示信息槽」下面的「信息槽内容」也得灰。

图标怎么选在 ``tests/test_island_icon_pick.py``。
"""
from __future__ import annotations

import json
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

from pet import i18n, island_icon, island_settings, settings_audit
from pet import settings_table as st
from pet.config import Config
from pet.panorama import features
from pet.panorama import settings_api as api

app = QApplication.instance() or QApplication([])

KEYS = ["enabled", "show_icon", "icon", "show_name", "display_name", "show_info", "info_mode", "show_status", "card_source",
        "click_action", "style", "opacity", "accent", "event_effects", "edge_dock", "collision_enabled", "hidden_chat"]


@pytest.fixture(autouse=True)
def _chinese():
    i18n.set_language("zh")
    island_icon.forget()
    yield
    i18n.set_language("zh")


def _config(tmp_path, **island) -> Config:
    config = Config(tmp_path)
    config.set("dynamic_island", {**config.get("dynamic_island"), **island})
    assert config.save()
    return config


def _write(config, tmp_path, changes: dict, base: str = "") -> dict:
    return api.write(config, "island", {"base": base or api.read(config, "island")["version"], "changes": changes},
                     audit=settings_audit.AuditLog(tmp_path / "settings-audit.jsonl"))


def _row(described: dict, key: str) -> dict:
    return next(row for row in described["settings"] if row["id"] == key)


# ───────────────────────── 声明 ─────────────────────────

def test_the_group_declares_everything_the_settings_window_had():
    st.validate()
    group = st.group("island")
    assert group.config_key == "dynamic_island" and group.zone == "personal" and [s.id for s in group.settings] == KEYS
    assert set(group.not_editable) == {"x", "y", "dock_edge"}
    by_id = {s.id: s for s in group.settings}
    assert by_id["info_mode"].choices == ("time", "usage_today") and by_id["style"].choices == ("dark", "light", "glass", "metro")
    assert by_id["card_source"].choices == ("auto", "claude"), "余额那一项 2026-10-14 下线，不再给选"
    assert by_id["opacity"].bounds == (0.4, 1.0)
    assert {by_id[key].depends_on for key in KEYS[1:]} == {"enabled", "show_icon", "show_name", "show_info"}
    assert (by_id["icon"].depends_on, by_id["display_name"].depends_on, by_id["info_mode"].depends_on) == \
        ("show_icon", "show_name", "show_info")


@pytest.mark.parametrize("language", ["zh", "en"])
def test_every_item_and_every_choice_has_words(tmp_path, language):
    i18n.set_language(language)
    for row in api.read(Config(tmp_path), "island")["settings"]:
        assert row["title"] and row["hint"], row["id"]
        if row["control"] == "choice":
            assert len(row["labels"]) == len(row["choices"]) and all(row["labels"]), row["id"]
        assert "保存后" not in row["hint"] or row["id"] == "display_name", "页面上开关和下拉一动就存"
    hint = _row(api.read(Config(tmp_path), "island"), "info_mode")["hint"]
    assert "余额" not in hint and "自定义" not in hint


def test_the_alert_while_hidden_is_not_offered_without_the_chat_module(tmp_path, monkeypatch):
    monkeypatch.setattr(island_settings, "chat_available", lambda: False)
    assert "hidden_chat" not in [row["id"] for row in api.read(Config(tmp_path), "island")["settings"]]


# ───────────────────────── 用真的配置写 ─────────────────────────

def test_a_page_write_round_trips_and_leaves_the_position_alone(tmp_path):
    config = _config(tmp_path, x=2187, y=310, dock_edge="top")
    changes = {"style": "metro", "opacity": 0.55, "accent": "pink", "info_mode": "usage_today", "card_source": "claude",
               "click_action": "toggle_pet", "collision_enabled": False, "hidden_chat": False}
    assert set(_write(config, tmp_path, changes)["changed"]) == set(changes)
    on_disk = json.loads(config.path.read_text(encoding="utf-8"))["dynamic_island"]
    assert {key: on_disk[key] for key in changes} == changes
    assert (on_disk["x"], on_disk["y"], on_disk["dock_edge"]) == (2187, 310, "top") and on_disk["enabled"] is True
    assert "display_name" not in on_disk, "名字不存在这个键里"


def test_dragging_the_island_does_not_make_an_open_page_stale(tmp_path):
    config = _config(tmp_path)
    base = api.read(config, "island")["version"]
    config.set("dynamic_island", {**config.get("dynamic_island"), "x": 900, "y": 40, "dock_edge": "left"})
    assert config.save()
    assert _write(config, tmp_path, {"style": "light"}, base)["changed"] == ["style"]
    assert (config.get("dynamic_island")["x"], config.get("dynamic_island")["dock_edge"]) == (900, "left")
    with pytest.raises(api.SettingsError) as stale:
        _write(config, tmp_path, {"style": "dark"}, base)
    assert stale.value.code == "stale", "能改的项变了还是要判过期"


def test_at_least_one_part_stays_on_the_capsule(tmp_path):
    config = _config(tmp_path, show_icon=False, show_name=False, show_status=True, show_info=False)
    out = _write(config, tmp_path, {"show_status": False})
    assert _row(out, "show_info")["value"] is True, "全关了会自动留信息槽，页面拿到的就是新的样子"
    with pytest.raises(api.SettingsError) as refused:
        _write(config, tmp_path, {"show_info": False})
    assert refused.value.detail["errors"] == [{"id": "show_info", "code": "rejected"}]
    assert "至少" in _row(out, "show_info")["hint"], "说明里先讲清楚"


def test_an_old_balance_card_stays_until_the_user_changes_it(tmp_path):
    config = _config(tmp_path, card_source="balance")
    row = _row(api.read(config, "island"), "card_source")
    assert row["value"] == "balance" and row["choices"] == ["auto", "claude", "balance"] and "旧设置" in row["labels"][-1]
    _write(config, tmp_path, {"style": "light"})
    assert config.get("dynamic_island")["card_source"] == "balance"
    out = _write(config, tmp_path, {"card_source": "auto"})
    assert _row(out, "card_source")["choices"] == ["auto", "claude"]


# ───────────────────────── 名字：存在别的键里 ─────────────────────────

def test_the_name_is_the_current_characters_display_name(tmp_path):
    config = Config(tmp_path)
    config.set("character", "shenshen")
    config.set_character_alias("claude", "老克")
    assert _row(api.read(config, "island"), "display_name")["value"] == ""
    out = _write(config, tmp_path, {"display_name": "  大肥鱼  "})
    assert out["changed"] == ["display_name"] and _row(out, "display_name")["value"] == "大肥鱼"
    reloaded = Config(tmp_path)
    assert reloaded.character_display_name("shenshen") == "大肥鱼" and reloaded.character_alias("claude") == "老克"
    _write(config, tmp_path, {"display_name": ""})
    assert Config(tmp_path).get("character_aliases") == {"claude": "老克"}, "清空 = 恢复默认名"


def test_changing_something_else_never_touches_the_name(tmp_path, monkeypatch):
    config = Config(tmp_path)
    config.set_character_alias("shenshen", "菜单里改的")
    written = []
    original = config.set
    monkeypatch.setattr(config, "set", lambda key, value: (written.append(key), original(key, value))[1])
    _write(config, tmp_path, {"style": "light"})
    assert written == ["dynamic_island"]


def test_a_rename_from_the_menu_makes_the_page_stale(tmp_path):
    config = Config(tmp_path)
    config.set("character", "shenshen")
    config.save()
    base = api.read(config, "island")["version"]
    Config(tmp_path).set_character_alias("shenshen", "菜单里改的")
    with pytest.raises(api.SettingsError) as stale:
        _write(config, tmp_path, {"display_name": "页面上改的"}, base)
    assert stale.value.code == "stale" and Config(tmp_path).character_alias("shenshen") == "菜单里改的"


def test_a_name_that_is_too_long_is_refused_not_cut(tmp_path):
    with pytest.raises(api.SettingsError) as refused:
        _write(Config(tmp_path), tmp_path, {"display_name": "长" * 25})
    assert refused.value.detail["errors"] == [{"id": "display_name", "code": "rejected"}]


def test_a_failed_save_puts_both_keys_back(tmp_path, monkeypatch):
    config = Config(tmp_path)
    config.set("character", "shenshen")
    config.set_character_alias("shenshen", "原来的")
    monkeypatch.setattr(config, "save", lambda: False)
    with pytest.raises(api.SettingsError) as failed:
        _write(config, tmp_path, {"display_name": "新的", "style": "light"})
    assert failed.value.code == "save_failed"
    assert config.character_alias("shenshen") == "原来的" and config.get("dynamic_island")["style"] == "dark"


# ───────────────────────── 页面 ─────────────────────────

def test_the_tile_follows_the_switch():
    feature = next(f for f in features.FEATURES if f.id == "island")
    assert feature.inside == "settings" and feature.settings_group == "island" and not feature.writes
    assert feature.settings({})["enabled"] and not feature.settings({"dynamic_island": {"enabled": False}})["enabled"]


@pytest.mark.parametrize("language", ["zh", "en"])
def test_the_page_form_draws_every_item(tmp_path, language):
    from PySide6.QtQml import QJSEngine

    from tests.test_panorama_form import _run

    i18n.set_language(language)
    html = _run(QJSEngine(), api.read(Config(tmp_path), "island"), [], "", language=language)["html"]
    for key in KEYS:
        assert f'data-row="{key}"' in html, key
    assert "settings." not in html and "auto</option>" not in html.split('data-row="icon"')[1].split("</select>")[0], \
        "图标的值是一长串路径，选项上只写文字"


# ───────────────────────── 设置窗口 ─────────────────────────

def test_the_settings_window_keeps_one_jump_row_and_never_writes_the_keys(tmp_path, monkeypatch):
    from pet import modern_settings_dialog as settings_mod
    from pet import overlay_settings_command as command
    from pet.settings_widgets import SettingRow

    monkeypatch.setattr(settings_mod.autostart_mod, "is_enabled", lambda: False)
    config = Config(tmp_path)
    dialog = settings_mod.ModernSettingsDialog(config, include_ai=True)
    try:
        labels = [dialog.sidebar.item(i).text() for i in range(dialog.sidebar.count())]
        page = dialog.pages.widget(labels.index("桌面组件"))
        assert [row.objectName() for row in page.findChildren(SettingRow)] == ["settingRow_island_moved"]
        assert not [name for name in vars(dialog) if name.startswith("island_") and name != "island_open_panorama"]
        sent = []
        monkeypatch.setattr(command, "write_command", lambda directory, name, **extra: sent.append((name, extra)) or True)
        dialog.island_open_panorama.click()
        assert sent == [(command.CMD_OPEN_PANORAMA, {"focus": "island"})]
        for query in ("信息槽内容", "果冻墙", "主题色"):
            dialog.search_edit.setText(query)
            app.processEvents()
            assert [r.objectName() for r in dialog._search_matches] == ["settingRow_island_moved"], query
        dialog.search_edit.setText("")
        written = []
        original = config.set
        monkeypatch.setattr(config, "set", lambda key, value: (written.append(key), original(key, value))[1])
        assert dialog._write_config()
        assert written and not {"dynamic_island", "character_aliases"} & set(written)
    finally:
        dialog.reject()
        dialog.deleteLater()
        app.processEvents()
