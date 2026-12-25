# -*- coding: utf-8 -*-
"""Phase 4.3 后半 offscreen 单测：共享子系统接入 sprite 世界 + 自说自话 + 快速对话。

背景（PHASE4_DESIGN T1/D0 的另一半）：overlay 拓扑下 ``instances[].win`` 恒为
None，进程级共享子系统（agent_link / 全屏 watcher）的扇出集合为空
= 联动与自说自话静默缺失。本刀让 ``OverlayShell`` 成为扇出目标，并补齐
PetWindow 的呈现面。

覆盖：
1. （扇出目标见 test_agent_link_shared.py）；
2. 注入接线：AppShell.start() 把 ``shared.agent_link``
   注入壳（见 test_overlay_shell.py 的拓扑分支用例）；
3. （主动识屏的触发链用例随看屏幕一起删掉，ADR 0016）；
4. 气泡面：``show_bubble`` / ``show_alert`` 复用 window_alerts 的队列语义；
5. 显隐 pause/resume：``set_pet_visible`` 调监视器 pause/resume，且
   ``isVisible()`` 反映 overlay 可见性；
6. 快速对话：气泡可点 → ``open_quick_chat`` 锚定被点 sprite，回车走既有
   ChatService 链路；
7. 无聊天变体降级：``pet.quick_chat`` 导入失败 / ``enable_chat=False`` →
   静默 False、气泡保持全穿透；

纪律：同步直调（不 sleep 赌时序）、假屏假 sprite 复用既有测试件
（tests/test_overlay_window_capabilities.py）；真实 Qt 事件循环由 QApplication
单例提供，全部 offscreen。
"""
from __future__ import annotations

import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

import tests.test_overlay_window_capabilities as cap
import tests.test_sprite_menu_facade as fac
from pet.config import Config
from pet.overlay_shell import OverlayShell
from pet.sprite_behavior import STATE_ACTS
from pet.sprite_bubble import sprite_anchor_rect_global

app = QApplication.instance() or QApplication([])


# ---------------------------------------------------------------- 替身
class StubMonitor:
    """agent_link 监视器替身：只记 pause/resume。"""

    def __init__(self) -> None:
        self.paused = 0
        self.resumed = 0

    def pause(self) -> None:
        self.paused += 1

    def resume(self) -> None:
        self.resumed += 1


class _NoChatInstance(cap.CapInstance):
    """无聊天打包变体（pet.chat 被 excludes 排除）的实例面。"""

    enable_chat = False


def _make_shell(tmp_path, values=None, *, real_config=False,
                manager=None, instance=None):
    config = Config(base=tmp_path) if real_config else cap.CapConfig(tmp_path, values)
    if instance is None:
        instance = cap.CapInstance(config)
    else:
        instance.config = config
    screen = cap.FakeScreen((0, 0, 1920, 1080), (0, 0, 1920, 1040))
    shell = OverlayShell(
        app, instance, screen=screen,
        sprite_factory=lambda lib, pos, scale: cap.CapSprite(lib, pos, scale),
        agent_link_manager=manager)
    return shell, config


# ---------------------------------------------------------------- 2/3. 自说自话


def test_island_chat_show_pets_brings_the_real_overlay_back(tmp_path):
    """实机 bug（2026-10-11）：隐藏肥鱼后在岛对话气泡里点「显示肥鱼」，肥鱼没回来。

    用真实 OverlayShell 走一遍：隐藏 → AppShell 的气泡入口 → 合成窗必须重新可见，
    且岛的可见态是壳在显示之后同步的（不是入口自己抢先写的）。
    """
    from pet.app import AppShell

    shell, _ = _make_shell(tmp_path)
    marks: list = []
    app_shell = AppShell.__new__(AppShell)
    app_shell._overlay_shell = shell
    app_shell.island = None
    app_shell.island_chat = None
    shell._instance.shell = type("_Shell", (), {"island": type("_Island", (), {
        "set_pet_visible": staticmethod(marks.append)})()})()
    try:
        shell.overlay.show()
        shell.set_pet_visible(False)
        assert shell.overlay.isVisible() is False and marks == [False]

        app_shell._show_pets_from_island_chat()

        assert shell.overlay.isVisible() is True
        assert marks == [False, True]
    finally:
        shell._delete_runtime_marker()


# ---------------------------------------------------------------- 4. 气泡/提醒面
def test_alert_queue_reuses_window_alerts_semantics(tmp_path):
    """提醒队列：show_alert 一次只展示一个，resolve_alert 推进下一条。"""
    shell, _ = _make_shell(tmp_path)
    try:
        shell.overlay.show()
        shell.show_alert("审批 A", alert_id="a", buttons=[("同意", lambda: None)])
        assert shell._alert_current is not None
        shell.show_alert("提醒 B", alert_id="b", sticky=False)
        shell.show_alert("提醒 C", alert_id="c", sticky=False)
        assert [item["id"] for item in shell._alert_queue] == ["b", "c"]
        assert shell._alert_current["id"] == "a"

        shell.resolve_alert("a")
        assert shell._alert_current is None or shell._alert_current["id"] != "a"
        assert shell._speech_bubble is not None
    finally:
        shell._delete_runtime_marker()


def test_show_bubble_skipped_while_hidden_or_suppressed(tmp_path):
    """隐藏 / 设置页抑制期：普通气泡静默丢弃（window.show_bubble 语义）。"""
    shell, _ = _make_shell(tmp_path)
    try:
        shell.overlay.show()
        shell.set_bubble_suppressed(True)
        shell.show_bubble("不该出现")
        assert shell._speech_bubble._raw_text != "不该出现"
        shell.set_bubble_suppressed(False)
        shell.set_pet_visible(False)
        shell.show_bubble("还是不该出现")
        assert shell._speech_bubble._raw_text != "还是不该出现"
    finally:
        shell._delete_runtime_marker()


# ---------------------------------------------------------------- 5. 显隐 pause/resume
def test_set_pet_visible_pauses_and_resumes_subsystems(tmp_path):
    manager = StubMonitor()
    shell, _ = _make_shell(tmp_path, manager=manager)
    try:
        # 注入接线：构造参数落到壳属性（AppShell.start() 传的就是共享实例）
        assert shell.agent_link_manager is manager

        shell.set_pet_visible(True)
        assert shell.isVisible() is True
        assert manager.resumed == 1

        shell.set_pet_visible(False)
        assert shell.isVisible() is False
        assert manager.paused == 1

        shell.set_pet_visible(True)
        assert manager.resumed == 2
    finally:
        shell._delete_runtime_marker()


def test_fullscreen_autohide_pauses_subsystems(tmp_path):
    """全屏自动隐藏与手动隐藏同语义（legacy 走同一个 hide() → _pause_activity）。"""
    manager = StubMonitor()
    shell, _ = _make_shell(tmp_path, manager=manager)
    try:
        shell.overlay.show()
        shell._on_fullscreen_changed(True)
        assert shell.isVisible() is False
        assert manager.paused == 1
        shell._on_fullscreen_changed(False)
        assert shell.isVisible() is True
        assert manager.resumed == 1
    finally:
        shell._delete_runtime_marker()


# ---------------------------------------------------------------- 6. 快速对话
class _StubChatService:
    """ChatService 替身：只记 send 调用（不碰网络）。"""

    def __init__(self) -> None:
        self.busy = False
        self.sent: list = []

    def send(self, messages, config):
        self.sent.append((messages, config))
        return "req-1"

    def stop(self) -> None:
        pass


def test_bubble_click_opens_quick_chat_anchored_to_sprite(tmp_path):
    """气泡可点 → 快速对话输入，锚点 = 被点 sprite 的身体框（全局）。"""
    shell, config = _make_shell(tmp_path, real_config=True)
    try:
        shell.overlay.show()
        bubble = shell._speech_bubble
        assert bubble is not None
        assert shell.quick_chat_available() is True
        shell.show_bubble("点我聊天")
        # 普通气泡可点（旧路径 _set_speech_bubble_interactive 语义）
        assert not bubble.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

        bubble.clicked.emit()  # 真实信号槽 → _on_bubble_clicked → open_quick_chat
        quick = shell._quick_chat
        assert quick is not None
        anchor = quick.pet_window
        assert anchor.visible_content_rect() == sprite_anchor_rect_global(
            shell.sprite, shell.overlay.geometry().topLeft())
        assert quick.isVisible() is True
    finally:
        shell._close_quick_chat()
        shell._delete_runtime_marker()


def test_quick_chat_enter_sends_through_existing_chat_service(tmp_path):
    """回车发送走既有 ChatService/SessionStore 链路（不接新后端）。"""
    shell, config = _make_shell(tmp_path, real_config=True)
    try:
        shell.overlay.show()
        assert shell.open_quick_chat() is True
        quick = shell._quick_chat
        stub = _StubChatService()
        quick.service = stub
        quick.input.setText("主人今天也要加油")
        quick.input.returnPressed.emit()
        assert len(stub.sent) == 1
        messages, _settings = stub.sent[0]
        sent_user = [m.get("content") for m in messages if m.get("role") == "user"]
        assert len(sent_user) == 1 and sent_user[0].endswith("] 主人今天也要加油"), sent_user   # 本轮消息带时间标记
    finally:
        shell._close_quick_chat()
        shell._delete_runtime_marker()


def test_alert_bubble_click_is_noop(tmp_path):
    """交互/提醒气泡的主体点击必须是 no-op（按钮自身才是决策入口）。"""
    shell, config = _make_shell(tmp_path, real_config=True)
    try:
        shell.overlay.show()
        shell.show_alert("审批请求", alert_id="x", buttons=[("同意", lambda: None)])
        shell._speech_bubble.clicked.emit()
        assert shell._quick_chat is None
    finally:
        shell._close_quick_chat()
        shell._delete_runtime_marker()


# ---------------------------------------------------------------- 7. 无聊天变体降级
def test_no_chat_module_degrades_quietly(tmp_path, monkeypatch):
    """pet.chat 缺失（打包 excludes）→ ImportError 守卫静默降级为不可点。

    复现真实变体：``pet.quick_chat`` 的模块级 ``from .chat.service import
    ChatService`` 在无聊天打包里抛 ImportError（name = ``pet.chat.service``）。
    """
    monkeypatch.setitem(sys.modules, "pet.chat.service", None)
    monkeypatch.delitem(sys.modules, "pet.quick_chat", raising=False)
    shell, _ = _make_shell(tmp_path, real_config=True)
    try:
        shell.overlay.show()
        assert shell.quick_chat_available() is False
        assert shell.open_quick_chat() is False
        shell.show_bubble("无聊天变体也能冒泡")
        assert shell._speech_bubble._raw_text == "无聊天变体也能冒泡"
        assert shell._speech_bubble.testAttribute(
            Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    finally:
        shell._delete_runtime_marker()


def test_chat_disabled_degrades_quietly(tmp_path):
    """进程级 enable_chat=False（纯肥鱼版）→ 快速对话入口与气泡点击一起降级。"""
    shell, _ = _make_shell(tmp_path, real_config=True,
                           instance=_NoChatInstance(cap.CapConfig(tmp_path)))
    try:
        shell.overlay.show()
        assert shell.quick_chat_available() is False
        assert shell.open_quick_chat() is False
        shell.show_bubble("纯肥鱼版")
        assert shell._speech_bubble.testAttribute(
            Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    finally:
        shell._delete_runtime_marker()


# ---------------------------------------------------------------- 8. 联动动作面
def test_link_anim_requests_reach_behavior_controller(tmp_path):
    """request_link_anim/idle/switch_clip 落在行为控制器（不再是静默 no-op）。"""
    shell, _lib = fac._make_shell(tmp_path)
    try:
        shell.request_link_anim("act1")
        assert shell.sprite._clip_name == "act1"
        assert shell.behavior.state_of(shell.sprite) == STATE_ACTS

        shell.clear_pending_link_anim()
        assert shell._pending_link_anim is None

        # 一次性动作播放中：联动请求存为待播，不打断
        shell.request_link_anim("act1")
        assert shell._pending_link_anim == "act1"
        # 动作播完（状态机收口）→ extras 链观测下降边沿，接续待播
        shell.behavior.forget(shell.sprite)
        shell._link_chain._was_busy = True
        shell._link_chain.tick([shell.sprite], 0.016)
        assert shell._pending_link_anim is None
        assert shell.sprite._clip_name == "act1"

        # 一次性动作在播时回待机请求不打断（让它自然播完）
        shell.request_link_idle()
        assert shell.sprite._clip_name == "act1"
        shell.behavior.forget(shell.sprite)
        shell.request_link_idle()
        assert shell.sprite._clip_name == "idle1"
    finally:
        shell._delete_runtime_marker()


def test_link_chain_asks_provider_after_one_shot_ends(tmp_path):
    """联动动作链接续：一次性动作播完 → 问 provider 要下一个（_on_anim_ended 等价）。"""
    shell, lib = fac._make_shell(tmp_path)
    lib.acts.append("act2")
    lib._clips["act2"] = lib._clips["act1"]
    try:
        shell.set_link_next_provider(lambda: "act2")
        shell.request_link_anim("act1")
        assert shell.sprite._clip_name == "act1"

        shell.behavior.forget(shell.sprite)   # 一次性动作播完
        shell._link_chain._was_busy = True
        shell._link_chain.tick([shell.sprite], 0.016)
        assert shell.sprite._clip_name == "act2"
        assert shell._link_anim_current == "act2"
    finally:
        shell._delete_runtime_marker()
