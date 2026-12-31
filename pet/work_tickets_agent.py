# -*- coding: utf-8 -*-
"""在 WSL 里替工单页取数的那一小段：问 Jira 要工单，再在工作知识库的克隆里找提到这些工单的笔记。

``panorama/tickets.py`` 把**这个文件的文本**加上一行 ``tickets_agent_main('<请求>')``，从标准输入喂给发行版里的
``python3 -``，结果是打印出来的一行 JSON。所以这里**只用标准库**，不 import 肥鱼的任何模块。

为什么在 WSL 里跑（ADR 0038）：Jira 的凭据和工作知识库都在那一侧。凭据在这里读、在这里用，**不出这个进程**——
不进回答、不进报错、不上命令行；Windows 那边拿到的只有工单和笔记的清单。

只读：对 Jira 只发 ``GET``，对克隆只跑 ``git grep`` / ``git rev-parse`` 和读文件开头。跳转一律不跟（``_AgentNoRedirect``）：
``urllib`` 跟着跳转时会把 ``Authorization`` 头带给下一个地址。

请求（Windows 那边 ``work_tickets.request`` 拼的，值都过了 ``normalize``）::

    {"site": "https://…", "jql": "…", "sprint_field": "customfield_…", "points_field": "",
     "credential_file": "~/.netrc", "credential_section": "", "repo": "~/…", "folders": ["Projects"],
     "report_folders": ["Sprints"], "timeout": 20}

回答::

    {"at": 秒, "distro": "…",
     "jira": {"state": "ok" | "no_site" | "no_credential" | "auth" | "forbidden" | "bad_query" | "unreachable" |
                       "bad_answer" | "http_<状态码>", "detail": "…", "seconds": 0.6, "truncated": false},
     "issues": [{"key", "summary", "status", "category", "type", "subtask", "priority", "updated", "resolved", "points",
                 "parent": {"key", "summary", "status", "category", "type"} | null,
                 "sprints": [{"id", "name", "state", "start", "end"}]}],
     "repo": {"state": "ok" | "missing" | "failed" | "skipped", "root": "/home/…", "head": "abc1234", "seconds": 0.1},
     "notes": {"<工单号>": {"total": 3, "files": [{"path", "title", "date", "hits"}]}},
     "reports": [{"path", "title", "date", "tickets"}]}

``reports``：``report_folders`` 里那些提到了工单的 Markdown（sprint 报告这类一份提到几十张工单的）。它们**不算**每张工单的笔记，
单独列出来，新的在前，最多 ``AGENT_REPORTS`` 份。

输出只用 ASCII（非 ASCII 字符写成 ``\\uXXXX``）：不依赖管道两头的编码设置。
"""
from __future__ import annotations

import base64
import datetime
import json
import netrc
import os
import re
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request

AGENT_PAGE_SIZE = 100           # 一页要多少张工单（Jira 自己的上限）
AGENT_MAX_PAGES = 5             # 最多翻几页：再多就说「没列全」，让用户把查询收窄
AGENT_MAX_BODY = 8 * 1024 * 1024
AGENT_NOTES_PER_KEY = 12        # 一张工单最多带几份笔记回去（新的在前）；总数照实给
AGENT_REPORTS = 5               # 「报告」最多带几份回去（新的在前）
AGENT_TITLE_PROBE = 4096        # 读笔记开头这么多字节找标题
AGENT_GIT_TIMEOUT = 20
_AGENT_DATE = re.compile(r"(\d{4}-\d{2}-\d{2})")
_AGENT_KEY = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,19}-\d{1,9}$")
_AGENT_FOLDER = re.compile(r"^[^-:\\*?\[\]][^:\\*?\[\]]*$")


class _AgentFailure(Exception):
    """取数的一步没成：``state`` 是给页面看的代码，``detail`` 是能说给用户听的一句（绝不带凭据）。"""

    def __init__(self, state, detail=""):
        super().__init__(state)
        self.state, self.detail = state, detail


class _AgentNoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D102 - 一律不跟
        return None


# ───────────────────────── 凭据 ─────────────────────────

def agent_note_credential(text, section):
    """Markdown 密钥笔记里的一对（账号, 密钥）。找第一个含有 ``section`` 这段字的小节（按标题行切），取里面的
    ``- **Value:** `…``` 和 ``- **User:** …``。找不到是 ``None``。"""
    needle = section.strip().lower()
    for part in re.split(r"(?m)^#{1,6}[ \t]", text):
        if needle not in part.lower():
            continue
        value = re.search(r"(?mi)^[ \t]*[-*][ \t]*\*\*Value:?\*\*:?[ \t]*`([^`\s]+)`", part)
        user = re.search(r"(?mi)^[ \t]*[-*][ \t]*\*\*User:?\*\*:?[ \t]*([^\s`]+)", part)
        if value and user:
            return user.group(1), value.group(1)
    return None


def agent_credential(path, section, host):
    """（账号, 密钥）。``section`` 空 = ``path`` 是 netrc 文件，取 ``host`` 那一条；不空 = ``path`` 是 Markdown 密钥笔记。"""
    real = os.path.expanduser(path or "~/.netrc")
    try:
        if section.strip():
            with open(real, encoding="utf-8", errors="replace") as handle:
                found = agent_note_credential(handle.read(), section)
        else:
            entry = netrc.netrc(real).authenticators(host)
            found = (entry[0], entry[2]) if entry and entry[0] and entry[2] else None
    except (OSError, netrc.NetrcParseError, UnicodeError):
        found = None
    if not found:
        raise _AgentFailure("no_credential")
    return found


# ───────────────────────── Jira ─────────────────────────

def agent_http_get(url, headers, timeout):
    """一次 ``GET``：``(状态码, 正文)``。连不上抛 ``_AgentFailure("unreachable")``；非 2xx 照常返回状态码。"""
    request = urllib.request.Request(url, headers=headers, method="GET")
    opener = urllib.request.build_opener(_AgentNoRedirect)
    try:
        with opener.open(request, timeout=timeout) as response:
            return response.status, response.read(AGENT_MAX_BODY)
    except urllib.error.HTTPError as exc:
        try:
            body = exc.read(65536)
        except Exception:  # noqa: BLE001 - 读不到错误正文不要紧
            body = b""
        return exc.code, body
    except Exception as exc:  # noqa: BLE001 - 解析不了域名、超时、证书：对页面都是「连不上」
        raise _AgentFailure("unreachable", type(exc).__name__) from None


def _agent_text(value, limit=300):
    return " ".join(str(value or "").split())[:limit]


def agent_issue(raw, sprint_field, points_field):
    """Jira 的一张工单 → 页面要的那几项。"""
    fields = raw.get("fields") if isinstance(raw.get("fields"), dict) else {}

    def named(value):
        return _agent_text((value or {}).get("name")) if isinstance(value, dict) else ""

    def status_of(holder):
        status = holder.get("status") if isinstance(holder.get("status"), dict) else {}
        category = status.get("statusCategory") if isinstance(status.get("statusCategory"), dict) else {}
        return named(status), _agent_text(category.get("key"), 40)

    status, category = status_of(fields)
    issue_type = fields.get("issuetype") if isinstance(fields.get("issuetype"), dict) else {}
    parent = None
    raw_parent = fields.get("parent")
    if isinstance(raw_parent, dict) and raw_parent.get("key"):
        parent_fields = raw_parent.get("fields") if isinstance(raw_parent.get("fields"), dict) else {}
        parent_status, parent_category = status_of(parent_fields)
        parent = {"key": _agent_text(raw_parent.get("key"), 40), "summary": _agent_text(parent_fields.get("summary")),
                  "status": parent_status, "category": parent_category, "type": named(parent_fields.get("issuetype"))}
    points = fields.get(points_field) if points_field else None
    sprints = []
    for item in (fields.get(sprint_field) if sprint_field and isinstance(fields.get(sprint_field), list) else []):
        if isinstance(item, dict):
            sprints.append({"id": item.get("id"), "name": _agent_text(item.get("name"), 80), "state": _agent_text(item.get("state"), 20),
                            "start": _agent_text(item.get("startDate"), 40), "end": _agent_text(item.get("endDate"), 40)})
    return {"key": _agent_text(raw.get("key"), 40), "summary": _agent_text(fields.get("summary")), "status": status,
            "category": category, "type": named(issue_type), "subtask": bool(issue_type.get("subtask")),
            "priority": named(fields.get("priority")), "updated": _agent_text(fields.get("updated"), 40),
            "resolved": _agent_text(fields.get("resolutiondate"), 40), "points": points if isinstance(points, (int, float)) and not isinstance(points, bool) else None,
            "parent": parent, "sprints": sprints}


def agent_fetch_issues(request, get=None):
    """``(工单列表, 是否没列全)``。失败抛 ``_AgentFailure``。``get`` 不给就是真的 ``agent_http_get``（调用时才取：测试换得掉）。"""
    get = get or agent_http_get
    site = str(request.get("site") or "").rstrip("/")
    parsed = urllib.parse.urlsplit(site)
    if parsed.scheme != "https" or not parsed.hostname:
        raise _AgentFailure("no_site")
    user, token = agent_credential(str(request.get("credential_file") or ""), str(request.get("credential_section") or ""),
                                   parsed.hostname)
    headers = {"Accept": "application/json",
               "Authorization": "Basic " + base64.b64encode(f"{user}:{token}".encode("utf-8")).decode("ascii")}
    sprint_field, points_field = str(request.get("sprint_field") or ""), str(request.get("points_field") or "")
    wanted = ["summary", "status", "issuetype", "parent", "priority", "updated", "resolutiondate"]
    wanted += [name for name in (sprint_field, points_field) if name]
    timeout = float(request.get("timeout") or 20)
    issues, page_token, truncated = [], "", False
    for _page in range(AGENT_MAX_PAGES):
        query = {"jql": str(request.get("jql") or ""), "fields": ",".join(wanted), "maxResults": str(AGENT_PAGE_SIZE)}
        if page_token:
            query["nextPageToken"] = page_token
        status, body = get(f"{site}/rest/api/3/search/jql?{urllib.parse.urlencode(query)}", headers, timeout)
        if status == 401:
            raise _AgentFailure("auth")
        if status == 403:
            raise _AgentFailure("forbidden")
        try:
            data = json.loads(body.decode("utf-8", "replace"))
        except ValueError:
            data = None
        if status == 400:
            messages = data.get("errorMessages") if isinstance(data, dict) else None
            raise _AgentFailure("bad_query", _agent_text(messages[0] if messages else "", 240))
        if status != 200:
            raise _AgentFailure(f"http_{int(status)}")
        if not isinstance(data, dict) or not isinstance(data.get("issues"), list):
            raise _AgentFailure("bad_answer")
        issues.extend(agent_issue(item, sprint_field, points_field) for item in data["issues"] if isinstance(item, dict))
        page_token = str(data.get("nextPageToken") or "")
        if data.get("isLast", True) or not page_token:
            break
    else:
        truncated = True
    return [issue for issue in issues if issue["key"]], truncated


# ───────────────────────── 工作知识库里的笔记 ─────────────────────────

def agent_note_title(path):
    """笔记的标题：文件头里的 ``title:``，没有就是第一个一级标题，再没有就是文件名（去掉扩展名）。"""
    try:
        with open(path, "rb") as handle:
            text = handle.read(AGENT_TITLE_PROBE).decode("utf-8", "replace")
    except OSError:
        text = ""
    lines = text.splitlines()
    if lines and lines[0].strip() == "---":
        for line in lines[1:]:
            if line.strip() == "---":
                break
            found = re.match(r"title:\s*(.+)", line)
            if found:
                return _agent_text(found.group(1).strip().strip("\"'"), 160)
    for line in lines:
        if line.startswith("# "):
            return _agent_text(line[2:], 160)
    return os.path.splitext(os.path.basename(path))[0][:160]


def agent_note_date(root, relative):
    """笔记是哪天的：文件名里的 ``YYYY-MM-DD``，没有就看上一层文件夹名，再没有就用文件的修改时间。"""
    parts = relative.split("/")
    for name in (parts[-1], parts[-2] if len(parts) > 1 else ""):
        found = _AGENT_DATE.search(name)
        if found:
            return found.group(1)
    try:
        return datetime.date.fromtimestamp(os.path.getmtime(os.path.join(root, *parts))).isoformat()
    except (OSError, OverflowError, ValueError):
        return ""


def _agent_safe_folders(folders):
    """仓库里的相对文件夹名；有一个不规矩（``..``、通配符、开头的 ``-``、``:``）就整个不认，返回 ``None``。"""
    safe = [folder.strip("/") for folder in folders]
    if any(not _AGENT_FOLDER.match(folder) or ".." in folder.split("/") for folder in safe):
        return None
    return safe


def agent_scan_notes(repo, keys, folders, report_folders=(), run=subprocess.run):
    """克隆里哪些 Markdown 提到了这些工单：``(repo 那一段回答, {工单号: {total, files}}, [报告…])``。

    只看 git 管着的 ``.md``（``git grep``），整词匹配（``DEMO-12`` 不会命中 ``DEMO-123``）。``folders`` 空 = 整个仓库。
    ``report_folders`` 里的文件不进每张工单的笔记，另成一张「报告」清单（``{path, title, date, tickets}``）。"""
    began = time.time()
    root = os.path.realpath(os.path.expanduser(repo or ""))
    info = {"state": "missing", "root": root, "head": "", "seconds": 0.0}
    if not repo or not os.path.isdir(os.path.join(root, ".git")):
        return info, {}, []
    wanted = sorted({key for key in keys if _AGENT_KEY.match(key)})
    safe, report_dirs = _agent_safe_folders(folders), _agent_safe_folders(report_folders)
    if safe is None or report_dirs is None:
        info["state"] = "failed"
        return info, {}, []
    # 限定了文件夹时，报告的文件夹也要搜到：不然它们既不算笔记、也列不出来
    specs = [f":(glob){folder}/**/*.md" for folder in dict.fromkeys(safe + report_dirs)] if safe else [":(glob)**/*.md"]

    def git(*args):
        return run(["git", "-C", root, *args], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=AGENT_GIT_TIMEOUT)

    try:
        head = git("rev-parse", "--short", "HEAD")
        info["head"] = head.stdout.decode("ascii", "replace").strip() if head.returncode == 0 else ""
        found = git("grep", "-I", "-z", "-o", "-w", "-E", "|".join(re.escape(key) for key in wanted), "--", *specs) if wanted else None
    except (OSError, subprocess.SubprocessError):
        info["state"] = "failed"
        return info, {}, []
    if found is not None and found.returncode not in (0, 1):        # 1 = 一处都没提到
        info["state"] = "failed"
        return info, {}, []
    hits, mentioned = {}, {}
    for line in (found.stdout.decode("utf-8", "replace").split("\n") if found is not None else ()):
        path, sep, key = line.partition("\0")
        if not sep or key not in wanted:
            continue
        if any(path.startswith(folder + "/") for folder in report_dirs):
            mentioned.setdefault(path, set()).add(key)
            continue
        per_key = hits.setdefault(key, {})
        per_key[path] = per_key.get(path, 0) + 1
    described = {}

    def describe(path):
        if path not in described:
            described[path] = (agent_note_title(os.path.join(root, *path.split("/"))), agent_note_date(root, path))
        return described[path]

    def newest_first(rows):
        rows.sort(key=lambda row: row["path"])
        rows.sort(key=lambda row: row["date"], reverse=True)
        return rows

    notes = {}
    for key, files in hits.items():
        rows = newest_first([{"path": path, "title": describe(path)[0], "date": describe(path)[1], "hits": count}
                             for path, count in files.items()])
        notes[key] = {"total": len(rows), "files": rows[:AGENT_NOTES_PER_KEY]}
    reports = newest_first([{"path": path, "title": describe(path)[0], "date": describe(path)[1], "tickets": len(found_keys)}
                            for path, found_keys in mentioned.items()])[:AGENT_REPORTS]
    info.update(state="ok", seconds=round(time.time() - began, 3))
    return info, notes, reports


# ───────────────────────── 入口 ─────────────────────────

def tickets_agent_answer(request, get=None, run=subprocess.run):
    answer = {"at": time.time(), "distro": os.environ.get("WSL_DISTRO_NAME", ""),
              "jira": {"state": "ok", "detail": "", "seconds": 0.0, "truncated": False}, "issues": [],
              "repo": {"state": "skipped", "root": "", "head": "", "seconds": 0.0}, "notes": {}, "reports": []}
    began = time.time()
    try:
        answer["issues"], answer["jira"]["truncated"] = agent_fetch_issues(request, get)
    except _AgentFailure as failure:
        answer["jira"].update(state=failure.state, detail=failure.detail)
    answer["jira"]["seconds"] = round(time.time() - began, 3)
    if answer["jira"]["state"] == "ok":
        keys = {issue["key"] for issue in answer["issues"]} | {issue["parent"]["key"] for issue in answer["issues"] if issue["parent"]}
        folders = [str(item) for item in request.get("folders") or [] if isinstance(item, str)]
        report_folders = [str(item) for item in request.get("report_folders") or [] if isinstance(item, str)]
        answer["repo"], answer["notes"], answer["reports"] = agent_scan_notes(str(request.get("repo") or ""), keys, folders,
                                                                              report_folders, run)
    return answer


def tickets_agent_main(request_json):
    print(json.dumps(tickets_agent_answer(json.loads(request_json)), ensure_ascii=True))
