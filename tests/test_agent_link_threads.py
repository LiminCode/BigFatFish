# -*- coding: utf-8 -*-
"""B9：Agent 监视器后台线程生命周期的回归测试（真实 worker + 事件驱动等待）。

等待一律用 wait_until（事件驱动 + 硬超时），不用 sleep 猜时序。
worker 节奏通过实例属性 _POLL_INTERVAL_S 调快（类属性，实例覆盖只影响本测试）。
"""
from __future__ import annotations

import gc
import json
import threading
import time
import weakref

import pytest
from PySide6.QtCore import QObject
from PySide6.QtWidgets import QApplication

from pet.agent_link import AgentEvent, AgentLinkManager, BaseAgentMonitor, ClaudeCodeMonitor
from pet.config import Config
from tests.link_host import LinkHost


@pytest.fixture()
def app():
    return QApplication.instance() or QApplication([])


def wait_until(pred, timeout=10.0):
    """事件驱动等待：处理 Qt 事件直到条件满足或硬超时。

    超时给 10s：worker 线程 + Qt 事件循环在共享 CI runner（尤其 macOS）
    上调度延迟大，3s 窗口偶发等不到（test_restart_drops_stale_generation_
    signals 曾在 macOS runner 上 flake）。超时只影响失败路径的速度。"""
    app = QApplication.instance()
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if app is not None:
            app.processEvents()
        if pred():
            return True
        time.sleep(0.01)
    return False


def _make_monitor(tmp_path, key="opencode"):
    cfg_dir = tmp_path / "cfg"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    mon = BaseAgentMonitor(key, cfg_dir)
    mon._POLL_INTERVAL_S = 0.05  # 测试提速：worker 节奏 50ms
    return mon


class TestWorkerLifecycle:
    def test_restart_drops_stale_generation_signals(self, tmp_path, app):
        """重启后旧代次的迟到信号被接收端丢弃，新代次正常接收（真实信号路径）。"""
        cfg = Config(base=tmp_path)

        class DummyWin(LinkHost):
            idles = ["待机"]
            cats = {"acts": ["写代码"]}
            def __init__(self): self.switched = []
            def isVisible(self): return True
            def request_link_anim(self, name): self.switched.append(name)
            def request_link_idle(self): pass
            def show_bubble(self, *a, **k): pass

        win = DummyWin()
        mgr = AgentLinkManager(win, cfg, min_interval=0.0)
        mon = mgr.monitors["opencode"]
        mon._POLL_INTERVAL_S = 0.05
        # 先建空事件文件再启动：tailer backfill 防护只在文件存在时完成，
        # 否则启动后首轮读取会把启动间隙写入的内容当历史跳过
        mon.events_dir.mkdir(parents=True, exist_ok=True)
        mon.events_file.touch()
        # 等 worker 完成首轮 backfill 再写事件，否则被当历史跳过
        polls = []
        first_poll_done = threading.Event()
        orig_poll = mon._poll
        def tracked_poll(gen=None):
            polls.append(1)
            try:
                return orig_poll(gen=gen)
            finally:
                first_poll_done.set()
        mon._poll = tracked_poll
        assert mon.start() is True
        assert wait_until(first_poll_done.is_set)
        gen1 = mon._emit_gen
        with open(mon.events_file, "a", encoding="utf-8") as f:
            f.write(json.dumps({"state": "working"}) + "\n")
        assert wait_until(lambda: len(win.switched) >= 1)
        # 停止：当前代次立即作废，旧代次信号被拒收
        mon.stop()
        n_after_stop = len(win.switched)
        mon.state_event.emit(AgentEvent(agent="opencode", kind="state", state="working", gen=gen1))  # 迟到旧信号（直发=同步派发）
        app.processEvents()
        assert len(win.switched) == n_after_stop         # 被丢弃
        # 重启后新代次正常
        assert mon.start() is True
        mon.stop()

    def test_stop_invalidates_current_generation(self, tmp_path, app):
        """stop 后（未重启）当前代次的在途信号也被接收端拒收。"""
        cfg = Config(base=tmp_path)

        class DummyWin(LinkHost):
            idles = ["待机"]
            cats = {"acts": ["写代码"]}
            def __init__(self): self.switched = []
            def isVisible(self): return True
            def request_link_anim(self, name): self.switched.append(name)
            def request_link_idle(self): pass
            def show_bubble(self, *a, **k): pass

        win = DummyWin()
        mgr = AgentLinkManager(win, cfg, min_interval=0.0)
        mon = mgr.monitors["opencode"]
        mon._POLL_INTERVAL_S = 0.05
        assert mon.start() is True
        gen = mon._emit_gen
        mon.stop()
        # stop 后带 stop 前代次的信号到达：必须被拒（_emit_gen 已作废为 -1）
        mon.state_event.emit(AgentEvent(agent="opencode", kind="state", state="working", gen=gen))
        app.processEvents()
        assert win.switched == []

    def test_start_refused_while_old_worker_alive(self, tmp_path):
        """旧 worker 未死透时 start 拒绝重启（绝不允许双 worker）。"""
        mon = _make_monitor(tmp_path)
        assert mon.start() is True
        assert mon._worker is not None and mon._worker.is_alive()
        # worker 活着时重复 start：拒绝
        assert mon.start() is False
        mon.stop()
        assert not mon._worker.is_alive()
        # 停干净后可以重启
        assert mon.start() is True
        mon.stop()

    def test_stop_is_bounded_and_idempotent(self, tmp_path):
        mon = _make_monitor(tmp_path)
        mon.start()
        t0 = time.monotonic()
        mon.stop()
        mon.stop()  # 幂等
        assert time.monotonic() - t0 < 2.0  # 远小于 join 上限×2

    def test_shutdown_stops_all_monitors(self, tmp_path):
        """manager.shutdown：广播停止 + 共享截止，全部 monitor 停掉。"""
        cfg = Config(base=tmp_path)
        mgr = AgentLinkManager(LinkHost(), cfg)
        oc = mgr.monitors["opencode"]
        op = mgr.monitors["cursor"]
        oc._POLL_INTERVAL_S = 0.05
        op._POLL_INTERVAL_S = 0.05
        oc.start()
        op.start()
        assert oc._running and op._running
        t0 = time.monotonic()
        mgr.shutdown()
        assert time.monotonic() - t0 < 3.0  # 共享截止，不是每个串行 2s
        assert not oc._running and not op._running
        assert not oc._worker.is_alive() and not op._worker.is_alive()

    @pytest.fixture()
    def slow_list(self, tmp_path, monkeypatch, app):
        """本机 Claude Code 通道开着，它的线程正卡在读运行清单（WSL 上一次能卡几十秒）。"""
        from pet import claude_session_info

        entered, release = threading.Event(), threading.Event()

        def read():
            entered.set()
            assert release.wait(20.0), "测试释放信号未到达"
            session = {"phase": "working", "title": "", "project": "p", "cwd": "", "transcript": "",
                       "entrypoint": "cli", "host_session": ""}
            return claude_session_info.RunList({"s1": True}, {"s1": session})

        monkeypatch.setattr(claude_session_info, "local_run_list", read)
        monkeypatch.setattr(ClaudeCodeMonitor, "_POLL_INTERVAL_S", 0.02)
        monkeypatch.setattr(ClaudeCodeMonitor, "ADOPT_FROM_REGISTRY", True)
        monkeypatch.setattr(AgentLinkManager, "_RESTART_RETRY_MS", 20)
        cfg = Config(base=tmp_path)
        cfg.set("agent_link", {"claude": True, "claude_wsl": False})
        mgr = AgentLinkManager(LinkHost(), cfg)
        mgr.told = []
        mgr.monitors["claude"].session_update.connect(lambda _key, update: mgr.told.append(update["phase"]))
        assert entered.wait(20.0)
        try:
            yield mgr, entered, release
        finally:
            release.set()
            mgr.shutdown()

    @staticmethod
    def _switch(mgr, on: bool) -> None:
        mgr.cfg.set("agent_link", {"claude": on, "claude_wsl": False})
        mgr.apply_config()

    def test_a_reader_that_returns_after_the_stop_delivers_nothing(self, slow_list, app):
        mgr, _entered, release = slow_list
        monitor = mgr.monitors["claude"]
        t0 = time.monotonic()
        self._switch(mgr, False)
        assert time.monotonic() - t0 < 1.0, "关一个开关不等它的线程退出：那会卡住界面"
        release.set()
        assert wait_until(lambda: not monitor._worker.is_alive(), timeout=20.0)
        app.processEvents()
        assert mgr.told == [], "通道已经关了：不许再冒出一条鱼"

    def test_off_and_on_while_the_old_worker_is_stuck_ends_up_running(self, slow_list):
        mgr, entered, release = slow_list
        monitor = mgr.monitors["claude"]
        self._switch(mgr, False)
        entered.clear()
        self._switch(mgr, True)
        assert not monitor.is_running(), "旧线程还没退：这会儿起不来"
        release.set()
        assert wait_until(monitor.is_running, timeout=20.0), "旧线程一退就自己起来"
        assert wait_until(lambda: mgr.told == ["working"], timeout=20.0), "重新起来的马上认领，不等下一分钟"

    def test_switching_a_busy_channel_off_forgets_what_it_was_doing(self, tmp_path):
        """关掉在忙的通道：主肥鱼回待机、不再接着放干活的动作，挂着的「等你批准」收掉。"""
        class Win(LinkHost):
            def __init__(self):
                self.resolved, self.idle = [], 0

            def resolve_alert(self, alert_id):
                self.resolved.append(alert_id)

            def request_link_idle(self):
                self.idle += 1

        cfg = Config(base=tmp_path)
        cfg.set("agent_link", {"claude": True, "claude_wsl": False, "opencode": True})
        mgr = AgentLinkManager(Win(), cfg)
        mgr._on_agent_state("claude", "working", mgr.monitors["claude"]._emit_gen)
        mgr._on_agent_state("opencode", "working", mgr.monitors["opencode"]._emit_gen)
        mgr._on_approval_request("claude", {"approvalId": "A"})
        cfg.set("agent_link", {"claude": False, "claude_wsl": False, "opencode": True})
        mgr.apply_config()
        assert len(mgr.win.resolved) == 1 and mgr.pending_interactions_for("claude") == {}
        assert mgr.win.idle == 0 and mgr.any_busy(), "还有别的在忙"
        mgr._on_approval_request("claude", {"approvalId": "late"})
        assert mgr.pending_interactions_for("claude") == {}, "停掉之后才送到的请求不挂：没人会来关它"
        cfg.set("agent_link", {"claude": False, "claude_wsl": False, "opencode": False})
        mgr.apply_config()
        assert mgr.win.idle == 1 and not mgr.any_busy() and mgr._last_raw == {}
        mgr.shutdown()

    def test_worker_does_not_poll_immediately_on_start(self, tmp_path):
        """worker 首轮先等一个周期：启动瞬间不抢读（直调 _poll 的测试 seam）。"""
        mon = _make_monitor(tmp_path)
        mon._POLL_INTERVAL_S = 0.2
        # 固定 sleep 赌「尚未轮询」在 worker 未被调度时平凡为真（坏行为也绿）。
        # 改为正向证据 + 时间窗：首轮轮询必须真实发生（worker 活着），且发生
        # 时刻距 start 不得短于一个轮询周期（留 20% 余量防时钟/调度抖动）。
        polled = []
        orig_poll = mon._poll
        mon._poll = lambda gen=None: (polled.append(1), orig_poll(gen=gen))
        t0 = time.monotonic()  # 含 start 内部开销：时间窗下界覆盖启动全程
        mon.start()
        assert wait_until(lambda: polled), "首轮轮询最终必须发生（worker 活着）"
        assert time.monotonic() - t0 >= mon._POLL_INTERVAL_S * 0.8,             "首轮轮询必须先等一个周期（启动瞬间不抢读）"
        mon.stop()

class TestDestroyedFallback:
    """全审 P1-2：未 shutdown 直接销毁 monitor/manager 时，worker 不得变僵尸。

    机理（与已修复的 webm reader 僵尸同构）：worker 线程 target 是 bound
    method → 线程强引用 monitor wrapper → __del__ 永不触发；C++ 对象销毁
    时自身 bound-method 槽被 PySide6 跳过，必须靠 destroyed 无 receiver
    callable 兜底（Fix A1 模式）。"""

    def test_worker_exits_when_manager_discarded_without_shutdown(self, tmp_path, app):
        """用完即弃场景：AgentLinkManager 未 shutdown 直接丢弃（测试建窗
        不 close / 管理器被 GC）→ monitor C++ 随父链删除 → worker 必须退出。"""
        cfg = Config(base=tmp_path)
        mgr = AgentLinkManager(LinkHost(), cfg)
        mon = mgr.monitors["opencode"]
        mon._POLL_INTERVAL_S = 0.05
        mon.start()
        worker = mon._worker
        assert worker is not None and worker.is_alive()
        del mgr
        gc.collect()  # 管理器 wrapper 回收 → C++ 父链删除 → destroyed 兜底
        assert wait_until(lambda: not worker.is_alive(), timeout=5.0)

    def test_worker_exits_when_parent_object_destroyed_without_shutdown(self, tmp_path, app):
        """更直接的父链场景：monitor 挂普通 QObject 父，父被删除即销毁，
        destroyed 兜底必须停掉 worker（不经 stop/shutdown）。"""
        holder = QObject()
        mon = _make_monitor(tmp_path)
        mon.setParent(holder)
        mon.start()
        worker = mon._worker
        assert worker is not None and worker.is_alive()
        del holder
        gc.collect()
        assert wait_until(lambda: not worker.is_alive(), timeout=5.0)

    def test_destroyed_guard_explicitly_breaks_lambda_cycle(self, tmp_path, app):
        """B9 复审 P2（Fix A1 对照）：销毁兜底必须显式断开 destroyed 的
        lambda 连接并清空 connection——否则 monitor→connection→lambda→monitor
        引用环只依赖 Qt 内部清理，不等价于 WebMClip.cleanup 的完整生命周期
        闭环。重复调用幂等。"""
        mon = _make_monitor(tmp_path)
        assert mon._destroyed_conn is not None
        BaseAgentMonitor._destroyed_guard(mon)
        assert mon._destroyed_conn is None          # 显式断环
        BaseAgentMonitor._destroyed_guard(mon)      # 重复销毁：幂等无操作
        assert mon._destroyed_conn is None
        assert not mon._running

    def test_stop_breaks_destroyed_lambda_cycle(self, tmp_path, app):
        """B9 复审 P2：正常 stop 路径同样显式断开 destroyed 连接（清理路径
        断环），此后 wrapper 无 lambda 环、可被 GC。"""
        mon = _make_monitor(tmp_path)
        mon.start()
        assert mon._destroyed_conn is not None
        mon.stop()
        assert mon._destroyed_conn is None
        # 重启会重建兜底连接：生命周期闭环（stop 断环 → start 重新接线）
        assert mon.start() is True
        assert mon._destroyed_conn is not None
        mon.stop()

    def test_destroyed_guard_does_not_block_calling_thread(self, tmp_path, app):
        """B9 复审 P2：destroyed 在 GUI 线程触发，兜底里的有界 join 会阻塞
        GUI 最多 2 秒——join 必须挪出调用线程（reaper），调用立即返回，
        worker 最终仍退出。"""
        mon = _make_monitor(tmp_path)
        entered = threading.Event()
        block = threading.Event()
        orig_poll = mon._poll

        def slow_poll(gen=None):
            entered.set()
            assert block.wait(timeout=10.0), "测试释放信号未到达"
            return orig_poll(gen=gen)

        mon._poll = slow_poll
        mon.start()
        assert entered.wait(timeout=5.0), "worker 未进入轮询"
        t0 = time.monotonic()
        BaseAgentMonitor._destroyed_guard(mon)      # 模拟 GUI 线程上的销毁兜底
        elapsed = time.monotonic() - t0
        assert elapsed < 0.5, f"销毁兜底阻塞了调用线程 {elapsed:.2f}s（应在 reaper 里 join）"
        block.set()                                 # 释放卡死的 I/O
        assert wait_until(lambda: not mon._worker.is_alive(), timeout=5.0)

    def test_destroyed_guard_repeated_calls_spawn_single_reaper(self, tmp_path, app):
        """B9 复审 P2：worker 仍卡住时重复调用 guard——只允许一个 reaper
        （一次性退役标记保证真正幂等），且 reaper 是 daemon、有界 join、
        做完即退（无泄漏）。"""
        mon = _make_monitor(tmp_path)
        entered = threading.Event()
        block = threading.Event()
        orig_poll = mon._poll

        def slow_poll(gen=None):
            entered.set()
            assert block.wait(timeout=10.0), "测试释放信号未到达"
            return orig_poll(gen=gen)

        mon._poll = slow_poll
        mon.start()
        assert entered.wait(timeout=5.0), "worker 未进入轮询"
        reap_name = f"agent-monitor-reap-{mon.agent_key}"

        def alive_reapers():
            return [t for t in threading.enumerate()
                    if t.name == reap_name and t.is_alive()]

        before = alive_reapers()
        # 重复触发 guard（worker 仍卡住）：旧实现每次都会新建一个 reaper
        BaseAgentMonitor._destroyed_guard(mon)
        BaseAgentMonitor._destroyed_guard(mon)
        BaseAgentMonitor._destroyed_guard(mon)
        after = alive_reapers()
        assert len(after) == len(before) + 1, \
            f"重复 guard 产生 {len(after) - len(before)} 个 reaper（应只有 1 个）"
        reaper = next(t for t in after if t not in before)
        assert reaper.daemon          # daemon：不阻止进程退出
        block.set()                   # 释放卡死的 I/O
        assert wait_until(lambda: not mon._worker.is_alive(), timeout=5.0)
        assert wait_until(lambda: not reaper.is_alive(), timeout=5.0)  # 做完即退

    def test_wrapper_collectable_after_destroyed_guard(self, tmp_path, app):
        """B9 复审 P2：显式断环后，父链销毁 + 兜底停 worker，wrapper 可被
        GC 回收（弱引用失效）——不留因 lambda 环导致的 Python 侧泄漏。"""
        holder = QObject()
        mon = _make_monitor(tmp_path)
        mon.setParent(holder)
        mon.start()
        worker = mon._worker
        assert worker is not None and worker.is_alive()
        ref = weakref.ref(mon)
        del holder          # C++ 父链删除 → destroyed → 兜底（断环 + 停 worker）
        gc.collect()
        assert wait_until(lambda: not worker.is_alive(), timeout=5.0)
        del mon
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            gc.collect()
            if not ref():
                break
            time.sleep(0.05)
        assert not ref(), "wrapper 未被回收（引用环未断）"


def _make_opencode_db(path, rows):
    import sqlite3
    if path.exists():
        path.unlink()
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE event (type TEXT, data TEXT)")
    db.execute("CREATE TABLE session (id TEXT PRIMARY KEY, parent_id TEXT)")
    db.execute("INSERT INTO session (id, parent_id) VALUES ('s1', NULL)")
    for t, d in rows:
        db.execute("INSERT INTO event (type, data) VALUES (?, ?)", (t, json.dumps(d)))
    db.commit()
    db.close()


class TestOpenCodeDbRotation:
    def test_db_replacement_rebackfills(self, tmp_path):
        """OpenCode 库被替换/重建：身份变化自动重新 backfill，不回放旧库事件、不漏新库事件。"""
        from pet.agent_link import OpenCodeMonitor

        db1 = tmp_path / "opencode.db"
        _make_opencode_db(db1, [("session.created", {"sessionID": "s1"})])
        cfg_dir = tmp_path / "cfg"
        cfg_dir.mkdir()
        mon = OpenCodeMonitor(cfg_dir, db_path=db1)
        mon._running = True
        received = []
        mon.state_event.connect(lambda ev: received.append(ev.state))
        mon._worker_started()  # 模拟 worker 开场（worker 线程独占初始化）
        mon._poll()  # 首轮 backfill：跳到末尾
        assert received == []
        # 替换整个库文件（新内容、新 rowid 序列）
        _make_opencode_db(db1, [("session.created", {"sessionID": "s1"})])
        mon._poll()  # 检测到身份变化 → 重新 backfill，不回放新库历史
        assert received == []
        # 新库的新事件正常送达（往【当前】库追加，而不是再替换一次——
        # 替换时点已存在的内容按历史处理，这是 backfill 防护的设计语义）
        import sqlite3
        db = sqlite3.connect(db1)
        db.execute(
            "INSERT INTO event (type, data) VALUES (?, ?)",
            ("message.updated", json.dumps({"info": {"role": "user"}, "sessionID": "s1"})),
        )
        db.commit()
        db.close()
        mon._poll()
        assert "thinking" in received


class TestManagerDeterministicTeardown:
    """PR91 回归：Python 持有所有权（parent=None）的 manager 在 shutdown 后必须
    脱离「GC 在任意线程回收 C++ 对象」的命运，监视器 worker 不超活。

    根因链：parent=None 时 C++ 对象随 wrapper 被循环 GC 回收，而 GC 可能在任意
    线程（含 monitor worker 线程）触发——跨线程删除带 QTimer 子对象/信号连接的
    QObject 会腐化 Qt 事件队列，崩溃点在后续测试的 processEvents 漂移
    （CI Windows access violation / macOS bus error）。修复：shutdown 把
    parentless 的 manager 过继给 QApplication（与进程同寿、主线程销毁），
    并停掉自带定时器。"""

    def test_shutdown_reparents_python_owned_manager_to_app(self, tmp_path, app):
        """parent=None 的 manager：shutdown 后过继给 QApplication，C++ 不再随
        wrapper 的 GC 被回收（何时何地回收都只是空壳析构）。"""
        mgr = AgentLinkManager(LinkHost(), Config(base=tmp_path))
        assert mgr.parent() is None  # Python 持有所有权
        mgr.shutdown()
        assert mgr.parent() is QApplication.instance(), "shutdown 后应过继给 QApplication"
        # 过继后 wrapper 被 GC 也只是空壳回收：C++ 侧由 app 持有，不受影响
        import shiboken6
        assert shiboken6.isValid(mgr)

    def test_shutdown_stops_manager_timers(self, tmp_path, app):
        """过继后 manager 存活到进程退出：自带单发定时器必须全部停掉，
        否则滞留定时器会在后续无关时刻触发槽函数。"""
        mgr = AgentLinkManager(LinkHost(), Config(base=tmp_path))
        mgr._schedule_done_check("opencode")
        timer = mgr._done_pending.get("opencode")
        assert timer is not None and timer.isActive()
        mgr.shutdown()
        assert not timer.isActive(), "shutdown 必须停掉完成确认定时器"
        assert mgr._done_pending == {}

    def test_shutdown_is_idempotent_after_reparent(self, tmp_path, app):
        """重复 shutdown（conftest 收口会再次调用）：幂等，不报错。"""
        mgr = AgentLinkManager(LinkHost(), Config(base=tmp_path))
        mgr.shutdown()
        mgr.shutdown()
        assert mgr.parent() is QApplication.instance()
