# -*- coding: utf-8 -*-
"""知识库：对话时用客户端工具只读地读本机的 git 克隆（和个人简报、随手记同一个目录）。

边界用替身：克隆是临时目录里的几个文件加一个手写的 ``.git``，Claude 客户端按脚本吐流，
钥匙串是内存字典。真实链路见 PR 报告的实机记录。
"""

from __future__ import annotations

import os
import threading
from types import SimpleNamespace

import pytest

from pet.chat import anthropic_provider as ap
from pet.chat import knowledge_base as kb
from pet.chat.models import ChatSettings, ProviderConfig
from pet.chat.providers import ProviderError

REPO = "acme/handbook"

VAULT = {
    "INDEX.md": "# Handbook\n地图：项目在 projects/。\n",
    "projects/garden/notes.md": "番茄用 K-12 营养土。\n每周浇两次水。\n",
    "profile/About me.md": "示例用户，喜欢种菜。\n",
    "profile/photo.png": b"\x89PNG....",
    ".obsidian/workspace.json": '{"tip": "hunter2"}',
    ".gitignore": "*.tmp\n",
    # 登录 / 密码类：不管在哪一层
    "9-Assets/Passwords.md": "hunter2\n",
    "projects/login/site.md": "hunter2\n",
    "projects/router credentials.md": "hunter2\n",
    "projects/路由器密码.md": "hunter2\n",
    # 公司知识库的镜像
    "4-Work/slack/standup.md": "hunter2 roadmap\n",
}
HIDDEN = ("9-Assets/Passwords.md", "projects/login/site.md", "projects/router credentials.md", "projects/路由器密码.md",
          ".obsidian/workspace.json", ".git/config", ".gitignore")


def _clone(root, files=VAULT, origin=f"https://github.com/{REPO}.git"):
    for name, content in {**files, ".git/config": f'[remote "origin"]\n\turl = {origin}\n\tx = hunter2\n'}.items():
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content if isinstance(content, bytes) else content.encode("utf-8"))
    return root


@pytest.fixture
def vault(tmp_path):
    return _clone(tmp_path / "vault")


# ---------------------------------------------------------------- 读克隆

def test_notes_can_be_listed_read_and_searched(vault):
    base = kb.KnowledgeBase(vault)

    assert base.list("").splitlines()[:3] == ["4-Work/", "profile/", "projects/"], "9-Assets 和点开头的目录不列出来"
    assert "INDEX.md" in base.list("") and "photo.png" not in base.list("profile"), "只列读得了的文本文件"
    assert base.read("projects/garden/notes.md").startswith("番茄")
    assert base.read("profile\\About me.md").startswith("示例用户")
    assert base.search("k-12") == "projects/garden/notes.md:1: 番茄用 K-12 营养土。"
    assert "profile/About me.md  （文件名匹配）" in base.search("about me")
    assert base.search("不存在的词") == "没有找到「不存在的词」"


@pytest.mark.parametrize("path", HIDDEN)
def test_login_and_password_files_cannot_be_read_listed_or_searched(vault, path):
    base = kb.KnowledgeBase(vault)
    for spelling in (path, path.upper(), path.replace("/", "\\"), "projects/../" + path):
        with pytest.raises(kb.KnowledgeBaseError):
            base.read(spelling)
    folder, _, name = path.rpartition("/")
    try:
        assert name not in base.list(folder)
    except kb.KnowledgeBaseError:
        pass
    assert path not in base.search("hunter2") and name not in base.search(name[:5])


@pytest.mark.skipif(os.name != "nt", reason="Windows 会把目录名末尾的点和空格去掉")
@pytest.mark.parametrize("path", ["projects/login./site.md", "projects/login /site.md", "9-Assets./Passwords.md",
                                  "4-Work./slack/standup.md"])
def test_windows_spellings_of_a_blocked_folder_do_not_get_around_the_block(vault, path):
    with pytest.raises(kb.KnowledgeBaseError):
        kb.KnowledgeBase(vault, skip=("4-Work",)).read(path)


def test_skipped_folders_are_invisible_only_to_the_reader_that_skips_them(vault):
    chat, briefing = kb.KnowledgeBase(vault, skip=("4-Work",)), kb.KnowledgeBase(vault)
    assert "4-Work" not in chat.list("") and "standup" not in chat.search("roadmap")
    for call in (lambda: chat.read("4-work/slack/standup.md"), lambda: chat.list("4-Work"), lambda: chat.list("4-Work/slack")):
        with pytest.raises(kb.KnowledgeBaseError):
            call()
    assert "roadmap" in briefing.read("4-Work/slack/standup.md") and "standup" in briefing.search("roadmap")


@pytest.mark.parametrize("path", ["../state.json", "..", "projects/../../state.json", "C:/Windows/win.ini"])
def test_reads_stay_inside_the_clone(vault, path):
    base = kb.KnowledgeBase(vault)
    with pytest.raises(kb.KnowledgeBaseError):
        base.read(path)
    with pytest.raises(kb.KnowledgeBaseError):
        base.list(path)


def test_long_notes_are_cut_and_huge_files_are_left_alone(tmp_path):
    base = kb.KnowledgeBase(_clone(tmp_path, {"big.md": "长" * 50_000, "huge.json": "x" * (kb.MAX_FILE_BYTES + 1)}))
    text = base.read("big.md")
    assert len(text) < 41_000 and "共 50000 字" in text
    assert "没有找到" in base.search("xxxx")
    with pytest.raises(kb.KnowledgeBaseError):
        base.read("huge.json")


def test_a_clone_inside_a_folder_named_like_a_secret_still_works(tmp_path):
    base = kb.KnowledgeBase(_clone(tmp_path / "secret stuff" / "vault"))
    assert base.read("INDEX.md").startswith("# Handbook"), "只看克隆里面的路径，克隆自己放在哪不算"


# ---------------------------------------------------------------- 什么时候带工具

def _claude(**overrides) -> ProviderConfig:
    cfg = ProviderConfig("claude", name="Claude", base_url="https://api.anthropic.com",
                         model="claude-sonnet-5", api_key="sk-ant-test")
    for key, value in overrides.items():
        setattr(cfg, key, value)
    return cfg


def _settings(**overrides) -> ChatSettings:
    settings = ChatSettings.defaults()
    settings.providers = {"claude": _claude()}
    settings.active_provider = "claude"
    settings.knowledge_base_enabled = True
    for key, value in overrides.items():
        setattr(settings, key, value)
    return settings


def test_tools_are_offered_only_with_a_clone_on_the_claude_channel(vault, tmp_path_factory):
    tools = kb.toolset_for(_settings(), _claude(), vault)
    assert [d["name"] for d in tools.definitions] == ["kb_read", "kb_list", "kb_search"]
    assert "INDEX.md" in tools.system_note and "4-Work" in tools.system_note, "说清楚哪里读不到，模型才不会一直找"
    assert tools.run("kb_read", {"path": "INDEX.md"}).startswith("# Handbook")
    with pytest.raises(kb.KnowledgeBaseError):
        tools.run("kb_read", {"path": "4-Work/slack/standup.md"})

    assert kb.toolset_for(_settings(knowledge_base_enabled=False), _claude(), vault) is None, "默认关"
    assert kb.toolset_for(_settings(), ProviderConfig("ds"), vault) is None, "OpenAI 兼容通道暂不支持"
    assert kb.toolset_for(_settings(), _claude(), tmp_path_factory.mktemp("empty")) is None, "那个目录不是 git 克隆"
    gateway = _claude(base_url="https://gateway.corp.example/claude", api_format="anthropic")
    assert kb.toolset_for(_settings(), gateway, vault) is not None, "工具在本地执行，经网关访问 Claude 也能用"


def test_the_note_says_when_the_clone_last_met_github(vault):
    assert "没有记录" in kb.toolset_for(_settings(), _claude(), vault).system_note
    fetched = vault / ".git" / "FETCH_HEAD"
    fetched.write_text("abc\n", encoding="utf-8")
    os.utime(fetched, (1_760_000_000, 1_760_000_000))
    assert "2025-10-" in kb.toolset_for(_settings(), _claude(), vault).system_note


def test_settings_round_trip_and_default_off():
    assert ChatSettings.defaults().knowledge_base_enabled is False
    saved = _settings()
    saved.active_config.client_tools = object()
    data = saved.to_dict()
    assert ChatSettings.from_dict({**data, "knowledge_base_repo": REPO}).knowledge_base_enabled is True, "旧配置照读"
    assert "knowledge_base_repo" not in data
    assert "client_tools" not in data["providers"]["claude"], "运行期挂上的工具不属于持久配置"


# ---------------------------------------------------------------- Claude 通道的工具循环

class _Stream:
    def __init__(self, text="", tool_calls=(), stop_reason=None):
        self._text = text
        content = [SimpleNamespace(type="text", text=text)] if text else []
        content += [SimpleNamespace(type="tool_use", id=i, name=n, input=a) for i, n, a in tool_calls]
        self.final = SimpleNamespace(stop_reason=stop_reason or ("tool_use" if tool_calls else "end_turn"),
                                     stop_details=None, content=content)

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False

    @property
    def text_stream(self):
        if self._text:
            yield self._text

    def get_final_message(self):
        return self.final

    def close(self):
        pass


class _Client:
    def __init__(self, *streams):
        self._streams = list(streams)
        self.calls: list[tuple[str, dict]] = []
        self.messages = SimpleNamespace(stream=lambda **kw: self._open("messages", kw))
        self.beta = SimpleNamespace(messages=SimpleNamespace(stream=lambda **kw: self._open("beta", kw)))

    def _open(self, surface, kwargs):
        self.calls.append((surface, kwargs))
        return self._streams.pop(0)


def _use(monkeypatch, *streams) -> _Client:
    client = _Client(*streams)
    monkeypatch.setattr(ap, "_sdk", lambda: SimpleNamespace(APIStatusError=(), APIConnectionError=(),
                        AuthenticationError=(), PermissionDeniedError=(), NotFoundError=(), RateLimitError=()))
    monkeypatch.setattr(ap, "_client", lambda *a, **k: client)
    return client


def _run(config, cancel=None) -> list[str]:
    messages = [{"role": "system", "content": "你是鲸鱼娘。"}, {"role": "user", "content": "我在种什么？"}]
    return list(ap.AnthropicProvider().stream(messages, config, cancel or threading.Event()))


def test_tool_calls_are_run_locally_and_fed_back_until_the_answer(monkeypatch, vault):
    tools = kb.toolset_for(_settings(), _claude(), vault)
    asking = _Stream("我查一下。", [("tu_1", "kb_read", {"path": "INDEX.md"}),
                                    ("tu_2", "kb_search", {"query": "K-12"})])
    client = _use(monkeypatch, asking, _Stream("你在种番茄。"))

    assert _run(_claude(client_tools=tools)) == ["我查一下。", "你在种番茄。"]

    (surface, first), (_surface, second) = client.calls
    assert surface == "messages", "客户端工具不需要 beta 入口"
    assert first["tools"] == kb.TOOL_DEFINITIONS and first["cache_control"] == {"type": "ephemeral"}
    assert first["system"] == f"你是鲸鱼娘。\n\n{tools.system_note}", "用法说明跟着工具走"
    assert second["messages"][:-2] == first["messages"]
    assert second["messages"][-2] == {"role": "assistant", "content": asking.final.content}
    results = second["messages"][-1]
    assert results["role"] == "user" and [r["tool_use_id"] for r in results["content"]] == ["tu_1", "tu_2"], \
        "同一轮的多个工具结果必须放在同一条 user 消息里"
    assert results["content"][0]["content"].startswith("# Handbook") and "is_error" not in results["content"][0]
    assert "K-12" in results["content"][1]["content"]


def test_a_failing_tool_reports_the_error_to_the_model_instead_of_aborting(monkeypatch, vault):
    tools = kb.toolset_for(_settings(), _claude(), vault)
    client = _use(monkeypatch, _Stream("", [("tu_1", "kb_read", {"path": "../state.json"}),
                                            ("tu_2", "kb_delete", {})]), _Stream("读不到。"))

    assert _run(_claude(client_tools=tools)) == ["读不到。"]

    first, second = client.calls[1][1]["messages"][-1]["content"]
    assert first["is_error"] is True and "超出了知识库目录" in first["content"]
    assert second["is_error"] is True and "kb_delete" in second["content"]


def test_a_turn_that_never_stops_calling_tools_is_cut_off(monkeypatch, vault):
    tools = kb.toolset_for(_settings(), _claude(), vault)
    client = _use(monkeypatch, *(_Stream("", [(f"tu_{i}", "kb_list", {})]) for i in range(40)))

    with pytest.raises(ProviderError, match="没有说完"):
        _run(_claude(client_tools=tools))

    assert len(client.calls) <= 12


def test_cancelling_during_a_tool_round_stops_before_the_next_request(monkeypatch, vault):
    tools = kb.toolset_for(_settings(), _claude(), vault)
    cancel = threading.Event()
    real_run = tools.run
    tools.run = lambda name, args: (cancel.set(), real_run(name, args))[1]
    client = _use(monkeypatch, _Stream("", [("tu_1", "kb_list", {})]), _Stream("不该发出这一条"))

    assert _run(_claude(client_tools=tools), cancel) == []
    assert len(client.calls) == 1


def test_local_tools_and_the_github_connector_can_ride_together(monkeypatch, vault):
    tools = kb.toolset_for(_settings(), _claude(), vault)
    github = {"type": "url", "url": "https://api.githubcopilot.com/mcp/readonly", "name": "github",
              "authorization_token": "ghp_x"}
    client = _use(monkeypatch, _Stream("好"))

    _run(_claude(client_tools=tools, mcp_servers=[github]))

    surface, kwargs = client.calls[0]
    assert surface == "beta" and kwargs["betas"] == ["mcp-client-2025-11-20"]
    assert [t.get("name") or t["type"] for t in kwargs["tools"]] == ["mcp_toolset", "kb_read", "kb_list", "kb_search"]


def test_real_sdk_accepts_tools_and_top_level_caching_on_the_plain_stream():
    anthropic = pytest.importorskip("anthropic")
    import inspect

    params = inspect.signature(anthropic.Anthropic(api_key="x").messages.stream).parameters
    assert {"tools", "cache_control", "system", "messages"} <= set(params)


# ---------------------------------------------------------------- 配置与对话窗口接线

class _MemoryStore:
    shared: dict[str, str] = {}

    def __init__(self, *_a, **_k):
        pass

    def get(self, ref):
        return self.shared.get(ref, "") if ref else ""

    def set(self, ref, value):
        self.shared[ref] = value
        return True


@pytest.fixture
def store(monkeypatch):
    _MemoryStore.shared = {}
    monkeypatch.setattr("pet.chat.models.SecretStore", _MemoryStore)
    return _MemoryStore


def _kb_config(tmp_path, store, *, cloned=True):
    from pet.config import Config

    config = Config(base=tmp_path)
    settings = config.chat_settings()
    settings.providers = {"claude": _claude(api_key="")}
    settings.active_provider = "claude"
    settings.knowledge_base_enabled = True
    config.set_chat_settings(settings)
    store.shared["provider/claude"] = "sk-ant-test"
    clone = tmp_path / "vault"
    config.set("personal", {"repo_dir": str(_clone(clone) if cloned else clone)})
    return config


def test_config_resolves_the_toolset_from_the_personal_clone(tmp_path, store):
    config = _kb_config(tmp_path, store)
    tools = config.resolve_client_tools(config.chat_settings().active_config)
    assert tools.run("kb_read", {"path": "profile/About me.md"}).startswith("示例用户")
    (tmp_path / "vault" / "profile" / "About me.md").write_text("刚改过", encoding="utf-8")
    assert tools.run("kb_read", {"path": "profile/About me.md"}) == "刚改过", "读的就是克隆本身，没有第二份"

    empty = _kb_config(tmp_path / "other", store, cloned=False)
    assert empty.resolve_client_tools(empty.chat_settings().active_config) is None


class _RecordingService:
    busy = False

    def __init__(self):
        self.sent: list = []

    def send(self, messages, config, request_id=None):
        self.sent.append((messages, config))
        return "rid-1"

    def stop(self):
        pass


@pytest.mark.parametrize("window_path", ["pet.chat.widgets:ChatWindow"])
def test_chat_windows_send_with_the_knowledge_tools_attached(tmp_path, store, window_path):
    import importlib

    from PySide6.QtWidgets import QApplication

    QApplication.instance() or QApplication([])
    module, name = window_path.split(":")
    window = getattr(importlib.import_module(module), name)(_kb_config(tmp_path, store), "shenshen")
    try:
        window.service = _RecordingService()
        window.input.setPlainText("我在种什么？")
        window.send_message()
        assert isinstance(window.service.sent[0][1].client_tools, kb.KnowledgeToolset)
    finally:
        window.close()


def test_quick_chat_sends_with_the_knowledge_tools_attached(tmp_path, store):
    from PySide6.QtWidgets import QApplication

    from pet.quick_chat import QuickChatBubble

    QApplication.instance() or QApplication([])
    bubble = QuickChatBubble(_kb_config(tmp_path, store))
    try:
        bubble.service = _RecordingService()
        bubble.input.setText("我在种什么？")
        bubble._send()
        assert isinstance(bubble.service.sent[0][1].client_tools, kb.KnowledgeToolset)
    finally:
        bubble.close()


# ---------------------------------------------------------------- 设置页

def _page(tmp_path):
    from PySide6.QtWidgets import QApplication

    from pet.chat.ai_settings_page import _AiSettingsPage
    from pet.config import Config

    QApplication.instance() or QApplication([])
    config = Config(base=tmp_path)
    return config, _AiSettingsPage(config)


def _row(page, key):
    from pet.settings_widgets import SettingRow

    return page.findChild(SettingRow, f"settingRow_{key}")


def test_settings_page_has_one_switch_and_says_which_clone_it_reads(tmp_path, store):
    from pet.config import Config

    config, page = _page(tmp_path)
    try:
        assert page.knowledge_base.isChecked() is False
        assert _row(page, "knowledge_base_repo") is None and _row(page, "knowledge_base_sync") is None
        assert not _row(page, "github_token").isHidden(), "同步和推送知识库也用这个 Token，连接器关着也要能填"
        page.knowledge_base.setChecked(True)
        page.save()
        config.save()
    finally:
        page.deleteLater()
    assert Config(base=tmp_path).chat_settings().knowledge_base_enabled is True


def test_settings_page_warns_when_there_is_no_clone(tmp_path, store):
    from PySide6.QtWidgets import QApplication

    from pet.chat.ai_settings_page import _AiSettingsPage

    QApplication.instance() or QApplication([])
    for name, cloned, expected in (("a", True, "现在读的是"), ("b", False, "还没有克隆")):
        config = _kb_config(tmp_path / name, store, cloned=cloned)
        page = _AiSettingsPage(config)
        try:
            hint = _row(page, "knowledge_base_enabled").hint_label.text()
            assert expected in hint and str(tmp_path / name / "vault") in hint
        finally:
            page.deleteLater()


# ---------------------------------------------------------------- 旧副本

def test_the_downloaded_copy_from_before_is_removed_and_nothing_else(tmp_path):
    from pet import personal_vault

    old = tmp_path / "knowledge-base"
    (old / "current" / "login").mkdir(parents=True)
    (old / "current" / "login" / "site.md").write_text("hunter2", encoding="utf-8")
    (old / "incoming-12").mkdir()
    (old / "state.json").write_text("{}", encoding="utf-8")
    (tmp_path / "config.json").write_text("{}", encoding="utf-8")
    assert personal_vault.has_old_copy(tmp_path)
    personal_vault.remove_old_copy(tmp_path)
    assert not old.exists() and (tmp_path / "config.json").exists()
    assert not personal_vault.has_old_copy(tmp_path)
    personal_vault.remove_old_copy(tmp_path)       # 没有也不出错

    (old / "current").mkdir(parents=True)
    (old / "mine.md").write_text("手放的", encoding="utf-8")
    personal_vault.remove_old_copy(tmp_path)
    assert [p.name for p in old.iterdir()] == ["mine.md"], "不是肥鱼写的不删"
