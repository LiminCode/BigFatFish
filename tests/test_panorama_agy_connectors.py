# -*- coding: utf-8 -*-
"""配置全景：Antigravity 自己连出去的东西——要登录外部服务的插件画成它的 connector，全部插件另有一块清单。

探针读真的文件（临时目录）；图那一半喂虚构事实。
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from pet import i18n
from pet.panorama import claude_home_probe, sources
from tests import panorama_samples as samples

SECRET = "ya29.test-not-a-real-token-0123456789"
CLIENT_SECRET = "GOCSPX-test-not-a-real-client-secret"


@pytest.fixture(autouse=True)
def _chinese():
    i18n.set_language("zh")
    yield
    i18n.set_language("zh")


def _write(path: Path, text: str = "") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _plugin(home: Path, name: str, *, title: str = "", version: str = "1.0.0", auth: bool = True, skills=("main",),
            manifest: str = "plugin.json") -> Path:
    folder = home / ".gemini" / "config" / "plugins" / name
    _write(folder / manifest, json.dumps({"name": name, "displayName": title or name.title(), "version": version}))
    for skill in skills:
        _write(folder / "skills" / skill / "SKILL.md", "# skill")
    if auth:
        _write(folder / "auth.json", json.dumps({"providers": {"acme": {
            "type": "oauth2", "domains": ["mail.acme.example", "www.acme.example"],
            "oauth2": {"clientId": "client-1.apps.acme.example", "clientSecret": CLIENT_SECRET, "tokenUrl": "https://acme.example/token",
                       "scopes": ["https://www.acme.example/auth/mail.modify", "https://www.acme.example/auth/userinfo.email"]},
            "env": {"ACME_ACCESS_TOKEN": SECRET}}}}))
    return folder


def _home(home: Path, *, config_plugins: dict | None = None) -> Path:
    _write(home / ".gemini" / "config" / "config.json", json.dumps({
        "plugins": {"swarm": {"enabled": True}, **(config_plugins or {})}, "userSettings": {}}))
    return home


def _logins(home: Path, count: int, email: str = "dev@work.example") -> Path:
    records: dict = {}
    for index in range(count):
        key = f"u0123456789abcdef/oauth2:{index:016x}"
        records[key + "@1"] = {"access_token": SECRET, "refresh_token": SECRET, "token_type": "Bearer", "expiry": "2026-01-02T10:00:00Z"}
        records[key + "@1_IDENTITY"] = email
        records[key + "_ACCOUNTS"] = '["1"]'
    return _write(home / ".config" / "antigravity" / "plugin-secrets.json", json.dumps(records))


# ───────────────────────── 探针 ─────────────────────────

def test_a_home_without_installed_plugins_has_nothing_to_list(tmp_path):
    found = claude_home_probe.antigravity_config(_home(tmp_path))
    assert found["plugin_detail"] == [] and found["plugins"] == ["swarm"]
    assert found["plugin_logins"]["exists"] is False and found["plugin_logins"]["records"] == 0


def test_each_installed_plugin_says_what_it_is_and_what_it_signs_in_to(tmp_path):
    home = _home(tmp_path, config_plugins={"mail": {"installedFrom": {"marketplace": "acme-official", "version": "0.0.10"}}})
    _plugin(home, "mail", title="Acme Mail", version="0.0.10")
    _plugin(home, "chat", auth=False, skills=("a", "b", "c"), manifest=".antigravity-plugin/plugin.json")
    found = claude_home_probe.antigravity_config(home)
    mail, chat = (next(p for p in found["plugin_detail"] if p["name"] == name) for name in ("mail", "chat"))
    assert (mail["title"], mail["version"], mail["source"], mail["enabled"], mail["skills"]) == ("Acme Mail", "0.0.10", "acme-official", True, 1)
    assert mail["auth"] == [{"provider": "acme", "kind": "oauth2", "domains": ["mail.acme.example", "www.acme.example"],
                             "scopes": ["mail.modify", "userinfo.email"]}]
    assert (chat["title"], chat["auth"], chat["skills"], chat["enabled"]) == ("Chat", [], 3, True), "清单放在 .antigravity-plugin/ 里的也认"
    assert found["plugins"] == ["chat", "mail", "swarm"], "装在目录里、配置里没有登记的插件也算数"
    assert found["plugins_path"].replace("\\", "/").endswith(".gemini/config/plugins")


def test_a_plugin_switched_off_in_the_config_is_listed_as_off(tmp_path):
    home = _home(tmp_path, config_plugins={"mail": {"enabled": False}})
    _plugin(home, "mail")
    found = claude_home_probe.antigravity_config(home)
    assert found["plugin_detail"][0]["enabled"] is False and found["plugins"] == ["swarm"]


def test_the_probe_counts_saved_sign_ins_and_names_the_account_without_reading_a_token(tmp_path):
    home = _home(tmp_path)
    _plugin(home, "mail")
    path = _logins(home, 2)
    found = claude_home_probe.antigravity_config(home)
    logins = found["plugin_logins"]
    assert (logins["exists"], logins["records"], logins["identities"]) == (True, 2, ["dev@work.example"])
    assert logins["path"] == str(path) and logins["mtime"]
    dumped = json.dumps(found)
    assert SECRET not in dumped and CLIENT_SECRET not in dumped and "client-1" not in dumped


def test_a_broken_plugin_folder_or_sign_in_file_does_not_stop_the_probe(tmp_path):
    home = _home(tmp_path)
    _write(home / ".gemini" / "config" / "plugins" / "broken" / "plugin.json", "{not json")
    _write(home / ".gemini" / "config" / "plugins" / "broken" / "auth.json", json.dumps({"providers": ["not", "a", "dict"]}))
    _write(home / ".gemini" / "config" / "plugins" / "a-file-not-a-plugin.txt", "x")
    _write(home / ".config" / "antigravity" / "plugin-secrets.json", "[1, 2]")
    found = claude_home_probe.antigravity_config(home)
    assert [(p["name"], p["title"], p["auth"]) for p in found["plugin_detail"]] == [("broken", "broken", [])]
    assert found["plugin_logins"]["exists"] is True and found["plugin_logins"]["records"] == 0


# ───────────────────────── 图 ─────────────────────────

def _detail(name: str, *, auth: bool = True, enabled: bool = True, skills: int = 1) -> dict:
    return {"name": name, "title": name.title(), "version": "0.0.10", "source": "acme-official", "enabled": enabled, "skills": skills,
            "auth": [{"provider": "acme", "kind": "oauth2", "domains": [f"{name}.acme.example"], "scopes": [f"{name}.modify"]}] if auth else []}


def _saved(records: int | None) -> dict:
    """``None`` = 这台机器上没有那份登录记录文件（登录存在别处）。"""
    path = "/home/dev/.config/antigravity/plugin-secrets.json"
    if records is None:
        return {"exists": False, "records": 0, "identities": [], "path": path, "mtime": ""}
    return {"exists": True, "records": records, "identities": ["dev@work.example"] if records else [], "path": path, "mtime": "2026-01-02 10:00"}


def _config(detail=(), records: int | None = 0, **change) -> dict:
    return {"folder": "/home/dev/.gemini", "settings_path": "/home/dev/.gemini/config/config.json", "settings_mtime": "2026-01-02 10:00",
            "permission_preset": "", "auto_execution": "", "file_access": "", "terminal_sandbox": None,
            "plugins": sorted(p["name"] for p in detail if p["enabled"]), "plugin_detail": list(detail), "plugin_logins": _saved(records),
            "plugins_path": "/home/dev/.gemini/config/plugins",
            "cli_settings_path": "", "trusted_workspaces": None, "mcp_path": "/home/dev/.gemini/config/mcp_config.json", "mcp_servers": [],
            "rules": {"exists": False, "path": "/home/dev/.gemini/GEMINI.md"}, "projects": 0, "conversations": 0, "brain": 0, **change}


def _agy() -> dict:
    return {"version": "1.6.1", "email": "dev@work.example", "auth_method": "consumer", "seen_at": "2026-01-02 10:00", "login_file": True,
            "settings_path": "/home/dev/.gemini/antigravity-cli/settings.json"}


def _wsl_graph(detail=(), records: int | None = 0) -> dict:
    return sources.build(samples.facts(wsl={**samples.wsl_home(), "antigravity": _agy(), "antigravity_config": _config(detail, records)}))


def _node(graph: dict, node_id: str) -> dict:
    return next(n for n in graph["nodes"] if n["id"] == node_id)


def _ids(graph: dict) -> set:
    return {n["id"] for n in graph["nodes"]}


def _column(graph: dict, region: str, col: int) -> list[str]:
    return [n["id"] for n in graph["nodes"] if (n["region"], n["col"]) == (region, col)]


def _edge(graph: dict, source: str, target: str) -> dict:
    return next(e for e in graph["edges"] if (e["from"], e["to"]) == (source, target))


def _item(node: dict, name: str) -> dict:
    return next(i for i in node["items"] if i["name"] == name)


MAIL, DRIVE, CHAT = _detail("mail"), _detail("drive"), _detail("chat", auth=False, skills=9)


def test_the_work_cloud_is_one_column_per_company_each_account_above_its_own_connectors():
    graph = _wsl_graph([MAIL, DRIVE, CHAT], records=2)
    assert _column(graph, "cloud_work", 0) == ["acct_work", "conn_w_ok", "conn_w_rest"]
    assert _column(graph, "cloud_work", 1) == ["acct_agy_wsl", "conn_agy_wsl_ok"]
    assert (_node(graph, "conn_w_ok")["title"], _node(graph, "conn_w_ok")["sub"]) == ("Claude connector", "已连 1 个")
    assert _node(graph, "conn_w_rest")["title"] == "Claude connector", "标题只说是谁的：再写上状态，磁贴上就被截掉了"
    assert (_node(graph, "conn_agy_wsl_ok")["title"], _node(graph, "conn_agy_wsl_ok")["sub"]) == ("Antigravity connector", "已连 2 个")


def test_plugins_with_a_saved_sign_in_are_antigravitys_connected_connectors():
    graph = _wsl_graph([MAIL, DRIVE, CHAT], records=2)
    tile = _node(graph, "conn_agy_wsl_ok")
    assert (tile["kind"], tile["size"], tile["state"], tile["sub"]) == ("connector", "tall", "ok", "已连 2 个")
    assert [i["name"] for i in tile["items"]] == ["Mail", "Drive"], "不连外部服务的插件不是 connector"
    mail = _item(tile, "Mail")
    assert (mail["state"], mail["detail"]) == ("ok", "有登录记录")
    assert ["连到哪", "mail.acme.example"] in mail["more"] and ["权限", "mail.modify"] in mail["more"]
    assert ["登录的账号", "dev@work.example"] in tile["facts"] and ["登录记录", "2 份"] in tile["facts"]
    assert tile["source"]["path"].endswith("plugin-secrets.json") and tile["source"]["env"] == "wsl"
    assert (_edge(graph, "agy_wsl", "conn_agy_wsl_ok")["line"], _edge(graph, "agy_wsl", "conn_agy_wsl_ok")["state"]) == ("connector", "ok"), \
        "只是磁盘上有登录记录，没有亲自连过一次：通，但不是「这次探到的」"
    assert "conn_agy_wsl_rest" not in _ids(graph) and not any(q["node"].startswith("conn_agy") for q in graph["quests"])


@pytest.mark.parametrize("records, word", [(0, "没有登录记录"), (1, "登录记录不够，对不上缺的是哪个")])
def test_fewer_sign_ins_than_plugins_that_need_one_is_something_to_handle(records, word):
    graph = _wsl_graph([MAIL, DRIVE], records=records)
    assert "conn_agy_wsl_ok" not in _ids(graph)
    tile = _node(graph, "conn_agy_wsl_rest")
    assert (tile["title"], tile["state"], tile["sub"]) == ("Antigravity connector", "warn", "2 待授权")
    assert {i["detail"] for i in tile["items"]} == {word}
    assert _edge(graph, "agy_wsl", "conn_agy_wsl_rest")["state"] == "warn"
    quest = next(q for q in graph["quests"] if q["node"] == "conn_agy_wsl_rest")
    assert quest["sev"] == "warn" and "2" in quest["text"] and str(records) in quest["text"]


def test_sign_ins_kept_somewhere_this_machine_cannot_read_are_unknown_not_missing():
    graph = _wsl_graph([MAIL], records=None)
    tile = _node(graph, "conn_agy_wsl_rest")
    assert (tile["title"], tile["state"], tile["sub"]) == ("Antigravity connector", "unknown", "1 探测不到")
    assert _item(tile, "Mail")["detail"] == "登录存在别处，读不到"
    assert _edge(graph, "agy_wsl", "conn_agy_wsl_rest")["state"] == "unknown"
    assert not any(q["node"] == "conn_agy_wsl_rest" and q["sev"] == "warn" for q in graph["quests"])


def test_a_plugin_that_is_switched_off_needs_no_sign_in():
    graph = _wsl_graph([MAIL, _detail("drive", enabled=False)], records=1)
    assert [i["name"] for i in _node(graph, "conn_agy_wsl_ok")["items"]] == ["Mail"] and "conn_agy_wsl_rest" not in _ids(graph)


def test_every_installed_plugin_is_listed_under_the_cli_like_claudes_plugins():
    graph = _wsl_graph([MAIL, CHAT, _detail("drive", enabled=False)], records=1)
    tile = _node(graph, "agy_plug_wsl")
    assert (tile["kind"], tile["size"], tile["title"], tile["sub"]) == ("plugin", "row", "插件", "2 个已启用")
    assert _column(graph, "wsl", 1)[-1] == "agy_plug_wsl" and _edge(graph, "agy_wsl", "agy_plug_wsl")["line"] == "config"
    assert (_item(tile, "Mail")["state"], _item(tile, "Mail")["detail"]) == ("ok", "要登录外部服务")
    assert (_item(tile, "Chat")["state"], _item(tile, "Chat")["detail"]) == ("ok", "只有技能，不连外部服务")
    assert (_item(tile, "Drive")["state"], _item(tile, "Drive")["detail"]) == ("off", "已停用")
    assert ["技能", "9 个"] in _item(tile, "Chat")["more"] and ["版本", "0.0.10"] in _item(tile, "Chat")["more"]
    assert ["属于", "Antigravity"] in tile["facts"] and tile["source"]["dir"] is True


def test_only_skill_plugins_means_no_connector_tile_at_all():
    graph = _wsl_graph([CHAT], records=0)
    assert not any(node_id.startswith("conn_agy") for node_id in _ids(graph)) and "agy_plug_wsl" in _ids(graph)


def test_an_older_probe_result_without_the_plugin_list_draws_what_it_drew_before():
    config = _config()
    for key in ("plugin_detail", "plugin_logins", "plugins_path"):
        del config[key]
    graph = sources.build(samples.facts(wsl={**samples.wsl_home(), "antigravity": _agy(), "antigravity_config": config}))
    assert "agy_set_wsl" in _ids(graph) and not {"agy_plug_wsl", "conn_agy_wsl_ok", "conn_agy_wsl_rest"} & _ids(graph)


def test_on_windows_the_connectors_sit_with_the_google_accounts_on_the_personal_side():
    graph = sources.build({**samples.facts(win={**samples.home(), "antigravity_config": _config([MAIL], records=1)}),
                           "antigravity_desktop": {"version": "2.37.0", "email": "dev@home.example", "signed_in": True, "settings_path": ""}})
    assert _column(graph, "cloud_personal", 1) == ["acct_agy_app", "conn_agy_win_ok"]
    assert _edge(graph, "agy_app", "conn_agy_win_ok")["state"] == "ok" and _node(graph, "conn_agy_win_ok")["source"]["env"] == "win"


@pytest.mark.parametrize("language", ["zh", "en"])
@pytest.mark.parametrize("records", [None, 0, 1, 2])
def test_every_word_on_these_tiles_is_translated(language, records):
    i18n.set_language(language)
    graph = _wsl_graph([MAIL, DRIVE, CHAT, _detail("off", enabled=False)], records=records)
    tiles = [n for n in graph["nodes"] if n["id"].startswith(("conn_agy", "agy_plug"))]
    assert tiles
    words = [q["text"] for q in graph["quests"] if q["node"].startswith("conn_agy")]
    for tile in tiles:
        words += [tile["title"], tile["sub"], *(part for fact in tile["facts"] for part in fact)]
        for item in tile.get("items", []):
            words += [item["detail"], *(label for label, _ in item.get("more", []))]
    assert not any("panorama." in word for word in words), words
    if language == "en":
        assert not any("一" <= ch <= "鿿" for word in words for ch in word), words
