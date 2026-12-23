# -*- coding: utf-8 -*-
"""「GitHub 与知识库」那一组（ADR 0034）：克隆目录 + GitHub Token + 「检查」，第一次在配置全景的页面上存密钥。

最要紧的一条是**密钥只进不出**：值只从页面到钥匙串走一趟，配置文件、审计、日志、接口的任何回答里都没有它，
页面只知道「有没有、末 4 位」。
"""
from __future__ import annotations

import json
import logging
import os
import threading

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

from pet import github_check, i18n, settings_audit
from pet import personal_vault as pv
from pet import settings_table as st
from pet.config import Config
from pet.panorama import actions, render, routes, sources
from pet.panorama import server as srv
from pet.panorama import settings_api as api
from pet.panorama.service import PanoramaService
from tests import panorama_samples as samples
from tests.test_panorama_form import HARNESS, REPORT
from tests.test_panorama_page import FAKE_DOM, _evaluate
from tests.test_panorama_settings_routes import _pump, _send

app = QApplication.instance() or QApplication([])
OLD, NEW = "ghp_old_value_0000AAAA", "ghp_brand_new_value_9999ZZZZ"


@pytest.fixture(autouse=True)
def _chinese_again():
    i18n.set_language("zh")
    yield
    i18n.set_language("zh")


class Keyring:
    """假钥匙串：``works = False`` = 这台机器上存不了。"""

    def __init__(self, **entries) -> None:
        self.entries, self.works = dict(entries), True

    def get(self, ref: str) -> str:
        return self.entries.get(ref, "")

    def set(self, ref: str, value: str) -> bool:
        if self.works:
            self.entries[ref] = value
        return self.works


@pytest.fixture
def env(tmp_path):
    config = Config(base=tmp_path)
    config.set(pv.CONFIG_KEY, {"enabled": True, "repo_dir": r"D:\vault", "time": "07:30", "model": "", "effort": "high"})
    assert config.save()
    audit = settings_audit.AuditLog(config.dir / "settings-audit.jsonl", clock=lambda: "t")
    return config, audit, Keyring(**{pv.GITHUB_TOKEN_REF: OLD})


def _write(env, changes, base=None):
    config, audit, ring = env
    base = base or api.read(config, "vault", secret_get=ring.get)["version"]
    return api.write(config, "vault", {"base": base, "changes": changes}, audit=audit, secret_get=ring.get, secret_set=ring.set)


# ───────────────────────── 设置表 ─────────────────────────

def test_the_group_holds_the_clone_folder_and_the_token_and_personal_no_longer_does():
    group, personal = st.group("vault"), st.group("personal")
    assert [(s.id, s.control) for s in group.settings] == [("repo_dir", "text"), ("token", "secret")]
    assert group.config_key == personal.config_key == pv.CONFIG_KEY, "配置键不变，读它的功能一行不用动"
    assert group.settings[1].secret == pv.GITHUB_TOKEN_REF == "connector/github"
    assert "repo_dir" not in [s.id for s in personal.settings] and "repo_dir" in personal.not_editable, "一项设置只有一个地方改"
    assert st.group_for_config_key(pv.CONFIG_KEY) == "personal", "个人助理那块磁贴还开自己那一组"


def test_a_secret_never_takes_part_in_values_versions_or_ordinary_changes():
    group = st.group("vault")
    assert "token" not in st.values(group, {}) and "token" not in st.defaults(group)
    assert st.check_changes(group, {}, {"token": NEW}) == (None, [{"id": "token", "code": "unknown"}]), "走不了存配置的那条路"


def test_validate_wants_a_keyring_name_on_secrets_and_only_on_secrets():
    base = st.group("vault")

    def broken(setting):
        with pytest.raises(ValueError):
            st.validate((st.Group(**{**{f: getattr(base, f) for f in base.__dataclass_fields__}, "settings": (setting,)}),))

    broken(st.Setting("token", "secret"))
    broken(st.Setting("repo_dir", "text", secret="connector/github"))
    st.validate()


@pytest.mark.parametrize("value, code", [
    (NEW, ""), (f"  {NEW}\n", ""), ("", "bad_secret"), ("   ", "bad_secret"), ("ghp a", "bad_secret"), ("ghp\r\nX-Evil: 1", "bad_secret"),
    ("密钥", "bad_secret"), ("a\x00b", "bad_secret"), (None, "type"), (12, "type"), (["x"], "type"),
])
def test_what_counts_as_a_secret(value, code):
    """会拼进 HTTP 头，所以中间的换行、空白、非 ASCII 一律不收；首尾的空白是粘贴带来的，去掉就行。"""
    assert st.check_secret(value) == code


# ───────────────────────── 读和写 ─────────────────────────

def test_reading_says_whether_there_is_one_and_its_last_four(env):
    config, _audit, ring = env
    desc = api.read(config, "vault", secret_get=ring.get)
    token = desc["settings"][1]
    assert token["secret"] == {"present": True, "tail": "AAAA"} and token["value"] == "" and token["default"] == ""
    assert OLD not in json.dumps(desc, ensure_ascii=False)
    assert desc["settings"][0]["secret"] is None
    assert api.read(config, "vault")["settings"][1]["secret"] == {"present": False, "tail": ""}, "没接钥匙串 = 没有"


def test_saving_a_token_goes_to_the_keyring_and_nowhere_else(env):
    config, audit, ring = env
    before = config.path.read_bytes()
    out = _write(env, {"token": f"  {NEW}\n"})
    assert ring.entries == {pv.GITHUB_TOKEN_REF: NEW}
    assert out["changed"] == ["token"] and out["settings"][1]["secret"] == {"present": True, "tail": "ZZZZ"}
    assert config.path.read_bytes() == before, "配置文件一个字节都不动"
    assert audit.read() == [{"at": "t", "group": "vault", "setting": "token", "secret": "changed", "source": "page"}]
    for text in (json.dumps(out), audit.path.read_text(encoding="utf-8"), json.dumps(config.data, default=str)):
        assert NEW not in text and OLD not in text


def test_saving_the_same_token_again_changes_and_records_nothing(env):
    _config, audit, _ring = env
    assert _write(env, {"token": OLD})["changed"] == [] and audit.read() == []


def test_a_keyring_that_refuses_is_said_out_loud(env):
    _config, audit, ring = env
    ring.works = False
    with pytest.raises(api.SettingsError) as caught:
        _write(env, {"token": NEW})
    assert (caught.value.status, caught.value.code) == (500, "secret_store") and NEW not in str(vars(caught.value))
    assert ring.entries == {pv.GITHUB_TOKEN_REF: OLD} and audit.read() == []


@pytest.mark.parametrize("changes, status, code", [
    ({"token": ""}, 422, "invalid"), ({"token": "a b"}, 422, "invalid"),
    ({"token": NEW, "repo_dir": r"E:\x"}, 400, "bad_request"),          # 两处存放的东西不混在一次里：存了一半说不清
])
def test_a_bad_token_or_a_mixed_request_is_refused_without_echoing_it(env, changes, status, code):
    config, audit, ring = env
    with pytest.raises(api.SettingsError) as caught:
        _write(env, changes)
    assert (caught.value.status, caught.value.code) == (status, code) and NEW not in str(vars(caught.value))
    assert ring.entries == {pv.GITHUB_TOKEN_REF: OLD} and audit.read() == [] and config.get(pv.CONFIG_KEY)["repo_dir"] == r"D:\vault"


def test_a_page_that_is_out_of_date_cannot_save_a_token_either(env):
    _config, _audit, ring = env
    with pytest.raises(api.SettingsError) as caught:
        _write(env, {"token": NEW}, base="0" * 16)
    assert caught.value.code == "stale" and ring.entries == {pv.GITHUB_TOKEN_REF: OLD}
    assert OLD not in json.dumps(caught.value.detail) and caught.value.detail["current"]["settings"][1]["secret"]["present"] is True


def test_changing_the_clone_folder_leaves_the_rest_of_personal_alone(env):
    config, audit, _ring = env
    personal = api.read(config, "personal")["version"]
    assert _write(env, {"repo_dir": r"E:\AI-Base"})["changed"] == ["repo_dir"]
    assert config.get(pv.CONFIG_KEY) == {"enabled": True, "repo_dir": r"E:\AI-Base", "time": "07:30", "model": "", "effort": "high"}
    assert api.read(config, "personal")["version"] == personal, "个人助理那张表单不因此过期"
    assert audit.read()[0]["new"] == r"E:\AI-Base", "不是密钥的照旧记原文"


# ───────────────────────── 整条路：真的服务、真的 HTTP ─────────────────────────

@pytest.fixture
def stack(env):
    config, _audit, ring = env
    probed = []

    def windows(cfg, *, cfg_path, secret_get, api_health):
        probed.append(secret_get(pv.GITHUB_TOKEN_REF)[-4:])
        return {**samples.facts(), "github_token": {"present": True, "tail": probed[-1]}}

    service = PanoramaService(config, windows=windows, wsl=lambda: samples.facts()["wsl"], write=lambda facts, out_dir: out_dir / "p.html",
                              open_page=lambda target: None, spawn=lambda run: run(), server=False, secret_get=ring.get, secret_set=ring.set)
    server = srv.PanoramaServer(routes.build_router(service._feed, settings=service), poll_seconds=0.02)
    server.start()
    yield type("Stack", (), {"config": config, "service": service, "server": server, "ring": ring, "probed": probed})
    service.stop()
    server.stop()


def test_over_http_the_token_is_stored_and_never_comes_back_or_reaches_a_log(stack, caplog):
    with caplog.at_level(logging.DEBUG):
        status, desc = _pump(app, lambda: _send(stack.server, "GET", "/api/settings/vault"))
        assert status == 200
        body = {"base": desc["version"], "changes": {"token": NEW}}
        status, saved = _pump(app, lambda: _send(stack.server, "PATCH", "/api/settings/vault", body))
        refused = _pump(app, lambda: _send(stack.server, "PATCH", "/api/settings/vault", {**body, "changes": {"token": NEW + " x"}}))
        unsigned = _pump(app, lambda: _send(stack.server, "PATCH", "/api/settings/vault", body, token=False))
        audit = _pump(app, lambda: _send(stack.server, "GET", "/api/audit"))
    assert status == 200 and stack.ring.entries[pv.GITHUB_TOKEN_REF] == NEW
    assert refused[0] == 422 and refused[1]["errors"] == [{"id": "token", "code": "bad_secret"}] and unsigned[0] in (401, 403)
    assert audit[1]["entries"][0]["secret"] == "changed"
    seen = caplog.text + json.dumps([desc, saved, refused, unsigned, audit], ensure_ascii=False)
    assert NEW not in seen and OLD not in seen


def test_after_a_save_the_map_is_probed_again_so_the_tile_shows_the_new_tail(stack):
    assert stack.service.open()
    app.processEvents()
    stack.probed.clear()
    version = api.read(stack.config, "vault", secret_get=stack.ring.get)["version"]
    stack.service.write_settings("vault", {"base": version, "changes": {"token": NEW}})
    app.processEvents()
    assert stack.probed == ["ZZZZ"], "末 4 位、克隆在不在都是探针读来的，只重画功能磁贴不会变"
    assert "ZZZZ" in stack.service._feed.latest().decode("utf-8")


def test_other_groups_do_not_start_a_probe(stack):
    assert stack.service.open()
    app.processEvents()
    stack.probed.clear()
    stack.service.write_settings("personal", {"base": api.read(stack.config, "personal")["version"], "changes": {"time": "21:00"}})
    app.processEvents()
    assert stack.probed == []


# ───────────────────────── 页面上的「密钥」控件 ─────────────────────────

@pytest.fixture(scope="module")
def engine():
    from PySide6.QtQml import QJSEngine

    js = QJSEngine()
    yield js
    del js


def _form(engine, desc, replies, steps):
    strings = json.dumps(render.page_strings(), ensure_ascii=False)
    return _evaluate(engine, FAKE_DOM + HARNESS + render.bundle(("util.js", "form.js")) + f"""
        var acted = [];
        var f = settingsForm(host, {strings}, sender({json.dumps(replies, ensure_ascii=False)}), {{}},
          function (name, body) {{ acted.push([name, body]); return done({{status: 200, body: {{state: 'works'}}}}, false); }});
        f.show({json.dumps(desc, ensure_ascii=False)});
        {steps}
        {REPORT.replace("state: f.state()", "state: f.state(), acted: acted")}""")


def _desc(env):
    config, _audit, ring = env
    return api.read(config, "vault", secret_get=ring.get)


def test_the_secret_box_is_empty_masked_and_says_what_is_stored(engine, env):
    html = _form(engine, _desc(env), [], "")["html"]
    box = html[html.index('data-row="token"'):]
    assert 'type="password"' in box and 'autocomplete="new-password"' in box and 'value=""' in box
    assert "已保存 · 末 4 位 AAAA" in box and "检查" in box
    env[2].entries.clear()
    assert "还没有保存过" in _form(engine, _desc(env), [], "")["html"]


def test_a_pasted_token_is_sent_only_on_save_and_then_gone_from_the_page(engine, env):
    desc = _desc(env)
    after = json.loads(json.dumps(desc))
    after["settings"][1]["secret"] = {"present": True, "tail": "ZZZZ"}
    typing = f"fire('input', {{draft: 'token'}}, ' {NEW} ');"
    typed = _form(engine, desc, [], typing)
    assert typed["sent"] == [] and typed["state"]["dirty"] == ["token"]
    out = _form(engine, desc, [{"status": 200, "body": {**after, "changed": ["token"]}}], typing + "fire('click', {save: 'token'});")
    assert out["sent"] == [{"changes": {"token": NEW}, "base": desc["version"]}]
    assert out["state"]["dirty"] == [] and NEW not in out["html"] and "末 4 位 ZZZZ" in out["html"]


@pytest.mark.parametrize("reply, words", [
    ({"status": 500, "body": {"error": "secret_store"}}, "系统钥匙串"),
    ({"status": 422, "body": {"error": "invalid", "errors": [{"id": "token", "code": "bad_secret"}]}}, "空格"),
])
def test_when_it_cannot_be_saved_the_page_says_why_and_keeps_the_text(engine, env, reply, words):
    out = _form(engine, _desc(env), [reply], f"fire('input', {{draft: 'token'}}, '{NEW}'); fire('click', {{save: 'token'}});")
    assert words in out["html"] and out["state"]["dirty"] == ["token"]


def test_the_check_button_never_carries_what_is_typed(engine, env):
    out = _form(engine, _desc(env), [], f"fire('input', {{draft: 'token'}}, '{NEW}'); fire('click', {{act: 'token', name: 'check_vault'}});")
    assert out["acted"] == [["check_vault", {"group": "vault", "id": "token", "value": ""}]]
    assert 'class="fstatus ok"' in out["html"]


def test_the_panel_is_titled_after_the_group_not_the_tile_that_was_clicked(engine, env):
    """两块磁贴开的是同一组：从 GitHub 那块点进来，标题也该是「GitHub 与知识库」。"""
    strings = json.dumps(render.page_strings(), ensure_ascii=False)
    out = _evaluate(engine, FAKE_DOM + render.bundle(("util.js", "form.js", "settings.js")) + f"""
        function done(value) {{ return {{then: function (ok) {{ return done(ok ? ok(value) : value); }}}}; }}
        var form = document.getElementById('settings-form');
        form.addEventListener = function () {{}};
        var api = function () {{ return done({json.dumps(_desc(env), ensure_ascii=False)}); }};
        settingsPanel(api, {strings}).open('vault', 'GitHub · someone');
        return JSON.stringify({{title: document.getElementById('settings-title').textContent}});""")
    assert out["title"] == "GitHub 与知识库"


# ───────────────────────── 「检查」 ─────────────────────────

def _clone(tmp_path, url="https://github.com/someone/notes.git"):
    folder = tmp_path / "clone"
    (folder / ".git").mkdir(parents=True)
    (folder / ".git" / "config").write_text(f'[remote "origin"]\n\turl = {url}\n', encoding="utf-8")
    return folder


@pytest.mark.parametrize("api_status, push_status, state", [
    (200, 200, "works"), (200, 403, "read_only"), (200, 401, "read_only"), (401, None, "rejected"), (404, None, "hidden"),
    (403, None, "hidden"), (500, None, "unreachable"), (200, 502, "unreachable"),
])
def test_check_asks_github_whether_the_token_can_see_and_push_to_the_clone(tmp_path, api_status, push_status, state):
    asked = []

    def request(url, headers):
        asked.append((url, headers["Authorization"].split()[0]))
        assert NEW not in url
        return api_status if "api.github.com" in url else push_status

    assert github_check.check(_clone(tmp_path), NEW, request=request) == state
    assert asked[0] == ("https://api.github.com/repos/someone/notes", "Bearer")
    if push_status:         # 只问「让不让推」，不推任何东西
        assert asked[1] == ("https://github.com/someone/notes.git/info/refs?service=git-receive-pack", "Basic")


def test_check_says_what_is_missing_before_it_asks_anyone(tmp_path):
    def request(url, headers):
        raise AssertionError("不该联网")

    assert github_check.check(tmp_path / "nowhere", NEW, request=request) == "no_clone"
    assert github_check.check(_clone(tmp_path, "git@example.com:a/b.git"), NEW, request=request) == "not_github"
    (tmp_path / "two").mkdir()
    assert github_check.check(_clone(tmp_path / "two"), "", request=request) == "no_token"


def test_check_offline_is_unreachable_not_a_bad_token(tmp_path):
    def request(url, headers):
        raise OSError("no route")

    assert github_check.check(_clone(tmp_path), NEW, request=request) == "unreachable"


def test_the_check_action_only_answers_its_own_setting_and_stays_off_the_gui_thread():
    gui = []
    run = actions.check_vault(lambda: "D:/vault", lambda work: gui.append(1) or work(), check=lambda repo_dir, token: f"{repo_dir}|{token}",
                              token=lambda: "tok")
    assert run.off_gui is True and run({"group": "vault", "id": "token", "value": ""}) == {"state": "D:/vault|tok"} and gui == [1]
    for body in (None, {}, {"group": "personal", "id": "token"}, {"group": "vault", "id": "repo_dir"}):
        with pytest.raises(actions.ActionError):
            run(body)


def test_a_second_check_while_one_is_running_is_told_to_wait():
    inside, release = threading.Event(), threading.Event()

    def slow(repo_dir, token):
        inside.set()
        assert release.wait(30)
        return "works"

    run = actions.check_vault(lambda: "", lambda work: work(), check=slow, token=lambda: "")
    body, first = {"group": "vault", "id": "token"}, []
    worker = threading.Thread(target=lambda: first.append(run(body)), daemon=True)
    worker.start()
    assert inside.wait(30) and run(body) == {"state": "busy"}
    release.set()
    worker.join(30)
    assert first == [{"state": "works"}] and run(body) == {"state": "works"}


@pytest.mark.parametrize("language", ["zh", "en"])
def test_every_answer_of_the_check_has_its_words(language):
    i18n.set_language(language)
    strings = render.page_strings()
    for state in ("", "_working", "_busy", "_failed", *(f"_{s}" for s in github_check.STATES)):
        assert strings[f"form_check_vault{state}"].strip()


# ───────────────────────── 图上和设置窗口里 ─────────────────────────

def test_both_the_vault_and_the_github_tile_open_this_group_even_without_a_clone():
    facts = samples.facts()
    facts["personal_vault"]["exists"] = False
    for f in (samples.facts(), facts):
        nodes = {n["id"]: n for n in sources.build(f)["nodes"]}
        assert nodes["vault_personal"]["settings"] == nodes["gh_personal"]["settings"] == "vault"
        assert "settings" not in nodes["vault_work"] and nodes["f_assistant"]["settings"] == "personal"


def test_the_settings_window_only_points_at_the_page(tmp_path, monkeypatch):
    from pet import modern_settings_dialog as settings_mod
    from pet import overlay_settings_command as cmd
    from pet.settings_widgets import SettingRow

    monkeypatch.setattr(settings_mod.autostart_mod, "is_enabled", lambda: False)
    config = Config(tmp_path)
    config.save()
    dialog = settings_mod.ModernSettingsDialog(config)
    try:
        assert dialog.findChild(SettingRow, "settingRow_github_token") is None and not hasattr(dialog.ai_page, "github_token")
        assert dialog.findChild(SettingRow, "settingRow_github_connector") is not None, "能不能查 GitHub 的开关下一步再搬"
        moved = dialog.findChild(SettingRow, "settingRow_vault_moved")
        assert "GitHub 与知识库" in moved.hint_label.text() and "GitHub Token" in moved.property("searchAliases")
        dialog.vault_open_panorama.click()
        assert cmd.consume_command(config.dir)["focus"] == "vault"
    finally:
        dialog.close()
        dialog.deleteLater()
        app.processEvents()
