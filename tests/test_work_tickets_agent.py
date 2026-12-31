# -*- coding: utf-8 -*-
"""WSL 里替工单页取数的那一小段（``pet/work_tickets_agent.py``）：凭据怎么读、Jira 怎么问、笔记怎么找。

HTTP 是换掉的（网络边界）；``git`` 是真的，在临时目录里建的仓库上跑。示例数据全是虚构的。
"""
from __future__ import annotations

import ast
import json
import subprocess
from pathlib import Path

import pytest

from pet import work_tickets_agent as agent

SITE = "https://example.atlassian.net"


def _issue(key, *, status="In Progress", category="indeterminate", subtask=False, parent=None, sprint=None, points=None):
    fields = {"summary": f"summary of {key}", "status": {"name": status, "statusCategory": {"key": category}},
              "issuetype": {"name": "Sub-task" if subtask else "Task", "subtask": subtask},
              "priority": {"name": "Medium"}, "updated": "2026-01-03T10:00:00.000+0000", "resolutiondate": None}
    if parent:
        fields["parent"] = {"key": parent, "fields": {"summary": f"summary of {parent}", "status": {"name": "New", "statusCategory": {"key": "new"}},
                                                      "issuetype": {"name": "Story"}}}
    if sprint:
        fields["customfield_10020"] = [sprint]
    if points is not None:
        fields["customfield_10030"] = points
    return {"key": key, "fields": fields}


def _request(tmp_path, **over):
    netrc = tmp_path / "netrc"
    if not netrc.exists():
        netrc.write_text("machine example.atlassian.net login me@example.com password s3cret-token\n", encoding="utf-8")
        netrc.chmod(0o600)
    base = {"site": SITE, "jql": "assignee = currentUser()", "sprint_field": "customfield_10020", "points_field": "customfield_10030",
            "credential_file": str(netrc), "credential_section": "", "repo": "", "folders": [], "timeout": 5}
    return {**base, **over}


class _Pages:
    """假的 Jira：按顺序回几页，记下每次问的地址和头。"""

    def __init__(self, *pages):
        self.pages, self.calls = list(pages), []

    def __call__(self, url, headers, timeout):
        self.calls.append((url, dict(headers)))
        status, body = self.pages.pop(0)
        return status, body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")


# ───────────────────────── 凭据 ─────────────────────────

NOTE = """# Keys

Intro mentions Jira only in passing.

## Chat token
- **Value:** `chat-token`
- **User:** bot@example.com
- **Used by:** the chat bot

## Tracker token
- **Value:** `tracker-token`
- **User:** me@example.com
- **Used by:** Wiki + Tracker REST
"""


def test_note_credential_takes_the_section_that_mentions_the_words():
    assert agent.agent_note_credential(NOTE, "tracker rest") == ("me@example.com", "tracker-token")
    assert agent.agent_note_credential(NOTE, "chat bot") == ("bot@example.com", "chat-token")


def test_note_credential_is_none_without_a_complete_pair():
    assert agent.agent_note_credential(NOTE, "no such words") is None
    assert agent.agent_note_credential("## Half\n- **Value:** `only-a-value`\nTracker REST\n", "tracker rest") is None


def test_credential_reads_netrc_for_the_host(tmp_path):
    path = tmp_path / "netrc"
    path.write_text("machine other.example login a password b\nmachine example.atlassian.net login me@example.com password tok\n",
                    encoding="utf-8")
    path.chmod(0o600)
    assert agent.agent_credential(str(path), "", "example.atlassian.net") == ("me@example.com", "tok")
    with pytest.raises(agent._AgentFailure) as caught:
        agent.agent_credential(str(path), "", "missing.example")
    assert caught.value.state == "no_credential"


def test_credential_reads_a_markdown_note_when_a_section_is_named(tmp_path):
    path = tmp_path / "keys.md"
    path.write_text(NOTE, encoding="utf-8")
    assert agent.agent_credential(str(path), "Tracker REST", "ignored.example") == ("me@example.com", "tracker-token")


def test_a_missing_credential_file_is_no_credential(tmp_path):
    with pytest.raises(agent._AgentFailure) as caught:
        agent.agent_credential(str(tmp_path / "nope"), "", "example.atlassian.net")
    assert caught.value.state == "no_credential"


# ───────────────────────── Jira ─────────────────────────

def test_fetch_sends_basic_auth_to_the_site_and_shapes_the_issues(tmp_path):
    sprint = {"id": 7, "name": "Sprint 7", "state": "active", "startDate": "2026-01-01T08:00:00.000Z", "endDate": "2026-01-15T08:00:00.000Z"}
    pages = _Pages((200, {"issues": [_issue("DEMO-12", subtask=True, parent="DEMO-3", sprint=sprint, points=3)], "isLast": True}))
    issues, truncated = agent.agent_fetch_issues(_request(tmp_path), pages)
    url, headers = pages.calls[0]
    assert url.startswith(SITE + "/rest/api/3/search/jql?")
    assert "customfield_10020" in url and "customfield_10030" in url and "maxResults=100" in url
    assert headers["Authorization"].startswith("Basic ")
    assert not truncated
    assert issues == [{"key": "DEMO-12", "summary": "summary of DEMO-12", "status": "In Progress", "category": "indeterminate",
                       "type": "Sub-task", "subtask": True, "priority": "Medium", "updated": "2026-01-03T10:00:00.000+0000",
                       "resolved": "", "points": 3,
                       "parent": {"key": "DEMO-3", "summary": "summary of DEMO-3", "status": "New", "category": "new", "type": "Story"},
                       "sprints": [{"id": 7, "name": "Sprint 7", "state": "active", "start": "2026-01-01T08:00:00.000Z",
                                    "end": "2026-01-15T08:00:00.000Z"}]}]


def test_fetch_follows_the_page_token_and_stops_at_the_last_page(tmp_path):
    pages = _Pages((200, {"issues": [_issue("DEMO-1")], "isLast": False, "nextPageToken": "abc"}),
                   (200, {"issues": [_issue("DEMO-2")], "isLast": True}))
    issues, truncated = agent.agent_fetch_issues(_request(tmp_path), pages)
    assert [issue["key"] for issue in issues] == ["DEMO-1", "DEMO-2"]
    assert "nextPageToken=abc" in pages.calls[1][0] and not truncated


def test_fetch_gives_up_after_the_page_limit_and_says_so(tmp_path):
    more = (200, {"issues": [_issue("DEMO-1")], "isLast": False, "nextPageToken": "next"})
    issues, truncated = agent.agent_fetch_issues(_request(tmp_path), _Pages(*[more] * agent.AGENT_MAX_PAGES))
    assert truncated and len(issues) == agent.AGENT_MAX_PAGES


@pytest.mark.parametrize("status, body, state", [
    (401, {}, "auth"), (403, {}, "forbidden"), (500, b"oops", "http_500"), (200, b"<html>", "bad_answer"), (200, {"nope": 1}, "bad_answer"),
])
def test_fetch_failures_become_states(tmp_path, status, body, state):
    with pytest.raises(agent._AgentFailure) as caught:
        agent.agent_fetch_issues(_request(tmp_path), _Pages((status, body)))
    assert caught.value.state == state


def test_a_bad_query_carries_jiras_own_message(tmp_path):
    with pytest.raises(agent._AgentFailure) as caught:
        agent.agent_fetch_issues(_request(tmp_path), _Pages((400, {"errorMessages": ["Field 'sprnt' does not exist."]})))
    assert (caught.value.state, caught.value.detail) == ("bad_query", "Field 'sprnt' does not exist.")


@pytest.mark.parametrize("site", ["", "http://example.atlassian.net", "example.atlassian.net", "https://"])
def test_only_an_https_site_is_asked(tmp_path, site):
    pages = _Pages()
    with pytest.raises(agent._AgentFailure) as caught:
        agent.agent_fetch_issues(_request(tmp_path, site=site), pages)
    assert caught.value.state == "no_site" and pages.calls == []


def test_no_credential_means_jira_is_never_asked(tmp_path):
    pages = _Pages()
    with pytest.raises(agent._AgentFailure) as caught:
        agent.agent_fetch_issues(_request(tmp_path, credential_file=str(tmp_path / "nope")), pages)
    assert caught.value.state == "no_credential" and pages.calls == []


def test_redirects_are_refused_so_the_authorization_header_stays_put():
    handler = agent._AgentNoRedirect()
    assert handler.redirect_request(None, None, 302, "Found", {}, "https://elsewhere.example/") is None


# ───────────────────────── 笔记 ─────────────────────────

def _repo(tmp_path) -> Path:
    repo = tmp_path / "vault"
    (repo / "Projects" / "alpha" / "2026-01-02 design").mkdir(parents=True)
    (repo / "Sprints").mkdir()
    (repo / "private").mkdir()
    (repo / "Projects" / "alpha" / "2026-01-05 kickoff.md").write_text(
        "---\ntitle: Kickoff notes\n---\nDEMO-12 first.\nAgain DEMO-12, and DEMO-123 is another ticket.\n", encoding="utf-8")
    (repo / "Projects" / "alpha" / "2026-01-02 design" / "draft.md").write_text("# Draft design\n\nSee DEMO-12.\n", encoding="utf-8")
    (repo / "Sprints" / "report.md").write_text("no heading\nXDEMO-12 does not count; DEMO-3 does.\n", encoding="utf-8")
    (repo / "private" / "2025-12-01 keys.md").write_text("# Keys\nDEMO-12\n", encoding="utf-8")
    (repo / "Projects" / "alpha" / "data.txt").write_text("DEMO-12\n", encoding="utf-8")
    (repo / "Projects" / "alpha" / "untracked.md").write_text("DEMO-12\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "add", "Projects/alpha/2026-01-05 kickoff.md", "Projects/alpha/2026-01-02 design/draft.md",
                    "Sprints/report.md", "private/2025-12-01 keys.md", "Projects/alpha/data.txt"], check=True)
    return repo


def test_notes_are_found_per_ticket_with_title_date_and_hit_count(tmp_path):
    repo = _repo(tmp_path)
    info, notes, _reports = agent.agent_scan_notes(str(repo), {"DEMO-12", "DEMO-3", "DEMO-99"}, [])
    assert info["state"] == "ok" and Path(info["root"]) == repo.resolve()
    assert set(notes) == {"DEMO-12", "DEMO-3"}
    files = notes["DEMO-12"]["files"]
    assert notes["DEMO-12"]["total"] == 3
    assert files[0] == {"path": "Projects/alpha/2026-01-05 kickoff.md", "title": "Kickoff notes", "date": "2026-01-05", "hits": 2}
    assert files[1] == {"path": "Projects/alpha/2026-01-02 design/draft.md", "title": "Draft design", "date": "2026-01-02", "hits": 1}
    assert files[2]["path"] == "private/2025-12-01 keys.md"
    assert notes["DEMO-3"]["files"][0]["title"] == "report"          # 没有标题：用文件名


def test_notes_only_look_in_the_named_folders(tmp_path):
    repo = _repo(tmp_path)
    _info, notes, _reports = agent.agent_scan_notes(str(repo), {"DEMO-12", "DEMO-3"}, ["Projects", "Sprints/"])
    assert [row["path"] for row in notes["DEMO-12"]["files"]] == ["Projects/alpha/2026-01-05 kickoff.md",
                                                                  "Projects/alpha/2026-01-02 design/draft.md"]
    assert "DEMO-3" in notes


@pytest.mark.parametrize("folders", [["../outside"], ["-x"], [":(top)"], ["a*"]])
def test_unsafe_folder_names_fail_instead_of_widening_the_search(tmp_path, folders):
    info, notes, _reports = agent.agent_scan_notes(str(_repo(tmp_path)), {"DEMO-12"}, folders)
    assert (info["state"], notes) == ("failed", {})
    info, notes, reports = agent.agent_scan_notes(str(_repo(tmp_path / "again")), {"DEMO-12"}, [], folders)
    assert (info["state"], notes, reports) == ("failed", {}, []), "报告的文件夹名同样把关"


def test_files_in_a_report_folder_are_listed_apart_and_not_as_any_tickets_notes(tmp_path):
    """sprint 报告一份提到几十张工单：摆进每张工单的笔记里，那个数就没有区分度了。"""
    repo = _repo(tmp_path)
    info, notes, reports = agent.agent_scan_notes(str(repo), {"DEMO-12", "DEMO-3"}, [], ["Sprints"])
    assert info["state"] == "ok" and "DEMO-3" not in notes, "只被报告提到的工单：没有笔记"
    assert all(not row["path"].startswith("Sprints/") for row in notes["DEMO-12"]["files"])
    assert reports == [{"path": "Sprints/report.md", "title": "report", "date": reports[0]["date"], "tickets": 1}]
    (repo / "Sprints" / "2026-01-09 second.md").write_text("# Second\nDEMO-12 DEMO-3 DEMO-12\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "Sprints/2026-01-09 second.md"], check=True)
    _info, _notes, reports = agent.agent_scan_notes(str(repo), {"DEMO-12", "DEMO-3"}, [], ["Sprints"])
    assert {row["title"]: row["tickets"] for row in reports} == {"Second": 2, "report": 1}, "提到了几张工单，不是提到了几次"


def test_a_report_folder_is_searched_even_when_the_note_folders_leave_it_out(tmp_path):
    _info, notes, reports = agent.agent_scan_notes(str(_repo(tmp_path)), {"DEMO-12", "DEMO-3"}, ["Projects"], ["Sprints"])
    assert set(notes) == {"DEMO-12"} and [row["path"] for row in reports] == ["Sprints/report.md"]


def test_a_missing_clone_is_missing_not_an_error(tmp_path):
    info, notes, _reports = agent.agent_scan_notes(str(tmp_path / "nowhere"), {"DEMO-12"}, [])
    assert (info["state"], notes) == ("missing", {})


def test_ticket_keys_that_do_not_look_like_keys_never_reach_git(tmp_path):
    repo = _repo(tmp_path)
    _info, notes, _reports = agent.agent_scan_notes(str(repo), {"DEMO-12", "--open-files-in-pager=x", "a|b"}, [])
    assert set(notes) == {"DEMO-12"}


def test_each_ticket_carries_at_most_a_dozen_notes_but_the_true_total(tmp_path):
    repo = tmp_path / "many"
    repo.mkdir()
    for index in range(agent.AGENT_NOTES_PER_KEY + 3):
        (repo / f"2026-01-{index + 1:02d} n.md").write_text("DEMO-1\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
    _info, notes, _reports = agent.agent_scan_notes(str(repo), {"DEMO-1"}, [])
    assert notes["DEMO-1"]["total"] == agent.AGENT_NOTES_PER_KEY + 3
    assert len(notes["DEMO-1"]["files"]) == agent.AGENT_NOTES_PER_KEY
    assert notes["DEMO-1"]["files"][0]["date"] == f"2026-01-{agent.AGENT_NOTES_PER_KEY + 3:02d}"      # 新的在前


# ───────────────────────── 整个回答 ─────────────────────────

def test_the_answer_joins_issues_with_notes_and_never_carries_the_credential(tmp_path, capsys):
    repo = _repo(tmp_path)
    pages = _Pages((200, {"issues": [_issue("DEMO-12", subtask=True, parent="DEMO-3")], "isLast": True}))
    answer = agent.tickets_agent_answer(_request(tmp_path, repo=str(repo), folders=["Projects", "Sprints"]), get=pages)
    assert answer["jira"]["state"] == "ok" and answer["repo"]["state"] == "ok"
    assert set(answer["notes"]) == {"DEMO-12", "DEMO-3"}             # 父工单的笔记也找
    assert answer["reports"] == []
    text = json.dumps(answer)
    assert "s3cret-token" not in text and "me@example.com" not in text and "Basic " not in text


def test_when_jira_fails_the_clone_is_not_searched(tmp_path):
    answer = agent.tickets_agent_answer(_request(tmp_path, repo=str(_repo(tmp_path))), get=_Pages((401, {})))
    assert answer["jira"]["state"] == "auth" and answer["issues"] == []
    assert answer["repo"]["state"] == "skipped" and answer["notes"] == {} and answer["reports"] == []


def test_main_prints_one_ascii_json_line(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(agent, "agent_http_get", lambda *a, **k: (200, json.dumps({"issues": [_issue("DEMO-1")], "isLast": True}).encode()))
    agent.tickets_agent_main(json.dumps(_request(tmp_path)))
    out = capsys.readouterr().out
    assert out.isascii() and out.count("\n") == 1
    assert json.loads(out)["issues"][0]["key"] == "DEMO-1"


def test_the_agent_only_imports_the_standard_library():
    """它的源码是喂给 WSL 里的 ``python3 -`` 的：那边没有肥鱼的包，也没有第三方库。"""
    import sys

    tree = ast.parse(Path(agent.__file__).read_text(encoding="utf-8"))
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0, "relative import in the WSL agent"
            names.add((node.module or "").split(".")[0])
    assert names - {"__future__"} <= set(sys.stdlib_module_names)
