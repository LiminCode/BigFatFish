# -*- coding: utf-8 -*-
"""配置读取与持久化；兼容旧版平铺 chat_* 字段的迁移。"""

from __future__ import annotations

import copy
import errno
import json
import logging
import os
import re
import shutil
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from . import catalog
from .session_card_themes import DEFAULT_CARD_THEME, DEFAULT_TEXT_SIZE, normalize_text_size, normalize_theme_id
from .speech_bubble_text import SELF_TALK_IMAGE_MAX_EDGE_DEFAULT, clamp_image_max_edge
from . import i18n
from . import config_backup
from .chat_persona import BUILTIN_PERSONA
from .memory_distill import normalize as normalize_memory_distill
from .notification_center import normalize as normalize_notifications
from .personal_vault import normalize as normalize_personal
from .slack_watch import normalize as normalize_slack_watch
from .vault_sync import normalize as normalize_vault_sync
from .tts_settings import LEGACY_KEYS as TTS_LEGACY_KEYS, normalize as normalize_tts
from .capture_organize import normalize as normalize_capture
from .desktop_layout import normalize as normalize_desktop_layout
from .work_tickets import normalize as normalize_work_tickets
from .work_briefing import normalize as normalize_work_briefing
from .work_notes import normalize as normalize_work_notes


DEFAULT_ANIMATION_GAP_SECONDS = 0.0
#: 会话小鱼上限的硬顶（菜单「自定义…」与 normalize 共用；用户 2026-11-02 开着 20 个会话，24 太贴）
SESSION_PETS_MAX_CAP = 40
DEFAULT_SELF_TALK_MIN_INTERVAL = 20.0
DEFAULT_SELF_TALK_MAX_INTERVAL = 60.0
DEFAULT_SELF_TALK_DURATION_SECONDS = 3.2
DEFAULT_SELF_TALK_TEXTS = [
    "\u597d\u5973\u5b69\u2026\u2026",
    "\u597d\u6a21\u578b\u2026\u2026",
    "\u6b27\u9cb8\u9cb8\u2026\u2026",
    "\u4eca\u5929\u4e5f\u8981\u8ba4\u771f\u5de5\u4f5c\u5440\u3002",
    "\u518d\u966a\u4f60\u4e00\u4f1a\u513f\u3002",
]
DEFAULT_SELF_TALK_BUBBLE_STYLE = "classic_top"
# 自言自语出图概率（百分比 0~100）：先决定"这次出图还是出文本"，再在对应池里等权
# 抽一条。默认 30%——图片目录常有几十张图，若与文本等权随机会让图片彻底压过文本
# （实测某配置 24 图 + 5 句 → 出图 82.8%，点击几乎总是弹图）。
DEFAULT_SELF_TALK_IMAGE_CHANCE = 30
DEFAULT_DIALOGUE_PHRASES = {}
DEFAULT_COLLISION_SETTINGS = {
    "collision_enabled": True,
    "collision_restitution": 0.82,
    "collision_friction": 0.08,
    "collision_mass_scale": 1.0,
    "collision_impulse_cap": 9000.0,
    "collision_sound_enabled": True,
    "collision_sound_volume": 0.70,
}
SELF_TALK_BUBBLE_STYLES = {
    "classic_top",
    "paper_left",
    "glass_right",
    "soft_blue_top",
    "breath_bubble",
}
DEFAULT_CONTEXT_MENU_APPEARANCE = {
    "theme": "system",
    "density": "standard",
    "corner_radius": 12,
    "ui_font": "system",
    "ui_font_size": 13,
    "translucent": True,
    "opacity": 0.94,
    "light_background": "#ffffff",
    "light_foreground": "#171717",
    "light_hover": "#eeeeee",
    "dark_background": "#252525",
    "dark_foreground": "#f3f3f3",
    "dark_hover": "#3a3a3a",
}
DEFAULT_MENU_EASTER_EGG = {
    "enabled": True,
    "title": "厉害了我的鲸",
    "hint": "请点击",
    "avatar": "assets/big_blue_fat_fish/ojingjing.jpg",
    "image_dir": "assets/big_blue_fat_fish",
}


# 2026-09-23：右键菜单去掉「鼠标穿透」（该开关的唯一入口收敛到肥鱼设置 + 托盘菜单），
# 用户旧布局里残留的该节点在此一次性剔除——否则菜单编辑器会把它一直回存成「此平台
# 不可用」，旧入口就没有干净去向（docs/settings-and-menu.md 的设置变更门禁「旧 key、旧入口有明确去向」）。
# 同名 action id 若将来重新引入，删掉这里即可。
# 2026-10-11：在线更新整个移除（从源码运行的 fork，查的是上游发布版、装的是上游
# 安装包），「检查更新」「夸克网盘下载」同样在此剔除。
_MENU_LAYOUT_DROPPED_ACTIONS = frozenset({"mouse_through", "check_update", "quark_download"}) | frozenset({
    # 2026-10-13 「音乐」从右键菜单下线（功能本身保留在设置页）
    "music_pause", "music_next", "music_prev", "music_quit", "music_lyric_align",
    "music_open_netease", "music_open_qqmusic",
    # 2026-10-13 「显示本轮消费」（DeepSeek 余额差）从右键菜单和设置页下线
    "agent_cost",
    # 2026-10-14 DeepSeek 的三个入口下线；代码 2026-12-24 删掉（ADR 0035）
    "balance", "harness", "deepseek_web",
    # 2026-11-18 看屏幕整个删掉（ADR 0016）：「看看屏幕」和「主动识屏」子菜单（它在编排里是一个动作）
    "look_screen", "proactive_screen",
    # 2026-11-18 「快捷启动」和「工具与帮助」里唯一的「GitHub 项目页」整个删掉（连设置页和配置键）
    "quick_launch", "github_project",
    # 2026-12-21 节日提醒下线（ADR 0030）
    "festival_now", "festival_toggle",
})


#: 整组下线的子菜单：连壳一起清掉（否则老布局里留一个只剩分隔线的空壳）
_MENU_LAYOUT_DROPPED_SUBMENUS = frozenset({"music", "tools_help"})


def _drop_removed_menu_actions(nodes):
    kept = []
    for node in nodes:
        if not isinstance(node, dict):
            kept.append(node)
            continue
        node_id = str(node.get("id") or "")
        if node.get("type") == "action" and node_id in _MENU_LAYOUT_DROPPED_ACTIONS:
            continue
        if node.get("type") == "submenu" and node_id in _MENU_LAYOUT_DROPPED_SUBMENUS:
            continue
        children = node.get("children")
        if isinstance(children, list):
            node["children"] = _drop_removed_menu_actions(children)
        kept.append(node)
    return kept


def _clean_menu_layout_override(value):
    if not isinstance(value, dict):
        return None
    cleaned = copy.deepcopy(value)
    nodes = cleaned.get("nodes")
    if isinstance(nodes, list):
        cleaned["nodes"] = _drop_removed_menu_actions(nodes)
    return cleaned


def _clean_color(value, default):
    value = str(value or "").strip()
    if len(value) == 7 and value.startswith("#"):
        try:
            int(value[1:], 16)
            return value.lower()
        except ValueError:
            pass
    return default


def _clean_menu_appearance(value):
    value = value if isinstance(value, dict) else {}
    defaults = DEFAULT_CONTEXT_MENU_APPEARANCE
    theme = str(value.get("theme", "system"))
    density = str(value.get("density", "standard"))
    try:
        radius = int(value.get("corner_radius", 12))
    except (TypeError, ValueError):
        radius = 12
    try:
        font_size = int(value.get("ui_font_size", 13))
    except (TypeError, ValueError):
        font_size = 13
    result = {
        "theme": theme if theme in {"system", "light", "dark"} else "system",
        "density": density if density in {"compact", "standard", "spacious"} else "standard",
        "corner_radius": max(6, min(18, radius)),
        "ui_font": str(value.get("ui_font") or "system")[:80],
        "ui_font_size": max(10, min(18, font_size)),
        "translucent": bool(value.get("translucent", True)),
        "opacity": _float_or_default(value.get("opacity"), 0.94, 0.72, 1.0),
    }
    for key in (
        "light_background",
        "light_foreground",
        "light_hover",
        "dark_background",
        "dark_foreground",
        "dark_hover",
    ):
        result[key] = _clean_color(value.get(key), defaults[key])
    return result


def _normalize_fun_asset_path(candidate: str, default: str) -> str:
    """绝对路径若指向应用内置 assets 目录，归一化为相对路径。

    旧版设置对话框会把默认相对路径固化成安装目录绝对路径；portable
    目录一移动/自更新即失效。此处在加载时统一还原为 assets/... 相对值。
    """
    candidate = str(candidate or "").strip()
    if not candidate:
        return default
    path = Path(candidate).expanduser()
    if not path.is_absolute():
        return candidate
    assets_root = Path(__file__).resolve().parents[1] / "assets"
    try:
        rel = path.resolve().relative_to(assets_root.resolve())
        # 统一正斜杠：配置值与 legacy 迁移比较、跨平台一致
        return str(Path("assets") / rel).replace("\\", "/")
    except ValueError:
        return candidate


def _clean_menu_easter_egg(value):
    value = value if isinstance(value, dict) else {}
    defaults = DEFAULT_MENU_EASTER_EGG
    avatar = _normalize_fun_asset_path(str(value.get("avatar") or defaults["avatar"]).strip()[:500], defaults["avatar"])
    image_dir = _normalize_fun_asset_path(str(value.get("image_dir") or defaults["image_dir"]).strip()[:500], defaults["image_dir"])
    return {
        "enabled": bool(value.get("enabled", defaults["enabled"])),
        "title": str(value.get("title") or defaults["title"]).strip()[:40],
        "hint": str(value.get("hint") or defaults["hint"]).strip()[:20],
        "avatar": avatar,
        "image_dir": image_dir,
    }


def _default_agent_link_data() -> dict:
    return {
        # Claude Code 联动默认开（用户 2026-11-14）：配置被崩溃清零重建后联动是关的，正在用的对话全成了
        # 冻结的小鱼。只开监视器（读事件文件 + 运行清单认领），不写 hooks——注入 ~/.claude/settings.json
        # 仍然只在用户从菜单打开、点了同意之后（AgentLinkManager.set_enabled）。存着 false 的照旧是 false。
        "claude": True,
        # WSL 发行版里的 Claude Code（仅 Windows 有意义；与本机那份是两个独立通道）
        "claude_wsl": sys.platform == "win32",
        # Antigravity 的对话：只读它自己的对话库（pet/antigravity_sessions.py），不写它的任何文件；没装就什么都不做
        "antigravity": True,
        # Gemini 桌面客户端的对话：看它显示出来的侧栏（pet/gemini_sessions.py），不碰账号、不联网
        "gemini_app": True,
        "cursor": False,
        "opencode": False,
        # 自定义联动 Agent（协议见 docs/agent-link-protocol.md §4）：只读监听
        # 用户指定的事件文件，不写外部配置、无需授权弹窗，默认空
        "custom_agents": [],
        # 每个在用的 Claude Code 会话单独生一只小鱼（标题 + 状态）
        "session_pets": True,
        # 会话小鱼上限（1~24）：实测每只约 9% 单核 + 3~4MB，超出的会话只体现在汇总状态里
        "session_pets_max": 6,
        # 进程已不在的会话（冻结的小鱼）保留这么多天（1~30）：最近开过的对话一直有鱼，过期自动离场
        "session_fish_keep_days": 3,
        # 会话小鱼头顶的金色桂冠给跑着这些模型的会话（匹配片段，见 pet/session_crown.py）
        "crown_models": ["fable"],
        # 会话小鱼详情卡的配色方案（几个命名好的方案里选，见 pet/session_card_themes.py）
        "session_card_theme": DEFAULT_CARD_THEME,
        # 详情卡文字大小（85 / 100 / 115 / 130，百分比）；不再跟气泡文字大小走
        "session_card_text_size": DEFAULT_TEXT_SIZE,
        # 最近的对话：记下每个会话在哪打开的（只存路径 / 标题，不存内容）；
        # 最多留几天（1~30）、几条（1~200）。见 pet/claude_session_history.py
        "session_history": True,
        "session_history_days": 7,
        "session_history_max": 30,
        # 提示音：四个时刻（开始干活 / 等批准 / 停下来 / 出错）各一个开关和一个声音（``builtin:<id>`` 见 click_sound.BUILTIN_AGENT_SOUNDS，
        # 或音频文件的完整路径）；在配置全景「会话提示音」里改（settings_table 的 link_sounds 组）。
        "sound_enabled": False,
        "sound_start_path": "builtin:agent-start",
        "sound_attention_path": "builtin:agent-attention",
        "sound_done_path": "builtin:agent-done",
        "sound_error_path": "builtin:agent-error",
        "sound_volume": 0.65,
        "sound_cooldown_seconds": 2.0,
        "sound_start_enabled": True,
        "sound_attention_enabled": True,
        "sound_done_enabled": True,
        "sound_error_enabled": True,
        # 等你时念一句（pet/waiting_callout.py）：会话停在「等你回复 / 等你批准」，几秒内用语音通道念一句对话名。
        # 对话名会发给语音合成服务，所以默认关。
        "waiting_callout_enabled": False,
        # 下一个：人刚给一个对话发了指令、而别的对话在等时，冒一个能点的气泡说下一个是谁（那句话备好了就同时念）
        "waiting_next_enabled": False,
    }


def _default_click_sound_pack() -> dict:
    return {"kind": "builtin", "id": "default", "path": ""}


def _clean_click_sound_pack(value: Any) -> dict:
    defaults = _default_click_sound_pack()
    if not isinstance(value, dict):
        return dict(defaults)
    kind = str(value.get("kind") or "builtin").strip().lower()
    if kind not in {"builtin", "file", "folder"}:
        return dict(defaults)
    pack_id = str(value.get("id") or ("default" if kind == "builtin" else "custom")).strip()
    if kind == "builtin" and pack_id not in {"default", "duck"}:
        pack_id = "default"
    path = str(value.get("path") or "").strip()[:500]
    return {
        "kind": kind,
        "id": pack_id,
        "path": path,
    }


# 内置联动 Agent 键：custom_agents 的 key 不得与之重复
_AGENT_LINK_BUILTIN_KEYS = ("claude", "claude_wsl", "antigravity", "gemini_app", "cursor", "opencode")
# 自定义联动 Agent 条目上限（防配置文件被塞爆）
_CUSTOM_AGENT_MAX = 8

# DSH 联动线减法（2026-10）退役的 agent_link 子键：事件汇报概率门
# （report_gates 及旧布尔/百分比前身）、卡住检测、行为模式检测、探索看门狗。
# 读入即丢弃，不再写回。
_AGENT_LINK_REMOVED_KEYS = (
    "waiting_callout_seconds",       # 多久没碰键鼠算走开：2026-12-27 起答完就念，不看人在不在
    "dsh",                           # DSH 联动 2026-12-24 整个删掉（ADR 0035）
    "report_gates",
    "notify_state", "notify_activity", "notify_approval", "notify_done",
    "notify_exec_failed", "report_probability",
    "stuck_detect", "stuck_worried_threshold", "stuck_intervene_threshold",
    "stuck_window_seconds", "stuck_cooldown_seconds", "stuck_reminder_text",
    "pattern_detect", "pattern_w6_control", "pattern_w10_warn",
    "pattern_w10_control", "pattern_macro_w6_explore", "pattern_macro_w6_action",
    "pattern_macro_w10_explore", "pattern_macro_w10_action",
    "pattern_min_steps_between", "pattern_cooldown_seconds",
    "exploration_watchdog_enabled", "exploration_watchdog_warning_threshold",
    "exploration_watchdog_control_threshold", "exploration_watchdog_cooldown_steps",
    "exploration_watchdog_early_grace_minutes", "exploration_watchdog_long_run_minutes",
    "exploration_watchdog_long_think_seconds",
    "session_history_rows",          # 灵动岛「最近的对话」露几行：列表 2026-12-23 没有了
)


def _clean_custom_agents(raw: Any) -> list[dict]:
    """清洗自定义联动 Agent 列表（agent_link.custom_agents）。

    条目 {key, name, path}：key 为小写标识（不得与内置键/其他条目重复），
    name 为显示名（缺省用 key），path 为事件文件路径（支持 ~，允许暂不存在）。
    非法条目直接丢弃，超出上限截断。"""
    if not isinstance(raw, list):
        return []
    result: list[dict] = []
    seen: set[str] = set()
    for item in raw:
        if len(result) >= _CUSTOM_AGENT_MAX:
            break
        if not isinstance(item, dict):
            continue
        key = str(item.get("key") or "").strip().lower()
        if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,31}", key):
            continue
        if key in _AGENT_LINK_BUILTIN_KEYS or key in _AGENT_LINK_REMOVED_KEYS or key in seen:
            continue
        path = str(item.get("path") or "").strip()[:500]
        if not path:
            continue
        name = str(item.get("name") or "").strip()[:50] or key
        seen.add(key)
        result.append({"key": key, "name": name, "path": path})
    return result


def _clean_agent_link_data(raw: Any) -> dict:
    defaults = _default_agent_link_data()
    if not isinstance(raw, dict):
        return dict(defaults)
    result = dict(defaults)
    # 保留传入的额外合法键（例如 thinking_text, thinking_texts 等）
    result.update(raw)
    result["custom_agents"] = _clean_custom_agents(raw.get("custom_agents"))
    for key in (
        "claude",
        "claude_wsl",
        "antigravity",
        "gemini_app",
        "cursor",
        "opencode",
        "session_pets",
        "session_history",
        "sound_enabled",
        "sound_start_enabled",
        "sound_attention_enabled",
        "sound_done_enabled",
        "sound_error_enabled",
        "waiting_callout_enabled",
        "waiting_next_enabled",
    ):
        if key in raw:
            result[key] = bool(raw[key])
    try:
        result["session_pets_max"] = max(1, min(SESSION_PETS_MAX_CAP,
                                               int(raw.get("session_pets_max", defaults["session_pets_max"]))))
    except (TypeError, ValueError):
        result["session_pets_max"] = defaults["session_pets_max"]
    result["session_card_theme"] = normalize_theme_id(result.get("session_card_theme"))
    result["session_card_text_size"] = normalize_text_size(result.get("session_card_text_size"))
    from .session_crown import normalize_tokens as _normalize_crown_tokens  # 惰性：它依赖会话详情模块

    result["crown_models"] = _normalize_crown_tokens(raw.get("crown_models", result.get("crown_models")))
    for key, low, high in (("session_history_days", 1, 30), ("session_history_max", 1, 200),
                           ("session_fish_keep_days", 1, 30)):
        try:
            result[key] = max(low, min(high, int(raw.get(key, defaults[key]))))
        except (TypeError, ValueError):
            result[key] = defaults[key]
    for key in ("sound_start_path", "sound_attention_path", "sound_done_path", "sound_error_path"):
        if key in raw:
            val = str(raw[key] or "").strip()[:500]
            result[key] = val or defaults[key]
    if "sound_volume" in raw:
        result["sound_volume"] = _float_or_default(raw.get("sound_volume"), defaults["sound_volume"], 0.0, 1.0)
    if "sound_cooldown_seconds" in raw:
        result["sound_cooldown_seconds"] = _float_or_default(raw.get("sound_cooldown_seconds"), defaults["sound_cooldown_seconds"], 0.0, 30.0)
    # 减法后退役的键（概率门 / 卡住检测 / 行为模式 / 探索看门狗，含它们的旧
    # 布尔/百分比前身）：读入即丢弃，保存时不再写回，配置里不留死键。
    for dead_key in _AGENT_LINK_REMOVED_KEYS:
        result.pop(dead_key, None)
    return result


def _merge_agent_link_data(raw: Any) -> dict:
    return _clean_agent_link_data(raw)


def _default_chat_data():
    return {
        "enabled": True,
        "active_provider": "openai-main",
        "default_system_prompt": BUILTIN_PERSONA,
        "history_message_limit": 40,
        "history_char_limit": 24000,
        "providers": {
            "openai-main": {
                "name": "DeepSeek",
                "base_url": "https://api.deepseek.com",
                "chat_path": "/v1/chat/completions",
                "model": "deepseek-v4-flash",
                "api_key_ref": "provider/openai-main",
                "api_key": "",
                "timeout": 60.0,
                "temperature": 0.7,
                "max_tokens": 2048,
            }
        },
    }


#: 服务商条目里已经不用的键（视觉模型 / 视觉地址 / 视觉 Key，2026-11-18 随看屏幕删掉）
_RETIRED_PROVIDER_KEYS = ("vision_model", "vision_same_as_chat", "vision_base_url", "vision_api_key_ref", "vision_api_key")


def _merge_chat_data(raw):
    result = _default_chat_data()
    raw = raw if isinstance(raw, dict) else {}
    result.update({k: v for k, v in raw.items() if k != "providers"})
    incoming = raw.get("providers")
    if isinstance(incoming, dict) and incoming:
        providers = {}
        for provider_id, provider in incoming.items():
            if isinstance(provider, dict):
                base = dict(_default_chat_data()["providers"].get("openai-main", {}))
                base.update(provider)
                # 非 openai-main provider 未显式写 api_key_ref 时按自身归位，
                # 避免沿用 openai-main 的钥匙串条目（密钥串用/查错 key）。
                # 必须看用户原始输入：base 已被 openai-main 默认值预填，判 base 永远非空。
                if not str(provider.get("api_key_ref") or "").strip():
                    base["api_key_ref"] = f"provider/{provider_id}"
                # 历史 bug 迁移：旧版本曾把 openai-main 的钥匙串引用继承给自定义 provider，
                # UI 从不暴露该字段，非主 provider 挂着主引用一定是继承错的。
                if provider_id != "openai-main" and base.get("api_key_ref") == "provider/openai-main":
                    base["api_key_ref"] = f"provider/{provider_id}"
                # 视觉模型那组设置随看屏幕删掉了（ADR 0016）：旧配置里的这几项读进来就丢，下次保存就从文件里消失
                for retired in _RETIRED_PROVIDER_KEYS:
                    base.pop(retired, None)
                providers[str(provider_id)] = base
    else:
        providers = dict(result["providers"])
    result["providers"] = providers or _default_chat_data()["providers"]
    active = str(result.get("active_provider") or "")
    result["active_provider"] = active if active in result["providers"] else next(iter(result["providers"]))
    return result


def _default_base():
    if sys.platform == "win32":
        return Path(os.environ.get("APPDATA") or Path.home())
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support"
    return Path.home() / ".config"


APP_DIR_BASE = "big-fat-fish"
#: 2026-10-11 改名前的名字。只用于认旧数据：数据目录、钥匙串服务名、开机自启项、
#: 同机其它变体的配置发现。新写入一律用新名字。
LEGACY_APP_DIR_BASE = "dsh-pet-standalone"


def _app_dir_name(base: str = APP_DIR_BASE) -> str:
    """打包变体的独立数据目录名；源码运行时回退到共享目录。

    打包时会生成 build_variant.py（VARIANT = "webm-chat" 等），
    使 Chat / 无 Chat 等变体各自使用独立的配置目录、会话与自启项。
    """
    try:
        from build_variant import VARIANT  # 仅打包产物中存在

        name = str(VARIANT).strip()
        if name:
            return f"{base}-{name}"
    except Exception:
        pass
    return base


APP_DIR_NAME = _app_dir_name()
LEGACY_APP_DIR_NAME = _app_dir_name(LEGACY_APP_DIR_BASE)
#: 数据目录搬家后留下的待办标记：Claude Code 钩子里写死了旧目录的路径，由
#: ``AgentLinkManager`` 在下次应用配置时改到新路径，改完删掉本文件。
HOOKS_REFRESH_MARKER = "agent-hooks-refresh.pending"


def _mark_hooks_for_refresh(new_dir: Path) -> None:
    try:
        (new_dir / HOOKS_REFRESH_MARKER).write_text(LEGACY_APP_DIR_NAME, encoding="utf-8")
    except OSError:
        pass


def migrate_legacy_app_dir(base) -> bool:
    """改名迁移：把 ``<base>/dsh-pet-standalone[-变体]`` 搬成 ``<base>/big-fat-fish[-变体]``。

    只在「旧目录有 config.json、新目录还没有」时做，所以只会发生一次，也绝不覆盖新数据。
    新目录不存在就整目录改名；已经存在（启动早期先落了日志或锁文件）就逐项搬，新目录里
    已有的同名项保留。config.json 最后搬——它是「迁移完成」的标记，中途被打断下次接着搬。
    必须在任何代码往新目录写东西之前调用（见 ``app.main`` 与 ``Config.__init__``）。
    """
    new, legacy = Path(base) / APP_DIR_NAME, Path(base) / LEGACY_APP_DIR_NAME
    try:
        if (new / "config.json").exists() or not (legacy / "config.json").is_file():
            return False
        if not new.exists():
            try:
                os.replace(legacy, new)
                _mark_hooks_for_refresh(new)
                return True
            except OSError:
                pass  # 旧目录里有文件正被占用（比如钩子正往里写事件）：退回逐项搬
        new.mkdir(parents=True, exist_ok=True)
        for child in sorted(legacy.iterdir(), key=lambda p: p.name == "config.json"):
            target = new / child.name
            if target.exists():
                continue
            try:
                os.replace(child, target)
            except OSError:
                try:
                    if child.is_dir():
                        shutil.copytree(child, target)
                    else:
                        shutil.copy2(child, target)
                except OSError:
                    continue
        try:
            legacy.rmdir()
        except OSError:
            pass
        if not (new / "config.json").exists():
            return False
        _mark_hooks_for_refresh(new)
        return True
    except OSError:
        return False


def _float_or_default(value, default, minimum, maximum):
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        # OverflowError：json.loads 会把超长整数字面量解析成 Python int，
        # float(10**400) 直接抛——不接住就是 Config() 构造失败、启动崩。
        return default
    return max(minimum, min(maximum, number))


def _bool_or_default(value, default):
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {"true", "1", "yes", "on"}:
            return True
        if normalized in {"false", "0", "no", "off"}:
            return False
    return bool(default)


def _clean_self_talk_texts(value):
    if not isinstance(value, list):
        return list(DEFAULT_SELF_TALK_TEXTS)
    texts = []
    for item in value:
        text = str(item).strip()
        if text and text not in texts:
            texts.append(text[:120])
    return texts or list(DEFAULT_SELF_TALK_TEXTS)


def _default_dynamic_island_data() -> dict:
    """灵动岛默认配置：默认开启常驻，位置留空由首次显示时自动定位。"""
    return {
        "enabled": True,
        "show_icon": True,
        "show_name": True,
        "show_info": True,
        # 信息槽：time（当前时间）/ usage_today（Claude Code 今日用量）。旧的
        # balance_tier / balance / custom 已去掉，存着这些值的配置回落成 time
        "info_mode": "time",
        "show_status": True,
        "style": "dark",  # dark / light / glass
        "opacity": 1.0,  # 背景不透明度 0.4~1.0
        "accent": "blue",  # 主题色：blue / green / purple / pink / orange
        # 图标：auto=鱼本体头像图片（默认，不碰 emoji 字体栈）；img:<路径>=自定义
        # 图片；其余字符串=文字/emoji（用户主动选择，愿意付首次绘制的一次性税额）
        "icon": "auto",
        "click_action": "expand",  # expand（展开卡片）/ toggle_pet（切换显隐，旧行为）
        "hidden_chat": True,  # 肥鱼隐藏时：联动提醒 / AI 回复到达时岛上弹预览（单击岛照常展开卡片）
        "event_effects": True,  # 事件动效：AI 回复弹跳
        "edge_dock": True,  # 拖到屏幕边缘收成细条，鼠标靠近滑出
        "dock_edge": "none",  # none / top / bottom / left / right（拖拽落点写入）
        "collision_enabled": True,  # 果冻墙：岛注册为静态碰撞体，肥鱼撞到会弹开
        "x": None,
        "y": None,
    }


def _clean_dynamic_island_data(value) -> dict:
    defaults = _default_dynamic_island_data()
    if not isinstance(value, dict):
        return defaults
    result = dict(defaults)
    result.update({k: v for k, v in value.items() if k in defaults})
    result["enabled"] = bool(result["enabled"])
    result["show_icon"] = bool(result["show_icon"])
    result["show_name"] = bool(result["show_name"])
    result["show_info"] = bool(result["show_info"])
    result["show_status"] = bool(result["show_status"])
    mode = str(result.get("info_mode") or "time").strip()
    result["info_mode"] = mode if mode in {"time", "usage_today"} else "time"
    style = str(result.get("style") or "dark").strip()
    result["style"] = style if style in {"dark", "light", "glass", "metro"} else "dark"
    try:
        result["opacity"] = max(0.4, min(1.0, float(result.get("opacity", 1.0))))
    except (TypeError, ValueError):
        result["opacity"] = 1.0
    accent = str(result.get("accent") or "blue").strip()
    result["accent"] = accent if accent in {"blue", "green", "purple", "pink", "orange"} else "blue"
    # 图标归一化：auto 原样；img:<路径> 按路径保留（限长 260）；其余当文字/emoji
    # 截到 8 字符；空值回 "auto"（默认走头像图片，不回退 emoji——首次 emoji 绘制
    # 会触发 DirectWrite 彩色字体栈加载，实测定案一次性 +33.6MB 私有内存）
    icon = str(result.get("icon") or "auto").strip()
    if icon == "auto":
        result["icon"] = "auto"
    elif icon.startswith("img:"):
        result["icon"] = icon[:260]
    else:
        result["icon"] = icon[:8] or "auto"
    click_action = str(result.get("click_action") or "expand").strip()
    result["click_action"] = click_action if click_action in {"expand", "toggle_pet"} else "expand"
    # 布尔键必须用 _bool_or_default：bool("false") is True，字符串/None
    # 会被误翻（同文件既有规则）；int 0/1 是旧配置的合法布尔编码，先归一
    for _key in ("event_effects", "edge_dock", "collision_enabled", "hidden_chat"):
        _v = result[_key]
        if isinstance(_v, int) and not isinstance(_v, bool):
            _v = bool(_v)
        result[_key] = _bool_or_default(_v, defaults[_key])
    edge = str(result.get("dock_edge") or "none").strip()
    result["dock_edge"] = edge if edge in {"none", "top", "bottom", "left", "right"} else "none"
    # 至少保留一个组件：全部关闭时强制显示信息槽，避免空胶囊。
    if not (result["show_icon"] or result["show_name"] or result["show_info"] or result["show_status"]):
        result["show_info"] = True
    return result


def _clean_character_profiles(value) -> dict:
    """角色档案：当前先承载 click_talk_bindings，后续可扩展头像/人设字段。"""
    if not isinstance(value, dict):
        return {}
    cleaned = {}
    for character_id, profile in value.items():
        if not isinstance(profile, dict):
            continue
        bindings_raw = profile.get("click_talk_bindings")
        bindings = {}
        if isinstance(bindings_raw, dict):
            for action_id, texts in bindings_raw.items():
                if not isinstance(texts, list):
                    continue
                items = []
                for item in texts:
                    text = str(item).strip()
                    if text and text not in items:
                        items.append(text[:120])
                if items:
                    bindings[str(action_id)] = items
        entry = dict(profile)
        entry["click_talk_bindings"] = bindings
        cleaned[str(character_id)] = entry
    return cleaned


def _clean_collision_data(value: dict) -> dict:
    """归一化碰撞设置：collision_* 一组 7 键。"""
    result = dict(value)
    result["collision_enabled"] = _bool_or_default(value.get("collision_enabled"), True)
    result["collision_restitution"] = _float_or_default(value.get("collision_restitution"), 0.82, 0.0, 1.0)
    result["collision_friction"] = _float_or_default(value.get("collision_friction"), 0.08, 0.0, 0.30)
    result["collision_mass_scale"] = _float_or_default(value.get("collision_mass_scale"), 1.0, 0.5, 2.0)
    result["collision_impulse_cap"] = _float_or_default(value.get("collision_impulse_cap"), 9000.0, 1000.0, 12000.0)
    result["collision_sound_enabled"] = bool(value.get("collision_sound_enabled", True))
    result["collision_sound_volume"] = _float_or_default(value.get("collision_sound_volume"), 0.70, 0.0, 1.0)
    return result


#: os.replace 的瞬时共享冲突判定用 WinError：ERROR_ACCESS_DENIED(5) 与
#: ERROR_SHARING_VIOLATION(32)。Windows 上 MSVCRT ``_wopen`` 的共享模式是
#: _SH_DENYNO（FILE_SHARE_READ|WRITE，**不含** FILE_SHARE_DELETE），所以
#: read_text 的读句柄还开着时 ``os.replace`` 覆盖同一文件即 WinError 5；
#: 杀软/索引服务扫描刚落盘的文件同样是 5/32。两者都会很快自行消失。
_REPLACE_CONFLICT_WINERRORS = (5, 32)
_REPLACE_RETRY_BASE_DELAY = 0.02   # 20ms 起步
_REPLACE_RETRY_MAX_DELAY = 0.2     # 封顶 200ms


def _is_replace_conflict(exc: OSError) -> bool:
    """该 OSError 是否属"马上重试就能过"的瞬时共享冲突。"""
    if isinstance(exc, PermissionError):
        return True
    return (getattr(exc, "winerror", None) in _REPLACE_CONFLICT_WINERRORS
            or exc.errno in (errno.EACCES, errno.EPERM))


def atomic_replace_with_retry(temp, target, attempts: int = 5) -> None:
    """``os.replace(temp, target)``，遇瞬时共享冲突时有界退避重试。

    实机背景（Windows，独立设置进程的「保存并退出」报"配置未能写入磁盘"）：
    主进程 3s 轮询 / 目录 watcher 触发的瞬时 ``read_text()`` 与设置进程
    ``os.replace(temp, config.json)`` 撞在同一配置文件上 → PermissionError
    (WinError 5) → ``Config.save`` 返回 False → 用户"什么都没调也关不了设置"。

    只重试共享冲突（PermissionError / WinError 5、32 / EACCES、EPERM）：这类
    失败重试代价仅秒级且会自愈；其它 OSError（ENOENT、ENOSPC、跨设备……）是
    真实错误，立即上抛交给调用方诚实上报，不做无谓等待。重试耗尽后最后一次
    异常照常上抛（调用方的失败分支不变）。
    """
    delay = _REPLACE_RETRY_BASE_DELAY
    limit = max(1, int(attempts))
    for attempt in range(1, limit + 1):
        try:
            os.replace(temp, target)
            return
        except OSError as exc:
            if attempt >= limit or not _is_replace_conflict(exc):
                raise
            time.sleep(delay)
            delay = min(delay * 2, _REPLACE_RETRY_MAX_DELAY)


#: 配置模块自己的 logger。Config 在 app._setup_logging 之前就会构造：这时调根 logger 的
#: ``logging.warning`` 会顺手给根 logger 装上控制台 handler，之后 basicConfig 成了空操作，
#: 整个进程的日志都不进 pet-<pid>.log（2026-11-13 真机首轮踩到）。具名 logger 没有这个副作用。
_LOG = logging.getLogger(__name__)


def _parse_config(data: bytes) -> dict | None:
    """配置文件的字节 → JSON 对象；不是 UTF-8、解析不了或不是对象都返回 None。带 BOM 的照认（PowerShell 5 存的）。"""
    try:
        raw = json.loads(data.decode("utf-8-sig"))
    except ValueError:                      # UnicodeDecodeError 也是 ValueError
        return None
    return raw if isinstance(raw, dict) else None


def _read_json_dict(path: Path) -> dict | None:
    """读出一个 JSON 对象；读不到、解析不了或不是对象都返回 None。"""
    try:
        return _parse_config(path.read_bytes())
    except OSError:
        return None


def _read_with_retry(path: Path, attempts: int = 4) -> bytes:
    """读整个文件；别的程序正占着（杀毒软件、正在替换它的另一个进程）时等一小会儿再试，最后一次照常抛。"""
    delay = _REPLACE_RETRY_BASE_DELAY
    for _ in range(attempts - 1):
        try:
            return path.read_bytes()
        except OSError:
            time.sleep(delay)
            delay *= 2
    return path.read_bytes()


def _file_signature(path: Path):
    """盘上这一份的身份：（修改时间, 大小, 文件号），``os.replace`` 之后三样都不变；没有文件是 None，看不到是空元组。"""
    try:
        stat = os.stat(path)
    except FileNotFoundError:
        return None
    except OSError:
        return ()
    return (stat.st_mtime_ns, stat.st_size, stat.st_ino)


_ABSENT = object()


def merge_changes(base: dict, mine: dict, theirs: dict) -> dict:
    """三方合并：``mine`` 相对 ``base`` 动过的（改、加、删）留 ``mine``，其余用 ``theirs``。
    三边都是字典的值逐层往下合；列表当一个整体。"""
    merged = dict(theirs)
    for key in (*mine, *(k for k in base if k not in mine)):
        was, now, other = base.get(key, _ABSENT), mine.get(key, _ABSENT), theirs.get(key, _ABSENT)
        if now == was:
            continue
        if now is _ABSENT:
            merged.pop(key, None)
        elif isinstance(was, dict) and isinstance(now, dict) and isinstance(other, dict):
            merged[key] = merge_changes(was, now, other)
        else:
            merged[key] = now
    return merged


#: 等别的进程写完最多等这么久；一次保存占着锁几毫秒，等到这么久说明那边卡住了
_LOCK_WAIT_SECONDS = 2.0


@contextmanager
def write_lock(path: Path):
    """「读盘上的 → 合并 → 写回去」这一段同一时刻只许一个进程做，不然两边同时存盘会丢掉其中一边的改动。

    锁的是旁边的 ``<name>.lock``（配置文件自己会被整个换掉，锁不住）。用系统的文件锁：进程崩了锁自动没，不会有残留。
    等不到、建不了锁文件就不锁照常写：宁可冒一点丢改动的险，也不能让用户存不了盘。
    """
    try:
        fh = open(path.with_name(path.name + ".lock"), "ab")
    except OSError:
        yield
        return
    with fh:
        deadline = time.monotonic() + _LOCK_WAIT_SECONDS
        while not (held := _lock_file(fh, True)) and time.monotonic() < deadline:
            time.sleep(0.002)
        if not held:
            _LOG.warning("等配置文件的锁超时，不等了直接写: %s", path)
        try:
            yield
        finally:
            if held:
                _lock_file(fh, False)


def _lock_file(fh, on: bool) -> bool:
    """给打开的文件上锁 / 解锁，不等待；锁在别人手里返回 False。"""
    try:
        if os.name == "nt":
            import msvcrt

            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK if on else msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB if on else fcntl.LOCK_UN)
        return True
    except OSError:
        return False


def _write_durably(path: Path, data: bytes, *, unless=None):
    """临时文件写完**刷到磁盘**再原子替换 ``path``。返回写下的那一份的签名（``_file_signature``）。

    ``unless``：替换前最后问一次，说「是」就不替换、返回 None（刷盘要几毫秒，这期间别的进程可能刚写过）。

    2026-11-13 实机事故：只 write + os.replace 不刷盘，NTFS 先把改名记进日志、数据还在
    缓存里，两分钟后蓝屏，config.json 落成「长度对、内容全零」，桌宠按默认值重建，
    用户的设置全丢。刷盘之后崩溃只会留下旧文件或新文件之一。临时文件名带 PID，任何
    出口都清掉。
    """
    temp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    try:
        with open(temp, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        signature = _file_signature(temp)
        if unless is not None and unless():
            return None
        atomic_replace_with_retry(temp, path)
        if os.name != "nt":                 # POSIX 上改名本身也要刷目录才算落盘
            fd = os.open(path.parent, os.O_RDONLY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        return signature
    finally:
        temp.unlink(missing_ok=True)


def keep_last_good_copy(path: Path) -> None:
    """把盘上那份配置留作 ``<name>.bak``（上一份完好配置）。**调用方保证它完好**
    （``Config`` 用内存里的 ``_disk_intact`` 判断）——这里不读盘校验：Windows 上先读目标
    文件、紧接着替换它，替换要多等约 4 ms（实测），每次保存都付不值得。

    用硬链接：只加一个目录项，不复制、不再刷一次盘；之后 ``os.replace`` 换掉的是
    ``path`` 这个目录项，``.bak`` 仍指着旧内容。文件系统不支持硬链接时退回复制。
    失败只记 warning，不挡保存。
    """
    if not path.is_file():
        return
    backup = path.with_name(f"{path.name}.bak")
    link = backup.with_name(f"{backup.name}.{os.getpid()}.tmp")
    try:
        link.unlink(missing_ok=True)
        try:
            os.link(path, link)
        except OSError:
            shutil.copyfile(path, link)
            with open(link, "r+b") as fh:
                os.fsync(fh.fileno())
        atomic_replace_with_retry(link, backup)
    except OSError as exc:
        _LOG.warning("保留上一份配置失败: %s (%s)", backup, exc)
    finally:
        link.unlink(missing_ok=True)


#: 读盘时**采纳盘上显式 null** 的键（缺陷 15）。
#:
#: 背景：设置页「恢复默认」是靠写 ``null`` 表达"撤掉覆写"（modern_settings_dialog
#: 保存菜单编排时，用户布局等于内置默认就写 None）。旧实现把显式 null 与"键缺失"
#: 一视同仁（``raw[key] is not None``），主进程 reload 拿不到 None，之后任何一次
#: ``save()``（整体写内存视图）又把旧覆写写回磁盘——"恢复默认"静默回滚。
#:
#: 只把**把 None 当合法取值（= 用内置默认）**的键放进来：``context_menu_layout``
#: 的消费者是 ``_clean_menu_layout_override`` 与菜单渲染层，None 就是"没有覆写"。
#: 其余的键维持旧口径（null 视为"未提供"，保留内存现值）——它们大多是数值/
#: 字符串键，消费者直接 ``float()``/``int()``/``str()`` 强转或区间夹取，采纳 None
#: 会在运行期抛异常（"修一个键顺手炸一片"）。新增键前先确认其全部消费者吃 None。
_NULL_ACCEPTING_KEYS = frozenset({"context_menu_layout"})
#: 读盘时有专门处理的键；其余默认值里的键一律照盘上的值取
_SPECIAL_KEYS = frozenset({"version", "agent_link", "chat"})


class Config:
    def __init__(self, base=None, instance_id: str | None = None):
        base = Path(base) if isinstance(base, str) else (base or _default_base())
        self.dir = base / APP_DIR_NAME
        # 多开隔离：--instance <id> 或 DSH_PET_INSTANCE 时使用独立配置文件，
        # 位置/大小/朝向等不再互相覆盖；不传时完全保持原行为。
        self.instance_id = (instance_id or os.environ.get("DSH_PET_INSTANCE", "") or "").strip()
        self.path = self.dir / f"config-{self.instance_id}.json" if self.instance_id else self.dir / "config.json"
        migrate_legacy_app_dir(base)
        self._migrate_legacy_config(base)
        # 副槽落种仅在该槽位还没有个体配置时进行；已有存档的 slot（用户改过
        # 的）一律不动——「生小肥鱼」复用旧槽位时同样保留原槽设置。
        if self.instance_id and not self.path.exists():
            self._seed_slot_config_from_main()
        #: 启动时 config 坏了或没了、退回了 .bak 就记下 .bak 的路径（日志里要能看到这件事）
        self.recovered_from: Path | str | None = None
        #: 盘上的配置文件是否完好：重载解析成功、或本进程刚安全写完才算。只有完好时
        #: save 才把它留作 .bak——坏文件不许顶掉好的 .bak。
        self._disk_intact = False
        #: 内存里这份是真的设置（读自盘 / 备份，或已存过盘），不是还没读到文件时的默认值
        self._loaded = False
        #: 最近一次读到或写下的那份文件的签名；和盘上不同 = 别的进程写过，或还没读成
        self._disk_signature = None
        #: 有改动要应用到运行中的肥鱼（主进程看它决定要不要跑应用链，跑完清掉）
        self.refresh_due = False
        #: 盘上有、本进程不认识的键：启动时就在的是退役的（下次保存消失），运行期冒出来的是新版本的
        #: 设置进程写的（原样留着）
        self._retired_keys: frozenset = frozenset()
        self._foreign: dict = {}
        self.data = {
            "version": 4,
            "rx": None,
            "ry": None,
            "screen_name": None,
            "facing": "left",
            "scale": catalog.DEFAULT_SCALE,
            "spawn_inherit_size": True,  # 生小肥鱼继承主肥鱼大小（False 用 spawn_scale）
            "spawn_smaller_than_main": True,  # 继承大小时再小一号（主、小一眼可分）；固定大小时不适用
            "spawn_scale": catalog.DEFAULT_SCALE,  # 关闭继承时生小肥鱼使用的尺寸
            "on_top": True,
            "show_dock_icon": True,
            "tray_icon": "",  # 自定义托盘图标（图片的绝对路径）；空 = 用角色头像，见 pet/tray_icon.py
            "ui_language": i18n.DEFAULT_LANGUAGE,  # 界面语言（zh / en），目前只覆盖灵动岛，见 pet/i18n.py
            # 工作简报（WSL 里的 Claude Code 汇总 Jira / PR / Slack / 日程），见 pet/work_briefing.py
            "work_briefing": normalize_work_briefing(None),
            # 右键菜单「VS Code 工作区」：工作区文件目录 + 菜单条数，见 pet/vscode_workspaces.py
            "vscode_workspaces": {"workspace_dir": "", "wsl_dirs": {}, "menu_limit": 12},
            # 通知中心（Windows 通知中心里的 Slack 通知铺进灵动岛），见 pet/notification_center.py
            "notifications": normalize_notifications(None),
            # Slack 关注（电脑在用时每隔几分钟让 WSL 里的 Claude Code 看一眼 Slack），见 pet/slack_watch.py
            "slack_watch": normalize_slack_watch(None),
            # 工作笔记（随手记的 Slack / Jira 链接，由 WSL 里的 Claude Code 总结、定提醒），见 pet/work_notes.py
            "work_notes": normalize_work_notes(None),
            # 个人助理（肥鱼自己的 Claude 读本地 AI-Base 克隆写个人简报；随手记推到 GitHub），见 pet/personal_vault.py
            "personal": normalize_personal(None),
            # 知识库定时同步（每隔一阵、停笔后把个人知识库的克隆和远端对齐；默认关），见 pet/vault_sync.py
            "vault_sync": normalize_vault_sync(None),
            # 语音从哪合成（edge-tts / MiniMax），见 pet/tts_settings.py；密钥不在这里，在系统钥匙串
            "tts": normalize_tts(None),
            # 随手记的整理任务（个人 key 照知识库里的规矩把 0-Inbox 整理成笔记；默认开），见 pet/capture_organize.py
            "capture": normalize_capture(None),
            # 桌面布局（哪个窗口放哪个虚拟桌面；登录后放回去），见 pet/desktop_layout.py
            "desktop_layout": normalize_desktop_layout(None),
            # 工单页（Jira 里我这个 sprint 的工单 + 工作知识库里的笔记 + 相关对话，只展示；默认关），见 pet/work_tickets.py
            "work_tickets": normalize_work_tickets(None),
            # 会话记忆蒸馏（把我在 Claude Code 里说过的决定 / 偏好抽进本地候选库，定期总结），见 pet/memory_distill.py
            "memory_distill": normalize_memory_distill(None),
            # 配置备份到 GitHub（用户自己的私有仓库；坏了能拉回来），见 pet/config_backup.py
            "config_backup": config_backup.normalize(None),
            "no_move": False,
            "character": catalog.DEFAULT_CHARACTER,
            "playback_speed": 1.0,
            "animation_gap_seconds": DEFAULT_ANIMATION_GAP_SECONDS,
            "self_talk_enabled": False,
            "self_talk_min_interval": DEFAULT_SELF_TALK_MIN_INTERVAL,
            "self_talk_max_interval": DEFAULT_SELF_TALK_MAX_INTERVAL,
            "self_talk_duration_seconds": DEFAULT_SELF_TALK_DURATION_SECONDS,
            "self_talk_image_scale": 100,  # 气泡配图显示尺寸百分比（50~300，100 = 原始大小）
            # 配图气泡的尺寸上限（160~800 逻辑像素）：配图按原始大小显示，长边超过它才缩小
            "self_talk_image_max_edge": SELF_TALK_IMAGE_MAX_EDGE_DEFAULT,
            "self_talk_image_chance": DEFAULT_SELF_TALK_IMAGE_CHANCE,  # 出图概率百分比（0~100）
            "bubble_text_scale": 100,  # 气泡文字显示尺寸百分比（50~300，100 = 默认；气泡与字号一起放大）
            "self_talk_texts": list(DEFAULT_SELF_TALK_TEXTS),
            "self_talk_image_dir": "assets/big_blue_fat_fish",
            "self_talk_bubble_style": DEFAULT_SELF_TALK_BUBBLE_STYLE,
            # Existing event wording: legacy is deliberately the default.
            "dialogue_mode": "legacy",
            "dialogue_phrases": dict(DEFAULT_DIALOGUE_PHRASES),
            "dialogue_last_scope": "",  # 台词编辑上次打开的层（""=全局；设置页专属文案入口记忆）
            "mouse_through": False,
            "cursor_hidden_passthrough": True,
            "drag_physics": False,
            "lock_position": False,  # 锁定位置：肥鱼不可拖动（点击仍有效）
            "shift_drag": False,  # 按住 SHIFT+左键才能拖动
            "pet_opacity": 100,  # 肥鱼窗口不透明度 10-100
            "context_menu_template": "modern",
            "context_menu_layout": None,
            "context_menu_appearance": dict(DEFAULT_CONTEXT_MENU_APPEARANCE),
            "menu_easter_egg": dict(DEFAULT_MENU_EASTER_EGG),
            "auto_hide_fullscreen": True,  # 全屏应用自动隐藏（Windows）
            "click_sound_enabled": True,  # 点击 Q 弹音效
            "click_sound_pack": _default_click_sound_pack(),
            "click_sound_volume": 0.70,
            "slingshot_enabled": True,  # 弹弓弹射
            "throw_strength": "standard",  # gentle / standard / strong / crazy
            "idle_low_fps_enabled": False,  # 闲置降帧（灰度默认关）：长时间无交互时动画隔帧呈现
            "click_show_self_talk": False,  # 点击随机显示自定义自言自语
            "self_talk_speak_enabled": False,  # 点击自言自语同句朗读（复用语音报时音频通道，默认关）
            "self_talk_voice_precache_enabled": False,  # 台词/点击绑定本地语音预缓存（需本机 TTS 服务，默认关）
            "music_sing_enabled": False,  # 检测到后台播放音乐时自动播放唱歌动画
            "music_sing_grace_seconds": 6.0,  # 持续静音多久才判定音乐停止（避开间奏）
            "music_lyric_enabled": False,  # 在气泡里显示当前播放歌曲的歌词（Windows SMTC）
            "music_lyric_lead_seconds": 1.0,  # 歌词提前量（秒）：正值=歌词抢先于音频
            "music_lyric_cache_limit": 2000,  # 歌词缓存条数上限，超出按最旧淘汰
            # 浏览器媒体会话参与歌词/唱歌：默认关——浏览器把网页视频也上报成
            # 音乐类型（2026-10 实测 Edge/Chromium 播 B 站视频恒为 MUSIC），
            # 不否决就会对着视频显示「我在唱《视频标题》」。网页版音乐平台
            # 需要用户显式打开。
            "music_browser_media_enabled": False,
            "golden_spin_on_click": False,  # 点击回应动画结束后自动接一段黄金回旋
            "golden_spin_direct": False,  # 点击触发黄金回旋时跳过点击动画，直接回旋并逐圈加速
            "edge_probe_enabled": False,  # 拖到屏幕左右边缘后自动进入探头姿态
            "autostart_wanted": False,  # 用户曾开启过开机自启（用于启动自检：被安全软件清理时提醒）
            "modern_chat_background": "",  # 聊天窗背景：空=纯色；builtin:* = 内置主题；否则为图片路径
            "modern_chat_background_opacity": 100,
            "modern_chat_card_opacity": 84,
            "character_aliases": {},  # 角色显示名别名 {角色id: 自定义名}，空名=恢复默认
            "character_profiles": {},  # 角色档案：{角色id: {click_talk_bindings: {动画id: [台词]}}}
            "chat_always_on_top": False,  # 聊天窗置顶
            "dynamic_island": _default_dynamic_island_data(),
            "agent_link": _default_agent_link_data(),
            "chat_follow_pet": False,  # 聊天窗口是否跟随肥鱼移动
            "system_notifications_enabled": True,  # 对话完成/失败/需要授权时弹桌面系统通知
            "todo_reminder_enabled": True,  # 待办提醒总开关
            "todo_reminder_lead_minutes": 5,  # 待办提前提醒分钟数（0~60，0=不提前）
            # 语音报时（edge-tts 在线 TTS + 台词/歌词每天整套换新、日内顺序轮换）
            "voice_chime_enabled": False,  # 语音报时总开关（默认关闭：主动打扰型功能，用户显式开启）
            "voice_chime_schedule": "hourly",  # hourly / every_30 / every_15 / every_5 / every_minute / custom
            "voice_chime_custom_times": "",  # 自定义时间点（HH:MM 逗号分隔，custom 模式生效）
            "voice_chime_show_bubble": True,  # 报时气泡开关
            "voice_chime_show_quote": True,  # 台词/歌词开关
            "voice_chime_custom_quotes_zh": "",  # 自定义中文台词/歌词（一行一条，留空回退内置库）
            "voice_chime_custom_quotes_en": "",  # 自定义英文台词/歌词（一行一条，留空回退内置库）
            "voice_chime_builtin_quotes_zh": "",  # 用户改过的内置中文台词库（一行一条；留空 = 代码里的原样）
            "voice_chime_builtin_quotes_en": "",  # 用户改过的内置英文台词库（留空 = 代码里的原样）
            **DEFAULT_COLLISION_SETTINGS,
            "media_prewarm": "balanced",  # full / balanced / minimal 素材首帧预热力度
            # 批10-A3：默认 32→8MB。预测式预热（批10-A1）落地后，首帧 LRU 只需
            # 装「瞬时交互核 pinned（click/turn/drag）+ 1-2 个预测位」；idle/move
            # 由预测机制与 LRU 热度自然覆盖，不再常驻。
            "first_frame_cache_max_mb": 8,  # 首帧缓存全局预算（MB），低配机可调小
            # 批10-A1 预测式接力预热：当前动画墙钟剩余 ≤ 该提前量（毫秒）时，
            # 帧驱动提前掷骰决定下一动画并在后台预解码其首帧进 LRU（Phase 1）。
            "predict_prewarm_lead_ms": 350,  # 提前量（ms），范围 200-600
            # 批11-B1：ffmpeg 圈边界定期回收阈值（分钟）。长寿循环 reader 在圈
            # 边界驻留时按进程存活时长评估回收：达到该值 → 不 park/re-arm，正常
            # 退出杀进程、下一次 start() 自然 fresh spawn（把 47→64MB 的 ffmpeg
            # 内部累积周期性清零）。0 = 关闭回收（回退保险）；否则范围 [2, 120]。
            "ffmpeg_recycle_minutes": 10,
            # 设置页进程隔离：默认开 = 设置页拉到独立进程（--settings），关窗即
            # 进程退出，OS 连锅端走首开留下的字体/样式/模块高水位（无卸载 API）；
            # False = 完全回退进程内对话框旧路径（排障/回退保险，不新增控件）。
            "settings_process_isolation": True,
            "chat": _default_chat_data(),
        }
        #: 只有构造时那次加载允许去 GitHub 拉备份（运行期重载在 GUI 线程上，不许卡网络）
        self._normalize_pet_settings()
        #: ``data`` 在最近一次读盘 / 存盘时的样子（深拷贝）：和它不同的就是本进程改了还没存的
        self._synced = copy.deepcopy(self.data)
        self._startup_load = True
        try:
            self._pull()
        finally:
            self._startup_load = False

    def _migrate_legacy_config(self, base) -> None:
        """旧版各变体共用一个目录（改名前叫 dsh-pet-standalone）；升级后首次运行时
        把该目录的 config.json 与 sessions/ 一次性复制到变体独立目录，
        避免用户设置与聊天会话“消失”。仅在新目录尚不存在时执行。"""
        if self.instance_id:
            return  # 多开实例不参与旧版迁移，避免把单开配置复制给每个实例
        if APP_DIR_NAME == APP_DIR_BASE or self.path.exists():
            return
        legacy = next((d for d in (base / APP_DIR_BASE, base / LEGACY_APP_DIR_BASE)
                       if (d / "config.json").is_file()), None)
        if legacy is None:
            return
        try:
            self.dir.mkdir(parents=True, exist_ok=True)
            shutil.copy2(legacy / "config.json", self.path)
            src_sessions = legacy / "sessions"
            if src_sessions.is_dir():
                shutil.copytree(src_sessions, self.dir / "sessions", dirs_exist_ok=True)
        except OSError:
            pass

    def _seed_slot_config_from_main(self) -> None:
        """新的小肥鱼第一次建配置：从主配置抄一份（``slot_manager.seed_slot_config_from_main``）。"""
        if not self.instance_id.startswith("slot-"):
            return
        suffix = self.instance_id[len("slot-") :]
        if not suffix.isdigit():
            # 非数值 slot 标识（如碰撞 IPC 测试用 slot-a/slot-p）不做落种。
            return
        slot_id = int(suffix)
        from . import slot_manager as slot_manager_mod

        slot_manager_mod.seed_slot_config_from_main(self.dir, slot_id)

    def disk_changed(self) -> bool:
        """盘上那份不是本进程最近一次读到或写下的那份。"""
        return _file_signature(self.path) != self._disk_signature

    def reload(self) -> bool:
        """把盘上的配置并进内存；本进程改了还没存的留着。读不到（文件被占着）返回 False，内存不动。"""
        if not self._pull():
            return False
        if self._disk_signature is not None and not self._disk_intact:
            self.save()                    # 运行期发现盘上坏了：内存里这份更新，写回去
        return True

    def _pull(self) -> bool:
        """``reload`` / ``save`` 共用的读盘。文件坏了：内存里已经是真的设置就留着它，否则按 .bak → GitHub 恢复。"""
        signature = _file_signature(self.path)      # 先取签名再读：中途又被换掉的话，下次还会认出来
        if signature is None:
            self._disk_signature, self._disk_intact = None, False
            if self._startup_load and not self.instance_id:
                raw = self._recover_from_last_good_copy()
                if raw is not None:
                    self._adopt(raw)
            return True
        try:
            raw = _parse_config(_read_with_retry(self.path))
        except OSError as exc:
            _LOG.warning("读不到配置文件，稍后再试: %s (%s)", self.path, exc)
            self._disk_signature, self._disk_intact = None, False       # 签名对不上：下次保存前一定先读
            if self._startup_load:
                raw = _read_json_dict(self._last_good_path)
                if raw is not None:
                    self._adopt(raw)       # 先用上一份跑着，不写盘
            return False
        self._disk_signature, self._disk_intact = signature, raw is not None
        if raw is None:
            from . import slot_manager as slot_manager_mod

            slot_manager_mod.backup_corrupt_config(self.path)
            if self._loaded:
                return True
            raw = self._recover_from_last_good_copy() or self._recover_from_github_backup()
            if raw is None:
                if not self.instance_id:
                    config_backup.mark_rebuilt(self.dir)   # 按默认值重建：自动备份暂停
                return True
        self._adopt(raw)
        return True

    def _adopt(self, raw: dict) -> None:
        """把读到的 ``raw`` 并进内存。在一份副本上算好再换上去：别的线程不会读到一半新一半旧。"""
        unknown = {k: v for k, v in raw.items() if k not in self.data}
        if self._startup_load:
            self._retired_keys = frozenset(unknown)
        else:
            self._foreign = {k: v for k, v in unknown.items()
                             if k not in self._retired_keys and not k.endswith("api_key")}
        disk = copy.copy(self)
        disk.data = copy.deepcopy(self._synced)
        disk._apply_raw(raw)
        disk._normalize_pet_settings()
        if not self._startup_load and disk.data != self._synced:
            self.refresh_due = True
        merged = merge_changes(self._synced, self.data, disk.data)
        self._synced, self.data = disk.data, copy.deepcopy(merged)
        self._normalize_pet_settings()
        self._loaded = True

    def _apply_raw(self, raw: dict) -> None:
        """盘上的 ``raw`` 盖到 ``data`` 上（含旧格式迁移）；盘上没有的键保持原值。"""
        try:
            old_version = int(raw.get("version", 1) or 1)
        except (TypeError, ValueError):
            old_version = 1  # 脏数据（手改/损坏）不得导致启动崩溃
        if old_version < 2:
            raw.pop("scale", None)
        chat = raw.get("chat") if isinstance(raw.get("chat"), dict) else {}
        legacy = {}
        if "chat_enabled" in raw:
            legacy["enabled"] = raw["chat_enabled"]
        if "chat_system_prompt" in raw:
            legacy["default_system_prompt"] = raw["chat_system_prompt"]
        legacy_provider = {}
        if raw.get("chat_api_url"):
            legacy_provider["base_url"] = raw["chat_api_url"]
        if raw.get("chat_model"):
            legacy_provider["model"] = raw["chat_model"]
        if raw.get("chat_api_key"):
            legacy_provider["api_key"] = raw["chat_api_key"]
        if legacy_provider:
            legacy["providers"] = {"openai-main": legacy_provider}
        merged = dict(legacy)
        merged.update(chat)
        # secret 只进不出：磁盘重载不得冲掉内存中的 key。
        # _redacted_data() 写盘时会剔除 chat.providers 下的明文 api_key
        # （keyring 不可用时 key 只存内存 self.data），因此磁盘文件
        # 里没有这一项。这里若某 provider 在磁盘数据里缺 api_key
        # 但合入前的内存里有，则保留内存值，避免设置对话框重开（自 config.reload()
        # 从磁盘重载）把用户未重启就丢掉的 key 覆盖成空。新旧两套设置对话框都走
        # 这条 reload() 路径，一处修复全覆盖。
        previous_chat = self.data.get("chat")
        previous_providers = previous_chat.get("providers") if isinstance(previous_chat, dict) else None
        merged_chat = _merge_chat_data(merged)
        self.data["chat"] = merged_chat
        # 外部（设置窗口）改了语言：重载这一步就切，岛随后的刷新读到的已是新语言。
        # 必须取磁盘上的新值（raw）：下面逐键取值还没跑，self.data 里仍是旧语言——
        # 2026-10-20 用户切回中文后简报 / 笔记仍出英文，就是这里把旧值又设了一遍。
        self.data["ui_language"] = i18n.set_language(raw.get("ui_language", self.data.get("ui_language")))
        if isinstance(previous_providers, dict):
            raw_providers = merged.get("providers")
            raw_providers = raw_providers if isinstance(raw_providers, dict) else {}
            merged_providers = merged_chat.get("providers")
            if isinstance(merged_providers, dict):
                for provider_id, merged_provider in merged_providers.items():
                    if not isinstance(merged_provider, dict):
                        continue
                    previous_provider = previous_providers.get(provider_id)
                    if not isinstance(previous_provider, dict):
                        continue
                    raw_provider = raw_providers.get(provider_id)
                    raw_provider = raw_provider if isinstance(raw_provider, dict) else {}
                    if "api_key" not in raw_provider and previous_provider.get("api_key"):
                        merged_provider["api_key"] = previous_provider["api_key"]
        for key in self.data:
            if key in _SPECIAL_KEYS or key not in raw:
                continue
            value = raw[key]
            if value is None and key not in _NULL_ACCEPTING_KEYS:
                # 「键缺失」= 磁盘没提供（保留内存现值）；「显式 null」= 该键被撤成
                # 默认（只对 _NULL_ACCEPTING_KEYS 生效，口径见该常量）。
                continue
            self.data[key] = value
        if "agent_link" in raw:
            self.data["agent_link"] = _merge_agent_link_data(raw["agent_link"])
        self._migrate_click_sound_config(raw)
        self._migrate_voice_params(raw)
        self.data["version"] = 4
        self._migrate_plaintext_keys_to_keyring()

    def _migrate_plaintext_keys_to_keyring(self) -> None:
        """加载时把磁盘遗留的明文 API Key 迁移进 keyring。

        v4.0.4/4.0.5 起 _redacted_data() 写盘时剔除 chat.providers 下的明文
        api_key，但 SecretStore.set 只在设置对话框保存时调用——
        老版本（≤v4.0.0）磁盘上的明文 key 从未进过 keyring，升级后首次写盘即被剔除，
        重启后 resolve_api_key 拿不到任何值，聊天 401 静默失效。
        此处补迁移：keyring 已有值不覆盖（与 resolve_api_key 的 keyring 优先序一致），
        仅丢弃明文；set 失败（keyring 不可用）保留内存明文，维持原兜底行为。
        幂等：迁移成功后内存/磁盘均无明文，重复 reload 无副作用；不主动 save()，
        写盘剔除交给下次正常保存。
        """
        chat = self.data.get("chat")
        providers = chat.get("providers") if isinstance(chat, dict) else None
        if not isinstance(providers, dict):
            return
        try:
            from .chat.models import SecretStore  # 惰性导入，且只实例化一次
        except ModuleNotFoundError as exc:
            # 无聊天功能的独立打包会明确排除 pet.chat；配置仍可被
            # 通用入口加载，因此不能让一次迁移检查阻止肥鱼启动。
            if exc.name == "pet.chat" or str(exc.name or "").startswith("pet.chat."):
                return
            raise
        store = SecretStore()
        for provider_id, provider in providers.items():
            if not isinstance(provider, dict):
                continue
            for key_field, ref_field, default_ref in (
                ("api_key", "api_key_ref", f"provider/{provider_id}"),
            ):
                plaintext = str(provider.get(key_field) or "")
                if not plaintext.strip():
                    continue
                ref = str(provider.get(ref_field) or "").strip()
                if not ref:
                    ref = default_ref
                    provider[ref_field] = ref
                if store.get(ref) or store.set(ref, plaintext):
                    provider.pop(key_field, None)

    def _migrate_voice_params(self, raw: dict) -> None:
        """声音参数从顶层 ``voice_chime_*`` 搬进 ``tts``：盘上的 ``tts`` 还没有新键、顶层还有旧键时，拿旧值。
        新键一旦存进去就只认新键；旧键不在默认值里，下次保存自然消失。"""
        stored = raw.get("tts") if isinstance(raw.get("tts"), dict) else {}
        moved = {new: raw[old] for new, old in TTS_LEGACY_KEYS if new not in stored and raw.get(old) is not None}
        if moved:
            current = self.data.get("tts")
            self.data["tts"] = normalize_tts({**(current if isinstance(current, dict) else {}), **moved})

    def _migrate_click_sound_config(self, raw: dict) -> None:
        """旧版 click_sound_path 迁移为 click_sound_pack。"""
        # 如果 raw 里面没有明确合法的 click_sound_pack，但有旧 click_sound_path
        has_explicit_pack = isinstance(raw.get("click_sound_pack"), dict) and bool(raw.get("click_sound_pack", {}).get("kind"))
        if not has_explicit_pack:
            old_path = str(raw.get("click_sound_path") or "").strip()
            if old_path:
                self.data["click_sound_pack"] = {
                    "kind": "file",
                    "id": "custom",
                    "path": old_path,
                }
            else:
                self.data["click_sound_pack"] = _default_click_sound_pack()

    @staticmethod
    def _clean_phrase_events(events) -> dict:
        """清洗单层 dialogue 事件映射 {event: list[str] | str}（值上限 8 条/240 字符）。"""
        if not isinstance(events, dict):
            return {}
        cleaned = {}
        for key, value in events.items():
            if not str(key).strip():
                continue
            if isinstance(value, list):
                items = [item.strip()[:240] for item in value if isinstance(item, str) and item.strip()]
                if not items:
                    continue
                cleaned[str(key)] = items[:8]
            elif isinstance(value, str) and value.strip():
                cleaned[str(key)] = value.strip()[:240]
        return cleaned

    # dialogue 文案占位符迁移表：旧字段名（链路语义曾错位/曾与协议保留字段撞名）
    # → 新字段名。加载时幂等替换（新文案不含旧占位符即 no-op），只在用户
    # 自定义 dialogue_phrases 上执行；内置 preset JSON 直接改源文件。
    _DIALOGUE_PLACEHOLDER_MIGRATIONS = (
        ("{source}", "{failureType}"),
        ("{errorText}", "{errorMessage}"),
    )

    @classmethod
    def _migrate_dialogue_phrase_fields(cls, phrases) -> None:
        """迁移 dialogue_phrases（global/agents 各层文案）里的旧占位符。

        把 list/str 值里的旧占位符替换为新名（``_DIALOGUE_PLACEHOLDER_MIGRATIONS``）。
        原地修改；对新配置（无旧占位符）幂等无副作用。
        """
        if not isinstance(phrases, dict):
            return
        stack = [phrases]
        while stack:
            node = stack.pop()
            if not isinstance(node, dict):
                continue
            for key, value in node.items():
                if isinstance(value, str):
                    replaced = value
                    for old, new in cls._DIALOGUE_PLACEHOLDER_MIGRATIONS:
                        replaced = replaced.replace(old, new)
                    if replaced != value:
                        node[key] = replaced
                elif isinstance(value, list):
                    for i, item in enumerate(value):
                        if not isinstance(item, str):
                            continue
                        replaced = item
                        for old, new in cls._DIALOGUE_PLACEHOLDER_MIGRATIONS:
                            replaced = replaced.replace(old, new)
                        if replaced != item:
                            value[i] = replaced
                elif isinstance(value, dict):
                    stack.append(value)

    def _normalize_pet_settings(self):
        self.data["ui_language"] = i18n.set_language(self.data.get("ui_language"))
        dialogue_mode = str(self.data.get("dialogue_mode") or "legacy").lower()
        self.data["dialogue_mode"] = dialogue_mode if dialogue_mode in {"legacy", "whale_maid", "custom"} else "legacy"
        raw_phrases = self.data.get("dialogue_phrases")
        if isinstance(raw_phrases, dict) and ("global" in raw_phrases or "agents" in raw_phrases):
            # 统一预设双层 {global: events, agents: {agent_key: events}}
            preset = {}
            global_events = raw_phrases.get("global")
            preset["global"] = self._clean_phrase_events(global_events)
            agents = {}
            raw_agents = raw_phrases.get("agents")
            if isinstance(raw_agents, dict):
                for agent_key, events in raw_agents.items():
                    agent_cleaned = self._clean_phrase_events(events)
                    if str(agent_key).strip() and agent_cleaned:
                        agents[str(agent_key)] = agent_cleaned
            preset["agents"] = agents
            self.data["dialogue_phrases"] = preset
        else:
            # 旧单层 {event: [...]}：视为 global
            self.data["dialogue_phrases"] = self._clean_phrase_events(raw_phrases)
        # 旧占位符迁移（{source}→{failureType} 等；新配置幂等 no-op）
        self._migrate_dialogue_phrase_fields(self.data.get("dialogue_phrases"))
        from . import physics as physics_mod

        self.data["playback_speed"] = _float_or_default(self.data.get("playback_speed"), 1.0, 0.1, 8.0)
        self.data["animation_gap_seconds"] = _float_or_default(self.data.get("animation_gap_seconds"), DEFAULT_ANIMATION_GAP_SECONDS, 0.0, 3600.0)
        minimum = _float_or_default(self.data.get("self_talk_min_interval"), DEFAULT_SELF_TALK_MIN_INTERVAL, 5.0, 3600.0)
        maximum = _float_or_default(self.data.get("self_talk_max_interval"), DEFAULT_SELF_TALK_MAX_INTERVAL, 5.0, 3600.0)
        self.data["self_talk_min_interval"] = min(minimum, maximum)
        self.data["self_talk_max_interval"] = max(minimum, maximum)
        self.data["self_talk_duration_seconds"] = _float_or_default(
            self.data.get("self_talk_duration_seconds"),
            DEFAULT_SELF_TALK_DURATION_SECONDS,
            1.0,
            300.0,
        )
        self.data["self_talk_image_dir"] = str(self.data.get("self_talk_image_dir") or "").strip()[:500]
        self.data["self_talk_image_scale"] = int(_float_or_default(self.data.get("self_talk_image_scale"), 100.0, 50.0, 300.0))
        self.data["self_talk_image_max_edge"] = clamp_image_max_edge(self.data.get("self_talk_image_max_edge"))
        self.data["self_talk_image_chance"] = int(_float_or_default(self.data.get("self_talk_image_chance"), float(DEFAULT_SELF_TALK_IMAGE_CHANCE), 0.0, 100.0))
        self.data["bubble_text_scale"] = int(_float_or_default(self.data.get("bubble_text_scale"), 100.0, 50.0, 300.0))
        self.data["self_talk_enabled"] = bool(self.data.get("self_talk_enabled", False))
        self.data["self_talk_speak_enabled"] = _bool_or_default(self.data.get("self_talk_speak_enabled"), False)
        self.data["self_talk_voice_precache_enabled"] = _bool_or_default(self.data.get("self_talk_voice_precache_enabled"), False)
        self.data["cursor_hidden_passthrough"] = _bool_or_default(self.data.get("cursor_hidden_passthrough"), True)
        self.data["spawn_inherit_size"] = _bool_or_default(self.data.get("spawn_inherit_size"), True)
        self.data["spawn_smaller_than_main"] = _bool_or_default(self.data.get("spawn_smaller_than_main"), True)
        self.data["spawn_scale"] = _float_or_default(self.data.get("spawn_scale"), catalog.DEFAULT_SCALE, 0.1, 4.0)
        self.data["show_dock_icon"] = bool(self.data.get("show_dock_icon", True))
        self.data["self_talk_texts"] = _clean_self_talk_texts(self.data.get("self_talk_texts"))
        bubble_style = str(self.data.get("self_talk_bubble_style") or "")
        self.data["self_talk_bubble_style"] = bubble_style if bubble_style in SELF_TALK_BUBBLE_STYLES else DEFAULT_SELF_TALK_BUBBLE_STYLE
        if self.data.get("context_menu_template") not in {"legacy", "modern"}:
            self.data["context_menu_template"] = "modern"
        self.data["context_menu_layout"] = _clean_menu_layout_override(self.data.get("context_menu_layout"))
        self.data["context_menu_appearance"] = _clean_menu_appearance(self.data.get("context_menu_appearance"))
        self.data["menu_easter_egg"] = _clean_menu_easter_egg(self.data.get("menu_easter_egg"))
        self.data["character_profiles"] = _clean_character_profiles(self.data.get("character_profiles"))
        self.data["chat_always_on_top"] = bool(self.data.get("chat_always_on_top", False))
        self.data["dynamic_island"] = _clean_dynamic_island_data(self.data.get("dynamic_island"))
        try:
            opacity = int(self.data.get("modern_chat_background_opacity", 100))
        except (TypeError, ValueError):
            opacity = 100
        self.data["modern_chat_background_opacity"] = max(10, min(100, opacity))
        try:
            card_opacity = int(self.data.get("modern_chat_card_opacity", 84))
        except (TypeError, ValueError):
            card_opacity = 84
        self.data["modern_chat_card_opacity"] = max(10, min(100, card_opacity))

        # 点击音效 & 弹弓 & 物理力度归一化
        self.data["click_sound_enabled"] = bool(self.data.get("click_sound_enabled", True))
        self.data["click_sound_pack"] = _clean_click_sound_pack(self.data.get("click_sound_pack"))
        self.data["click_sound_volume"] = _float_or_default(self.data.get("click_sound_volume"), 0.70, 0.0, 1.0)
        self.data["slingshot_enabled"] = bool(self.data.get("slingshot_enabled", True))
        strength = physics_mod.normalize_throw_strength(str(self.data.get("throw_strength") or "standard"))
        self.data["throw_strength"] = strength
        # 闲置降帧（性能调研 §4.3）：开关默认关（灰度）；阈值夹到 [1, 3600] 秒
        # 终审 P1-3：必须用 _bool_or_default——bool("false") is True，字符串
        # 布尔（外部手改配置/旧版导出）会被误开；与其它布尔键同规。
        self.data["idle_low_fps_enabled"] = _bool_or_default(self.data.get("idle_low_fps_enabled"), False)
        # 上游 #60 系统通知开关：同规防字符串布尔误开（bool("false") is True）。
        self.data["system_notifications_enabled"] = _bool_or_default(self.data.get("system_notifications_enabled"), True)
        # 待办提醒：开关同规防字符串布尔误开；提前量钳到 [0, 60] 分钟（0=不提前）。
        self.data["todo_reminder_enabled"] = _bool_or_default(self.data.get("todo_reminder_enabled"), True)
        self.data["todo_reminder_lead_minutes"] = int(_float_or_default(self.data.get("todo_reminder_lead_minutes"), 5.0, 0.0, 60.0))
        # 黄金回旋 / 边缘探头：与其它布尔键同规，防手改字符串布尔误开。
        self.data["golden_spin_on_click"] = _bool_or_default(self.data.get("golden_spin_on_click"), False)
        self.data["golden_spin_direct"] = _bool_or_default(self.data.get("golden_spin_direct"), False)
        self.data["edge_probe_enabled"] = _bool_or_default(self.data.get("edge_probe_enabled"), False)
        self.data["agent_link"] = _clean_agent_link_data(self.data.get("agent_link"))
        self.data["work_briefing"] = normalize_work_briefing(self.data.get("work_briefing"))
        from .vscode_workspaces import normalize as normalize_vscode_workspaces  # 惰性：它依赖会话跳转模块

        self.data["vscode_workspaces"] = normalize_vscode_workspaces(self.data.get("vscode_workspaces"))
        self.data["notifications"] = normalize_notifications(self.data.get("notifications"))
        self.data["slack_watch"] = normalize_slack_watch(self.data.get("slack_watch"))
        self.data["work_notes"] = normalize_work_notes(self.data.get("work_notes"))
        self.data["personal"] = normalize_personal(self.data.get("personal"))
        self.data["vault_sync"] = normalize_vault_sync(self.data.get("vault_sync"))
        self.data["tts"] = normalize_tts(self.data.get("tts"))
        self.data["capture"] = normalize_capture(self.data.get("capture"))
        self.data["desktop_layout"] = normalize_desktop_layout(self.data.get("desktop_layout"))
        self.data["work_tickets"] = normalize_work_tickets(self.data.get("work_tickets"))
        self.data["memory_distill"] = normalize_memory_distill(self.data.get("memory_distill"))
        self.data["config_backup"] = config_backup.normalize(self.data.get("config_backup"))
        # 音乐关联 / 消费统计（#129 新增的 5 键）：此前没进归一化——手改成脏值后数值键会让设置页构造直接抛
        # ValueError（float('abc') 打死整个设置页），字符串布尔键被 bool() 误开
        # （bool('false') is True，歌词功能自己打开）。布尔走 _bool_or_default、
        # 数值夹回消费端可用区间，与其它键同规。
        self.data["music_lyric_enabled"] = _bool_or_default(self.data.get("music_lyric_enabled"), False)
        # 唱歌动画检测开关：同族漏网的第六个键（交付前审查 P2-b）——字符串
        # "false" 被 bool() 判真，用户明确关掉的开关会自己打开，与上面两键同规。
        self.data["music_sing_enabled"] = _bool_or_default(self.data.get("music_sing_enabled"), False)
        # 浏览器媒体会话开关：同族第七个键，同样走 _bool_or_default——
        # 字符串 "false" 被 bool() 判真会让用户明确关掉的否决自己失效。
        self.data["music_browser_media_enabled"] = _bool_or_default(
            self.data.get("music_browser_media_enabled"), False
        )
        # 持续静音判定时长：下限 1s（低于它就退回"瞬时静音即退出"的老问题），
        # 上限必须有——否则手改 1e9 会让唱歌状态永不退出。
        self.data["music_sing_grace_seconds"] = _float_or_default(
            self.data.get("music_sing_grace_seconds"), 6.0, 1.0, 3600.0
        )
        # 歌词提前量的区间与设置页滑块**同源**（music_lyric_controller 的常量），
        # 不再抄一份边界。惰性导入：config.py 顶层不引 Qt。
        from .music_lyric_controller import (
            LEAD_MAX_SECONDS,
            LEAD_MIN_SECONDS,
            LYRIC_LEAD_SECONDS,
        )
        self.data["music_lyric_lead_seconds"] = _float_or_default(
            self.data.get("music_lyric_lead_seconds"),
            LYRIC_LEAD_SECONDS,
            LEAD_MIN_SECONDS,
            LEAD_MAX_SECONDS,
        )
        # 歌词缓存条数上限：非数值回落默认（music_lyric.CACHE_LIMIT），
        # 负数/0 无意义，夹到至少 1 条。消费方是 music_lyric_controller 的取词
        # 线程（fetch_lyrics(cache_limit=...) → _prune_cache），不是摆设。
        self.data["music_lyric_cache_limit"] = int(
            _float_or_default(self.data.get("music_lyric_cache_limit"), 2000.0, 1.0, 100000.0)
        )
        prewarm = str(self.data.get("media_prewarm", "balanced") or "balanced").strip().lower()
        self.data["media_prewarm"] = prewarm if prewarm in {"full", "balanced", "minimal"} else "balanced"
        # 批10-A3：默认 32→8（预测式预热使能）；32 是批9 引入仅一天的旧默认，
        # 视为遗留值一并迁移（想调大可设 16/64 等非 32 值，32 本身被保留为迁移哨兵）。
        _ffb = _float_or_default(self.data.get("first_frame_cache_max_mb"), 8, 4, 64)
        self.data["first_frame_cache_max_mb"] = 8 if int(_ffb) == 32 else int(_ffb)
        # 批10-A1 预测式预热提前量：夹到 [200, 600] 毫秒（默认 350）。
        self.data["predict_prewarm_lead_ms"] = int(_float_or_default(self.data.get("predict_prewarm_lead_ms"), 350, 200, 600))
        # 批11-B1：ffmpeg 圈边界回收阈值（分钟）。0 = 关闭回收；否则夹到
        # [2, 120]（默认 10）。
        _ffr = _float_or_default(self.data.get("ffmpeg_recycle_minutes"), 10, 0, 120)
        self.data["ffmpeg_recycle_minutes"] = 0 if _ffr <= 0 else int(max(2.0, _ffr))
        # 设置页进程隔离：同规防字符串布尔误开；默认开（关掉 = 回退进程内设置页）。
        self.data["settings_process_isolation"] = _bool_or_default(self.data.get("settings_process_isolation"), True)
        self.data.update(_clean_collision_data(self.data))

    def get(self, key, default=None):
        return self.data.get(key, default)

    def character_alias(self, character_id: str) -> str:
        """用户自定义的角色显示名；未设置返回空串。"""
        aliases = self.data.get("character_aliases")
        if isinstance(aliases, dict):
            return str(aliases.get(character_id, "") or "").strip()
        return ""

    def set_character_alias(self, character_id: str, name: str) -> None:
        """设置角色显示名别名（最长 24 字符）；空名表示恢复默认。"""
        aliases = self.data.setdefault("character_aliases", {})
        if not isinstance(aliases, dict):
            aliases = {}
            self.data["character_aliases"] = aliases
        name = (name or "").strip()[:24]
        if name:
            aliases[character_id] = name
        else:
            aliases.pop(character_id, None)
        self.save()

    def character_display_name(self, character_id: str) -> str:
        """角色显示名：用户别名优先，未设置回退目录显示名（manifest name/角色 id）。

        展示给用户或注入 AI 提示（如识屏自我识别）的场合一律走本方法，
        不要直取 catalog.character_display_name 而绕过用户重命名。
        """
        return self.character_alias(character_id) or catalog.character_display_name(character_id)

    def character_profile(self, character_id: str) -> dict:
        """返回角色档案；不存在时返回空档案。"""
        profiles = self.data.get("character_profiles")
        if isinstance(profiles, dict):
            profile = profiles.get(str(character_id))
            if isinstance(profile, dict):
                return profile
        return {}

    def click_talk_bindings(self, character_id: str) -> dict:
        """返回某角色的点击动画台词绑定：{动画id: [台词, ...]}。"""
        profile = self.character_profile(character_id)
        bindings = profile.get("click_talk_bindings")
        return bindings if isinstance(bindings, dict) else {}

    def click_talk_texts_for(self, character_id: str, action_id: str) -> list[str]:
        """返回某点击动画绑定的台词；未绑定返回空列表。"""
        bindings = self.click_talk_bindings(character_id)
        texts = bindings.get(str(action_id))
        return texts if isinstance(texts, list) else []

    def set_click_talk_bindings(self, character_id: str, bindings: dict) -> None:
        """保存某角色的点击动画台词绑定并立即落盘。"""
        profiles = self.data.setdefault("character_profiles", {})
        if not isinstance(profiles, dict):
            profiles = {}
            self.data["character_profiles"] = profiles
        profile = profiles.setdefault(str(character_id), {})
        if not isinstance(profile, dict):
            profile = {}
            profiles[str(character_id)] = profile
        profile["click_talk_bindings"] = bindings
        self.data["character_profiles"] = _clean_character_profiles(profiles)
        self.save()

    def set(self, key, value):
        self.data[key] = value
        if key in {
            "playback_speed",
            "animation_gap_seconds",
            "self_talk_enabled",
            "self_talk_min_interval",
            "self_talk_max_interval",
            "self_talk_texts",
            "self_talk_duration_seconds",
            "self_talk_image_dir",
            "self_talk_image_scale",
            "self_talk_image_max_edge",
            "self_talk_image_chance",
            "bubble_text_scale",
            "self_talk_bubble_style",
            "self_talk_voice_precache_enabled",
            "context_menu_appearance",
            "context_menu_layout",
            "menu_easter_egg",
            "click_sound_enabled",
            "click_sound_pack",
            "click_sound_volume",
            "collision_sound_enabled",
            "collision_sound_volume",
            "slingshot_enabled",
            "throw_strength",
            "agent_link",
            "idle_low_fps_enabled",
            "media_prewarm",
            "first_frame_cache_max_mb",
            "predict_prewarm_lead_ms",
            "ffmpeg_recycle_minutes",
            "spawn_inherit_size",
            "spawn_smaller_than_main",
            "spawn_scale",
            "todo_reminder_enabled",
            "todo_reminder_lead_minutes",
            "music_sing_enabled",
            "music_sing_grace_seconds",
            "music_lyric_enabled",
            "music_lyric_lead_seconds",
            "music_lyric_cache_limit",
            "music_browser_media_enabled",
            "character_profiles",
            "chat_always_on_top",
            "dynamic_island",
            "ui_language",
            "notifications",
            "slack_watch",
            "work_notes",
            "personal",
            "vault_sync",
            "tts",
            "capture",
            "desktop_layout",
            "work_tickets",
            "memory_distill",
            "config_backup",
        }:
            self._normalize_pet_settings()

    def chat_settings(self):
        from .chat.models import ChatSettings

        return ChatSettings.from_dict(self.data.get("chat", {}))

    def resolve_api_key(self, provider):
        from .chat.models import SecretStore

        return SecretStore().get(provider.api_key_ref) or provider.api_key

    def resolve_mcp_servers(self, provider) -> list[dict]:
        """对话请求要挂的连接器（MCP 服务器）；没开或不适用时是空列表。"""
        from .chat.connectors import mcp_servers_for

        return mcp_servers_for(self.chat_settings(), provider)

    def resolve_client_tools(self, provider):
        """对话请求要带的本地工具（知识库）；没开、没有克隆或不适用时是 None。"""
        from .chat.knowledge_base import toolset_for

        return toolset_for(self.chat_settings(), provider, normalize_personal(self.get("personal"))["repo_dir"])

    def _redacted_data(self) -> dict:
        """深拷贝待写盘数据，并剔除 chat.providers 下的明文 API Key。

        keyring 不可用时（SecretStore.set 返回 False）设置对话框会把 key 放进
        provider.api_key 供本次运行使用；写盘时必须剔除，
        避免明文落盘——key 只保留在内存（self.data），重启需重输。
        ``vision_api_key`` 那一组设置已删（ADR 0016），加载时就丢掉了；这里照样剔除，多一道防线。
        """
        write_data = copy.deepcopy(self.data)
        chat = write_data.get("chat")
        if isinstance(chat, dict):
            providers = chat.get("providers")
            if isinstance(providers, dict):
                for provider in providers.values():
                    if isinstance(provider, dict):
                        provider.pop("api_key", None)
                        provider.pop("vision_api_key", None)
        return write_data

    @property
    def _last_good_path(self) -> Path:
        return self.path.with_name(f"{self.path.name}.bak")

    def _recover_from_last_good_copy(self) -> dict | None:
        """配置文件坏了或没了时退回 ``.bak``，并立刻写回原文件（免得下次重载又判一次损坏、
        也免得之后的保存把默认值写上去）。没有可用的 ``.bak`` 返回 None。"""
        backup = self._last_good_path
        raw = _read_json_dict(backup)
        if raw is None:
            return None
        _LOG.warning("配置文件损坏或丢失，已退回上一份完好配置: %s", backup)
        self.recovered_from = backup          # 日志初始化后由 app._setup_logging 补记一条
        try:
            self._disk_signature = _write_durably(self.path, backup.read_bytes())
            self._disk_intact = True
        except OSError as exc:
            _LOG.warning("写回上一份完好配置失败: %s (%s)", self.path, exc)
        return raw

    def _recover_from_github_backup(self) -> dict | None:
        """``.bak`` 也用不了时的最后一层：启动时按备份状态拉 GitHub 上那份（只管主配置）。"""
        if not getattr(self, "_startup_load", False) or self.instance_id:
            return None
        got = config_backup.recover_at_startup(self.dir)
        if got is None:
            return None
        data, source = got
        _LOG.warning("配置文件损坏，已从 %s 恢复", source)
        self.recovered_from = source          # 日志初始化后由 app._setup_logging 补记一条
        try:
            self._disk_signature = _write_durably(self.path, data)
            self._disk_intact = True
        except OSError as exc:
            _LOG.warning("写回 GitHub 备份失败: %s (%s)", self.path, exc)
        return json.loads(data.decode("utf-8"))

    def save(self, *, refresh: bool = True) -> bool:
        """把配置写入磁盘；成功返回 True，失败返回 False（并记录 warning）。

        写盘使用 _redacted_data() 的副本，self.data 本身不动，保证运行期
        key 在内存可见而不会明文落盘。
        全程拿着 ``write_lock``。盘上那份被别的进程写过就先并进来（``_pull``），读不到就不写。先把盘上那份完好配置
        留作 ``.bak``（``keep_last_good_copy``），再由 ``_write_durably`` 写临时文件、刷盘、
        替换（``atomic_replace_with_retry`` 骑过 Windows 读句柄造成的瞬时共享冲突；临时文件名
        带 PID，任何出口都清掉）。

        ``refresh=False``：改动已经当场生效、别处也不读这个键（比如岛的位置），主进程不用再跑
        一遍应用链。顺带并进了别的进程的改动时照样会跑。
        """
        try:
            self._normalize_pet_settings()
            self.dir.mkdir(parents=True, exist_ok=True)
            written = None
            with write_lock(self.path):
                # 锁只管得住肥鱼自己的进程；手改配置的编辑器不认它，所以替换前还是再看一眼
                for unless in (self.disk_changed, self.disk_changed, None):
                    if self.disk_changed() and not self._pull():
                        return False
                    snapshot = copy.deepcopy(self.data)
                    text = json.dumps({**self._redacted_data(), **self._foreign}, ensure_ascii=False, indent=2)
                    if self._disk_intact:
                        keep_last_good_copy(self.path)
                    # 与旧的 write_text 字节一致：文本模式按平台换行。半个 emoji 编不成 UTF-8：换成问号，
                    # 不能让一个字符挡住所有设置
                    payload = text.replace("\n", os.linesep).encode("utf-8", errors="replace")
                    written = _write_durably(self.path, payload, unless=unless)
                    if written is not None:
                        break
            self._disk_signature, self._synced = written, snapshot
            self._disk_intact = self._loaded = True
            self.refresh_due = self.refresh_due or refresh
        except (OSError, ValueError, TypeError) as exc:      # 后两个：某个值写不成 JSON
            logging.warning("保存配置失败: %s (%s)", self.path, exc)
            return False
        return True
