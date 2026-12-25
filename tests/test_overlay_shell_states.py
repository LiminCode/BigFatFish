# -*- coding: utf-8 -*-
"""外壳在几种状态之间来回切时不丢东西：退出、换屏、全屏避让、锁屏、关机被取消（offscreen，真壳）。

都从壳的真实入口走（信号、菜单、事件处理器），同步推进，不 sleep。
"""
from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QPoint, QPointF, QRect
from PySide6.QtWidgets import QApplication

import tests.test_overlay_window_capabilities as cap
from pet import autostart as autostart_mod, overlay_spawn_state
from tests.test_overlay_spawn import _make_persistent_shell

app = QApplication.instance() or QApplication([])

QUIET = {"click_sound_enabled": False, "collision_sound_enabled": False, "auto_hide_fullscreen": False}


@pytest.fixture
def make_shell(tmp_path):
    made = []

    def make(values=None):
        shell, _ = _make_persistent_shell(tmp_path, {**QUIET, **(values or {})})
        made.append(shell)
        return shell

    yield make
    for shell in made:
        shell.start()
        shell.stop()


def _child(shell):
    shell.spawn_pet()
    return shell._spawned[-1]


# ---------------------------------------------------------------- 退出
def test_quitting_saves_recent_conversations_and_closes_every_library(make_shell):
    shell = make_shell()
    child = _child(shell)
    shell.start()
    history = shell.session_history
    history.on_session_update("claude", {
        "sessionId": "0f8fad5b-d9cb-469f-a165-70867728950e", "cwd": "C:/x", "title": "t", "project": "x",
        "phase": "working"})
    assert history._save_timer.isActive(), "前提：改动还压在 3 秒的延迟写里"
    libs = [shell.lib, shell._spawned_libs[child]]

    shell._on_about_to_quit()

    assert history._store._path.exists(), "退出前 3 秒内的改动也要写下去"
    assert [lib.shutdown_calls for lib in libs] == [1, 1]
    assert not shell._self_talk_timer.isActive()


# ---------------------------------------------------------------- 换屏
def test_changing_screen_keeps_the_pose_a_session_fish_is_holding(make_shell):
    shell = make_shell()
    fish = shell.spawn_session_pet()
    pose = tuple(shell.behavior._categories(fish.library)["acts"][:1])
    assert shell.behavior.hold(fish, pose)

    shell._migrate_to_screen(cap.FakeScreen((0, 0, 1600, 900), (0, 0, 1600, 860)))

    assert shell.behavior.held(fish) == pose
    shell.remove_session_pet(fish)
    assert shell.behavior.held(fish) == (), "真的离场才注销"


def test_losing_the_screen_mid_drag_leaves_the_fish_where_it_was(make_shell):
    shell = make_shell()
    sprite = shell.sprite
    sprite.set_pos(QPointF(600, 400))
    cursor = QPointF(sprite.pos) + QPointF(120, 90)
    sprite.on_press(cursor)
    sprite.begin_drag()
    sprite.on_move(cursor + QPointF(1, 1))
    held_at = QPointF(sprite.pos)
    shell.overlay._mouse_grab = sprite

    shell._end_drag()

    assert sprite.pos == held_at


def test_every_bubble_follows_when_the_screen_moves(make_shell):
    shell = make_shell()
    child = _child(shell)
    shell.overlay.setGeometry(QRect(300, 40, 1920, 1080))
    shell._sync_bubble_origin(QPoint(0, 0))
    origin = shell.overlay.geometry().topLeft()
    assert shell._bubble_follower._origin == origin
    assert shell._bubble_followers[child]._origin == origin


def test_a_fish_on_another_screen_gets_that_screens_new_scale(make_shell, monkeypatch):
    class Side:
        dpr = 1.0

        def devicePixelRatio(self):
            return self.dpr

        def name(self):
            return "SIDE"

    shell = make_shell()
    child, side, router = _child(shell), Side(), shell._screens
    monkeypatch.setattr(router, "_other_screens", lambda: [side])
    monkeypatch.setattr(router, "home_bounds", lambda screen: QRect(3000, 0, 1500, 1000))
    monkeypatch.setattr(router, "_ensure_view", lambda screen: None)
    router.rehome(child, side)
    side.dpr = 2.0
    router.reconcile()
    assert child._dpr == 2.0


# ---------------------------------------------------------------- 显隐
def test_leaving_full_screen_does_not_undo_what_the_user_chose(make_shell):
    shell = make_shell()
    shell.start()
    shell._on_fullscreen_changed(True)
    assert not shell.isVisible()
    shell.toggle_pet_visible()                    # 全屏中用户自己叫出来
    assert shell.isVisible()
    shell.toggle_pet_visible()                    # 又藏起来
    shell._on_fullscreen_changed(False)
    assert not shell.isVisible()


def test_full_screen_stops_the_same_things_as_hiding_by_hand(make_shell):
    shell = make_shell({"music_sing_enabled": True, "self_talk_enabled": True, "self_talk_texts": ["嗨"]})
    shell.start()

    def running():
        return shell._music_sing_timer.isActive(), shell._self_talk_timer.isActive(), not shell._probe._hidden

    assert running() == (True, True, True)
    shell._on_fullscreen_changed(True)
    assert running() == (False, False, False)
    shell._on_fullscreen_changed(False)
    assert running() == (True, True, True)


def test_unlocking_does_not_warm_animations_for_a_hidden_fish(make_shell, monkeypatch):
    shell = make_shell()
    shell.start()
    calls: list = []
    monkeypatch.setattr(shell, "_resume_warm_all", lambda: calls.append("resume"))
    monkeypatch.setattr(shell, "_pause_warm_all", lambda: calls.append("pause"))
    shell.set_pet_visible(False)
    shell._on_suspend_changed(True, "lock")
    shell._on_suspend_changed(False, "unlock")
    assert set(calls) == {"pause"}
    shell._on_suspend_changed(True, "lock")
    shell.set_pet_visible(True)
    assert calls[-1] == "pause", "还锁着屏"
    shell._on_suspend_changed(False, "unlock")
    assert calls[-1] == "resume"


def test_a_main_fish_hidden_alone_stays_silent_but_still_brings_notifications(make_shell):
    shell = make_shell({"self_talk_enabled": True, "self_talk_texts": ["嗨"]})
    shell.start()
    shell.set_sprite_visible(shell.sprite, False)
    assert shell._show_random_self_talk() is False
    assert not shell._speech_bubble.isVisible()
    shell.show_bubble("有人回你了")
    assert shell._speech_bubble.isVisible()


# ---------------------------------------------------------------- 关机被取消
def test_a_cancelled_shutdown_brings_the_fish_back(make_shell):
    shell = make_shell()
    shell.start()
    shell.driver.tick_sim(0.05)
    resumed: list = []
    shell.session_resumed.connect(lambda: resumed.append(1))
    clip = shell.sprite._clip
    provisioned: list = []
    shell.lib.maybe_provision_frameseq = lambda: provisioned.append(1)
    shell._on_session_end()
    clip.stop()                                   # 假库没有 stop_all_clips，替它停
    assert not shell.overlay._timer.isActive()

    shell._on_session_resumed()

    assert clip.started
    assert shell.overlay._timer.isActive()
    assert resumed == [1]
    assert provisioned == [1], "被打断的帧序列转换重新排期"


# ---------------------------------------------------------------- 托盘
def test_opening_the_tray_menu_changes_nothing(make_shell, monkeypatch):
    monkeypatch.setattr(autostart_mod, "is_enabled", lambda: True)
    shell = make_shell()
    writes: list = []
    shell._instance._set_autostart = lambda on, win=None: writes.append(on)
    shell._refresh_tray_menu()
    autostart = next(a for a in shell._tray_menu.actions() if a.text() == "开机自启")
    through = next(a for a in shell._tray_menu.actions() if a.text() == "鼠标穿透")

    monkeypatch.setattr(autostart_mod, "is_enabled", lambda: False)     # 在别处关掉了
    shell._tray_menu.aboutToShow.emit()
    assert not autostart.isChecked()

    def busy():
        raise OSError("注册表被占用")

    autostart.setChecked(True)
    monkeypatch.setattr(autostart_mod, "is_enabled", busy)
    shell._config.set("mouse_through", True)
    shell._tray_menu.aboutToShow.emit()
    assert autostart.isChecked(), "读不到就别动"
    assert through.isChecked()
    assert writes == []


def test_changing_the_tray_icon_twice_leaves_one_poll(make_shell, monkeypatch):
    shell = make_shell()
    monkeypatch.setattr(shell, "_refresh_tray_icon_once", lambda: False)
    shell._arm_tray_icon_refresh()
    first = shell._tray_icon_timer
    shell._arm_tray_icon_refresh()
    assert not first.isActive()
    assert shell._tray_icon_timer.isActive()


# ---------------------------------------------------------------- 黄金回旋
def test_golden_spin_follows_the_fish_that_was_clicked(make_shell):
    shell = make_shell({"golden_spin_on_click": True})
    child = _child(shell)
    shell.start()
    assert shell._route_click_golden_spin(child) is False
    shell.behavior.on_sprite_clicked(child)
    spin = shell._golden_spin
    for _ in range(2000):
        shell.driver.tick_sim(0.05)
        if shell.behavior.state_of(child) != "click":
            break
        assert not spin.active
    assert spin.active, "自己的点击动画一播完就转，不等主肥鱼"


def test_golden_spin_never_eats_the_click_on_a_session_fish(make_shell):
    shell = make_shell({"golden_spin_on_click": True, "golden_spin_direct": True})
    fish = shell.spawn_session_pet()
    assert shell._route_click_golden_spin(fish) is False


# ---------------------------------------------------------------- 生小肥鱼
def test_spawning_does_not_reread_the_other_fishs_files(make_shell, monkeypatch):
    shell = make_shell()
    for _ in range(3):
        shell.spawn_pet()
    touched: list = []
    real = overlay_spawn_state.read_slot_config
    monkeypatch.setattr(overlay_spawn_state, "read_slot_config",
                        lambda directory, slot: (touched.append(slot), real(directory, slot))[1])
    shell.spawn_pet()
    newest = shell._spawned_slots[shell._spawned[-1]]
    assert set(touched) == {newest}
