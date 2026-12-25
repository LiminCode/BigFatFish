# -*- coding: utf-8 -*-
"""黄金回旋/边缘探头在右键菜单与设置页中的集成测试。"""
from __future__ import annotations

from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QApplication, QMenu

from pet.config import Config
from pet.context_menu import populate_context_menu
from pet.modern_settings_dialog import ModernSettingsDialog
from pet.settings_widgets import SettingRow
def _qapp():
    return QApplication.instance() or QApplication([])


class _Config:
    def __init__(self):
        self.values = {
            "context_menu_template": "modern",
            "context_menu_layout": None,
            "context_menu_appearance": {"theme": "light"},
            "character": "shenshen",
            "on_top": True,
            "edge_probe_enabled": False,
        }

    def get(self, key, default=None):
        return self.values.get(key, default)

    def set(self, key, value):
        self.values[key] = value

    def save(self):
        return None


class _Pet:
    def __init__(self, template="modern"):
        self.cfg = _Config()
        self.cfg.values["context_menu_template"] = template
        self.on_open_chat = lambda self: None
        self.on_show_balance = lambda self, parent=None: None
        self.on_open_modern_settings = lambda self: None
        self.on_spawn_pet = lambda self: None
        self.idles = ["idle"]
        self.turns = moves = clicks = acts = []
        self.playback_speed = self.scale = 1.0
        self.drag_physics = self.no_move = self.mouse_through = False
        self.golden_spins = 0
        self.edge_toggles = []

    def icon_pixmap(self, size=64):
        pixmap = QPixmap(size, size)
        pixmap.fill()
        return pixmap

    def trigger_golden_spin(self):
        self.golden_spins += 1

    def set_edge_probe_enabled(self, enabled):
        self.edge_toggles.append(bool(enabled))
        self.cfg.values["edge_probe_enabled"] = bool(enabled)

    def __getattr__(self, name):
        return lambda *args, **kwargs: None


def _find_action(menu, text):
    return next(action for action in menu.actions() if action.text() == text)


def test_modern_menu_has_golden_spin_and_edge_probe_in_pet_controls():
    app = _qapp()
    menu = QMenu()
    pet = _Pet(template="modern")
    populate_context_menu(menu, pet)
    controls = next(action.menu() for action in menu.actions() if action.text() == "肥鱼控制")
    golden = _find_action(controls, "黄金回旋")
    edge = _find_action(controls, "边缘探头")
    assert edge.isCheckable()
    assert not edge.isChecked()
    golden.trigger()
    assert pet.golden_spins == 1
    edge.setChecked(True)
    assert pet.edge_toggles == [True]
    menu.close()
    app.processEvents()


def test_legacy_menu_has_golden_spin_and_edge_probe():
    app = _qapp()
    menu = QMenu()
    pet = _Pet(template="legacy")
    populate_context_menu(menu, pet)
    assert _find_action(menu, "黄金回旋") is not None
    edge = _find_action(menu, "边缘探头")
    assert edge.isCheckable()
    assert not edge.isChecked()
    edge.setChecked(True)
    assert pet.edge_toggles == [True]
    menu.close()
    app.processEvents()


def test_settings_dialog_has_effect_toggles_and_writes_config(tmp_path, monkeypatch):
    app = _qapp()
    # 该用例只验证设置写回，不验证音频预热；在 Windows headless CI 上触发
    # QSoundEffect 异步加载的 processEvents 可能产生 access violation。
    monkeypatch.setattr(
        "pet.modern_settings_dialog.warm_click_sound_effects",
        lambda *args, **kwargs: None,
    )
    cfg = Config(tmp_path)
    dialog = ModernSettingsDialog(cfg, include_ai=False)
    assert dialog.golden_spin_click_check is not None
    assert dialog.golden_spin_direct_check is not None
    assert dialog.edge_probe_check is not None
    direct_row = dialog.findChild(SettingRow, "settingRow_golden_spin_direct")
    assert direct_row is not None
    # 子开关只在“点击触发黄金回旋”开启后显示。
    assert dialog.golden_spin_click_check.isChecked() is False
    assert direct_row.isHidden() is True
    dialog.golden_spin_click_check.setChecked(True)
    assert direct_row.isHidden() is False
    dialog.golden_spin_direct_check.setChecked(True)
    dialog.edge_probe_check.setChecked(True)
    assert dialog._write_config() is True
    assert cfg.get("golden_spin_on_click") is True
    assert cfg.get("golden_spin_direct") is True
    assert cfg.get("edge_probe_enabled") is True
    dialog.reject()
    app.processEvents()
