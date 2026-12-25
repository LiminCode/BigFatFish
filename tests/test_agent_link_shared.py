# -*- coding: utf-8 -*-
"""进程级共享联动（``pet/agent_link_shared.py``）：呈现落到当前的 ``OverlayShell``。"""
from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

import tests.test_overlay_window_capabilities as cap
from pet.agent_link_shared import PetHostProxy, SharedSubsystems
from pet.config import Config
from pet.overlay_shell import OverlayShell
from tests.link_host import LinkHost

app = QApplication.instance() or QApplication([])


class _AppShell:
    def __init__(self, config, overlay_shell=None) -> None:
        self.config = config
        self._overlay_shell = overlay_shell


class _Host:
    """记录每个转发调用的宿主替身。"""

    def __init__(self, visible: bool = True) -> None:
        self.visible = visible
        self.calls: list[tuple] = []

    def isVisible(self) -> bool:  # noqa: N802
        return self.visible

    def __getattr__(self, name):
        if name.startswith("_") or name in {"cats", "hidden_bubble_redirect"}:
            raise AttributeError(name)
        return lambda *args, **kwargs: self.calls.append((name, args, kwargs))


def _real_shell(tmp_path):
    config = cap.CapConfig(tmp_path)
    screen = cap.FakeScreen((0, 0, 1920, 1080), (0, 0, 1920, 1040))
    shell = OverlayShell(app, cap.CapInstance(config), screen=screen,
                         sprite_factory=lambda lib, pos, scale: cap.CapSprite(lib, pos, scale))
    return shell, config


def test_a_bubble_reaches_the_real_overlay_shell(tmp_path):
    shell, config = _real_shell(tmp_path)
    proxy = PetHostProxy(_AppShell(config, shell))
    try:
        shell.overlay.show()
        assert proxy.isVisible() is True
        proxy.show_bubble("主人在忙什么呀", duration_ms=1200)
        assert shell._speech_bubble.isVisible()
        assert proxy.bubble_busy_until > 0.0
        assert set(proxy.cats) == set(shell.cats)
    finally:
        shell.overlay.close()
        shell._delete_runtime_marker()


def test_hidden_bubbles_go_to_the_islands_redirect(tmp_path):
    shell, config = _real_shell(tmp_path)
    proxy = PetHostProxy(_AppShell(config, shell))
    redirected = []
    try:
        shell.overlay.show()
        assert proxy.hidden_bubble_redirect is None
        shell.overlay.hide()
        assert proxy.hidden_bubble_redirect is None      # 没有岛：维持丢弃
        shell._instance.shell = type("_S", (), {
            "_island_feedback_bubble": staticmethod(lambda *a, **k: redirected.append(a) or True)})()
        proxy.hidden_bubble_redirect("改道", "", 1000)
        assert redirected == [("改道", "", 1000)]
    finally:
        shell._delete_runtime_marker()


def test_a_hidden_host_gets_no_speech_but_still_gets_the_clean_up():
    host = _Host(visible=False)
    proxy = PetHostProxy(_AppShell(None, host))
    proxy.show_bubble("x")
    proxy.show_alert("x", alert_id="a")
    proxy.request_link_anim("写代码")
    proxy.request_link_idle()
    assert host.calls == []
    proxy.resolve_alert("a")
    proxy.resolve_alert("")                               # 空 id 不转发
    assert [name for name, _a, _k in host.calls] == ["resolve_alert"]


def test_the_fake_host_of_the_link_tests_has_nothing_the_real_one_lacks():
    missing = [name for name in vars(LinkHost) if not name.startswith("__") and not hasattr(PetHostProxy, name)]
    assert missing == []


def test_an_alert_keeps_its_buttons_and_id():
    host = _Host()
    buttons = [("同意", lambda: None)]
    PetHostProxy(_AppShell(None, host)).show_alert("审批", buttons=buttons, sticky=True, alert_id="r1")
    assert host.calls == [("show_alert", ("审批",), {"buttons": buttons, "sticky": True, "alert_id": "r1"})]


def test_before_the_overlay_exists_everything_is_a_quiet_no_op():
    proxy = PetHostProxy(_AppShell(None))
    assert proxy.isVisible() is False
    assert proxy.cats == {} and proxy.hidden_bubble_redirect is None
    assert proxy.sticky_bubble_active is False
    assert proxy.alert_open is False
    proxy.show_bubble("x")
    proxy.set_link_next_provider(lambda: None)


def test_the_host_is_read_live():
    shell = _AppShell(None)
    proxy = PetHostProxy(shell)
    shell._overlay_shell = _Host()
    proxy.request_link_anim("写代码")
    assert shell._overlay_shell.calls == [("request_link_anim", ("写代码",), {})]


def test_hiding_does_not_stop_the_shared_manager_and_stop_all_is_idempotent(tmp_path, monkeypatch):
    from pet.agent_link import AgentLinkManager

    stopped = []
    monkeypatch.setattr(AgentLinkManager, "shutdown", lambda self: stopped.append(self))
    shared = SharedSubsystems(_AppShell(Config(base=tmp_path)))
    shared.agent_link.shutdown()
    assert stopped == []
    shared.stop_all()
    shared.stop_all()
    assert stopped == [shared.agent_link]
