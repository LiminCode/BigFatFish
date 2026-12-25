# -*- coding: utf-8 -*-
"""产品壳的气泡：每只肥鱼头顶的气泡、提醒队列、点气泡打开的快速对话。"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable

from PySide6.QtCore import QRect

from . import window_alerts
from .config import (
    DEFAULT_SELF_TALK_BUBBLE_STYLE,
)
from .i18n import t
from .sprite_bubble import SpriteBubbleFollower, sprite_anchor_rect_global


def _import_quick_chat():
    """取 ``QuickChatBubble``；无聊天打包变体返回 None（app.py 既有守卫惯例）。

    打包变体以 ``excludes=['pet.chat']`` 排除聊天模块（见 ``pet/__main__.py
    _chat_available``），此时 ``pet.quick_chat`` 的模块级 ``from .chat.service
    import ChatService`` 抛 ImportError。只吞 ``pet.chat`` 系的 ImportError
    （返回 None = 无聊天变体）；其它导入错误照旧抛出，由壳层统一降级并落
    日志，不在这里静默吞掉（不掩盖真实故障）。
    """
    try:
        from .quick_chat import QuickChatBubble
    except ImportError as exc:
        if str(getattr(exc, "name", "") or "").startswith("pet.chat"):
            return None
        raise
    return QuickChatBubble


class _SpriteChatAnchor:
    """快速对话气泡的 pet 形锚点（``QuickChatBubble.position_near_pet`` 只读两面）。

    ``quick_chat.py`` 只用 ``visible_content_rect()`` 定位 与
    ``on_open_chat`` 打开完整聊天窗；
    每个 sprite 一个锚点，被点中的是哪一只就锚在哪一只头顶。
    """

    __slots__ = ("_shell", "_sprite")

    def __init__(self, shell, sprite) -> None:
        self._shell = shell
        self._sprite = sprite

    def visible_content_rect(self) -> QRect:
        """身体框全局矩形（气泡锚点，口径同 SpriteBubbleFollower.anchor）。"""
        overlay = getattr(self._shell, "overlay", None)
        if overlay is None:
            return QRect()
        return sprite_anchor_rect_global(self._sprite, overlay.geometry().topLeft())

    def on_open_chat(self) -> None:
        """气泡内「完整聊天窗」入口（QuickChatBubble._open_full_chat 调用面）。"""
        self._shell.open_full_chat()


class BubbleMixin:
    """``OverlayShell`` 的气泡部分。"""

    def _bind_bubble(self) -> None:
        """主 sprite 的气泡跟随器；重建前先关旧跟随器（防旧顶层气泡残留）。

        4.3 后半：跟随器接上点击回调（快速对话入口）+ ``hidden_signal``
        （提醒队列推进/粘滞气泡恢复，``window_alerts.on_speech_bubble_hidden``），
        并按聊天可用性切换气泡的可点状态。

        自言自语族：气泡风格（``self_talk_bubble_style``）与「气泡文字大小」
        （``bubble_text_scale``）在这里注入。

        B7b：主 sprite 之外，每只子 sprite 也各有**自己那只**气泡（旧架构一窗
        一气泡，"点小肥鱼 → 气泡出现在小肥鱼头顶"）；已在册的子宠跟随器幂等补齐。
        """
        follower = getattr(self, "_bubble_follower", None)
        if follower is not None:
            follower.close()
        self._bubble_follower = self._make_bubble_follower(self.sprite)
        self._bind_main_bubble_signals()
        for sprite in list(self._spawned):
            self._ensure_sprite_bubble(sprite)

    def _bind_main_bubble_signals(self) -> None:
        """主气泡的 hidden 信号/可点态接线（构造后与"提升者跟随器接管"共用）。"""
        bubble = self._speech_bubble
        if bubble is not None:
            self._apply_bubble_text_scale(bubble)
            try:
                bubble.hidden_signal.connect(self._on_speech_bubble_hidden)
            except (AttributeError, RuntimeError, TypeError):
                logging.debug("overlay: 气泡 hidden 信号接线失败", exc_info=True)
        if self._quick_chat_resolved:
            # 快速对话可用性已解析过（不重付 import 成本）：新气泡直接对齐
            # 可点状态；否则等首次冒泡时由 show_bubble 的
            # _apply_bubble_interactive 惰性解析。
            self._apply_bubble_interactive()

    def _make_bubble_follower(self, sprite):
        """按 sprite 的**自己那份**配置建一只气泡跟随器（风格/字号 per-slot）。"""
        cfg = self._sprite_config(sprite)
        follower = SpriteBubbleFollower(
            self.overlay, sprite, on_clicked=self._on_bubble_clicked,
            style_id=str(cfg.get(
                "self_talk_bubble_style", DEFAULT_SELF_TALK_BUBBLE_STYLE)
                or DEFAULT_SELF_TALK_BUBBLE_STYLE))
        self._apply_bubble_text_scale(getattr(follower, "bubble", None), cfg)
        return follower

    def _ensure_sprite_bubble(self, sprite) -> None:
        """子 sprite 的气泡跟随器（幂等：已建即返回）。"""
        if sprite is None or sprite is getattr(self, "sprite", None):
            return
        if self._bubble_followers.get(sprite) is not None:
            return
        try:
            self._bubble_followers[sprite] = self._make_bubble_follower(sprite)
        except Exception:
            logging.debug("overlay: 子 sprite 气泡建失败", exc_info=True)

    def _close_sprite_bubble(self, sprite) -> None:
        """退出一只子 sprite：收掉它那只气泡窗（否则留孤儿顶层气泡）。"""
        follower = self._bubble_followers.pop(sprite, None)
        if follower is None:
            return
        try:
            follower.close()
        except Exception:
            logging.debug("overlay: 子 sprite 气泡收尾失败", exc_info=True)

    def _bubble_for(self, sprite):
        """该 sprite 的气泡跟随器（主 = 壳的主跟随器；子 = 各自主跟随器）。"""
        if sprite is None or sprite is getattr(self, "sprite", None):
            return getattr(self, "_bubble_follower", None)
        return self._bubble_followers.get(sprite)

    def _show_bubble_text_for(self, sprite, text: str, duration_ms: int,
                              **kwargs) -> bool:
        """把一条气泡发给**指定 sprite** 的那只气泡（主 sprite 走壳的原路径）。

        该 sprite 没有跟随器（未建/建失败/已退出）时回退主气泡——气泡是提醒/
        答复的呈现面，宁可降级到主宠头顶也不静默吞掉。
        """
        if sprite is not None and sprite is not getattr(self, "sprite", None):
            follower = self._bubble_followers.get(sprite)
            if follower is not None:
                return follower.show(str(text), int(duration_ms), **kwargs)
            logging.debug("overlay: 目标 sprite 无气泡跟随器，回退主气泡")
        return self._show_bubble_text(text, duration_ms, **kwargs)

    def _hide_bubble_for_sprite(self, sprite) -> None:
        """收起指定 sprite 的气泡（不影响其它 sprite 的气泡）。"""
        follower = self._bubble_for(sprite)
        if follower is not None:
            follower.hide()

    def _sprite_speech_visible(self, sprite) -> bool:
        """该 sprite 的"可冒泡"态：整窗可见（含全屏自动隐藏）且这只自己没被隐藏。"""
        if not self.isVisible():
            return False
        return self._sprite_visible(sprite)

    def on_sprite_scale_changed(self, sprite=None) -> None:
        """sprite 缩放变更后的气泡刷新。

        气泡画布尺寸/内容内边距按 ``pet_scale`` 排（思考泡泡尤甚），而缩放只发
        脏区、不发位置通知——跟随器无从自行感知，必须由改大小的那一侧显式调。
        B7b：每只 sprite 有自己的跟随器，按被改的那一只刷新（子宠不再静默跳过）。
        """
        follower = self._bubble_for(sprite)
        if follower is None:
            return
        reflow = getattr(follower, "reflow", None)
        if not callable(reflow):
            return
        try:
            reflow()
        except Exception:
            logging.debug("overlay: 气泡按新缩放重排失败", exc_info=True)

    def _refresh_sprite_bubble_style(self, sprite) -> None:
        """按该 sprite 自己那份配置重设气泡风格/文字大小 + 刷新锚点（配置热改）。"""
        follower = self._bubble_for(sprite)
        bubble = getattr(follower, "bubble", None)
        if bubble is not None:
            cfg = self._sprite_config(sprite)
            set_style = getattr(bubble, "set_style", None)
            if callable(set_style):
                set_style(str(cfg.get(
                    "self_talk_bubble_style", DEFAULT_SELF_TALK_BUBBLE_STYLE)
                    or DEFAULT_SELF_TALK_BUBBLE_STYLE))
            self._apply_bubble_text_scale(bubble, cfg)
        refresh_anchor = getattr(follower, "refresh_anchor", None)
        if callable(refresh_anchor):
            try:
                refresh_anchor()
            except Exception:
                logging.debug("overlay: 气泡锚点刷新失败", exc_info=True)

    def _apply_bubble_text_scale(self, bubble, cfg=None) -> None:
        """把「气泡文字大小」注入气泡控件。

        getattr 守卫保留：测试替身气泡（``_BubbleStub`` 等）不实现
        ``set_text_scale``，守卫缺失会把无关用例打红。``cfg`` = 该 sprite 的
        配置来源（缺省主配置）。
        """
        setter = getattr(bubble, "set_text_scale", None)
        if not callable(setter):
            return
        source = self._config if cfg is None else cfg
        try:
            scale = float(source.get("bubble_text_scale", 100) or 100) / 100.0
            setter(max(0.5, min(3.0, scale)))
        except Exception:
            logging.debug("overlay: 气泡文字缩放注入失败", exc_info=True)

    @property
    def hidden_bubble_redirect(self):
        """肥鱼隐藏时的气泡改道面（灵动岛反馈气泡；``window_alerts`` 读它）。

        可见时返回 None：改道只在隐藏期有意义。agent_link 侧经 ``PetHostProxy`` 读到本属性。
        """
        if self.isVisible():
            return None
        shell = getattr(self._instance, "shell", None)
        redirect = getattr(shell, "_island_feedback_bubble", None)
        return redirect if callable(redirect) else None

    # ---- 飞行期气泡门禁（鱼飞行过程中不弹气泡） ----
    def _sprite_in_flight(self, sprite=None) -> bool:
        """该 sprite 是否正在飞行（``sprite=None`` = 主 sprite）。"""
        target = self.sprite if sprite is None else sprite
        return target is not None and target in self._flying_sprites

    def _bubble_blocked(self, sprite=None) -> bool:
        """统一气泡门禁：设置页抑制期 **或** 该 sprite 正在飞行。

        这是 ``window_alerts.bubble_blocked(host, sprite)`` 读的那一面（壳上
        只有一个真值来源）；``_bubble_suppressed`` 仍是设置页/联动的聚合位，
        两者**不可**互相赋值——飞行集合按 sprite 判定，飞的那只禁泡、其他宠
        照常冒泡（见 ``_flying_sprites``）。
        """
        if self._bubble_suppressed:
            return True
        return self._sprite_in_flight(sprite)

    def _on_sprite_flight_changed(self, sprite, flying: bool) -> None:
        """飞行边沿（行为控制器回调）：进飞行收气泡，落地恢复提醒队列。

        进飞行：把该 sprite 记进飞行集合（此后它的一切气泡入口都读
        ``_bubble_blocked``），并**立即**收掉它当前那只气泡（复用
        ``window_alerts.set_bubble_suppressed`` True 分支的动作口径：就地
        hide）——被撞飞瞬间嘴边还挂着气泡是最显眼的穿帮。

        出飞行：先从集合摘除，主 sprite 落地时再走 ``window_alerts`` 的恢复
        分支（粘滞提醒重挂 / 限时提醒按原时长续上 → 超时后正常推进队列；该
        分支自带门禁复判，设置页仍开着时不破门）。子 sprite 落地只摘集合：
        提醒队列的呈现面是主 sprite 的气泡，子宠的飞行不该推动主宠的队列。
        """
        if flying:
            self._flying_sprites.add(sprite)
            self._hide_bubble_for_sprite(sprite)
            return
        self._flying_sprites.discard(sprite)
        if sprite is not self.sprite or self._speech_bubble is None:
            return
        window_alerts.restore_after_suppression(self)

    # ---- 气泡呈现 ----
    def _note_message(self, text, subtitle, kind: str, origin) -> None:
        """把一条通知气泡交给消息记录（有注入才记；记录出错不影响冒泡）。"""
        sink = self.message_sink
        if sink is None or (isinstance(origin, dict) and origin.get("log") is False):
            return
        try:
            sink(str(text), str(subtitle or ""), kind, origin if isinstance(origin, dict) else None)
        except Exception:
            logging.exception("overlay: 消息记录失败")

    def show_bubble(self, text: str, duration_ms: int = 3200,
                    subtitle: str | None = None, *, sticky: bool = False,
                    buttons: list | None = None, title_first: bool = False,
                    width_locked: bool = False, origin: dict | None = None,
                    on_click: Callable[[], None] | None = None, **_ignored) -> None:
        """向主 sprite 头顶冒泡。

        ``origin``（``{"agent", "session_id", "name"}``）只给消息记录用：说明这条来自哪个
        Claude Code 会话；不传就记成大肥鱼自己的消息。``on_click``：点这条气泡的主体时做什么（一次性，
        气泡收了就作废）；不传 = 照旧开快速对话。只对普通气泡有效，提醒 / 带按钮的气泡不吃它。
        """
        self._note_message(text, subtitle, "bubble", origin)
        if not self.isVisible() or self._bubble_blocked():
            return
        if self._speech_bubble is None:
            return
        if not sticky and not buttons and self._alert_current is not None:
            return  # 有提醒在展示：普通气泡让路，绝不覆盖审批弹窗
        if sticky or buttons:
            self._sticky_bubble_active = True
            self._sticky_text = str(text)
            self._sticky_subtitle = str(subtitle or "")
            self._sticky_buttons = list(buttons) if buttons else None
            self._show_bubble_text(self._sticky_text, 0,
                                   subtitle=self._sticky_subtitle,
                                   sticky=True, buttons=self._sticky_buttons)
            return
        self._apply_bubble_interactive()
        self.hold_bubble(duration_ms / 1000.0 + 2.0)
        self._show_bubble_text(str(text), duration_ms,
                               subtitle=str(subtitle or ""),
                               title_first=title_first,
                               width_locked=width_locked)
        self._arm_bubble_click(on_click, duration_ms)

    def _arm_bubble_click(self, action: Callable[[], None] | None, duration_ms: int) -> None:
        """给刚冒出来的这条气泡挂一个点击动作（``None`` = 没有：顺手把上一条留下的顶掉）。"""
        self._bubble_click = (action, time.monotonic() + duration_ms / 1000.0 + 0.5) if action is not None else None

    def _take_bubble_click(self) -> Callable[[], None] | None:
        """取走挂着的点击动作（一次性）；气泡已经过了它的展示时间就当没有。"""
        armed = getattr(self, "_bubble_click", None)
        self._bubble_click = None
        if armed is None:
            return None
        action, deadline = armed
        return action if time.monotonic() <= deadline else None

    def _show_bubble_text(self, text: str, duration_ms: int, **kwargs) -> bool:
        follower = getattr(self, "_bubble_follower", None)
        if follower is None:
            return False
        return follower.show(text, duration_ms, **kwargs)

    def hold_bubble(self, seconds: float) -> None:
        """声明重要气泡占用时长（联动/识屏气泡在此期间让路）。"""
        self._bubble_busy_until = max(
            self._bubble_busy_until, time.monotonic() + max(0.0, float(seconds)))

    def hide_bubble(self) -> None:
        """主动关闭当前气泡并推进提醒队列（window_alerts 同源实现）。"""
        if self._speech_bubble is None:
            self._clear_sticky_state()
            return
        window_alerts.hide_bubble(self)

    def clear_alerts(self) -> None:
        """清空提醒队列并关闭当前提醒。"""
        if self._speech_bubble is None:
            self._alert_queue.clear()
            self._clear_sticky_state()
            return
        window_alerts.clear_alerts(self)

    def show_alert(self, text: str, *, subtitle: str = "", duration_ms: int = 0,
                   buttons: list | None = None, sticky: bool = True,
                   alert_id: str = "", priority: int = 3,
                   alert_type: str = "watchdog", metadata: dict | None = None,
                   origin: dict | None = None) -> None:
        """提醒入队（审批/问题/硬失败/卡住提醒；一次只展示一个）。``origin`` 见 ``show_bubble``。"""
        self._note_message(text, subtitle, "alert", origin)
        if self._speech_bubble is None:
            return
        window_alerts.show_alert(
            self, text, subtitle=subtitle, duration_ms=duration_ms,
            buttons=buttons, sticky=sticky, alert_id=alert_id,
            priority=priority, alert_type=alert_type, metadata=metadata, origin=origin)

    def resolve_alert(self, alert_id: str) -> None:
        """按 alert_id 精确收起某条提醒（并发审批各自定位，不误关他人）。"""
        if self._speech_bubble is None:
            return
        window_alerts.resolve_alert(self, alert_id)

    def set_bubble_suppressed(self, suppressed: bool) -> None:
        """设置页打开期间暂停气泡。"""
        if self._speech_bubble is None:
            self._bubble_suppressed = bool(suppressed)
            return
        window_alerts.set_bubble_suppressed(self, suppressed)

    def _pump_alerts(self) -> None:
        """弹出队首提醒（window_alerts 的 host 回调面）。"""
        if self._speech_bubble is None:
            return
        window_alerts.pump_alerts(self)

    def _on_speech_bubble_hidden(self, *_args, **_kwargs) -> None:
        """气泡隐藏后的恢复/队列推进。"""
        if self._speech_bubble is None:
            return
        window_alerts.on_speech_bubble_hidden(self)

    def _clear_sticky_state(self) -> None:
        self._sticky_bubble_active = False
        self._sticky_text = ""
        self._sticky_subtitle = ""
        self._sticky_buttons = None

    # ---- 快速对话（气泡可点 → 锚定 sprite 的输入气泡） ----
    def _chat_enabled(self) -> bool:
        """进程级聊天开关（E2 单源 = AppShell.enable_chat，经 PetInstance 转发）。"""
        return bool(getattr(self._instance, "enable_chat", True))

    def quick_chat_available(self) -> bool:
        """快速对话是否可用（未启用聊天 / 无聊天打包变体 → False）。"""
        return self._quick_chat_class() is not None

    def _quick_chat_class(self):
        """解析 ``QuickChatBubble``（结果缓存；不可用时 None，**绝不抛**）。

        呈现面纪律：入口探测失败一律降级——气泡/联动链路不能因为一个可选
        外围模块而中断；真故障仍由 ``_import_quick_chat`` 的 log 暴露。
        """
        if not self._chat_enabled():
            return None
        if not self._quick_chat_resolved:
            self._quick_chat_resolved = True
            try:
                self._quick_chat_cls = _import_quick_chat()
            except Exception:
                logging.exception("overlay: 快速对话模块导入失败，入口静默降级")
                self._quick_chat_cls = None
            else:
                if self._quick_chat_cls is None:
                    logging.info("overlay: 无聊天变体，快速对话入口静默降级")
        return self._quick_chat_cls

    def _apply_bubble_interactive(self) -> None:
        """按快速对话可用性切换气泡可点（旧路径 ``_set_speech_bubble_interactive``）。"""
        follower = getattr(self, "_bubble_follower", None)
        if follower is not None:
            follower.set_interactive(self.quick_chat_available())

    def _on_bubble_clicked(self, sprite) -> None:
        """气泡主体点击 → 快速对话。"""
        if self._sticky_bubble_active or self._alert_current is not None:
            return
        action = self._take_bubble_click()
        if action is not None:
            action()                # 这条气泡自己带着动作（「下一个在等的对话」→ 跳过去）
            return
        self.open_quick_chat(sprite)

    def open_quick_chat(self, sprite=None) -> bool:
        """打开快速对话输入气泡，锚定被点 sprite；回车发送走既有 chat 链路。

        返回是否真的打开（无聊天变体/构造失败 → False，静默降级）。
        """
        cls = self._quick_chat_class()
        if cls is None:
            return False
        target = self.sprite if sprite is None else sprite
        anchor = _SpriteChatAnchor(self, target)
        try:
            bubble = self._quick_chat
            if bubble is None:
                bubble = cls(self._config, pet_window=anchor)
                bubble.open_chat_callback = self.open_full_chat
                # 完整聊天窗归实例管（隐藏后复用）：气泡写了会话就让它重读
                bubble.chat_sync_callback = getattr(
                    self._instance, "sync_chat_windows", None)
                self._quick_chat = bubble
            else:
                bubble.settings = self._config.chat_settings()
                bubble.refresh_session()
            bubble.show_for_pet(anchor)
            return True
        except Exception:
            logging.exception("overlay: 打开快速对话失败")
            return False

    def open_full_chat(self) -> None:
        """打开完整聊天窗（快速对话气泡的「全文见聊天窗」入口）。"""
        opener = getattr(self._instance, "open_chat", None)
        if not callable(opener):
            return
        try:
            opener()
        except Exception:
            logging.exception("overlay: 打开完整聊天窗失败")

    def _close_quick_chat(self) -> None:
        """收起并释放快速对话气泡（stop/aboutToQuit 收口）。"""
        bubble, self._quick_chat = self._quick_chat, None
        if bubble is None:
            return
        try:
            bubble.close()
        except Exception:
            logging.debug("overlay: 收起快速对话失败", exc_info=True)

    def _all_bubble_followers(self) -> list:
        """每只肥鱼各有一个气泡：主肥鱼的 + 每只小肥鱼的。"""
        main = getattr(self, "_bubble_follower", None)
        return ([main] if main is not None else []) + list(self._bubble_followers.values())

    def _hide_all_bubbles(self) -> None:
        """收起全部气泡：它们是置顶窗口，会压在托盘菜单上面，也不随肥鱼一起隐藏。"""
        for follower in self._all_bubble_followers():
            follower.hide()

    def _restore_sticky_bubble(self) -> None:
        """恢复显示：仍挂着的粘滞提醒重新挂上。"""
        if not self._sticky_bubble_active or not self._sticky_text:
            return
        if self._speech_bubble is None:
            return
        self._show_bubble_text(self._sticky_text, 0,
                              subtitle=self._sticky_subtitle, sticky=True,
                              buttons=self._sticky_buttons)

    def _say_feeding_bubble(self, files: int, folders: int,
                            total_bytes: int, stats: dict) -> None:
        """投喂气泡（file_eater._show_feedback 同文案格式）。"""
        from .file_eater import format_bytes
        if files and folders:
            batch = t("overlay.ui.files_files_folders_folders", files=files, folders=folders)
        elif files:
            batch = t("overlay.ui.files_files", files=files)
        elif folders:
            batch = t("overlay.ui.folders_folders", folders=folders)
        else:
            batch = t("overlay.ui.thin_air")
        text = (
            t("overlay.ui.om_nom_ate_batch_v", batch=batch, v=format_bytes(total_bytes), v2=stats.get('file_count', 0), v3=stats.get('folder_count', 0), v4=format_bytes(stats.get('total_bytes', 0)))
        )
        self._bubble_follower.say(text, subtitle=t("overlay.ui.don_t_worry_just_show"))

    def _rebuild_all_bubbles(self) -> None:
        """屏迁移后重建**全部**气泡跟随器（主 + 每只子宠各一只）。

        跟随器把旧 overlay 记进了自身（``_origin`` 与位置监听注册表），迁移重建
        overlay 后必须整套换新；子宠各自的气泡窗同样不能留在已关闭的旧 overlay 上。
        """
        for follower in list(self._bubble_followers.values()):
            try:
                follower.close()
            except Exception:
                logging.debug("overlay: 迁移时子宠气泡收尾失败", exc_info=True)
        self._bubble_followers = {}
        self._bind_bubble()

    def _snapshot_transient_bubble(self):
        """抓一份"正在显示的非粘滞气泡"（跨屏重建跟随器前调用）。

        旧版气泡是独立 Tool 窗、跨屏只跟随不销毁；新版 ``_bind_bubble`` 会
        ``follower.close()`` 关掉旧窗，故先取文案再重建后补显。取源优先提醒队列
        的当前条目（带原停留时长）；其余（自言自语/联动/识屏）从气泡控件取，
        控件不暴露停留时长，补显用壳的默认时长。拿不到（无气泡/隐态/粘滞气泡）
        返回 None——粘滞的走 ``_restore_sticky_bubble``，不重复挂。
        """
        if self._sticky_bubble_active:
            return None
        cur = self._alert_current
        if cur is not None and not cur.get("sticky"):
            return (str(cur.get("text", "")), str(cur.get("subtitle", "")),
                    cur.get("duration_ms") or 3200)
        bubble = self._speech_bubble
        if bubble is None:
            return None
        try:
            if not bubble.isVisible():
                return None
        except Exception:
            return None
        text = str(getattr(bubble, "_raw_text", "") or "")
        if not text:
            return None
        subtitle = ""
        label = getattr(bubble, "_subtitle_label", None)
        if label is not None:
            try:
                subtitle = str(label.text() or "")
            except Exception:
                subtitle = ""
        return text, subtitle, 3200
