# -*- coding: utf-8 -*-
"""多 Agent 状态感知与动作联动监视器模块（Claude Code / Cursor / OpenCode / 自定义 Agent）。

设计原则（手册 §8）：
1. 绝不使用 mtime 盲轮询；
2. 统一事件协议：<config.dir>/agent-events/<agent>.jsonl，采用有界 Byte-Offset Tail 毫秒级增量读取；
3. 状态词汇统一：idle / thinking / working / attention / sleeping / error；
4. 状态 -> 肥鱼动作映射：
   - thinking -> 写代码 (或 深度思考碎碎念)
   - working -> 原地敲击桌面互动
   - attention -> 气泡提示 ("需要你看一眼～")
   - error -> 气泡提示 ("好像遇到报错了…")
   - sleeping -> 待机
   - idle -> 待机
5. 低功耗：功能默认全关，每个 Agent 独立开关；隐藏时全线 pause()，显示时 resume()；
6. 写入外部配置/hooks 前必须弹窗征得用户明确同意。
"""

from __future__ import annotations

import json
import logging
import os
import sys
import threading
import time
import weakref
from dataclasses import dataclass
from pathlib import Path
from stat import S_ISREG
from typing import Any, Callable

from PySide6.QtCore import QCoreApplication, QObject, QTimer, Signal
from PySide6.QtWidgets import QMessageBox

from . import claude_hooks
from . import i18n
from .click_sound import play_sound, resolve_builtin_sound

from .persona_phrases import PhrasePicker
from .persona_template import CONDITIONAL_PARAMETERS, LEGACY_HIDDEN_PARAMETERS
from .speech_bubble_text import truncate_bubble_text

log = logging.getLogger("big-fat-fish")

_LIVE_AGENT_LINK_MANAGERS: weakref.WeakSet = weakref.WeakSet()
_LIVE_AGENT_MONITORS: weakref.WeakSet = weakref.WeakSet()

# 标准统一状态词汇
VALID_STATES = {"idle", "thinking", "working", "attention", "sleeping", "error"}

# 通用事件名到统一状态的默认映射
DEFAULT_EVENT_STATE_MAP = {
    # 常用生命周期
    "SessionStart": "idle",
    "SessionEnd": "idle",
    "UserPromptSubmit": "thinking",
    "thinking": "thinking",
    # 工具与执行
    "PreToolUse": "working",
    "PostToolUse": "working",
    "PostToolUseFailure": "error",
    "Stop": "attention",
    "StopFailure": "error",
    "SubagentStop": "attention",
    "error": "error",
    "idle": "idle",
}


def normalize_event_state(event_name: str, explicit_state: str = "") -> str:
    """根据事件名或显式 state 字段规范化为标准状态词汇。

    返回空串表示「不认识的事件，忽略」——绝不把未知事件默认当成 working
    （Cursor 等的 transcript 行类型繁杂，默认 working 会导致过度触发）。
    """
    if explicit_state and explicit_state in VALID_STATES:
        return explicit_state
    return DEFAULT_EVENT_STATE_MAP.get(event_name, "")


def cursor_line_state(data: dict) -> str:
    """Cursor agent-transcripts 真实格式（{role, message:{content:[...]}}）→ 状态。

    - role=user：用户刚发话 → thinking
    - role=assistant 且 content 含 tool_use → working
    - role=assistant 纯文本（回合结束）→ idle
    其他一律忽略（""）。显式 state/event 字段（统一协议通道）优先。
    """
    explicit = str(data.get("state", "") or "")
    if explicit:
        return normalize_event_state("", explicit)
    role = str(data.get("role", "") or "").lower()
    if role == "user":
        return "thinking"
    if role == "assistant":
        content = data.get("message", {})
        if isinstance(content, dict):
            content = content.get("content")
        if isinstance(content, list):
            for c in content:
                if isinstance(c, dict) and c.get("type") == "tool_use":
                    return "working"
        return "idle"
    # 兼容 type/event 事件名字段（统一协议通道或 Claude 风格事件名）
    return normalize_event_state(str(data.get("type") or data.get("event") or ""))


def cursor_line_tool(data: dict) -> str:
    """从 Cursor transcript 行提取 tool_use 的工具名（content 块里的 name）。取不到返回 ""。"""
    if not isinstance(data, dict):
        return ""
    if str(data.get("role", "") or "").lower() != "assistant":
        return ""
    content = data.get("message", {})
    if isinstance(content, dict):
        content = content.get("content")
    if isinstance(content, list):
        for c in content:
            if isinstance(c, dict) and c.get("type") == "tool_use":
                return str(c.get("name", "") or "").strip()
    return ""


def opencode_event_state(event_type: str, data_raw: str) -> str:
    """OpenCode 本地 SQLite event 表（type, data JSON）→ 状态。

    - message.updated 且 role=user → thinking
    - part type=step-start → working；reasoning → thinking；step-finish → idle
      （reason="tool-calls" 表示模型停笔等工具结果，回合未完，忽略）
    - session.created → idle
    其余忽略。data 解析失败返回 ""。"""
    try:
        data = json.loads(data_raw) if isinstance(data_raw, str) else {}
    except (ValueError, TypeError):
        return ""
    if not isinstance(data, dict):
        return ""
    if event_type.startswith("message.updated"):
        role = str((data.get("info") or {}).get("role", ""))
        return "thinking" if role == "user" else ""
    if event_type.startswith("message.part.updated"):
        part = data.get("part") or {}
        pt = str(part.get("type", ""))
        if pt == "step-finish" and str(part.get("reason") or "") == "tool-calls":
            return ""
        return {"step-start": "working", "reasoning": "thinking", "step-finish": "idle"}.get(pt, "")
    if event_type.startswith("session.created"):
        return "idle"
    return ""


def opencode_event_tool(event_type: str, data_raw: str) -> str:
    """从 OpenCode 事件提取工具名（message.part.updated 且 part.type=="tool" 时
    part.tool 即工具名，如 read/bash/edit）。取不到返回 ""。"""
    if not event_type.startswith("message.part.updated"):
        return ""
    try:
        data = json.loads(data_raw) if isinstance(data_raw, str) else {}
    except (ValueError, TypeError):
        return ""
    if not isinstance(data, dict):
        return ""
    part = data.get("part") or {}
    if str(part.get("type", "")) != "tool":
        return ""
    return str(part.get("tool", "") or "").strip()




class ByteOffsetTailer:
    """有界 Byte-Offset 文件增量行读取器。

    特性：
    - 记录上次读取的 byte offset；
    - 启动时若 offset 为 0 且文件已有内容，执行 backfill 防护（移动到末尾），防止重放历史事件；
    - 文件截断/轮转（当前大小 < offset）时安全重置到头部；
    - 单次读取最大字节数有界（如 64KB），防止大文件卡顿；
    - 零外部依赖，毫秒级读取。
    """

    def __init__(self, file_path: Path | str, max_chunk_bytes: int = 65536) -> None:
        self.file_path = Path(file_path)
        self.offset: int = 0
        self.max_chunk_bytes = max_chunk_bytes
        self._initial_backfill_done = False
        self._partial: bytes = b""  # 跨读取边界的未完成行缓冲（防止半行被丢弃）
        self._discard_until_newline = False  # 超长行丢弃模式：跳到下一个换行再恢复
        self._file_id: tuple[int, ...] | None = None  # 文件身份（Win: ino+ctime_ns / POSIX: dev+ino），识别同路径轮转新文件

    def reset(self) -> None:
        self.offset = 0
        self._initial_backfill_done = False
        self._partial = b""
        self._discard_until_newline = False
        self._file_id = None

    def read_new_lines(self) -> list[str]:
        """读取文件自上次 offset 以来的全部完整新增行。

        半行处理：若读取末尾不是换行符（行被 chunk 截断或写入方尚未写完），
        未完成部分存入 _partial，下次读取时拼回——绝不把半行当整行解析。

        F-PERF P3：``is_file()`` 与紧随的 ``stat()`` 合并成一次 ``stat()``
        （``is_file`` 本身就是一次 stat + S_ISREG 判定）。这条轮询每拍对每个
        tail 文件各做两次系统调用，实机 py-spy 在 GUI 侧抓到 15.6% 时间耗在
        stat 上（本机 stat 病态昂贵）。语义不变：读不到 / 不是普通文件 → 按
        「文件不存在」返回空，绝不抛。
        """
        try:
            st = self.file_path.stat()
            if not S_ISREG(st.st_mode):
                return []
            size = st.st_size
            # 文件身份识别（应对写者 rename 轮转出同路径新文件）：
            # Windows 用 (ino, ctime_ns)——ctime 是创建时间，追加不变、轮转变化；
            # POSIX 的 ctime 是 inode 变更时间（每次追加都变），只能用 (dev, ino)。
            if os.name == "nt":
                file_id = (st.st_ino, st.st_ctime_ns)
            else:
                file_id = (st.st_dev, st.st_ino)
        except (OSError, AttributeError):
            return []

        # 启动时的首次初始化：若未指定 offset 则跳至当前末尾（backfill 防护）
        if not self._initial_backfill_done:
            self._initial_backfill_done = True
            self.offset = size
            self._file_id = file_id
            self._partial = b""
            return []

        # 文件被截断，或被轮换成同路径的新文件（写者 rename 后新文件可能
        # 在下次轮询前就长到不小于旧 offset，只看 size 会永久跳过新文件前部）
        if size < self.offset or (self._file_id is not None and file_id != self._file_id):
            self.offset = 0
            self._partial = b""
            self._discard_until_newline = False  # 旧文件的超长行丢弃状态不得泄漏进新文件
        self._file_id = file_id

        if size == self.offset:
            return []

        bytes_to_read = min(size - self.offset, self.max_chunk_bytes)
        try:
            with open(self.file_path, "rb") as f:
                f.seek(self.offset)
                chunk = f.read(bytes_to_read)
                self.offset = f.tell()
        except OSError as exc:
            log.warning("读取 tail 文件失败 %s: %s", self.file_path, exc)
            return []

        chunk = self._partial + chunk

        # 超长行丢弃模式：上个 chunk 已确认某行超过上限，跳到下一个换行再恢复
        if self._discard_until_newline:
            idx = chunk.find(b"\n")
            if idx == -1:
                return []
            chunk = chunk[idx + 1:]
            self._discard_until_newline = False

        if chunk and not chunk.endswith(b"\n"):
            # 末尾是不完整的半行：留到下次拼接
            idx = chunk.rfind(b"\n")
            if idx == -1:
                self._partial = chunk
                chunk = b""
            else:
                self._partial = chunk[idx + 1:]
                chunk = chunk[: idx + 1]
            # 防呆：单行超过上限时进入丢弃模式（跳过该超长行剩余部分，
            # 避免把它的"后半截"误当成一条新事件解析）
            if len(self._partial) > self.max_chunk_bytes:
                log.warning("tail 行超过 %d 字节上限，丢弃该超长行: %s", self.max_chunk_bytes, self.file_path)
                self._partial = b""
                self._discard_until_newline = True
        else:
            self._partial = b""

        # utf-8-sig：兼容 PowerShell Add-Content -Encoding UTF8 在文件首行写入的 BOM
        text = chunk.decode("utf-8-sig", errors="replace")
        lines = text.splitlines()
        return [line.strip() for line in lines if line.strip()]


@dataclass(frozen=True)
class AgentEvent:
    """监视器向管理器传递的状态/工具事件及其启动代次。"""

    agent: str
    kind: str
    gen: int = 0
    state: str = ""
    tool: str = ""


class BaseAgentMonitor(QObject):
    """Agent 监视器抽象基类。"""

    state_changed = Signal(str, str)  # (agent_key, state)
    activity = Signal(str, str)       # (agent_key, 工具名) —— 过程汇报用，仅事件带工具名时发
    # Worker 事件载荷：保留上面的旧信号作为测试/外部兼容 API，管理器使用
    # 带代次的事件信号做接收端校验。
    state_event = Signal(object)
    activity_event = Signal(object)
    approval_requested = Signal(str, object)  # (agent_key, payload) —— 审批请求（纯提示气泡）
    approval_resolved = Signal(str, object)   # (agent_key, payload) —— 审批已结束，气泡应消失
    question_requested = Signal(str, object)  # (agent_key, payload) —— ask_user_question 阻塞交互
    question_resolved = Signal(str, object)   # (agent_key, payload) —— 问题已解决，气泡应消失
    # 多会话 Agent 的一个会话收工、但同 Agent 还有别的会话在忙：(agent_key, payload)。
    # 只该弹一条提示——Agent 级状态仍是忙，不进状态机（见 ClaudeSessionTracker）。
    session_done = Signal(str, object)
    # 逐会话呈现更新：(agent_key, {"sessionId", "phase", "title", "project"})。
    # 给「每个会话一只小鱼」用；与 Agent 级状态机无关（见 ClaudeSessionTracker）。
    session_update = Signal(str, object)
    # 原始记录转发（供台词模板取字段）：(agent_key, record)
    raw_record = Signal(str, object)
    # Unified protocol output; legacy signals below remain the compatibility API.
    # 硬失败（execution/failed）：Agent 已决定本轮不再继续，不经行为分析直接提醒
    execution_failed = Signal(str, object)   # (agent_key, payload)

    def __init__(self, agent_key: str, config_dir: Path, parent=None) -> None:
        super().__init__(parent)
        _LIVE_AGENT_MONITORS.add(self)
        self.agent_key = agent_key
        self.config_dir = Path(config_dir)
        self.events_dir = self.config_dir / "agent-events"
        self.events_file = self.events_dir / f"{agent_key}.jsonl"
        self._running = False
        self._paused = False
        self._tailer = ByteOffsetTailer(self.events_file)
        self._worker: threading.Thread | None = None
        self._worker_stop = threading.Event()
        self._gen = 0
        self._emit_gen = 0
        self._mkdir_on_start = True
        self._outbox: list[tuple] = []
        self._outbox_lock = threading.Lock()
        self._OUTBOX_CAP = 500
        # QObject 的 destroyed 槽在 PySide6 下不可靠地调用 bound method；
        # 连接无 receiver 的 callable，避免窗口销毁后遗留 daemon worker。
        self._destroyed_conn = self.destroyed.connect(
            lambda *_: BaseAgentMonitor._destroyed_guard(self)
        )
        self._destroy_guard_ran = False
        self._destroy_guard_lock = threading.Lock()

    def is_running(self) -> bool:
        return self._running and not self._paused

    def start(self) -> bool:
        if self._worker is not None and self._worker.is_alive():
            log.warning("Agent 监视器 [%s] 旧 worker 未退出，拒绝重启", self.agent_key)
            return False
        if self._destroyed_conn is None:
            self._destroyed_conn = self.destroyed.connect(
                lambda *_: BaseAgentMonitor._destroyed_guard(self)
            )
        with self._destroy_guard_lock:
            self._destroy_guard_ran = False
        self._worker_stop.set()
        self._worker_stop = threading.Event()
        self._gen += 1
        self._emit_gen = self._gen
        self._running = True
        self._paused = False
        if self._mkdir_on_start:
            self.events_dir.mkdir(parents=True, exist_ok=True)
        self._tailer.reset()
        gen = self._gen
        self._worker = threading.Thread(
            target=self._work_loop, args=(gen,), daemon=True,
            name=f"agent-monitor-{self.agent_key}",
        )
        self._worker.start()
        log.info("Agent 监视器 [%s] 已启动", self.agent_key)
        return True

    def begin_stop(self) -> None:
        """作废当前代次并发出停止信号，不阻塞 GUI。"""
        self._emit_gen = -1
        self._running = False
        self._paused = False
        with self._outbox_lock:
            self._outbox.clear()
        self._worker_stop.set()

    def finish_stop(self, deadline: float | None = None) -> None:
        worker = self._worker
        if worker is not None and worker.is_alive():
            remaining = self._STOP_JOIN_TIMEOUT_S if deadline is None else max(
                0.0, deadline - time.monotonic()
            )
            worker.join(timeout=remaining)
            if worker.is_alive():
                log.warning("Agent 监视器 [%s] worker 退出超时", self.agent_key)
        conn = getattr(self, "_destroyed_conn", None)
        if conn is not None:
            try:
                self.destroyed.disconnect(conn)
            except RuntimeError:
                pass
            self._destroyed_conn = None

    def stop(self) -> None:
        self.begin_stop()
        self.finish_stop()
        log.info("Agent 监视器 [%s] 已停止", self.agent_key)

    @classmethod
    def _shutdown_live_for_tests(cls) -> None:
        """收口测试直接创建且未显式停止的 monitor worker。"""
        for monitor in tuple(_LIVE_AGENT_MONITORS):
            try:
                monitor.stop()
            except Exception:
                log.debug("测试收口 Agent monitor 失败", exc_info=True)

    def pause(self) -> None:
        if self._running:
            self._paused = True

    def resume(self) -> None:
        if self._running and self._paused:
            self._paused = False
            with self._outbox_lock:
                pending = list(self._outbox)
                self._outbox.clear()
            for signal, args in pending:
                signal.emit(*args)

    @staticmethod
    def _destroyed_guard(mon: "BaseAgentMonitor") -> None:
        with mon._destroy_guard_lock:
            if mon._destroy_guard_ran:
                return
            mon._destroy_guard_ran = True
        try:
            # 本函数只从 destroyed 信号回调进入（见 __init__/start 的连接），此时
            # C++ 对象正处于析构中途，再对本信号 disconnect 会触发 PySide6 的
            # "Failed to disconnect" 告警，并在解释器退出时的 GC 场景下诱发原生
            # 访问违规（Windows 0xC0000005）。连接由 Qt 在对象析构时自动清理；
            # 这里只需作废引用以断开 Python 引用环（lambda 捕获 self）。
            if getattr(mon, "_destroyed_conn", None) is not None:
                mon._destroyed_conn = None
            mon._worker_stop.set()
            mon._emit_gen = -1
            mon._running = False
            mon._paused = False
            worker = mon._worker
            if worker is not None and worker.is_alive():
                threading.Thread(
                    target=BaseAgentMonitor._reap_worker,
                    args=(worker, mon._STOP_JOIN_TIMEOUT_S, mon.agent_key),
                    daemon=True, name=f"agent-monitor-reap-{mon.agent_key}",
                ).start()
        except Exception:
            log.debug("Agent 监视器 [%s] 销毁兜底异常", mon.agent_key, exc_info=True)

    @staticmethod
    def _reap_worker(worker: threading.Thread, timeout: float, agent_key: str) -> None:
        worker.join(timeout=timeout)
        if worker.is_alive():
            log.warning("Agent 监视器 [%s] 销毁兜底 worker 退出超时", agent_key)

    def _emit_state(self, state: str, gen: int) -> None:
        event = AgentEvent(self.agent_key, "state", gen=gen, state=state)
        self._emit_pair(
            self.state_changed, (self.agent_key, state),
            self.state_event, (event,), state=state,
        )

    def _emit_tool(self, tool: str, gen: int) -> None:
        event = AgentEvent(self.agent_key, "tool", gen=gen, tool=tool)
        self._emit_pair(
            self.activity, (self.agent_key, tool),
            self.activity_event, (event,), state=None,
        )

    def _emit_pair(self, legacy_signal, legacy_args: tuple,
                   event_signal, event_args: tuple, *, state: str | None) -> None:
        """Emit legacy + generation-aware signals as one pause-buffered unit."""
        if not (self._paused and self._running):
            legacy_signal.emit(*legacy_args)
            event_signal.emit(*event_args)
            return
        with self._outbox_lock:
            if state is not None:
                for signal, args in reversed(self._outbox):
                    if signal is self.state_event and args[0].state == state:
                        return
            while len(self._outbox) + 2 > self._OUTBOX_CAP:
                for i, (signal, _) in enumerate(self._outbox):
                    if signal in (self.activity, self.activity_event):
                        del self._outbox[i]
                        break
                else:
                    if state is None:
                        return
                    break
            self._outbox.extend(((legacy_signal, legacy_args), (event_signal, event_args)))

    def _emit(self, signal, args: tuple) -> None:
        if self._paused and self._running:
            with self._outbox_lock:
                if len(self._outbox) >= self._OUTBOX_CAP:
                    for i, (sig, _) in enumerate(self._outbox):
                        if sig in (self.activity, self.activity_event):
                            del self._outbox[i]
                            break
                    else:
                        if signal in (self.activity, self.activity_event):
                            return
                self._outbox.append((signal, args))
            return
        signal.emit(*args)

    _POLL_INTERVAL_S = 1.5
    _STOP_JOIN_TIMEOUT_S = 2.0

    def _work_loop(self, gen: int) -> None:
        # 首轮等待一个周期，避免测试直调 _poll 与 worker 争抢 tailer。
        self._worker_started()
        while not self._worker_stop.wait(self._POLL_INTERVAL_S):
            if self._paused:
                continue
            try:
                self._poll(gen=gen)
            except Exception:
                log.debug("Agent 监视器 [%s] 轮询异常", self.agent_key, exc_info=True)

    def _worker_started(self) -> None:
        """供具体监视器在 worker 线程初始化其独占状态。"""

    def _poll(self, gen: int | None = None) -> None:
        emit_gen = self._emit_gen if gen is None else gen
        lines = self._tailer.read_new_lines()
        for line in lines:
            try:
                data = json.loads(line)
                if not isinstance(data, dict):
                    continue
                nested = data.get("data")
                if isinstance(nested, dict):
                    flattened = dict(data)
                    flattened.update(nested)
                    data = flattened
                ev = str(data.get("event", ""))
                st = str(data.get("state", ""))
                tool = str(data.get("tool", "") or "").strip()
                # 原始记录转发（兼容旧消费者）
                self._emit(self.raw_record, (self.agent_key, data))
                # 审批请求提醒：一次性事件，收到即发信号（不进入状态机，因为等审批时
                # Agent 仍在 running，状态还是 working）。裸 approval/asked 只是
                # 状态/审计信号，绝不驱动审批弹窗。气泡是纯提示（无点选回写）。
                if ev in ("approval/request", "approval/requested"):
                    self._emit(self.approval_requested, (self.agent_key, data))
                # 审批已结束（approval/decided 会话事件 或 approval/resolved 帧）：
                # 审批气泡应消失。
                if ev in ("approval/decided", "approval/resolved"):
                    self._emit(self.approval_resolved, (self.agent_key, data))
                # 用户问题（ask_user_question 阻塞交互）：与审批同等待遇，
                # question/requested 常驻气泡、question/resolved 收尾（纯提示）。
                if ev == "question/requested":
                    self._emit(self.question_requested, (self.agent_key, data))
                if ev == "question/resolved":
                    self._emit(self.question_resolved, (self.agent_key, data))
                # 硬失败（execution/failed）：Agent 已决定本轮不再继续，不经行为分析直接提醒
                if ev == "execution/failed":
                    self._emit(self.execution_failed, (self.agent_key, data))
                if tool:
                    self._emit_tool(tool, emit_gen)
                self._dispatch_state(data, ev, st, emit_gen)
            except Exception:
                log.debug("事件记录处理失败，跳过该行", exc_info=True)

    def _dispatch_state(self, data: dict, ev: str, st: str, gen: int) -> None:
        """一条记录 → 状态信号。默认按通用映射逐条上报；需要跨记录收敛的监视器
        （ClaudeCodeMonitor 的多会话记账）覆写它。"""
        normalized = normalize_event_state(ev, st)
        if normalized:  # 不认识的事件类型：忽略，不误报为 working
            self._emit_state(normalized, gen)

# ----------------------------------------------------------------------
# 各 Agent 具体监视器实现
# ----------------------------------------------------------------------

class ClaudeCodeMonitor(BaseAgentMonitor):
    """Claude Code 监视器（本机通道 ``claude`` 与 WSL 通道 ``claude_wsl`` 共用）。

    通过 ``~/.claude/settings.json`` 注入官方 hooks，hook 把事件追加写进
    ``agent-events/<agent_key>.jsonl``。脚本、settings 合并、WSL 读写、多会话收敛的
    纯逻辑都在 ``pet/claude_hooks.py``，本类只做 Qt 侧接线。

    实现要点：
    - settings.json 的 hooks 必须是「数组对象」格式：
      {"PreToolUse": [{"matcher": "", "hooks": [{"type": "command", "command": "..."}]}]}
      写成字符串 Claude Code 不识别；
    - hook 命令不依赖 sys.executable（PyInstaller 打包后它是肥鱼 exe，不能跑 -c），
      也不起任何解释器：source 一段只用 shell 内建命令的 sh 脚本。Windows 上
      Claude Code 用 Git Bash 跑 hook；找不到 Git Bash 才回退到 PowerShell 脚本；
    - 注入/卸载只动带 ``x-dsh-pet`` 标记的条目，用户已有的其他 hooks 条目原样保留；
    - 同一 Claude Code 的多个会话写同一个事件文件：按 ``sessionId`` 记账后收敛成
      一个 Agent 级状态（``ClaudeSessionTracker``），一个会话收工不等于全部收工；
    - 事件文件归本肥鱼所有：启动时先建好（tailer 对首次见到的文件会跳到末尾防
      回放，文件若由第一条事件创建，那一批事件就被跳掉了），超过约 1MB 且没有会话
      在忙时清空（hook 是 shell 脚本，没法自己轮转）。
    """

    HOOK_EVENTS = claude_hooks.HOOK_EVENTS
    HOOK_MARKER = "claude_event_hook"  # 识别本肥鱼注入条目的标记
    HOOK_FLAG = claude_hooks.HOOK_FLAG  # 结构化字段标识
    _TRIM_BYTES = 1_000_000
    #: 新建的监视器是否从运行清单认领会话。联动默认开之后，测试里建的每个管理器都会起监视器：
    #: conftest 把它关掉，免得测试读到这台机器真实的 ~/.claude/sessions（要测认领的用例按实例打开）
    ADOPT_FROM_REGISTRY = True

    def __init__(self, agent_key: str, config_dir: Path, parent=None) -> None:
        super().__init__(agent_key, config_dir, parent)
        self._sessions = claude_hooks.ClaudeSessionTracker()
        self.adopt_from_registry = self.ADOPT_FROM_REGISTRY   # 从运行清单认领还没出场的会话（测试里关掉，别读真机的清单）

    def start(self) -> bool:
        """启动时刷新 hook 脚本（脚本整体归本肥鱼所有，升级版本自动覆盖旧版）。"""
        try:
            self._ensure_hook_script(self.events_file)
            self.events_file.touch(exist_ok=True)
        except Exception as exc:
            log.debug("刷新 Claude hook 脚本失败: %s", exc)
        self._sessions.reset()
        return super().start()

    @staticmethod
    def get_settings_path() -> Path:
        return Path.home() / ".claude" / "settings.json"

    @staticmethod
    def _write_settings_atomic(settings_path: Path, data: dict) -> None:
        """原子写入 settings.json（tmp + os.replace，防中途崩溃留下损坏 JSON）。"""
        tmp = settings_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, settings_path)

    @classmethod
    def _ensure_hook_script(cls, events_file: Path) -> tuple[Path, str]:
        """把事件写入脚本落地到 events_file 同目录，返回 (脚本路径, 本机命令模板)。
        命令模板中 {event} 为事件名占位符；Agent 名取事件文件名（claude / claude_wsl）。"""
        agent = events_file.stem
        script = events_file.parent / claude_hooks.HOOK_SCRIPT_NAME
        claude_hooks.write_hook_script(script)
        if sys.platform == "win32" and claude_hooks.find_git_bash() is None:
            # 没有 Git Bash：Claude Code 用 PowerShell 跑 hook，sh 脚本用不上。
            ps_script = events_file.parent / "claude_event_hook.ps1"
            ps_script.write_text(claude_hooks.ps_hook_script_text(), encoding="utf-8")
            return ps_script, claude_hooks.ps_hook_command(str(ps_script), agent, "{event}")
        return script, claude_hooks.sh_hook_command(
            script.as_posix(), events_file.as_posix(), agent, "{event}")

    @classmethod
    def _local_entries(cls, events_file: Path) -> dict[str, dict]:
        script, cmd_tmpl = cls._ensure_hook_script(events_file)
        shell = None
        if sys.platform == "win32":
            shell = "powershell" if script.suffix == ".ps1" else "bash"
        return {
            name: claude_hooks.hook_entry(cmd_tmpl.replace("{event}", name), shell)
            for name in cls.HOOK_EVENTS
        }

    @classmethod
    def _is_our_hook_entry(cls, entry: Any) -> bool:
        return claude_hooks.is_our_entry(entry)

    @classmethod
    def install_hooks(cls, events_file: Path) -> bool:
        """注入 Claude Code 官方 hooks（数组对象格式），事件追加到 jsonl。
        只移除/新增带本肥鱼结构化标记的条目，用户已有 hooks 不受影响。"""
        settings_path = cls.get_settings_path()
        try:
            entries = cls._local_entries(events_file)

            settings_path.parent.mkdir(parents=True, exist_ok=True)
            data = {}
            if settings_path.is_file():
                try:
                    data = json.loads(settings_path.read_text(encoding="utf-8"))
                    if not isinstance(data, dict):
                        raise ValueError("settings.json 根节点不是对象")
                except Exception as exc:
                    # 文件存在但解析失败：绝不能拿空配置覆盖用户已有配置，中止安装
                    log.warning("Claude settings.json 解析失败，中止注入（未改动原文件）: %s", exc)
                    return False
            claude_hooks.merge_hooks(data, entries)
            cls._write_settings_atomic(settings_path, data)
            return True
        except Exception as exc:
            log.warning("注入 Claude Code hooks 失败: %s", exc)
            return False

    @classmethod
    def refresh_hooks(cls, events_file: Path) -> bool:
        """已注入的 hooks 指向的不是现在的事件文件（数据目录搬了家）→ 换成现在的。

        返回是否改写了 settings.json。从没注入过的不动：注入要经用户同意
        （``AgentLinkManager.set_enabled``），刷新只更新已经同意过的那几条。"""
        try:
            data = json.loads(cls.get_settings_path().read_text(encoding="utf-8"))
            hooks = data.get("hooks") if isinstance(data, dict) else None
            ours = [group for groups in (hooks or {}).values() if isinstance(groups, list)
                    for group in groups if claude_hooks.is_our_entry(group)]
        except (OSError, ValueError):
            return False
        if not ours:
            return False
        expected = list(cls._local_entries(events_file).values())
        if len(ours) == len(expected) and all(group in expected for group in ours):
            return False
        return cls.install_hooks(events_file)

    @classmethod
    def uninstall_hooks(cls) -> bool:
        """关闭联动时移除本肥鱼注入的 hooks 条目（仅带标记的，用户自有条目不碰）。"""
        settings_path = cls.get_settings_path()
        if not settings_path.is_file():
            return True
        try:
            data = json.loads(settings_path.read_text(encoding="utf-8"))
            if not isinstance(data, dict) or not isinstance(data.get("hooks"), dict):
                return True
            claude_hooks.strip_hooks(data)
            cls._write_settings_atomic(settings_path, data)
            return True
        except Exception as exc:
            log.warning("移除 Claude Code hooks 失败: %s", exc)
            return False

    # ------------------------------------------------------------ WSL 通道
    @classmethod
    def install_wsl_hooks(cls, events_file: Path, *,
                          runner: claude_hooks.WslRunner = claude_hooks.run_wsl) -> tuple[bool, str]:
        """把 hooks 注入 WSL 默认发行版里的 ``~/.claude/settings.json``。

        返回 (是否成功, 失败原因)。**阻塞**（每步一次 wsl.exe，发行版冷启动要几秒），
        只许在后台线程调用。脚本与事件文件都留在 Windows 侧，hook 命令里用的是它们
        在发行版里的路径（``/mnt/c/…``）。"""
        try:
            script = events_file.parent / claude_hooks.HOOK_SCRIPT_NAME
            claude_hooks.write_hook_script(script)
            events_file.touch(exist_ok=True)
            wsl_script = claude_hooks.to_wsl_path(script, runner=runner)
            wsl_out = claude_hooks.to_wsl_path(events_file, runner=runner)
            if not wsl_script or not wsl_out:
                return False, "WSL 没有响应，或默认发行版里访问不到 Windows 盘"
            store = claude_hooks.WslSettingsStore(runner)
            text = store.read()
            if text is None:
                return False, "读不到 WSL 里的 ~/.claude/settings.json"
            try:
                data = json.loads(text) if text.strip() else {}
                if not isinstance(data, dict):
                    raise ValueError("settings.json 根节点不是对象")
            except ValueError as exc:
                log.warning("WSL 里的 Claude settings.json 解析失败，中止注入（未改动原文件）: %s", exc)
                return False, "WSL 里的 settings.json 解析失败（没有改动它）"
            entries = {
                name: claude_hooks.hook_entry(
                    claude_hooks.sh_hook_command(wsl_script, wsl_out, events_file.stem, name))
                for name in cls.HOOK_EVENTS
            }
            claude_hooks.merge_hooks(data, entries)
            if not store.write(json.dumps(data, indent=2, ensure_ascii=False) + "\n"):
                return False, "写入 WSL 里的 settings.json 失败"
            return True, ""
        except Exception as exc:
            log.warning("注入 WSL Claude Code hooks 失败: %s", exc)
            return False, str(exc) or type(exc).__name__

    @classmethod
    def uninstall_wsl_hooks(cls, *, runner: claude_hooks.WslRunner = claude_hooks.run_wsl) -> bool:
        """移除 WSL 默认发行版里本肥鱼注入的 hooks（阻塞，只许在后台线程调用）。"""
        try:
            store = claude_hooks.WslSettingsStore(runner)
            text = store.read()
            if text is None:
                return False
            if not text.strip():
                return True
            data = json.loads(text)
            if not isinstance(data, dict) or not isinstance(data.get("hooks"), dict):
                return True
            claude_hooks.strip_hooks(data)
            return store.write(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
        except Exception as exc:
            log.warning("移除 WSL Claude Code hooks 失败: %s", exc)
            return False

    # ------------------------------------------------------------ 联动开着、hooks 在不在
    @staticmethod
    def _missing_in(text: str) -> list[str] | None:
        """settings.json 的文本 → 缺本肥鱼条目的事件；读不懂（不是合法 JSON / 根不是对象）→ None。"""
        if not text.strip():
            return list(claude_hooks.HOOK_EVENTS)
        try:
            data = json.loads(text)
        except ValueError:
            return None
        return claude_hooks.missing_hook_events(data) if isinstance(data, dict) else None

    @classmethod
    def missing_hooks(cls) -> list[str] | None:
        """本机 ``~/.claude/settings.json`` 里哪些事件没有本肥鱼的条目。**只读。**

        返回 None = 判断不了，调用方不提示：这台机器没有 ``~/.claude``（没用过 Claude Code），
        或文件读不出 / 读不懂。有 ``~/.claude`` 却没有 settings.json 算「一条都没装」。"""
        path = cls.get_settings_path()
        try:
            if not path.parent.is_dir():
                return None
            if not path.is_file():
                return list(cls.HOOK_EVENTS)
            return cls._missing_in(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    @classmethod
    def missing_wsl_hooks(cls, *, runner: claude_hooks.WslRunner = claude_hooks.run_wsl) -> list[str] | None:
        """WSL 默认发行版里的同一件事。**只读、阻塞**（一次 wsl.exe），只许在后台线程调用。

        返回 None = 判断不了（WSL 没响应、发行版里没有 ``~/.claude``、文件读不懂）。"""
        text = claude_hooks.WslSettingsStore(runner).peek()
        return None if text is None else cls._missing_in(text)

    # ------------------------------------------------------------ 多会话收敛 + 文件清理
    def _dispatch_state(self, data: dict, ev: str, st: str, gen: int) -> None:
        for kind, payload in self._sessions.feed(data):
            if kind == "state":
                self._emit_state(payload, gen)
            elif kind == "session_done":
                self._emit(self.session_done, (self.agent_key, payload))
            elif kind == "approval_request":
                self._emit(self.approval_requested, (self.agent_key, payload))
            elif kind == "approval_resolved":
                self._emit(self.approval_resolved, (self.agent_key, payload))
        self._flush_session_updates()

    def _flush_session_updates(self) -> None:
        for update in self._sessions.take_session_updates():
            self._emit(self.session_update, (self.agent_key, update))

    def stop(self) -> None:
        # 通道关掉：它名下的会话全部离场（先发完再停，停了之后信号就不该再出了）
        self._sessions.end_all()
        self._flush_session_updates()
        super().stop()

    def _poll(self, gen: int | None = None) -> None:
        super()._poll(gen)
        self._trim_events_file()
        self._reap_dead_sessions(gen)
        self._adopt_registry_sessions()

    #: 每隔这么久核对一次会话进程是否还在
    _LIVENESS_PERIOD_S = 60.0

    def _reap_dead_sessions(self, gen: int | None) -> None:
        """进程已经不在的会话按「已关闭」处理。

        Claude Code 被直接杀掉（关窗口、崩溃、断电重启）时不发 ``SessionEnd``：它的
        会话小鱼会一直留着，忙到一半的还会让肥鱼一直停在「工作中」。这里拿 Claude
        Code 自己的运行中会话清单核对进程（见 ``claude_session_info``）；清单里
        没有记录的会话不动——没有记录不等于没了。
        """
        now = time.monotonic()
        last = getattr(self, "_last_liveness", None)
        if last is None:
            self._last_liveness = now
            return
        if now - last < self._LIVENESS_PERIOD_S:
            return
        self._last_liveness = now
        ids = self._sessions.session_ids()
        if not ids:
            return
        from . import claude_session_info
        probe = (claude_session_info.wsl_liveness if self.agent_key == "claude_wsl"
                 else claude_session_info.local_liveness)
        try:
            verdicts = probe(ids)
        except Exception:
            log.debug("核对 Claude Code 会话进程失败", exc_info=True)
            return
        for sid, alive in verdicts.items():
            if alive is None:
                # 清单里没有记录：从没见过的不动（没有记录不等于没了）；以前在清单里见过、现在连着几轮
                # 没有的，是进程退出时清单文件被删了——被直接杀掉或肥鱼自己的无界面运行都不发 SessionEnd
                if not self._sessions.registry_vanished(sid):
                    continue
                log.info("Claude Code 会话已从运行清单消失，按已关闭处理 agent=%s session=%s",
                         self.agent_key, sid[:8])
                self._dispatch_state({"event": "SessionEnd", "sessionId": sid}, "SessionEnd", "", gen)
                continue
            self._sessions.mark_registry(sid)
            if alive is False:
                log.info("Claude Code 会话进程已不在，按已关闭处理 agent=%s session=%s",
                         self.agent_key, sid[:8])
                self._dispatch_state({"event": "SessionEnd", "sessionId": sid}, "SessionEnd", "", gen)

    #: 每隔这么久从运行清单认领一次还没出场的会话（第一轮就认：重启后空闲的会话马上回来）
    _ADOPT_PERIOD_S = 60.0

    def _adopt_registry_sessions(self) -> None:
        """运行清单里活着、却还没出场的会话认领进来；已出场的补上只有清单里才有的事实。

        hook 事件只在会话有动静时才来：肥鱼重启后，空闲的会话一声不响，光靠事件它们永远不出场
        （用户 2026-11-02：「重启后只剩工作中的那只」）。清单是 Claude Code 自己写的（一个进程一个文件），
        进程不在的条目不认——会话真关了的不会回来。"""
        if not getattr(self, "adopt_from_registry", True):
            return
        now = time.monotonic()
        last = getattr(self, "_last_adopt", None)
        if last is not None and now - last < self._ADOPT_PERIOD_S:
            return
        self._last_adopt = now
        from . import claude_session_info
        reader = (claude_session_info.wsl_registry_sessions if self.agent_key == "claude_wsl"
                  else claude_session_info.local_registry_sessions)
        try:
            found = reader()
        except Exception:
            log.debug("读取 Claude Code 运行清单失败", exc_info=True)
            return
        known = set(self._sessions.session_ids())
        awaited = self._awaited_since(found, [sid for sid, item in found.items()
                                              if sid not in known and item.get("phase") == "resting"])
        for sid, item in found.items():
            facts = {key: item.get(key, "") for key in ("cwd", "transcript", "entrypoint", "host_session")}
            if sid in known:
                self._sessions.note_registry(sid, **facts)
            elif self._sessions.adopt(sid, phase=item["phase"], title=item.get("title", ""),
                                      project=item.get("project", ""), awaited=awaited.get(sid, 0.0), **facts):
                log.info("从运行清单认领 Claude Code 会话 agent=%s session=%s phase=%s",
                         self.agent_key, sid[:8], item["phase"])
        self._flush_session_updates()

    def _awaited_since(self, found: dict, sids: list[str]) -> dict[str, float]:
        """刚要认领的那几个休息中的会话里，哪些的记录最后说话的是 Claude（用户还没回）、从哪一刻起
        （``session_board.awaiting_since_local`` / ``_wsl``）。

        小鱼那一层的「等你回复」只在内存里：肥鱼重启、对话隔天被重新认领，都只能按休息中认。记录还在，认领这一刻问它一次；
        之后阶段跟着 hook 走，不再问。本机读记录尾部，WSL 起一次 wsl.exe 问完这一批。在监视线程上跑；问不出来当没有。"""
        if not sids:
            return {}
        from . import session_board
        try:
            if self.agent_key == "claude_wsl":
                return session_board.awaiting_since_wsl(sids)
            return {sid: session_board.awaiting_since_local(found[sid].get("transcript") or "") for sid in sids}
        except Exception:
            log.debug("认领时读对话记录失败", exc_info=True)
            return {}

    def _trim_events_file(self) -> None:
        """事件文件超限且已读到末尾时清空（tailer 把截断识别为新文件，从头读起）。

        只在没有会话在忙时动手：截断与 hook 追加之间有极小的竞争窗口，空闲时
        丢一条事件无关痛痒，忙时丢的可能就是 Stop。"""
        if self._sessions.any_busy():
            return
        try:
            size = self.events_file.stat().st_size
            if size < self._TRIM_BYTES or self._tailer.offset != size:
                return
            with open(self.events_file, "r+b") as handle:
                handle.truncate(0)
        except OSError:
            log.debug("清空 Claude 事件文件失败", exc_info=True)


class CursorMonitor(BaseAgentMonitor):
    """Cursor 监视器。
    扫描 Path.home() / .cursor / projects / ** / agent-transcripts / *.jsonl，
    多文件增量 tail（上限 50 个文件）。
    """
    def __init__(self, config_dir: Path, parent=None, base_dir: Path | None = None) -> None:
        super().__init__("cursor", config_dir, parent)
        self.cursor_base = base_dir or (Path.home() / ".cursor" / "projects")
        self._tailers: dict[str, ByteOffsetTailer] = {}
        self._scan_interval = 30.0  # 目录发现降频：30s 一次（tail 仍 1.5s）
        self._last_scan = 0.0

    def _poll(self, gen: int | None = None) -> None:
        # 首先检查统一 jsonl
        super()._poll(gen=gen)
        emit_gen = self._emit_gen if gen is None else gen

        if not self.cursor_base.is_dir():
            return

        now = time.time()
        # 目录发现降频：避免每 1.5s 在主线程递归 glob 整个 projects 目录。
        # 已知边界：新出现的 transcript 文件最长 30s 才被纳入 tail，
        # 其 backfill 防护会跳到文件末尾——发现间隙内写入的事件会错过（可接受）。
        if now - self._last_scan >= self._scan_interval:
            self._last_scan = now
            try:
                one_day_ago = now - 86400
                files = []
                for p in self.cursor_base.glob("**/agent-transcripts/*.jsonl"):
                    try:
                        if p.stat().st_mtime >= one_day_ago:
                            files.append(p)
                    except OSError:
                        pass
                files = sorted(files, key=lambda x: x.stat().st_mtime, reverse=True)[:50]
                candidates = {str(f) for f in files}
                # 淘汰不再活跃的 tailer，防止长时间运行无限增长
                for stale in [k for k in self._tailers if k not in candidates]:
                    del self._tailers[stale]
                for fkey in candidates:
                    if fkey not in self._tailers:
                        self._tailers[fkey] = ByteOffsetTailer(fkey)
            except Exception as exc:
                log.debug("Cursor monitor 扫描异常: %s", exc)

        for tailer in self._tailers.values():
            for line in tailer.read_new_lines():
                try:
                    data = json.loads(line)
                    if not isinstance(data, dict):
                        continue
                    tool = cursor_line_tool(data)
                    if tool:
                        self._emit_tool(tool, emit_gen)
                    norm = cursor_line_state(data)
                    if not norm:
                        continue  # 未知 transcript 行类型：忽略
                    self._emit_state(norm, emit_gen)
                except Exception:
                    pass


class OpenCodeMonitor(BaseAgentMonitor):
    """OpenCode 监视器。

    直接只读 OpenCode 本地 SQLite 事件库（~/.local/share/opencode/opencode.db
    的 event 表，rowid 偏移增量轮询）——**无需安装任何插件**。
    同时保留统一 jsonl 通道（agent-events/opencode.jsonl）作为兼容路径。
    """

    def __init__(self, config_dir: Path, parent=None, db_path: Path | None = None) -> None:
        super().__init__("opencode", config_dir, parent)
        self.db_path = db_path or (
            Path.home() / ".local" / "share" / "opencode" / "opencode.db"
        )
        self._last_rowid: int = 0
        self._db_ready: bool = False
        self._db_file_id: tuple[int, ...] | None = None

    def _worker_started(self) -> None:
        self._db_ready = False
        self._last_rowid = 0
        self._db_file_id = None

    def _poll(self, gen: int | None = None) -> None:
        # 统一 jsonl 通道（兼容未来插件/手动注入）
        super()._poll(gen=gen)
        emit_gen = self._emit_gen if gen is None else gen

        if not self.db_path.is_file():
            return
        import sqlite3

        try:
            # OpenCode 更新/删库重建会替换 inode；沿用旧 rowid 会静默漏掉新库，
            # 因此新文件重新执行 backfill。
            st = self.db_path.stat()
            file_id = (st.st_dev, st.st_ino)
            if file_id != self._db_file_id:
                self._db_file_id = file_id
                self._db_ready = False
        except OSError:
            return

        try:
            # 只读连接；WAL 模式下只读不阻塞 OpenCode 写入
            db = sqlite3.connect(f"file:{self.db_path}?mode=ro", uri=True)
            try:
                if not self._db_ready:
                    # backfill 防护：启动时跳到当前末尾，不回放历史事件
                    self._last_rowid = db.execute(
                        "SELECT COALESCE(MAX(rowid), 0) FROM event"
                    ).fetchone()[0]
                    self._db_ready = True
                    return
                rows = db.execute(
                    "SELECT rowid, type, data FROM event WHERE rowid > ? ORDER BY rowid LIMIT 200",
                    (self._last_rowid,),
                ).fetchall()
                # 子代理（task）会话过滤：opencode 给每个子代理开独立 session
                # （session.parent_id 非空），其 step-start/step-finish 会随主会话
                # 事件一起进 event 表，不过滤的话每派发/完成一个子代理就触发一次
                # busy→idle，把「任务完成」气泡刷爆。批量查一次本批事件的会话归属。
                session_ids: set[str] = set()
                parsed: list[tuple[int, str, dict]] = []
                for rowid, ev_type, data_raw in rows:
                    try:
                        data = json.loads(str(data_raw))
                    except (ValueError, TypeError):
                        continue
                    if not isinstance(data, dict):
                        continue
                    sid = str(data.get("sessionID") or "")
                    if sid:
                        session_ids.add(sid)
                    parsed.append((int(rowid), str(ev_type), data))
                root_sessions: dict[str, bool] = {}
                if session_ids:
                    try:
                        marks = ",".join("?" * len(session_ids))
                        for sid, parent_id in db.execute(
                            f"SELECT id, parent_id FROM session WHERE id IN ({marks})",
                            tuple(session_ids),
                        ):
                            root_sessions[str(sid)] = parent_id is None
                    except Exception:
                        # 老库没有 session 表等异常：全部当主会话（保守不丢事件）
                        root_sessions = {}
            finally:
                db.close()
        except Exception as exc:
            log.debug("OpenCode sqlite 读取异常: %s", exc)
            return

        for rowid, ev_type, data in parsed:
            self._last_rowid = max(self._last_rowid, rowid)
            sid = str(data.get("sessionID") or "")
            # 查到归属且是子代理会话 → 整条跳过（状态和工具气泡都不报）
            if sid and root_sessions and root_sessions.get(sid) is False:
                continue
            data_raw = json.dumps(data)
            state = opencode_event_state(ev_type, data_raw)
            if state:
                self._emit_state(state, emit_gen)
            tool = opencode_event_tool(ev_type, data_raw)
            if tool:
                self._emit_tool(tool, emit_gen)


class CustomAgentMonitor(BaseAgentMonitor):
    """自定义联动 Agent 监视器（agent_link.custom_agents 配置驱动）。"""

    """只读监听用户指定路径的统一协议 JSONL 事件文件（docs/agent-link-protocol.md §4）：
    不创建目录、不写任何外部位置、无需授权弹窗；文件不存在时静默空转等待，
    出现后自动开始增量读取（backfill 防护跳过历史内容）。"""

    def __init__(self, agent_key: str, config_dir: Path, events_path: str, parent=None) -> None:
        super().__init__(agent_key, config_dir, parent)
        self.events_path = str(events_path)          # 配置里写的原样（热生效时和新配置比对用）
        self.events_file = Path(events_path).expanduser()
        self.events_dir = self.events_file.parent
        self._tailer = ByteOffsetTailer(self.events_file)
        self._mkdir_on_start = False

    def start(self) -> bool:
        # 覆写基类 start：基类会 mkdir 事件目录，这里只读监听外部文件，
        # 不替用户在任意路径创建目录
        ok = super().start()
        if not ok:
            return False
        log.info("Agent 监视器 [%s] 已启动 (%s)", self.agent_key, self.events_file)
        return True


def other_instances_use_agent(config, agent_key: str) -> bool:
    """Return whether another local variant still uses a global Agent integration."""
    config_dir = Path(config.dir)
    seen: set[Path] = set()
    candidates: list[Path] = []
    try:
        candidates.append(config_dir / "config.json")
        candidates.extend(config_dir.glob("config-*.json"))
        # 同机的其它变体可能还在用改名前的目录名
        from .config import APP_DIR_BASE, LEGACY_APP_DIR_BASE

        for prefix in (APP_DIR_BASE, LEGACY_APP_DIR_BASE):
            candidates.extend(config_dir.parent.glob(f"{prefix}*/config*.json"))
    except OSError:
        pass
    for path in candidates:
        if path in seen:
            continue
        seen.add(path)
        if config.path and path == config.path:
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if isinstance(data, dict) and bool((data.get("agent_link") or {}).get(agent_key, False)):
            return True
    return False


# ----------------------------------------------------------------------
# Agent 联动总调度管理器
# ----------------------------------------------------------------------

class AgentLinkManager(QObject):
    """多 Agent 联动总调度管理器。

    装配与编排：
    - 装配：内置 + 配置驱动的自定义监视器，并完成信号接线；
    - 监视器生命周期：pause / resume / shutdown / apply_config；
    - set_enabled 安装/卸载编排（授权弹窗、后台安装、hooks 注入/移除）；
    - 对既有调用面（PetWindow / AppShell / 测试）的薄转发。
    去抖/节流/完成确认与气泡/音效/动画调度都在本类内实现。
    挂载于 PetWindow，持有 4 个 Agent 的监视器，并根据状态驱动肥鱼动作与气泡。
    """

    install_finished = Signal(str, bool, str, int)  # (agent_key, ok, message, install_token)
    # 后台查完「联动开着、hooks 在不在」：(agent_key, 缺的事件列表或 None, 发起检查时的轮次)
    hooks_checked = Signal(str, object, int)

    # 联动气泡展示名
    AGENT_NAMES = {"claude": "Claude Code", "claude_wsl": "Claude Code (WSL)",
                   "cursor": "Cursor", "opencode": "OpenCode"}
    # 过程汇报：工具名 → 用户可读文案（不展示原始命令/路径）
    TOOL_LABELS = {
        "read": "正在读文件", "write": "正在写文件", "edit": "正在改代码",
        "notebookedit": "正在改代码", "bash": "正在跑命令", "shell": "正在跑命令",
        "pwsh": "正在跑命令", "powershell": "正在跑命令",
        "grep": "正在搜索", "glob": "正在搜索", "search": "正在搜索",
        "memory_search": "正在翻记忆",
        "webfetch": "正在查网页", "websearch": "正在查网页",
        "fetch": "正在查网页", "browser": "正在查网页", "web_fetch": "正在查网页",
        "web_search": "正在查网页", "read_page": "正在读网页",
        "task": "正在派活给子代理", "todowrite": "正在列计划",
    }
    _UNKNOWN_TOOL_LABEL = "正在调用工具"
    _ACTIVITY_MIN_INTERVAL = 10.0    # 同 Agent 过程气泡最小间隔
    _ACTIVITY_GLOBAL_MIN = 8.0       # 全局最小间隔（多 Agent 并发防刷屏）
    _ACTIVITY_SAME_LABEL = 60.0      # 同一工具文案 60s 内不重复
    _ACTIVITY_TEXT_LIMIT = 80        # 过程汇报气泡文案上限（超出截断加「…」）
    _BUSY_STATES = ("working", "thinking")
    _DONE_CONFIRM_MS = 800   # busy→idle 稳定确认窗口（过滤 working→idle→working 抖动）
    _DONE_COOLDOWN_S = 5.0   # 同 Agent 完成气泡最小间隔（最后一道保险）
    #: 联动开着时查一下它的 hooks 还在不在（见 ``_schedule_hooks_check``）。联动默认开之后，测试里建的
    #: 每个管理器都会起监视器：conftest 把它关掉，免得测试去读这台机器真实的 ~/.claude/settings.json
    #: （要测这项检查的用例自己打开）
    CHECK_HOOKS_PRESENT = True
    #: 通道起来后过这么久再查：让桌宠先出场（气泡只发给可见的窗），也不跟启动抢 wsl.exe
    _HOOKS_CHECK_DELAY_MS = 5000
    #: 要靠注入 hooks 才收得到事件的通道
    _HOOKED_AGENTS = ("claude", "claude_wsl")

    def __init__(self, window: Any, config: Any, *, min_interval: float = 2.0,
                 clock: Callable[[], float] = time.time) -> None:
        super().__init__(window if hasattr(window, "winId") else None)
        self.win = window
        self.cfg = config
        self.config_dir = config.dir
        self._shutdown = False
        _LIVE_AGENT_LINK_MANAGERS.add(self)
        self._install_token = 0
        self._install_pending: dict[str, int] = {}
        # 联动开着、hooks 在不在：通道 → 缺的事件（``()`` = 查过没缺 / 判断不了；没有键 = 还没查）。
        # 轮次在「装好了」和「通道关了」时加一：在那之前发起的检查，结果回来就是旧结论，丢掉。
        self._hooks_state: dict[str, tuple[str, ...]] = {}
        self._hooks_epoch: dict[str, int] = {}
        self.hooks_checked.connect(self._on_hooks_checked)
        # 状态节流：同一 Agent 相同状态去抖；同 Agent 两次动作切换最小间隔
        # （Cursor 等 transcript 密集写入时防止动画"抽搐"）
        self._min_interval = float(min_interval)
        self._clock = clock
        self._last_applied: dict[str, tuple[str, float]] = {}
        # 原始状态流（不受去抖/节流影响）：用于 busy→idle 完成检测。
        # 不能用 _last_applied 做完成判定——节流会丢掉紧跟其后的 idle，导致完成通知丢失。
        self._last_raw: dict[str, str] = {}
        self._done_pending: dict[str, QTimer] = {}   # agent → 稳定确认定时器
        self._done_cooldown: dict[str, float] = {}   # agent → 上次完成气泡时刻
        self._saw_alert: set[str] = set()            # busy 周期内出现过 attention/error 的 Agent
        self._saw_error: set[str] = set()            # busy 周期内真正出现过 error 的 Agent
        self._sound_last_at: dict[str, float] = {}
        self._sound_last_event: dict[str, tuple[str, float]] = {}
        self._link_seq = 0                           # 联动动作轮换计数
        # 过程汇报气泡：agent → (上次文案, 时刻)；全局最后一条时刻
        self._last_activity: dict[str, tuple[str, float]] = {}
        self._activity_global_last = 0.0
        self._phrase_picker = PhrasePicker()
        # Latest raw upstream record, exposed to dialogue templates.  This is
        # intentionally data-driven: newly added record fields become usable
        # without another per-event adapter change.
        self._dialogue_context: dict[str, Any] = {}
        # 最近一条工具记录（tool/call，含 target/callId/step/ok），按 agent 缓存：
        # 过程汇报气泡与 tool 信号同轮触发，用它把 target 等字段显式送进气泡，
        # 不再依赖「恰好是最后一条记录」的隐式上下文。
        self._last_tool_records: dict[str, dict[str, Any]] = {}
        # 待处理阻塞型交互：interaction_id → {"agent_key", "kind": "approval"|"question",
        # "text": str, "tool"?: str, "questions"?: list, "rpc_id"?, "approval_id"?,
        # "session_id"?, "alert_id"}。审批 / 用户问题都是「阻塞 Agent 等待用户输入」的
        # 交互，统一处理：气泡「一直挂到 resolved」。
        # interaction_id 优先用 rpcId（同一审批/问题的稳定标识），无 rpcId 时用
        # agent+kind+本地序号（降级提示路径）——**同一 agent 的多个审批各自独立
        # 存储**，不再以 agent_key 为键互相覆盖；resolved 按 rpcId 精确匹配关闭，
        # 绝不错关闭其他并发的审批。
        self._pending_interactions: dict[str, dict] = {}
        self._interaction_seq = 0  # 无 rpcId 的降级提示交互本地序号

        self.monitors: dict[str, BaseAgentMonitor] = {
            "claude": ClaudeCodeMonitor("claude", self.config_dir, self),
            # WSL 里的 Claude Code：独立通道（独立事件文件、独立开关与气泡名），
            # 与本机那份可以同时在跑、互不串状态。
            "claude_wsl": ClaudeCodeMonitor("claude_wsl", self.config_dir, self),
            "cursor": CursorMonitor(self.config_dir, self),
            "opencode": OpenCodeMonitor(self.config_dir, self),
            }
        # 自定义联动 Agent：配置驱动的只读监视器（key/path 已在 config 清洗时
        # 保证合法唯一）；显示名合并进实例级 agent_names，类级 AGENT_NAMES
        # 保持仅内置（modern_settings_dialog 等按内置枚举处不受影响）。
        # 运行中改了 custom_agents 由 apply_config → _sync_custom_agents 热生效（2026-11-20 起不用重启）。
        self.agent_names: dict[str, str] = dict(self.AGENT_NAMES)
        for item in (self.cfg.get("agent_link", {}).get("custom_agents") or []):
            key = str(item.get("key") or "")
            if not key or key in self.monitors:
                continue
            self.monitors[key] = CustomAgentMonitor(
                key, self.config_dir, str(item.get("path") or ""), self,
            )
            self.agent_names[key] = str(item.get("name") or key)

        # 每个通道最近一条记录的 sessionId：聚合态气泡（开始 / 完成 / 需要看一眼）本身不带
        # 会话，消息记录按「刚刚是谁的记录触发的」归到那个会话（见 _bubble_origin）。
        self._last_session_id: dict[str, str] = {}

        for mon in self.monitors.values():
            self._connect_monitor(mon)
        self.install_finished.connect(self._on_install_finished)
        # 联动动作链：一次性动作播完后若仍有 Agent 在忙，由 window 回调取下一个动作
        if hasattr(self.win, "set_link_next_provider"):
            self.win.set_link_next_provider(self._next_busy_anim)

        self.apply_config()

    def apply_config(self) -> None:
        """根据配置启停各个 Agent 监视器。

        注意用 _running（生命周期状态）而非 is_running()（会被 pause 置 False）——
        否则"隐藏期间关配置"不会真正 stop，恢复显示时又会被 resume 拉起。"""
        agent_cfg = self.cfg.get("agent_link", {})
        if not isinstance(agent_cfg, dict):
            agent_cfg = {}  # 脏配置（agent_link 不是 dict）：按全关处理，不抛
        self._sync_custom_agents(agent_cfg)
        for key, monitor in self.monitors.items():
            should_run = bool(agent_cfg.get(key, False))
            if should_run and not monitor._running:
                monitor.start()
                self._schedule_hooks_check(key)
            elif not should_run and monitor._running:
                monitor.stop()
                self._forget_hooks_state(key)
                if key in self._HOOKED_AGENTS:
                    # 通道从别处（配置全景、设置进程）被关掉：和菜单关闭一样卸掉肥鱼自己装的 hooks（同意文案里写着
                    # 「关闭联动时会自动移除」）。只在「在跑 → 停」这一次转换上做，启动时的 apply_config 不碰文件。
                    self._uninstall_hooks(key)
        self._refresh_moved_hooks(agent_cfg)

    #: 每个监视器接进管理器的信号 → 槽；构造时和热加自定义通道时都走它，热删时按同一张表断开
    _MONITOR_SIGNALS = (
        ("raw_record", "_remember_dialogue_record"),
        ("state_event", "_on_agent_state_event"), ("activity_event", "_on_agent_activity_event"),
        ("approval_requested", "_on_approval_request"), ("approval_resolved", "_on_approval_resolved"),
        ("session_done", "_on_session_done"), ("question_requested", "_on_question_request"),
        ("question_resolved", "_on_question_resolved"), ("execution_failed", "_on_execution_failed"),
    )

    def _connect_monitor(self, monitor) -> None:
        for signal_name, slot_name in self._MONITOR_SIGNALS:
            getattr(monitor, signal_name).connect(getattr(self, slot_name))

    def _disconnect_monitor(self, monitor) -> None:
        for signal_name, slot_name in self._MONITOR_SIGNALS:
            try:
                getattr(monitor, signal_name).disconnect(getattr(self, slot_name))
            except (RuntimeError, TypeError):
                pass  # 没接上过（不该发生）：断开没有可断的

    def _sync_custom_agents(self, agent_cfg: dict) -> None:
        """配置里的 ``custom_agents`` 和已建的 ``CustomAgentMonitor`` 对齐：新增的建（下面的启停循环按开关决定起不起）、
        删掉的停并移除、改了路径的停掉重建、只改显示名的就地换名。信号接线和构造时的一样。"""
        wanted: dict[str, dict] = {}
        for item in agent_cfg.get("custom_agents") or []:
            key = str(item.get("key") or "") if isinstance(item, dict) else ""
            if key and key not in self.AGENT_NAMES and key not in wanted:
                wanted[key] = item
        for key, monitor in list(self.monitors.items()):
            if not isinstance(monitor, CustomAgentMonitor):
                continue
            item = wanted.get(key)
            if item is not None and str(item.get("path") or "") == str(monitor.events_path):
                self.agent_names[key] = str(item.get("name") or key)
                continue
            if monitor._running:
                monitor.stop()
            self._disconnect_monitor(monitor)
            monitor.deleteLater()
            del self.monitors[key]
            self.agent_names.pop(key, None)
            log.info("自定义联动 Agent [%s] 已%s", key, "移除" if item is None else "停掉，按新路径重建")
        for key, item in wanted.items():
            if key in self.monitors:
                continue
            monitor = CustomAgentMonitor(key, self.config_dir, str(item.get("path") or ""), self)
            self.monitors[key] = monitor
            self.agent_names[key] = str(item.get("name") or key)
            self._connect_monitor(monitor)
            log.info("自定义联动 Agent [%s] 已登记（%s）", key, monitor.events_file)

    # ---------------------------------------------------------- 联动开着、hooks 在不在
    def hooks_missing(self, agent_key: str) -> tuple[str, ...] | None:
        """这个通道缺本肥鱼 hooks 的事件。``()`` = 查过没缺（或判断不了）；None = 没查过 / 通道关着。"""
        return self._hooks_state.get(agent_key)

    def repair_hooks(self, agent_key: str) -> bool:
        """联动开着但 hooks 不在：把它装回来。

        和开启联动是同一条路（``set_enabled`` 的同意弹窗）：用户点「否」什么都不写，联动也不会
        因此被关掉。返回值同 ``set_enabled``——WSL 是后台安装，先返回 False，装完自己清标记并冒泡。"""
        if agent_key not in self._HOOKED_AGENTS:
            return False
        return self.set_enabled(agent_key, True)

    def install_hooks_consented(self, agent_key: str) -> str:
        """用户**已经同意**（菜单那条路的 Qt 弹框，或配置全景页面上的确认框）：把肥鱼的 hooks 装进这个通道的 settings.json。

        ADR 0006：这是唯一写 hooks 的地方，调用方必须先拿到同意。本机当场写，返回 ``installed`` / ``failed``；
        WSL 要起 wsl.exe，后台装，返回 ``pending``，装完经 ``install_finished`` 回来（``_on_install_finished`` 成功时
        顺带把通道开上并清掉「缺 hooks」的标记）。不靠 hooks 的通道没有可装的：``failed``。"""
        if agent_key == "claude":
            if not ClaudeCodeMonitor.install_hooks(self.monitors["claude"].events_file):
                log.warning("Claude Code hooks 写入 settings.json 失败")
                return "failed"
            log.info("Claude Code hooks 已写入 settings.json（用户已同意）")
            self._note_hooks_installed("claude")
            return "installed"
        if agent_key == "claude_wsl":
            # wsl.exe 每次调用上百毫秒、发行版冷启动要几秒：走后台线程，调用方先回去，
            # 配置完成后自动开启并气泡告知
            self._install_token += 1
            token = self._install_token
            self._install_pending["claude_wsl"] = token
            if hasattr(self.win, "show_bubble"):
                self.win.show_bubble("正在配置 WSL 里的 Claude Code hooks…", duration_ms=4000)
            threading.Thread(target=self._install_claude_wsl_worker, args=(token,), daemon=True,
                             name="claude-wsl-hooks-install").start()
            return "pending"
        return "failed"

    def _uninstall_hooks(self, agent_key: str) -> None:
        """卸掉肥鱼自己装的 hooks（只删带标记的条目，用户自有配置不碰）；别的多开实例还在用就留着（hooks 是全局状态）。
        WSL 那条要调 wsl.exe：后台做，失败只记日志（hook 命令对缺失的脚本 / 目录是空操作，残留条目不会让 Claude Code 报错）。"""
        if agent_key == "claude":
            if self._other_instances_enabled("claude"):
                log.info("其他实例仍在使用 Claude 联动，保留 hooks")
            elif not ClaudeCodeMonitor.uninstall_hooks():
                log.warning("Claude hooks 卸载未完全成功（配置已关闭，hooks 可能残留）")
                if hasattr(self.win, "show_bubble"):
                    name = self.AGENT_NAMES.get(agent_key, agent_key)
                    self.win.show_bubble(self._dialogue("bridge.uninstall.failed", "Claude hooks 卸载未完全成功，可手动检查 ~/.claude/settings.json", name=name), duration_ms=6000)
        elif agent_key == "claude_wsl":
            self._install_pending.pop("claude_wsl", None)
            self._install_token += 1
            if self._other_instances_enabled("claude_wsl"):
                log.info("其他实例仍在使用 WSL Claude 联动，保留 hooks")
            else:
                threading.Thread(target=ClaudeCodeMonitor.uninstall_wsl_hooks, daemon=True,
                                 name="claude-wsl-hooks-uninstall").start()

    def _schedule_hooks_check(self, agent_key: str) -> None:
        """通道刚起来：稍后在后台查一次它的 hooks 在不在。

        ``apply_config`` 从不写 hooks（注入要经用户同意），所以「开关开着、settings.json 里却没有
        肥鱼的条目」是真实存在的状态：别的工具改写了文件、测试把它卸了（2026-11-14）、或者联动是
        默认开的而用户从没同意过注入。这里只读、只提示，不代用户注入。刚装好的通道不用查。"""
        if (not self.CHECK_HOOKS_PRESENT or agent_key not in self._HOOKED_AGENTS
                or agent_key in self._hooks_state):
            return
        epoch = self._hooks_epoch.get(agent_key, 0)
        QTimer.singleShot(self._HOOKS_CHECK_DELAY_MS, self,
                          lambda: self._start_hooks_check(agent_key, epoch))

    def _start_hooks_check(self, agent_key: str, epoch: int) -> None:
        if self._shutdown or epoch != self._hooks_epoch.get(agent_key, 0):
            return
        # WSL 那边要起一次 wsl.exe（发行版冷启动要几秒）；本机只是读一个文件，也放后台，一条路
        threading.Thread(target=self._check_hooks_worker, args=(agent_key, epoch), daemon=True,
                         name=f"{agent_key}-hooks-check").start()

    def _check_hooks_worker(self, agent_key: str, epoch: int) -> None:
        """后台线程：只读地看一眼 settings.json，结果经信号回主线程。"""
        try:
            missing = (ClaudeCodeMonitor.missing_wsl_hooks() if agent_key == "claude_wsl"
                       else ClaudeCodeMonitor.missing_hooks())
        except Exception:  # noqa: BLE001 - 附加检查，失败按「判断不了」处理
            log.debug("检查 %s 的 hooks 失败", agent_key, exc_info=True)
            missing = None
        try:
            self.hooks_checked.emit(agent_key, missing, epoch)
        except RuntimeError:
            log.debug("hooks 检查完成但管理器已销毁，丢弃结果")

    def _on_hooks_checked(self, agent_key: str, missing: Any, epoch: int) -> None:
        if self._shutdown or epoch != self._hooks_epoch.get(agent_key, 0):
            return      # 检查在路上时已经装好了 / 通道关了：旧结论
        self._hooks_state[agent_key] = tuple(missing or ())
        name = self.agent_names.get(agent_key, agent_key)
        if not missing:
            log.info("%s 联动：hooks %s", name, "判断不了，不提示" if missing is None else "都在")
            return
        log.warning("%s 联动开着，但 settings.json 里缺肥鱼的 hooks（%d 个事件）：%s",
                    name, len(missing), ", ".join(missing))
        if hasattr(self.win, "show_bubble"):
            self.win.show_bubble(i18n.t("agent_link.hooks_missing", name=name, n=len(missing)),
                                 duration_ms=9000)

    def _note_hooks_installed(self, agent_key: str) -> None:
        self._hooks_epoch[agent_key] = self._hooks_epoch.get(agent_key, 0) + 1
        self._hooks_state[agent_key] = ()

    def _forget_hooks_state(self, agent_key: str) -> None:
        if agent_key in self._HOOKED_AGENTS:
            self._hooks_epoch[agent_key] = self._hooks_epoch.get(agent_key, 0) + 1
            self._hooks_state.pop(agent_key, None)

    def _refresh_moved_hooks(self, agent_cfg: dict) -> None:
        """数据目录搬过家（程序改名迁移）后，把已注入的 Claude Code hooks 改到新路径。

        只在迁移留下待办标记时才做：平时的配置应用不读写用户的 ~/.claude/settings.json。
        本机通道直接改；WSL 通道每步都要起 wsl.exe，放后台线程，没成功就留着标记下次再试。
        """
        from .config import HOOKS_REFRESH_MARKER

        marker = Path(self.config_dir) / HOOKS_REFRESH_MARKER
        if not marker.exists():
            return
        if agent_cfg.get("claude", False):
            try:
                if ClaudeCodeMonitor.refresh_hooks(self.monitors["claude"].events_file):
                    log.info("Claude Code hooks 已改到新的数据目录")
            except Exception:  # noqa: BLE001 - 附加步骤，失败不影响联动本身
                log.exception("更新 Claude Code hooks 路径失败")
        if not agent_cfg.get("claude_wsl", False):
            marker.unlink(missing_ok=True)
            return
        running = getattr(self, "_hooks_refresh_thread", None)
        if running is not None and running.is_alive():
            return
        events_file = self.monitors["claude_wsl"].events_file

        def run() -> None:
            ok, message = ClaudeCodeMonitor.install_wsl_hooks(events_file)
            if ok:
                marker.unlink(missing_ok=True)
                log.info("WSL 里的 Claude Code hooks 已改到新的数据目录")
            else:
                log.warning("更新 WSL 里的 Claude Code hooks 路径失败（下次启动再试）：%s", message)

        self._hooks_refresh_thread = threading.Thread(target=run, daemon=True, name="pet-wsl-hooks-refresh")
        self._hooks_refresh_thread.start()

    def wait_for_hooks_refresh(self, timeout: float | None = None) -> bool:
        """等后台的 WSL hooks 路径更新结束（测试与收口用）；没在跑时立即返回 True。"""
        thread = getattr(self, "_hooks_refresh_thread", None)
        if thread is None:
            return True
        thread.join(timeout)
        return not thread.is_alive()

    def _install_claude_wsl_worker(self, token: int) -> None:
        """后台线程：向 WSL 默认发行版注入 Claude Code hooks，完成后信号回主线程。"""
        ok, msg = ClaudeCodeMonitor.install_wsl_hooks(self.monitors["claude_wsl"].events_file)
        if token != self._install_token:
            log.info("WSL Claude hooks 安装结果已过期，丢弃")
            return
        try:
            self.install_finished.emit("claude_wsl", ok, msg, token)
        except RuntimeError:
            log.debug("WSL Claude hooks 安装完成但管理器已销毁，丢弃结果")

    def _warn_if_agent_absent(self, agent_key: str) -> None:
        """开启了联动但本机没装对应 Agent 时给用户提示（不然勾了永远没反应）。"""
        # 自定义 Agent：事件文件尚未出现时提示路径，避免"勾了没反应"的困惑
        mon = self.monitors.get(agent_key)
        if isinstance(mon, CustomAgentMonitor):
            if mon.events_file.exists() or not hasattr(self.win, "show_bubble"):
                return
            self.win.show_bubble(
                f"已开启 {self.agent_names.get(agent_key, agent_key)} 联动监听，"
                f"但事件文件还没出现——{mon.events_file} 有事件我才能感知到哦",
                duration_ms=6000,
            )
            return
        hints = {
            "cursor": ("Cursor", Path.home() / ".cursor" / "projects"),
            "opencode": ("OpenCode", Path.home() / ".local" / "share" / "opencode" / "opencode.db"),
        }
        item = hints.get(agent_key)
        if not item:
            return
        name, marker = item
        if not marker.exists() and hasattr(self.win, "show_bubble"):
            self.win.show_bubble(
                self._dialogue("agent.missing", f"已开启 {name} 联动监听，但没检测到本机安装 {name}——装了它我才能感知到哦", name=name),
                duration_ms=6000,
            )

    def _on_install_finished(self, agent_key: str, ok: bool, msg: str,
                             token: int | None = None) -> None:
        """安装完成：成功则正式开启联动，失败则提示。"""
        if self._shutdown:
            return
        if token is not None and self._install_pending.get(agent_key) != token:
            log.info("安装完成回调已过期，丢弃: %s", agent_key)
            return
        if token is not None:
            self._install_pending.pop(agent_key, None)
        # 目前只有 claude_wsl 走后台安装
        name = self.AGENT_NAMES.get(agent_key, agent_key)
        if ok:
            self._note_hooks_installed(agent_key)
            ag_cfg = dict(self.cfg.get("agent_link", {}))
            ag_cfg[agent_key] = True
            self.cfg.set("agent_link", ag_cfg)
            self.cfg.save()
            self.apply_config()
            text = f"{name} 联动已开启～"
        else:
            log.warning("%s hooks 配置失败: %s", name, msg)
            text = f"{name} 联动没开成：{msg}"
        if hasattr(self.win, "show_bubble"):
            self.win.show_bubble(text, duration_ms=4000 if ok else 6000)

    def _other_instances_enabled(self, agent_key: str) -> bool:
        """其他多开实例（含默认实例）是否也开着该 Agent 联动。
        hooks 是全局状态，别的实例还在用就不能卸。"""
        return other_instances_use_agent(self.cfg, agent_key)

    def set_enabled(self, agent_key: str, enabled: bool) -> bool:
        """开启或关闭指定 Agent 监视器（必要时弹出确认框）。

        返回 False 表示未生效（用户拒绝授权 / hooks 安装失败），调用方应回滚 UI 勾选态。"""
        if agent_key not in self.monitors:
            return False

        if enabled:
            # 针对需要注入 hooks 的 Agent 弹窗征求用户同意
            if agent_key == "claude":
                res = QMessageBox.question(
                    self.win if hasattr(self.win, "winId") else None,
                    "开启 Claude Code 联动",
                    "开启联动需要在 ~/.claude/settings.json 中配置事件 hooks，\n"
                    "用于在 Agent 干活时同步通知肥鱼播放对应动作。\n\n"
                    "是否允许注入 hooks 配置？（关闭联动时会自动移除）",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                )
                if res != QMessageBox.StandardButton.Yes:
                    return False
                if self.install_hooks_consented("claude") != "installed":
                    QMessageBox.warning(
                        self.win if hasattr(self.win, "winId") else None,
                        "开启 Claude Code 联动",
                        "hooks 配置写入失败，联动未开启。\n可查看日志了解详情。",
                    )
                    return False
            elif agent_key == "claude_wsl":
                res = QMessageBox.question(
                    self.win if hasattr(self.win, "winId") else None,
                    "开启 Claude Code (WSL) 联动",
                    "开启联动需要在 WSL 默认发行版的 ~/.claude/settings.json 中配置事件 hooks。\n"
                    "事件只写到本机肥鱼目录，内容仅有时间、事件名、会话 ID 和工具名。\n\n"
                    "是否允许注入 hooks 配置？（关闭联动时会自动移除）",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                )
                if res != QMessageBox.StandardButton.Yes:
                    return False
                self.install_hooks_consented("claude_wsl")      # 后台装；菜单先回弹，装完自动开启并气泡告知
                return False
        else:
            # 关闭联动时移除我们注入的内容（只删自己的，用户自有配置不碰）；其他多开实例仍在使用则保留。
            # hooked 通道由下面 apply_config 停监视器时顺带卸（在跑 → 停）；监视器本来就没在跑的，这里补一下。
            if agent_key in self._HOOKED_AGENTS and not self.monitors[agent_key]._running:
                self._uninstall_hooks(agent_key)

        ag_cfg = dict(self.cfg.get("agent_link", {}))
        ag_cfg[agent_key] = bool(enabled)
        self.cfg.set("agent_link", ag_cfg)
        self.cfg.save()
        self.apply_config()
        if enabled:
            self._warn_if_agent_absent(agent_key)
        return True

    def pause(self) -> None:
        """肥鱼隐藏时暂停所有监视器，丢弃待播联动动作，并取消所有完成确认计时器
        （否则隐藏期间计时器到期会在隐藏窗口上切动画/弹气泡）。"""
        for mon in self.monitors.values():
            mon.pause()
        if hasattr(self.win, "clear_pending_link_anim"):
            self.win.clear_pending_link_anim()
        for key in list(self._done_pending):
            self._cancel_done_check(key)
        self._sound_last_event.clear()

    def resume(self) -> None:
        """肥鱼恢复显示时恢复活动的监视器。"""
        for mon in self.monitors.values():
            mon.resume()

    def shutdown(self) -> None:
        """窗口销毁/角色切换时停止所有 monitor worker，且作废安装回调。"""
        self._shutdown = True
        self._install_pending.clear()
        self._install_token += 1
        for mon in self.monitors.values():
            mon.begin_stop()
        active = [
            mon for mon in self.monitors.values()
            if mon._worker is not None and mon._worker.is_alive()
        ]
        if active:
            deadline = time.monotonic() + BaseAgentMonitor._STOP_JOIN_TIMEOUT_S
            for mon in active:
                mon.finish_stop(deadline)
        # 停掉完成确认的单发定时器：下方会把 Python 持有的 manager 过继给 QApplication，
        # 对象将存活到进程退出——若不停表，滞留定时器会在后续无关时刻触发槽函数。
        for timer in self._done_pending.values():
            try:
                timer.stop()
            except RuntimeError:
                pass
        self._done_pending.clear()
        # parent=None（测试桩/多窗代理）时 C++ 对象是 Python 持有的：wrapper 经
        # 信号连接/闭包成环，只能等循环 GC——而 GC 可能在任意线程（含 monitor
        # worker 线程）触发，跨线程删除带 QTimer 子对象/信号连接的 QObject 会
        # 腐化 Qt 事件队列（CI Windows 在 conftest processEvents access
        # violation、macOS bus error 的根因）。过继给 QApplication（主线程、
        # 与进程同寿）后，C++ 侧不再随 wrapper 的 GC 删除，wrapper 何时何线程
        # 回收都只是空壳析构。真窗口场景由父链销毁在先，RuntimeError 兜底跳过。
        AgentLinkManager._adopt_to_app_for_gc(self)

    @staticmethod
    def _adopt_to_app_for_gc(obj: "AgentLinkManager") -> None:
        """把 parent=None（测试桩/多窗代理）的 C++ 对象过继给 QApplication。

        仅接管 Python 侧生命周期，不改变业务状态：过继后 wrapper 在任何线程
        被循环 GC 回收时，C++ 侧都只是空壳析构，不会跨线程删除带 QTimer
        子对象/信号连接的 QObject（CI Windows interpreter 退出 access
        violation、macOS bus error 的根因，见 shutdown 注释）。真窗口场景由
        父链销毁在先，RuntimeError 兜底跳过。
        """
        try:
            app = QCoreApplication.instance()
            if obj.parent() is None and app is not None and obj.thread() is app.thread():
                obj.setParent(app)
        except RuntimeError:
            pass

    @classmethod
    def _shutdown_live_for_tests(cls) -> None:
        """收口未由测试显式持有的管理器，避免监视器 worker 跨用例存活。"""
        for manager in tuple(_LIVE_AGENT_LINK_MANAGERS):
            try:
                manager.shutdown()
            except Exception:
                log.debug("测试收口 AgentLinkManager 失败", exc_info=True)

    def _gen_current(self, agent_key: str, gen: int) -> bool:
        mon = self.monitors.get(agent_key)
        return mon is not None and gen == mon._emit_gen

    def _on_agent_state_event(self, event: AgentEvent) -> None:
        self._on_agent_state(event.agent, event.state, event.gen)

    def _on_agent_activity_event(self, event: AgentEvent) -> None:
        self._on_agent_activity(event.agent, event.tool, event.gen)

    def _on_agent_state(self, agent_key: str, state: str, gen: int = 0) -> None:
        """接收 Agent 状态变更并调度肥鱼动作/气泡（带去抖与节流）。"""
        if not self._gen_current(agent_key, gen):
            return
        # 兜底：该 agent 已回待机（任务结束）但审批/问题还没收到 resolved → 交互必然失效。
        # 放在可见性判断之前：窗口隐藏期间也要清 pending，避免恢复显示时挂出陈旧气泡。
        if state in ("idle", "sleeping"):
            # 改为按交互 id 遍历清理（同一 agent 可能有多个并发审批/问题）
            for iid in [i for i, v in self._pending_interactions.items()
                        if v.get("agent_key") == agent_key]:
                item = self._pending_interactions.pop(iid, None)
                if item is None:
                    continue
                alert_id = item.get("alert_id", "")
                if alert_id and hasattr(self.win, "resolve_alert"):
                    self.win.resolve_alert(alert_id)
                elif hasattr(self.win, "hide_bubble"):
                    self.win.hide_bubble()

        # 肥鱼隐藏：动画/声音不呈现，但状态簿记（_last_raw / 成本 / 完成确认
        # 调度）照常推进——岛反馈面可用时气泡经 _show_link_bubble 改道灵动岛
        # （无注入时维持丢弃）。此前整段 return 会连簿记一起丢，隐藏期间
        # start/done 反馈气泡全部消失（岛反馈面引入后用户实测）。
        hidden = not hasattr(self.win, "isVisible") or not self.win.isVisible()

        mark = getattr(self.win, "mark_activity", None)
        if callable(mark) and not hidden:
            mark()

        now = self._clock()
        # --- 原始状态流（绕开去抖/节流）：busy→idle 完成检测 ---
        # 不能用 _last_applied 判定完成——节流会丢掉紧跟的 idle，导致完成通知丢失。
        prev_raw = self._last_raw.get(agent_key)
        self._last_raw[agent_key] = state
        if state in self._BUSY_STATES and prev_raw not in self._BUSY_STATES:
            if not hidden:
                self._emit_sound("start", agent_key)
        elif state == "error" and prev_raw != "error":
            if not hidden:
                self._emit_sound("error", agent_key)
        if state in self._BUSY_STATES:
            self._cancel_done_check(agent_key)
            self._saw_alert.discard(agent_key)
            if prev_raw != "error":
                self._saw_error.discard(agent_key)
        elif state in ("attention", "error") and prev_raw in self._BUSY_STATES:
            self._saw_alert.add(agent_key)
            if state == "error":
                self._saw_error.add(agent_key)
            # Claude 的回合结束信号是 Stop→attention 而非 idle：busy 后的
            # attention/error 同样进入完成确认（800ms 内回忙则取消——例如
            # SubagentStop 后主 Agent 继续干活、工具报错后重试）。
            self._schedule_done_check(agent_key)
        elif state in ("idle", "sleeping") and prev_raw in self._BUSY_STATES:
            # working/thinking → idle：疑似任务完成，800ms 稳定确认
            # （过滤 working→idle→working 抖动；确认期间回忙则取消）
            self._schedule_done_check(agent_key)

        # 去抖：同一 Agent 连续相同状态只生效第一次
        last = self._last_applied.get(agent_key)
        if last is not None and last[0] == state:
            return
        # 节流：同一 Agent 两次动作/气泡切换最小间隔
        if last is not None and (now - last[1]) < self._min_interval:
            return
        self._last_applied[agent_key] = (state, now)

        log.debug("Agent 状态变更 [%s]: %s", agent_key, state)

        # 状态 -> 肥鱼行为映射（手册 §8.2）
        if state in ("thinking", "working"):
            # busy 动作池轮换（写代码/吃Token 为主，每第 3 次插播短摸鱼），
            # 经 request_link_anim 平滑衔接：正在播的一次性动作不被打断。
            # 隐藏中不切动画（零功耗语义），气泡仍经改道上岛。
            anim = self._next_link_anim_rotation()
            if anim and not hidden and hasattr(self.win, "request_link_anim"):
                self.win.request_link_anim(anim)
            self._maybe_notify_start(agent_key, prev_raw, state)
        elif state == "attention":
            # busy 后的 attention（如 Claude Stop=回合结束）由完成确认流程接管，
            # 避免「需要看一眼」和「完成通知」双气泡；独立出现的才立即提醒
            if prev_raw not in self._BUSY_STATES:
                name = self.AGENT_NAMES.get(agent_key, agent_key)
                self._show_link_bubble(self._dialogue("agent.attention", "主人，Agent 这边需要你看一眼～", agent_key=agent_key, name=name), important=True, agent_key=agent_key)
        elif state == "error":
            if prev_raw not in self._BUSY_STATES:
                name = self.AGENT_NAMES.get(agent_key, agent_key)
                self._show_link_bubble(self._dialogue("agent.error", "Agent 执行好像遇到报错了…", agent_key=agent_key, name=name), important=True, agent_key=agent_key)
        elif state in ("sleeping", "idle"):
            # 回到待机：一次性动作播完自然回，待机/移动中立即回（隐藏中不切）
            if not hidden:
                if hasattr(self.win, "request_link_idle"):
                    self.win.request_link_idle()
                elif hasattr(self.win, "switch_clip") and getattr(self.win, "idles", None):
                    self.win.switch_clip(self.win.idles[0])

    # ------------------------------------------------------------------
    # 联动动作池（写代码/吃Token 交替为主，每第 3 次插播短摸鱼）
    # ------------------------------------------------------------------
    _LINK_MAIN = ("写代码", "吃Token")
    _LINK_BREAK = ("轻快记录", "漂浮踏步")
    _LINK_MAIN_KEYWORDS = ("代码", "工作", "写", "打字", "敲")
    _LINK_BREAK_KEYWORDS = ("记录", "踏步", "伸懒腰")

    def any_busy(self) -> bool:
        """Return whether an enabled monitor currently reports active work.

        ``_last_raw`` intentionally keeps the latest state after a monitor is
        stopped, so it must be paired with the monitor lifecycle flag here.
        Using ``is_running()`` would incorrectly treat a paused monitor as
        disabled; ``_running`` is the lifecycle state used by ``apply_config``
        and is therefore the authoritative check for the idle-FPS gate.
        """
        return any(
            bool(getattr(monitor, "_running", False))
            and self._last_raw.get(agent_key) in self._BUSY_STATES
            for agent_key, monitor in self.monitors.items()
        )

    def _next_link_anim_rotation(self) -> str | None:
        """下一个联动动作：主动作严格交替；每第 3 次插播摸鱼（独立节奏）。"""
        acts = list(getattr(self.win, "cats", {}).get("acts", []) or [])
        main = [a for a in self._LINK_MAIN if a in acts]
        brk = [a for a in self._LINK_BREAK if a in acts]
        # 不同角色包的动作名不统一：精确名缺失时按语义关键词回退。
        if not main:
            main = [a for a in acts if any(k in a for k in self._LINK_MAIN_KEYWORDS)]
        if not brk:
            brk = [a for a in acts if any(k in a for k in self._LINK_BREAK_KEYWORDS)]
        # 角色包至少有一个动作时，确保 Agent 忙碌期间始终有可见反馈。
        if not main and not brk:
            main = acts
        if not main and not brk:
            return None
        self._link_seq += 1
        if brk and self._link_seq % 3 == 0:
            return brk[(self._link_seq // 3 - 1) % len(brk)]
        if main:
            return main[(self._link_seq - 1) % len(main)]
        return brk[(self._link_seq - 1) % len(brk)]

    def _next_busy_anim(self) -> str | None:
        """window 动画结束回调用：仍有 Agent 在忙 → 下一个联动动作；否则 None。
        全员空闲时重置轮换计数——下一个任务从「写代码」重新开始。"""
        if any(s in self._BUSY_STATES for s in self._last_raw.values()):
            return self._next_link_anim_rotation()
        self._link_seq = 0
        return None


    # ------------------------------------------------------------------
    # 联动气泡（开始干活可选 / 任务完成通知）
    # ------------------------------------------------------------------

    def _remember_dialogue_record(self, agent_key: str, record: object) -> None:
        """Expose the latest upstream record to phrase templates."""
        if not isinstance(record, dict):
            return
        context = dict(record)
        context.setdefault("agent_key", agent_key)
        context.setdefault("agent", agent_key)
        context.setdefault("agent_name", self.agent_names.get(agent_key, agent_key))
        self._dialogue_context = context
        session_id = str(record.get("sessionId") or "").strip()
        if session_id:
            self._last_session_id[agent_key] = session_id
        if str(context.get("tool") or "").strip() or str(context.get("event") or "") == "tool/call":
            self._last_tool_records[agent_key] = context

    def _bubble_origin(self, agent_key: str, session_id: str = "") -> dict | None:
        """消息记录用的来源：这条气泡属于哪个通道 / 会话（``{"agent", "session_id", "name"}``）。

        ``session_id`` 给了就用它；没给就取该通道最近一条记录的会话（触发这条气泡的那条）。
        没有 agent_key（全局场景）→ None，记成大肥鱼自己的消息。
        """
        if not agent_key:
            return None
        session_id = str(session_id or "").strip() or self._last_session_id.get(agent_key, "")
        return {"agent": agent_key, "session_id": session_id, "name": self.agent_names.get(agent_key, agent_key)}

    def _win_show_bubble(self, text: str, duration_ms: int, origin: dict | None) -> None:
        """``win.show_bubble`` 带来源；旧桩 / 窄签名的窗不认 ``origin`` 就不带。"""
        try:
            self.win.show_bubble(text, duration_ms=duration_ms, origin=origin)
        except TypeError:
            self.win.show_bubble(text, duration_ms=duration_ms)

    def _dialogue(self, key: str, fallback: str, *, agent_key: str = "", **values) -> str:
        """Render an event with explicit aliases plus latest upstream fields.

        ``agent_key``（默认 ""=非 Agent/全局场景）用于统一预设路由：
        custom 模式下按 ``agents[agent_key][key] → global[key] → 内置`` 取文案；
        传空时只读 global（兼容旧单层自定义台词）。
        """
        merged = dict(self._dialogue_context)
        merged.update(values)
        # 条件参数（CONDITIONAL_PARAMETERS）：上游未提供/为空/为 null 时渲染端
        # 自动隐藏对应占位符，不原样露出 {xxx}。LEGACY_HIDDEN_PARAMETERS 是
        # 减法退役字段（command/argsKey/reasons）的全局兜底：旧自定义台词里的
        # 这些占位符在任何事件下都隐藏。
        autohide = tuple(CONDITIONAL_PARAMETERS.get(key, ())) + LEGACY_HIDDEN_PARAMETERS
        mode = str(self.cfg.get("dialogue_mode", "legacy") or "legacy")
        if mode == "custom":
            return self._phrase_picker.custom_for_agent(self.cfg.get("dialogue_phrases", {}), agent_key, key,
                                                        fallback, autohide=autohide, **merged)
        return self._phrase_picker.get(mode, key, fallback, autohide=autohide, **merged)

    def _session_conditional(self, record: dict) -> dict[str, str]:
        """从记录提取条件会话字段（缺失/为空不注入，渲染端自动隐藏占位符）。

        返回 sessionName（会话名）/ projectName（项目名）/ label（会话标签），
        三者语义独立：sessionName 只取会话自己的名字，绝不拼进 projectName。
        注意 label 同名双义：activity.*/approval.tool 的 label 是工具标签，
        由调用点显式传入——那些调用点不要用本方法返回值覆盖 label。
        """
        record = record if isinstance(record, dict) else {}
        vals: dict[str, str] = {}
        for field in ("projectName", "sessionName", "label"):
            value = str(record.get(field) or "").strip()
            if value:
                vals[field] = value
        return vals

    def _thinking_text(self, agent_key: str) -> str:
        """thinking 气泡文案：统一预设 agents delta/global > 旧 per-Agent 自定义 > 内置默认。"""
        agent_cfg = self.cfg.get("agent_link", {})
        name = self.agent_names.get(
            agent_key,
            self.AGENT_NAMES.get(agent_key, agent_key),
        )

        # 1) 统一预设（dialogue_mode=custom 且配置了 agents/global 时优先）
        mode = str(self.cfg.get("dialogue_mode", "legacy") or "legacy")
        if mode == "custom":
            preset = self.cfg.get("dialogue_phrases", {})
            if isinstance(preset, dict) and ("global" in preset or "agents" in preset):
                custom = self._phrase_picker.custom_for_agent(
                    preset, agent_key, "thinking", "",
                    name=name,
                )
                if custom:
                    return custom

        # 2) 旧 per-Agent / 全局自定义（agent_link.thinking_texts / thinking_text）
        custom = (agent_cfg.get("thinking_texts") or {}).get(agent_key, "").strip()
        if not custom:
            custom = str(agent_cfg.get("thinking_text", "") or "").strip()
        if custom:
            return custom.replace("{name}", name)

        return self._dialogue(
            "thinking",
            f"{name} 正在深度烧烤……",
            agent_key=agent_key,
            name=name,
        )

    def _maybe_notify_start(self, agent_key: str, prev_raw: str | None, state: str = "working") -> None:
        """开始干活气泡：仅「非 busy → busy」时提示（thinking↔working 互跳不弹）。
        低优先级：气泡位被占时直接丢弃。thinking 状态用更有趣的文案。"""
        if prev_raw in self._BUSY_STATES:
            return
        name = self.agent_names.get(agent_key, agent_key)
        if state == "thinking":
            self._show_link_bubble(self._thinking_text(agent_key), important=False, duration_ms=3000, agent_key=agent_key)
        else:
            self._show_link_bubble(
                self._dialogue("start", f"{name} 开始干活啦～", agent_key=agent_key, name=name),
                important=False, duration_ms=3000, agent_key=agent_key,
            )

    def _on_agent_activity(self, agent_key: str, tool: str, gen: int = 0) -> None:
        """过程汇报气泡（可选，默认关）：「Claude Code 正在读文件…」这类。
        白名单工具映射 + 三重限流（同 Agent 10s / 同文案 60s / 全局 8s）。"""
        if not self._gen_current(agent_key, gen):
            return
        mark = getattr(self.win, "mark_activity", None)
        if callable(mark):
            mark()
        label = self.TOOL_LABELS.get(str(tool).strip().lower(), self._UNKNOWN_TOOL_LABEL)
        now = self._clock()
        last = self._last_activity.get(agent_key)
        if last is not None:
            if last[0] == label and now - last[1] < self._ACTIVITY_SAME_LABEL:
                return
            if now - last[1] < self._ACTIVITY_MIN_INTERVAL:
                return
        if now - self._activity_global_last < self._ACTIVITY_GLOBAL_MIN:
            return
        self._last_activity[agent_key] = (label, now)
        self._activity_global_last = now
        name = self.agent_names.get(agent_key, agent_key)
        # 低优先级：气泡位被占直接丢弃，不与重要气泡竞争
        tool_key = str(tool).strip().lower()
        if tool_key in {"read", "read_page"}:
            key = "activity.read"
        elif tool_key in {"grep", "glob", "search", "websearch", "web_search", "webfetch", "fetch", "browser", "web_fetch"}:
            key = "activity.search"
        elif tool_key in {"edit", "write", "notebookedit"}:
            key = "activity.edit"
        elif tool_key in {"bash", "shell", "pwsh", "powershell"}:
            key = "activity.run"
        else:
            key = "activity.default"
        # tool 信号与 tool/call 记录同轮到达（监视器 _poll 先发 raw_record 再发
        # activity），按 agent 取最近一条工具记录，把 callId/step 显式
        # 送进气泡；缺失的字段不传，占位符保持原样（不注入空串撑脏文案）。
        tool_record = self._last_tool_records.get(agent_key) or {}
        # tool/call 记录字段：callId/step + 会话字段（缺失不注入，渲染端自动隐藏
        # 占位符）。脱敏口径：不注入 command/argsKey 明文。
        # target/ok 不在 tool/call 记录里，不读取。
        # label 同名双义：activity 的 label=工具标签，须后写覆盖会话标签。
        values: dict[str, Any] = dict(self._session_conditional(tool_record))
        for field in ("callId", "step"):
            value = tool_record.get(field)
            if value not in (None, ""):
                values[field] = value
        values["name"] = name
        values["tool"] = str(tool).strip()
        values["label"] = label
        # 源头截断：用户自定义文案模板可能很长，过程汇报气泡只做
        # 一句提示，超过 _ACTIVITY_TEXT_LIMIT 字就截断加「…」（不进分页/滚动）。
        text = truncate_bubble_text(
            self._dialogue(key, f"{name} {label}…", agent_key=agent_key, **values),
            self._ACTIVITY_TEXT_LIMIT,
        )
        self._show_link_bubble(text, important=False, duration_ms=2600, agent_key=agent_key, record=False)

    def _on_approval_request(self, agent_key: str, payload: dict) -> None:
        """审批请求提醒：一直挂到审批结束的纯提示气泡（减法后无代点按钮）。

        只登记**具备可关联身份**的审批（rpcId / approvalId / requestId / callId
        任一非空）：这类记录能与其 approval/resolved 配对精确关闭。

        无任何稳定身份的记录无法与 resolved 配对，创建 sticky 弹窗必然无法关闭——直接忽略。

        脱敏口径：气泡只提示「有审批等你决定」，不显示被审批的命令。"""
        payload = payload if isinstance(payload, dict) else {}
        # 可关联身份门禁：无 rpcId/approvalId/requestId/callId 一律不弹窗。
        if not (payload.get("rpcId") or payload.get("approvalId")
                or payload.get("requestId") or payload.get("callId")):
            log.debug("approval/request 缺可关联身份，忽略（不弹窗）: %s", str(payload)[:200])
            return
        # 「等批准」提示音：和 start / done / error 同一条漏斗（总开关、各时刻开关、全局冷却），肥鱼隐藏时不出声。
        # Claude Code 的 Notification(permission_prompt) 和自定义 Agent 的 approval/request 都走到这里。
        if hasattr(self.win, "isVisible") and self.win.isVisible():
            self._emit_sound("attention", agent_key)
        name = self.AGENT_NAMES.get(agent_key, agent_key)
        tool = str(payload.get("toolName") or payload.get("tool") or "").strip()
        session_id = str(payload.get("sessionId") or "")
        # 条件会话字段 + 原始工具名（缺失不注入，渲染端自动隐藏占位符）
        conditional = self._session_conditional(payload)
        if tool:
            conditional["toolName"] = tool
        tool_lower = tool.lower()
        label = self.TOOL_LABELS.get(tool_lower, "")
        if label:
            text = self._dialogue(
                "approval.tool", f"{name} 在请求审批：{label}，去它那边处理一下～",
                label=label, name=name, **conditional,
            )
        elif tool:
            text = self._dialogue("approval.tool", f"{name} 有审批等你决定（{tool}），去它那边处理一下～",
                                  label=tool, name=name, **conditional)
        else:
            text = self._dialogue("approval.generic", f"{name} 有审批等你决定，去它那边处理一下～",
                                  name=name, **conditional)
        self._register_interaction(
            agent_key, kind="approval", text=text, tool=tool,
            rpc_id=payload.get("rpcId"),
            approval_id=payload.get("approvalId"),
            request_id=payload.get("requestId"),
            # callId 是审批收尾的精确身份：登记端必须存下，_on_approval_resolved 的 callId 分支才能配对关闭。
            call_id=payload.get("callId"),
            session_id=session_id,
        )

    def _on_question_request(self, agent_key: str, payload: dict) -> None:
        """用户问题（ask_user_question）阻塞交互：与审批同待遇的常驻纯提示气泡
        （不能在气泡里直接回答，要到 Agent 那边去答）。

        只登记**具备可关联身份**的问题（rpcId 或 callId 任一非空），靠它与
        question/resolved 配对精确关闭；两者皆无的记录无法可靠关闭，直接忽略。"""
        payload = payload if isinstance(payload, dict) else {}
        # 可关联身份门禁：rpcId 或 callId（tool/call 兜底）任一非空才登记。
        if not (payload.get("rpcId") or payload.get("callId")):
            log.debug("question/requested 缺可关联身份，忽略（不弹窗）: %s", str(payload)[:200])
            return
        name = self.AGENT_NAMES.get(agent_key, agent_key)
        questions = payload.get("questions") or []
        if not isinstance(questions, list):
            questions = []
        session_id = str(payload.get("sessionId") or "")
        conditional = self._session_conditional(payload)
        self._register_interaction(
            agent_key, kind="question", text=self._question_text(name, questions, conditional=conditional),
            questions=questions,
            rpc_id=payload.get("rpcId"),
            call_id=payload.get("callId"),
            session_id=session_id,
        )

    def _question_text(self, name: str, questions: list, *, conditional: dict | None = None) -> str:
        """把 questions 载荷排版成气泡文案（单行紧凑）。

        泡泡是图片气泡：normalize_bubble_text 会把换行折叠成空格，且 sticky 只
        显示第一页——所以选项用「 / 」内联拼接而非强行多行，保证「常驻问题弹窗」
        在小气泡里完整可见。"""
        conditional = conditional or {}
        if not questions:
            return self._dialogue("question.empty", f"{name} 在等你回答一个问题，快去看一下～",
                                  name=name, **conditional)
        if len(questions) > 1:
            return self._dialogue("question.many", f"{name} 有 {len(questions)} 个问题等你回答，快去看一下～",
                                  count=len(questions), name=name, **conditional)
        q = questions[0]
        if not isinstance(q, dict):
            q = {}
        body = str(q.get("question") or "（问题）")
        header = str(q.get("header") or "").strip()
        if header:
            body = f"{header}：{body}"
        opts = q.get("options") or []
        labels = []
        for o in opts:
            label = str(o.get("label") or "") if isinstance(o, dict) else str(o)
            if label:
                labels.append(label)
        multi = "（可多选）" if q.get("multiSelect") else ""
        if labels:
            return f"{name} 在问你：{body}（{' / '.join(labels)}）{multi}去它那边选一下～"
        if multi:
            return f"{name} 在问你：{body}（可多选）去它那边选一下～"
        return self._dialogue(
            "question.one",
            f"{name} 在问你：{body}，要你输入文字回答，去它那边看一下～",
            body=body, name=name, **conditional,
        )

    def _interaction_key(self, agent_key: str, kind: str, rpc_id) -> str:
        """生成稳定交互 id：有 rpcId 用 rpcId（同一审批/问题的稳定标识），
        无 rpcId（旧路径降级提示）用 agent+kind+本地序号保证唯一。"""
        if rpc_id:
            return f"{kind}:{rpc_id}"
        self._interaction_seq += 1
        return f"{kind}:{agent_key}:hint{self._interaction_seq}"

    def _register_interaction(self, agent_key: str, *, kind: str, text: str, **extra) -> str | None:
        """统一登记一条阻塞型交互：进 pending + 打 alert 标记 + 挂常驻气泡。

        返回该交互的稳定 interaction_id（resolve 按它精确定位）。

        - **同一 agent 的多个审批/问题各自独立存储**（按 interaction_id），
          不再以 agent_key 为键互相覆盖——resolved 按 id 精确绑定，
          绝不错关闭其他并发的审批。
        """
        iid = self._interaction_key(agent_key, kind, extra.get("rpc_id"))
        rpc_id = extra.get("rpc_id")
        # An rpcId is normally globally unique, but isolate malformed or
        # concurrent transports that reuse it across sessions.
        if iid in self._pending_interactions and rpc_id:
            iid = f"{iid}:{str(extra.get('session_id') or '')}"
        alert_id = f"interaction:{iid}"
        self._pending_interactions[iid] = {
            "kind": kind, "text": text, "alert_id": alert_id,
            "agent_key": agent_key, **extra,
        }
        # 交互打断算"需要主人看一眼"：任务完成后不误说"干完活啦"
        self._saw_alert.add(agent_key)
        # 常驻气泡：不自动消失，等 resolved / 离线 / 空闲再收尾
        self._show_interaction_bubble(iid)
        return iid

    def _on_approval_resolved(self, agent_key: str, payload: dict | None = None) -> None:
        """审批结束（approval/resolved 帧带 rpcId/approvalId，或旧路径
        approval/decided 无 id）：按 id 精确关闭对应交互记录。

        并发多个审批时，带 id 的 resolved 帧只关闭自己那一条。**带 id 但
        未匹配到任何 pending 的帧是陈旧的已解决帧**——绝不能回退去关闭
        其他 pending 审批。
        兜底仅用于无任何 id 的旧路径 approval/decided（单 pending 时关闭）。"""
        payload = payload if isinstance(payload, dict) else {}
        call_id = payload.get("callId")
        if call_id:
            call_id = str(call_id)
            for iid, item in self._pending_interactions.items():
                if (item.get("kind") == "approval"
                        and str(item.get("call_id") or "") == call_id):
                    self._resolve_interaction(iid)
                    return
            return  # 带 callId 但未匹配：陈旧已解决帧，不动其他审批
        rpc_id = payload.get("rpcId")
        approval_id = payload.get("approvalId")
        if rpc_id:
            for iid, item in self._pending_interactions.items():
                if item.get("kind") == "approval" and item.get("rpc_id") == rpc_id:
                    self._resolve_interaction(iid)
                    return
            return  # 带 id 但未匹配：陈旧已解决帧，不动其他审批
        if approval_id:
            for iid, item in self._pending_interactions.items():
                if item.get("kind") == "approval" and item.get("approval_id") == approval_id:
                    self._resolve_interaction(iid)
                    return
            return  # 同上：带 approvalId 未匹配即陈旧帧，不兜底
        # 无 id 的旧路径 approval/decided：只对「无 rpc_id 的纯提示」兜底关闭。
        # 带 rpc_id 的审批由同 id 的 approval/resolved 帧精确关闭——若这里
        # 对它们兜底，回发的 A 的 decided（无 id）会把还在等待的 B 误关
        # （表现为第二个弹窗延迟 0.5~1s 后自动消失）。
        candidates = [iid for iid, item in self._pending_interactions.items()
                      if item.get("kind") == "approval" and item.get("agent_key") == agent_key
                      and not item.get("rpc_id")]
        if len(candidates) == 1:
            self._resolve_interaction(candidates[0])

    def _on_question_resolved(self, agent_key: str, payload: dict | None = None) -> None:
        """问题结束（question/resolved）：按 rpcId/callId 精确关闭对应交互记录。

        与审批同理：带 id 的 resolved 帧只关闭自己那一条；带 id 但未匹配的
        帧是陈旧已解决帧，绝不回退关闭其他 pending 问题；兜底（无 id 的旧
        路径）仅对无 rpc_id 的纯提示问题生效。"""
        payload = payload if isinstance(payload, dict) else {}
        call_id = payload.get("callId")
        if call_id:
            call_id = str(call_id)
            session_id = str(payload.get("sessionId") or "")
            for iid, item in self._pending_interactions.items():
                if (item.get("kind") == "question"
                        and str(item.get("call_id") or "") == call_id
                        and (not session_id or str(item.get("session_id") or "") == session_id)):
                    self._resolve_interaction(iid)
                    return
            return  # 带 callId 但未匹配：陈旧已解决帧，不动其他问题
        rpc_id = payload.get("rpcId")
        if rpc_id:
            session_id = str(payload.get("sessionId") or "")
            for iid, item in self._pending_interactions.items():
                if (item.get("kind") == "question" and str(item.get("rpc_id") or "") == str(rpc_id)
                        and (not session_id or str(item.get("session_id") or "") == session_id)):
                    self._resolve_interaction(iid)
                    return
            return  # 带 id 但未匹配：陈旧已解决帧，不动其他问题
        candidates = [iid for iid, item in self._pending_interactions.items()
                      if item.get("kind") == "question" and item.get("agent_key") == agent_key
                      and not item.get("rpc_id")]
        if len(candidates) == 1:
            self._resolve_interaction(candidates[0])

    def _resolve_interaction(self, interaction_id: str) -> None:
        """阻塞型交互结束：按 interaction_id 精确清掉该条记录，并让提醒队列自然推进。

        注意：队列（window.show_alert）自己会逐条展示，这里用 resolve_alert
        按 alert_id 精确定位关闭，避免 hide_bubble 误关其他 agent/其他并发审批
        的提醒。"""
        item = self._pending_interactions.pop(interaction_id, None)
        if item is None:
            return
        alert_id = item.get("alert_id", "")
        if alert_id and hasattr(self.win, "resolve_alert"):
            self.win.resolve_alert(alert_id)
        elif hasattr(self.win, "hide_bubble"):
            self.win.hide_bubble()

    def pending_interactions_for(self, agent_key: str) -> dict[str, dict]:
        """返回该 agent 的全部 pending 交互（interaction_id → item）。

        同一 agent 可同时存在多条阻塞交互（多个并发审批/问题），以稳定
        interaction_id 索引；本方法供上层/测试按 agent 检索。"""
        return {iid: item for iid, item in self._pending_interactions.items()
                if item.get("agent_key") == agent_key}

    def _show_interaction_bubble(self, interaction_id: str) -> None:
        """把某条 pending 阻塞交互以 sticky 气泡挂上（纯提示，无按钮）。

        走提醒消息队列（show_alert）：审批/问题入队后一次只展示一个，
        队列非空时其他弹窗不覆盖；resolved 时经 resolve_alert 弹下一条。
        以 interaction_id 精确定位，保证并发审批各自的气泡互不干扰。"""
        pending = self._pending_interactions.get(interaction_id)
        if not pending:
            return
        if not hasattr(self.win, "show_alert"):
            if hasattr(self.win, "show_bubble"):
                # 旧桩/无 show_alert 的窗口：退化为普通气泡，绝不因签名差异崩溃
                try:
                    self.win.show_bubble(pending["text"], sticky=True)
                except TypeError:
                    self.win.show_bubble(pending["text"])
            return
        self._show_alert_compat(
            pending["text"], subtitle="", sticky=True,
            alert_id=pending.get("alert_id", ""), priority=0, alert_type=pending.get("kind", "approval"),
            origin=self._bubble_origin(str(pending.get("agent_key") or ""), str(pending.get("session_id") or "")),
        )

    def _show_alert_compat(self, text: str, **kwargs) -> None:
        """Use enriched alert metadata while remaining compatible with test/old windows."""
        try:
            self.win.show_alert(text, **kwargs)
        except TypeError:
            legacy = dict(kwargs)
            for key in ("priority", "alert_type", "metadata", "origin"):
                legacy.pop(key, None)
            self.win.show_alert(text, **legacy)

    def _on_session_done(self, agent_key: str, payload: dict | None = None) -> None:
        """多会话 Agent 的一个会话收工，但同 Agent 还有别的会话在忙。

        只弹一条完成提示：Agent 级状态仍是忙，所以不切待机动画、不动 ``_last_raw``
        （最后一个会话收工时走的才是 ``_fire_done`` 那条完整路径）。与完成气泡共用
        冷却，两个会话前后脚收工不连弹两条。"""
        now = self._clock()
        if now - self._done_cooldown.get(agent_key, 0.0) < self._DONE_COOLDOWN_S:
            return
        self._done_cooldown[agent_key] = now
        hidden = not hasattr(self.win, "isVisible") or not self.win.isVisible()
        if not hidden:
            self._emit_sound("done", agent_key)
        name = self.agent_names.get(agent_key, agent_key)
        self._show_link_bubble(
            self._dialogue("done.attention", f"{name} 那边停了，结果怎么样要主人自己看一眼哦",
                           agent_key=agent_key, name=name),
            important=True, agent_key=agent_key,
        )

    def _schedule_done_check(self, agent_key: str) -> None:
        self._cancel_done_check(agent_key)
        timer = QTimer(self)
        timer.setSingleShot(True)
        timer.setInterval(self._DONE_CONFIRM_MS)
        timer.timeout.connect(lambda k=agent_key: self._fire_done(k))
        self._done_pending[agent_key] = timer
        timer.start()

    def _cancel_done_check(self, agent_key: str) -> None:
        timer = self._done_pending.pop(agent_key, None)
        if timer is not None:
            timer.stop()
            timer.deleteLater()

    def _fire_done(self, agent_key: str) -> None:
        """800ms 稳定确认到期：期间回忙则不算完成；配置/冷却在弹出前再查。"""
        # 定时器自己到期：取消路径（_cancel_done_check）已 stop + deleteLater，
        # 这条路径同样必须回收——否则每轮留一个已停表 QObject 在 manager 子对象表里
        # （长跑进程按回合数线性增长）。
        timer = self._done_pending.pop(agent_key, None)
        if timer is not None:
            timer.stop()
            timer.deleteLater()
        # 隐藏中：不切动画不出声，气泡改道灵动岛反馈面（岛反馈面可用时；
        # pause_agent_link_for_hide 让监视器隐藏期保持运行，本兜底必须感知，
        # 否则 done 气泡在隐藏期被静默吞掉）。
        hidden = not hasattr(self.win, "isVisible") or not self.win.isVisible()
        if self._last_raw.get(agent_key) in self._BUSY_STATES:
            return
        if not hidden and agent_key not in self._saw_error:
            self._emit_sound("done", agent_key)
        now = self._clock()
        if now - self._done_cooldown.get(agent_key, 0.0) < self._DONE_COOLDOWN_S:
            return
        self._done_cooldown[agent_key] = now
        name = self.agent_names.get(agent_key, agent_key)
        if agent_key in self._saw_alert:
            # busy 期间出现过 attention/error：不暗示"成功完成"
            text = self._dialogue("done.attention", f"{name} 那边停了，结果怎么样要主人自己看一眼哦", agent_key=agent_key, name=name)
        else:
            text = self._dialogue("done.success", f"{name} 干完活啦，去看看成果吧～", agent_key=agent_key, name=name)
        self._saw_alert.discard(agent_key)
        if hidden:
            # 隐藏中：不切待机动画；气泡改道灵动岛反馈面（_show_link_bubble
            # 内置改道；岛反馈面不可用时丢弃）。
            from . import window_alerts as _window_alerts

            _window_alerts.redirect_hidden_bubble(self.win, text, duration_ms=4500)
            return
        # 恢复待机动画：Claude 回合结束没有 idle 事件，不靠这步会一直停在干活动作。
        # 仅当没有其他 Agent 仍在忙时恢复（避免 A 完成顶掉 B 的工作动画）。
        # 必须走 request_link_idle（它会清 _link_anim_current 并尊重一次性动作），
        # 不能裸 _switch——否则残留的 link 状态会把以后的普通同名动作劫持进联动链。
        if not any(k != agent_key and s in self._BUSY_STATES
                   for k, s in self._last_raw.items()):
            if hasattr(self.win, "request_link_idle"):
                self.win.request_link_idle()
            elif hasattr(self.win, "switch_clip") and getattr(self.win, "idles", None):
                self.win.switch_clip(self.win.idles[0])
            self._last_applied[agent_key] = ("idle", now)
        self._show_link_bubble(text, important=True, agent_key=agent_key)

    # ------------------------------------------------------------ 本轮消费

    def _emit_sound(self, event_name: str, agent_key: str) -> None:
        """播放 Agent 生命周期音效；所有 Agent 共用一组全局冷却。

        四个时刻：``start``（某 Agent 从不忙到忙）、``attention``（有审批等用户决定，见 ``_on_approval_request``）、
        ``done``（忙后 800 ms 稳定不忙且本周期没出过错，Claude 的 Stop 也算）、``error``。每个时刻各有
        ``sound_<时刻>_enabled`` / ``sound_<时刻>_path``；总开关 ``sound_enabled``；配置在配置全景「会话提示音」里改。"""
        agent_cfg = self.cfg.get("agent_link", {})
        if not agent_cfg.get("sound_enabled", False):
            return
        if not agent_cfg.get(f"sound_{event_name}_enabled", True):
            return
        path_value = str(agent_cfg.get(f"sound_{event_name}_path", "") or "").strip()
        if not path_value:
            return
        path = resolve_builtin_sound(path_value) if path_value.startswith("builtin:") else Path(path_value).expanduser()
        if path is None or not path.is_file():
            return
        now = self._clock()
        cooldown = max(0.0, float(agent_cfg.get("sound_cooldown_seconds", 2.0)))
        if now - self._sound_last_at.get("global", float("-inf")) < cooldown:
            return
        last_event = self._sound_last_event.get(agent_key)
        if last_event is not None and last_event[0] == event_name and now == last_event[1]:
            return
        self._sound_last_at["global"] = now
        self._sound_last_event[agent_key] = (event_name, now)
        log.info("播放联动音效 event=%s agent=%s path=%s", event_name, agent_key, path)
        play_sound(path, volume=float(agent_cfg.get("sound_volume", 0.65)))

    def _show_link_bubble(self, text: str, *, important: bool, duration_ms: int = 4500,
                          _retried: int = 0, agent_key: str = "", record: bool = True) -> None:
        """联动气泡：提醒消息队列非空时一律让路（审批/问题/失败等常驻提醒优先）。

        无提醒队列时：普通气泡直接让路丢弃；重要气泡每 2.5s 重试至多 4 次
        （约 10s 窗口），仍被占才放弃——主动识屏长答复可能占位 15-20s。
        ``agent_key`` 只给消息记录定来源（哪个通道 / 会话）；``record=False`` 的不进消息记录
        （过程汇报「正在读文件…」每次工具调用一条，记下来只会把记录淹掉）。"""
        if not hasattr(self.win, "show_bubble"):
            return
        origin = self._bubble_origin(agent_key)
        if not record:
            origin = {**(origin or {}), "log": False}
        # 肥鱼隐藏时 show_bubble/show_alert 会静默丢弃：改道灵动岛反馈面
        # （AppShell 经 hidden_bubble_redirect 注入；无注入/岛不可用维持丢弃）。
        # 审批/问题等常驻提示气泡不经本函数（走 show_alert 队列），仍需肥鱼可见。
        is_visible = getattr(self.win, "isVisible", None)
        if callable(is_visible) and not is_visible():
            from . import window_alerts as _window_alerts

            if _window_alerts.redirect_hidden_bubble(self.win, text, duration_ms=duration_ms, origin=origin):
                return
        # 提醒消息队列激活：任何其他弹窗（含重要气泡）都不覆盖提醒
        if getattr(self.win, "_alert_current", None) is not None or \
                getattr(self.win, "_alert_queue", None):
            return
        if not important and getattr(self.win, "_sticky_bubble_active", False):
            # 兼容旧路径：审批等一直挂着的气泡优先
            return
        busy_until = getattr(self.win, "_bubble_busy_until", 0.0)
        # window.hold_bubble 以 time.monotonic() 写入 _bubble_busy_until，这里必须
        # 用同一时钟域比较——曾误用 time.time()（epoch 秒），在真实肥鱼上恒判
        # "未被占用"，让位/重试门禁失效（普通气泡顶掉识屏占位、重要气泡不排队
        # 重试直接覆盖）。同步修正于 PR57 合并后审计（F1）。
        if time.monotonic() < busy_until:
            if not important or _retried >= 4:
                return
            QTimer.singleShot(2500, self,
                              lambda t=text, n=_retried: self._show_link_bubble(
                                  t, important=True, _retried=n + 1, agent_key=agent_key, record=record))
            return
        self._win_show_bubble(text, duration_ms, origin)

    # ------------------------------------------------------------------
    # 会话元数据缓存与显示名称解析
    # ------------------------------------------------------------------

    # ------------------------------------------------------------------
    # 模型访问失败提醒
    # ------------------------------------------------------------------

    # ------------------------------------------------------------------
    # 硬失败（execution/failed）：Agent 已决定本轮不再继续，直接提醒
    # ------------------------------------------------------------------
    _FAIL_ANIM_KEYWORDS = ("失败", "冒烟", "晕", "倒下", "昏", "扑街", "求救", "哭了", "委屈")
    _FAIL_REMINDER_MS = 6000

    def _pick_fail_anim(self) -> str | None:
        """从当前角色动作池里按语义挑选「失败/冒烟」动画；缺素材静默跳过。"""
        acts = list(getattr(self.win, "cats", {}).get("acts", []) or [])
        for kw in self._FAIL_ANIM_KEYWORDS:
            for a in acts:
                if kw in a:
                    return a
        return None

    def _on_execution_failed(self, agent_key: str, payload: dict) -> None:
        """硬失败直接提醒：不经行为分析，播失败动画 + 气泡告知本轮运行失败。

        failureType 取值（与活动/过程事件的 tool 字段解耦）：
          - model_retry_exhausted：模型请求链连续重试后仍失败
          - tool_failed：工具调用最终失败
        """
        if not hasattr(self.win, "isVisible") or not self.win.isVisible():
            return
        payload = payload if isinstance(payload, dict) else {}
        name = self.AGENT_NAMES.get(agent_key, agent_key)

        # 失败动画（若角色素材有）；没有就保持当前动作，仅弹气泡
        anim = self._pick_fail_anim()
        if anim and hasattr(self.win, "request_link_anim"):
            self.win.request_link_anim(anim)
        failure_type = str(payload.get("failureType") or "").strip()
        retry_exhausted = bool(payload.get("retryExhausted"))
        # execution/failed 记录条件字段（缺失不注入，渲染端自动隐藏占位符）
        conditional: dict[str, Any] = {}
        for field in ("failureType", "errorCode", "errorMessage", "retries", "retryExhausted"):
            value = payload.get(field)
            if value not in (None, ""):
                conditional[field] = value
        conditional.update(self._session_conditional(payload))
        if retry_exhausted or failure_type == "model_retry_exhausted":
            text = self._dialogue("failure.retry", f"{name} 本轮运行失败——模型请求多次重试后仍未成功，需要检查或重新运行", name=name, **conditional)
        elif failure_type == "tool_failed":
            text = self._dialogue("failure.tool", f"{name} 本轮运行失败——工具执行最终失败，需要检查或重新运行", name=name, **conditional)
        else:
            text = self._dialogue("failure.generic", f"{name} 本轮运行失败，需要检查或重新运行", name=name, **conditional)
        origin = self._bubble_origin(agent_key, str(payload.get("sessionId") or ""))
        if hasattr(self.win, "show_alert"):
            self._show_alert_compat(text, duration_ms=self._FAIL_REMINDER_MS, sticky=False, origin=origin)
        elif hasattr(self.win, "show_bubble"):
            self._win_show_bubble(text, self._FAIL_REMINDER_MS, origin)
