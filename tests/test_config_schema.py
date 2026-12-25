# -*- coding: utf-8 -*-
"""配置值的归一化：手改坏的、旧格式的值读进来必须是能用的类型和范围。"""

from __future__ import annotations

import json

from pet import config as config_mod
from pet.config import Config


# ---------------------------------------------------------------- #129 脏值归一化
# 音乐关联这几个键此前没进 _normalize_pet_settings：数值键的脏值会让设置页构造直接抛
# ValueError（float('abc') 打死整个设置页），字符串布尔被 bool() 误开
# （bool('false') is True，歌词功能自己打开）。下面固定这两条修复。

def _dirty_music_config(tmp_path):
    """把这几个键写成脏值落盘，再走真实加载路径（reload + _normalize_pet_settings）。"""
    cfg_dir = tmp_path / config_mod.APP_DIR_NAME
    cfg_dir.mkdir(parents=True, exist_ok=True)
    (cfg_dir / "config.json").write_text(
        json.dumps(
            {
                "version": 4,
                "music_lyric_enabled": "false",
                "music_lyric_lead_seconds": "abc",
                "music_lyric_cache_limit": -5,
                "music_sing_grace_seconds": "oops",
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return Config(base=tmp_path)


def test_dirty_music_keys_are_normalized(tmp_path):
    """脏 config.json 加载后：布尔判真、数值有类型且落在可用区间内。"""
    from pet.music_lyric_controller import LEAD_MAX_SECONDS, LEAD_MIN_SECONDS

    cfg = _dirty_music_config(tmp_path)

    assert cfg.data["music_lyric_enabled"] is False, "'false' 不得被 bool() 误开"
    assert isinstance(cfg.data["music_lyric_lead_seconds"], float)
    assert LEAD_MIN_SECONDS <= cfg.data["music_lyric_lead_seconds"] <= LEAD_MAX_SECONDS
    assert isinstance(cfg.data["music_sing_grace_seconds"], float)
    assert 1.0 <= cfg.data["music_sing_grace_seconds"] <= 3600.0
    assert isinstance(cfg.data["music_lyric_cache_limit"], int)
    assert cfg.data["music_lyric_cache_limit"] >= 1


def test_set_normalizes_music_keys(tmp_path):
    """set() 的归一化名单同样要覆盖这几个键（设置页写回的值不得绕过钳制）。"""
    cfg = Config(base=tmp_path)

    cfg.set("music_lyric_lead_seconds", "abc")
    assert isinstance(cfg.data["music_lyric_lead_seconds"], float)
    cfg.set("music_lyric_cache_limit", -5)
    assert cfg.data["music_lyric_cache_limit"] >= 1
    cfg.set("music_sing_grace_seconds", "oops")
    assert isinstance(cfg.data["music_sing_grace_seconds"], float)
    cfg.set("music_lyric_enabled", "false")
    assert cfg.data["music_lyric_enabled"] is False


def test_dirty_music_config_does_not_break_settings_page(tmp_path):
    """设置页（settings_pet_controls）面对脏配置必须能构造出来。"""
    from PySide6.QtWidgets import QApplication

    from pet.modern_settings_dialog import ModernSettingsDialog
    from pet.music_lyric_controller import LEAD_MAX_SECONDS, LEAD_MIN_SECONDS

    QApplication.instance() or QApplication([])
    cfg = _dirty_music_config(tmp_path)

    dialog = ModernSettingsDialog(cfg, include_ai=False)

    lead = float(dialog.music_lyric_lead_spin.value())
    assert LEAD_MIN_SECONDS <= lead <= LEAD_MAX_SECONDS
    assert dialog.music_lyric_check.isChecked() is False


# ---------------------------------------------------------------- 交付前审查 P1-3 / P2-a / P2-b


def _write_config(tmp_path, payload: dict) -> None:
    cfg_dir = tmp_path / config_mod.APP_DIR_NAME
    cfg_dir.mkdir(parents=True, exist_ok=True)
    (cfg_dir / "config.json").write_text(
        json.dumps(payload, ensure_ascii=False), encoding="utf-8"
    )


def test_huge_integer_literal_falls_back_to_default(tmp_path):
    """超长整数字面量（json 产出 Python int）不得让 Config() 抛 OverflowError。

    回归：``_float_or_default`` 只捕 TypeError/ValueError，``float(10**400)``
    抛 OverflowError → Config.__init__ 失败 → pet/app.py 的 Config() 不在 try
    里 → 启动直接崩（无窗口）。
    """
    huge = int("9" * 400)
    _write_config(
        tmp_path,
        {
            "version": 4,
            "music_sing_grace_seconds": huge,
            "music_lyric_lead_seconds": huge,
            "music_lyric_cache_limit": huge,
            "click_sound_volume": huge,
        },
    )
    cfg = Config(base=tmp_path)

    assert cfg.data["music_sing_grace_seconds"] == 6.0
    assert cfg.data["click_sound_volume"] == 0.70
    assert cfg.data["music_lyric_cache_limit"] == 2000


def test_set_with_huge_integer_does_not_raise(tmp_path):
    """set() 路径同样不能因 OverflowError 抛（设置页写回同一助手）。"""
    cfg = Config(base=tmp_path)
    cfg.set("music_sing_grace_seconds", int("9" * 400))
    assert cfg.data["music_sing_grace_seconds"] == 6.0


def test_music_sing_enabled_string_false_is_not_truthy(tmp_path):
    """字符串 "false" 不得被 bool() 误开（P2-b：同族漏网的第六个键）。"""
    _write_config(tmp_path, {"version": 4, "music_sing_enabled": "false"})
    cfg = Config(base=tmp_path)
    assert cfg.data["music_sing_enabled"] is False

    cfg = Config(base=tmp_path)
    cfg.set("music_sing_enabled", "false")
    assert cfg.data["music_sing_enabled"] is False

    _write_config(tmp_path, {"version": 4, "music_sing_enabled": "yes"})
    assert Config(base=tmp_path).data["music_sing_enabled"] is True
