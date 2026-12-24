# -*- coding: utf-8 -*-
"""配置全景：Windows 上的 Antigravity 把插件的 OAuth 登录记在系统钥匙串（Windows 凭据管理器）里，不写 Linux 那份
``~/.config/antigravity/plugin-secrets.json``；连接器磁贴正面也写上插件名。
"""
from __future__ import annotations

import ctypes
import json
import sys
from pathlib import Path

import pytest

from pet import i18n
from pet.panorama import claude_home_probe, sources
from tests import panorama_samples as samples

SECRET = "gho_test_not_a_real_github_token_0123456789"
CLIENT_SECRET = "test-not-a-real-client-secret"
SCOPE = "u0123456789abcdef"


@pytest.fixture(autouse=True)
def _chinese():
    i18n.set_language("zh")
    yield
    i18n.set_language("zh")


def _write(path: Path, text: str = "") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _win_home(home: Path, *, scope: str | None = SCOPE) -> Path:
    _write(home / ".gemini" / "config" / "config.json", json.dumps({
        "plugins": {"github": {"enabled": True, "installedFrom": {"marketplace": "antigravity-plugins-official", "version": "0.0.18"}},
                    "swarm": {"enabled": True}},
        "userSettings": {}}))
    folder = home / ".gemini" / "config" / "plugins" / "github"
    _write(folder / "plugin.json", json.dumps({"name": "github", "displayName": "GitHub", "version": "0.0.18"}))
    _write(folder / "skills" / "github" / "SKILL.md", "# github")
    _write(folder / "auth.json", json.dumps({"providers": {"github": {
        "type": "oauth2",
        "domains": ["api.github.com", "github.com"],
        "oauth2": {"clientId": "Ov23test000000000000", "clientSecret": CLIENT_SECRET,
                   "tokenUrl": "https://github.com/login/oauth/access_token",
                   "scopes": ["repo", "read:org", "gist", "workflow"]},
        "env": {"GH_TOKEN": "{access_token}"}}}}))
    if scope is not None:
        _write(home / "AppData" / "Roaming" / "Antigravity" / "credential-user-scope", scope)
    return home


def _keyring_entries(*identities: str, scope: str = SCOPE, when: str = "2026-12-24 13:54") -> list[tuple[str, str, str]]:
    out: list[tuple[str, str, str]] = []
    for index, who in enumerate(identities):
        base = f"antigravity.plugins:{scope}/oauth2:{index + 1:016x}"
        out.append((f"{base}@1", when, ""))
        out.append((f"{base}@1_IDENTITY", when, who))
        out.append((f"{base}_ACCOUNTS", when, ""))
    return out


# ───────────────────────── 探针：Windows 凭据管理器与 AppData 回退文件 ─────────────────────────

def test_windows_keyring_sign_ins_are_counted_for_the_homes_scope(tmp_path):
    home = _win_home(tmp_path)
    seen_scopes: list[str] = []

    def fake_credentials(scope: str):
        seen_scopes.append(scope)
        return _keyring_entries("acme-dev")

    found = claude_home_probe.antigravity_config(home, credentials=fake_credentials)
    logins = found["plugin_logins"]
    assert seen_scopes == [SCOPE]
    assert (logins["exists"], logins["store"], logins["records"], logins["identities"]) == (True, "keyring", 1, ["acme-dev"])
    assert logins["path"] == "" and logins["mtime"] == "2026-12-24 13:54"
    dumped = json.dumps(found)
    assert SECRET not in dumped and CLIENT_SECRET not in dumped and "Ov23test" not in dumped


def test_empty_windows_keyring_means_zero_sign_ins_not_unreadable(tmp_path):
    """钥匙串读得到、只是这一项下还没有条目：应报 0 份登录记录（待授权），而不是「登录存在别处，读不到」。"""
    found = claude_home_probe.antigravity_config(_win_home(tmp_path), credentials=lambda _scope: [])
    logins = found["plugin_logins"]
    assert (logins["exists"], logins["store"], logins["records"], logins["identities"], logins["mtime"]) == (True, "keyring", 0, [], "")


def test_without_a_valid_scope_file_the_host_keyring_is_never_touched(tmp_path):
    calls = []
    for index, bad_scope in enumerate((None, "", "../other", "not-a-scope")):
        home = _win_home(tmp_path / f"case-{index}", scope=bad_scope)
        logins = claude_home_probe.antigravity_plugin_logins(home, credentials=lambda s: (calls.append(s), [])[1])
        assert logins["exists"] is False and logins["records"] == 0
    assert calls == []


def test_windows_roaming_plugin_secrets_file_is_also_recognised_when_present(tmp_path):
    home = _win_home(tmp_path, scope=None)
    secret_file = _write(home / "AppData" / "Roaming" / "Antigravity" / "plugin-secrets.json", json.dumps({
        f"{SCOPE}/oauth2:0000000000000001@1": {"access_token": SECRET},
        f"{SCOPE}/oauth2:0000000000000001@1_IDENTITY": "acme-dev",
    }))
    logins = claude_home_probe.antigravity_plugin_logins(home, credentials=lambda _s: pytest.fail("file already answered"))
    assert (logins["exists"], logins["records"], logins["identities"], logins["path"]) == (True, 1, ["acme-dev"], str(secret_file))
    assert SECRET not in json.dumps(logins)


def test_win32_credential_enumerator_reads_only_identity_blobs_and_frees_buffer():
    """直接测 ctypes 枚举层：令牌条目的 CredentialBlob 即使指着坏地址也不许碰，只解码 _IDENTITY，最后必须 CredFree。"""
    class FileTime(ctypes.Structure):
        _fields_ = [("dwLowDateTime", ctypes.c_uint32), ("dwHighDateTime", ctypes.c_uint32)]

    class CredentialW(ctypes.Structure):
        _fields_ = [
            ("Flags", ctypes.c_uint32), ("Type", ctypes.c_uint32), ("TargetName", ctypes.c_wchar_p), ("Comment", ctypes.c_wchar_p),
            ("LastWritten", FileTime), ("CredentialBlobSize", ctypes.c_uint32),
            ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)), ("Persist", ctypes.c_uint32),
            ("AttributeCount", ctypes.c_uint32), ("Attributes", ctypes.c_void_p),
            ("TargetAlias", ctypes.c_wchar_p), ("UserName", ctypes.c_wchar_p),
        ]

    PCredentialW = ctypes.POINTER(CredentialW)
    # 2026-06-15 12:30:00 UTC → Windows FILETIME (100ns ticks since 1601-01-01)
    ticks = int((1781526600 + 11644473600) * 10_000_000)
    ft = FileTime(ticks & 0xFFFFFFFF, ticks >> 32)
    who_bytes = (ctypes.c_ubyte * 8)(*b"acme-dev")
    token_bytes = (ctypes.c_ubyte * len(SECRET))(*SECRET.encode("utf-8"))

    c_token = CredentialW(TargetName=f"antigravity.plugins:{SCOPE}/oauth2:7df3395843dd0845@1",
                          LastWritten=ft, CredentialBlobSize=len(SECRET), CredentialBlob=token_bytes)
    c_ident = CredentialW(TargetName=f"antigravity.plugins:{SCOPE}/oauth2:7df3395843dd0845@1_IDENTITY",
                          LastWritten=ft, CredentialBlobSize=8, CredentialBlob=who_bytes)
    c_accts = CredentialW(TargetName=f"antigravity.plugins:{SCOPE}/oauth2:7df3395843dd0845_ACCOUNTS",
                          LastWritten=ft, CredentialBlobSize=0, CredentialBlob=None)
    array = (PCredentialW * 3)(ctypes.pointer(c_token), ctypes.pointer(c_ident), ctypes.pointer(c_accts))
    freed: list[int] = []
    filters: list[str] = []

    class FakeAdvapi:
        @staticmethod
        def CredEnumerateW(filter_str, _flags, count_ptr, creds_ptr):
            filters.append(filter_str)
            count_ptr._obj.value = 3
            creds_ptr._obj.value = ctypes.addressof(array)
            return 1

        @staticmethod
        def CredFree(ptr):
            freed.append(ptr)

    rows = claude_home_probe._agy_win_plugin_credentials(SCOPE, advapi=FakeAdvapi)
    assert filters == [f"antigravity.plugins:{SCOPE}/*"]
    assert len(freed) == 1
    assert [target.rsplit("/", 1)[-1] for target, _, _ in rows] == [
        "oauth2:7df3395843dd0845@1", "oauth2:7df3395843dd0845@1_IDENTITY", "oauth2:7df3395843dd0845_ACCOUNTS"]
    assert [who for _, _, who in rows] == ["", "acme-dev", ""]
    assert all(len(when) == 16 for _, when, _ in rows)
    assert SECRET not in json.dumps(rows)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows Credential Manager only")
def test_win32_credential_enumerator_treats_not_found_as_empty_list():
    assert claude_home_probe._agy_win_plugin_credentials("u00000000deadbeef") == []


# ───────────────────────── 图：磁贴正面显示插件名、钥匙串来源不造假文件路径 ─────────────────────────

def _node(graph: dict, node_id: str) -> dict:
    return next(n for n in graph["nodes"] if n["id"] == node_id)


def _edge(graph: dict, source: str, target: str) -> dict:
    return next(e for e in graph["edges"] if (e["from"], e["to"]) == (source, target))


def test_github_plugin_signed_in_via_windows_keyring_shows_connected_and_names_github_on_the_tile(tmp_path):
    home = _win_home(tmp_path)
    agy_cfg = claude_home_probe.antigravity_config(home, credentials=lambda _s: _keyring_entries("acme-dev"))
    graph = sources.build({
        **samples.facts(win={**samples.home(), "antigravity_config": agy_cfg}),
        "antigravity_desktop": {"version": "2.43.1", "email": "dev@home.example", "signed_in": True, "settings_path": ""},
    })
    tile = _node(graph, "conn_agy_win_ok")
    assert (tile["title"], tile["state"], tile["sub"], tile["lines"]) == ("Antigravity connector", "ok", "已连 1 个", ["GitHub"])
    assert [i["name"] for i in tile["items"]] == ["GitHub"]
    assert (tile["items"][0]["state"], tile["items"][0]["detail"]) == ("ok", "有登录记录")
    assert ["登录的账号", "acme-dev"] in tile["facts"]
    assert ["登录记录", "1 份"] in tile["facts"]
    assert ["位置", "系统钥匙串"] in tile["facts"]
    assert ["改于", "2026-12-24 13:54"] in tile["facts"]
    assert tile["source"]["dir"] is True and tile["source"]["path"].replace("\\", "/").endswith(".gemini/config/plugins")
    assert _edge(graph, "agy_app", "conn_agy_win_ok")["state"] == "ok"
    assert not any(n["id"] == "conn_agy_win_rest" for n in graph["nodes"])


@pytest.mark.parametrize("language", ["zh", "en"])
def test_windows_keyring_connector_tile_has_no_untranslated_copy(tmp_path, language):
    i18n.set_language(language)
    agy_cfg = claude_home_probe.antigravity_config(_win_home(tmp_path), credentials=lambda _s: _keyring_entries("acme-dev"))
    graph = sources.build({
        **samples.facts(win={**samples.home(), "antigravity_config": agy_cfg}),
        "antigravity_desktop": {"version": "2.43.1", "email": "dev@home.example", "signed_in": True, "settings_path": ""},
    })
    tile = _node(graph, "conn_agy_win_ok")
    words = [tile["title"], tile["sub"], *tile.get("lines", []), *(part for fact in tile["facts"] for part in fact)]
    assert not any("panorama." in word or "stores." in word for word in words), words
    if language == "en":
        assert not any("一" <= ch <= "鿿" for word in words for ch in word), words


def test_crowded_connector_tiles_omit_the_names_line_so_two_rows_of_pips_still_fit():
    many = [{"name": f"Svc{i}", "state": "ok", "detail": "Connected"} for i in range(14)]
    wsl = {**samples.wsl_home(), "connectors": many}
    tile = _node(sources.build(samples.facts(wsl=wsl)), "conn_w_ok")
    assert tile["sub"] == "已连 14 个" and tile.get("lines", []) == []
