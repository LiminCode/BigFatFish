# -*- coding: utf-8 -*-
"""``config.json`` 有两个进程在写（肥鱼主进程、设置进程），还可能被别的程序占着、写坏、删掉。

这里两个 ``Config`` 对象共用一个文件，就是两个进程各自内存里的那份。规矩：

- ``save()`` 不丢本进程改过的键，也不丢别的进程在上次读盘之后写进去的键；
- 读不到、坏了、没了的文件都不会让用户的设置变成默认值。
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from pet import config as config_mod
from pet.config import Config, merge_changes


def _disk(cfg: Config) -> dict:
    return json.loads(cfg.path.read_text(encoding="utf-8"))


def _bak(cfg: Config) -> Path:
    return cfg.path.with_name(cfg.path.name + ".bak")


def _saved(tmp_path, **values) -> Config:
    cfg = Config(base=tmp_path)
    for key, value in values.items():
        cfg.set(key, value)
    assert cfg.save()
    return cfg


def _refuse_reads(monkeypatch, path: Path) -> list:
    """别的程序占着这个文件：读它一律 PermissionError。返回的列表清空后恢复正常。"""
    blocked = [path]
    real = Path.read_bytes

    def read_bytes(self):
        if self in blocked:
            raise PermissionError(13, "in use", str(self))
        return real(self)

    monkeypatch.setattr(Path, "read_bytes", read_bytes)
    monkeypatch.setattr(config_mod.time, "sleep", lambda _s: None)
    return blocked


# ---------------------------------------------------------------- 两个进程轮流写

def test_two_processes_saving_different_keys_both_keep_their_change(tmp_path):
    main = _saved(tmp_path)
    settings = Config(base=tmp_path)
    settings.set("pet_opacity", 55)
    assert settings.save()
    main.set("no_move", True)                  # 主进程还没来得及重读
    assert main.save()
    assert (_disk(main)["pet_opacity"], _disk(main)["no_move"]) == (55, True)
    assert main.get("pet_opacity") == 55, "内存也跟上，不然下一次保存又写回旧值"
    settings.set("playback_speed", 1.5)
    assert settings.save()
    assert (_disk(main)["pet_opacity"], _disk(main)["no_move"], _disk(main)["playback_speed"]) == (55, True, 1.5)


def test_the_same_key_changed_on_both_sides_keeps_the_later_save(tmp_path):
    main = _saved(tmp_path)
    settings = Config(base=tmp_path)
    settings.set("playback_speed", 1.5)
    assert settings.save()
    main.set("playback_speed", 2.0)
    assert main.save()
    assert _disk(main)["playback_speed"] == 2.0


def test_a_nested_value_changed_in_place_survives_and_so_does_its_neighbour(tmp_path):
    main = _saved(tmp_path)
    settings = Config(base=tmp_path)
    settings.get("dynamic_island")["style"] = "metro"
    assert settings.save()
    main.get("dynamic_island")["x"] = 123      # 没经过 set()
    assert main.save()
    island = _disk(main)["dynamic_island"]
    assert (island["x"], island["style"]) == (123, "metro")


def test_deleted_entries_stay_deleted_on_both_sides(tmp_path):
    main = _saved(tmp_path, character_aliases={"a": "甲", "b": "乙", "c": "丙"})
    settings = Config(base=tmp_path)
    settings.set_character_alias("a", "")      # 恢复默认 = 从字典里删掉，自己就存盘
    main.set_character_alias("b", "")
    assert _disk(main)["character_aliases"] == {"c": "丙"}


def test_a_key_written_by_a_newer_process_is_kept(tmp_path):
    """肥鱼没重启、设置窗口已经是新代码：它写的新键主进程不认识，存盘时也不能抹掉。"""
    main = _saved(tmp_path)
    raw = _disk(main)
    raw["made_up_new_setting"] = {"on": True}
    main.path.write_text(json.dumps(raw), encoding="utf-8")
    main.set("no_move", True)
    assert main.save()
    assert _disk(main)["made_up_new_setting"] == {"on": True}
    main.set("no_move", False)
    assert main.save()
    assert _disk(main)["made_up_new_setting"] == {"on": True}


def test_a_retired_key_found_at_startup_still_disappears(tmp_path):
    main = _saved(tmp_path)
    raw = _disk(main)
    raw["made_up_retired_setting"] = 1
    main.path.write_text(json.dumps(raw), encoding="utf-8")
    assert Config(base=tmp_path).save()
    assert "made_up_retired_setting" not in _disk(main)


def test_every_default_key_survives_a_round_trip_through_another_process(tmp_path):
    """白名单就是默认值的键：任何一个键别的进程改了，这边存盘都要还在。"""
    main = _saved(tmp_path)
    raw = _disk(main)
    flipped = {k: not v for k, v in raw.items() if isinstance(v, bool)}
    main.path.write_text(json.dumps({**raw, **flipped}), encoding="utf-8")
    assert main.save()
    after = _disk(main)
    assert {k: after[k] for k in flipped} == flipped


def test_a_write_landing_during_the_flush_is_merged_too(tmp_path, monkeypatch):
    """刷盘要几毫秒，另一个进程正好在这期间写完：替换前再看一眼，重新合并。"""
    main = _saved(tmp_path)
    theirs = json.dumps({**_disk(main), "pet_opacity": 55})
    real, raced = config_mod.os.fsync, []

    def fsync(fd):
        if not raced:
            raced.append(1)
            main.path.write_text(theirs, encoding="utf-8")
        return real(fd)

    monkeypatch.setattr(config_mod.os, "fsync", fsync)
    main.set("no_move", True)
    assert main.save()
    assert (_disk(main)["pet_opacity"], _disk(main)["no_move"]) == (55, True)


_WRITER = """
import sys
from pet.config import Config
cfg, who, count = Config(sys.argv[1]), sys.argv[2], int(sys.argv[3])
print("ready", flush=True)
sys.stdin.readline()
for i in range(count):
    cfg.get("character_aliases")[who + str(i)] = "x"
    assert cfg.save()
"""


def test_two_real_processes_saving_at_the_same_moment_lose_nothing(tmp_path):
    """替换前再看一眼不够：看完到换上去之间（Windows 上替换还会重试几十毫秒）另一个进程照样写得进来。"""
    count = 40
    _saved(tmp_path)
    writers = [subprocess.Popen([sys.executable, "-c", _WRITER, str(tmp_path), who, str(count)],
                                cwd=Path(config_mod.__file__).parents[1], text=True,
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE)
               for who in ("a", "b")]
    try:
        for writer in writers:
            assert writer.stdout.readline().strip() == "ready"
        for writer in writers:
            writer.stdin.write("go\n")
            writer.stdin.flush()
        assert [writer.wait(timeout=120) for writer in writers] == [0, 0]
    finally:
        for writer in writers:
            writer.kill()
            writer.communicate()
    kept = Config(base=tmp_path).get("character_aliases")
    assert [key for key in (f"{who}{i}" for who in "ab" for i in range(count)) if key not in kept] == []


def test_a_stuck_lock_does_not_stop_saving(tmp_path, monkeypatch):
    main = _saved(tmp_path)
    monkeypatch.setattr(config_mod, "_LOCK_WAIT_SECONDS", 0.05)
    main.set("no_move", True)
    with config_mod.write_lock(main.path):
        assert main.save()
    assert _disk(main)["no_move"] is True


# ---------------------------------------------------------------- 重读

def test_reload_keeps_a_change_that_is_not_saved_yet(tmp_path):
    main = _saved(tmp_path)
    main.set("playback_speed", 2.0)
    settings = Config(base=tmp_path)
    settings.set("pet_opacity", 55)
    assert settings.save()
    assert main.reload()
    assert (main.get("playback_speed"), main.get("pet_opacity")) == (2.0, 55)
    assert main.save()
    assert _disk(main)["playback_speed"] == 2.0


def test_reload_cleans_hand_edited_values(tmp_path):
    main = _saved(tmp_path)
    raw = _disk(main)
    raw["music_lyric_enabled"] = "false"
    main.path.write_text(json.dumps(raw), encoding="utf-8")
    assert main.reload()
    assert main.get("music_lyric_enabled") is False


def test_normalizing_twice_changes_nothing(tmp_path):
    """归一化不幂等的话，没动过的键会被当成「本进程改了」，盖掉别的进程的值。"""
    cfg = _saved(tmp_path)
    before = json.dumps(cfg.data, sort_keys=True, default=str)
    cfg._normalize_pet_settings()
    assert json.dumps(cfg.data, sort_keys=True, default=str) == before
    assert not Config(base=tmp_path).disk_changed()


def test_own_saves_are_recognised_as_own(tmp_path):
    main = _saved(tmp_path)
    assert not main.disk_changed()
    settings = Config(base=tmp_path)
    settings.set("no_move", True)
    assert settings.save()
    assert main.disk_changed() and not settings.disk_changed()


def test_a_quiet_save_still_asks_for_a_refresh_when_it_merged_someone_elses_change(tmp_path):
    main = _saved(tmp_path)
    main.refresh_due = False
    main.get("dynamic_island")["x"] = 5
    assert main.save(refresh=False)
    assert main.refresh_due is False
    settings = Config(base=tmp_path)
    settings.set("pet_opacity", 55)
    assert settings.save()
    main.get("dynamic_island")["x"] = 6
    assert main.save(refresh=False)
    assert main.refresh_due is True, "设置窗口刚改的不透明度要应用到运行中的肥鱼"


# ---------------------------------------------------------------- 恢复备份

def test_a_restored_backup_is_not_undone_by_the_next_save(tmp_path):
    from pet import config_backup as cb
    import base64

    main = _saved(tmp_path, playback_speed=1.5)
    restored = {**_disk(main), "playback_speed": 0.5, "pet_opacity": 70}
    remote = base64.b64encode(json.dumps(restored).encode("utf-8")).decode("ascii")
    cb.restore(main.path, "someone/some-repo", cb.DEFAULT_PATH, "tok",
               request=lambda *_a: (200, json.dumps({"content": remote, "sha": "1"}).encode("utf-8")))
    main.set("no_move", True)
    assert main.save()
    disk = _disk(main)
    assert (disk["playback_speed"], disk["pet_opacity"], disk["no_move"]) == (0.5, 70, True)


# ---------------------------------------------------------------- 读不到

def test_an_unreadable_file_at_startup_never_costs_the_settings(tmp_path, monkeypatch):
    first = _saved(tmp_path, playback_speed=1.5)
    first.set("pet_opacity", 55)
    assert first.save()                         # .bak 里是 1.5 / 100
    blocked = _refuse_reads(monkeypatch, first.path)

    cfg = Config(base=tmp_path)
    assert cfg.get("playback_speed") == 1.5, "先用上一份完好配置跑着，不是默认值"
    cfg.set("no_move", True)
    assert cfg.save() is False, "读不到就不写：盘上那份才是用户的设置"
    blocked.clear()
    assert cfg.save()
    assert cfg.save()
    for path in (cfg.path, _bak(cfg)):
        raw = json.loads(path.read_text(encoding="utf-8"))
        assert (raw["playback_speed"], raw["pet_opacity"], raw["no_move"]) == (1.5, 55, True), path.name


def test_an_unreadable_file_without_a_bak_is_read_again_before_the_first_save(tmp_path, monkeypatch):
    first = _saved(tmp_path, playback_speed=1.5)
    blocked = _refuse_reads(monkeypatch, first.path)
    cfg = Config(base=tmp_path)
    blocked.clear()
    cfg.set("no_move", True)
    assert cfg.save()
    assert (_disk(cfg)["playback_speed"], _disk(cfg)["no_move"]) == (1.5, True)
    assert cfg.refresh_due, "肥鱼一直按默认值跑着，读到了就要应用"


def test_a_short_lock_is_waited_out(tmp_path, monkeypatch):
    _saved(tmp_path, playback_speed=1.5)
    real, calls = Path.read_bytes, []

    def read_bytes(self):
        if self.name == "config.json" and len(calls) < 2:
            calls.append(1)
            raise PermissionError(13, "in use", str(self))
        return real(self)

    monkeypatch.setattr(Path, "read_bytes", read_bytes)
    assert Config(base=tmp_path).get("playback_speed") == 1.5


def test_reload_says_so_when_the_file_cannot_be_read(tmp_path, monkeypatch):
    main = _saved(tmp_path, playback_speed=1.5)
    blocked = _refuse_reads(monkeypatch, main.path)
    assert main.reload() is False
    assert main.get("playback_speed") == 1.5 and main.disk_changed()
    blocked.clear()
    assert main.reload() is True


# ---------------------------------------------------------------- 坏了、没了

@pytest.mark.parametrize("damage", [b"\xff\xfe\x80\x81 garbage", '{"character_aliases": {"a": "甲"}}'.encode("gbk")])
def test_a_file_that_is_not_utf8_recovers_from_the_last_good_copy(tmp_path, damage):
    cfg = _saved(tmp_path, playback_speed=1.5)
    assert cfg.save()
    cfg.path.write_bytes(damage)
    again = Config(base=tmp_path)
    assert again.get("playback_speed") == 1.5
    assert _disk(again)["playback_speed"] == 1.5
    assert list(cfg.dir.glob("config.json.corrupt-*"))


def test_a_file_saved_with_a_byte_order_mark_is_read_normally(tmp_path):
    cfg = _saved(tmp_path, playback_speed=1.5)
    cfg.path.write_bytes(b"\xef\xbb\xbf" + cfg.path.read_bytes())
    assert Config(base=tmp_path).get("playback_speed") == 1.5
    assert not list(cfg.dir.glob("config.json.corrupt-*"))


def test_a_missing_file_recovers_from_the_last_good_copy(tmp_path):
    cfg = _saved(tmp_path, playback_speed=1.5)
    assert cfg.save()
    cfg.path.unlink()
    again = Config(base=tmp_path)
    assert again.get("playback_speed") == 1.5
    assert _disk(again)["playback_speed"] == 1.5
    assert str(again.recovered_from).endswith(".bak")


def test_a_file_that_breaks_while_running_is_rewritten_from_memory(tmp_path):
    """内存里的比 .bak 新：退回 .bak 会丢最后一次保存。"""
    cfg = _saved(tmp_path, playback_speed=1.5)
    cfg.set("playback_speed", 2.0)
    assert cfg.save()                           # .bak = 1.5
    cfg.path.write_bytes(b"\x00" * 200)
    assert cfg.reload()
    assert cfg.get("playback_speed") == 2.0 and _disk(cfg)["playback_speed"] == 2.0
    assert json.loads(_bak(cfg).read_text(encoding="utf-8"))["playback_speed"] == 1.5, "坏文件不许顶掉 .bak"


def test_a_file_that_breaks_while_running_does_not_pause_the_backup(tmp_path):
    from pet import config_backup as cb

    cfg = _saved(tmp_path, playback_speed=1.5)
    cb._save_state(cfg.dir, cb.BackupState(repo="someone/some-repo"))
    cfg.path.write_bytes(b"\x00" * 200)
    assert cfg.reload()
    assert not cb.load_state(cfg.dir).rebuilt_at, "没有按默认值重建"


# ---------------------------------------------------------------- 写不成

def test_half_an_emoji_does_not_block_saving(tmp_path):
    cfg = _saved(tmp_path)
    cfg.set("character_aliases", {"a": "鱼\ud83d"})
    cfg.set("no_move", True)
    assert cfg.save() is True
    assert _disk(cfg)["no_move"] is True


def test_a_value_that_is_not_json_makes_save_return_false(tmp_path):
    cfg = _saved(tmp_path)
    before = cfg.path.read_bytes()
    cfg.data["character_aliases"] = {"a": object()}
    assert cfg.save() is False
    assert cfg.path.read_bytes() == before


# ---------------------------------------------------------------- 合并规则

@pytest.mark.parametrize("base, mine, theirs, expected", [
    ({"a": 1}, {"a": 1}, {"a": 2}, {"a": 2}),
    ({"a": 1}, {"a": 3}, {"a": 2}, {"a": 3}),
    ({"a": 1}, {}, {"a": 1}, {}),
    ({"a": 1}, {"a": 1}, {}, {}),
    ({}, {"a": 1}, {"b": 2}, {"a": 1, "b": 2}),
    ({"d": {"x": 1, "y": 1}}, {"d": {"x": 2, "y": 1}}, {"d": {"x": 1, "y": 3}}, {"d": {"x": 2, "y": 3}}),
    ({"l": [1]}, {"l": [1, 2]}, {"l": [1, 3]}, {"l": [1, 2]}),
])
def test_merge_changes(base, mine, theirs, expected):
    assert merge_changes(base, mine, theirs) == expected
