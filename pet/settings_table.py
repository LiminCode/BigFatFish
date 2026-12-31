# -*- coding: utf-8 -*-
"""设置表：每一项能在配置全景页面上改的设置声明一次（决定见 docs/adr/0014-panorama-becomes-the-console.md）。

**只有声明和几个纯函数，不碰 Qt，不读写任何文件。** 谁用它：

- 本机服务按它回答「这一组有哪些设置、各用什么控件、现在是什么值」，页面照着画通用控件——页面里没有任何一项设置的名字；
- 写入链路按它校验页面提交的改动（``check_changes``：哪一项、什么类型、在不在可选值里、功能自己认不认）；
- 测试拿它当守卫：功能多读了一个设置键却没登记，``tests/test_settings_table.py`` 就红。

**搬一组设置到页面上 = 在 ``GROUPS`` 里加一个 ``Group``。** 读和校验不另写：一律走那个功能自己的 ``normalize``，
所以表里的默认值就是 ``normalize({})`` 的结果，页面上看到的就是功能实际生效的值。

一组设置在配置里有两种存法（``stored`` / ``store`` 替调用方分开处理，别处不用知道是哪一种）：

- **一个顶层键下的字典**（``config_key``）：``work_briefing``、``agent_link``、``tts`` 这些。项的 ``id`` 是字典里的位置；
  这个键下还有不归这一组管的东西时（聊天的人设和模型服务都在 ``chat`` 下，后者还带着 Key）标 ``shared``：``normalize`` 只给出
  自己那几项，写的时候只换改了的那几个键，邻居原样留着；
- **平铺**（``flat=True``，2026-12-20）：每一项就是 config.json 的一个顶层键，``id`` 就是键名（``voice_chime_enabled``）。
  设置窗口里余下的域几乎都是这种。读的时候把这一组的键凑成一个字典交给 ``normalize``；写的时候只动改了的那几个键，
  别的顶层键、同组里没改的键一个字不碰。它的 ``normalize`` 收、给的都是「顶层键 → 值」。

一项设置要声明的东西对应 ``docs/settings-and-menu.md`` 里「准入记录」要求的字段：

- ``id``：组内标识，也是它在那一组配置字典里的位置；点号表示下一层（``sources.jira``）；
- ``control``：页面上用哪种控件（``CONTROLS``）。``lines`` 是字符串列表，页面上一行一个（会话记忆蒸馏的公司目录）；
- ``choices``：下拉的可选值。``choice`` 只能选其中之一，``choice_or_text`` 还可以自己填；
- ``commit``：什么时候算存上。不写就按控件定——开关和下拉一动就存（``immediate``），文本框和列表等用户点保存（``on_finish``）；
- ``disclosure``：``primary`` 直接露出，``advanced`` 收在「高级」里；
- ``depends_on``：同组的一个开关，它关着时这一项变灰；也可以是一个有空串选项的下拉，选着空串时变灰（对话背景选「纯色」）；
- ``builtin``：只给长文本用——留空时功能实际用的那段内置文字（给页面当底稿显示，也是「恢复内置」的目标）。
  它是个函数，参数是这一组当前生效的值：内置提示词会随别的设置变（勾了哪些来源）；
- ``bounds``：只给数字用——``(下限, 上限)``，抄功能自己 ``normalize`` 夹值用的那一对。页面拿它画输入框的范围，
  写入时超出范围报 ``out_of_range``（不然 ``normalize`` 会悄悄夹到边上，用户以为存的是 3，其实是 5）；
- ``unit``：数字后面的单位（文案键），比如「分钟」；
- ``labels``：只给下拉用——``((可选值, 文案键), ...)``，选项上显示的文字。没写的选项照原样显示值；写了的显示「文字 · 值」，
  值是空串时只显示文字（个人助理的「跟 AI 对话一致」就是存空串）；
- ``live_choices``：只给 ``choice`` 用——可选值里要现问这台机器的那一部分（2026-12-22，「弹在哪块屏」：此刻接着的屏幕）。
  是个函数，参数是这一项现在的值，返回 ``((值, 显示文字), ...)``，接在 ``choices`` 后面；文字已经翻译好，不是文案键。
  存着的值不在里面也照样列出来（屏幕拔掉了，下拉不能显示成别的值）；问的时候出错按没有算。默认值必须在 ``choices`` 里；
- ``tidy``：功能的 ``normalize`` 会把这一项的写法理顺（应用名存成小写、去重）时，给出同一个理顺函数：写入校验拿理顺后的值去比，
  「Slack」存成「slack」就不算被改掉。只用在意思没变的改写上；
- ``plain``：只给下拉用——选项上只写文字，不带值（灵动岛的图标：值是一长串路径）；
- ``secret``：只给 ``secret`` 控件用，也必须给——值存在系统钥匙串的哪一条（ADR 0034）。密钥**只进不出**：它不进
  ``values`` / ``defaults`` / ``version`` / ``check_changes``，也不要 ``normalize`` 给出它；描述里只有「有没有、末 4 位」，
  写入走 ``settings_api`` 里单独的一条路（校验见 ``check_secret``），审计只记「改过」；
- ``outside``：这一项不存在这一组的键里（2026-12-22，岛上的名字 = 当前角色的显示名，在 ``character_aliases``）。
  是一对函数 ``(读, 写)``：``读(config) -> 值``、``写(config, 值)``（只 ``config.set``，不落盘）。``stored`` 把它凑进 ``raw``，
  ``store`` 把它摘出来、改了才写，``normalize`` 照样要给出它；校验、版本、审计和别的项一样；
- ``action``：这一项旁边放一个动作按钮（``ACTIONS`` 里的一个名字，页面 ``POST /api/actions/<名字>``，带上组、项和此刻的值）。
  ``preview_sound`` 试听一项音效设置选中的声音，``preview_voice`` 按存着的声音设置念一句，``preview_chime`` 现在报一次时，
  ``pick_island_icon`` / ``pick_chat_background`` 弹系统对话框挑一张图（把值带回来，页面照常存）。还要别的按钮就写进 ``more_actions``。
  动作不是改设置，处理器在 ``pet/panorama/actions.py``；
- ``available``：这一项在这台机器上有没有（2026-12-20，「常规」那一组：全屏时隐藏只有 Windows 有，Dock 图标只有 macOS 有，
  直播捕获兼容在单窗口渲染下没有消费者）。是个不带参数的函数；说没有的项页面上不画（``shown``），硬写报 ``unavailable``。
  整组用不了是另一回事，那是 ``Group.available``——整组都在，只是灰着并写明原因。
- ``step``：只给数字用——一次加减多少（Temperature 是 0.1）。不写时上下限都是整数的只收整数；写了就收小数；
- ``check``：功能的 ``normalize`` 什么都收、但有些值存下去功能就坏了时用（模型名是空的、地址少了 ``https://``）。
  参数是提交的值，返回错误代码（页面上 ``form_err_<代码>``），空串 = 可以；
- ``one_way``：只给开关用——只能打开。开着时页面上是灰的，硬关报 ``one_way``（模型服务的「使用中」：总得有一个在用）。

**有几组要看配置的**（每个模型服务一组）不在 ``GROUPS`` 里，由 ``resolve(config, id)`` 现生成，见 ``pet/model_services.py``。

文字不在这里：标题和说明在字表里，键由 ``title_key`` / ``hint_key`` 给出（默认 ``settings.<组>.<id>`` 和它加 ``_hint``；
从 Qt 设置窗口搬过来的那些直接沿用原来的键，不抄第二份）。
"""
from __future__ import annotations

import copy
import hashlib
import json
import re
import sys
from dataclasses import dataclass, field
from typing import Any, Callable

from . import capture_organize as co
from . import chat_background
from . import chat_persona
from . import claude_hooks
from . import desktop_layout as dlay
from . import general_settings as gs
from . import i18n
from . import island_settings as isl
from . import memory_distill as md
from . import memory_distill_weekly as weekly
from .click_sound import BUILTIN_AGENT_SOUNDS      # 导入时不碰 Qt（QtMultimedia 在它里面是惰性的）
from . import session_card_themes as sct
from . import personal_vault as pv
from . import minimax_tts
from . import notification_center as nc
from . import slack_watch as sw
from . import tts_settings as tts
from . import vault_sync as vs
from . import voice_chime as vc
from . import work_briefing as wb
from . import work_notes as wn
from . import work_tickets as wt
from .voice_chime import VOICE_OPTIONS

ZONES = ("personal", "work")                # 这一组设置管的是哪个账号那一侧的功能
CONTROLS = ("toggle", "choice", "choice_or_text", "number", "text", "long_text", "lines", "records", "secret")
COMMITS = ("immediate", "on_finish", "confirm")
DISCLOSURES = ("primary", "advanced")
ACTIONS = ("preview_sound", "preview_voice", "preview_chime", "pick_island_icon", "open_island_icons", "check_vault",
           "pick_chat_background", "check_service")   # 一项设置旁边能放的动作按钮
_TEXT_CONTROLS = ("text", "long_text")


@dataclass(frozen=True)
class Setting:
    id: str
    control: str
    choices: tuple = ()
    commit: str = ""                        # 空 = 按控件定，见 commit_policy
    disclosure: str = "primary"
    depends_on: str = ""
    builtin: Callable[[dict], str] | None = None
    text: str = ""                          # 标题的文案键；空 = settings.<组>.<id>
    hint: str = ""                          # 说明的文案键；空 = 标题的键加 _hint
    bounds: tuple = ()                      # 数字的 (下限, 上限)；空 = 不限
    unit: str = ""                          # 数字的单位（文案键）
    labels: tuple = ()                      # 下拉选项上显示的文字：((值, 文案键), ...)
    fields: tuple = ()                      # records 的列：((字段 id, 文案键), ...)；值是这些字段组成的字典的列表
    action: str = ""                        # 旁边的动作按钮（ACTIONS 之一）；空 = 没有
    more_actions: tuple = ()                # 再多几个动作按钮，排在 action 后面
    available: Callable[[], bool] | None = None     # 这台机器上有没有这一项；None = 都有
    live_choices: Callable[[Any], tuple] | None = None      # 要现问这台机器的可选值：现在的值 → ((值, 显示文字), ...)
    tidy: Callable[[Any], Any] | None = None        # 功能存之前怎么理顺写法；None = 只去首尾空白
    plain: bool = False                     # 下拉选项上只写文字，不带值
    secret: str = ""                        # 钥匙串里的条目名（secret 控件）；空 = 不是密钥
    outside: tuple | None = None            # 存在这一组的键以外：(读, 写)；None = 就在这一组里
    step: float | None = None               # 数字一次加减多少；None = 整数范围的只收整数
    check: Callable[[Any], str] | None = None       # 存之前再问一句：值 → 错误代码，空串 = 可以
    one_way: bool = False                   # 开关只能打开，不能关

    @property
    def commit_policy(self) -> str:
        return self.commit or ("on_finish" if self.control in (*_TEXT_CONTROLS, "lines", "records", "secret") else "immediate")


@dataclass(frozen=True)
class Group:
    id: str
    domain: str                             # 归哪个能力域（和 Qt 设置窗口的域同名）
    config_key: str                         # 这一组存在 config.json 的哪个顶层键下；平铺的组（flat）是空串
    zone: str
    normalize: Callable[[Any], dict]        # 那个功能自己的归一化：读、默认值、校验都靠它
    settings: tuple[Setting, ...]
    title_key: str = ""                     # 这一组叫什么
    available: Callable[[], bool] | None = None     # 这台机器上用不用得了；None = 总能用
    unavailable_text: str = ""              # 用不了时的说明（文案键）
    not_editable: dict = field(default_factory=dict)    # normalize 给出、但有意不放到页面上改的键 → 为什么
    help: str = ""                          # 「这个功能怎么运作」（文案键）：表单上默认收着的一段，只认 <b> 和 <br>
    reprobe: str = ""                       # 改了之后重探图上哪一侧（win / wsl）：磁贴上写的是探针读来的东西时才要
    shared: bool = False                    # config_key 下还有不归这一组管的键：只动自己改了的那几个，见模块说明
    flat: bool = False                      # 平铺：每一项是 config.json 的一个顶层键（id = 键名），见模块说明
    within: tuple = ()                      # 存在 config_key 下更深的哪一层（("providers", "api-2")）；只动自己改了的那几个键
    name: str = ""                          # 同一种组有好几个时，标题后面写明是哪一个（模型服务的名称，不翻译）


def title_key(group: Group, setting: Setting) -> str:
    return setting.text or f"settings.{group.id}.{setting.id}"


def hint_key(group: Group, setting: Setting) -> str:
    return setting.hint or title_key(group, setting) + "_hint"


# ───────────────────────── 在嵌套字典里按点号取放 ─────────────────────────

def flatten(value: dict, prefix: str = "") -> dict:
    """``{"a": 1, "b": {"c": 2}}`` → ``{"a": 1, "b.c": 2}``。只展开字典，列表当作一个值。"""
    out: dict = {}
    for key, item in value.items():
        path = f"{prefix}{key}"
        if isinstance(item, dict):
            out.update(flatten(item, path + "."))
        else:
            out[path] = item
    return out


def get_path(value: dict, path: str, default: Any = None) -> Any:
    current: Any = value
    for part in path.split("."):
        if not isinstance(current, dict) or part not in current:
            return default
        current = current[part]
    return current


def set_path(value: dict, path: str, item: Any) -> dict:
    """返回一份改过的副本；原来那份不动。"""
    out = copy.deepcopy(value) if isinstance(value, dict) else {}
    current = out
    parts = path.split(".")
    for part in parts[:-1]:
        if not isinstance(current.get(part), dict):
            current[part] = {}
        current = current[part]
    current[parts[-1]] = item
    return out


# ───────────────────────── 这一组在配置里存着的东西 ─────────────────────────

def stored(group: Group, config) -> Any:
    """这一组在配置里存着的原样（``config`` 只要有 ``get``），交给 ``values`` / ``version`` / ``check_changes`` 的那个 ``raw``。
    平铺的组：把它自己的顶层键凑成一个字典（键的名单 = 它的 ``normalize`` 给出的那些），别的顶层键不进来。"""
    if not group.flat:
        raw, outside = config.get(group.config_key), [s for s in group.settings if s.outside]
        for part in group.within:
            raw = raw.get(part) if isinstance(raw, dict) else None
        if not outside:
            return raw
        return {**(raw if isinstance(raw, dict) else {}), **{s.id: s.outside[0](config) for s in outside}}
    return {key: config.get(key) for key in group.normalize({})}


def store(group: Group, config, raw: dict, keys=None) -> None:
    """把 ``check_changes`` 给出的整组新值放进配置（``config.set``，不落盘）。``keys`` 是这次真的变了的项。
    字典存法的组整块换掉那一个键（``outside`` 的项摘出来，改了的才各自去写）；平铺的组只动 ``keys`` 里的顶层键（不给 = 这一组全部），没改的原样留着。"""
    if group.shared:
        current = config.get(group.config_key)
        kept = dict(current) if isinstance(current, dict) else {}
        for key in (group.normalize({}) if keys is None else keys):
            if key in raw:
                kept[key] = raw[key]
            else:                           # 退回去时：改之前就没有这个键
                kept.pop(key, None)
        config.set(group.config_key, kept)
        return
    if group.within:
        whole, outside = copy.deepcopy(config.get(group.config_key)), {s.id: s.outside for s in group.settings if s.outside}
        slot = whole
        for part in group.within:
            slot = slot[part]
        changed = list(group.normalize({}) if keys is None else keys)
        for key in changed:
            if key in outside:
                continue
            if key in raw:
                slot[key] = raw[key]
            else:                           # 退回去时：改之前就没有这个键
                slot.pop(key, None)
        config.set(group.config_key, whole)
        for key in changed:
            if key in outside and key in raw:
                outside[key][1](config, raw[key])
        return
    if not group.flat:
        outside = [s for s in group.settings if s.outside]
        config.set(group.config_key, {k: v for k, v in raw.items() if k not in {s.id for s in outside}} if outside else raw)
        for setting in outside:
            if setting.id in raw and (keys is None or setting.id in keys):
                setting.outside[1](config, raw[setting.id])
        return
    for key in (group.normalize({}) if keys is None else keys):
        if key in raw:
            config.set(key, raw[key])


# ───────────────────────── 读一组设置 ─────────────────────────

def values(group: Group, raw: Any) -> dict:
    """这一组每一项现在生效的值（按表里声明的顺序；密钥不在里面）。``raw`` 是配置里那个键下存着的东西，可以是任何样子。"""
    effective = group.normalize(raw)
    return {setting.id: get_path(effective, setting.id) for setting in group.settings if not setting.secret}


def defaults(group: Group) -> dict:
    """什么都没配时的值：就是功能对空配置给出的结果。"""
    return values(group, {})


def version(group: Group, raw: Any) -> str:
    """这一组当前值的指纹。页面读的时候带上它，写的时候交回来：对不上就是页面看到的值已经旧了。

    按**生效值**算，不按配置文件里的原样：配置里多一个没用的键、或者少写一个等于默认的键，版本不变。
    ``not_editable`` 的键不算（2026-12-22）：页面上看不到它们，写入又是合进盘上最新的那一份，它们变了盖不掉谁——
    灵动岛拖一下位置就变，不能因此丢掉用户刚点的那一下。
    """
    effective = {key: value for key, value in group.normalize(raw).items() if key not in group.not_editable}
    canonical = json.dumps(effective, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


def is_available(group: Group) -> bool:
    """这一组在这台机器上用不用得了。条件自己出错按用不了算，不往外抛。"""
    if group.available is None:
        return True
    try:
        return bool(group.available())
    except Exception:  # noqa: BLE001 - 探测条件失败不该让读设置的接口报错
        return False


def usable(setting: Setting) -> bool:
    """这一项在这台机器上有没有。条件自己出错按没有算，不往外抛。"""
    if setting.available is None:
        return True
    try:
        return bool(setting.available())
    except Exception:  # noqa: BLE001 - 探测条件失败不该让读设置的接口报错
        return False


def shown(group: Group) -> tuple[Setting, ...]:
    """这一组在这台机器上有的那些项（页面画的、设置窗口的搜索别名用的）。值和版本仍按整组算，见 ``values`` / ``version``。"""
    return tuple(setting for setting in group.settings if usable(setting))


def live_choices(setting: Setting, current: Any) -> tuple[tuple[str, str], ...]:
    """这一项此刻要接在 ``choices`` 后面的可选值 ``((值, 显示文字), ...)``；没声明的是空的。``current`` 是现在存着的值，
    它不在任何一边时单列在最后（文字空着，页面照原样显示值）。函数自己出错按一个都没有算，不往外抛。"""
    if setting.live_choices is None:
        return ()
    try:
        found = tuple((value, text) for value, text in setting.live_choices(current) if value not in setting.choices)
    except Exception:  # noqa: BLE001 - 探测失败不该让读设置的接口报错
        found = ()
    known = (*setting.choices, *(value for value, _text in found))
    return found if current in known else (*found, (current, ""))


# ───────────────────────── 校验一次改动 ─────────────────────────

def check_secret(value: Any) -> str:
    """页面交上来的密钥收不收；不收返回错误代码。它会拼进 HTTP 头，所以去掉首尾空白之后只认看得见的 ASCII 字符。"""
    if not isinstance(value, str):
        return "type"
    return "" if re.fullmatch(r"[!-~]+", value.strip()) else "bad_secret"


def _type_error(setting: Setting, value: Any, current: Any = None) -> str:
    """这个值装不装得进这种控件；装不进返回错误代码。``current`` 是现在存着的值（``live_choices`` 要它）。"""
    if setting.control == "toggle":
        return "" if isinstance(value, bool) else "type"
    if setting.control == "number":
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            return "type"
        return "out_of_range" if setting.bounds and not setting.bounds[0] <= value <= setting.bounds[1] else ""
    if setting.control == "choice":
        if value in setting.choices or any(value == live for live, _text in live_choices(setting, current)):
            return ""
        return "not_a_choice"
    if setting.control == "lines":
        return "" if isinstance(value, list) and all(isinstance(item, str) for item in value) else "type"
    if setting.control == "records":
        names = [name for name, _key in setting.fields]
        return "" if isinstance(value, list) and all(
            isinstance(item, dict) and all(isinstance(item.get(name, ""), str) for name in names) for item in value) else "type"
    return "" if isinstance(value, str) else "type"


def check_changes(group: Group, raw: Any, changes: Any) -> tuple[dict | None, list[dict]]:
    """页面提交的改动 ``{项: 新值}`` 能不能存。能：返回（整组的新值，``[]``）；不能：返回（``None``，错误清单）。

    错误清单一项一条 ``{"id", "code"}``：``unknown`` 表里没有这一项；``unavailable`` 这台机器上没有这一项；
    ``type`` 类型不对；``not_a_choice`` 不在可选值里；
    ``out_of_range`` 数字超出声明的上下限；``one_way`` 只能打开的开关不能关；``check`` 自己的代码；``rejected`` 功能自己的校验不认。只要有一条错误，整次改动都不存。

    **``rejected`` 是这里最要紧的一条。** 功能的 ``normalize`` 遇到不合法的值不报错，而是悄悄换成默认值（时间写错 → 09:00，
    模型名里有空格 → sonnet）。读配置时这样是对的；写的时候不行——用户以为存上了，其实存的是默认值。所以把改动合进去、
    过一遍 ``normalize``，再逐项比：存下去的和提交的不一样，就是被改掉了，拒。文本只容许去掉首尾空白这一种差别，
    外加声明了 ``tidy`` 的项由功能自己理顺的写法。
    连「9」被规范成「09:00」也算不一样：写接口要的是规范的写法，由页面去给。
    """
    if not isinstance(changes, dict) or not changes:
        return None, [{"id": "", "code": "empty"}]
    by_id = {setting.id: setting for setting in group.settings if not setting.secret}      # 密钥不走这条路
    errors: list[dict] = []
    before = group.normalize(raw)
    merged = before
    passed: list[str] = []
    for key, value in changes.items():
        setting = by_id.get(key) if isinstance(key, str) else None
        code = "unknown" if setting is None else _type_error(setting, value, get_path(before, key)) if usable(setting) \
            else "unavailable"
        if not code and setting.one_way and value is False:
            code = "one_way"
        if not code and setting.check is not None:
            code = setting.check(value)
        if code:
            errors.append({"id": str(key), "code": code})
            continue
        merged = set_path(merged, key, value)
        passed.append(key)
    final = group.normalize(merged)
    for key in passed:
        wanted = _as_stored(by_id[key], changes[key])
        if get_path(final, key) != wanted:
            errors.append({"id": key, "code": "rejected"})
    return (None, errors) if errors else (final, [])


def _as_stored(setting: Setting, value: Any) -> Any:
    """提交的值存下去应该是什么样：声明了 ``tidy`` 的按它；文本去掉首尾空白；列表每行去掉首尾空白、空行不要。其余原样。"""
    if setting.tidy is not None:
        return setting.tidy(value)
    if setting.control in _TEXT_CONTROLS:
        return value.strip()
    if setting.control == "lines":
        return [item.strip() for item in value if item.strip()]
    if setting.control == "records":
        # 每个字段去掉首尾空白；全空的行不要。别的差别（大小写、缺字段补默认）都是功能自己的事，被它改了就是 rejected
        rows = [{name: str(item.get(name, "")).strip() for name, _key in setting.fields} for item in value]
        return [row for row in rows if any(row.values())]
    return value


def group(group_id: str) -> Group:
    for item in GROUPS:
        if item.id == group_id:
            return item
    raise KeyError(group_id)


def resolve(config, group_id: str) -> Group:
    """``group`` 加上按配置现生成的那些组（每个模型服务一组）。没有就抛 ``KeyError``。"""
    try:
        return group(group_id)
    except KeyError:
        from . import model_services        # 它要用这个模块里的类型，所以在这里才导入

        return model_services.group(config, group_id)


def group_for_config_key(config_key: str) -> str:
    """配置里这个顶层键下的设置已经搬到页面上了吗：搬了返回那一组的 id，没搬是空串。
    配置全景的功能磁贴靠它决定出「设置」按钮，还是写「去设置窗口哪一页」。平铺的组没有这样一个键，磁贴自己写明是哪一组。"""
    return next((item.id for item in GROUPS if config_key and item.config_key == config_key), "")


# ───────────────────────── 自检 ─────────────────────────

def _fits(control: str, default: Any) -> bool:
    if control == "toggle":
        return isinstance(default, bool)
    if control == "number":
        return isinstance(default, (int, float)) and not isinstance(default, bool)
    if control in ("text", "long_text", "choice_or_text"):
        return isinstance(default, str)
    if control in ("lines", "records"):
        return isinstance(default, list)
    return True


def validate(groups: tuple[Group, ...] | None = None) -> None:
    """表里有不自洽的地方就抛 ``ValueError``（导入时不跑，测试里跑）。"""
    groups = GROUPS if groups is None else groups
    seen_groups = set()
    for item in groups:
        def bad(message: str, item=item) -> ValueError:
            return ValueError(f"settings group {item.id!r}: {message}")

        if item.id in seen_groups:
            raise bad("duplicate group id")
        seen_groups.add(item.id)
        if item.zone not in ZONES or not item.settings:
            raise bad("zone and settings are required")
        if bool(item.config_key) == item.flat:
            raise bad("a group is stored either under one config_key or flat (top-level keys, no config_key), not both or neither")
        if item.flat and any("." in setting.id for setting in item.settings):
            raise bad("a flat group's setting ids are top-level config keys and cannot contain a dot")
        if item.shared and (item.flat or any("." in setting.id or setting.outside for setting in item.settings)):
            raise bad("a shared group replaces whole keys under its config_key: no dots, no outside settings, not flat")
        if item.within and (not item.config_key or item.shared or any("." in setting.id for setting in item.settings)):
            raise bad("a group within a config_key only replaces its own keys there: no dots, not shared, not flat")
        produced = flatten(item.normalize({}))
        by_id: dict[str, Setting] = {}
        for setting in item.settings:
            if setting.id in by_id:
                raise bad(f"{setting.id} is declared twice")
            by_id[setting.id] = setting
            if setting.control not in CONTROLS or setting.disclosure not in DISCLOSURES or setting.commit_policy not in COMMITS:
                raise bad(f"{setting.id}: unknown control, disclosure or commit policy")
            if setting.control in ("choice", "choice_or_text") and not setting.choices:
                raise bad(f"{setting.id}: a choice needs choices")
            if (setting.control == "records") != bool(setting.fields):
                raise bad(f"{setting.id}: records need fields and only records have them")
            if any(name not in ACTIONS for name in (setting.action, *setting.more_actions) if name):
                raise bad(f"{setting.id}: unknown action {(setting.action, *setting.more_actions)!r}")
            if setting.outside and (item.flat or len(setting.outside) != 2):
                raise bad(f"{setting.id}: outside is (read, write) and only for groups stored under one key")
            if (setting.control == "secret") != bool(setting.secret):
                raise bad(f"{setting.id}: a secret control names its keyring entry, and only a secret control does")
            if setting.secret:
                continue                    # 不在配置里：下面几条都是拿 normalize 的结果来比的
            if setting.id not in produced:
                raise bad(f"{setting.id}: the feature's normalize() does not produce this key")
            if not _fits(setting.control, produced[setting.id]):
                raise bad(f"{setting.id}: a {setting.control} cannot hold the default {produced[setting.id]!r}")
            if (setting.bounds or setting.unit or setting.step) and setting.control != "number":
                raise bad(f"{setting.id}: only a number has bounds, a step or a unit")
            if setting.one_way and setting.control != "toggle":
                raise bad(f"{setting.id}: only a toggle is one_way")
            if setting.live_choices is not None and (setting.control != "choice" or produced[setting.id] not in setting.choices):
                raise bad(f"{setting.id}: live_choices belong to a choice whose default is one of its fixed choices")
            if setting.labels and (setting.control not in ("choice", "choice_or_text")
                                   or any(value not in setting.choices for value, _key in setting.labels)):
                raise bad(f"{setting.id}: labels belong to a choice and must name its choices")
            if setting.bounds and (len(setting.bounds) != 2 or not setting.bounds[0] <= produced[setting.id] <= setting.bounds[1]):
                raise bad(f"{setting.id}: bounds must be (low, high) around the default {produced[setting.id]!r}")
        for setting in item.settings:
            above = by_id.get(setting.depends_on)
            if setting.depends_on and (above is None or not (above.control == "toggle" or above.control == "choice" and "" in above.choices)):
                raise bad(f"{setting.id}: depends_on must name a toggle, or a choice with an empty value, in the same group")


# ───────────────────────── 表 ─────────────────────────

_MODEL_CHOICES = ("sonnet", "haiku", "opus")
_FOLLOW_CHAT = "personal.settings.same_as_chat"

#: 会话记忆蒸馏两组共用一个配置键：一组的键在另一组里写明去哪改
_DISTILL_WORK = ("work_distill", "work_weekday", "work_daily_at", "work_window_days", "work_model", "work_effort", "work_mirror_to_vault", "work_prompt_zh",
                 "work_prompt_en")
_DISTILL_PERSONAL = ("enabled", "scan_wsl", "keep_days", "work_roots", "daily_at", "model", "effort", "mirror_to_vault",
                     "prompt_zh", "prompt_en")


def _briefing_prompt(language: str) -> Setting:
    return Setting(f"prompt_{language}", "long_text", disclosure="advanced",
                   builtin=lambda effective: wb.default_prompt_template(language, effective.get("sources")),
                   text=f"settings.work_briefing.prompt_{language}", hint="briefing.settings.prompt_hint")


def _distill_prompt(prefix: str, language: str) -> Setting:
    hint = "distill.settings.work_prompt_hint" if prefix else "distill.settings.prompt_hint"
    side = "distill_work" if prefix else "distill_personal"
    return Setting(f"{prefix}prompt_{language}", "long_text", disclosure="advanced",
                   builtin=lambda _effective: (weekly if prefix else md).default_prompt_template(language),
                   text=f"settings.{side}.prompt_{language}", hint=hint)


def _notes_prompt(language: str) -> Setting:
    return Setting(f"prompt_{language}", "long_text", disclosure="advanced",
                   builtin=lambda _effective: wn.default_prompt_template(language),
                   text=f"settings.work_notes.prompt_{language}", hint="notes.settings.prompt_hint")


#: ``agent_link`` 一个配置键分五组，按配置全景的账号带和磁贴分：本机联动 / WSL 联动（公司带）/ 会话小鱼 / 最近的对话 /
#: 会话提示音（2026-11-21 从设置窗口「互动」搬来）。每组的 ``not_editable`` = 其余四组的键。
_AGENT_LINK_GROUPS = {
    "link_win": ("claude", "antigravity", "gemini_app", "cursor", "opencode", "custom_agents"),
    "link_wsl": ("claude_wsl",),
    "session_fish": ("session_pets", "session_pets_max", "session_fish_keep_days", "crown_models", "session_card_theme",
                     "session_card_text_size"),
    "session_history": ("session_history", "session_history_days", "session_history_max"),
    "link_sounds": ("sound_enabled", "sound_start_enabled", "sound_start_path", "sound_attention_enabled", "sound_attention_path",
                    "sound_done_enabled", "sound_done_path", "sound_error_enabled", "sound_error_path", "sound_volume",
                    "sound_cooldown_seconds", "waiting_callout_enabled", "waiting_next_enabled"),
}

_SOUND_CHOICES = tuple(f"builtin:{sound_id}" for sound_id, _file in BUILTIN_AGENT_SOUNDS)
# 文案键不能带连字符（i18n 的键名规则），所以 agent-start 的文字在 settings.link_sounds.builtin.agent_start
_SOUND_LABELS = tuple((f"builtin:{sound_id}", f"settings.link_sounds.builtin.{sound_id.replace('-', '_')}")
                      for sound_id, _file in BUILTIN_AGENT_SOUNDS)


def _sound_event(event: str, title: str, hint: str) -> tuple[Setting, Setting]:
    """一个时刻的两项：响不响（挂在总开关下）、用哪个声音（挂在这个时刻的开关下，旁边一个「试听」）。"""
    return (Setting(f"sound_{event}_enabled", "toggle", depends_on="sound_enabled", text=title, hint=hint),
            Setting(f"sound_{event}_path", "choice_or_text", choices=_SOUND_CHOICES, labels=_SOUND_LABELS,
                    depends_on=f"sound_{event}_enabled", action="preview_sound",
                    text=f"settings.link_sounds.sound_{event}_path", hint="settings.link_sounds.path_hint"))


#: MiniMax 内置音色在下拉里显示的名字：``Chinese (Mandarin)_Warm_Bestie`` → ``settings.tts.voice.warm_bestie``
_MINIMAX_VOICE_LABELS = tuple(tts.VOICE_KEYS.items())


#: ``tts`` 一个配置键分两组：肥鱼的声音 / 朗读。朗读的两张页上次选的几样由页面自己记，哪一组都不列
_SPEECH_KEYS = ("provider", "edge_voice", "rate", "pitch", "volume", "minimax_voice", "minimax_model", "minimax_region")
_READING_KEYS = ("reading_dir", "reading_cache_mb", "reading_warn_gb")
_READING_REMEMBERED = {key: "朗读的页面上选，记的是上次的" for key in ("paste_dir", "paste_model", "paste_voice", "inbox_voice")}

#: edge-tts 的内置音色在下拉里显示的名字：键和设置窗口原来用的那组一样
_EDGE_VOICE_LABELS = tuple((voice, "settings.voice.option_" + re.sub(r"[^a-z0-9]+", "_", voice.lower()).strip("_"))
                           for voice, _name in VOICE_OPTIONS)


#: 会话小鱼上限的硬顶，抄自 ``config.SESSION_PETS_MAX_CAP``（不能导入 ``pet.config``：它经 speech_bubble_text 带进 Qt，
#: 而本模块要在没有 Qt 的进程里能用）。两边对不上时 ``tests/test_settings_table.py`` 会红。
_SESSION_PETS_MAX_CAP = 40


def _agent_link_normalize(raw: Any) -> dict:
    """``config._clean_agent_link_data``：读、默认值、校验都是它。惰性导入，理由见上。"""
    from .config import _clean_agent_link_data

    return _clean_agent_link_data(raw)


def _agent_link_not_editable(own: str) -> dict:
    out: dict[str, str] = {}
    for group_id, keys in _AGENT_LINK_GROUPS.items():
        if group_id != own:
            out.update({key: f"「{group_id}」那一组里改" for key in keys})
    return out


def _agent_link_group(group_id: str, zone: str, settings: tuple, title_key: str, **extra) -> Group:
    assert tuple(s.id for s in settings) == _AGENT_LINK_GROUPS[group_id]
    return Group(group_id, "automation", "agent_link", zone, _agent_link_normalize, settings, title_key=title_key,
                 not_editable=_agent_link_not_editable(group_id), **extra)


def _on(*platforms: str) -> Callable[[], bool]:
    return lambda: sys.platform in platforms


def _screens(current: Any) -> tuple:
    """此刻接着的屏幕（要 Qt，所以惰性；没有 Qt 的进程里就是一块都没有，见 ``live_choices``）。"""
    from .notification_toast import screen_choices

    return screen_choices(current)


def _island_icons(current: Any) -> tuple:
    """灵动岛图标此刻能选的（要 QImage，所以惰性）。"""
    from . import island_icon

    return island_icon.choices(current)


def _chat_backgrounds(current: Any) -> tuple:
    """对话背景此刻能选的（主题名单要 Qt，所以惰性）。"""
    return chat_background.choices(current)


#: 「整个应用叠成一摞」在三个下拉里说的不是同一句话，其余叠法的文案键就是 settings.notifications.stack_<叠法>
_STACK_LABELS = {(app, "app"): f"settings.notifications.stack_app_{app}" for app in nc.STACK_CHOICES}


def _ticket_site(value: Any) -> str:
    """工单页的 Jira 站点：留空可以（= 还没填）；填了就得是 ``https://主机``，不然存下去是空的、页面取不到数。"""
    return "" if not str(value).strip() or wt.normalize_site(value) else "bad_url"


def _ticket_field(value: Any) -> str:
    """Jira 的字段编号（``customfield_10020``）：字母开头，只有字母、数字、下划线。留空可以。"""
    text = str(value).strip()
    return "" if not text or wt.normalize({"sprint_field": text})["sprint_field"] == text else "rejected"


GROUPS: tuple[Group, ...] = (
    # 工作简报：到点让 WSL 里公司账号的 Claude Code 只读地汇总几个来源。模型名和 effort 会拼进 shell 命令、
    # 提示词会交给带工具的 AI：这一组的每一项写入都要过 work_briefing.normalize 的白名单。
    Group("work_briefing", "briefing", wb.CONFIG_KEY, "work", wb.normalize, (
        Setting("enabled", "toggle", text="briefing.settings.enabled"),
        # 时间和模型在 Qt 窗口里是「下拉 + 自定义」：功能本身收任何 HH:MM、任何合规的模型名，所以这里是可自填的下拉
        Setting("time", "choice_or_text", choices=wb.TIME_CHOICES, text="briefing.settings.time"),
        Setting("weekdays_only", "toggle", text="briefing.settings.weekdays"),
        Setting("model", "choice_or_text", choices=_MODEL_CHOICES, text="briefing.settings.model"),
        Setting("effort", "choice", choices=wb.EFFORT_CHOICES, text="briefing.settings.effort"),
        *(Setting(f"sources.{source}", "toggle", text=f"briefing.settings.source.{source}") for source in wb.SOURCES),
        # 「当前 Sprint」查哪些工单：一行 JQL 片段，只进提示词；写入过 normalize_sprint_scope（取第一行、最多 300 字）
        Setting("sprint_scope", "text", text="briefing.settings.sprint_scope", hint="briefing.settings.sprint_scope_hint"),
        _briefing_prompt("zh"),
        _briefing_prompt("en"),
        Setting("priority_rules", "long_text", text="briefing.settings.priority_rules"),
        # 额外放行的工具：连接器换名 / 多一条时用户自己补一行；写入过 normalize_tools（只认 mcp__ 开头的名字或 * 结尾的前缀）
        Setting("extra_allowed_tools", "lines", disclosure="advanced", text="briefing.settings.extra_tools",
                hint="briefing.settings.extra_tools_hint"),
    ), title_key="briefing.settings.section", help="briefing.settings.flow_tooltip", available=lambda: bool(claude_hooks.wsl_exe()),
        unavailable_text="briefing.settings.no_wsl"),
    # Slack 关注：电脑在用时每隔一阵让 WSL 里公司账号的 Claude Code 经 Slack 连接器只读地看一眼。模型名、effort 同样拼进
    # shell 命令，过 slack_watch.normalize（它借用工作简报的白名单）。两个分钟数由它夹在范围里，范围照抄在这里给页面看。
    Group("slack_watch", "briefing", sw.CONFIG_KEY, "work", sw.normalize, (
        Setting("enabled", "toggle", text="settings.slack.check_automatically_while_i_m", hint="settings.slack.enabled_hint"),
        Setting("interval_minutes", "number", bounds=sw.INTERVAL_RANGE, unit="settings.unit.minutes",
                text="settings.slack.check_interval", hint="settings.slack.interval_hint"),
        Setting("idle_minutes", "number", bounds=sw.IDLE_RANGE, unit="settings.unit.minutes",
                text="settings.slack.away_after", hint="settings.slack.idle_hint"),
        Setting("model", "choice_or_text", choices=_MODEL_CHOICES, text="settings.slack.model"),
        Setting("effort", "choice", choices=wb.EFFORT_CHOICES, text="settings.slack.effort"),
        Setting("prompt", "long_text", disclosure="advanced", builtin=lambda _effective: sw.default_prompt_template(),
                text="settings.slack.prompt"),
    ), title_key="settings.dlg.slack_watch", help="slack.notes.flow", available=lambda: bool(claude_hooks.wsl_exe()),
        unavailable_text="settings.slack.no_wsl_hint"),
    # 工作笔记：每记一条，让 WSL 里公司账号的 Claude Code 只读地读链接、写摘要；笔记存进仓库副本目录。模型名、effort
    # 拼进 shell 命令，过 work_notes.normalize（同样借工作简报的白名单）。目录清空会被它退回默认目录，所以清空算 rejected。
    Group("work_notes", "briefing", wn.CONFIG_KEY, "work", wn.normalize, (
        Setting("enabled", "toggle", text="notes.settings.enabled"),
        Setting("repo_dir", "text", text="notes.settings.repo_dir"),
        Setting("model", "choice_or_text", choices=_MODEL_CHOICES, text="notes.settings.model"),
        Setting("effort", "choice", choices=wb.EFFORT_CHOICES, text="notes.settings.effort"),
        _notes_prompt("zh"),
        _notes_prompt("en"),
    ), title_key="notes.settings.section", help="notes.settings.flow_tooltip", available=lambda: bool(claude_hooks.wsl_exe()),
        unavailable_text="notes.settings.no_wsl"),
    # 工单页：只展示。WSL 里的一小段脚本拿那一侧的凭据去问 Jira，再在工作知识库的克隆里找笔记（ADR 0038）；不调模型。
    # 站点只收 https 的主机；JQL、路径、字段名都只进那段脚本的请求（JSON，从标准输入给），不拼进任何命令行。
    # 清空会退回默认值的几项声明了 tidy：清空 = 用回默认，不算被改掉。
    Group("work_tickets", "briefing", wt.CONFIG_KEY, "work", wt.normalize, (
        Setting("enabled", "toggle"),
        Setting("site", "text", tidy=wt.normalize_site, check=_ticket_site),
        Setting("credential_file", "text", tidy=lambda value: wt.one_line(value, wt.PATH_MAX, wt.DEFAULT_CREDENTIAL_FILE)),
        Setting("credential_section", "text"),
        Setting("jql", "text", tidy=lambda value: wt.one_line(value, wt.JQL_MAX, wt.DEFAULT_JQL)),
        Setting("done_statuses", "lines"),
        Setting("note_folders", "lines"),
        Setting("report_folders", "lines"),
        Setting("refresh_seconds", "number", bounds=wt.REFRESH_RANGE, unit="settings.unit.seconds"),
        Setting("repo_dir", "text", disclosure="advanced", tidy=lambda value: wt.one_line(value, wt.PATH_MAX, wt.DEFAULT_REPO)),
        Setting("sprint_field", "text", disclosure="advanced", check=_ticket_field,
                tidy=lambda value: value.strip() or wt.DEFAULT_SPRINT_FIELD),
        Setting("points_field", "text", disclosure="advanced", check=_ticket_field),
    ), title_key="settings.work_tickets.section", help="settings.work_tickets.flow", available=lambda: bool(claude_hooks.wsl_exe()),
        unavailable_text="tickets.state.no_wsl"),
    # 个人助理：肥鱼自己的 Claude（个人 key）读 AI-Base 克隆写简报。不靠 WSL；没有 Windows 的 git 时简报照样能用，所以总是可用。
    # 模型和 effort 存空串 = 跟 AI 对话一致，下拉上用 labels 写出来。
    Group("personal", "briefing", pv.CONFIG_KEY, "personal", pv.normalize, (
        Setting("enabled", "toggle", text="personal.settings.enabled"),
        Setting("time", "choice_or_text", choices=pv.TIME_CHOICES, text="personal.settings.time"),
        Setting("model", "choice_or_text", choices=("", *pv.MODEL_CHOICES), labels=(("", _FOLLOW_CHAT),),
                text="personal.settings.model"),
        Setting("effort", "choice", choices=("", *pv.EFFORT_LEVELS),
                labels=(("", _FOLLOW_CHAT), *((level, f"personal.settings.effort.{level}") for level in pv.EFFORT_LEVELS)),
                text="personal.settings.effort"),
    ), title_key="personal.settings.section", help="personal.settings.flow_tooltip",
       not_editable={"repo_dir": "在「GitHub 与知识库」那一组改：聊天、随手记、同步、配置备份也用它"}),
    # GitHub 与知识库（2026-12-23）：我的资料在哪、拿什么连 GitHub，喂给上面和下面好几个功能。克隆目录从个人助理那组挪来，
    # 键没变；Token 在系统钥匙串里。要排在个人助理后面：按 personal 这个键找组，找到的得是那一组。
    Group("vault", "briefing", pv.CONFIG_KEY, "personal", pv.normalize, (
        Setting("repo_dir", "text", text="personal.settings.repo_dir"),
        Setting("token", "secret", secret=pv.GITHUB_TOKEN_REF, action="check_vault"),
    ), title_key="settings.vault.section", reprobe="win",
       not_editable={key: "在「个人助理」那一组改" for key in ("enabled", "time", "model", "effort")}),
    # 人设与我（2026-12-23 从设置窗口「AI 与对话」搬来）：它是谁、它知道我什么、聊天时能替我查什么。和模型服务同在 ``chat`` 键下，
    # 所以是 shared。人设清空 = 用内置的那一段。两个开关只管「能不能查」，克隆在哪、Token 是什么在「GitHub 与知识库」那一组。
    Group("chat_persona", "chat", chat_persona.CONFIG_KEY, "personal", chat_persona.normalize, (
        Setting("default_system_prompt", "long_text", builtin=lambda _effective: chat_persona.BUILTIN_PERSONA,
                tidy=chat_persona.clean_persona),
        Setting("about_user", "long_text"),
        Setting("knowledge_base_enabled", "toggle"),
        Setting("github_connector", "toggle"),
    ), title_key="settings.chat_persona.section", help="settings.chat_persona.help", shared=True),
    # 交流方式（2026-12-23 从设置窗口「AI 与对话」搬来）：在哪说、怎么提醒。平铺的四个顶层键。图片由旁边的「选图片…」给值，
    # 页面只能选列出来的那几个（见 pet/image_shelf.py）；没装聊天模块时整组用不了。
    Group("chat_look", "chat", "", "personal", chat_background.normalize_settings, (
        Setting(chat_background.BACKGROUND, "choice", choices=("",), labels=(("", "settings.ai.solid_color"),),
                live_choices=_chat_backgrounds, plain=True, action="pick_chat_background", text="settings.ai.chat_background",
                hint="settings.chat_look.background_hint"),
        Setting("modern_chat_background_opacity", "number", bounds=chat_background.OPACITY_RANGE, unit="settings.unit.percent",
                depends_on=chat_background.BACKGROUND, text="settings.ai.image_opacity", hint="settings.chat_look.image_opacity_hint"),
        Setting("modern_chat_card_opacity", "number", bounds=chat_background.OPACITY_RANGE, unit="settings.unit.percent",
                depends_on=chat_background.BACKGROUND, text="settings.ai.message_card_opacity",
                hint="settings.chat_look.card_opacity_hint"),
        Setting(chat_background.NOTIFY, "toggle", text="settings.ai.system_notifications", hint="settings.chat_look.notify_hint"),
    ), title_key="settings.chat_look.section", flat=True, available=lambda: isl.chat_available(),
          unavailable_text="settings.chat_look.unavailable"),
    # 随手记的整理：个人 key 照知识库里那份规矩把 0-Inbox 整理成 9-Learning/Notes 下的笔记（ADR 0021）。生来就在页面上。
    # 开关只管自动的几种（记下后、启动后、每小时），「现在整理」不看它。仓库在哪见「GitHub 与知识库」那一组的克隆目录。
    Group("capture", "briefing", co.CONFIG_KEY, "personal", co.normalize, (
        Setting("enabled", "toggle"),
        Setting("delay_minutes", "number", bounds=co.DELAY_RANGE, unit="settings.unit.minutes", depends_on="enabled"),
        Setting("max_per_run", "number", bounds=co.BATCH_RANGE),
        Setting("model", "choice_or_text", choices=("", *pv.MODEL_CHOICES), labels=(("", _FOLLOW_CHAT),)),
        Setting("effort", "choice", choices=("", *pv.EFFORT_LEVELS),
                labels=(("", _FOLLOW_CHAT), *((level, f"personal.settings.effort.{level}") for level in pv.EFFORT_LEVELS))),
        Setting("prompt", "long_text", disclosure="advanced", builtin=lambda _effective: co.default_prompt_template()),
        # 复习：每天定点提醒（时刻挂在它的开关下）、一轮几条（复习页也用）、白天随机冒一条
        Setting("review_enabled", "toggle"),
        Setting("review_time", "choice_or_text", choices=co.REVIEW_TIME_CHOICES, depends_on="review_enabled"),
        Setting("review_batch", "number", bounds=co.REVIEW_BATCH_RANGE),
        Setting("review_random", "toggle"),
    ), title_key="settings.capture.section"),
    # 知识库定时同步：每隔一阵、停笔后，把个人知识库的克隆和远端对齐。不调模型、不靠 WSL。默认关：它会替用户提交和推送。
    # 克隆在哪见「GitHub 与知识库」那一组，这里不重复放。两个分钟数由 vault_sync.normalize 夹在范围里。
    Group("vault_sync", "automation", vs.CONFIG_KEY, "personal", vs.normalize, (
        Setting("enabled", "toggle"),
        Setting("mode", "choice", choices=vs.MODES, depends_on="enabled",
                labels=tuple((mode, f"settings.vault_sync.mode.{mode}") for mode in vs.MODES)),
        Setting("interval_minutes", "number", bounds=vs.INTERVAL_RANGE, unit="settings.unit.minutes", depends_on="enabled"),
        Setting("idle_minutes", "number", bounds=vs.IDLE_RANGE, unit="settings.unit.minutes", depends_on="enabled"),
    ), title_key="settings.vault_sync.section"),
    # 桌面布局（2026-11-30，生来就在页面上）：哪个窗口放哪个虚拟桌面，登录后放回去。规则是一张 records 小表，五列全是字符串：
    # 桌面写名字（「*」= 钉在所有桌面）、进程名（必填，没有的行被 normalize 丢掉 → rejected）、标题关键字、VS Code 地址、启动命令。
    # 「保存当前布局」「立即恢复」是磁贴上的动作，不是设置。只在 Windows 上有虚拟桌面。
    Group("desktop_layout", "automation", dlay.CONFIG_KEY, "personal", dlay.normalize, (
        Setting("restore_on_startup", "toggle"),
        Setting("watch_minutes", "number", bounds=dlay.WATCH_RANGE, unit="settings.unit.minutes", depends_on="restore_on_startup"),
        Setting("launch_missing", "toggle", depends_on="restore_on_startup"),
        Setting("desktops", "lines"),
        Setting("rules", "records", fields=tuple((name, f"settings.desktop_layout.rules.{name}") for name in dlay.RULE_FIELDS)),
    ), title_key="settings.desktop_layout.section", available=lambda: sys.platform == "win32",
        unavailable_text="settings.desktop_layout.not_windows"),
    # 语音合成来源（2026-12-13）：整条语音通道（报时、台词朗读、「等你时念一句」）用哪个服务合成。
    # MiniMax 的音色是下拉 + 自填（自己克隆的音色）；密钥不在这张表里——它在系统钥匙串，页面只管选来源。
    # edge-tts 的音色 / 语速 / 音调 / 音量 2026-12-19 从设置窗口「语音」搬来（原 voice_chime_*）；「试听」按存着的设置念一句。
    # 后三项是长材料朗读（ADR 0025）：朗读目录只是一段文字（盘符在不在到用的时候才看），两个数字由 tts.normalize 夹在范围里。
    Group("tts", "voice", tts.CONFIG_KEY, "personal", tts.normalize, (
        Setting("provider", "choice", choices=tts.PROVIDERS,
                labels=tuple((provider, f"settings.tts.provider.{provider}") for provider in tts.PROVIDERS),
                action="preview_voice"),
        Setting("edge_voice", "choice_or_text", choices=tuple(voice for voice, _name in VOICE_OPTIONS),
                labels=_EDGE_VOICE_LABELS),
        Setting("rate", "number", bounds=(-100, 100), unit="settings.unit.percent"),
        Setting("pitch", "number", bounds=(-50, 50), unit="settings.unit.hz"),
        Setting("volume", "number", bounds=(0, 100), unit="settings.unit.percent"),
        Setting("minimax_voice", "choice_or_text", choices=minimax_tts.VOICES, labels=_MINIMAX_VOICE_LABELS),
        Setting("minimax_model", "choice", choices=minimax_tts.MODELS),
        Setting("minimax_region", "choice", choices=minimax_tts.REGIONS, disclosure="advanced",
                labels=tuple((region, f"settings.tts.region.{region}") for region in minimax_tts.REGIONS)),
    ), title_key="settings.tts.section",
          not_editable={**_READING_REMEMBERED, **{key: "朗读那一组（reading）里改" for key in _READING_KEYS}}),
    # 朗读（2026-12-22 从上面那一组分出来，「语音」磁贴里的「朗读」卡片）：同一个配置键，只管朗读目录和两个容量数字
    Group("reading", "voice", tts.CONFIG_KEY, "personal", tts.normalize, (
        Setting("reading_dir", "text", text="settings.tts.reading_dir", hint="settings.tts.reading_dir_hint"),
        Setting("reading_cache_mb", "number", bounds=tts.READING_CACHE_MB_RANGE, unit="settings.unit.mb",
                text="settings.tts.reading_cache_mb", hint="settings.tts.reading_cache_mb_hint"),
        Setting("reading_warn_gb", "number", bounds=tts.READING_WARN_GB_RANGE, unit="settings.unit.gb",
                text="settings.tts.reading_warn_gb", hint="settings.tts.reading_warn_gb_hint"),
    ), title_key="settings.tts.reading_section",
          not_editable={**_READING_REMEMBERED, **{key: "语音那一组（tts）里改" for key in _SPEECH_KEYS}}),
    # 语言、窗口与系统（2026-12-20 从设置窗口「常规」搬来）：平铺的组，7 个顶层键，键名和读它们的地方都没动。
    # 这是第一组带「这台机器上有没有」的：三项只有 Windows 有，一项只有 macOS 有（available）。存了就生效——应用链里
    # overlay 壳重应用窗口能力和托盘图标、主进程换界面语言；页面自己的文字要刷新一次才换。托盘图标填图片的完整路径
    #（页面没有文件选择框）；路径用不了不拒，运行时回到角色头像，和设置窗口原来一样。
    Group("general", "general", "", "personal", gs.normalize_settings, (
        Setting(i18n.CONFIG_KEY, "choice", choices=i18n.LANGUAGES,
                labels=tuple((code, f"settings.general.language_{code}") for code in i18n.LANGUAGES),
                text="settings.language.language", hint="settings.language.hint"),
        Setting("on_top", "toggle", text="settings.dlg.always_top", hint="settings.dlg.keep_fish_above_other_windows"),
        Setting("auto_hide_fullscreen", "toggle", available=_on("win32"), text="settings.dlg.hide_full_screen",
                hint="settings.dlg.hide_fish_automatically_while_full"),
        Setting("cursor_hidden_passthrough", "toggle", available=_on("win32"), text="settings.dlg.click_through_when_cursor_hidden",
                hint="settings.dlg.when_windows_hides_cursor_fish"),
        Setting("show_dock_icon", "toggle", available=_on("darwin"), text="settings.dlg.show_dock_icon",
                hint="settings.dlg.show_fish_app_macos_dock"),
        Setting(gs.TRAY_ICON_KEY, "text", text="settings.tray.tray_icon", hint="settings.tray.hint"),
    ), title_key="settings.general.section", flat=True),
    # 通知（2026-12-22 从设置窗口「通知」搬来，整个域）：读 Windows 通知中心、同一来源怎么叠、肥鱼自己的弹窗。
    # 存了就生效——应用链里重同步通知服务和弹窗（AppShell._sync_notification_center）。弹在哪块屏的选项现问这台机器；
    # 应用名由 clean_apps 理顺（小写、去重、一行里写了逗号的拆开、清空 = 只认 Slack），写入时按同一个函数比。
    Group("notifications", "notifications", nc.CONFIG_KEY, "personal", nc.normalize, (
        Setting("enabled", "toggle", text="settings.notifications.show_notifications", hint="settings.notifications.enabled_hint"),
        Setting("poll_seconds", "number", bounds=nc.POLL_RANGE, unit="settings.unit.seconds",
                text="settings.notifications.read_interval", hint="settings.notifications.poll_hint"),
        Setting("apps", "lines", tidy=nc.clean_apps, text="settings.notifications.which_apps", hint="settings.notifications.apps_hint"),
        *(Setting(f"stack.{app}", "choice", choices=nc.STACK_CHOICES[app],
                  labels=tuple((choice, _STACK_LABELS.get((app, choice)) or f"settings.notifications.stack_{choice}")
                               for choice in nc.STACK_CHOICES[app]),
                  text=f"settings.notifications.stack_{app}") for app in nc.STACK_CHOICES),
        Setting("toast.enabled", "toggle", text="settings.notifications.toast"),
        Setting("toast.corner", "choice", choices=nc.TOAST_CORNERS, depends_on="toast.enabled",
                labels=tuple((corner, f"settings.notifications.corner_{corner}") for corner in nc.TOAST_CORNERS),
                text="settings.notifications.toast_corner"),
        Setting("toast.screen", "choice", choices=(nc.TOAST_SCREEN_PRIMARY, nc.TOAST_SCREEN_CURSOR), depends_on="toast.enabled",
                labels=((nc.TOAST_SCREEN_PRIMARY, "settings.notifications.screen_primary"),
                        (nc.TOAST_SCREEN_CURSOR, "settings.notifications.screen_cursor")),
                live_choices=_screens, text="settings.notifications.toast_screen"),
        Setting("toast.seconds", "number", bounds=nc.TOAST_SECONDS_RANGE, unit="settings.unit.seconds", depends_on="toast.enabled",
                text="settings.notifications.toast_seconds"),
        Setting("toast.max_visible", "number", bounds=nc.TOAST_MAX_RANGE, unit="settings.unit.items", depends_on="toast.enabled",
                text="settings.notifications.toast_max"),
    ), title_key="settings.notifications.section", available=lambda: nc.available(),       # 现查 nc.available，别在导入时绑死
          unavailable_text="settings.notifications.unavailable_hint",
          not_editable={"keep": "设置窗口里也从来没有：弹窗那一摞最多记多少条的内部上限"}),
    # 灵动岛（2026-12-22 从设置窗口「桌面组件」搬来，整个域）。存了就生效——应用链里重同步岛（AppShell._sync_dynamic_island）。
    # 名字存在 character_aliases（outside）；图标由旁边的「选图片…」给值，页面只能选列出来的那几个（见 pet/island_icon.py）。
    # 图标、名称、信息槽、状态灯四样全关时 normalize 会强制留下信息槽，所以关最后一样是信息槽时会报 rejected。
    Group("island", "desktop", isl.CONFIG_KEY, "personal", isl.normalize, (
        Setting("enabled", "toggle", text="settings.dlg.enable_dynamic_island", hint="settings.dlg.show_separate_capsule_window_stays"),
        Setting("show_icon", "toggle", depends_on="enabled", text="settings.dlg.show_icon",
                hint="settings.dlg.show_character_icon_left_capsule"),
        Setting("icon", "choice", choices=("auto",), labels=(("auto", "settings.island_icon.fish_avatar"),), live_choices=_island_icons,
                plain=True, depends_on="show_icon", action="pick_island_icon", more_actions=("open_island_icons",),
                text="settings.dlg.icon", hint="settings.island_icon.hint"),
        Setting("show_name", "toggle", depends_on="enabled", text="settings.dlg.show_name",
                hint="settings.dlg.show_current_character_name"),
        Setting(isl.NAME, "text", outside=(isl.read_name, isl.write_name), depends_on="show_name",
                text="settings.island_name.title", hint="settings.island_name.hint"),
        Setting("show_info", "toggle", depends_on="enabled", text="settings.dlg.show_info_slot",
                hint="settings.dlg.show_current_time_today_claude"),
        Setting("info_mode", "choice", choices=isl.INFO_MODES, depends_on="show_info", text="settings.dlg.info_slot_content",
                labels=(("time", "settings.dlg.current_time"), ("usage_today", "settings.dlg.today_usage")),
                hint="settings.dlg.current_time_today_usage_tokens"),
        Setting("show_status", "toggle", depends_on="enabled", text="settings.dlg.show_status_lights",
                hint="settings.dlg.show_claude_code_session_count"),
        Setting("click_action", "choice", choices=isl.CLICK_ACTIONS, depends_on="enabled",
                labels=(("expand", "settings.dlg.expand_quick_card"), ("toggle_pet", "settings.dlg.show_hide_fish")),
                text="settings.dlg.click_action", hint="settings.dlg.clicking_capsule_either_expands_quick"),
        Setting("style", "choice", choices=isl.STYLES, depends_on="enabled",
                labels=(("dark", "settings.dlg.black"), ("light", "settings.dlg.white"), ("glass", "settings.dlg.glass"),
                        ("metro", "settings.dlg.metro")),
                text="settings.dlg.background_style", hint="settings.dlg.black_white_apple_style_glass"),
        Setting("opacity", "number", bounds=isl.OPACITY_RANGE, depends_on="enabled", text="settings.dlg.background_opacity",
                hint="settings.dlg.lower_more_transparent_0_4"),
        Setting("accent", "choice", choices=isl.ACCENTS, depends_on="enabled",
                labels=(("blue", "settings.dlg.ocean_blue"), ("green", "settings.dlg.grass_green"), ("purple", "settings.dlg.grape_purple"),
                        ("pink", "settings.dlg.sakura_pink"), ("orange", "settings.dlg.sunset_orange")),
                text="settings.dlg.accent_color", hint="settings.dlg.accent_shared_by_icon_ring"),
        Setting("event_effects", "toggle", depends_on="enabled", text="settings.dlg.event_animation",
                hint="settings.dlg.jelly_bounce_when_ai_reply"),
        Setting("edge_dock", "toggle", depends_on="enabled", text="settings.dlg.half_hide_at_edge",
                hint="settings.dlg.drag_any_screen_edge_top"),
        Setting("collision_enabled", "toggle", depends_on="enabled", text="settings.dlg.jelly_wall_collides",
                hint="settings.dlg.island_becomes_static_collider_fish"),
        Setting("hidden_chat", "toggle", depends_on="enabled", available=lambda: isl.chat_available(),
                text="settings.dlg.alert_island_while_hidden", hint="settings.dlg.while_fish_hidden_agent_link"),
    ), title_key="settings.dlg.dynamic_island",
          not_editable={key: "拖岛的时候自己记的位置和停靠边，不是设置" for key in ("x", "y", "dock_edge")}),
    # 语音报时（2026-12-20 从设置窗口「语音」搬来）：到点念一句时间，可带一句台词 / 歌词。**平铺的组**——9 项就是配置里的
    # 9 个顶层键，键名和读它们的服务都没动。总开关旁边的「试听」现在报一次（不看总开关）。内置台词库是带 builtin 的长文本：
    # 留空 = 用代码里的那一份（以后版本加了新句子跟着有），页面上显示出来能改，「恢复内置」一键还原。
    # 自定义时间点只在频率选了「自定义」时用：它依赖的是一个下拉而不是开关，depends_on 表达不了，说明里写着。
    Group("voice_chime", "voice", "", "personal", vc.normalize_settings, (
        Setting("voice_chime_enabled", "toggle", action="preview_chime", text="settings.voice.enable_spoken_time",
                hint="settings.voice.when_time_announced_aloud_schedule"),
        Setting("voice_chime_schedule", "choice", choices=vc.SCHEDULE_KEYS,
                labels=tuple((key, f"settings.voice.schedule_{key}") for key in vc.SCHEDULE_KEYS),
                text="settings.voice.announcement_frequency", hint="settings.voice.hour_every_30_min_every"),
        Setting("voice_chime_custom_times", "text", text="settings.voice.custom_times",
                hint="settings.voice.only_used_custom_times_mode"),
        Setting("voice_chime_show_bubble", "toggle", text="settings.voice.announcement_bubble",
                hint="settings.voice.show_announcement_text_line_lyric"),
        Setting("voice_chime_show_quote", "toggle", text="settings.voice.lines_lyrics",
                hint="settings.voice.add_line_lyric_each_announcement"),
        Setting("voice_chime_builtin_quotes_zh", "long_text", builtin=lambda _effective: vc.builtin_quotes_text("zh"),
                text="settings.voice.builtin_lines_lyrics_chinese", hint="settings.voice.builtin_lines_hint_zh"),
        Setting("voice_chime_custom_quotes_zh", "long_text", text="settings.voice.custom_lines_lyrics_chinese",
                hint="settings.voice.one_per_line_if_filled"),
        Setting("voice_chime_builtin_quotes_en", "long_text", builtin=lambda _effective: vc.builtin_quotes_text("en"),
                text="settings.voice.builtin_lines_lyrics_english", hint="settings.voice.builtin_lines_hint_en"),
        Setting("voice_chime_custom_quotes_en", "long_text", text="settings.voice.custom_lines_lyrics_english",
                hint="settings.voice.one_per_line_same_rules"),
    ), title_key="settings.dlg.spoken_time", flat=True),
    # 会话记忆蒸馏：一个配置键（memory_distill）分两组，和配置全景上的两块磁贴一一对应。
    # 个人侧这组还管抽取（总开关、扫不扫 WSL、保留几天、哪些目录算公司）：抽取在 Windows 这边跑，不靠 WSL。
    # 个人侧的模型存空串 = 跟 AI 对话一致；公司侧的模型名拼进 shell 命令（claude -p --model），过 normalize 的白名单。
    Group("distill_personal", "briefing", md.CONFIG_KEY, "personal", md.normalize, (
        Setting("enabled", "toggle", text="distill.settings.enabled"),
        Setting("scan_wsl", "toggle", text="distill.settings.scan_wsl_label", hint="distill.settings.scan_wsl_hint"),
        Setting("keep_days", "number", bounds=md.KEEP_DAYS_RANGE, unit="settings.unit.days",
                text="distill.settings.keep_days_label", hint="distill.settings.keep_days_hint"),
        Setting("work_roots", "lines", text="distill.settings.work_roots_label", hint="distill.settings.work_roots_hint"),
        Setting("daily_at", "choice_or_text", choices=md.TIME_CHOICES, text="distill.settings.daily_at_label",
                hint="distill.settings.daily_at_hint"),
        Setting("model", "choice_or_text", choices=("", *md.MODEL_CHOICES), labels=(("", "distill.settings.same_as_chat"),),
                text="distill.settings.model_label", hint="distill.settings.model_hint"),
        Setting("effort", "choice", choices=wb.EFFORT_CHOICES, text="distill.settings.effort_label",
                hint="distill.settings.effort_hint"),
        Setting("mirror_to_vault", "toggle", text="distill.settings.mirror_label", hint="distill.settings.mirror_hint"),
        _distill_prompt("", "zh"),
        _distill_prompt("", "en"),
    ), title_key="distill.settings.section_personal", help="distill.settings.flow_tooltip",
        not_editable={key: "公司侧那一组（distill_work）里改" for key in _DISTILL_WORK}),
    Group("distill_work", "briefing", md.CONFIG_KEY, "work", md.normalize, (
        Setting("work_distill", "toggle", text="distill.settings.work_distill_label", hint="distill.settings.work_distill_hint"),
        Setting("work_weekday", "choice", choices=md.WEEKDAYS, labels=tuple((day, f"distill.weekday.{day}") for day in md.WEEKDAYS),
                plain=True, text="distill.settings.work_weekday_label", hint="distill.settings.work_weekday_hint"),
        Setting("work_daily_at", "choice_or_text", choices=md.TIME_CHOICES, text="distill.settings.work_daily_at_label",
                hint="distill.settings.work_daily_at_hint"),
        Setting("work_window_days", "number", bounds=md.WORK_WINDOW_RANGE, unit="settings.unit.days",
                text="distill.settings.work_window_days_label", hint="distill.settings.work_window_days_hint"),
        Setting("work_model", "choice_or_text", choices=md.WORK_MODEL_CHOICES, text="distill.settings.work_model_label",
                hint="distill.settings.work_model_hint"),
        Setting("work_effort", "choice", choices=wb.EFFORT_CHOICES, text="distill.settings.work_effort_label",
                hint="distill.settings.work_effort_hint"),
        Setting("work_mirror_to_vault", "toggle", text="distill.settings.work_mirror_label",
                hint="distill.settings.work_mirror_hint"),
        _distill_prompt("work_", "zh"),
        _distill_prompt("work_", "en"),
    ), title_key="distill.settings.section_work", help="distill.settings.flow_tooltip", available=lambda: bool(claude_hooks.wsl_exe()),
        unavailable_text="distill.settings.work_no_wsl",
        not_editable={key: "个人侧那一组（distill_personal）里改；总开关也在那里，它同时管抽取" for key in _DISTILL_PERSONAL}),
    # Claude Code 联动：开关只是启停监视器，写 ~/.claude/settings.json 的 hooks 另要用户同意（ADR 0006），所以这里没有「装 hooks」
    # 这一项——它是图上的一个动作，不是设置。cursor / opencode 只读监听别的工具的事件文件，用得少，收在「高级」。
    _agent_link_group("link_win", "personal", (
        Setting("claude", "toggle", text="settings.link_win.claude"),
        # Antigravity：只读它的对话库，看板和小鱼都归这一个开关（WSL 里 agy 的对话还要 link_wsl 开着才扫）
        Setting("antigravity", "toggle", text="settings.link_win.antigravity", hint="settings.link_win.antigravity_hint"),
        Setting("gemini_app", "toggle", text="settings.link_win.gemini", hint="settings.link_win.gemini_hint"),
        Setting("cursor", "toggle", disclosure="advanced", text="settings.link_win.cursor"),
        Setting("opencode", "toggle", disclosure="advanced", text="settings.link_win.opencode"),
        # 自定义联动 Agent：{key, name, path} 的列表（records 控件）。写入过 config._clean_custom_agents：key 小写、不和内置键重复、
        # path 非空，不合规的条目会被它丢掉 → check_changes 判 rejected，页面那一行标红。改了就热生效（AgentLinkManager.apply_config）。
        Setting("custom_agents", "records", disclosure="advanced", text="settings.link_win.custom_agents",
                fields=(("key", "settings.link_win.custom_agents.key"), ("name", "settings.link_win.custom_agents.name"),
                        ("path", "settings.link_win.custom_agents.path"))),
    ), "panorama.feature.link_win"),
    _agent_link_group("link_wsl", "work", (
        Setting("claude_wsl", "toggle", text="settings.link_wsl.claude_wsl"),
    ), "panorama.feature.link_wsl", available=lambda: bool(claude_hooks.wsl_exe()), unavailable_text="settings.link_wsl.no_wsl"),
    # 会话小鱼：数字的范围照抄 _clean_agent_link_data 夹值用的那几对；桂冠片段由 session_crown.normalize_tokens 小写去重，
    # 大写会被判 rejected；配色 / 字号的可选值直接取功能自己的表，字号是整数下拉。
    _agent_link_group("session_fish", "personal", (
        Setting("session_pets", "toggle", text="menu.shared.one_fish_per_session", hint="settings.session_fish.session_pets_hint"),
        Setting("session_pets_max", "number", bounds=(1, _SESSION_PETS_MAX_CAP), unit="settings.unit.fish",
                text="menu.shared.session_fish_limit", hint="settings.session_fish.session_pets_max_hint"),
        Setting("session_fish_keep_days", "number", bounds=(1, 30), unit="settings.unit.days",
                text="menu.shared.session_fish_keep_days", hint="settings.session_fish.session_fish_keep_days_hint"),
        Setting("crown_models", "lines", text="menu.shared.laurel_which_model", hint="settings.session_fish.crown_models_hint"),
        Setting("session_card_theme", "choice", choices=tuple(sct.CARD_THEMES),
                labels=tuple((theme_id, f"menu.card_theme.{theme_id}") for theme_id in sct.CARD_THEMES),
                text="menu.shared.detail_card_colors", hint="settings.session_fish.session_card_theme_hint"),
        Setting("session_card_text_size", "choice", choices=sct.TEXT_SIZES,
                labels=tuple((size, f"menu.card_text_size.{sct.text_size_name(size)}") for size in sct.TEXT_SIZES),
                text="menu.shared.detail_card_text_size", hint="settings.session_fish.session_card_text_size_hint"),
    ), "panorama.feature.session_fish"),
    # 会话提示音：四个时刻各一个开关 + 一个声音（内置几个或自填路径，旁边「试听」是页面上的动作 preview_sound，不改设置）。
    # 音量 0~1、冷却 0~30 秒照抄 _clean_agent_link_data 夹值的范围。播放点在 AgentLinkManager._emit_sound，读的是配置的当前值，
    # 所以存了就生效。标题沿用设置窗口原来的文案键；只有「等批准」这个时刻（2026-11-21 新增）和「用哪个声音」几行是新键。
    _agent_link_group("link_sounds", "personal", (
        Setting("sound_enabled", "toggle", text="settings.dlg.agent_sound_effects", hint="settings.dlg.play_sound_when_agent_starts"),
        *_sound_event("start", "settings.dlg.start_sound", "settings.dlg.played_when_agent_starts_working"),
        *_sound_event("attention", "settings.link_sounds.attention_sound", "settings.link_sounds.attention_sound_hint"),
        *_sound_event("done", "settings.dlg.done_sound", "settings.dlg.played_when_agent_finishes_task"),
        *_sound_event("error", "settings.dlg.error_sound", "settings.dlg.played_when_agent_runs_into"),
        Setting("sound_volume", "number", bounds=(0.0, 1.0), depends_on="sound_enabled", text="settings.dlg.sound_volume",
                hint="settings.link_sounds.volume_hint"),
        Setting("sound_cooldown_seconds", "number", bounds=(0.0, 30.0), unit="settings.unit.seconds", disclosure="advanced",
                depends_on="sound_enabled", text="settings.dlg.cooldown", hint="settings.dlg.keeps_sounds_from_firing_too"),
        # 等你时念一句（2026-12-13，pet/waiting_callout.py）：不挂在提示音总开关下——提示音是「响一声」，这个是「说出是哪个对话」，
        # 两个可以各开各的。每次检查读配置的当前值，存了就生效。
        Setting("waiting_callout_enabled", "toggle", text="settings.link_sounds.waiting_callout_enabled",
                hint="settings.link_sounds.waiting_callout_enabled_hint"),
        # 下一个（2026-12-13）：发出指令的那一刻把等得最久的对话推到面前；和上面那项各开各的
        Setting("waiting_next_enabled", "toggle", text="settings.link_sounds.waiting_next_enabled",
                hint="settings.link_sounds.waiting_next_enabled_hint"),
    ), "panorama.feature.link_sounds"),
    # 最近的对话：保留几天、最多几条这两项以前只能手改 config.json，这次一起露出来。
    _agent_link_group("session_history", "personal", (
        Setting("session_history", "toggle", text="menu.shared.remember_recent_chats", hint="settings.session_history.session_history_hint"),
        Setting("session_history_days", "number", bounds=(1, 30), unit="settings.unit.days",
                text="settings.session_history.session_history_days"),
        Setting("session_history_max", "number", bounds=(1, 200), unit="settings.unit.items",
                text="settings.session_history.session_history_max"),
    ), "panorama.feature.session_history"),
)
