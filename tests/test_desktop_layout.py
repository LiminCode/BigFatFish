# -*- coding: utf-8 -*-
"""桌面布局的纯逻辑：规则归一化、匹配、分配、计划、保存布局、提醒、启动后的监视。"""
from __future__ import annotations

import pytest

from pet import desktop_layout as dl

IDS = ["d1", "d2", "d3", "d4"]
NAMES = ["主桌面", "Ops", "Lab", "桌面 4"]


def _settings(rules, desktops=NAMES, **extra):
    return dl.normalize({"desktops": list(desktops), "rules": rules, **extra})


def _w(hwnd, process, title, desktop="d1", pinned=False):
    return dl.Window(hwnd, process, title, desktop, pinned)


def test_normalize_defaults_and_cleans_rules():
    assert dl.normalize(None) == {"restore_on_startup": True, "watch_minutes": 5, "launch_missing": False,
                                  "desktops": [], "rules": []}
    got = dl.normalize({"watch_minutes": 99, "desktops": [" A ", "", 3], "launch_missing": "yes",
                        "rules": [{"desktop": "A", "process": "Code.exe", "title": " acme-core "},
                                  {"desktop": "A", "process": "  "},
                                  {"process": "slack", "pin": True},
                                  {"desktop": "A", "process": "chrome", "title_contains": "Alerts"},
                                  "junk"]})
    assert got["watch_minutes"] == 30 and got["desktops"] == ["A"] and got["launch_missing"] is False
    assert got["rules"] == [
        {"desktop": "A", "process": "Code", "title": "acme-core", "vscode_uri": "", "launch": ""},
        {"desktop": "*", "process": "slack", "title": "", "vscode_uri": "", "launch": ""},
        {"desktop": "A", "process": "chrome", "title": "Alerts", "vscode_uri": "", "launch": ""},
    ]


def test_vscode_rules_match_by_folder_prefix_and_never_cross_match():
    rule = _settings([{"desktop": "Ops", "process": "Code", "title": "acme-core"}])["rules"][0]
    assert dl.matches(rule, _w(1, "Code", "acme-core [WSL: Ubuntu-24.04] - main.py"))
    assert dl.matches(rule, _w(1, "Code", "acme-core [WSL: Ubuntu-24.04]")), "远程还没连上时只有文件夹那一段"
    assert dl.matches(rule, _w(1, "Code", "acme-core - README.md"))
    assert dl.matches(rule, _w(1, "code", "acme-core")), "进程名不分大小写"
    assert not dl.matches(rule, _w(1, "Code", "acme-core-v2 [WSL: Ubuntu-24.04]"))
    assert not dl.matches(rule, _w(1, "Code", "old acme-core [WSL: Ubuntu-24.04]"))
    assert not dl.matches(rule, _w(1, "Code", "Welcome"))
    assert not dl.matches(rule, _w(1, "chrome", "acme-core"))


def test_plain_rules_match_by_substring_or_regex():
    rules = _settings([{"desktop": "Ops", "process": "chrome", "title": "alerts"},
                       {"desktop": "Ops", "process": "WindowsTerminal", "title": "re:^ubuntu-\\d"},
                       {"desktop": "Ops", "process": "Docker Desktop"},
                       {"desktop": "Ops", "process": "x", "title": "re:("}])["rules"]
    assert dl.matches(rules[0], _w(1, "chrome", "Team Alerts - Google Chrome"))
    assert dl.matches(rules[1], _w(1, "WindowsTerminal", "Ubuntu-24.04"))
    assert not dl.matches(rules[1], _w(1, "WindowsTerminal", "my Ubuntu-24.04"))
    assert dl.matches(rules[2], _w(1, "Docker Desktop", "anything"))
    assert not dl.matches(rules[3], _w(1, "x", "(")), "写坏的正则认不出任何窗口，不抛"


def test_first_matching_rule_wins_and_unmatched_windows_are_left_alone():
    settings = _settings([{"desktop": "Ops", "process": "chrome", "title": "Alerts"},
                          {"desktop": "Lab", "process": "chrome"}])
    windows = [_w(1, "chrome", "Alerts - Google Chrome"), _w(2, "chrome", "New Tab - Google Chrome"), _w(3, "notepad", "x")]
    result = dl.plan(windows, settings, IDS)
    assert [(w.hwnd, t) for w, t in result.moves] == [(1, 1), (2, 2)]
    assert 3 not in result.claims


def test_identical_rules_take_one_window_each_and_keep_windows_already_in_place():
    settings = _settings([{"desktop": "Ops", "process": "WindowsTerminal", "title": "Ubuntu-24.04"},
                          {"desktop": "Lab", "process": "WindowsTerminal", "title": "Ubuntu-24.04"}])
    # 第二个终端已经在 Lab 上：它归第二条，第一个终端归第一条（挪到 Ops），不会两个对调
    windows = [_w(1, "WindowsTerminal", "Ubuntu-24.04", "d1"), _w(2, "WindowsTerminal", "Ubuntu-24.04", "d3")]
    result = dl.plan(windows, settings, IDS)
    assert result.claims == {2: 1, 1: 0}
    assert [(w.hwnd, t) for w, t in result.moves] == [(1, 1)]
    # 都在第一个桌面（刚登录）：按出现的先后分
    fresh = [_w(5, "WindowsTerminal", "Ubuntu-24.04"), _w(6, "WindowsTerminal", "Ubuntu-24.04")]
    assert [(w.hwnd, t) for w, t in dl.plan(fresh, settings, IDS).moves] == [(5, 1), (6, 2)]
    # 第三个多出来的归这一组第一条
    extra = fresh + [_w(7, "WindowsTerminal", "Ubuntu-24.04")]
    assert dl.plan(extra, settings, IDS).claims[7] == 0


def test_plan_pins_reports_missing_rules_and_unknown_desktops():
    settings = _settings([{"desktop": "*", "process": "slack"},
                          {"desktop": "Nowhere", "process": "notepad"},
                          {"desktop": "Lab", "process": "Termius"}])
    windows = [_w(1, "slack", "Slack", "pinned-id"), _w(2, "notepad", "a"), _w(3, "slack", "Slack 2", pinned=True)]
    result = dl.plan(windows, settings, IDS)
    assert [w.hwnd for w in result.pins] == [1] and [w.hwnd for w in result.placed] == [3]
    assert result.unknown == [1] and result.missing == [2] and result.moves == []


def test_pinned_window_matched_by_a_desktop_rule_is_moved_back_onto_that_desktop():
    settings = _settings([{"desktop": "Ops", "process": "notepad"}])
    result = dl.plan([_w(1, "notepad", "a", "d2", pinned=True)], settings, IDS)
    assert [(w.hwnd, t) for w, t in result.moves] == [(1, 1)]


def test_desktop_ops_create_missing_and_rename_but_leave_default_names_alone():
    assert dl.desktop_ops(["", "Ops", "Lab"], ["主桌面", "Ops", "Lab", "桌面 4", "Docs"]) == (2, [(0, "主桌面"), (4, "Docs")])
    assert dl.desktop_ops(["", "", ""], ["Desktop 1", "桌面 2"]) == (0, [])
    assert dl.is_default_name("桌面 12") and dl.is_default_name("desktop 3") and not dl.is_default_name("Ops")


def test_vscode_workspaces_come_from_storage_json():
    storage = {"windowsState": {
        "lastActiveWindow": {"folder": "vscode-remote://wsl%2Bubuntu-24.04/home/dev/Github/acme-core"},
        "openedWindows": [
            {"folder": "vscode-remote://wsl%2Bubuntu-24.04/home/dev/Github/acme-core"},
            {"workspaceIdentifier": {"id": "x", "configURIPath": "vscode-remote://wsl%2Bubuntu-24.04/home/dev/team-tools.code-workspace"}},
            {"workspaceIdentifier": {"id": "y", "configURIPath": "file:///c%3A/Users/dev/AppData/Roaming/Code/Workspaces/1/workspace.json"}},
            {"folder": "file:///c%3A/Users/dev/my%20notes"},
            {"folder": "vscode-remote://ssh-remote%2Bbox/srv/lab"},
            {"backupPath": "nothing"},
        ]}}
    got = dl.vscode_workspaces(storage)
    assert [w.label for w in got] == ["acme-core", "team-tools (Workspace)", "my notes", "lab"], "没存过的工作区关掉就没了：记了也开不回来"
    window = _w(1, "Code", "team-tools (Workspace) [WSL: Ubuntu-24.04] - a.py")
    assert dl.draft(window, "Ops", got)["vscode_uri"].endswith("/team-tools.code-workspace"), "「启动没出现的」靠这个地址"
    assert dl.vscode_workspaces({"junk": 1}) == [] and dl.vscode_workspaces(None) == []


def test_vscode_label_reads_the_folder_part_of_the_title():
    assert dl.vscode_label("acme-core [WSL: Ubuntu-24.04] - main.py") == "acme-core"
    assert dl.vscode_label("team-tools (Workspace) [WSL: Ubuntu-24.04] - a.py") == "team-tools (Workspace)"
    assert dl.vscode_label("notes - todo.md") == "notes"
    assert dl.vscode_label("Welcome") == "" and dl.vscode_label("Welcome - Visual Studio Code") == ""


def test_a_local_folder_window_without_an_open_editor_is_drafted_from_vscodes_own_list():
    known = [dl.Workspace("file:///c%3A/notes", "notes"), dl.Workspace("file:///c%3A/a%20-%20b", "a - b")]
    assert dl.draft(_w(1, "Code", "notes"), "Ops", known)["vscode_uri"] == "file:///c%3A/notes"
    assert dl.draft(_w(1, "Code", "a - b - x.py"), "Ops", known)["title"] == "a - b", "名字里带分隔符的按清单里的名字"
    assert dl.draft(_w(1, "Code", "Welcome"), "Ops", known) is None


@pytest.mark.parametrize("title", ["Re: budget (Q4) - Mail", "re: budget (Q4) - Mail"])
def test_a_drafted_rule_for_a_reply_title_recognises_its_own_window(title):
    window = _w(1, "outlook", title)
    assert dl.matches(dl.draft(window, "Ops", []), window)


def test_open_args_pick_folder_or_workspace_flag():
    assert dl.vscode_open_args("code", "vscode-remote://wsl%2Bu/home/a") == ["code", "--folder-uri", "vscode-remote://wsl%2Bu/home/a"]
    assert dl.vscode_open_args("code", "file:///c%3A/w.code-workspace")[1] == "--file-uri"


def _snapshot():
    storage = {"windowsState": {"openedWindows": [
        {"folder": "vscode-remote://wsl%2Bubuntu-24.04/home/dev/Github/acme-core"},
        {"folder": "vscode-remote://wsl%2Bubuntu-24.04/home/dev/Github/acme-cli"}]}}
    windows = [
        _w(1, "Code", "acme-core [WSL: Ubuntu-24.04] - main.py", "d2"),
        _w(2, "Code", "acme-cli [WSL: Ubuntu-24.04] - x.go", "d3"),
        _w(3, "Code", "Welcome", "d4"),
        _w(4, "chrome", "Team Alerts - Google Chrome", "d2"),
        _w(5, "slack", "Slack | general", "all", pinned=True),
        _w(6, "Docker Desktop", "Docker Desktop", "d3"),
        _w(7, "notepad", "untitled", "gone"),
    ]
    return windows, dl.vscode_workspaces(storage)


def test_save_drafts_rules_for_every_window_it_can_describe():
    windows, workspaces = _snapshot()
    saved = dl.save(dl.normalize({}), windows, ["", "Ops", "Lab", ""], IDS, workspaces, lambda n: f"桌面 {n}")
    assert saved.settings["desktops"] == ["桌面 1", "Ops", "Lab", "桌面 4"]
    assert [(r["desktop"], r["process"], r["title"], r["vscode_uri"]) for r in saved.settings["rules"]] == [
        ("Ops", "Code", "acme-core", "vscode-remote://wsl%2Bubuntu-24.04/home/dev/Github/acme-core"),
        ("Lab", "Code", "acme-cli", "vscode-remote://wsl%2Bubuntu-24.04/home/dev/Github/acme-cli"),
        ("Ops", "chrome", "Team Alerts", ""),
        ("*", "slack", "", ""),
        ("Lab", "Docker Desktop", "Docker Desktop", ""),
    ]
    assert (saved.added, saved.updated, saved.skipped) == (5, 0, 2), "Welcome 和读不到桌面的窗口不起草"
    again = dl.save(saved.settings, windows, ["", "Ops", "Lab", ""], IDS, workspaces, lambda n: f"桌面 {n}")
    assert again.settings == saved.settings and again.added == 0, "再存一次不会多出重复的规则"


def test_a_pinned_window_of_a_process_with_unpinned_windows_keeps_its_title():
    """一个 Chrome 用户配置被钉在所有桌面、另一个没有：钉住那条规则要带标题，不然会把所有 Chrome 窗口都钉住。"""
    windows = [_w(1, "chrome", "Alerts - Google Chrome", pinned=True), _w(2, "chrome", "News - Google Chrome", "d1")]
    rules = dl.save(dl.normalize({}), windows, ["", ""], IDS[:2], [], lambda n: f"桌面 {n}").settings["rules"]
    assert [(r["desktop"], r["title"]) for r in rules] == [("*", "Alerts"), ("桌面 1", "News")]


def test_save_updates_where_known_windows_live_but_keeps_your_edits():
    windows, workspaces = _snapshot()
    edited = _settings([{"desktop": "Lab", "process": "Code", "title": "acme-core", "launch": "keep-me"},
                        {"desktop": "Ops", "process": "Termius", "launch": "C:/t.exe"}])
    saved = dl.save(edited, windows, ["主桌面", "Ops", "Lab", ""], IDS, workspaces, lambda n: f"桌面 {n}")
    first = saved.settings["rules"][0]
    assert first["desktop"] == "Ops" and first["launch"] == "keep-me" and first["vscode_uri"] == "", "只改「放哪」"
    assert saved.settings["rules"][1]["desktop"] == "Ops", "此刻没开的程序，规则原样留着"
    assert saved.updated == 1 and saved.settings["desktops"][0] == "主桌面"
    added = dl.save(edited, windows, ["主桌面", "Ops", "Lab", ""], IDS, workspaces, lambda n: f"桌面 {n}", update=False)
    assert added.settings["rules"][0]["desktop"] == "Lab" and added.updated == 0, "「从当前窗口添加」不动已有的规则"
    assert added.settings["desktops"] == NAMES, "添加时桌面名字表照旧"


def test_saving_after_a_desktop_was_renamed_carries_the_rules_of_closed_programs_along():
    old = _settings([{"desktop": "Ops", "process": "Termius"}, {"desktop": "Lab", "process": "notepad"}])
    renamed = dl.save(old, [], ["主桌面", "Ops 2", "Lab", ""], IDS, [], lambda n: f"桌面 {n}")
    assert [r["desktop"] for r in renamed.settings["rules"]] == ["Ops 2", "Lab"] and renamed.updated == 1
    assert dl.warnings(renamed.settings) == []
    removed = dl.save(old, [], ["主桌面", "Lab", "Docs"], IDS[:3], [], lambda n: f"桌面 {n}")
    assert [r["desktop"] for r in removed.settings["rules"]] == ["Ops", "Lab"], "删掉一个桌面、后面的往前挪，不是改名"


def test_warnings_flag_same_folder_names_unknown_desktops_and_browser_titles():
    settings = _settings([{"desktop": "Ops", "process": "Code", "title": "api", "vscode_uri": "vscode-remote://a/x/api"},
                          {"desktop": "Lab", "process": "Code", "title": "api", "vscode_uri": "vscode-remote://a/y/api"},
                          {"desktop": "Mars", "process": "notepad"},
                          {"desktop": "Ops", "process": "chrome", "title": "Alerts"}])
    assert dl.warnings(settings) == [("same_label", "api"), ("unknown_desktop", "Mars"), ("browser", "")]
    assert dl.warnings(_settings([{"desktop": "*", "process": "slack"}])) == []


def test_watch_moves_each_window_once_as_it_appears_and_then_leaves_it_alone():
    settings = _settings([{"desktop": "Ops", "process": "Code", "title": "acme-core",
                           "vscode_uri": "vscode-remote://wsl%2Bu/home/acme-core"},
                          {"desktop": "Lab", "process": "Termius", "launch": "C:/Termius.exe"},
                          {"desktop": "*", "process": "slack"}], launch_missing=True)
    watch = dl.Watch(settings, started=1000.0, launch_after=60)
    moves, pins, launches = watch.step([_w(9, "slack", "Slack")], IDS, 1003.0)
    assert moves == [] and [w.hwnd for w in pins] == [9] and launches == []
    # VS Code 先出一个只有文件夹名的标题，再变：认过一次就不再管，用户自己挪走也不抢回来
    moves, _pins, _l = watch.step([_w(9, "slack", "Slack", pinned=True), _w(1, "Code", "acme-core [WSL: Ubuntu-24.04]")], IDS, 1006.0)
    assert [(w.hwnd, t) for w, t in moves] == [(1, 1)]
    moves, pins, _l = watch.step([_w(9, "slack", "Slack", pinned=True), _w(1, "Code", "acme-core [WSL: Ubuntu-24.04] - a.py", "d4")],
                                 IDS, 1009.0)
    assert moves == [] and pins == []
    # 过了 launch_after，Termius 还没出现：启动一次，只一次
    _m, _p, launches = watch.step([], IDS, 1061.0)
    assert launches == [1]
    assert watch.step([], IDS, 1065.0)[2] == []
    assert not watch.done(1299.0) and watch.done(1300.0)


def test_watch_does_not_launch_unless_asked():
    settings = _settings([{"desktop": "Lab", "process": "Termius", "launch": "C:/Termius.exe"}])
    watch = dl.Watch(settings, started=0.0, launch_after=1)
    assert watch.step([], IDS, 100.0)[2] == []
