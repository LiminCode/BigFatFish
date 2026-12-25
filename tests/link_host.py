# -*- coding: utf-8 -*-
"""``AgentLinkManager`` 的宿主替身：和 ``agent_link_shared.PetHostProxy`` 同一套成员，默认可见、什么都不做。

用例继承它，只覆写自己要记录的方法。"""
from __future__ import annotations


class LinkHost:
    cats: dict = {}
    hidden_bubble_redirect = None
    alert_open = False
    sticky_bubble_active = False
    bubble_busy_until = 0.0

    def isVisible(self) -> bool:  # noqa: N802
        return True

    def show_bubble(self, text, duration_ms=4500, **_kw) -> None:
        pass

    def show_alert(self, text, **_kw) -> None:
        pass

    def resolve_alert(self, alert_id) -> None:
        pass

    def request_link_anim(self, name) -> None:
        pass

    def request_link_idle(self) -> None:
        pass
