# -*- coding: utf-8 -*-
"""Gemini 桌面客户端里的对话 → 会话看板的行、会话小鱼认的更新。

Gemini 的对话存在 Google 账号里，本机没有清单，也没有 hook。这里只看客户端**显示出来的**侧栏（UI 自动化，不碰账号、不联网）：
每个对话是一个链接，地址里带着对话 ID，新动过的在上面。所以有几条是它决定的，不是没做：

- **只有先后，没有时间**。时间是肥鱼自己记的：看到它在回答、看到它从下面挪到了上面、看到上面冒出一个新的——都记成「看到的那一刻」。
  第一次读到的旧对话没有时间（``seen`` = 0），看板单列一栏。记在 ``gemini-sessions.json`` 里（对话名、先后、时间；没有正文）。
- **「正在回答」只看得到客户端此刻开着的那个对话**：输入框旁的发送按钮这时是「停止」。换到别的对话去了、``LEFT_S`` 秒还没回来，
  就当它答完了。
- **动过才生鱼**：在客户端里开始回答的才生；在手机、网页上动的只改看板上的时间。
- **看过就不等你**（用户 2026-12-21 定）：答完时、或之后，那个对话正开在前台，小鱼就回到休息中，不一直挂「等你回复」。

读一次约 40 ms，在后台线程里：Gemini 在前台、或有对话在回答时每 ``POLL_MS`` 一次，其余 ``SLOW_S`` 一次。
"""
from __future__ import annotations

import json
import logging
import os
import re
import sys
import time
from pathlib import Path
from typing import Callable, Iterable

from PySide6.QtCore import QObject, QTimer, Signal

from .antigravity_sessions import ProcessWatch
from .off_ui import OffUi

log = logging.getLogger(__name__)

AGENT = "gemini"
#: ``agent_link`` 里的开关。不叫 gemini：那个名字用户可能已经给自定义联动（Gemini CLI）用了
SWITCH = "gemini_app"
PROCESS = "gemini.exe"
STORE_FILE = "gemini-sessions.json"
#: 对话的网址；个人助理（Gem）里的对话多一段，多账号的多一段 ``u/<n>``
CHAT_URL = "https://gemini.google.com/app/"
_CHAT_RE = re.compile(r"^https://gemini\.google\.com/(?:u/\d+/)?(?:app|gem/[^/?#]+)/([0-9a-f]{8,32})(?:[/?#]|$)")
_TITLE_TAIL = re.compile(r"\s+[-–—]\s+(?:Google )?Gemini$")
#: 「停止」按钮：名字跟客户端的界面语言走，认不出时再看样式类名
_STOP_NAMES = ("stop response", "stop generating", "停止回答", "停止生成", "停止回應", "停止產生")
#: 从侧栏里没了、而排在它后面的还在，这么久才当它被删了
_FORGET_S = 86400.0
_DAY_S = 86400.0
MAX_CHATS = 400


def chat_id(url: str) -> str:
    match = _CHAT_RE.match(url or "")
    return match.group(1) if match else ""


def _stops(name: str, css: str) -> bool:
    classes = css.lower().split()
    return name.strip().lower().startswith(_STOP_NAMES) or ("send-button" in classes and "stop" in classes)


def digest(windows: Iterable[tuple[bool, list]]) -> dict:
    """``[(是不是前台窗口, 元素表)]`` → ``{"chats": [(ID, 名字)…], "open": [{id, title, generating, front}…], "front"}``。"""
    chats: dict[str, str] = {}
    opened, front = [], False
    for is_front, elements in windows:
        front = front or is_front
        generating = any(kind == "button" and _stops(name, css) for kind, name, _url, css in elements)
        for kind, name, url, _css in elements:
            found = chat_id(url)
            if not found:
                continue
            if kind == "link":
                chats.setdefault(found, " ".join(name.split())[:200])
            elif kind == "document":
                opened.append({"id": found, "title": _TITLE_TAIL.sub("", " ".join(name.split()))[:200], "generating": generating, "front": is_front})
    return {"chats": list(chats.items()), "open": opened, "front": front}


_watch = ProcessWatch({AGENT: PROCESS})


def read_client() -> dict | None:
    """客户端此刻显示着什么（``digest`` 的结果，多一项 ``pids``）；没开着是 ``None``。阻塞，后台线程里调。"""
    if sys.platform != "win32" or not _watch.running():
        return None
    import ctypes

    from . import chromium_links, claude_session_jump

    windows = [item for item in claude_session_jump.list_windows() if item.process == PROCESS]
    top = int(ctypes.windll.user32.GetForegroundWindow() or 0)
    elements = chromium_links.read_elements([item.hwnd for item in windows]) if windows else []
    if elements is None:
        elements = [[] for _ in windows]
    return {**digest((item.hwnd == top, rows) for item, rows in zip(windows, elements)), "pids": {item.pid for item in windows}}


def moved_up(before: list[str], after: list[str]) -> list[str]:
    """两次的先后之间，哪几个被提到了上面。只是有一个掉下去了（取消置顶）不算别的都上来了。"""
    rank = {item: index for index, item in enumerate(before)}
    after = [item for item in after if item in rank]
    kept = set(after)
    before = [item for item in before if item in kept]
    if before == after:
        return []
    first = next(item for item, other in zip(before, after) if item != other)
    if after.index(first) - before.index(first) > 1 and [x for x in before if x != first] == [x for x in after if x != first]:
        return []
    up, limit = [], len(rank)
    for item in reversed(after):
        if rank[item] < limit:
            limit = rank[item]
        else:
            up.append(item)
    return up[::-1]


class GeminiBook:
    """肥鱼记着的那张表：``{ID: {"title", "seen", "gone"}}``，先后就是侧栏的先后。变了才写盘。只在界面线程上用。"""

    def __init__(self, path: Path | str | None = None) -> None:
        self._path = Path(path) if path else None
        self._rows: dict[str, dict] = {row["id"]: {"title": row["title"], "seen": row["seen"], "gone": row["gone"]}
                                       for row in read_store(self._path)}

    def __len__(self) -> int:
        return len(self._rows)

    def get(self, session_id: str) -> dict:
        return dict(self._rows.get(session_id, {}))

    def merge(self, chats: list[tuple[str, str]], now: float) -> list[str]:
        """侧栏这一次的样子并进来，返回这次动过的（新冒出来的、被提到上面的）。侧栏收着、还没加载（空的）时什么都不改。"""
        if not chats:
            return []
        before, listed = list(self._rows), [item for item, _title in chats]
        old = self._rows
        last_known = max((index for index, item in enumerate(listed) if item in old), default=-1)
        # 新 ID 排在认识的上面 = 新对话；排在最后面的是侧栏往下多加载了几条旧的
        moved = [item for index, item in enumerate(listed) if item not in old and index < last_known] + moved_up(before, listed)
        last_listed = max((index for index, item in enumerate(before) if item in set(listed)), default=-1)
        fresh: dict[str, dict] = {}
        for item, title in chats:
            row = old.get(item, {"title": "", "seen": 0.0, "gone": 0.0})
            fresh[item] = {"title": title or row["title"], "seen": now if item in moved else row["seen"], "gone": 0.0}
        for index, item in enumerate(before):
            if item in fresh:
                continue
            gone = old[item]["gone"] or (now if index < last_listed else 0.0)
            if not gone or now - gone < _FORGET_S:
                fresh[item] = {**old[item], "gone": gone}
        self._replace(dict(list(fresh.items())[:MAX_CHATS]))
        return moved

    def touch(self, session_id: str, title: str, now: float) -> None:
        """看到它在回答：时间是现在。先后不动——侧栏自己会把它提上来；这里先提了，侧栏没跟上的那几秒里别的对话会被当成动过。"""
        row = {"title": title or self._rows.get(session_id, {}).get("title", ""), "seen": now, "gone": 0.0}
        self._replace({**self._rows, session_id: row} if session_id in self._rows else {session_id: row, **self._rows})

    def _replace(self, rows: dict[str, dict]) -> None:
        if list(rows.items()) == list(self._rows.items()):
            return
        self._rows = rows
        if self._path is None:
            return
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            spare = self._path.with_suffix(".tmp")
            spare.write_text(json.dumps({"chats": [{"id": item, **row} for item, row in rows.items()]}, ensure_ascii=False), encoding="utf-8")
            os.replace(spare, self._path)
        except OSError:
            log.warning("Gemini 对话表写不进去", exc_info=True)


def read_store(path: Path | None) -> list[dict]:
    """``gemini-sessions.json`` 里的行，坏的跳过。看板的扫描在后台线程里直接读它。"""
    try:
        chats = json.loads(Path(path).read_text(encoding="utf-8"))["chats"] if path else []
    except (OSError, ValueError, KeyError, TypeError):
        return []
    out = []
    for row in chats if isinstance(chats, list) else []:
        if isinstance(row, dict) and re.fullmatch(r"[0-9a-f]{8,32}", str(row.get("id") or "")):
            try:
                out.append({"id": row["id"], "title": str(row.get("title") or ""), "seen": float(row.get("seen") or 0), "gone": float(row.get("gone") or 0)})
            except (TypeError, ValueError):
                continue
    return out


class GeminiTracker:
    """一次次的 ``read_client`` 结果 → 该报给小鱼的更新。纯逻辑，时间由调用方给。"""

    #: 「停止」按钮没了这么久才算答完：回答中途（换步骤、重画）它会闪一下
    DONE_S = 3.0
    #: 在回答的那个对话被换走了，这么久没回来就当答完
    LEFT_S = 60.0
    #: 两次看之间隔得比这久，就不敢说「刚才那几秒里它答完了」
    CLOSE_S = 10.0

    def __init__(self, book: GeminiBook) -> None:
        self._book = book
        self._live: dict[str, dict] = {}                     # ID → {phase, title, viewed, at（最后一次看到在回答）}
        self._last: tuple[float, bool] | None = None         # 上一次读到时：时刻、Gemini 在不在前台
        self._running = False

    def busy(self) -> bool:
        return any(item["phase"] == "working" for item in self._live.values())

    def _tell(self, session_id: str, phase: str, *, viewed: bool = False, at: float | None = None, **extra) -> list[dict]:
        old = self._live.get(session_id, {})
        fresh = {"phase": phase, "title": self._book.get(session_id).get("title", ""), "viewed": viewed}
        self._live[session_id] = {**fresh, "at": old.get("at", 0.0) if at is None else at}
        if {name: old.get(name) for name in fresh} == fresh:
            return []
        return [{"sessionId": session_id, "entrypoint": AGENT, "phase": phase, "title": fresh["title"], "settled": "1" if viewed else "", **extra}]

    def feed(self, shot: dict | None, *, known: Iterable[str] = (), now: float, keep_days: float = 3) -> list[dict]:
        out: list[dict] = []
        if shot is None:                                     # 客户端关了：它的小鱼按「冻结」的规则留着
            out = [{"sessionId": item, "phase": "gone"} for item in self._live]
            self._live, self._last, self._running = {}, None, False
            return out
        first, self._running = not self._running, True
        moved = self._book.merge(shot["chats"], now)
        opened = {item["id"]: item for item in shot["open"]}
        looking = {item["id"] for item in shot["open"] if item["front"]}
        for item in shot["open"]:
            if item["generating"]:
                if self._live.get(item["id"], {}).get("phase") != "working":
                    self._book.touch(item["id"], item["title"], now)
                out += self._tell(item["id"], "working", at=now)
        if first:
            for session_id in known:                         # 以前生过鱼、最近动过的：客户端还开着就认领回来
                row = self._book.get(session_id)
                if row and now - row["seen"] < keep_days * _DAY_S and session_id not in self._live:
                    out += self._tell(session_id, "resting", viewed=True, adopted="1")
        elif len(moved) == 1 and moved[0] not in self._live and self._just_used(shot, now):
            # 答得太快，或者「停止」按钮没认出来：人正用着 Gemini，侧栏最上面换了一个，就是它刚答过
            out += self._tell(moved[0], "working", at=now)
        for session_id, item in list(self._live.items()):
            if item["phase"] == "working":
                here = opened.get(session_id)
                if (here is None or not here["generating"]) and now - item["at"] >= (self.DONE_S if here else self.LEFT_S):
                    self._book.touch(session_id, "", now if here else item["at"])
                    out += self._tell(session_id, "resting", viewed=session_id in looking)
            elif now - self._book.get(session_id).get("seen", 0.0) >= keep_days * _DAY_S:
                del self._live[session_id]
                out.append({"sessionId": session_id, "phase": "gone"})
            else:
                out += self._tell(session_id, "resting", viewed=item["viewed"] or session_id in looking)
        self._last = (now, shot["front"])
        return out

    def _just_used(self, shot: dict, now: float) -> bool:
        return self._last is not None and now - self._last[0] <= self.CLOSE_S and (shot["front"] or self._last[1])


def _foreground_pid() -> int:
    if sys.platform != "win32":
        return 0
    import ctypes

    user32, pid = ctypes.windll.user32, ctypes.c_ulong()
    user32.GetWindowThreadProcessId(user32.GetForegroundWindow(), ctypes.byref(pid))
    return int(pid.value)


class GeminiSessions(QObject):
    """隔一会儿看一眼 Gemini 客户端，把变化报成 ``session_update(通道, 更新)``。界面线程上建、界面线程上用。"""

    session_update = Signal(str, object)

    POLL_MS = 2000
    #: Gemini 不在前台、也没有对话在回答时隔这么久看一次
    SLOW_S = 15.0

    def __init__(self, *, enabled: Callable[[], bool], store: Path | str | None, known: Callable[[], Iterable[str]] = tuple,
                 keep_days: Callable[[], float] = lambda: 3, read: Callable[[], dict | None] = read_client,
                 foreground: Callable[[], int] = _foreground_pid, clock: Callable[[], float] = time.time,
                 spawn: Callable | None = None, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._enabled, self._known, self._keep_days, self._read = enabled, known, keep_days, read
        self._foreground, self._clock = foreground, clock
        self._tracker = GeminiTracker(GeminiBook(store))
        self._worker = OffUi(self, name="pet-gemini-read", spawn=spawn)
        self._pids: set[int] = set()
        self._read_at = float("-inf")
        self._timer = QTimer(self)
        self._timer.setInterval(self.POLL_MS)
        self._timer.timeout.connect(self.poll)

    def start(self) -> None:
        self._timer.start()

    def stop(self) -> None:
        self._timer.stop()

    def poll(self) -> None:
        if not self._enabled():
            self._feed(None)
            return
        if self._worker.busy():
            return
        now = self._clock()
        if now - self._read_at < self.SLOW_S and not self._tracker.busy() and self._foreground() not in self._pids:
            return
        self._read_at = now
        self._worker.start(self._read, self._loaded, on_error=False)

    def _loaded(self, shot) -> None:
        if shot is False or not self._enabled():             # 读坏了：什么都不知道，不当成关了
            return
        self._pids = set((shot or {}).get("pids") or ())
        self._feed(shot)

    def _feed(self, shot: dict | None) -> None:
        for update in self._tracker.feed(shot, known=self._known(), now=self._clock(), keep_days=self._keep_days()):
            log.info("Gemini 对话 session=%s phase=%s", update["sessionId"][:8], update["phase"])
            self.session_update.emit(AGENT, update)


# ---------------------------------------------------------------- 打开一个对话
def _launch() -> bool:
    exe = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Google", "Gemini", "Gemini.exe")
    if sys.platform != "win32" or not os.path.isfile(exe):
        return False
    try:
        os.startfile(exe)  # noqa: S606  （用户点了「打开」）
        return True
    except OSError:
        return False


def open_conversation(session_id: str, *, launch: Callable[[], bool] = _launch, browse: Callable[[str], bool] | None = None, **parts):
    """在 Gemini 客户端里点开这个对话；没装客户端就在浏览器里开它的网址。阻塞，后台线程里调。"""
    import webbrowser

    from . import claude_session_jump as jump
    from .chromium_links import open_chat
    from .i18n import t

    result = open_chat("Gemini", PROCESS, "/" + session_id, launch=launch, **parts)
    if not result.ok and (browse or webbrowser.open)(CHAT_URL + session_id):
        return jump.JumpResult(True, t("session_jump.ui.client_opened", client="Gemini"))
    return result


def load_detail(detail):
    """详情卡：侧栏上只有对话名，这里没有更多能补的。"""
    return detail
