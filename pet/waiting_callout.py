# -*- coding: utf-8 -*-
"""会话「等你」的两种拉回：一个对话停下来就念一句；人刚给别的对话发了指令，就把等得最久的那个推到面前。

为什么要有：小鱼换标签、提示音响一声，都说不清是哪个对话；人在别的窗口、在跟另一个对话说话，或者拿着手机，
答完的对话只能干等。另一头，人刚发出一条指令、正要等的那几秒，是最容易滑走的时刻——
这时候如果已经有别的对话在等，直接告诉他下一个是谁。

机制（全在 GUI 线程；不读对话内容、不起线程、不碰磁盘）：

- ``sync()`` 接会话登记表的 ``sessions_changed``。阶段是「等你批准 / 等你回复」的会话各记一次等待，从第一次看见
  算起；阶段一变（回复了、会话没了）这次等待就作废，下一次答完重新算。清单里带 ``quiet`` 的等待（按对话记录恢复出来的、
  用户去看过的）**不念**，但照样是「下一个」的候选；恢复出来的从清单给的时刻算起，所以它排在等得最久的位置上。
- **念一句**：一次等待开始 ``GRACE`` 秒后到点（留这几秒：同时答完的合成一句「3 个对话在等你」，那句话也来得及备好）。
  到点只问要不要闭嘴（``muted``：肥鱼隐藏 / 系统勿扰 / 全屏 / 锁屏），要就留着不丢，每 ``RECHECK`` 秒再看一眼。
  **不看人在哪个窗口**：2026-12-27 之前前台是编辑器 / 终端 / Claude 时要等键鼠闲满 30 秒才念，而同时开几个对话的人
  几乎总在这些窗口里：一周里 218 次答完，103 次在 5 秒内念出来（没念的有一部分是人先回了），用户以为语音坏了。每次等待只念一次。
- **定时器是单发的**，定在下一件事到点的那一刻（下一个等待到点 / 隔一会儿再看还要不要闭嘴 / 通道忙时再问预先合成）；
  没有要念、要备的就不转。2026-12-20 之前是「等满设置的秒数 + 5 秒一跳」，实测每次答完 35 秒才念。
- **下一个**：``sync()`` 里看到某个会话从「休息 / 等你回复」变成「工作中」（= 人刚给它发了指令），而别的会话
  还在等，就把等得最久、还没提过的那个交给 ``nudge``（壳：冒一个能点的气泡，那句话备好了就同时念出来）。
  每次等待只提一次；批准一次工具调用不算发指令。答完时念过的照样出声（那是「刚刚完成」，这是「下一个」，两件事），
  只有还不满 ``JUST_NOW`` 秒的不把同一句再念一遍，只出气泡。
- **措辞跟着事实走**：等了不到 ``JUST_NOW`` 秒的说「刚刚完成」，不论是哪条路念出来的；更久的，「下一个」说
  「下一个：某某，之前就完成了」，念一句说「之前就完成了，还在等」。2026-12-25 之前两条路念同一句「某某，等你回复」，
  回完一个马上听到它，会以为那个是刚完成的。起点不知道的（认领进来时就停着等批准）按「之前」说，不编时长。
- **预先合成**：一次等待开始时就把它那句话交给 ``prepare``（语音通道合成进缓存、不出声）。现合成一句要一秒多，
  「下一个」要的是立即出声；备好之后念一句那条路也是即时的。跨过 ``JUST_NOW`` 之前 ``PREPARE_LEAD`` 秒，
  再备「下一个」要念的那句（只在它还可能被提到时：合成可能要付费）。

念的是对话名（标题，没有就用项目文件夹名），不是回答内容。对话名会经语音通道发给合成服务，所以两个功能都默认关。
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Callable

from PySide6.QtCore import QObject, QTimer

from .i18n import t

log = logging.getLogger(__name__)

#: 念出来的对话名最多这么多个字符：标题再长，念到这里也够认出是哪个了
NAME_MAX = 40
#: 答完到念的最短间隔（秒）：同时答完的几个合成一句；预先合成一句约 1–2 秒，这几秒里正好备好
GRACE = 3.0
#: 到点了但这会儿不该念（勿扰、锁屏、肥鱼隐藏）：隔这么久再看一眼
RECHECK = 2.0
#: 停下来不到这么久才能说「刚刚」；气泡和语音共用这一条线
JUST_NOW = 60.0
#: 跨过那条线之前这么久，把「之前就完成了」那句先备好（合成一句一两秒，通道忙还要再问几回）
PREPARE_LEAD = 10.0
#: 语音通道忙、没接预先合成：隔这么久再问
PREPARE_RETRY = 2.0
#: 语音通道一直不接（没装合成依赖之类）时，一次等待最多问这么多回就不再问
PREPARE_TRIES = 6
#: 这几个阶段变成「工作中」算人刚发了指令；「等你批准 → 工作中」是批准了一次工具调用，不算
_PROMPTED_FROM = (None, "review", "resting")


def display_name(row: dict) -> str:
    """一个会话念出来 / 写在气泡上的名字：标题，没有就用项目文件夹名，都没有就说「有个对话」。"""
    return str(row.get("title") or row.get("project") or "").strip()[:NAME_MAX] or t("session.callout.unnamed")


def waited_text(name: str, waited: float | None, phase: str = "review") -> str:
    """「下一个」气泡上的那句话：下一个是谁、等了多久。按对话记录恢复出来的等待可以是几天前的，所以分钟之上还有小时和天。
    ``waited`` 为 None = 不知道从什么时候等起：不报时长，和念的那句一样。"""
    if waited is None:
        return _next_sentence(name, phase)
    seconds = max(0.0, float(waited))
    if seconds < JUST_NOW:
        return t("session.next.just_stopped" if phase == "waiting" else "session.next.just_now", name=name)
    if seconds < 2 * 3600:
        return t("session.next.waited", name=name, n=int(seconds // 60))
    if seconds < 2 * 86400:
        return t("session.next.waited_hours", name=name, n=int(seconds // 3600))
    return t("session.next.waited_days", name=name, n=int(seconds // 86400))


def _next_sentence(name: str, phase: str) -> str:
    """「下一个」念的那句：它早就停下来了，一直在等。"""
    return t("session.next.waiting" if phase == "waiting" else "session.next.review", name=name)


@dataclass
class _Wait:
    phase: str
    since: float
    known: bool = True          # since 是真的停下来的时刻；False = 只是第一次看见它的时刻，之前等了多久不知道
    said: bool = False          # 念过了（念一句，或者「下一个」出了声）：不再「念一句」
    quiet: bool = False         # 不用念的：按对话记录恢复出来的（不是刚答完）、用户去看过的。照样是「下一个」的候选
    nudged: bool = False        # 作为「下一个」提过了
    prepared: set[str] = field(default_factory=set)     # 已经交给语音通道备好的那几句话
    asked: str = ""             # 最近一次请语音通道备的那句，和为它问过几回
    prepare_tries: int = 0

    def waited(self, now: float) -> float | None:
        """等了多少秒；起点不知道 → None。"""
        return max(0.0, now - self.since) if self.known else None

    def just_now(self, now: float) -> bool:
        """能不能说「刚刚」。"""
        waited = self.waited(now)
        return waited is not None and waited < JUST_NOW


def _no() -> bool:
    return False


class WaitingCallout(QObject):
    """见模块说明。注入点：会话清单、开没开、发声、要不要闭嘴；
    可选的三个：``prepare``（预先合成一句）、``nudge``（把下一个推到面前，返回有没有出声）、``nudge_enabled``。"""

    PHASES = ("waiting", "review")

    def __init__(self, *, sessions: Callable[[], list[dict]], enabled: Callable[[], bool],
                 speak: Callable[[str], bool],
                 muted: Callable[[], bool] = _no, clock: Callable[[], float] = time.time,
                 prepare: Callable[[str], bool] | None = None,
                 nudge: Callable[[dict, float | None, str], bool] | None = None,
                 nudge_enabled: Callable[[], bool] = _no,
                 parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._sessions = sessions
        self._enabled = enabled
        self._speak = speak
        self._muted = muted
        self._clock = clock
        self._prepare = prepare
        self._nudge = nudge
        self._nudge_enabled = nudge_enabled
        self._waits: dict[tuple[str, str], _Wait] = {}
        self._rows: dict[tuple[str, str], dict] = {}
        self._phases: dict[tuple[str, str], str] = {}
        self._primed = False        # 第一次 sync 只记下现状：肥鱼启动时本来就在干活的会话不是「刚发了指令」
        self._held = False          # 上一次检查时有到点的，但这会儿不该念
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.check)

    def is_armed(self) -> bool:
        """定时器在不在转（= 还有没念过的等待，或者还有没备好的句子）。"""
        return bool(self._timer.isActive())

    def next_check_ms(self) -> int | None:
        """下一次检查在多少毫秒之后；定时器没转返回 None。"""
        return int(self._timer.interval()) if self._timer.isActive() else None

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
                # 起点不知道的两种：安静的却没给时刻；认领进来时就已经停着等批准的
                since, known = now, not (key in adopted and key not in self._phases)
                if quiet:
                    try:
                        since, known = float(row["since"]), True
                    except (KeyError, TypeError, ValueError):
                        since, known = now, False
                self._waits[key] = _Wait(str(row["phase"]), since, known=known, quiet=quiet)
            elif quiet:
                self._waits[key].quiet = True       # 等到一半用户去看了一眼
        self._rows, self._phases, self._primed = rows, phases, True
        self._prepare_pending()
        if prompted:
            self._nudge_next(now)
        self._arm()

    def check(self) -> None:
        """定时器的落点：补备还没备好的句子；到点、又不用闭嘴 → 念一句。"""
        self._prepare_pending()
        self._held = False
        if not self._enabled():
            self._arm()
            return
        now = self._clock()
        due = [key for key, wait in self._waits.items() if self._pending(wait) and now - wait.since >= GRACE]
        if not due:
            self._arm()
            return
        if self._muted():
            self._held = True
            self._arm()
            return
        text = self._sentence(due, now)
        for key in due:
            self._waits[key].said = True        # 先记下再发声：通道坏了也只试这一次，不每次检查都撞一回
        try:
            spoken = bool(self._speak(text))
        except Exception:
            log.exception("会话等你：语音播报出错")
            spoken = False
        log.info("会话等你：念 %s，答完 %.1f 秒，%s", ",".join(key[1][:8] for key in due),
                 now - min(self._waits[key].since for key in due), "已念" if spoken else "语音通道没接住")
        self._arm()

    # ------------------------------------------------------------ 内部
    @staticmethod
    def _pending(wait: _Wait) -> bool:
        """还要念的等待：没念过、也不是安静的。"""
        return not wait.said and not wait.quiet

    def _next_delay(self) -> float | None:
        """下一次检查在几秒之后；None = 没有要念、要备的。"""
        delays, now = [], self._clock()
        if self._enabled():
            for wait in self._waits.values():
                if self._pending(wait):
                    left = wait.since + GRACE - now
                    delays.append(left if left > 0 else (RECHECK if self._held else 0.0))
        if self._preparing():
            if self._unprepared(now):
                delays.append(PREPARE_RETRY)
            # 还算「刚刚」的：过了那条线，「下一个」念的是另一句，提前一点醒来备它
            delays += [left for wait in self._waits.values() if wait.known and self._next_may_speak(wait)
                       and (left := wait.since + JUST_NOW - PREPARE_LEAD - now) > 0]
        return min(delays) if delays else None

    def _arm(self) -> None:
        delay = self._next_delay()
        if delay is None:
            self._timer.stop()
        else:
            self._timer.start(max(0, int(delay * 1000)))

    def _preparing(self) -> bool:
        return self._prepare is not None and (bool(self._enabled()) or bool(self._nudge_enabled()))

    def _next_may_speak(self, wait: _Wait) -> bool:
        """「下一个」还可能念这次等待：没提过。答完时念过一句不算——那时说的是「刚刚完成」。"""
        return bool(self._nudge_enabled()) and not wait.nudged

    def _sentence_to_prepare(self, key: tuple[str, str], wait: _Wait, now: float) -> str:
        """这次等待接下来可能要立即念的那句；不会再念就是空串——合成可能要付费，用不上的不备。"""
        if wait.just_now(now + PREPARE_LEAD):
            due = self._next_may_speak(wait) or (bool(self._enabled()) and self._pending(wait))
            return self._sentence([key], now) if due and not wait.said else ""
        return self._next_up(key, wait) if self._next_may_speak(wait) else ""

    def _unprepared(self, now: float) -> list[tuple[_Wait, str]]:
        """还没备好的句子，先备刚停下来的（几秒后就要用），再按等得久的在前（「下一个」先提它）。"""
        out = []
        for key, wait in self._waits.items():
            sentence = self._sentence_to_prepare(key, wait, now)
            if sentence and sentence not in wait.prepared and (wait.asked != sentence or wait.prepare_tries < PREPARE_TRIES):
                out.append((wait, sentence))
        out.sort(key=lambda item: (not (self._pending(item[0]) and item[0].just_now(now)), item[0].since))
        return out

    def _prepare_pending(self) -> None:
        """把还没备好的句子交给语音通道（一次只合成一句：通道忙时它不接，下一次检查再问）。"""
        if not self._preparing():
            return
        for wait, sentence in self._unprepared(self._clock()):
            if wait.asked != sentence:
                wait.asked, wait.prepare_tries = sentence, 0
            wait.prepare_tries += 1
            try:
                accepted = bool(self._prepare(sentence))
            except Exception:
                log.exception("会话等你：预先合成出错")
                accepted = False
            if not accepted:
                break               # 通道在忙：后面的也接不了，下一次检查再从这里问起
            wait.prepared.add(sentence)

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
        # 它自己也是刚停下来的（你回这个时那个恰好完成）：照实说「刚刚完成」；这句几秒前念过了，就只出气泡
        if wait.just_now(now):
            sentence = "" if wait.said else self._sentence([key], now)
        else:
            sentence = self._next_up(key, wait)
        try:
            spoken = bool(self._nudge(self._rows[key], wait.waited(now), sentence))
        except Exception:
            log.exception("会话等你：提示下一个出错")
            spoken = False
        if spoken:
            wait.said = True
        log.info("会话等你：提示下一个 session=%s 等了 %d 秒%s", key[1][:8], now - since, "，已念" if spoken else "")

    def _next_up(self, key: tuple[str, str], wait: _Wait) -> str:
        return _next_sentence(display_name(self._rows.get(key, {})), wait.phase)

    def _sentence(self, due: list[tuple[str, str]], now: float) -> str:
        """「等你时念一句」念的那句。几个合成一句时，全都是刚停下来的才说「刚刚」。"""
        just_now = all(self._waits[key].just_now(now) for key in due)
        if len(due) > 1:
            return t("session.callout.many_just_now" if just_now else "session.callout.many", n=len(due))
        kind = "waiting" if self._waits[due[0]].phase == "waiting" else "review"
        return t(f"session.callout.{kind}" if just_now else f"session.callout.{kind}_earlier",
                 name=display_name(self._rows.get(due[0], {})))
