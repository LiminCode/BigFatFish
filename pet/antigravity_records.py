# -*- coding: utf-8 -*-
"""读 Antigravity 留在本机的对话记录：有哪些对话、在不在跑、最后说了什么（只读，零 Qt）。

**只用标准库、不 import 肥鱼的任何模块**：WSL 那一侧由 ``session_board`` 把这个文件的文本加一行 ``records_main('<请求>')``
从标准输入喂给发行版里的 ``python3 -``，和 ``panorama/wsl_file_agent.py`` 同一个做法。

数据在 ``~/.gemini/antigravity``（桌面客户端）和 ``~/.gemini/antigravity-cli``（命令行 ``agy``）下，两处同一个样子：

- ``conversation_summaries.db``：每个对话一行——标题、运行状态、最后改动时间、用户最后一次提问的时间、工作区、父对话；
- ``conversations/<id>.db`` 的 ``steps`` 表：有一步的 ``status`` 是 9（WAITING）= 停在等用户批准；
- ``brain/<id>/.system_generated/logs/transcript.jsonl``：说过的话；
- ``annotations/<id>.pbtxt``：``last_user_view_time``，用户最后一次看这个对话的时刻。

这些是 Antigravity 的**内部格式**（2.42 实测），随时可能变：读不到就少一个字段或少一行，绝不抛出去。数据库一律只读打开。
"""
from __future__ import annotations

import datetime
import json
import os
import re
import sqlite3
import time
import urllib.parse
import urllib.request

#: 会话那一层的通道名：本机一条、WSL 一条
AGENT = "antigravity"
AGENT_WSL = "antigravity_wsl"
#: 数据目录名 = 从哪开的
ENTRIES = ("antigravity", "antigravity-cli")
SUMMARIES = "conversation_summaries.db"
#: ``conversation_summaries.status`` 里算「在跑」的那几种（另一种是 IDLE）
BUSY = ("CASCADE_RUN_STATUS_RUNNING", "CASCADE_RUN_STATUS_BUSY", "CASCADE_RUN_STATUS_CANCELING")
#: ``steps.status``：等用户批准（CORTEX_STEP_STATUS_WAITING，从 language_server 2.42 的枚举表里核对过）
STEP_WAITING = 9
TAIL_BYTES = 256 * 1024
TEXT_MAX = 900
_ID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F-]{20,40}$")
_STAMP_RE = re.compile(r"^(\d{4}-\d\d-\d\d)[ T](\d\d:\d\d:\d\d)(\.\d+)?(?:Z|([+-])(\d\d):?(\d\d))?$")
_VIEW_RE = re.compile(r"last_user_view_time\s*:?\s*\{\s*seconds:\s*(\d+)")
_REQUEST_RE = re.compile(r"<USER_REQUEST>\s*(.*?)\s*(?:</USER_REQUEST>|$)", re.S)


def stamp(value):
    """库里的时间文字 → Unix 秒；``0001-01-01``（= 没有）和认不出的都是 0。小数位数不固定，所以自己拆。"""
    match = _STAMP_RE.match(str(value or "").strip())
    if not match or match.group(1) < "1971":
        return 0.0
    base = datetime.datetime.fromisoformat(match.group(1) + "T" + match.group(2) + "+00:00").timestamp()
    offset = (int(match.group(5)) * 3600 + int(match.group(6)) * 60) * (-1 if match.group(4) == "-" else 1) if match.group(4) else 0
    return base + float(match.group(3) or 0) - offset


def _query(path, sql, args=()):
    """只读查一次；库不在、锁着、格式变了都回空表。"""
    if not os.path.isfile(path):
        return []
    try:
        db = sqlite3.connect("file:" + urllib.request.pathname2url(path) + "?mode=ro", uri=True, timeout=0.5)
    except sqlite3.Error:
        return []
    try:
        return db.execute(sql, args).fetchall()
    except sqlite3.Error:
        return []
    finally:
        db.close()


def folder_of(uris):
    """``workspace_uris`` 里的第一个本地文件夹；没有工作区（"Outside of Project"）是空串。"""
    match = re.search(r"file://[^\s\"',\]]+", str(uris or ""))
    if not match:
        return ""
    path = urllib.parse.unquote(urllib.parse.urlparse(match.group(0)).path)
    return path[1:] if re.match(r"^/[A-Za-z]:", path) else path


def spoken(text):
    """一段对话记录 → ``(最后一句提问, Antigravity 最后说的那段, 最后说话的是不是它)``。

    它一边干活一边说的（带 ``tool_calls`` 的那条）也算它说的话；系统消息、工具结果不算任何人说话。"""
    prompt = reply = ""
    reply_last = False
    for line in text.splitlines():
        try:
            step = json.loads(line)
        except ValueError:
            continue                                # 从尾部截的，第一行多半是半行
        if not isinstance(step, dict) or not isinstance(step.get("content"), str) or not step["content"].strip():
            continue
        if step.get("type") == "USER_INPUT":
            match = _REQUEST_RE.search(step["content"])
            prompt, reply_last = (match.group(1) if match else step["content"])[:TEXT_MAX], False
        elif step.get("type") == "PLANNER_RESPONSE":
            reply, reply_last = step["content"][:TEXT_MAX], True
    return prompt, reply, reply_last


def _tail(path):
    try:
        with open(path, "rb") as handle:
            handle.seek(0, os.SEEK_END)
            size = handle.tell()
            handle.seek(max(0, size - TAIL_BYTES))
            return handle.read().decode("utf-8", "replace"), size
    except OSError:
        return "", 0


def _viewed(root, session_id):
    try:
        with open(os.path.join(root, "annotations", session_id + ".pbtxt"), encoding="utf-8", errors="replace") as handle:
            match = _VIEW_RE.search(handle.read(65536))
    except OSError:
        return 0.0
    return float(match.group(1)) if match else 0.0


def signature(base, entries=ENTRIES):
    """这几份库动过没有的凭据（每份两次 stat）：没变就不用再读。"""
    out = []
    for entry in entries:
        for name in (SUMMARIES, SUMMARIES + "-wal"):
            try:
                info = os.stat(os.path.join(base, entry, name))
                out.append((info.st_mtime_ns, info.st_size))
            except OSError:
                out.append(None)
    return tuple(out)


def read_rows(base, *, entries=ENTRIES, days=90, limit=400, texts=True, now=None):
    """``base``（``~/.gemini``）下的对话，新的在前。子代理的对话（有父对话的）、归档了的不算。

    每行：``session_id / title / cwd / entry / state（working / waiting / idle）/ seen / asked（用户最后一次提问）/ viewed / path``；
    ``texts`` 为真时再读记录尾部，补上 ``last_prompt / last_reply / awaiting / size``。"""
    cutoff = (time.time() if now is None else now) - days * 86400.0
    found = {}
    for entry in entries:
        root = os.path.join(base, entry)
        summaries = os.path.join(root, SUMMARIES)
        archived = {row[0] for row in _query(summaries, "SELECT DISTINCT conversation_id FROM conversations_fts WHERE archived = 1")}
        for row in _query(summaries, "SELECT conversation_id, title, preview, status, not_fully_idle, last_modified_time,"
                                     " last_user_input_time, workspace_uris, parent_conversation_id, app_data_dir"
                                     " FROM conversation_summaries"):
            session_id, seen = str(row[0] or ""), stamp(row[5])
            home = row[9] if row[9] in ENTRIES else entry       # 两份库会互相抄对方的对话：以它自己写的为准
            if not _ID_RE.match(session_id) or session_id in found or row[8] or session_id in archived or seen < cutoff:
                continue
            state = "working" if row[3] in BUSY or row[4] else "idle"
            own = os.path.join(base, home)
            # 在跑的看有没有任何一步在等（几个工具可以同时发）；说自己闲着的只看最后一步
            steps = "SELECT 1 FROM steps WHERE status = ? LIMIT 1" if state == "working" else (
                "SELECT 1 FROM (SELECT status FROM steps ORDER BY idx DESC LIMIT 1) WHERE status = ?")
            if _query(os.path.join(own, "conversations", session_id + ".db"), steps, (STEP_WAITING,)):
                state = "waiting"
            found[session_id] = {
                "session_id": session_id, "title": str(row[1] or row[2] or ""), "cwd": folder_of(row[7]), "entry": home,
                "state": state, "seen": seen, "asked": stamp(row[6]), "viewed": _viewed(own, session_id),
                "path": os.path.join(own, "brain", session_id, ".system_generated", "logs", "transcript.jsonl")}
    rows = sorted(found.values(), key=lambda item: -item["seen"])[:limit]
    if texts:
        for item in rows:
            text, item["size"] = _tail(item["path"])
            item["last_prompt"], item["last_reply"], item["awaiting"] = spoken(text)
    return rows


def records_main(request):
    """WSL 里的入口：请求 ``{"days", "limit"}``，打印一行 ASCII 的 JSON ``{"distro", "rows"}``。"""
    asked = json.loads(request)
    rows = read_rows(os.path.expanduser("~/.gemini"), days=asked["days"], limit=asked["limit"])
    print(json.dumps({"distro": os.environ.get("WSL_DISTRO_NAME", ""), "rows": rows}))
