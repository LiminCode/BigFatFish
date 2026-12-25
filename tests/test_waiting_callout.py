# -*- coding: utf-8 -*-
"""会话「等你」的口头提醒：agent 答完 / 停下来等批准之后人没回来，用现有的语音通道念一句。

只在公共面上测：``WaitingCallout.sync()``（接会话登记表的 ``sessions_changed``）、``check()``（定时器的落点）、
纯函数 ``is_away()``，以及 AppShell 上给它接线的那几个入口。时钟、在场探测、发声全部注入——不等真实时间。
"""

from __future__ import annotations

import pytest
from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication

from pet import waiting_callout as wc
from pet.config import Config, _clean_agent_link_data

app = QApplication.instance() or QApplication([])


def _s(sid="A", phase="review", title="改登录", project="web", agent="claude"):
    return {"agent": agent, "sessionId": sid, "phase": phase, "title": title, "project": project}


class _World:
    """一桌替身：会话清单、时钟、人在不在、要不要闭嘴，以及记下念了什么。"""

    def __init__(self, *, enabled=True, seconds=30.0, speak_ok=True):
        self.sessions: list[dict] = []
        self.now = 1000.0
        self.away = True
        self.muted = False
        self.enabled = enabled
        self.seconds = seconds
        self.speak_ok = speak_ok
        self.spoken: list[str] = []
        self.away_limits: list[float] = []
        self.next_on = False
        self.prepare_ok = True
        self.prepared: list[str] = []
        self.nudge_spoke = False
        self.nudges: list[tuple[str, int, str]] = []
        self.callout = wc.WaitingCallout(
            sessions=lambda: list(self.sessions), settings=lambda: (self.enabled, self.seconds),
            speak=self._speak, away=self._away, muted=lambda: self.muted, clock=lambda: self.now,
            prepare=self._prepare, nudge=self._nudge, nudge_enabled=lambda: self.next_on)

    def _prepare(self, text):
        self.prepared.append(text)
        return self.prepare_ok

    def _nudge(self, row, waited, sentence):
        self.nudges.append((row["sessionId"], None if waited is None else round(waited), sentence))
        return self.nudge_spoke

    def _speak(self, text):
        self.spoken.append(text)
        return self.speak_ok

    def _away(self, limit):
        self.away_limits.append(limit)
        return self.away

    def set(self, *sessions):
        self.sessions = [dict(s) for s in sessions]
        self.callout.sync()

    def after(self, seconds):
        self.now += seconds
        self.callout.check()


# ---------------------------------------------------------------- 什么时候念

def test_a_session_left_waiting_is_called_out_within_seconds_once():
    """答完了、人没在看 → 几秒内念一句对话名 + 等什么（不是等满设置的秒数）；这一次「等你」只念一次，念完定时器停。

    2026-12-20 实测：每次都在回合结束后 35 秒才念（固定等 30 秒 + 5 秒一跳的轮询），用户说「不能及时报告」。"""
    world = _World()
    world.set(_s(title="改登录"))
    assert world.callout.is_armed()

    world.after(wc.GRACE - 0.5)
    assert world.spoken == [], "留几秒：同时答完的合成一句、那句话也来得及备好"
    world.after(0.5)
    assert world.spoken == ["改登录，刚刚完成，等你回复"]

    world.after(300)
    assert world.spoken == ["改登录，刚刚完成，等你回复"], "同一次等待不重复念"
    assert not world.callout.is_armed(), "没有还没念的，就不再空转"


def test_an_approval_prompt_says_it_is_waiting_for_approval():
    world = _World()
    world.set(_s(phase="waiting", title="迁移数据库"))
    world.after(wc.GRACE)
    assert world.spoken == ["迁移数据库，刚刚停下，等你批准"]


def test_nothing_is_said_while_the_human_is_still_there_and_it_catches_them_leaving_later():
    """人还在 agent 窗口前（在读回答，或者在跟另一个对话说话）→ 不念，但留着，隔一会儿再看一眼；
    之后滑走了（换到别的窗口，或者键鼠闲满设置的秒数），下一次检查就念。设置的秒数只管「多久算走开」。"""
    world = _World()
    world.away = False
    world.set(_s())

    world.after(wc.GRACE)
    assert world.spoken == [] and world.callout.is_armed()
    assert world.callout.next_check_ms() == int(wc.RECHECK * 1000), "到点了只是人在：很快再看一眼，不等 5 秒一跳"
    world.after(wc.RECHECK)
    assert world.spoken == [] and world.away_limits == [30.0, 30.0]

    world.away = True
    world.after(wc.RECHECK)
    assert world.spoken == ["改登录，刚刚完成，等你回复"]


def test_replying_in_time_cancels_it_and_the_next_finish_starts_over():
    world = _World()
    world.away = False                        # 用户在窗口前读回答
    world.set(_s())
    world.after(20)
    world.set(_s(phase="working"))            # 他回了，agent 又开始干活
    world.away = True
    world.after(60)
    assert world.spoken == [] and not world.callout.is_armed()

    world.set(_s())                           # 又答完了：重新计时
    world.after(wc.GRACE - 1)
    assert world.spoken == []
    world.after(1)
    assert world.spoken == ["改登录，刚刚完成，等你回复"]


def test_looking_at_the_session_or_closing_it_cancels_it():
    world = _World()
    world.set(_s("A"), _s("B", title="查日志"))
    world.set(_s("A", phase="resting"))       # A 看过了（落回休息），B 的会话结束了
    world.after(60)
    assert world.spoken == [] and not world.callout.is_armed()


def test_a_quiet_wait_is_never_called_out_and_starts_when_its_row_says():
    """清单里带 ``quiet`` 的等待（按记录恢复出来的、用户去看过的）不念；恢复出来的从行里给的时刻算起。"""
    world = _World()
    world.set({**_s("A"), "quiet": True, "since": world.now - 5000}, _s("B", title="查日志"))
    world.after(wc.GRACE)
    assert world.spoken == ["查日志，刚刚完成，等你回复"], "只念不安静的那个"
    assert world.callout._waits[("claude", "A")].since == world.now - wc.GRACE - 5000

    later = _World()
    later.away = False
    later.set(_s("A"))
    later.after(10)
    later.set({**_s("A"), "quiet": True, "since": later.now - 10})        # 等到一半，用户去看了一眼
    later.away = True
    later.after(60)
    assert later.spoken == [] and not later.callout.is_armed()


def test_a_session_adopted_while_already_working_is_not_an_instruction():
    """肥鱼启动后，开着的对话是一批批认领进来的；其中正在干活的那个不是「你刚发了指令」。
    2026-12-18 实测：恢复出十个等你回复之后，认领到一个在干活的 WSL 对话，当场冒了一个多余的「下一个」。"""
    world = _World()
    world.next_on = True
    world.set({**_s("A"), "quiet": True, "since": world.now - 9000})
    world.set({**_s("A"), "quiet": True, "since": world.now - 9000}, {**_s("C", phase="working"), "adopted": True})
    assert world.nudges == [], "认领来的、一出现就在干活：不算"
    world.set({**_s("A"), "quiet": True, "since": world.now - 9000}, _s("C", phase="review"))
    world.set({**_s("A"), "quiet": True, "since": world.now - 9000}, _s("C", phase="working"))
    assert [item[0] for item in world.nudges] == ["A"], "它答完之后你又给它发了指令：算"
    fresh = _World()
    fresh.next_on = True
    fresh.set(_s("A"))
    fresh.set(_s("A"), _s("N", phase="working"))
    assert [item[0] for item in fresh.nudges] == ["A"], "不是认领来的新对话第一次出现就在干活：是你刚开了它、发了第一句"


def test_the_bubble_says_how_long_in_minutes_hours_or_days():
    assert wc.waited_text("改登录", 20) == "下一个：改登录，刚刚完成"
    assert wc.waited_text("改登录", 20, "waiting") == "下一个：改登录，刚刚停下，等你批准"
    assert wc.waited_text("改登录", 6 * 60 + 5) == "下一个：改登录，等了 6 分钟"
    assert wc.waited_text("改登录", 119 * 60) == "下一个：改登录，等了 119 分钟"
    assert wc.waited_text("改登录", 5 * 3600 + 100) == "下一个：改登录，等了 5 小时"
    assert wc.waited_text("改登录", 47 * 3600) == "下一个：改登录，等了 47 小时"
    assert wc.waited_text("改登录", 1292986) == "下一个：改登录，等了 14 天", "恢复出来的等待可以是两周前的：不写成两万多分钟"
    assert wc.waited_text("改登录", None) == "下一个：改登录，之前就完成了，等你回复", "不知道从什么时候等起：不编一个时间"
    assert wc.waited_text("改登录", None, "waiting") == "下一个：改登录，之前就停下了，等你批准"


def test_several_waiting_sessions_become_one_sentence():
    """同时到点的合成一句，不排着队一个个念；之后新来的仍然单独念。"""
    world = _World()
    world.set(_s("A", title="甲"))
    world.now += 1.5                          # 乙晚一秒半答完：还在同一个窗口里
    world.set(_s("A", title="甲"), _s("B", phase="waiting", title="乙"))
    world.after(wc.GRACE)
    assert world.spoken == ["2 个对话刚刚停下，都在等你"]

    world.set(_s("A", title="甲"), _s("B", phase="waiting", title="乙"), _s("C", title="丙"))
    world.after(wc.GRACE)
    assert world.spoken == ["2 个对话刚刚停下，都在等你", "丙，刚刚完成，等你回复"]


def test_do_not_disturb_or_a_hidden_fish_holds_it_back_until_lifted():
    world = _World()
    world.muted = True
    world.set(_s())
    world.after(60)
    assert world.spoken == [] and world.callout.is_armed(), "开会时不念，但没丢"
    assert world.away_limits == [], "闭嘴的时候连在场都不用探"

    world.muted = False
    world.after(5)
    assert world.spoken == ["改登录，之前就完成了，还在等你回复"], "压了一分多钟才念：不能说成刚刚完成"


def test_switched_off_it_stays_silent_and_does_not_tick():
    world = _World(enabled=False)
    world.set(_s())
    assert not world.callout.is_armed()
    world.after(60)
    assert world.spoken == []

    world.enabled = True                      # 页面上打开了：设置落盘后壳会再 sync 一次
    world.callout.sync()
    assert world.callout.is_armed()
    world.after(5)
    assert world.spoken == ["改登录，之前就完成了，还在等你回复"], "它已经等了一分多钟"


def test_switching_it_off_stops_the_ticking_at_the_next_check():
    world = _World()
    world.set(_s())
    world.enabled = False
    world.after(wc.GRACE)
    assert world.spoken == [] and not world.callout.is_armed()


def test_the_configured_seconds_are_how_long_without_input_counts_as_away():
    """设置的秒数不再是「答完先等多久」：它只交给在场探测，当「多久没碰键鼠算走开」的门槛。"""
    world = _World(seconds=120.0)
    world.set(_s())
    world.after(wc.GRACE)
    assert world.spoken == ["改登录，刚刚完成，等你回复"] and world.away_limits == [120.0]


def test_the_timer_is_set_for_the_moment_something_is_due_and_stops_when_nothing_is():
    """不再 5 秒一跳：新的等待 → 定时器定在它到点的那一刻；没有要念、要备的就不转。"""
    world = _World()
    world.prepare_ok = True
    world.set(_s())
    assert world.callout.next_check_ms() == int(wc.GRACE * 1000)
    world.after(1)
    assert world.callout.next_check_ms() == int((wc.GRACE - 1) * 1000), "定在剩下的那一截上"
    world.after(wc.GRACE - 1)
    assert world.spoken and world.callout.next_check_ms() is None


def test_the_real_timer_speaks_without_waiting_for_a_tick(monkeypatch):
    """真实事件循环 + 真实时钟：答完到念出来不超过到点时刻多少（旧实现要 30 秒 + 最多 5 秒）。"""
    from PySide6.QtCore import QEventLoop, QTimer

    monkeypatch.setattr(wc, "GRACE", 0.2)
    import time as _time

    spoken: list[tuple[str, float]] = []
    loop = QEventLoop()

    def speak(text):
        spoken.append((text, _time.monotonic()))
        loop.quit()
        return True

    callout = wc.WaitingCallout(sessions=lambda: [_s()], settings=lambda: (True, 30.0), speak=speak,
                                away=lambda _limit: True, clock=_time.time)
    started = _time.monotonic()
    callout.sync()
    QTimer.singleShot(10_000, loop.quit)            # 宽预算：慢机器上也不赌时序
    loop.exec()
    assert spoken and spoken[0][0] == "改登录，刚刚完成，等你回复"
    assert spoken[0][1] - started < 3.0, "到点就念，不是下一个 5 秒的整点"


def test_a_failed_speak_is_not_retried_every_tick():
    """语音通道不可用（没装 edge-tts 之类）：试一次就算，别每次检查都撞一回。"""
    world = _World(speak_ok=False)
    world.set(_s())
    world.after(wc.GRACE)
    world.after(30)
    assert world.spoken == ["改登录，刚刚完成，等你回复"] and not world.callout.is_armed()


# ---------------------------------------------------------------- 预先合成：到用时立即出声

def test_a_new_wait_has_its_sentence_prepared_once_so_it_can_be_spoken_instantly():
    world = _World()
    world.away = False                            # 人在窗口前：还没念，那句话之后还用得上
    world.set(_s(title="改登录"))
    assert world.prepared == ["改登录，刚刚完成，等你回复"]
    world.set(_s(title="改登录"))                 # 清单又变了一次，句子没变：不重复合成
    world.after(5)
    assert world.prepared == ["改登录，刚刚完成，等你回复"]

    world.set(_s(title="改登录页面"))             # 标题晚到 / 改了：新句子再备一次
    assert world.prepared == ["改登录，刚刚完成，等你回复", "改登录页面，刚刚完成，等你回复"]


def test_a_busy_voice_channel_is_asked_again_shortly():
    world = _World(enabled=False)
    world.next_on = True
    world.prepare_ok = False
    world.set(_s())
    assert world.callout.next_check_ms() == int(wc.PREPARE_RETRY * 1000), "通道在忙：很快再问，不等 5 秒一跳"
    world.after(wc.PREPARE_RETRY)
    assert world.prepared == ["改登录，刚刚完成，等你回复"] * 2
    world.prepare_ok = True
    world.after(wc.PREPARE_RETRY)
    assert world.callout.next_check_ms() > wc.PREPARE_RETRY * 1000, "备好了就不再问，睡到该备「下一个」那句的时候"
    world.after(wc.PREPARE_RETRY)
    assert world.prepared == ["改登录，刚刚完成，等你回复"] * 3


def test_a_fresh_finish_is_prepared_before_the_backlog_of_restored_waits():
    """启动时恢复出一串等你回复（安静的、几天前的）；这时刚答完的那个要先备好——几秒后就要念它。"""
    world = _World()
    world.next_on = True
    world.prepare_ok = False                      # 通道一次只接一句：每次检查只问到第一句
    old = [{**_s(f"R{i}", title=f"旧{i}"), "quiet": True, "since": world.now - 9000 + i} for i in range(5)]
    world.set(*old)
    world.prepared.clear()
    world.set(*old, _s("N", title="新的"))
    assert world.prepared == ["新的，刚刚完成，等你回复"]


def test_nothing_is_prepared_while_both_features_are_off():
    world = _World(enabled=False)
    world.set(_s())
    assert world.prepared == []
    world.next_on = True                          # 只开「下一个」也要备：它出声靠的就是这份
    world.callout.sync()
    assert world.prepared == ["改登录，刚刚完成，等你回复"]


# ---------------------------------------------------------------- 下一个：你刚发出指令，别的对话在等

def _nudging_world():
    """C 在休息；甲先答完，乙晚 60 秒答完。时钟停在乙答完之后 30 秒。"""
    world = _World()
    world.next_on = True
    world.set(_s("C", phase="resting", title="丙"))
    world.now += 10
    world.set(_s("C", phase="resting", title="丙"), _s("A", title="甲"))
    world.now += 60
    world.set(_s("C", phase="resting", title="丙"), _s("A", title="甲"), _s("B", title="乙"))
    world.now += 30
    return world


def _prompt_in_c(world):
    world.set(_s("C", phase="working", title="丙"), _s("A", title="甲"), _s("B", title="乙"))


def test_sending_a_prompt_while_others_wait_points_at_the_one_waiting_longest():
    world = _nudging_world()
    _prompt_in_c(world)
    assert world.nudges == [("A", 90, "下一个：甲，之前就完成了，等你回复")], "等得最久的那个，连同它等了多少秒和要念的那句"


def test_each_wait_is_pointed_at_once_and_the_next_prompt_moves_on_to_the_next_one():
    world = _nudging_world()
    _prompt_in_c(world)
    world.set(_s("C", title="丙"), _s("A", title="甲"), _s("B", title="乙"))      # 丙答完了，现在三个都在等
    world.now += 20
    world.set(_s("C", phase="working", title="丙"), _s("A", title="甲"), _s("B", title="乙"))   # 你又回了丙
    assert [sid for sid, _waited, _text in world.nudges] == ["A", "B"]

    world.set(_s("C", title="丙"), _s("A", title="甲"), _s("B", title="乙"))
    world.set(_s("C", phase="working", title="丙"), _s("A", title="甲"), _s("B", title="乙"))
    assert len(world.nudges) == 2, "都提过了：不再重复"


def test_a_nudge_that_was_spoken_counts_as_the_one_callout_for_that_wait():
    world = _nudging_world()
    world.nudge_spoke = True
    _prompt_in_c(world)
    world.after(600)
    assert world.spoken == ["乙，之前就完成了，还在等你回复"], "甲已经念过了（发指令那一刻），之后只剩乙"


def test_a_nudge_that_was_only_a_bubble_leaves_the_callout_in_place():
    world = _nudging_world()
    _prompt_in_c(world)
    world.after(600)
    assert world.spoken == ["2 个对话在等你"]


def test_approving_a_tool_or_starting_up_is_not_a_prompt():
    world = _World()
    world.next_on = True
    world.set(_s("C", phase="working", title="丙"), _s("A", title="甲"))        # 肥鱼刚启动：丙本来就在干活
    assert world.nudges == []

    world.set(_s("C", phase="waiting", title="丙"), _s("A", title="甲"))        # 丙停下来等批准
    world.set(_s("C", phase="working", title="丙"), _s("A", title="甲"))        # 你批准了：不算发指令
    assert world.nudges == []


def test_nobody_else_waiting_or_the_feature_off_means_no_nudge():
    world = _World()
    world.next_on = True
    world.set(_s("C", phase="resting", title="丙"))
    world.set(_s("C", phase="working", title="丙"))
    assert world.nudges == []

    off = _nudging_world()
    off.next_on = False
    _prompt_in_c(off)
    assert off.nudges == []


# ---------------------------------------------------------------- 只凭这一句分清「刚刚完成」和「早就在等的下一个」

def test_the_conversation_that_just_finished_and_the_next_one_that_waited_long_sound_different():
    """用户 2026-12-25：答完一个对话，马上听到「某某，等你回复」，以为它刚完成；其实它是等了很久的下一个。"""
    world = _nudging_world()
    world.set(_s("C", phase="working", title="丙"), _s("A", title="甲"), _s("B", title="乙"))
    (_sid, _waited, next_up), = world.nudges
    finished = _World()
    finished.set(_s("A", title="甲"))
    finished.after(wc.GRACE)
    assert finished.spoken == ["甲，刚刚完成，等你回复"]
    assert next_up == "下一个：甲，之前就完成了，等你回复"


def test_another_one_finishing_just_as_you_reply_is_said_to_have_just_finished():
    """答完丙的同时甲刚好完成：它确实是刚刚完成的，就照实说，不说「之前」。"""
    world = _World(enabled=False)
    world.next_on = True
    world.set(_s("C", title="丙"))
    world.set(_s("C", title="丙"), _s("A", title="甲"))
    world.now += 2
    world.set(_s("C", phase="working", title="丙"), _s("A", title="甲"))
    assert world.nudges == [("A", 2, "甲，刚刚完成，等你回复")]
    assert "甲，刚刚完成，等你回复" in world.prepared, "这一句已经为它备过：能立即出声"


def test_replying_while_one_waited_long_and_another_just_finished_names_each_correctly():
    """答完丙的同一刻乙刚完成，甲早就在等：先提的是甲（下一个、之前），几秒后乙自己那句说的是刚刚。"""
    world = _World()
    world.next_on = world.nudge_spoke = True
    world.away = False                                          # 人在窗口前：甲完成时没念
    world.set(_s("C", title="丙"), _s("A", title="甲"))
    world.now += 1200
    world.set(_s("C", phase="working", title="丙"), _s("A", title="甲"), _s("B", title="乙"))
    assert world.nudges == [("A", 1200, "下一个：甲，之前就完成了，等你回复")]
    world.away = True
    world.after(wc.GRACE)
    assert world.spoken == ["乙，刚刚完成，等你回复"]


def test_leaving_long_after_it_finished_does_not_claim_it_just_finished():
    """完成时人在窗口前，二十分钟后才走开：念的是「之前就完成了」。等批准的同理。"""
    for phase, sentence in (("review", "甲，之前就完成了，还在等你回复"), ("waiting", "甲，之前就停下了，还在等你批准")):
        world = _World()
        world.away = False
        world.set(_s("A", phase=phase, title="甲"))
        world.after(1200)
        world.away = True
        world.after(wc.RECHECK)
        assert world.spoken == [sentence]


def test_an_approval_that_waited_long_is_named_as_the_next_one_too():
    world = _World(enabled=False)
    world.next_on = True
    world.set(_s("C", phase="resting", title="丙"), _s("A", phase="waiting", title="甲"))
    world.now += 300
    world.set(_s("C", phase="working", title="丙"), _s("A", phase="waiting", title="甲"))
    assert world.nudges == [("A", 300, "下一个：甲，之前就停下了，等你批准")]


def test_several_at_once_only_say_just_now_when_all_of_them_are():
    world = _World()
    world.away = False
    world.set(_s("A", title="甲"))
    world.now += 1200
    world.set(_s("A", title="甲"), _s("B", title="乙"))
    world.away = True
    world.after(wc.GRACE)
    assert world.spoken == ["2 个对话在等你"], "一个早就在等、一个刚完成：不说「刚刚」"


def test_after_a_restart_the_wait_still_starts_where_the_record_says():
    """恢复出来的等待从记录的时刻算起：三天前的说「之前」；重启前半分钟内刚完成的说「刚刚」。"""
    for age, sentence in ((3 * 86400, "下一个：甲，之前就完成了，等你回复"), (30, "甲，刚刚完成，等你回复")):
        world = _World()
        world.next_on = True
        old = {**_s("A", title="甲"), "quiet": True, "since": world.now - age}
        world.set(old, _s("C", phase="resting", title="丙"))
        world.set(old, _s("C", phase="working", title="丙"))
        assert world.nudges == [("A", age, sentence)]


@pytest.mark.parametrize("row, sentence", [
    ({**_s("A", phase="waiting", title="甲"), "adopted": True}, "下一个：甲，之前就停下了，等你批准"),
    ({**_s("A", title="甲"), "quiet": True, "since": None}, "下一个：甲，之前就完成了，等你回复"),
])
def test_a_wait_whose_start_is_unknown_never_claims_just_now(row, sentence):
    """认领进来时就停着等批准的、恢复出来却没有时刻的：起点不知道，不能当成此刻才开始，也不报一个编出来的时长。"""
    world = _World(enabled=False)
    world.next_on = True
    world.set(_s("C", phase="resting", title="丙"))
    world.set(row, _s("C", phase="resting", title="丙"))
    world.set(row, _s("C", phase="working", title="丙"))
    assert world.nudges == [("A", None, sentence)]


def test_an_adopted_approval_is_called_out_as_already_waiting():
    world = _World()
    world.set({**_s("A", phase="waiting", title="甲"), "adopted": True})
    world.after(wc.GRACE)
    assert world.spoken == ["甲，之前就停下了，还在等你批准"]


def test_a_finish_seen_on_an_adopted_conversation_is_still_a_fresh_one():
    """认领来的对话在我们眼前干完活：起点看见了，照说「刚刚」。"""
    world = _World()
    world.set({**_s("A", phase="working", title="甲"), "adopted": True})
    world.now += 100
    world.set({**_s("A", title="甲"), "adopted": True})
    world.after(wc.GRACE)
    assert world.spoken == ["甲，刚刚完成，等你回复"]


def test_the_next_up_sentence_is_ready_before_the_wait_stops_counting_as_just_now():
    """「下一个」只播备好的音频：跨过一分钟之前就把「之前就完成了」那句备好，跨过去那一刻不会只剩气泡。"""
    world = _World(enabled=False)
    world.next_on = True
    world.set(_s("A", title="甲"))
    assert world.prepared == ["甲，刚刚完成，等你回复"]
    lead = wc.JUST_NOW - wc.PREPARE_LEAD
    assert world.callout.next_check_ms() == int(lead * 1000), "单发定时器定在该备下一句的那一刻，不轮询"
    world.after(lead)
    assert world.prepared == ["甲，刚刚完成，等你回复", "下一个：甲，之前就完成了，等你回复"]
    assert not world.callout.is_armed()


def test_the_next_up_sentence_is_not_synthesized_when_it_will_never_be_spoken():
    """每一句合成都可能要付费：「下一个」关着、或者这次等待已经念过了，就不备那一句。"""
    off = _World()
    off.away = False
    off.set(_s("A", title="甲"))
    off.after(300)
    assert off.prepared == ["甲，刚刚完成，等你回复"]
    said = _World()
    said.next_on = True
    said.set(_s("A", title="甲"))
    said.after(wc.GRACE)
    said.after(300)
    assert said.spoken and said.prepared == ["甲，刚刚完成，等你回复"] and not said.callout.is_armed()


def test_english_tells_the_two_apart_as_well():
    from pet import i18n

    before = i18n.current_language()
    i18n.set_language("en")
    try:
        world = _nudging_world()
        world.set(_s("C", phase="working", title="c"), _s("A", title="login"), _s("B", title="logs"))
        fresh = _World()
        fresh.set(_s("A", title="login"))
        fresh.after(wc.GRACE)
        assert fresh.spoken == ["login just finished and is waiting for your reply"]
        assert world.nudges[0][2] == "Next up: login. It finished earlier and is waiting for your reply"
    finally:
        i18n.set_language(before)


# ---------------------------------------------------------------- 念什么

def test_an_untitled_session_is_named_by_its_folder_then_generically_never_by_its_id():
    world = _World()
    world.set(_s(title="", project="web"))
    world.after(wc.GRACE)
    assert world.spoken == ["web，刚刚完成，等你回复"]

    other = _World()
    other.set(_s(sid="0f3a9c1e-77", title="", project=""))
    other.after(wc.GRACE)
    assert other.spoken == ["有个对话，刚刚完成，等你回复"], "十六进制的会话号念出来没人听得懂"


def test_a_long_title_is_cut_for_speech():
    world = _World()
    world.set(_s(title="很" * 200))
    world.after(wc.GRACE)
    (sentence,) = world.spoken
    assert sentence == "很" * wc.NAME_MAX + "，刚刚完成，等你回复"


# ---------------------------------------------------------------- 人在不在

@pytest.mark.parametrize("age, process, expected", [
    (45.0, "Code.exe", True),               # 半分多钟没碰键鼠：多半拿着手机
    (2.0, "Code.exe", False),               # 在编辑器里（读回答，或者在跟另一个 agent 说话）
    (2.0, "WindowsTerminal.exe", False),
    (2.0, "claude.exe", False),             # Claude 桌面版
    (2.0, "chrome.exe", True),              # 人在电脑前，但前台是别的
    (2.0, "", True),                        # 前台认不出来（点在桌面上）
    (None, "Code.exe", False),              # 锁屏 / 探测失败：屋里没人，留着等回来再说
])
def test_away_means_idle_or_looking_at_something_that_is_not_an_agent_host(age, process, expected):
    foreground = (lambda: {"process": process}) if process else (lambda: None)
    assert wc.is_away(30.0, input_age=lambda: age, foreground=foreground) is expected


def test_the_foreground_is_not_probed_when_the_input_is_already_idle():
    def boom():
        raise AssertionError("键鼠已经闲着了，不该再去问前台窗口")

    assert wc.is_away(30.0, input_age=lambda: 30.0, foreground=boom) is True


# ---------------------------------------------------------------- 设置：默认、往返、旧配置、夹值

def test_the_two_settings_default_to_off_and_thirty_seconds_and_are_cleaned_on_read():
    clean = _clean_agent_link_data({})
    assert clean["waiting_callout_enabled"] is False and clean["waiting_callout_seconds"] == 30.0

    old = _clean_agent_link_data({"sound_enabled": True})           # 这个功能之前存下的配置
    assert old["waiting_callout_enabled"] is False and old["waiting_callout_seconds"] == 30.0
    assert clean["waiting_next_enabled"] is False and old["waiting_next_enabled"] is False
    assert _clean_agent_link_data({"waiting_next_enabled": "yes"})["waiting_next_enabled"] is True
    assert old["sound_enabled"] is True

    dirty = _clean_agent_link_data({"waiting_callout_enabled": 1, "waiting_callout_seconds": "9999"})
    assert dirty["waiting_callout_enabled"] is True and dirty["waiting_callout_seconds"] == 600.0
    assert _clean_agent_link_data({"waiting_callout_seconds": 0})["waiting_callout_seconds"] == 5.0
    assert _clean_agent_link_data({"waiting_callout_seconds": "abc"})["waiting_callout_seconds"] == 30.0


def test_the_settings_survive_a_save_and_reload(tmp_path):
    cfg = Config(base=tmp_path)
    link = dict(cfg.get("agent_link"))
    link.update({"waiting_callout_enabled": True, "waiting_callout_seconds": 45})
    cfg.set("agent_link", link)
    assert cfg.save()

    again = Config(base=tmp_path).get("agent_link")
    assert again["waiting_callout_enabled"] is True and again["waiting_callout_seconds"] == 45.0


# ---------------------------------------------------------------- AppShell 上的接线

def _shell(tmp_path):
    from pet.app import AppShell

    cfg = Config(base=tmp_path)
    return AppShell(app, cfg, enable_chat=False), cfg


def _enable(cfg, **extra):
    link = dict(cfg.get("agent_link"))
    link.update({"waiting_callout_enabled": True, **extra})
    cfg.set("agent_link", link)


def test_the_shell_reads_the_settings_and_keeps_the_voice_channel_while_it_is_on(tmp_path):
    shell, cfg = _shell(tmp_path)
    assert shell.waiting_callout_settings() == (False, 30.0)
    assert shell._chime_wanted() is False

    _enable(cfg, waiting_callout_seconds=45)
    assert shell.waiting_callout_settings() == (True, 45.0)
    assert shell._chime_wanted() is True, "开着它，保存设置时就不能把语音通道拆掉"


def test_the_shell_speaks_through_the_shared_voice_channel(tmp_path, monkeypatch):
    shell, _cfg = _shell(tmp_path)
    spoken, applied = [], []

    class Channel:
        def is_running(self):
            return False

        def apply_config(self):
            applied.append(True)

        def speak(self, text, *, log_tag=""):
            spoken.append(text)
            return True

    monkeypatch.setattr(shell, "ensure_audio_channel", lambda: Channel())

    assert shell.speak_waiting_callout("改登录，等你回复") is True
    assert spoken == ["改登录，等你回复"]
    assert applied == [True], "通道是为这一句才建的：先读一次用户选的音色 / 音量"
    assert shell.speak_waiting_callout("   ") is False and len(spoken) == 1

    def broken():
        raise RuntimeError("no audio")

    monkeypatch.setattr(shell, "ensure_audio_channel", broken)
    assert shell.speak_waiting_callout("改登录，等你回复") is False


class _Registry(QObject):
    sessions_changed = Signal()

    def __init__(self):
        super().__init__()
        self.rows: list[dict] = []

    def sessions(self):
        return list(self.rows)


def test_the_shell_wires_the_callout_to_the_session_registry(tmp_path, monkeypatch):
    """登记表一变就 sync；设置在页面上打开后（落盘 → 壳收敛配置）不用等下一次会话变化。"""
    shell, cfg = _shell(tmp_path)
    registry = _Registry()
    monkeypatch.setattr(shell, "_claude_session_registry", lambda: registry)

    shell._wire_waiting_callout()
    callout = shell.waiting_callout
    assert callout is not None and not callout.is_armed()

    registry.rows = [_s()]
    registry.sessions_changed.emit()
    assert not callout.is_armed(), "功能关着"

    _enable(cfg)
    shell._sync_waiting_callout()
    assert callout.is_armed()

    registry.rows = []
    registry.sessions_changed.emit()
    assert not callout.is_armed()


def test_without_a_session_registry_there_is_no_callout(tmp_path, monkeypatch):
    shell, _cfg = _shell(tmp_path)
    monkeypatch.setattr(shell, "_claude_session_registry", lambda: None)
    shell._wire_waiting_callout()
    assert shell.waiting_callout is None
    shell._sync_waiting_callout()             # 旧拓扑：没有它也不能炸


# ---------------------------------------------------------------- AppShell：「下一个」的气泡、跳转和立即出声

class _FakeOverlay:
    def __init__(self):
        self.bubbles: list[tuple[str, int, object]] = []
        self.jumped: list[tuple[str, str]] = []
        self.session_actions = self

    def isVisible(self):
        return True

    def show_bubble(self, text, duration_ms=3200, **kwargs):
        self.bubbles.append((text, duration_ms, kwargs.get("on_click")))

    def jump_key(self, key):
        self.jumped.append(key)
        return True


def test_the_shell_points_at_the_next_session_with_a_bubble_that_jumps_and_speaks_only_if_ready(tmp_path, monkeypatch):
    shell, cfg = _shell(tmp_path)
    overlay = _FakeOverlay()
    shell._overlay_shell = overlay
    ready = {"ok": False}
    asked = []

    class Channel:
        def is_running(self):
            return True

        def apply_config(self):
            pass

        def speak_if_ready(self, text, *, log_tag=""):
            asked.append(text)
            return ready["ok"]

    monkeypatch.setattr(shell, "ensure_audio_channel", lambda: Channel())
    monkeypatch.setattr(shell, "_waiting_callout_muted", lambda: False)      # 不读这台机器真实的勿扰 / 全屏状态
    row = _s("A", title="改登录", agent="claude_wsl")

    assert shell.waiting_next_enabled() is False
    _enable(cfg, waiting_next_enabled=True)
    assert shell.waiting_next_enabled() is True and shell._chime_wanted() is True

    assert shell.push_next_waiting(row, 385.0, "改登录，等你回复") is False, "那句话还没备好：只出气泡，不出声"
    ((text, duration_ms, on_click),) = overlay.bubbles
    assert text == "下一个：改登录，等了 6 分钟" and duration_ms >= 5000 and callable(on_click)
    on_click()
    assert overlay.jumped == [("claude_wsl", "A")], "点气泡 = 跳到那个对话"

    ready["ok"] = True
    assert shell.push_next_waiting(row, 20.0, "改登录，等你回复") is True
    assert overlay.bubbles[-1][0] == "下一个：改登录，刚刚完成"
    assert asked == ["改登录，等你回复"] * 2
