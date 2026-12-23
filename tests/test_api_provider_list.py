# -*- coding: utf-8 -*-
"""API/Provider 列表：设置页可添加、切换、删除多套 API 配置。"""
from __future__ import annotations

import threading

from PySide6.QtWidgets import QApplication

from pet.config import Config


def _app():
    return QApplication.instance() or QApplication([])


def test_modern_ai_page_provider_list_add_switch_delete(tmp_path, monkeypatch):
    """现代设置 AI 页：API 列表同样支持添加/切换/删除。"""
    import pet.modern_settings_dialog as settings_mod

    monkeypatch.setattr(settings_mod.autostart_mod, "is_enabled", lambda: False)
    _app()
    cfg = Config(tmp_path)
    dlg = settings_mod.ModernSettingsDialog(cfg, include_ai=True)
    try:
        page = dlg.ai_page
        assert page.provider_combo.count() == 1
        assert page.settings.active_provider == "openai-main"

        page._add_provider()
        new_pid = page.settings.active_provider
        assert page.provider_combo.count() == 2
        assert new_pid != "openai-main"

        page.name.setText("Second API")
        page.provider_combo.setCurrentData("openai-main")
        assert page.settings.active_provider == "openai-main"
        page.provider_combo.setCurrentData(new_pid)
        assert page.name.text() == "Second API"

        page._delete_provider()
        assert page.provider_combo.count() == 1
        assert page.settings.providers.keys() == {"openai-main"}
    finally:
        dlg.close()
        _app().processEvents()


# ---------------------------------------------------------------- 现代设置 AI 页：列表看得见自己的改动
# 2026-11-13 用户反馈：「添加了一个模型，保存后看不到在哪里」——下拉框里那一项一直显示添加时的
# 「DeepSeek 副本 · deepseek-v4-flash」，不跟名称 / 模型的编辑走，也看不出聊天在用哪一项。

def _modern_dialog(tmp_path, monkeypatch):
    import pet.modern_settings_dialog as settings_mod

    monkeypatch.setattr(settings_mod.autostart_mod, "is_enabled", lambda: False)
    _app()
    return settings_mod.ModernSettingsDialog(Config(tmp_path), include_ai=True)


def _labels(page) -> list[str]:
    return [page.provider_combo.itemText(i) for i in range(page.provider_combo.count())]


def test_modern_provider_label_follows_name_and_model_edits(tmp_path, monkeypatch):
    from pet.i18n import t

    dlg = _modern_dialog(tmp_path, monkeypatch)
    try:
        page = dlg.ai_page
        page._add_provider()
        page.name.setText("Claude")
        page.model.setText("claude-sonnet-5-5")
        assert page.provider_combo.currentText().startswith("Claude · claude-sonnet-5-5"), _labels(page)
        assert t("settings.ai.in_use") not in page.provider_combo.currentText(), "新加的那项还没保存，不是在用的"
    finally:
        dlg.close()
        _app().processEvents()


def test_modern_provider_in_use_marker_moves_on_save(tmp_path, monkeypatch):
    from pet.i18n import t

    in_use = t("settings.ai.in_use")
    dlg = _modern_dialog(tmp_path, monkeypatch)
    try:
        page = dlg.ai_page
        assert in_use in _labels(page)[0], "聊天在用的那一项要标出来"
        page._add_provider()
        page.name.setText("Claude")
        page.model.setText("claude-sonnet-5-5")
        dlg.save_button.click()                       # 「保存」：写盘不关窗
        labels = _labels(page)
        assert in_use not in labels[0] and in_use in labels[1], labels
        assert labels[1].startswith("Claude · claude-sonnet-5-5")
        row = dlg.findChild(type(page._test_row), "settingRow_provider_list")
        assert row.hint_label.text() == t("settings.ai.pick_model_service_edit_switch"), "保存后提示复原"
        reloaded = dlg.config.chat_settings()
        assert reloaded.providers[reloaded.active_provider].name == "Claude"
    finally:
        dlg.close()
        _app().processEvents()


def test_modern_add_provider_says_what_to_do_next(tmp_path, monkeypatch):
    from pet.i18n import t

    dlg = _modern_dialog(tmp_path, monkeypatch)
    try:
        page = dlg.ai_page
        row = dlg.findChild(type(page._test_row), "settingRow_provider_list")   # 设置窗口会把行搬进自己的页面
        before = row.hint_label.text()
        page._add_provider()
        assert row.hint_label.text() == t("settings.ai.added_next_step", name=page.name.text())
        assert row.hint_label.text() != before
        assert page.name.selectedText() == page.name.text(), "名称已全选：直接打字就替换掉「副本」"
        page.provider_combo.setCurrentData("openai-main")
        assert row.hint_label.text() == before, "切走后提示复原"
    finally:
        dlg.close()
        _app().processEvents()


def test_modern_provider_section_uses_plain_words():
    """用户问「API 列表是什么」：分节名和提示不再用 API 列表 / Provider / active_provider 这类内部词。"""
    import json
    from pathlib import Path

    zh = json.loads((Path(__file__).resolve().parents[1] / "pet" / "locale" / "zh.json").read_text(encoding="utf-8"))
    for key in ("settings.ai.api_list", "settings.dlg.api_list", "settings.ai.provider_name",
                "settings.ai.pick_model_service_edit_switch", "settings.ai.check_current_provider_api_address"):
        text = zh[key]
        assert "API 列表" not in text and "Provider" not in text and "active_provider" not in text, (key, text)


def test_modern_select_item_text_can_change():
    from pet.settings_widgets import ModernSelect

    _app()
    select = ModernSelect()
    select.addItem("a", 1)
    select.addItem("b", 2)
    select.setItemText(0, "a2")
    select.setItemText(1, "b2")
    assert select.currentText() == "a2" and select.text() == "a2"
    assert select.itemText(1) == "b2"


# ---------------------------------------------------------------- 测试连接通过 ≠ 已经在用
# 2026-11-14 用户：「我设定了 Claude API，连接测试成功，但悬浮岛上的状态没有更新」——表单里填好的
# Claude 还没保存，岛体检的是盘上那一项（「DeepSeek 副本」）。测试通过时要说清楚：保存后才生效。

class _MemoryStore:
    values: dict = {}

    def __init__(self, *_args, **_kwargs):
        pass

    available = True

    def get(self, ref):
        return self.values.get(ref, "")

    def set(self, ref, value):
        self.values[ref] = value
        return True


def _run_test_and_wait(page):
    page._run_test()
    page._test_thread.join(10)
    for _ in range(20):
        _app().processEvents()
        if page._test_thread is None:
            break
    assert page._test_thread is None, "测试结果没回到界面"
    return page.test_result.text()


def test_modern_connection_test_says_save_before_it_is_used(tmp_path, monkeypatch):
    from pet.i18n import t

    monkeypatch.setattr("pet.chat.models.SecretStore", _MemoryStore)
    _MemoryStore.values = {"provider/openai-main": "sk-saved"}
    dlg = _modern_dialog(tmp_path, monkeypatch)
    try:
        page = dlg.ai_page
        page._test_connection = lambda provider, timeout=10.0: (True, "连接成功")
        reminder = t("settings.ai.test_ok_not_saved")

        assert reminder not in _run_test_and_wait(page), "测的就是在用的配置：不用提醒"

        page.url.setText("https://api.anthropic.com")
        page.key.setText("sk-ant-new")
        assert reminder in _run_test_and_wait(page), "表单改过还没保存：要说保存后才生效"

        dlg.save_button.click()
        assert reminder not in _run_test_and_wait(page), "保存之后测的就是在用的"

        page._add_provider()
        assert reminder in _run_test_and_wait(page), "新加的服务保存前不是在用的那一项"

        page._test_connection = lambda provider, timeout=10.0: (False, "认证失败")
        assert reminder not in _run_test_and_wait(page), "没通过就不谈保存"
    finally:
        dlg.close()
        _app().processEvents()


def test_modern_provider_id_is_not_reused_after_delete(tmp_path, monkeypatch):
    """删除后再次添加不能复用已删除的 provider_id：保存合并时会被当成删掉的那一项过滤掉。"""
    dlg = _modern_dialog(tmp_path, monkeypatch)
    try:
        page = dlg.ai_page
        page._add_provider()
        first = page.settings.active_provider
        page._delete_provider()
        page._add_provider()
        second = page.settings.active_provider
        assert second != first
        assert first not in page.settings.providers and second in page.settings.providers
    finally:
        dlg.close()
        _app().processEvents()


def test_modern_switching_providers_keeps_an_unsaved_key(tmp_path, monkeypatch):
    """切走再切回：填了还没保存的 Key 还在。"""
    monkeypatch.setattr("pet.chat.models.SecretStore", _MemoryStore)
    _MemoryStore.values = {}
    dlg = _modern_dialog(tmp_path, monkeypatch)
    try:
        page = dlg.ai_page
        page._add_provider()
        added = page.settings.active_provider
        page.key.setText("sk-draft")
        page.provider_combo.setCurrentData("openai-main")
        assert page.key.text() == ""
        page.provider_combo.setCurrentData(added)
        assert page.key.text() == "sk-draft"
    finally:
        dlg.close()
        _app().processEvents()


def test_modern_page_warns_when_the_keychain_is_unavailable(tmp_path, monkeypatch):
    """钥匙串用不了：提示一次，Key 只留在内存里，配置文件里没有明文。"""
    import pet.chat.ai_settings_page as page_mod

    class NoStore(_MemoryStore):
        def set(self, _ref, _value):
            return False

    warnings = []
    monkeypatch.setattr("pet.chat.models.SecretStore", NoStore)
    monkeypatch.setattr(page_mod.QMessageBox, "warning", lambda *args, **_kwargs: warnings.append(args))
    NoStore.values = {}
    dlg = _modern_dialog(tmp_path, monkeypatch)
    try:
        page = dlg.ai_page
        page.key.setText("sk-new")
        dlg.save_button.click()
        assert len(warnings) == 1
        assert page.settings.active_config.api_key == "sk-new"
        assert "sk-new" not in dlg.config.path.read_text(encoding="utf-8")
    finally:
        dlg.close()
        _app().processEvents()


def test_modern_connection_test_ignores_clicks_while_running(tmp_path, monkeypatch):
    """测试进行中再点不发第二个请求；完成后可以再测。"""
    monkeypatch.setattr("pet.chat.models.SecretStore", _MemoryStore)
    _MemoryStore.values = {}
    dlg = _modern_dialog(tmp_path, monkeypatch)
    release = threading.Event()
    calls = []

    def probe(_provider, timeout=10.0):
        calls.append(timeout)
        release.wait(10)
        return True, "ok"

    try:
        page = dlg.ai_page
        page._test_connection = probe
        page._run_test()
        page._run_test()
        page._run_test()
        release.set()
        page._test_thread.join(10)
        for _ in range(20):
            _app().processEvents()
        assert len(calls) == 1 and page.test_button.isEnabled()
        _run_test_and_wait(page)
        assert len(calls) == 2
    finally:
        release.set()
        dlg.close()
        _app().processEvents()
