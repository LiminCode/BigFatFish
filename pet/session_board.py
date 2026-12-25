# -*- coding: utf-8 -*-
"""会话看板：把所有 Claude Code 对话（本机 + WSL）排成一张能清点的表（纯逻辑 + 读文件，零 Qt）。

会话小鱼回答的是「哪个进程在动」；这里回答的是「我手上有哪些对话、哪些在等我、哪些早该收掉」。
一个对话的内容在 ``~/.claude/projects/<启动目录编码>/<会话ID>.jsonl``——编辑器里的标签页只是指向它的指针，
关掉不丢。所以这张表按**对话记录**列，不按进程列：进程不在的、三个月前的都在。

四块：

- 扫描（``scan_local`` / ``scan_wsl``）：最近 ``SCAN_DAYS`` 天动过的对话记录，每份只取头尾里的几个字段
  （目录、入口、分支、标题、最后一句提问、Claude 最后说的那段）。那是 Claude Code 的**内部格式**，读不到就少一个字段，绝不因此出错。
  WSL 那一侧是一次 ``wsl.exe``：在发行版里用 grep 把字段挑出来，不把整段记录搬过来。
- 决定（``BoardDecisions``）：用户在看板上点的「完成」「搁置到某天」和写下的一句「下一步」，落盘到
  ``session-board.json``。只存会话 ID、通道、时间、那句话和「当时最后一句提问」的摘要（不是原文）。
- 归类（``build``）：扫到的对话 + 此刻活着的会话 + 决定 → 每行落在哪一栏。完成 / 搁置在对话**又动了**
  （在干活、等批准，或最后一句提问换了）时自动作废——和会话小鱼「关闭这只」同一个道理。
  「等你」那一栏里真有一个 Claude 停着等人的行另排一个名次（``waiting_order``）：页面让它们流动，把等得最久的标成「下一个」。
- 主题（``topic_of``）：标题或分支里像工单号的那一段 → 所在工作区 → 文件夹名；看板按它把同一件事的对话归到一起。

阻塞调用（读文件、起 wsl.exe）都由调用方放到后台线程。
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import logging
import os
import re
import time
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Callable, Iterable

from . import antigravity_records, claude_hooks, claude_session_info, json_store
from .claude_session_history import WSL_AGENT, normalize_cwd, parse_transcript_head

log = logging.getLogger(__name__)

BOARD_FILE = "session-board.json"
LOCAL_AGENT = "claude"
ANTIGRAVITY, ANTIGRAVITY_WSL = antigravity_records.AGENT, antigravity_records.AGENT_WSL
GEMINI = claude_session_info.GEMINI
AGENTS = (LOCAL_AGENT, WSL_AGENT, ANTIGRAVITY, ANTIGRAVITY_WSL, GEMINI)
#: 记录在 WSL 里的通道：目录是 POSIX 的，行上带 WSL 记号
WSL_AGENTS = (WSL_AGENT, ANTIGRAVITY_WSL)
Key = tuple[str, str]

#: 扫多久以内动过的对话、最多多少份（按最后改动时间从新到旧）
SCAN_DAYS = 90
SCAN_LIMIT = 400
HEAD_BYTES = 64 * 1024
TAIL_BYTES = 256 * 1024
#: 页面上「最后一句提问」「Claude 最后说的」「下一步」的长度上限
PROMPT_MAX = 240
REPLY_MAX = 240
NOTE_MAX = 300
#: 分栏的两条线：这么多天没动算「这周」之外 / 算该清点了
RECENT_DAYS = 3
STALE_DAYS = 7
#: 标着「在干活」、对话记录却这么久没有一条新的：多半停在一个等用户点的弹窗上（那种工具调用不发 hook，
#: 肥鱼那一层不知道它在等人），归到「等你」。前台命令最长跑 10 分钟，所以这条线在它之外。
QUIET_WORKING_S = 15 * 60.0
#: 「搁置」能选的天数
PARK_CHOICES = (1, 3, 7)
_DAY_S = 86400.0

STATE_DONE, STATE_PARKED, STATE_DUE = "done", "parked", "due"
#: 栏的顺序 = 页面从上到下：要人管的在前，收掉的在后
SECTIONS = ("attention", "working", "fav", "recent", "week", "stale", "undated", "parked", "done")

_STEM_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F-]{20,}$")
_KEY_RE = re.compile(r"^(claude|claude_wsl|antigravity|antigravity_wsl|gemini):([0-9A-Za-z][0-9A-Za-z-]{7,63})$")
#: 标题里的工单号：大写项目键 + 至少两位数字。分支里的不分大小写，但只认开头或 ``/`` 之后的那一段。
_TICKET_TITLE_RE = re.compile(r"(?<![A-Za-z0-9])([A-Z][A-Z0-9]{1,9})-(\d{2,7})(?![A-Za-z0-9])")
_TICKET_BRANCH_RE = re.compile(r"(?:^|/)([A-Za-z][A-Za-z0-9]{1,9})-(\d{2,7})(?![A-Za-z0-9])")
#: 长得像工单号、其实是技术名词或分支惯用词的前缀
_NOT_TICKETS = frozenset({"SHA", "ISO", "UTF", "CVE", "RFC", "HTTP", "TLS", "AES", "RSA", "MD", "PEP", "ADR", "ES", "PY",
                          "PYTHON", "GPT", "CLAUDE", "V", "RC", "STAG", "PROD", "DEV", "QA", "RELEASE", "HOTFIX", "BUGFIX",
                          "FEATURE", "FEAT", "FIX", "VERSION", "SPRINT", "PATCH", "UPDATE", "TEST", "TMP", "BACKUP", "SNAPSHOT"})


def parse_key(text) -> Key | None:
    """页面上的行键 ``通道:会话ID`` → ``(通道, 会话ID)``；不像的返回 None（它会被拿去查表，也会拼进命令行）。"""
    match = _KEY_RE.match(str(text or ""))
    return (match.group(1), match.group(2)) if match else None


def key_text(key: Key) -> str:
    return f"{key[0]}:{key[1]}"


def digest(text: str) -> str:
    """一句话的摘要（落盘用：记「当时最后一句提问是哪一句」，不存原文）。空串的摘要是空串。"""
    text = str(text or "").strip()
    return hashlib.sha1(text.encode("utf-8", "replace")).hexdigest()[:12] if text else ""


def _clean(value, limit: int) -> str:
    return " ".join(str(value or "").split())[:limit]


_MD_LINE_RE = re.compile(r"^\s*(?:#{1,6}|>)\s+", re.M)


def _plain(value, limit: int) -> str:
    """Claude 的回答 → 一行字：去掉标题 / 引用的行首记号、粗体和代码的记号，空白并成一个空格。"""
    text = _MD_LINE_RE.sub("", str(value or "")).replace("**", "").replace("`", "")
    return _clean(text, limit)


# ---------------------------------------------------------------- 扫描
#: 发行版里跑的那一段。``$1`` = 天数，``$2`` = 份数上限。每份输出：
#: ``@@file <改动时间> <字节数> <路径>``，头部里 cwd / entrypoint / gitBranch 各自**最靠前**的一次，``@@tail``，
#: 尾部里 customTitle / aiTitle / lastPrompt / gitBranch 各自**最靠后**的一次（截到 900 字符），和 timestamp **最大**的
#: 一次（最后一条带时间的记录；取最大不取最靠后，是因为一条记录里时间后面还可能跟着工具结果里的旧时间）。
#: 然后是 Claude 在主对话里最后一段文字，写成 ``"lastReply":"…"``（子代理、出错提示、补位的那条不算；见 ``last_reply``）。
#: 最后两行 ``"replyLine":"N"`` / ``"userLine":"M"``：尾部里 Claude 最后一次在主对话里说话、用户最后一次在主对话里说话各在第几行
#: （没有是 0）。规矩和本机那边的 ``speaker_lines`` 一字不差——改一边必须改另一边，``NOT_A_REPLY`` / ``NOT_A_PROMPT`` 的每一项
#: 这里都要有（测试守着）。awk 只拿整行做匹配、不碰字段：一行几百 KB 也不会撞上「字段太多」。
_SPEAKER_AWK = r'''awk '
      !/^[{]/ || /"isSidechain":true/ {next}
      /"type":"assistant"/ {if (!/"isApiErrorMessage":true/ && !/"model":"<synthetic>"/ && /"type":"text","text":"[^"]/) a=NR; next}
      /"type":"user"/ && !/"isMeta":true/ && !/"type":"tool_result"/ && !/"isCompactSummary":true/ && !/<command-name>/ && !/<local-command-/ {u=NR}
      END {printf "\"replyLine\":\"%d\"\n\"userLine\":\"%d\"\n", a, u}' '''

WSL_SCAN_SCRIPT = r'''
echo "@@distro ${WSL_DISTRO_NAME:-}"
d="$HOME/.claude/projects"
[ -d "$d" ] || exit 0
find "$d" -mindepth 2 -maxdepth 2 -name '*.jsonl' -mtime "-${1:-90}" -printf '%T@ %s %p\n' 2>/dev/null \
  | sort -rn | head -n "${2:-400}" | while read -r t s p; do
    echo "@@file $t $s $p"
    head -c ''' + str(HEAD_BYTES) + r''' "$p" 2>/dev/null \
      | grep -o -e '"cwd":"[^"]*"' -e '"entrypoint":"[^"]*"' -e '"gitBranch":"[^"]*"' \
      | awk -F'":"' '!seen[$1]++'
    echo "@@tail"
    tail -c ''' + str(TAIL_BYTES) + r''' "$p" 2>/dev/null \
      | grep -o -e '"customTitle":"\(\\.\|[^"\\]\)*"' -e '"aiTitle":"\(\\.\|[^"\\]\)*"' \
                -e '"lastPrompt":"\(\\.\|[^"\\]\)*"' -e '"gitBranch":"[^"]*"' -e '"timestamp":"20[0-9T:.-]*Z"' \
      | awk -F'":"' '$1=="\"timestamp"{if($0>v[$1])v[$1]=$0;next} {v[$1]=substr($0,1,900)} END{for(k in v) print v[k]}'
    tail -c ''' + str(TAIL_BYTES) + r''' "$p" 2>/dev/null | grep -F '"type":"assistant"' \
      | grep -vF -e '"isSidechain":true' -e '"isApiErrorMessage":true' -e '"model":"<synthetic>"' \
      | grep -o '"type":"text","text":"\(\\.\|[^"\\]\)*"' | tail -n 1 | cut -c1-900 \
      | sed 's/^"type":"text","text":/"lastReply":/'
    tail -c ''' + str(TAIL_BYTES) + r''' "$p" 2>/dev/null | ''' + _SPEAKER_AWK + r'''
done
:
'''

#: 只问几份记录「是不是在等回复、从哪一刻起」（认领开着的对话时用，见 ``awaiting_since_wsl``）。``$@`` = 会话 ID。
#: 输出和 ``WSL_SCAN_SCRIPT`` 同一个形状（``@@file`` / ``@@tail`` / 字段行），所以用同一个解析。
WSL_AWAIT_SCRIPT = r'''
echo "@@distro ${WSL_DISTRO_NAME:-}"
for s in "$@"; do
    p=$(ls "$HOME"/.claude/projects/*/"$s".jsonl 2>/dev/null | head -n 1)
    [ -n "$p" ] || continue
    echo "@@file $(stat -c '%Y %s' "$p" 2>/dev/null) $p"
    echo "@@tail"
    tail -c ''' + str(TAIL_BYTES) + r''' "$p" 2>/dev/null | grep -o '"timestamp":"20[0-9T:.-]*Z"' | sort | tail -n 1
    tail -c ''' + str(TAIL_BYTES) + r''' "$p" 2>/dev/null | ''' + _SPEAKER_AWK + r'''
done
:
'''

_FIELD_LINE_RE = re.compile(r'^"([A-Za-z]+)":"(.*)$')


def _json_text(raw: str) -> str:
    """``"键":"值"`` 里值的那一段（可能被截断过，末尾的引号也可能不在了）→ 文字。按 JSON 字符串解；
    截断把转义劈开了就一个字符一个字符往回退，退不出来就把反斜杠转义原样留着。"""
    body = raw[:-1] if raw.endswith('"') and not raw.endswith('\\"') else raw
    for cut in range(0, 7):
        piece = body[:len(body) - cut] if cut else body
        try:
            return str(json.loads('"' + piece + '"'))
        except ValueError:
            continue
    return body


def parse_field_lines(lines: Iterable[str]) -> dict[str, str]:
    """``"键":"值"`` 的那些行 → ``{键: 文字}``；同一个键只认第一次出现（脚本已经挑好了要哪一次）。"""
    found: dict[str, str] = {}
    for line in lines:
        match = _FIELD_LINE_RE.match(line.strip())
        if match and match.group(1) not in found:
            found[match.group(1)] = _json_text(match.group(2))
    return found


_STAMP_RE = re.compile(r'"timestamp":"(20[0-9T:.-]*Z)"')


def last_stamp(text: str) -> str:
    """一段记录里最大的那个 ``timestamp``（ISO、UTC、带 ``Z``，所以按字符串比就是按时间比）；没有就是空。
    消息文字里引用的时间不会被认成记录的时间：那里的引号是转义过的。"""
    return max(_STAMP_RE.findall(text), default="")


def activity_time(stamp: str, modified: float) -> float:
    """这个对话最后一次真的动是什么时候：最后一条带时间的记录。开着的会话空闲时也会往记录里追加不带时间的簿记行，
    文件的修改时间会比它新；没有带时间的记录、认不出来、或者比修改时间还晚（工具结果里带的未来时间），就用修改时间。"""
    try:
        at = dt.datetime.fromisoformat(str(stamp or "").replace("Z", "+00:00")).timestamp()
    except ValueError:
        return float(modified)
    return at if 0.0 < at <= modified else float(modified)


def _row(agent: str, session_id: str, head: dict, tail: dict, *, seen: float, size: int, path: str, distro: str = "") -> dict | None:
    """``seen`` 传进来的是文件的修改时间；行里的 ``seen`` 是最后活动的时刻（见 ``activity_time``）。"""
    cwd = normalize_cwd(agent, head.get("cwd") or tail.get("cwd") or "")
    if not _STEM_RE.match(session_id):
        return None
    seen = activity_time(tail.get("timestamp", ""), seen)
    try:
        awaiting = int(tail.get("replyLine") or 0) > int(tail.get("userLine") or 0)
    except (TypeError, ValueError):
        awaiting = False
    return {"agent": agent, "session_id": session_id, "cwd": cwd, "entrypoint": str(head.get("entrypoint") or ""),
            "git_branch": str(tail.get("gitBranch") or head.get("gitBranch") or ""),
            "title": _clean(tail.get("customTitle") or tail.get("aiTitle"), 120),
            "last_prompt": _clean(tail.get("lastPrompt"), PROMPT_MAX), "last_reply": _plain(tail.get("lastReply"), REPLY_MAX),
            "seen": float(seen), "size": int(size), "awaiting": awaiting,
            "path": str(path), "distro": distro}


def parse_wsl_scan(text: str) -> list[dict]:
    """``WSL_SCAN_SCRIPT`` 的输出 → 扫到的对话（见 ``_row`` 的字段）。坏掉的块跳过。"""
    distro, found = "", []
    block: dict | None = None

    def close() -> None:
        if block is None:
            return
        item = _row(WSL_AGENT, PurePosixPath(block["path"]).stem, parse_field_lines(block["head"]),
                    parse_field_lines(block["tail"]), seen=block["seen"], size=block["size"], path=block["path"], distro=distro)
        if item is not None:
            found.append(item)

    for line in text.replace("\r\n", "\n").split("\n"):        # 不用 splitlines：正文里的 U+2028 也会被它当成换行
        if line.startswith("@@distro "):
            distro = line[len("@@distro "):].strip()
        elif line.startswith("@@file "):
            close()
            parts = line[len("@@file "):].split(" ", 2)
            try:
                block = {"seen": float(parts[0]), "size": int(parts[1]), "path": parts[2], "head": [], "tail": [], "part": "head"}
            except (IndexError, ValueError):
                block = None
        elif block is None:
            continue
        elif line == "@@tail":
            block["part"] = "tail"
        else:
            block[block["part"]].append(line)
    close()
    return found


def scan_wsl(*, runner=claude_hooks.run_wsl, days: int = SCAN_DAYS, limit: int = SCAN_LIMIT) -> list[dict] | None:
    """WSL 默认发行版里的对话（阻塞：一次 wsl.exe）。**问不出来返回 None**，不是空列表：调用方要分得清
    「那边一个对话都没有」和「这一次没问到」（后者不能把那一侧的决定当成没主的清掉）。"""
    code, out = runner(["-e", "sh", "-c", WSL_SCAN_SCRIPT, "sh", str(int(days)), str(int(limit))])
    if code != 0 and "@@distro" not in out:
        return None
    return parse_wsl_scan(out)


def last_reply(text: str) -> str:
    """一段记录尾部里 Claude 在**主对话**里说的最后一段文字（一条记录只放一个内容块，取最靠后的文字块）。
    子代理的（``isSidechain``）、出错提示（``isApiErrorMessage``）、Claude Code 自己补位的（模型 ``<synthetic>``）不算。
    没有就是空。"""
    for line in reversed(text.split("\n")):
        if '"assistant"' not in line or not line.startswith("{"):
            continue
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if not isinstance(entry, dict) or entry.get("type") != "assistant" or entry.get("isSidechain") or entry.get("isApiErrorMessage"):
            continue
        message = entry.get("message") if isinstance(entry.get("message"), dict) else {}
        if message.get("model") == "<synthetic>" or not isinstance(message.get("content"), list):
            continue
        for block in reversed(message["content"]):
            if isinstance(block, dict) and block.get("type") == "text" and str(block.get("text") or "").strip():
                return str(block["text"])
    return ""


#: 「主对话里谁最后说话」认的字样，本机（``speaker_lines``）和发行版里的 awk（``WSL_SCAN_SCRIPT``）是同一套。
#: 记录是紧凑的 JSON：结构里的引号不带反斜杠，正文里的引号是转义过的，所以这些字样只在结构里匹配得到——
#: 提问或回答的正文里写了 ``"type":"assistant"`` 也不会被认错。
NOT_A_REPLY = ('"isApiErrorMessage":true', '"model":"<synthetic>"')          # Claude 的记录里：出错提示、Claude Code 补位的那条
NOT_A_PROMPT = ('"isMeta":true', '"type":"tool_result"', '"isCompactSummary":true',   # user 类型的记录里：簿记、工具结果、压缩摘要、
                '<command-name>', '<local-command-')                                    # 斜杠命令和它的输出——都不是用户在回话
_SPOKEN_TEXT_RE = re.compile(r'"type":"text","text":"[^"]')


def speaker_lines(text: str) -> tuple[int, int]:
    """一段记录尾部里，Claude 最后一次在主对话里说话（有文字的那种）、用户最后一次在主对话里说话，各在第几行（没有是 0）。

    前一个比后一个大 = Claude 答完了、用户还没回。子代理的记录（``isSidechain``）两边都不算。只按 ``\n`` 分行、整行做匹配，
    和发行版里那段 awk 一个做法。用户打断（``[Request interrupted by user]``）算用户说话：最后动手的是他。"""
    reply = user = 0
    for number, line in enumerate(text.split("\n"), start=1):
        if not line.startswith("{") or '"isSidechain":true' in line:
            continue
        if '"type":"assistant"' in line:
            if not any(mark in line for mark in NOT_A_REPLY) and _SPOKEN_TEXT_RE.search(line):
                reply = number
        elif '"type":"user"' in line and not any(mark in line for mark in NOT_A_PROMPT):
            user = number
    return reply, user


def awaiting_since_local(path: Path | str) -> float:
    """本机一份记录是不是在等用户回话：最后说话的是 Claude → 最后那条记录的时刻（Unix 秒）；不是、读不了 → 0。

    认领一个开着的、休息中的对话时问的（小鱼那一层的「等你回复」只在内存里，重启就没了，记录还在）。读尾部 256 KB。"""
    if not path:
        return 0.0
    try:
        modified = os.stat(path).st_mtime
    except OSError:
        return 0.0
    text = claude_session_info.read_tail(path, TAIL_BYTES)
    reply, user = speaker_lines(text)
    return float(activity_time(last_stamp(text), modified)) if reply > user else 0.0


def awaiting_since_wsl(session_ids: Iterable[str], *, runner=claude_hooks.run_wsl) -> dict[str, float]:
    """WSL 里几份记录各自是不是在等用户回话（口径同 ``awaiting_since_local``）：``{会话ID: 时刻或 0}``，一次 wsl.exe 问完。

    不像会话 ID 的不往里传；没有要问的不起 wsl.exe；没问到返回空（调用方当都不在等）。找不到记录的会话不在结果里。"""
    wanted = [sid for sid in dict.fromkeys(str(item) for item in session_ids) if _STEM_RE.match(sid)]
    if not wanted:
        return {}
    code, out = runner(["-e", "sh", "-c", WSL_AWAIT_SCRIPT, "sh", *wanted])
    if code != 0 and "@@distro" not in out:
        return {}
    return {row["session_id"]: (float(row["seen"]) if row["awaiting"] else 0.0) for row in parse_wsl_scan(out)}


def _tail_fields(text: str) -> dict:
    parsed = claude_session_info.parse_transcript_tail(text)
    reply, user = speaker_lines(text)
    return {"customTitle": parsed.get("title", ""), "lastPrompt": parsed.get("last_prompt", ""),
            "gitBranch": parsed.get("git_branch", ""), "cwd": parsed.get("cwd", ""), "timestamp": last_stamp(text),
            "lastReply": last_reply(text), "replyLine": str(reply), "userLine": str(user)}


def scan_local(home: Path | None = None, *, days: int = SCAN_DAYS, limit: int = SCAN_LIMIT, now: float | None = None) -> list[dict]:
    """本机 ``~/.claude/projects`` 里的对话（阻塞：读文件）。"""
    projects = (home or Path.home()) / ".claude" / "projects"
    cutoff = (time.time() if now is None else now) - days * _DAY_S
    recent: list[tuple[float, int, Path]] = []
    try:
        for path in projects.glob("*/*.jsonl"):
            if not _STEM_RE.match(path.stem):
                continue
            try:
                stat = path.stat()
            except OSError:
                continue
            if stat.st_mtime >= cutoff:
                recent.append((stat.st_mtime, stat.st_size, path))
    except OSError:
        return []
    found = []
    for mtime, size, path in sorted(recent, key=lambda item: -item[0])[:limit]:
        try:
            with open(path, "rb") as handle:
                head_text = handle.read(HEAD_BYTES).decode("utf-8", "replace")
        except OSError:
            continue
        head = parse_transcript_head(head_text)
        item = _row(LOCAL_AGENT, path.stem, {"cwd": head.get("cwd", ""), "entrypoint": head.get("entrypoint", ""),
                                             "gitBranch": head.get("git_branch", "")},
                    _tail_fields(claude_session_info.read_tail(path, TAIL_BYTES)), seen=mtime, size=size, path=str(path))
        if item is not None:
            found.append(item)
    return found


def _antigravity_row(agent: str, item: dict, distro: str = "") -> dict:
    """``antigravity_records.read_rows`` 的一行 → 看板的一行（和 ``_row`` 同样的字段）。"""
    cwd = str(item.get("cwd") or "")
    return {"agent": agent, "session_id": str(item["session_id"]), "cwd": cwd if agent in WSL_AGENTS else normalize_cwd(agent, cwd),
            "entrypoint": str(item.get("entry") or ""), "git_branch": "", "title": _clean(item.get("title"), 120),
            "last_prompt": _clean(item.get("last_prompt"), PROMPT_MAX), "last_reply": _plain(item.get("last_reply"), REPLY_MAX),
            "seen": float(item.get("seen") or 0.0), "size": int(item.get("size") or 0), "awaiting": bool(item.get("awaiting")),
            "path": str(item.get("path") or ""), "distro": distro}


def scan_antigravity(home: Path | None = None, *, days: int = SCAN_DAYS, limit: int = SCAN_LIMIT) -> list[dict]:
    """本机 Antigravity 的对话（阻塞：读它的对话库和每份记录的尾部）。"""
    rows = antigravity_records.read_rows(str((home or Path.home()) / ".gemini"), days=days, limit=limit)
    return [_antigravity_row(ANTIGRAVITY, item) for item in rows]


def scan_antigravity_wsl(*, runner=claude_hooks.run_wsl, days: int = SCAN_DAYS, limit: int = SCAN_LIMIT) -> list[dict] | None:
    """WSL 里 Antigravity（多半是命令行 ``agy``）的对话：把读它的那个模块喂给发行版里的 ``python3``。问不出来返回 ``None``。"""
    request = json.dumps({"days": int(days), "limit": int(limit)})
    source = Path(antigravity_records.__file__).read_text(encoding="utf-8") + f"\nrecords_main({request!r})\n"
    code, out = runner(["-e", "python3", "-"], input_text=source)
    try:
        data = json.loads(out.strip().splitlines()[-1]) if code == 0 else None
        return None if data is None else [_antigravity_row(ANTIGRAVITY_WSL, item, str(data.get("distro") or "")) for item in data["rows"]]
    except (IndexError, KeyError, TypeError, ValueError):
        return None


def scan_gemini(store: Path | str) -> list[dict] | None:
    """Gemini 客户端侧栏里的对话：读肥鱼自己记着的那张表（``gemini_sessions.GeminiBook``）。还没有表时是 ``None``（没问到）。"""
    from .gemini_sessions import CHAT_URL, read_store

    if not Path(store).is_file():
        return None
    return [{"agent": GEMINI, "session_id": row["id"], "cwd": "", "entrypoint": GEMINI, "git_branch": "", "title": _clean(row["title"], 120),
             "last_prompt": "", "last_reply": "", "seen": row["seen"], "size": 0, "awaiting": False, "path": "", "distro": "",
             "url": CHAT_URL + row["id"]} for row in read_store(Path(store))]


# ---------------------------------------------------------------- 决定
class BoardDecisions:
    """``{(通道, 会话ID): {"state", "until", "note", "at", "sig"[, "fav"]}}``，变了就写盘。不是线程安全的：只在 GUI 线程上用。

    ``state``：``done`` / ``parked`` / 空（只有一句「下一步」或只有收藏）。``until``：搁置到哪一刻（Unix 秒）。
    ``sig``：做决定时那个对话最后一句提问的摘要——之后摘要变了就是它又被用了，决定作废（见 ``build``）。
    ``fav``：用户收藏了这个对话。只在收藏时有这一项（``True``），没收藏的行记下来的样子和以前一样。它不是决定：
    对话又被用了、标完成 / 搁置、放回「继续」、删掉下一步都不动它，只有 ``set_fav(key, False)`` 去掉。

    盘上那份读不了时（``load``）页面照样能看，只是没有记号；每个「改」都会先再读一次，还是不行就抛
    ``json_store.StoreUnreadable``，不拿手上这份空的去盖它——这些记号只在这一个文件里。
    """

    def __init__(self, path: Path | str | None = None, *, clock: Callable[[], float] = time.time) -> None:
        self._path = Path(path) if path else None
        self._clock = clock
        self._entries: dict[Key, dict] = {}
        self._unreadable: json_store.StoreUnreadable | None = None

    # ---------------------------------------------------------------- 读
    def get(self, key) -> dict:
        return dict(self._entries.get(tuple(key), {}))

    def snapshot(self) -> dict[Key, dict]:
        return {key: dict(entry) for key, entry in self._entries.items()}

    def __len__(self) -> int:
        return len(self._entries)

    # ---------------------------------------------------------------- 改
    def _ready(self) -> None:
        if self._unreadable is not None:
            self.load()
        if self._unreadable is not None:
            raise self._unreadable

    def mark(self, key, state: str, *, until: float = 0.0, sig: str = "") -> bool:
        """标成完成 / 搁置。返回有没有变化。"""
        self._ready()
        key = tuple(key)
        if state not in (STATE_DONE, STATE_PARKED) or len(key) != 2 or not all(key):
            return False
        entry = self._entries.get(key, {})
        fresh = {"state": state, "until": float(until) if state == STATE_PARKED else 0.0, "note": str(entry.get("note") or ""),
                 "at": float(self._clock()), "sig": str(sig or "")}
        if entry.get("fav"):
            fresh["fav"] = True
        if {name: entry.get(name) for name in ("state", "until", "sig")} == {name: fresh[name] for name in ("state", "until", "sig")}:
            return False
        self._entries[key] = fresh
        self.save()
        return True

    def clear(self, keys: Iterable) -> int:
        """把这些对话放回「继续」：决定去掉，写过的「下一步」和收藏留着。返回改了几条。"""
        self._ready()
        changed = 0
        for key in (tuple(key) for key in keys):
            entry = self._entries.get(key)
            if entry is None or not entry.get("state"):
                continue
            changed += 1
            if entry.get("note") or entry.get("fav"):
                kept = {"state": "", "until": 0.0, "note": str(entry.get("note") or ""), "at": float(self._clock()), "sig": ""}
                if entry.get("fav"):
                    kept["fav"] = True
                self._entries[key] = kept
            else:
                del self._entries[key]
        if changed:
            self.save()
        return changed

    def set_note(self, key, text: str) -> bool:
        self._ready()
        key = tuple(key)
        if len(key) != 2 or not all(key):
            return False
        note = _clean(text, NOTE_MAX)
        entry = self._entries.get(key)
        if entry is None:
            if not note:
                return False
            entry = self._entries[key] = {"state": "", "until": 0.0, "note": "", "at": float(self._clock()), "sig": ""}
        if entry.get("note", "") == note:
            return False
        entry["note"] = note
        if not note and not entry.get("state") and not entry.get("fav"):
            del self._entries[key]
        self.save()
        return True

    def set_fav(self, key, on: bool) -> bool:
        """收藏 / 取消收藏。返回有没有变化。取消后这一条要是什么都不剩（没有决定、没有下一步）就整条去掉。"""
        self._ready()
        key = tuple(key)
        if len(key) != 2 or not all(key):
            return False
        entry = self._entries.get(key)
        if bool(entry and entry.get("fav")) == bool(on):
            return False
        if on:
            if entry is None:
                entry = self._entries[key] = {"state": "", "until": 0.0, "note": "", "at": float(self._clock()), "sig": ""}
            entry["fav"] = True
        else:
            entry.pop("fav", None)
            if not entry.get("state") and not entry.get("note"):
                del self._entries[key]
        self.save()
        return True

    def prune(self, keep: Iterable, agents: Iterable[str]) -> int:
        """只留还扫得到的对话的决定。``agents``：这一次**问到了**的通道——没问到的那一侧（WSL 没回话）一条都不动。
        收藏的不清：扫描只看最近 ``SCAN_DAYS`` 天、最多 ``SCAN_LIMIT`` 份，收藏的对话掉出这个范围时表上没有它，
        但记号留着——它再被用到、重新扫得到时还是收藏。"""
        self._ready()
        wanted = {tuple(key) for key in keep}
        asked = set(agents)
        stale = [key for key, entry in self._entries.items() if key[0] in asked and key not in wanted and not entry.get("fav")]
        for key in stale:
            del self._entries[key]
        if stale:
            self.save()
        return len(stale)

    # ---------------------------------------------------------------- 盘
    def load(self) -> None:
        self._entries.clear()
        self._unreadable = None
        if self._path is None:
            return
        try:
            rows = json_store.load_rows(self._path, "sessions")
        except json_store.StoreUnreadable as exc:
            log.warning("会话看板：%s", exc)
            self._unreadable = exc
            return
        for row in rows:
            key = parse_key(f"{row.get('agent')}:{row.get('session_id')}")
            state = row.get("state") if row.get("state") in (STATE_DONE, STATE_PARKED) else ""
            note = _clean(row.get("note"), NOTE_MAX)
            fav = row.get("fav") is True
            if key is None or not (state or note or fav):
                continue
            try:
                until, at = float(row.get("until") or 0.0), float(row.get("at") or 0.0)
            except (TypeError, ValueError):
                until, at = 0.0, 0.0
            self._entries[key] = {"state": state, "until": until if state == STATE_PARKED else 0.0, "note": note, "at": at,
                                  "sig": str(row.get("sig") or "")[:40]}
            if fav:
                self._entries[key]["fav"] = True

    def save(self) -> bool:
        if self._path is None:
            return False
        rows = [{"agent": agent, "session_id": sid, **entry} for (agent, sid), entry in self._entries.items()]
        try:
            json_store.save(self._path, {"version": 1, "sessions": rows})
            return True
        except OSError:
            log.warning("会话看板：写入 %s 失败", self._path, exc_info=True)
            return False


# ---------------------------------------------------------------- 归类
def folder_of(agent: str, cwd: str) -> str:
    if not cwd:
        return ""
    return (PurePosixPath(cwd) if agent in WSL_AGENTS else PureWindowsPath(cwd)).name


_WORKTREE_RE = re.compile(r"^(.*?)[\\/]\.claude[\\/]worktrees[\\/][^\\/]+$")


def project_of(agent: str, cwd: str) -> str:
    """这个目录算哪个项目：文件夹名；Claude Code 自己建的 worktree（``<仓库>/.claude/worktrees/<名字>``）算回那个仓库——
    不然同一个仓库的对话会按随机的 worktree 名散成一堆主题。"""
    match = _WORKTREE_RE.match(str(cwd or "").rstrip("\\/"))
    return folder_of(agent, match.group(1) if match else cwd)


def ticket_of(title: str, branch: str) -> str:
    """标题或分支里像工单号的那一段（大写）；没有就是空。"""
    for regex, text in ((_TICKET_TITLE_RE, title), (_TICKET_BRANCH_RE, branch)):
        for match in regex.finditer(str(text or "")):
            if match.group(1).upper() not in _NOT_TICKETS:
                return f"{match.group(1).upper()}-{match.group(2)}"
    return ""


def topic_of(title: str, branch: str, workspace: str, folder: str) -> str:
    """这个对话算哪件事：工单号 → 所在工作区 → 文件夹名。"""
    return ticket_of(title, branch) or str(workspace or "") or str(folder or "")


_TURN_PHASES = ("working", "waiting", "review")      # 这几个阶段的起点是一回合里真发生的事，比对话记录的修改时间新就用它


def effective_state(decision: dict, *, phase: str, sig: str, now: float) -> str:
    """决定此刻还算不算数：``done`` / ``parked`` / ``due``（搁置到期了）/ 空（没有决定，或对话又动了、决定作废）。"""
    state = decision.get("state") or ""
    if state not in (STATE_DONE, STATE_PARKED):
        return ""
    if phase in ("working", "waiting"):
        return ""
    if decision.get("sig") and sig and decision["sig"] != sig:
        return ""                                    # 最后一句提问换了：它又被用过
    if state == STATE_PARKED and float(decision.get("until") or 0.0) <= now:
        return STATE_DUE
    return state


def section_of(*, state: str, phase: str, age_days: float, stalled: bool = False, fav: bool = False, dated: bool = True) -> str:
    """一行落在哪一栏（``SECTIONS`` 里的一个）。``stalled``：标着在干活、记录却很久没动（见 ``QUIET_WORKING_S``）。

    ``fav``：用户收藏了它。状态在先：标了完成 / 搁置的、在等你的、在跑的照旧去那几栏（行上带着星）；
    其余的不管多久没动都在「收藏」那一栏，不落进「最近 3 天 / 这一周 / 超过 7 天」。"""
    if state == STATE_DONE:
        return "done"
    if state == STATE_PARKED:
        return "parked"
    if state == STATE_DUE or stalled or phase in ("waiting", "review"):
        return "attention"
    if phase == "working":
        return "working"
    if fav:
        return "fav"
    if not dated:
        return "undated"                             # 只知道先后、没有时间（Gemini 侧栏里的旧对话）
    if age_days < RECENT_DAYS:
        return "recent"
    return "week" if age_days < STALE_DAYS else "stale"


def next_quiet_check(rows: Iterable[dict], *, now: float) -> int:
    """再过多少秒，「在跑」那一栏里最早的一行会被算成没动静（``QUIET_WORKING_S``）；没有这样的行给 0。

    页面拿它定一个闹钟，到点自己要一份新的：人不在的时候没有会话换阶段，一直挂着的看板不会自己重做，停在弹窗上的
    那一行就一直留在「在跑」。多给一两秒，保证到点时那一行确实已经越线。"""
    due = [float(row["seen"]) + QUIET_WORKING_S - now for row in rows if row["section"] == "working" and row["path"]]
    return int(min(due)) + 2 if due else 0


#: 这两个阶段是一个 Claude 停下来等人：等批准、回合结束等回复。标着在干活却没动静的（``stalled``）也算，见 ``holds_a_claude_up``
_BLOCKED_PHASES = ("waiting", "review")


def holds_a_claude_up(row: dict) -> bool:
    """这一行是不是有一个 Claude 停着、等人动手才能往下走：在「等你」那一栏，且是等批准 / 等回复 / 在干活却没动静。

    搁置到期的不算：它也在「等你」那一栏，但那是用户给自己定的提醒，没有谁停着等。用户搁置了、标了完成的也不算
    （它们不在这一栏）——他已经说过「现在不管」。"""
    return row["section"] == "attention" and (bool(row["stalled"]) or row["phase"] in _BLOCKED_PHASES)


def waiting_order(rows: Iterable[dict]) -> list[Key]:
    """停着等人的那些行（``holds_a_claude_up``）的键，**等得最久的在前**：先等的先办。

    从哪一刻起算等：行里的 ``seen``——等批准 / 等回复的是换到那个阶段的时刻（和最后一条带时间的记录取较大者），
    没动静的是记录不再有新行的那一刻。同一刻开始等的按通道、再按会话 ID 排，所以结果不随扫描的顺序变。"""
    waiting = sorted((float(row["seen"]), row["agent"], row["session_id"]) for row in rows if holds_a_claude_up(row))
    return [(agent, session_id) for _seen, agent, session_id in waiting]


def build(scanned: Iterable[dict], *, now: float, live: dict | None = None, decisions: dict | None = None,
          tabs: dict | None = None, workspaces: dict | None = None) -> dict:
    """扫到的对话 + 活着的会话 + 决定 → 看板的行。

    ``live``：``{键: {"phase", "title", "since", "cwd", "entrypoint"}}``（会话小鱼那一层给的；``phase`` 是显示阶段）。
    ``decisions``：``BoardDecisions.snapshot()``。``tabs``：``{会话ID: {"label", "open"}}``（VS Code 的状态库）。
    ``workspaces``：``{键: 工作区名}``（「最近的对话」里记着的）。

    返回 ``{"rows": [...], "reopened": [键…]}``：行按栏的顺序、栏内新的在前（搁置的按到期时间）；``reopened`` 是决定
    作废了的那些，调用方回 GUI 线程把它们从决定里清掉。活着却没扫到的会话（刚开、还没有记录）也有一行。
    每行的 ``wait`` 是它在 ``waiting_order`` 里的名次（1 = 等得最久），没有 Claude 停着等的是 0。
    扫到的行里 ``awaiting``（记录里最后说话的是 Claude）为真、又是开着且休息中的，阶段按「等你回复」算（``review``）。
    """
    live, decisions, tabs, workspaces = live or {}, decisions or {}, tabs or {}, workspaces or {}
    rows, reopened, seen_keys = [], [], set()

    def add(key: Key, item: dict) -> None:
        info = live.get(key) or {}
        phase = str(info.get("phase") or "")
        decision = decisions.get(key) or {}
        sig = digest(item.get("last_prompt", ""))
        state = effective_state(decision, phase=phase, sig=sig, now=now)
        if decision.get("state") and not state:
            reopened.append(key)
        seen = float(item.get("seen") or 0.0)
        if phase in _TURN_PHASES and info.get("since"):
            seen = max(seen, float(info["since"]))   # 休息中的起点可能只是肥鱼认领它的时刻（一启动就认领），不算活动
        if phase == "resting" and item.get("awaiting"):
            # 开着、回合结束了、记录里最后说话的是 Claude：用户还没回，算「等你回复」。小鱼那一层的「没看过」只在内存里，
            # 肥鱼重启、对话隔天被重新认领就丢了；记录不会丢。起点就是上面的 seen（最后那条记录的时刻），不拿认领的时刻
            phase = "review"
        tab = tabs.get(key[1]) or {}
        workspace = str(workspaces.get(key) or tab.get("label") or "")
        title = str(info.get("title") or item.get("title") or "")
        cwd = str(item.get("cwd") or info.get("cwd") or "")
        folder = folder_of(key[0], cwd)
        age_days = max(0.0, (now - seen) / _DAY_S) if seen > 0 else 0.0
        # 没扫到记录的（刚开的会话）只有阶段起点，没有凭据说它没动静
        stalled = phase == "working" and bool(item.get("path")) and now - seen >= QUIET_WORKING_S
        rows.append({
            "agent": key[0], "session_id": key[1], "title": title, "folder": folder, "cwd": cwd,
            "topic": topic_of(title, item.get("git_branch", ""), workspace, project_of(key[0], cwd)), "ticket": ticket_of(title, item.get("git_branch", "")),
            "entrypoint": str(item.get("entrypoint") or info.get("entrypoint") or ""), "git_branch": str(item.get("git_branch") or ""),
            "last_prompt": str(item.get("last_prompt") or ""), "last_reply": str(item.get("last_reply") or ""), "seen": seen, "age_days": age_days, "size": int(item.get("size") or 0),
            "path": str(item.get("path") or ""), "url": str(item.get("url") or ""), "distro": str(item.get("distro") or ""), "phase": phase, "live": bool(phase), "stalled": stalled,
            "state": state, "until": float(decision.get("until") or 0.0) if state in (STATE_PARKED, STATE_DUE) else 0.0,
            "note": str(decision.get("note") or ""), "workspace": workspace, "tab_open": bool(tab.get("open")),
            "fav": bool(decision.get("fav")),
            "section": section_of(state=state, phase=phase, age_days=age_days, stalled=stalled, fav=bool(decision.get("fav")), dated=seen > 0), "wait": 0,
        })

    for item in scanned:
        key = (str(item.get("agent") or ""), str(item.get("session_id") or ""))
        if key in seen_keys or not all(key):
            continue
        seen_keys.add(key)
        add(key, item)
    for key, info in live.items():
        if key not in seen_keys and info.get("phase"):
            add(key, {"seen": float(info.get("since") or now)})
    order = {name: index for index, name in enumerate(SECTIONS)}
    rows.sort(key=lambda row: (order[row["section"]], row["until"] if row["section"] == "parked" else -row["seen"]))
    rank = {key: index for index, key in enumerate(waiting_order(rows), start=1)}
    for row in rows:
        row["wait"] = rank.get((row["agent"], row["session_id"]), 0)
    return {"rows": rows, "reopened": reopened}
