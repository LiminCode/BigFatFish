# -*- coding: utf-8 -*-
"""Slack 关注碰上锁屏：锁着不查、记下跳过了几次；解锁后补查锁屏期间的消息并给一份报告。

守住的几条线：短暂锁一下（没耽误任何一次）不打扰；补查没成会再试、跳过的次数不丢；重启肥鱼也接得上；
没有新的也要说一声；报告在页面上看得到。纪律：不起真的 wsl.exe、不碰真的桌面状态。
"""
from __future__ import annotations

import datetime as dt
import json
import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

from pet import run_recording as rr
from pet import slack_watch as sw
from pet.config import Config
from pet.panorama import activity, notes
from pet.run_journal import Journal
from pet.slack_watch_service import SlackWatchService
from pet.slack_watch_ui import ALERT_ID, SlackWatchController

app = QApplication.instance() or QApplication([])

T0 = dt.datetime(2026, 12, 25, 18, 0)
ON = {"enabled": True, "interval_minutes": 10, "idle_minutes": 10, "model": "sonnet"}
ITEMS = [{"title": "问你发布窗口定了没", "from": "#release", "link": "https://x.slack.com/archives/C1/p1", "urgency": "high", "key": "k1"},
         {"title": "周会改到四点可以吗", "from": "Ann", "link": "", "urgency": "normal", "key": "k2"}]


def minutes(n: float) -> dt.timedelta:
    return dt.timedelta(minutes=n)


class Host:
    def __init__(self):
        self.alerts, self.bubbles = [], []

    def show_alert(self, text, **kwargs):
        self.alerts.append((text, kwargs))

    def resolve_alert(self, _alert_id):
        pass

    def show_bubble(self, text, _duration_ms=3200, **_kwargs):
        self.bubbles.append(text)


class Desk:
    """一台假电脑：时间、锁没锁、人在不在都由测试拨；每次查 Slack 记一笔，按 ``answers`` 依次回答。"""

    def __init__(self, tmp_path, settings=ON):
        self.config = Config(tmp_path)
        self.config.set(sw.CONFIG_KEY, settings)
        self.now, self.locked, self.away = T0, False, False
        self.calls, self.answers, self.triggers = [], [], []
        self.host = Host()
        self.boot()

    def boot(self):
        """（重新）启动肥鱼：内存里的东西都没了，只剩数据目录。"""
        self.service = SlackWatchService(self.config, generate=self._generate, spawn=lambda run: run(), now=lambda: self.now,
                                         active=lambda _idle: not self.locked and not self.away, locked=lambda: self.locked)
        self.controller = SlackWatchController(self.host, self.service)
        self.service.started.connect(lambda _manual, trigger: self.triggers.append(trigger))

    def _generate(self, now, since, _model, **kw):
        self.calls.append((since, kw.get("max_items")))
        items = self.answers.pop(0) if self.answers else []
        if isinstance(items, str):
            return sw.WatchResult(error=items, checked_at=now.isoformat())
        return sw.WatchResult(ok=True, summary="有人在等你" if items else "", items=[dict(item) for item in items],
                              checked_at=now.isoformat(timespec="seconds"), since=since.isoformat())

    def tick(self, after: float = 0):
        self.now += minutes(after)
        self.service.check()
        app.processEvents()

    def lock_for(self, length: float):
        self.locked = True
        self.tick()
        for _ in range(int(length) - 1):
            self.tick(1)
        self.locked = False
        self.tick(1)

    def state(self) -> dict:
        return sw.load_state(self.config.dir)


@pytest.fixture
def desk(tmp_path):
    desk = Desk(tmp_path)
    desk.tick()                                     # 18:00 查过一次
    assert len(desk.calls) == 1
    return desk


# ---------------------------------------------------------------- 跳过与计数

def test_nothing_runs_while_locked_and_the_skipped_checks_are_counted(desk):
    desk.locked = True
    for _ in range(60):
        desk.tick(1)
    assert len(desk.calls) == 1, "锁着：一次都不查"
    desk.locked = False
    desk.tick(1)
    assert len(desk.calls) == 2 and desk.state()["last_catchup"]["missed"] == 6, "18:10、20、30、40、50、19:00"


@pytest.mark.parametrize(("last", "locked_at", "until", "expected"), [
    (0, 2, 9, 0),            # 还没到下一次就解锁了
    (0, 2, 10, 1),           # 正好到点
    (0, 2, 35, 3),
    (0, 25, 40, 2),          # 人先走开、后锁屏：只数锁着的那一段（锁上那一刻就该查，和 35 分）
    (0, 9.5, 11, 0),         # 只锁了一分半（或弹了一下 UAC）：不算
    (None, 0, 25, 3),        # 从没查过：锁上那一刻就该查
])
def test_how_many_checks_a_lock_skipped(last, locked_at, until, expected):
    state = {} if last is None else {"last_attempt": (T0 + minutes(last)).timestamp()}
    assert sw.missed_checks(ON, state, T0 + minutes(locked_at), T0 + minutes(until)) == expected


def test_the_count_is_by_the_clock_so_sleep_or_a_restart_in_between_does_not_lose_it(desk):
    desk.locked = True
    desk.tick(1)
    desk.boot()                                     # 锁着的时候肥鱼重启；中间也没有一分钟一跳
    desk.locked = False
    desk.tick(15 * 60)
    assert desk.state()["last_catchup"]["missed"] == 90 and len(desk.calls) == 2


def test_a_clock_set_back_while_locked_counts_nothing(desk):
    desk.locked = True
    desk.tick(5)
    desk.locked = False
    desk.tick(-60)
    assert "last_catchup" not in desk.state() and "locked_since" not in desk.state()


# ---------------------------------------------------------------- 补查

def test_unlocking_catches_up_at_once_from_the_last_good_check(desk):
    desk.away = True                                # 刚解锁、还没动键鼠：也查
    desk.lock_for(63 * 60)                          # 周五傍晚到周一早上
    since, max_items = desk.calls[-1]
    assert len(desk.calls) == 2 and since == T0, "平时最多往回看一天，补查要盖住整段锁屏"
    assert max_items == sw.CATCHUP_MAX_ITEMS > sw.MAX_ITEMS and desk.triggers == ["", "unlock"]
    desk.away = False
    desk.tick(1)
    assert len(desk.calls) == 2, "补过了就回到平常的节奏"
    desk.tick(10)
    assert desk.calls[-1][1] == sw.MAX_ITEMS and desk.triggers[-1] == ""


def test_a_catch_up_never_looks_back_more_than_a_week():
    state = {"last_ok": (T0 - dt.timedelta(days=30)).isoformat(), "catchup": {"missed": 5}}
    assert sw.since_for(state, T0) == T0 - dt.timedelta(days=7)


def test_a_catch_up_covers_the_whole_lock_even_if_no_check_ever_worked():
    state = {"catchup": {"from": (T0 - dt.timedelta(hours=9)).isoformat(), "missed": 5}}
    assert sw.since_for(state, T0) == T0 - dt.timedelta(hours=9)


def test_a_short_lock_that_cost_no_check_says_nothing(desk):
    desk.lock_for(5)
    assert len(desk.calls) == 1 and desk.host.bubbles == [] and "catchup" not in desk.state()


def test_a_failed_catch_up_is_said_once_and_tried_again_without_losing_the_count(desk):
    desk.answers = ["没连上", "没连上", ITEMS]
    desk.lock_for(30)
    assert len(desk.host.bubbles) == 1 and "3 次" in desk.host.bubbles[0] and "没连上" in desk.host.bubbles[0]
    desk.tick(1)
    assert len(desk.calls) == 2, "没补成：等一个间隔，不是每分钟都试"
    desk.tick(10)
    assert len(desk.calls) == 3 and len(desk.host.bubbles) == 1, "再失败不再冒"
    desk.tick(10)
    (_text, kwargs), = desk.host.alerts
    assert "跳过 3 次" in kwargs["subtitle"] and "catchup" not in desk.state()


def test_locking_again_before_the_catch_up_worked_adds_up(desk):
    desk.answers = ["没连上", ITEMS]
    desk.lock_for(30)
    first = desk.state()["catchup"]
    desk.lock_for(30)
    report = desk.state()["last_catchup"]
    assert report["missed"] > first["missed"] and report["from"] == first["from"]
    assert len(desk.calls) == 3, "第二次解锁马上再补，不等间隔"


def test_checking_by_hand_settles_a_pending_catch_up(desk):
    desk.answers = ["没连上", ITEMS]
    desk.lock_for(30)
    desk.service.check_now()
    app.processEvents()
    assert "catchup" not in desk.state() and "跳过 3 次" in desk.host.alerts[0][1]["subtitle"]


def test_switching_it_off_forgets_the_lock(desk):
    desk.locked = True
    desk.tick(1)
    desk.config.set(sw.CONFIG_KEY, {**ON, "enabled": False})
    desk.locked = False
    desk.tick(300)
    desk.config.set(sw.CONFIG_KEY, ON)
    desk.tick(1)
    assert "last_catchup" not in desk.state() and len(desk.calls) == 2, "关着的那段不算锁屏跳过"


def test_a_probe_that_breaks_is_not_a_lock():
    def boom():
        raise OSError("no user32")

    assert not sw.screen_locked(flag=boom) and not sw.screen_locked(flag=lambda: None, desktop=boom)


def test_the_windows_11_lock_screen_counts_as_locked_although_the_input_desktop_is_still_the_normal_one():
    """2026-12-28 实机：02:28 锁屏，02:38 照查不误——锁屏画面画在 Default 桌面上，桌面名认不出来。"""
    assert sw.screen_locked(flag=lambda: True, desktop=lambda: "Default")
    assert not sw.session_active(600, flag=lambda: True, desktop=lambda: "Default", idle=lambda: 1.0)
    assert not sw.screen_locked(flag=lambda: False, desktop=lambda: "Winlogon"), "弹 UAC：安全桌面，但没锁屏"
    assert not sw.session_active(600, flag=lambda: False, desktop=lambda: "Winlogon", idle=lambda: 1.0)


def test_when_the_system_cannot_say_the_input_desktop_decides():
    unknown = {"flag": lambda: None}
    assert sw.screen_locked(**unknown, desktop=lambda: "Winlogon") and sw.screen_locked(**unknown, desktop=lambda: "")
    assert not sw.screen_locked(**unknown, desktop=lambda: "Default")


@pytest.mark.skipif(sys.platform != "win32", reason="Windows session API")
def test_the_real_session_flag_can_be_read():
    assert sw.session_lock_flag() in (True, False, None)


# ---------------------------------------------------------------- 报告

def test_the_report_says_when_how_many_and_what_was_found(desk):
    desk.answers = [ITEMS]
    desk.lock_for(60)
    (text, kwargs), = desk.host.alerts
    assert text == "有人在等你" and kwargs["alert_id"] == ALERT_ID and kwargs["priority"] == 1
    assert "18:00–19:00" in kwargs["subtitle"] and "跳过 6 次" in kwargs["subtitle"] and "2 条" in kwargs["subtitle"] and "急" in kwargs["subtitle"]


def test_nothing_new_is_still_reported_after_a_lock(desk):
    desk.lock_for(60)
    assert desk.host.alerts == [] and len(desk.host.bubbles) == 1
    assert "18:00–19:00" in desk.host.bubbles[0] and "跳过 6 次" in desk.host.bubbles[0]


def test_the_page_keeps_the_last_report_with_its_messages(desk):
    desk.answers = [ITEMS[:1]]
    desk.tick(10)                                   # 平常那次先提醒过第一条
    desk.answers = [ITEMS]
    desk.lock_for(16 * 60)
    desk.tick(10)                                   # 之后又平常地查了一次：报告还在
    block = notes.watch_block(desk.service, desk.now)["catchup"]
    assert "12-25 18:10–12-26 10:10" in block["text"] and "2 条" in block["text"] and "1 条" in block["text"]
    assert [(item["title"], item["from"], item["link"], item["fresh"]) for item in block["items"]] == [
        ("问你发布窗口定了没", "#release", "https://x.slack.com/archives/C1/p1", False), ("周会改到四点可以吗", "Ann", "", True)]


def test_without_a_lock_the_page_has_no_report(desk):
    assert notes.watch_block(desk.service, desk.now)["catchup"] is None


# ---------------------------------------------------------------- 运行记录

def test_the_run_history_says_what_the_lock_cost_and_keeps_no_text(tmp_path):
    journal = Journal(tmp_path)
    recorder = rr.Recorder(journal, rr.SLACK_WATCH, rr.slack_outcome)
    for fresh in ([], ITEMS):
        recorder.started(False, "unlock")
        recorder.finished(sw.WatchResult(ok=True, items=ITEMS, turns=2, catchup={"missed": 54}), False, fresh)
    found, nothing = journal.read()
    assert (found["trigger"], found["result"], nothing["result"]) == ("unlock", "ok", "noop")
    assert activity.trigger_name("unlock") == "解锁后"
    assert activity.describe(found) == "锁屏跳过 54 次 · 新的 2 条" and activity.describe(nothing) == "锁屏跳过 54 次 · 没有新的"
    assert "发布窗口" not in json.dumps([found, nothing], ensure_ascii=False)
    rows = activity.timeline([nothing, {**nothing, "effects": [{"kind": "found", "new": 0}]}], [])
    assert [row["kind"] for row in rows] == ["run", "quiet"], "补查那次不折进「N 次，没有变化」"
