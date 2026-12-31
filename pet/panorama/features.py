# -*- coding: utf-8 -*-
"""大肥鱼自己的 AI 功能表：配置全景上「大肥鱼」那一框里的每一块都来自这里的一行。

加一项功能 = 在 ``FEATURES`` 里加一行（外加 ``panorama.feature.<id>`` 两条文字），页面和走线不用动。

``route`` 决定这项功能的主路画到哪：
- ``personal``：走 HTTP 模型服务（使用中的那个服务 + 个人 key）；
- ``work``：过桥到 WSL，由公司账号的 ``claude -p`` 跑；
- ``link``：不调模型——Claude Code 的 hooks，和吃联动事件的会话小鱼 / 最近的对话。

``settings`` 把配置字典读成统一的五项（开关 / 模型 / effort / 时间 / 自定义提示词字数），读法一律走各功能
自己的 ``normalize``，所以图上显示的就是功能实际生效的值，而不是 config.json 里碰巧写了什么。
"""
from __future__ import annotations

import sys
from dataclasses import dataclass
from typing import Callable

from .. import capture_organize as co
from .. import chat_background
from .. import chat_persona
from .. import desktop_layout as dlay
from .. import island_settings
from .. import memory_distill as md
from .. import notification_center as nc
from .. import personal_vault as pv
from .. import slack_watch
from .. import tts_settings
from .. import vault_sync
from .. import voice_chime
from .. import work_briefing as wb
from .. import work_notes
from .. import work_tickets
from ..i18n import t

ROUTES = ("personal", "work", "link")


def _settings(enabled, model="", effort="", when="", every_minutes=0, prompt_chars=0) -> dict:
    return {"enabled": bool(enabled), "model": str(model or ""), "effort": str(effort or ""), "when": str(when or ""),
            "every_minutes": int(every_minutes or 0), "prompt_chars": int(prompt_chars)}


def _chars(section: dict, *keys: str) -> int:
    return sum(len(str(section.get(key) or "")) for key in keys)


def _section(cfg: dict, key: str) -> dict:
    value = cfg.get(key)
    return value if isinstance(value, dict) else {}


def _chat(cfg):
    chat = _section(cfg, "chat")
    persona = chat_persona.normalize(chat)
    return {**_settings(chat.get("enabled", True) is not False, prompt_chars=_chars(persona, "default_system_prompt")),
            "uses": {"vault": persona["knowledge_base_enabled"], "github": persona["github_connector"]}}


def _chat_look(_cfg):
    """一直算开着：对话窗口总有个样子。系统通知开没开另写一行（``_chat_look_facts``），不能因为它关着就整张灰掉。"""
    return _settings(True)


def _chat_look_facts(cfg) -> list:
    s = chat_background.normalize_settings(cfg)
    return [("fact.chat_background_" + chat_background.kind(s[chat_background.BACKGROUND]), {}),
            ("fact.chat_notify_" + ("on" if s[chat_background.NOTIFY] else "off"), {})]


def _distill(side):
    def read(cfg):
        s = md.side_settings(md.normalize(cfg.get(md.CONFIG_KEY)), side)
        when = s["daily_at"] if side == md.SIDE_PERSONAL else t("distill.weekly.when", day=t(f"distill.weekday.{s['weekday']}"),
                                                                 time=s["daily_at"])
        return _settings(s["enabled"], s["model"], s["effort"], when, prompt_chars=_chars(s, "prompt_zh", "prompt_en"))
    return read


def _personal(cfg):
    s = pv.normalize(cfg.get(pv.CONFIG_KEY))
    return _settings(s["enabled"], s["model"], s["effort"], s["time"])


def _capture(cfg):
    s = co.normalize(cfg.get(co.CONFIG_KEY))
    return _settings(s["enabled"], s["model"], s["effort"], prompt_chars=_chars(s, "prompt"))


#: 随手记磁贴详情里的「现在整理」：不先问（只整理收件箱、照私有库里的规矩），结果写在按钮上
ORGANIZE_ACTION = {"name": "organize_captures", "words": "organize", "ask": False, "body": {}}
#: 随手记磁贴详情里的「复习」：开复习页（今天到期的笔记，一次一张卡）
REVIEW_ACTION = {"name": "open_report", "words": "review_open", "ask": False, "body": {"report": "review"}, "icon": "eye"}


#: 桌面布局磁贴详情里的三个动作：保存当前布局（覆盖规则里的「放哪」，先问）、从当前窗口添加（只加不改）、立即恢复（挪窗口）
LAYOUT_ACTIONS = (
    {"name": "save_desktop_layout", "words": "layout_save", "ask": True, "body": {"update": True}},
    {"name": "save_desktop_layout", "words": "layout_add", "ask": False, "body": {"update": False}},
    {"name": "restore_desktop_layout", "words": "layout_restore", "ask": False, "body": {}},
)


def _desktop_layout(cfg):
    s = dlay.normalize(cfg.get(dlay.CONFIG_KEY))
    return _settings(s["restore_on_startup"] and bool(s["rules"]))


def _desktop_layout_facts(cfg) -> list:
    """规则几条、桌面几个，再加规则表里值得提醒的地方（同名工作区、写错的桌面名、按标签页标题认的浏览器）。
    ``(文案键, 参数)`` 的列表，由 sources 翻译——这里不调 ``t()``。"""
    s = dlay.normalize(cfg.get(dlay.CONFIG_KEY))
    out = [("fact.layout_rules", {"rules": len(s["rules"]), "desktops": len(s["desktops"])})]
    out += [(f"fact.layout_warn_{kind}", {"name": name}) for kind, name in dlay.warnings(s)]
    return out


def _vault_sync(cfg):
    s = vault_sync.normalize(cfg.get(vault_sync.CONFIG_KEY))
    return _settings(s["enabled"], every_minutes=s["interval_minutes"])


def _tts(cfg):
    """语音合成来源：一直「开着」（语音通道总要有个来源）；「模型」一栏写实际在用的——MiniMax 的模型名或 edge-tts。"""
    s = tts_settings.normalize(cfg.get(tts_settings.CONFIG_KEY))
    row = _settings(True, s["minimax_model"] if s["provider"] == "minimax" else "edge-tts")
    row["sub"] = row["model"]
    row["tts"] = s                  # 语音那两块来源磁贴要知道选的是谁、哪个平台和音色（改设置后跟着功能这一段一起重读）
    return row


def _reading_paste(cfg):
    """长文转语音：没有开关；磁贴上写上次用的模型。"""
    s = tts_settings.normalize(cfg.get(tts_settings.CONFIG_KEY))
    return {**_settings(True), "sub": s["paste_model"] or s["minimax_model"]}


def _reading(cfg):
    """朗读（收件箱、朗读库）：没有开关，用设置里的模型。"""
    return {**_settings(True), "sub": tts_settings.normalize(cfg.get(tts_settings.CONFIG_KEY))["minimax_model"]}


def _reading_facts(voice_key, folder_key=""):
    """详情里两行：下一次请求带哪个音色（没另选就是设置里的那个）、音频放哪。"""
    def read(cfg):
        s = tts_settings.normalize(cfg.get(tts_settings.CONFIG_KEY))
        return [("fact.speech_voice", {"name": tts_settings.voice_name(s[voice_key] or s["minimax_voice"])}),
                ("fact.speech_folder", {"path": s.get(folder_key) or s["reading_dir"]})]
    return read


def _voice_chime(cfg):
    """语音报时：开没开、多久报一次（「时间」一栏写频率的键，磁贴上不显示——联动这一列只说开没开）。"""
    s = voice_chime.normalize_settings(cfg)
    return _settings(s["voice_chime_enabled"], when=s["voice_chime_schedule"])


def _general(_cfg):
    """语言、窗口与系统：没有总开关，一直算开着。磁贴只是通到这一组设置的门。"""
    return _settings(True)


def _notifications(cfg):
    """通知：读取和弹窗两个开关都开着才真的在干活（``AppShell._sync_notification_center`` 就是这么判的）。"""
    s = nc.normalize(cfg.get(nc.CONFIG_KEY))
    return _settings(s["enabled"] and s["toast"]["enabled"])


def _island(cfg):
    """灵动岛：显不显示。"""
    return _settings(island_settings.normalize(cfg.get(island_settings.CONFIG_KEY))["enabled"])


def _briefing(cfg):
    s = wb.normalize(cfg.get(wb.CONFIG_KEY))
    return _settings(s["enabled"], s["model"], s["effort"], s["time"], prompt_chars=_chars(s, "prompt_zh", "prompt_en", "priority_rules"))


def _slack(cfg):
    s = slack_watch.normalize(cfg.get(slack_watch.CONFIG_KEY))
    return _settings(s["enabled"], s["model"], s["effort"], every_minutes=s["interval_minutes"], prompt_chars=_chars(s, "prompt"))


def _notes(cfg):
    s = work_notes.normalize(cfg.get(work_notes.CONFIG_KEY))
    return _settings(s["enabled"], s["model"], s["effort"], prompt_chars=_chars(s, "prompt_zh", "prompt_en"))


def _tickets(cfg):
    return _settings(work_tickets.normalize(cfg.get(work_tickets.CONFIG_KEY))["enabled"])


def _link(key, default):
    """agent_link 里的一个开关：缺键按默认（2026-11-14 起两条 Claude Code 联动默认开，WSL 那条只在 Windows 上）。"""
    def read(cfg):
        value = _section(cfg, "agent_link").get(key, default)
        return _settings(value is not False if default else value is True)
    return read


def _always(_cfg) -> bool:
    return True


def _distill_flag(key):
    return lambda cfg: bool(md.normalize(cfg.get(md.CONFIG_KEY)).get(key))


def _chat_uses_github(cfg) -> bool:
    chat = _section(cfg, "chat")
    return bool(chat.get("github_connector"))


@dataclass(frozen=True)
class Feature:
    id: str
    route: str
    icon: str
    config_key: str                       # 详情里显示的「config.json → 这个键」
    settings: Callable[[dict], dict]
    writes: tuple = ()                    # (目标节点 id, 连线种类, 生效条件 cfg→bool)
    note: str = ""                        # 额外一行说明：``panorama.note.<note>``
    follows_provider: bool = False        # 没有自己的模型，跟随使用中的模型服务
    settings_group: str = ""              # 设置表里的哪一组；空 = 按 config_key 找（一个键分了几组的才要写）
    jobs: tuple = ()                      # 它在运行记录里的任务名：有了才有磁贴上的历史条和「上次运行」
    late: str = ""                        # 该跑没跑怎么算（LATE_RULES）；空 = 不判断（Slack 关注只在人在的时候跑）
    report: str = ""                      # 它在浏览器里那张页（PanoramaService 登记的报告名）：有了磁贴正面就有「查看」；
                                          # activity = 时间轴，在右栏里看
    more: tuple = ()                      # 详情里「查看」后面的动作按钮（页面上的动作 dict，见 repair.js）；没有页的功能也可以有
    inside: str = ""                      # 收在哪块磁贴里（点开才展开）：``settings`` = 「大肥鱼设置」，别的是功能 id（「语音」）。图上没有线的才行
    flow: str = ""                        # 详情里「工作流程」那一段的文案键（和设置表单上的 ``Group.help`` 用同一条，免得两处说法不一样）
    facts: Callable[[dict], list] | None = None     # 详情里多几行：cfg → [(文案键, 参数)]，键在 panorama.* 下


#: ``Feature.late``：``interval`` = 超过两个周期没跑（周期是那项功能的「每 N 分钟」）；``daily`` = 每天一次的，超过四天没跑
#: （工作日才跑的简报，周五到周一隔三天是正常的）
LATE_RULES = ("interval", "daily")


FEATURES: tuple[Feature, ...] = (
    # agent_link 一个配置键分四组（settings_table）：两块联动磁贴各开自己那组，会话小鱼和最近的对话各自一块磁贴
    Feature("link_win", "link", "link", "agent_link.claude", _link("claude", True), settings_group="link_win",
            writes=(("set_win", "config", _always),), note="link_win"),
    Feature("general", "link", "gear", "ui_language / on_top / tray_icon …", _general, settings_group="general", note="general",
            inside="settings"),
    Feature("session_fish", "link", "fish", "agent_link.session_*", _link("session_pets", True), settings_group="session_fish",
            note="session_fish", inside="settings"),
    Feature("session_history", "link", "stack", "agent_link.session_history*", _link("session_history", True),
            settings_group="session_history", note="session_history", inside="settings"),
    # 会话提示音：开始干活 / 等批准 / 停下来 / 出错各一声。不调模型，吃的是联动事件，所以和会话小鱼一样走 link 这条路
    Feature("link_sounds", "link", "bell", "agent_link.sound_*", _link("sound_enabled", False), settings_group="link_sounds",
            note="link_sounds", inside="settings"),
    # 人设与我。能不能查知识库 / GitHub 那两行由
    # sources 写：开着但用不了（没有克隆、没存 Token）要看探针读来的事实
    Feature("chat", "personal", "chat", "chat", _chat, follows_provider=True, note="chat",
            writes=(("gh_personal", "github", _chat_uses_github),)),
    # 交流方式（2026-12-23 从设置窗口搬来）：对话窗口长什么样、要不要弹系统通知。收在「聊天」里，自己没有线
    Feature("chat_look", "link", "window", "modern_chat_* / system_notifications_enabled", _chat_look, settings_group="chat_look",
            note="chat_look", facts=_chat_look_facts, inside="chat"),
    # 会话记忆蒸馏的设置也搬到了配置全景；一个配置键分两组，所以两块磁贴各自写明是哪一组
    Feature("distill_personal", "personal", "funnel", "memory_distill", _distill(md.SIDE_PERSONAL), settings_group="distill_personal",
            writes=(("md_win", "memory", _always), ("mem_win", "memory", _always),
                    ("vault_personal", "memory", _distill_flag("mirror_to_vault")))),
    Feature("assistant", "personal", "user", "personal", _personal, note="assistant",
            writes=(("vault_personal", "memory", _always),), jobs=("personal_briefing",), late="daily",
            report="personal_briefing"),
    # 随手记的整理（ADR 0021）：个人 key 把知识库的收件箱整理成笔记。「查看」开个人简报页——随手记的输入框在那一页顶上
    Feature("capture", "personal", "book", co.CONFIG_KEY, _capture, note="capture",
            writes=(("vault_personal", "memory", _always),), jobs=(co.JOB,), report="personal_briefing", more=(ORGANIZE_ACTION, REVIEW_ACTION)),
    # 知识库定时同步：不调模型，肥鱼自己的 git 把个人知识库的克隆和远端对齐。磁贴上的节奏、上次 / 下次、运行历史条
    # 由 sources.vault_schedule 补上（它们来自运行记录，不是配置）。
    Feature("vault_sync", "link", "repo", "vault_sync", _vault_sync, note="vault_sync",
            writes=(("vault_personal", "github", _always),), jobs=(vault_sync.JOB, vault_sync.CHECK_JOB), late="interval",
            report="activity"),
    # 桌面布局：不调模型，肥鱼自己把窗口放回各自的虚拟桌面。「开」= 启动后恢复开着、而且有规则。磁贴上的历史条是每次恢复
    Feature("desktop_layout", "link", "window", dlay.CONFIG_KEY, _desktop_layout, note="desktop_layout", jobs=(dlay.JOB,),
            more=LAYOUT_ACTIONS, facts=_desktop_layout_facts),
    # 语音合成来源：整条语音通道用哪个服务出声（edge-tts / MiniMax）。不调大模型，所以走 link 这条路。
    # 点开是两张卡片（长材料朗读，ADR 0025），各开各的页；每次合成在运行记录里是一行 reading，历史画在这一块上，合着也看得见
    Feature("tts", "link", "bell", tts_settings.CONFIG_KEY, _tts, note="tts", settings_group="tts", jobs=("reading",)),
    Feature("reading_paste", "link", "note", "tts.paste_*", _reading_paste, note="reading_paste", report="reading_paste",
            facts=_reading_facts("paste_voice", "paste_dir"), inside="tts"),
    Feature("reading", "link", "book", "tts.reading_*", _reading, note="reading", settings_group="reading", report="reading",
            facts=_reading_facts("inbox_voice"), inside="tts"),
    # 语音报时（2026-12-20 从设置窗口「语音」搬来）：平铺的顶层键，没有「那一个配置键」，所以写明是哪一组；
    # 详情里「config.json →」后面写的是这一组键的前缀。出声走上面那块语音磁贴选的来源。
    Feature("voice_chime", "link", "clock", "voice_chime_*", _voice_chime, settings_group="voice_chime", note="voice_chime",
            inside="settings"),
    # 通知（2026-12-22 从设置窗口搬来）：读 Windows 通知中心，肥鱼自己弹卡片。不调模型，也不写到哪去，所以没有线
    Feature("notifications", "link", "bell", nc.CONFIG_KEY, _notifications, settings_group="notifications", note="notifications",
            inside="settings"),
    # 灵动岛（2026-12-22 从设置窗口「桌面组件」搬来）：桌面上那个胶囊，读的都是别处已有的状态，所以没有线
    Feature("island", "link", "island", island_settings.CONFIG_KEY, _island, settings_group="island", note="island", inside="settings"),
    Feature("link_wsl", "link", "link", "agent_link.claude_wsl", _link("claude_wsl", sys.platform == "win32"),
            settings_group="link_wsl", writes=(("set_wsl", "config", _always),), note="link_wsl"),
    # 设置已经搬到配置全景（settings_table 里登记了这个键）：磁贴上是「设置」按钮，不再指向设置窗口的哪一页
    Feature("briefing", "work", "news", "work_briefing", _briefing, jobs=("work_briefing",), late="daily", report="work_briefing"),
    Feature("slack", "work", "hash", "slack_watch", _slack, jobs=("slack_watch",), report="slack_watch", flow="slack.notes.flow"),
    Feature("notes", "work", "note", "work_notes", _notes,
            writes=(("vault_work", "memory", _always),), report="work_notes"),
    # 工单页：不调模型、不经 Claude Code——WSL 里的一小段脚本直接问 Jira。所以是 link 那一类（没有通到模型的线），说明写在 note 里
    Feature("tickets", "link", "stack", work_tickets.CONFIG_KEY, _tickets, note="tickets", report="work_tickets",
            flow="settings.work_tickets.flow"),
    Feature("distill_work", "work", "funnel", "memory_distill.work_*", _distill(md.SIDE_WORK), settings_group="distill_work",
            writes=(("md_wsl", "memory", _always), ("mem_wsl", "memory", _always),
                    ("vault_work", "memory", _distill_flag("work_mirror_to_vault")))),
)


def read_all(cfg: dict) -> dict:
    """``{功能 id: 五项设置 + writes（这次生效的 [目标, 连线种类]）}``——来源只吃这个，不直接碰配置。"""
    out = {}
    for feature in FEATURES:
        row = feature.settings(cfg)
        row["writes"] = [[target, line] for target, line, active in feature.writes if active(cfg)]
        row["facts"] = [[key, dict(values)] for key, values in feature.facts(cfg)] if feature.facts else []
        out[feature.id] = row
    return out
