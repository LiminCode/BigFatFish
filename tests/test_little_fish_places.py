# -*- coding: utf-8 -*-
"""肥鱼（主肥鱼、手动生的、会话小鱼）记得自己待在哪：重启、换成冻结鱼再换回来、被直接结束进程之后，都回到原来的位置。

「重启」= 同一个数据目录上再建一个壳；「被直接结束」= 不走 ``_on_about_to_quit``，只有定时记的那一份。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from PySide6.QtCore import QPointF
from PySide6.QtWidgets import QApplication

from pet.claude_session_history import SessionHistory
from pet.overlay_session_pets import SessionPetController
from pet.pet_sprite import INTERACTION_DRAG, INTERACTION_NORMAL
from pet.session_fish_decisions import SessionFishDecisions
from pet.session_fish_places import KEEP_DAYS, PLACES_FILE, RESERVE_S, SessionFishPlaces
from pet.session_history_service import SessionHistoryService
from tests.test_overlay_spawn import _make_persistent_shell

app = QApplication.instance() or QApplication([])
NOW = 1_800_000_000.0


@pytest.fixture
def boot(tmp_path, monkeypatch):
    """``boot()`` = 起一次肥鱼，返回 (壳, 会话小鱼的控制器)。"""
    shells = []
    for name in ("WORK_CLIPS", "REST_CLIPS", "REVIEW_CLIPS"):
        monkeypatch.setattr(SessionPetController, name, ("idle1",))      # 假素材库里有的段

    def _boot():
        shell, _libs = _make_persistent_shell(tmp_path, {"scale": 0.5} if not shells else None)
        shells.append(shell)
        store = SessionHistory(None, clock=lambda: NOW)
        controller = SessionPetController(shell, enabled=lambda: True, decisions=SessionFishDecisions(None),
                                          keep_days=lambda: 3, clock=lambda: NOW)
        controller.attach_history(SessionHistoryService(store, clock=lambda: 0.0))
        controller.history_store = store
        return shell, controller

    yield _boot
    for shell in shells:
        shell.stop()
        shell._delete_runtime_marker()


def _adopt(controller, sid):
    controller.on_session_update("claude", {"sessionId": sid, "phase": "resting", "title": sid, "project": "p", "adopted": "1"})
    return controller.sprite_of(("claude", sid))


def _near(sprite, x, y):
    return abs(sprite.pos.x() - x) <= 1.0 and abs(sprite.pos.y() - y) <= 1.0


def test_session_fish_come_back_where_they_were_after_a_restart(boot):
    shell, controller = boot()
    spots = {"A": (300, 200), "B": (900, 500), "C": (1400, 120)}
    for sid, spot in spots.items():
        _adopt(controller, sid).set_pos(QPointF(*spot))
    controller.sprite_of(("claude", "B")).facing = "right"
    controller.sprite_of(("claude", "C")).facing = "left"
    shell._on_about_to_quit()

    _shell, again = boot()
    for sid in ("C", "A", "B"):                     # 认领的先后每次都不一样
        assert _near(_adopt(again, sid), *spots[sid]), sid
    assert again.sprite_of(("claude", "B")).facing == "right"
    assert again.sprite_of(("claude", "C")).facing == "left"


def test_a_fish_that_freezes_or_thaws_stays_where_it_is(boot):
    """启动时先出场的是冻结鱼，几百毫秒后认领到活的再换一只：换的时候不能挪地方。"""
    _shell, controller = boot()
    _adopt(controller, "old-1111-aaaa").set_pos(QPointF(700, 420))
    controller.history_store.record("claude", "old-1111-aaaa", seen=NOW - 60, cwd=r"C:\w\p", title="A")

    controller.on_session_update("claude", {"sessionId": "old-1111-aaaa", "phase": "gone"})
    controller.reconcile()
    assert controller.is_frozen(("claude", "old-1111-aaaa")) and _near(controller.sprite_of(("claude", "old-1111-aaaa")), 700, 420)
    thawed = _adopt(controller, "old-1111-aaaa")
    assert not controller.is_frozen(("claude", "old-1111-aaaa")) and _near(thawed, 700, 420)


def test_positions_survive_being_killed(boot):
    """升级、调试时进程常被直接结束，不走退出流程：没拖过、自己走过去或被撞过去的位置也要记着。"""
    shell, controller = boot()
    shell.spawn_pet()
    manual = shell._spawned[0]
    fish = _adopt(controller, "A")
    shell.start()
    assert shell._autosave_timer.isActive()
    shell.sprite.set_pos(QPointF(1500, 700))
    manual.set_pos(QPointF(260, 640))
    fish.set_pos(QPointF(1200, 300))
    shell._autosave_timer.timeout.emit()

    later, again = boot()
    assert _near(later.sprite, 1500, 700), "主肥鱼也算"
    assert _near(later._spawned[0], 260, 640)
    assert _near(_adopt(again, "A"), 1200, 300)


def test_autosave_writes_nothing_when_nobody_moved_and_skips_fish_in_the_air(boot):
    shell, controller = boot()
    shell.spawn_pet()
    fish = _adopt(controller, "A")
    fish.set_pos(QPointF(500, 300))
    shell.sprite.set_pos(QPointF(1300, 600))
    shell._config.refresh_due = False
    shell._autosave_positions()
    assert shell._config.refresh_due is False, "只是挪了位置，不用把所有设置再应用一遍"
    files = [shell._config.dir / PLACES_FILE, shell._config.dir / "config-slot-1.json",
             shell._config.dir / "config.json"]
    before = [(f.stat().st_mtime_ns, f.read_bytes()) for f in files]

    shell._autosave_positions()
    for sprite in (fish, shell._spawned[0], shell.sprite):
        sprite.interaction_state = INTERACTION_DRAG
        sprite.set_pos(QPointF(20, 20))
    shell._autosave_positions()
    assert before == [(f.stat().st_mtime_ns, f.read_bytes()) for f in files], "正被拖着 / 飞着的位置不是它的位置"
    for sprite in (fish, shell._spawned[0], shell.sprite):
        sprite.interaction_state = INTERACTION_NORMAL


def test_autosave_does_not_swallow_a_setting_changed_in_the_same_moment(boot, monkeypatch):
    """设置进程刚改了小肥鱼的文件、壳还没读到，这时定时记位置：那次改动照样要应用。"""
    shell, _controller = boot()
    shell.spawn_pet()
    shell._refresh_slot_settings_if_changed()
    applied = []
    real = shell._apply_sprite_settings_to
    monkeypatch.setattr(shell, "_apply_sprite_settings_to", lambda sprite: applied.append(sprite) or real(sprite))
    path = shell._config.dir / "config-slot-1.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    path.write_text(json.dumps({**data, "sound_enabled": False, "padding": "x"}), encoding="utf-8")
    shell._spawned[0].set_pos(QPointF(400, 400))

    shell._autosave_positions()
    assert applied == [shell._spawned[0]]


def test_a_new_fish_does_not_take_the_place_of_one_that_is_still_on_its_way(boot):
    """启动那一会儿各通道的会话陆续认领进来：没有记录的先出场，不能站在还没到的那只的位置上。"""
    shell, controller = boot()
    default_spot = QPointF(_adopt(controller, "A").pos)       # 第一只的默认落点，正是新鱼最先挑的地方
    shell._on_about_to_quit()

    later, again = boot()
    stranger = _adopt(again, "new")
    assert not _near(stranger, default_spot.x(), default_spot.y())
    back = _adopt(again, "A")
    assert _near(back, default_spot.x(), default_spot.y())
    assert not stranger.body_rect().intersects(back.body_rect())


def test_saving_and_restoring_does_not_shift_a_fish_by_a_pixel(boot):
    """比例换回坐标时差一点点（763.9999…）会被截成少一个像素：每次启动都存一次，就是每次都可能挪。"""
    shell, _controller = boot()
    fish = shell.sprite
    for step in range(600):
        fish.set_pos(QPointF(100 + step, 50 + step))
        before = fish.body_rect().topLeft()
        place = shell._sprite_geometry(fish, shell._bounds)
        fish.set_pos(QPointF(0, 0))
        fish.set_pos(shell._pos_from_ratios(place["rx"], place["ry"]))
        assert fish.body_rect().topLeft() == before, step


# ---------------------------------------------------------------- 那份文件

def _place(rx=0.5, ry=0.5, **extra):
    return {"rx": rx, "ry": ry, "screen_name": None, "scale": 0.25, **extra}


def test_places_round_trip_and_keep_only_what_is_needed(tmp_path):
    path = tmp_path / PLACES_FILE
    places = SessionFishPlaces(path, clock=lambda: NOW)
    places.note(("claude", "A"), _place(0.25, 0.75, facing="left", screen_name="DELL"))
    places.note(("claude", "bad"), _place(float("nan"), 0.5))
    places.note(("claude", "none"), None)
    assert places.save([]) is True and places.save([]) is False, "没变就不写"

    again = SessionFishPlaces(path, clock=lambda: NOW)
    assert again.get(("claude", "A")) == {"rx": 0.25, "ry": 0.75, "facing": "left", "screen_name": "DELL"}
    assert again.get(("claude", "bad")) == {} and again.get(("claude", "none")) == {}
    again.note(("claude", "A"), _place(0.25, 0.75, facing="left"))
    assert "screen_name" not in again.get(("claude", "A")), "搬回主屏了：不再记那块副屏"


@pytest.mark.parametrize("text", ["", "not json", "[]", '{"places": 3}', '{"places": [1, {"agent": "claude"}, {"rx": 1}]}'])
def test_a_broken_file_only_means_nobody_is_remembered(tmp_path, text):
    path: Path = tmp_path / PLACES_FILE
    path.write_text(text, encoding="utf-8")
    places = SessionFishPlaces(path, clock=lambda: NOW)
    assert places.get(("claude", "A")) == {} and places.expected() == []
    places.note(("claude", "A"), _place())
    assert places.save([("claude", "A")]) is True


def test_old_places_are_dropped_but_not_those_of_fish_on_screen(tmp_path):
    now = {"t": NOW}
    places = SessionFishPlaces(tmp_path / PLACES_FILE, clock=lambda: now["t"])
    places.note(("claude", "still-here"), _place())
    places.note(("claude", "left"), _place())
    places.save([("claude", "still-here")])
    now["t"] += (KEEP_DAYS + 1) * 86400
    places.note(("claude", "new"), _place())
    places.save([("claude", "still-here"), ("claude", "new")])
    again = SessionFishPlaces(tmp_path / PLACES_FILE, clock=lambda: now["t"])
    assert again.get(("claude", "still-here")) and again.get(("claude", "new")) and not again.get(("claude", "left"))


def test_places_are_held_only_for_a_while_after_start(tmp_path):
    first = SessionFishPlaces(tmp_path / PLACES_FILE, clock=lambda: NOW)
    first.note(("claude", "A"), _place())
    first.note(("claude", "B"), _place(0.1))
    assert first.expected() == [], "这次运行里记下的不用留：它们就在场"
    first.save([])
    now = {"t": NOW}
    places = SessionFishPlaces(tmp_path / PLACES_FILE, clock=lambda: now["t"])
    assert len(places.expected()) == 2
    places.claim(("claude", "A"))
    assert [p["rx"] for p in places.expected()] == [0.1]
    now["t"] += RESERVE_S + 1
    assert places.expected() == [], "一直没来的不占地方"
