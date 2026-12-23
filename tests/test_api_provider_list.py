# -*- coding: utf-8 -*-
"""设置窗口「AI 与对话」里剩下的模型服务列表：一行一个，看得出哪个在用；加和删存了才生效。

各项设置和「哪个在用」搬到了配置全景，见 ``tests/test_settings_model_service_group.py``。
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication, QListWidget

from pet.config import Config
from pet.i18n import t

app = QApplication.instance() or QApplication([])


@pytest.fixture
def page(tmp_path, monkeypatch):
    import pet.modern_settings_dialog as settings_mod

    monkeypatch.setattr(settings_mod.autostart_mod, "is_enabled", lambda: False)
    dialog = settings_mod.ModernSettingsDialog(Config(tmp_path), include_ai=True)
    yield dialog.ai_page
    dialog.close()
    app.processEvents()


def _labels(page) -> list[str]:
    return [page.provider_combo.itemText(i) for i in range(page.provider_combo.count())]


def test_services_are_rows_you_can_all_see_and_the_one_in_use_is_marked(page):
    page._add_provider()
    services = page.provider_combo
    assert isinstance(services, QListWidget) and services.height() >= 2 * services.sizeHintForRow(0), "两行都看得见，不用滚"
    labels = _labels(page)
    assert t("settings.ai.in_use") in labels[0] and t("settings.ai.in_use") not in labels[1]
    assert labels[1] == "DeepSeek 副本 · deepseek-v4-flash"


def test_adding_says_what_to_do_next_until_another_row_is_picked(page):
    before = page._list_row.hint_label.text()
    page._add_provider()
    assert page._list_row.hint_label.text() == t("settings.ai.added_next_step", name="DeepSeek 副本") != before
    page.provider_combo.setCurrentData("openai-main")
    assert page._list_row.hint_label.text() == before


def test_the_last_service_and_the_one_in_use_cannot_be_deleted(page):
    assert not page.delete_provider_btn.isEnabled()
    page._delete_provider()
    assert page.provider_combo.count() == 1
    page._add_provider()
    assert page.delete_provider_btn.isEnabled()
    page.provider_combo.setCurrentData("openai-main")
    assert not page.delete_provider_btn.isEnabled()


def test_an_id_is_not_reused_after_a_delete(page):
    """删掉的那个的 Key 还在钥匙串里：新加的要是接过同一个 id，就会用上别人的 Key。"""
    page._add_provider()
    first = page.provider_combo.currentData()
    page._delete_provider()
    page._add_provider()
    assert page.provider_combo.currentData() != first
    page.save()
    page._delete_provider()
    page.save()
    page._add_provider()
    assert page.provider_combo.currentData() not in (first, "openai-main")


def test_a_copy_starts_without_a_key(page):
    page.config.data["chat"]["providers"]["openai-main"]["api_key"] = "sk-only-in-memory"
    page._add_provider()
    made = page._added[page.provider_combo.currentData()]
    assert "api_key" not in made and made["api_key_ref"] == f"provider/{page.provider_combo.currentData()}"


def test_saving_without_adding_or_deleting_does_not_touch_the_services(page):
    before = page.config.get("chat")
    page.save()
    assert page.config.get("chat") is before


def test_the_list_uses_plain_words():
    """用户问「API 列表是什么」：不用 API 列表 / Provider / active_provider 这类内部词。"""
    zh = json.loads((Path(__file__).resolve().parents[1] / "pet" / "locale" / "zh.json").read_text(encoding="utf-8"))
    for key in ("settings.ai.api_list", "settings.dlg.api_list", "settings.ai.provider_name", "settings.ai.list_hint"):
        assert "API 列表" not in zh[key] and "Provider" not in zh[key] and "active_provider" not in zh[key], key


def test_select_item_text_can_change():
    from pet.settings_widgets import ModernSelect

    select = ModernSelect()
    select.addItem("a", 1)
    select.addItem("b", 2)
    select.setItemText(0, "a2")
    select.setItemText(1, "b2")
    assert select.currentText() == "a2" and select.text() == "a2" and select.itemText(1) == "b2"
