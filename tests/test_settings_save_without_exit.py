# -*- coding: utf-8 -*-
"""设置页的「保存」：写入配置但不关窗口，运行中的肥鱼随即应用。

原来只有「保存并退出」（关窗口也会保存），想让改动立刻生效只能关掉设置再重开。
独立设置进程下应用靠主进程盯配置文件；进程内对话框靠 ``saved`` 信号。
"""

from __future__ import annotations

import pytest
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import QApplication, QFrame

from pet import modern_settings_dialog as settings_mod
from pet.config import Config
from pet.modern_settings_dialog import ModernSettingsDialog

app = QApplication.instance() or QApplication([])


@pytest.fixture
def autostart(monkeypatch):
    """系统登录项的替身：记录每次写入，绝不碰真实注册表。"""
    state = {"enabled": False, "calls": []}
    monkeypatch.setattr(settings_mod.autostart_mod, "is_enabled", lambda: state["enabled"])

    def set_enabled(on):
        state["calls"].append(bool(on))
        state["enabled"] = bool(on)
        return True

    monkeypatch.setattr(settings_mod.autostart_mod, "set_enabled", set_enabled)
    return state


@pytest.fixture
def dialog(tmp_path, autostart):
    dialog = ModernSettingsDialog(Config(tmp_path), include_ai=False)
    dialog.base = tmp_path
    dialog.finished_results = []
    dialog.saved_count = []
    dialog.finished.connect(dialog.finished_results.append)
    dialog.saved.connect(lambda: dialog.saved_count.append(1))
    yield dialog
    dialog._saved_via_button = True      # 收尾不再触发关窗保存
    dialog.deleteLater()
    app.processEvents()


def _on_disk(dialog, key):
    return Config(dialog.base).get(key)


def test_save_button_sits_with_save_and_exit_in_the_sidebar(dialog):
    sidebar = dialog.findChild(QFrame, "sidebarPane")
    assert dialog.save_button.text() == "保存"
    assert dialog.save_button.parent() is sidebar
    assert dialog.save_exit_button.parent() is sidebar
    assert not dialog.save_button.isDefault() and not dialog.save_button.autoDefault(), \
        "在输入框里按回车不该触发保存"


def test_save_writes_the_config_and_keeps_the_window_open(dialog):
    before = bool(_on_disk(dialog, "no_move"))
    dialog.no_move_check.setChecked(not before)

    dialog.save_button.click()

    assert _on_disk(dialog, "no_move") is (not before)
    assert dialog.finished_results == [], "没有关窗口"
    assert dialog.saved_count == [1], "进程内宿主靠这个信号立刻应用"


def test_later_edits_are_still_saved_on_exit(dialog):
    dialog.no_move_check.setChecked(True)
    dialog.save_button.click()
    dialog.lock_position_check.setChecked(True)

    dialog.save_exit_button.click()

    assert _on_disk(dialog, "no_move") is True
    assert _on_disk(dialog, "lock_position") is True
    assert dialog.finished_results != []


def _change_elsewhere(dialog, change) -> None:
    """设置窗口开着的时候，右键菜单 / 配置全景改了设置（另一个 Config、同一个文件）。"""
    other = Config(dialog.base)
    change(other)
    assert other.save()


def test_closing_untouched_settings_keeps_changes_made_elsewhere(dialog):
    """直接关窗也会保存：什么都没动过，就不许把控件上的旧值写回去。"""
    def change(cfg):
        cfg.set("no_move", True)
        cfg.set("pet_opacity", 55)
        cfg.get("context_menu_appearance")["theme"] = "dark"
        cfg.set("dialogue_phrases", {"approval": ["等你批准"]})
        cfg.set("vscode_workspaces", {"workspace_dir": "", "wsl_dirs": {"Gone-Distro": "/home/x/ws"}, "menu_limit": 5})

    _change_elsewhere(dialog, change)
    dialog.close()

    after = Config(dialog.base)
    assert (after.get("no_move"), after.get("pet_opacity")) == (True, 55)
    assert after.get("context_menu_appearance")["theme"] == "dark"
    assert after.get("dialogue_phrases") == {"approval": ["等你批准"]}
    assert after.get("vscode_workspaces")["wsl_dirs"] == {"Gone-Distro": "/home/x/ws"}, "本机没列出来的发行版不丢"
    assert after.get("vscode_workspaces")["menu_limit"] == 5


def test_only_the_edited_part_of_a_nested_setting_is_written(dialog):
    _change_elsewhere(dialog, lambda cfg: cfg.get("context_menu_appearance").update(theme="dark"))
    dialog.menu_opacity_spin.setValue(0.75)
    dialog.save_button.click()

    look = _on_disk(dialog, "context_menu_appearance")
    assert (look["theme"], look["opacity"]) == ("dark", 0.75)


def test_a_setting_edited_here_wins_and_can_be_changed_back(dialog):
    before = dialog.pet_opacity_spin.value()
    dialog.pet_opacity_spin.setValue(60)
    _change_elsewhere(dialog, lambda cfg: cfg.set("pet_opacity", 80))
    dialog.save_button.click()
    assert _on_disk(dialog, "pet_opacity") == 60

    dialog.pet_opacity_spin.setValue(before)        # 和打开窗口时一样，但和上次保存的不一样
    dialog.save_button.click()
    assert _on_disk(dialog, "pet_opacity") == before


def test_an_edit_is_still_pending_after_a_failed_save(dialog, monkeypatch):
    monkeypatch.setattr(settings_mod.QMessageBox, "warning", lambda *_a, **_k: None)
    real = dialog.config.save
    monkeypatch.setattr(dialog.config, "save", lambda **_k: False)
    dialog.pet_opacity_spin.setValue(60)
    dialog.save_button.click()
    monkeypatch.setattr(dialog.config, "save", real)
    dialog.save_button.click()
    assert _on_disk(dialog, "pet_opacity") == 60


def test_ctrl_s_saves(dialog):
    shortcuts = [s for s in dialog.findChildren(QShortcut)
                 if s.key() == QKeySequence(QKeySequence.StandardKey.Save)]
    assert len(shortcuts) == 1

    dialog.no_move_check.setChecked(True)
    shortcuts[0].activated.emit()

    assert _on_disk(dialog, "no_move") is True and dialog.finished_results == []


def test_failed_save_reports_nothing_as_saved(dialog, monkeypatch):
    monkeypatch.setattr(dialog, "_write_config", lambda: False)
    dialog.save_button.click()
    assert dialog.saved_count == []
    assert dialog.save_button.text() == "保存", "没存上就不显示「已保存」"


def test_button_confirms_the_save_then_returns_to_normal(dialog):
    dialog.save_button.click()
    assert dialog.save_button.text() == "已保存"
    dialog._save_feedback_timer.timeout.emit()      # 不等真实的 1.5 秒
    assert dialog.save_button.text() == "保存"


def test_autostart_is_applied_on_save_and_can_be_reverted_before_closing(dialog, autostart):
    """保存后再改回去：关窗时要认「上次保存的值」而不是「打开窗口时的值」。"""
    dialog.autostart_check.setChecked(True)
    dialog.save_button.click()
    assert autostart["calls"] == [True]

    dialog.save_button.click()
    assert autostart["calls"] == [True], "没再改动就不重复写登录项"

    dialog.autostart_check.setChecked(False)
    dialog.save_exit_button.click()
    assert autostart["calls"] == [True, False]


def test_in_process_host_applies_settings_as_soon_as_they_are_saved():
    """进程内对话框（关掉进程隔离时）：保存即走与关窗相同的应用链，但不丢对话框引用。"""
    from types import SimpleNamespace

    from pet.app import PetInstance

    applied: list = []
    dialog = object()
    owner = SimpleNamespace(
        modern_settings_dialog=dialog,
        shell=SimpleNamespace(_apply_external_config_change=lambda: applied.append("apply"),
                              precache_self_talk_voice=lambda _why: applied.append("precache")),
    )

    PetInstance._modern_settings_saved(owner)

    assert applied == ["apply", "precache"]
    assert owner.modern_settings_dialog is dialog, "窗口还开着"


def test_the_click_sound_switch_saves_at_once_and_only_itself(dialog):
    """点击音效的开关拨一下就存（运行中的鱼马上静音）：开着窗时别处改的设置照旧。"""
    _change_elsewhere(dialog, lambda cfg: cfg.set("pet_opacity", 55))
    was = dialog.click_sound_check.isChecked()
    dialog.click_sound_check.setChecked(not was)

    assert (_on_disk(dialog, "click_sound_enabled"), _on_disk(dialog, "pet_opacity")) == (not was, 55)


@pytest.fixture
def cannot_write(monkeypatch):
    """盘写不进去；提示框记下来不弹。"""
    warned = []
    monkeypatch.setattr(settings_mod.QMessageBox, "warning", lambda *args, **kwargs: warned.append(args[2]))
    monkeypatch.setattr(Config, "save", lambda self, *args, **kwargs: False)
    return warned


@pytest.mark.parametrize("leave", ["reject", "close"])
def test_a_failed_save_keeps_the_window_and_the_edits(dialog, cannot_write, leave):
    """Esc / 右上角关窗也会保存：没存上就不关，改过的还在窗口里。"""
    dialog.show()
    dialog.no_move_check.setChecked(True)
    getattr(dialog, leave)()

    assert len(cannot_write) == 1, "说一次为什么没关"
    assert dialog.isVisible() and dialog.finished_results == []
    assert dialog.no_move_check.isChecked()
