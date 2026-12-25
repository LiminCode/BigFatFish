# -*- coding: utf-8 -*-
"""产品壳的自言自语：主肥鱼和每只小肥鱼各自计时，配图由一个后台线程先解码好。"""

from __future__ import annotations

import math
import queue
import threading
import time
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QImage, QPixmap

from . import window_alerts
from .config import (
    DEFAULT_SELF_TALK_DURATION_SECONDS,
    DEFAULT_SELF_TALK_MAX_INTERVAL,
    DEFAULT_SELF_TALK_MIN_INTERVAL,
)
from .fun_image_popup import oijingjing_image_path, resolve_fun_asset
from .overlay_slot_settings import _clamped_float
from .speech_bubble import (
    image_display_edge,
    list_self_talk_images,
)
from .speech_bubble_text import SELF_TALK_IMAGE_MAX_EDGE_DEFAULT, clamp_image_max_edge

# 自言自语配图解码缓存的安全余量：气泡出图按显示盒等比适配，呼吸气泡的图像
# 安全区（``speech_bubble._breath_size_for_content``）在窄配图大小下会比标准盒
# 略宽（≤ 气泡宽 ×0.7，气泡宽 ≤ 显示盒长边 + 一点），1.1 覆盖这点溢出；同时也
# 吸收 Qt 把逻辑矩形映射到设备像素时的取整。超出部分本来就会被 Smooth
# 缩放掉，不追求精确贴合。
_SELF_TALK_IMAGE_CACHE_SLACK = 1.1


def self_talk_image_cache_edge_for_limit(max_edge: int, dpr: float = 1.0, style_id: str = "") -> int:
    """配图按原始大小显示时的缓存目标长边 ＝ 实际能画到的长边 × DPR × 余量。

    显示时长边不会超过上限（吐气水泡样式下只到上限的 55%，见
    ``speech_bubble.image_display_edge``），再多的像素画不出来，纯占内存——实测 72 张图
    在上限 420、DPR 1.25 下，按上限留是 77 MB，按水泡里实际画到的尺寸留是 25 MB 左右。
    解码线程只缩不放，所以比这小的图在缓存里保持原始尺寸。"""
    edge = image_display_edge(clamp_image_max_edge(max_edge), style_id) * max(1.0, float(dpr))
    return int(math.ceil(edge * _SELF_TALK_IMAGE_CACHE_SLACK - 1e-6))


def _resolve_self_talk_image_dir(raw: str) -> str:
    """解析自言自语配图目录。

    用户显式配置的外部目录被删除后不再回退内置
    彩蛋池（用户删目录的意图就是"不要再看图"），相对路径（内置 assets）保留
    回退以兼容便携包目录迁移。
    """
    raw = str(raw or "").strip()
    if not raw:
        return ""
    candidate = Path(raw).expanduser()
    if candidate.is_absolute() and not candidate.is_dir():
        return ""
    return str(resolve_fun_asset(raw, oijingjing_image_path().parent))


class _SpriteSelfTalkHost:
    """一只**子** sprite 的自言自语宿主（``window_alerts`` host 形函数的适配面）。

    旧架构每只宠各自计时、各自冒泡；主 sprite
    在单进程壳里仍走壳自身的自言自语机（``OverlayShell._self_talk_*``，历史行为
    逐点不变），本类只服务子 sprite：各自一份配置快照、各自一个**单发**定时器
    （不新增常驻高频表——每次冒泡后重排下一次，与旧版同构）。
    """

    def __init__(self, shell, sprite) -> None:
        self._shell = shell
        self._sprite = sprite
        # 属性名必须叫 ``_self_talk_timer``：``window_alerts`` 的 host 形函数
        # 直接读写它（``schedule_self_talk`` 停表 + 起表）。
        self._self_talk_timer = QTimer(shell)
        self._self_talk_timer.setSingleShot(True)
        self._self_talk_timer.timeout.connect(self._on_timeout)
        self._last_self_talk_text: str | None = None
        self._self_talk_images_checked_at = 0.0
        self.reload()

    # ---------------------------------------------------------------- 配置面
    @property
    def cfg(self):
        return self._shell._sprite_config(self._sprite)

    @property
    def on_self_talk_speak(self):
        """朗读通道（与主宠共用同一条：旧架构都是 ``win.on_self_talk_speak``）。"""
        return getattr(self._shell, "on_self_talk_speak", None)

    # ``window_alerts`` 的 host 形函数直接读这些私有属性
    @property
    def _bubble_suppressed(self) -> bool:
        return bool(getattr(self._shell, "_bubble_suppressed", False))

    def _sprite_in_flight(self, sprite=None) -> bool:
        """这一只是否正在飞行（宿主面：默认就是本宿主绑定的 sprite）。"""
        return self._shell._sprite_in_flight(
            self._sprite if sprite is None else sprite)

    def _bubble_blocked(self, sprite=None) -> bool:
        """本 sprite 的气泡门禁（设置页抑制期或这一只正在飞行）。"""
        return self._shell._bubble_blocked(
            self._sprite if sprite is None else sprite)

    @property
    def _sticky_bubble_active(self) -> bool:
        return bool(getattr(self._shell, "_sticky_bubble_active", False))

    @property
    def _alert_current(self):
        return getattr(self._shell, "_alert_current", None)

    @property
    def _bubble_busy_until(self) -> float:
        return float(getattr(self._shell, "_bubble_busy_until", 0.0))

    def isVisible(self) -> bool:  # noqa: N802 (Qt 命名)
        return self._shell._sprite_speech_visible(self._sprite)

    def reload(self) -> None:
        """（重）读该 sprite 自己那份 self_talk 配置（配置同步边界调用）。"""
        cfg = self.cfg
        self._self_talk_enabled = bool(cfg.get("self_talk_enabled", False))
        self._self_talk_texts = window_alerts.read_self_talk_texts(
            cfg.get("self_talk_texts"))
        self._self_talk_duration_seconds = _clamped_float(
            cfg.get("self_talk_duration_seconds"),
            DEFAULT_SELF_TALK_DURATION_SECONDS, 1.0, 300.0)
        self._self_talk_image_dir = str(cfg.get("self_talk_image_dir", "") or "")
        self._self_talk_images = list_self_talk_images(
            _resolve_self_talk_image_dir(self._self_talk_image_dir))
        self._self_talk_image_scale = _clamped_float(
            cfg.get("self_talk_image_scale"), 100, 50.0, 300.0) / 100.0
        self._self_talk_image_max_edge = clamp_image_max_edge(cfg.get("self_talk_image_max_edge"))
        self._self_talk_min_interval = max(5.0, _clamped_float(
            cfg.get("self_talk_min_interval"),
            DEFAULT_SELF_TALK_MIN_INTERVAL, 0.0, 86400.0))
        self._self_talk_max_interval = max(self._self_talk_min_interval, _clamped_float(
            cfg.get("self_talk_max_interval"),
            DEFAULT_SELF_TALK_MAX_INTERVAL, 0.0, 86400.0))
        self._self_talk_images_checked_at = time.monotonic()
        # 配图 decode 走壳共享的路径→QImage 缓存 + 后台预热线程（各 sprite 的
        # 图片清单不同，缓存按绝对路径天然不串号）；**不动**壳的代次计数器，
        # 免得 spawn 一只子宠就把主宠在飞的解码作废。
        self._shell._start_self_talk_image_load(self._self_talk_images)

    # ---------------------------------------------------------------- 调度/冒泡
    def schedule(self, *, after_display: bool = False) -> None:
        window_alerts.schedule_self_talk(self, after_display=after_display)

    def _schedule_self_talk(self, *, after_display: bool = False) -> None:
        """host 形别名（``window_alerts.on_self_talk_timeout`` 读这个私有名）。"""
        self.schedule(after_display=after_display)

    def stop(self) -> None:
        self._self_talk_timer.stop()

    def close(self) -> None:
        self.stop()
        timer, self._self_talk_timer = self._self_talk_timer, None
        if timer is not None:
            try:
                timer.deleteLater()
            except RuntimeError:
                pass

    def _on_timeout(self) -> None:
        window_alerts.on_self_talk_timeout(self)

    def _show_self_talk_text(self, text: str) -> bool:
        if self._bubble_blocked():
            return False
        return self._shell._show_bubble_text_for(
            self._sprite, str(text), int(round(self._self_talk_duration_seconds * 1000)))

    def _show_random_self_talk(self) -> bool:
        """随机一条自言自语（文本或配图），落点 = 这只 sprite 自己的气泡。

        抽样/出图概率复用 ``window_alerts`` 的纯逻辑函数；配图只走壳的预热缓存
        （GUI 线程绝不付磁盘/解码税——冷缓存回退文本，与主宠同口径）。
        """
        if self._bubble_blocked():
            return False
        if self._sticky_bubble_active or self._alert_current is not None:
            return False
        now = time.monotonic()
        if now - self._self_talk_images_checked_at > 60.0:
            self._self_talk_images_checked_at = now
            live = [path for path in self._self_talk_images if path.is_file()]
            if len(live) != len(self._self_talk_images):
                self._self_talk_images = live
        picked = window_alerts.pick_self_talk_choice(
            self._self_talk_texts, self._self_talk_images,
            window_alerts.self_talk_image_chance(self))
        if picked is None:
            return False
        kind, value = picked
        duration_ms = int(round(self._self_talk_duration_seconds * 1000))
        if kind == "image":
            self._last_self_talk_text = None
            follower = self._shell._bubble_for(self._sprite)
            if follower is None:
                return False
            image = self._shell._self_talk_image_cache.get(str(value))
            if image is None or image.isNull():
                self._shell._start_self_talk_image_load([value])
                text = window_alerts.fallback_self_talk_text(
                    self._self_talk_texts, self._self_talk_images, value)
                if text is None:
                    return False
                self._last_self_talk_text = text
                return self._show_self_talk_text(text)
            return follower.show_image(
                value, duration_ms, image_scale=self._self_talk_image_scale,
                pixmap=QPixmap.fromImage(image),
                image_max_edge=self._self_talk_image_max_edge)
        self._last_self_talk_text = value
        return self._show_self_talk_text(value)

#: 图片解码串行锁（插件首用竞态防线）：Qt 的图片格式插件（dyld 装载 +
#: QFactoryLoader 缓存）在多线程并发首用下会原生崩溃（mac CI 实锤）；后台
#: 预热路径统一过它。GUI 线程的同步解码（首帧/跳帧）是既有路径不套它——
#: 否则预热线程持锁时 GUI 同步解码会被反锁（吞吐倒挂）。
_IMAGE_DECODE_LOCK = threading.Lock()

#: 自言自语配图加载队列（单 worker 串行；见 ``_start_self_talk_image_load``）。
#: 条目 = (cache, pending, edge, gen, gen_now)；gen_now 回读壳的换代戳。
_SELF_TALK_LOAD_Q: "queue.Queue" = queue.Queue()

_self_talk_loader_started = False
_self_talk_loader_lock = threading.Lock()


def _self_talk_loader_loop() -> None:
    """配图加载 worker：逐批次逐图串行解码（进程内唯一配图解码线程）。"""
    while True:
        item = _SELF_TALK_LOAD_Q.get()
        if item is None:
            return  # 收口哨兵（进程退出）
        cache, pending, edge, gen, gen_now = item
        for path in pending:
            if gen != gen_now():
                break  # 已换代：本批剩余作废
            with _IMAGE_DECODE_LOCK:
                if gen != gen_now():
                    break  # 等锁期间被换代
                img = QImage(path)
                if img.isNull():
                    continue
                if img.width() > edge or img.height() > edge:
                    img = img.scaled(
                        edge, edge,
                        Qt.AspectRatioMode.KeepAspectRatio,
                        Qt.TransformationMode.SmoothTransformation)
                if gen != gen_now():
                    break  # 解码期间被换代：缓存已按新尺寸清空，旧图不许再进去
                cache[path] = img


def _start_self_talk_loader() -> None:
    """懒起配图加载 worker（幂等；进程级唯一，随进程退出消亡）。"""
    global _self_talk_loader_started
    with _self_talk_loader_lock:
        if _self_talk_loader_started:
            return
        _self_talk_loader_started = True
    threading.Thread(target=_self_talk_loader_loop, daemon=True,
                     name="self-talk-img-loader").start()


class SelfTalkMixin:
    """``OverlayShell`` 的自言自语部分（主肥鱼用壳自己的计时器，小肥鱼各有一个 ``_SpriteSelfTalkHost``）。"""

    # ---- 子 sprite 的自言自语宿主（各自计时；主 sprite 仍走壳自身的机） ----
    def _ensure_self_talk_host(self, sprite):
        """子 sprite 的自言自语宿主（幂等）；主 sprite/未知身份返回 None。"""
        if sprite is None or sprite is getattr(self, "sprite", None):
            return None
        host = self._self_talk_hosts.get(sprite)
        if host is None:
            host = _SpriteSelfTalkHost(self, sprite)
            self._self_talk_hosts[sprite] = host
        return host

    def _close_self_talk_host(self, sprite) -> None:
        host = self._self_talk_hosts.pop(sprite, None)
        if host is not None:
            host.close()

    def _schedule_self_talk_for(self, sprite, *, after_display: bool = False) -> None:
        """按 sprite 排下一次自言自语（主 = 壳的表，子 = 它自己的单发表）。"""
        if sprite is None or sprite is getattr(self, "sprite", None):
            self._schedule_self_talk(after_display=after_display)
            return
        host = self._self_talk_hosts.get(sprite)
        if host is not None:
            host.schedule(after_display=after_display)

    def _stop_all_self_talk_hosts(self) -> None:
        for host in list(self._self_talk_hosts.values()):
            host.stop()

    def _resume_all_self_talk_hosts(self) -> None:
        for host in list(self._self_talk_hosts.values()):
            host.schedule()

    def _reload_self_talk_hosts(self, sprites) -> None:
        """指定子宠的 self_talk 配置热改（配置同步边界）：重读 + 重排下一次。"""
        for sprite in list(sprites):
            host = self._self_talk_hosts.get(sprite)
            if host is None:
                continue
            host.reload()
            host.schedule()

    def _init_self_talk(self) -> None:
        """自言自语的周期定时器（设置已在复活小肥鱼之前读好）。"""
        self._self_talk_timer = QTimer(self)
        self._self_talk_timer.setSingleShot(True)
        self._self_talk_timer.timeout.connect(self._on_self_talk_timeout)
        self._schedule_self_talk()  # 首次排程

    def _load_self_talk_settings(self) -> None:
        """（重）读 self_talk 族配置字段。构造期调一次；
        运行期配置变更由 refresh_settings 再调——否则改开关/间隔/点击行为
        /配图目录要重启才生效（「改了没反应」会被当成 bug 报回来）。"""
        config = self._config
        self._self_talk_enabled = bool(config.get("self_talk_enabled", False))
        self._self_talk_texts = window_alerts.read_self_talk_texts(
            config.get("self_talk_texts"))
        self._self_talk_duration_seconds = max(
            1.0, min(300.0, float(config.get(
                "self_talk_duration_seconds", DEFAULT_SELF_TALK_DURATION_SECONDS))))
        self._self_talk_image_dir = str(config.get("self_talk_image_dir", "") or "")
        self._self_talk_images = list_self_talk_images(
            _resolve_self_talk_image_dir(self._self_talk_image_dir))
        self._self_talk_image_scale = max(
            0.5, min(3.0, float(config.get("self_talk_image_scale", 100)) / 100.0))
        self._self_talk_image_max_edge = clamp_image_max_edge(config.get("self_talk_image_max_edge"))
        self._self_talk_min_interval = max(
            5.0, float(config.get(
                "self_talk_min_interval", DEFAULT_SELF_TALK_MIN_INTERVAL)))
        self._self_talk_max_interval = max(
            self._self_talk_min_interval,
            float(config.get(
                "self_talk_max_interval", DEFAULT_SELF_TALK_MAX_INTERVAL)))
        # 点击路径共享：实际显示的文本（图片气泡显式记 None，朗读据此静默）
        self._last_self_talk_text: str | None = None
        self.click_show_self_talk = bool(config.get("click_show_self_talk", False))
        # 配图缓存按**签名**重建（清单 mtime/size + 目标显示尺寸），后台解码预热
        # ——GUI 只在出泡时取缓存（同步读图是 100-256ms 慢帧源，py-spy 实测）。
        # 签名没变就什么都不做：绝大多数 refresh 改的是气泡风格/间隔这类与配图
        # 无关的键，旧实现每次都清空重解全部配图（24 张 36.8MB 的 CPU+IO）。
        self._self_talk_images_checked_at = time.monotonic()
        signature = self._self_talk_image_cache_signature()
        if self._self_talk_image_cache_sig != signature or not self._self_talk_image_cache:
            self._rebuild_self_talk_image_cache(signature)

    # ---- 自言自语族 ----
    def _schedule_self_talk(self, *, after_display: bool = False) -> None:
        """排下一次自言自语（``window_alerts.schedule_self_talk`` host 形转发）。"""
        window_alerts.schedule_self_talk(self, after_display=after_display)

    def _on_self_talk_timeout(self) -> None:
        """周期定时器到点（``window_alerts.on_self_talk_timeout`` host 形转发）。"""
        window_alerts.on_self_talk_timeout(self)

    def _show_self_talk_text(self, text: str) -> bool:
        """自言自语文本落地（sprite 版，**不可**直接复用 window_alerts 同名函数）。

        可点态由壳自己切换（见 ``_apply_bubble_interactive``），文本交给跟随器，锚点由 follower 自算（气泡锚 sprite 身体框）。
        """
        if self._bubble_blocked() or not self._sprite_visible(self.sprite):
            return False      # 主肥鱼被单独藏起来时不对着空气说话（通知照常弹）
        self._apply_bubble_interactive()
        return self._show_bubble_text(
            str(text), int(self._self_talk_duration_seconds * 1000))

    def _show_random_self_talk(self) -> bool:
        """随机一条自言自语（文本或配图）。

        抽样与出图概率复用 ``window_alerts`` 的纯逻辑函数
        （``pick_self_talk_choice`` / ``self_talk_image_chance``，无 host 依赖）；
        落地走 sprite 版气泡面（配图 = 刀 1 的 ``SpriteBubbleFollower.show_image``），
        不触碰 window 私面。
        """
        if self._bubble_blocked() or not self._sprite_visible(self.sprite):
            return False
        # 审批等一直挂着的气泡优先，自言自语不覆盖（window_alerts 同款守卫）
        if self._sticky_bubble_active or self._alert_current is not None:
            return False
        # 惰性剔除运行期间被删除的图片——但 stat 是磁盘税（py-spy 实测
        # 每次自言自语 timeout 全量 is_file 一遍 = 48-56ms 慢帧），
        # 60s 才复查一次（配置热改路径会主动重置该时刻）。
        now = time.monotonic()
        if now - getattr(self, "_self_talk_images_checked_at", 0.0) > 60.0:
            self._self_talk_images_checked_at = now
            # 整个目录重新列一遍：既能发现被删掉的图，也能把运行期间新放进去的图收进来
            live_images = list_self_talk_images(
                _resolve_self_talk_image_dir(self._self_talk_image_dir)) or [
                    path for path in self._self_talk_images if path.is_file()]
            if live_images != self._self_talk_images:
                self._self_talk_images = live_images
                self._warm_self_talk_images()
                # 清单变了：没人再用的图扔掉。先 list：加载线程可能正往里填
                live_keys = set(self._all_self_talk_images())
                for key in list(self._self_talk_image_cache):
                    if key not in live_keys:
                        self._self_talk_image_cache.pop(key, None)
        picked = window_alerts.pick_self_talk_choice(
            self._self_talk_texts, self._self_talk_images,
            window_alerts.self_talk_image_chance(self))
        if picked is None:
            return False
        kind, value = picked
        duration_ms = int(round(self._self_talk_duration_seconds * 1000))
        self._apply_bubble_interactive()
        if kind == "image":
            # 图片气泡没有可朗读的文本：显式记 None，点击路径据此保持安静
            self._last_self_talk_text = None
            follower = getattr(self, "_bubble_follower", None)
            if follower is None:
                return False
            # 只走 worker 预热好的缓存（GUI 同步读图+解码是 100-256ms 慢帧
            # 源，py-spy 实测）；缓存未命中（decode 在飞/读取失败）这次先
            # 回退文本，下次命中再出图——绝不在 GUI 线程付磁盘/解码税。
            image = self._self_talk_image_cache.get(str(value))
            if image is None or image.isNull():
                self._warm_self_talk_images()
                text = window_alerts.fallback_self_talk_text(
                    self._self_talk_texts, self._self_talk_images, value)
                if text is None:
                    return False
                self._last_self_talk_text = text
                return self._show_self_talk_text(text)
            return follower.show_image(
                value, duration_ms, image_scale=self._self_talk_image_scale,
                pixmap=QPixmap.fromImage(image),
                image_max_edge=self._self_talk_image_max_edge)
        self._last_self_talk_text = value
        return self._show_self_talk_text(value)

    def _self_talk_gen_now(self) -> int:
        """当前配图预热换代戳（加载 worker 的作废判据回读口）。"""
        return self._self_talk_image_warm_gen

    def _all_self_talk_images(self) -> list[str]:
        """主肥鱼和每只小肥鱼的配图路径，去重（它们共用一份缓存）。"""
        paths = [str(path) for path in self._self_talk_images]
        for host in self._self_talk_hosts.values():
            paths.extend(str(path) for path in getattr(host, "_self_talk_images", ()))
        return list(dict.fromkeys(paths))

    def _warm_self_talk_images(self) -> None:
        """后台把所有配图解码进缓存（QImage，线程安全），正在解的上一批作废；界面线程只取缓存。"""
        self._self_talk_image_warm_gen += 1
        self._start_self_talk_image_load(self._all_self_talk_images())

    def _rebuild_self_talk_image_cache(self, signature) -> None:
        """清单或目标尺寸变了：清空缓存按新的重解。"""
        self._self_talk_image_cache_sig = signature
        self._self_talk_image_warm_gen += 1      # 先作废在解的那批，免得它把旧尺寸的图填回来
        self._self_talk_image_cache.clear()
        self._warm_self_talk_images()

    def _self_talk_screen_dpr(self) -> float:
        """当前屏 DPR（配图缓存按物理像素定尺寸；读不到按 1.0）。

        与 ``sprite.set_dpr`` 同源（``self._screen``），不从 overlay 窗口取——
        QScreen 只能在 GUI 线程读，而目标尺寸在起解码线程**之前**算好。
        """
        try:
            return float(self._screen.devicePixelRatio())
        except Exception:
            return 1.0

    def _self_talk_image_cache_edge(self) -> int:
        """本壳当前配置下的配图缓存目标长边（像素）。

        配图按原始大小显示、长边不超过上限，所以缓存也只需要留到「上限 × DPR」。"""
        return self_talk_image_cache_edge_for_limit(
            getattr(self, "_self_talk_image_max_edge", SELF_TALK_IMAGE_MAX_EDGE_DEFAULT),
            self._self_talk_screen_dpr(),
            str(self._config.get("self_talk_bubble_style", "") or ""))

    def _self_talk_image_cache_signature(self) -> tuple:
        """配图缓存签名：(（路径, mtime_ns, size) 清单, 目标长边)。

        清单变了（换目录/加删图/原地替换素材）或显示尺寸变了（配图大小热改、
        换到不同 DPR 的屏）都必须重建；两者都没变时缓存直接复用——旧实现每次
        外部配置变更都清空并重新解码全部配图（24 张 36.8MB 的 CPU+IO），
        而绝大多数 refresh 改的是气泡风格/间隔这类与配图无关的键。
        """
        entries = []
        for path in self._self_talk_images:
            try:
                st = path.stat()
                entries.append((str(path), st.st_mtime_ns, st.st_size))
            except OSError:
                entries.append((str(path), 0, 0))  # 读不到：按占位签名参与比对
        return (tuple(entries), self._self_talk_image_cache_edge())

    def _refresh_self_talk_image_cache_for_dpr(self) -> None:
        """屏 DPR 变了（换屏/改缩放，不经过配置刷新的那条路）：签名不匹配才重建。

        目标尺寸吃 DPR，签名变了就得按新物理像素重解；DPR 没变时这里只做一次
        ``devicePixelRatio()`` 比较、连图片清单都不 stat（几何事件可能来得频繁，
        不能白刷 24 张图）。
        """
        sig = self._self_talk_image_cache_sig
        if sig and sig[1] == self._self_talk_image_cache_edge():
            return
        self._self_talk_images_checked_at = time.monotonic()
        self._rebuild_self_talk_image_cache(self._self_talk_image_cache_signature())

    def _cancel_self_talk_image_loads(self) -> None:
        """作废在飞的配图加载批次（stop/退出收口）：换代戳推一格，加载线程
        在下一张图前自查退出。线程是 ``threading.Thread`` 守护线程，不归 Qt
        对象树管——壳停了它们还活着，进程退出时原生解码会撞上 Qt 拆除。"""
        self._self_talk_image_warm_gen += 1

    def _start_self_talk_image_load(self, paths) -> None:
        """把还没进缓存的图片交给加载线程（没有就什么都不做）。

        不动换代戳：小肥鱼上场时预热自己的配图，不该作废主肥鱼正在解的那批。
        """
        cache = self._self_talk_image_cache
        pending = [str(p) for p in paths if str(p) not in cache]
        if not pending:
            return
        # 目标尺寸在 GUI 线程算好（读 QScreen DPR 不能在 worker 里做），
        # 整批共用——中途换屏/改配图大小由调用方的签名重建接管。
        edge = self._self_talk_image_cache_edge()

        # 单 worker 加载队列（取代"每批一条守护线程"）：Qt 图片插件并发首用
        # 会原生崩溃（mac CI 实锤：每个崩点 dump 都有复数加载线程在场），线程
        # 攒多了又把全局锁挤爆、把活批次的预热饿死（CI 超时实锤）。单线程串行
        # = 无并发 + 无雪崩；换代戳逐图复查，作废批次零成本跳过。
        _start_self_talk_loader()
        _SELF_TALK_LOAD_Q.put((cache, pending, edge, self._self_talk_image_warm_gen, self._self_talk_gen_now))

    def _show_click_self_talk(self, click_name: str = "", sprite=None) -> bool:
        """点击自言自语（``window_alerts.show_click_self_talk`` host 形转发）。

        可安全转发：该实现只调用 ``host._show_self_talk_text`` /
        ``host._show_random_self_talk``（本类覆写的 sprite 版 / 子宠宿主版）与
        ``host.on_self_talk_speak``（朗读通道），自己不做 window 私面 import。

        ``sprite`` = 被点的那一只（B7b）：子宠走它自己的宿主（自己那份台词池/
        间隔/气泡），主宠仍走壳。
        """
        if sprite is None or sprite is getattr(self, "sprite", None):
            return bool(window_alerts.show_click_self_talk(self, click_name))
        host = self._self_talk_hosts.get(sprite)
        if host is None:
            return False
        return bool(window_alerts.show_click_self_talk(host, click_name))
