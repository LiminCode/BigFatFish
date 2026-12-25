from __future__ import annotations

import http.server
import json
import os
import subprocess
import sys
import textwrap
import time
import threading
from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication
from pet.chat.models import ProviderConfig
from pet.chat.service import ChatService


def _get_qapp():
    return QApplication.instance() or QApplication([])


class BlockingFakeProvider:
    def __init__(self, started_event: threading.Event | None = None, block_event: threading.Event | None = None):
        self.started_event = started_event or threading.Event()
        self.block_event = block_event or threading.Event()

    def stream(self, messages, config, cancel):
        self.started_event.set()
        while not cancel.is_set() and not self.block_event.is_set():
            time.sleep(0.01)
        if cancel.is_set():
            return
        yield "response"


class FastFakeProvider:
    def stream(self, messages, config, cancel):
        yield "hello world"


def test_concurrent_send_keeps_both_workers_in_set_and_cancels_old():
    app = _get_qapp()
    p1_started = threading.Event()
    p1_block = threading.Event()
    provider1 = BlockingFakeProvider(started_event=p1_started, block_event=p1_block)

    p2_started = threading.Event()
    p2_block = threading.Event()
    provider2 = BlockingFakeProvider(started_event=p2_started, block_event=p2_block)

    service = ChatService(provider=provider1)
    cfg = ProviderConfig(provider_id="test", name="test", base_url="http://invalid", model="test")

    rid1 = service.send([], cfg)
    assert p1_started.wait(timeout=2.0), "Worker 1 did not start"
    w1 = service._worker
    c1 = w1.cancel
    assert w1 in service._workers
    assert not c1.is_set()

    # 替换 provider 并发第二个请求
    service.provider = provider2
    rid2 = service.send([], cfg)
    assert p2_started.wait(timeout=2.0), "Worker 2 did not start"
    w2 = service._worker
    c2 = w2.cancel

    # a) 连续 send 两次后两个 worker 都在集合中、旧的被取消标记已置位
    assert len(service._workers) == 2
    assert w1 in service._workers
    assert w2 in service._workers
    assert c1.is_set()
    assert not c2.is_set()

    # 清理退出：shutdown 会置 cancel 并 wait(1500)，worker 收到 cancel 退出后 emit finished
    ok = service.shutdown()
    assert ok is True
    # 由于 finished 槽函数挂在 Qt.QueuedConnection 上，需 processEvents 驱动槽函数执行
    # discard；单次 processEvents 可能抢在事件投邮之前（满载 macOS CI 实测一红），
    # 宽预算轮询驱动事件循环直到集合排空（与同文件 test_worker_finished 同款）。
    deadline = time.time() + 5.0
    while len(service._workers) != 0 and time.time() < deadline:
        app.processEvents()
        time.sleep(0.01)
    assert len(service._workers) == 0


def test_worker_finished_removes_from_workers_set():
    app = _get_qapp()
    service = ChatService(provider=FastFakeProvider())
    cfg = ProviderConfig(provider_id="test", name="test", base_url="http://invalid", model="test")

    finished_events = []
    service.finished.connect(lambda rid, text: finished_events.append(text))

    rid = service.send([], cfg)
    worker = service._worker
    assert worker in service._workers

    # 等待完成
    deadline = time.time() + 2.0
    while len(finished_events) == 0 and time.time() < deadline:
        app.processEvents()
        time.sleep(0.01)
    app.processEvents()

    # b) worker 结束后自动从集合移除
    assert len(finished_events) == 1
    assert worker not in service._workers
    assert len(service._workers) == 0


def test_shutdown_cancels_and_clears_workers_set():
    app = _get_qapp()
    p1_started = threading.Event()
    provider = BlockingFakeProvider(started_event=p1_started)

    service = ChatService(provider=provider)
    cfg = ProviderConfig(provider_id="test", name="test", base_url="http://invalid", model="test")

    service.send([], cfg)
    assert p1_started.wait(timeout=2.0)
    assert len(service._workers) == 1

    # c) shutdown 退出，正常退出返回 True，集合靠 finished 信号或结束后清空
    ok = service.shutdown()
    assert ok is True
    # 等 finished 队列投递完成
    app.processEvents()
    assert len(service._workers) == 0


def test_shutdown_uninterruptible_worker_returns_false_and_retains_reference():
    """a) fake worker 阻塞 5 秒不可中断 → shutdown() 返回 False 且 worker 仍在 _workers 集合中（引用不丢）"""
    app = _get_qapp()

    class UninterruptibleWorker:
        def __init__(self, started_event):
            self.started_event = started_event
            self.cancel = None

        def stream(self, messages, config, cancel):
            self.started_event.set()
            # 模拟阻塞 5 秒且不响应 cancel
            time.sleep(2.0)
            yield "done"

    started = threading.Event()
    provider = UninterruptibleWorker(started)
    service = ChatService(provider=provider)
    cfg = ProviderConfig(provider_id="test", name="test", base_url="http://invalid", model="test")

    service.send([], cfg)
    assert started.wait(timeout=2.0)
    worker = service._worker
    assert worker in service._workers

    # 临时把 worker.wait(1500) 设为短等待 50ms 加速测试
    orig_wait = worker.wait
    worker.wait = lambda msecs=1500: orig_wait(50)

    ok = service.shutdown()
    assert ok is False
    assert worker in service._workers, "未退出的 worker 必须保留在 _workers 集合中，防止引用丢失导致崩溃"

    # 清理并等待 worker 自然结束避免后台挂起
    worker.wait = orig_wait
    worker.wait(2500)
    app.processEvents()
    assert worker not in service._workers


def test_worker_cancel_closes_only_its_own_response_and_does_not_close_others():
    """加竞态测试：A 被取消、B 已建立 response、A 退出时 B 的 response 不被关闭。"""
    class MockResponse:
        def __init__(self, name):
            self.name = name
            self.closed = False

        def read(self, size=4096):
            time.sleep(0.01)
            return b""

        def close(self):
            self.closed = True

    class ConcurrentFakeProvider:
        def __init__(self):
            self.responses = []

        def stream(self, messages, config, cancel, response_holder=None):
            resp = MockResponse(name=messages[0]["content"])
            self.responses.append(resp)
            if response_holder is not None:
                response_holder.append(resp)
            while not cancel.is_set():
                time.sleep(0.01)
            yield "done"

    app = _get_qapp()
    provider = ConcurrentFakeProvider()
    service = ChatService(provider=provider)
    cfg = ProviderConfig(provider_id="test", name="test", base_url="http://invalid", model="test")

    # 发起请求 A
    rid_a = service.send([{"role": "user", "content": "req_A"}], cfg)
    w_a = service._worker
    # 等待 worker A 启动并持有 response A
    deadline = time.time() + 2.0
    while len(provider.responses) < 1 and time.time() < deadline:
        time.sleep(0.005)
    assert len(provider.responses) == 1
    resp_a = provider.responses[0]
    assert resp_a.name == "req_A"
    assert not resp_a.closed

    # 发起请求 B（会调用 service.stop() 取消 A，并创建 worker B）
    rid_b = service.send([{"role": "user", "content": "req_B"}], cfg)
    w_b = service._worker
    assert w_b is not w_a

    # 等待 worker B 启动并持有 response B
    deadline = time.time() + 2.0
    while len(provider.responses) < 2 and time.time() < deadline:
        time.sleep(0.005)
    assert len(provider.responses) == 2
    resp_b = provider.responses[1]
    assert resp_b.name == "req_B"

    # 等待 worker A 完全退出
    w_a.wait(2000)
    app.processEvents()

    # 验证：A 已被关闭，但 B 的 response 绝对没有被 A 误关
    assert resp_a.closed is True
    assert resp_b.closed is False

    # 清理 worker B
    service.shutdown()
    app.processEvents()
    assert resp_b.closed is True


def test_provider_cancel_closes_blocking_response(monkeypatch):
    """真实 OpenAICompatibleProvider 的取消路径：经 cancel 事件驱动其真实 stream
    循环——阻塞 read 被 cancel_response 的 response.close() 解除，stream 循环退出。

    旧版全程未触被测对象（provider 构造即丢弃、断言的是测试自己调的 close）；
    新版只在网络边界打桩（urllib.urlopen），生产 provider 的 stream 循环全真。
    """
    from pet.chat import providers
    from pet.chat.providers import OpenAICompatibleProvider

    class BlockingFakeResponse:
        def __init__(self):
            self.closed = False
            self.read_called = threading.Event()
            self.unblock = threading.Event()

        def read1(self, size=4096):
            self.read_called.set()
            # 模拟阻塞读：只有 close()（真实网络取消路径）或 unblock 才返回
            while not self.closed and not self.unblock.is_set():
                time.sleep(0.01)
            return b""

        def close(self):
            self.closed = True
            self.unblock.set()

    fake_resp = BlockingFakeResponse()
    monkeypatch.setattr(
        providers.urllib.request, "urlopen", lambda req, *a, **k: fake_resp
    )

    app = _get_qapp()
    service = ChatService(provider=OpenAICompatibleProvider())
    cfg = ProviderConfig(
        provider_id="test", name="test", base_url="http://invalid",
        model="test", verify_ssl=False,
    )
    stopped: list[str] = []
    service.stopped.connect(lambda rid: stopped.append(rid))

    service.send([{"role": "user", "content": "hi"}], cfg)
    assert fake_resp.read_called.wait(timeout=2.0), "provider 未进入阻塞 read"
    assert not fake_resp.closed, "cancel 前 response 不应被关闭"

    # 真实取消路径：service.stop() → worker.cancel_response() → response.close()
    service.stop()

    # finished/stopped 经 QueuedConnection 投递到 GUI 线程，需 processEvents 驱动
    deadline = time.monotonic() + 2.0
    while not stopped and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.01)
    app.processEvents()

    assert fake_resp.closed is True, "取消路径必须经 response.close() 解除阻塞读"
    assert stopped, "真实 provider 的阻塞 read 未被取消路径解除（stream 循环未退出）"

    # 清理：确保 worker 线程退出，避免 QThread 运行中被 GC 崩溃
    if service._worker is not None:
        service._worker.wait(2000)
    service.shutdown()


# ---------------------------------------------------------------- 真的走网络：本进程里的回环服务器
@pytest.fixture
def sse_server():
    """OpenAI 兼容的流式假服务器：每 0.1 秒吐一个词；路径决定吐完几个之后怎样。

    /slow = 吐 10 个词后正常结束；/stall = 吐 2 个词后不说话也不断开；/silent = 连响应头都不给。
    """
    release = threading.Event()

    class Handler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *_args):
            pass

        def do_POST(self):  # noqa: N802
            self.rfile.read(int(self.headers["Content-Length"]))
            try:
                if self.path.startswith("/silent"):
                    release.wait(60)
                    return
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Transfer-Encoding", "chunked")
                self.end_headers()
                for index in range(2 if self.path.startswith("/stall") else 10):
                    event = {"choices": [{"delta": {"content": f"w{index} "}}]}
                    body = f"data: {json.dumps(event)}\n\n".encode()
                    self.wfile.write(b"%x\r\n" % len(body) + body + b"\r\n")
                    self.wfile.flush()
                    time.sleep(0.1)
                if self.path.startswith("/stall"):
                    release.wait(60)
                self.wfile.write(b"0\r\n\r\n")
            except OSError:
                pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    server.block_on_close = False
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    release.set()
    server.shutdown()
    server.server_close()


def _pump_until(predicate, budget: float = 20.0) -> bool:
    app = _get_qapp()
    deadline = time.monotonic() + budget
    while not predicate() and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.005)
    return bool(predicate())


def _loopback(url: str) -> ProviderConfig:
    return ProviderConfig(provider_id="p", base_url=url, api_key="k", model="m", timeout=60)


def test_openai_stream_arrives_token_by_token(sse_server):
    """服务器一个词一个词地给，界面就要一个词一个词地收到，不许攒满一整块才放行。"""
    _get_qapp()
    service = ChatService()
    arrivals: list[float] = []
    done: list[str] = []
    service.delta.connect(lambda _rid, _text: arrivals.append(time.monotonic()))
    service.finished.connect(lambda _rid, text: done.append(text))
    service.send([{"role": "user", "content": "hi"}], _loopback(sse_server + "/slow"))
    assert _pump_until(lambda: done)
    assert done == ["".join(f"w{i} " for i in range(10))]
    assert arrivals[-1] - arrivals[0] > 0.4, "所有词挤在一起才到"


def test_stop_returns_at_once_while_the_server_is_silent(sse_server):
    """服务器吐了两个词就不说话：按「停止」时 GUI 线程不许陪着等，界面也立刻收到「已停止」。"""
    _get_qapp()
    service = ChatService()
    heard: list[str] = []
    stopped: list[str] = []
    service.delta.connect(lambda _rid, text: heard.append(text))
    service.stopped.connect(stopped.append)
    rid = service.send([{"role": "user", "content": "hi"}], _loopback(sse_server + "/stall"))
    assert _pump_until(lambda: "".join(heard) == "w0 w1 ")

    began = time.monotonic()
    service.stop()
    took = time.monotonic() - began

    assert took < 1.0, f"停止把 GUI 线程卡住了 {took:.1f} 秒"
    assert stopped == [rid]
    assert not service.busy, "停下之后就可以问下一句，不用等那条连接"


def test_stop_leaves_the_next_question_alone(sse_server):
    """上一条还堵着没退出，下一条照常收全；上一条之后的任何动静都不许冒出来。"""
    _get_qapp()
    service = ChatService()
    done: list[tuple[str, str]] = []
    failed: list[str] = []
    service.finished.connect(lambda rid, text: done.append((rid, text)))
    service.error.connect(lambda _rid, text: failed.append(text))
    service.send([{"role": "user", "content": "a"}], _loopback(sse_server + "/silent"))
    service.stop()
    second = service.send([{"role": "user", "content": "b"}], _loopback(sse_server + "/slow"))
    assert _pump_until(lambda: done)
    assert done[0][0] == second and done[0][1].startswith("w0 ")
    assert failed == []


def test_quitting_while_a_request_waits_for_the_server_exits_cleanly(sse_server, tmp_path):
    """请求还在等服务器时退出：进程带着自己的退出码离开，不是「QThread 运行中被销毁」的原生崩溃。"""
    script = tmp_path / "quit_while_waiting.py"
    script.write_text(textwrap.dedent("""
        import sys
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QApplication
        from pet.chat import service as chat_service
        from pet.chat.models import ProviderConfig

        app = QApplication([])
        service = chat_service.ChatService()
        service.started.connect(lambda _rid: QTimer.singleShot(500, app.quit))
        service.send([{"role": "user", "content": "hi"}],
                     ProviderConfig("p", base_url=sys.argv[1], api_key="k", timeout=60))
        code = app.exec()
        assert chat_service.workers_running(), "前提：退出时请求还卡着"
        print("cleaned up", flush=True)
        chat_service.exit_if_workers_running(code + 7)
        print("came back", flush=True)
    """), encoding="utf-8")
    root = Path(__file__).resolve().parent.parent
    result = subprocess.run(
        [sys.executable, str(script), sse_server + "/silent"], cwd=root, timeout=60,
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen",
             "PYTHONPATH": os.pathsep.join([str(root), os.environ.get("PYTHONPATH", "")])},
        capture_output=True, text=True, encoding="utf-8", errors="replace")
    assert result.returncode == 7, result.stderr
    assert result.stdout.split("\n")[0] == "cleaned up" and "came back" not in result.stdout


def test_exit_helper_does_nothing_when_no_request_is_left():
    from pet.chat import service as chat_service

    assert chat_service.exit_if_workers_running(3) is None
