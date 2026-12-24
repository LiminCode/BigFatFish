# -*- coding: utf-8 -*-
"""「模型服务」：每个服务一组设置，在配置全景里从它自己的磁贴打开（2026-12-23 从设置窗口「AI 与对话」搬来）。不碰 Qt。

设置表 ``settings_table.GROUPS`` 是写死的，而有几个服务要看配置，所以这些组**现生成**：``settings_table.resolve(config, id)``
在固定的表里找不到时来问 ``group``。id 是 ``model_service.<服务 id>``（用点号：本机服务的路径不收
``%``，冒号会被浏览器编码）。每次都按此刻的配置重新生成，不缓存：
服务在不在、Key 存在哪一条、走不走 Claude 通道（决定哪几项有意义）都会变。

- 存在 ``chat.providers.<服务 id>`` 里（``Group.within``）：只换改了的那几个键，别的服务、人设、不认识的键都不动；
- 「使用中」存在 ``chat.active_provider``，所以是 ``outside``；它只能打开（``one_way``）——总得有一个在用；
- Key 在系统钥匙串里，走 ADR 0034 那条路。历史长度、接口路径、接口格式不放出来，留在配置文件里。

``pet.chat`` 只在函数里导入：没装聊天模块时这些组不存在（``KeyError``），不是导入就炸。
"""
from __future__ import annotations

import copy
from typing import Callable
from urllib.parse import urlsplit

from . import island_settings as isl
from . import settings_table as st

CONFIG_KEY = "chat"
PREFIX = "model_service."
TITLE_KEY = "settings.model_service.section"
EFFORTS = (("low", "settings.ai.low"), ("medium", "settings.ai.medium_default"), ("high", "settings.ai.high"),
           ("xhigh", "settings.ai.very_high"), ("max", "settings.ai.max"))
TIMEOUT_RANGE, TEMPERATURE_RANGE, MAX_TOKENS_RANGE = (1, 600), (0, 2), (1, 32768)


def group_id(service_id: str) -> str:
    return PREFIX + str(service_id)


def in_use(config) -> str:
    """使用中的那个服务的组 id。"""
    return group_id(_chat(config).get("active_provider") or "")


def _chat(config) -> dict:
    chat = config.get(CONFIG_KEY)
    return chat if isinstance(chat, dict) else {}


def _services(config) -> dict:
    services = _chat(config).get("providers")
    return services if isinstance(services, dict) else {}


def group(config, gid: str) -> st.Group:
    """``gid`` 指的那个服务的一组设置；不是这种 id、服务不在、没装聊天模块都抛 ``KeyError``。"""
    service_id = gid[len(PREFIX):] if gid.startswith(PREFIX) else ""
    raw = _services(config).get(service_id) if service_id else None
    if not isinstance(raw, dict) or not isl.chat_available():
        raise KeyError(gid)
    return _build(service_id, raw, str(_chat(config).get("active_provider") or ""))


def blank() -> st.Group:
    """不指着任何一个服务的样板：设置窗口的跳转行要用它的标题和每一项的名字（搜索别名）。"""
    return _build("", {}, "")


def provider(config, gid: str) -> tuple[object, bool]:
    """（这个服务存着的配置，带着真的 Key；它是不是使用中的那个）。没有这个服务抛 ``KeyError``。给「测试连接」用。"""
    group(config, gid)
    settings = config.chat_settings()
    found = settings.providers[gid[len(PREFIX):]]
    found.api_key = config.resolve_api_key(found)
    return found, settings.active_provider == found.provider_id


def _filled(value: str) -> str:
    return "" if value.strip() else "empty_text"


def _web_address(value: str) -> str:
    text = value.strip()
    try:
        parts = urlsplit(text)
        good = parts.scheme in ("http", "https") and bool(parts.hostname) and not any(ch.isspace() for ch in text)
    except ValueError:
        good = False
    return "" if good else "bad_url"


def _build(service_id: str, raw: dict, active: str) -> st.Group:
    from .chat.anthropic_provider import uses_anthropic
    from .chat.models import ProviderConfig

    stored = ProviderConfig.from_dict(service_id, raw)
    claude = uses_anthropic(stored)

    def normalize(value) -> dict:
        value = value if isinstance(value, dict) else {}
        p = ProviderConfig.from_dict(service_id, value)
        return {"in_use": bool(value.get("in_use", False)), "name": p.name.strip(), "model": p.model.strip(), "effort": p.effort,
                "base_url": p.base_url.strip(), "timeout": int(p.timeout) if p.timeout.is_integer() else p.timeout,
                "temperature": p.temperature, "max_tokens": p.max_tokens, "verify_ssl": p.verify_ssl}

    def is_in_use(config) -> bool:
        return _chat(config).get("active_provider") == service_id

    def use(config, on: bool) -> None:
        # 关不会从页面来（one_way）；只有存盘失败往回退时才会：退回原来在用的那个
        config.set(CONFIG_KEY, {**_chat(config), "active_provider": service_id if on else active})

    S = st.Setting
    return st.Group(group_id(service_id), "chat", CONFIG_KEY, "personal", normalize, (
        S("in_use", "toggle", outside=(is_in_use, use), one_way=True, text="settings.model_service.in_use"),
        S("name", "text", check=_filled, text="settings.ai.provider_name", hint="settings.model_service.name_hint"),
        S("model", "text", check=_filled, text="settings.ai.model", hint="settings.ai.model_identifier_sent_each_request"),
        S("key", "secret", secret=stored.api_key_ref or f"provider/{service_id}", action="check_service",
          text="settings.model_service.key"),
        # 只有 Claude 收思考力度；Claude 又不收 Temperature，最大输出低于 16000 一律按 16000 算——填了没用的不摆出来
        S("effort", "choice", choices=tuple(value for value, _key in EFFORTS), labels=EFFORTS, plain=True, available=lambda: claude,
          text="settings.ai.effort", hint="settings.model_service.effort_hint"),
        S("base_url", "text", check=_web_address, disclosure="advanced", text="settings.ai.api_address",
          hint="settings.model_service.address_hint"),
        S("timeout", "number", bounds=TIMEOUT_RANGE, unit="settings.unit.seconds", disclosure="advanced",
          text="settings.ai.request_timeout", hint="settings.ai.longest_wait_model_service_respond"),
        S("temperature", "number", bounds=TEMPERATURE_RANGE, step=0.1, disclosure="advanced", available=lambda: not claude,
          text="settings.model_service.temperature", hint="settings.ai.higher_values_give_more_random"),
        S("max_tokens", "number", bounds=MAX_TOKENS_RANGE, disclosure="advanced", available=lambda: not claude,
          text="settings.ai.max_output_tokens", hint="settings.ai.caps_length_single_reply"),
        S("verify_ssl", "toggle", disclosure="advanced", text="settings.model_service.verify_ssl"),
    ), title_key=TITLE_KEY, name=stored.name.strip(), within=("providers", service_id), reprobe="win")


# ───────────────────────── 添加和删除（只改内存里的配置，存盘和钥匙串归 panorama.settings_api） ─────────────────────────

class InUse(Exception):
    """使用中的那个不能删：删了就没有服务可聊。总有一个在用，所以最后一个也删不掉。"""


def add_like(config, gid: str, name: str, has_key: Callable[[str], bool]) -> str:
    """照 ``gid`` 那个服务抄一份新的（同一家换个模型最常见），返回新的组 id。Key 不抄，钥匙串条目换成自己的。

    ``has_key(条目名)``：钥匙串里有没有这一条。有的话那个编号跳过——那是以前删服务时留下的 Key，不能让新服务接过去。"""
    group(config, gid)
    services = _services(config)
    number = 1
    while f"api-{number}" in services or has_key(f"provider/api-{number}"):
        number += 1
    service_id = f"api-{number}"
    made = {key: copy.deepcopy(value) for key, value in services[gid[len(PREFIX):]].items() if key != "api_key"}
    made.update(name=name, api_key_ref=f"provider/{service_id}")
    config.set(CONFIG_KEY, {**_chat(config), "providers": {**services, service_id: made}})
    return group_id(service_id)


def remove(config, gid: str) -> str:
    """从配置里拿掉这个服务。返回它在钥匙串里的条目名；别的服务也指着同一条时是空串，那条要留着。"""
    group(config, gid)
    services, service_id = dict(_services(config)), gid[len(PREFIX):]
    if service_id == _chat(config).get("active_provider"):
        raise InUse(gid)
    entry = _key_entry(service_id, services.pop(service_id))
    config.set(CONFIG_KEY, {**_chat(config), "providers": services})
    return "" if any(_key_entry(other, raw) == entry for other, raw in services.items()) else entry


def _key_entry(service_id: str, raw) -> str:
    return str((raw.get("api_key_ref") if isinstance(raw, dict) else "") or f"provider/{service_id}")
