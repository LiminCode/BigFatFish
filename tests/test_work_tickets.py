# -*- coding: utf-8 -*-
"""工单页的纯逻辑（``pet/work_tickets.py``）：设置怎么归一化、回答怎么排成页面要的样子。示例数据全是虚构的。"""
from __future__ import annotations

import datetime as dt

import pytest

from pet import work_tickets as wt

SITE = "https://example.atlassian.net"


def _issue(key, status="In Progress", category="indeterminate", *, subtask=False, parent=None, points=None, sprints=()):
    return {"key": key, "summary": f"summary of {key}", "status": status, "category": category, "type": "Sub-task" if subtask else "Task",
            "subtask": subtask, "priority": "Medium", "updated": "2026-01-03T10:00:00.000+0000", "resolved": "", "points": points,
            "parent": {"key": parent, "summary": f"summary of {parent}", "status": "New", "category": "new", "type": "Story"} if parent else None,
            "sprints": list(sprints)}


def _settings(**over):
    return wt.normalize({"enabled": True, "site": SITE, **over})


# ───────────────────────── 设置 ─────────────────────────

def test_defaults_are_off_and_ask_for_my_open_sprint():
    s = wt.normalize(None)
    assert s == {"enabled": False, "site": "", "credential_file": "~/.netrc", "credential_section": "", "jql": wt.DEFAULT_JQL,
                 "sprint_field": "customfield_10020", "points_field": "", "done_statuses": [], "repo_dir": wt.DEFAULT_REPO,
                 "note_folders": [], "report_folders": [], "refresh_seconds": 120}
    assert wt.normalize(s) == s


@pytest.mark.parametrize("value, kept", [
    ("https://Example.atlassian.net/", "https://example.atlassian.net"),
    ("https://example.atlassian.net", "https://example.atlassian.net"),
    ("http://example.atlassian.net", ""), ("example.atlassian.net", ""), ("https://user:pw@example.atlassian.net", ""),
    ("https://example.atlassian.net/jira", ""), ("https://example.atlassian.net?x=1", ""), ("", ""), (None, ""), (5, ""),
])
def test_site_is_an_https_origin_or_nothing(value, kept):
    assert wt.normalize({"site": value})["site"] == kept


def test_text_settings_keep_one_trimmed_line_and_fall_back_when_emptied():
    s = wt.normalize({"jql": "  project = DEMO  AND x \n ORDER BY key ", "credential_file": " ", "repo_dir": "", "credential_section": " Tracker  REST "})
    assert s["jql"] == "project = DEMO  AND x"
    assert s["credential_file"] == "~/.netrc" and s["repo_dir"] == wt.DEFAULT_REPO
    assert s["credential_section"] == "Tracker  REST"                 # 行里面的空白不动
    assert len(wt.normalize({"jql": "x" * 900})["jql"]) == wt.JQL_MAX


@pytest.mark.parametrize("value, kept", [("customfield_10042", "customfield_10042"), ("bad field", "customfield_10020"),
                                          ("a,b", "customfield_10020"), ("", "customfield_10020")])
def test_field_names_are_plain_identifiers(value, kept):
    assert wt.normalize({"sprint_field": value})["sprint_field"] == kept


def test_points_field_may_be_empty_but_not_malformed():
    assert wt.normalize({"points_field": "customfield_10030"})["points_field"] == "customfield_10030"
    assert wt.normalize({"points_field": "x&y"})["points_field"] == ""


def test_refresh_is_clamped_and_survives_junk():
    assert wt.normalize({"refresh_seconds": 5})["refresh_seconds"] == 30
    assert wt.normalize({"refresh_seconds": 99999})["refresh_seconds"] == 3600
    assert wt.normalize({"refresh_seconds": "soon"})["refresh_seconds"] == 120


def test_folders_drop_anything_that_could_leave_the_repo_or_act_as_an_option():
    s = wt.normalize({"note_folders": ["Projects", " Sprints/ ", "../x", "-x", "a*", "b:c", "Projects", "", "deep/er"]})
    assert s["note_folders"] == ["Projects", "Sprints", "deep/er"]


def test_done_statuses_are_trimmed_and_deduplicated():
    assert wt.normalize({"done_statuses": [" Done ", "Done", "", "Closed"]})["done_statuses"] == ["Done", "Closed"]
    assert wt.normalize({"done_statuses": "Done"})["done_statuses"] == []


def test_enabled_must_be_exactly_true():
    assert wt.normalize({"enabled": 1})["enabled"] is False and wt.normalize({"enabled": True})["enabled"] is True


def test_request_carries_what_the_agent_needs_and_nothing_secret():
    request = wt.request(_settings(note_folders=["Projects"], report_folders=["Sprints"], credential_section="Tracker REST"))
    assert request == {"site": SITE, "jql": wt.DEFAULT_JQL, "sprint_field": "customfield_10020", "points_field": "",
                       "credential_file": "~/.netrc", "credential_section": "Tracker REST", "repo": wt.DEFAULT_REPO,
                       "folders": ["Projects"], "report_folders": ["Sprints"], "timeout": 20.0}


# ───────────────────────── 哪一种颜色 ─────────────────────────

@pytest.mark.parametrize("status, category, done, bucket", [
    ("Done", "done", [], "done"), ("In Testing", "done", [], "done"), ("New", "new", [], "todo"), ("In Progress", "indeterminate", [], "doing"),
    ("Done", "done", ["Done"], "done"), ("done", "done", ["Done"], "done"),
    ("In Testing", "done", ["Done"], "doing"),          # Jira 把它归在完成类里，名单里没有它：算在做
    ("New", "new", ["Done"], "todo"), ("Blocked", "", ["Done"], "doing"),
])
def test_bucket(status, category, done, bucket):
    assert wt.bucket_of(status, category, done) == bucket


# ───────────────────────── 分组与计数 ─────────────────────────

def test_subtasks_sit_under_their_parent_and_a_parent_i_do_not_own_is_not_counted():
    answer = {"issues": [_issue("DEMO-11", subtask=True, parent="DEMO-3"), _issue("DEMO-12", "Done", "done", subtask=True, parent="DEMO-3"),
                         _issue("DEMO-20", "New", "new")]}
    out = wt.build(answer, settings=_settings())
    heads = {group["head"]["key"]: group for group in out["groups"]}
    assert set(heads) == {"DEMO-3", "DEMO-20"}
    assert heads["DEMO-3"]["head"]["mine"] is False and heads["DEMO-3"]["head"]["status"] == "New"
    assert [row["key"] for row in heads["DEMO-3"]["rows"]] == ["DEMO-11", "DEMO-12"]      # 在做的排在做完的前面
    assert heads["DEMO-20"]["rows"] == [] and heads["DEMO-20"]["head"]["mine"] is True
    assert out["counts"] == {"total": 3, "doing": 1, "todo": 1, "done": 1}


def test_a_parent_i_own_is_the_head_and_counted_once():
    answer = {"issues": [_issue("DEMO-11", subtask=True, parent="DEMO-3"), _issue("DEMO-3", "New", "new")]}
    out = wt.build(answer, settings=_settings())
    assert len(out["groups"]) == 1
    group = out["groups"][0]
    assert group["head"]["key"] == "DEMO-3" and group["head"]["mine"] is True
    assert [row["key"] for row in group["rows"]] == ["DEMO-11"]
    assert out["counts"]["total"] == 2


def test_a_task_under_an_epic_heads_its_own_group_and_only_mentions_the_epic():
    """任务的父工单是 Epic：不往上再套一层，否则带着子任务的任务会既当头又当行、数两遍。"""
    answer = {"issues": [_issue("DEMO-5", parent="DEMO-1"), _issue("DEMO-6", subtask=True, parent="DEMO-5")]}
    out = wt.build(answer, settings=_settings())
    assert [group["head"]["key"] for group in out["groups"]] == ["DEMO-5"]
    head = out["groups"][0]["head"]
    assert head["epic"] == {"key": "DEMO-1", "summary": "summary of DEMO-1", "url": SITE + "/browse/DEMO-1"}
    assert out["groups"][0]["rows"][0]["epic"] is None
    assert out["counts"]["total"] == 2


def test_groups_with_work_in_flight_come_first_then_unstarted_then_finished_newest_key_first():
    answer = {"issues": [_issue("DEMO-1", "Done", "done"), _issue("DEMO-2", "New", "new"), _issue("DEMO-30"), _issue("DEMO-4"),
                         _issue("DEMO-9", "New", "new")]}
    out = wt.build(answer, settings=_settings())
    assert [group["head"]["key"] for group in out["groups"]] == ["DEMO-30", "DEMO-4", "DEMO-9", "DEMO-2", "DEMO-1"]


def test_status_strip_counts_by_name_and_follows_the_done_list():
    answer = {"issues": [_issue("DEMO-1", "Done", "done"), _issue("DEMO-2", "In Testing", "done"), _issue("DEMO-3", "In Testing", "done"),
                         _issue("DEMO-4", "New", "new")]}
    out = wt.build(answer, settings=_settings(done_statuses=["Done"]))
    assert out["counts"] == {"total": 4, "doing": 2, "todo": 1, "done": 1}
    assert out["statuses"] == [{"name": "In Testing", "n": 2, "bucket": "doing"}, {"name": "New", "n": 1, "bucket": "todo"},
                               {"name": "Done", "n": 1, "bucket": "done"}]


def test_points_are_summed_only_when_a_points_field_is_set():
    answer = {"issues": [_issue("DEMO-1", "Done", "done", points=3), _issue("DEMO-2", points=5), _issue("DEMO-3", points=None)]}
    assert wt.build(answer, settings=_settings())["points"] is None
    assert wt.build(answer, settings=_settings(points_field="customfield_10030"))["points"] == {"total": 8.0, "done": 3.0}


def test_notes_and_sessions_are_attached_by_ticket_key_to_heads_too():
    answer = {"issues": [_issue("DEMO-11", subtask=True, parent="DEMO-3")],
              "notes": {"DEMO-11": {"total": 1, "files": [{"path": "a.md", "title": "A", "date": "2026-01-02", "hits": 1}]},
                        "DEMO-3": {"total": 14, "files": [{"path": "b.md", "title": "B", "date": "2026-01-01", "hits": 2}]}}}
    out = wt.build(answer, settings=_settings(), sessions={"DEMO-11": [{"key": "claude:abc", "title": "fix it"}]})
    group = out["groups"][0]
    assert group["head"]["notes"] == {"total": 14, "files": [{"path": "b.md", "title": "B", "date": "2026-01-01", "hits": 2}]}
    assert group["rows"][0]["notes"]["total"] == 1 and group["rows"][0]["sessions"] == [{"key": "claude:abc", "title": "fix it"}]
    assert group["head"]["sessions"] == []
    assert (out["with_notes"], out["with_sessions"]) == (2, 1)


def test_reports_pass_through_and_junk_is_dropped():
    report = {"path": "Sprints/r.md", "title": "Report", "date": "2026-01-09", "tickets": 4}
    assert wt.build({"issues": [_issue("DEMO-1")], "reports": [report, "junk", None]}, settings=_settings())["reports"] == [report]
    assert wt.build({"issues": []}, settings=_settings())["reports"] == []


def test_ticket_links_point_at_the_site():
    out = wt.build({"issues": [_issue("DEMO-1")]}, settings=_settings())
    assert out["groups"][0]["head"]["url"] == SITE + "/browse/DEMO-1"


def test_an_empty_or_malformed_answer_builds_an_empty_page():
    for answer in ({}, {"issues": None}, {"issues": ["x", {"no": "key"}], "notes": []}):
        out = wt.build(answer, settings=_settings())
        assert out["groups"] == [] and out["counts"]["total"] == 0 and out["sprint"] is None


# ───────────────────────── sprint ─────────────────────────

ACTIVE = {"id": 7, "name": "Sprint 7", "state": "active", "start": "2026-01-01T12:00:00.000Z", "end": "2026-01-15T12:00:00.000Z"}
CLOSED = {"id": 6, "name": "Sprint 6", "state": "closed", "start": "2025-12-18T12:00:00.000Z", "end": "2026-01-01T12:00:00.000Z"}


def test_the_active_sprint_wins_even_when_an_old_one_is_on_more_tickets():
    issues = [_issue("DEMO-1", sprints=[CLOSED, ACTIVE]), _issue("DEMO-2", sprints=[CLOSED]), _issue("DEMO-3", sprints=[CLOSED])]
    sprint = wt.pick_sprint(issues, dt.date(2026, 1, 8))
    assert sprint == {"name": "Sprint 7", "state": "active", "start": "2026-01-01", "end": "2026-01-15",
                      "days_total": 14, "days_gone": 7, "days_left": 7}


def test_days_stay_inside_the_sprint_before_it_starts_and_after_it_ends():
    assert wt.pick_sprint([_issue("DEMO-1", sprints=[ACTIVE])], dt.date(2025, 12, 25))["days_gone"] == 0
    after = wt.pick_sprint([_issue("DEMO-1", sprints=[ACTIVE])], dt.date(2026, 2, 1))
    assert (after["days_gone"], after["days_left"]) == (14, 0)


def test_a_sprint_without_dates_still_has_a_name():
    sprint = wt.pick_sprint([_issue("DEMO-1", sprints=[{"id": 1, "name": "Backlog-ish", "state": "future", "start": "", "end": ""}])],
                            dt.date(2026, 1, 8))
    assert sprint["name"] == "Backlog-ish" and sprint["days_total"] == 0 and sprint["end"] == ""


def test_no_sprint_field_means_no_sprint():
    assert wt.pick_sprint([_issue("DEMO-1")], dt.date(2026, 1, 8)) is None
