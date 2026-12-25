# -*- coding: utf-8 -*-
"""桌面布局的 Qt 侧：保存 / 立即恢复 / 启动后的监视在后台线程跑、结果经排队信号回界面线程；挪不了的 Windows 上降级成只读。

纪律：Win32 换成一个假的「桌面世界」（窗口在哪个桌面、帮手挪了就改它）；真的事件循环、真的后台线程；样例名字是虚构的。
"""
from __future__ import annotations

import os
import threading
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

from pet import desktop_layout as dl
from pet import desktop_layout_backend as backend
from pet.config import Config
from pet.desktop_layout_service import DesktopLayoutService, Report

app = QApplication.instance() or QApplication([])


def _wait(predicate, budget=10.0):
    deadline = time.monotonic() + budget
    while not predicate() and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.01)
    return predicate()


class World:
    """假的虚拟桌面：几个桌面、几个窗口；帮手的命令照着改它。``broken_ids`` 里的窗口挪不动（模拟别的权限级别的窗口）。"""

    def __init__(self):
        self.desktops = [backend.Desktop("d1", ""), backend.Desktop("d2", "Ops"), backend.Desktop("d3", "")]
        self.windows: list[dl.Window] = []
        self.broken_ids: set[int] = set()
        self.calls: list[tuple] = []
        self.thread_names: set[str] = set()

    def read_windows(self):
        self.thread_names.add(threading.current_thread().name)
        return list(self.windows)

    def read_desktops(self):
        return list(self.desktops)

    def put(self, hwnd, desktop=None, pinned=None):
        self.windows = [dl.Window(w.hwnd, w.process, w.title, desktop if desktop is not None else w.desktop,
                                  pinned if pinned is not None else w.pinned) if w.hwnd == hwnd else w for w in self.windows]


class FakeHelper:
    def __init__(self, world: World):
        self.world = world

    def move(self, moves, pins):
        self.world.calls.append(("move", tuple(moves), tuple(pins)))
        for hwnd, index in moves:
            if hwnd not in self.world.broken_ids:
                self.world.put(hwnd, self.world.desktops[index].id, False)
        for hwnd in pins:
            self.world.put(hwnd, "", True)
        return backend.Result(True)

    def unpin(self, hwnds):
        self.world.calls.append(("unpin", tuple(hwnds)))
        return backend.Result(True)

    def create(self, names):
        self.world.calls.append(("create", tuple(names)))
        for name in names:
            self.world.desktops.append(backend.Desktop(f"d{len(self.world.desktops) + 1}", name))
        return backend.Result(True)

    def rename(self, renames):
        self.world.calls.append(("rename", tuple(renames)))
        for index, name in renames:
            self.world.desktops[index] = backend.Desktop(self.world.desktops[index].id, name)
        return backend.Result(True)


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


RULES = [{"desktop": "Ops", "process": "Code", "title": "acme-core", "vscode_uri": "vscode-remote://wsl%2Bu/home/acme-core"},
         {"desktop": "Lab", "process": "Docker Desktop"},
         {"desktop": "*", "process": "slack"},
         {"desktop": "Ops", "process": "Termius", "launch": "C:/Apps/Termius.exe"}]


@pytest.fixture
def setup(tmp_path):
    world = World()
    world.windows = [dl.Window(1, "Code", "acme-core [WSL: Ubuntu-24.04] - a.py", "d1"),
                     dl.Window(2, "Docker Desktop", "Containers - Docker Desktop", "d1"),
                     dl.Window(3, "slack", "Slack", "d1"),
                     dl.Window(4, "notepad", "untitled", "d1")]
    config = Config(base=tmp_path / "cfg")
    config.set(dl.CONFIG_KEY, {"desktops": ["主桌面", "Ops", "Lab", "Docs"], "rules": RULES})
    probes = []
    launched = []
    clock = Clock()

    def probe(can_move=True):
        def run():
            probes.append(threading.current_thread().name)
            return backend.Backend(FakeHelper(world) if can_move else None, "" if can_move else "helper counted None",
                                   read_windows=world.read_windows, read_desktops=world.read_desktops)
        return run

    def make(can_move=True, **extra):
        service = DesktopLayoutService(config, probe=probe(can_move), clock=clock, windows=world.read_windows,
                                       desktops=world.read_desktops, start_app=lambda rule: launched.append(rule["process"]) or True,
                                       default_name=lambda n: f"桌面 {n}", workspaces=lambda: [], **extra)
        events = []
        service.started.connect(lambda manual: events.append(("started", manual)))
        service.finished.connect(lambda report, manual: events.append(("finished", report, manual)))
        service.saved.connect(lambda saved, update: events.append(("saved", saved, update)))
        service.unsupported.connect(lambda reason: events.append(("unsupported", reason)))
        return service, events

    return world, config, make, probes, launched, clock


def test_restore_now_runs_off_the_gui_thread_and_moves_windows_back(setup):
    world, _config, make, probes, _launched, _clock = setup
    service, events = make()
    assert service.restore_now() == "started" and service.busy
    assert service.restore_now() == "busy"
    assert _wait(lambda: any(e[0] == "finished" for e in events))
    report = events[-1][1]
    assert threading.main_thread().name not in probes and probes, "编译 / 试帮手在后台线程上"
    assert "MainThread" not in world.thread_names, "读窗口也在后台线程上"
    assert world.calls[:2] == [("create", ("Docs",)), ("rename", ((0, "主桌面"), (2, "Lab")))], "补齐桌面：建一个、改两个名"
    assert {w.hwnd: (w.desktop, w.pinned) for w in world.windows} == {1: ("d2", False), 2: ("d3", False), 3: ("", True), 4: ("d1", False)}
    assert (report.state, report.moved, report.pinned, report.created, report.renamed) == ("ok", 2, 1, 1, 2)
    assert report.missing == ["Termius"], "没开的程序报「没出现」，立即恢复不替你启动"
    assert events[0] == ("started", True) and events[-1][2] is True and not service.busy


def test_a_move_that_does_not_stick_is_reported_as_failed(setup):
    world, _config, make, *_rest = setup
    world.broken_ids = {2}
    service, events = make()
    service.restore_now()
    assert _wait(lambda: any(e[0] == "finished" for e in events))
    report = events[-1][1]
    assert report.state == "failed" and report.failed == ["Docker Desktop"] and report.moved == 1


def test_unsupported_windows_degrades_to_read_only_and_says_so_once_per_try(setup):
    world, _config, make, *_rest = setup
    service, events = make(can_move=False)
    service.restore_now()
    assert _wait(lambda: any(e[0] == "finished" for e in events))
    assert events[-1][1].state == "skipped" and world.calls == [], "一个窗口都不碰"
    assert [e[0] for e in events] == ["started", "finished"], "手点的结果里已经说了，不再另冒一次"
    service.save_now()
    assert _wait(lambda: any(e[0] == "saved" for e in events))
    assert events[-1][1] is not None, "保存是只读的，照样能用"


def test_the_startup_watch_says_once_that_this_windows_cannot_move_windows(setup):
    _world, _config, make, *_rest = setup
    service, events = make(can_move=False)
    service.TICK_MS = 20
    for count in (1, 2):
        assert service.begin_watch()
        assert _wait(lambda: sum(e[0] == "finished" for e in events) == count)
    assert [e for e in events if e[0] == "unsupported"] == [("unsupported", "helper counted None")]


def test_a_helper_that_failed_right_after_login_is_tried_again_on_the_next_restore(setup):
    """刚登录时资源管理器 / 编译器可能还没就绪：那一次没试成，不等于这台 Windows 挪不了。"""
    world, _config, make, *_rest = setup
    ready = []

    def probe():
        ok = bool(ready)
        return backend.Backend(FakeHelper(world) if ok else None, "" if ok else "csc: timed out",
                               read_windows=world.read_windows, read_desktops=world.read_desktops)

    service, events = make()
    service._probe = probe
    service.restore_now()
    assert _wait(lambda: any(e[0] == "finished" for e in events)) and events[-1][1].state == "skipped"
    ready.append(True)
    service.restore_now()
    assert _wait(lambda: sum(e[0] == "finished" for e in events) == 2)
    assert events[-1][1].state == "ok" and world.windows[0].desktop == "d2"


def test_save_now_drafts_rules_from_live_windows_without_touching_config(setup):
    world, config, make, probes, *_rest = setup
    config.set(dl.CONFIG_KEY, {})
    service, events = make()
    assert service.save_now() == "started"
    assert _wait(lambda: any(e[0] == "saved" for e in events))
    saved, update = events[-1][1], events[-1][2]
    assert update is True and probes == [], "保存不编译帮手"
    assert saved.settings["desktops"] == ["桌面 1", "Ops", "桌面 3"]
    assert [r["process"] for r in saved.settings["rules"]] == ["Code", "Docker Desktop", "slack", "notepad"]
    assert dl.normalize(config.get(dl.CONFIG_KEY))["rules"] == [], "写配置是应用的事（界面线程上），服务只交出结果"
    assert service.restore_now() == "empty"


def test_startup_watch_places_windows_as_they_appear_then_records_one_run(setup):
    world, config, make, _probes, launched, clock = setup
    config.set(dl.CONFIG_KEY, {"desktops": ["主桌面", "Ops", "Lab"], "rules": RULES, "watch_minutes": 2, "launch_missing": True})
    world.windows = [dl.Window(3, "slack", "Slack", "d1")]
    service, events = make()
    service.TICK_MS = 20
    assert service.begin_watch() and service.watching
    assert _wait(lambda: any(c[0] == "move" for c in world.calls))
    world.windows.append(dl.Window(1, "Code", "acme-core [WSL: Ubuntu-24.04]", "d1"))
    assert _wait(lambda: world.windows[1].desktop == "d2"), "VS Code 晚冒出来，冒出来就放好"
    world.put(1, "d1")                                                      # 用户自己挪回去：不抢
    clock.now += 100                                                         # 过了 90 秒：Termius 还没出现 → 启动一次
    assert _wait(lambda: launched == ["Termius"])
    clock.now += 200                                                         # 看完两分钟
    assert _wait(lambda: any(e[0] == "finished" for e in events))
    report = events[-1][1]
    assert world.windows[1].desktop == "d1", "认过的窗口用户挪走了，监视不跟你抢"
    assert (report.kind, report.state, report.moved, report.pinned, report.launched) == ("watch", "ok", 1, 1, ["Termius"])
    assert report.missing == ["Docker Desktop", "Termius"], "启动了但两分钟里没出现的，照样算没出现"
    assert events[0] == ("started", False) and events[-1][2] is False and not service.watching


def test_start_only_watches_when_enabled_and_there_are_rules(setup, monkeypatch):
    _world, config, make, *_rest = setup
    fired = []
    monkeypatch.setattr("pet.desktop_layout_service.QTimer.singleShot", lambda ms, fn: fired.append(ms))
    service, _events = make()
    service.start()
    config.set(dl.CONFIG_KEY, {"desktops": ["A"], "rules": RULES, "restore_on_startup": False})
    service.start()
    config.set(dl.CONFIG_KEY, {})
    service.start()
    assert fired == [DesktopLayoutService.STARTUP_DELAY_MS]


def test_report_names_rules_the_way_people_recognise_them():
    from pet.desktop_layout_service import rule_name

    rules = dl.normalize({"rules": RULES + [{"desktop": "Ops", "process": "chrome", "title": "Alerts"}]})["rules"]
    assert [rule_name(r) for r in rules] == ["acme-core", "Docker Desktop", "slack", "Termius", "chrome · Alerts"]
    assert Report().ok and not Report(state="skipped").ok
