# -*- coding: utf-8 -*-
"""「模型服务」搬到配置全景（2026-12-23）：每个服务是一组设置，从它自己的磁贴打开，能看、能改、能测、能设为使用中。

和别的组不同：有几组要看配置里有几个服务，所以这些组是现生成的（``pet/model_services.py``，id 是 ``model_service.<服务 id>``）。
守住的几条：

- 改一个服务，``chat`` 里别的东西（别的服务、人设、这个版本不认识的键）一个字不变，也不从接口漏出去；
- Key 只进不出（ADR 0034），「测试连接」的回答里也不许带出它；
- 「使用中」只能打开，不能关：总得有一个在用；
- 设置窗口不再有这些控件，它保存时不会把页面刚改的值盖回去。
"""
from __future__ import annotations

import copy
import json
import os
import threading

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

from pet import i18n, model_services, settings_audit
from pet import settings_table as st
from pet.config import Config
from pet.panorama import actions, render, sources
from pet.panorama import settings_api as api
from tests import panorama_samples as samples
from tests.test_panorama_page import FAKE_DOM, _evaluate

app = QApplication.instance() or QApplication([])
CLAUDE, OTHER = "model_service.api-2", "model_service.openai-main"
OLD_KEY, NEW_KEY = "sk-test-old-000000AAAA", "sk-test-new-000000ZZZZ"
IDS = ["in_use", "name", "model", "key", "effort", "base_url", "timeout", "temperature", "max_tokens", "verify_ssl"]


class Ring:
    entries: dict = {}
    works = True

    def __init__(self, *_a, **_k): pass
    def get(self, ref): return self.entries.get(ref, "")

    def set(self, ref, value):
        if self.works:
            self.entries[ref] = value
        return self.works


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    """钥匙串一律换成假的：重读配置、解析 Key 都会碰它。"""
    i18n.set_language("zh")
    monkeypatch.setattr(Ring, "entries", {"provider/api-2": OLD_KEY})
    monkeypatch.setattr(Ring, "works", True)
    monkeypatch.setattr("pet.chat.models.SecretStore", Ring)
    yield
    i18n.set_language("zh")


@pytest.fixture
def config(tmp_path):
    made = Config(tmp_path / "cfg")
    chat = copy.deepcopy(made.get("chat"))
    chat["providers"]["api-2"] = {"name": "Claude", "base_url": "https://api.anthropic.com", "model": "claude-opus-5-5",
                                  "api_key_ref": "provider/api-2", "timeout": 90, "effort": "high", "some_new_field": [1, 2]}
    chat.update(about_user="我叫小明。", left_by_an_old_version="keep me")
    made.set("chat", chat)
    assert made.save()
    made.reload()
    return made


def _audit(config):
    return settings_audit.AuditLog(config.dir / "settings-audit.jsonl", clock=lambda: "t")


def _read(config, group=CLAUDE):
    return api.read(config, group, secret_get=Ring().get)


def _write(config, changes, group=CLAUDE, base=None):
    return api.write(config, group, {"base": base or _read(config, group)["version"], "changes": changes}, audit=_audit(config),
                     secret_get=Ring().get, secret_set=Ring().set)


def _row(desc, key):
    return next(row for row in desc["settings"] if row["id"] == key)


def _errors(config, changes, group=CLAUDE):
    with pytest.raises(api.SettingsError) as refused:
        _write(config, changes, group)
    return {e["id"]: e["code"] for e in refused.value.detail["errors"]}


# ───────────────────────── 有几个服务就有几组 ─────────────────────────

def test_every_service_in_the_config_is_a_group(config):
    for gid in (CLAUDE, OTHER):
        group = st.resolve(config, gid)
        st.validate((group,))
        assert [s.id for s in group.settings] == IDS and group.zone == "personal"
    assert _read(config)["title"] == "模型服务 · Claude", "几个服务的面板要分得清"
    assert st.resolve(config, "chat_persona") is st.group("chat_persona"), "固定的组照旧"


@pytest.mark.parametrize("gid", ["model_service.gone", "model_service.", "model_service", "nope"])
def test_a_service_that_is_not_there_is_an_unknown_group(config, gid):
    for call in (lambda: _read(config, gid), lambda: _write(config, {"name": "x"}, gid, "v")):
        with pytest.raises(api.SettingsError) as refused:
            call()
        assert (refused.value.status, refused.value.code) == (404, "unknown_group")


def test_a_service_deleted_elsewhere_while_its_panel_is_open_is_not_brought_back(config):
    base = _read(config)["version"]
    other = Config(config.dir.parent)
    chat = copy.deepcopy(other.get("chat"))
    del chat["providers"]["api-2"]
    other.set("chat", chat)
    assert other.save()
    with pytest.raises(api.SettingsError) as refused:
        _write(config, {"name": "x"}, base=base)
    assert refused.value.code == "unknown_group"
    assert "api-2" not in Config(config.dir.parent).get("chat")["providers"]


def test_without_the_chat_module_there_are_no_such_groups(config, monkeypatch):
    from pet import island_settings

    monkeypatch.setattr(island_settings, "chat_available", lambda: False)
    with pytest.raises(KeyError):
        st.resolve(config, CLAUDE)


@pytest.mark.parametrize("language", ["zh", "en"])
@pytest.mark.parametrize("gid", [CLAUDE, OTHER])
def test_every_item_has_words(config, language, gid):
    i18n.set_language(language)
    for row in _read(config, gid)["settings"]:
        assert row["title"] and row["hint"], row["id"]
        assert not row["choices"] or all(row["labels"]), row["id"]


def test_only_what_the_service_really_uses_is_shown(config):
    """Claude 不收 Temperature，最大输出低于 16000 一律按 16000 算：以前两项都摆着，填了没用。"""
    claude, other = ({r["id"] for r in _read(config, gid)["settings"]} for gid in (CLAUDE, OTHER))
    assert "effort" in claude and not claude & {"temperature", "max_tokens"}
    assert "effort" not in other and {"temperature", "max_tokens"} <= other
    assert _errors(config, {"temperature": 1.0}) == {"temperature": "unavailable"}
    out = _write(config, {"base_url": "https://gateway.example.test/v1"})
    assert {"temperature", "max_tokens"} <= {r["id"] for r in out["settings"]}, "换了地址，回来的就是新的那几项"


# ───────────────────────── 改 ─────────────────────────

def test_changing_a_service_leaves_everything_else_alone(config):
    before = copy.deepcopy(config.get("chat"))              # 读盘补齐了默认字段的样子
    out = _write(config, {"name": "  我的 Claude ", "model": "claude-sonnet-5-6", "effort": "low", "timeout": 120, "verify_ssl": False})
    assert set(out["changed"]) == {"name", "model", "effort", "timeout", "verify_ssl"} and out["title"] == "模型服务 · 我的 Claude"
    after = json.loads(config.path.read_text(encoding="utf-8"))["chat"]
    for service in before["providers"].values():
        service.pop("api_key", None)                        # 只在内存里的，不落盘
    assert after["providers"].pop("api-2") == {**before["providers"].pop("api-2"), "name": "我的 Claude", "model": "claude-sonnet-5-6",
                                               "effort": "low", "timeout": 120, "verify_ssl": False}
    assert after == before


def test_nothing_about_the_neighbours_is_in_the_answer(config):
    text = json.dumps(_read(config), ensure_ascii=False)
    for word in ("小明", "DeepSeek", "some_new_field", "keep me", OLD_KEY):
        assert word not in text


@pytest.mark.parametrize("changes, code", [
    ({"name": "  "}, "empty_text"), ({"model": ""}, "empty_text"), ({"base_url": ""}, "bad_url"),
    ({"base_url": "api.anthropic.com"}, "bad_url"), ({"base_url": "file:///c:/x"}, "bad_url"), ({"base_url": "https://"}, "bad_url"),
    ({"timeout": 0}, "out_of_range"), ({"timeout": 601}, "out_of_range"), ({"effort": "ultra"}, "not_a_choice"),
])
def test_what_would_break_the_service_is_refused(config, changes, code):
    before = config.path.read_bytes()
    assert _errors(config, changes) == {next(iter(changes)): code}
    assert config.path.read_bytes() == before


def test_a_temperature_between_whole_numbers_is_fine(config):
    assert _write(config, {"temperature": 0.3, "max_tokens": 4096}, OTHER)["changed"] == ["temperature", "max_tokens"]
    assert _row(_read(config, OTHER), "temperature")["step"] == 0.1


def test_a_failed_save_puts_everything_back(config, monkeypatch):
    before = copy.deepcopy(config.get("chat"))
    base = _read(config)["version"]
    monkeypatch.setattr(config, "save", lambda *a, **k: False)
    with pytest.raises(api.SettingsError) as refused:
        _write(config, {"in_use": True, "model": "other"}, base=base)
    assert refused.value.code == "save_failed" and config.get("chat") == before


# ───────────────────────── 使用中 ─────────────────────────

def test_switching_the_service_in_use(config):
    assert config.chat_settings().active_provider == "openai-main"
    assert _row(_read(config), "in_use")["value"] is False and _row(_read(config, OTHER), "in_use")["value"] is True
    stale = _read(config, OTHER)["version"]
    assert _write(config, {"in_use": True})["changed"] == ["in_use"]
    saved = Config(config.dir.parent)
    assert saved.chat_settings().active_provider == "api-2" and "in_use" not in saved.get("chat")["providers"]["api-2"]
    assert _row(_read(config, OTHER), "in_use")["value"] is False
    with pytest.raises(api.SettingsError) as refused:
        _write(config, {"name": "x"}, OTHER, stale)
    assert refused.value.code == "stale", "另一扇还开着的面板要先看到自己不在用了"


def test_the_one_in_use_cannot_be_switched_off(config):
    assert _errors(config, {"in_use": False}, OTHER) == {"in_use": "one_way"}
    assert config.chat_settings().active_provider == "openai-main"


def test_the_switch_says_who_else_follows_it(config):
    hint = _row(_read(config), "in_use")["hint"]
    assert "个人简报" in hint and "随手记" in hint


# ───────────────────────── Key ─────────────────────────

def test_the_key_goes_in_and_never_out(config):
    before = config.path.read_bytes()
    assert _row(_read(config), "key")["secret"] == {"present": True, "tail": "AAAA"}
    out = _write(config, {"key": f" {NEW_KEY}\n"})
    assert out["changed"] == ["key"] and Ring.entries == {"provider/api-2": NEW_KEY}
    assert config.path.read_bytes() == before
    for text in (json.dumps(out), (config.dir / "settings-audit.jsonl").read_text(encoding="utf-8")):
        assert NEW_KEY not in text and OLD_KEY not in text
    assert config.resolve_api_key(config.chat_settings().providers["api-2"]) == NEW_KEY


def test_each_service_has_its_own_key(config):
    assert _row(_read(config, OTHER), "key")["secret"]["present"] is False
    _write(config, {"key": NEW_KEY}, OTHER)
    assert Ring.entries == {"provider/api-2": OLD_KEY, "provider/openai-main": NEW_KEY}


def test_a_key_that_cannot_be_stored_is_said_and_not_kept_in_memory(config, monkeypatch):
    monkeypatch.setattr(Ring, "works", False)
    with pytest.raises(api.SettingsError) as refused:
        _write(config, {"key": NEW_KEY})
    assert refused.value.code == "secret_store" and NEW_KEY not in json.dumps(config.get("chat"))


# ───────────────────────── 测试连接 ─────────────────────────

def _check(config, reply, body=None, passed=None):
    asked = []

    def test(provider, timeout):
        asked.append((provider.provider_id, provider.base_url, provider.api_key, timeout))
        if isinstance(reply, Exception):
            raise reply
        return reply

    run = actions.check_service(lambda: config, lambda work: work(), test=test, passed=passed)
    assert run.off_gui is True, "要联网，不能占着界面线程"
    return run(body or {"group": CLAUDE, "id": "key", "value": ""}), asked


def test_the_check_uses_what_is_stored(config):
    out, asked = _check(config, (True, "已连通"))
    assert out == {"group": CLAUDE, "id": "key", "state": "works", "message": "已连通"}
    assert asked == [("api-2", "https://api.anthropic.com", OLD_KEY, 10.0)]
    assert _check(config, (False, "认证失败"))[0]["state"] == "refused"


def test_the_check_never_echoes_the_key(config):
    assert OLD_KEY not in json.dumps(_check(config, (False, f"bad key {OLD_KEY}"))[0])
    out, _ = _check(config, ValueError(f"Invalid header value b'Bearer {OLD_KEY}'"))
    assert out["state"] == "refused" and out["message"] == "ValueError"


def test_a_service_that_echoes_the_key_does_not_get_it_onto_the_island_or_the_map(monkeypatch):
    """体检器和「测试连接」走同一个入口，它的结论会写到岛上、图上和离线快照里：在入口就抹掉。"""
    import io
    import urllib.error
    import urllib.request

    from pet.chat.anthropic_provider import test_connection as probe
    from pet.chat.models import ProviderConfig

    def refuse(*_a, **_k):
        raise urllib.error.HTTPError("http://x", 401, "no", None, io.BytesIO(json.dumps({"error": {"message": f"bad key: {OLD_KEY}"}}).encode()))

    monkeypatch.setattr(urllib.request, "urlopen", refuse)
    ok, message = probe(ProviderConfig("p", base_url="http://127.0.0.1:1", api_key=OLD_KEY))
    assert not ok and "bad key: …" in message and OLD_KEY not in message


def test_only_a_check_of_the_service_in_use_counts_as_a_health_check(config):
    seen = []
    _check(config, (True, "ok"), passed=lambda: seen.append("claude"))
    _check(config, (False, "no"), {"group": OTHER, "id": "key"}, passed=lambda: seen.append("failed"))
    assert seen == []
    _check(config, (True, "ok"), {"group": OTHER, "id": "key"}, passed=lambda: seen.append("in use"))
    assert seen == ["in use"]


@pytest.mark.parametrize("body, status", [(None, 400), ({"group": "vault", "id": "key"}, 400), ({"group": CLAUDE, "id": "model"}, 400),
                                          ({"group": "model_service.gone", "id": "key"}, 404)])
def test_the_check_refuses_anything_else(config, body, status):
    run = actions.check_service(lambda: config, lambda work: work(), test=lambda *a, **k: pytest.fail("不该联网"))
    with pytest.raises(actions.ActionError) as refused:
        run(body)
    assert refused.value.status == status


def test_a_second_check_while_one_is_running_says_busy(config):
    started, release, results = threading.Event(), threading.Event(), []

    def slow(_provider, timeout):
        started.set()
        release.wait(20)
        return True, "ok"

    run = actions.check_service(lambda: config, lambda work: work(), test=slow)
    worker = threading.Thread(target=lambda: results.append(run({"group": CLAUDE, "id": "key"})), daemon=True)
    worker.start()
    assert started.wait(20)
    assert run({"group": CLAUDE, "id": "key"})["state"] == "busy"
    release.set()
    worker.join(20)
    assert results[0]["state"] == "works"


# ───────────────────────── 页面 ─────────────────────────

@pytest.fixture(scope="module")
def engine():
    from PySide6.QtQml import QJSEngine

    return QJSEngine()


def _form(engine, desc, steps="", reply=None):
    return _evaluate(engine, FAKE_DOM + render.bundle(("util.js", "form.js")) + f"""
        var host = document.getElementById('settings-form'), on = {{}}, sent = [];
        host.addEventListener = function (type, fn) {{ on[type] = fn; }};
        function now(value) {{ return {{then: function (ok) {{ ok(value); return now(value); }}}}; }}
        function hit(key, name, value) {{ return {{value: value, dataset: {{set: key, act: key, name: name}}, closest: function (sel) {{
          return sel === (name ? '[data-act]' : '[data-set]') ? this : null; }}}}; }}
        var f = settingsForm(host, {json.dumps(render.page_strings(), ensure_ascii=False)},
          function (changes) {{ sent.push(changes); return now({json.dumps(reply)}); }}, {{}}, function () {{ return now({json.dumps(reply)}); }});
        f.show({json.dumps(desc, ensure_ascii=False)});
        {steps}
        return JSON.stringify({{html: host.innerHTML, sent: sent}});""")


def _control(html, key):
    return html.split(f'data-set="{key}"')[1].split(">")[0]


def test_the_switch_of_the_one_in_use_is_on_and_locked(engine, config):
    assert "checked disabled" in _control(_form(engine, _read(config, OTHER))["html"], "in_use")
    assert "disabled" not in _control(_form(engine, _read(config))["html"], "in_use")


def test_a_fraction_can_be_typed_where_the_step_allows_it(engine, config):
    desc = _read(config, OTHER)
    for row in desc["settings"]:
        row["disclosure"] = "primary"
    out = _form(engine, desc, "on.change({target: hit('temperature', '', '0.3')}); ", {"status": 500, "body": {}})
    assert out["sent"] == [{"temperature": 0.3}] and 'step="0.1"' in _control(out["html"], "temperature")
    assert _form(engine, desc, "on.change({target: hit('max_tokens', '', '10.5')});")["sent"] == []


def test_the_answer_of_the_check_is_shown_and_escaped(engine, config):
    out = _form(engine, _read(config), "on.click({target: hit('key', 'check_service')});",
                {"status": 200, "body": {"state": "refused", "message": "HTTP 401 <b>no</b>"}})
    assert "HTTP 401 &lt;b&gt;no&lt;/b&gt;" in out["html"] and "{message}" not in out["html"]


def test_a_service_gone_meanwhile_is_said_plainly(engine, config):
    strings = render.page_strings()
    out = _form(engine, _read(config), "on.change({target: hit('effort', '', 'low')});", {"status": 404, "body": {"error": "unknown_group"}})
    assert strings["form_gone"] in out["html"]
    for key in ("err_one_way", "err_empty_text", "err_bad_url", *("check_service" + s for s in ("", "_working", "_works", "_refused", "_busy", "_failed"))):
        assert strings["form_" + key], key


def test_each_service_tile_opens_its_own_settings():
    nodes = {node["id"]: node for node in sources.build(samples.facts())["nodes"]}
    for pid in ("api-1", "api-2"):
        assert nodes[f"prov_{pid}"]["settings"] == f"model_service.{pid}" and not nodes[f"prov_{pid}"].get("page")


# ───────────────────────── 设置窗口 ─────────────────────────

@pytest.fixture
def dialog(config, monkeypatch):
    import pet.modern_settings_dialog as settings_mod

    monkeypatch.setattr(settings_mod.autostart_mod, "is_enabled", lambda: False)
    monkeypatch.setattr(settings_mod.autostart_mod, "set_enabled", lambda _on: None)
    made = settings_mod.ModernSettingsDialog(config, include_ai=True)
    yield made
    made.close()


def _sent(dialog):
    from pet import overlay_settings_command as command

    dialog.model_service_open_panorama.click()
    return command.consume_command(dialog.config.dir)["focus"]


def test_the_settings_window_keeps_the_list_and_points_to_the_page(dialog):
    from pet.settings_widgets import SettingRow

    assert dialog.findChild(SettingRow, "settingRow_provider_list") is not None
    for gone in ("provider_name", "api_url", "model", "api_key", "connection_test", "timeout", "temperature", "max_tokens", "effort", "skip_ssl"):
        assert dialog.findChild(SettingRow, f"settingRow_{gone}") is None, gone
    aliases = dialog.findChild(SettingRow, "settingRow_model_service_moved").property("searchAliases")
    assert all(word in aliases for word in ("模型", "API 地址", "Key", "超时", "Temperature")), aliases


def test_the_button_opens_the_selected_service(dialog):
    assert _sent(dialog) == OTHER
    dialog.ai_page.provider_combo.setCurrentData("api-2")
    assert _sent(dialog) == CLAUDE
    dialog.ai_page._add_provider()
    assert _sent(dialog) == OTHER, "新加的还没存进配置，页面上没有它：先开使用中的那个"


def test_saving_the_window_keeps_what_the_page_changed(dialog, config):
    other = Config(config.dir.parent)
    dialog.ai_page.provider_combo.setCurrentData("api-2")
    _write(other, {"model": "claude-sonnet-5-6", "in_use": True, "timeout": 33})
    dialog._save_only()
    saved = Config(config.dir.parent).chat_settings()
    assert (saved.providers["api-2"].model, saved.providers["api-2"].timeout, saved.active_provider) == ("claude-sonnet-5-6", 33, "api-2")


def test_adding_and_deleting_still_work_there_and_do_not_switch_the_service_in_use(dialog, config):
    page = dialog.ai_page
    page.provider_combo.setCurrentData("api-2")
    page._add_provider()
    new = page.provider_combo.currentData()
    dialog._save_only()
    saved = Config(config.dir.parent).chat_settings()
    copied = saved.providers[new]
    assert saved.active_provider == "openai-main" and copied.base_url == "https://api.anthropic.com" and copied.api_key_ref == f"provider/{new}"
    page.provider_combo.setCurrentData("api-2")
    page._delete_provider()
    dialog._save_only()
    assert set(Config(config.dir.parent).chat_settings().providers) == {"openai-main", new}


def test_the_service_in_use_cannot_be_deleted_not_even_when_the_page_just_switched_to_it(dialog, config):
    page = dialog.ai_page
    assert not page.delete_provider_btn.isEnabled(), "选着的是使用中的那个"
    page.provider_combo.setCurrentData("api-2")
    assert page.delete_provider_btn.isEnabled()
    page._delete_provider()
    _write(Config(config.dir.parent), {"in_use": True})
    dialog._save_only()
    saved = Config(config.dir.parent).chat_settings()
    assert saved.active_provider == "api-2" and "api-2" in saved.providers


# ───────────────────────── 入口和体检 ─────────────────────────

def test_ai_settings_opens_the_service_in_use(config):
    from types import SimpleNamespace

    from pet.app import PetInstance

    opened = []
    owner = SimpleNamespace(enable_chat=True, config=config, shell=SimpleNamespace(open_config_panorama=lambda focus="": opened.append(focus)))
    PetInstance.open_chat_settings(owner)
    PetInstance.open_chat_settings(SimpleNamespace(enable_chat=False))
    assert opened == [OTHER]


@pytest.mark.parametrize("focus, kept", [(CLAUDE, True), ("chat_persona", True), ("model_service.a&b=c", False), ("model_service.a/b", False),
                                         ("Model:x", False), ("a.b.c", False), ("a..", False)])
def test_only_clean_names_travel_to_the_page(tmp_path, focus, kept):
    from pet import overlay_settings_command as command

    assert command.write_command(tmp_path, command.CMD_OPEN_PANORAMA, focus=focus) is kept
