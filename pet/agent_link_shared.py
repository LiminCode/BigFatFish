# -*- coding: utf-8 -*-
"""进程级共享的 Agent 联动：一个管理器，呈现落到 ``OverlayShell``。

``AppShell`` 构造时就要有联动管理器，而呈现宿主（``OverlayShell``）在 ``start()`` 里才建出来，
所以管理器拿到的 ``win`` 是 :class:`PetHostProxy`：每次都现读 ``shell._overlay_shell``，宿主还没有
（或已拆掉）时各方法静默 no-op、各状态返回「不忙」。
"""

from __future__ import annotations

import logging
import weakref

from .agent_link import AgentLinkManager

log = logging.getLogger("big-fat-fish")

# 存活共享子系统注册表（测试收口用，与 agent_link._LIVE_* 同纪律）：没走 aboutToQuit 的测试靠它停监视器。
_LIVE_SHARED_SUBSYSTEMS: "weakref.WeakSet[SharedSubsystems]" = weakref.WeakSet()


class PetHostProxy:
    """联动管理器眼里的「那只肥鱼」：转发到当前的 ``OverlayShell``。

    说话 / 动作类只在肥鱼可见时转发（隐藏时的改道由 ``hidden_bubble_redirect`` 负责）；收起提醒、清队列这类
    收尾动作不看可见性，否则隐藏期间点掉的提醒会一直挂着。
    """

    def __init__(self, shell) -> None:
        self._shell = shell
        self.cfg = shell.config

    @property
    def _host(self):
        return getattr(self._shell, "_overlay_shell", None)

    def _state(self, name: str, default):
        return getattr(self._host, name, default)

    def _call(self, name: str, *args, **kwargs) -> None:
        method = getattr(self._host, name, None)
        if callable(method):
            method(*args, **kwargs)

    def isVisible(self) -> bool:  # noqa: N802 (Qt 命名)
        host = self._host
        return host is not None and bool(host.isVisible())

    # ---- 说话 / 动作：可见才转发 ----
    def show_bubble(self, text: str, duration_ms: int = 4500, **kwargs) -> None:
        if self.isVisible():
            self._call("show_bubble", text, duration_ms=duration_ms, **kwargs)

    def show_alert(self, text: str, **kwargs) -> None:
        """交互式提醒（审批 / 提问 / Watchdog）入队；参数见 ``window_alerts.show_alert``。"""
        if self.isVisible():
            self._call("show_alert", text, **kwargs)

    def request_link_anim(self, name: str) -> None:
        if self.isVisible():
            self._call("request_link_anim", name)

    def request_link_idle(self) -> None:
        if self.isVisible():
            self._call("request_link_idle")

    # ---- 收尾 / 登记：隐藏时也要生效 ----
    def resolve_alert(self, alert_id: str) -> None:
        if alert_id:
            self._call("resolve_alert", alert_id)

    def clear_alerts(self) -> None:
        self._call("clear_alerts")

    def hide_bubble(self) -> None:
        self._call("hide_bubble")

    def mark_activity(self) -> None:
        self._call("mark_activity")

    def clear_pending_link_anim(self) -> None:
        self._call("clear_pending_link_anim")

    def set_link_next_provider(self, provider) -> None:
        self._call("set_link_next_provider", provider)

    def hold_bubble(self, seconds: float) -> None:
        self._call("hold_bubble", seconds)

    # ---- 状态 ----
    @property
    def cats(self) -> dict:
        return self._state("cats", None) or {}

    @property
    def hidden_bubble_redirect(self):
        """隐藏期的气泡改道面（``window_alerts.redirect_hidden_bubble`` 读它）。"""
        return self._state("hidden_bubble_redirect", None)

    @property
    def _bubble_suppressed(self) -> bool:
        return bool(self._state("_bubble_suppressed", False))

    @property
    def _sticky_bubble_active(self) -> bool:
        return bool(self._state("_sticky_bubble_active", False))

    @property
    def _alert_current(self):
        return self._state("_alert_current", None)

    @property
    def _alert_queue(self) -> bool:
        return bool(self._state("_alert_queue", None))

    @property
    def _bubble_busy_until(self) -> float:
        return self._state("_bubble_busy_until", 0.0)


class SharedAgentLinkManager(AgentLinkManager):
    """进程级的 ``AgentLinkManager``：肥鱼隐藏、换角色都不停监视器，只有 ``stop_all()`` 真正收口。"""

    def __init__(self, proxy: PetHostProxy, config, **kw) -> None:
        super().__init__(proxy, config, **kw)
        self._stopped = False

    @property
    def presentation(self):
        """Compatibility facade for callers of the pre-split presentation API."""
        return self

    def show_link_bubble(self, text: str, *, important: bool = False, duration_ms: int = 4500) -> None:
        """Expose presentation's historical bubble entry point."""
        self._show_link_bubble(text, important=important, duration_ms=duration_ms)

    def pause(self) -> None:
        pass

    def resume(self) -> None:
        pass

    def shutdown(self) -> None:
        # 不停监视器，但基类的「过继给 QApplication」必须继承：parent 为 None 时 C++ 对象归 Python 持有，
        # wrapper 成环后由循环 GC 跨线程析构，会腐化 Qt 事件队列（见 AgentLinkManager 注释）。
        AgentLinkManager._adopt_to_app_for_gc(self)

    def stop_all(self) -> None:
        """进程级收口：幂等，只真正关停监视器一次。"""
        if self._stopped:
            return
        self._stopped = True
        try:
            super().shutdown()
        except Exception:
            log.exception("关闭共享 Agent 管理器失败")


class SharedSubsystems:
    """``AppShell`` 持有的联动管理器与它的宿主代理。"""

    def __init__(self, shell) -> None:
        self.proxy = PetHostProxy(shell)
        self.agent_link = SharedAgentLinkManager(self.proxy, shell.config)
        _LIVE_SHARED_SUBSYSTEMS.add(self)

    def stop_all(self) -> None:
        """进程级收口（``AppShell._on_about_to_quit``）；幂等。"""
        self.agent_link.stop_all()

    @classmethod
    def _shutdown_live_for_tests(cls) -> None:
        """收口未由测试显式 stop 的共享子系统（对齐 agent_link 同族防线）。"""
        for subs in tuple(_LIVE_SHARED_SUBSYSTEMS):
            try:
                subs.stop_all()
            except Exception:
                log.debug("测试收口共享子系统失败", exc_info=True)
