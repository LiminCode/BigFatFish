# -*- coding: utf-8 -*-
"""工单页（``/report/work_tickets``，ADR 0038）：Jira 里我这个 sprint 的工单，每张带着工作知识库里提到它的笔记和相关的 Claude 对话。
**只展示，不改任何东西**——不改 Jira、不写工作知识库。纯逻辑在 ``pet/work_tickets.py``，WSL 里取数的那一段在
``pet/work_tickets_agent.py``；这里是把它喂给 WSL 的 ``TicketFetcher``、provider 和页面上的一个动作。

和别的报告页同一条路（ADR 0018）：provider 登记进 ``PanoramaService(reports=…)``，页面向 ``/api/report/work_tickets`` 要数据、
带编号等更新。provider 要起 ``wsl.exe``，所以标了 ``off_gui``：服务在请求线程上调它，它只回一次界面线程拿上下文
（``context()``：主题、这一组设置、有没有 WSL、会话看板那一份上下文）。

**什么时候去问 Jira**：只在有人开着这张页面的时候。页面在前台时每隔「刷新间隔」叫一声 ``refresh``；肥鱼自己没有定时器，
藏着的标签页也不叫（ADR 0010：不从定时器里唤醒发行版、不高频起进程）。两次之间别的重画（对话换了阶段）用缓存。

页面拿到的字典（页面不认功能，只认它）：

- ``title`` / ``theme`` / ``state``（``ok`` / ``off`` / ``no_wsl`` / ``no_site`` / ``unavailable``）/ ``message``（不是 ok 时的那句话）；
- ``fetched``（这份是几点取的）/ ``stale``（这一次没取到，摆的是上一次的）/ ``recheck``（再过多少秒页面该叫一声 refresh；0 = 不用）；
- ``jira``：``{state, text, seconds, truncated}``；``repo``：``{state, text, head}``；
- ``sprint`` / ``counts`` / ``statuses`` / ``points`` / ``groups`` / ``reports``：``work_tickets.build`` 给的，原样；每份笔记、每份报告多一项
  ``open``（在 VS Code 里打开它的地址，拼不出来是空串）。``reports`` 是「报告文件夹」里提到了工单的那几份（sprint 报告）：
  它们不算每张工单的笔记，页面在 sprint 名字旁边放链接。

动作 ``POST /api/actions/work_tickets {op}``：``refresh``（缓存还新就只重做这一页）/ ``refetch``（丢掉缓存再取）。
打开一个对话不在这里：页面直接用会话看板的动作（``session_board`` 的 ``jump``）。

隐私：工单、笔记标题、对话标题只在内存里、只经带令牌的接口给本机浏览器；不落盘、不进日志、没有离线快照。凭据不到这一侧。
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import threading
import time
from pathlib import Path
from typing import Callable
from urllib.parse import quote

from .. import claude_hooks, work_tickets_agent
from .. import session_board as sb
from .. import work_tickets as wt
from ..i18n import t
from .actions import ActionError
from .render import own_window

log = logging.getLogger(__name__)

REPORT = "work_tickets"
PAGE = "tickets"
ICON = "tickets-icon.svg"
ACTION = "work_tickets"
OPS = ("refresh", "refetch")
#: 等 WSL 里那一段多久：Jira 一页最多等 20 秒，最多翻 5 页，再加上起进程和 git
WSL_TIMEOUT_S = 130.0
#: 缓存比「刷新间隔」早这么多秒过期：页面按间隔叫的那一声总能取到新的
CACHE_SLACK_S = 5.0
#: 一张工单最多摆几个对话（活着的、新的在前）
SESSIONS_PER_TICKET = 6
_JIRA_STATES = ("no_site", "no_credential", "auth", "forbidden", "bad_query", "unreachable", "bad_answer")
_REPO_STATES = ("missing", "failed")


class TicketFetcher:
    """让 WSL 里的 ``work_tickets_agent`` 取一次数，带缓存。``read`` 在请求线程 / 后台线程上调（阻塞）。

    这一次没取到（``wsl.exe`` 没回话、Jira 报错）时沿用上一次取到的工单，标 ``stale``：一次抖动不该让整张表消失。
    换了设置（请求不一样了）就不沿用——那是另一份数据。"""

    def __init__(self, *, run_wsl: Callable = claude_hooks.run_wsl, clock: Callable[[], float] = time.monotonic) -> None:
        self._run_wsl, self._clock = run_wsl, clock
        self._lock = threading.Lock()
        self._request: dict | None = None
        self._last: dict | None = None        # 最近一次的结果（成不成都记）
        self._good: dict | None = None        # 最近一次 Jira 答上来的回答
        self._at = 0.0
        self._fresh = False

    def invalidate(self) -> None:
        self._fresh = False

    def _ask(self, request: dict) -> dict | None:
        source = Path(work_tickets_agent.__file__).read_text(encoding="utf-8") + f"\ntickets_agent_main({json.dumps(request)!r})\n"
        try:
            code, out = self._run_wsl(["-e", "python3", "-"], input_text=source, timeout=WSL_TIMEOUT_S)
            start = out.find("{")
            answer = json.loads(out[start:]) if code == 0 and start >= 0 else None
        except Exception:  # noqa: BLE001 - 起不来、超时、回的不是 JSON：对页面都是「那边没回话」
            answer = None
        return answer if isinstance(answer, dict) and isinstance(answer.get("jira"), dict) else None

    def read(self, settings: dict) -> dict:
        """``{"answer": 回答（没有可摆的是 None）, "state": ok / unavailable, "stale": 摆的是不是上一次的, "jira": 这一次 Jira 的那段}``。"""
        request = wt.request(settings)
        with self._lock:
            ttl = max(1.0, settings["refresh_seconds"] - CACHE_SLACK_S)
            if self._last is not None and self._fresh and self._request == request and self._clock() - self._at < ttl:
                return self._last
            if self._request != request:
                self._good = None
            answer = self._ask(request)
            if answer is None:
                result = {"answer": self._good, "state": "unavailable", "stale": self._good is not None, "jira": None}
            elif answer["jira"].get("state") == "ok":
                self._good = answer
                result = {"answer": answer, "state": "ok", "stale": False, "jira": answer["jira"]}
            else:
                result = {"answer": self._good, "state": "ok", "stale": self._good is not None, "jira": answer["jira"]}
            self._request, self._last, self._at, self._fresh = request, result, self._clock(), True
            return result


# ───────────────────────── 相关的对话 ─────────────────────────

def sessions_by_ticket(scanner, board: dict, now: float) -> dict:
    """会话看板的那张表按工单号归拢：``{工单号: [对话…]}``。工单号是看板从对话标题 / 分支名里认出来的（``session_board.ticket_of``）。
    扫描用看板自己的缓存（``BoardScanner``），所以开着看板时不会多扫一遍。出错按一个对话都没有算——这一列是锦上添花。"""
    from . import sessions as panorama_sessions

    try:
        scan = scanner.read(with_wsl=bool(board.get("wsl")), clients=board.get("clients") or frozenset())
        rows = sb.build(scan["sessions"], now=now, live=board.get("live"), decisions=board.get("decisions") or {}, tabs=scan["tabs"],
                        workspaces=board.get("workspaces"))["rows"]
    except Exception:  # noqa: BLE001 - 对话记录是别家的内部格式
        log.debug("工单页：读会话看板的表失败", exc_info=True)
        return {}
    found: dict = {}
    for row in sorted(rows, key=lambda item: (not item["live"], -float(item["seen"] or 0))):
        ticket = str(row.get("ticket") or "").upper()
        if not ticket:
            continue
        mine = found.setdefault(ticket, [])
        if len(mine) < SESSIONS_PER_TICKET:
            shown = panorama_sessions.row_dict(row)
            mine.append({name: shown[name] for name in ("key", "title", "side", "where", "host", "branch", "seen", "phase",
                                                        "phase_text", "live", "state")})
    return found


# ───────────────────────── 页面数据 ─────────────────────────

def note_link(root: str, distro: str, path: str) -> str:
    """在 VS Code 里打开 WSL 里的这份笔记（和配置全景上「在 VS Code 打开」同一种地址）。不知道发行版就给不出。"""
    if not root or not distro or not path:
        return ""
    return f"vscode://vscode-remote/wsl+{quote(distro, safe='')}{quote(root.rstrip('/') + '/' + path, safe='/')}"


def _jira_text(jira: dict | None) -> str:
    if jira is None:
        return t("tickets.jira.unavailable")
    state = str(jira.get("state") or "")
    if state == "ok":
        return ""
    if state == "bad_query":
        return t("tickets.jira.bad_query", detail=str(jira.get("detail") or ""))
    if state in _JIRA_STATES:
        return t(f"tickets.jira.{state}")
    return t("tickets.jira.http", status=state.removeprefix("http_"))


def base_data(theme: str, state: str, message: str = "") -> dict:
    return {"id": REPORT, "page": PAGE, "title": t("tickets.title"), "theme": theme, "state": state, "message": message,
            "available": state == "ok", "settings_focus": wt.CONFIG_KEY, "fetched": "", "stale": False, "recheck": 0,
            "jira": {"state": "", "text": "", "seconds": 0.0, "truncated": False}, "repo": {"state": "", "text": "", "head": ""},
            "sprint": None, "counts": dict.fromkeys(("total", *wt.BUCKETS), 0), "statuses": [], "points": None, "groups": [],
            "reports": [], "with_notes": 0, "with_sessions": 0}


def page_data(result: dict, *, settings: dict, theme: str, sessions: dict, now: float) -> dict:
    """``TicketFetcher.read`` 的结果 + 对话 → 页面要摆的字典。"""
    answer, jira = result["answer"], result["jira"]
    data = base_data(theme, "ok")
    data.update(stale=bool(result["stale"]), recheck=int(settings["refresh_seconds"]),
                jira={"state": str((jira or {}).get("state") or "unavailable"), "text": _jira_text(jira),
                      "seconds": float((jira or {}).get("seconds") or 0.0), "truncated": bool((jira or {}).get("truncated"))})
    if answer is None:
        return data
    repo = answer.get("repo") if isinstance(answer.get("repo"), dict) else {}
    repo_state = str(repo.get("state") or "")
    data["repo"] = {"state": repo_state, "head": str(repo.get("head") or ""),
                    "text": t(f"tickets.repo.{repo_state}", path=settings["repo_dir"]) if repo_state in _REPO_STATES else ""}
    try:
        data["fetched"] = f"{dt.datetime.fromtimestamp(float(answer.get('at') or now)):%H:%M:%S}"
    except (OSError, OverflowError, ValueError):
        data["fetched"] = ""
    model = wt.build(answer, settings=settings, sessions=sessions, today=dt.datetime.fromtimestamp(now).date())
    root, distro = str(repo.get("root") or ""), str(answer.get("distro") or "")
    for group in model["groups"]:
        for item in (group["head"], *group["rows"]):
            for note in item["notes"]["files"]:
                note["open"] = note_link(root, distro, str(note.get("path") or ""))
    for report in model["reports"]:
        report["open"] = note_link(root, distro, str(report.get("path") or ""))
    data.update(model)
    return data


def provider(fetcher: TicketFetcher, scanner, context: Callable[[], dict], on_gui: Callable[[Callable[[], object]], object], *,
             now: Callable[[], float] = time.time) -> Callable[[], dict]:
    """工单页的 provider。``context()`` 在界面线程上跑（经 ``on_gui``），给 ``{theme, settings, wsl, board}``：
    ``settings`` 是 ``work_tickets.normalize`` 过的这一组设置，``wsl`` 是这台机器有没有 ``wsl.exe``，``board`` 是会话看板的上下文。

    没开、没有 WSL、没填站点：不起进程、不扫对话，只回一句说明。"""
    def build() -> dict:
        ctx = on_gui(context)
        theme, settings = str(ctx.get("theme") or "dark"), ctx["settings"]
        if not ctx.get("wsl"):
            return base_data(theme, "no_wsl", t("tickets.state.no_wsl"))
        if not settings["enabled"]:
            return base_data(theme, "off", t("tickets.state.off"))
        if not settings["site"]:
            return base_data(theme, "no_site", t("tickets.state.no_site"))
        result = fetcher.read(settings)
        at = now()
        sessions = sessions_by_ticket(scanner, ctx.get("board") or {}, at) if result["answer"] is not None else {}
        return page_data(result, settings=settings, theme=theme, sessions=sessions, now=at)

    build.off_gui = True            # type: ignore[attr-defined]
    build.page = PAGE               # type: ignore[attr-defined]
    return own_window(build, ICON, lambda: t("tickets.title"))


def ticket_action(fetcher: TicketFetcher, *, after: Callable[[], object]) -> Callable[[object], dict]:
    """``POST /api/actions/work_tickets {op}``，在界面线程上跑（它自己不起进程：只动一下缓存，再叫 ``after()`` 在后台重做这一页）。

    - ``refresh``：重做这一页；缓存还新就不去问 Jira。页面按「刷新间隔」叫的、标签页回到前台时叫的都是它。回 ``refreshed``；
    - ``refetch``：丢掉缓存再取（页面上的「刷新」钮）。回 ``started``。

    不认识的动作 400。"""
    def run(body) -> dict:
        op = body.get("op") if isinstance(body, dict) else None
        if op not in OPS:
            raise ActionError(400, "bad_op")
        if op == "refetch":
            fetcher.invalidate()
        after()
        return {"op": op, "state": "started" if op == "refetch" else "refreshed"}
    return run


class TicketsEntry:
    """壳上挂的「工单」入口：右键菜单和托盘菜单的页面那一组只认 ``open_window``（``context_menus.shared.PAGE_ENTRIES``）。"""

    def __init__(self, open_page: Callable[[], object]) -> None:
        self._open_page = open_page

    def open_window(self) -> None:
        self._open_page()
