# -*- coding: utf-8 -*-
"""产品壳对屏幕变化的反应：增减屏、换主屏、改几何，以及拖到一半屏没了。"""

from __future__ import annotations

import logging

from PySide6.QtCore import QPoint, QPointF, QRect

from .overlay_shell_window import ShellOverlayWindow


def _screen_name(screen) -> str:
    try:
        return str(screen.name())
    except Exception:
        return "?"


class ScreenEventsMixin:
    """``OverlayShell`` 的屏幕事件部分。"""

    # ---------------------------------------------------------------- 屏事件
    def _wire_screen_signals(self) -> None:
        self.app.screenAdded.connect(self.handle_screen_added)
        self.app.screenRemoved.connect(self.handle_screen_removed)
        self.app.primaryScreenChanged.connect(self.handle_primary_screen_changed)
        self._connect_screen(self._screen)

    def _connect_screen(self, screen) -> None:
        try:
            screen.geometryChanged.connect(self.handle_geometry_changed)
            screen.availableGeometryChanged.connect(self.handle_geometry_changed)
        except (AttributeError, TypeError):
            pass  # 测试假屏无 Qt 信号：几何同步由测试直调 handler

    def _disconnect_screen(self, screen) -> None:
        try:
            screen.geometryChanged.disconnect(self.handle_geometry_changed)
            screen.availableGeometryChanged.disconnect(self.handle_geometry_changed)
        except (AttributeError, TypeError, RuntimeError):
            pass

    def handle_geometry_changed(self, *args) -> None:
        """geometryChanged/availableGeometryChanged → 几何同步 + DPR 重喂。"""
        self._sync_geometry()
        if not self._screens.is_foreign(self.sprite):
            self.sprite.set_dpr(float(self._screen.devicePixelRatio()))
        self._refresh_self_talk_image_cache_for_dpr()

    def handle_screen_added(self, screen) -> None:
        """屏插入：主屏切换由 primaryScreenChanged 负责；4.2a 位置持久化后
        才有"回保存屏"语义，本刀只观测记录。"""
        logging.info("overlay: screen added (%s)", _screen_name(screen))
        self._screens.reconcile()  # 多了一块屏：开启跨屏拖拽

    def handle_screen_removed(self, screen) -> None:
        """屏拔出：被拔的是当前屏 → 先收尾拖拽再按比例迁移到新主屏重建；
        非当前屏不动作（主屏切换由 primaryScreenChanged 负责）。"""
        logging.info("overlay: screen removed (%s)", _screen_name(screen))
        if screen is self._screen:
            self._end_drag()  # 拖拽中拔屏处置（v1.1 §10）
            self._migrate_to_screen(self.app.primaryScreen())
        else:
            # 拔的是副屏：住在上面的 sprite 按比例回主屏，视口关掉。screenRemoved
            # 发出时这块屏还在在线清单里，所以显式把它当作已经没了。
            if screen in self._screens.viewports:
                self._end_drag()
            self._screens.forget_screen(screen)

    def handle_primary_screen_changed(self, screen) -> None:
        logging.info("overlay: primary screen changed -> %s", _screen_name(screen))
        self._migrate_to_screen(screen)

    def _sync_geometry(self) -> None:
        """当前屏几何/可用区变化：overlay 几何 + 控制器边界 + 全部 sprite 按比例迁移。

        主 sprite 与全部子肥鱼用**同一份** old/new bounds 迁移（G2：只迁主宠会让
        子肥鱼留在旧绝对坐标上，随后被新边界钳到同一条边，相对布局丢失）；
        ``_apply_bounds`` 只能整体排在循环**之后**——它一次把**全部** sprite 的
        钳制域换成新边界，还没轮到的那几只会被就地钳一次、旧位置比例当场抹掉。
        每只自己的换域与落点顺序在 ``_migrate_sprite_position`` 内（比例取旧边界，
        落点钳新边界）。
        overlay 全局原点变化（屏位置变）另同步气泡跟随器原点（不重建跟随器
        与气泡：重建会丢正在显示的气泡）。
        """
        old_bounds = QRect(self._bounds)
        old_origin = self.overlay.geometry().topLeft()
        self.overlay.setGeometry(self._screen.geometry())
        new_bounds = self._local_bounds(self._screen)
        for sprite in [self.sprite, *self._spawned]:
            if not self._screens.is_foreign(sprite):
                self._migrate_sprite_position(old_bounds, new_bounds, sprite)
        self._apply_bounds(new_bounds)
        # 住在别的屏上的 sprite：它们的坐标是相对本窗原点的，原点动了要重算
        self._screens.reconcile()
        self._sync_bubble_origin(old_origin)

    def _sync_bubble_origin(self, old_origin: QPoint) -> None:
        """overlay 全局原点变化后同步"按全局原点取坐标"的消费方（同屏几何路径）。

        原点 = ``overlay.geometry().topLeft()``，两个消费方都把它缓存在别处：
        - 气泡跟随器（``SpriteBubbleFollower.__init__`` 缓存；``set_origin`` 会在
          原点真变时把在显气泡重定位一次——同尺寸平移屏下 sprite 局部位置不变、
          没有位移通知，不同步则气泡停在旧全局位置）；
        - 岛墙桥（``IslandWindowBridge.set_origin``：更新原点 + 作废岛速基线 +
          立刻按新原点重算并重登记局部几何，否则墙留在旧原点、碰撞位置整体偏移）。

        仅原点真变时调用：任务栏等"只有 available 变化"的场景原点不变，两个消费
        方都不产生任何多余动作；无跟随器/无桥（岛碰撞关、无岛）时整段跳过，
        不凭空建桥、不重建气泡。
        """
        origin = self.overlay.geometry().topLeft()
        if origin == old_origin:
            return
        for follower in self._all_bubble_followers():
            try:
                follower.set_origin(origin)
            except Exception:
                logging.debug("overlay: 气泡跟随原点同步失败", exc_info=True)
        bridge = self.island_bridge
        if bridge is not None:
            try:
                bridge.set_origin(origin)
            except Exception:
                logging.debug("overlay: 岛墙原点同步失败", exc_info=True)

    def _apply_bounds(self, new_bounds: QRect) -> None:
        self._bounds = QRect(new_bounds)
        self.behavior.bounds = QRect(new_bounds)
        self.physics.set_bounds(new_bounds)
        # 主 sprite 与全部子肥鱼共用同一钳制域（4.2b：漏掉子肥鱼会让它们
        # 在几何变化后仍被旧屏边界钳制）
        for sprite in [self.sprite, *self._spawned]:
            if not self._screens.is_foreign(sprite):
                sprite.set_bounds(QRect(new_bounds))
        probe = getattr(self, "_probe", None)
        if probe is not None:
            probe.set_bounds(QRect(new_bounds))
        egg = getattr(self, "_throw_egg", None)
        if egg is not None:
            egg.set_bounds(QRect(new_bounds))

    def _migrate_sprite_position(self, old_bounds: QRect, new_bounds: QRect,
                                 sprite=None) -> None:
        """rx/ry 语义迁移：sprite 中心相对可用区的比例在几何变化前后不变。

        两步各按自己那一侧的边界口径算，顺序不能合并：

        - **取比例必须在换边界之前**——``PetSprite.set_bounds`` 会就地钳一次，
          先换边界就把旧位置的比例钳没了（G2 已锁死的语义）；
        - **写落点必须在换边界之后**——``set_pos`` 受当前边界钳制，落点在旧边界
          下先被截断、随后 ``_apply_bounds`` 扩边界也不回位：小屏/低分迁到大屏/
          高分时靠右/靠下的宠物整只卡在旧边缘（实测宽 1000→1600：比例落点
          x≈1230 被旧边界钳成 744）。

        只换本只的钳制域（本只以外的 sprite 各自的边界在轮到自己时才换，
        比例取自它们各自的旧位置），``_apply_bounds`` 随后统一写一遍是同值幂等。
        """
        sprite = self.sprite if sprite is None else sprite
        if sprite is None:
            return
        if old_bounds.width() <= 0 or old_bounds.height() <= 0:
            return
        rect = sprite.rect()
        rx = (rect.x() + rect.width() / 2.0 - old_bounds.x()) / old_bounds.width()
        ry = (rect.y() + rect.height() / 2.0 - old_bounds.y()) / old_bounds.height()
        ncx = new_bounds.x() + rx * new_bounds.width()
        ncy = new_bounds.y() + ry * new_bounds.height()
        sprite.set_bounds(QRect(new_bounds))
        sprite.set_pos(QPointF(ncx - rect.width() / 2.0, ncy - rect.height() / 2.0))

    def _migrate_to_screen(self, new_screen) -> None:
        """overlay 重建到新屏（屏热插拔/主屏切换）：sprite 按比例迁移坐标。

        重建出的新 overlay 是**未显示**的新窗口：是否 show 回桌面、是否补放行
        播放节拍、是否重挂气泡，全部按迁移前的有效可见性快照决定（见下
        ``was_visible``）——隐藏中的窗口不因一次屏事件自己冒出来。
        """
        if new_screen is None or new_screen is self._screen:
            return
        old_bounds = QRect(self._bounds)
        old_overlay = self.overlay
        # 迁移前快照"有效可见性"（= 整窗可见 **且** 不在全屏避让隐藏态）。迁移
        # 后是否 show / 补放行播放节拍只认它：隐藏中的窗口（托盘
        # ``set_pet_visible(False)`` / 全屏避让 ``_auto_hidden``）不得因为一次屏
        # 事件被重建路径无条件 show 回桌面。全屏避让按 watcher 口径——迁移本身
        # 不重评全屏探测，故沿用当下的 ``_auto_hidden``（切走前它已把窗口 hide，
        # 只是钉住"别顺手显示"这一方向；真解除仍由 watcher 的翻转回调走显示路径）。
        was_visible = self.overlay.isVisible() and not self._auto_hidden
        # 迁移前抓一份"正在显示的非粘滞气泡"文案：下面 ``_bind_bubble`` 会
        # ``follower.close()`` 关掉旧气泡窗（旧版气泡是独立 Tool 窗，跨屏只跟随
        # 不销毁），不抓就整条气泡在拔屏瞬间消失。
        transient_bubble = self._snapshot_transient_bubble()
        self._end_drag()
        self._disconnect_screen(self._screen)
        self._screen = new_screen
        new_bounds = self._local_bounds(new_screen)
        self.overlay = ShellOverlayWindow(new_screen, driver=self.driver)
        self._wire_overlay(self.overlay)
        self.overlay.add_position_listener(self.sprite, self._on_main_sprite_moved)
        # 4.2b：子肥鱼随主 sprite 一起迁到新 overlay（否则拔屏/主屏切换后
        # 它们留在已关闭的旧 overlay 上，等于静默消失）
        for sprite in [self.sprite, *self._spawned]:
            old_overlay.remove_sprite(sprite, release_clip=False)  # 搬家不是离场：clip 和保持的动作都留着
            self.overlay.add_sprite(sprite)
            if self._screens.is_foreign(sprite):
                continue  # 住在别的屏上：下面 rebind 按新原点重新安置
            sprite.home_screen = new_screen
            sprite.set_dpr(float(new_screen.devicePixelRatio()))
            self._migrate_sprite_position(old_bounds, new_bounds, sprite)
        self._apply_bounds(new_bounds)
        # 副屏视口挂在旧 overlay 上、坐标相对旧原点：全部重建到新 overlay
        self._screens.rebind(self.overlay)
        self._apply_window_capabilities()  # on_top/穿透复合/监视器门重挂
        self._connect_screen(new_screen)
        was_started = self._started
        # M-2：驱动器为进程级共享（新 overlay 已在构造时挂上）——不再停旧表
        # 再起新表（那会在多 overlay 下停掉整组 tick）；旧 overlay 关闭即摘除。
        if getattr(self, "_feeding", None) is not None:
            self._bind_feeding()
        if getattr(self, "_bubble_follower", None) is not None:
            # 跟随器把旧 overlay 记进了自身（构造参数 + 位置监听者），迁移必须
            # **全部**重建（B7b：主 + 每只子宠各一只）。
            self._rebuild_all_bubbles()
        bridge = self.island_bridge
        if bridge is not None:
            # 屏迁移：岛墙局部坐标按新 overlay 原点重算（气泡跟随器同款）
            bridge.set_origin(self.overlay.geometry().topLeft())
        if was_started:
            # 新 overlay 是新 HWND：锁屏通知注册改挂到它上面（旧句柄随关闭失效）。
            # 注册按 HWND 走、与可见性无关，故不并进下面的可见分支：隐藏中迁移
            # 不回这里重挂的话，锁屏消息仍发往已关闭的旧句柄（休眠/唤醒收不到）。
            self._register_session_notifications()
        if was_started and was_visible:
            self.overlay.show()
            self.overlay.start()
            # 迁移前可见 = 该显示就显示：迁移重建不该把播放节拍留在暂停
            # （隐藏期压住的暂停归真正的显示路径解除，可见态下必须补放行，
            # 否则窗口可见而宠冻在首帧——与挂机冻结同貌）。
            self._set_all_clips_paused(False)
            # 迁移不丢气泡：新建的跟随器自带一只**空**气泡窗（未 show），
            # 把原内容按同一口径重新挂上——粘滞提醒（含队列来源，pump_alerts
            # 与粘滞提醒都写 ``_sticky_*``）优先；非粘滞的限时气泡用
            # 迁移前抓下的文案补一次（不可见壳不冒泡，故本分支只在迁移前
            # 可见时进入，与 set_pet_visible(False) 同纪律）。
            self._restore_sticky_bubble()
            if transient_bubble is not None:
                text, subtitle, duration_ms = transient_bubble
                self._show_bubble_text(text, duration_ms, subtitle=subtitle)
        old_overlay.close()

    def _end_drag(self) -> None:
        """拖拽中拔屏/迁移：按当前位置松手收尾，清掉 overlay 的 grab 状态。"""
        grab = getattr(self.overlay, "_mouse_grab", None)
        if grab is None:
            return
        try:
            offset = getattr(grab, "_drag_offset", None)      # on_release 要的是光标位置，不是鱼的位置
            grab.on_release(QPointF(grab.pos) + (offset if offset is not None else QPointF()))
        except Exception:
            logging.exception("overlay: 屏事件收尾拖拽失败")
        self.overlay._mouse_grab = None
        self.overlay._press_global = None
