# -*- coding: utf-8 -*-
"""设置页文案与实际行为一致。

- 「省电模式」（``idle_low_fps_enabled``）只关后台动画预热（``app.py``：``prewarm_enabled=not idle_low_fps_enabled``），
  可见帧率由素材自己的 fps 决定，文案不得声称降帧。
- 窗口级键（鼠标穿透 / 不透明度 / 锁定位置 / SHIFT 拖拽）在一窗多宠下只能整窗生效 → 子宠设置页补一句
  「对所有肥鱼生效」；主宠页不加。

纪律：offscreen；同步直调，不 sleep；不 mock 产品对象。
"""
from __future__ import annotations

import sys
import pytest

pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication

app = QApplication.instance() or QApplication([])

#: overlay 单合成窗下只能整窗生效的窗口级键（T3）。
# 置顶、光标隐藏时穿透、全屏时隐藏 2026-12-20 搬到配置全景（general 组）：那里改的就是主配置，本来就是整窗生效，
# 子宠设置页上不再有这三行，也就不用补说明。
WINDOW_SCOPE_IDS = (
    "mouse_through",
    "pet_opacity",
    "lock_position",
    "shift_drag",
)

SCOPE_NOTE = "对所有肥鱼生效"


def _dialog(tmp_path, monkeypatch, *, instance_id: str = "",
            standalone: bool = False):
    """按身份构建设置页（平台固定 win32）。"""
    import pet.modern_settings_dialog as settings_mod
    from pet.config import Config

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(settings_mod.autostart_mod, "is_enabled", lambda: False)
    config = Config(base=tmp_path, instance_id=instance_id) if instance_id else Config(base=tmp_path)
    return settings_mod.ModernSettingsDialog(config, include_ai=False, standalone=standalone)


def _close(dialog):
    dialog.close()
    dialog.deleteLater()
    app.processEvents()


def _hint(dialog, setting_id: str) -> str:
    import pet.modern_settings_dialog as settings_mod

    row = dialog.findChild(settings_mod.SettingRow, f"settingRow_{setting_id}")
    assert row is not None, f"设置页必须有 {setting_id} 行"
    return row.hint_label.text()


# --------------------------------------------------------------------------
# T1 省电模式
# --------------------------------------------------------------------------
@pytest.fixture
def overlay_dialog(tmp_path, monkeypatch):
    dialog = _dialog(tmp_path, monkeypatch)
    yield dialog
    _close(dialog)


def test_idle_low_fps_copy_matches_overlay_behaviour(overlay_dialog):
    """overlay：只描述真实作用（停预热），不得再声称降低呈现帧率。"""
    hint = _hint(overlay_dialog, "idle_low_fps")
    assert "预热" in hint
    assert "半帧率" not in hint and "12fps" not in hint
    assert "帧率不受影响" in hint


# --------------------------------------------------------------------------
# T3 窗口级键的生效范围
# --------------------------------------------------------------------------
@pytest.mark.parametrize("setting_id", WINDOW_SCOPE_IDS)
def test_child_page_marks_window_scope_keys_as_global(tmp_path, monkeypatch, setting_id):
    """overlay + 子宠页：窗口级键补「对所有肥鱼生效」，可访问说明同步。"""
    import pet.modern_settings_dialog as settings_mod

    dialog = _dialog(tmp_path, monkeypatch, instance_id="slot-1")
    try:
        hint = _hint(dialog, setting_id)
        row = dialog.findChild(settings_mod.SettingRow, f"settingRow_{setting_id}")
        description = row.control.accessibleDescription()
    finally:
        _close(dialog)
    assert SCOPE_NOTE in hint
    # SettingRow 在构造期把 hint 写进 accessibleDescription；改文案后必须同步，
    # 否则读屏仍播旧说明（test_menu_layout 的可访问性契约）。
    assert description == hint


@pytest.mark.parametrize("setting_id", WINDOW_SCOPE_IDS)
def test_master_page_has_no_scope_note(tmp_path, monkeypatch, setting_id):
    """overlay + 主宠页：不加（主宠页本来就是全局视角，避免噪声）。"""
    dialog = _dialog(tmp_path, monkeypatch)
    try:
        hint = _hint(dialog, setting_id)
    finally:
        _close(dialog)
    assert SCOPE_NOTE not in hint


def test_standalone_settings_process_marks_scope_note(tmp_path, monkeypatch):
    """真实交付路径：独立设置进程（--settings --instance slot-1）同样带说明。"""
    dialog = _dialog(tmp_path, monkeypatch, instance_id="slot-1", standalone=True)
    try:
        hints = {key: _hint(dialog, key) for key in WINDOW_SCOPE_IDS}
    finally:
        _close(dialog)
    for key, hint in hints.items():
        assert SCOPE_NOTE in hint, key
