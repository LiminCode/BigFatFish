# -*- coding: utf-8 -*-
"""「通知」域搬到配置全景（2026-12-22，设置表里的 ``notifications`` 组）：读取、叠放、弹窗共 11 项。

这一组带来两样设置表原来没有的东西，这里一起守：

- **下拉的可选值要现问这台机器**（``Setting.live_choices``）：弹在哪块屏，列的是此刻接着的屏幕；记着的那块屏拔掉了也还在；
- **功能自己会把写法理顺**（``Setting.tidy``）：应用名存成小写、去重，「Slack」不能因为存成了「slack」就被判成没存上。

另外守：用真的 ``Config`` 写读得回；用不了的机器整组灰着；表单画得出每一项；设置窗口只剩一行跳转、保存时不碰这个键。
"""
from __future__ import annotations

import json
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

from pet import i18n
from pet import notification_center as nc
from pet import notification_toast
from pet import settings_audit
from pet import settings_table as st
from pet.config import Config
from pet.panorama import features
from pet.panorama import settings_api as api

app = QApplication.instance() or QApplication([])

KEYS = ["enabled", "poll_seconds", "apps", "stack.slack", "stack.chrome", "stack.other",
        "toast.enabled", "toast.corner", "toast.screen", "toast.seconds", "toast.max_visible"]


class _Size:
    def __init__(self, w, h):
        self._w, self._h = w, h

    def width(self):
        return self._w

    def height(self):
        return self._h


class _Screen:
    def __init__(self, name, w=2560, h=1440):
        self._name, self._size = name, _Size(w, h)

    def name(self):
        return self._name

    def size(self):
        return self._size


@pytest.fixture(autouse=True)
def _machine(monkeypatch):
    """一台能读通知中心、接着两块屏的机器；界面语言中文。"""
    i18n.set_language("zh")
    monkeypatch.setattr(nc, "available", lambda: True)
    _plug(monkeypatch, _Screen("G3223Q", 3840, 2160), _Screen("U2720Q"))
    yield
    i18n.set_language("zh")


def _plug(monkeypatch, *screens):
    class FakeGui:
        @staticmethod
        def screens():
            return list(screens)

        @staticmethod
        def primaryScreen():
            return screens[0] if screens else None

    monkeypatch.setattr(notification_toast, "QGuiApplication", FakeGui)


def _audit(tmp_path):
    return settings_audit.AuditLog(tmp_path / "settings-audit.jsonl")


def _row(described: dict, key: str) -> dict:
    return next(row for row in described["settings"] if row["id"] == key)


def _write(config, tmp_path, changes: dict) -> dict:
    return api.write(config, "notifications", {"base": api.read(config, "notifications")["version"], "changes": changes},
                     audit=_audit(tmp_path))


# ───────────────────────── 声明 ─────────────────────────

def test_the_group_declares_everything_the_settings_window_had(tmp_path):
    st.validate()
    group = st.group("notifications")
    assert group.config_key == nc.CONFIG_KEY and not group.flat and group.zone == "personal"
    assert [s.id for s in group.settings] == KEYS
    assert {s.id: s.control for s in group.settings} == {
        "enabled": "toggle", "poll_seconds": "number", "apps": "lines", "stack.slack": "choice", "stack.chrome": "choice",
        "stack.other": "choice", "toast.enabled": "toggle", "toast.corner": "choice", "toast.screen": "choice",
        "toast.seconds": "number", "toast.max_visible": "number"}
    by_id = {s.id: s for s in group.settings}
    for name, choices in nc.STACK_CHOICES.items():
        assert by_id[f"stack.{name}"].choices == choices
    assert by_id["toast.corner"].choices == nc.TOAST_CORNERS
    assert by_id["poll_seconds"].bounds == nc.POLL_RANGE and by_id["toast.seconds"].bounds == nc.TOAST_SECONDS_RANGE
    assert by_id["toast.max_visible"].bounds == nc.TOAST_MAX_RANGE
    for key in ("toast.corner", "toast.screen", "toast.seconds", "toast.max_visible"):
        assert by_id[key].depends_on == "toast.enabled", key
    assert set(group.not_editable) == {"keep"}


@pytest.mark.parametrize("language", ["zh", "en"])
def test_every_item_and_every_choice_has_words(tmp_path, language):
    i18n.set_language(language)
    described = api.read(Config(tmp_path), "notifications")
    assert described["title"] and described["available"]
    for row in described["settings"]:
        assert row["title"] and row["hint"], row["id"]
        if row["control"] == "choice":
            assert len(row["labels"]) == len(row["choices"]) and all(row["labels"]), row["id"]


# ───────────────────────── 弹在哪块屏：可选值现问这台机器 ─────────────────────────

def test_the_screen_list_is_whatever_is_plugged_in_right_now(tmp_path, monkeypatch):
    config = Config(tmp_path)
    row = _row(api.read(config, "notifications"), "toast.screen")
    assert row["choices"] == [nc.TOAST_SCREEN_PRIMARY, nc.TOAST_SCREEN_CURSOR, "G3223Q", "U2720Q"] and row["value"] == "primary"
    assert row["labels"][2:] == ["1 · 3840×2160（主屏）", "2 · 2560×1440"]
    _plug(monkeypatch, _Screen("U2720Q"))
    assert _row(api.read(config, "notifications"), "toast.screen")["choices"][2:] == ["U2720Q"]


def test_picking_a_screen_is_checked_against_what_is_plugged_in(tmp_path):
    config = Config(tmp_path)
    assert _write(config, tmp_path, {"toast.screen": "U2720Q"})["changed"] == ["toast.screen"]
    with pytest.raises(api.SettingsError) as refused:
        _write(config, tmp_path, {"toast.screen": "Never Seen"})
    assert refused.value.detail["errors"] == [{"id": "toast.screen", "code": "not_a_choice"}]
    assert Config(tmp_path).get(nc.CONFIG_KEY)["toast"]["screen"] == "U2720Q"


def test_an_unplugged_screen_stays_chosen_until_the_user_changes_it(tmp_path, monkeypatch):
    config = Config(tmp_path)
    _write(config, tmp_path, {"toast.screen": "U2720Q"})
    _plug(monkeypatch, _Screen("G3223Q", 3840, 2160))
    row = _row(api.read(config, "notifications"), "toast.screen")
    assert row["value"] == "U2720Q" and row["choices"][-1] == "U2720Q" and row["labels"][-1] == "没接上"
    _write(config, tmp_path, {"toast.enabled": True})
    assert config.get(nc.CONFIG_KEY)["toast"]["screen"] == "U2720Q", "改别的项不偷偷换成主屏"


def test_screens_without_a_name_or_with_the_same_name_are_not_listed_twice(monkeypatch):
    _plug(monkeypatch, _Screen(""), _Screen("U2720Q"), _Screen("U2720Q"))
    assert [value for value, _text in notification_toast.screen_choices("primary")] == ["U2720Q"]


def test_a_live_list_that_fails_still_offers_the_stored_value():
    def boom(_current):
        raise RuntimeError("no screens")

    setting = st.Setting("x", "choice", choices=("primary",), live_choices=boom)
    assert st.live_choices(setting, "primary") == ()
    assert st.live_choices(setting, "Gone") == (("Gone", ""),), "问不出来也不能让页面上的下拉显示成别的值"
    assert st.live_choices(st.Setting("x", "choice", choices=("a",)), "b") == (), "没有声明的下拉照旧"


# ───────────────────────── 认哪些应用：写法由功能理顺 ─────────────────────────

@pytest.mark.parametrize("typed, stored", [
    (["Slack", " Chrome ", "slack"], ["slack", "chrome"]),
    (["slack, chrome"], ["slack", "chrome"]),
    (["*"], ["*"]),
    ([], ["slack"]),
])
def test_app_names_are_tidied_not_refused(tmp_path, typed, stored):
    config = Config(tmp_path)
    config.set(nc.CONFIG_KEY, {"apps": ["teams"]})
    out = _write(config, tmp_path, {"apps": typed})
    assert out["changed"] == ["apps"] and _row(out, "apps")["value"] == stored
    assert config.get(nc.CONFIG_KEY)["apps"] == stored


def test_tidy_does_not_hide_a_value_the_feature_really_replaced():
    group = st.Group("x", "d", "x", "personal", lambda raw: {"a": "fallback"}, (st.Setting("a", "text", tidy=str.lower),))
    assert st.check_changes(group, {}, {"a": "Mine"}) == (None, [{"id": "a", "code": "rejected"}])


# ───────────────────────── 用真的配置写 ─────────────────────────

def test_a_page_write_round_trips_and_keeps_the_rest_of_the_group(tmp_path):
    config = Config(tmp_path)
    config.set(nc.CONFIG_KEY, {"keep": 80, "poll_seconds": 7})
    assert config.save()
    out = _write(config, tmp_path, {"toast.enabled": True, "toast.corner": "bottom_left", "toast.seconds": 0,
                                    "toast.max_visible": 3, "stack.slack": "app", "stack.other": "off"})
    assert set(out["changed"]) == {"toast.enabled", "toast.corner", "toast.seconds", "toast.max_visible", "stack.slack", "stack.other"}
    on_disk = json.loads(config.path.read_text(encoding="utf-8"))[nc.CONFIG_KEY]
    assert on_disk["toast"] == {"enabled": True, "corner": "bottom_left", "screen": "primary", "seconds": 0, "max_visible": 3}
    assert on_disk["stack"] == {"slack": "app", "chrome": "site", "other": "off"}
    assert on_disk["keep"] == 80 and on_disk["poll_seconds"] == 7 and on_disk["apps"] == ["slack"]


def test_numbers_outside_the_range_are_named_not_clamped(tmp_path):
    config = Config(tmp_path)
    with pytest.raises(api.SettingsError) as refused:
        _write(config, tmp_path, {"poll_seconds": 1, "toast.max_visible": 11, "enabled": False})
    assert refused.value.detail["errors"] == [{"id": "poll_seconds", "code": "out_of_range"},
                                              {"id": "toast.max_visible", "code": "out_of_range"}]
    assert nc.normalize(config.get(nc.CONFIG_KEY))["enabled"] is True


def test_a_machine_without_the_notification_centre_shows_the_group_greyed_with_the_reason(tmp_path, monkeypatch):
    monkeypatch.setattr(nc, "available", lambda: False)
    config = Config(tmp_path)
    described = api.read(config, "notifications")
    assert described["available"] is False and "winrt" in described["unavailable"] and len(described["settings"]) == len(KEYS)
    with pytest.raises(api.SettingsError) as refused:
        _write(config, tmp_path, {"enabled": False})
    assert refused.value.code == "unavailable"


# ───────────────────────── 页面 ─────────────────────────

def test_the_tile_is_on_only_when_both_switches_are_on():
    def on(**raw):
        return next(f for f in features.FEATURES if f.id == "notifications").settings({nc.CONFIG_KEY: raw})["enabled"]

    assert not on() and not on(enabled=False, toast={"enabled": True})
    assert on(toast={"enabled": True})
    feature = next(f for f in features.FEATURES if f.id == "notifications")
    assert feature.inside == "settings" and feature.settings_group == "notifications" and not feature.writes


@pytest.mark.parametrize("language", ["zh", "en"])
def test_the_page_form_draws_every_item(tmp_path, language):
    from PySide6.QtQml import QJSEngine

    from tests.test_panorama_form import _run

    i18n.set_language(language)
    html = _run(QJSEngine(), api.read(Config(tmp_path), "notifications"), [], "", language=language)["html"]
    for key in KEYS:
        assert f'data-row="{key}"' in html, key
    assert html.count('role="switch"') == 2 and "settings." not in html and 'value="U2720Q"' in html


# ───────────────────────── 设置窗口 ─────────────────────────

def test_the_settings_window_keeps_one_jump_row_and_never_writes_the_key(tmp_path, monkeypatch):
    from pet import modern_settings_dialog as settings_mod
    from pet import overlay_settings_command as command
    from pet.settings_widgets import SettingRow

    monkeypatch.setattr(settings_mod.autostart_mod, "is_enabled", lambda: False)
    config = Config(tmp_path)
    dialog = settings_mod.ModernSettingsDialog(config, include_ai=True)
    try:
        labels = [dialog.sidebar.item(i).text() for i in range(dialog.sidebar.count())]
        assert labels.index("通知") == labels.index("桌面组件") + 1
        page = dialog.pages.widget(labels.index("通知"))
        rows = [row.objectName() for row in page.findChildren(SettingRow)]
        assert rows == ["settingRow_notifications_moved"]
        assert not [name for name in vars(dialog) if name.startswith("notifications_") and name != "notifications_open_panorama"]
        sent = []
        monkeypatch.setattr(command, "write_command", lambda directory, name, **extra: sent.append((name, extra)) or True)
        dialog.notifications_open_panorama.click()
        assert sent == [(command.CMD_OPEN_PANORAMA, {"focus": "notifications"})]
        for query in ("自己弹通知", "弹在哪块屏", "Slack 怎么叠"):
            dialog.search_edit.setText(query)
            app.processEvents()
            assert [r.objectName() for r in dialog._search_matches] == ["settingRow_notifications_moved"], query
        dialog.search_edit.setText("")
        written = []
        original = config.set
        monkeypatch.setattr(config, "set", lambda key, value: (written.append(key), original(key, value))[1])
        assert dialog._write_config()
        assert written and nc.CONFIG_KEY not in written
    finally:
        dialog.reject()
        dialog.deleteLater()
        app.processEvents()
