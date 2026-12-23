# -*- coding: utf-8 -*-
"""「人设与我」那一组：肥鱼的人设、关于我、聊天时能不能查知识库 / GitHub，在配置全景的页面上改。

这四项和模型服务（地址、模型、Key 的去处）同在配置的 ``chat`` 键下。最要紧的一条：**改人设，``chat`` 里别的东西一个字不变**，
而且模型服务的东西不会从这一组的接口里漏出去。
"""
from __future__ import annotations

import copy
import json
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

from pet import chat_persona, i18n, settings_audit
from pet import settings_table as st
from pet.chat.models import ChatSettings
from pet.chat.prompt import PromptBuilder
from pet.config import Config
from pet.panorama import features, render, sources
from pet.panorama import settings_api as api
from pet.settings_widgets import SettingRow
from tests import panorama_samples as samples
from tests.test_panorama_page import FAKE_DOM, _evaluate

app = QApplication.instance() or QApplication([])
GROUP, BUILTIN, MEMORY_KEY = "chat_persona", chat_persona.BUILTIN_PERSONA, "sk-only-in-memory-0001"
IDS = ["default_system_prompt", "about_user", "knowledge_base_enabled", "github_connector"]


@pytest.fixture(autouse=True)
def _chinese_again():
    i18n.set_language("zh")
    yield
    i18n.set_language("zh")


@pytest.fixture(autouse=True)
def _a_keyring_that_cannot_store(monkeypatch):
    """重读配置会把内存里的明文 Key 迁进系统钥匙串：测试不许碰真的。存不了，Key 就只留在内存里——正好是这里要守的情形。"""
    class Store:
        def __init__(self, *_a, **_k): pass
        def get(self, _ref): return ""
        def set(self, _ref, _value): return False

    monkeypatch.setattr("pet.chat.models.SecretStore", Store)


@pytest.fixture
def env(tmp_path):
    """两个服务商、一个只在内存里的 Key（钥匙串用不了时的样子）、一个这个版本不认识的键。"""
    config = Config(base=tmp_path)
    chat = copy.deepcopy(config.get("chat"))
    chat["providers"]["api-2"] = {"name": "Claude", "base_url": "https://api.anthropic.com", "model": "m", "api_key_ref": "provider/api-2",
                                  "timeout": 90, "effort": "high", "some_new_field": [1, 2]}
    chat.update(active_provider="api-2", history_message_limit=33, left_by_an_old_version="keep me")
    config.set("chat", chat)
    assert config.save()
    config.reload()                                         # 读盘会给服务商补齐默认字段：拿补齐之后的样子当底
    config.data["chat"]["providers"]["api-2"]["api_key"] = MEMORY_KEY
    return config, settings_audit.AuditLog(config.dir / "settings-audit.jsonl", clock=lambda: "t")


def _write(env, changes, base=None):
    config, audit = env
    return api.write(config, GROUP, {"base": base or api.read(config, GROUP)["version"], "changes": changes}, audit=audit)


def _row(described, setting_id):
    return next(row for row in described["settings"] if row["id"] == setting_id)


def _without(chat, *keys):
    return {key: value for key, value in chat.items() if key not in keys}


# ───────────────────────── 只动自己的四项 ─────────────────────────

def test_the_group_holds_two_texts_and_two_switches():
    group = st.group(GROUP)
    assert [s.id for s in group.settings] == IDS
    assert [s.control for s in group.settings] == ["long_text", "long_text", "toggle", "toggle"]
    assert group.config_key == "chat" and group.zone == "personal" and st.group_for_config_key("chat") == GROUP
    assert group.help, "两套「性格」的说明跟着搬过来"


@pytest.mark.parametrize("setting, value", [("default_system_prompt", "你是一条严肃的鱼。"), ("about_user", "我叫小明。"),
                                            ("knowledge_base_enabled", True), ("github_connector", True)])
def test_changing_one_leaves_everything_else_under_chat_untouched(env, setting, value):
    config, _audit = env
    before = copy.deepcopy(config.get("chat"))
    assert _write(env, {setting: value})["changed"] == [setting]
    after = config.get("chat")
    assert after[setting] == value and _without(after, setting) == _without(before, setting)
    assert after["providers"]["api-2"]["api_key"] == MEMORY_KEY, "只在内存里的 Key 不能因为改了人设就丢"
    on_disk = json.loads(config.path.read_text(encoding="utf-8"))["chat"]
    assert on_disk["left_by_an_old_version"] == "keep me" and on_disk["providers"]["api-2"]["some_new_field"] == [1, 2]
    assert MEMORY_KEY not in config.path.read_text(encoding="utf-8")


def test_nothing_about_the_model_services_leaves_through_this_group(env):
    config, audit = env
    answers = [api.read(config, GROUP), _write(env, {"about_user": "hi"})]
    with pytest.raises(api.SettingsError) as refused:
        _write(env, {"providers": {}})
    assert refused.value.status == 422 and refused.value.detail["errors"] == [{"id": "providers", "code": "unknown"}]
    said = json.dumps([answers, refused.value.detail, audit.read(50)], ensure_ascii=False)
    assert MEMORY_KEY not in said and "api.anthropic.com" not in said and "api-2" not in said


def test_switching_the_model_service_meanwhile_is_not_a_conflict(env):
    """页面开着的时候在设置窗口换了服务商：这一组的值没变，存人设不该被挡，也不该把服务商换回去。"""
    config, _audit = env
    base = api.read(config, GROUP)["version"]
    config.set("chat", {**config.get("chat"), "active_provider": "openai-main"})
    assert config.save()
    assert _write(env, {"about_user": "我"}, base=base)["changed"] == ["about_user"]
    assert config.get("chat")["active_provider"] == "openai-main"


def test_a_failed_save_puts_every_key_back_even_one_that_was_not_there(env, monkeypatch):
    config, audit = env
    config.data["chat"].pop("about_user", None)
    assert config.save()
    config.reload()
    before = copy.deepcopy(config.get("chat"))
    monkeypatch.setattr(config, "save", lambda *a, **k: False)
    with pytest.raises(api.SettingsError) as failed:
        _write(env, {"about_user": "没存上"})
    assert failed.value.code == "save_failed" and config.get("chat") == before and audit.read(5) == []


def test_a_shared_group_cannot_reach_into_nested_keys():
    group = st.group(GROUP)
    nested = st.Group(**{**{f: getattr(group, f) for f in group.__dataclass_fields__}, "flat": False,
                         "normalize": lambda _raw: {"providers": {"x": True}}, "settings": (st.Setting("providers.x", "toggle"),)})
    with pytest.raises(ValueError):
        st.validate((nested,))


# ───────────────────────── 清空 = 用内置人设 ─────────────────────────

def test_an_untouched_persona_shows_as_the_builtin_one(env):
    row = _row(api.read(env[0], GROUP), "default_system_prompt")
    assert row["value"] == "" and row["builtin"] == BUILTIN


def test_clearing_the_persona_means_the_builtin_one_is_used(env):
    config, _audit = env
    _write(env, {"default_system_prompt": "你是一条严肃的鱼。"})
    assert PromptBuilder().effective_system_prompt(config.chat_settings(), "x") == "你是一条严肃的鱼。"
    _write(env, {"default_system_prompt": ""})
    assert _row(api.read(config, GROUP), "default_system_prompt")["value"] == ""
    assert PromptBuilder().effective_system_prompt(config.chat_settings(), "x") == BUILTIN
    assert PromptBuilder().effective_system_prompt(Config(base=config.dir.parent).chat_settings(), "x") == BUILTIN


def test_sending_back_the_builtin_text_is_accepted_and_changes_nothing(env):
    assert _write(env, {"default_system_prompt": f"  {BUILTIN}\n"})["changed"] == []


def test_one_builtin_persona_everywhere(tmp_path):
    assert ChatSettings.defaults().default_system_prompt == ChatSettings.from_dict({}).default_system_prompt == BUILTIN
    assert Config(base=tmp_path).get("chat")["default_system_prompt"] == BUILTIN


@pytest.fixture(scope="module")
def engine():
    from PySide6.QtQml import QJSEngine

    return QJSEngine()


@pytest.mark.parametrize("text, rows", [("一句话。", 4), ("行\n" * 7 + "尾", 8), ("行\n" * 40, 12), ("字" * 600, 10)])
def test_the_box_is_as_tall_as_its_text(engine, env, text, rows):
    """内置人设只有一句：框不该占掉半屏，把下面的两个开关挤出去。"""
    desc = {**api.read(env[0], GROUP), "settings": [{**_row(api.read(env[0], GROUP), "default_system_prompt"), "builtin": text}]}
    html = _evaluate(engine, FAKE_DOM + render.bundle(("util.js", "form.js")) + f"""
        var host = document.getElementById('settings-form'); host.addEventListener = function () {{}};
        settingsForm(host, {json.dumps(render.page_strings(), ensure_ascii=False)}, null).show({json.dumps(desc, ensure_ascii=False)});
        return JSON.stringify({{html: host.innerHTML}});""")["html"]
    assert f'rows="{rows}"' in html


def test_the_tile_calls_the_prompt_custom_only_when_the_persona_is(env):
    """设置框写着「正在用内置的」时，磁贴不能因为填了「关于我」就说提示词是自定义的。"""
    chars = lambda: features.read_all({"chat": env[0].get("chat")})["chat"]["prompt_chars"]
    _write(env, {"about_user": "我叫小明。"})
    assert chars() == 0
    _write(env, {"default_system_prompt": "严肃的鱼"})
    assert chars() == 4


# ───────────────────────── 存了就生效 ─────────────────────────

def test_a_quick_chat_bubble_that_is_already_open_uses_the_new_persona(env):
    from pet import quick_chat

    class Service:
        busy, sent = False, []
        def send(self, messages, _config): self.sent.append(messages); return "r1"
        def stop(self): pass

    config, _audit = env
    bubble = quick_chat.QuickChatBubble(config)
    try:
        bubble.service = service = Service()
        _write(env, {"default_system_prompt": "你是一条严肃的鱼。", "about_user": "我叫小明。"})
        bubble.input.setText("你好")
        bubble._send()
        assert service.sent[0][0]["content"].startswith("你是一条严肃的鱼。\n\n我叫小明。")
    finally:
        bubble.deleteLater()
        app.processEvents()


# ───────────────────────── 图上的「聊天」磁贴 ─────────────────────────

def _chat_facts(github=True, vault=True, token=True, cloned=True, problem=""):
    cfg = samples.all_on_config()
    cfg["chat"].update(github_connector=github, knowledge_base_enabled=vault)
    facts = samples.facts(cfg=cfg)
    facts["github_token"] = {"present": token, "tail": "abcd" if token else "", "chat_problem": problem}
    facts["personal_vault"] = {**facts["personal_vault"], "exists": cloned}
    graph = sources.build(facts)
    nodes = {node["id"]: node for node in graph["nodes"]}
    return nodes["f_chat"], dict(map(tuple, nodes["f_chat"]["facts"])), dict(map(tuple, nodes["gh_personal"]["facts"]))


def test_the_chat_tile_opens_this_group_and_says_where_the_rest_still_is():
    node, facts, _github = _chat_facts()
    assert node["settings"] == GROUP and "page" not in node
    assert "设置窗口" in facts["说明"] and "模型服务" in facts["说明"]


@pytest.mark.parametrize("states, vault, github", [
    ({}, "不读 4-Work", "只读"),
    ({"github": False, "vault": False}, "关", "关"),
    ({"token": False, "cloned": False}, "没有克隆", "没有存 GitHub Token"),
    ({"github": False, "vault": False, "token": False, "cloned": False}, "关", "关"),
    ({"problem": "rejected"}, "不读 4-Work", "GitHub 不认存着的 Token"),
    ({"problem": "failed"}, "不读 4-Work", "没连上"),
    ({"problem": "rejected", "github": False}, "不读 4-Work", "关")])
def test_the_chat_tile_says_when_a_switch_is_on_but_cannot_work(states, vault, github):
    _node, facts, _github = _chat_facts(**states)
    assert vault in facts["查知识库"] and github in facts["查 GitHub"]


def test_flipping_a_switch_shows_on_both_tiles_without_probing_again():
    """设置改完只重读功能那一段（service._republish）：两块磁贴都得从那一段拿这两个开关。"""
    facts = samples.facts()
    cfg = samples.all_on_config()
    cfg["chat"].update(github_connector=False, knowledge_base_enabled=False)
    nodes = {node["id"]: node for node in sources.build({**facts, "features": features.read_all(cfg)})["nodes"]}
    assert dict(map(tuple, nodes["f_chat"]["facts"]))["查 GitHub"] == "关"
    assert "关" in dict(map(tuple, nodes["gh_personal"]["facts"])).values()


# ───────────────────────── 设置窗口只剩跳转 ─────────────────────────

@pytest.fixture
def dialog(tmp_path, monkeypatch):
    from pet import modern_settings_dialog as settings_mod

    monkeypatch.setattr(settings_mod.autostart_mod, "is_enabled", lambda: False)
    config = Config(tmp_path)
    config.save()
    window = settings_mod.ModernSettingsDialog(config, include_ai=True)
    yield window
    window.close()
    window.deleteLater()
    app.processEvents()


def test_the_settings_window_only_points_at_the_page(dialog):
    from pet import overlay_settings_command as cmd

    for gone in ("system_prompt", "about_user", "persona_help", "github_connector", "knowledge_base_enabled"):
        assert dialog.findChild(SettingRow, f"settingRow_{gone}") is None, gone
    moved = dialog.findChild(SettingRow, f"settingRow_{GROUP}_moved")
    assert "人设与我" in moved.hint_label.text()
    assert all(word in moved.property("searchAliases") for word in ("人设", "关于我", "知识库", "GitHub"))
    dialog.chat_persona_open_panorama.click()
    assert cmd.consume_command(dialog.config.dir)["focus"] == GROUP
    assert dialog.findChild(SettingRow, "settingRow_api_url") is not None, "模型服务还没搬"


def test_saving_the_settings_window_keeps_what_the_page_changed_meanwhile(dialog):
    config = dialog.config
    mine = {"default_system_prompt": "你是一条严肃的鱼。", "about_user": "我叫小明。", "knowledge_base_enabled": True,
            "github_connector": True}
    config.set("chat", {**config.get("chat"), **mine})      # 页面在主进程里存的，窗口保存前会先重读
    dialog.ai_page.model.setText("another-model")
    dialog.ai_page.save()
    chat = config.get("chat")
    assert {key: chat[key] for key in mine} == mine
    assert chat["providers"][chat["active_provider"]]["model"] == "another-model"
