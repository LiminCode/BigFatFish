# -*- coding: utf-8 -*-
"""通知中心的轮询服务：读到的合并进来、报「刚到的」、点了跳转、配置开关。

读 / 跳都用假函数，线程用同步的「立刻跑」替掉——测的是状态机，不是线程。
"""
from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

from pet import notification_center as nc
from pet.config import Config
from pet.notification_service import NotificationService

app = QApplication.instance() or QApplication([])


def _notice(uid: int, created: float = 100.0, **over) -> nc.Notice:
    base = dict(uid=uid, app="Slack", app_id="91750D7E.Slack_x!Slack", title="#general", body=f"Ann: msg {uid}",
                created=created)
    base.update(over)
    return nc.Notice(**base)


class FakeCenter:
    def __init__(self):
        self.items: list[nc.Notice] = []
        self.logo_requests: list[set] = []
        self.known_sizes: list[int] = []
        self.logo = b"PNG"
        self.activated: list[int] = []
        self.result = "activated"

    def read(self, fragments, *, want_logos=(), known=()):
        want = set(want_logos)
        self.logo_requests.append(want)
        self.known_sizes.append(len(tuple(known)))
        return list(self.items), {app_id: self.logo for app_id in want}

    def activate(self, notice):
        self.activated.append(notice.uid)
        return self.result


@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.setattr(nc, "available", lambda: True)
    config = Config(tmp_path)
    center = FakeCenter()
    service = NotificationService(config, read=center.read, activate=center.activate,
                                  spawn=lambda target: target())
    events = []
    service.arrived.connect(lambda notices: events.append(("arrived", [n.uid for n in notices])))
    service.activation_done.connect(lambda notice, result: events.append(("done", notice.uid, result)))
    service.apply_settings()          # 打开时立刻读了一轮（空）
    events.clear()
    center.logo_requests.clear()
    yield config, center, service, events
    service.stop()


def test_poll_merges_and_fetches_logos_once(world):
    config, center, service, events = world
    center.items = [_notice(1, 10), _notice(2, 20)]
    assert service.poll()
    assert [n.uid for n in service.notices] == [2, 1]
    assert events == [("arrived", [1, 2])]
    assert service.logos == {"91750D7E.Slack_x!Slack": b"PNG"}
    assert center.logo_requests == [set(), {"91750D7E.Slack_x!Slack"}], "第一遍不要图标，缺哪个应用的再补一遍"
    events.clear()
    assert service.poll() and events == [], "没变化不发信号"
    assert center.logo_requests[-1] == set(), "图标已经有了就不再要"
    center.items = [_notice(2, 20), _notice(3, 30)]
    service.poll()
    assert [(n.uid, n.in_center) for n in service.notices] == [(3, True), (2, True), (1, False)]
    assert center.known_sizes[-1] == 2, "上一轮的结果传给读取函数复用"


def test_an_app_without_a_logo_is_asked_for_only_once(world):
    config, center, service, events = world
    center.logo, center.items = b"", [_notice(1, 10)]
    for _ in range(3):
        service.poll()
    assert center.logo_requests == [set(), {"91750D7E.Slack_x!Slack"}, set(), set()], "没有图标也算问过了，不每轮读两遍"


def test_activate_takes_the_notice_itself_so_a_forgotten_one_still_jumps(world, caplog):
    """弹窗卡片手里有通知本体：名单只留最近 ``keep`` 条，被挤出去的那条点了也要能跳；
    只给 uid 而名单里没有的，记一行日志、返回 False（调用方据此提示）。"""
    config, center, service, events = world
    config.set(nc.CONFIG_KEY, {**nc.normalize(None), "keep": 5})
    center.items = [_notice(uid, created=uid) for uid in range(1, 11)]
    service.poll()
    center.items = [_notice(uid, created=uid) for uid in range(8, 11)]        # 用户在 Windows 那边划掉了前 7 条
    service.poll()
    assert [n.uid for n in service.notices] == [10, 9, 8, 7, 6], "一共留 5 条：划掉的只留得下最新两条"
    forgotten = _notice(3, created=3)
    assert service.notice(3) is None
    assert service.activate(forgotten) is True
    assert center.activated == [3] and events[-1] == ("done", 3, "activated")
    with caplog.at_level("INFO", logger="pet.notification_service"):
        assert service.activate(3) is False, "只给 uid 时名单里没有就不跳"
    assert any("uid=3" in record.getMessage() for record in caplog.records), "静默丢弃过一次，现在要留痕"


def test_disabling_in_config_stops_polling_and_forgets_the_notices(world):
    config, center, service, events = world
    center.items = [_notice(1, 10)]
    service.poll()
    assert service.enabled and service._timer.isActive()
    config.set("notifications", {"enabled": False})
    service.apply_settings()
    assert not service.enabled and not service._timer.isActive()
    assert service.notices == []
    assert not service.poll(), "关着时 poll 什么也不做"
    config.set("notifications", {"enabled": True, "poll_seconds": 7})
    service.apply_settings()
    assert service._timer.isActive() and service._timer.interval() == 7000
    assert [n.uid for n in service.notices] == [1], "重新打开立刻读了一轮"


def test_late_results_from_a_stopped_round_are_ignored(tmp_path, monkeypatch):
    monkeypatch.setattr(nc, "available", lambda: True)
    pending = []
    service = NotificationService(Config(tmp_path), read=lambda fragments, want_logos=(), known=(): ([_notice(1)], {}),
                                  spawn=pending.append)
    service.apply_settings()
    assert service.busy and len(pending) == 1
    service.stop()
    pending[0]()                       # 线程这时才回来
    assert service.notices == [] and not service.busy


def test_read_failures_do_not_poison_the_service(tmp_path, monkeypatch):
    monkeypatch.setattr(nc, "available", lambda: True)

    def read(fragments, want_logos=(), known=()):
        raise RuntimeError("winrt hiccup")

    service = NotificationService(Config(tmp_path), read=read, spawn=lambda target: target())
    service.apply_settings()
    assert not service.busy and service.notices == []
    assert service.poll(), "下一轮照常发起"


def test_one_failed_read_of_the_real_reader_changes_nothing(tmp_path, monkeypatch):
    """真的 ``read_toasts`` 出错：这一轮作废——名单不动、也不算「第一轮」（否则下一轮把积压全弹出来）。"""
    results = [OSError("winrt hiccup"), ([_notice(1), _notice(2)], {}), OSError("again"), ([_notice(1), _notice(2)], {})]

    async def read(fragments, want_logos, known):
        if want_logos:
            return results_now[0]
        results_now[:] = [results.pop(0)]
        if isinstance(results_now[0], Exception):
            raise results_now[0]
        return results_now[0]

    results_now: list = []
    monkeypatch.setattr(nc, "_import_winrt", lambda: ("listener", "status", "kinds"))
    monkeypatch.setattr(nc, "_read_async", read)
    monkeypatch.setattr(nc, "with_launch", lambda notices: notices)
    service = NotificationService(Config(tmp_path), spawn=lambda target: target())
    arrived = []
    service.arrived.connect(arrived.append)
    service.apply_settings()                     # 第一轮就失败
    service.poll()
    assert [n.uid for n in service.notices] == [2, 1] and arrived == [], "第一次读成的那轮才是积压"
    service.poll()                               # 又失败一次
    assert [n.in_center for n in service.notices] == [True, True], "没读到不等于通知中心里没有了"
    service.stop()


def test_the_first_read_after_start_waits_one_interval(tmp_path, monkeypatch):
    monkeypatch.setattr(nc, "available", lambda: True)
    center = FakeCenter()
    service = NotificationService(Config(tmp_path), read=center.read, spawn=lambda target: target())
    service.start()
    assert center.logo_requests == [] and service._timer.isActive(), "启动时不抢时间：第一次等定时器到点"
    service._timer.timeout.emit()
    assert center.logo_requests == [set()]
    service.stop()


def test_unavailable_platform_means_never_enabled(tmp_path, monkeypatch):
    monkeypatch.setattr(nc, "available", lambda: False)
    service = NotificationService(Config(tmp_path), read=lambda *a, **k: ([], {}), spawn=lambda target: target())
    service.start()
    assert not service.enabled and not service._timer.isActive()


def test_arrived_reports_new_notices_oldest_first_but_not_the_startup_backlog(tmp_path, monkeypatch):
    monkeypatch.setattr(nc, "available", lambda: True)
    center = FakeCenter()
    center.items = [_notice(1, 10), _notice(2, 20)]          # 启动前就在通知中心里的
    service = NotificationService(Config(tmp_path), read=center.read, activate=center.activate,
                                  spawn=lambda target: target())
    arrived = []
    service.arrived.connect(lambda notices: arrived.append([n.uid for n in notices]))
    service.apply_settings()
    assert arrived == [] and len(service.notices) == 2, "积压的记下来，但不弹"
    center.items = [_notice(1, 10), _notice(2, 20), _notice(4, 40), _notice(3, 30)]
    service.poll()
    assert arrived == [[3, 4]], "旧的先弹，最新的最后弹（落在最靠角的位置）"
    service.poll()
    assert arrived == [[3, 4]], "没新的不发"
    service.stop()


def test_arrived_baseline_resets_when_turned_off_and_on(world):
    config, center, service, events = world
    arrived = []
    service.arrived.connect(lambda notices: arrived.append([n.uid for n in notices]))
    center.items = [_notice(1, 10)]
    service.poll()
    assert arrived == [[1]]
    config.set(nc.CONFIG_KEY, {**nc.normalize(None), "enabled": False})
    service.apply_settings()
    center.items = [_notice(1, 10), _notice(2, 20)]
    config.set(nc.CONFIG_KEY, nc.normalize(None))
    service.apply_settings()
    assert arrived == [[1]], "重新打开时通知中心里已有的算积压"
