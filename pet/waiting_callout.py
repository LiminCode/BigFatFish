# -*- coding: utf-8 -*-
"""会话「等你」的口头提醒：agent 答完了 / 停下来等批准，人却没回来，就用语音通道念一句。

为什么要有：小鱼换标签、提示音响一声，都要人正看着屏幕才有用；人走开了（拿着手机、在看别的窗口），就没有
东西把他叫回来，答完的对话只能干等。这里补的就是「人不在看」的那一段。

机制（全在 GUI 线程；不读对话内容、不起线程、不碰磁盘）：

- ``sync()`` 接会话登记表的 ``sessions_changed``。阶段是「等你批准 / 等你回复」的会话各记一次等待，从第一次看见
  算起；阶段一变（回复了、去看过了、会话没了）这次等待就作废，下一次答完重新算。
- 只有存在「还没念过的等待」时才转一个 5 秒的定时器。``check()`` 里对到点的那些：先问要不要闭嘴（肥鱼隐藏 /
  系统勿扰，此时留着不丢），再问人在不在（``is_away``），人不在才念。
- 每次等待只念一次；同时到点的合成一句（「3 个对话在等你」），不排队一个个念。

念的是对话名（标题，没有就用项目文件夹名），不是回答内容。对话名会经语音通道发给合成服务（edge-tts），
所以这个功能默认关。
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Callable

from PySide6.QtCore import QObject, QTimer

from .i18n import t

log = logging.getLogger(__name__)

#: 念出来的对话名最多这么多个字符：标题再长，念到这里也够认出是哪个了
NAME_MAX = 40
#: Claude 桌面版的主窗口进程（Claude Code 自己的 claude.exe 没有可见窗口，不会成为前台）
_DESKTOP_PROCESSES = frozenset({"claude.exe"})
_host_cache: frozenset[str] | None = None


def _host_processes() -> frozenset[str]:
    """能看到 agent 对话的那几种窗口：编辑器、终端、Claude 桌面版。名单与「跳到对话」同一份。"""
    global _host_cache
    if _host_cache is None:
        from . import claude_session_jump as jump   # 惰性：用到才带进来

        _host_cache = frozenset(jump.VSCODE_PROCESSES | jump.TERMINAL_PROCESSES | _DESKTOP_PROCESSES)
    return _host_cache


def is_away(idle_limit: float, *, input_age: Callable[[], float | None] | None = None,
            foreground: Callable[[], dict | None] | None = None) -> bool:
    """人是不是「不在 agent 这边」：键鼠闲了 ``idle_limit`` 秒以上（多半拿着手机），或者前台不是能看到对话的窗口。

    锁屏 / 探测失败（``input_age`` 给 None）算「屋里没人」：返回 False，这次等待留着，人回来了再判断。
    两个探测都是几十微秒的系统调用，可以在 GUI 线程上直接问。"""
    if input_age is None:
        from .activity_log import last_input_age as input_age
    age = input_age()
    if age is None:
        return False
    if age >= idle_limit:
        return True
    if foreground is None:
        from .vision import foreground_window_info as foreground
    info = foreground() or {}
    return str(info.get("process") or "").lower() not in _host_processes()


@dataclass
class _Wait:
    phase: str
    since: float
    said: bool = False


class WaitingCallout(QObject):
    """见模块说明。五个注入点：会话清单、设置（开没开、等多久）、发声、人在不在、要不要闭嘴。"""

    TICK_MS = 5_000
    PHASES = ("waiting", "review")

    def __init__(self, *, sessions: Callable[[], list[dict]], settings: Callable[[], tuple[bool, float]],
                 speak: Callable[[str], bool], away: Callable[[float], bool],
                 muted: Callable[[], bool] = lambda: False, clock: Callable[[], float] = time.time,
                 parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._sessions = sessions
        self._settings = settings
        self._speak = speak
        self._away = away
        self._muted = muted
        self._clock = clock
        self._waits: dict[tuple[str, str], _Wait] = {}
        self._rows: dict[tuple[str, str], dict] = {}
        self._timer = QTimer(self)
        self._timer.setInterval(self.TICK_MS)
        self._timer.timeout.connect(self.check)

    def is_armed(self) -> bool:
        """定时器在不在转（= 功能开着，并且有还没念过的等待）。"""
        return bool(self._timer.isActive())

    def sync(self) -> None:
        """会话清单变了（或设置变了）：对一遍谁在等，决定定时器转不转。"""
        now = self._clock()
        rows = {}
        for row in self._sessions():
            if row.get("phase") in self.PHASES:
                rows[(str(row.get("agent") or ""), str(row.get("sessionId") or ""))] = row
        for key in [k for k, wait in self._waits.items() if k not in rows or rows[k]["phase"] != wait.phase]:
            del self._waits[key]
        for key, row in rows.items():
            if key not in self._waits:
                self._waits[key] = _Wait(str(row["phase"]), now)
        self._rows = rows
        self._arm()

    def check(self) -> None:
        """定时器的落点：到点、不用闭嘴、人又不在 → 念一句。"""
        enabled, seconds = self._settings()
        if not enabled:
            self._timer.stop()
            return
        now = self._clock()
        due = [key for key, wait in self._waits.items() if not wait.said and now - wait.since >= seconds]
        if not due or self._muted() or not self._away(seconds):
            return
        text = self._sentence(due)
        for key in due:
            self._waits[key].said = True        # 先记下再发声：通道坏了也只试这一次，不每 5 秒撞一回
        try:
            spoken = bool(self._speak(text))
        except Exception:
            log.exception("会话等你：语音播报出错")
            spoken = False
        log.info("会话等你：%d 个会话到点，%s", len(due), "已念" if spoken else "语音通道没接住")
        self._arm()

    # ------------------------------------------------------------ 内部
    def _arm(self) -> None:
        enabled, _seconds = self._settings()
        wanted = bool(enabled) and any(not wait.said for wait in self._waits.values())
        if wanted and not self._timer.isActive():
            self._timer.start()
        elif not wanted and self._timer.isActive():
            self._timer.stop()

    def _sentence(self, due: list[tuple[str, str]]) -> str:
        if len(due) > 1:
            return t("session.callout.many", n=len(due))
        row = self._rows.get(due[0], {})
        name = str(row.get("title") or row.get("project") or "").strip()[:NAME_MAX] or t("session.callout.unnamed")
        if self._waits[due[0]].phase == "waiting":
            return t("session.callout.waiting", name=name)
        return t("session.callout.review", name=name)
