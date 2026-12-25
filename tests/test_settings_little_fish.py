# -*- coding: utf-8 -*-
"""小肥鱼自己的设置窗口（``--instance slot-N``）：只出现真的能给它单独设的行，其余指到主肥鱼。"""

from __future__ import annotations

import pytest
from PySide6.QtWidgets import QApplication, QLabel

from pet import modern_settings_dialog as settings_mod
from pet import settings_little_fish as little
from pet.config import Config
from pet.i18n import t
from pet.overlay_slot_settings import PER_SLOT_SETTING_KEYS
from pet.settings_widgets import SettingRow

app = QApplication.instance() or QApplication([])

#: 能单独设、但没有对应行的键：换皮在配置全景 / 菜单里，解码器回收时长没有界面
WITHOUT_ROW = {"character", "ffmpeg_recycle_minutes"}


@pytest.fixture
def open_settings(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(settings_mod.autostart_mod, "is_enabled", lambda: False)
    monkeypatch.setattr(settings_mod.autostart_mod, "set_enabled", lambda on: calls.append(on) or True)
    opened = []

    def open_(slot: str = "slot-1"):
        dialog = settings_mod.ModernSettingsDialog(Config(tmp_path, instance_id=slot), include_ai=True)
        dialog.autostart_calls = calls
        opened.append(dialog)
        return dialog

    yield open_
    for dialog in opened:
        dialog._saved_via_button = True      # 收尾不再触发关窗保存
        dialog.deleteLater()
    app.processEvents()


def _domains(dialog) -> list[str]:
    return [dialog.sidebar.item(i).text() for i in range(dialog.sidebar.count())]


def _rows(dialog) -> set[str]:
    return {row.objectName().removeprefix("settingRow_") for row in dialog.pages.findChildren(SettingRow)}


def test_the_offered_rows_are_the_settings_the_running_fish_reads():
    assert set(little.OWN_ROWS.values()) == (PER_SLOT_SETTING_KEYS | {"collision_enabled"}) - WITHOUT_ROW


def test_a_little_fish_sees_only_its_own_rows(open_settings):
    dialog = open_settings()
    assert _domains(dialog) == ["肥鱼", "互动"]
    assert _rows(dialog) == set(little.OWN_ROWS)
    dialog.search_edit.setText("备份")
    assert dialog.search_status.text() == t("settings.dlg.no_matching_settings"), "搜索也翻不到不归它的设置"


def test_every_page_says_where_the_rest_is(open_settings):
    pages = open_settings().pages
    for index in range(pages.count()):
        notes = [label.text() for label in pages.widget(index).findChildren(QLabel, "settingHint")]
        assert t("settings.little_fish.others_in_main") in notes


def test_the_main_fish_has_every_domain_and_no_note(open_settings):
    dialog = open_settings("")
    assert len(_domains(dialog)) == 10 and set(little.OWN_ROWS) < _rows(dialog)
    assert t("settings.little_fish.others_in_main") not in [
        label.text() for label in dialog.pages.findChildren(QLabel, "settingHint")]


def test_saving_changes_only_what_the_little_fish_edited(open_settings, tmp_path):
    main = Config(tmp_path)
    main.set("pet_opacity", 70)
    main.save()
    dialog = open_settings()
    dialog.speed_select.setCurrentData(2.0)
    dialog.save_exit_button.click()
    assert Config(tmp_path, instance_id="slot-1").get("playback_speed") == 2.0
    assert (Config(tmp_path).get("playback_speed"), Config(tmp_path).get("pet_opacity")) == (1.0, 70)
    assert dialog.autostart_calls == [], "开机自启是整个程序的，小肥鱼的窗口不碰"


def test_the_window_looks_like_the_main_fishs(open_settings, tmp_path):
    """出生时抄下的主题会过时：主肥鱼后来换成深色，这扇窗也是深色。"""
    Config(tmp_path, instance_id="slot-1").save()
    main = Config(tmp_path)
    main.set("context_menu_appearance", {"theme": "dark"})
    main.save()
    assert open_settings().property("settingsDark") is True
