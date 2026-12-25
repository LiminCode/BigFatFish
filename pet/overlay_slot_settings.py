# -*- coding: utf-8 -*-
"""产品壳的设置：每只肥鱼各自的那一份怎么取、怎么写、改了怎么生效，以及设置进程写来的指令。"""

from __future__ import annotations

import logging

from . import catalog, overlay_settings_command, overlay_spawn_state
from .physics import throw_speed_cap

# ---------------------------------------------------------------- per-slot 取源
#
# 旧架构：每只肥鱼是**独立进程**，各读自己的 ``config-slot-N.json``，
# 所有 sprite 级设置天然各存各的。单进程壳只有一份 ``self._config``，本组常量
# 与视图类把那条身份→配置的对应关系复原：
#
# - 主 sprite → 本进程主配置；
# - 子 sprite → 它自己的 slot 文件，**缺文件/缺键回退主配置**（旧启动语义是
#   "缺文件按主配置落种"）；
# - 窗口级键不在此列（``on_top`` / ``mouse_through`` / ``pet_opacity`` /
#   ``lock_position`` / ``shift_drag`` / ``cursor_hidden_passthrough`` /
#   ``auto_hide_fullscreen`` / ``no_move`` / ``animation_gap_seconds`` /
#   ``stream_capture_mode``）：一次只有一个合成窗，这些键物理上无法 per-pet
#   ，继续按主配置**全局**生效。
PER_SLOT_SETTING_KEYS = frozenset({
    # 几何 / 运动
    "scale", "playback_speed", "drag_physics", "throw_strength",
    "ffmpeg_recycle_minutes",
    # 音效（点击与碰撞各一对门/音量；音源包 click_sound_pack 两者共用）
    "click_sound_enabled", "click_sound_volume", "click_sound_pack",
    "collision_sound_enabled", "collision_sound_volume",
    # 气泡 / 自言自语族
    "self_talk_enabled", "self_talk_texts", "self_talk_duration_seconds",
    "self_talk_image_dir", "self_talk_image_scale", "self_talk_image_chance",
    "self_talk_image_max_edge",
    "self_talk_min_interval", "self_talk_max_interval",
    "self_talk_speak_enabled", "self_talk_bubble_style", "bubble_text_scale",
    "click_show_self_talk",
    # 角色（per-pet 素材库）
    "character",
})


def _clamped_float(raw, default: float, low: float, high: float) -> float:
    """读一个带上下限的浮点值；缺值/坏值回退 ``default``（再夹取）。

    slot 文件可能被手工改坏（旧 Config 会清洗，这里只读不清洗），故每个 per-slot
    数值键都要走这一层——异常/NaN 不能掀掉配置同步链。
    """
    try:
        value = float(raw)
    except (TypeError, ValueError):
        value = float(default)
    if value != value:  # NaN
        value = float(default)
    return max(low, min(high, value))


class _SpriteConfig:
    """一只 sprite 的配置视图（旧"每宠各读自己 config"的单进程等价物）。

    ``get`` 对 :data:`PER_SLOT_SETTING_KEYS` 里的键逐 sprite 取源
    （子 sprite 缺键回退主配置）；其余键（窗口级/进程级/角色包级）原样转发主
    配置——旧架构里每窗读到的也是同一份文件里的同一批值。其余属性面
    （``character_alias`` / ``character_display_name`` / ``click_talk_texts_for``
    / ``dir`` / ``instance_id`` / ``save`` …）经 ``__getattr__`` 转发主配置。
    """

    def __init__(self, shell, sprite) -> None:
        self._shell = shell
        self._sprite = sprite
        # 构造期读一次（配置同步边界才重建视图，见 _invalidate_sprite_configs）：
        # 主配置可能有几十 KB，逐键现读文件会把点击/碰撞事件链拖进磁盘税。
        self._slot_data = shell._read_slot_data(sprite)

    def get(self, key, default=None):
        data = self._slot_data
        if data and key in PER_SLOT_SETTING_KEYS:
            value = data.get(key)
            if value is not None:
                return value
        if key == "collision_enabled":
            # 宠物间总碰撞资格位有专属读点（缺键按缺省 true，与"缺键回退主配置"
            # 的其余键不同口径），单一来源避免两套真值。
            return self._shell._sprite_collision_enabled(self._sprite)
        return self._shell._config.get(key, default)

    def __getattr__(self, name):
        return getattr(self._shell._config, name)


class SlotSettingsMixin:
    """``OverlayShell`` 的设置部分。"""

    # ---------------------------------------------------------------- per-slot 取源
    #
    # 旧架构每只肥鱼是独立进程，各读自己的 config-slot-N.json；单进程壳把这条
    # 身份→配置的对应关系收敛成下面几个点：读（``_sprite_config``）、写
    # （``persist_sprite_setting``）、同步（``_apply_sprite_settings_to``）、以及
    # 子 sprite 各自的气泡/自言自语宿主。
    def _read_slot_data(self, sprite) -> dict | None:
        """该 sprite 的 slot 配置原始 dict（``None`` = 无 slot 身份/缺文件 → 继承主配置）。"""
        slot = self._spawned_slots.get(sprite)
        config_dir = self._spawn_config_dir()
        if slot is None or not config_dir:
            return None
        return overlay_spawn_state.read_slot_config(config_dir, int(slot))

    def _sprite_config(self, sprite):
        """一只 sprite 的配置来源（主 sprite = 主配置对象本身，子 = slot 视图）。

        子 sprite 的视图带 per-slot 快照，只在配置同步边界重建
        （``_invalidate_sprite_configs``）——点击/碰撞事件链上逐次读文件是磁盘税。
        """
        if sprite is None or sprite is getattr(self, "sprite", None):
            return self._config
        view = self._sprite_cfg_cache.get(sprite)
        if view is None:
            view = _SpriteConfig(self, sprite)
            self._sprite_cfg_cache[sprite] = view
        return view

    def _invalidate_sprite_configs(self) -> None:
        """配置同步边界：丢弃 per-slot 快照（下一次取源重新读文件）。"""
        self._sprite_cfg_cache = {}

    def persist_sprite_setting(self, sprite, key: str, value) -> bool:
        """一只 sprite 的逐只设置落盘（旧"写本窗自己那份 config"的等价物）。

        主 sprite → 本进程主配置（``Config.set`` + ``save``，口径不变）；子 sprite
        → 它自己的 ``config-slot-N.json``（原子写单键，**绝不碰主配置**——那是另
        一只宠的身份，写脏就是审计 C1/C2 的"改子宠却改了主宠"）。
        """
        target = self.sprite if sprite is None else sprite
        name = str(key or "")
        if not name or target is None:
            return False
        if target is self.sprite:
            self._config.set(name, value)
            save = getattr(self._config, "save", None)
            if callable(save):
                save()
            return True
        slot = self._spawned_slots.get(target)
        config_dir = self._spawn_config_dir()
        if slot is None or not config_dir:
            return False
        ok = overlay_spawn_state.write_slot_setting(
            config_dir, int(slot), name, value, user_customized=True)
        if ok:
            # 立刻以文件为准：丢快照 + 同步签名（本次写入不该被随后的目录事件
            # 当成"外部变更"再刷一遍）。
            self._invalidate_sprite_configs()
            self._slot_signature_cache = self._slot_config_signatures()
        return ok

    def _sync_sprite_settings(self) -> None:
        """config → sprite/behavior 同步点：启动、``refresh_settings`` 与
        spawn 后各走一次。

        缺了它（DS 全量审查 M6）：``drag_physics``/``throw_strength``/
        ``no_move``/``playback_speed`` 只在右键菜单里能改——启动不读 config
        （上次保存的重启即丢）、设置页改了没反应；且 sprite 侧默认值
        （``drag_physics=True``、``throw_speed_cap=MAX_THROW_SPEED=6000``）与
        config 默认（``False``、standard=4800）**相反**，开箱行为就不一致。

        B7b：逐 sprite **各取自己那份配置**（主 = 主配置，子 = 各自的
        ``config-slot-N.json``，缺键回退主配置）——旧架构每窗读自己的 cfg，
        本方法此前一律推主设置（审计 C1 的核心缺口）。
        """
        cfg = self._config
        # 碰撞物理 4 键（设置页「碰撞参数（高级）」）：旧架构每只宠各读自己
        # 的 cfg 组策略并在逐次求解时使用（collision_client.py:140-145 /
        # :558-563）；世界侧 solve_multi_body_collision 每次 tick 现读这组
        # 属性（sprite_collision.py:291-293 / :429 / :455），故运行期赋值即生效。
        # 世界只有一份（一次只有一个合成窗），故这 4 键按主配置**全局**生效。
        self._sync_collision_physics(cfg)
        self._invalidate_sprite_configs()  # 配置同步边界：per-slot 快照重读
        for sprite in list(getattr(self.overlay, "sprites", []) or []):
            self._apply_sprite_settings_to(sprite)
        self._sync_sprite_collision_flags()  # G4：逐 sprite 资格位（见该方法）
        behavior = getattr(self, "behavior", None)
        if behavior is not None:
            behavior.no_move = bool(cfg.get("no_move", False))
            # M5d：动画间隔（动作/移动播完后的强制氛围步）同步到控制器；
            # 改 0 由 setter 立即取消在跑的 gap
            try:
                gap = max(0.0, min(
                    3600.0, float(cfg.get("animation_gap_seconds", 0.0) or 0.0)))
            except (TypeError, ValueError):
                gap = 0.0
            behavior.animation_gap_seconds = gap
        # 刚刚按 slot 配置重算过资格位 → 同步刷新 stat 签名缓存，下一次目录事件
        # 才能准确判断"slot 配置到底有没有变"（只 stat，不读内容）。
        self._slot_signature_cache = self._slot_config_signatures()

    def _apply_sprite_settings_to(self, sprite, cfg=None) -> None:
        """把**一只 sprite 自己那份**设置下发到它的运行态。

        ``_sync_sprite_settings`` 的全量循环与"某个 slot 文件变了"的窄路径共用
        这一处：per-slot 键（见 :data:`PER_SLOT_SETTING_KEYS`）逐 sprite 取源，
        缺键回退主配置。窗口级键（no_move / animation_gap / on_top / 透明…）不在
        此列——它们只有一份窗，仍由壳全局下发。
        """
        if sprite is None:
            return
        cfg = self._sprite_config(sprite) if cfg is None else cfg
        sprite.throw_speed_cap = throw_speed_cap(cfg.get("throw_strength"))
        sprite.drag_physics = bool(cfg.get("drag_physics", False))
        # 肥鱼大小（scale）：改完即改气泡画布/锚点。
        scale = self._config_scale(cfg)
        if sprite in self._session_pets:      # 会话小鱼：主肥鱼的一半大
            scale = catalog.half_scale(scale)
        if abs(float(getattr(sprite, "scale", scale)) - scale) > 1e-9:
            try:
                sprite.scale = scale
            except (TypeError, ValueError):
                logging.debug("overlay: scale 应用失败", exc_info=True)
            else:
                self.on_sprite_scale_changed(sprite)
        # ffmpeg 圈边界回收阈值（config 缺省 10；0=关闭）：与 playback_speed 同点
        # 同步。归一/夹取在 webm_clip.set_recycle_minutes，这里只透传配置值。
        recycle_minutes = cfg.get("ffmpeg_recycle_minutes", 10)
        sprite.ffmpeg_recycle_minutes = recycle_minutes
        clip = getattr(sprite, "_clip", None)
        push = getattr(clip, "set_recycle_minutes", None)
        if callable(push):
            push(recycle_minutes)
        try:
            playback = max(0.25, min(3.0, float(cfg.get("playback_speed", 1.0) or 1.0)))
        except (TypeError, ValueError):
            playback = 1.0
        # 已绑定的 clip 热改即生效：只推参数，不重绑/不重启播放（旧 refresh
        # 的 `:3984-3985` 同款），缺该方法的 clip 跳过。
        if float(getattr(sprite, "playback_speed", 1.0)) != playback:
            sprite.playback_speed = playback
            setter = getattr(clip, "set_playback_speed", None)
            if callable(setter):
                setter(playback)

    def _config_scale(self, cfg=None) -> float:
        """config ``scale``（肥鱼大小）→ sprite 缩放；缺键/坏值走默认。

        夹取范围同配置落库口径（config.py 对 ``spawn_scale`` 的 0.1~4.0），
        避免手工写坏的配置文件把 sprite 尺寸设成 0 或天文数字（sprite.scale
        setter 只拒非正数）。
        """
        cfg = self._config if cfg is None else cfg
        try:
            value = float(cfg.get("scale") or catalog.DEFAULT_SCALE)
        except (TypeError, ValueError):
            value = catalog.DEFAULT_SCALE
        return max(0.1, min(4.0, value))

    def _sync_collision_physics(self, cfg=None) -> None:
        """config 的碰撞物理 4 键 → ``SpriteCollisionWorld`` 求解参数。

        旧架构每个肥鱼进程逐窗读自己 cfg 的组策略并在逐次求解时使用
        （``collision_client.py:140-145`` policy 四键 / ``:558-563`` 传入
        ``solve_collision_impulse``）。overlay 世界在 __init__ 只用形参默认值
        建了一次，此后无任何写入点——设置页四个滑块（含重启）完全无效。

        世界侧每次 tick 现读这组属性（``sprite_collision.py:291-293`` 传
        restitution/friction/impulse_cap、``:429``/``:455`` 传 mass_scale），
        故这里赋值即运行期生效。夹取范围同 config 归一（config.py:668-671）。
        """
        cfg = self._config if cfg is None else cfg
        world = getattr(self, "collision", None)
        if world is None:
            return
        # 缺键/坏值 → 保留世界当前值（构造时的形参默认 = config 缺省）。
        world.restitution = self._clamped_config_float(
            cfg, "collision_restitution", world.restitution, 0.0, 1.0)
        world.friction = self._clamped_config_float(
            cfg, "collision_friction", world.friction, 0.0, 0.30)
        world.mass_scale = self._clamped_config_float(
            cfg, "collision_mass_scale", world.mass_scale, 0.5, 2.0)
        world.impulse_cap = self._clamped_config_float(
            cfg, "collision_impulse_cap", world.impulse_cap, 1000.0, 12000.0)

    @staticmethod
    def _clamped_config_float(cfg, key: str, default: float,
                              low: float, high: float) -> float:
        """读一个带上下限的浮点键；缺键/坏值回退 ``default``（再夹取）。"""
        raw = cfg.get(key, None)
        if raw is None:
            raw = default
        try:
            value = float(raw)
        except (TypeError, ValueError):
            value = float(default)
        return max(low, min(high, value))

    def _sync_sprite_collision_flags(self) -> None:
        """只重算逐 sprite 的**宠物间碰撞资格位**（不动其它任何设置）。

        G4：资格位 = per-sprite 口径（主 sprite 用本进程 config，子 sprite 用它
        自己的 config-slot-N.json，见 ``_sprite_collision_enabled``）。世界按
        pair 过滤见 ``sprite_collision._ignored_pet_pairs``；岛-宠接触不受它影响，
        岛墙由 ``dynamic_island.collision_enabled`` 单独控制。

        独立成窄入口的原因：子宠 slot 配置变化（目录事件 / 既有 3s 兜底轮询）只
        该重算资格位，**不得**顺手重刷 playback/drag_physics/no_move 等主配置项
        ——那些归 ``_sync_sprite_settings``（refresh_settings 的全量语义）。
        """
        for sprite in list(getattr(self.overlay, "sprites", []) or []):
            sprite.collision_enabled = self._sprite_collision_enabled(sprite)

    def _sprite_collision_enabled(self, sprite) -> bool:
        """该 sprite 的宠物间总碰撞资格（per-sprite 口径 = 各自的 config）。

        旧契约（base-2786c15）：每个肥鱼是独立进程、各读自己的 config，子宠的 ``config-slot-N.json`` 由设置进程按其身份
        写就。本方法把这条身份→配置的对应关系在当前单进程壳里复原：

        - 主 sprite（``self.sprite``）= 本进程运行期 config（主配置）；
        - 子 sprite = 它自己的 slot 配置，读点语义表见
          ``overlay_spawn_state.read_slot_collision_enabled``（缺文件继承主配置、
          缺键/损坏按缺省 true，且只读、不碰别的配置）；
        - 陌生 sprite（不在身份表）退回主配置值，绝不瞎猜 slot。

        只在配置刷新 / spawn·复活 / 提升等边界调用，不参与逐帧 tick。
        """
        main_value = bool(self._config.get("collision_enabled", True))
        if sprite is None or sprite is getattr(self, "sprite", None):
            return main_value
        slot = self._spawned_slots.get(sprite)
        config_dir = self._spawn_config_dir()
        if slot is None or not config_dir:
            return main_value
        return overlay_spawn_state.read_slot_collision_enabled(
            config_dir, int(slot), default=True, fallback=main_value)

    # ---------------------------------------------------------------- 指令通道
    def _install_settings_command_watch(self) -> None:
        """装 D12 指令消费：config 目录 watcher + 3s 轮询兜底（不新起线程）。

        「独立设置进程写指令文件 → 主进程消费」的消费侧，机制与 app.py
        ``_install_config_watcher`` 同款：QFileSystemWatcher 盯目录（原子
        ``os.replace`` 会在目录里产生事件）+ QTimer 轮询兜底（网络盘/换 inode
        等场景可能漏事件，轮询是保底；与 ``_settings_watch_timer`` 同 3s 节奏）。
        无 config 目录（假配置对象 / 目录不可建）时整条链不装——与
        ``_spawn_config_dir()`` 的既有防御一致，绝不在测试替身上抛。
        """
        config_dir = self._spawn_config_dir()
        if not config_dir:
            return
        from PySide6.QtCore import QFileSystemWatcher

        try:
            config_dir.mkdir(parents=True, exist_ok=True)
        except OSError:
            logging.warning("overlay: 配置目录不可创建，跳过指令通道: %s", config_dir)
            return
        watcher = QFileSystemWatcher(self)
        watcher.directoryChanged.connect(self._on_settings_command_dir_changed)
        if not watcher.addPath(str(config_dir)):
            logging.warning("overlay: 无法监视配置目录，指令通道退化为轮询: %s",
                            config_dir)
        self._command_watcher = watcher
        self._command_timer.setInterval(3000)
        self._command_timer.timeout.connect(self._on_settings_command_poll)
        self._command_timer.start()
        # 启动即消费：设置进程可能在主进程起来之前就写下了指令（保鲜窗口内有效）
        self._consume_settings_command()

    def _on_settings_command_dir_changed(self, _path: str) -> None:
        self._consume_settings_command()
        self._refresh_slot_settings_if_changed()

    def _slot_config_signatures(self) -> dict:
        """活跃子宠 slot 配置的 ``(mtime_ns, size)`` 签名（只 stat、不读内容）。

        **已知局限**：同一文件两次改动若 mtime 与 size 都相同（粗粒度文件系统
        时间戳、同长度改写），签名不变 → 这次改动会被漏掉，直到下一次有可观测
        差异的写入或重启。这里只做"便宜的筛噪"，不引入内容哈希/版本号框架。
        """
        config_dir = self._spawn_config_dir()
        if not config_dir:
            return {}
        signatures: dict = {}
        for sprite in list(self._spawned):
            slot = self._spawned_slots.get(sprite)
            if slot is None:
                continue
            try:
                stat = overlay_spawn_state.slot_config_path(
                    config_dir, slot).stat()
            except OSError:
                signatures[int(slot)] = None
                continue
            signatures[int(slot)] = (stat.st_mtime_ns, stat.st_size)
        return signatures

    def _refresh_slot_settings_if_changed(self) -> None:
        """配置目录有变动时：活跃 slot 的配置**真变了**才重读（内容读只在事件边界）。

        目录事件不带文件名（runtime 标记、settings.lock 等也会触发），所以先用
        stat 签名筛掉噪声，命中变化的 slot 才重读内容并把它那份设置下发到**对应
        的那只**子肥鱼。

        窄契约（不出圈）：只有**签名变了的那几个 slot** 会被重读/重下发，其余
        子宠的运行态一个键都不碰——目录事件不该顺手把别的宠刷成主配置值。
        B7b 之前这里只重算碰撞资格位；现在同一入口按各自 slot 文件下发全套
        per-slot 键（``_apply_sprite_settings_to``）+ 重算资格位。

        没有子宠 / 没有 config 目录 → 立即返回，零 I/O；签名只 stat 不读文件，
        且只在目录事件与既有 3s 兜底轮询上跑（不逐帧、不新起线程、不动 tick）。
        """
        if not self._spawned:
            return
        signatures = self._slot_config_signatures()
        previous = getattr(self, "_slot_signature_cache", None) or {}
        self._slot_signature_cache = signatures
        if previous == signatures:
            return
        changed = {slot for slot, sig in signatures.items()
                   if previous.get(slot) != sig}
        # 首次（无缓存）或签名真的变了 → 读 slot 配置内容（内容读只在这里发生）
        logging.info("overlay: 子肥鱼 slot 配置有变更 → 按各自配置重下发设置 %s",
                     sorted(changed))
        self._invalidate_sprite_configs()   # per-slot 快照重读（内容读只在边界）
        touched: list = []
        for sprite in list(self._spawned):
            slot = self._spawned_slots.get(sprite)
            if slot is None or int(slot) not in changed:
                continue
            self._apply_sprite_settings_to(sprite)
            self._refresh_sprite_bubble_style(sprite)
            touched.append(sprite)
        self._sync_sprite_collision_flags()
        self._reload_self_talk_hosts(touched)

    def _on_settings_command_poll(self) -> None:
        """既有 3s 兜底轮询：指令消费 + 子宠 slot 设置变更检查（同为事件兜底）。"""
        self._consume_settings_command()
        self._refresh_slot_settings_if_changed()

    def _consume_settings_command(self) -> None:
        """消费一条设置进程指令（幂等；无指令 = 空转）。

        指令语义：``target`` 为空 = 退出全部子肥鱼（设置页「一键退出子肥鱼」）；
        否则只退那个 slot 身份（身份已不在活跃清单 = 空操作，只留日志）。
        """
        config_dir = self._spawn_config_dir()
        if not config_dir:
            return
        command = overlay_settings_command.consume_command(config_dir)
        if command is None:
            return
        if command.get("command") == overlay_settings_command.CMD_OPEN_PANORAMA:
            # 设置窗口里「到配置全景里改」：配置全景归应用（AppShell）管，壳只转过去
            opener = getattr(getattr(self._instance, "shell", None), "open_config_panorama", None)
            logging.info("overlay: 收到设置进程指令 → 打开配置全景（%s）", command.get("focus") or "不翻页")
            if callable(opener):
                opener(focus=command.get("focus") or "")
            return
        if command.get("command") != overlay_settings_command.CMD_EXIT_SPAWNED_PETS:
            return  # consume 已按白名单过滤，这里只是防御
        target = command.get("target")
        if target is None:
            logging.info("overlay: 收到设置进程指令 → 退出全部子肥鱼")
            self.clear_spawned_pets()
            return
        sprite = next((item for item in self._spawned
                       if self._spawned_slots.get(item) == target), None)
        if sprite is None:
            logging.info("overlay: 指令目标 slot-%s 已不在活跃清单，跳过", target)
            return
        logging.info("overlay: 收到设置进程指令 → 退出子肥鱼 slot-%s", target)
        self.exit_pet(sprite)

    def _teardown_settings_command_watch(self) -> None:
        """释放指令 watcher 与轮询定时器（stop / aboutToQuit / 测试收口共用）。"""
        watcher = getattr(self, "_command_watcher", None)
        if watcher is not None:
            try:
                watcher.directoryChanged.disconnect(
                    self._on_settings_command_dir_changed)
            except (RuntimeError, TypeError):
                pass
            watcher.setParent(None)
            watcher.deleteLater()
            self._command_watcher = None
        timer = getattr(self, "_command_timer", None)
        if timer is not None:
            try:
                timer.stop()
            except RuntimeError:
                pass
