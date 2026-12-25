# -*- coding: utf-8 -*-
"""聊天窗「关闭即销毁」回归（4.4.0，用户实机反馈：关窗后内存不返还）。

背景：完整聊天窗此前是**进程级缓存单例**——``closeEvent`` 只 ``hide()``，
``PetInstance`` 一直持引用，关窗后整棵控件树常驻到进程结束。探针
（``.scratch/chat-window-close/probe_window_lifetime.py``）证实两件事：
反复开关**不涨**（不是泄漏），但一次开窗的驻留再也不还（modern 61 控件 /
约 975 KiB pet 分配）。改成关闭即销毁后，本文件钉住三条契约：

1. 关窗之后 C++ 对象真的没了（``shiboken6.isValid`` False），实例槽位清空
   （否则下次打开会 show 一个已排队删除的对象）；
2. 重开是新对象，且发消息链路照常走到 ``service.send`` 并落库；
3. 反复开关不泄漏：存活控件回到基线、「回复完成」全局订阅数不翻倍。
"""

from __future__ import annotations

import gc
import os
import threading
import time
import types
import weakref

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication, QEvent, QRect  # noqa: E402
from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

import shiboken6  # noqa: E402

from pet.app import PetInstance  # noqa: E402
from pet.chat.service import ChatService  # noqa: E402
from pet.config import Config  # noqa: E402

app = QApplication.instance() or QApplication([])


# ---------------------------------------------------------------- 夹具
def _pump_deferred() -> None:
    """把事件队列与 deleteLater 都跑干净（销毁断言必须这么等）。"""
    for _ in range(3):
        app.processEvents()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    gc.collect()


def _pump_until(predicate, budget: float = 5.0) -> bool:
    deadline = time.time() + budget
    while time.time() < deadline:
        app.processEvents()
        if predicate():
            return True
        time.sleep(0.01)
    return predicate()


class _FakePet(QWidget):
    """桌宠宿主替身（真实壳要拉起 ffmpeg 素材库，单测跑不了）。

    既当壳也当合成窗（``overlay``）：聊天面只会用到可见身体框、位置监听、聊天状态回写。
    """

    def __init__(self) -> None:
        super().__init__()
        self.setGeometry(QRect(100, 100, 240, 240))
        self.position_listeners: list = []
        self.overlay, self.sprite = self, object()

    def visible_content_rect(self) -> QRect:
        return self.geometry()

    def add_position_listener(self, _sprite, listener) -> None:
        if listener not in self.position_listeners:
            self.position_listeners.append(listener)

    def remove_position_listener(self, _sprite, listener) -> None:
        if listener in self.position_listeners:
            self.position_listeners.remove(listener)

    def set_bubble_suppressed(self, on: bool) -> None:
        pass


def _make_instance(tmp_path) -> PetInstance:
    shell = types.SimpleNamespace(
        enable_chat=True,
        chat_build_capable=True,
        system_notify=lambda *a, **k: None,
        island=None,
        island_chat=None,
        _settings_child_active=False,
        _refresh_tray_menu=lambda: None,
        instance=None,
        win=None,
    )
    inst = PetInstance(shell, Config(base=tmp_path))
    shell.instance = inst
    shell.win = shell.pet = _FakePet()
    shell.pet.show()
    return inst


def _open(inst: PetInstance):
    inst.open_chat()
    return inst.chat_window


def _close(win) -> None:
    win.close()
    _pump_deferred()


def _close_if_alive(window) -> None:
    """收尾用：聊天窗「关闭即销毁」，已销毁的对象不能再 close()。"""
    if window is not None and shiboken6.isValid(window):
        window.close()


def _open_close_cycle(inst: PetInstance):
    """开→关一轮，只把 weakref 交回来：不留强引用，才能判定对象真被回收。"""
    win = _open(inst)
    refs = (weakref.ref(win), weakref.ref(win.service))
    _close(win)
    return refs


# ---------------------------------------------------------------- 契约 1：关闭即销毁
def test_chat_window_is_destroyed_on_close(tmp_path):
    """关窗之后窗口对象必须真的没了，实例上的引用位一起清空。"""
    inst = _make_instance(tmp_path)
    win = _open(inst)
    try:
        assert win.isVisible()
        assert win.isWindow()

        _close(win)

        assert not shiboken6.isValid(win), "关窗后 C++ 对象仍存活（还是缓存单例）"
        assert inst.chat_window is None
    finally:
        obj = inst.chat_window
        if obj is not None and shiboken6.isValid(obj):
            obj.deleteLater()
        _pump_deferred()


def test_close_detaches_pet_position_listener(tmp_path):
    """销毁前必须解除桌宠位置监听（对齐点：set_pet_window(None)），否则监听表常驻。"""
    inst = _make_instance(tmp_path)
    inst.config.set("chat_follow_pet", True)
    inst.config.save()
    win = _open(inst)
    try:
        assert len(inst.shell.pet.position_listeners) == 1, "跟随桌宠应先注册一个位置监听"

        _close(win)

        assert inst.shell.pet.position_listeners == [], "关窗后位置监听没解除"
    finally:
        _pump_deferred()


# ---------------------------------------------------------------- 契约 2：重开可用
def test_open_twice_while_visible_reuses_the_same_window(tmp_path):
    """窗口没关时再点一次「AI 对话」：复用同一只，不许叠出第二个窗口。"""
    inst = _make_instance(tmp_path)
    first = _open(inst)
    try:
        second = _open(inst)
        assert second is first, "重复打开叠出了第二个聊天窗"
    finally:
        _close_if_alive(first)
        _pump_deferred()


def test_reopen_builds_fresh_window_and_message_path_still_works(tmp_path):
    """重开必须是新对象，且「发一条消息」的完整链路仍然通到 provider 并落库。"""
    inst = _make_instance(tmp_path)
    first = _open(inst)
    first_id = id(first)
    _close(first)

    class _Provider:
        calls = 0

        def stream(self, messages, config, cancel):
            type(self).calls += 1
            yield "重开后的回答"

    win = _open(inst)
    try:
        assert id(win) != first_id, "重开复用了旧对象（销毁路径没生效）"
        win.service.provider = _Provider()
        win.composer.input.setPlainText("关掉再打开还能聊吗")
        win.send_message()
        assert _pump_until(
            lambda: bool(win.session.messages)
            and win.session.messages[-1].role == "assistant"
        ), "重开后的窗口没能收到回答"
        assert _Provider.calls == 1, "消息没有走到 service.send"
        assert win.session.messages[-1].content == "重开后的回答"
    finally:
        _close(win)


# ---------------------------------------------------------------- 契约 3：反复开关不涨
def test_repeated_open_close_does_not_leak_widgets_or_subscriptions(tmp_path):
    """开-关 三轮：存活控件回到基线，进程级「回复完成」订阅数不翻倍。"""
    inst = _make_instance(tmp_path)
    _pump_deferred()

    baseline_widgets = len(QApplication.allWidgets())
    baseline_listeners = len(ChatService._global_finished_listeners)
    window_refs: list[weakref.ref] = []
    service_refs: list[weakref.ref] = []

    for _ in range(3):
        win = _open(inst)
        assert len(QApplication.allWidgets()) > baseline_widgets, "开窗没有建出控件（前置不成立）"
        window_refs.append(weakref.ref(win))
        service_refs.append(weakref.ref(win.service))
        del win
        _open_close_cycle(inst)  # 每轮再多走一次「关→再开→再关」
        _pump_deferred()

    assert len(QApplication.allWidgets()) == baseline_widgets, "关窗后存活控件没有回到基线"
    assert len(ChatService._global_finished_listeners) == baseline_listeners, (
        "打开/关闭聊天窗不得改变进程级回复订阅表"
    )
    # 窗口与 ChatService 都不许被引用链挂着（关窗即销毁 + Qt 断连的对称点）
    assert all(ref() is None for ref in window_refs), "关窗后仍有 Python 引用链挂着窗口"
    assert all(ref() is None for ref in service_refs), "关窗后 ChatService 仍被引用链挂着"


# ---------------------------------------------------------------- 收口细节
def test_close_while_streaming_still_destroys_window(tmp_path):
    """在飞请求关窗：先 stop 再销毁，不许带着运行中的 QThread 一起死。"""
    inst = _make_instance(tmp_path)
    win = _open(inst)

    class _SlowProvider:
        def stream(self, messages, config, cancel):
            for _ in range(200):
                if cancel.wait(timeout=0.01):
                    return
                yield "…"

    win.service.provider = _SlowProvider()
    win.composer.input.setPlainText("慢慢答")
    win.send_message()
    assert _pump_until(lambda: win.service.busy), "请求没有进入在飞状态（前置不成立）"

    _close(win)
    assert not shiboken6.isValid(win), "在飞请求关窗后窗口没有销毁"
    assert inst.chat_window is None
    _pump_deferred()


def test_closing_does_not_wait_for_requests_that_are_still_blocked(tmp_path):
    """停下的那条和正在跑的那条都堵着没退：窗口照样当场销毁，线程由 service 模块拿着，不会带崩进程。"""
    from pet.chat import service as chat_service

    inst = _make_instance(tmp_path)
    win = _open(inst)
    release = threading.Event()

    class _Stuck:
        started = 0

        def stream(self, messages, config, cancel):
            type(self).started += 1
            release.wait(60)
            yield "迟到的回答"

    win.service.provider = _Stuck()
    for question in ("第一句", "第二句"):
        win.composer.input.setPlainText(question)
        win.send_message()
        win.service.stop()
    assert _pump_until(lambda: _Stuck.started == 2)
    try:
        _close(win)
        assert not shiboken6.isValid(win)
        assert chat_service.workers_running(), "前提：两条请求都还堵着"
    finally:
        release.set()
    assert _pump_until(lambda: not chat_service.workers_running(), budget=20.0)
    _pump_deferred()


def test_clicking_the_finished_notice_reopens_a_closed_window(tmp_path):
    """「回复完成」的通知还挂着、聊天窗已经关了（即销毁）：点它要重新打开，不能抛异常。"""
    inst = _make_instance(tmp_path)
    clicks = []
    inst.shell.system_notify = lambda _title, _message, on_click=None: clicks.append(on_click)
    win = _open(inst)
    win._show_system_notice("回复完成", "点击查看")
    _close(win)
    clicks[0]()
    try:
        assert inst.chat_window is not None and inst.chat_window.isVisible()
    finally:
        _close(inst.chat_window)


def test_flash_hint_timer_uses_context_object(tmp_path, monkeypatch):
    """提示栏 5s 复位定时器必须带上下文对象：关闭即销毁后定时器自动取消，
    不回调已删控件（ubuntu CI 实测 RuntimeError: QLabel already deleted——
    缓存单例时代窗口永不销毁，这条是潜伏隐患，关闭即销毁把它变成生产路径）。"""
    import pet.chat.widgets as widgets_mod

    inst = _make_instance(tmp_path)
    win = _open(inst)
    try:
        calls = []
        monkeypatch.setattr(widgets_mod.QTimer, "singleShot",
                            lambda *a, **kw: calls.append(a))
        flash = getattr(win, "_flash_notice", None) or getattr(win, "_flash_hint", None)
        if flash is None:
            composer = getattr(win, "composer", None)
            flash = getattr(composer, "_flash_notice", None) or getattr(composer, "_flash_hint", None)
        assert flash is not None
        flash("测试提示")
        timed = [a for a in calls if a and a[0] == 5000]
        assert timed, "没有找到 5s 复位定时器"
        assert all(len(a) >= 3 for a in timed), f"定时器未带上下文对象（销毁即取消）: {timed}"
    finally:
        obj = inst.chat_window
        if obj is not None and shiboken6.isValid(obj):
            obj.deleteLater()
        inst.chat_window = None


def test_esc_close_also_runs_full_cleanup(tmp_path):
    """Esc 关窗（reject→done，不经 closeEvent）必须跑完整收尾：销毁窗口、
    清缓存槽、停止生成、解除桌宠位置监听——发版终审 A1：Esc 曾绕过
    closeEvent 里的全部收尾，留下指向已销毁窗口的监听（pet 每移动一次
    tick 就抛 RuntimeError）。"""
    from PySide6.QtCore import QEvent, Qt
    from PySide6.QtGui import QKeyEvent

    inst = _make_instance(tmp_path)
    inst.config.set("chat_follow_pet", True)
    inst.config.save()
    win = _open(inst)
    try:
        assert len(inst.shell.pet.position_listeners) == 1
        esc = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier)
        win.keyPressEvent(esc)
        _pump_deferred()
        assert not shiboken6.isValid(win), "Esc 后窗口仍存活"
        assert inst.shell.pet.position_listeners == [], "Esc 后位置监听没解除"
        assert inst.chat_window is None
    finally:
        _pump_deferred()
