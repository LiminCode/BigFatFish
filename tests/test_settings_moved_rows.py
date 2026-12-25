# -*- coding: utf-8 -*-
"""设置窗口里「这一组搬到配置全景了」的那些行（``pet/settings_moved.py``）。

守住「一项设置只有一个编辑入口」（ADR 0014）：搬走的组在窗口里只剩一行说明和一个跳过去的按钮，按旧名字搜得到这一行，
窗口保存时不碰这一组的键，页面刚改的值不会被盖回去。每搬一组，在 ``PAGES`` 里加上它的 id 就行。
"""
from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

from pet import i18n, settings_form, settings_table
from pet import overlay_settings_command as cmd
from pet.config import Config
from pet.i18n import t
from pet.settings_widgets import SettingRow, SettingsSection

app = QApplication.instance() or QApplication([])

BRIEFING = ("work_briefing", "slack_watch", "work_notes", "personal", "distill_personal", "distill_work")
PAGES = {
    "常规": ("general",),
    "桌面组件": ("island",),
    "通知": ("notifications",),
    "AI 与对话": ("chat_persona", "chat_look", "vault"),
    "简报与笔记": BRIEFING,
    "语音": ("tts", "reading", "voice_chime"),
    "自动化与联动": ("link_sounds",),
}
MOVED = [group_id for groups in PAGES.values() for group_id in groups]


@pytest.fixture
def open_window(tmp_path, monkeypatch):
    from pet import modern_settings_dialog as settings_mod

    monkeypatch.setattr(settings_mod.autostart_mod, "is_enabled", lambda: False)
    opened = []

    def _open(language="zh", include_ai=True):
        config = Config(tmp_path)
        config.set("ui_language", language)
        config.save()
        opened.append(settings_mod.ModernSettingsDialog(config, include_ai=include_ai))
        return opened[-1]

    yield _open
    for dialog in opened:
        dialog.close()
        dialog.deleteLater()
    app.processEvents()
    i18n.set_language("zh")


def _row(dialog, group_id):
    return dialog.findChild(SettingRow, f"settingRow_{group_id}_moved")


def _labels(dialog):
    return [dialog.sidebar.item(i).text() for i in range(dialog.sidebar.count())]


def test_every_moved_group_leaves_one_row_that_opens_it_in_the_panorama(open_window):
    dialog = open_window()
    rows = {row.objectName() for row in dialog.findChildren(SettingRow) if row.objectName().endswith("_moved")}
    assert rows == {f"settingRow_{group_id}_moved" for group_id in (*MOVED, "model_service")}, "新搬的组要加进 PAGES"
    for page_name, group_ids in PAGES.items():
        page = dialog.pages.widget(_labels(dialog).index(page_name))
        for group_id in group_ids:
            row, group = _row(dialog, group_id), settings_table.group(group_id)
            button = getattr(dialog, f"{group_id}_open_panorama")
            assert page.isAncestorOf(row) and row.isAncestorOf(button), group_id
            assert t(group.title_key) in row.hint_label.text() and "配置全景" in row.hint_label.text()
            assert button.text() == "到配置全景里改" and t(group.title_key) in button.accessibleName()
            aliases = row.property("searchAliases")
            assert all(t(settings_table.title_key(group, setting)) in aliases for setting in settings_table.shown(group))
            button.click()
            command = cmd.consume_command(dialog.config.dir)
            assert (command["command"], command["focus"]) == (cmd.CMD_OPEN_PANORAMA, group_id)
            assert "已经" in row.hint_label.text(), "点了要有回应"
    assert dialog.agent_link_box.isAncestorOf(_row(dialog, "link_sounds")), "提示音效还在 Agent 联动那一格里"


def test_when_the_request_cannot_be_written_the_row_says_so(open_window, monkeypatch):
    dialog = open_window()
    monkeypatch.setattr(cmd, "write_command", lambda *a, **k: False)
    dialog.general_open_panorama.click()
    assert "没" in _row(dialog, "general").hint_label.text()


def test_saving_the_window_leaves_what_the_page_wrote_alone(open_window, tmp_path):
    dialog = open_window()
    page, wanted = Config(tmp_path), {}                 # 窗口开着的时候，页面经主进程改了每一组的开关
    for group_id in MOVED:
        group = settings_table.group(group_id)
        values = group.normalize(settings_table.stored(group, page))
        flipped = {key: not value for key, value in values.items() if isinstance(value, bool)}
        settings_table.store(group, page, {**values, **flipped}, flipped)
        assert group.flat or group.config_key == "chat" or group.config_key not in settings_form.collect(dialog), group_id
    for group_id in MOVED:
        group = settings_table.group(group_id)
        wanted[group_id] = group.normalize(settings_table.stored(group, page))
    assert page.save()

    dialog.no_move_check.setChecked(not dialog.no_move_check.isChecked())
    dialog._save_only()

    saved = Config(tmp_path)
    assert saved.get("no_move") is dialog.no_move_check.isChecked()
    assert {group_id: settings_table.group(group_id).normalize(settings_table.stored(settings_table.group(group_id), saved))
            for group_id in MOVED} == wanted


@pytest.mark.parametrize(("query", "page", "group_id"), [
    ("窗口置顶", "常规", "general"), ("托盘图标", "常规", "general"), ("果冻墙", "桌面组件", "island"),
    ("弹在哪块屏", "通知", "notifications"), ("报时频率", "语音", "voice_chime"), ("语速", "语音", "tts"),
])
def test_the_old_name_of_a_moved_setting_finds_its_row(open_window, query, page, group_id):
    dialog = open_window()
    dialog.search_edit.setText(query)
    app.processEvents()
    assert dialog.sidebar.currentItem().text() == page
    assert dialog._search_matches == [_row(dialog, group_id)]
    assert dialog.search_status.text() == "1/1 · 设置在哪"


def test_the_rows_speak_english(open_window):
    dialog = open_window("en")
    for group_id in MOVED:
        assert getattr(dialog, f"{group_id}_open_panorama").text() == "Change them in Config panorama"
        hint = _row(dialog, group_id).hint_label.text()
        assert "Config panorama" in hint and t(settings_table.group(group_id).title_key) in hint and not any("一" <= c <= "鿿" for c in hint), hint


def test_the_ai_assisted_sections_have_their_own_page(open_window):
    """定时让 AI 读、AI 协助记的功能放在第一层，不埋在「自动化与联动」里；没有 AI 的窗口也有这一页。"""
    dialog = open_window(include_ai=False)
    labels = _labels(dialog)
    assert labels.index("简报与笔记") == labels.index("自动化与联动") - 1
    page = dialog.pages.widget(labels.index("简报与笔记"))
    assert [s.title for s in page.findChildren(SettingsSection) if s.title] == ["工作简报", "Slack 关注", "工作笔记", "个人助理", "会话记忆蒸馏"]
    assert page.findChildren(SettingRow) == [_row(dialog, group_id) for group_id in BRIEFING]


def test_a_page_opens_by_its_chinese_name_in_english_too(open_window):
    dialog = open_window("en")
    assert dialog.select_page("简报与笔记") and dialog.sidebar.currentItem().text() == "Briefings & notes"
