# -*- coding: utf-8 -*-
"""4.2b 纯逻辑单测：活跃宠清单（D5）+ 无锁 slot 身份分配（D6）+ 每身份几何。

零 Qt：本文件只 import ``pet.overlay_spawn_state``（纯逻辑模块），不起
QApplication。覆盖：清单原子读写/顺序保持、缺失=首次运行、损坏或缺首字段
回退「只有主宠」、身份分配单调不撞且跳过既有配置与活跃身份、分配上限报错、
几何合并写回（保留身份其它键）、非法几何丢弃。
"""
from __future__ import annotations

import json
import os

import pytest

from pet import overlay_spawn_state as ovs


def _write(path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


# ---------------------------------------------------------------- 活跃宠清单（D5）
def test_active_list_roundtrip_keeps_spawn_order(tmp_path):
    assert ovs.save_active_slots(tmp_path, [3, 1, 2]) is True
    assert ovs.load_active_slots(tmp_path) == [3, 1, 2]
    data = json.loads(ovs.active_pets_path(tmp_path).read_text(encoding="utf-8"))
    assert data == {"version": ovs.ACTIVE_PETS_VERSION, "slots": [3, 1, 2]}


def test_active_list_write_is_atomic(tmp_path):
    ovs.save_active_slots(tmp_path, [1])
    ovs.write_slot_geometry(tmp_path, 1, {"rx": 0.5, "ry": 0.5, "scale": 1.0})
    assert list(tmp_path.glob("*.tmp")) == []


def test_active_list_missing_file_is_first_run(tmp_path):
    assert ovs.load_active_slots(tmp_path) == []


@pytest.mark.parametrize("text", [
    "{ not json",
    "[]",
    '"slots"',
    '{"slots": [1, 2]}',                        # 缺首字段 version
    '{"version": 2, "slots": [1]}',             # 版本不匹配
    '{"version": 1, "slots": {"a": 1}}',        # slots 非列表
])
def test_active_list_corrupt_falls_back_to_main_only(tmp_path, text):
    _write(ovs.active_pets_path(tmp_path), text)
    assert ovs.load_active_slots(tmp_path) == []


def test_active_list_drops_illegal_entries(tmp_path):
    _write(ovs.active_pets_path(tmp_path),
           json.dumps({"version": 1, "slots": [1, 0, -2, "2", None, 1, "x"]}))
    assert ovs.load_active_slots(tmp_path) == [1, 2]


def test_normalize_slots_dedupes_preserving_order():
    assert ovs.normalize_slots([2, 1, 2, "3", 0, -1, "x"]) == [2, 1, 3]
    assert ovs.normalize_slots(None) == []


# ---------------------------------------------------------------- 无锁 slot 分配（D6）
def test_allocate_slot_is_monotonic_and_never_collides(tmp_path):
    assert ovs.allocate_slot(tmp_path) == 1
    ovs.write_slot_geometry(tmp_path, 1, {"rx": 0.1, "ry": 0.1})
    assert ovs.allocate_slot(tmp_path) == 2
    ovs.write_slot_geometry(tmp_path, 2, {"rx": 0.2, "ry": 0.2})
    assert ovs.allocate_slot(tmp_path) == 3


def test_allocate_slot_skips_existing_configs_and_active_identities(tmp_path):
    _write(tmp_path / "config-slot-1.json", "{}")
    _write(tmp_path / "config-slot-2.json", "{}")
    # 活跃身份 3 尚未落配置（进程内已占）——同样不得撞
    assert ovs.allocate_slot(tmp_path, active_slots=[3]) == 4
    assert ovs.allocate_slot(tmp_path, active_slots=[4]) == 3


def test_allocate_slot_without_config_dir_uses_active_only():
    assert ovs.allocate_slot(None, active_slots=[1, 2]) == 3


def test_scan_slot_configs_matches_frozen_naming(tmp_path):
    _write(tmp_path / "config-slot-7.json", "{}")
    _write(tmp_path / "config-slot-x.json", "{}")       # 非数字后缀不认
    _write(tmp_path / "config.json", "{}")
    _write(tmp_path / "overlay-active-pets.json", "{}")
    assert ovs.scan_slot_configs(tmp_path) == {7}
    assert ovs.scan_slot_configs(None) == set()


def test_allocate_slot_raises_when_exhausted(tmp_path):
    for slot in (1, 2, 3):
        _write(tmp_path / f"config-slot-{slot}.json", "{}")
    with pytest.raises(ovs.SpawnStateError):
        ovs.allocate_slot(tmp_path, max_slots=3)


# ---------------------------------------------------------------- 每身份几何
def test_slot_geometry_roundtrip_preserves_other_keys(tmp_path):
    _write(tmp_path / "config-slot-1.json",
           json.dumps({"version": 4, "character": "nova", "user_customized": True}))
    assert ovs.write_slot_geometry(
        tmp_path, 1, {"rx": 0.25, "ry": 0.5, "facing": "right", "scale": 0.9}) is True
    assert ovs.read_slot_geometry(tmp_path, 1) == {
        "rx": 0.25, "ry": 0.5, "facing": "right", "scale": 0.9}
    raw = json.loads((tmp_path / "config-slot-1.json").read_text(encoding="utf-8"))
    assert raw["character"] == "nova"              # 身份其它键一个不丢
    assert raw["user_customized"] is True


def test_slot_geometry_missing_or_corrupt_is_empty(tmp_path):
    assert ovs.read_slot_geometry(tmp_path, 9) == {}
    _write(tmp_path / "config-slot-9.json", "{ broken")
    assert ovs.read_slot_geometry(tmp_path, 9) == {}
    assert ovs.slot_config_exists(tmp_path, 9) is True
    assert ovs.slot_config_exists(tmp_path, 10) is False


def test_slot_geometry_drops_illegal_values(tmp_path):
    _write(tmp_path / "config-slot-1.json",
           '{"version": 4, "rx": NaN, "ry": Infinity, "facing": "up", "scale": -1}')
    assert ovs.read_slot_geometry(tmp_path, 1) == {}


def test_slot_geometry_empty_write_is_rejected(tmp_path):
    assert ovs.write_slot_geometry(tmp_path, 1, {"rx": None, "facing": "up"}) is False
    assert ovs.slot_config_exists(tmp_path, 1) is False


# ---------------------------------------------------------------- B7b：通用 slot 读/写点
def test_read_slot_config_missing_is_none_corrupt_is_empty(tmp_path):
    """缺文件 → None（调用方继承主配置）；损坏/非对象 → {}（逐键回默认）。"""
    assert ovs.read_slot_config(tmp_path, 1) is None
    _write(tmp_path / "config-slot-1.json", "{ broken")
    assert ovs.read_slot_config(tmp_path, 1) == {}
    _write(tmp_path / "config-slot-1.json", "[1, 2]")
    assert ovs.read_slot_config(tmp_path, 1) == {}


def test_read_slot_config_returns_raw_dict(tmp_path):
    _write(tmp_path / "config-slot-2.json",
           json.dumps({"version": 4, "playback_speed": 0.5,
                       "self_talk_texts": ["台词"]}))
    data = ovs.read_slot_config(tmp_path, 2)
    assert data["playback_speed"] == 0.5
    assert data["self_talk_texts"] == ["台词"]


def test_write_slot_setting_preserves_other_keys_and_is_atomic(tmp_path):
    """单键写入保留该身份其它键；原子替换（无 .tmp 残留）；不碰主配置。"""
    _write(tmp_path / "config-slot-1.json",
           json.dumps({"version": 4, "character": "nova", "rx": 0.5}))
    assert ovs.write_slot_setting(tmp_path, 1, "playback_speed", 0.5) is True
    raw = json.loads((tmp_path / "config-slot-1.json").read_text(encoding="utf-8"))
    assert raw["playback_speed"] == 0.5
    assert raw["character"] == "nova" and raw["rx"] == 0.5
    assert list(tmp_path.glob("*.tmp")) == []
    assert not (tmp_path / "config.json").exists()


def test_write_slot_setting_missing_file_creates_it(tmp_path):
    """身份文件不存在也照写（旧版子宠进程的 Config 会自行落种）。"""
    assert ovs.write_slot_setting(tmp_path, 3, "drag_physics", True) is True
    raw = json.loads((tmp_path / "config-slot-3.json").read_text(encoding="utf-8"))
    assert raw["drag_physics"] is True
    assert raw["version"] == 4


def test_write_slot_setting_user_customized_flag(tmp_path):
    """``user_customized=True`` 置位（旧契约：用户主动设置过的 slot 不再被主设置刷新）。"""
    assert ovs.write_slot_setting(tmp_path, 1, "scale", 1.5,
                                  user_customized=True) is True
    raw = json.loads((tmp_path / "config-slot-1.json").read_text(encoding="utf-8"))
    assert raw["user_customized"] is True
    # 不传 = 保持原值（后台自存写盘不置位）
    assert ovs.write_slot_setting(tmp_path, 1, "scale", 1.6) is True
    raw = json.loads((tmp_path / "config-slot-1.json").read_text(encoding="utf-8"))
    assert raw["user_customized"] is True

    _write(tmp_path / "config-slot-2.json", json.dumps({"version": 4}))
    assert ovs.write_slot_setting(tmp_path, 2, "scale", 1.2) is True
    raw = json.loads((tmp_path / "config-slot-2.json").read_text(encoding="utf-8"))
    assert "user_customized" not in raw


def test_write_slot_setting_rejects_empty_key(tmp_path):
    assert ovs.write_slot_setting(tmp_path, 1, "", 1.0) is False
    assert ovs.write_slot_setting(tmp_path, 1, "   ", 1.0) is False
    assert ovs.slot_config_exists(tmp_path, 1) is False


# ------------------------------------------ 写盘瞬时共享冲突（Windows 实机 S1）
def test_write_slot_setting_retries_transient_share_conflict(tmp_path, monkeypatch):
    """实机：目录 watcher / 3s 轮询读 slot 配置时撞上 ``os.replace`` → WinError 5。

    ``MSVCRT _wopen`` 的共享模式不含 FILE_SHARE_DELETE，读方与写方撞同一文件即
    PermissionError；瞬时冲突必须退避重试，否则子宠设置静默丢失。
    """
    target = tmp_path / "config-slot-1.json"
    real = os.replace
    seen = {"n": 0}

    def flaky(src, dst, *args, **kwargs):
        if os.fspath(dst) == os.fspath(target) and seen["n"] < 1:
            seen["n"] += 1
            raise PermissionError(13, "Permission denied")
        return real(src, dst, *args, **kwargs)

    monkeypatch.setattr(os, "replace", flaky)
    assert ovs.write_slot_setting(tmp_path, 1, "playback_speed", 0.5) is True
    assert seen["n"] == 1
    raw = json.loads(target.read_text(encoding="utf-8"))
    assert raw["playback_speed"] == 0.5
    assert list(tmp_path.glob("*.tmp")) == []


def test_atomic_writers_clean_temp_on_persistent_conflict(tmp_path, monkeypatch):
    """冲突不消失：三个原子写都返回 False，且都不留 ``.tmp`` 残留。"""
    def boom(src, dst, *args, **kwargs):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(os, "replace", boom)
    assert ovs.save_active_slots(tmp_path, [1]) is False
    assert ovs.write_slot_setting(tmp_path, 1, "scale", 1.5) is False
    assert ovs.write_slot_geometry(tmp_path, 1, {"rx": 0.5, "ry": 0.5}) is False
    assert list(tmp_path.glob("*.tmp")) == []


# ---------------------------------------------------------------- 生成落点：不压住现有的鱼

def _overlaps(a, b) -> bool:
    return a[0] < b[0] + b[2] and b[0] < a[0] + a[2] and a[1] < b[1] + b[3] and b[1] < a[1] + a[3]


BOUNDS = (0, 0, 1000, 600)          # 左、上、右、下（右 / 下不含）


def test_free_spot_sits_beside_the_anchor_on_the_same_baseline():
    anchor = (400, 400, 100, 120)
    spot = ovs.free_spawn_spot((50, 60), anchor, [anchor], BOUNDS, gap=10)
    assert spot == (510, 460), "紧贴主肥鱼右侧，脚底对齐"


def test_free_spot_skips_occupied_places():
    anchor = (400, 400, 100, 120)
    taken = [anchor, (510, 460, 50, 60), (570, 460, 50, 60)]
    spot = ovs.free_spawn_spot((50, 60), anchor, taken, BOUNDS, gap=10)
    assert spot == (630, 460)
    assert not any(_overlaps((*spot, 50, 60), rect) for rect in taken)


def test_free_spot_goes_left_when_the_anchor_hugs_the_right_edge():
    """主肥鱼默认就在右下角：右边没地方，往左排。"""
    anchor = (900, 480, 100, 120)
    spot = ovs.free_spawn_spot((50, 60), anchor, [anchor], BOUNDS, gap=10)
    assert spot == (840, 540)


def test_free_spot_wraps_to_another_row_when_the_row_is_full():
    anchor = (0, 480, 1000, 120)                 # 这一行被主肥鱼占满
    spot = ovs.free_spawn_spot((50, 60), anchor, [anchor], BOUNDS, gap=10)
    assert spot is not None and spot[1] + 60 <= 480, "换到上一行"
    assert not _overlaps((*spot, 50, 60), anchor)


def test_many_spawns_never_overlap_and_stay_inside():
    anchor = (900, 480, 100, 120)
    taken = [anchor]
    for _ in range(40):
        spot = ovs.free_spawn_spot((50, 60), anchor, taken, BOUNDS, gap=10)
        assert spot is not None
        rect = (*spot, 50, 60)
        assert not any(_overlaps(rect, other) for other in taken)
        assert 0 <= rect[0] and rect[0] + 50 <= 1000 and 0 <= rect[1] and rect[1] + 60 <= 600
        taken.append(rect)


def test_free_spot_gives_up_when_the_screen_is_full():
    assert ovs.free_spawn_spot((50, 60), (0, 0, 1000, 600), [(0, 0, 1000, 600)], BOUNDS) is None


# ---------------------------------------------------------------- 文件坏了 / 被占用
def _locked_reads(monkeypatch, path, times):
    """前 ``times`` 次读这个文件报「被别的进程占用」。"""
    left = [times]
    real = type(path).read_bytes

    def read(self):
        if self == path and left[0] > 0:
            left[0] -= 1
            raise PermissionError(13, "被占用", str(self))
        return real(self)

    monkeypatch.setattr(type(path), "read_bytes", read)
    monkeypatch.setattr(ovs, "_READ_RETRY_DELAY", 0.0)


@pytest.mark.parametrize("write", [
    lambda d: ovs.write_slot_geometry(d, 1, {"rx": 0.5, "ry": 0.5}),
    lambda d: ovs.write_slot_setting(d, 1, "playback_speed", 0.5),
])
def test_a_fish_file_that_cannot_be_read_is_never_overwritten(tmp_path, monkeypatch, write):
    """文件被占用时不写：手里只有要改的那个键，写回去会把角色 / 台词 / 大小全删掉。"""
    path = tmp_path / "config-slot-1.json"
    before = json.dumps({"version": 4, "character": "nova", "self_talk_texts": ["台词"], "scale": 0.7})
    _write(path, before)
    _locked_reads(monkeypatch, path, 99)
    assert write(tmp_path) is False
    monkeypatch.undo()
    assert path.read_text(encoding="utf-8") == before


def test_a_short_lock_is_waited_out(tmp_path, monkeypatch):
    path = tmp_path / "config-slot-1.json"
    _write(path, json.dumps({"version": 4, "character": "nova"}))
    _locked_reads(monkeypatch, path, 2)
    assert ovs.write_slot_geometry(tmp_path, 1, {"rx": 0.5, "ry": 0.5}) is True
    data = json.loads(path.read_text(encoding="utf-8"))
    assert (data["character"], data["rx"]) == ("nova", 0.5)


def test_files_damaged_by_a_power_cut_do_not_stop_the_start(tmp_path):
    """断电后的文件可能是一串零或乱字节，连 UTF-8 都不是：清单当只有主宠，单只的当没记录。"""
    garbage = b"\xff\xfe\x00\x81" * 8
    ovs.active_pets_path(tmp_path).write_bytes(garbage)
    path = tmp_path / "config-slot-1.json"
    path.write_bytes(garbage)
    assert ovs.load_active_slots(tmp_path) == []
    assert ovs.read_slot_config(tmp_path, 1) == {}
    assert ovs.read_slot_geometry(tmp_path, 1) == {}

    assert ovs.write_slot_geometry(tmp_path, 1, {"rx": 0.5, "ry": 0.5}) is True
    kept = [p for p in tmp_path.iterdir() if ".corrupt-" in p.name]
    assert [p.read_bytes() for p in kept] == [garbage], "坏文件先留一份再重写"


def test_the_129th_fish_still_gets_an_identity(tmp_path):
    for slot in range(1, 129):
        _write(tmp_path / f"config-slot-{slot}.json", "{}")
    assert ovs.allocate_slot(tmp_path) == 129
