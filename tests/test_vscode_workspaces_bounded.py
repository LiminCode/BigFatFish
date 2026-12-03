# -*- coding: utf-8 -*-
"""右键菜单「VS Code 工作区」的清单要读 WSL 里的文件：WSL 卡住时一次读要等一两分钟。菜单是在界面线程上建的，不能跟着等。

纪律：用事件同步，不用固定的 sleep；等待都给宽预算（CI 的机器慢）。不读真实的 VS Code 数据目录，不碰 WSL。
"""
from __future__ import annotations

import threading
import time

import pytest

from pet import vscode_workspaces as vw
from pet.vscode_workspaces import WorkspaceEntry

WIDE = 20.0                 # 「应该很快发生」的事最多等这么久
BUDGET = 0.05               # 测试里界面线程肯等的时间


def _entry(label: str) -> WorkspaceEntry:
    return WorkspaceEntry(label, "C:\\ws\\" + label)


class _Stuck:
    """一个读不完的清单：进去就停在 ``release`` 上（像读 ``\\\\wsl.localhost`` 时 WSL 不回话）。"""

    def __init__(self, result):
        self.result, self.calls = result, 0
        self.entered, self.release = threading.Event(), threading.Event()

    def __call__(self, settings):
        self.calls += 1
        self.entered.set()
        assert self.release.wait(WIDE), "测试忘了放行"
        return list(self.result)


def _until(check, what: str):
    deadline = time.monotonic() + WIDE
    while time.monotonic() < deadline:
        value = check()
        if value:
            return value
        time.sleep(0.01)
    raise AssertionError(f"等了 {WIDE} 秒也没等到：{what}")


def test_a_listing_that_finishes_in_time_is_returned_as_is():
    listing = vw.BoundedListing(lambda settings: [_entry(settings["name"])], budget=WIDE)
    assert [e.label for e in listing.get({"name": "alpha"})] == ["alpha"]
    assert [e.label for e in listing.get({"name": "beta"})] == ["beta"], "每次都重新读，不是只读一回"


def test_the_menu_does_not_wait_for_a_listing_that_hangs():
    stuck = _Stuck([_entry("late")])
    listing = vw.BoundedListing(stuck, budget=BUDGET)
    try:
        started = time.monotonic()
        assert listing.get({}) == [], "还没读成过：先给空的"
        assert time.monotonic() - started < WIDE / 2
        assert stuck.entered.is_set()
    finally:
        stuck.release.set()


def test_while_one_read_is_stuck_more_right_clicks_return_at_once_and_start_nothing():
    stuck = _Stuck([_entry("late")])
    listing = vw.BoundedListing(stuck, budget=BUDGET)
    try:
        listing.get({})
        started = time.monotonic()
        for _ in range(20):
            assert listing.get({}) == []
        assert time.monotonic() - started < 20 * BUDGET, "卡着的那一次还在路上：后面的不再各等一遍"
        assert stuck.calls == 1, "也不再各起一个线程去读"
    finally:
        stuck.release.set()


def test_the_last_good_listing_is_shown_while_the_next_read_hangs_and_the_late_result_is_kept():
    stuck = _Stuck([_entry("fresh")])
    loads = iter([lambda settings: [_entry("old")], stuck])
    listing = vw.BoundedListing(lambda settings: next(loads)(settings), budget=BUDGET)
    assert [e.label for e in listing.get({})] == ["old"]
    assert [e.label for e in listing.get({})] == ["old"], "读不完：先用上一次读成的"
    stuck.release.set()
    _until(lambda: [e.label for e in listing.peek()] == ["fresh"], "迟到的结果留给下一次右键")


def test_a_read_that_blows_up_keeps_the_last_good_listing_and_the_next_read_still_runs(caplog):
    answers = iter([[_entry("old")], RuntimeError("storage.json is broken"), [_entry("new")]])

    def load(settings):
        answer = next(answers)
        if isinstance(answer, Exception):
            raise answer
        return answer

    listing = vw.BoundedListing(load, budget=WIDE)
    assert [e.label for e in listing.get({})] == ["old"]
    assert [e.label for e in listing.get({})] == ["old"], "读坏了只是列不出新的，不能让菜单打不开"
    assert [e.label for e in listing.get({})] == ["new"]


def test_the_caller_gets_its_own_copy(caplog):
    listing = vw.BoundedListing(lambda settings: [_entry("alpha")], budget=WIDE)
    listing.get({}).clear()
    assert [e.label for e in listing.peek()] == ["alpha"]


def test_the_menu_entry_point_goes_through_the_bounded_listing(monkeypatch):
    """菜单拿清单的那个入口（``menu_entries``）：真的清单函数卡住时，它照样按时回来。"""
    stuck = _Stuck([_entry("late")])
    monkeypatch.setattr(vw, "list_workspaces", stuck)
    monkeypatch.setattr(vw, "_MENU_LISTING", vw.BoundedListing(lambda settings: vw.list_workspaces(settings), budget=BUDGET))
    try:
        started = time.monotonic()
        assert vw.menu_entries({"menu_limit": 5}) == []
        assert time.monotonic() - started < WIDE / 2
    finally:
        stuck.release.set()


@pytest.mark.parametrize("budget", [vw.MENU_BUDGET_S])
def test_the_real_budget_is_short_enough_to_feel_instant(budget):
    assert 0 < budget <= 1.0, "右键到菜单出来最多多等这么久"


def test_the_fish_menu_asks_the_bounded_entry_point():
    """右键菜单的门面不许再直接调 ``list_workspaces``：那样又回到界面线程上读 WSL。"""
    import inspect

    from pet import sprite_menu_facade

    source = inspect.getsource(sprite_menu_facade.SpriteMenuFacade.vscode_workspace_entries)
    assert "menu_entries" in source and "list_workspaces" not in source
