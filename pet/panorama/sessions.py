# -*- coding: utf-8 -*-
"""会话看板页（``/report/sessions``）：所有 Claude Code 对话排成一张表，在页面上清点——完成、搁置到某天、继续、写一句下一步、
打开那个对话。纯逻辑在 ``pet/session_board.py``；这里是 provider、动作和它们要的两件东西（扫描的缓存、「打开」）。

和别的报告页同一条路（ADR 0018）：provider 登记进 ``PanoramaService(reports=…)``，页面向 ``/api/report/sessions`` 要数据、带编号
等更新。provider 要读对话记录、起 ``wsl.exe``，所以标了 ``off_gui``：服务在请求线程上调它，它只回一次界面线程拿上下文
（``context()``：主题、此刻活着的会话、决定、「最近的对话」里记着的工作区、WSL 联动开没开）。

页面拿到的字典（页面不认功能，只认它）：

- ``title`` / ``theme`` / ``available`` / ``scanned``（这份是几点扫的）/ ``wsl``（``ok`` / ``failed`` / ``off``）/ ``note``（对话存在哪的那句话）；
- ``counts``：每栏几条；``total``；``tabs_open``（编辑器里还开着标签页的有几个）；``park``：搁置能选的 ``[{days, label}]``；
- ``recheck``：再过多少秒页面该自己要一份新的（「在跑」的行里最早的一行到那时算没动静了）；0 = 不用；
- ``sections[]``：``{id, title, hint, rows[]}``，顺序即 ``session_board.SECTIONS``，空的不给；
- 每行：``key``（``通道:会话ID``）、``title``、``topic``、``ticket``、``side``（``wsl`` / ``win``）、``where``（来源 + 「· WSL」）、``host`` / ``host_text``（来源的图标种类和名字，不带 WSL）、``folder``、``cwd``、``branch``、
  ``prompt``（最后一句提问，截过）、``reply``（Claude 在主对话里最后说的那段，去掉 Markdown 记号、截过）、``seen``（``YYYY-MM-DD HH:MM:SS``，页面自己算多久前）、``days``、``phase`` / ``phase_text``（标着在干活却很久没动静的是 ``stalled``）、``live``、
  ``wait``（有一个 Claude 停着等人的行的名次，1 = 等得最久；0 = 不算。页面让 ``wait > 0`` 的行流动、把筛出来的里面名次最前的标成「下一个」）、
  ``state``（``done`` / ``parked`` / ``due`` / 空）、``until``（``MM-DD``）、``note``、``workspace``、``tab``、``store``（记录文件在哪）、``size``、``resume``。

动作 ``POST /api/actions/session_board {op, keys?, key?, days?, text?}``（界面线程上跑）：``done`` / ``park`` / ``keep``（多选）、
``note`` / ``jump``（单条）、``rescan``、``refresh``（页面回到前台时叫一声：它藏着的时候服务不替它重做）。

隐私：最后一句提问和 Claude 最后说的那段只在内存里、只经带令牌的接口给本机浏览器；不落盘、不进日志、没有离线快照。
"""
from __future__ import annotations

import datetime as dt
import logging
import shutil
import subprocess
import threading
import time
from typing import Callable

from .. import claude_hooks, claude_launchers, claude_session_history, claude_session_info, claude_session_jump, json_store
from .. import session_board as sb
from ..client_chats import CLIENTS
from ..gemini_sessions import SWITCH as GEMINI_SWITCH
from ..i18n import t
from .actions import ActionError
from .render import report_window_title

log = logging.getLogger(__name__)

REPORT = "sessions"
PAGE = "sessions"
#: 应用窗口的图标（``page/`` 下的 SVG；页面的 favicon 也是它）
ICON = "sessions-icon.svg"

ACTION = "session_board"
OPS = ("done", "park", "keep", "note", "fav", "jump", "rescan", "refresh")
#: 一次动作最多带这么多行（「这一栏全部标完成」）
MAX_KEYS = 500
#: 扫描的结果留多久：阶段变了、点了按钮都会重做这一页，不能每次都去翻一遍对话记录
SCAN_TTL_S = 20.0
#: 搁置到期的那一刻：到期那天早上几点
PARK_HOUR = 8


class BoardScanner:
    """对话记录的扫描，带一个短缓存。``read`` 在请求线程 / 后台线程上调（阻塞）；``row`` 给界面线程查缓存里的一行（不扫、不等锁）。

    WSL 那一侧这一次没问到（``wsl.exe`` 没回话）时沿用上一次问到的那些行：一次抖动不该让半张表消失。"""

    def __init__(self, *, local: Callable[[], list] = sb.scan_local, wsl: Callable[[], list | None] = sb.scan_wsl,
                 tabs: Callable[[], dict] = claude_session_jump.storage_sessions,
                 clients: tuple = (), clock: Callable[[], float] = time.monotonic, ttl: float = SCAN_TTL_S) -> None:
        # 别家客户端的对话：``(开关名, 通道, 扫描, 要不要 WSL)``，见 CLIENT_SCANS
        self._clients = clients
        self._local, self._wsl, self._tabs, self._clock, self._ttl = local, wsl, tabs, clock, ttl
        self._lock = threading.Lock()
        self._cached: dict | None = None
        self._at = 0.0
        self._stale = True

    def invalidate(self) -> None:
        self._stale = True

    def read(self, *, with_wsl: bool, clients: frozenset = frozenset()) -> dict:
        """``{"sessions", "tabs", "wsl"（ok / failed / off）, "asked"（这次问到了的通道）, "index"}``。"""
        with self._lock:
            cached = self._cached
            if (cached is not None and not self._stale and cached["with_wsl"] == with_wsl and cached["clients"] == clients
                    and self._clock() - self._at < self._ttl):
                return cached
            sessions, asked = [], []
            try:
                sessions.extend(self._local() or [])
                asked.append(sb.LOCAL_AGENT)
            except Exception:  # noqa: BLE001 - 对话记录是 Claude Code 的内部格式，随时可能变
                log.debug("会话看板：扫本机的对话记录失败", exc_info=True)
            state = "off"
            if with_wsl:
                try:
                    found = self._wsl()
                except Exception:  # noqa: BLE001
                    log.debug("会话看板：扫 WSL 的对话记录失败", exc_info=True)
                    found = None
                if found is None:
                    state = "failed"
                    sessions.extend(row for row in (cached or {}).get("sessions", ()) if row.get("agent") == sb.WSL_AGENT)
                else:
                    state = "ok"
                    asked.append(sb.WSL_AGENT)
                    sessions.extend(found)
            for switch, agent, scan, needs_wsl in self._clients:
                if switch not in clients or (needs_wsl and not with_wsl):
                    continue
                try:
                    found = scan()
                except Exception:  # noqa: BLE001 - 都是别家的内部格式
                    log.debug("会话看板：扫 %s 的对话失败", agent, exc_info=True)
                    found = None
                if found is None:                        # 没问到：沿用上一次的，也不动它们的决定
                    sessions.extend(row for row in (cached or {}).get("sessions", ()) if row.get("agent") == agent)
                else:
                    asked.append(agent)
                    sessions.extend(found)
            try:
                tabs = dict(self._tabs() or {})
            except Exception:  # noqa: BLE001 - VS Code 的记录读坏了只是少一列
                log.debug("会话看板：读 VS Code 的状态库失败", exc_info=True)
                tabs = {}
            # 同一个会话 ID 可能有两份记录（Claude 桌面版：worktree 目录里一份旧的、主目录里一份新的）。扫描新的在前，
            # session_board.build 取第一份；索引也取第一份——「完成」记下的最后一句提问和表上算的要是同一份，不然记号当场作废
            index: dict = {}
            for row in sessions:
                index.setdefault((row["agent"], row["session_id"]), row)
            self._cached = {"sessions": sessions, "tabs": tabs, "wsl": state, "asked": asked, "with_wsl": with_wsl, "clients": clients, "index": index}
            self._at, self._stale = self._clock(), False
            return self._cached

    def row(self, key) -> dict | None:
        cached = self._cached
        return (cached or {}).get("index", {}).get(tuple(key))


#: 除了 Claude Code 还扫谁：``(agent_link 里的开关, 通道, 扫描, 要不要 WSL)``
CLIENT_SCANS = ((sb.ANTIGRAVITY, sb.ANTIGRAVITY, sb.scan_antigravity, False),
                (sb.ANTIGRAVITY, sb.ANTIGRAVITY_WSL, sb.scan_antigravity_wsl, True))


def client_scans(gemini_store) -> tuple:
    """``CLIENT_SCANS`` 再加 Gemini：它的那张表在肥鱼的数据目录里，路径要由外面给。"""
    return (*CLIENT_SCANS, (GEMINI_SWITCH, sb.GEMINI, lambda: sb.scan_gemini(gemini_store), False))


def clients_on(agent_cfg) -> frozenset:
    """``agent_link`` 里开着哪几个别家客户端。"""
    return frozenset(switch for switch in (sb.ANTIGRAVITY, GEMINI_SWITCH) if isinstance(agent_cfg, dict) and agent_cfg.get(switch))


def window_title() -> str:
    """看板窗口的标题（页面拿到数据后设的那句）：肥鱼按它找到应用窗口、换图标。"""
    return report_window_title(t("sessions.title"))


# ───────────────────────── 上下文（界面线程） ─────────────────────────

def live_sessions(pets) -> dict:
    """会话小鱼那一层此刻认识的活会话：``{键: {"phase", "title", "since", "cwd", "entrypoint"}}``。"""
    live: dict = {}
    if pets is None:
        return live
    for info in pets.sessions():
        key = (str(info.get("agent") or ""), str(info.get("sessionId") or ""))
        if not all(key):
            continue
        described = pets.describe(key) or {}
        live[key] = {"phase": str(info.get("phase") or ""), "title": str(info.get("title") or ""),
                     "since": pets.since(key) or 0.0, "cwd": str(described.get("cwd") or ""),
                     "entrypoint": str(described.get("entrypoint") or "")}
    return live


def known_workspaces(history) -> dict:
    """「最近的对话」里记着工作区的那些：``{键: 工作区名}``。"""
    if history is None:
        return {}
    return {entry.key: str(entry.workspace.get("label") or "") for entry in history.entries() if entry.workspace}


# ───────────────────────── 页面数据 ─────────────────────────

def _size_text(size: int) -> str:
    if size >= 1024 * 1024:
        return f"{size / 1024 / 1024:.1f} MB"
    return f"{max(1, round(size / 1024))} KB" if size else ""


def row_dict(row: dict) -> dict:
    """看板的一行（``session_board.build`` 的原始值）→ 页面要摆的字典。"""
    agent, sid = row["agent"], row["session_id"]
    detail = claude_session_info.SessionDetail(agent=agent, session_id=sid, entrypoint=row["entrypoint"])
    where, entry = detail.entry_text, row["entrypoint"]
    host_text = t(claude_session_info.ENTRY_TEXT[entry]) if entry in claude_session_info.ENTRY_TEXT else entry   # 不带「· WSL」：页面另配图标
    state, phase = row["state"], row["phase"]
    if state == sb.STATE_DUE:
        phase_text = t("sessions.state.due")
    elif state in (sb.STATE_DONE, sb.STATE_PARKED):
        phase_text = t(f"sessions.state.{state}")
    elif row["stalled"]:
        phase, phase_text = "stalled", t("sessions.state.stalled")     # 页面按 ph-<phase> 上色：这一种要和真在干活的分开
    elif phase in claude_hooks.PHASE_TEXT:
        phase_text = claude_hooks.PHASE_TEXT[phase]
    else:
        phase_text = t("sessions.state.closed")
    return {
        "key": sb.key_text((agent, sid)), "title": row["title"] or row["folder"] or sid[:8], "topic": row["topic"], "ticket": row["ticket"],
        "speaker": "Antigravity" if agent in (sb.ANTIGRAVITY, sb.ANTIGRAVITY_WSL) else "Gemini" if agent == sb.GEMINI else "",       # 空 = Claude
        "side": "wsl" if agent in sb.WSL_AGENTS else "win", "where": where, "host": detail.host, "host_text": host_text, "folder": row["folder"], "cwd": row["cwd"],
        "branch": row["git_branch"], "prompt": row["last_prompt"], "reply": row["last_reply"],
        "seen": f"{dt.datetime.fromtimestamp(row['seen']):%Y-%m-%d %H:%M:%S}" if row["seen"] else "", "days": int(row["age_days"]),
        "phase": phase, "phase_text": phase_text, "live": row["live"], "wait": row["wait"], "state": state,
        "until": f"{dt.datetime.fromtimestamp(row['until']):%m-%d}" if row["until"] else "", "note": row["note"],
        "fav": bool(row.get("fav")),
        "workspace": row["workspace"], "tab": "open" if row["tab_open"] else "", "store": row["path"] or row["url"], "size": _size_text(row["size"]),
        "resume": detail.resume_command,
    }


def page_data(rows: list[dict], *, theme: str, scan: dict, now: float, icons: dict | None = None) -> dict:
    sections = []
    for name in sb.SECTIONS:
        mine = [row_dict(row) for row in rows if row["section"] == name]
        if mine:
            sections.append({"id": name, "title": t(f"sessions.section.{name}"), "hint": t(f"sessions.hint.{name}"), "rows": mine})
    return {
        "id": REPORT, "page": PAGE, "title": t("sessions.title"), "theme": theme, "available": True,
        "scanned": f"{dt.datetime.fromtimestamp(now):%H:%M:%S}", "wsl": scan.get("wsl", "off"), "note": t("sessions.note"),
        "counts": {section["id"]: len(section["rows"]) for section in sections}, "total": len(rows),
        "tabs_open": sum(1 for row in rows if row["tab_open"]), "recheck": sb.next_quiet_check(rows, now=now),
        "park": [{"days": days, "label": t(f"sessions.park.d{days}")} for days in sb.PARK_CHOICES], "sections": sections,
        "icons": {kind: uri for kind, uri in (icons or {}).items() if uri},        # 程序自己的图标；没有的页面画自己的记号
    }


def provider(scanner: BoardScanner, context: Callable[[], dict], on_gui: Callable[[Callable[[], object]], object], *,
             settle: Callable[[list, list, list], object] | None = None,
             now: Callable[[], float] = time.time) -> Callable[[], dict]:
    """会话看板的 provider。``context()`` 在界面线程上跑（经 ``on_gui``），给 ``{theme, live, decisions, workspaces, wsl, clients, icons}``。

    ``settle(reopened, keep, asked)`` 也回界面线程：把作废了的决定清掉、把扫不到了的对话的决定忘掉（只动这次问到了的通道）。
    只在真有东西要改时才回去。"""
    def build() -> dict:
        ctx = on_gui(context)
        scan = scanner.read(with_wsl=bool(ctx.get("wsl")), clients=ctx.get("clients") or frozenset())
        at = now()
        decisions = ctx.get("decisions") or {}
        out = sb.build(scan["sessions"], now=at, live=ctx.get("live"), decisions=decisions, tabs=scan["tabs"],
                       workspaces=ctx.get("workspaces"))
        if settle is not None and decisions:
            keep = [(row["agent"], row["session_id"]) for row in out["rows"]]
            kept = set(keep)
            orphaned = any(key[0] in scan["asked"] and key not in kept for key in decisions)
            if out["reopened"] or orphaned:
                on_gui(lambda: settle(out["reopened"], keep, scan["asked"]))
        return page_data(out["rows"], theme=str(ctx.get("theme") or "dark"), scan=scan, now=at, icons=ctx.get("icons"))

    build.off_gui = True            # type: ignore[attr-defined]
    build.page = PAGE               # type: ignore[attr-defined]
    build.window = "app"            # type: ignore[attr-defined]   # 长时间挂着当看板：独立的应用窗口，不要标签栏、地址栏
    # 应用窗口的图标：浏览器给的是 16 px 放大的、糊的，肥鱼按窗口标题找到它、换上这张现画的（window_icon.py）
    build.icon = ICON               # type: ignore[attr-defined]
    build.window_title = window_title   # type: ignore[attr-defined]
    return build


def settle_decisions(decisions_of: Callable[[], sb.BoardDecisions | None]) -> Callable[[list, list, list], None]:
    """``provider`` 的 ``settle``：在界面线程上改决定（它只许那条线程碰）。"""
    def run(reopened, keep, asked) -> None:
        decisions = decisions_of()
        if decisions is None:
            return
        try:
            decisions.clear(reopened)
            decisions.prune(keep, asked)
        except json_store.StoreUnreadable:
            pass                                     # 记号那份文件读不了：这一轮不清；用户点按钮时页面会说（``board_action``）
    return run


# ───────────────────────── 动作 ─────────────────────────

def park_until(now: float, days: int) -> float:
    """搁置 ``days`` 天：到期在那一天早上 ``PARK_HOUR`` 点（「明天」是明天早上，不是整整 24 小时后）。"""
    day = dt.datetime.fromtimestamp(now).replace(hour=PARK_HOUR, minute=0, second=0, microsecond=0) + dt.timedelta(days=days)
    return day.timestamp()


def _popen(argv: list[str]) -> bool:
    try:
        subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,  # noqa: S603
                         stderr=subprocess.DEVNULL, close_fds=True)
        return True
    except OSError:
        log.warning("会话看板：启动 %s 失败", argv[:1], exc_info=True)
        return False


def _spawn(work: Callable[[], None]) -> None:
    threading.Thread(target=work, daemon=True, name="pet-session-board-open").start()


def _agy_argv(session_id: str, distro: str) -> list[str] | None:
    exe, terminal = claude_hooks.wsl_exe(), shutil.which("wt")
    if not exe or not terminal:
        return None
    return [terminal, exe, *(["-d", distro] if distro else []), "--", "bash", "-lic", claude_launchers.wt_script(f"agy --resume {session_id}; exec bash")]


def opener(pets_of: Callable[[], object | None], actions_of: Callable[[], object | None], *,
           find_workspace: Callable = claude_session_jump.workspace_from_storage,
           resume_vscode: Callable = claude_session_jump.resume_in_vscode,
           raise_desktop: Callable = claude_session_jump.raise_desktop,
           terminal_argv: Callable = claude_session_history.terminal_resume_argv,
           open_client: Callable = lambda agent, session_id: CLIENTS[agent].open(session_id),
           popen: Callable[[list], bool] = _popen, spawn: Callable = _spawn) -> Callable[[tuple, dict | None], str]:
    """「打开」：会话小鱼认识的会话（活着的、冻结的）走它自己的跳转——调对窗口、切到那个对话、「等你回复」落回休息；
    更早的对话按扫描到的那一行重开：VS Code 里开的先从状态库找回当时的工作区再发插件链接，桌面版开的把桌面版调出来
    （不落到终端），其余在那个目录开终端 ``claude --resume``。回 ``started`` / ``missing``（不知道它在哪个目录）。
    慢的那几步（读 VS Code 的记录、等窗口）在后台线程里，结果只记日志。"""
    def run(key, row) -> str:
        pets, actions = pets_of(), actions_of()
        if pets is not None and actions is not None and pets.describe(key) is not None:
            return "started" if actions.jump_key(key) else "missing"
        if key[0] in CLIENTS:
            spawn(lambda: open_client(*key))
            return "started"
        if key[0] == sb.ANTIGRAVITY_WSL:                 # WSL 里的命令行对话：开个终端接着聊，不挑目录
            argv = _agy_argv(key[1], str((row or {}).get("distro") or ""))
            return "started" if argv and popen(argv) else "missing"
        if not row or not row.get("cwd"):
            return "missing"
        entrypoint = str(row.get("entrypoint") or "")
        if entrypoint == claude_session_info.ENTRY_DESKTOP:
            spawn(lambda: raise_desktop())
            return "started"
        if entrypoint == claude_session_info.ENTRY_VSCODE:
            detail = claude_session_info.SessionDetail(agent=key[0], session_id=key[1], title=str(row.get("title") or ""),
                                                       cwd=row["cwd"], entrypoint=entrypoint, distro=str(row.get("distro") or ""))

            def work() -> None:
                try:
                    found = find_workspace(detail.session_id, wsl=detail.is_wsl, distro=detail.distro)
                    if found:
                        detail.extra["workspace"] = found
                    result = resume_vscode(detail)
                    log.info("会话看板：在 VS Code 里重开 session=%s ok=%s", key[1][:8], getattr(result, "ok", None))
                except Exception:  # noqa: BLE001 - 后台线程：记下来，不带倒别的
                    log.exception("会话看板：在 VS Code 里重开会话失败")

            spawn(work)
            return "started"
        entry = claude_session_history.HistoryEntry(agent=key[0], session_id=key[1], cwd=row["cwd"], entrypoint=entrypoint,
                                                    distro=str(row.get("distro") or ""))
        argv = terminal_argv(entry)
        return "started" if argv and popen(argv) else "missing"
    return run


def board_action(decisions_of: Callable[[], sb.BoardDecisions | None], scanner: BoardScanner, *,
                 jump: Callable[[tuple, dict | None], str], dismiss: Callable[[tuple], object] | None = None,
                 after: Callable[[], object] | None = None, now: Callable[[], float] = time.time) -> Callable[[object], dict]:
    """``POST /api/actions/session_board``，在界面线程上跑。请求体 ``{op, keys?, key?, days?, text?}``。

    - ``done`` / ``park``（``days`` 只认 ``session_board.PARK_CHOICES``）/ ``keep``：对 ``keys`` 里每一行。完成 / 搁置时记下那个对话
      此刻最后一句提问的摘要（之后它换了 = 对话又被用了，决定作废），并让它的小鱼离场（``dismiss``）。回 ``{state: done, n}``；
    - ``note``：给 ``key`` 那一行写一句下一步（空 = 删掉）。回 ``saved``；
    - ``fav``：收藏 / 取消收藏 ``key`` 那一行（``on`` 必须是真假值）。回 ``saved``。不赶走它的小鱼、不记提问摘要：收藏不是决定；
    - ``jump``：打开 ``key`` 那个对话。回 ``started`` / ``missing``；
    - ``rescan``：重新扫对话记录、重做这一页。回 ``started``；``refresh``：只重做这一页（扫描的缓存还新就不重扫）。回 ``refreshed``。

    记号那份文件读不了（``json_store.StoreUnreadable``）：什么都不改，回 ``unreadable``，页面说出来。

    改完叫 ``after()``（应用在后台线程里重做这一页，开着的页面立刻拿到）。不认识的动作 / 行键 400，没接决定 503。"""
    def run(body) -> dict:
        try:
            return change(body)
        except json_store.StoreUnreadable:           # 原因（哪个文件、怎么办）``BoardDecisions.load`` 记进日志了
            return {"op": body["op"], "state": "unreadable"}

    def change(body) -> dict:
        body = body if isinstance(body, dict) else {}
        op = body.get("op")
        if op not in OPS:
            raise ActionError(400, "bad_op")
        decisions = decisions_of()
        if decisions is None:
            raise ActionError(503, "unavailable")
        raw = body.get("keys") if isinstance(body.get("keys"), list) else [body.get("key")]
        if len(raw) > MAX_KEYS:
            raise ActionError(400, "too_many")
        keys = [sb.parse_key(item) for item in raw if item is not None]
        if any(key is None for key in keys):
            raise ActionError(400, "bad_key")
        out = {"op": op}
        if op in ("rescan", "refresh"):
            if op == "rescan":
                scanner.invalidate()
            out["state"] = "started" if op == "rescan" else "refreshed"
        elif op in ("note", "fav", "jump"):
            if len(keys) != 1:
                raise ActionError(400, "bad_key")
            if op == "fav":
                if not isinstance(body.get("on"), bool):
                    raise ActionError(400, "bad_on")
                decisions.set_fav(keys[0], body["on"])
                out["state"] = "saved"
            elif op == "note":
                text = body.get("text") if isinstance(body.get("text"), str) else ""
                decisions.set_note(keys[0], text)
                out["state"] = "saved"
            else:
                out["state"] = jump(keys[0], scanner.row(keys[0]))
                return out                               # 只是去看一眼：页面上没有东西变
        else:
            if not keys:
                raise ActionError(400, "bad_key")
            if op == "keep":
                changed = decisions.clear(keys)
            else:
                until = 0.0
                if op == "park":
                    days = body.get("days")
                    if isinstance(days, bool) or days not in sb.PARK_CHOICES:
                        raise ActionError(400, "bad_days")
                    until = park_until(now(), days)
                state, changed = (sb.STATE_DONE if op == "done" else sb.STATE_PARKED), 0
                for key in keys:
                    sig = sb.digest((scanner.row(key) or {}).get("last_prompt", ""))
                    changed += bool(decisions.mark(key, state, until=until, sig=sig))
                    if dismiss is not None:
                        dismiss(key)
            out.update(state="done", n=changed)
        if after is not None:
            after()
        return out
    return run


class BoardEntry:
    """壳上挂的「会话看板」入口：右键菜单和托盘菜单的页面那一组只认 ``open_window``（``context_menus.shared.PAGE_ENTRIES``）。"""

    def __init__(self, open_page: Callable[[], object]) -> None:
        self._open_page = open_page

    def open_window(self) -> None:
        self._open_page()
