# -*- coding: utf-8 -*-
"""工单页的纯逻辑（零 Qt、不起进程、不联网）：设置的归一化、给 WSL 那一小段的请求、把它的回答排成页面要的样子。

工单页（``/report/work_tickets``，ADR 0038）只做展示：Jira 里「我在这个 sprint 的工单」是实时取的，每张工单旁边带上
工作知识库里提到它的笔记，和标题 / 分支里带着这个工单号的 Claude 对话。取数在 WSL 里（``work_tickets_agent.py``），
这里不碰凭据。

**每个字段只有一个主人**：状态、sprint、点数是 Jira 的，这里只读不存；笔记是工作知识库的；对话是会话看板的。
这里不落盘任何东西——关掉页面，这些数据就只在它们各自的家里。
"""
from __future__ import annotations

import datetime as dt
import re
from typing import Any
from urllib.parse import urlsplit

CONFIG_KEY = "work_tickets"
#: 默认查什么：我名下、在进行中的 sprint 里的工单。不用知道 sprint 的编号
DEFAULT_JQL = "assignee = currentUser() AND sprint in openSprints() ORDER BY key DESC"
#: 工作知识库在 WSL 里的克隆（和配置全景探的是同一个：``panorama.probes.WORK_CLONE``）
DEFAULT_REPO = "~/Github/AI-Base-Memory"
DEFAULT_CREDENTIAL_FILE = "~/.netrc"
#: Jira Cloud 上 Sprint 字段最常见的编号；各站点不一样，所以是一项设置
DEFAULT_SPRINT_FIELD = "customfield_10020"
REFRESH_RANGE = (30, 3600)          # 页面开着时隔多少秒再取一次
DEFAULT_REFRESH = 120
JQL_MAX = 500
PATH_MAX = 300
BUCKETS = ("doing", "todo", "done")  # 页面上的三种颜色，也是排序：在做的在前
_FIELD_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,39}$")
_FOLDER_BAD = re.compile(r"[:\\*?\[\]]")
_KEY_NUMBER = re.compile(r"-(\d+)$")


def normalize_site(value: Any) -> str:
    """Jira 站点的地址：只收 ``https://主机``（不带路径、账号、查询）；别的一律当没填。"""
    text = str(value or "").strip().rstrip("/")
    try:
        parts = urlsplit(text)
    except ValueError:
        return ""
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password or parts.path or parts.query or parts.fragment:
        return ""
    return f"https://{parts.netloc.lower()}"


def one_line(value: Any, limit: int, default: str = "") -> str:
    """文本设置：只留第一行、去掉首尾空白、截到 ``limit`` 个字；空了就是 ``default``。行里面的空白照原样（JQL 是用户自己写的）。"""
    lines = str(value or "").strip().splitlines()
    return (lines[0].strip()[:limit] if lines else "") or default


def _field(value: Any, default: str) -> str:
    text = str(value or "").strip()
    return text if _FIELD_RE.match(text) else default


def normalize_lines(value: Any, *, limit: int = 20, width: int = 80) -> list[str]:
    """一行一个的列表：去空白、去重（保留先后）、去空行。"""
    out: list[str] = []
    for item in value if isinstance(value, (list, tuple)) else []:
        text = " ".join(str(item or "").split())[:width]
        if text and text not in out:
            out.append(text)
    return out[:limit]


def normalize_folders(value: Any) -> list[str]:
    """笔记只在哪几个文件夹里找：仓库里的相对路径，不许 ``..``、通配符、开头的 ``-``。"""
    out = []
    for item in normalize_lines(value, width=200):
        folder = item.strip("/")
        if folder and not folder.startswith("-") and not _FOLDER_BAD.search(folder) and ".." not in folder.split("/"):
            if folder not in out:
                out.append(folder)
    return out


def normalize(raw: Any) -> dict:
    """功能自己的归一化：读、默认值、写入校验都靠它（``settings_table`` 的这一组绑着它）。"""
    raw = raw if isinstance(raw, dict) else {}
    try:
        refresh = int(raw.get("refresh_seconds", DEFAULT_REFRESH))
    except (TypeError, ValueError):
        refresh = DEFAULT_REFRESH
    return {
        "enabled": raw.get("enabled") is True,
        "site": normalize_site(raw.get("site")),
        "credential_file": one_line(raw.get("credential_file"), PATH_MAX, DEFAULT_CREDENTIAL_FILE),
        "credential_section": one_line(raw.get("credential_section"), 120),
        "jql": one_line(raw.get("jql"), JQL_MAX, DEFAULT_JQL),
        "sprint_field": _field(raw.get("sprint_field"), DEFAULT_SPRINT_FIELD),
        "points_field": _field(raw.get("points_field"), ""),
        "done_statuses": normalize_lines(raw.get("done_statuses")),
        "repo_dir": one_line(raw.get("repo_dir"), PATH_MAX, DEFAULT_REPO),
        "note_folders": normalize_folders(raw.get("note_folders")),
        "report_folders": normalize_folders(raw.get("report_folders")),
        "refresh_seconds": max(REFRESH_RANGE[0], min(REFRESH_RANGE[1], refresh)),
    }


def request(settings: dict, *, timeout: float = 20.0) -> dict:
    """给 ``work_tickets_agent`` 的请求（``settings`` 是 ``normalize`` 过的）。"""
    return {"site": settings["site"], "jql": settings["jql"], "sprint_field": settings["sprint_field"],
            "points_field": settings["points_field"], "credential_file": settings["credential_file"],
            "credential_section": settings["credential_section"], "repo": settings["repo_dir"],
            "folders": list(settings["note_folders"]), "report_folders": list(settings["report_folders"]), "timeout": timeout}


# ───────────────────────── 回答 → 页面 ─────────────────────────

def bucket_of(status: str, category: str, done_statuses: list[str]) -> str:
    """一张工单算哪一种：``done`` / ``doing`` / ``todo``。

    没填「哪些状态算完成」就照 Jira 自己的分类（``done`` / ``new`` / 其余）。填了就只认名单里的状态算完成——有的站点把
    「测试中」也归在 Jira 的完成类里，那种工单在这里算「在做」。"""
    if done_statuses:
        if status.casefold() in {name.casefold() for name in done_statuses}:
            return "done"
        return "todo" if category == "new" else "doing"
    return "done" if category == "done" else "todo" if category == "new" else "doing"


def _key_order(key: str) -> tuple:
    found = _KEY_NUMBER.search(key)
    return (key[: found.start()] if found else key, -(int(found.group(1)) if found else 0))


def _day(text: str) -> dt.date | None:
    """Jira 的时间（``2026-01-05T08:00:00.000Z`` / ``…+0000``）→ 本机时区里的那一天。"""
    value = str(text or "").strip()
    if not value:
        return None
    value = re.sub(r"([+-]\d{2})(\d{2})$", r"\1:\2", value.replace("Z", "+00:00"))
    try:
        when = dt.datetime.fromisoformat(value)
    except ValueError:
        return None
    return when.astimezone().date() if when.tzinfo else when.date()


def pick_sprint(issues: list[dict], today: dt.date) -> dict | None:
    """这些工单主要在哪个 sprint：进行中的里面工单最多的那个；没有进行中的就取出现最多的。"""
    seen: dict = {}
    for issue in issues:
        for sprint in issue.get("sprints") or []:
            entry = seen.setdefault(sprint.get("id"), {"sprint": sprint, "n": 0})
            entry["n"] += 1
    if not seen:
        return None
    best = max(seen.values(), key=lambda entry: (str(entry["sprint"].get("state")) == "active", entry["n"]))["sprint"]
    start, end = _day(best.get("start")), _day(best.get("end"))
    out = {"name": str(best.get("name") or ""), "state": str(best.get("state") or ""),
           "start": start.isoformat() if start else "", "end": end.isoformat() if end else "",
           "days_total": 0, "days_gone": 0, "days_left": 0}
    if start and end and end >= start:
        total = (end - start).days
        out.update(days_total=total, days_gone=max(0, min(total, (today - start).days)), days_left=max(0, (end - today).days))
    return out


def build(answer: dict, *, settings: dict, sessions: dict | None = None, today: dt.date | None = None) -> dict:
    """``work_tickets_agent`` 的回答 → 页面要的那份（还没翻译、没套主题：那是 ``panorama/tickets.py`` 的事）。

    ``sessions``：``{工单号（大写）: [会话…]}``，会话看板算出来的。

    工单按「一件事」分组：一组 = 一张「头」（任务 / 故事 / 缺陷）加它名下我的子任务。子任务的父工单不在这次查到的里面
    （别人的、不在这个 sprint 的）也照样画成头，标 ``mine = False``，不计数。不是子任务的工单自己当头；它的父工单是 Epic，
    只在头上写一句（``epic``），不再往上套一层——不然同一张工单会既当头又当行，数两遍。"""
    today = today or dt.date.today()
    site, done_statuses = settings["site"], settings["done_statuses"]
    notes = answer.get("notes") if isinstance(answer.get("notes"), dict) else {}
    sessions = sessions or {}
    issues = [issue for issue in answer.get("issues") or [] if isinstance(issue, dict) and issue.get("key")]

    def row(issue: dict, *, mine: bool) -> dict:
        key = str(issue["key"])
        status, category = str(issue.get("status") or ""), str(issue.get("category") or "")
        found = notes.get(key) if isinstance(notes.get(key), dict) else {}
        parent = issue.get("parent") if isinstance(issue.get("parent"), dict) and issue["parent"].get("key") else None
        epic = None
        if parent and not issue.get("subtask"):
            epic = {"key": str(parent["key"]), "summary": str(parent.get("summary") or ""),
                    "url": f"{site}/browse/{parent['key']}" if site else ""}
        return {"key": key, "summary": str(issue.get("summary") or ""), "status": status,
                "bucket": bucket_of(status, category, done_statuses), "type": str(issue.get("type") or ""),
                "subtask": bool(issue.get("subtask")), "points": issue.get("points"), "priority": str(issue.get("priority") or ""),
                "updated": str(issue.get("updated") or ""), "url": f"{site}/browse/{key}" if site else "", "mine": mine, "epic": epic,
                "notes": {"total": int(found.get("total") or 0), "files": list(found.get("files") or [])},
                "sessions": list(sessions.get(key.upper()) or [])}

    by_key = {str(issue["key"]): issue for issue in issues}
    groups: dict[str, dict] = {}
    for issue in issues:
        parent = issue.get("parent") if isinstance(issue.get("parent"), dict) and issue["parent"].get("key") else None
        under = parent if parent and issue.get("subtask") else None
        head_key = str(under["key"]) if under else str(issue["key"])
        group = groups.get(head_key)
        if group is None:
            head = by_key.get(head_key)
            group = groups[head_key] = {"head": row(head, mine=True) if head is not None else row(under or {"key": head_key}, mine=False),
                                        "rows": []}
        if under:
            group["rows"].append(row(issue, mine=True))

    rank = {bucket: index for index, bucket in enumerate(BUCKETS)}
    counts = dict.fromkeys(("total", *BUCKETS), 0)
    statuses: dict[str, dict] = {}
    points = {"total": 0.0, "done": 0.0}
    ordered = []
    for group in groups.values():
        group["rows"].sort(key=lambda item: (rank[item["bucket"]], _key_order(item["key"])))
        mine = [item for item in (group["head"], *group["rows"]) if item["mine"]]
        group["counts"] = {bucket: sum(1 for item in mine if item["bucket"] == bucket) for bucket in BUCKETS}
        for item in mine:
            counts["total"] += 1
            counts[item["bucket"]] += 1
            entry = statuses.setdefault(item["status"], {"name": item["status"], "n": 0, "bucket": item["bucket"]})
            entry["n"] += 1
            if isinstance(item["points"], (int, float)):
                points["total"] += item["points"]
                points["done"] += item["points"] if item["bucket"] == "done" else 0
        ordered.append(group)
    # 有在做的组在前，其次是还有没开始的，全做完的沉底；同一档里新工单号在前
    ordered.sort(key=lambda group: (0 if group["counts"]["doing"] else 1 if group["counts"]["todo"] else 2,
                                    _key_order(group["head"]["key"])))
    every = [item for group in ordered for item in (group["head"], *group["rows"])]
    return {"sprint": pick_sprint(issues, today), "counts": counts,
            "statuses": sorted(statuses.values(), key=lambda entry: (rank[entry["bucket"]], -entry["n"], entry["name"])),
            "points": {"total": round(points["total"], 2), "done": round(points["done"], 2)} if settings["points_field"] else None,
            "groups": ordered, "reports": [dict(report) for report in answer.get("reports") or [] if isinstance(report, dict)],
            "with_notes": sum(1 for item in every if item["notes"]["total"]),
            "with_sessions": sum(1 for item in every if item["sessions"])}
