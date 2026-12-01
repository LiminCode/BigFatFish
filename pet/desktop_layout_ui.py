# -*- coding: utf-8 -*-
"""桌面布局的界面一侧：右键菜单和配置全景磁贴上的三个动作、写配置、气泡里说什么（服务在 ``desktop_layout_service``）。

- 「保存当前布局」：服务在后台起草，回到界面线程由这里写进配置（``Config.set`` + 存盘，走应用的那条改配置链，配置全景跟着重画），
  再冒一句「存了 N 条规则」并打开配置全景的「桌面布局」那一组——规则要你看一眼、改一改；
- 「立即恢复」：挪完冒一句「挪了 3 个，2 个没开」；
- 设置：配置全景翻到「桌面布局」那一组（规则表、桌面名字、启动后恢复都在那里改，ADR 0014：一项设置只有一个编辑入口）。

这台 Windows 挪不了窗口时冒一次「这个 Windows 版本还不支持挪窗口」（服务只发一次）。
"""
from __future__ import annotations

import logging
from typing import Callable

from . import desktop_layout as dl
from .i18n import t

log = logging.getLogger(__name__)
SETTINGS_GROUP = "desktop_layout"


def report_text(report) -> str:
    """立即恢复 / 启动后恢复之后的那句话。"""
    if report.state == "skipped":
        return t("desktop_layout.bubble.unsupported")
    parts = [t(f"desktop_layout.bubble.{key}", n=value) for key, value in (
        ("moved", report.moved), ("pinned", report.pinned), ("placed", report.placed), ("launched", len(report.launched)))
        if value]
    names = t("desktop_layout.bubble.name_sep").join
    if report.missing:
        parts.append(t("desktop_layout.bubble.missing", n=len(report.missing), names=names(report.missing[:3])))
    if report.failed:
        parts.append(t("desktop_layout.bubble.failed", n=len(report.failed), names=names(report.failed[:3])))
    if report.unknown:
        parts.append(t("desktop_layout.bubble.unknown", names=names(report.unknown[:3])))
    detail = t("desktop_layout.bubble.sep").join(parts) if parts else t("desktop_layout.bubble.nothing")
    return t("desktop_layout.bubble.restored", detail=detail)


class DesktopLayoutController:
    """壳上挂着的那一个（``AppShell.desktop_layout``）。``bubble(文字, 毫秒)`` 冒气泡，``open_settings()`` 开配置全景那一组，
    ``changed()`` 配置写完之后跑应用的改配置链（配置全景重画）。"""

    def __init__(self, config, service, *, bubble: Callable[[str, int], object], open_settings: Callable[[], object],
                 changed: Callable[[], object] | None = None) -> None:
        self._config = config
        self.service = service
        self._bubble = bubble
        self._open_settings = open_settings
        self._changed = changed
        service.saved.connect(self._on_saved)
        service.finished.connect(self._on_finished)
        service.unsupported.connect(lambda _reason: self._say(t("desktop_layout.bubble.unsupported"), 8000))

    # ---------------------------------------------------------- 动作（菜单 / 磁贴）
    def save(self, update: bool = True) -> str:
        state = self.service.save_now(update=update)
        if state == "busy":
            self._say(t("desktop_layout.bubble.busy"), 3000)
        return state

    def restore(self) -> str:
        state = self.service.restore_now()
        if state == "busy":
            self._say(t("desktop_layout.bubble.busy"), 3000)
        elif state == "empty":
            self._say(t("desktop_layout.bubble.no_rules"), 6000)
        return state

    def open_settings(self) -> None:
        self._open_settings()

    # ---------------------------------------------------------- 结果（界面线程）
    def _say(self, text: str, ms: int) -> None:
        try:
            self._bubble(text, ms)
        except Exception:  # noqa: BLE001 - 冒不出气泡不能挡住别的
            log.info("桌面布局：气泡没冒出来", exc_info=True)

    def _on_saved(self, saved, update: bool) -> None:
        if saved is None:
            self._say(t("desktop_layout.bubble.save_failed"), 6000)
            return
        self._config.set(dl.CONFIG_KEY, saved.settings)
        self._config.save()
        if self._changed is not None:
            try:
                self._changed()
            except Exception:  # noqa: BLE001
                log.info("桌面布局：存完之后的改配置链没跑通", exc_info=True)
        key = "desktop_layout.bubble.saved" if update else "desktop_layout.bubble.added"
        self._say(t(key, rules=len(saved.settings["rules"]), added=saved.added, updated=saved.updated), 6000)
        if update:
            self._open_settings()

    def _on_finished(self, report, manual: bool) -> None:
        if manual or report.moved or report.pinned or report.failed or report.launched:
            self._say(report_text(report), 8000 if report.missing or report.failed else 5000)


def save_action(controller_of: Callable[[], DesktopLayoutController | None]) -> Callable[[object], dict]:
    """配置全景上的「保存当前布局」/「从当前窗口添加」：``POST /api/actions/save_desktop_layout {update}``，界面线程上跑。
    回 ``started`` / ``busy``；结果写进配置后全景跟着重画。没接这个功能（不是 Windows）503 ``unavailable``。"""
    from .panorama.actions import ActionError

    def run(body) -> dict:
        controller = controller_of()
        if controller is None:
            raise ActionError(503, "unavailable")
        update = body.get("update", True) if isinstance(body, dict) else True
        if not isinstance(update, bool):
            raise ActionError(400, "bad_request")
        return {"state": controller.save(update)}
    return run


def restore_action(controller_of: Callable[[], DesktopLayoutController | None]) -> Callable[[object], dict]:
    """配置全景上的「立即恢复」：``started`` / ``busy`` / ``empty``（还没有规则）。挪完冒气泡、运行记录多一行。"""
    from .panorama.actions import ActionError

    def run(_body) -> dict:
        controller = controller_of()
        if controller is None:
            raise ActionError(503, "unavailable")
        return {"state": controller.restore()}
    return run
