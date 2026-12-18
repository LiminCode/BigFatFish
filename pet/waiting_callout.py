# -*- coding: utf-8 -*-
"""会话「等你」的两种拉回：人走开了就念一句；人刚给别的对话发了指令，就把等得最久的那个推到面前。

为什么要有：小鱼换标签、提示音响一声，都要人正看着屏幕才有用；人走开了（拿着手机、在看别的窗口），就没有
东西把他叫回来，答完的对话只能干等。另一头，人刚发出一条指令、正要等的那几秒，是最容易滑走的时刻——
这时候如果已经有别的对话在等，直接告诉他下一个是谁。

机制（全在 GUI 线程；不读对话内容、不起线程、不碰磁盘）：

- ``sync()`` 接会话登记表的 ``sessions_changed``。阶段是「等你批准 / 等你回复」的会话各记一次等待，从第一次看见
  算起；阶段一变（回复了、会话没了）这次等待就作废，下一次答完重新算。清单里带 ``quiet`` 的等待（按对话记录恢复出来的、
  用户去看过的）**不念**，但照样是「下一个」的候选；恢复出来的从清单给的时刻算起，所以它排在等得最久的位置上。
- **念一句**：只有存在「还没念过的等待」时才转一个 5 秒的定时器。``check()`` 里对到点的那些：先问要不要闭嘴
  （肥鱼隐藏 / 系统勿扰，此时留着不丢），再问人在不在（``is_away``），人不在才念。每次等待只念一次；
  同时到点的合成一句（「3 个对话在等你」）。
- **下一个**：``sync()`` 里看到某个会话从「休息 / 等你回复」变成「工作中」（= 人刚给它发了指令），而别的会话
  还在等，就把等得最久、还没提过的那个交给 ``nudge``（壳：冒一个能点的气泡，那句话备好了就同时念出来）。
  每次等待只提一次；批准一次工具调用不算发指令。
- **预先合成**：一次等待开始时就把它那句话交给 ``prepare``（语音通道合成进缓存、不出声）。现合成一句要一秒多，
  「下一个」要的是立即出声；备好之后念一句那条路也是即时的。

念的是对话名（标题，没有就用项目文件夹名），不是回答内容。对话名会经语音通道发给合成服务，所以两个功能都默认关。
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
#: 语音通道一直不接（没装合成依赖之类）时，一次等待最多问这么多回就不再问
PREPARE_TRIES = 6
#: 这几个阶段变成「工作中」算人刚发了指令；「等你批准 → 工作中」是批准了一次工具调用，不算
_PROMPTED_FROM = (None, "review", "resting")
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


def display_name(row: dict) -> str:
    """一个会话念出来 / 写在气泡上的名字：标题，没有就用项目文件夹名，都没有就说「有个对话」。"""
    return str(row.get("title") or row.get("project") or "").strip()[:NAME_MAX] or t("session.callout.unnamed")


def waited_text(name: str, waited: float) -> str:
    """「下一个」气泡上的那句话：下一个是谁、等了多久。按对话记录恢复出来的等待可以是几天前的，所以分钟之上还有小时和天。"""
    seconds = max(0.0, float(waited))
    if seconds < 60:
        return t("session.next.just_now", name=name)
    if seconds < 2 * 3600:
        return t("session.next.waited", name=name, n=int(seconds // 60))
    if seconds < 2 * 86400:
        return t("session.next.waited_hours", name=name, n=int(seconds // 3600))
    return t("session.next.waited_days", name=name, n=int(seconds // 86400))


@dataclass
class _Wait:
    phase: str
    since: float
    said: bool = False          # 念过了（念一句，或者「下一个」出了声）
    quiet: bool = False         # 不用念的：按对话记录恢复出来的（不是刚答完）、用户去看过的。照样是「下一个」的候选
    nudged: bool = False        # 作为「下一个」提过了
    prepared: str = ""          # 已经交给语音通道备好的那句话
    prepare_tries: int = 0


def _no() -> bool:
    return False


class WaitingCallout(QObject):
    """见模块说明。注入点：会话清单、设置（开没开、等多久）、发声、人在不在、要不要闭嘴；
    可选的三个：``prepare``（预先合成一句）、``nudge``（把下一个推到面前，返回有没有出声）、``nudge_enabled``。"""

    TICK_MS = 5_000
    PHASES = ("waiting", "review")

    def __init__(self, *, sessions: Callable[[], list[dict]], settings: Callable[[], tuple[bool, float]],
                 speak: Callable[[str], bool], away: Callable[[float], bool],
                 muted: Callable[[], bool] = _no, clock: Callable[[], float] = time.time,
                 prepare: Callable[[str], bool] | None = None,
                 nudge: Callable[[dict, float, str], bool] | None = None,
                 nudge_enabled: Callable[[], bool] = _no,
                 parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._sessions = sessions
        self._settings = settings
        self._speak = speak
        self._away = away
        self._muted = muted
        self._clock = clock
        self._prepare = prepare
        self._nudge = nudge
        self._nudge_enabled = nudge_enabled
        self._waits: dict[tuple[str, str], _Wait] = {}
        self._rows: dict[tuple[str, str], dict] = {}
        self._phases: dict[tuple[str, str], str] = {}
        self._primed = False        # 第一次 sync 只记下现状：肥鱼启动时本来就在干活的会话不是「刚发了指令」
        self._timer = QTimer(self)
        self._timer.setInterval(self.TICK_MS)
        self._timer.timeout.connect(self.check)

    def is_armed(self) -> bool:
        """定时器在不在转（= 还有没念过的等待，或者还有没备好的句子）。"""
        return bool(self._timer.isActive())

    def sync(self) -> None:
        """会话清单变了（或设置变了）：对一遍谁在等、谁刚被发了指令，决定定时器转不转。"""
        now = self._clock()
        phases, rows, adopted = {}, {}, set()
        for row in self._sessions():
            key = (str(row.get("agent") or ""), str(row.get("sessionId") or ""))
            phases[key] = str(row.get("phase") or "")
            if phases[key] in self.PHASES:
                rows[key] = row
            if row.get("adopted"):
                adopted.add(key)
        # 认领来的会话第一次出现就在干活，不是人刚发了指令：肥鱼启动后开着的对话是一批批认领进来的
        prompted = [key for key, phase in phases.items()
                    if phase == "working" and self._phases.get(key) in _PROMPTED_FROM
                    and not (key in adopted and key not in self._phases)] if self._primed else []
        for key in [k for k, wait in self._waits.items() if k not in rows or rows[k]["phase"] != wait.phase]:
            del self._waits[key]
        for key, row in rows.items():
            quiet = bool(row.get("quiet"))
            if key not in self._waits:
                # 安静的等待从清单给的时刻算起（恢复出来的：最后那条记录的时刻），别的从第一次看见算起
                since = now
                if quiet:
                    try:
                        since = float(row.get("since") or now)
                    except (TypeError, ValueError):
                        since = now
                self._waits[key] = _Wait(str(row["phase"]), since, quiet=quiet)
            elif quiet:
                self._waits[key].quiet = True       # 等到一半用户去看了一眼
        self._rows, self._phases, self._primed = rows, phases, True
        self._prepare_pending()
        if prompted:
            self._nudge_next(now)
        self._arm()

    def check(self) -> None:
        """定时器的落点：补备还没备好的句子；到点、不用闭嘴、人又不在 → 念一句。"""
        enabled, seconds = self._settings()
        self._prepare_pending()
        if not enabled:
            self._arm()
            return
        now = self._clock()
        due = [key for key, wait in self._waits.items() if not wait.said and not wait.quiet and now - wait.since >= seconds]
        if not due or self._muted() or not self._away(seconds):
            self._arm()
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
        wanted = ((bool(enabled) and any(not wait.said and not wait.quiet for wait in self._waits.values()))
                  or self._needs_prepare())
        if wanted and not self._timer.isActive():
            self._timer.start()
        elif not wanted and self._timer.isActive():
            self._timer.stop()

    def _preparing(self) -> bool:
        return self._prepare is not None and (bool(self._settings()[0]) or bool(self._nudge_enabled()))

    def _unprepared(self) -> list[tuple[tuple[str, str], _Wait, str]]:
        out = []
        for key, wait in self._waits.items():
            sentence = self._sentence([key])
            if wait.prepared != sentence and wait.prepare_tries < PREPARE_TRIES:
                out.append((key, wait, sentence))
        return out

    def _needs_prepare(self) -> bool:
        return self._preparing() and bool(self._unprepared())

    def _prepare_pending(self) -> None:
        """把还没备好的句子交给语音通道（一次只合成一句：通道忙时它不接，下一次检查再问）。"""
        if not self._preparing():
            return
        for _key, wait, sentence in self._unprepared():
            wait.prepare_tries += 1
            try:
                accepted = bool(self._prepare(sentence))
            except Exception:
                log.exception("会话等你：预先合成出错")
                accepted = False
            if not accepted:
                break               # 通道在忙：后面的也接不了，下一次检查再从这里问起
            wait.prepared, wait.prepare_tries = sentence, 0

    def _nudge_next(self, now: float) -> None:
        """人刚给某个对话发了指令：别的对话里等得最久、还没提过的那个，推到他面前。"""
        if self._nudge is None or not self._nudge_enabled():
            return
        waiting = sorted((wait.since, key) for key, wait in self._waits.items() if not wait.nudged)
        if not waiting:
            return
        since, key = waiting[0]
        wait = self._waits[key]
        wait.nudged = True
        # 已经念过的不再念第二遍：只出气泡
        sentence = "" if wait.said else self._sentence([key])
        try:
            spoken = bool(self._nudge(self._rows[key], max(0.0, now - since), sentence))
        except Exception:
            log.exception("会话等你：提示下一个出错")
            spoken = False
        if spoken:
            wait.said = True
        log.info("会话等你：提示下一个 session=%s 等了 %d 秒%s", key[1][:8], now - since, "，已念" if spoken else "")

    def _sentence(self, due: list[tuple[str, str]]) -> str:
        if len(due) > 1:
            return t("session.callout.many", n=len(due))
        name = display_name(self._rows.get(due[0], {}))
        if self._waits[due[0]].phase == "waiting":
            return t("session.callout.waiting", name=name)
        return t("session.callout.review", name=name)
