"""聊天请求的收发：一条提问一个工作线程，回调都回到 GUI 线程。

「停止」当场见效，不等网络：``stop()`` 只置取消标记，关连接交给一个守护线程，随即发 ``stopped``。
被停下的线程可能还堵在读取里，要等服务器说话或超时才退，所以它们由模块级的 ``_running`` 拿着——
``QThread`` 运行中被销毁会让整个进程崩掉，而发起它的窗口多半早就关了。
"""
from __future__ import annotations

import inspect
import logging
import os
import threading
import uuid
from typing import Any

import shiboken6
from PySide6.QtCore import QObject, Qt, QThread, Signal
from PySide6.QtWidgets import QApplication

from .anthropic_provider import RoutingProvider
from .models import ProviderConfig
from ..i18n import t

#: 还没退出的请求线程（GUI 线程读写）。见模块说明
_running: set["_Worker"] = set()


def workers_running() -> bool:
    """还有没有没退出的请求线程（含已经停下、但还堵在读取里的）。"""
    return any(worker.isRunning() for worker in list(_running))


def exit_if_workers_running(code: int) -> None:
    """退出收尾**全部做完之后**调：还有请求线程堵着就直接结束进程，否则什么都不做。

    照常退出的话，解释器会在线程还跑着时拆掉 ``QThread``，Qt 随即中止进程（0xC0000409）。
    """
    if workers_running():
        logging.info("还有聊天请求没等到服务器回应，直接结束进程")
        logging.shutdown()
        os._exit(code)


def _close_responses(responses: list) -> None:
    for response in responses:
        try:
            response.close()
        except Exception:  # noqa: BLE001 - 连接已经断了，或者正被读着
            pass


class _Worker(QThread):
    """跑一条请求。被取消后不再发任何信号（「已停止」由 ``ChatService.stop`` 当场说）。"""

    delta_received = Signal(str)
    completed = Signal(str)
    failed = Signal(str)

    def __init__(self, provider, messages, config, cancel):
        super().__init__()
        self.provider = provider
        self.messages = messages
        self.config = config
        self.cancel = cancel
        self._responses: list = []

    def cancel_response(self) -> None:
        """取消并关掉连接。不在调用线程里关：``HTTPResponse.close()`` 要等正在读的线程让出锁，
        服务器不说话时一等就是整个超时时长。"""
        self.cancel.set()
        responses = list(self._responses)
        if responses:
            threading.Thread(target=_close_responses, args=(responses,), daemon=True, name="chat-cancel").start()

    def run(self) -> None:
        parts: list[str] = []
        try:
            kwargs = {}
            if "response_holder" in inspect.signature(self.provider.stream).parameters:
                kwargs["response_holder"] = self._responses
            for text in self.provider.stream(self.messages, self.config, self.cancel, **kwargs):
                if self.cancel.is_set():
                    return
                parts.append(text)
                self.delta_received.emit(text)
        except Exception as exc:  # noqa: BLE001 - 任何失败都要说给界面听
            if not self.cancel.is_set():
                self.failed.emit(self._without_key(str(exc)))
            return
        if self.cancel.is_set():
            return
        reply = "".join(parts)
        if reply.strip():
            self.completed.emit(reply)
        else:
            self.failed.emit(t("chat.window.model_returned_nothing_try_again"))

    def _without_key(self, message: str) -> str:
        """有的服务把收到的 Key 抄在报错里，而这句话会显示在气泡和通知上。"""
        key = str(getattr(self.config, "api_key", "") or "")
        return message.replace(key, "…") if key else message


class ChatService(QObject):
    started = Signal(str)
    delta = Signal(str, str)
    finished = Signal(str, str)
    error = Signal(str, str)
    stopped = Signal(str)

    # 进程级「回复完成」订阅（灵动岛事件动效等）：AppShell 注册一次，
    # 回调总在 GUI 线程执行（worker→本对象的链路全是 QueuedConnection）。
    _global_finished_listeners: list = []

    @classmethod
    def register_global_finished(cls, callback):
        if callback not in cls._global_finished_listeners:
            cls._global_finished_listeners.append(callback)

    @classmethod
    def unregister_global_finished(cls, callback):
        if callback in cls._global_finished_listeners:
            cls._global_finished_listeners.remove(callback)

    def __init__(self, provider=None, parent=None):
        super().__init__(parent)
        self.provider = provider or RoutingProvider()
        self._request_id: str | None = None
        self._worker: _Worker | None = None       # 当前这一问；停下 / 答完 / 出错即清空
        self._workers: set[_Worker] = set()       # 本对象发起、还没退出的全部线程
        app = QApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self.shutdown)

    @property
    def busy(self) -> bool:
        return self._worker is not None

    def send(self, messages: list[dict[str, Any]], config: ProviderConfig, request_id=None) -> str:
        self.stop()
        rid = request_id or uuid.uuid4().hex
        worker = _Worker(self.provider, messages, config, threading.Event())
        self._request_id, self._worker = rid, worker
        self._workers.add(worker)
        _running.add(worker)
        # 全部显式 QueuedConnection：直连的话 lambda 会在工作线程里跑，与 GUI 线程抢着读写这些字段
        worker.delta_received.connect(lambda text, rid=rid: self._delta(rid, text), Qt.QueuedConnection)
        worker.completed.connect(lambda text, rid=rid: self._finished(rid, text), Qt.QueuedConnection)
        worker.failed.connect(lambda text, rid=rid: self._error(rid, text), Qt.QueuedConnection)
        worker.finished.connect(lambda w=worker: self._forget(w), Qt.QueuedConnection)
        self.started.emit(rid)
        worker.start()
        return rid

    def stop(self) -> None:
        """停下当前这一问，当场发 ``stopped``；那条线程之后的任何动静都不再理会。"""
        if self._worker is None:
            return
        self._worker.cancel_response()
        rid = self._close_request()
        self.stopped.emit(rid)

    def shutdown(self) -> bool:
        """退出时：停下并短等在飞的线程。返回是否全退了；没退的留在 ``_running`` 里，
        由 ``exit_if_workers_running`` 收场。"""
        self.stop()
        for worker in list(self._workers):
            if worker.isRunning():
                worker.wait(1500)
        return not any(worker.isRunning() for worker in self._workers)

    def _close_request(self) -> str:
        rid, self._request_id, self._worker = self._request_id, None, None
        return rid

    def _current(self, rid) -> bool:
        # 本对象可能已随窗口销毁，而线程发出的信号还排在队列里
        return rid == self._request_id and shiboken6.isValid(self)

    def _delta(self, rid, text):
        if self._current(rid):
            self.delta.emit(rid, text)

    def _finished(self, rid, text):
        if not self._current(rid):
            return
        self._close_request()
        self.finished.emit(rid, text)
        for callback in list(type(self)._global_finished_listeners):
            try:
                callback(text)
            except Exception:
                logging.getLogger(__name__).exception("「回复完成」订阅者出错")

    def _error(self, rid, text):
        if self._current(rid):
            self._close_request()
            self.error.emit(rid, text)

    def _forget(self, worker) -> None:
        self._workers.discard(worker)
        _running.discard(worker)
