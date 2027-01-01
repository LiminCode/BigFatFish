# -*- coding: utf-8 -*-
"""把图变成页面：同一份页面代码（``page/`` 目录），两种交付方式。

- **离线快照** ``render()`` / ``write()``：外壳、样式、脚本、数据全部内联进一个 HTML 文件。不联网、不依赖肥鱼
  开着，``file://`` 直接能看。
- **本机服务** ``shell()`` / ``asset()`` / ``payload()``：外壳和脚本是不含数据的静态内容，数据由页面带着令牌
  向 ``/api/graph`` 要（路由在 ``routes.py``）。

界面文字从字表取好一起交给页面，所以页面跟着肥鱼的界面语言走。
"""
from __future__ import annotations

import functools
import hashlib
import json
import os
import re
from pathlib import Path

from .. import github_check
from ..i18n import current_language
from ..theme_tokens import tokens_css
from .sources import L

PAGE_DIR = Path(__file__).with_name("page")
OUT_SUBDIR, PAGE_NAME = "panorama", "panorama.html"     # 离线快照：数据目录下的这个文件夹、这个文件
DATA_NAME = "PANORAMA_DATA"                     # 快照里嵌数据的那个变量名（boot.js 认它）
STYLE_LINK = ('<link rel="stylesheet" href="/tokens.css">\n<link rel="stylesheet" href="/app.css">\n'
              '<link rel="stylesheet" href="/activity.css">')
#: 不是文件、现算出来的静态内容：名字 → 生成函数。``tokens.css`` 是和 Qt 共用的那张颜色令牌表（见 ``theme_tokens``）。
GENERATED = {"tokens.css": tokens_css}
STYLES = ("tokens.css", "app.css", "activity.css")   # 顺序即层叠顺序：令牌在前，页面样式在后；时间轴的样式两张页面共用
SCRIPT_TAGS = '<script type="module" src="/boot.js"></script>'
#: 报告页（``/report/<名字>``，见 ``reports.py``）：自己的外壳、样式和入口模块；``util.js`` / ``client.js`` 和配置全景共用。
#: 报告页没有离线快照，所以这几个模块不进 ``MODULES``（``report.js`` 是会自己跑起来的入口，不能拼进全景的脚本里）。
REPORT_SHELL = "report.html"
REPORT_STYLES = ("tokens.css", "report.css", "activity.css")
REPORT_MODULES = ("util.js", "client.js", "items.js", "report.js")
REPORT_SCRIPT_TAG = '<script type="module" src="/report.js"></script>'
#: 笔记页（``/report/work_notes`` / ``/report/slack_watch``，见 ``notes.py``）：同一条数据路、另一套外壳和模块。
NOTES_SHELL = "notes.html"
NOTES_STYLES = ("tokens.css", "notes.css")
NOTES_MODULES = ("util.js", "client.js", "notelist.js", "notes.js")
NOTES_SCRIPT_TAG = '<script type="module" src="/notes.js"></script>'
#: 复习页（``/report/review``，见 ``reports.review_page``）：一次一张卡，同一条数据路、自己的外壳和模块。
REVIEW_SHELL = "review.html"
REVIEW_STYLES = ("tokens.css", "review.css")
REVIEW_MODULES = ("util.js", "client.js", "player.js", "review.js")        # player.js：卡上「朗读」的那个播放器
REVIEW_SCRIPT_TAG = '<script type="module" src="/review.js"></script>'
#: 会话看板（``/report/sessions``，见 ``sessions.py``）：所有对话一张表、在页面上清点，同一条数据路、自己的外壳和模块。
SESSIONS_SHELL = "sessions.html"
SESSIONS_STYLES = ("tokens.css", "sessions.css")
SESSIONS_MODULES = ("util.js", "client.js", "motion.js", "theme.js", "sessions.js")     # 动效闸门、明暗钮：和配置全景共用
SESSIONS_SCRIPT_TAG = '<script type="module" src="/sessions.js"></script>'
#: 朗读页（``/report/reading``，见 ``reading_page.py``）：收件箱、朗读库、占用；播放器（``player.js``）和复习页共用。
READING_SHELL = "reading.html"
READING_STYLES = ("tokens.css", "reading.css")
READING_MODULES = ("util.js", "client.js", "player.js", "reading.js")
READING_SCRIPT_TAG = '<script type="module" src="/reading.js"></script>'
#: 工单页（``/report/work_tickets``，见 ``tickets.py``）：Jira 里我这个 sprint 的工单 + 笔记 + 对话，只展示。明暗钮和看板共用。
TICKETS_SHELL = "tickets.html"
TICKETS_STYLES = ("tokens.css", "tickets.css")
TICKETS_MODULES = ("util.js", "client.js", "theme.js", "tickets.js")
TICKETS_SCRIPT_TAG = '<script type="module" src="/tickets.js"></script>'
#: 报告类页面的种类 → （外壳文件, 它的 script 标签）。provider 函数的 ``page`` 属性选哪一种（没有就是 report）。
PAGE_SHELLS = {"report": (REPORT_SHELL, REPORT_SCRIPT_TAG), "notes": (NOTES_SHELL, NOTES_SCRIPT_TAG),
               "review": (REVIEW_SHELL, REVIEW_SCRIPT_TAG), "sessions": (SESSIONS_SHELL, SESSIONS_SCRIPT_TAG),
               "reading": (READING_SHELL, READING_SCRIPT_TAG), "tickets": (TICKETS_SHELL, TICKETS_SCRIPT_TAG)}
#: 页面脚本的原生模块，**按依赖顺序**：被 import 的排在前面，入口 ``boot.js`` 在最后。
#: 本机服务把它们一个个发出去，浏览器按 import 自己装配；离线快照没法这样（``file://`` 页面加载不了模块），
#: 所以 ``bundle()`` 按这个顺序把它们拼成一段普通脚本。加模块就在这里登记。
MODULES = ("util.js", "layout.js", "roads.js", "draw.js", "viewer.js", "memory.js", "form.js", "settings.js", "repair.js", "instructions.js",
           "client.js", "timeline.js", "motion.js", "theme.js", "zoom.js", "interact.js", "app.js", "boot.js")
#: 本机服务发的静态文件：名字 → 内容类型。**都不含用户数据**，所以不要令牌。
ASSETS = {**{name: "text/css; charset=utf-8"
             for name in STYLES + REPORT_STYLES + NOTES_STYLES + REVIEW_STYLES + SESSIONS_STYLES + READING_STYLES + TICKETS_STYLES},
          **{name: "text/javascript; charset=utf-8"
             for name in (MODULES + REPORT_MODULES + NOTES_MODULES + REVIEW_MODULES + SESSIONS_MODULES + READING_MODULES
                          + TICKETS_MODULES)},
          # 开在 --app 窗口里的页面：浏览器拿页面图标当任务栏图标（没有就是一个地球）。一扇窗一张，底色各不相同
          **{f"{name}-icon.svg": "image/svg+xml" for name in ("sessions", "panorama", "briefing", "personal", "notes", "slack", "review", "activity",
                                                           "reading", "tickets")}}
#: 全景图自己那一页的图标，和外壳里写着它的那一行（离线快照是一个文件，没有 ``/panorama-icon.svg``：``render`` 把这行去掉）
MAIN_ICON = "panorama-icon.svg"
ICON_LINK = '<link rel="icon" type="image/svg+xml" href="/%s">'
# 模块里只许这两种写法，bundle() 才拼得起来：整行的具名 import，和顶层声明前的 export。
_IMPORT_LINE = re.compile(r"^import \{\w+(?:, \w+)*\} from '\./[a-z]+\.js';\n", re.M)
_EXPORT_PREFIX = re.compile(r"^export (?=(?:function|const) )", re.M)
_LEFTOVER = re.compile(r"^\s*(?:import|export)\b", re.M)
PAGE_KEYS = ("title", "search_placeholder", "motion_on", "motion_off", "motion_tip", "sessions_theme_dark", "sessions_theme_light", "theme_tip", "zoom_in", "zoom_out", "zoom_reset", "zoom_tip", "help_title", "help_text", "quests_title", "no_quests",
             "uses", "used_by", "open_vscode", "copy_path", "copied", "settings_at", "settings_hint", "footer", "pending",
             "lost", "view", "view_needs_service", "viewer_close", "viewer_loading", "viewer_failed", "viewer_empty",
             "viewer_truncated", "viewer_managed", "viewer_more", "viewer_binary", "memory_button", "memory_title", "memory_global",
             "memory_project", "memory_own", "memory_none", "memory_only_flagged", "memory_all", "memory_note", "memory_count",
             "memory_truncated", "memory_empty",
             "instr_button", "instr_title", "instr_note", "instr_search", "instr_loading", "instr_unavailable", "instr_needs_service",
             "instr_empty", "instr_no_hits", "instr_origin_user", "instr_origin_import", "instr_origin_rule", "instr_state_missing",
             "instr_state_not_text", "instr_state_repeat", "instr_real", "instr_paths", "instr_sections", "instr_lines", "instr_count",
             "instr_hits", "instr_more_hits", "instr_show", "instr_hide", "instr_truncated", "instr_list_truncated",
             "instr_loaded", "instr_not_loaded", "instr_loads_title", "instr_loads_off", "instr_loads_none", "instr_loads_files",
             "instr_session_show", "instr_from", "instr_reason_session_start", "instr_reason_include", "instr_reason_nested_traversal",
             "instr_reason_path_glob_match", "instr_reason_compact", "instr_hook", "instr_hook_confirm_win", "instr_hook_confirm_wsl",
             "instr_hook_working", "instr_hook_installed", "instr_hook_pending", "instr_hook_failed", "instr_hook_lost",
             "timeline_newtab", "timeline_failed", "folder_inside", "settings_open", "settings_needs_service", "settings_failed", "settings_unsaved",
             "repair", "repair_confirm_win", "repair_confirm_wsl", "repair_working", "repair_installed", "repair_pending",
             "repair_failed", "repair_lost", "action_needs_service",
             "check", "check_working", "check_checked", "check_failed", "check_busy", "check_missing",
             "sync", "sync_confirm_win", "sync_working", "sync_synced", "sync_noop", "sync_conflict", "sync_blocked", "sync_failed",
             "sync_busy", "sync_missing", "activity", "activity_working", "activity_opened", "activity_failed",
               "open_page", "open_page_working", "open_page_opened", "open_page_failed",
             "organize", "organize_working", "organize_started", "organize_busy", "organize_empty", "organize_missing",
             "organize_failed", "organize_lost", "voice_check", "voice_check_working", "voice_check_checked", "voice_check_failed",
             "voice_check_busy", *(f"{words}{suffix}" for words in ("layout_save", "layout_add", "layout_restore")
               for suffix in ("", "_working", "_started", "_busy", "_failed", "_lost")),
             "layout_save_confirm_win", "layout_restore_empty",
             *(f"service_add{suffix}" for suffix in ("", "_working", "_added", "_missing", "_failed", "_lost")),
             *(f"service_delete{suffix}" for suffix in ("", "_confirm_win", "_working", "_deleted", "_in_use", "_missing", "_failed", "_lost")),
             "review_open", "review_open_working", "review_open_opened", "review_open_failed",
             "flow_title", "list_count", "list_filter", "expand_all", "collapse_all", "ago_now", "ago_minutes", "ago_hours", "ago_days", "gutter_tip",
             *("form_" + key for key in (
                 "saving", "saved", "stale", "invalid", "busy", "unavailable", "failed", "lost", "save", "revert", "restore_builtin",
                 "using_builtin", "dirty", "custom", "custom_label", "help", "advanced", "err_unknown", "err_type", "err_not_a_choice",
                 "err_rejected", "err_out_of_range", "err_bad_secret", "add_row", "delete_row",
                 "secret_saved", "secret_saved_plain", "secret_none", "secret_placeholder", "secret_failed",
                 "err_one_way", "err_empty_text", "err_bad_url", "gone",
                 *(f"check_service{suffix}" for suffix in ("", "_working", "_busy", "_failed", "_works", "_refused")),
                 *(f"check_vault{suffix}" for suffix in ("", "_working", "_busy", "_failed", *(f"_{s}" for s in github_check.STATES))),
                 "preview", "preview_working", "preview_played", "preview_missing", "preview_failed",
                 *(f"{pick}{suffix}" for pick in ("pick_island_icon", "pick_chat_background")
                   for suffix in ("", "_working", "_cancelled", "_unusable", "_busy", "_failed")),
                 *(f"open_island_icons{suffix}" for suffix in ("", "_working", "_opened", "_failed")))))
#: 报告页自己的几句界面文字（随数据一起给：外壳是公开的静态文件，只带标题和「连接断了」）
REPORT_KEYS = ("report_lost", "report_unavailable", "report_action_started", "report_action_busy", "report_action_failed",
               "report_action_lost", "report_sections", "report_filters", "report_filter_all", "report_filter_p3",
               "report_filter_p2", "report_filter_p1", "report_filter_bug", "report_filter_upd", "report_hide_done",
               "report_items", "report_untitled", "report_fold", "report_trace", "report_done", "report_action_opened",
               "report_compose_empty")
#: 笔记页的界面文字（计数片、筛选片、详情里的字、按钮、动作的回答）；副按钮沿用报告页那几句
NOTES_KEYS = ("report_lost", "report_action_started", "report_action_busy", "report_action_failed", "report_action_opened",
              "report_action_lost", "notes_unavailable", "notes_count_open", "notes_count_due", "notes_count_busy", "notes_count_done",
              "notes_filter_all", "notes_filter_open", "notes_filter_due", "notes_filter_busy", "notes_filter_done", "notes_search",
              "notes_select", "notes_original", "notes_busy", "notes_busy_short", "notes_no_summary", "notes_remind", "notes_overdue",
              "notes_done_mark", "notes_kind_slack", "notes_kind_jira", "notes_kind_confluence", "notes_kind_link", "notes_kind_text",
              "notes_btn_link", "notes_btn_obsidian", "notes_btn_resummarize", "notes_btn_done", "notes_btn_delete", "notes_btn_push",
              "notes_btn_folder", "notes_btn_settings", "notes_snooze", "notes_snooze_hour", "notes_snooze_three", "notes_snooze_tomorrow",
              "notes_confirm_delete", "notes_saved", "notes_empty_text", "notes_failed", "notes_started", "notes_opened",
              "notes_folder_opened", "notes_no_link", "notes_missing", "notes_lost",
              "notes_watch_last", "notes_watch_found", "notes_watch_next", "notes_watch_never", "notes_watch_busy", "notes_catchup_new")
#: 复习页的界面文字（卡片上的字、三个回答之后的那句、推送按钮和它的回答）
REVIEW_KEYS = ("report_lost", "report_action_lost", "review_left", "review_show", "review_points", "review_words", "review_counts", "review_push",
               "review_keys", "review_graded", "review_busy", "review_missing", "review_failed", "review_flush_started",
               "review_flush_busy", "review_flush_empty", "review_flush_missing")
#: 「朗读」和播放器的几句话：复习卡上的那一条和朗读页共用
LISTEN_KEYS = ("reading_listen", "reading_starting", "reading_generating", "reading_loading", "reading_started", "reading_busy",
               "reading_missing", "reading_failed", "reading_load_failed", "reading_too_large", "reading_gone", "reading_speed")
REVIEW_KEYS += LISTEN_KEYS
#: 朗读页的界面文字（两个小标题、按钮、取消的回答）
READING_KEYS = ("report_lost", "report_action_lost", *LISTEN_KEYS, "reading_inbox_title", "reading_library_title",
                "reading_storage_title", "reading_play", "reading_cancel", "reading_stopping", "reading_idle", "reading_settings",
                "reading_now")
#: 会话看板的界面文字（表头、按钮、行里的字、动作的回答）；「多久前」那几句和配置全景共用
SESSIONS_KEYS = ("report_lost", "report_action_lost", "ago_now", "ago_minutes", "ago_hours", "ago_days",
                 "sessions_total", "sessions_tabs", "sessions_search", "sessions_rescan", "sessions_scanned", "sessions_wsl_failed",
                 "sessions_all", "sessions_open", "sessions_done", "sessions_park", "sessions_keep", "sessions_until",
                 "sessions_note_add", "sessions_note_label", "sessions_prompt_label",
                 "sessions_f_host", "sessions_f_side", "sessions_f_phase", "sessions_f_tab", "sessions_f_run", "sessions_f_wait", "sessions_f_rest", "sessions_f_off", "sessions_f_other", "sessions_f_tab_open", "sessions_f_tab_closed", "sessions_f_clear", "sessions_reply_label", "sessions_reply_colon", "sessions_note_placeholder", "sessions_note_save", "sessions_note_cancel",
                 "sessions_all_done", "sessions_confirm_all", "sessions_empty", "sessions_no_match", "sessions_tab_open",
                 "sessions_copy", "sessions_copied", "sessions_d_prompt", "sessions_d_cwd", "sessions_d_branch", "sessions_d_workspace",
                 "sessions_d_store", "sessions_d_resume", "sessions_act_done", "sessions_act_started", "sessions_act_missing",
                 "sessions_act_saved", "sessions_act_failed", "sessions_act_unreadable", "sessions_next", "sessions_next_go", "sessions_next_tip",
                 "sessions_theme_dark", "sessions_theme_light", "sessions_theme_tip",
                 "sessions_fav", "sessions_unfav", "sessions_fav_mark")
#: 工单页的界面文字（顶栏、sprint 那一条、筛选、行里的字、展开的那一块、动作的回答）；明暗钮和「多久前」沿用看板 / 全景的
TICKETS_KEYS = ("report_lost", "report_action_lost", "ago_now", "ago_minutes", "ago_hours", "ago_days",
                "sessions_theme_dark", "sessions_theme_light", "sessions_theme_tip",
                "tickets_counts", "tickets_search", "tickets_refresh", "tickets_refreshing", "tickets_refresh_failed",
                "tickets_days_left", "tickets_sprint_closed", "tickets_time_gone", "tickets_bucket_done", "tickets_bucket_doing",
                "tickets_bucket_todo", "tickets_points", "tickets_points_one", "tickets_f_status", "tickets_f_notes",
                "tickets_f_sessions", "tickets_f_clear", "tickets_notes_word", "tickets_sessions_word", "tickets_notes_title",
                "tickets_notes_none", "tickets_notes_more", "tickets_hits", "tickets_sessions_title", "tickets_sessions_none",
                "tickets_open_note", "tickets_open_session", "tickets_open_jira", "tickets_not_mine", "tickets_epic",
                "tickets_stale", "tickets_truncated", "tickets_foot", "tickets_settings", "tickets_empty", "tickets_no_match",
                "tickets_jump_started", "tickets_jump_missing", "tickets_report", "tickets_report_tip", "tickets_group_progress",
                "tickets_fold")
PAGE_STRING_KEYS = {"report": REPORT_KEYS, "notes": NOTES_KEYS, "review": REVIEW_KEYS, "sessions": SESSIONS_KEYS,
                    "reading": READING_KEYS, "tickets": TICKETS_KEYS}
NODE_STATE_KEYS = ("live", "ok", "warn", "bad", "unknown", "off", "info")
EDGE_STATE_KEYS = ("live", "ok", "warn", "broken", "unknown", "off")


def page_strings() -> dict:
    strings = {key: L(f"ui.{key}") for key in PAGE_KEYS}
    strings["state"] = {key: L(f"state.{key}") for key in NODE_STATE_KEYS}
    strings["edge_state"] = {key: L(f"edge_state.{key}") for key in EDGE_STATE_KEYS}
    return strings


def summary(graph: dict) -> str:
    meta = graph.get("meta") or {}
    timing = meta.get("timing") or {}
    counts = {"time": meta.get("taken_at", ""), "nodes": len(graph.get("nodes") or []), "edges": len(graph.get("edges") or []),
              "win": timing.get("windows_s", "?")}
    if "wsl_s" in timing:
        return L("ui.summary", wsl=timing["wsl_s"], **counts)
    return L("ui.summary_windows_only", **counts)


def _language() -> str:
    return "zh-CN" if current_language() == "zh" else "en"


def page_data(graph: dict, *, revision: int = 0, theme: str = "dark", goto: dict | None = None) -> dict:
    """页面拿到的那一份：图 + 界面文字 + 摘要 + 语言与标题。``revision`` 每发布一次加一，页面靠它知道数据换了。
    ``theme``：肥鱼的明暗，页面上没点过「浅色 / 深色」时用它；离线快照不知道，按深色。
    ``goto``：``{"id", "to"}``，请已经开着的那一页翻到某一组设置（``client.js`` 的 follow：编号没见过才翻）。"""
    return {**graph, "strings": page_strings(), "meta": {**(graph.get("meta") or {}), "summary": summary(graph)},
            "page": {"lang": _language(), "title": L("ui.window_title"), "code": code_stamp(), "theme": theme,
                     **({"goto": goto} if goto else {})}, "revision": revision}


def payload(graph: dict, *, revision: int = 0, theme: str = "dark", goto: dict | None = None) -> bytes:
    """``/api/graph`` 的响应正文。"""
    return json.dumps(page_data(graph, revision=revision, theme=theme, goto=goto), ensure_ascii=False,
                      separators=(",", ":")).encode("utf-8")


def asset(name: str) -> bytes:
    """一份静态内容：``page/`` 下的文件，或 ``GENERATED`` 里现算的；只认 ``ASSETS`` 里登记的名字。"""
    if name not in ASSETS:
        raise KeyError(name)
    if name in GENERATED:
        return GENERATED[name]().encode("utf-8")
    return (PAGE_DIR / name).read_bytes()


@functools.lru_cache(maxsize=1)
def code_stamp() -> str:
    """页面文件（外壳、样式、脚本）的指纹，每个进程算一次。肥鱼更新后重启，还开着的页面靠它知道自己的脚本旧了（``client.js`` 的 follow）。"""
    digest = hashlib.sha256()
    for path in sorted(PAGE_DIR.iterdir()):
        if path.is_file():
            digest.update(path.name.encode("utf-8") + b"\0" + path.read_bytes())
    return digest.hexdigest()[:12]


def bundle(names: tuple[str, ...] = MODULES) -> str:
    """把模块按顺序拼成一段普通脚本：去掉 import 行和 ``export`` 前缀，所有顶层名字落在同一个作用域里。

    这不是通用的打包器，只认 ``_IMPORT_LINE`` / ``_EXPORT_PREFIX`` 那两种写法；模块里出现别的 import / export
    写法（默认导出、改名、``import *``、跨行）就报错，而不是悄悄拼出一段坏脚本。
    """
    parts = []
    for name in names:
        text = _EXPORT_PREFIX.sub("", _IMPORT_LINE.sub("", _text(name).replace("\r\n", "\n")))
        if _LEFTOVER.search(text):
            raise RuntimeError(f"panorama module {name} uses an import/export form the bundler does not handle")
        parts.append(text)
    return "\n".join(parts)


def report_payload(report: dict, *, revision: int = 0, page: str = "report", goto: dict | None = None) -> bytes:
    """报告页 / 笔记页向 ``/api/report/<名字>`` 要到的那份：provider 给的字典 + 编号 + 页面信息 + 那种页面自己的几句界面文字。
    ``goto``：请已经开着的那一页翻到某一条（见 ``page_data``）。"""
    data = {"revision": revision,
            "page": {"lang": _language(), "title": report_window_title(str(report.get("title") or "")),
                     "code": code_stamp(), **({"goto": goto} if goto else {})},
            "report": report, "strings": {key: L(f"ui.{key}") for key in PAGE_STRING_KEYS.get(page, REPORT_KEYS)}}
    return json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def report_window_title(title: str) -> str:
    """报告页的窗口标题（页面拿到数据后设的 ``document.title``）：「<报告名> · 大肥鱼」。肥鱼按它找看板的应用窗口。"""
    return L("ui.report_window_title", title=title)


def own_window(build, icon: str, title):
    """给一个报告 provider 标上：开在自己的应用窗口里（``window``）、用哪张图标（``icon``，``ASSETS`` 里登记的）、窗口标题怎么来。
    ``title()`` 给报告名，和 provider 数据里的 ``title`` 是同一句：肥鱼按窗口标题认出已经开着的那扇（``service``）。返回 ``build``。"""
    build.window, build.icon = "app", icon
    build.window_title = lambda: report_window_title(title())
    return build


def window_title() -> str:
    """全景图那一页的窗口标题（外壳里写的、页面拿到数据后设的都是这句）：肥鱼按它找全景图的应用窗口。"""
    return L("ui.window_title")


def report_shell(page: str = "report", *, icon: str = "", title: str = "") -> str:
    """报告页 / 笔记页的外壳：公开的静态文件，没有数据，只有结构、语言、临时标题（页面拿到数据后再换）和「正在重连」「接不上了」那两句话。
    ``page`` 是 ``PAGE_SHELLS`` 里的一种；不认识的当 report。
    ``icon``：这份报告自己的页面图标（provider 的 ``icon``，``ASSETS`` 里登记过的才认）。外壳是几份报告共用的，
    所以图标不写死在文件里，按报告写进去；外壳自己已经带了图标的（看板）不再写第二遍。
    ``title``：这份报告的窗口标题。数据可能要等几秒，标题先对上，这期间再点一次才认得出这扇窗；不给就是一句通用的。"""
    shell_name, script_tag = PAGE_SHELLS.get(page, PAGE_SHELLS["report"])
    page = (PAGE_DIR / shell_name).read_text(encoding="utf-8")
    if script_tag not in page:
        raise RuntimeError("report shell lost its script tag")
    if icon in ASSETS and icon.endswith(".svg") and 'rel="icon"' not in page:
        page = page.replace("</head>", ICON_LINK % icon + "\n</head>", 1)
    return page.replace("__LANG__", _language()).replace(
        "__TITLE__", _html(title or L("ui.report_shell_title"))).replace("__LOST__", _html(L("ui.report_lost"))).replace("__RETRY__", _html(L("ui.reconnecting")))


def shell() -> str:
    """本机服务发的页面外壳：没有数据，只有结构、语言、标题和「正在重连」「接不上了」那两句话。"""
    page = (PAGE_DIR / "shell.html").read_text(encoding="utf-8")
    if STYLE_LINK not in page or SCRIPT_TAGS not in page:
        raise RuntimeError("panorama shell lost its style or script tags")
    return page.replace("__LANG__", _language()).replace("__TITLE__", _html(L("ui.window_title"))).replace(
        "__LOST__", _html(L("ui.lost"))).replace("__RETRY__", _html(L("ui.reconnecting")))


def render(graph: dict) -> str:
    """图 → 自带一切的整页 HTML（离线快照）。

    数据里的 ``<`` 全部转义掉：嵌进 ``<script>`` 的数据里出现 ``</script>`` 会把脚本截断，``<!-- <script`` 会让它关不上。
    """
    data = json.dumps(page_data(graph), ensure_ascii=False).replace("<", "\\u003c")
    script = f"<script>\nconst {DATA_NAME} = {data};\n{bundle()}</script>"
    styles = "".join(_text(name) for name in STYLES)
    page = shell().replace(ICON_LINK % MAIN_ICON + "\n", "")        # 快照是一个文件：那张图标在它那儿不存在
    return page.replace(STYLE_LINK, f"<style>\n{styles}</style>").replace(SCRIPT_TAGS, script)


def write(graph: dict, out_dir: str | Path) -> Path:
    """写到 ``<out_dir>/panorama.html``（先写临时文件再替换：浏览器正好在重读时不会读到半个文件）。"""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / PAGE_NAME
    temp = target.with_suffix(f".{os.getpid()}.tmp")        # 带进程号：命令行入口可能和肥鱼同时在写
    temp.write_text(render(graph), encoding="utf-8")
    os.replace(temp, target)
    return target


def _text(name: str) -> str:
    return asset(name).decode("utf-8")


def _html(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")
