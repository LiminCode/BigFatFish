# -*- coding: utf-8 -*-
"""每只小肥鱼自己的配置：第一次从主配置抄一份、之后各管各的；坏文件留底；运行标记的读写。"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

import pytest

from pet.config import Config, APP_DIR_NAME
from pet import slot_manager as sm


def test_field_default_factory_and_individual_memory(tmp_path):
    """场景 4：新 slot 首次创建继承主配置（位置/自启除外），之后只保留个体记忆。"""
    config_dir = tmp_path / APP_DIR_NAME
    config_dir.mkdir(parents=True, exist_ok=True)

    master = Config(base=tmp_path)
    master.set("character", "shenshen")
    master.set("playback_speed", 1.5)
    master.set("click_sound_volume", 0.33)
    master.set("on_top", False)
    master.set("show_dock_icon", False)
    master.set("chat_follow_pet", True)
    master.set("rx", 0.1)
    master.set("ry", 0.2)
    master.set("autostart_wanted", True)
    master.save()

    # 新建 slot-1：未保存前直接读取，应继承主配置的非个体设置；
    # 位置/屏幕与开机自启不复制，避免叠位和副槽自启。
    slot1 = Config(base=tmp_path, instance_id="slot-1")
    assert slot1.get("character") == "shenshen"
    assert slot1.get("playback_speed") == 1.5
    assert slot1.get("click_sound_volume") == 0.33
    assert slot1.get("on_top") is False
    assert slot1.get("show_dock_icon") is False
    assert slot1.get("chat_follow_pet") is True
    assert slot1.get("rx") is None
    assert slot1.get("ry") is None
    assert slot1.get("autostart_wanted") is False

    # slot-1 修改自身属性并保存（个体记忆）
    slot1.set("character", "dundun")
    slot1.set("click_sound_volume", 0.55)
    slot1.save()

    # 修改主配置后，已有 slot-1 不受影响
    master.set("character", "master_new")
    master.set("click_sound_volume", 0.99)
    master.save()

    slot1_reload = Config(base=tmp_path, instance_id="slot-1")
    assert slot1_reload.get("character") == "dundun"
    assert slot1_reload.get("click_sound_volume") == 0.55

    # 新建 slot-2 在首次创建时继承主配置当时的值（最新主配置），之后各自独立
    slot2 = Config(base=tmp_path, instance_id="slot-2")
    assert slot2.get("character") == "master_new"
    assert slot2.get("click_sound_volume") == 0.99


def test_normal_reopen_keeps_existing_slot_config(tmp_path):
    """普通重启/复用 slot 时，已有个体配置不被主配置覆盖。"""
    master = Config(base=tmp_path)
    master.set("character", "shenshen")
    master.save()

    slot = Config(base=tmp_path, instance_id="slot-1")
    slot.set("character", "dundun")
    slot.save()

    reopened = Config(base=tmp_path, instance_id="slot-1")
    assert reopened.get("character") == "dundun"


def test_spawn_seed_respects_inherit_size_switch(tmp_path):
    """生小肥鱼继承大小开关：开启保留主 scale，关闭改用 spawn_scale。"""
    config_dir = tmp_path / APP_DIR_NAME
    config_dir.mkdir(parents=True, exist_ok=True)

    # 开启继承（且关掉「小一号」）：主鱼 1.0，新鱼也应为 1.0
    master = Config(base=tmp_path)
    master.set("scale", 1.0)
    master.set("spawn_inherit_size", True)
    master.set("spawn_smaller_than_main", False)
    master.set("spawn_scale", 0.5)
    master.save()
    slot_inherit = Config(base=tmp_path, instance_id="slot-1")
    assert slot_inherit.get("scale") == 1.0

    # 关闭继承：主鱼仍是 1.0，但新鱼应使用 spawn_scale=0.5
    master.set("spawn_inherit_size", False)
    master.save()
    slot_custom = Config(base=tmp_path, instance_id="slot-2")
    assert slot_custom.get("scale") == 0.5
    assert slot_custom.get("spawn_inherit_size") is False
    assert slot_custom.get("spawn_scale") == 0.5


@pytest.mark.parametrize("main_scale, expected", [
    (1.0, 0.85),     # 档位表 (0.5, 0.72, 0.85, 1.0) 里往下一档
    (0.72, 0.5),     # 默认大小的主肥鱼 → 最小档
    (0.5, 0.25),     # 已经是最小档：没有更小的档可退 → 取一半（否则主、小一样大）
    (0.6, 0.5),      # 主肥鱼不在档位上（手改配置）：取比它小的最大一档
])
def test_spawned_fish_defaults_to_one_size_smaller_than_main(tmp_path, main_scale, expected):
    """默认：生出来的小肥鱼比主肥鱼小一号——一眼分得清谁是主、谁是小的。"""
    (tmp_path / APP_DIR_NAME).mkdir(parents=True, exist_ok=True)
    master = Config(base=tmp_path)
    assert master.get("spawn_smaller_than_main") is True
    master.set("scale", main_scale)
    master.save()

    slot = Config(base=tmp_path, instance_id="slot-1")

    assert slot.get("scale") == pytest.approx(expected)
    assert master.get("scale") == pytest.approx(main_scale), "主肥鱼自己的大小不受影响"


def test_fixed_spawn_scale_ignores_the_smaller_switch(tmp_path):
    """关闭继承 = 用户给小肥鱼指定了固定大小：「小一号」是相对主肥鱼说的，这里不适用。"""
    (tmp_path / APP_DIR_NAME).mkdir(parents=True, exist_ok=True)
    master = Config(base=tmp_path)
    master.set("scale", 1.0)
    master.set("spawn_inherit_size", False)
    master.set("spawn_scale", 0.85)
    master.save()

    assert Config(base=tmp_path, instance_id="slot-1").get("scale") == pytest.approx(0.85)


def test_corrupt_config_backup_unique_timestamp(tmp_path):
    """场景 6：损坏配置唯一备份名，连续恢复不覆盖旧备份。"""
    config_dir = tmp_path / APP_DIR_NAME
    config_dir.mkdir(parents=True, exist_ok=True)
    corrupt_cfg = config_dir / "config-slot-1.json"
    corrupt_cfg.write_text("{invalid-json", encoding="utf-8")

    b1 = sm.backup_corrupt_config(corrupt_cfg)
    assert b1 is not None and b1.exists()
    assert "corrupt-" in b1.name

    time.sleep(0.01)
    b2 = sm.backup_corrupt_config(corrupt_cfg)
    assert b2 is not None and b2.exists()
    assert b1 != b2


def test_corrupt_config_backup_and_wiring_in_config_load(tmp_path):
    """测试 Config 对损坏的 slot 配置及主配置调用 backup_corrupt_config 备份而不静默覆盖。"""
    config_dir = tmp_path / APP_DIR_NAME
    config_dir.mkdir(parents=True, exist_ok=True)

    # 1. 槽位配置文件损坏
    slot1_cfg = config_dir / "config-slot-1.json"
    slot1_cfg.write_text("{bad-json-slot1", encoding="utf-8")

    cfg1 = Config(base=tmp_path, instance_id="slot-1")
    # 检查是否生成了备份文件
    backups1 = list(config_dir.glob("config-slot-1.json.corrupt-*"))
    assert len(backups1) == 1
    assert backups1[0].read_text(encoding="utf-8") == "{bad-json-slot1"
    # cfg1 正常回退到默认配置
    assert cfg1.get("character") is not None

    # 2. 主配置文件损坏
    master_cfg = config_dir / "config.json"
    master_cfg.write_text("{bad-json-master", encoding="utf-8")

    cfg_master = Config(base=tmp_path)
    backups_master = list(config_dir.glob("config.json.corrupt-*"))
    assert len(backups_master) == 1
    assert backups_master[0].read_text(encoding="utf-8") == "{bad-json-master"
    assert cfg_master.get("character") is not None


# --------------------------------------------------------------------------
# 缺陷 18：runtime 标记 / slot 落种的写侧非原子 + 读侧把解析失败一律当陈旧删除
# --------------------------------------------------------------------------
def test_runtime_marker_write_goes_through_atomic_replace(tmp_path, monkeypatch):
    """缺陷 18（写侧）：标记必须 temp + 原子替换，成功路径不留 .tmp。

    直写最终路径会被独立设置进程的 ``read_live_instances`` 读到半截 JSON。
    """
    config_dir = tmp_path / APP_DIR_NAME
    config_dir.mkdir(parents=True, exist_ok=True)
    seen: list[tuple[Path, Path]] = []
    real = sm.atomic_replace_with_retry

    def spy(temp, target, attempts=5):
        seen.append((Path(temp), Path(target)))
        real(temp, target, attempts)

    monkeypatch.setattr(sm, "atomic_replace_with_retry", spy)
    path = sm.write_runtime_marker(config_dir, "", 10, 20, 30, 40)

    assert seen, "标记写入必须经原子替换（不得直写最终路径）"
    temp, target = seen[0]
    assert target == path
    assert temp != path and temp.parent == config_dir
    assert json.loads(path.read_text(encoding="utf-8"))["pid"] == os.getpid()
    assert not temp.exists(), "成功路径不得残留 .tmp"
    assert list(config_dir.glob("*.tmp")) == []


def test_runtime_marker_write_failure_keeps_old_file_and_no_tmp(tmp_path, monkeypatch):
    """缺陷 18（写侧）：替换失败不得留下半写内容，且 .tmp 必须清掉。"""
    config_dir = tmp_path / APP_DIR_NAME
    config_dir.mkdir(parents=True, exist_ok=True)
    path = sm.runtime_marker_path(config_dir, "")
    path.write_text(json.dumps({"pid": os.getpid(), "x": 1, "y": 1, "w": 5, "h": 5}),
                    encoding="utf-8")

    def deny(temp, target, attempts=5):
        raise OSError("replace denied")

    monkeypatch.setattr(sm, "atomic_replace_with_retry", deny)
    sm.write_runtime_marker(config_dir, "", 99, 99, 99, 99)

    assert json.loads(path.read_text(encoding="utf-8"))["x"] == 1, \
        "替换失败时旧内容必须完整保留（不得半写/覆盖）"
    assert list(config_dir.glob("*.tmp")) == [], "失败路径同样不得残留 .tmp"


def test_seed_slot_config_write_goes_through_atomic_replace(tmp_path, monkeypatch):
    """缺陷 18（写侧）：slot 落种写盘同样走 temp + 原子替换。"""
    config_dir = tmp_path / APP_DIR_NAME
    config_dir.mkdir(parents=True, exist_ok=True)
    (config_dir / "config.json").write_text(json.dumps({"character": "shenshen"}),
                                            encoding="utf-8")
    seen: list[tuple[Path, Path]] = []
    real = sm.atomic_replace_with_retry

    def spy(temp, target, attempts=5):
        seen.append((Path(temp), Path(target)))
        real(temp, target, attempts)

    monkeypatch.setattr(sm, "atomic_replace_with_retry", spy)

    assert sm.seed_slot_config_from_main(config_dir, 1) is True
    target = sm.get_config_path_for_slot(config_dir, 1)
    assert seen and seen[0][1] == target, "落种必须经原子替换"
    assert seen[0][0] != target and seen[0][0].parent == config_dir
    assert json.loads(target.read_text(encoding="utf-8"))["character"] == "shenshen"
    assert list(config_dir.glob("*.tmp")) == []


def test_seed_slot_config_write_failure_reports_false(tmp_path, monkeypatch):
    """缺陷 18（写侧）：落种替换失败如实返回 False，且不留目标文件/.tmp。"""
    config_dir = tmp_path / APP_DIR_NAME
    config_dir.mkdir(parents=True, exist_ok=True)
    (config_dir / "config.json").write_text(json.dumps({"character": "shenshen"}),
                                            encoding="utf-8")

    def deny(temp, target, attempts=5):
        raise OSError("replace denied")

    monkeypatch.setattr(sm, "atomic_replace_with_retry", deny)

    assert sm.seed_slot_config_from_main(config_dir, 1) is False
    assert not sm.get_config_path_for_slot(config_dir, 1).exists()
    assert list(config_dir.glob("*.tmp")) == []


def test_read_live_instances_keeps_truncated_marker(tmp_path):
    """缺陷 18（读侧）：解析失败的标记只跳过、绝不删。

    读写竞态窗口内那可能是活进程正在写的半截文件；删掉 = 活进程的避让标记
    凭空消失（其它窗按错误几何避让）。
    """
    config_dir = tmp_path / APP_DIR_NAME
    config_dir.mkdir(parents=True, exist_ok=True)
    marker = config_dir / f"pet-runtime-v2-{os.getpid()}-slot-1.json"
    marker.write_text(f'{{"pid": {os.getpid()}, "x": 10', encoding="utf-8")  # 半写截断

    assert sm.read_live_instances(config_dir) == []
    assert marker.exists(), "解析失败不得删标记"


def test_read_live_instances_keeps_live_marker_with_bad_geometry(tmp_path):
    """缺陷 18（读侧）：活 pid 但几何字段非法 → 不删（进程还活着，删了就永久失去避让）。"""
    config_dir = tmp_path / APP_DIR_NAME
    config_dir.mkdir(parents=True, exist_ok=True)
    marker = config_dir / "pet-runtime-v2-4002-slot-2.json"
    marker.write_text(json.dumps({"pid": 4002, "x": "abc", "y": 0, "w": 3, "h": 4}),
                      encoding="utf-8")

    assert sm.read_live_instances(config_dir, pid_alive_fn=lambda pid: pid == 4002) == []
    assert marker.exists(), "活进程的标记不得因几何字段非法被删"


def test_read_live_instances_ignores_non_dict_marker_without_deleting(tmp_path):
    """缺陷 18（读侧）：JSON 合法但非对象（判不出 pid）→ 只跳过不删。"""
    config_dir = tmp_path / APP_DIR_NAME
    config_dir.mkdir(parents=True, exist_ok=True)
    marker = config_dir / f"pet-runtime-v2-{os.getpid()}-slot-1.json"
    marker.write_text("[]", encoding="utf-8")

    assert sm.read_live_instances(config_dir) == []
    assert marker.exists(), "字段非法判不出 pid：只跳过不删"


def test_read_live_instances_reclaims_confirmed_dead_pid(tmp_path):
    """缺陷 18（读侧）回归：pid 已确认死亡的标记仍被回收（死 pid 不虚增避让计数）。"""
    config_dir = tmp_path / APP_DIR_NAME
    config_dir.mkdir(parents=True, exist_ok=True)
    dead = config_dir / "pet-runtime-v2-4001-slot-1.json"
    dead.write_text(json.dumps({"pid": 4001, "x": 1, "y": 2, "w": 3, "h": 4}),
                    encoding="utf-8")
    alive = config_dir / "pet-runtime-v2-4002-slot-2.json"
    alive.write_text(json.dumps({"pid": 4002, "x": 5, "y": 6, "w": 7, "h": 8}),
                     encoding="utf-8")

    live = sm.read_live_instances(config_dir, pid_alive_fn=lambda pid: pid == 4002)

    assert live == [(4002, 5, 6, 7, 8)]
    assert not dead.exists(), "死 pid 的标记必须被回收"
    assert alive.exists(), "活 pid 的标记必须保留"


@pytest.mark.parametrize("extra", [[], ["--slot", "0"], ["--slot", "3"], ["--slot", "abc"], ["--slot"]])
def test_the_main_program_is_always_the_main_fish(tmp_path, monkeypatch, extra):
    """开机自启的命令里带着 ``--slot 0``，旧快捷方式可能带别的：都照常启动，用的都是主配置。"""
    from PySide6.QtWidgets import QApplication

    from pet import app as app_mod

    class Started(Exception):
        pass

    opened = []

    def config(*_args, **kwargs):
        opened.append((kwargs.get("instance_id"), os.environ["DSH_PET_INSTANCE"]))
        raise Started

    monkeypatch.setenv("DSH_PET_INSTANCE", "slot-9")
    monkeypatch.setattr(app_mod, "_default_base", lambda: tmp_path)
    monkeypatch.setattr(app_mod, "QApplication", lambda _argv: QApplication.instance() or QApplication([]))
    monkeypatch.setattr(app_mod, "Config", config)
    with pytest.raises(Started):
        app_mod.main(["pet", *extra])
    assert opened == [("", "")]
    assert not list((tmp_path / APP_DIR_NAME).glob("config-slot-*.json"))

