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
    assert out["account_slot"] == 1 and out["settings_path"].endswith("settings.json")
    assert "device-id" not in json.dumps(out)


@pytest.mark.parametrize("url", ["", "https://gemini.google.com/app"])
def test_without_a_slot_in_the_address_the_count_is_unknown(tmp_path, url):
    assert probes.gemini_desktop(_gemini(tmp_path, url))["account_slot"] is None


def test_no_gemini_app_is_empty(tmp_path):
    assert probes.gemini_desktop(tmp_path) == {}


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


def test_the_gemini_app_says_its_accounts_cannot_be_read_instead_of_guessing():
    facts = {**samples.facts(), "gemini_desktop": {"version": "1.21.1", "account_slot": 1, "settings_path": "C:\\x\\settings.json"}}
    graph = sources.build(facts)
    account = _node(graph, "acct_gemini")
    assert account["state"] == "unknown" and "2" in account["sub"] and "@" not in json.dumps(account, ensure_ascii=False)
    assert _line(graph, "gemini_app", "acct_gemini") == "unknown"
    assert any(q["sev"] == "unknown" and q["node"] == "acct_gemini" for q in graph["quests"])


def test_without_either_the_map_has_no_google_tiles():
    ids = {n["id"] for n in sources.build(samples.facts())["nodes"]}
    assert not ids & {"agy_wsl", "agy_win", "acct_agy_wsl", "acct_agy_win", "gemini_app", "acct_gemini"}


@pytest.mark.parametrize("language", ["zh", "en"])
def test_every_word_on_these_tiles_is_translated(language):
    i18n.set_language(language)
    facts = {**samples.facts(wsl=_wsl(login_file=False, email=""), win={**samples.home(), "antigravity": _agy()}),
             "gemini_desktop": {"version": "", "account_slot": None, "settings_path": ""}}
    assert "panorama." not in json.dumps(sources.build(facts), ensure_ascii=False)
