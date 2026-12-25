# -*- coding: utf-8 -*-
"""每只肥鱼自己的配置与会话存储：close_root 屏障、slot 配置种子。"""
from __future__ import annotations

import json
import threading

import pytest
from PySide6.QtWidgets import QApplication

import pet.slot_manager as slot_manager_mod
from pet.app import AppShell, PetInstance
from pet.chat import session_store as session_store_mod
from pet.chat.session_store import SessionStore
from pet.config import APP_DIR_NAME, Config


@pytest.fixture
def app():
    return QApplication.instance() or QApplication([])


# --------------------------------------------------------------------------
# P1-7 / T-3：close_root per-root 屏障
# --------------------------------------------------------------------------
def _make_session_store_pairs(tmp_path):
    store_a = SessionStore(tmp_path, "slot-1")
    store_b = SessionStore(tmp_path, "slot-2")
    return store_a, store_b


def _create_sessions(store):
    session = store.create("char", "provider", "prompt")
    return session


def test_close_root_closes_only_target_writer(tmp_path, app):
    """T-3：close_root 只关闭目标 root 的 writer，其它窗 writer 保持可用。"""
    store_a, store_b = _make_session_store_pairs(tmp_path)
    sa = _create_sessions(store_a)
    sb = _create_sessions(store_b)
    assert store_a.save(sa) is True
    assert store_b.save(sb) is True
    root_a = store_a.root
    root_b = store_b.root
    assert session_store_mod._registry.get_writer(root_a) is not None
    assert session_store_mod._registry.get_writer(root_b) is not None

    assert session_store_mod.close_writer_for_root(root_a) is True
    assert session_store_mod._registry.get_writer(root_a) is None
    # B 窗 writer 不受影响、仍可写
    assert session_store_mod._registry.get_writer(root_b) is not None
    assert store_b.save(sb) is True


def test_close_root_per_root_barrier_does_not_reject_other_window(tmp_path, app, monkeypatch):
    """P1-7：关 A 窗 writer 期间 B 窗 save 不被拒（per-root 屏障取代全局 _closing）。"""
    store_a, store_b = _make_session_store_pairs(tmp_path)
    sa = _create_sessions(store_a)
    sb = _create_sessions(store_b)
    assert store_a.save(sa) is True
    assert store_b.save(sb) is True
    root_a = store_a.root

    writer_a = session_store_mod._registry.get_writer(root_a)
    writer_b = session_store_mod._registry.get_writer(store_b.root)
    assert writer_a is not None and writer_b is not None

    entered = threading.Event()
    release = threading.Event()
    orig_close = writer_a.close

    def blocking_close(timeout=10.0):
        entered.set()
        release.wait(5.0)
        return orig_close(timeout=timeout)

    monkeypatch.setattr(writer_a, "close", blocking_close)

    result = {}

    def do_close():
        result["ok"] = session_store_mod.close_writer_for_root(root_a)

    t = threading.Thread(target=do_close)
    t.start()
    assert entered.wait(5.0), "close_root(A) 应已进入且阻塞"
    try:
        # A 窗 writer 关闭窗口期内，B 窗 save 不被拒（per-root 屏障）
        assert store_b.save(sb) is True, "关 A 窗 writer 期间 B 窗 save 不应被拒"
    finally:
        release.set()
        t.join(5.0)
    assert result["ok"] is True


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


# ---------------------------------------------------------------- N-1 修复回归
# GLM 复审（REVIEW_batch52_fix1_glm53）阻塞项 N-1：flag 快照必须在 PetWindow
# 构造期就生效——__init__ 尾部的 _restore_position 会写/读 runtime 标记，
# 构造返回后再注入会让 flag 开的窗用旧名写初始标记（两窗互踩）。


# ---------------------------------------------------------------- 新 slot 落种
def test_seed_slot_config_follows_main_settings(tmp_path):
    """新 slot 首次多开：配置跟随主设置（剔除每窗状态键，落种含 user_customized=False）。"""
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
    assert seeded.get("user_customized") is False  # 落种默认不置位
    for k in ("rx", "ry", "screen_name", "facing"):
        assert k not in seeded, f"每窗状态键 {k} 不得继承"


def test_seed_slot_config_applies_spawn_inherit_logic(tmp_path):
    """批 C：落种遵循 spawn_inherit_size / spawn_scale / spawn_inherit_dynamic_island。"""
    config_dir = tmp_path / "cfg"
    config_dir.mkdir()
    (config_dir / "config.json").write_text(json.dumps({
        "scale": 1.0,
        "spawn_inherit_size": False,
        "spawn_scale": 0.5,
        "spawn_inherit_dynamic_island": True,
        "dynamic_island": {"enabled": True},
    }), encoding="utf-8")

    assert slot_manager_mod.seed_slot_config_from_main(config_dir, 7) is True
    seeded = json.loads(
        (config_dir / "config-slot-7.json").read_text(encoding="utf-8"))
    # 关闭继承大小 → 用主配置为小肥鱼选定的 spawn_scale；继承灵动岛 → enabled=True
    assert seeded["scale"] == 0.5
    assert seeded["spawn_inherit_size"] is False
    assert seeded["spawn_scale"] == 0.5
    assert seeded["spawn_inherit_dynamic_island"] is True
    assert seeded["dynamic_island"]["enabled"] is True
    assert seeded.get("user_customized") is False


def test_seed_slot_config_refreshes_non_customized_slot(tmp_path):
    """批 C：slot 存在但 user_customized 为假（含旧存档无此键）→ 按当前主设置重新刷新。"""
    config_dir = tmp_path / "cfg"
    config_dir.mkdir()
    (config_dir / "config.json").write_text(
        json.dumps({"character": "shenshen", "spawn_inherit_size": True}),
        encoding="utf-8")
    # 旧存档（无 user_customized 键）按假处理 → 应被刷新成主设置。
    existing = {"character": "other", "custom": 1}
    (config_dir / "config-slot-3.json").write_text(json.dumps(existing), encoding="utf-8")

    assert slot_manager_mod.seed_slot_config_from_main(config_dir, 3) is True
    refreshed = json.loads(
        (config_dir / "config-slot-3.json").read_text(encoding="utf-8"))
    assert refreshed["character"] == "shenshen"  # 跟随主设置
    assert refreshed.get("user_customized") is False


def test_seed_slot_config_preserves_customized_slot(tmp_path):
    """批 C：slot 存在且 user_customized 为真 → 整个跳过，一个键都不碰。"""
    config_dir = tmp_path / "cfg"
    config_dir.mkdir()
    (config_dir / "config.json").write_text(
        json.dumps({"character": "shenshen"}), encoding="utf-8")
    existing = {"character": "other", "custom": 1, "user_customized": True}
    (config_dir / "config-slot-4.json").write_text(json.dumps(existing), encoding="utf-8")

    assert slot_manager_mod.seed_slot_config_from_main(config_dir, 4) is False
    assert json.loads((config_dir / "config-slot-4.json").read_text(
        encoding="utf-8")) == existing


def test_seed_slot_config_refresh_preserves_slot_position(tmp_path):
    """批 C：落种/刷新永不写位置键——刷新不覆盖 slot 自己拖动后自存的位置。"""
    config_dir = tmp_path / "cfg"
    config_dir.mkdir()
    # 主配置的位置键是另一个值；刷新后 slot 应保留自己的位置，不被主配置覆盖。
    (config_dir / "config.json").write_text(json.dumps({
        "character": "shenshen",
        "rx": 0.1, "ry": 0.2, "screen_name": "MAIN", "facing": "left",
    }), encoding="utf-8")
    existing = {"character": "other",
                "rx": 0.6, "ry": 0.7, "screen_name": "SLOT", "facing": "right"}
    (config_dir / "config-slot-5.json").write_text(json.dumps(existing), encoding="utf-8")

    assert slot_manager_mod.seed_slot_config_from_main(config_dir, 5) is True
    refreshed = json.loads(
        (config_dir / "config-slot-5.json").read_text(encoding="utf-8"))
    assert refreshed["rx"] == 0.6
    assert refreshed["ry"] == 0.7
    assert refreshed["screen_name"] == "SLOT"
    assert refreshed["facing"] == "right"


def test_multi_process_start_seed_then_config_roundtrip(tmp_path):
    """批 C：多进程启动路径（main 先 seed 再构造 Config）落种含 spawn 逻辑，Config 可读回。"""
    config_dir = tmp_path / APP_DIR_NAME
    config_dir.mkdir(parents=True, exist_ok=True)
    (config_dir / "config.json").write_text(json.dumps({
        "scale": 1.0,
        "spawn_inherit_size": False,
        "spawn_scale": 0.5,
        "spawn_inherit_dynamic_island": True,
        "dynamic_island": {"enabled": True},
    }), encoding="utf-8")

    # 与 main() 的 seed → Config(instance_id) 次序一致。
    assert slot_manager_mod.seed_slot_config_from_main(config_dir, 2) is True
    cfg = Config(base=tmp_path, instance_id="slot-2")
    assert cfg.get("scale") == 0.5
    assert cfg.get("spawn_inherit_size") is False
    assert cfg.get("spawn_scale") == 0.5
    assert cfg.get("dynamic_island", {}).get("enabled") is True
    assert cfg.get("user_customized") is False
