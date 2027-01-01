# -*- coding: utf-8 -*-
"""指令清单的那一半「去读」：Claude Code 在**用户级**自动加载进每个会话的文件，连正文一起列出来。

照 Claude Code 自己的加载规则走，三样：

1. ``~/.claude/CLAUDE.md``；
2. 它用 ``@路径`` 引用的文件，一层层跟下去，最多 ``INSTR_MAX_DEPTH`` 层（``~`` 是家目录，相对路径按写这行引用的那个文件算；
   代码块和行内代码里的 ``@`` 不算引用）；
3. ``~/.claude/rules/`` 下的每个 ``.md``（子目录也算；目录或文件是软链接就跟过去，并报出真实位置）。

各仓库自己的 ``CLAUDE.md`` / ``.claude/rules`` 不在这里：那要按项目挨个去读。

**这里故意跟着链接、跟着引用走到家目录之外**——这正是这些文件被加载的方式，也是它和 ``files.py`` 那道门不一样的地方
（见 ``docs/adr/0039-instruction-files-are-read-the-way-they-load.md``）。换来的约束：

- **页面指不了路径。** 请求里只有「扫一遍」这一个动作，读哪些文件完全由磁盘上的 ``CLAUDE.md`` 和 ``rules`` 决定；
- **只读文字页**（``INSTR_TEXT_SUFFIXES``，而且开头没有 NUL）。引用指向别的东西（登录凭据、图片）只报名字，不带内容；
- 一个文件最多读 ``INSTR_FILE_BYTES``，一共最多 ``INSTR_MAX_FILES`` 个、``INSTR_TOTAL_BYTES`` 字节。

这一个文件在 Windows 上被直接调用，在 WSL 里是整段从标准输入喂给 ``python3 -``（后面跟一行 ``instr_main('<请求>')``），
所以**只用标准库**，不 import 肥鱼的任何模块。输出只用 ASCII（非 ASCII 字符写成 ``\\uXXXX``）：不依赖管道两头的编码设置。
"""
from __future__ import annotations

import datetime
import json
import os
import re

INSTR_MAX_DEPTH = 5                     # @ 引用最多跟这么多层（Claude Code 自己的上限）
INSTR_MAX_FILES = 200                   # 清单最多这么多行
INSTR_FILE_BYTES = 256 * 1024           # 一个文件最多带这么多正文；再大就截断并说明
INSTR_TOTAL_BYTES = 2 * 1024 * 1024     # 所有正文加起来最多这么多
INSTR_HEADINGS = 40                     # 一个文件最多报这么多个小节
INSTR_BINARY_PROBE = 8192               # 开头这么多字节里有 NUL 就当它不是文字
INSTR_TEXT_SUFFIXES = (".md", ".markdown", ".txt")
INSTR_HOOK_EVENT = "InstructionsLoaded"         # 加载记录的 hook 事件（``claude_hooks.LOAD_EVENT``；这里不能 import 它）
INSTR_HOOK_MARK = "claude_event_hook.sh"        # 命令里带这个脚本名才算肥鱼装的（``claude_hooks.HOOK_SCRIPT_NAME``）

_INSTR_IMPORT = re.compile(r"(?:^|(?<=\s))@((?:\\ |\S)+)")
_INSTR_FENCE = re.compile(r"^\s*(```|~~~)")
_INSTR_SPAN = re.compile(r"`[^`\n]*`")
_INSTR_FRONT = re.compile(r"\ufeff?---\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|$)", re.S)
_INSTR_HEADING = re.compile(r"^#{1,3}[ \t]+(.+?)[ \t]*#*$")


def _instr_stamp(seconds):
    try:
        return datetime.datetime.fromtimestamp(seconds).strftime("%Y-%m-%d %H:%M")
    except (OSError, OverflowError, ValueError):
        return ""


def _instr_show(path, home):
    """给人看的路径：家目录写成 ``~``，一律正斜杠。家目录按它写出来的样子和解开链接后的样子各认一次。"""
    path = os.path.normpath(path)
    for root in (os.path.normpath(home), os.path.realpath(home)):
        try:
            inside = os.path.commonpath([os.path.normcase(path), os.path.normcase(root)]) == os.path.normcase(root)
        except ValueError:                  # Windows 上不同盘符
            inside = False
        if inside:
            return ("~" + path[len(root):]).replace("\\", "/")
    return path.replace("\\", "/")


def _instr_real(path, home):
    """这条路径经过了链接的话，它的真实位置；没经过就是空串。"""
    real = os.path.realpath(path)
    try:
        relative = os.path.relpath(path, home)
    except ValueError:
        relative = ".."
    straight = os.path.normpath(path) if relative.startswith("..") else os.path.join(os.path.realpath(home), relative)
    return "" if os.path.normcase(real) == os.path.normcase(straight) else real


def _instr_prose(text):
    """``(行号, 这一行去掉行内代码后的样子)``，代码块里的行不给：引用和小节标题都只在正文里找。"""
    fenced = ""
    for number, line in enumerate(text.splitlines(), 1):
        fence = _INSTR_FENCE.match(line)
        if fence:
            fenced = "" if fenced == fence.group(1) else fenced or fence.group(1)
            continue
        if not fenced:
            yield number, _INSTR_SPAN.sub("", line)


def _instr_imports(text):
    """正文里的 ``@路径``：``(行号, 路径)``。"""
    return [(number, found.group(1).replace("\\ ", " ")) for number, line in _instr_prose(text)
            for found in _INSTR_IMPORT.finditer(line)]


def _instr_resolve(token, base, home):
    if token == "~" or token.startswith("~/"):
        path = os.path.join(home, *[part for part in token[2:].split("/") if part])
    elif os.path.isabs(token):
        path = token
    else:
        path = os.path.join(os.path.dirname(base), *token.split("/"))
    return os.path.normpath(path)


def _instr_written_as_path(token):
    return token.startswith(("~/", "./", "../", "/")) or token.lower().endswith(".md")


def _instr_head(text, path):
    """文件头里的 ``title`` / ``name`` / ``description`` / ``paths``，和正文里的小节标题。没有标题就拿第一个小节，再不行拿文件名。"""
    meta, paths, body_from = {}, [], 0
    front = _INSTR_FRONT.match(text)
    if front:
        body_from = text.count("\n", 0, front.end())
        listing = False
        for line in front.group(1).splitlines():
            item = re.match(r"^\s+-\s+(.*)$", line)
            if listing and item:
                paths.append(item.group(1).strip().strip("\"'"))
                continue
            key, colon, value = line.strip().partition(":")
            value = value.strip().strip("\"'")
            listing = bool(colon) and key == "paths" and not value and not line.startswith((" ", "\t"))
            if colon and key == "paths" and value:
                paths += [part.strip().strip("\"'") for part in value.strip("[]").split(",") if part.strip()]
            elif colon and value and key in ("title", "name", "description"):
                meta.setdefault(key, value)
    headings = []
    for number, line in _instr_prose(text):
        found = _INSTR_HEADING.match(line) if number > body_from else None
        if found and len(headings) < INSTR_HEADINGS:
            headings.append({"line": number, "text": found.group(1).strip()})
    title = meta.get("title") or meta.get("name") or (headings[0]["text"] if headings else os.path.splitext(os.path.basename(path))[0])
    return {"title": title, "description": meta.get("description", ""), "paths": ", ".join(paths), "headings": headings}


def _instr_row(path, home, origin, parent="", line=0, depth=0):
    real = _instr_real(path, home)
    return {"path": _instr_show(path, home), "real": _instr_show(real, home) if real else "",
            "origin": origin, "from": parent, "line": line, "depth": depth, "state": "ok",
            "title": os.path.basename(path), "description": "", "paths": "", "headings": [],
            "bytes": 0, "lines": 0, "mtime": "", "text": "", "truncated": False}


def _instr_fill(row, path, budget):
    """把一行填上：大小、时间、正文、标题。返回读到的正文（引用要从里面找）；不是文字页、读不了时是空串。"""
    try:
        stat = os.stat(path)
        if not os.path.isfile(path):
            raise OSError
    except OSError:
        row["state"] = "missing"
        return ""
    row["bytes"], row["mtime"] = stat.st_size, _instr_stamp(stat.st_mtime)
    if not path.lower().endswith(INSTR_TEXT_SUFFIXES):
        row["state"] = "not_text"
        return ""
    limit = max(0, min(INSTR_FILE_BYTES, budget))
    try:
        with open(path, "rb") as handle:
            raw = handle.read(limit + 1)
    except OSError:
        row["state"] = "missing"
        return ""
    if b"\x00" in raw[:INSTR_BINARY_PROBE]:
        row["state"] = "not_text"
        return ""
    text = raw[:limit].decode("utf-8", "replace")
    if text.startswith("\ufeff"):
        text = text[1:]
    row.update(_instr_head(text, path))
    row["text"], row["lines"], row["truncated"] = text, len(text.splitlines()), len(raw) > limit
    return text


def _instr_rule_files(folder):
    """规则目录下的每个 ``.md``，按路径排好；跟着链接走，同一个真实目录只进一次（防链接绕圈）。"""
    found, seen, stack = [], set(), [folder]
    while stack:
        here = stack.pop()
        real = os.path.normcase(os.path.realpath(here))
        if real in seen:
            continue
        seen.add(real)
        try:
            entries = list(os.scandir(here))
        except OSError:
            continue
        for entry in entries:
            try:
                if entry.is_dir():
                    stack.append(entry.path)
                elif entry.name.lower().endswith(".md") and entry.is_file():
                    found.append(entry.path)
            except OSError:
                continue
    return sorted(found, key=lambda path: os.path.relpath(path, folder).replace(os.sep, "/"))


def _instr_hook_installed(claude):
    """``settings.json`` 里有没有肥鱼的加载记录 hook。读不到、读不懂都算没有。"""
    try:
        with open(os.path.join(claude, "settings.json"), encoding="utf-8") as handle:
            groups = json.load(handle)["hooks"][INSTR_HOOK_EVENT]
        return any(INSTR_HOOK_MARK in str(hook.get("command", "")) for group in groups for hook in group.get("hooks") or [])
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return False


def instr_scan(home):
    """这个家目录的用户级指令文件：``{"files": [每个文件一行，带正文], "truncated": 是不是没列全,
    "home": 家目录, "hook": 装没装加载记录的 hook}``。"""
    home = os.path.abspath(home)
    claude = os.path.join(home, ".claude")
    rows, loaded, state = [], set(), {"left": INSTR_TOTAL_BYTES, "cut": False}

    def add(path, origin, parent="", line=0, depth=0):
        if len(rows) >= INSTR_MAX_FILES:
            state["cut"] = True
            return
        row = _instr_row(path, home, origin, parent, line, depth)
        rows.append(row)
        key = os.path.normcase(os.path.realpath(path))
        if key in loaded:                               # 第二次加载同一个文件：报名字，正文不重复带
            row["state"] = "repeat"
            return
        text = _instr_fill(row, path, state["left"])
        if row["state"] != "ok":
            return
        loaded.add(key)
        state["left"] -= len(row["text"].encode("utf-8"))
        if origin == "rule" or depth >= INSTR_MAX_DEPTH:      # 规则文件里的 @ 引用：文档没说会跟，这里不跟
            return
        for number, token in _instr_imports(text):
            target = _instr_resolve(token, path, home)
            if not os.path.exists(target) and "#" in token:   # @页面#小节：按页面找
                target = _instr_resolve(token.split("#", 1)[0], path, home)
            if os.path.exists(target) or _instr_written_as_path(token):
                add(target, "import", row["path"], number, depth + 1)

    main = os.path.join(claude, "CLAUDE.md")
    if os.path.isfile(main):
        add(main, "user")
    rules = os.path.join(claude, "rules")
    for path in (_instr_rule_files(rules) if os.path.isdir(rules) else ()):
        add(path, "rule")
    return {"files": rows, "truncated": state["cut"], "home": home, "hook": _instr_hook_installed(claude)}


def instr_main(request):
    """``request`` 是一段 JSON，只认 ``{"op": "scan"}``：家目录固定是 ``~``，请求改不了它，也指不了任何路径。"""
    asked = json.loads(request)
    answer = instr_scan(os.path.expanduser("~")) if asked.get("op") == "scan" else {"error": "bad_request"}
    print(json.dumps(answer))
