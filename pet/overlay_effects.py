# -*- coding: utf-8 -*-
"""产品壳的动作效果：跟着音乐唱歌、歌词、黄金回旋、联动动作。"""

from __future__ import annotations

import logging

from PySide6.QtCore import QTimer

from . import catalog, window_alerts
from .sprite_behavior import (
    STATE_ACTS,
    STATE_CLICK,
    STATE_IDLE,
    STATE_MOVE,
)

# 联动动作链里「一次性动作正在播」：
# 动作池 / 点击回应 / 移动三类都不可被打断，联动请求排进待播槽。
_LINK_ONESHOT_STATES = (STATE_ACTS, STATE_CLICK, STATE_MOVE)


class _GoldenSpinSpriteHost:
    """``GoldenSpinController`` 的 sprite 宿主：``update()`` = 把当前角度写进 sprite。

    sprite 的绘制入口是 ``PetSprite.set_throw_rotation``，故控制器每次 ``win.update()`` 都写一次角度（0 = 回正）。
    目标 sprite 由 ``shell._golden_spin_target`` 指定
    ——多宠时点击哪只转哪只。
    """

    __slots__ = ("_shell",)

    def __init__(self, shell) -> None:
        self._shell = shell

    def update(self) -> None:
        shell = self._shell
        spin = getattr(shell, "_golden_spin", None)
        sprite = getattr(shell, "_golden_spin_target", None)
        if spin is None or sprite is None:
            return
        apply = getattr(sprite, "set_throw_rotation", None)
        if callable(apply):
            apply(float(spin.current_angle_deg()))


class _MusicSingChain:
    """音乐唱歌续播。

    sprite 行为控制器没有动画结束回调面（``sprite_behavior`` 的收口在 tick），
    改由驱动器 extras 每 tick 观测：唱歌 clip 自然播完回待机链时，只要音乐
    还在放就立即无缝重播。用户点击/拖拽/掷骰接管唱歌时不再续播。
    """

    def __init__(self, shell) -> None:
        self._shell = shell
        self._was_singing = False

    def tick(self, sprites, dt: float) -> None:
        shell = self._shell
        sprite = getattr(shell, "sprite", None)
        behavior = getattr(shell, "behavior", None)
        if sprite is None or behavior is None:
            return
        if not bool(getattr(shell, "_music_sing_active", False)):
            self._was_singing = False
            return
        state = behavior.state_of(sprite)
        if state == STATE_ACTS and behavior.anim_of(sprite) == catalog.SING_ANIM:
            self._was_singing = True
            return
        if self._was_singing and state == STATE_IDLE:
            # 唱歌 clip 播完 → 音乐仍在放则续播（同一 clip，首帧必热）
            self._was_singing = False
            shell.switch_clip(catalog.SING_ANIM)
            return
        self._was_singing = False


class _LinkAnimChain:
    """联动动作链接续。

    行为控制器没有结束回调，由驱动器 extras 每 tick
    观测「一次性动作结束」的下降边沿，接续待播动作/下一个联动动作。
    零新线程、每 tick 一次 ``state_of`` 查询（字典取值）。
    """

    def __init__(self, shell) -> None:
        self._shell = shell
        self._was_busy = False

    def tick(self, sprites, dt: float) -> None:
        shell = self._shell
        shell._release_pending_golden_spin()
        busy = shell._link_anim_busy()
        was_busy, self._was_busy = self._was_busy, busy
        if busy or not was_busy:
            return
        # 待播优先，否则向 provider 要下一个
        if shell._pending_link_anim:
            shell._play_pending_link_anim()
            return
        provider = shell._link_next_provider
        if not callable(provider):
            return
        try:
            nxt = provider()
        except Exception:
            logging.debug("overlay: 联动动作链取下一个动作失败", exc_info=True)
            return
        if nxt:
            shell.request_link_anim(str(nxt))


class EffectsMixin:
    """``OverlayShell`` 的动作效果部分。"""

    # ---- 音乐自动唱歌（window_alerts host 形函数复用 + 定时器 + 热改） ----
    def _init_music_sing(self) -> None:
        """音乐检测轮询装配。

        检测/唱歌态/静音宽限期整体复用 ``window_alerts`` 的 host 形函数
        （``start_music_sing_polling`` / ``check_music_sing``），本壳只补
        host 面（定时器 + ``_switch`` / ``_is_one_shot_playing`` / 可见性）。
        构造期开关开着就先起表（不可见时判定自身早退）。
        """
        self._music_sing_enabled = bool(self._config.get("music_sing_enabled", False))
        self._music_sing_active = False
        # 唱歌续播判据：行为层不查音频，只问这一面。
        # 缺这行则唱歌 clip 播完走掷骰链——约 60% 概率被切到随机动作，唱歌循环
        # 碎裂。
        self.behavior.sing_continue_provider = lambda: self._music_sing_active
        self._music_sing_silent_since = None
        self._instrumental_playing = False
        timer = QTimer(self)
        # 1s 轮询：兼顾 COM 开销与「识别到音频后尽快触发」的体验
        timer.setInterval(1000)
        timer.timeout.connect(self._check_music_sing)
        self._music_sing_timer = timer
        if self._music_sing_enabled:
            self._music_sing_timer.start()

    def _check_music_sing(self) -> None:
        """轮询槽（host 形转发 ``window_alerts.check_music_sing``）。"""
        window_alerts.check_music_sing(self)

    def _switch(self, name: str) -> None:
        """切动画（唱歌入口 ``_switch(SING_ANIM)``）。"""
        self.switch_clip(name)

    def _is_one_shot_playing(self) -> bool:
        """一次性动作/点击/移动是否在播。

        检测到音乐时若正在播一次性动作，先不抢绑唱歌。
        """
        return self._link_anim_busy()

    def set_instrumental_playing(self, on: bool) -> None:
        """纯音乐标志。

        纯音乐没有可唱的句子，``window_alerts.check_music_sing`` 见标志即不唱；
        置位时同步退出唱歌态，避免"一边关一边开"打架。
        """
        self._instrumental_playing = bool(on)
        if on:
            self._music_sing_active = False
            self._music_sing_silent_since = None

    def _stop_music_sing_polling(self) -> None:
        """隐藏/退出：停轮询（``_pause_activity`` / ``aboutToQuit`` 同语义）。"""
        timer = getattr(self, "_music_sing_timer", None)
        if timer is not None:
            timer.stop()

    def sync_music_sing(self) -> None:
        """按配置（+可见性）启停轮询。

        - 开关关：停表并清唱歌态；
        - 开关开且可见：``start_music_sing_polling``（含立即检查一次的 singleShot）；
        - 开关开但隐藏：保持停止，恢复显示时由 ``set_pet_visible(True)`` 重启。
        """
        self._music_sing_enabled = bool(
            self._config.get("music_sing_enabled", False))
        timer = getattr(self, "_music_sing_timer", None)
        if timer is None:
            return
        if not self._music_sing_enabled:
            timer.stop()
            self._music_sing_active = False
            self._music_sing_silent_since = None
            return
        if self.isVisible():
            window_alerts.start_music_sing_polling(self)

    # ---- 音乐（歌词）宿主 ----
    def install_music_lyric(self):
        """安装歌词控制器（幂等）。

        控制器只消费宿主的 ``cfg / isVisible / show_bubble / hold_bubble`` 四面。
        """
        if self._music_lyric is None:
            from .music_lyric_controller import MusicLyricController

            self._music_lyric = MusicLyricController(self)
        return self._music_lyric

    def sync_music_lyric(self) -> None:
        """按配置启停歌词显示（不再启用且从未装过 → 不白养定时器）。"""
        enabled = bool(self._config.get("music_lyric_enabled", False))
        if not enabled and self._music_lyric is None:
            return
        self.install_music_lyric().sync_enabled(enabled)      # 里面会应用提前量

    def shutdown_music_lyric(self) -> None:
        controller = getattr(self, "_music_lyric", None)
        if controller is not None:
            controller.shutdown()


    # ---- 黄金回旋（复用 golden_spin.GoldenSpinController + sprite 宿主） ----
    def _golden_spin_capable(self, sprite) -> bool:
        """sprite 是否支持整帧旋转通道（假 sprite/替身没有则整族静默降级）。"""
        return callable(getattr(sprite, "set_throw_rotation", None))

    def _ensure_golden_spin(self, sprite):
        """懒建控制器（幂等）：角度写入目标切到本次的 sprite。"""
        if not self._golden_spin_capable(sprite):
            return None
        spin = self._golden_spin
        if spin is None:
            from .golden_spin import GoldenSpinController

            spin = GoldenSpinController(self._golden_spin_host)
            self._golden_spin = spin
        self._golden_spin_target = sprite
        return spin

    def trigger_golden_spin(self, sprite=None) -> None:
        """右键菜单入口：让**被点的那一只**原地逆时针转一圈（探头/彩蛋在跑时让路）。

        ``sprite=None`` = 主 sprite（兼容既有调用面）。边缘探头激活时不叠加；角度状态机/缓动直接复用 ``golden_spin`` /
        ``window_effects``，杜绝第二套数值。
        """
        target = self.sprite if sprite is None else sprite
        if target is None or not self._golden_spin_capable(target):
            return
        if getattr(self._probe, "active", False) or self._throw_egg.active:
            return
        spin = self._ensure_golden_spin(target)
        if spin is None:
            return
        spin.cancel_pending()
        spin.start()

    def _route_click_golden_spin(self, sprite) -> bool:
        """点击触发黄金回旋路由。

        - 直连模式（``golden_spin_direct``）或角色无点击素材：立即开转并返回
          True，调用方不再播点击反应/音效（点击已被效果层消费）；
        - armed 模式（有点击素材且未开直连）：记 pending 并返回 False，点击
          动画播完后由 ``_release_pending_golden_spin`` 接续。
        - 开关关 / 探头激活 / sprite 不支持旋转：False（调用方走普通点击链路）。
        """
        if self.is_session_pet(sprite):
            return False      # 会话小鱼的单击是「打开详情卡」，不许被转圈吃掉
        if self._probe.active:
            return False
        if not bool(self._config.get("golden_spin_on_click", False)):
            return False
        if not self._golden_spin_capable(sprite):
            return False
        spin = self._ensure_golden_spin(sprite)
        if spin is None:
            return False
        direct = bool(self._config.get("golden_spin_direct", False))
        has_clips = bool(self._categories_of(sprite).get("clicks"))
        if not direct and has_clips:
            spin.arm_after_click()
            return False
        spin.cancel_pending()
        spin.spin_direct()
        return True

    def _release_pending_golden_spin(self) -> None:
        """等着接在点击动画后面的那一圈：**被点的那只**播完点击动画就转（每 tick 问一次）。"""
        spin = self._golden_spin
        if spin is None or not spin.pending_after_click:
            return
        if self.behavior.state_of(self._golden_spin_target) != STATE_CLICK:
            spin.consume_click_finished()

    # ---- 联动动作（agent_link 的 request_link_* 落点） ----
    def _link_anim_busy(self) -> bool:
        """一次性动作（动作池/点击/移动）是否在播——联动请求不打断它。"""
        behavior = getattr(self, "behavior", None)
        if behavior is None:
            return False
        try:
            return behavior.state_of(self.sprite) in _LINK_ONESHOT_STATES
        except Exception:
            logging.debug("overlay: 读行为状态失败", exc_info=True)
            return False

    def switch_clip(self, name: str) -> bool:
        """播放指定动画（window.switch_clip 语义：一次性，播完回掷骰链）。"""
        if self.behavior is None or not str(name or ""):
            return False
        try:
            return bool(self.behavior.play_once(self.sprite, str(name)))
        except Exception:
            logging.debug("overlay: 切换动画失败 %s", name, exc_info=True)
            return False

    def request_link_anim(self, name: str) -> None:
        """Agent 联动动作请求：一次性动作播放中不打断，存为待播（最新覆盖旧的）。"""
        self.mark_activity()
        name = str(name or "")
        if not name:
            return
        self._pending_link_anim = name
        if not self._link_anim_busy():
            self._play_pending_link_anim()

    def _play_pending_link_anim(self) -> None:
        name, self._pending_link_anim = self._pending_link_anim, None
        if not name:
            return
        self.switch_clip(name)

    def request_link_idle(self) -> None:
        """Agent 回到空闲：取消待播联动；一次性动作让它播完自然回待机。"""
        self._pending_link_anim = None
        if self._link_anim_busy():
            return
        idles = self.idles
        if idles:
            self.switch_clip(self._pick_idle(idles))

    def _pick_idle(self, idles: list) -> str:
        rng = getattr(getattr(self, "behavior", None), "rng", None)
        chooser = getattr(rng, "choice", None)
        if callable(chooser):
            try:
                return str(chooser(list(idles)))
            except Exception:
                logging.debug("overlay: 随机待机取素材失败", exc_info=True)
        return str(idles[0])

    def set_link_next_provider(self, provider) -> None:
        """注入联动动作链「下一个动作」提供者（``_LinkAnimChain`` 消费）。"""
        self._link_next_provider = provider

    def clear_pending_link_anim(self) -> None:
        self._pending_link_anim = None
