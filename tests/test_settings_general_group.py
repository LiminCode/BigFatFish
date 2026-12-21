# -*- coding: utf-8 -*-
"""「常规」域的语言、窗口与系统搬到配置全景（2026-12-20，设置表里的 ``general`` 组，平铺）。

这一组第一次碰到「同一项设置在这台机器上有没有」：全屏时隐藏、光标隐藏时穿透只有 Windows 有，Dock 图标只有 macOS 有，
直播捕获兼容在单窗口渲染（overlay）下没有任何消费者。所以设置表给单项加了 ``available``。这里守：

1. 声明：哪几项、什么控件、默认值就是配置的默认值；
2. 没有的项：页面上不画，硬写也拒（``unavailable``），别的平台 / 拓扑下又会出现；
3. 经 ``settings_api`` 用真的 ``Config`` 写：只动改了的顶层键，重新读盘读得回来；语言只认 zh / en；
4. 页面存了语言之后，进程里的界面语言跟着换；存不上退回时也退回。
"""
from __future__ import annotations

import json
import sys

import pytest

from pet import general_settings as gs
from pet import i18n
from pet import settings_audit
from pet import settings_table as st
from pet.config import Config
from pet.panorama import settings_api as api

KEYS = ["ui_language", "on_top", "auto_hide_fullscreen", "cursor_hidden_passthrough", "stream_capture_mode",
        "show_dock_icon", "tray_icon"]


@pytest.fixture(autouse=True)
def _language():
    i18n.set_language("zh")
    yield
    i18n.set_language("zh")


def _machine(monkeypatch, platform: str, topology: str = "overlay") -> None:
    monkeypatch.setattr(sys, "platform", platform)
    monkeypatch.setenv("PET_RENDER_TOPOLOGY", topology)


def _audit(tmp_path):
    return settings_audit.AuditLog(tmp_path / "settings-audit.jsonl")


def _ids(described: dict) -> list[str]:
    return [row["id"] for row in described["settings"]]


# ───────────────────────── 1. 声明 ─────────────────────────

def test_general_is_one_flat_group_with_the_features_own_defaults(tmp_path):
    st.validate()
    group = st.group("general")
    assert group.flat and group.domain == "general" and group.zone == "personal"
    assert [s.id for s in group.settings] == KEYS and list(group.normalize({})) == KEYS
    controls = {s.id: s.control for s in group.settings}
    assert controls == {"ui_language": "choice", "on_top": "toggle", "auto_hide_fullscreen": "toggle",
                        "cursor_hidden_passthrough": "toggle", "stream_capture_mode": "toggle", "show_dock_icon": "toggle",
                        "tray_icon": "text"}
    language = group.settings[0]
    assert language.choices == i18n.LANGUAGES and [value for value, _key in language.labels] == list(i18n.LANGUAGES)
    config = Config(tmp_path)
    assert st.values(group, st.stored(group, config)) == st.defaults(group) == {key: config.data[key] for key in KEYS}


def test_normalize_keeps_what_is_stored_and_falls_back_only_when_it_cannot_be_read():
    assert gs.normalize_settings(None) == gs.normalize_settings({}) == {
        "ui_language": "zh", "on_top": True, "auto_hide_fullscreen": True, "cursor_hidden_passthrough": True,
        "stream_capture_mode": False, "show_dock_icon": True, "tray_icon": ""}
    out = gs.normalize_settings({"ui_language": "EN", "on_top": False, "auto_hide_fullscreen": None, "stream_capture_mode": 1,
                                 "tray_icon": "  C:/icons/fish.png  ", "something_else": 7})
    assert out["ui_language"] == "en" and out["on_top"] is False and out["auto_hide_fullscreen"] is True
    assert out["stream_capture_mode"] is True and out["tray_icon"] == "C:/icons/fish.png" and "something_else" not in out
    assert gs.normalize_settings({"ui_language": "fr"})["ui_language"] == "zh"


# ───────────────────────── 2. 这台机器上没有的项 ─────────────────────────

@pytest.mark.parametrize("platform, topology, shown", [
    ("win32", "overlay", ["ui_language", "on_top", "auto_hide_fullscreen", "cursor_hidden_passthrough", "tray_icon"]),
    ("win32", "legacy", ["ui_language", "on_top", "auto_hide_fullscreen", "cursor_hidden_passthrough", "stream_capture_mode",
                         "tray_icon"]),
    ("darwin", "overlay", ["ui_language", "on_top", "show_dock_icon", "tray_icon"]),
    ("linux", "legacy", ["ui_language", "on_top", "tray_icon"]),
])
def test_the_page_draws_only_what_this_machine_has(tmp_path, monkeypatch, platform, topology, shown):
    _machine(monkeypatch, platform, topology)
    described = api.read(Config(tmp_path), "general")
    assert _ids(described) == shown
    assert [s.id for s in st.shown(st.group("general"))] == shown
    assert described["title"] == "语言、窗口与系统"
    for row in described["settings"]:
        assert row["title"] and row["hint"], row["id"]


def test_the_version_does_not_depend_on_which_items_are_shown(tmp_path, monkeypatch):
    """版本按整组的生效值算：换个平台看同一份配置，版本不变（不会因为少画两项就判页面过期）。"""
    config = Config(tmp_path)
    _machine(monkeypatch, "win32")
    on_windows = api.read(config, "general")["version"]
    _machine(monkeypatch, "darwin")
    assert api.read(config, "general")["version"] == on_windows


def test_writing_an_item_this_machine_does_not_have_is_refused_by_name(tmp_path, monkeypatch):
    _machine(monkeypatch, "win32", "overlay")
    config = Config(tmp_path)
    base = api.read(config, "general")["version"]
    for key, value in (("show_dock_icon", False), ("stream_capture_mode", True)):
        with pytest.raises(api.SettingsError) as refused:
            api.write(config, "general", {"base": base, "changes": {key: value, "on_top": False}}, audit=_audit(tmp_path))
        assert refused.value.status == 422 and refused.value.detail["errors"] == [{"id": key, "code": "unavailable"}]
    assert config.get("on_top") is True and config.get("stream_capture_mode") is False, "有一项不行，整次都不存"
    _machine(monkeypatch, "win32", "legacy")
    out = api.write(config, "general", {"base": base, "changes": {"stream_capture_mode": True}}, audit=_audit(tmp_path))
    assert out["changed"] == ["stream_capture_mode"] and config.get("stream_capture_mode") is True


def test_an_availability_check_that_blows_up_counts_as_not_available():
    def boom() -> bool:
        raise RuntimeError("probe failed")

    assert st.usable(st.Setting("x", "toggle")) is True
    assert st.usable(st.Setting("x", "toggle", available=lambda: False)) is False
    assert st.usable(st.Setting("x", "toggle", available=boom)) is False


# ───────────────────────── 3. 用真的配置写 ─────────────────────────

def test_a_page_write_touches_only_the_changed_top_level_keys(tmp_path, monkeypatch):
    _machine(monkeypatch, "win32")
    config = Config(tmp_path)
    config.set("pet_opacity", 80)
    assert config.save()
    before = api.read(config, "general")
    touched = []
    original = config.set
    monkeypatch.setattr(config, "set", lambda key, value: (touched.append(key), original(key, value))[1])
    out = api.write(config, "general", {"base": before["version"], "changes": {
        "on_top": False, "auto_hide_fullscreen": True, "tray_icon": "  C:/icons/fish.png "}}, audit=_audit(tmp_path))
    assert out["changed"] == ["on_top", "tray_icon"] and touched == ["on_top", "tray_icon"]
    on_disk = json.loads(config.path.read_text(encoding="utf-8"))
    assert on_disk["on_top"] is False and on_disk["tray_icon"] == "C:/icons/fish.png" and on_disk["pet_opacity"] == 80
    assert "general" not in on_disk
    fresh = Config(tmp_path)
    assert fresh.get("on_top") is False and fresh.get("tray_icon") == "C:/icons/fish.png"
    assert fresh.get("cursor_hidden_passthrough") is True and fresh.get("auto_hide_fullscreen") is True


@pytest.mark.parametrize("key", ["auto_hide_fullscreen", "cursor_hidden_passthrough", "stream_capture_mode", "show_dock_icon"])
def test_every_switch_survives_a_restart(tmp_path, monkeypatch, key):
    """这几个键页面存得进、下次启动也读得回（键要在 ``Config`` 读盘的名单里）。"""
    _machine(monkeypatch, "darwin" if key == "show_dock_icon" else "win32", "legacy")
    config = Config(tmp_path)
    flipped = not config.get(key)
    api.write(config, "general", {"base": api.read(config, "general")["version"], "changes": {key: flipped}}, audit=_audit(tmp_path))
    assert Config(tmp_path).get(key) is flipped


def test_language_takes_only_the_two_it_knows(tmp_path, monkeypatch):
    _machine(monkeypatch, "win32")
    config = Config(tmp_path)
    before = api.read(config, "general")
    row = before["settings"][0]
    assert row["id"] == "ui_language" and row["choices"] == ["zh", "en"] and row["labels"] == ["中文", "English"]
    with pytest.raises(api.SettingsError) as refused:
        api.write(config, "general", {"base": before["version"], "changes": {"ui_language": "fr"}}, audit=_audit(tmp_path))
    assert refused.value.detail["errors"] == [{"id": "ui_language", "code": "not_a_choice"}]
    out = api.write(config, "general", {"base": before["version"], "changes": {"ui_language": "en"}}, audit=_audit(tmp_path))
    assert out["changed"] == ["ui_language"] and Config(tmp_path).get("ui_language") == "en"


# ───────────────────────── 4. 存了之后进程里的语言跟着换 ─────────────────────────

def test_a_page_write_switches_the_running_language_and_a_failed_save_switches_it_back(tmp_path, monkeypatch):
    """页面写的是主进程里活的 ``Config``，不重读盘：进程里的界面语言靠 ``Config.set`` 对这个键的归一化来换
    （菜单、灵动岛下一次取文字就是新语言；写入返回的这一组描述也已经是新语言）。存不上退回时语言也得退回。"""
    _machine(monkeypatch, "win32")
    config = Config(tmp_path)
    before = api.read(config, "general")
    assert i18n.current_language() == "zh" and before["settings"][1]["title"] == "窗口置顶"
    out = api.write(config, "general", {"base": before["version"], "changes": {"ui_language": "en"}}, audit=_audit(tmp_path))
    assert i18n.current_language() == "en"
    assert out["title"] == "Language, window and system" and out["settings"][1]["title"] == "Always on top"

    monkeypatch.setattr(config, "save", lambda: False)
    with pytest.raises(api.SettingsError) as failed:
        api.write(config, "general", {"base": out["version"], "changes": {"ui_language": "zh"}}, audit=_audit(tmp_path))
    assert failed.value.code == "save_failed" and config.get("ui_language") == "en" and i18n.current_language() == "en"
