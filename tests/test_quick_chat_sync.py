# -*- coding: utf-8 -*-
"""快速对话气泡 ↔ 完整聊天窗：点「去聊天窗」后对话要在聊天窗里，说过的话不丢也不串，气泡放大到两倍。

实机：从灵动岛点「聊天」弹出气泡，聊了几句再点「去聊天窗」，聊天窗打开了但里面
没有刚才的对话——聊天窗是隐藏后复用的，重新打开时不重读存档，手里还是旧快照。

纪律：offscreen；不发真实请求（服务商用替身）；等条件成立，不猜时间。
"""
from __future__ import annotations

import os
import time
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

from pet.chat.models import ChatMessage
from pet.chat.service import workers_running
from pet.chat.session_store import SessionStore
from pet.config import Config
from pet.quick_chat import QUICK_CHAT_BASE_SCALE, QuickChatBubble, quick_chat_scale

app = QApplication.instance() or QApplication([])


@pytest.fixture
def config(tmp_path):
    return Config(tmp_path)


@pytest.fixture
def widgets():
    made = []
    yield made
    for widget in made:
        widget.service.stop()       # 没显示过的窗口，close() 不会走到收尾
        widget.close()
        widget.deleteLater()
    # 停下的请求线程还要一小会儿才退；进程结束时它还在跑会让解释器崩
    assert _until(lambda: not workers_running())


def _window(config, widgets):
    from pet.chat.widgets import ChatWindow
    window = ChatWindow(config, "shenshen")
    widgets.append(window)
    return window


def _bubble(config, widgets):
    bubble = QuickChatBubble(config)
    widgets.append(bubble)
    return bubble


def _texts(window) -> list[str]:
    return [m.content for m in window.session.messages]


def _shown(window) -> int:
    return len(window._bubbles)


def _talk_elsewhere(config, session, *pairs):
    """别的入口（气泡）往同一个会话里追加问答——走的是它自己那份 SessionStore。"""
    store = SessionStore(config.dir, getattr(config, "instance_id", ""))
    for question, answer in pairs:
        session, _ = store.append_messages(
            session, [ChatMessage("user", question), ChatMessage("assistant", answer)])
    return session


# ---------------------------------------------------------------- 聊天窗重读存档
def test_chat_window_picks_up_what_was_said_in_the_bubble(config, widgets):
    window = _window(config, widgets)
    assert _shown(window) == 0
    _talk_elsewhere(config, window.session, ("在吗", "在的"))
    assert _shown(window) == 0, "前提：聊天窗手里是旧快照"

    window.sync_from_store()

    assert _texts(window) == ["在吗", "在的"]
    assert _shown(window) == 2


def test_chat_window_switches_to_the_session_the_bubble_is_talking_in(config, widgets):
    window = _window(config, widgets)
    first = window.session
    _talk_elsewhere(config, first, ("旧话题", "嗯"))
    window.sync_from_store()
    window.new_session()                       # 用户在聊天窗里另开了一个会话
    assert window.session.session_id != first.session_id

    window.sync_from_store(first.session_id)   # 气泡里点「去聊天窗」

    assert window.session.session_id == first.session_id
    assert _texts(window) == ["旧话题", "嗯"]
    assert _shown(window) == 2


def test_sync_is_a_no_op_when_nothing_changed_or_while_generating(config, widgets):
    window = _window(config, widgets)
    _talk_elsewhere(config, window.session, ("a", "b"))
    window.sync_from_store()
    rendered = list(window._bubbles)

    window.sync_from_store()
    assert window._bubbles == rendered, "存档没变：不重建消息气泡"

    _talk_elsewhere(config, window.session, ("c", "d"))
    window.service = SimpleNamespace(busy=True, stop=lambda: None)
    window.sync_from_store()
    assert window._bubbles == rendered, "自己正在生成：流式输出还挂在现有气泡上，不动"


# ---------------------------------------------------------------- 气泡 → 聊天窗
def test_go_to_chat_window_opens_it_and_points_it_at_this_session(config, widgets):
    bubble = _bubble(config, widgets)
    calls = []
    bubble.open_chat_callback = lambda: calls.append("open")
    bubble.chat_sync_callback = lambda sid, focus=False: calls.append((sid, focus))

    bubble.open_chat_btn.click()

    assert calls == ["open", (bubble.session.session_id, True)]


def test_saved_reply_is_announced_so_an_open_chat_window_can_reload(config, widgets):
    bubble = _bubble(config, widgets)
    announced = []
    bubble.chat_sync_callback = lambda sid, focus=False: announced.append((sid, focus))
    bubble._active_request_id = "r1"

    bubble._finished("r1", "回答")

    assert announced == [(bubble.session.session_id, False)]
    stored = SessionStore(config.dir, getattr(config, "instance_id", "")).load(
        bubble.session.session_id, bubble.character_id)
    assert [m.content for m in stored.messages] == ["回答"], "通知发出时回答已经落库"


def test_going_to_the_chat_window_mid_answer_does_not_cut_the_answer_off(config, widgets):
    """聊天窗一激活气泡就失焦关闭；回答还在生成时关气泡不能把这一轮掐掉。"""
    bubble = _bubble(config, widgets)
    stopped = []
    service = SimpleNamespace(busy=True, stop=lambda: stopped.append(True))
    bubble.service = service
    bubble.open_chat_callback = lambda: None

    bubble.open_chat_btn.click()
    bubble.close()
    assert stopped == [], "交接中：让回答在后台跑完并落库"

    bubble._active_request_id = "r1"
    bubble._finished("r1", "完整回答")
    bubble.close()
    assert stopped == [True], "这一轮结束后恢复原语义：关气泡 = 停止生成"


def test_closing_the_bubble_normally_still_stops_generation(config, widgets):
    bubble = _bubble(config, widgets)
    stopped = []
    bubble.service = SimpleNamespace(busy=True, stop=lambda: stopped.append(True))
    bubble.close()
    assert stopped == [True]


def test_instance_refreshes_the_chat_window_only_when_it_should_follow():
    from pet.app import PetInstance

    def window(session_id, visible):
        synced = []
        return SimpleNamespace(
            session=SimpleNamespace(session_id=session_id), synced=synced,
            isVisible=lambda: visible, sync_from_store=lambda sid=None: synced.append(sid))

    def host(chat_window):
        return SimpleNamespace(chat_window=chat_window, _chat_window_usable=lambda w: w is not None)

    elsewhere, same, hidden = window("b", True), window("a", True), window("a", False)
    PetInstance.sync_chat_windows(host(elsewhere), "a", focus=True)
    assert elsewhere.synced == ["a"], "点了「去聊天窗」：聊天窗切到气泡的会话"

    elsewhere.synced.clear()
    PetInstance.sync_chat_windows(host(elsewhere), "a")
    assert elsewhere.synced == [], "后台落库：不把用户正在看的别的会话换掉"
    PetInstance.sync_chat_windows(host(same), "a")
    assert same.synced == [None], "正停在这个会话上：原地重读"
    PetInstance.sync_chat_windows(host(hidden), "a")
    assert hidden.synced == [], "没开着的窗口不管——它重新打开时自己会重读"
    PetInstance.sync_chat_windows(host(None), "a", focus=True)


# ---------------------------------------------------------------- 尺寸
def test_bubble_is_a_quarter_larger_and_its_reply_area_twice_as_tall(config, widgets):
    """要的是文字窗口加大：整体只放大 1.25 倍，回复区高度单独放大到 2 倍。"""
    assert QUICK_CHAT_BASE_SCALE == 1.25 and quick_chat_scale(config) == 1.25
    bubble = _bubble(config, widgets)
    room = app.primaryScreen().availableGeometry().width() - 16   # 不许比屏幕宽
    assert (bubble.minimumWidth(), bubble.maximumWidth()) == (min(400, room), min(575, room))
    assert bubble.close_btn.size().width() == 30
    assert bubble.input.font().pointSizeF() == pytest.approx(app.font().pointSizeF() * 1.25)
    margins = bubble.layout().contentsMargins()
    assert (margins.left(), margins.top()) == (18, 15)
    scroll = bubble.output_scroll
    assert (scroll.minimumHeight(), scroll.maximumHeight()) == (120, 440)


def test_bubble_follows_the_bubble_text_size_setting(config):
    config.set("bubble_text_scale", 200)
    assert quick_chat_scale(config) == 2.5
    config.set("bubble_text_scale", 50)
    assert quick_chat_scale(config) == 1.0, "不小于原始尺寸"
    config.set("bubble_text_scale", 300)
    assert quick_chat_scale(config) == 3.75


def test_island_bubble_is_enlarged_too(config, widgets):
    from pet.island_chat import IslandChatBubble

    bubble = IslandChatBubble(config)
    widgets.append(bubble)
    assert bubble.minimumWidth() == min(400, app.primaryScreen().availableGeometry().width() - 16)
    assert bubble.show_pet_btn.font().pointSizeF() == pytest.approx(app.font().pointSizeF() * 1.25)
    assert bubble.output_scroll.maximumHeight() == 440


# ---------------------------------------------------------------- 说过的话不许丢、不许串
class _Provider:
    """按剧本回答的服务商：先吐 ``chunks``；``hold`` 时吐完不结束，直到被取消。"""

    def __init__(self, *chunks, hold=False):
        self.chunks, self.hold, self.asked = chunks, hold, []

    def stream(self, messages, _config, cancel):
        self.asked.append(messages)
        yield from self.chunks
        if self.hold:
            cancel.wait(60)


def _until(predicate, budget: float = 20.0) -> bool:
    deadline = time.monotonic() + budget
    while not predicate() and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.005)
    return bool(predicate())


def _ask(front, provider, text: str) -> None:
    """在聊天窗或气泡里发一句。"""
    front.service.provider = provider
    if hasattr(front, "send_message"):
        front.input.setPlainText(text)
        front.send_message()
    else:
        front.input.setText(text)
        front._send()


def _stored(front, session_id: str) -> list[tuple[str, str]]:
    session = SessionStore(front.config.dir, getattr(front.config, "instance_id", "")).load(session_id, "shenshen")
    return [] if session is None else [(m.role, m.content) for m in session.messages]


LONG = "一句很长的回答。" * 200


def _typing_out(window) -> str:
    """模型已经说完、窗口还在一个字一个字地打；返回当时的会话号。"""
    _ask(window, _Provider(LONG), "q1")
    assert _until(lambda: window._pending_finish_text is not None)
    return window.session.session_id


@pytest.mark.parametrize("move_on", ["send", "new", "select", "switch"])
def test_a_reply_still_being_typed_out_is_kept_when_the_user_moves_on(config, widgets, move_on):
    window = _window(config, widgets)
    other = window.session.session_id
    window.new_session()
    sid = _typing_out(window)

    if move_on == "send":
        _ask(window, _Provider("a2"), "q2")
        assert _stored(window, sid) == [("user", "q1"), ("assistant", LONG), ("user", "q2")]
        assert _until(lambda: window.service.provider.asked)
        assert [m["role"] for m in window.service.provider.asked[0][-3:]] == ["user", "assistant", "user"], \
            "下一问要带着上一条回答"
        return
    if move_on == "new":
        window.new_session()
    elif move_on == "select":
        window.select_session(other)
    else:
        window.switch_character("nobody")
    assert _stored(window, sid) == [("user", "q1"), ("assistant", LONG)]
    assert window.session.session_id != sid and window.session.messages == []


def test_stop_while_typing_out_finishes_the_reply_at_once(config, widgets):
    """回答已经全到了、只是还在打字：按「停止」（输入框是空的）就直接显示全文。"""
    window = _window(config, widgets)
    sid = _typing_out(window)
    window.send_message()
    assert window._bubble.content == LONG and window._bubble.state == "normal"
    assert _stored(window, sid) == [("user", "q1"), ("assistant", LONG)]


@pytest.mark.parametrize("ending", ["stop", "close", "new"])
def test_a_partly_written_answer_is_stored(config, widgets, ending):
    window = _window(config, widgets)
    _ask(window, _Provider("写了", "一半", hold=True), "q")
    assert _until(lambda: window._text + window._pending_output == "写了一半")
    sid = window.session.session_id
    if ending == "stop":
        window.send_message()       # 忙的时候这个按钮就是「停止」
        assert window._bubble.content == "写了一半" and window._bubble.state == "stopped"
    elif ending == "close":
        window.done(0)
    else:
        window.new_session()
    assert _stored(window, sid) == [("user", "q"), ("assistant", "写了一半")]


def test_stop_before_the_first_word_stores_no_answer(config, widgets):
    window = _window(config, widgets)
    _ask(window, _Provider(hold=True), "q")
    window.send_message()
    assert _stored(window, window.session.session_id) == [("user", "q")]
    assert [b.role for b in window._bubbles] == ["user"]


def test_deleting_or_clearing_mid_answer_leaves_nothing_behind(config, widgets, monkeypatch):
    from pet.chat import widgets as chat_widgets

    window = _window(config, widgets)
    _ask(window, _Provider("写了一半", hold=True), "q")
    assert _until(lambda: window._text + window._pending_output)
    window.clear_session()
    assert _stored(window, window.session.session_id) == []

    _ask(window, _Provider("又写一半", hold=True), "q")
    assert _until(lambda: window._text + window._pending_output)
    sid = window.session.session_id
    monkeypatch.setattr(chat_widgets.DeleteConversationDialog, "exec", lambda _d: chat_widgets.QDialog.DialogCode.Accepted)
    window.delete_current_session()
    assert window.store.load(sid, "shenshen") is None
    assert window.session.messages == []


@pytest.mark.parametrize("ending", ["stop", "close"])
def test_bubble_stores_a_partly_written_answer(config, widgets, ending):
    bubble = _bubble(config, widgets)
    _ask(bubble, _Provider("写了", "一半", hold=True), "q")
    assert _until(lambda: bubble._reply_full == "写了一半")
    bubble._send() if ending == "stop" else bubble.close()
    assert _stored(bubble, bubble.session.session_id) == [("user", "q"), ("assistant", "写了一半")]


def test_reopening_the_bubble_mid_answer_keeps_it_on_its_own_conversation(config, widgets):
    """点了「去聊天窗」后回答在后台跑；用户在聊天窗里新开了会话，又把气泡点开。"""
    bubble = _bubble(config, widgets)
    bubble.open_chat_callback = lambda: None
    _ask(bubble, _Provider("写了一半", hold=True), "q")
    old = bubble.session.session_id
    assert _until(lambda: bubble._reply_full)
    bubble._open_full_chat()
    bubble.close()
    newer = bubble._new_session().session_id

    bubble.refresh_session()
    assert bubble.session.session_id == old
    bubble.service.stop()
    assert _stored(bubble, old)[-1] == ("assistant", "写了一半") and _stored(bubble, newer) == []
    bubble.refresh_session()
    assert bubble.session.session_id == old, "刚答完的会话就是最近的那个"


@pytest.mark.parametrize("make", [_window, _bubble])
def test_a_deleted_conversation_does_not_come_back(config, widgets, make):
    """会话在别处被删掉之后又在这里发了一句：另开一个，旧的不许复活。"""
    front = make(config, widgets)
    _talk_elsewhere(config, front.session, ("旧话题", "嗯"))
    gone = front.session.session_id
    front.store.delete(front.session)

    _ask(front, _Provider("a"), "新话题")
    assert _until(lambda: len(_stored(front, front.session.session_id)) == 2)
    assert front.session.session_id != gone and front.store.load(gone, "shenshen") is None
    assert _stored(front, front.session.session_id) == [("user", "新话题"), ("assistant", "a")]


def test_deleting_mid_answer_elsewhere_keeps_question_and_answer_together(config, widgets):
    bubble = _bubble(config, widgets)
    _ask(bubble, _Provider("写了一半", hold=True), "q")
    assert _until(lambda: bubble._reply_full)
    gone = bubble.session.session_id
    bubble.store.delete(bubble.session)
    bubble.service.stop()
    assert bubble.store.load(gone, "shenshen") is None
    assert _stored(bubble, bubble.session.session_id) == [("user", "q"), ("assistant", "写了一半")]


def test_clearing_keeps_the_new_name_and_pin(config, widgets, monkeypatch):
    from pet.chat import widgets as chat_widgets

    window = _window(config, widgets)
    sid = window.session.session_id
    monkeypatch.setattr(chat_widgets.QInputDialog, "getText", lambda *a, **k: ("改过的名字", True))
    window._session_action(sid, "rename")
    assert window.title_label.text() == "改过的名字"
    window._session_action(sid, "pin")
    window.clear_session()
    stored = window.store.load(sid, "shenshen")
    assert (stored.title, stored.pinned) == ("改过的名字", True)


def test_messages_added_elsewhere_while_typing_are_shown_afterwards(config, widgets):
    window = _window(config, widgets)
    _typing_out(window)
    _talk_elsewhere(config, window.session, ("别处问的", "别处答的"))
    window.send_message()       # 直接打完
    assert _texts(window) == ["q1", "别处问的", "别处答的", LONG]
    assert [b.content for b in window._bubbles] == _texts(window)


def test_absorbing_messages_on_send_does_not_show_the_question_twice(config, widgets):
    window = _window(config, widgets)
    _talk_elsewhere(config, window.session, ("别处问的", "别处答的"))
    _ask(window, _Provider(hold=True), "q")
    assert [b.content for b in window._bubbles] == ["别处问的", "别处答的", "q", ""]


def test_a_picture_message_keeps_its_time_stamp(config, widgets, tmp_path):
    from PySide6.QtGui import QPixmap

    picture = tmp_path / "wide.png"
    pixmap = QPixmap(400, 100)
    pixmap.fill()
    assert pixmap.save(str(picture))
    window = _window(config, widgets)
    window.composer.add_attachments([str(picture)])
    provider = _Provider("a")
    _ask(window, provider, "这是什么")
    assert _until(lambda: provider.asked)
    text, image = provider.asked[0][-1]["content"]
    assert text["text"].startswith("[") and "这是什么" in text["text"]
    assert image["type"] == "image_url"
