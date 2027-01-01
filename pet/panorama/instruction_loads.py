# -*- coding: utf-8 -*-
"""加载记录（只读）：把 ``InstructionsLoaded`` hook 落下的那份记录读成「最近的会话各自加载了哪些指令文件」。

记录由 hook 脚本追加（``claude_hooks`` 的第 5 条），一行一条：时间、会话 ID、文件路径、类型、加载原因、谁引用的、工作目录。
这里只读文件末尾的 ``TAIL_BYTES``（半截的第一行不算，拼坏的行跳过），按会话分组，最新的在前。

路径换成给人看的样子再给页面：家目录写成 ``~``、一律正斜杠——和指令清单里的写法一样，两边才对得上。
带盘符的路径（Windows）比的时候不分大小写。

**只用标准库、不碰 Qt**。在本机服务的请求线程上跑。
"""
from __future__ import annotations

import datetime
import json
import re
from pathlib import Path

TAIL_BYTES = 512 * 1024     # 只读记录末尾这么多
MAX_SESSIONS = 10           # 最多给页面这么多个会话
MAX_FILES = 200             # 一个会话最多列这么多个文件（总数照实报）

_DRIVE = re.compile(r"^[A-Za-z]:/")


def _stamp(seconds) -> str:
    try:
        return datetime.datetime.fromtimestamp(float(seconds)).strftime("%Y-%m-%d %H:%M")
    except (OSError, OverflowError, TypeError, ValueError):
        return ""


def show(path: str, home: str) -> str:
    """给人看的路径：家目录写成 ``~``，一律正斜杠。"""
    shown, root = str(path or "").replace("\\", "/"), str(home or "").replace("\\", "/").rstrip("/")
    if not root:
        return shown
    ours, theirs = (shown.lower(), root.lower()) if _DRIVE.match(root) else (shown, root)
    return "~" + shown[len(root):] if ours == theirs or ours.startswith(theirs + "/") else shown


def folds(home: str) -> bool:
    """这个家目录那一侧的路径比的时候分不分大小写：带盘符的（Windows）不分。"""
    return bool(_DRIVE.match(str(home or "").replace("\\", "/")))


def _records(path: Path) -> list[dict]:
    try:
        with open(path, "rb") as handle:
            handle.seek(0, 2)
            size = handle.tell()
            handle.seek(max(0, size - TAIL_BYTES))
            raw = handle.read()
    except OSError:
        return []
    if size > TAIL_BYTES:
        raw = raw[raw.find(b"\n") + 1:]
    rows = []
    for line in raw.decode("utf-8", "replace").splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict) and row.get("sessionId") and row.get("file"):
            rows.append(row)
    return rows


def summary(path: Path, home: str) -> dict:
    """``{"sessions": [最新的在前], "seen": {路径: {"sessions": 几个会话加载过, "last": 最近一次}}, "total": 一共几个会话}``。

    ``seen`` 的键是给人看的那种路径；``folds(home)`` 为真的一侧键是小写的。"""
    fold = folds(home)
    by_session: dict[str, dict] = {}
    seen: dict[str, dict] = {}
    for row in _records(Path(path)):
        sid, at = str(row["sessionId"]), _stamp(row.get("ts"))
        cwd = show(str(row.get("cwd") or ""), home)
        session = by_session.setdefault(sid, {"id": sid, "at": at, "ts": row.get("ts") or 0, "cwd": cwd,
                                              "project": cwd.rstrip("/").rsplit("/", 1)[-1], "count": 0, "files": []})
        shown = show(str(row["file"]), home)
        session["count"] += 1
        if len(session["files"]) < MAX_FILES:
            session["files"].append({"path": shown, "type": str(row.get("type") or ""), "reason": str(row.get("reason") or ""),
                                     "parent": show(str(row.get("parent") or ""), home), "at": at})
        mark = seen.setdefault(shown.lower() if fold else shown, {"ids": set(), "last": ""})
        mark["ids"].add(sid)
        mark["last"] = max(mark["last"], at)
    ordered = sorted(by_session.values(), key=lambda s: s["ts"], reverse=True)
    for session in ordered:
        session.pop("ts")
    return {"sessions": ordered[:MAX_SESSIONS], "total": len(ordered),
            "seen": {name: {"sessions": len(mark["ids"]), "last": mark["last"]} for name, mark in seen.items()}}
