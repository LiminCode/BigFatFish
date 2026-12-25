# -*- coding: utf-8 -*-
"""每只肥鱼自己的配置与会话存储：close_root 屏障、slot 配置种子。"""
from __future__ import annotations

import json

import pytest
from PySide6.QtWidgets import QApplication

import pet.slot_manager as slot_manager_mod
from pet.app import AppShell, PetInstance
from pet.config import Config


@pytest.fixture
def app():
    return QApplication.instance() or QApplication([])


def test_enable_chat_setter_does_not_write_shell(tmp_path, app):
    """P2-4：PetInstance.enable_chat setter 不得改写进程级 shell（只读转发）。"""
    shell = AppShell(QApplication.instance(), Config(tmp_path), enable_chat=True)
    inst = shell.instance
    # setter 只缓存无 shell 兜底，不改写进程级权威源
    inst.enable_chat = False
    assert shell.enable_chat is True, "PetInstance setter 不得改写进程级 shell"
    assert inst.enable_chat is True, "getter 仍读 shell 权威值（只读转发）"

    # 无 shell（__new__ 测试桩）：setter 缓存值作兜底
    bare = PetInstance.__new__(PetInstance)
    bare._enable_chat = True
    bare.enable_chat = False
    assert bare.enable_chat is False


# ---------------------------------------------------------------- 新 slot 落种
def test_seed_slot_config_follows_main_settings(tmp_path):
    """新 slot 首次多开：配置跟随主设置（剔除每窗状态键）。"""
    config_dir = tmp_path / "cfg"
    config_dir.mkdir()
    main_cfg = {"character": "shenshen", "click_sound_enabled": False,
                "rx": 0.5, "ry": 0.9, "screen_name": "X", "facing": "left"}
    (config_dir / "config.json").write_text(
        json.dumps(main_cfg), encoding="utf-8")

    assert slot_manager_mod.seed_slot_config_from_main(config_dir, 2) is True
    seeded = json.loads(
        (config_dir / "config-slot-2.json").read_text(encoding="utf-8"))
    assert seeded["click_sound_enabled"] is False  # 跟随主设置
    assert seeded["character"] == "shenshen"
    for k in ("rx", "ry", "screen_name", "facing"):
        assert k not in seeded, f"每窗状态键 {k} 不得继承"


def test_seed_slot_config_applies_spawn_inherit_logic(tmp_path):
    """落种遵循 spawn_inherit_size / spawn_scale。"""
    config_dir = tmp_path / "cfg"
    config_dir.mkdir()
    (config_dir / "config.json").write_text(json.dumps({
        "scale": 1.0,
        "spawn_inherit_size": False,
        "spawn_scale": 0.5,
    }), encoding="utf-8")

    assert slot_manager_mod.seed_slot_config_from_main(config_dir, 7) is True
    seeded = json.loads(
        (config_dir / "config-slot-7.json").read_text(encoding="utf-8"))
    # 关闭继承大小 → 用主配置为小肥鱼选定的 spawn_scale
    assert seeded["scale"] == 0.5
    assert seeded["spawn_inherit_size"] is False
    assert seeded["spawn_scale"] == 0.5


def test_seed_slot_config_leaves_an_existing_slot_alone(tmp_path):
    """已经有配置文件的 slot 整个跳过，一个键都不碰。"""
    config_dir = tmp_path / "cfg"
    config_dir.mkdir()
    (config_dir / "config.json").write_text(
        json.dumps({"character": "shenshen"}), encoding="utf-8")
    existing = {"character": "other", "custom": 1}
    (config_dir / "config-slot-4.json").write_text(json.dumps(existing), encoding="utf-8")

    assert slot_manager_mod.seed_slot_config_from_main(config_dir, 4) is False
    assert json.loads((config_dir / "config-slot-4.json").read_text(
        encoding="utf-8")) == existing
