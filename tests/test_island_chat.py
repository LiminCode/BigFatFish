# -*- coding: utf-8 -*-
"""灵动岛对话气泡：肥鱼隐藏时岛作为对话代理（点击弹气泡 / 回复到达预览）。

覆盖：岛单击路由（hidden_chat × click_action × 肥鱼可见性）、
IslandChatBubble 锚定定位与预览态、AppShell 接线（可用性判定、
点击开关切换、显示肥鱼、回复到达自动弹出与在场守卫）。
"""
from __future__ import annotations

import threading
import time
from pathlib import Path
from types import SimpleNamespace

from PySide6.QtWidgets import QApplication

from pet.app import AppShell
from pet.chat.service import ChatService
from pet.config import Config
from pet.dynamic_island import DynamicIsland
from pet.island_chat import IslandChatBubble


def _qapp() -> QApplication:
    return QApplication.instance() or QApplication([])


# ------------------------------------------------------------ 岛侧路由
def _island(tmp_path: Path, **overrides) -> DynamicIsland:
    cfg = Config(base=tmp_path)
    data = {
        "enabled": True, "show_icon": True, "show_name": True,
        "show_info": True, "info_mode": "time", "custom_text": "",
        "show_status": True, "style": "dark", "x": 400, "y": 300,
    }
    data.update(overrides)
    cfg.set("dynamic_island", data)
    return DynamicIsland(cfg)


def _click(widget) -> None:
    from PySide6.QtCore import QEvent, QPointF, Qt
    from PySide6.QtGui import QMouseEvent

    center = widget.geometry().center()
    local = widget.mapFromGlobal(center)
    press = QMouseEvent(QEvent.Type.MouseButtonPress, QPointF(local), QPointF(center),
                        Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton,
                        Qt.KeyboardModifier.NoModifier)
    release = QMouseEvent(QEvent.Type.MouseButtonRelease, QPointF(local), QPointF(center),
                          Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton,
                          Qt.KeyboardModifier.NoModifier)
    widget.mousePressEvent(press)
    widget.mouseReleaseEvent(release)


def _teardown_island(island: DynamicIsland) -> None:
    island.hide()
    island.deleteLater()


def test_click_when_pet_hidden_expands_the_card(tmp_path):
    """肥鱼隐藏时单击胶囊照常展开卡片（2026-10-11 用户要求）。

    此前（hidden_chat 开）隐藏时单击改弹岛对话气泡，卡片上的 Claude Code 会话与
    「最近的对话」就点不开了。恢复肥鱼的入口是卡片上的「显示肥鱼」。
    """
    _qapp()
    island = _island(tmp_path)
    try:
        island.show()
        island.set_pet_visible(False)  # 聚合可见态：全部隐藏
        cards, toggles = [], []
        island.card_expanded.connect(lambda: cards.append(1))
        island.toggle_pet_requested.connect(lambda: toggles.append(1))
        _click(island)
        island._finish_animations()
        assert cards == [1]
        assert island._debug_state()["mode"] == "expanded"
        assert island._card_toggle_btn.text() == "显示肥鱼"
        island._card_toggle_btn.click()
        assert toggles == [1]
        assert not hasattr(island, "chat_requested"), "隐藏时弹对话气泡的路由已去掉"
    finally:
        island.collapse_card()
        _teardown_island(island)


def test_click_when_pet_visible_still_expands_card(tmp_path):
    """肥鱼可见：单击展开卡片。"""
    _qapp()
    island = _island(tmp_path)
    try:
        island.show()
        island.set_pet_visible(True)
        cards = []
        island.card_expanded.connect(lambda: cards.append(1))
        _click(island)
        island._finish_animations()
        assert cards == [1]
        assert island._debug_state()["mode"] == "expanded"
    finally:
        island.collapse_card()
        _teardown_island(island)


def test_click_toggle_pet_action_unaffected(tmp_path):
    """click_action=toggle_pet：肥鱼隐藏时单击仍是旧行为（发 clicked）。"""
    _qapp()
    island = _island(tmp_path, click_action="toggle_pet")
    try:
        island.show()
        island.set_pet_visible(False)
        clicked, cards = [], []
        island.clicked.connect(lambda: clicked.append(1))
        island.card_expanded.connect(lambda: cards.append(1))
        _click(island)
        assert clicked == [1]
        assert cards == []
    finally:
        _teardown_island(island)


def test_click_hidden_chat_disabled_also_expands_card(tmp_path):
    """hidden_chat 关：肥鱼隐藏时单击同样展开卡片（开关不再影响单击）。"""
    _qapp()
    island = _island(tmp_path, hidden_chat=False)
    try:
        island.show()
        island.set_pet_visible(False)
        cards = []
        island.card_expanded.connect(lambda: cards.append(1))
        _click(island)
        island._finish_animations()
        assert cards == [1]
    finally:
        island.collapse_card()
        _teardown_island(island)


# ------------------------------------------------------------ 气泡本体
def test_island_chat_bubble_positions_below_and_flips_above(tmp_path):
    """锚定岛定位：默认岛下方（尾巴朝上），岛贴近屏幕底部时翻到上方。"""
    app = _qapp()
    island = _island(tmp_path)
    bubble = IslandChatBubble(Config(base=tmp_path))
    try:
        island.show()
        avail = app.primaryScreen().availableGeometry()
        # 岛在屏幕上部 → 气泡在岛下方，尾巴朝上
        island.move(avail.center().x(), avail.top() + 40)
        bubble._anchor = island
        bubble.position_near_pet()
        assert bubble.geometry().top() >= island.geometry().bottom()
        assert bubble._tail_up is True
        # 岛贴底 → 气泡翻到岛上方，尾巴朝下
        island.move(avail.center().x(), avail.bottom() - island.height() - 4)
        bubble.position_near_pet()
        assert bubble.geometry().bottom() <= island.geometry().top()
        assert bubble._tail_up is False
        # 气泡整体不出屏幕可用区
        assert bubble.geometry().right() <= avail.right()
        assert bubble.geometry().left() >= avail.left()
    finally:
        bubble.close()
        bubble.deleteLater()
        _teardown_island(island)


def test_island_chat_show_reply_display_only(tmp_path):
    """预览回复：只改展示文本，不产生新的在途请求、不落库。"""
    _qapp()
    cfg = Config(base=tmp_path)
    bubble = IslandChatBubble(cfg)
    try:
        before = list(bubble.session.messages)
        bubble.show_reply("你好呀")
        assert bubble._reply_full == "你好呀"
        assert "你好呀" in bubble.output.text()   # 回复按 Markdown 渲染（RichText），text() 是 HTML
        assert bubble._active_request_id is None
        assert list(bubble.session.messages) == before  # 不动会话历史
        assert not bubble.service.busy
    finally:
        bubble.close()
        bubble.deleteLater()


def test_island_chat_show_pet_button(tmp_path):
    """「显示肥鱼」按钮发出 show_pet_requested。"""
    _qapp()
    bubble = IslandChatBubble(Config(base=tmp_path))
    try:
        hits = []
        bubble.show_pet_requested.connect(lambda: hits.append(1))
        bubble.show_pet_btn.click()
        assert hits == [1]
    finally:
        bubble.close()
        bubble.deleteLater()


# ------------------------------------------------------------ AppShell 接线
def _make_shell(tmp_path: Path, **island_cfg) -> AppShell:
    cfg = Config(base=tmp_path)
    cfg.set("dynamic_island", {
        "enabled": True, "x": 400, "y": 300,
        **island_cfg,
    })
    shell = AppShell.__new__(AppShell)
    shell.config = cfg
    shell.island = None
    shell.island_chat = None
    shell.instance = None
    shell._overlay_shell = None
    return shell


def _overlay(*, visible: bool) -> SimpleNamespace:
    """``OverlayShell`` 替身：可见性 + 显隐 + 岛墙挂接。"""
    window = SimpleNamespace(visible=visible)
    window.isVisible = lambda: window.visible
    return SimpleNamespace(overlay=window, isVisible=window.isVisible, attach_island=lambda island: None,
                           set_pet_visible=lambda on: setattr(window, "visible", bool(on)))


def _teardown_shell(shell) -> None:
    island = getattr(shell, "island", None)
    if island is not None:
        island.hide()
        island.deleteLater()
    bubble = getattr(shell, "island_chat", None)
    if bubble is not None:
        bubble.close()
        bubble.deleteLater()
    ChatService.unregister_global_finished(shell._on_global_chat_finished)
    QApplication.processEvents()


def test_island_chat_availability_gates(tmp_path):
    """可用性判定：岛未建 / hidden_chat 关 → 不可用；岛建好 → 可用。"""
    _qapp()
    shell = _make_shell(tmp_path, hidden_chat=False)
    try:
        assert shell._island_chat_available() is False  # 岛未创建
        shell._sync_dynamic_island()
        assert shell._island_chat_available() is False  # hidden_chat 关
        cfg = dict(shell.config.get("dynamic_island"))
        cfg["hidden_chat"] = True
        shell.config.set("dynamic_island", cfg)
        assert shell._island_chat_available() is True
        shell.enable_chat = False  # no-chat 打包变体（setter 缓存 _enable_chat）
        assert shell._island_chat_available() is False
    finally:
        _teardown_shell(shell)


def test_shell_no_longer_routes_a_hidden_click_to_the_chat_bubble(tmp_path):
    """隐藏时单击岛由岛自己展开卡片；AppShell 不再有把它接到对话气泡的入口。

    纯肥鱼版（打包时排除 `pet.chat`）此前靠这条入口把肥鱼叫回来（2026-09-23 的
    「点灵动岛没反应」修复）；现在所有构建都走卡片上的「显示肥鱼」，那个死锁
    的前提（单击被路由到不存在的气泡）不复存在。
    """
    _qapp()
    shell = _make_shell(tmp_path)
    try:
        shell._sync_dynamic_island()
        assert not hasattr(shell, "_chat_from_island")
        shell.island.set_pet_visible(False)
        shell.island.show()
        _click(shell.island)
        shell.island._finish_animations()
        assert shell.island._debug_state()["mode"] == "expanded"
        assert shell.island_chat is None, "单击不该再建对话气泡"
    finally:
        shell.island.collapse_card()
        _teardown_shell(shell)


def test_shell_show_pets_from_island_chat(tmp_path):
    """气泡内「显示肥鱼」：调 set_pet_visible(True) 并收起气泡（无实例时不出错）。"""
    _qapp()
    shell = _make_shell(tmp_path)
    shell._overlay_shell = _overlay(visible=False)
    try:
        shell._sync_dynamic_island()
        shell.island.set_pet_visible(False)
        shell._overlay_shell.set_pet_visible = shell.island.set_pet_visible  # 真壳自己同步岛
        shell._show_island_chat(activate=True)
        bubble = shell.island_chat
        assert bubble is not None and bubble.isVisible()
        shell._show_pets_from_island_chat()
        QApplication.processEvents()
        assert shell.island._pet_visible is True
        assert not bubble.isVisible()
    finally:
        _teardown_shell(shell)


def test_shell_auto_pop_on_global_chat_finished_when_hidden(tmp_path):
    """肥鱼隐藏 + 回复到达：自动弹预览气泡（不激活）；回复文本进展示层。"""
    _qapp()
    shell = _make_shell(tmp_path)
    try:
        shell._sync_dynamic_island()
        shell.island.set_pet_visible(False)
        shell._on_global_chat_finished("半夜好呀")
        bubble = shell.island_chat
        assert bubble is not None and bubble.isVisible()
        assert QApplication.activeWindow() is not bubble  # 预览态不抢焦点
        assert bubble._reply_full == "半夜好呀"
        assert bubble._auto_collapse.isActive()  # 超时自动收回已排程
        # 岛气泡在场（多半自己刚回完话）：不重复弹、不重置锚定状态
        shell._on_global_chat_finished("第二条")
        assert bubble._reply_full == "半夜好呀"
    finally:
        _teardown_shell(shell)


def test_shell_no_auto_pop_when_pet_visible(tmp_path):
    """肥鱼可见：回复到达只推动效，不弹岛气泡。"""
    _qapp()
    shell = _make_shell(tmp_path)

    shell._overlay_shell = _overlay(visible=True)
    try:
        shell._sync_dynamic_island()
        shell.island.set_pet_visible(True)
        shell._on_global_chat_finished("在的")
        assert shell.island_chat is None
    finally:
        _teardown_shell(shell)


def test_shell_no_auto_pop_when_full_chat_window_open(tmp_path):
    """肥鱼隐藏但完整聊天窗开着：回复已有去处，不弹岛预览。"""
    _qapp()
    shell = _make_shell(tmp_path)

    class _ChatWin:
        @staticmethod
        def isVisible():
            return True  # 聊天窗开着

    shell.instance = SimpleNamespace(chat_window=_ChatWin())
    try:
        shell._sync_dynamic_island()
        shell.island.set_pet_visible(False)
        shell._on_global_chat_finished("看聊天窗就好")
        assert shell.island_chat is None
    finally:
        _teardown_shell(shell)


# ------------------------------------------------------ 隐藏期 DSH 反馈改道


def test_island_chat_feedback_preview(tmp_path):
    """反馈气泡：预览式弹出（不抢焦点）、文案/字幕就位、按注入时长收回。"""
    _qapp()
    island = _island(tmp_path)
    bubble = IslandChatBubble(Config(base=tmp_path))
    try:
        bubble.show_feedback(island, "DSH 正在认真想办法……", subtitle="DSH", duration_ms=1234)

        assert bubble.isVisible()
        assert QApplication.activeWindow() is not bubble, "预览式弹出不抢焦点"
        assert bubble._auto_collapse.isActive()
        assert bubble._auto_collapse.interval() == 1234
        assert "认真想办法" in bubble.output.text()
        assert bubble.hint_label.text() == "DSH"
    finally:
        bubble.close()
        bubble.deleteLater()
        _teardown_island(island)


def test_island_feedback_does_not_push_out_an_answer_in_flight(tmp_path):
    """在岛气泡里问了一句，答案没到之前来了条联动消息（或别处的回复）：气泡留给这一问，
    不换字、不开始倒计时收回；答案到了照常显示并落库。消息本身已经进了消息记录。"""
    _qapp()
    island = _island(tmp_path)
    bubble = IslandChatBubble(Config(base=tmp_path))
    release = threading.Event()

    class _Provider:
        def stream(self, messages, config, cancel):
            release.wait(60)
            yield "答案"

    bubble.service.provider = _Provider()
    try:
        bubble.show_for_island(island)
        bubble.input.setText("问题")
        bubble._send()
        bubble.show_feedback(island, "Claude 干完了", subtitle="Claude", duration_ms=1234)
        bubble.show_for_island(island, activate=False, reply_text="别处的回复")
        assert bubble._reply_full == "" and not bubble._auto_collapse.isActive()
        release.set()
        deadline = time.monotonic() + 20
        while bubble._reply_full != "答案" and time.monotonic() < deadline:
            QApplication.processEvents()
            time.sleep(0.005)
        assert [(m.role, m.content) for m in bubble.session.messages] == [("user", "问题"), ("assistant", "答案")]
    finally:
        release.set()
        bubble.close()
        bubble.deleteLater()
        _teardown_island(island)


def test_island_feedback_bubble_redirect_gates(tmp_path):
    """AppShell 注入面：肥鱼隐藏 + 岛可用 → 反馈弹到岛气泡；肥鱼可见 → 拒绝。"""
    _qapp()
    shell = _make_shell(tmp_path, hidden_chat=True)
    try:
        island = _island(tmp_path)
        shell.island = island
        shell.enable_chat = True

        assert shell._island_feedback_bubble(
            "DSH 开始干活啦～", subtitle="DSH", duration_ms=4500) is True
        bubble = shell.island_chat
        assert bubble is not None and bubble.isVisible()
        assert "开始干活啦" in bubble.output.text()

        # 肥鱼可见时拒绝改道（返回 False，调用方走原路径）
        shell._aggregate_pet_visible = lambda: True
        assert shell._island_feedback_bubble("第二条") is False
    finally:
        _teardown_shell(shell)


def test_island_feedback_disabled_when_hidden_chat_off(tmp_path):
    """hidden_chat 关：注入面返回 False，维持原丢弃行为（用户显式关闭）。"""
    _qapp()
    shell = _make_shell(tmp_path, hidden_chat=False)
    try:
        shell.island = _island(tmp_path, hidden_chat=False)
        shell.enable_chat = True

        assert shell._island_feedback_bubble("DSH 开始干活啦～") is False
        assert shell.island_chat is None
    finally:
        _teardown_shell(shell)


# ------------------------------------------------------ 隐藏期联动暂停决策


def test_appshell_island_feedback_available(tmp_path):
    """注入探针透传 _island_chat_available（enable_chat / 岛在 / hidden_chat 门）。"""
    _qapp()
    shell = _make_shell(tmp_path, hidden_chat=True)
    try:
        assert shell._island_feedback_available() is False  # 岛未建
        shell.island = _island(tmp_path)
        shell.enable_chat = True
        assert shell._island_feedback_available() is True
        shell.enable_chat = False
        assert shell._island_feedback_available() is False
    finally:
        _teardown_shell(shell)
