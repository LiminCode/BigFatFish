# -*- coding: utf-8 -*-
"""肥鱼的产品壳：一个透明合成窗（``OverlayWindow``）+ 里面的所有肥鱼（``PetSprite``）。

- 每只肥鱼一份素材库（``MovieLibrary``），不跨 sprite 共享 clip 对象；
- 进程级一组三控制器（``BehaviorController`` / ``SpriteCollisionWorld`` / ``ThrowPhysicsController``）挂在统一的
  ``tick_driver.TickDriver`` 上，每 tick 顺序固定：行为 → 碰撞 → 抛掷物理；合成窗只负责推进与脏矩形重绘；
- 屏事件（增减 / 换主屏 / 改几何）：重建或同步合成窗，按「身体中心相对可用区的比例」迁移位置；拖拽中拔屏先收尾拖拽；
- 会话结束（Windows 关机 / 注销）：经 ``session_watcher`` 的闸门停掉全部 clip；
- 多只肥鱼：生小肥鱼分配 slot 身份并写进清单（``overlay-active-pets.json``），退出即出清单、slot 配置保留，重启按清单复活；
  主宠退出时列表里第一只子宠接管主身份。清单与几何读写的纯逻辑在 ``overlay_spawn_state``；
- 托盘聚合；独立设置进程写指令文件，本壳经目录监视 + 轮询消费（``overlay_settings_command``）；菜单按被点 sprite 的
  配置身份传 ``--instance``。

``OverlayShell`` 按主题分在几个模块里，都是只有方法的 Mixin；状态全部在本模块的 ``__init__`` 里建：
``overlay_fish``（有哪几只、各在哪）/ ``overlay_bubbles``（气泡、提醒、快速对话）/ ``overlay_self_talk`` /
``overlay_slot_settings``（每只各自的设置）/ ``overlay_effects``（唱歌、歌词、回旋、联动动作）/ ``overlay_tray`` /
``overlay_screen_events``。本模块留着构建、启动与收口、窗口能力、显隐、关机与锁屏。

本类同时是进程级共享子系统（agent_link、三个提醒服务、音乐）的呈现宿主：

- 气泡：``show_bubble`` / ``hold_bubble`` / ``hide_bubble`` 落主 sprite 头顶
  （``SpriteBubbleFollower.show``）；提醒队列 ``show_alert`` / ``resolve_alert``
  / ``clear_alerts`` 直接复用 ``window_alerts`` 的 host 形函数（同一份队列
  语义，不重复造）；飞行期（``_flying_sprites``）气泡整体禁掉——统一门禁
  ``_bubble_blocked(sprite)``，飞的那只禁泡、其余宠照常（见
  ``_on_sprite_flight_changed``）；
- 聚合状态：``isVisible`` / ``_dragging`` / ``_bubble_busy_until`` /
  ``_bubble_suppressed``（联动节流门读的就是这些；
  ``_bubble_suppressed`` **不含**飞行态——它同时是联动节流位）；
- 联动动作：``request_link_anim`` / ``request_link_idle`` / ``switch_clip`` /
  ``cats`` / ``idles`` 映射到 ``BehaviorController``；
- 显隐：``set_pet_visible`` 同步 pause/resume agent_link；
- 快速对话：气泡可点 → ``open_quick_chat``，``QuickChatBubble`` 锚定被点
  sprite（``_SpriteChatAnchor`` 提供 pet 形的 ``visible_content_rect`` /
  ``on_open_chat``），回车发送走既有 ChatService/SessionStore 链路；
  无聊天打包变体（``pet.chat`` 被排除）按 app.py 既有 ImportError 守卫
  静默降级为不可点。
"""

from __future__ import annotations

import logging
import time
import weakref
from collections import deque
from pathlib import Path

from PySide6.QtCore import QObject, QPointF, QRect, QTimer, Qt, Signal
from PySide6.QtWidgets import QMenu, QSystemTrayIcon

from . import catalog
from . import click_sound
from .overlay_session_pets import SessionPetController
from . import slot_manager
from .config import (
    DEFAULT_SELF_TALK_BUBBLE_STYLE,
)
from .overlay_peripherals import FullscreenCursorWatcher
from .pet_sprite import PetSprite
from .session_watcher import install_session_watcher
from .sprite_behavior import (
    BehaviorController,
)
from .sprite_bubble import sprite_anchor_rect_global
from .sprite_collision import SpriteCollisionWorld
from .sprite_physics import ThrowPhysicsController
from .sprite_sound import SpriteSoundPlayer
from .tick_driver import TickDriver
from .overlay_tray import TrayMixin
from .overlay_self_talk import SelfTalkMixin
from .overlay_slot_settings import SlotSettingsMixin
from .overlay_effects import EffectsMixin, _GoldenSpinSpriteHost, _LinkAnimChain, _MusicSingChain
from .overlay_bubbles import BubbleMixin, _SpriteChatAnchor
from .overlay_shell_window import ShellOverlayWindow
from .overlay_screen_events import ScreenEventsMixin
from .overlay_fish import FishMixin


class _SettingsIdentityConfig:
    """身份载体的 config 面（``open_settings_process`` 只读 ``instance_id``）。"""

    __slots__ = ("instance_id",)

    def __init__(self, instance_id: str) -> None:
        self.instance_id = instance_id


class _SettingsIdentity:
    """D13：喂给 ``AppShell.open_settings_process`` 的身份载体（鸭子类型）。

    该入口只读 ``instance.config.instance_id``：主身份与
    进程级 ``DSH_PET_INSTANCE`` 同值 → 命令逐字不变；子 sprite 的 ``slot-N``
    不等于 env → 追加 ``--instance slot-N``，独立设置进程因此打开该子肥鱼的
    ``config-slot-N.json`` 而不是静默打开主宠配置。这里不建 Config、不碰磁盘。
    """

    __slots__ = ("config",)

    def __init__(self, instance_id: str) -> None:
        self.config = _SettingsIdentityConfig(instance_id)


#: 活跃 OverlayShell 登记册（测试收口用，MovieLibrary._LIVE_MOVIE_LIBRARIES
#: 同范式）：壳持 QTimer/监视器/加载线程/素材库，测试把它们留在共享
#: QApplication 上漂到进程退出，就是全量套件/macOS CI 漂移段错误的累积源。
_LIVE_OVERLAY_SHELLS: "weakref.WeakSet" = weakref.WeakSet()


class OverlayShell(TrayMixin, SelfTalkMixin, SlotSettingsMixin, EffectsMixin, BubbleMixin, ScreenEventsMixin, FishMixin, QObject):
    """产品壳：主屏合成窗 + 主 sprite + 进程级三控制器（总览见模块说明）。

    依赖最小化：QApplication + 主 PetInstance（config 与素材库来源）。屏事件 / 会话事件 / 退出收口都在本类内自接，
    AppShell 只构造并 start()。``agent_link_manager`` 由 AppShell 注入；没有注入时呈现面静默空转，绝不阻断启动。
    """

    #: Windows 要关机 / 注销了（真的会话结束，不含普通退出）；关机被取消、会话继续
    session_ending = Signal()
    session_resumed = Signal()

    def __init__(self, app, instance, *, screen=None, sprite_factory=None,
                 agent_link_manager=None) -> None:
        super().__init__()
        _LIVE_OVERLAY_SHELLS.add(self)  # 测试收口登记（构造即登记，幂等弱引用）
        self.app = app
        self._instance = instance
        self._config = instance.config
        self._screen = screen if screen is not None else app.primaryScreen()
        self._sprite_factory = sprite_factory or (
            lambda lib, pos, scale: PetSprite(lib, pos=pos, scale=scale))
        self._started = False
        # 音效预热一次性 latch：只在首次 start、overlay 可见前预热一次
        #（_warm_sound_effects_once）；重 show / stop→start 不重复。
        self._sound_warmed = False
        self.behavior: BehaviorController | None = None
        self.collision: SpriteCollisionWorld | None = None
        self.physics: ThrowPhysicsController | None = None
        self.driver: TickDriver | None = None
        self.overlay: ShellOverlayWindow | None = None
        self.sprite = None
        self.lib = None
        self.tray: QSystemTrayIcon | None = None
        self._tray_menu: QMenu | None = None
        self._tray_actions: list = []
        # 托盘逐只显隐勾选动作（M14：[sprite, QAction]，菜单重建时替换）
        self._pet_visible_actions: list = []
        self._session_watcher = None
        self.island_bridge = None       # 灵动岛的碰撞墙（attach_island 接上）
        # 自言自语配图：绝对路径 → 缩好的 QImage，主肥鱼和小肥鱼共用这一份，加载线程往里填
        self._self_talk_image_cache: dict = {}
        self._self_talk_image_cache_sig = None
        self._self_talk_image_warm_gen = 0
        # D12 指令通道（独立设置进程 → 主进程）；未装时为惰性空转
        self._command_watcher = None
        self._command_timer = QTimer(self)
        self._position_timer = QTimer(self)     # 拖完两秒记位置（甩出去的鱼要飞一会儿才停）
        self._position_timer.setSingleShot(True)
        self._position_timer.setInterval(2000)
        self._position_timer.timeout.connect(self._save_positions_after_drag)
        self._bounds = QRect()
        # 4.2b 子肥鱼登记：sprite 顺序 = spawn 顺序 = 活跃宠清单顺序
        self._spawned: list = []
        self._spawned_libs: dict = {}
        self._spawned_slots: dict = {}
        self._recall_slots: list[int] = []      # 「收起子肥鱼」退掉的身份，等「召回子肥鱼」；只在内存里
        # 会话小鱼（每个 Claude Code 会话一只）：也在 _spawned 里（碰撞 / 绘制 /
        # 隐藏等全部复用），但没有 slot 身份——不进活跃清单、不接管主身份。
        self._session_pets: set = set()
        # B7b per-slot 取源：逐 sprite 的配置视图（配置同步边界重建）与子 sprite
        # 的各自主气泡跟随器/自言自语宿主/ pet 形宿主。
        self._sprite_cfg_cache: dict = {}
        self._bubble_followers: dict = {}
        self._self_talk_hosts: dict = {}
        # 子宠 slot 配置的 (mtime_ns, size) 签名缓存：目录事件/既有 3s 兜底轮询时
        # 用它筛出"配置真的变了"（只 stat；内容读只在命中变化时发生）。
        self._slot_signature_cache = None
        # 音乐（歌词）宿主：懒建
        self._music_lyric = None
        # 黄金回旋：直接复用 golden_spin.GoldenSpinController（纯状态机：圈数
        # 累计/逐圈加速/缓动），宿主适配器把角度写进 sprite 的整帧旋转通道。
        # 懒建（默认关时不建对象、不 import golden_spin）。
        self._golden_spin = None
        self._golden_spin_host = _GoldenSpinSpriteHost(self)
        self._golden_spin_target = None
        # 4.3 后半：共享子系统注入
        self.agent_link_manager = agent_link_manager
        from .session_fish_decisions import DECISIONS_FILE, SessionFishDecisions
        decisions_dir = self._spawn_config_dir()
        self.session_pets = SessionPetController(
            self, enabled=self._session_pets_enabled,
            decisions=SessionFishDecisions(Path(decisions_dir) / DECISIONS_FILE if decisions_dir else None),
            keep_days=lambda: self._agent_link_value("session_fish_keep_days", 3),
            registry=lambda: _local_run_list(), run_list_names=lambda: _local_run_list_names())
        # 会话小鱼的交互面（详情卡 / 专属右键菜单 / 跳转）
        from .session_pet_ui import SessionPetActions
        self.session_actions = SessionPetActions(
            self, self.session_pets,
            anchor_factory=lambda sprite: _SpriteChatAnchor(self, sprite), parent=self)
        self.session_pets.session_gone.connect(self.session_actions.forget)
        if agent_link_manager is not None:
            self.session_pets.attach(agent_link_manager)
        # 最近的对话（灵动岛卡片里的折叠框）：记下每个会话在哪打开的。与会话小鱼
        # 订阅同一个信号，但各记各的——小鱼关着、超出上限的会话照样记。
        from .claude_session_history import HISTORY_FILE, SessionHistory
        from .session_history_service import SessionHistoryService
        history_dir = self._spawn_config_dir()
        self.session_history = SessionHistoryService(
            SessionHistory(Path(history_dir) / HISTORY_FILE if history_dir else None),
            enabled=lambda: bool(self._agent_link_value("session_history", True)),
            wsl_enabled=lambda: bool(self._agent_link_value("claude_wsl", False)),
            limits=lambda: (self._agent_link_value("session_history_days", 7),
                            self._agent_link_value("session_history_max", 30)),
            parent=self)
        if agent_link_manager is not None:
            self.session_history.attach(agent_link_manager)
        self.session_history.start()
        self._session_history_limits_seen = (self._agent_link_value("session_history_days", 7),
                                             self._agent_link_value("session_history_max", 30))
        # 最近 X 天开过、进程已不在的对话 → 冻结的小鱼（用户 2026-11-02：小鱼要一直在，除非主动关闭）
        self.session_pets.attach_history(self.session_history)
        # 呈现/提醒状态（window_alerts 的 host 形函数与
        # agent_link 的聚合读取都直接读这些属性）
        self._alert_queue: deque = deque()
        self._alert_current: dict | None = None
        self._sticky_bubble_active = False
        self._sticky_text = ""
        self._sticky_subtitle = ""
        self._sticky_buttons: list | None = None
        self._bubble_busy_until = 0.0
        self._bubble_suppressed = False
        self._last_sticky_restore = 0.0
        # 消息记录（AppShell 注入）：show_bubble / show_alert 进来的每条通知都先记一笔，
        # 再管显不显示——错过的气泡正是记录最有用的那部分（见 pet/message_log.py）。
        self.message_sink = None
        # 飞行中的 sprite 集合（B1）：被撞飞的那只禁气泡，其余宠不受影响。
        # 由行为控制器的飞行边沿回调维护（见 _on_sprite_flight_changed），
        # **不**复用 _bubble_suppressed——那个位同时是联动节流信号，飞行期置真
        # 会把联动与主动搭话一起掐掉。
        self._flying_sprites: set = set()
        # 联动动作链（agent_link 的 request_link_anim/idle 落点）
        self._pending_link_anim: str | None = None
        self._link_next_provider = None
        self._link_chain: _LinkAnimChain | None = None
        # 快速对话气泡（懒建；无聊天变体 = None 静默降级）
        self._quick_chat = None
        self._quick_chat_resolved = False
        self._quick_chat_cls = None
        self._build()
        self._wire_screen_signals()
        self._install_session_watcher()
        self.app.aboutToQuit.connect(self._on_about_to_quit)

    # ---------------------------------------------------------------- 构建
    def _build(self) -> None:
        self._bounds = self._local_bounds(self._screen)
        self.behavior = BehaviorController(self._bounds)
        # 飞行边沿（B1）：行为层只报"进/出飞行"，气泡门禁归壳（飞行集合 +
        # _bubble_blocked）。挂在这里与其它 behavior 接线同点；屏迁移只重建
        # overlay，控制器不重建，故这一处就够。
        self.behavior.on_flight_changed = self._on_sprite_flight_changed
        self.collision = SpriteCollisionWorld()
        self.physics = ThrowPhysicsController(self._bounds)
        # 4.1c 音效：点击 + 碰撞（click_sound 默认包，静默降级）。门/音量/音源都按
        # **触发 sprite** 的身份配置取源（B7b）：碰撞事件带成员 id，由壳解析成
        # sprite；点击由壳在 _on_sprite_click(sprite) 里带身份调用。
        self._sound = SpriteSoundPlayer(
            self._config, self.collision,
            config_for=self._sprite_config,
            sprite_for_event=self._sound_sprite_for_event)
        self.collision.add_collision_listener(self._sound.on_collision)
        # 4.1c 碰撞 Q 弹：真撞击量级 → 双方 sprite 挤压
        self.collision.add_collision_listener(self._on_collision_squash)
        # M-2 统一 tick 驱动器（T2）：进程级一组控制器挂在驱动器上，overlay
        # 只做 advance+paint；屏迁移重建 overlay 时复用同一驱动器（成员替换）。
        self.driver = TickDriver(self)
        self.driver.set_controllers(self.behavior, self.collision, self.physics)
        # 边缘探头（edge_probe 移植）：第四控制器挂 tick 尾段（姿态最终写
        # 入口）；config 键 edge_probe_enabled（默认 False）世界内每次进入
        # 判定前热读，设置页开关即切即生效
        from .sprite_edge_probe import create_edge_probe_world
        self._probe = create_edge_probe_world(self._config, QRect(self._bounds))
        self.driver.add_extra_controller(self._probe)
        self.collision.add_collision_listener(self._on_collision_probe)
        # throw_egg 彩蛋：探头被撞飞头部跟随速度（extras 尾段，读物理结算后
        # 的速度——落地兜底依赖 physics 已切回 normal，顺序天然满足）
        from .sprite_throw_egg import create_throw_egg_world
        self._throw_egg = create_throw_egg_world(
            QRect(self._bounds), probe=self._probe)
        self.driver.add_extra_controller(self._throw_egg)
        # 护驾（右键菜单）：小肥鱼围到主肥鱼身边的飞行段。挂在 extras 尾段——
        # 飞行中的鱼是拖拽态，行为 / 碰撞 / 物理都不动它的位置，这里最后写。
        from .sprite_rally import SpriteRallyWorld
        self._rally = SpriteRallyWorld(on_arrived=self._on_rally_arrived)
        self.driver.add_extra_controller(self._rally)
        self.overlay = ShellOverlayWindow(self._screen, driver=self.driver)
        self._wire_overlay(self.overlay)
        # 跨屏：sprite ↔ 屏幕归属表 + 副屏视口（拖到哪块屏就住哪块屏）
        from .overlay_screens import ScreenRouter
        self._screens = ScreenRouter(self)
        self._screens.bind(self.overlay)
        self.lib = self._create_main_library()
        scale = float(self._config.get("scale") or catalog.DEFAULT_SCALE)
        self.sprite = self._sprite_factory(self.lib, QPointF(0, 0), scale)
        self.sprite.home_screen = self._screen
        # DPR 由 overlay.add_sprite 按所在屏统一喂（V-11 收口，不再双喂）
        self.sprite.set_bounds(QRect(self._bounds))
        self.overlay.add_sprite(self.sprite)
        # 4.2a：按 rx/ry 比例恢复上次位置（无记录 → 默认右下角）
        self._restore_position()
        # 先读自言自语设置：下面复活的小肥鱼要把自己的配图放进同一份缓存，缓存尺寸由它定
        self._load_self_talk_settings()
        # 4.2b：按活跃宠清单复活子肥鱼（D5：依据是运行时清单，不是 slot 配置存在）
        self._restore_spawned_pets()
        # 4.1c 投喂（拖文件喂 sprite，命中判定与穿透同口径）
        self._bind_feeding()
        # 4.1b 窗口能力：on_top/穿透复合/全屏与光标监视/runtime 避让标记
        self._auto_hidden = False
        self._user_mouse_through = bool(self._config.get("mouse_through", False))
        self._auto_cursor_hidden = False
        self._cursor_restore_pending = False
        self._watcher = FullscreenCursorWatcher(self)
        self._watcher.fullscreen_changed.connect(self._on_fullscreen_changed)
        self._watcher.cursor_visibility_changed.connect(
            self._on_cursor_visibility_changed)
        self.overlay.add_position_listener(self.sprite, self._on_main_sprite_moved)
        self._last_marker_write = 0.0
        self._apply_window_capabilities()
        # 4.1c 气泡跟随（真实 PetSpeechBubble；静默降级）
        self._bind_bubble()
        # 自言自语族（周期气泡 / 点击台词 / 配图 / 朗读）
        self._init_self_talk()
        # 音乐自动唱歌（M5f）：轮询定时器 + 唱歌续播链（extras 尾段观测唱歌结束）
        self._init_music_sing()
        self._music_sing_chain = _MusicSingChain(self)
        self.driver.add_extra_controller(self._music_sing_chain)
        # 4.3 后半：联动动作链接续控制器（extras 尾段观测一次性动作结束边沿）
        self._link_chain = _LinkAnimChain(self)
        self.driver.add_extra_controller(self._link_chain)
        self._install_shared_link()
        self._build_tray()
        self._install_settings_command_watch()

    def _wire_overlay(self, overlay) -> None:
        """把壳的能力接到一个合成窗上：``_build`` 和换屏重建共用这一处。

        只认合成窗、不认具体哪只鱼的接线都放这里；漏接的后果是换屏之后某个能力静默消失。
        """
        overlay.behavior = self.behavior
        overlay.edge_probe = self._probe
        overlay.slingshot.config = self._config      # slingshot_enabled 每次热读
        overlay._on_sprite_click = self._on_sprite_click
        overlay._click_route_spin = self._route_click_golden_spin
        overlay._full_menu_builder = self._build_menu_for
        overlay._through_changed = self._on_user_through_changed
        overlay._grab_finished_cb = self._on_grab_finished
        # 鱼离场时注销它在各控制器里的状态，否则每退一只就留下一份（含图像）
        overlay.add_sprite_removed_listener(self.behavior.forget)
        overlay.add_sprite_removed_listener(self._probe.forget)
        overlay.add_sprite_removed_listener(self._throw_egg.forget)
        overlay.add_sprite_removed_listener(self._rally.forget)

    def _build_menu_for(self, target):
        """右键菜单：会话小鱼用它自己的精简菜单，其余走全量菜单。"""
        from .sprite_menu_facade import build_sprite_full_menu

        actions = getattr(self, "session_actions", None)
        if actions is not None and self.is_session_pet(target):
            from .session_pet_ui import build_session_pet_menu
            return build_session_pet_menu(self, target, actions)
        return build_sprite_full_menu(self, target)

    def _create_main_library(self):
        """per-pet MovieLibrary（T3）；角色素材缺失回退默认角色。"""
        return self._create_library_for(
            str(self._config.get('character', catalog.DEFAULT_CHARACTER)))

    def _create_library_for(self, character_id, *, fallback_writer=None):
        """按角色 id 建 per-pet 库；素材缺失回退默认角色（写回发起方那份配置）。

        ``fallback_writer`` = 回退时把角色写回哪份配置（缺省 = 主配置；子 sprite
        切角色时传它自己的 slot 写入器——回退绝不许污染主宠的角色）。
        """
        cid = str(character_id or catalog.DEFAULT_CHARACTER)
        try:
            return self._instance._create_library(cid)
        except FileNotFoundError:
            if cid == catalog.DEFAULT_CHARACTER:
                raise
            logging.warning('角色 %s 素材缺失，回退默认角色 %s',
                            cid, catalog.DEFAULT_CHARACTER)
            (fallback_writer or self._config.set)('character',
                                                  catalog.DEFAULT_CHARACTER)
            return self._instance._create_library(catalog.DEFAULT_CHARACTER)

    @staticmethod
    def _local_bounds(screen) -> QRect:
        """屏幕可用工作区换算成 overlay 局部坐标（overlay 铺满屏幕几何）。"""
        geo = screen.geometry()
        avail = screen.availableGeometry()
        return QRect(avail.x() - geo.x(), avail.y() - geo.y(),
                     avail.width(), avail.height())

    @staticmethod
    def _default_corner_pos(bounds: QRect, rect: QRect) -> QPointF:
        """默认右下角（右缘留 CORNER_MARGIN、底贴可用区底）。"""
        return QPointF(bounds.x() + bounds.width() - 1 - rect.width() - catalog.CORNER_MARGIN,
                       bounds.y() + bounds.height() - 1 - rect.height())

    # ---------------------------------------------------------------- 主 sprite 接线
    def _bind_feeding(self) -> None:
        """投喂控制器只认主 sprite；overlay/主 sprite 更换后必须重挂，
        否则投喂命中判定仍打在旧 sprite 的几何上（4.2b 主实例提升同理）。"""
        from .sprite_feeding import SpriteFeedingController
        self._feeding = SpriteFeedingController(
            self.overlay, self.sprite, self._config, self.behavior)
        self._feeding._bubble_cb = self._say_feeding_bubble
        self.overlay._feeding = self._feeding

    def _sound_sprite_for_event(self, event):
        """碰撞事件 → 参与的宠物 sprite（音效按触发 sprite 的身份配置取门/音量）。

        事件只带成员 id（``SpriteCollisionWorld._member_id``）。旧架构每只宠各自
        按自己的 cfg 播自己那一声，单进程壳里没有"每只都播一遍"的落点，取
        **参与碰撞的第一只宠物**（先 ``event.a`` 后 ``event.b``；pair 含岛等静态
        成员时自然落到宠那一只）——旧版每进程播自己那只，这里取其一。
        """
        overlay = getattr(self, "overlay", None)
        if overlay is None:
            return None
        ids = {getattr(event, "a", None), getattr(event, "b", None)}
        ids.discard(None)
        if not ids:
            return None
        from .sprite_collision import SpriteCollisionWorld
        for sprite in list(getattr(overlay, "sprites", []) or []):
            try:
                if SpriteCollisionWorld._member_id(sprite) in ids:
                    return sprite
            except Exception:
                continue
        return None

    def _install_shared_link(self) -> None:
        """把本壳接进共享联动链。

        共享 manager 注入 provider 时本壳还不存在（``AppShell.start()`` 才构造），
        那一次送不到，所以由壳自接一次。
        """
        shared = getattr(getattr(self._instance, "shell", None), "_shared", None)
        if shared is None:
            return
        try:
            shared.proxy.set_link_next_provider(shared.agent_link._next_busy_anim)
        except Exception:
            logging.debug("overlay: 接入共享联动链失败", exc_info=True)

    # ---------------------------------------------------------------- 共享子系统呈现面
    #
    # 消费方是进程级共享子系统：
    #   - ``PetHostProxy``（agent_link 的 win）：读聚合状态属性
    #     （isVisible/_dragging/_bubble_busy_until/_bubble_suppressed/_sticky_bubble_active/
    #     _alert_current/_alert_queue/agent_link_manager）并调用呈现方法；
    #   - ``window_alerts`` 的 host 形函数：show_alert/resolve_alert/
    #     pump_alerts/clear_alerts/hide_bubble/on_speech_bubble_hidden/
    #     set_bubble_suppressed——直接复用同一份提醒队列实现（不重复造）。
    # 缺失任一方法只会让对应功能静默降级，绝不抛到调用方。
    @property
    def _speech_bubble(self):
        """主 sprite 的气泡控件。"""
        return getattr(getattr(self, "_bubble_follower", None), "bubble", None)

    @property
    def cfg(self):
        """配置（``_config`` 的只读别名）。

        host 形消费者（``MusicLyricController`` / ``window_alerts`` 的若干分支）
        直接读 ``win.cfg``。
        """
        return self._config

    @property
    def scale(self) -> float:
        """主 sprite 缩放（气泡字号/锚点的 pet_scale 来源）。"""
        return float(getattr(self.sprite, "scale", 1.0) or 1.0)

    def isVisible(self) -> bool:  # noqa: N802 (Qt 命名)
        """聚合可见性 = overlay 是否可见（隐藏/全屏自动隐藏都算不可见）。"""
        overlay = getattr(self, "overlay", None)
        return bool(overlay is not None and overlay.isVisible())

    def visible_content_rect(self) -> QRect:
        """主 sprite 身体框的全局矩形。"""
        if self.sprite is None:
            return QRect()
        return sprite_anchor_rect_global(self.sprite, self.overlay.geometry().topLeft())

    @property
    def _dragging(self) -> bool:
        """拖拽中（联动聚合状态的 interacting 判定之一）。"""
        return getattr(self.overlay, "_mouse_grab", None) is not None

    @property
    def cats(self) -> dict:
        """主肥鱼的素材分类（联动动作链按 acts 名筛选用）。"""
        return self._categories_of(self.sprite)

    def _categories_of(self, sprite) -> dict:
        """一只肥鱼的素材分类；失败回空字典，不抛。"""
        try:
            return dict(self.behavior._categories(sprite.library))
        except Exception:
            logging.debug("overlay: 取素材分类失败", exc_info=True)
            return {}

    @property
    def idles(self) -> list:
        return list(self.cats.get("idles", []) or [])

    def _on_sprite_click(self, sprite, click_name: str) -> None:
        """单击 sprite 后的点击分支。

        由 ``ShellOverlayWindow.mouseReleaseEvent`` 注入调用（``click_name`` =
        本次点击实际绑定的动画名，取不到为 ""）。旧架构一窗一宠：点击音效、
        点击台词全部落在**被点的那一只**身上（B7b：逐 sprite 取源/落点）。
        没开自言自语就只发声；自言自语显示成功后按
        ``after_display`` 重排**它的**周期定时器（避免与刚弹出的点击气泡叠一起）。
        """
        target = self.sprite if sprite is None else sprite
        actions = getattr(self, "session_actions", None)
        if actions is not None and self.is_session_pet(target):
            # 会话小鱼是状态指示：单击看这个会话的详情，不走自言自语气泡
            self._sound.on_click(target)
            actions.show_card(target)
            return
        self._sound.on_click(target)      # 开关 / 音量 / 音源都取被点的那一只自己的配置
        cfg = self._sprite_config(target)
        if bool(cfg.get("click_show_self_talk", False)):
            if self._show_click_self_talk(click_name, target):
                self._schedule_self_talk_for(target, after_display=True)

    def mark_activity(self) -> None:
        """用户/联动活跃锚点。

        overlay 路径尚无闲置降帧门（D9 未落地项），本方法保留调用面以承接
        agent_link 的事件语义，等降帧刀落地后在此接真。
        """

    # ---- 显隐：共享子系统 pause/resume ----
    def _pause_shared_subsystems(self) -> None:
        """隐藏 → agent_link.pause（岛反馈面可用时不停联动）。"""
        manager = getattr(self, "agent_link_manager", None)
        if manager is None:
            return
        if self._island_feedback_available():
            return  # 隐藏期间岛是交互面，联动事件仍需驱动岛反馈气泡
        try:
            manager.pause()
        except Exception:
            logging.debug("overlay: 暂停联动监视器失败", exc_info=True)

    def _resume_shared_subsystems(self) -> None:
        """恢复显示 → agent_link.resume（按最新配置重评估）。"""
        manager = getattr(self, "agent_link_manager", None)
        if manager is not None:
            try:
                manager.resume()
            except Exception:
                logging.debug("overlay: 恢复联动监视器失败", exc_info=True)

    def _island_feedback_available(self) -> bool:
        """岛反馈面是否可用（隐藏期气泡改道 + 联动是否暂停的判定探针）。"""
        shell = getattr(self._instance, "shell", None)
        probe = getattr(shell, "_island_feedback_available", None)
        if not callable(probe):
            return False
        try:
            return bool(probe())
        except Exception:
            logging.debug("overlay: 岛反馈面探测失败", exc_info=True)
            return False

    # ---------------------------------------------------------------- 灵动岛碰撞桥
    def attach_island(self, island) -> None:
        """岛创建/重建/启停后接线（AppShell._sync_dynamic_island 调用）。

        幂等可重复调；island=None 即摘桥。world 必须是进程级 self.collision、
        overlay 必须是当前 overlay（原点来源）——否则墙挂到另一个世界/错位。

        ``kinetic`` 接 ``self.driver.note_kinetic``（M-1）：肥鱼静止时 tick 已降到
        T2/T3（不跑仿真），而岛拖拽是几何回调驱动的用户输入、不经过 overlay 的
        鼠标事件（岛是独立顶层窗）——没有这条通道，快速甩岛过鱼可能整个手势
        期间一次碰撞结算都没发生。driver 未起（测试宿主/启动早期）时不强接。
        """
        bridge = self.island_bridge
        if bridge is not None:
            bridge.close()
            self.island_bridge = None
        if island is None:
            return
        driver = getattr(self, "driver", None)
        kinetic = getattr(driver, "note_kinetic", None)
        from .island_bridge import IslandWindowBridge
        self.island_bridge = IslandWindowBridge(
            island, self.collision, self.overlay,
            kinetic=kinetic if callable(kinetic) else None)

    # ---------------------------------------------------------------- 生命周期
    def _warm_sound_effects_once(self) -> None:
        """首次 start 时预热音效后端。

        同一预热函数、同一组开关（``click_sound_enabled`` OR
        ``collision_sound_enabled``）与同一 pack/data_dir；不预热，本进程第一次发声要现付
        winmm ``waveOutOpen`` 冷启动（实测 159.6ms，落在 GUI 事件循环里）。预热池是进程级
        的，故只做一次：重 show / stop→start 都不重复；开关都关时不预热，不
        无谓拉起池。预热函数自身已对音频失败静默降级，这里
        不额外 catch，未知错误照旧抛出（不吞真故障）。
        """
        if self._sound_warmed:
            return
        self._sound_warmed = True
        if not (self._config.get("click_sound_enabled", True)
                or self._config.get("collision_sound_enabled", True)):
            return
        click_sound.warm_click_sound_effects(
            self._config.get("click_sound_pack"),
            data_dir=getattr(self._config, "dir", None),
        )

    def start(self) -> None:
        if self._started:
            return
        self._started = True
        self._warm_sound_effects_once()  # 首次可见前预热（避免首次发声卡事件循环）
        self.overlay.show()
        self.overlay.start()
        # 构造期复活/生成的 sprite 在窗口可见前被压成暂停（见 _spawn_slot 的
        # 有效可播判定）：显示后必须补放行，否则子宠永久冻在首帧。逐只被藏起
        # 的仍在恢复侧被跳过（与整窗显隐同一条判据）。
        self._set_all_clips_paused(False)
        self._sync_runtime_marker()  # D7：设置进程避让
        if self.tray is not None:
            self.tray.show()
            self._arm_tray_icon_refresh()
        # 音乐（歌词）：配置开着才装/启
        self.sync_music_lyric()
        # M5f：音乐自动唱歌轮询（可见即按开关恢复；隐藏期间保持停止）
        self.sync_music_sing()

    def _run_exit_step(self, label: str, step) -> None:
        """退出收口的一步一隔离（缺陷 13）：单步异常只记日志，不中断后续步骤。

        不隔离的话，靠前的一步抛错会让后面的全被跳过：配置不落盘、在飞的帧序列线程
        没人取消（库随壳析构时线程还活着 = Qt fatal）。
        """
        try:
            step()
        except Exception:
            logging.exception("overlay: 退出收口步骤失败（%s）", label)

    def _shutdown_library(self, lib, label) -> None:
        """显式关闭一个素材库（缺陷 14：主库与子宠库同一收口）。

        ``MovieLibrary.shutdown`` 自带幂等与内部收口（``pause_warm`` + 预热责任
        交接 + 在飞供给取消 + 逐个 clip 的 ``close``/``stop``）；库没有
        ``shutdown`` 面时退回只停预热（旧行为）。单库失败不阻断其余收口。
        """
        if lib is None:
            return
        shutdown = getattr(lib, "shutdown", None)
        if callable(shutdown):
            try:
                shutdown()
                return
            except Exception:
                logging.exception("overlay: 退出时素材库收尾失败 (label=%r)", label)
        pause = getattr(lib, "pause_warm", None)
        if callable(pause):
            try:
                pause()
            except Exception:
                logging.exception("overlay: 退出时暂停预热失败 (label=%r)", label)

    def _shutdown_libraries(self) -> None:
        """关闭主库与全部子宠库（两处退出路径同一口径，缺陷 14）。"""
        self._shutdown_library(getattr(self, "lib", None), "主肥鱼")
        for sprite, lib in list(getattr(self, "_spawned_libs", {}).items()):
            self._shutdown_library(lib, sprite)

    def _close_bubble_followers(self) -> None:
        """收掉气泡跟随器（主气泡 + 逐 sprite 的子气泡）。

        单只跟随器收尾失败不阻断其余（逐对象容错口径同
        ``_cancel_frameseq_provisions``）。
        """
        for follower in self._all_bubble_followers():
            try:
                follower.close()
            except Exception:
                logging.debug("overlay: 停机时气泡收尾失败", exc_info=True)
        self._bubble_followers = {}
        self._bubble_follower = None

    # ---------------------------------------------------------------- 测试收口
    @classmethod
    def _shutdown_live_for_tests(cls) -> None:
        """逐测试收口所有活跃壳（conftest 防线；MovieLibrary 同范式）。

        壳把 tick 驱动器、自言自语计时、监视器、配图加载线程与素材库带进共享
        QApplication；测试不收口就漂到后续用例与进程退出（全量套件/macOS CI
        的漂移段错误累积源）。逐壳 ``stop()``（幂等、逐步隔离），未 start 的
        壳靠外层顶层窗口清扫回收。
        """
        for shell in list(_LIVE_OVERLAY_SHELLS):
            try:
                shell.stop()
            except Exception:
                logging.getLogger(__name__).debug(
                    "测试收口 OverlayShell 失败", exc_info=True)
            # stop() 对未 start 的壳早退——但它们的配图预热批次照样在加载队列里
            # 排队，不戳换代戳就会整批解完（队列积压把活批次的预热饿死，CI 实测
            # 超时）。收口时无条件作废在飞批次。
            try:
                shell._cancel_self_talk_image_loads()
            except Exception:
                pass

    def _teardown(self) -> None:
        """退出时要停的全部东西：``stop()`` 和真正退出共用这一份，重复调用无害。

        每步单独隔离，一步抛错不影响后面的。
        """
        steps = [
            ('停记位置的计时', self._position_timer.stop),
            ('停自言自语计时', self._self_talk_timer.stop),
            ('停小肥鱼的自言自语计时', self._stop_all_self_talk_hosts),
            ('摘设置命令监听', self._teardown_settings_command_watch),
            # 加载线程不归 Qt 管：推一格换代戳让它在下一张图前停手，否则进程退出时
            # 原生解码会撞上 Qt 拆除
            ('作废在解的配图', self._cancel_self_talk_image_loads),
            ('停托盘图标轮询', self._stop_tray_icon_poll),
            ('关闭歌词控制器', self.shutdown_music_lyric),
            ('停音乐唱歌轮询', self._stop_music_sing_polling),
            ('停止可见性监视器', self._watcher.stop),
            ('删除运行标记', self._delete_runtime_marker),
            ('关闭快速对话', self._close_quick_chat),
            ('关闭会话详情卡', self.session_actions.close),
            ('保存最近的对话', self._flush_session_history),
            ('收掉气泡跟随器', self._close_bubble_followers),
        ]
        bridge, self.island_bridge = self.island_bridge, None
        if bridge is not None:
            steps.append(('关闭灵动岛桥', bridge.close))
        watcher = self._session_watcher
        if watcher is not None:
            # 锁屏通知跟着窗口句柄走；原生过滤器表只存裸指针，都要在对象析构前摘掉
            steps.append(('反注册锁屏通知', watcher.unregister_session_notifications))
            steps.append(('摘除会话结束过滤器', watcher.uninstall))
        steps.append(('停 overlay 驱动', self.overlay.stop))
        # 先把所有库的转码一起叫停，再逐个关库：库随壳销毁时转码线程还活着就是 Qt fatal
        steps.append(('取消在飞帧序列供给', self._cancel_frameseq_provisions))
        steps.append(('关闭素材库', self._shutdown_libraries))
        for label, step in steps:
            self._run_exit_step(label, step)

    def stop(self) -> None:
        """停掉并关窗（测试收口用；重复调用是 no-op）。不保存位置，真正退出走 ``_on_about_to_quit``。"""
        if not self._started:
            return
        self._started = False
        self._teardown()
        self._run_exit_step('关闭 overlay 窗口', self.overlay.close)
        if self.tray is not None:
            self._run_exit_step('隐藏托盘图标', self.tray.hide)

    def _on_about_to_quit(self) -> None:
        """真正退出：先把每只肥鱼的位置写下来，再停全部东西。"""
        self._run_exit_step('持久化窗口位置', self.save_position)
        self._run_exit_step('持久化子宠位置', self.save_spawned_positions)
        self._teardown()

    def _cancel_frameseq_provisions(self) -> None:
        """取消本路径各库的在飞帧序列供给线程（退出/会话结束收口，issue #111）。

        每只子肥鱼各持独立库（M8），故逐个来；单库取消失败（半销毁/已收尾）不得
        阻断其余库，与 ``_on_session_end`` 的逐库收口同口径。库侧自带失效语义
        （幂等 + 有界等待 + 超时孤儿兜底，见
        ``MovieLibrary.cancel_frameseq_provision``），这里只负责遍历。
        """
        libs = [self.lib] + [lib for lib in getattr(self, "_spawned_libs", {}).values()]
        for lib in libs:
            cancel = getattr(lib, "cancel_frameseq_provision", None)
            if not callable(cancel):
                continue
            try:
                cancel()
            except Exception:
                logging.exception("overlay: 取消帧序列供给线程失败")

    # ---------------------------------------------------------------- 窗口能力
    def refresh_settings(self) -> None:
        """外部配置变更应用点（AppShell._apply_external_config_change 扇出）。"""
        self._apply_window_capabilities()
        self._apply_tray_icon_setting()
        self._sync_session_settings()
        # self_talk 族热改：重读字段并按新口径重排程（schedule_self_talk
        # 先停表再按 enabled 早退，开/关/改间隔都收敛到这一条路径）。
        self._load_self_talk_settings()
        self._schedule_self_talk()
        # 气泡风格/字号热改（不走重建）：直接对活气泡下手。
        bubble = self._speech_bubble
        if bubble is not None:
            set_style = getattr(bubble, "set_style", None)
            if callable(set_style):
                set_style(str(self._config.get(
                    "self_talk_bubble_style", DEFAULT_SELF_TALK_BUBBLE_STYLE)
                    or DEFAULT_SELF_TALK_BUBBLE_STYLE))
            self._apply_bubble_text_scale(bubble)
        # 子宠的气泡族不跟主配置走（它们各读自己的 slot 文件，热改由 slot 目录
        # 事件那条窄路径负责，见 _refresh_slot_settings_if_changed）——这里一个键
        # 都不碰，避免"改主宠设置把子宠也刷了"。
        self.sync_music_lyric()
        # M5f：音乐自动唱歌开关热改（开→启轮询，关→停表并退出唱歌态）
        self.sync_music_sing()

    def _apply_window_capabilities(self) -> None:
        """按当前配置应用窗口能力（4.1b parity）：on_top / 穿透复合 /
        全屏与光标监视器门。"""
        self.set_on_top(bool(self._config.get("on_top", True)), persist=False)
        self._user_mouse_through = bool(self._config.get("mouse_through", False))
        self._apply_effective_mouse_through()
        # M5a/M5b：拖拽闸门（锁定位 / SHIFT 门）推到 overlay——命中按下不进
        # 拖拽 grab，点击语义保留
        self.overlay.lock_position = bool(self._config.get("lock_position", False))
        self.overlay.shift_drag_required = bool(self._config.get("shift_drag", False))
        # M5c：整窗不透明度
        self.overlay.apply_opacity(self._pet_opacity_percent())
        self._sync_sprite_settings()
        self._watcher.set_fullscreen_enabled(
            bool(self._config.get("auto_hide_fullscreen", True)))
        self._watcher.set_cursor_enabled(
            bool(self._config.get("cursor_hidden_passthrough", True)))
        # 预测预热提前量（config predict_prewarm_lead_ms，范围 200-600）
        try:
            lead_ms = int(self._config.get("predict_prewarm_lead_ms", 350) or 350)
        except (TypeError, ValueError):
            lead_ms = 350
        lead_ms = max(0, min(600, lead_ms))
        self.behavior._predict_lead_s = lead_ms / 1000.0
        self.behavior.predict_enabled = lead_ms > 0

    def _pet_opacity_percent(self) -> int:
        """``pet_opacity`` 配置读数。"""
        try:
            value = int(float(self._config.get("pet_opacity", 100)))
        except (TypeError, ValueError):
            value = 100
        return max(10, min(100, value))

    def set_on_top(self, on: bool, *, persist: bool = True) -> None:
        """窗口置顶。"""
        on = bool(on)
        current = bool(self.overlay.windowFlags()
                       & Qt.WindowType.WindowStaysOnTopHint)
        if on == current:
            # 同值早退（防御性）：setWindowFlag 会重建原生窗口并先隐藏，
            # 重复调用（refresh_settings 每次都走这里）会造成可见闪烁。
            return
        was_visible = self.overlay.isVisible()
        self.overlay.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, on)
        if was_visible:
            self.overlay.show()  # setWindowFlag 重建原生窗口会先隐藏
        self._screens.set_on_top(on)
        # 原生窗口重建后旧 HWND 的锁屏通知注册随之失效，按新句柄补注册
        self._register_session_notifications()
        if persist:
            self._config.set("on_top", on)
            save = getattr(self._config, "save", None)
            if callable(save):
                save()

    def _apply_effective_mouse_through(self) -> None:
        """有效穿透 = 用户手动穿透 OR 光标自动穿透。"""
        self.overlay.mouse_through = bool(
            self._user_mouse_through or self._auto_cursor_hidden)

    def _on_user_through_changed(self, on: bool) -> None:
        """菜单「鼠标穿透」直写收编：记用户意愿 + 持久化 + 复合重算。"""
        self._user_mouse_through = bool(on)
        self._config.set("mouse_through", self._user_mouse_through)
        save = getattr(self._config, "save", None)
        if callable(save):
            save()
        self._apply_effective_mouse_through()

    def _on_fullscreen_changed(self, hit: bool) -> None:
        """全屏出现 → 隐藏；退出 → 恢复（只恢复自己藏的，用户手动藏的不动）。"""
        # 诊断留痕：探测翻转时记录判定原因（2026-09-23 实机抓到 1Hz 翻转，
        # 无原因无法归因——probe 的 why 串本来就有，只差落日志）
        why = ""
        try:
            from . import platform_win
            why = platform_win._fg_fullscreen_probe()[1]
        except Exception:
            pass
        logging.info("overlay: 全屏状态变化 hit=%s auto_hidden=%s why=%s",
                     hit, self._auto_hidden, why)
        if hit:
            if not self._auto_hidden and self.overlay.isVisible():
                self._auto_hidden = True
                self._apply_visibility(False)
        elif self._auto_hidden:
            self._auto_hidden = False
            self._apply_visibility(True)

    def _cursor_transition_blocked(self) -> bool:
        """拖拽进行中（window._cursor_transition_blocked 等价）。"""
        return self.overlay._mouse_grab is not None

    def _on_cursor_visibility_changed(self, visibility: str) -> None:
        """光标隐藏（watcher 已做 0.2s 去抖）→ 自动穿透；恢复 → 解除。"""
        if visibility == "HIDDEN":
            if not self._cursor_transition_blocked():
                self._auto_cursor_hidden = True
                self._apply_effective_mouse_through()
        elif visibility == "SHOWING":
            if self._cursor_transition_blocked():
                self._cursor_restore_pending = True
            else:
                self._cursor_restore_pending = False
                self._auto_cursor_hidden = False
                self._apply_effective_mouse_through()

    def _on_grab_finished(self) -> None:
        """拖拽收尾（overlay._finish_grab 钩子）：冲刷光标恢复滞留，过会儿记下位置。"""
        self._position_timer.start()
        # 拖拽期间不关视口（按下的那个握着鼠标捕获），收尾后补一次清理
        self._screens.schedule_prune()
        if self._cursor_restore_pending:
            self._cursor_restore_pending = False
            self._auto_cursor_hidden = False
            self._apply_effective_mouse_through()

    # ---------------------------------------------------------------- 设置进程避让标记
    def _sync_runtime_marker(self) -> None:
        """写 runtime 标记（设置进程避让读它）：主 sprite 身体框的全局几何。"""
        try:
            body = self.sprite.body_rect()
            origin = self.overlay.geometry().topLeft()
            slot_manager.write_runtime_marker(
                self._config.dir, self._config.instance_id,
                origin.x() + body.x(), origin.y() + body.y(),
                body.width(), body.height())
        except Exception:
            logging.debug("overlay: 写 runtime 标记失败", exc_info=True)

    def _on_main_sprite_moved(self, _sprite) -> None:
        now = time.monotonic()
        if now - self._last_marker_write < 1.0:  # 1Hz 节流
            return
        self._last_marker_write = now
        self._sync_runtime_marker()

    def _delete_runtime_marker(self) -> None:
        try:
            slot_manager.delete_runtime_marker(
                self._config.dir, self._config.instance_id)
        except Exception:
            logging.debug("overlay: 删 runtime 标记失败", exc_info=True)

    def open_settings_for(self, sprite=None) -> bool:
        """按被点 sprite 的 config 身份打开设置页（D13 落点）。

        返回 True = 已交给独立设置进程（与 ``AppShell.open_settings_process``
        同义）。只认 AppShell 的 opener：拿不到（测试替身）或开关关闭 → False；
        不做进程内回退。
        """
        opener = getattr(getattr(self._instance, "shell", None),
                         "open_settings_process", None)
        if not callable(opener):
            return False
        return bool(opener(_SettingsIdentity(self.sprite_instance_id(sprite))))

    def _sprite_visible(self, sprite) -> bool:
        """sprite 当前可见性（M14）；无该字段的鸭式 sprite 视为可见。"""
        return bool(getattr(sprite, "visible", True))

    def set_sprite_visible(self, sprite, visible: bool) -> None:
        """逐只显隐（M14）：只改该 sprite 的 visible，不动整窗显隐语义。

        整窗显隐仍归 ``set_pet_visible``（overlay.show/hide + 岛状态同步）；
        逐只是"这一只退出合成与交互面"，两者互不联动。隐藏走 sprite 既有脏
        矩形通道，overlay 立即擦除残留。

        隐藏时同时收**这一只自己的**气泡。不收的话
        气泡会继续浮在桌面上直到自身停留计时结束（最长时长 + 2s），且因该只
        已不可见，位置扇出早退——气泡停在原地不动。B7b 起子宠也有自己的气泡，
        故逐只收气泡对所有 sprite 生效（隐藏子宠不影响主宠的气泡）。

        A5：用户主动隐藏**主**宠（= 整窗？不，逐只隐藏主宠）时给托盘提示
        （``_notify_pet_hidden``）。

        O3：显隐同时切换该 sprite 的播放节拍（隐藏 → ``pause_clip``，显示 →
        ``resume_clip``），并把"可见 sprite 数变化"通知驱动器——藏光最后一只
        可见 sprite 时目标档位是 T3（没有像素要上屏），恢复可见则同步回全速。

        恢复侧先过**有效可播**闸门（``_clips_playable``）：暂停有两个独立所有者
        （本壳的整窗显隐 + 驱动器的锁屏挂起），"这次是谁解除的"不足以判定该放行
        ——整窗隐藏中托盘勾「显示这只」、锁屏挂起中全屏避让解除，都会让 clip 在
        不可见/挂起期重新按帧率解码。sprite 的 ``visible`` 照改（它逻辑上仍是
        可见宠物，只是窗口/屏幕不显示），被压住的播放节拍等窗口真正可见时由
        整窗显示路径补放行。
        """
        if sprite is None:
            return
        setter = getattr(sprite, "set_visible", None)
        if callable(setter):
            setter(bool(visible))
        else:
            sprite.visible = bool(visible)
        # O3：隐藏的那一只停播放节拍（clip 定时器），显示则从暂停处续播——
        # 隐藏 sprite 既不绘制也不进 fanout，继续按帧率解码纯属白烧 CPU；
        # 恢复**不**重启动画（不回第 0 帧、无首帧冷启动）。
        # 恢复放行 = 这一只被标为可见 **且** 窗口真的能上屏（有效可播闸门）；
        # 闸门关着时按暂停方向走（幂等，不打断既有的整窗暂停）。
        self._set_sprite_clip_paused(
            sprite, not (visible and self._clips_playable()))
        if not visible:
            self._hide_bubble_for_sprite(sprite)
            if sprite is getattr(self, "sprite", None):
                self._notify_pet_hidden()
        self._sync_tray_pet_visibility()
        # 可见 sprite 数变化 → 档位机立即重评（零可见 sprite 的目标档位是 T3）
        self._note_sprite_visibility_changed()

    @staticmethod
    def _set_sprite_clip_paused(sprite, paused: bool) -> None:
        """逐只播放节拍暂停/恢复（clip 无该接口的鸭子 sprite 静默跳过）。"""
        name = "pause_clip" if paused else "resume_clip"
        call = getattr(sprite, name, None)
        if callable(call):
            call()

    def _clips_playable(self) -> bool:
        """有效可播（O3 恢复路径的统一闸门）：窗口真的可见 **且** 驱动器未挂起。

        暂停有两个独立所有者——本壳（整窗显隐/全屏避让）与驱动器（锁屏挂起）。
        恢复路径只看"这次是谁解除的"就会替另一个所有者擅自放行：整窗隐藏中
        托盘勾「显示这只」、锁屏中全屏避让解除，都会让 clip 在不可见/挂起期
        重新按帧率解码（O3 契约破坏）。
        """
        overlay = getattr(self, "overlay", None)
        if overlay is None:
            return False
        try:
            if not overlay.isVisible():
                return False
        except RuntimeError:
            return False  # 原生窗口已销毁：没东西可上屏
        driver = getattr(self, "driver", None)
        return not bool(getattr(driver, "suspended", False))

    def _set_all_clips_paused(self, paused: bool) -> None:
        """整窗隐藏/显示：逐 sprite 停/续播放节拍（O3）。

        恢复侧跳过**逐只被隐藏**的 sprite（``visible`` 为假）：整窗显示不等于
        这一只该醒——否则"托盘藏起子肥鱼 → 隐藏整窗 → 显示整窗"会让那只又开始
        按帧率解码（隐藏 sprite 的播放节拍暂停被窗口显隐悄悄解除）。逐只恢复
        仍归 ``set_sprite_visible(True)``。

        恢复侧还要过有效可播闸门：本方法的调用点里，全屏避让解除发生在锁屏
        挂起期间（``overlay.show()`` 已走完、可见性判据不再拦得住），挂起未解除
        时整批不许放行。
        """
        if not paused and not self._clips_playable():
            return
        for sprite in list(getattr(self.overlay, "sprites", ())):
            if not paused and not self._sprite_visible(sprite):
                continue
            self._set_sprite_clip_paused(sprite, paused)

    def _note_sprite_visibility_changed(self) -> None:
        """把"可见 sprite 数变化"通知驱动器（同 ``note_sprite_count_changed`` 面）。"""
        note = getattr(self.driver, "note_sprite_visibility_changed", None)
        if callable(note):
            note()

    def toggle_sprite_visible(self, sprite=None) -> None:
        """逐只显隐切换（托盘逐只菜单入口）；sprite=None = 主宠。"""
        target = self.sprite if sprite is None else sprite
        if target is None:
            return
        self.set_sprite_visible(target, not self._sprite_visible(target))

    def set_pet_visible(self, visible: bool) -> None:
        """用户显示 / 隐藏整窗。用户说了算：之后退出全屏不再替他改回来。"""
        self._auto_hidden = False
        self._apply_visibility(bool(visible))
        if not visible:
            self._notify_pet_hidden()      # 托盘提示怎么恢复（全屏自动隐藏不提示）

    def _apply_visibility(self, visible: bool) -> None:
        """整窗显隐要一起动的东西；手动隐藏和全屏自动隐藏共用。

        看不见的时候：气泡收起、自言自语和听歌检测停表、动画不解码、不预热、联动监视暂停；
        看得见时逐样恢复，一直挂着的提醒重新挂上。
        """
        if visible:
            self.overlay.show()
            self._probe.resume()
            self._restore_sticky_bubble()
            self._resume_shared_subsystems()
            self._schedule_self_talk()
            self._resume_all_self_talk_hosts()
            self.sync_music_sing()
        else:
            self._self_talk_timer.stop()
            self._stop_all_self_talk_hosts()
            self._stop_music_sing_polling()
            self._hide_all_bubbles()
            self.overlay.hide()
            self._probe.pause()
            self._pause_shared_subsystems()
        self._set_all_clips_paused(not visible)
        self._sync_warm()
        self._note_sprite_visibility_changed()
        island = getattr(getattr(self._instance, "shell", None), "island", None)
        if island is not None:
            try:
                island.set_pet_visible(visible)
            except Exception:
                logging.debug("overlay: 同步灵动岛显隐状态失败", exc_info=True)

    # ---------------------------------------------------------------- 预热成对
    def _all_libraries(self) -> list:
        """主库 + 全部子宠库（每只子肥鱼各持独立库，M8；None 已摘除的跳过）。"""
        libs = []
        main = getattr(self, "lib", None)
        if main is not None:
            libs.append(main)
        libs.extend(lib for lib in getattr(self, "_spawned_libs", {}).values()
                    if lib is not None)
        return libs

    def _sync_warm(self) -> None:
        """动画预热跟着「真的看得见」走：窗口隐藏或锁屏中任一成立就停。"""
        if self._clips_playable():
            self._resume_warm_all()
        else:
            self._pause_warm_all()

    def _pause_warm_all(self) -> None:
        """隐藏/挂起 → 逐库停预热（在飞首帧预热线程一并收口，见 library.pause_warm）。"""
        for lib in self._all_libraries():
            pause = getattr(lib, "pause_warm", None)
            if not callable(pause):
                continue
            try:
                pause()
            except Exception:
                logging.debug("overlay: 暂停动画预热失败", exc_info=True)

    def _resume_warm_all(self) -> None:
        """显示/唤醒 → 逐库补预热（与 ``_pause_warm_all`` 严格成对）。"""
        for lib in self._all_libraries():
            resume = getattr(lib, "resume_warm", None)
            if not callable(resume):
                continue
            try:
                resume()
            except Exception:
                logging.debug("overlay: 恢复动画预热失败", exc_info=True)

    def _notify_pet_hidden(self) -> None:
        """用户主动隐藏肥鱼 → 托盘提示（说明怎么恢复）。

        直接调实例上的同名方法；没有就静默跳过，绝不因提示失败拖垮隐藏动作。
        """
        notify = getattr(self._instance, "_notify_pet_hidden", None)
        if not callable(notify):
            return
        try:
            notify()
        except Exception:
            logging.debug("overlay: 隐藏提示失败", exc_info=True)

    def toggle_pet_visible(self) -> None:
        self.set_pet_visible(not self.overlay.isVisible())

    def _on_collision_squash(self, event) -> None:
        """碰撞 Q 弹（旧权威冲量路径的 squash 语义）：真撞击量级时
        双方 sprite 各压一次。runtime_id 反查 sprite（成员少，线性即可）。

        不再用 hit_min_dv 二次过滤：CollisionEvent 只在真撞击时 fire，
        且阈值已按 pair 类型分级（普通 300 / 撞静态成员 60 / thrown 任意）——
        壳层再按 300 卡一刀会把 60-300 的岛撞（合法真撞击）整段截掉。
        """
        from .sprite_collision import SpriteCollisionWorld
        for sprite in self.overlay.sprites:
            if SpriteCollisionWorld._member_id(sprite) in (event.a, event.b):
                squash = getattr(sprite, "squash", None)
                if callable(squash):
                    squash()

    def _on_collision_probe(self, event) -> None:
        """碰撞真撞击 → 边缘探头取消会话
        + throw_egg arm（探头被撞飞头部跟随速度）。

        arm 只认「本次真取消了活跃探头会话」这个显式事实（探头入口的返回
        值）——探头侧的 5 秒重进倒计时会残留，不能反过来当证据。

        同 _on_collision_squash：不按 hit_min_dv 二次过滤。
        """
        probe = getattr(self, "_probe", None)
        egg = getattr(self, "_throw_egg", None)
        if probe is None and egg is None:
            return
        from .sprite_collision import SpriteCollisionWorld
        for sprite in self.overlay.sprites:
            if SpriteCollisionWorld._member_id(sprite) in (event.a, event.b):
                cancelled = None
                if probe is not None:
                    cancelled = probe.on_sprite_collision_hit(sprite)
                if egg is not None:
                    egg.on_probe_collision_throw(
                        sprite, probe_cancelled=cancelled)

    # ---------------------------------------------------------------- 会话/电源
    def _install_session_watcher(self) -> None:
        try:
            self._session_watcher = install_session_watcher(
                app=self.app, on_session_end=self._on_session_end,
                on_suspend_change=self._on_suspend_changed,
                on_session_resumed=self._on_session_resumed)
        except Exception:
            logging.exception("overlay: 安装会话结束探测器失败")
            self._session_watcher = None
        self._register_session_notifications()
        driver = getattr(self, "driver", None)
        if driver is not None:
            # 用户输入自愈挂起时走完整解除路径（含预热续跑），不只降档复位
            driver.on_user_resume = lambda: self._on_suspend_changed(False, "user-input")

    def _register_session_notifications(self) -> None:
        """对 overlay 句柄注册锁屏通知（Windows；失败降级为不支持并记日志）。

        锁屏消息（WM_WTSSESSION_CHANGE）只发给注册过的窗口，注册必须落在真实
        HWND 上（``winId()`` 会按需创建原生窗口）。失败不影响挂起/恢复探测
        （WM_POWERBROADCAST 是广播）与关机探测（原生事件过滤器照旧）。
        """
        watcher = getattr(self, "_session_watcher", None)
        register = getattr(watcher, "register_session_notifications", None)
        if not callable(register):
            return
        overlay = getattr(self, "overlay", None)
        if overlay is None:
            return
        try:
            register(int(overlay.winId()))
        except Exception:
            logging.debug("overlay: 注册锁屏通知失败", exc_info=True)

    def _on_suspend_changed(self, active: bool, reason: str = "") -> None:
        """锁屏/挂起状态变化（会话/电源事件接线，O4）。

        只降档：``driver.set_suspended`` 强制/解除 T3（True 时逐 sprite
        ``pause_clip``，False 时续播 + 同帧回全速），**不**隐藏 overlay、**不**动
        全屏/光标 watcher——唤醒后可见性与交互面必须原样。预热同拍成对停/续
        （锁屏期间预热的 ffmpeg 没有可见收益；解锁必须补回，否则切动画退化到
        冷首帧）。异常一律吞掉：事件过滤器在原生消息链上，绝不因肥鱼内部错误
        打断 Qt 事件循环。
        """
        logging.info("overlay: 锁屏/挂起状态变化 active=%s reason=%s", active, reason)
        try:
            driver = getattr(self, "driver", None)
            if driver is not None:
                driver.set_suspended(bool(active))
        except Exception:
            logging.exception("overlay: 锁屏/挂起降档失败")
        try:
            self._sync_warm()
        except Exception:
            logging.debug("overlay: 锁屏/挂起预热成对切换失败", exc_info=True)

    def _on_session_end(self) -> None:
        """会话结束（关机/注销）：停掉全部 ffmpeg 读取进程和 tick，再告诉应用外壳。

        不再起 ffmpeg 的闸门由 SessionWatcher 先置好，这里只收现有的。"""
        for lib in self._all_libraries():  # 每只肥鱼各持独立库（M8）
            stop_all = getattr(lib, "stop_all_clips", None)
            if callable(stop_all):
                try:
                    stop_all()
                except Exception:
                    logging.exception("overlay: 会话结束停止素材库 clip 失败")
        self.overlay.stop()
        self.session_ending.emit()

    def _on_session_resumed(self) -> None:
        """关机被别的程序拦下、会话继续：把停掉的动画和 tick 接回来。"""
        self.session_resumed.emit()
        for sprite in list(self.overlay.sprites):
            restart = getattr(sprite, "restart_clip", None)
            if callable(restart):
                restart()      # 藏着的那只会自己压回暂停
        if self._started:
            self.overlay.start()
        self._sync_warm()
        for lib in self._all_libraries():
            provision = getattr(lib, "maybe_provision_frameseq", None)
            if callable(provision):
                provision()    # 被关机打断的帧序列转换重新排期（一个素材目录只会跑一份）


def _local_run_list_names() -> dict:
    """本机运行清单里每个会话能当标题的名字，按会话小鱼的键（只读清单，不查进程、不找记录文件）。"""
    from . import claude_session_info as si

    return {("claude", sid): si.registry_title(entry) for sid, entry in si.read_registry(si.registry_dir()).items()}


def _local_run_list() -> dict:
    """本机 Claude Code 运行清单里活着的会话，按会话小鱼的键（``("claude", sessionId)``）。

    会话小鱼据此判断「进程还在」：在的不冻结。WSL 的清单要起 ``wsl.exe``，不在这里读——
    WSL 通道开着时由它的监视器认领。"""
    from . import claude_session_info

    return {("claude", sid): item for sid, item in claude_session_info.local_registry_sessions().items()}
