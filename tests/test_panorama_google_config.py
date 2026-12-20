# -*- coding: utf-8 -*-
"""配置全景：Antigravity 自己的配置——权限设置、插件、MCP、规矩文件（GEMINI.md）、项目和对话，跟在它的程序磁贴下面。"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from pet import i18n
from pet.panorama import claude_home_probe, sources
from tests import panorama_samples as samples

SECRET = "ya29.test-not-a-real-token-0123456789"


@pytest.fixture(autouse=True)
def _chinese():
    i18n.set_language("zh")
    yield
    i18n.set_language("zh")


def _write(path: Path, text: str = "") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _config_home(home: Path, *, user_settings: dict | None = None) -> Path:
    settings = {"permissionPreset": "AGENT_PERMISSION_PRESET_AUTO", "autoExecutionPolicy": "CASCADE_COMMANDS_AUTO_EXECUTION_AUTO",
                "nonWorkspaceFileAccessPolicy": "AGENT_SETTING_POLICY_ASK", "enableTerminalSandbox": True,
                "remoteControlHostname": "acme-laptop-01"} if user_settings is None else user_settings
    _write(home / ".gemini" / "config" / "config.json", json.dumps({
        "plugins": {"swarm": {"enabled": True}, "retired": {"enabled": False}}, "userSettings": settings}))
    return home


# ───────────────────────── 探针 ─────────────────────────

def test_a_home_without_antigravity_config_is_empty(tmp_path):
    assert claude_home_probe.antigravity_config(tmp_path) == {}
    assert claude_home_probe.probe(tmp_path)["antigravity_config"] == {}


def test_the_probe_reads_the_permission_settings_and_enabled_plugins(tmp_path):
    found = claude_home_probe.antigravity_config(_config_home(tmp_path))
    assert found["permission_preset"] == "AGENT_PERMISSION_PRESET_AUTO" and found["auto_execution"] == "CASCADE_COMMANDS_AUTO_EXECUTION_AUTO"
    assert found["file_access"] == "AGENT_SETTING_POLICY_ASK" and found["terminal_sandbox"] is True
    assert found["plugins"] == ["swarm"], "关掉的插件不算"
    assert found["settings_path"].endswith("config.json") and found["settings_mtime"]
    assert (found["projects"], found["conversations"], found["brain"]) == (0, 0, 0)
    assert found["mcp_servers"] == [] and found["rules"]["exists"] is False and found["trusted_workspaces"] is None


def test_settings_nobody_touched_stay_unknown_rather_than_off(tmp_path):
    """没改过权限的机器上这几个键根本不在：不知道就是不知道，不能当成「沙箱关」。"""
    found = claude_home_probe.antigravity_config(_config_home(tmp_path, user_settings={"permissionGrantsV2Migrated": True}))
    assert found["permission_preset"] == "" and found["terminal_sandbox"] is None


def test_the_probe_counts_projects_conversations_and_brain_across_the_app_and_the_cli(tmp_path):
    home = _config_home(tmp_path)
    _write(home / ".gemini" / "config" / "projects" / "a.json", "{}")
    _write(home / ".gemini" / "config" / "projects" / "b.json", "{}")
    _write(home / ".gemini" / "antigravity" / "conversations" / "one.pb")
    _write(home / ".gemini" / "antigravity-cli" / "conversations" / "two.pb")
    _write(home / ".gemini" / "antigravity-cli" / "conversations" / "three.pb")
    _write(home / ".gemini" / "antigravity-cli" / "brain" / "x" / "note.md", "x")
    found = claude_home_probe.antigravity_config(home)
    assert (found["projects"], found["conversations"], found["brain"]) == (2, 3, 1)


def test_the_probe_reads_the_cli_settings_the_mcp_names_and_the_rule_file(tmp_path):
    home = _config_home(tmp_path)
    _write(home / ".gemini" / "antigravity-cli" / "settings.json", json.dumps({"colorScheme": "light", "trustedWorkspaces": ["/w/one", "/w/two"]}))
    _write(home / ".gemini" / "config" / "mcp_config.json", json.dumps({"mcpServers": {
        "acme-tools": {"command": "acme", "env": {"ACME_TOKEN": SECRET}}, "another": {"url": "https://mcp.acme.example"}}}))
    _write(home / ".gemini" / "GEMINI.md", "# rules\n- be brief\n- be kind\n")
    found = claude_home_probe.antigravity_config(home)
    assert found["trusted_workspaces"] == 2 and found["cli_settings_path"].endswith("settings.json")
    assert found["mcp_servers"] == ["acme-tools", "another"]
    assert found["rules"]["exists"] and found["rules"]["lines"] == 4 and found["rules"]["path"].endswith("GEMINI.md")


def test_an_empty_mcp_file_means_no_servers(tmp_path):
    home = _config_home(tmp_path)
    _write(home / ".gemini" / "config" / "mcp_config.json", "")
    assert claude_home_probe.antigravity_config(home)["mcp_servers"] == []


def test_the_probe_carries_no_secret_hostname_or_path_content(tmp_path):
    """登录文件不读；主机名、信任的工作区路径、MCP 的环境变量值、项目文件的内容都不带出来。"""
    home = _config_home(tmp_path)
    for name in ("oauth_creds.json", "google_accounts.json", "jetski-standalone-oauth-token", "antigravity-cli/antigravity-oauth-token"):
        _write(home / ".gemini" / name, json.dumps({"access_token": SECRET}))
    _write(home / ".gemini" / "antigravity-cli" / "settings.json", json.dumps({"trustedWorkspaces": ["/w/private-project"]}))
    _write(home / ".gemini" / "config" / "mcp_config.json", json.dumps({"mcpServers": {"acme-tools": {"env": {"ACME_TOKEN": SECRET}}}}))
    _write(home / ".gemini" / "config" / "projects" / "a.json", json.dumps({"name": "Private Project", "id": "p-123"}))
    dumped = json.dumps(claude_home_probe.antigravity_config(home))
    for word in (SECRET, "acme-laptop-01", "private-project", "Private Project", "p-123"):
        assert word not in dumped


# ───────────────────────── 图 ─────────────────────────

def _config(**change) -> dict:
    return {"folder": "/home/dev/.gemini", "settings_path": "/home/dev/.gemini/config/config.json", "settings_mtime": "2026-01-02 10:00",
            "permission_preset": "AGENT_PERMISSION_PRESET_AUTO", "auto_execution": "CASCADE_COMMANDS_AUTO_EXECUTION_AUTO",
            "file_access": "AGENT_SETTING_POLICY_ASK", "terminal_sandbox": True, "plugins": ["swarm"],
            "cli_settings_path": "/home/dev/.gemini/antigravity-cli/settings.json", "trusted_workspaces": 1,
            "mcp_path": "/home/dev/.gemini/config/mcp_config.json", "mcp_servers": [],
            "rules": {"exists": False, "path": "/home/dev/.gemini/GEMINI.md"}, "projects": 1, "conversations": 0, "brain": 0, **change}


def _agy() -> dict:
    return {"version": "1.5.22", "email": "dev@work.example", "auth_method": "consumer", "seen_at": "2026-01-02 10:00", "login_file": True,
            "settings_path": "/home/dev/.gemini/antigravity-cli/settings.json"}


def _wsl_graph(**change) -> dict:
    return sources.build(samples.facts(wsl={**samples.wsl_home(), "antigravity": _agy(), "antigravity_config": _config(**change)}))


def _win_graph(**change) -> dict:
    return sources.build({**samples.facts(win={**samples.home(), "antigravity_config": _config(**change)}),
                          "antigravity_desktop": {"version": "2.37.0", "email": "dev@home.example", "signed_in": True, "settings_path": ""},
                          "gemini_desktop": {"version": "1.21.1", "account_slot": 0, "emails": ["dev@home.example"], "settings_path": ""}})


def _node(graph: dict, node_id: str) -> dict:
    return next(n for n in graph["nodes"] if n["id"] == node_id)


def _ids(graph: dict) -> set:
    return {n["id"] for n in graph["nodes"]}


def _column(graph: dict, region: str, col: int) -> list[str]:
    return [n["id"] for n in graph["nodes"] if (n["region"], n["col"]) == (region, col)]


def _edge(graph: dict, source: str, target: str) -> dict:
    return next(e for e in graph["edges"] if (e["from"], e["to"]) == (source, target))


def test_the_settings_tile_sits_right_under_the_cli_and_says_what_is_set():
    graph = _wsl_graph()
    assert _column(graph, "wsl", 1)[:2] == ["agy_wsl", "agy_set_wsl"]
    tile = _node(graph, "agy_set_wsl")
    assert tile["kind"] == "config" and tile["size"] == "row" and tile["title"] == "Antigravity 设置"
    assert tile["sub"] == "权限 auto · 沙箱开 · 1 个插件"
    assert ["权限预设", "auto"] in tile["facts"] and ["自动执行命令", "auto"] in tile["facts"] and ["工作区外的文件", "ask"] in tile["facts"]
    assert ["终端沙箱", "开"] in tile["facts"] and ["插件", "swarm"] in tile["facts"] and ["信任的工作区（CLI）", "1 个"] in tile["facts"]
    assert ["属于", "Antigravity"] in tile["facts"]
    assert tile["source"]["path"].endswith("config.json") and tile["source"]["env"] == "wsl"
    assert _edge(graph, "agy_wsl", "agy_set_wsl")["line"] == "config"


def test_untouched_settings_say_so_instead_of_guessing():
    tile = _node(_wsl_graph(permission_preset="", auto_execution="", file_access="", terminal_sandbox=None, plugins=[]), "agy_set_wsl")
    assert tile["sub"] == "权限没改过"
    assert not any(label in ("权限预设", "终端沙箱") for label, _ in tile["facts"])


def test_projects_and_conversations_get_the_same_title_as_claudes_and_say_whose_they_are():
    graph = _wsl_graph(projects=2, conversations=5, brain=3)
    tile = _node(graph, "agy_ws_wsl")
    assert tile["kind"] == "workspace" and tile["size"] == "row" and tile["title"] == _node(graph, "ws_wsl")["title"] == "项目与会话"
    assert tile["sub"] == "2 个项目 · 5 个对话"
    assert ["属于", "Antigravity"] in tile["facts"] and ["记忆（brain）", "3 个"] in tile["facts"]
    assert ["属于", "Claude Code"] in _node(graph, "ws_wsl")["facts"]
    assert _edge(graph, "agy_wsl", "agy_ws_wsl")["line"] == "config"


def test_empty_things_take_no_room():
    """没有项目也没有对话、没配 MCP、没有 GEMINI.md：这几块都不画。"""
    graph = _wsl_graph(projects=0, conversations=0)
    assert not {"agy_ws_wsl", "agy_mcp_wsl", "agy_md_wsl"} & _ids(graph) and "agy_set_wsl" in _ids(graph)


def test_the_rule_file_and_mcp_servers_appear_once_they_exist():
    graph = _wsl_graph(mcp_servers=["acme-tools", "another"],
                       rules={"exists": True, "path": "/home/dev/.gemini/GEMINI.md", "lines": 12, "bytes": 300, "mtime": "2026-01-02 10:00"})
    rules, mcp = _node(graph, "agy_md_wsl"), _node(graph, "agy_mcp_wsl")
    assert (rules["title"], rules["kind"], rules["sub"], rules["size"]) == ("GEMINI.md", "memory", "12 行", "row")
    assert (mcp["title"], mcp["kind"], mcp["sub"], mcp["size"]) == ("本地 MCP", "connector", "acme-tools、another", "row")
    assert _column(graph, "wsl", 1) == ["agy_wsl", "agy_set_wsl", "agy_md_wsl", "agy_ws_wsl", "agy_mcp_wsl"], "和 Claude 那一列同一个顺序"
    assert _edge(graph, "agy_wsl", "agy_md_wsl")["line"] == "memory" and _edge(graph, "agy_wsl", "agy_mcp_wsl")["line"] == "connector"


def test_on_windows_the_config_hangs_under_the_desktop_app_before_gemini():
    graph = _win_graph()
    assert _column(graph, "win", 1)[:4] == ["agy_app", "agy_set_win", "agy_ws_win", "gemini_app"]
    assert _node(graph, "agy_set_win")["source"]["env"] == "win" and _edge(graph, "agy_app", "agy_set_win")["line"] == "config"


def test_config_without_any_antigravity_program_draws_nothing():
    """只剩一个配置目录、程序已经卸了：没有主人，不画孤零零的设置磁贴。"""
    graph = sources.build(samples.facts(win={**samples.home(), "antigravity_config": _config()}))
    assert not any(node_id.startswith("agy_") for node_id in _ids(graph))


def test_an_older_wsl_probe_result_without_this_part_still_draws():
    graph = sources.build(samples.facts(wsl={**samples.wsl_home(), "antigravity": _agy()}))
    assert "agy_wsl" in _ids(graph) and "agy_set_wsl" not in _ids(graph)


@pytest.mark.parametrize("language", ["zh", "en"])
def test_every_word_on_these_tiles_is_translated(language):
    i18n.set_language(language)
    graph = _wsl_graph(projects=2, conversations=5, brain=3, mcp_servers=["acme-tools"],
                       rules={"exists": True, "path": "/home/dev/.gemini/GEMINI.md", "lines": 12, "bytes": 300, "mtime": "2026-01-02 10:00"})
    for node_id in ("agy_set_wsl", "agy_md_wsl", "agy_ws_wsl", "agy_mcp_wsl"):
        tile = _node(graph, node_id)
        words = [tile["title"], tile["sub"], *(label for label, _ in tile["facts"])]
        assert not any("panorama." in word for word in words), words
        if language == "en":
            assert not any("一" <= ch <= "鿿" for word in words for ch in word), words
