# -*- coding: utf-8 -*-
"""B7a 气泡/显隐壳侧接线：改大小 reflow、换角色 refresh_anchor、逐只隐藏收气泡。"""
from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

import tests.test_sprite_menu_facade as fac
from tests.test_sprite_bubble import FakeBubble

app = QApplication.instance() or QApplication([])


class _RecordingBubble(FakeBubble):
    """FakeBubble + 真实隐态语义（``hide()`` 后 ``isVisible()`` 为假）。"""

    def hide(self):
        self._visible = False


def _make_shell(tmp_path, values=None):
    """真壳（真 PetSprite）+ 真跟随器 + 记录型气泡。"""
    shell, lib = fac._make_shell(tmp_path, values)
    shell.sprite.bind_clip("idle1")
    shell.sprite._rebuild_pixmap()
    follower = shell._bubble_follower
    assert follower is not None, "壳构造期就该建好主跟随器"
    follower.bubble = _RecordingBubble()
    return shell, lib, follower


# ---------------------------------------------------------------- 改大小：reflow
def test_scale_change_through_refresh_reflows_visible_bubble(tmp_path):
    """设置页改大小（config → refresh_settings）必须按新 pet_scale 重排气泡。

    旧机 refresh_pet_settings 里就是即时 ``change_scale`` → ``bubble.reflow``；新版设置页文案承诺即时生效。
    """
    shell, _lib, follower = _make_shell(tmp_path, {"scale": 0.5})
    try:
        assert shell.sprite.scale == pytest.approx(0.5)
        assert follower.bubble.isVisible() is True      # 前提：气泡在显
        shell._config.set("scale", 1.0)
        shell.refresh_settings()
        assert shell.sprite.scale == pytest.approx(1.0), "设置页改大小运行期即生效"
        assert follower.bubble.reflows, "可见气泡必须按新缩放重排"
        _anchor, pet_scale = follower.bubble.reflows[-1]
        assert pet_scale == pytest.approx(1.0)
    finally:
        shell._delete_runtime_marker()


def test_on_sprite_scale_changed_reflows_main_follower(tmp_path):
    """壳侧显式落点（右键菜单改大小的接缝）：``on_sprite_scale_changed(sprite)``。

    调用方 = ``sprite_menu_facade.change_scale``（改大小后按新 pet_scale 重排）；
    B7b 起每只 sprite 有**自己**的跟随器，这里只动被改的那一只（其它宠的气泡
    不受影响）。
    """
    shell, _lib, follower = _make_shell(tmp_path)
    try:
        shell.sprite.scale = 1.3
        shell.on_sprite_scale_changed(shell.sprite)
        assert follower.bubble.reflows, "改大小后必须重排主气泡"
        assert follower.bubble.reflows[-1][1] == pytest.approx(1.3)

        # 子宠有自己那只跟随器：改它的缩放只重排它自己那只
        shell.spawn_pet()
        child = shell._spawned[0]
        child_follower = shell._bubble_followers[child]
        child_follower.bubble = _RecordingBubble()
        main_reflows = len(follower.bubble.reflows)
        child.scale = 0.7
        shell.on_sprite_scale_changed(child)
        assert child_follower.bubble.reflows[-1][1] == pytest.approx(0.7)
        assert len(follower.bubble.reflows) == main_reflows, "主气泡不被子宠的缩放牵动"
    finally:
        shell.clear_spawned_pets()
        shell._delete_runtime_marker()


# ---------------------------------------------------------------- 换角色：refresh_anchor
def test_switch_character_refreshes_bubble_anchor(tmp_path):
    """换角色换库（body_box 可能变）后锚点必须立即刷新，不等到下次位移。"""
    shell, _lib, follower = _make_shell(tmp_path)
    try:
        before = len(follower.bubble.moves)
        shell.switch_character("other-character")
        assert shell._config.get("character") == "other-character"
        assert len(follower.bubble.moves) > before, "换角色后必须重定位一次锚点"
    finally:
        shell._delete_runtime_marker()


# ---------------------------------------------------------------- 逐只显隐：收气泡
def test_set_sprite_visible_hides_main_bubble_only(tmp_path):
    """隐藏主 sprite 必须收气泡（M14 逐只显隐）；隐藏子宠不动主气泡。"""
    shell, _lib, follower = _make_shell(tmp_path)
    try:
        shell.show_bubble("在吗")
        assert follower.bubble.isVisible() is True
        shell.spawn_pet()
        child = shell._spawned[0]
        shell.set_sprite_visible(child, False)
        assert follower.bubble.isVisible() is True, "隐藏子宠不该收主宠的气泡"
        shell.set_sprite_visible(shell.sprite, False)
        assert follower.bubble.isVisible() is False, "隐藏主宠必须收起气泡"
    finally:
        shell.clear_spawned_pets()
        shell._delete_runtime_marker()


# ---------------------------------------------------------------- 识屏发起者默认值
