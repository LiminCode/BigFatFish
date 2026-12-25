# -*- coding: utf-8 -*-
"""产品壳里的一群肥鱼：手动生的、会话小鱼、退出与召回、护驾与列队、换角色，以及各自位置的保存。"""

from __future__ import annotations

import logging

from PySide6.QtCore import QPointF, QRect
from PySide6.QtGui import QRegion

from . import catalog, overlay_spawn_state, slot_manager
from .config import (
    DEFAULT_SELF_TALK_BUBBLE_STYLE,
    SESSION_PETS_MAX_CAP,
)
from .overlay_slot_settings import PER_SLOT_SETTING_KEYS
from .pet_sprite import INTERACTION_NORMAL


class FishMixin:
    """``OverlayShell`` 管「现在有哪几只肥鱼、各在哪」的部分。"""

    def _go_default_corner(self, sprite) -> None:
        """把指定 sprite 送回右下角（window.go_default_corner 等价）。"""
        sprite.set_pos(self._default_corner_pos(self._bounds_of(sprite), sprite.rect()))

    # ---------------------------------------------------------------- 位置持久化
    def _pos_from_ratios(self, rx: float, ry: float, sprite=None) -> QPointF:
        """rx/ry（身体中心相对可用区比例）反解 sprite 左上角坐标。

        以**身体框**中心为锚，扣除
        身体框在 sprite 矩形内的偏移（body_box 未声明的角色退化为全画布）。
        """
        sprite = self.sprite if sprite is None else sprite
        body = (sprite.body_rect() if hasattr(sprite, "body_rect")
                else sprite.rect())
        bw, bh = body.width(), body.height()
        bounds = self._bounds_of(sprite)
        cx = bounds.left() + rx * bounds.width()
        cy = bounds.top() + ry * bounds.height()
        off_x = body.x() - sprite.rect().x()
        off_y = body.y() - sprite.rect().y()
        # 去掉浮点尾巴：763.9999… 画的时候会截成 763，存一次、恢复一次就挪了一个像素
        return QPointF(round(cx - bw / 2 - off_x, 3), round(cy - bh / 2 - off_y, 3))

    def _sprite_geometry(self, sprite, bounds: QRect) -> dict | None:
        """sprite 当前几何 → rx/ry/facing/scale（save_position 的共用算式）。

        bounds 非法（未初始化/退化为 0 宽高）返回 None：宁可不落盘，也不写
        NaN/Inf 比例污染下一次恢复。
        """
        if bounds.width() <= 0 or bounds.height() <= 0:
            return None
        body = (sprite.body_rect() if hasattr(sprite, "body_rect")
                else sprite.rect())
        cx = body.x() + body.width() / 2.0
        cy = body.y() + body.height() / 2.0
        geometry = {
            "rx": (cx - bounds.left()) / bounds.width(),
            "ry": (cy - bounds.top()) / bounds.height(),
            "scale": float(getattr(sprite, "scale", 1.0) or 1.0),
        }
        facing = getattr(sprite, "facing", None)
        if facing in ("left", "right"):
            geometry["facing"] = facing
        # 屏幕身份：比例是相对**它所在那块屏**的可用区算的，重启要回同一块屏
        # （None = 主屏，跟着主屏走）
        geometry["screen_name"] = self._screens.name_of(sprite)
        return geometry

    def _bounds_of(self, sprite) -> QRect:
        """该 sprite 的活动边界：住在主屏 = ``_bounds``，否则是它那块屏的可用区。"""
        return self._screens.bounds_of(sprite)

    def _restore_position(self) -> None:
        """按"身体中心相对可用区比例"恢复位置（贴边钳制由 set_pos 的 body_box 钳制收口）。"""
        rx, ry = self._config.get("rx"), self._config.get("ry")
        if rx is None or ry is None:
            self.sprite.set_pos(self._default_corner_pos(
                self._bounds, self.sprite.rect()))
        else:
            saved_screen = self._screens.find(self._config.get("screen_name"))
            if saved_screen is not None:
                # 上次停在别的屏上且那块屏还在：先住回去，比例按它的可用区反解
                self._screens.rehome(self.sprite, saved_screen)
            self.sprite.set_pos(self._pos_from_ratios(float(rx), float(ry)))
        facing = str(self._config.get("facing", "") or "")
        if facing in ("left", "right"):
            self.sprite.facing = facing

    def save_position(self) -> None:
        """身体中心相对可用区比例持久化。"""
        geometry = self._sprite_geometry(self.sprite, self._bounds_of(self.sprite))
        if not geometry or all(self._config.get(key) == value for key, value in geometry.items()):
            return
        for key, value in geometry.items():
            self._config.set(key, value)
        self._config.save(refresh=False)        # 位置早就生效了，别处也不读

    # ---------------------------------------------------------------- 多 sprite 生灭
    def _spawn_config_dir(self):
        """子肥鱼身份/几何的落盘目录（= 主配置目录）；假配置对象无 dir → None。"""
        return getattr(self._config, "dir", None)

    def _active_slots(self) -> list[int]:
        """进程内活跃身份（spawn 顺序）= 当前活跃宠清单的内容。"""
        return [self._spawned_slots[sprite] for sprite in self._spawned
                if sprite in self._spawned_slots]

    def _persist_active_slots(self) -> None:
        """活跃宠清单落盘（spawn/退出/复活各调一次，原子替换）。"""
        config_dir = self._spawn_config_dir()
        if not config_dir:
            return
        overlay_spawn_state.save_active_slots(config_dir, self._active_slots())

    def spawn_pet(self) -> None:
        """生小肥鱼（app.py spawn_pet 进程内路径语义 + D6 无锁身份分配）。

        分配 slot 身份 → 建 per-pet 库 + 新 sprite（自主宠向右逐级错开，重叠
        规避由 body 钳制兜底）→ 进活跃清单并落盘。分配/建库失败只记录，
        不留半只 sprite 在清单里。
        """
        config_dir = self._spawn_config_dir()
        try:
            slot = overlay_spawn_state.allocate_slot(
                config_dir, active_slots=self._active_slots())
        except Exception:
            logging.exception("overlay: 生小肥鱼失败（无可用 slot 身份）")
            return
        try:
            self._spawn_slot(slot)
        except Exception:
            logging.exception("overlay: 生小肥鱼失败 (slot=%s)", slot)
            return
        self._persist_active_slots()
        self._refresh_tray_menu()  # 托盘逐只条目随生灭重建（4.2c）
        logging.info("overlay: 已生成子肥鱼 (slot=%s)", slot)

    def _spawn_slot(self, slot: int) -> None:
        """按 slot 身份建一只子肥鱼（spawn 与重启复活共用路径，不落清单）。

        身份几何（rx/ry/facing/scale）与**角色**从 ``config-slot-N.json`` 读；
        有记录 = 重启复活，按比例恢复上次位置、按它自己存的角色建库；无记录 =
        首次生成，自主宠向右错开（角色继承主配置）。spawn 后按该 slot 的配置
        下发设置，并建它自己的气泡/自言自语宿主（旧架构一窗一气泡一计时）。
        """
        config_dir = self._spawn_config_dir()
        if config_dir and not overlay_spawn_state.slot_config_exists(config_dir, slot):
            # 只在全新身份上落种（命名/剔除位置键复用 slot_manager 既有惯例，
            # 对齐 Config.__init__ 的"已有存档的 slot 一律不动"）；已有存档的
            # 身份（重启复活）一个键都不碰——否则每次重启都会用主设置刷新掉
            # 该子肥鱼自存的尺寸/位置/设置。
            slot_manager.seed_slot_config_from_main(config_dir, slot)
        state = (overlay_spawn_state.read_slot_geometry(config_dir, slot)
                 if config_dir else {})
        slot_data = (overlay_spawn_state.read_slot_config(config_dir, slot)
                     if config_dir else None) or {}
        lib = self._create_sprite_library(slot_data, slot)
        scale = float(state.get("scale") or slot_data.get("scale")
                      or self._config.get("scale")
                      or catalog.DEFAULT_SCALE)
        sprite = self._sprite_factory(lib, QPointF(0, 0), scale)
        sprite.home_screen = self._screen
        sprite.set_bounds(QRect(self._bounds))
        sprite.set_pos(self._spawn_sprite_pos(sprite, state))
        facing = state.get("facing")
        if facing in ("left", "right"):
            sprite.facing = facing
        self.overlay.add_sprite(sprite)
        # O3：新 sprite 的播放节拍按**当前有效可播性**初始化——PetSprite 默认
        # 未暂停，隐藏/挂起期生成的子宠若不在这里压住，行为链一起播就按帧率
        # 解码，而窗口根本没有像素要上屏。``visible`` 不动（它逻辑上仍是可见
        # 宠物），窗口真正显示时由整窗显示路径（含 ``start()``）补放行。
        if not self._clips_playable():
            self._set_sprite_clip_paused(sprite, True)
        self._spawned.append(sprite)
        self._spawned_libs[sprite] = lib
        self._spawned_slots[sprite] = slot
        self._apply_settings_to_new_sprite(sprite)
        # 这只子肥鱼自己的气泡与自己计时的自言自语（旧架构每窗各一套）
        self._ensure_sprite_bubble(sprite)
        host = self._ensure_self_talk_host(sprite)
        if host is not None:
            host.schedule()
        if config_dir:
            # 生成/复活即落一次几何：未及优雅退出（崩溃/断电）也能按清单复活
            geometry = self._sprite_geometry(sprite, self._bounds_of(sprite))
            if geometry:
                overlay_spawn_state.write_slot_geometry(config_dir, slot, geometry)
            # 刚写过该 slot 文件 → 签名缓存同步刷新：否则下一次目录事件会把这次
            # 自写当成"外部变更"，把**别的**子宠的运行态一起重下发（窄契约破了）。
            self._slot_signature_cache = self._slot_config_signatures()

    def _apply_settings_to_new_sprite(self, sprite) -> None:
        """新上场的一只按它自己那份配置下发；别的鱼没变，不去重读它们的文件。"""
        self._apply_sprite_settings_to(sprite)
        sprite.collision_enabled = self._sprite_collision_enabled(sprite)

    # ------------------------------------------------------------ 会话小鱼（临时 sprite）
    SESSION_PET_MAX = 6      # 缺省上限；实际取 agent_link.session_pets_max

    def _session_pet_limit(self) -> int:
        agent_cfg = self._config.get("agent_link") or {}
        try:
            limit = int(agent_cfg.get("session_pets_max", self.SESSION_PET_MAX))
        except (AttributeError, TypeError, ValueError):
            limit = self.SESSION_PET_MAX
        return max(0, min(SESSION_PETS_MAX_CAP, limit))

    def _agent_link_value(self, key: str, default):
        agent_cfg = self._config.get("agent_link") or {}
        return agent_cfg.get(key, default) if isinstance(agent_cfg, dict) else default

    def _flush_session_history(self) -> None:
        """退出步骤：「最近的对话」有没写的立刻落盘。"""
        self.session_history.flush()

    def _sync_session_settings(self) -> None:
        """``agent_link`` 里会话小鱼 / 最近的对话那几项在别处改了（配置全景、设置进程）：和以前在菜单上改一样当场生效。

        上限和冻结保留天数是读时取值，这里只补菜单那条路顺手做的事：关掉开关 → 在场的会话小鱼离场；保留天数 → 核对一次名册；
        桂冠 → 在场的小鱼换记号；「最近的对话」→ 用它的地方重取，保留天数 / 条数真变了才重扫一遍 transcript（扫一遍要读文件，不白跑）。"""
        controller = getattr(self, "session_pets", None)
        if controller is not None:
            if not self._session_pets_enabled():
                controller.clear()
            else:
                controller.reconcile()
                controller.refresh_badges()
        service = getattr(self, "session_history", None)
        if service is not None:
            service.refresh()
            limits = (self._agent_link_value("session_history_days", 7), self._agent_link_value("session_history_max", 30))
            if limits != getattr(self, "_session_history_limits_seen", limits):
                service.rescan(force=True)
            self._session_history_limits_seen = limits

    def _session_pets_enabled(self) -> bool:
        agent_cfg = self._config.get("agent_link") or {}
        return bool(agent_cfg.get("session_pets", True)) if isinstance(agent_cfg, dict) else True

    def is_session_pet(self, sprite) -> bool:
        return sprite in self._session_pets

    def spawn_session_pet(self, key=None):
        """生一只会话小鱼，返回 sprite；到上限返回 None。

        与 ``_spawn_slot`` 的区别只有身份：不分配 slot（身份永不回收，自动生成会
        把 128 个名额耗光）、不落种配置、不进活跃清单，重启不复活。角色跟主配置，
        大小是主肥鱼的一半；不自言自语。

        ``key`` = 它代表的会话 ``(agent, sessionId)``：这个会话的鱼以前待过哪，就回到哪。
        """
        if len(self._session_pets) >= self._session_pet_limit():
            return None
        lib = self._create_main_library()
        scale = catalog.half_scale(self._config_scale())
        sprite = self._sprite_factory(lib, QPointF(0, 0), scale)
        sprite.home_screen = self._screen
        sprite.set_bounds(QRect(self._bounds))
        place = self.session_places.get(key)
        self.session_places.claim(key)
        sprite.set_pos(self._spawn_sprite_pos(sprite, place))
        sprite.facing = place.get("facing", sprite.facing)
        self.overlay.add_sprite(sprite)
        if not self._clips_playable():
            self._set_sprite_clip_paused(sprite, True)
        self._spawned.append(sprite)
        self._spawned_libs[sprite] = lib
        self._session_pets.add(sprite)
        if key is not None:
            self._session_pet_keys[sprite] = key
        self._apply_settings_to_new_sprite(sprite)
        self._ensure_sprite_bubble(sprite)
        return sprite

    def remove_session_pet(self, sprite) -> None:
        if sprite not in self._session_pets:
            return
        self._remove_spawned_sprite(sprite)

    def set_session_pet_caption(self, sprite, text: str, *, tone: str = "", badge: str = "", host: str = "") -> None:
        if (sprite.caption == text and sprite.caption_tone == tone and sprite.caption_badge == badge
                and sprite.caption_host == host):
            return
        sprite.caption = text
        sprite.caption_tone = tone
        sprite.caption_badge = badge
        sprite.caption_host = host
        self.overlay.update(QRegion(sprite.rect()))

    def _slot_writer(self, slot: int):
        """该 slot 的设置写入器（键/值 → ``config-slot-N.json``，原子写）。

        用于"回退默认角色"这类需要把值写回**发起方那份配置**的路径：子肥鱼切角色
        失败回退时绝不能写到主配置（那是另一只宠的身份）。
        """
        config_dir = self._spawn_config_dir()

        def _write(key, value) -> bool:
            if not config_dir:
                return False
            return overlay_spawn_state.write_slot_setting(
                config_dir, int(slot), key, value)

        return _write

    def _create_sprite_library(self, slot_data: dict, slot: int):
        """按**这只子肥鱼自己那份**配置的角色建库（B7b）。

        缺 ``character`` 键或与主宠同角色 → 走既有的 per-pet 库工厂入口
        ``_create_main_library``（同一件事：按主配置的角色建一只新库，T3 的
        per-pet 语义不变）；只有该 slot 存了**不同的**角色时才单独建库，且回退
        默认角色时把值写回它自己的 slot 文件（绝不污染主配置）。
        """
        main_character = str(self._config.get(
            'character', catalog.DEFAULT_CHARACTER))
        character = str(slot_data.get("character") or main_character)
        if character == main_character:
            return self._create_main_library()
        return self._create_library_for(
            character, fallback_writer=self._slot_writer(slot))

    def _spawn_sprite_pos(self, sprite, state: dict) -> QPointF:
        """子肥鱼落位：有持久化比例按 rx/ry 恢复，否则自主宠向右逐级错开。"""
        rx, ry = state.get("rx"), state.get("ry")
        if rx is not None and ry is not None:
            saved_screen = self._screens.find(state.get("screen_name"))
            if saved_screen is not None:
                self._screens.rehome(sprite, saved_screen)  # 回上次那块屏
            return self._pos_from_ratios(float(rx), float(ry), sprite=sprite)
        if self._screens.is_foreign(self.sprite):
            # 主肥鱼在别的屏上：新鱼跟着生在它旁边（同一块屏）
            self._screens.rehome(sprite, self._screens.screen_of(self.sprite))
        main_body = self.sprite.body_rect()
        body, rect = sprite.body_rect(), sprite.rect()
        bounds = self._bounds_of(sprite)
        others = [s.body_rect() for s in (self.sprite, *self._spawned) if s is not sprite]
        taken = [(r.x(), r.y(), r.width(), r.height()) for r in others]
        held = self._held_places(sprite, body, bounds)

        def _find(occupied):
            return overlay_spawn_state.free_spawn_spot(
                (body.width(), body.height()),
                (main_body.x(), main_body.y(), main_body.width(), main_body.height()),
                occupied,
                (bounds.left(), bounds.top(), bounds.right() + 1, bounds.bottom() + 1))

        spot = _find(taken + held)
        if spot is None and held:
            spot = _find(taken)                  # 站不下了：留着的位置也可以站
        if spot is None:
            # 可用区全满（鱼太多 / 屏幕太小）：退回旧的逐级错开，至少不完全重合
            index = len(self._spawned) + 1
            return QPointF(main_body.x() + main_body.width() + 24 * index, main_body.y())
        # 落点是身体框左上角；sprite.pos 是画布左上角，差一个身体框在画布内的偏移
        return QPointF(spot[0] - (body.x() - rect.x()), spot[1] - (body.y() - rect.y()))

    def _held_places(self, sprite, body: QRect, bounds: QRect) -> list[tuple[int, int, int, int]]:
        """``sprite`` 这块屏上，替还没出场的会话小鱼留着的位置（身体框；会话小鱼一样大，按 ``body`` 的大小算）。"""
        screen, rects = self._screens.screen_of(sprite), []
        for place in self.session_places.expected():
            if (self._screens.find(place.get("screen_name")) or self._screen) is not screen:
                continue
            rects.append((round(bounds.left() + place["rx"] * bounds.width() - body.width() / 2),
                          round(bounds.top() + place["ry"] * bounds.height() - body.height() / 2),
                          body.width(), body.height()))
        return rects

    def _restore_spawned_pets(self) -> None:
        """D5：启动恢复依据 = 活跃宠清单（**不是** slot 配置存在）。

        清单缺失 = 首次运行语义；损坏/缺首字段由 overlay_spawn_state 防御性
        回退成空清单（只有主宠）。单条复活失败（素材缺失/身份配置被删）只
        记录并摘除该条，不拖垮启动，也不让坏条目永久留在清单里。
        """
        config_dir = self._spawn_config_dir()
        if not config_dir:
            return
        slots = overlay_spawn_state.load_active_slots(config_dir)
        if not slots:
            return
        restored: list[int] = []
        for slot in slots:
            if not overlay_spawn_state.slot_config_exists(config_dir, slot):
                logging.warning("overlay: 活跃宠 slot-%s 身份配置缺失，跳过复活", slot)
                continue
            try:
                self._spawn_slot(slot)
            except Exception:
                logging.exception("overlay: 复活子肥鱼失败 (slot=%s)", slot)
                continue
            restored.append(slot)
        if restored != slots:
            self._persist_active_slots()  # 摘掉复活失败的条目
        logging.info("overlay: 按活跃清单复活 %d 只子肥鱼", len(restored))

    def _remove_spawned_sprite(self, sprite) -> None:
        """退出一只子肥鱼：几何先落盘（配置保留）→ remove_sprite（clip 释放
        V-8 + 行为注销 V-9 挂点）→ 库 shutdown 收尾。

        B7b：随该 sprite 一起收掉它自己的气泡窗、自言自语定时器与缓存视图
        （旧架构进程退出即整套资源释放；留着就是孤儿顶层气泡 + 空转定时器）。
        """
        config_dir = self._spawn_config_dir()
        self._note_session_place(sprite)         # 换成冻结鱼、被收起再召回：都回到这里
        self._session_pet_keys.pop(sprite, None)
        self._session_pets.discard(sprite)
        slot = self._spawned_slots.pop(sprite, None)
        geometry = self._sprite_geometry(sprite, self._bounds_of(sprite))
        self._screens.schedule_prune()  # 它可能是那块副屏上的最后一只
        if config_dir and slot and geometry:
            overlay_spawn_state.write_slot_geometry(config_dir, slot, geometry)
        lib = self._spawned_libs.pop(sprite, None)
        if sprite in self._spawned:
            self._spawned.remove(sprite)
        self.overlay.remove_sprite(sprite)
        self._close_self_talk_host(sprite)
        self._close_sprite_bubble(sprite)
        self._sprite_cfg_cache.pop(sprite, None)
        shutdown = getattr(lib, "shutdown", None)
        if callable(shutdown):
            try:
                shutdown()
            except Exception:
                logging.exception("overlay: 子肥鱼素材库收尾失败")

    # ---------------------------------------------------------------- 护驾
    def rally_pets(self) -> int:
        """护驾：所有小肥鱼（手动生的 + 会话小鱼）围到主肥鱼身边。返回出发的只数。

        落点互不重叠、也不压主肥鱼和灵动岛（``sprite_rally.escort_spots``）；途中
        播拖拽悬空动画、不参与碰撞（``SpriteRallyWorld``）。住在别的屏上的先搬到
        主肥鱼那块屏（边界 / DPR 跟着换）。被用户拖着的那只不抢。
        """
        from . import sprite_rally

        main = self.sprite
        fish = [s for s in self._spawned if not getattr(s, "dragging", False)]
        if not fish:
            return 0
        screen = self._screens.screen_of(main)
        for sprite in fish:
            if self._screens.screen_of(sprite) is not screen:
                self._screens.rehome(sprite, screen)
        self._screens.schedule_prune()          # 别的屏可能因此空了
        main_body, bounds = main.body_rect(), self._bounds_of(main)
        centre = main_body.center()
        # 近的先挑：近处的落点给近处的鱼，飞行路线少交叉
        fish.sort(key=lambda s: (s.body_rect().center() - centre).manhattanLength())
        bodies = [s.body_rect() for s in fish]
        spots = sprite_rally.escort_spots(
            [(b.width(), b.height()) for b in bodies],
            (main_body.x(), main_body.y(), main_body.width(), main_body.height()),
            (bounds.left(), bounds.top(), bounds.right() + 1, bounds.bottom() + 1),
            obstacles=self.collision.static_member_rects())
        moves = []
        for sprite, body, spot in zip(fish, bodies, spots):
            if spot is None:
                continue                         # 屏幕站满了：这只留在原地
            # 落点是身体框左上角；sprite.pos 是画布左上角，差一个身体框在画布内的偏移
            rect = sprite.rect()
            target = QPointF(spot[0] - (body.x() - rect.x()), spot[1] - (body.y() - rect.y()))
            moves.append((sprite, target - QPointF(main.pos)))
        self._rally.start(main, moves)
        for sprite, _offset in moves:
            self.behavior.on_drag_started(sprite)    # 立刻切拖拽悬空动画，不等下一 tick
        if moves:
            self.driver.note_kinetic()           # 肥鱼静止时 tick 已降档：飞行要满速
        return len(moves)

    # ---------------------------------------------------------------- 列队
    def lineup_pets(self) -> int:
        """列队：所有小肥鱼到主屏（合成窗那块屏）底边从左到右站成一排。先按状态——等你批准 /
        等你回复 → 工作中 → 休息中 → 冻结 → 手动生的——同一状态里最近更新的在前；一排站满往上再排。
        不压主肥鱼和灵动岛（``sprite_rally.lineup_spots``）；飞行段复用护驾那套（固定锚）。
        住在别的屏上的先搬过来。被用户拖着的那只不抢。返回出发的只数。"""
        from . import sprite_rally

        fish = [s for s in self._spawned if not getattr(s, "dragging", False)]
        if not fish:
            return 0
        screen = self._screen
        for sprite in fish:
            if self._screens.screen_of(sprite) is not screen:
                self._screens.rehome(sprite, screen)
        self._screens.schedule_prune()
        controller = getattr(self, "session_pets", None)
        ranks = {}
        for index, sprite in enumerate(fish):
            rank = controller.lineup_rank(sprite) if controller is not None else None
            # 手动生的排最后、保持现有先后（时间项取负的序号：序号小的「更新」）
            ranks[id(sprite)] = rank if rank is not None else (99, -float(index))
        fish.sort(key=lambda s: (ranks[id(s)][0], -ranks[id(s)][1]))
        bounds, main_body = QRect(self._bounds), self.sprite.body_rect()
        bodies = [s.body_rect() for s in fish]
        # 占位框 = 身体框 ∪ 头顶标签胶囊（相对身体框左上角）：间距按它算，每只鱼头顶的信息都站得下
        halos = []
        for sprite, body in zip(fish, bodies):
            box = body.united(sprite.caption_rect()) if sprite.caption else body
            halos.append((box.x() - body.x(), box.y() - body.y(), box.width(), box.height()))
        spots = sprite_rally.lineup_spots(
            [(b.width(), b.height()) for b in bodies],
            (bounds.left(), bounds.top(), bounds.right() + 1, bounds.bottom() + 1),
            obstacles=[(main_body.x(), main_body.y(), main_body.width(), main_body.height()),
                       *self.collision.static_member_rects()],
            halos=halos)
        moves = []
        for sprite, body, spot in zip(fish, bodies, spots):
            if spot is None:
                continue                         # 屏幕站满了：这只留在原地
            rect = sprite.rect()
            moves.append((sprite, QPointF(spot[0] - (body.x() - rect.x()), spot[1] - (body.y() - rect.y()))))
        self._rally.start(sprite_rally.FixedAnchor(), moves)
        for sprite, _target in moves:
            self.behavior.on_drag_started(sprite)
        if moves:
            self.driver.note_kinetic()
        logging.info("列队：%d 只出发（共 %d 只，%d 只站不下留在原地）", len(moves), len(fish), len(fish) - len(moves))
        return len(moves)

    def _on_rally_arrived(self, sprite) -> None:
        """护驾落地：收掉悬空动画；会话小鱼接着播它那一组（忙 / 休息）。"""
        self.behavior.on_drag_released(sprite)
        held = self.behavior.held(sprite)
        if held:
            self.behavior.hold(sprite, held)

    def clear_spawned_pets(self) -> None:
        """退出全部子肥鱼（app.py clear_spawned_pets 语义）：逐只出活跃清单
        （slot 配置保留），最后清单落盘为空——重启不再复活（D5），本次运行里可以 ``recall_pets``。"""
        self._recall_slots = overlay_spawn_state.normalize_slots([*self._recall_slots, *self._active_slots()])
        controller = getattr(self, "session_pets", None)
        if controller is not None:
            controller.send_away()               # 先告诉它：否则空出来的位置马上被旧对话的冻结鱼占满
        for sprite in list(self._spawned):
            self._remove_spawned_sprite(sprite)
        self._spawned = []
        self._persist_active_slots()
        self._refresh_tray_menu()

    @property
    def can_recall_pets(self) -> bool:
        """有没有被「收起子肥鱼」退掉、还没叫回来的（菜单据此决定出不出「召回子肥鱼」）。"""
        return bool(self._recall_slots) or bool(getattr(getattr(self, "session_pets", None), "away", False))

    def recall_pets(self) -> None:
        """「召回子肥鱼」：手动生的按原身份回到原来的位置，会话小鱼按现在开着 / 最近的对话补回来。"""
        slots, self._recall_slots = self._recall_slots, []
        config_dir = self._spawn_config_dir()
        for slot in slots:
            if slot in self._active_slots() or not (
                    config_dir and overlay_spawn_state.slot_config_exists(config_dir, slot)):
                continue
            try:
                self._spawn_slot(slot)
            except Exception:
                logging.exception("overlay: 召回子肥鱼失败 (slot=%s)", slot)
        self._persist_active_slots()
        controller = getattr(self, "session_pets", None)
        if controller is not None:
            controller.recall()
        self._refresh_tray_menu()
        logging.info("overlay: 召回子肥鱼，在场 %d 只", len(self._spawned))

    def _save_positions_after_drag(self) -> None:
        """拖完一会儿就记一次：只在退出时记的话，蓝屏或断电会丢掉这次启动以来的所有挪动。"""
        self.save_position()
        self.save_spawned_positions()
        self._slot_signature_cache = self._slot_config_signatures()     # 自己写的，不算外部变更

    def _autosave_positions(self) -> None:
        """每半分钟记一次所有肥鱼的位置（没挪过的不写盘）：走开的、被撞开的、列队飞过去的都不经过拖拽，
        而进程常被直接结束，等不到退出时那一次。"""
        if self._settled(self.sprite):
            self.save_position()
        self._refresh_slot_settings_if_changed()        # 先应用别处刚改的设置：下面刷新签名会把它当成自己写的
        self.save_spawned_positions(settled_only=True)
        self._slot_signature_cache = self._slot_config_signatures()

    @staticmethod
    def _settled(sprite) -> bool:
        """站在某处，而不是正被拖着、甩出去或在列队的路上。"""
        return getattr(sprite, "interaction_state", INTERACTION_NORMAL) == INTERACTION_NORMAL

    def _note_session_place(self, sprite) -> None:
        key = self._session_pet_keys.get(sprite)
        if key is not None and self._settled(sprite):
            self.session_places.note(key, self._sprite_geometry(sprite, self._bounds_of(sprite)))

    def save_spawned_positions(self, *, settled_only: bool = False) -> None:
        """逐只持久化位置（重启后的位置来源）：手动生的按各自 slot 身份，会话小鱼按会话。"""
        for sprite in self._session_pet_keys:
            self._note_session_place(sprite)
        self.session_places.save(self._session_pet_keys.values())
        config_dir = self._spawn_config_dir()
        if not config_dir:
            return
        for sprite in list(self._spawned):
            if settled_only and not self._settled(sprite):
                continue
            slot = self._spawned_slots.get(sprite)
            geometry = self._sprite_geometry(sprite, self._bounds_of(sprite))
            if slot and geometry:
                overlay_spawn_state.write_slot_geometry(config_dir, slot, geometry)

    # ---------------------------------------------------------------- 主实例提升
    def exit_pet(self, sprite=None) -> bool:
        """退出单只（菜单「退出这只」的 overlay 落点）。

        主宠退出 → 提升一只子宠为主（app.py P1-3 等价语义）；子宠退出 →
        仅出活跃清单（配置保留）。返回是否真的退掉了目标。
        """
        target = self.sprite if sprite is None else sprite
        if target is self.sprite:
            return self._exit_main_pet()
        if target in self._spawned:
            self._remove_spawned_sprite(target)
            self._persist_active_slots()
            self._refresh_tray_menu()
            return True
        return False

    def _exit_main_pet(self) -> bool:
        """主宠退出：无子宠 → 全部退出语义；
        有子宠 → 活跃清单列表头提升为主（接管主身份/持久化身份）。"""
        self.save_position()
        # 会话小鱼没有持久身份，不接管主身份：只在手动生的小肥鱼里挑提升者
        heirs = [s for s in self._spawned if s not in self._session_pets]
        if not heirs:
            self._persist_active_slots()
            self._refresh_tray_menu()
            quit_fn = getattr(self.app, "quit", None)
            if callable(quit_fn):
                quit_fn()  # 最后一窗关闭 → 走全部退出语义
            return True
        promoted = heirs[0]
        promoted_lib = self._spawned_libs.pop(promoted, None)
        promoted_slot = self._spawned_slots.pop(promoted, None)
        old_main, old_lib = self.sprite, self.lib
        config_dir = self._spawn_config_dir()
        geometry = self._sprite_geometry(promoted, self._bounds_of(promoted))
        if config_dir and promoted_slot and geometry:
            overlay_spawn_state.write_slot_geometry(
                config_dir, promoted_slot, geometry)
        # 接管主身份：提升者的几何写进主配置（主配置 = 重启蒙主宠的持久身份）；
        # 宠物间总碰撞开关一并跟**提升者自己的** slot 配置走（不是旧主的 bool）——
        # 旧架构里该键就是每只宠各自 config 的键，提升者接管主身份时随之接管。
        # B7b：per-slot 设置同样随之接管（提升者成为主宠后按主配置取源，不把
        # 它自己的速度/音效/气泡族/角色在这一刻丢掉——旧架构它本来就读自己那份）。
        identity_taken = False
        if geometry:
            for key, value in geometry.items():
                self._config.set(key, value)
            identity_taken = True
        if config_dir and promoted_slot:
            slot_data = overlay_spawn_state.read_slot_config(
                config_dir, int(promoted_slot)) or {}
            for key in PER_SLOT_SETTING_KEYS:
                if key == "scale":
                    continue  # 几何已按 sprite 实测值写（含钳制），不重复写
                value = slot_data.get(key)
                if value is not None:
                    self._config.set(key, value)
                    identity_taken = True
        if config_dir and promoted_slot:
            main_value = bool(self._config.get("collision_enabled", True))
            self._config.set(
                "collision_enabled",
                overlay_spawn_state.read_slot_collision_enabled(
                    config_dir, int(promoted_slot),
                    default=True, fallback=main_value))
            identity_taken = True
        if identity_taken:
            save = getattr(self._config, "save", None)
            if callable(save):
                save()
        self._spawned.remove(promoted)
        self.sprite = promoted
        self.lib = promoted_lib
        self.overlay.remove_sprite(old_main)
        self._persist_active_slots()
        self._refresh_tray_menu()
        self._invalidate_sprite_configs()  # 身份换位：子视角快照全部作废
        self._rebind_main_sprite()
        self._sync_sprite_settings()  # 新主 + 其余子宠的资格位按最新身份重算
        # 提升者的自言自语计时改由壳自身的机接管（它已不是子宠）
        self._close_self_talk_host(promoted)
        self._load_self_talk_settings()
        self._schedule_self_talk()
        shutdown = getattr(old_lib, "shutdown", None)
        if callable(shutdown):
            try:
                shutdown()
            except Exception:
                logging.exception("overlay: 旧主肥鱼素材库收尾失败")
        logging.info("overlay: 主肥鱼退出，已提升子肥鱼 (slot=%s) 为主",
                     promoted_slot)
        return True

    def _rebind_main_sprite(self) -> None:
        """主 sprite 更换后重挂"只认主 sprite"的接线（位置监听/投喂/气泡/标记）。

        B7b：提升者本来就有自己的气泡跟随器（作为子宠时建的），把它**接管**成主
        气泡而不是另建一只——否则提升瞬间会多出一只孤儿顶层气泡，且用户正看的
        那条气泡（提醒/自言自语）会凭空消失。壳自身那只旧主跟随器照旧关掉。
        """
        self.overlay.add_position_listener(self.sprite, self._on_main_sprite_moved)
        self._bind_feeding()
        promoted_follower = self._bubble_followers.pop(self.sprite, None)
        if promoted_follower is None:
            self._bind_bubble()
        else:
            old_follower = getattr(self, "_bubble_follower", None)
            if old_follower is not None:
                old_follower.close()
            # 身份换位：风格/字号按"新主"（= 提升者接管的配置）重设
            bubble = getattr(promoted_follower, "bubble", None)
            if bubble is not None:
                set_style = getattr(bubble, "set_style", None)
                if callable(set_style):
                    set_style(str(self._config.get(
                        "self_talk_bubble_style", DEFAULT_SELF_TALK_BUBBLE_STYLE)
                        or DEFAULT_SELF_TALK_BUBBLE_STYLE))
            self._bubble_follower = promoted_follower
            self._bind_main_bubble_signals()
        # 点击气泡族：主身份提升后回调仍指本壳（overlay 未变，重挂=幂等对齐）
        self.overlay._on_sprite_click = self._on_sprite_click
        self._sync_runtime_marker()

    # ---------------------------------------------------------------- 逐 sprite 设置路由
    def sprite_instance_id(self, sprite) -> str:
        """sprite 的 config 身份：主 sprite = 主身份，子 sprite = 各自 slot 身份。

        D13：独立设置进程按 ``--instance`` 打开对应 ``config-slot-N.json``；主身份与进程级 DSH_PET_INSTANCE 同值
        → 命令逐字不变。陌生 sprite（不在登记表）回退主身份，绝不瞎猜 slot。
        """
        main_id = str(getattr(self._config, "instance_id", "") or "")
        if sprite is None or sprite is self.sprite:
            return main_id
        slot = self._spawned_slots.get(sprite)
        if slot is None:
            return main_id
        return slot_manager.slot_to_instance_id(int(slot))

    def switch_character(self, character_id: str, sprite=None) -> None:
        """切换角色（4.1c）：换 per-pet 库 + 行为状态重置 + 配置持久化。

        per-pet 库是 T3 定论：新建库给目标 sprite，旧库 shutdown 收尾 clip；
        行为状态机 forget 后下个 tick 自动接管 bind（防旧 clip 跨库残留）。

        ``sprite`` = 被点的那一只（B7b）：旧架构一窗一宠，菜单的「切换角色」只换
        本窗、只写本窗的 cfg。主宠照旧（换 ``self.lib`` + 写主配置）；子宠换**它
        自己的**库、写**它自己的** ``config-slot-N.json['character']``——此前一律
        打在主宠身上（审计 F1），子宠各自存的角色也无人读。
        """
        target = self.sprite if sprite is None else sprite
        if target is None:
            return
        if target is not self.sprite:
            self._switch_child_character(target, character_id)
            return
        current = str(self._config.get("character", catalog.DEFAULT_CHARACTER))
        if not character_id or character_id == current:
            return
        egg = getattr(self, "_throw_egg", None)
        if egg is not None:
            egg.cancel_all("character_switch")  # 换角色即换素材，飞行会话兜底回正
        try:
            new_lib = self._instance._create_library(character_id)
        except Exception:
            logging.exception("overlay: 切换角色建库失败 %s", character_id)
            return
        self._config.set("character", character_id)
        save = getattr(self._config, "save", None)
        if callable(save):
            save()
        old_lib = self.lib
        self.lib = new_lib
        # 先放开旧库的 clip 再换库：旧库马上要 shutdown 并被回收，sprite 不能还攥着它的
        # clip（见 PetSprite._stop_clip 的说明）
        self.sprite.detach_clip()
        self.sprite.library = new_lib
        self.behavior.forget(self.sprite)
        # 换库 = 换 body_box：锚点取材于 ``catalog.character_body_box``（体框变了
        # 但 rect 可能没变，位置扇出只在 old != new 时通知），必须显式刷新一次，
        # 否则同一位置下气泡挂在旧角色的锚点上直到下一次真实位移。
        follower = getattr(self, "_bubble_follower", None)
        refresh_anchor = getattr(follower, "refresh_anchor", None)
        if callable(refresh_anchor):
            try:
                refresh_anchor()
            except Exception:
                logging.debug("overlay: 换角色后气泡锚点刷新失败", exc_info=True)
        shutdown = getattr(old_lib, "shutdown", None)
        if callable(shutdown):
            try:
                shutdown()
            except Exception:
                logging.exception("overlay: 旧素材库收尾失败")

    def _switch_child_character(self, sprite, character_id: str) -> None:
        """子宠换角色：换它自己的库 + 写它自己的 slot 配置（主宠一字不动）。"""
        slot = self._spawned_slots.get(sprite)
        current = str(self._sprite_config(sprite).get(
            "character", catalog.DEFAULT_CHARACTER))
        if not character_id or character_id == current:
            return
        egg = getattr(self, "_throw_egg", None)
        if egg is not None:
            egg.cancel_all("character_switch")
        config_dir = self._spawn_config_dir()
        writer = self._slot_writer(int(slot)) if slot is not None else None
        try:
            new_lib = self._create_library_for(
                character_id, fallback_writer=writer)
        except Exception:
            logging.exception("overlay: 子宠切换角色建库失败 %s", character_id)
            return
        if slot is not None and config_dir:
            # 用户主动给这只选了角色：写进口它的 slot 配置（原子写单键）。
            # 素材缺失时上面的 fallback_writer 已把回退后的默认角色写进去。
            overlay_spawn_state.write_slot_setting(
                config_dir, int(slot), "character", str(character_id))
        old_lib = self._spawned_libs.get(sprite)
        self._spawned_libs[sprite] = new_lib
        sprite.detach_clip()          # 同主宠：旧库收尾之前先放开它的 clip
        sprite.library = new_lib
        self.behavior.forget(sprite)
        self._invalidate_sprite_configs()
        self._slot_signature_cache = self._slot_config_signatures()
        self._refresh_sprite_bubble_style(sprite)  # 换库换 body_box → 重锚一次
        shutdown = getattr(old_lib, "shutdown", None)
        if callable(shutdown):
            try:
                shutdown()
            except Exception:
                logging.exception("overlay: 子宠旧素材库收尾失败")
