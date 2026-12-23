# -*- coding: utf-8 -*-
"""在配置全景上添加和删除模型服务（2026-12-23）：每块模型服务的磁贴详情里两个按钮。

守住的几条：

- 使用中的那个不能删（所以最后一个也删不掉），哪怕它是另一个窗口刚换上的；
- 删服务连它自己在钥匙串里的 Key 一起删；哪一步没办成，配置和 Key 都原样留着；
- 新加的不带 Key，也不会接过别人留下的 Key；
- ``chat`` 里别的东西一个字不变，Key 不进审计；
- 设置窗口那一页只剩跳转，保存时一个字不碰 ``chat``。
"""
from __future__ import annotations

import copy
import importlib.util
import json

import pytest

from pet import settings_audit
from pet.config import Config
from pet.panorama import actions, render, sources
from pet.panorama import settings_api as api
from pet.panorama.service import PanoramaService
from tests import panorama_samples as samples
from tests import test_settings_model_service_group as base
from tests.test_panorama_page import FAKE_DOM, _evaluate
from tests.test_panorama_settings_panel import API, REPORT

CLAUDE, OTHER, OLD_KEY = base.CLAUDE, base.OTHER, base.OLD_KEY
app, config, engine = base.app, base.config, base.engine


class Ring(base.Ring):
    def delete(self, ref):
        if self.works:
            self.entries.pop(ref, None)
        return self.works


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.setattr(Ring, "entries", {"provider/api-2": OLD_KEY})
    monkeypatch.setattr(Ring, "works", True)
    monkeypatch.setattr("pet.chat.models.SecretStore", Ring)


def _audit(config):
    return settings_audit.AuditLog(config.dir / "settings-audit.jsonl", clock=lambda: "t")


def _add(config, group=CLAUDE):
    return api.add_service(config, group, audit=_audit(config), secret_get=Ring().get)


def _delete(config, group=CLAUDE):
    return api.delete_service(config, group, audit=_audit(config), secret_get=Ring().get, secret_set=Ring().set, secret_delete=Ring().delete)


def _on_disk(config) -> dict:
    return json.loads(config.path.read_text(encoding="utf-8"))["chat"]


def _refused(call, *args):
    with pytest.raises(api.SettingsError) as refused:
        call(*args)
    return refused.value.status, refused.value.code


# ───────────────────────── 添加 ─────────────────────────

def test_adding_copies_the_service_without_its_key_and_changes_nothing_else(config):
    assert config.save()                    # 先把读进来时补上的默认值落盘，才好逐字比
    before = copy.deepcopy(_on_disk(config))
    new = _add(config)
    after = _on_disk(config)
    sid = new.removeprefix("model_service.")
    made = after["providers"].pop(sid)
    assert after == before, "别的服务、使用中的那个、人设、不认识的键都不动"
    assert made == {**before["providers"]["api-2"], "name": "Claude 副本", "api_key_ref": f"provider/{sid}"}
    assert Ring().get(f"provider/{sid}") == ""
    assert _audit(config).read()[0] == {"at": "t", "group": new, "setting": "service", "old": None, "new": "Claude 副本", "source": "page"}


def test_a_new_service_never_picks_up_a_key_somebody_left_behind(config):
    """以前在设置窗口里删服务不删 Key，钥匙串里可能还有没主的：接过同一个 id 就会用上别人的 Key。"""
    Ring.entries["provider/api-1"] = "sk-left-behind"
    assert _add(config) == "model_service.api-3"


def test_two_adds_make_two_services(config):
    assert _add(config) != _add(config)
    assert len(_on_disk(config)["providers"]) == 4


# ───────────────────────── 删除 ─────────────────────────

def test_deleting_removes_the_service_and_its_key_and_nothing_else(config):
    before = copy.deepcopy(_on_disk(config))
    before["providers"].pop("api-2")
    _delete(config)
    assert _on_disk(config) == before and Ring.entries == {}
    row = _audit(config).read()[0]
    assert (row["group"], row["setting"], row["old"], row["new"]) == (CLAUDE, "service", "Claude", None)
    assert OLD_KEY not in _audit(config).path.read_text(encoding="utf-8")


def test_the_one_in_use_stays_even_when_another_window_just_switched_to_it(config):
    assert _refused(_delete, config, OTHER) == (409, "in_use")
    other = Config(config.dir.parent)
    other.set("chat", {**other.get("chat"), "active_provider": "api-2"})
    assert other.save()
    assert _refused(_delete, config, CLAUDE) == (409, "in_use")
    assert "api-2" in _on_disk(config)["providers"] and Ring.entries == {"provider/api-2": OLD_KEY}


def test_a_service_that_is_already_gone(config):
    _delete(config)
    assert _refused(_delete, config, CLAUDE) == _refused(_add, config, CLAUDE) == (404, "unknown_group")


def test_when_the_keychain_refuses_nothing_is_deleted(config):
    before = _on_disk(config)
    Ring.works = False
    assert _refused(_delete, config) == (500, "secret_store")
    assert _on_disk(config) == before and "api-2" in config.get("chat")["providers"]


def test_when_the_config_cannot_be_saved_the_key_comes_back(config, monkeypatch):
    before = copy.deepcopy(config.get("chat"))
    monkeypatch.setattr(type(config), "save", lambda self: False)
    assert _refused(_delete, config) == (500, "save_failed")
    assert _refused(_add, config) == (500, "save_failed")
    assert config.get("chat") == before and Ring.entries == {"provider/api-2": OLD_KEY}
    assert _audit(config).read() == []


def test_a_key_another_service_also_uses_is_left_alone(config):
    chat = copy.deepcopy(config.get("chat"))
    chat["providers"]["api-9"] = {**chat["providers"]["api-2"], "name": "同一个 Key"}
    config.set("chat", chat)
    assert config.save()
    _delete(config)
    assert Ring.entries == {"provider/api-2": OLD_KEY}


def test_the_keychain_forgets_the_old_name_too(monkeypatch):
    """改名前的条目还在时，只删新名字下的那条，下次读又会把旧的抄回来。"""
    import sys
    from types import SimpleNamespace

    monkeypatch.undo()
    entries = {("big-fat-fish", "provider/x"): "k", ("dsh-pet-standalone", "provider/x"): "k"}
    monkeypatch.setitem(sys.modules, "keyring", SimpleNamespace(
        get_password=lambda service, ref: entries.get((service, ref)), delete_password=lambda service, ref: entries.pop((service, ref)),
        set_password=lambda service, ref, value: entries.__setitem__((service, ref), value)))
    from pet.chat.models import SecretStore

    assert SecretStore().delete("provider/x") and entries == {} and SecretStore().get("provider/x") == ""
    assert SecretStore().delete("provider/x"), "本来就没有也算办成"
    monkeypatch.setattr(sys.modules["keyring"], "delete_password", lambda *_a: 1 / 0)
    entries["big-fat-fish", "provider/x"] = "k"
    assert not SecretStore().delete("provider/x")


# ───────────────────────── 动作和服务 ─────────────────────────

@pytest.fixture
def service(config):
    calls = []
    made = PanoramaService(config, windows=lambda *a, **k: {}, wsl=dict, write=lambda facts, out: out / "p.html", open_page=lambda url: None,
                           spawn=lambda run: None, apply=lambda: calls.append("apply"), secret_get=Ring().get, secret_set=Ring().set,
                           secret_delete=Ring().delete)
    made.refresh = lambda side: calls.append(side)
    made.calls = calls
    yield made
    made.stop()


def test_the_buttons_go_through_the_service_which_applies_and_probes_again(service, config):
    add, delete = actions.add_service(service.add_service), actions.delete_service(service.delete_service)
    out = add({"group": CLAUDE})
    assert out["state"] == "added" and out["open"].removeprefix("model_service.") in _on_disk(config)["providers"]
    assert service.calls == ["apply", "win"]
    assert delete({"group": out["open"]}) == {"state": "deleted"} and service.calls == ["apply", "win"] * 2
    assert delete({"group": out["open"]}) == {"state": "missing"} and delete({"group": OTHER}) == {"state": "in_use"}
    Ring.works = False
    assert delete({"group": CLAUDE}) == {"state": "failed"}
    assert service.calls == ["apply", "win"] * 2, "没办成就什么都不用跟着变"


@pytest.mark.parametrize("body", [None, {}, {"group": 3}, {"group": "vault"}])
def test_only_a_model_service_can_be_added_or_deleted(body):
    for make in (actions.add_service, actions.delete_service):
        with pytest.raises(actions.ActionError) as refused:
            make(lambda gid: pytest.fail("不该走到这"))(body)
        assert refused.value.status == 400


def test_an_older_probe_does_not_bring_a_deleted_service_back(config):
    """两次重探挨着：先起的那次拿的是旧配置，它后回来也不许盖掉新的。"""
    runs, written = [], []
    made = PanoramaService(config, windows=lambda cfg, **k: {"n": len(cfg["chat"]["providers"])}, wsl=dict,
                           write=lambda facts, out: written.append(facts["n"]) or out / "p.html", open_page=lambda url: None, spawn=runs.append,
                           secret_get=Ring().get, secret_set=Ring().set, secret_delete=Ring().delete)
    made._publish = lambda facts, out: written.append(facts["n"])
    made._last_published = ({}, config.dir)
    made._republish = lambda: None
    made.add_service(CLAUDE)
    made.delete_service(CLAUDE)
    older, newer = runs
    newer()
    older()
    assert written == [2]
    made.stop()


# ───────────────────────── 页面 ─────────────────────────

def _tiles() -> dict:
    return {node["id"]: node for node in sources.build(samples.facts())["nodes"]}


def test_every_service_tile_offers_both_and_the_one_in_use_says_why_not():
    tiles = _tiles()
    used = [p for p in samples.facts()["providers"]]
    for p in used:
        add, delete = tiles[f"prov_{p['id']}"]["actions"]
        assert add["name"] == "add_service" and delete["name"] == "delete_service"
        assert add["body"] == delete["body"] == {"group": f"model_service.{p['id']}"}
        assert add["ask"] is False and delete.get("ask", True) and delete["subject"] == p["name"]
        assert bool(delete.get("why")) is bool(p["active"])


PAGE = """
var asked = [], answer = true, sent = [], REPLY = {status: 200, body: {state: 'added', open: 'model_service.api-9'}};
var clicked = [];
_els.detail = {innerHTML: '', addEventListener: function (type, fn) { if (type === 'click') clicked = [fn]; }, querySelectorAll: function () { return []; }};
confirm = function (text) { asked.push(text); return answer; };
API.post = function (path, body) { sent.push({path: path, body: body}); return settled(REPLY, false); };
var RAW = JSON.stringify(DATA), view = start(DATA, undefined, API);
function press(name) { var html = document.getElementById('detail').innerHTML, tag = html.split('<button').filter(function (b) { return b.indexOf('data-action="' + name + '"') >= 0; })[0].split('>')[0];
  var read = function (key) { var m = tag.match(new RegExp('data-' + key + '="([^"]*)"')); return m ? m[1].split('&quot;').join('"') : undefined; };
  var el = {dataset: {action: name, words: read('words'), ask: read('ask'), body: read('body'), subject: read('subject')}, disabled: / disabled/.test(tag), textContent: ''};
  el.closest = function (sel) { return sel === '[data-action]' ? el : null; };
  clicked[0]({target: el}); return el; }
"""


def _page(engine, steps):
    data = json.dumps(render.page_data(sources.build(samples.facts())), ensure_ascii=False)
    return _evaluate(engine, FAKE_DOM + "var confirm;" + API % json.dumps({"group": "x", "title": "t", "available": True, "version": "v", "settings": []})
                     + render.bundle(render.MODULES[:-1]) + f"\nvar DATA = {data};" + PAGE + steps
                     + REPORT.replace("{gets", "{asked: asked, sent: sent, extra: typeof extra === 'undefined' ? null : extra, gets"))


def _idle() -> str:
    return next(p["id"] for p in samples.facts()["providers"] if not p["active"])


def test_delete_asks_with_the_name_and_a_no_sends_nothing(engine):
    pid = _idle()
    name = next(p["name"] for p in samples.facts()["providers"] if p["id"] == pid)
    out = _page(engine, f"view.select('prov_{pid}'); answer = false; press('delete_service');")
    assert len(out["asked"]) == 1 and name in out["asked"][0] and "Key" in out["asked"][0] and out["sent"] == []
    out = _page(engine, f"view.select('prov_{pid}'); press('delete_service');")
    assert out["sent"] == [{"path": "/api/actions/delete_service", "body": {"group": f"model_service.{pid}"}}]


def test_delete_stands_last_and_is_grey_for_the_one_in_use(engine):
    detail = _page(engine, f"view.select('prov_{_idle()}');")["detail"]
    assert detail.index("data-settings=") < detail.index("data-copy=") < detail.index('data-action="add_service"') < detail.index('data-action="delete_service"')
    active = next(p["id"] for p in samples.facts()["providers"] if p["active"])
    button = _page(engine, f"view.select('prov_{active}');")["detail"].split('data-action="delete_service"')[1].split(">")[0]
    assert " disabled" in button and "使用中" in button


def test_adding_does_not_ask_opens_the_new_ones_settings_and_selects_it_when_it_is_drawn(engine):
    pid = _idle()
    out = _page(engine, f"""view.select('prov_{pid}'); press('add_service');
        var next = JSON.parse(RAW), kept = view.capture();
        var tile = JSON.parse(JSON.stringify(next.nodes.filter(function (n) {{ return n.id === 'prov_{pid}'; }})[0]));
        tile.id = 'prov_api-9'; tile.settings = 'model_service.api-9'; next.nodes.push(tile);
        view.dispose(); view = start(JSON.parse(RAW), kept, API); var first = view.capture().selected;
        view.dispose(); view = start(next, view.capture(), API); var extra = [first, view.capture().selected];""")
    assert out["asked"] == [] and out["gets"] == ["/api/settings/model_service.api-9"] and out["box"]["hidden"] is False
    assert out["extra"] == [f"prov_{pid}", "prov_api-9"]


def test_when_the_selected_tile_is_gone_the_map_is_no_longer_dimmed(engine):
    """删的就是选中的那块：重画后没有东西被选中，整张图却还压着暗（真机上看到的）。"""
    pid = _idle()
    out = _page(engine, f"""var map = document.getElementById('map'), dim = [];
        map.classList.toggle = function (name, on) {{ if (name === 'focus') dim.push(on); }};
        view.select('prov_{pid}'); var kept = view.capture(), next = JSON.parse(RAW);
        next.nodes = next.nodes.filter(function (n) {{ return n.id !== 'prov_{pid}'; }});
        next.edges = next.edges.filter(function (e) {{ return e.from !== 'prov_{pid}' && e.to !== 'prov_{pid}'; }});
        next.quests = next.quests.filter(function (q) {{ return q.node !== 'prov_{pid}'; }});
        view.dispose(); view = start(next, kept, API); var extra = [dim, view.capture().selected];""")
    assert out["extra"] == [[True, False], None]


def test_every_outcome_has_words():
    strings = render.page_strings()
    for words, states in (("service_add", ("", "_working", "_added", "_missing", "_failed", "_lost")),
                          ("service_delete", ("", "_confirm_win", "_working", "_deleted", "_in_use", "_missing", "_failed", "_lost"))):
        for state in states:
            assert strings[words + state], words + state


# ───────────────────────── 设置窗口 ─────────────────────────

@pytest.fixture
def dialog(config, monkeypatch):
    import pet.modern_settings_dialog as settings_mod

    monkeypatch.setattr(settings_mod.autostart_mod, "is_enabled", lambda: False)
    monkeypatch.setattr(settings_mod.autostart_mod, "set_enabled", lambda _on: None)
    made = settings_mod.ModernSettingsDialog(config, include_ai=True)
    yield made
    made.close()


def test_the_settings_window_only_points_to_the_service_in_use(dialog, config):
    from pet import overlay_settings_command as command
    from pet.settings_widgets import SettingRow

    assert dialog.findChild(SettingRow, "settingRow_provider_list") is None and importlib.util.find_spec("pet.chat.ai_settings_page") is None
    aliases = dialog.findChild(SettingRow, "settingRow_model_service_moved").property("searchAliases")
    assert all(word in aliases for word in ("模型", "API 地址", "Key", "超时", "Temperature")), aliases
    dialog.model_service_open_panorama.click()
    assert command.consume_command(dialog.config.dir)["focus"] == OTHER


def test_saving_the_window_leaves_chat_exactly_as_the_page_wrote_it(dialog, config):
    other = Config(config.dir.parent)
    new = _add(other)
    _delete(other, CLAUDE)
    other.set("chat", {**other.get("chat"), "active_provider": new.removeprefix("model_service.")})
    assert other.save()
    before = _on_disk(config)
    dialog._save_only()
    assert _on_disk(config) == before
