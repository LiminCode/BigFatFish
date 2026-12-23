# -*- coding: utf-8 -*-
"""读、改一组设置（配置全景页面经本机服务来调）。

这里是写入链路里**碰配置**的那一段，必须在主进程的界面线程上跑（``PanoramaService`` 负责把请求线程的活儿转过来）。
本身不碰 Qt：拿到的是一个活的 ``Config``（``get`` / ``set`` / ``save`` / ``reload``）和一个审计记录，测试直接喂真的。

一次写入按顺序过这几步，哪一步不过就停在那里、配置一个字不动：

1. 这一组在设置表里吗（``unknown_group`` / 404）；请求长得对吗（``bad_request`` / 400）；
2. **先 ``reload()``**：设置窗口是另一个进程，它可能刚存过别的键，主进程内存里还是旧的。不重读就整份写回去，会把它的改动盖掉；
3. 页面交回来的版本和现在的对得上吗（``stale`` / 409，顺带把现在的值给它）；
4. 这一组在这台机器上用得了吗（``unavailable`` / 409）；
5. 每一项改动过设置表和功能自己的校验吗（``invalid`` / 422，指出是哪几项）——见 ``settings_table.check_changes``；
6. ``set`` + ``save``；存不上就把内存里的值退回去（``save_failed`` / 500）；
7. 记审计。

**密钥走岔路**（``secret`` 控件，ADR 0034）：前四步一样，之后不碰配置，直接存进系统钥匙串，存不进回 ``secret_store`` / 500。
它只进不出：描述里只有「有没有、末 4 位」，审计只记「改过」，错误里不带提交的值。一次请求只许改这一项
（和别的一起交是 ``bad_request``）：钥匙串和配置文件是两处，存了一半说不清楚。
"""
from __future__ import annotations

import copy
from typing import Callable

from .. import model_services
from .. import settings_table as st
from ..i18n import t
from .probes import secret_tail

SecretGet = Callable[[str], str]
SecretSet = Callable[[str, str], bool]
SecretDelete = Callable[[str], bool]


class Busy(Exception):
    """界面线程没空，这次没办成（请求等到了超时，排着的那个调用已经作废，不会之后再补上）。"""


class SettingsError(Exception):
    """写不了 / 读不了。``status`` 和 ``code`` 给页面；``detail`` 是随错误一起回去的东西（哪几项不对、现在的值）。"""

    def __init__(self, status: int, code: str, **detail) -> None:
        super().__init__(code)
        self.status, self.code, self.detail = status, code, detail


def _group(config, group_id: str) -> st.Group:
    try:
        return st.resolve(config, str(group_id))
    except KeyError:
        raise SettingsError(404, "unknown_group") from None


def _text(key: str) -> str:
    """字表里有就给，没有就是空串（``t()`` 找不到键会把键名原样还回来）。"""
    text = t(key) if key else ""
    return "" if text == key else text


def _choices(setting: st.Setting, current) -> tuple[list, list[str]]:
    """（可选值，和它一一对应的显示文字）。空串 = 照原样显示值；一个都没写就是空列表。现问这台机器的那些接在后面。"""
    live = st.live_choices(setting, current)
    choices = [*setting.choices, *(value for value, _label in live)]
    if not setting.labels and not live:
        return choices, []
    named = dict(setting.labels)
    return choices, [*(_text(named.get(value, "")) for value in setting.choices), *(label for _value, label in live)]


def describe(group: st.Group, raw, secret_get: SecretGet | None = None) -> dict:
    """页面画这一组表单要的全部东西：每一项用什么控件、叫什么、现在是什么值、默认是什么，外加这一组的版本。
    密钥只说有没有和末 4 位（``secret``），值永远是空串；没给 ``secret_get`` 就当没有。"""
    effective = group.normalize(raw)
    current, default = st.values(group, raw), st.defaults(group)
    available = st.is_available(group)
    offered = {setting.id: _choices(setting, current.get(setting.id)) for setting in st.shown(group)}
    return {
        "group": group.id, "title": " · ".join(filter(None, (_text(group.title_key), group.name))), "zone": group.zone, "available": available,
        "unavailable": "" if available else _text(group.unavailable_text), "help": _text(group.help),
        "version": st.version(group, raw),
        "settings": [{
            "id": setting.id, "control": setting.control, "title": _text(st.title_key(group, setting)),
            "hint": _text(st.hint_key(group, setting)), "value": current.get(setting.id, ""), "default": default.get(setting.id, ""),
            "secret": secret_tail(secret_get(setting.secret) if secret_get else "") if setting.secret else None,
            "choices": offered[setting.id][0], "commit": setting.commit_policy, "disclosure": setting.disclosure,
            "depends_on": setting.depends_on, "builtin": setting.builtin(effective) if setting.builtin else None,
            "min": setting.bounds[0] if setting.bounds else None, "max": setting.bounds[1] if setting.bounds else None,
            "step": setting.step, "one_way": setting.one_way, "unit": _text(setting.unit),
            "labels": offered[setting.id][1],
            "fields": [{"id": name, "title": _text(key)} for name, key in setting.fields],
            "action": setting.action, "more_actions": list(setting.more_actions), "plain": setting.plain,
        } for setting in st.shown(group)],              # 这台机器上没有的项不画（值和版本仍按整组算）
    }


def read(config, group_id: str, *, secret_get: SecretGet | None = None) -> dict:
    group = _group(config, group_id)
    return describe(group, st.stored(group, config), secret_get)


def write(config, group_id: str, body, *, audit, source: str = "page", secret_get: SecretGet | None = None,
          secret_set: SecretSet | None = None) -> dict:
    """按页面提交的 ``{"base": 版本, "changes": {项: 值}}`` 改这一组。成功返回新的描述，外加 ``changed``（真的变了的那几项）。"""
    group = _group(config, group_id)
    if not isinstance(body, dict) or not isinstance(body.get("base"), str) or not isinstance(body.get("changes"), dict) \
            or not body["changes"]:
        raise SettingsError(400, "bad_request")
    config.reload()                                         # 先吸收盘上别的进程存下的改动
    group = _group(config, group_id)                        # 按配置现生成的组（模型服务）可能刚在别处变了、删了
    raw = st.stored(group, config)
    if body["base"] != st.version(group, raw):
        raise SettingsError(409, "stale", current=describe(group, raw, secret_get))
    if not st.is_available(group):
        raise SettingsError(409, "unavailable")
    secret = next((setting for setting in group.settings if setting.secret and setting.id in body["changes"]), None)
    if secret is not None:
        changed = _write_secret(group, secret, body["changes"], audit, source, secret_get, secret_set)
        return {"changed": changed, **describe(group, raw, secret_get)}
    new_raw, errors = st.check_changes(group, raw, body["changes"])
    if errors:
        raise SettingsError(422, "invalid", errors=errors)
    before, after = st.values(group, raw), st.values(group, new_raw)
    changed = [key for key in body["changes"] if before[key] != after[key]]
    if changed:
        previous = copy.deepcopy(raw)
        st.store(group, config, new_raw, changed)           # 平铺的组只动改了的那几个顶层键
        if not config.save():
            st.store(group, config, previous, changed)      # 没存上：内存里的值退回去，免得运行中的功能用上没落盘的设置
            raise SettingsError(500, "save_failed")
        audit.append([{"group": group.id, "setting": key, "old": before[key], "new": after[key], "source": source} for key in changed])
    group = _group(config, group_id)                        # 改了地址，有哪几项也可能跟着变
    return {"changed": changed, **describe(group, st.stored(group, config), secret_get)}


def add_service(config, group_id: str, *, audit, source: str = "page", secret_get: SecretGet) -> str:
    """照 ``group_id`` 那个模型服务加一个新的，返回新的组 id。和改设置同一套规矩：先重读、存不上就退回、记审计。"""
    config.reload()
    name = t("settings.ai.name_copy", name=_group(config, group_id).name)
    previous = config.get(model_services.CONFIG_KEY)
    new = model_services.add_like(config, group_id, name, lambda entry: bool(secret_get(entry)))
    if not config.save():
        config.set(model_services.CONFIG_KEY, previous)
        raise SettingsError(500, "save_failed")
    audit.append([{"group": new, "setting": "service", "old": None, "new": name, "source": source}])
    return new


def delete_service(config, group_id: str, *, audit, source: str = "page", secret_get: SecretGet, secret_set: SecretSet,
                   secret_delete: SecretDelete) -> None:
    """删一个模型服务，连它自己在钥匙串里的 Key。两处要么都删、要么都不动：先删 Key，删不掉就停；配置存不上就把 Key 放回去。"""
    config.reload()
    name = _group(config, group_id).name
    previous = config.get(model_services.CONFIG_KEY)
    try:
        entry = model_services.remove(config, group_id)
    except model_services.InUse:
        raise SettingsError(409, "in_use") from None
    key = secret_get(entry) if entry else ""
    if key and not secret_delete(entry):
        config.set(model_services.CONFIG_KEY, previous)
        raise SettingsError(500, "secret_store")
    if not config.save():
        config.set(model_services.CONFIG_KEY, previous)
        if key:
            secret_set(entry, key)
        raise SettingsError(500, "save_failed")
    audit.append([{"group": group_id, "setting": "service", "old": name, "new": None, "source": source}])


def _write_secret(group: st.Group, setting: st.Setting, changes: dict, audit, source: str, secret_get: SecretGet | None,
                  secret_set: SecretSet | None) -> list[str]:
    if len(changes) != 1:
        raise SettingsError(400, "bad_request")
    code = st.check_secret(changes[setting.id])
    if code:
        raise SettingsError(422, "invalid", errors=[{"id": setting.id, "code": code}])
    value = changes[setting.id].strip()
    if secret_get is not None and secret_get(setting.secret) == value:
        return []
    if secret_set is None or not secret_set(setting.secret, value):
        raise SettingsError(500, "secret_store")
    audit.append([{"group": group.id, "setting": setting.id, "secret": "changed", "source": source}])
    return [setting.id]
