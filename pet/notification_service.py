# -*- coding: utf-8 -*-
"""通知中心的轮询与状态（Qt 侧；读、合并、跳转本身见 ``notification_center.py``）。

隔 ``poll_seconds`` 秒在 daemon 线程里读一次通知中心，结果经信号排队回到本对象所在的 GUI
线程，在那里合并、算「哪些是刚到的」，发 ``arrived``（给自家弹窗用）。跳转也在工作线程里
跑（有深链接就直接打开；没有才打开通知中心、UIA 找、激活，最多等两秒），结果走 ``activation_done``。

「刚到的」= 这一轮新出现的；开始读之后读成的第一轮是积压，不弹。读取出错的那一轮作废：名单不动，也不算第一轮。
"""

from __future__ import annotations

import logging
import threading
from typing import Callable

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtWidgets import QApplication

from . import notification_center as nc

log = logging.getLogger(__name__)


def _spawn_thread(target: Callable[[], None]) -> None:
    threading.Thread(target=target, daemon=True, name="pet-notifications").start()


class NotificationService(QObject):
    """``arrived(list[Notice])``（这一轮刚到的，旧到新）/ ``activation_done(Notice, str)``。"""

    arrived = Signal(object)
    activation_done = Signal(object, str)
    _done = Signal(int, object, object)          # worker → GUI：(轮次, notices, logos)
    _activated = Signal(object, str)             # worker → GUI

    def __init__(self, config, *, read: Callable | None = None, activate: Callable | None = None,
                 spawn: Callable | None = None, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._config = config
        self._read = read or nc.read_toasts
        self._activate = activate or nc.activate
        self._spawn = spawn or _spawn_thread
        self._generation = 0
        self._busy = False
        self._notices: list[nc.Notice] = []
        self._logos: dict[str, bytes] = {}        # 空字节 = 问过了、这个应用没有图标
        self._baselined = False                   # 第一轮读完之前，读到的都算积压（不发 arrived）
        self._timer = QTimer(self)
        self._timer.timeout.connect(self.poll)
        self._done.connect(self._on_done)
        self._activated.connect(self.activation_done)
        app = QApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self.stop)

    # ---------------------------------------------------------------- 状态
    def settings(self) -> dict:
        return nc.normalize(self._config.get(nc.CONFIG_KEY))

    @property
    def enabled(self) -> bool:
        return bool(self.settings()["enabled"]) and nc.available()

    @property
    def busy(self) -> bool:
        return self._busy

    @property
    def notices(self) -> list[nc.Notice]:
        return list(self._notices)

    @property
    def logos(self) -> dict[str, bytes]:
        return dict(self._logos)

    def notice(self, uid) -> nc.Notice | None:
        for item in self._notices:
            if item.uid == uid:
                return item
        return None

    # ---------------------------------------------------------------- 起停
    def start(self) -> None:
        """按配置开始轮询；第一次等满一个间隔再读，不和启动抢时间。"""
        self.apply_settings(read_now=False)

    def apply_settings(self, *, read_now: bool = True) -> None:
        """配置变了（开关 / 间隔 / 应用名）：重排定时器；关掉时停表、清空名单。"""
        settings = self.settings()
        if not settings["enabled"] or not nc.available():
            self.stop()
            self._notices = []
            return
        interval = int(settings["poll_seconds"]) * 1000
        if not self._timer.isActive() or self._timer.interval() != interval:
            self._timer.start(interval)
            if read_now:
                self.poll()

    def stop(self) -> None:
        self._timer.stop()
        self._generation += 1
        self._busy = False
        self._baselined = False

    # ---------------------------------------------------------------- 读
    def poll(self) -> bool:
        """读一轮；上一轮还没回来就跳过。返回是否真的发起了。"""
        if self._busy or not self._timer.isActive():
            return False
        self._generation += 1
        generation, read = self._generation, self._read
        fragments = tuple(self.settings()["apps"])
        known_logos, known = set(self._logos), tuple(self._notices)
        self._busy = True

        def run() -> None:
            try:
                notices, logos = read(fragments, want_logos=(), known=known)
                missing = {n.app_id for n in notices if n.app_id not in known_logos}
                if missing:
                    _again, logos = read(fragments, want_logos=missing, known=known)
            except Exception:  # noqa: BLE001 - 线程不许带病退出
                log.debug("通知中心：这一轮读取出错", exc_info=True)
                notices, logos = None, {}
            try:
                self._done.emit(generation, notices, logos)
            except RuntimeError:
                pass  # 应用正在退出

        try:
            self._spawn(run)
        except Exception:  # noqa: BLE001
            log.exception("通知中心：启动后台线程失败")
            self._busy = False
            return False
        return True

    def _on_done(self, generation: int, notices, logos) -> None:
        if generation != self._generation:
            return  # 已停止 / 配置重排后的旧结果
        self._busy = False
        self._logos.update(logos)
        if notices is None:
            return
        self._notices, new_uids = nc.merge(self._notices, notices, keep=self.settings()["keep"])
        backlog, self._baselined = not self._baselined, True
        if new_uids and not backlog:
            self.arrived.emit([n for n in reversed(self._notices) if n.uid in set(new_uids)])

    # ---------------------------------------------------------------- 用户动作
    def activate(self, target) -> bool:
        """跳到这条对应的消息（工作线程里跑；结果走 ``activation_done``）。

        ``target`` 是 uid 或 ``Notice`` 本体。名单只留最近 ``keep`` 条，自家弹窗的卡片却可以一直留着
        （``toast.seconds`` = 0），卡片点了时那条可能早被挤出名单：卡片手里有本体，直接带本体来就照样跳。
        只给 uid 而名单里没有的返回 False 并记一行日志（以前是静默丢掉，用户看到的就是「点了没反应」）。
        """
        notice = target if isinstance(target, nc.Notice) else self.notice(target)
        if notice is None:
            log.info("通知跳转：名单里已经没有这条（uid=%s），不跳", target)
            return False
        activate = self._activate

        def run() -> None:
            try:
                result = activate(notice)
            except Exception:  # noqa: BLE001
                log.debug("通知中心：跳转出错", exc_info=True)
                result = "failed"
            try:
                self._activated.emit(notice, result)
            except RuntimeError:
                pass

        self._spawn(run)
        return True
