# -*- coding: utf-8 -*-
"""配置全景：Google 那一家——Antigravity CLI（``agy``）登录的是谁，Windows 上的 Gemini 桌面版装没装、登了几个账号。"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from pet import i18n
from pet.panorama import claude_home_probe, probes, sources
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


def _log(home: Path, stamp: str, *lines: str) -> None:
    _write(home / ".gemini" / "antigravity-cli" / "log" / f"cli-{stamp}.log", "\n".join(lines))


def _signed_in(email: str, method: str = "consumer") -> str:
    return f"I0102 03:04:05.1 920 server_oauth.go:221] applyAuthResult: email={email}, authMethod={method}, quotaProject="


def _agy_home(home: Path) -> Path:
    _write(home / ".gemini" / "bin" / "agy.version.json", json.dumps({"version": "1.5.22"}))
    _write(home / ".gemini" / "antigravity-cli" / "settings.json", "{}")
    _write(home / ".gemini" / "antigravity-cli" / "antigravity-oauth-token", SECRET)
    return home


# ───────────────────────── 探针：agy ─────────────────────────

def test_the_account_comes_from_the_newest_log_that_names_one(tmp_path):
    home = _agy_home(tmp_path)
    _log(home, "20260101_090000", _signed_in("old@acme.example"))
    _log(home, "20260102_100000", _signed_in("first@acme.example"), "noise", _signed_in("dev@acme.example"))
    _log(home, "20260103_110000", "You are not logged into Antigravity.")          # 更新，但没提账号：往前找
    out = claude_home_probe.antigravity_cli(str(home))
    assert out["email"] == "dev@acme.example" and out["auth_method"] == "consumer", "同一份日志里取最后一次登录"
    assert out["seen_at"] == "2026-01-02 10:00" and out["version"] == "1.5.22" and out["login_file"] is True


def test_the_token_file_is_never_read(tmp_path, monkeypatch):
    home = _agy_home(tmp_path)
    _log(home, "20260102_100000", _signed_in("dev@acme.example"))
    real_open, opened = open, []
    monkeypatch.setattr("builtins.open", lambda path, *a, **k: (opened.append(str(path)), real_open(path, *a, **k))[1])
    out = claude_home_probe.probe(home)
    assert not any("token" in Path(path).name or "oauth" in Path(path).name for path in opened)
    assert SECRET not in json.dumps(out) and out["antigravity"]["email"] == "dev@acme.example"


def test_a_home_without_the_cli_says_nothing(tmp_path):
    (tmp_path / ".gemini").mkdir()                       # 只有旧的 Gemini CLI 也会有这个目录
    assert claude_home_probe.antigravity_cli(str(tmp_path)) == {}
    assert claude_home_probe.probe(tmp_path)["antigravity"] == {}


# ───────────────────────── 探针：Gemini 桌面版 ─────────────────────────

def _gemini(home: Path, url: str = "https://gemini.google.com/u/1/app") -> Path:
    local, roaming = home / "AppData" / "Local" / "Google" / "Gemini", home / "AppData" / "Roaming" / "gemini"
    (local / "app-1.9.0").mkdir(parents=True)
    (local / "app-1.21.1").mkdir()
    _write(roaming / "settings.json", json.dumps({"lastAccountUrl": url, "localDeviceId": "device-id"}))
    return home


def test_the_gemini_app_gives_its_version_and_how_many_accounts_at_least(tmp_path):
    out = probes.gemini_desktop(_gemini(tmp_path))
    assert out["version"] == "1.21.1", "按数字比，不按字母比"
    assert out["account_slot"] == 1 and out["settings_path"].endswith("settings.json") and out["emails"] == []
    assert "device-id" not in json.dumps(out)


@pytest.mark.parametrize("url", ["", "https://gemini.google.com/app"])
def test_without_a_slot_in_the_address_the_count_is_unknown(tmp_path, url):
    assert probes.gemini_desktop(_gemini(tmp_path, url))["account_slot"] is None


def test_no_gemini_app_is_empty(tmp_path):
    assert probes.gemini_desktop(tmp_path) == {}


def _chrome(home: Path, *profiles: tuple[str, str]) -> None:
    rows = {f"Profile {i}": {"gaia_id": gaia, "user_name": email} for i, (gaia, email) in enumerate(profiles)}
    _write(home / "AppData" / "Local" / "Google" / "Chrome" / "User Data" / "Local State",
           json.dumps({"os_crypt": {"encrypted_key": SECRET}, "profile": {"info_cache": rows}}))


def test_gemini_accounts_are_named_by_the_id_chrome_also_knows(tmp_path):
    """Gemini 给每个账号留一份 ``flags/<账号数字 ID>.json``；Chrome 的 profile 列表里有同一个 ID 和它的邮箱。"""
    home = _gemini(tmp_path)
    flags = home / "AppData" / "Roaming" / "gemini" / "flags"
    for name in ("111", "333", "default", "active_account"):
        _write(flags / f"{name}.json", "{}")
    _chrome(home, ("111", "dev@home.example"), ("222", "other@acme.example"))
    out = probes.gemini_desktop(home)
    assert out["emails"] == ["dev@home.example"], "只带出对得上的；Chrome 里别的账号和 Gemini 无关，不带"
    assert SECRET not in json.dumps(out) and "other@" not in json.dumps(out)


def test_a_broken_chrome_profile_list_only_costs_the_emails(tmp_path):
    home = _gemini(tmp_path)
    _write(home / "AppData" / "Roaming" / "gemini" / "flags" / "111.json", "{}")
    _write(home / "AppData" / "Local" / "Google" / "Chrome" / "User Data" / "Local State", '{"profile": {"info_cache": ["odd"]}}')
    assert probes.gemini_desktop(home)["emails"] == []


# ───────────────────────── 探针：Antigravity 桌面版 ─────────────────────────

OUT_LINE, IN_LINE = "E1202 errorreport.go:282] You are not logged into Antigravity.", "I1202 http_helpers.go:787] URL: https://x/v1internal:loadCodeAssist Trace: 0x1"


def _antigravity(home: Path, *log: str, email: str = "dev@home.example") -> Path:
    _write(home / "AppData" / "Local" / "Programs" / "antigravity" / "Antigravity.exe")
    data = home / "AppData" / "Roaming" / "Antigravity"
    _write(data / "app_storage.json", json.dumps({"agy.onboarding.lastLoginUsername": email, "aux-pane-v2-session": "do-not-copy-me"}))
    _write(data / "logs" / "main.log", "[info] Starting app (v2.36.0) with\n[info] Starting app (v2.37.0) with dynamic port")
    _write(data / "logs" / "language_server.log", "\n".join(log))
    return home


@pytest.mark.parametrize("log, signed_in", [
    ((OUT_LINE, IN_LINE), True), ((OUT_LINE, IN_LINE, OUT_LINE), False), ((IN_LINE,), True), ((OUT_LINE,), False), (("noise",), None)])
def test_the_last_word_in_the_log_says_whether_it_is_signed_in(tmp_path, log, signed_in):
    out = probes.antigravity_desktop(_antigravity(tmp_path, *log))
    assert out["signed_in"] is signed_in and out["email"] == "dev@home.example" and out["version"] == "2.37.0"
    assert "do-not-copy-me" not in json.dumps(out)


def test_no_antigravity_app_is_empty_and_a_fresh_one_has_no_account(tmp_path):
    assert probes.antigravity_desktop(tmp_path) == {}
    _write(tmp_path / "AppData" / "Local" / "Programs" / "antigravity" / "Antigravity.exe")
    out = probes.antigravity_desktop(tmp_path)
    assert (out["version"], out["email"], out["signed_in"]) == ("", "", None)


# ───────────────────────── 图 ─────────────────────────

def _node(graph: dict, node_id: str) -> dict:
    return next(n for n in graph["nodes"] if n["id"] == node_id)


def _agy(**change) -> dict:
    return {"version": "1.5.22", "email": "dev@work.example", "auth_method": "consumer", "seen_at": "2026-01-02 10:00", "login_file": True,
            "settings_path": "/home/dev/.gemini/antigravity-cli/settings.json", **change}


def _wsl(**change) -> dict:
    return {**samples.wsl_home(), "antigravity": _agy(**change)}


def _line(graph: dict, source: str, target: str) -> str:
    return next(e["state"] for e in graph["edges"] if (e["from"], e["to"]) == (source, target))


def test_the_wsl_cli_and_its_account_are_tiles_on_the_work_side():
    graph = sources.build(samples.facts(wsl=_wsl()))
    account, cli = _node(graph, "acct_agy_wsl"), _node(graph, "agy_wsl")
    assert account["sub"] == "dev@work.example" and account["state"] == "ok" and account["region"] == "cloud_work"
    assert cli["region"] == "wsl" and "1.5.22" in cli["sub"] and cli["source"]["env"] == "wsl"
    assert _line(graph, "agy_wsl", "acct_agy_wsl") == "ok"


def test_an_account_known_only_from_the_log_is_not_green():
    """没有登录文件：可能退出了，也可能存在系统钥匙串里——不知道，就不显示「通」。"""
    graph = sources.build(samples.facts(wsl=_wsl(login_file=False)))
    assert _node(graph, "acct_agy_wsl")["state"] == "unknown" and _line(graph, "agy_wsl", "acct_agy_wsl") == "unknown"


def test_never_signed_in_is_broken_and_says_so():
    graph = sources.build(samples.facts(wsl=_wsl(login_file=False, email="", auth_method="", seen_at="")))
    assert _node(graph, "acct_agy_wsl")["state"] == "bad" and _line(graph, "agy_wsl", "acct_agy_wsl") == "broken"
    assert any(q["node"] == "acct_agy_wsl" for q in graph["quests"])


def test_the_same_cli_on_windows_lands_on_the_personal_side():
    win = {**samples.home(), "antigravity": _agy(email="dev@home.example")}
    graph = sources.build(samples.facts(win=win))
    assert _node(graph, "acct_agy_win")["region"] == "cloud_personal" and _node(graph, "agy_win")["region"] == "win"


def _with_gemini(emails=(), slot=1) -> dict:
    return {**samples.facts(), "gemini_desktop": {"version": "1.21.1", "account_slot": slot, "emails": list(emails),
                                                  "settings_path": "C:\\x\\settings.json"}}


def test_the_gemini_app_says_its_accounts_cannot_be_read_instead_of_guessing():
    graph = sources.build(_with_gemini())
    account = _node(graph, "acct_gemini")
    assert account["state"] == "unknown" and "2" in account["sub"] and "@" not in json.dumps(account, ensure_ascii=False)
    assert _line(graph, "gemini_app", "acct_gemini") == "unknown"
    assert any(q["sev"] == "unknown" and q["node"] == "acct_gemini" for q in graph["quests"])


def test_a_gemini_account_that_is_known_is_named_and_the_missing_one_is_still_admitted():
    """上次停在第 2 个登录位，只认出 1 个：写出来，但不说它就是正在用的那个，也不显示「通」。"""
    graph = sources.build(_with_gemini(["dev@home.example"]))
    account = _node(graph, "acct_gemini")
    assert account["sub"] == "dev@home.example" and account["state"] == "unknown"
    assert any("1" in line for line in account["lines"]) and any(q["node"] == "acct_gemini" for q in graph["quests"])


@pytest.mark.parametrize("slot", [0, 1])
def test_all_gemini_accounts_known_is_green(slot):
    graph = sources.build(_with_gemini(["dev@home.example", "dev@work.example"], slot=slot))
    assert _node(graph, "acct_gemini")["state"] == "ok" and _line(graph, "gemini_app", "acct_gemini") == "ok"
    assert not any(q["node"] == "acct_gemini" for q in graph["quests"])


@pytest.mark.parametrize("signed_in, email, state, line", [
    (True, "dev@home.example", "ok", "ok"), (None, "dev@home.example", "unknown", "unknown"),
    (True, "", "unknown", "unknown"), (False, "dev@home.example", "bad", "broken")])
def test_the_antigravity_app_is_a_tile_with_its_account(signed_in, email, state, line):
    facts = {**samples.facts(), "antigravity_desktop": {"version": "2.37.0", "email": email, "signed_in": signed_in, "settings_path": ""}}
    graph = sources.build(facts)
    account, app = _node(graph, "acct_agy_app"), _node(graph, "agy_app")
    assert account["state"] == state and _line(graph, "agy_app", "acct_agy_app") == line
    assert account["region"] == "cloud_personal" and app["region"] == "win" and "2.37.0" in app["sub"]
    assert any(q["node"] == "acct_agy_app" for q in graph["quests"]) is (signed_in is False)


def test_without_either_the_map_has_no_google_tiles():
    ids = {n["id"] for n in sources.build(samples.facts())["nodes"]}
    assert not ids & {"agy_wsl", "agy_win", "acct_agy_wsl", "acct_agy_win", "gemini_app", "acct_gemini", "agy_app", "acct_agy_app"}


def _everything() -> dict:
    """两侧都装齐了的样子：Claude、Antigravity（CLI 和桌面版）、Gemini、两个模型服务、GitHub。"""
    return {**_with_gemini(["dev@home.example"]), "wsl": _wsl(),
            "antigravity_desktop": {"version": "2.37.0", "email": "dev@home.example", "signed_in": True, "settings_path": ""}}


def test_each_account_wears_its_company_mark_instead_of_a_key():
    from pet.panorama import render

    graph = sources.build(_everything())
    icons = {node_id: _node(graph, node_id).get("icon") for node_id in
             ("acct_personal", "acct_work", "acct_agy_wsl", "acct_agy_app", "acct_gemini", "gh_personal")}
    assert icons == {"acct_personal": "claude", "acct_work": "claude", "acct_agy_wsl": "antigravity", "acct_agy_app": "antigravity",
                     "acct_gemini": "gemini", "gh_personal": "github"}
    drawn = render.asset("util.js").decode("utf-8")
    assert all(f"\n  {icon}:'" in drawn.replace("\r\n", "\n") for icon in icons.values()), "页面没有的图标会悄悄退成一个圆点"


@pytest.mark.parametrize("host, icon", [
    ("api.anthropic.com", "claude"), ("generativelanguage.googleapis.com", "gemini"), ("api.acme.example", None),
    ("anthropic.com.evil.example", None), ("", None)])
def test_a_model_service_wears_the_mark_of_the_company_behind_its_address(host, icon):
    graph = sources.build(samples.facts(providers=[{**samples.provider(), "host": host}]))
    assert _node(graph, "prov_api-1").get("icon") == icon


def test_the_cloud_is_grouped_by_company_on_both_sides():
    """云端那一层的高度由最高的一列决定：每家公司一列，账号在上、它自己的 connector 在下，别全堆在一列里。
    公司侧 Claude 的 connector 常常是「已连」「待处理」两块，所以最高三行；个人侧两行。"""
    graph = sources.build(_everything())
    columns: dict[tuple, list] = {}
    for node in graph["nodes"]:
        if node["region"].startswith("cloud_"):
            columns.setdefault((node["region"], node["col"]), []).append(node["id"])
    assert max(len(ids) for (region, _), ids in columns.items() if region == "cloud_personal") == 2, columns
    assert max(map(len, columns.values())) == 3, columns
    assert columns["cloud_personal", 0] == ["acct_personal", "conn_p_rest"]
    assert columns["cloud_personal", 1] == ["acct_agy_app", "acct_gemini"]
    assert columns["cloud_work", 0] == ["acct_work", "conn_w_ok", "conn_w_rest"], "Claude 的 connector 在 Claude 账号下面"
    assert columns["cloud_work", 1] == ["acct_agy_wsl"], "Antigravity 的账号不再叠在 Claude 账号下面"
    assert columns["cloud_work", 2] == ["gh_work"]


@pytest.mark.parametrize("language", ["zh", "en"])
def test_every_word_on_these_tiles_is_translated(language):
    i18n.set_language(language)
    facts = {**samples.facts(wsl=_wsl(login_file=False, email=""), win={**samples.home(), "antigravity": _agy()}),
             "gemini_desktop": {"version": "", "account_slot": None, "emails": ["dev@home.example"], "settings_path": ""},
             "antigravity_desktop": {"version": "", "email": "", "signed_in": False, "settings_path": ""}}
    assert "panorama." not in json.dumps(sources.build(facts), ensure_ascii=False)
