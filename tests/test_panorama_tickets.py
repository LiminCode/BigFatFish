# -*- coding: utf-8 -*-
"""工单页（``/report/work_tickets``）：取数的缓存、provider、页面上的动作、设置表里的那一组、全景上的磁贴，和页面脚本。

``wsl.exe`` 是换掉的（它跑的那一段另有 ``tests/test_work_tickets_agent.py``）；页面脚本在 QJSEngine 里真跑。示例数据全是虚构的。
"""
from __future__ import annotations

import json

import pytest

from pet import i18n
from pet import session_board as sb
from pet import settings_table as st
from pet import work_tickets as wt
from pet.panorama import actions, features, render, sources, tickets
from tests import panorama_samples as samples
from tests.test_panorama_page import FAKE_BROWSER, FAKE_DOM, _evaluate, engine  # noqa: F401 - engine 是 fixture

SITE = "https://example.atlassian.net"
NOW = 1_800_000_000.0
DAY = 86400.0
SID = ["0000000%d-0000-4000-8000-000000000000" % i for i in range(4)]
WSL = "claude_wsl"


@pytest.fixture(autouse=True)
def _chinese():
    i18n.set_language("zh")
    yield
    i18n.set_language("zh")


def _settings(**over) -> dict:
    return wt.normalize({"enabled": True, "site": SITE, "points_field": "customfield_10030", "done_statuses": ["Done"], **over})


def _issue(key, status="In Progress", category="indeterminate", *, subtask=False, parent=None, points=None):
    sprint = {"id": 7, "name": "Sprint 7", "state": "active", "start": "2026-01-01T12:00:00.000Z", "end": "2026-01-15T12:00:00.000Z"}
    return {"key": key, "summary": f"summary of {key}", "status": status, "category": category, "type": "Sub-task" if subtask else "Task",
            "subtask": subtask, "priority": "Medium", "updated": "2026-01-03T10:00:00.000+0000", "resolved": "", "points": points,
            "parent": {"key": parent, "summary": f"summary of {parent}", "status": "New", "category": "new", "type": "Story"} if parent else None,
            "sprints": [sprint]}


def _answer(*, state="ok", detail="") -> dict:
    ok = state == "ok"
    return {"at": NOW, "distro": "Ubuntu-24.04",
            "jira": {"state": state, "detail": detail, "seconds": 0.42, "truncated": False},
            "issues": [_issue("DEMO-11", subtask=True, parent="DEMO-3", points=3), _issue("DEMO-12", "Done", "done", subtask=True, parent="DEMO-3", points=2),
                       _issue("DEMO-20", "New", "new"), _issue("DEMO-21", "In Testing", "done")] if ok else [],
            "repo": {"state": "ok" if ok else "skipped", "root": "/home/dev/vault", "head": "abc1234", "seconds": 0.02},
            "reports": [{"path": "Sprints/Sprint 7/2026-01-09 report.md", "title": "Sprint 7 <report>", "date": "2026-01-09", "tickets": 4}] if ok else [],
            "notes": {"DEMO-11": {"total": 14, "files": [
                {"path": "Projects/alpha/2026-01-05 <kickoff> notes.md", "title": "Kickoff <b>notes</b>", "date": "2026-01-05", "hits": 2},
                {"path": "Sprints/report.md", "title": "report", "date": "2026-01-02", "hits": 1}]}} if ok else {}}


class _Wsl:
    """假的 ``run_wsl``：按顺序回几个回答（``None`` = 那边没回话），记下每次喂进去的源码。"""

    def __init__(self, *answers):
        self.answers, self.sources = list(answers), []

    def __call__(self, args, *, input_text=None, timeout=None):
        assert args == ["-e", "python3", "-"]
        self.sources.append(input_text)
        answer = self.answers.pop(0)
        return (1, "") if answer is None else (0, "noise before\n" + json.dumps(answer) + "\n")


def _session(sid, age_days, title, *, branch="main"):
    return {"agent": WSL, "session_id": sid, "cwd": "/home/dev/code/alpha", "entrypoint": "claude-vscode", "git_branch": branch, "title": title,
            "last_prompt": "", "last_reply": "", "seen": NOW - age_days * DAY, "size": 1024, "path": f"/home/dev/.claude/projects/x/{sid}.jsonl",
            "distro": "Ubuntu"}


class _Scanner:
    def __init__(self, sessions=None, *, boom=False):
        self.sessions, self.boom, self.reads = sessions or [], boom, 0

    def read(self, *, with_wsl, clients=frozenset()):
        self.reads += 1
        if self.boom:
            raise RuntimeError("transcripts changed shape")
        return {"sessions": self.sessions, "tabs": {}}


BOARD = {"wsl": True, "clients": frozenset(), "live": {(WSL, SID[0]): {"phase": "working", "since": NOW - 60}}, "decisions": {}, "workspaces": {}}


def _sessions():
    return [_session(SID[0], 0.01, "DEMO-11 fix the <parser>"), _session(SID[1], 3, "follow up", branch="feature/demo-11-retry"),
            _session(SID[2], 5, "unrelated chat"), _session(SID[3], 9, "DEMO-20 plan")]


# ───────────────────────── 取数的缓存 ─────────────────────────

def test_the_fetcher_feeds_the_agent_source_and_the_request_on_stdin_and_caches_until_the_interval():
    clock, wsl = [100.0], _Wsl(_answer(), _answer())
    fetcher = tickets.TicketFetcher(run_wsl=wsl, clock=lambda: clock[0])
    settings = _settings(refresh_seconds=60)
    first = fetcher.read(settings)
    assert first["state"] == "ok" and first["stale"] is False and len(first["answer"]["issues"]) == 4
    source = wsl.sources[0]
    assert "def tickets_agent_main(" in source and source.rstrip().endswith(")")
    assert f"tickets_agent_main({json.dumps(wt.request(settings))!r})" in source, "请求是源码里的一个字符串字面量，不经过命令行"
    clock[0] += 54
    assert fetcher.read(settings) is first and len(wsl.sources) == 1, "缓存还新：不起进程"
    clock[0] += 2
    assert fetcher.read(settings) is not first and len(wsl.sources) == 2, "比刷新间隔早几秒过期：页面按间隔叫的那一声总能取到新的"


def test_invalidate_fetches_again_at_once():
    wsl = _Wsl(_answer(), _answer())
    fetcher = tickets.TicketFetcher(run_wsl=wsl, clock=lambda: 100.0)
    fetcher.read(_settings())
    fetcher.invalidate()
    fetcher.read(_settings())
    assert len(wsl.sources) == 2


def test_when_wsl_does_not_answer_the_last_good_table_stays_and_is_marked_stale():
    wsl = _Wsl(_answer(), None)
    fetcher = tickets.TicketFetcher(run_wsl=wsl, clock=lambda: 100.0)
    good = fetcher.read(_settings())
    fetcher.invalidate()
    again = fetcher.read(_settings())
    assert again["state"] == "unavailable" and again["stale"] is True and again["jira"] is None
    assert again["answer"] is good["answer"], "一次抖动不该让整张表消失"


def test_a_jira_error_keeps_the_last_good_table_and_carries_the_error():
    wsl = _Wsl(_answer(), _answer(state="auth"))
    fetcher = tickets.TicketFetcher(run_wsl=wsl, clock=lambda: 100.0)
    good = fetcher.read(_settings())
    fetcher.invalidate()
    again = fetcher.read(_settings())
    assert again["stale"] is True and again["answer"] is good["answer"] and again["jira"]["state"] == "auth"


def test_nothing_good_yet_means_no_answer_to_show():
    assert tickets.TicketFetcher(run_wsl=_Wsl(None), clock=lambda: 1.0).read(_settings()) == \
        {"answer": None, "state": "unavailable", "stale": False, "jira": None}
    failed = tickets.TicketFetcher(run_wsl=_Wsl(_answer(state="unreachable")), clock=lambda: 1.0).read(_settings())
    assert failed["answer"] is None and failed["stale"] is False and failed["jira"]["state"] == "unreachable"


def test_changing_the_settings_drops_the_old_table_instead_of_showing_it_as_stale():
    wsl = _Wsl(_answer(), None)
    fetcher = tickets.TicketFetcher(run_wsl=wsl, clock=lambda: 100.0)
    fetcher.read(_settings())
    other = fetcher.read(_settings(jql="project = OTHER"))
    assert len(wsl.sources) == 2, "请求不一样了：不用缓存"
    assert other["answer"] is None and other["stale"] is False, "那是另一份数据：不拿旧的顶上"


def test_an_answer_that_is_not_the_agents_json_counts_as_no_answer():
    def junk(args, *, input_text=None, timeout=None):
        return 0, "Traceback (most recent call last): …"

    def explode(args, *, input_text=None, timeout=None):
        raise OSError("wsl.exe vanished")

    for run in (junk, explode, lambda *a, **k: (0, '{"not": "an answer"}')):
        assert tickets.TicketFetcher(run_wsl=run, clock=lambda: 1.0).read(_settings())["state"] == "unavailable"


# ───────────────────────── 相关的对话 ─────────────────────────

def test_conversations_are_grouped_by_the_ticket_in_their_title_or_branch_live_ones_first():
    found = tickets.sessions_by_ticket(_Scanner(_sessions()), BOARD, NOW)
    assert set(found) == {"DEMO-11", "DEMO-20"}
    assert [row["title"] for row in found["DEMO-11"]] == ["DEMO-11 fix the <parser>", "follow up"]
    first = found["DEMO-11"][0]
    assert first["key"] == f"{WSL}:{SID[0]}" and first["live"] is True and first["phase"] == "working" and first["side"] == "wsl"
    assert set(first) == {"key", "title", "side", "where", "host", "branch", "seen", "phase", "phase_text", "live", "state"}


def test_a_ticket_shows_at_most_a_handful_of_conversations():
    many = [_session("0000000%d-0000-4000-8000-00000000000%d" % (i, i), i + 1, f"DEMO-55 round {i}") for i in range(9)]
    assert len(tickets.sessions_by_ticket(_Scanner(many), {**BOARD, "live": {}}, NOW)["DEMO-55"]) == tickets.SESSIONS_PER_TICKET


def test_the_board_only_recognises_keys_with_two_or_more_digits():
    """会话看板认工单号的规矩（``session_board.ticket_of``）：数字至少两位。一位数的工单在这一页上配不到对话。"""
    assert sb.ticket_of("DEMO-5 tidy up", "main") == "" and sb.ticket_of("DEMO-55 tidy up", "main") == "DEMO-55"


def test_a_scan_that_blows_up_is_only_an_empty_column():
    assert tickets.sessions_by_ticket(_Scanner(boom=True), BOARD, NOW) == {}


# ───────────────────────── provider ─────────────────────────

def _provider(wsl, scanner, *, settings=None, has_wsl=True):
    fetcher = tickets.TicketFetcher(run_wsl=wsl, clock=lambda: 100.0)
    context = lambda: {"theme": "light", "settings": settings or _settings(), "wsl": has_wsl, "board": BOARD}  # noqa: E731
    return tickets.provider(fetcher, scanner, context, lambda work: work(), now=lambda: NOW)


def _report() -> dict:
    return _provider(_Wsl(_answer()), _Scanner(_sessions()))()


def test_the_provider_is_built_off_the_gui_thread_in_its_own_window():
    build = _provider(_Wsl(), _Scanner())
    assert build.off_gui is True and build.page == "tickets" and build.window == "app" and build.icon == "tickets-icon.svg"
    assert build.window_title() == render.report_window_title("工单")


@pytest.mark.parametrize("settings, has_wsl, state", [
    (_settings(enabled=False), True, "off"), (_settings(site=""), True, "no_site"), (_settings(), False, "no_wsl"),
])
def test_off_unset_or_no_wsl_starts_no_process_and_scans_nothing(settings, has_wsl, state):
    wsl, scanner = _Wsl(), _Scanner(_sessions())
    data = _provider(wsl, scanner, settings=settings, has_wsl=has_wsl)()
    assert (data["state"], data["available"], data["recheck"]) == (state, False, 0)
    assert data["message"] and data["groups"] == [] and data["settings_focus"] == "work_tickets"
    assert wsl.sources == [] and scanner.reads == 0


def test_the_page_data_joins_tickets_notes_and_conversations():
    data = _report()
    assert (data["state"], data["title"], data["theme"], data["stale"], data["recheck"]) == ("ok", "工单", "light", False, 120)
    assert data["jira"] == {"state": "ok", "text": "", "seconds": 0.42, "truncated": False}
    assert data["repo"] == {"state": "ok", "head": "abc1234", "text": ""}
    assert data["counts"] == {"total": 4, "doing": 2, "todo": 1, "done": 1} and data["points"] == {"total": 5.0, "done": 2.0}
    assert data["sprint"]["name"] == "Sprint 7" and data["sprint"]["days_total"] == 14
    heads = {group["head"]["key"]: group for group in data["groups"]}
    row = heads["DEMO-3"]["rows"][0]
    assert row["key"] == "DEMO-11" and row["notes"]["total"] == 14 and len(row["sessions"]) == 2
    assert row["notes"]["files"][0]["open"] == \
        "vscode://vscode-remote/wsl+Ubuntu-24.04/home/dev/vault/Projects/alpha/2026-01-05%20%3Ckickoff%3E%20notes.md"
    assert heads["DEMO-20"]["head"]["sessions"][0]["title"] == "DEMO-20 plan"
    assert (data["with_notes"], data["with_sessions"]) == (1, 2)


def test_reports_get_a_link_of_their_own_and_stay_out_of_the_tickets_notes():
    data = _report()
    assert data["reports"] == [{"path": "Sprints/Sprint 7/2026-01-09 report.md", "title": "Sprint 7 <report>", "date": "2026-01-09", "tickets": 4,
                                "open": "vscode://vscode-remote/wsl+Ubuntu-24.04/home/dev/vault/Sprints/Sprint%207/2026-01-09%20report.md"}]
    assert _provider(_Wsl(), _Scanner(), settings=_settings(enabled=False))()["reports"] == []


def test_the_request_names_the_report_folders():
    wsl = _Wsl(_answer())
    tickets.TicketFetcher(run_wsl=wsl, clock=lambda: 1.0).read(_settings(report_folders=["Sprints"]))
    assert '"report_folders": ["Sprints"]' in wsl.sources[0]


def test_no_distro_or_root_means_no_link_rather_than_a_broken_one():
    assert tickets.note_link("", "Ubuntu", "a.md") == "" and tickets.note_link("/home/dev/vault", "", "a.md") == ""
    assert tickets.note_link("/home/dev/vault/", "Ubuntu", "a b.md") == "vscode://vscode-remote/wsl+Ubuntu/home/dev/vault/a%20b.md"


@pytest.mark.parametrize("state, words", [
    ("no_credential", "凭据"), ("auth", "401"), ("forbidden", "403"), ("unreachable", "连不上"), ("bad_answer", "预期"), ("http_502", "502"),
])
def test_a_jira_failure_is_said_in_words(state, words):
    data = _provider(_Wsl(_answer(state=state)), _Scanner())()
    assert data["state"] == "ok" and data["jira"]["state"] == state and words in data["jira"]["text"]
    assert data["groups"] == [] and data["recheck"] == 120, "下一个间隔照样再试"


def test_a_bad_query_shows_what_jira_said_about_it():
    data = _provider(_Wsl(_answer(state="bad_query", detail="Field 'sprnt' does not exist.")), _Scanner())()
    assert data["jira"]["text"] == "Jira 说查询写得不对：Field 'sprnt' does not exist."


def test_wsl_not_answering_is_said_and_the_page_still_asks_again_later():
    data = _provider(_Wsl(None), _Scanner())()
    assert data["jira"] == {"state": "unavailable", "text": "WSL 那边没有回话：发行版没起来，或者里面没有 python3。", "seconds": 0.0, "truncated": False}
    assert data["recheck"] == 120 and data["fetched"] == ""


def test_a_missing_clone_is_said_next_to_the_tickets():
    answer = _answer()
    answer["repo"], answer["notes"] = {"state": "missing", "root": "/home/dev/nowhere", "head": "", "seconds": 0.0}, {}
    data = _provider(_Wsl(answer), _Scanner())()
    assert data["repo"]["state"] == "missing" and wt.DEFAULT_REPO in data["repo"]["text"] and data["counts"]["total"] == 4


# ───────────────────────── 动作 ─────────────────────────

def test_refresh_redoes_the_page_and_refetch_drops_the_cache_first():
    wsl, redone = _Wsl(_answer(), _answer()), []
    fetcher = tickets.TicketFetcher(run_wsl=wsl, clock=lambda: 100.0)
    run = tickets.ticket_action(fetcher, after=lambda: redone.append(len(wsl.sources)))
    fetcher.read(_settings())
    assert run({"op": "refresh"}) == {"op": "refresh", "state": "refreshed"}
    fetcher.read(_settings())
    assert len(wsl.sources) == 1, "refresh 不丢缓存"
    assert run({"op": "refetch"}) == {"op": "refetch", "state": "started"}
    fetcher.read(_settings())
    assert len(wsl.sources) == 2 and len(redone) == 2


@pytest.mark.parametrize("body", [{}, {"op": "delete"}, {"op": "transition", "key": "DEMO-1"}, None, "refresh"])
def test_the_action_knows_no_op_that_changes_anything(body):
    with pytest.raises(actions.ActionError) as caught:
        tickets.ticket_action(tickets.TicketFetcher(run_wsl=_Wsl()), after=lambda: None)(body)
    assert (caught.value.status, caught.value.code) == (400, "bad_op")
    assert tickets.OPS == ("refresh", "refetch")


# ───────────────────────── 设置表里的那一组 ─────────────────────────

def test_every_setting_is_declared_and_starts_off():
    group = st.group("work_tickets")
    assert {setting.id for setting in group.settings} == set(wt.normalize(None)), "normalize 给出的每一项都能在页面上改"
    assert group.zone == "work" and group.config_key == wt.CONFIG_KEY and st.values(group, None)["enabled"] is False
    assert st.group_for_config_key(wt.CONFIG_KEY) == "work_tickets"


@pytest.mark.parametrize("changes, errors", [
    ({"site": "https://example.atlassian.net/"}, []),                                   # 结尾的斜杠由功能理顺
    ({"site": ""}, []),
    ({"site": "http://example.atlassian.net"}, [{"id": "site", "code": "bad_url"}]),
    ({"site": "example.atlassian.net"}, [{"id": "site", "code": "bad_url"}]),
    ({"jql": ""}, []), ({"credential_file": ""}, []), ({"repo_dir": ""}, []), ({"sprint_field": ""}, []),   # 清空 = 用回默认
    ({"jql": "project = DEMO  AND  status != Done"}, []),
    ({"sprint_field": "custom field"}, [{"id": "sprint_field", "code": "rejected"}]),
    ({"points_field": "customfield_10030"}, []), ({"points_field": ""}, []),
    ({"points_field": "a;b"}, [{"id": "points_field", "code": "rejected"}]),
    ({"refresh_seconds": 10}, [{"id": "refresh_seconds", "code": "out_of_range"}]),
    ({"note_folders": ["Projects", "Sprints"]}, []),
    ({"note_folders": ["../outside"]}, [{"id": "note_folders", "code": "rejected"}]),
    ({"done_statuses": ["Done", "Closed"]}, []),
])
def test_a_write_is_checked_by_the_features_own_normalize(changes, errors):
    final, found = st.check_changes(st.group("work_tickets"), wt.normalize(None), changes)
    assert found == errors and (final is None) == bool(errors)


def test_clearing_a_text_setting_stores_its_default():
    final, _errors = st.check_changes(st.group("work_tickets"), _settings(jql="project = DEMO"), {"jql": ""})
    assert final["jql"] == wt.DEFAULT_JQL


def test_every_setting_has_a_title_and_a_hint_in_both_languages():
    group = st.group("work_tickets")
    keys = [key for setting in group.settings for key in (st.title_key(group, setting), st.hint_key(group, setting))]
    keys += [group.title_key, group.help, group.unavailable_text]
    for language in ("zh", "en"):
        table = i18n.table(language)
        assert [key for key in keys if not str(table.get(key) or "").strip()] == []


# ───────────────────────── 全景上的磁贴 ─────────────────────────

def test_the_tile_opens_the_page_and_draws_no_line_to_a_model_or_to_claude_code():
    graph = sources.build(samples.facts())
    tile = next(node for node in graph["nodes"] if node["id"] == "f_tickets")
    assert tile["kind"] == "link" and tile["state"] == "off" and tile["settings"] == "work_tickets"
    assert tile["face"]["body"] == {"report": "work_tickets"}
    assert [edge for edge in graph["edges"] if "f_tickets" in (edge["from"], edge["to"])] == [], "它不调模型、不经 Claude Code：不画那两种线"
    feature = next(item for item in features.FEATURES if item.id == "tickets")
    assert feature.settings({wt.CONFIG_KEY: {"enabled": True}})["enabled"] is True


# ───────────────────────── 菜单里的入口 ─────────────────────────

def _app_shell(tmp_path, monkeypatch, *, wsl=True):
    from types import SimpleNamespace

    from pet import claude_hooks
    from pet.app import AppShell
    from pet.config import Config

    monkeypatch.setattr(claude_hooks, "wsl_exe", lambda: "wsl.exe" if wsl else "")
    shell = AppShell.__new__(AppShell)
    shell.config = Config(base=tmp_path)
    rebuilt = []
    shell._overlay_shell = SimpleNamespace(refresh_page_entries=lambda: rebuilt.append(1))
    return shell, rebuilt


def test_the_menu_entry_is_there_only_while_the_page_is_on_and_follows_the_setting(tmp_path, monkeypatch):
    shell, rebuilt = _app_shell(tmp_path, monkeypatch)
    opened = []
    shell._open_report = lambda name, **_kw: opened.append(name) or True
    shell._sync_work_tickets_entry()
    assert getattr(shell._overlay_shell, "work_tickets", None) is None and rebuilt == [], "默认关着：菜单里没有这一项"
    shell.config.set(wt.CONFIG_KEY, {**wt.normalize(None), "enabled": True})
    shell._sync_work_tickets_entry()
    shell._overlay_shell.work_tickets.open_window()
    assert opened == ["work_tickets"] and rebuilt == [1], "开了：挂上入口，托盘菜单重建一遍"
    shell._sync_work_tickets_entry()
    assert rebuilt == [1], "没变就不重建"
    shell.config.set(wt.CONFIG_KEY, wt.normalize(None))
    shell._sync_work_tickets_entry()
    assert shell._overlay_shell.work_tickets is None and rebuilt == [1, 1]


def test_no_wsl_means_no_menu_entry_even_when_switched_on(tmp_path, monkeypatch):
    shell, _rebuilt = _app_shell(tmp_path, monkeypatch, wsl=False)
    shell.config.set(wt.CONFIG_KEY, {**wt.normalize(None), "enabled": True})
    shell._sync_work_tickets_entry()
    assert getattr(shell._overlay_shell, "work_tickets", None) is None


def test_the_entry_is_registered_everywhere_a_page_entry_has_to_be():
    from pet.context_menus.registry import ACTION_LABELS, MENU_ACTIONS
    from pet.context_menus.shared import PAGE_ENTRIES
    from pet.sprite_menu_facade import SpriteMenuFacade

    assert ("work_tickets", "work_tickets", "open_work_tickets", "todo") in PAGE_ENTRIES
    assert ACTION_LABELS["work_tickets"] == "工单" and MENU_ACTIONS.default_icon("work_tickets") == "todo"
    assert callable(getattr(SpriteMenuFacade, "open_work_tickets"))
    assert i18n.table("en")["menu.action.work_tickets"] == "Tickets" and i18n.table("zh")["menu.action.work_tickets"] == "工单"


# ───────────────────────── 外壳、静态文件、文字 ─────────────────────────

def test_the_shell_and_assets_are_served_and_every_string_exists_in_both_languages():
    from xml.etree import ElementTree

    shell = render.report_shell("tickets")
    assert '<script type="module" src="/tickets.js"></script>' in shell and 'id="board"' in shell and 'id="sprint"' in shell
    assert shell.count('rel="icon"') == 1 and '/tickets-icon.svg"' in shell
    for name in render.TICKETS_STYLES + render.TICKETS_MODULES:
        assert render.asset(name) and name in render.ASSETS
    svg = ElementTree.fromstring(render.asset("tickets-icon.svg"))
    assert svg.get("viewBox") == "0 0 32 32" and "currentColor" not in render.asset("tickets-icon.svg").decode("utf-8")
    server_keys = (["tickets.title", "tickets.jira.unavailable", "tickets.jira.http", "panorama.feature.tickets", "panorama.note.tickets"]
                   + [f"tickets.state.{name}" for name in ("no_wsl", "off", "no_site")]
                   + [f"tickets.jira.{name}" for name in tickets._JIRA_STATES] + [f"tickets.repo.{name}" for name in tickets._REPO_STATES])
    for language in ("zh", "en"):
        table = i18n.table(language)
        assert [key for key in render.TICKETS_KEYS if not str(table.get(f"panorama.ui.{key}") or "").strip()] == []
        assert [key for key in server_keys if not str(table.get(key) or "").strip()] == []
    i18n.set_language("en")
    assert _report()["title"] == "Tickets"


def test_the_agent_states_the_page_can_explain_cover_every_state_the_agent_can_report():
    """WSL 里那一段新报一种失败，这里就红：页面上得有一句话说它。"""
    import re
    from pathlib import Path

    from pet import work_tickets_agent

    source = Path(work_tickets_agent.__file__).read_text(encoding="utf-8")
    raised = set(re.findall(r'_AgentFailure\("([a-z_]+)"', source))
    assert raised == set(tickets._JIRA_STATES)


# ───────────────────────── 页面脚本 ─────────────────────────

TICKETS_DOM = """
document.documentElement.dataset = {};
location.pathname = '/report/work_tickets';
location.origin = 'http://127.0.0.1:1';
var handlers = {};
var localStore = {};
var localStorage = {getItem: function (k) { return k in localStore ? localStore[k] : null; }, setItem: function (k, v) { localStore[k] = String(v); }};
['board', 'facets', 'search', 'refresh', 'theme'].forEach(function (id) {
  document.getElementById(id).addEventListener = function (type, fn) { handlers[id + ':' + type] = fn; };
});
var dom = function () { var el = document.getElementById; return {title: el('title').textContent, counts: el('counts').textContent,
  board: el('board').innerHTML, sprint: el('sprint').innerHTML, facets: el('facets').innerHTML,
  notice: el('notice').textContent, noticeHidden: el('notice').hidden, noticeClass: el('notice').className,
  empty: el('empty').textContent, emptyHidden: el('empty').hidden, status: el('status').textContent, statusClass: el('status').className,
  foot: el('foot').textContent, settings: el('settings').href, settingsText: el('settings').textContent,
  search: el('search').placeholder, refresh: el('refresh').textContent, refreshDisabled: el('refresh').disabled, lost: el('lost').hidden,
  theme: document.documentElement.dataset.theme, docTitle: document.title}; };
// 点一下：data 给了就是点在带 data-op 的按钮上；key 给了就是点在那一行上；inside 是「点在链接 / 展开的那一块里」
var click = function (where, data, key, inside) {
  handlers[where + ':click']({target: {closest: function (sel) {
    if (sel === '[data-op]') return data ? {dataset: data} : null;
    if (sel === 'a' || sel === '.detail') return inside === sel ? {} : null;
    return sel === '[data-key]' && key ? {dataset: {key: key}} : null; }}});
};
var search = function (text) { document.getElementById('search').value = text; handlers['search:input'](); };
var delays = [];
setTimeout = function (fn, ms) { if (_calmTimer(fn, ms)) return; timers.push(fn); delays.push(ms); };
"""
HANG = '{"hang": true}'


def _payload(report: dict, revision: int = 1) -> str:
    return '{"status": 200, "data": ' + render.report_payload(report, revision=revision, page="tickets").decode("utf-8") + "}"


def _page(engine, responses: list[str], steps: str = "", before: str = "") -> dict:  # noqa: F811
    setup = TICKETS_DOM + "location.hash = '#tok-1';\nresponses = [" + ",".join(responses) + "];\n" + before
    return _evaluate(engine, FAKE_DOM + FAKE_BROWSER + setup + render.bundle(render.TICKETS_MODULES) + steps +
                     "\nreturn JSON.stringify({dom: dom(), delays: delays, stored: localStore, requests: requests.map(function (r) { return {path: r.path, "
                     "method: r.method, body: r.body ? JSON.parse(r.body) : undefined}; })});")


def test_the_page_paints_the_sprint_the_groups_and_the_counts(engine):  # noqa: F811
    out = _page(engine, [_payload(_report()), HANG])
    dom = out["dom"]
    assert [r["path"] for r in out["requests"]] == ["/api/report/work_tickets", "/api/report/work_tickets?after=1"]
    assert dom["title"] == "工单" and dom["docTitle"] == render.report_window_title("工单") and dom["theme"] == "light"
    assert dom["counts"] == "共 4 张 · 完成 1 · 在做 2 · 没开始 1" and dom["refresh"] == "刷新" and dom["refreshDisabled"] is False
    assert dom["noticeHidden"] is True and dom["emptyHidden"] is True and dom["lost"] is True
    sprint = dom["sprint"]
    assert "Sprint 7" in sprint and "01-01 → 01-15" in sprint and "点数 2 / 5" in sprint
    assert '<span class="seg done" style="width:25.00%">' in sprint and '<span class="seg doing" style="width:50.00%">' in sprint
    assert sprint.index('seg done') < sprint.index('seg doing') < sprint.index('seg todo'), "完成在最左：竖线在它右边 = 进度落后于时间"
    board = dom["board"]
    assert board.index('data-key="DEMO-3"') < board.index('data-key="DEMO-11"') < board.index('data-key="DEMO-12"') < board.index('data-key="DEMO-20"')
    assert f'<a class="key" href="{SITE}/browse/DEMO-11" target="_blank" rel="noopener noreferrer"' in board
    assert "不在这次查到的工单里" in board, "父工单不是我的：照样画，写明白"
    assert '<span class="pill b-doing">In Testing</span>' in board, "名单里只有 Done：测试中算在做"
    assert '<span class="tag">笔记 <b>14</b></span>' in board and '<span class="tag live">对话 <b>2</b></span>' in board
    assert '<span class="tag none">笔记 <b>0</b></span>' in board
    assert "summary of DEMO-11" in board and '<div class="detail">' not in board, "默认都收着"
    assert "Jira 0.4 秒 · 工作知识库 abc1234" in dom["foot"] and "只读" in dom["foot"]
    assert dom["settings"] == "http://127.0.0.1:1/#tok-1&settings=work_tickets" and dom["settingsText"] == "到配置全景里改设置"


def test_the_report_sits_next_to_the_sprint_name_as_one_link(engine):  # noqa: F811
    sprint = _page(engine, [_payload(_report()), HANG])["dom"]["sprint"]
    assert ('<a class="sp-report" href="vscode://vscode-remote/wsl+Ubuntu-24.04/home/dev/vault/Sprints/Sprint%207/2026-01-09%20report.md"'
            in sprint) and ">报告 2026-01-09</a>" in sprint
    assert "提到了 4 张工单" in sprint and "&lt;report&gt;" not in sprint, "标题不摆出来（都叫 sprint 报告）；路径在悬停提示里"
    assert sprint.index("sp-name") < sprint.index("sp-report") < sprint.index('class="meter"')


def _done_group_report() -> dict:
    answer = _answer()
    answer["issues"] += [_issue("DEMO-30", "Done", "done"), _issue("DEMO-31", "Done", "done", subtask=True, parent="DEMO-30"),
                         _issue("DEMO-32", "Done", "done", subtask=True, parent="DEMO-30")]
    return _provider(_Wsl(answer), _Scanner(_sessions()))()


def test_a_group_head_says_how_many_of_my_tickets_in_it_are_done(engine):  # noqa: F811
    board = _page(engine, [_payload(_done_group_report()), HANG])["dom"]["board"]
    head = board[board.index('data-key="DEMO-3"'):board.index('data-key="DEMO-11"')]
    assert '<i style="width:50%"></i><b>1 / 2</b>' in head and "这一组里我的工单做完了 1 / 2" in head, "头不是我的：只数我的两张子任务"
    done_head = board[board.index('data-key="DEMO-30"'):]
    assert "<b>3 / 3</b>" in done_head
    start = board.index('data-key="DEMO-20"')
    single = board[start:board.index("</section>", start)]
    assert 'class="prog"' not in single and '<span class="fold"></span>' in single, "没有子任务的组：没有进度，留同样宽的空位"


def test_a_group_whose_tickets_are_all_done_starts_folded_and_the_triangle_toggles_it(engine):  # noqa: F811
    board = _page(engine, [_payload(_done_group_report()), HANG])["dom"]["board"]
    assert 'data-key="DEMO-30"' in board and 'data-key="DEMO-31"' not in board, "全做完的组默认折着"
    assert 'data-op="fold" data-group="DEMO-30" data-folded="1"' in board and 'data-op="fold" data-group="DEMO-3" data-folded="0"' in board
    assert 'data-key="DEMO-11"' in board, "还有没做完的组照常摊开"
    opened = _page(engine, [_payload(_done_group_report()), HANG], "\nclick('board', {op: 'fold', group: 'DEMO-30', folded: '1'});")["dom"]["board"]
    assert 'data-key="DEMO-31"' in opened and 'data-op="fold" data-group="DEMO-30" data-folded="0"' in opened
    closed = _page(engine, [_payload(_done_group_report()), HANG], "\nclick('board', {op: 'fold', group: 'DEMO-3', folded: '0'});")["dom"]["board"]
    assert 'data-key="DEMO-11"' not in closed and 'data-key="DEMO-3"' in closed, "没做完的组也能自己折"


def test_filtering_or_searching_unfolds_the_finished_groups_so_matches_are_not_hidden(engine):  # noqa: F811
    by_status = _page(engine, [_payload(_done_group_report()), HANG], "\nclick('facets', {op: 'status', name: 'Done'});")["dom"]["board"]
    assert 'data-key="DEMO-31"' in by_status and 'data-key="DEMO-32"' in by_status
    found = _page(engine, [_payload(_done_group_report()), HANG], "\nsearch('demo-31');")["dom"]["board"]
    assert 'data-key="DEMO-31"' in found and 'data-key="DEMO-32"' not in found
    kept = _page(engine, [_payload(_done_group_report()), HANG],
                 "\nclick('board', {op: 'fold', group: 'DEMO-30', folded: '0'}); click('facets', {op: 'status', name: 'Done'});")["dom"]["board"]
    assert 'data-key="DEMO-31"' not in kept, "自己点过折起来的照点的算"


def test_opening_a_row_lists_its_notes_and_conversations_and_everything_is_escaped(engine):  # noqa: F811
    board = _page(engine, [_payload(_report()), HANG], "\nclick('board', null, 'DEMO-11');")["dom"]["board"]
    assert '<div class="detail">' in board and "工作知识库里提到它的笔记" in board
    assert "Kickoff &lt;b&gt;notes&lt;/b&gt;" in board and "<b>notes</b>" not in board, "笔记标题一律转义"
    assert 'href="vscode://vscode-remote/wsl+Ubuntu-24.04/home/dev/vault/Projects/alpha/2026-01-05%20%3Ckickoff%3E%20notes.md"' in board
    assert "<code>Projects/alpha/2026-01-05 &lt;kickoff&gt; notes.md</code>" in board and "提到 2 次" in board
    assert "还有 12 份没列出" in board
    assert "DEMO-11 fix the &lt;parser&gt;" in board and "<parser>" not in board
    assert f'data-op="jump" data-session="{WSL}:{SID[0]}"' in board and '<span class="ph on">' in board
    closed = _page(engine, [_payload(_report()), HANG], "\nclick('board', null, 'DEMO-11'); click('board', null, 'DEMO-11');")["dom"]["board"]
    assert '<div class="detail">' not in closed
    empty = _page(engine, [_payload(_report()), HANG], "\nclick('board', null, 'DEMO-12');")["dom"]["board"]
    assert "没有笔记提到它" in empty and "没有标题或分支带这个工单号的对话" in empty


def test_a_click_on_a_link_or_inside_the_open_block_does_not_fold_the_row(engine):  # noqa: F811
    for inside in ("a", ".detail"):
        board = _page(engine, [_payload(_report()), HANG],
                      f"\nclick('board', null, 'DEMO-11'); click('board', null, 'DEMO-11', '{inside}');")["dom"]["board"]
        assert '<div class="detail">' in board


def test_the_only_things_the_page_posts_are_refresh_and_opening_a_conversation(engine):  # noqa: F811
    started = '{"status": 200, "data": {"op": "jump", "state": "started"}}'
    jump = _page(engine, [_payload(_report()), HANG, started], f"\nclick('board', {{op: 'jump', session: '{WSL}:{SID[0]}'}});")
    assert jump["requests"][-1] == {"path": "/api/actions/session_board", "method": "POST", "body": {"op": "jump", "key": f"{WSL}:{SID[0]}"}}
    assert jump["dom"]["status"] == "正在打开那个对话…" and jump["dom"]["statusClass"] == "status ok"
    missing = _page(engine, [_payload(_report()), HANG, '{"status": 200, "data": {"op": "jump", "state": "missing"}}'],
                    f"\nclick('board', {{op: 'jump', session: '{WSL}:{SID[0]}'}});")
    assert missing["dom"]["statusClass"] == "status bad"
    refetch = _page(engine, [_payload(_report()), HANG, '{"status": 200, "data": {"op": "refetch", "state": "started"}}'],
                    "\nhandlers['refresh:click'](); handlers['refresh:click']();")
    posts = [r for r in refetch["requests"] if r["method"] == "POST"]
    assert posts == [{"path": "/api/actions/work_tickets", "method": "POST", "body": {"op": "refetch"}}], "还在取的时候再点不重复发"
    assert refetch["dom"]["status"] == "正在取…"
    failed = _page(engine, [_payload(_report()), HANG], "\nhandlers['refresh:click']();")
    assert failed["dom"]["statusClass"] == "status bad"


def test_an_open_page_asks_again_after_the_interval_but_not_while_hidden(engine):  # noqa: F811
    refreshed = '{"status": 200, "data": {"op": "refresh", "state": "refreshed"}}'
    due = _page(engine, [_payload(_report()), HANG, refreshed], "\ntimers[timers.length - 1]();")
    assert due["delays"] == [120 * 1000]
    assert due["requests"][-1] == {"path": "/api/actions/work_tickets", "method": "POST", "body": {"op": "refresh"}}
    assert due["dom"]["status"] == "", "自己叫的那一声不在状态栏上说话"
    hidden = _page(engine, [_payload(_report()), HANG, refreshed], "\ndocument.visibilityState = 'hidden'; timers[timers.length - 1]();")
    assert len(hidden["requests"]) == 2, "藏着的标签页不叫"
    back = _page(engine, [_payload(_report()), HANG, refreshed],
                 "\ndocument.visibilityState = 'hidden'; _docListeners.visibilitychange(); document.visibilityState = 'visible'; _docListeners.visibilitychange();")
    assert [r["body"] for r in back["requests"] if r["method"] == "POST"] == [{"op": "refresh"}], "回到前台叫一声"


def test_filters_narrow_the_table_and_are_remembered_on_this_machine(engine):  # noqa: F811
    by_status = _page(engine, [_payload(_report()), HANG], "\nclick('facets', {op: 'status', name: 'New'});")
    board = by_status["dom"]["board"]
    assert 'data-key="DEMO-20"' in board and 'data-key="DEMO-11"' not in board and 'data-key="DEMO-3"' not in board
    assert json.loads(by_status["stored"]["tickets-view"]) == {"statuses": ["New"], "notes": False, "sessions": False}
    assert 'class="chip b-todo on" data-op="status" data-name="New"' in by_status["dom"]["facets"] and "清除筛选" in by_status["dom"]["facets"]
    with_notes = _page(engine, [_payload(_report()), HANG], "\nclick('facets', {op: 'notes'});")["dom"]["board"]
    assert 'data-key="DEMO-11"' in with_notes and 'data-key="DEMO-12"' not in with_notes
    assert 'class="row head todo dim" data-key="DEMO-3"' in with_notes, "头留着当这一组的名字，画淡"
    remembered = _page(engine, [_payload(_report()), HANG], before="localStore['tickets-view'] = '{\"statuses\":[\"Done\"],\"sessions\":true}';")
    assert remembered["dom"]["emptyHidden"] is False and remembered["dom"]["empty"] == "没有符合筛选的工单。"
    cleared = _page(engine, [_payload(_report()), HANG], "\nclick('facets', {op: 'status', name: 'New'}); click('facets', {op: 'clear'});")
    assert 'data-key="DEMO-11"' in cleared["dom"]["board"] and "清除筛选" not in cleared["dom"]["facets"]
    found = _page(engine, [_payload(_report()), HANG], "\nsearch('KICKOFF');")["dom"]["board"]
    assert 'data-key="DEMO-11"' in found and 'data-key="DEMO-20"' not in found, "笔记标题也搜得到，不分大小写"
    by_chat = _page(engine, [_payload(_report()), HANG], "\nsearch('demo-20 plan');")["dom"]["board"]
    assert 'data-key="DEMO-20"' in by_chat and 'data-key="DEMO-11"' not in by_chat


def test_a_page_that_is_off_says_so_and_points_at_the_settings(engine):  # noqa: F811
    off = _provider(_Wsl(), _Scanner(), settings=_settings(enabled=False))()
    dom = _page(engine, [_payload(off), HANG])["dom"]
    assert dom["notice"].startswith("工单页还没打开") and dom["noticeHidden"] is False and dom["noticeClass"] == "notice plain"
    assert dom["board"] == "" and dom["sprint"] == "" and dom["facets"] == "" and dom["counts"] == "" and dom["refreshDisabled"] is True
    assert dom["settings"].endswith("&settings=work_tickets") and dom["foot"] == ""


def test_a_failed_fetch_keeps_the_old_table_and_says_what_went_wrong(engine):  # noqa: F811
    wsl = _Wsl(_answer(), _answer(state="auth"))
    fetcher = tickets.TicketFetcher(run_wsl=wsl, clock=lambda: 100.0)
    build = tickets.provider(fetcher, _Scanner(_sessions()),
                             lambda: {"theme": "dark", "settings": _settings(), "wsl": True, "board": BOARD}, lambda work: work(), now=lambda: NOW)
    build()
    fetcher.invalidate()
    dom = _page(engine, [_payload(build()), HANG])["dom"]
    assert "这一次没取到" in dom["notice"] and "401" in dom["notice"] and dom["noticeClass"] == "notice"
    assert 'data-key="DEMO-11"' in dom["board"], "旧的表还在"
    nothing = _page(engine, [_payload(_provider(_Wsl(None), _Scanner())()), HANG])["dom"]
    assert "WSL 那边没有回话" in nothing["notice"] and nothing["board"] == "" and nothing["emptyHidden"] is True


def test_an_empty_result_is_said_plainly(engine):  # noqa: F811
    answer = _answer()
    answer["issues"], answer["notes"], answer["reports"] = [], {}, []
    dom = _page(engine, [_payload(_provider(_Wsl(answer), _Scanner())()), HANG])["dom"]
    assert dom["empty"] == "这次查询没有查到工单。" and dom["emptyHidden"] is False and dom["sprint"] == ""


def test_the_light_dark_switch_is_this_pages_own(engine):  # noqa: F811
    out = _page(engine, [_payload(_report()), HANG], "\nhandlers['theme:click']();")
    assert out["dom"]["theme"] == "dark" and out["stored"]["tickets-theme"] == "dark"
    assert "sessions-theme" not in out["stored"], "和会话看板各记各的"
