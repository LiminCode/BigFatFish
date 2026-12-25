# -*- coding: utf-8 -*-
"""「省电模式」（``idle_low_fps_enabled``）的说明与实际行为一致。

它只关后台动画预热（``app.py``：``prewarm_enabled=not idle_low_fps_enabled``），可见帧率由素材自己的 fps 决定，
说明里不得声称降帧。
"""
from __future__ import annotations

from pet.settings_pet_controls import idle_low_fps_hint


def test_idle_low_fps_copy_matches_what_it_does():
    hint = idle_low_fps_hint()
    assert "预热" in hint and "帧率不受影响" in hint
    assert "半帧率" not in hint and "12fps" not in hint
