# -*- coding: utf-8 -*-
"""肥鱼右键菜单：旧版 / 新版两个模板、聊天门、点击路由、关菜单后派发。

1. 两个模板各自的条目与层级；
2. 无聊天构建：聊天门条目一起消失；
3. 点击路由：每项落到对应的服务方法；
4. ``close_on_trigger`` 命令在菜单关闭后必须派发。

纪律：offscreen；同步直调，不 sleep 赌时序。
"""
from __future__ import annotations

import os
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QAction
from PySide6.QtWidgets import QApplication

import tests.test_overlay_window_capabilities as cap
import tests.test_sprite_menu_facade as fac
from pet.catalog import CANVAS_W, SCALE_STEPS
from pet.config import Config
from pet.overlay_shell import OverlayShell
from pet.pet_sprite import PetSprite
from pet.sprite_menu_facade import SpriteMenuFacade, build_sprite_full_menu

app = QApplication.instance() or QApplication([])

# 旧版模板里必须有的条目
REQUIRED_LABELS = (
    "AI 对话",
    "黄金回旋",
    "边缘探头",
    "大小",
    "Agent 联动",
    "切换到新版菜单",
)
CHAT_GATED_LABELS = ("AI 对话", "AI 设置")


# ---------------------------------------------------------------- 假件
class _StubAppShell:
    """AppShell 服务面替身：只记调用（真实路由目标见 facade 方法 docstring）。

    刻意**不**用 ``__getattr__`` 兜底：兜底会让任意属性探测都"可调用"，
    把宿主判定（``install_music_lyric`` 之类）伪装成存在。
    """

    def __init__(self) -> None:
        self.calls: list[tuple] = []

    def _record(self, name, *args, **kwargs):
        self.calls.append((name, args, kwargs))

    def show_balance(self, parent=None):
        self._record("show_balance", parent)

    def open_todo_panel(self):
        self._record("open_todo_panel")

    def open_config_panorama(self):
        self._record("open_config_panorama")

    def trigger_voice_chime_now(self, text=""):
        self._record("trigger_voice_chime_now", text)

    def toggle_voice_chime(self):
        self._record("toggle_voice_chime")

    def open_settings_process(self, instance=None):
        self._record("open_settings_process", instance)
        return True


class _StubInstance(cap.CapInstance):
    """PetInstance 面替身：聊天/设置/角色库 + 进程级 shell。"""

    enable_chat = True

    def __init__(self, config, *, chat=True) -> None:
        super().__init__(config)
        self.enable_chat = bool(chat)
        self.shell = _StubAppShell()
        self.calls: list[tuple] = []

    def open_chat(self):
        self.calls.append(("open_chat",))

    def open_chat_settings(self):
        self.calls.append(("open_chat_settings",))

    def sync_look_to_chat(self, user_text, reply):
        self.calls.append(("sync_look_to_chat", user_text, reply))

    def _create_library(self, character_id):
        return fac.RichLibrary()


class _NoChatInstance(_StubInstance):
    def __init__(self, config) -> None:
        super().__init__(config, chat=False)


# ---------------------------------------------------------------- 装配
def _make_overlay(tmp_path, *, template, chat=True, values=None):
    config = Config(base=tmp_path)
    for key, value in (values or {}).items():
        config.set(key, value)
    config.set("context_menu_template", template)
    instance = _StubInstance(config, chat=chat)
    screen = cap.FakeScreen((0, 0, 1920, 1080), (0, 0, 1920, 1040))
    shell = OverlayShell(
        app, instance, screen=screen,
        sprite_factory=lambda lib, pos, scale: PetSprite(lib, pos=pos, scale=scale))
    return shell, instance, config


def _find(container, label: str):
    for action in container.actions():
        if action.text() == label:
            return action
    raise AssertionError(
        f"菜单缺项 {label}；实际 = {[a.text() for a in container.actions()]}")


def _flatten(container, path=()):
    entries = []
    for action in container.actions():
        if action.isSeparator():
            continue
        entries.append(path + (action.text(),))
        if action.menu() is not None:
            entries.extend(_flatten(action.menu(), path + (action.text(),)))
    return entries


def _all_labels(container):
    return {path[-1] for path in _flatten(container)}


def test_legacy_template_is_flat_and_modern_is_grouped(tmp_path):
    shell, _instance, _config = _make_overlay(tmp_path, template="legacy")
    try:
        legacy = build_sprite_full_menu(shell)
        # 旧版：动画分类/窗口能力平铺在根层
        root = [a.text() for a in legacy.actions() if not a.isSeparator()]
        assert "回到右下角" in root and "播放速率" in root
        assert "肥鱼控制" not in root
        shell._config.set("context_menu_template", "modern")
        modern = build_sprite_full_menu(shell)
        root = [a.text() for a in modern.actions() if not a.isSeparator()]
        assert "肥鱼控制" in root and "工具与帮助" not in root
        assert "回到右下角" not in root          # 收进分组子菜单
    finally:
        shell._delete_runtime_marker()


# ---------------------------------------------------------------- 3. 显式清单
def test_legacy_template_missing_entries_all_present(tmp_path):
    shell, _instance, _config = _make_overlay(tmp_path, template="legacy")
    try:
        menu = build_sprite_full_menu(shell)
        labels = _all_labels(menu)
        for label in REQUIRED_LABELS:
            assert label in labels, f"legacy 模板缺项：{label}"
        # overlay 侧保留的、legacy.py 没有的三个入口（删掉就是实机可见回退）
        for label in ("肥鱼设置", "隐藏肥鱼"):
            assert label in labels, f"legacy 模板缺项：{label}"
    finally:
        shell._delete_runtime_marker()


def test_modern_template_exposes_same_capabilities(tmp_path):
    shell, _instance, _config = _make_overlay(tmp_path, template="modern")
    try:
        menu = build_sprite_full_menu(shell)
        labels = _all_labels(menu)
        for label in ("AI 对话", "播放动画", "切换角色", "播放速率", "大小",
                      "拖动物理", "边缘探头", "黄金回旋", "肥鱼设置"):
            assert label in labels, f"modern 模板缺项：{label}"
        controls = _find(menu, "肥鱼控制").menu()
        assert _find(controls, "生小肥鱼") is not None
        assert "工具与帮助" not in labels and "快捷启动" not in labels and "GitHub 项目页" not in labels
    finally:
        shell._delete_runtime_marker()


# ---------------------------------------------------------------- 4. 聊天门
def test_chat_gated_entries_follow_chat_availability(tmp_path):
    shell, _instance, _config = _make_overlay(tmp_path, template="legacy", chat=False)
    try:
        assert set(CHAT_GATED_LABELS).isdisjoint(_all_labels(build_sprite_full_menu(shell)))
    finally:
        shell._delete_runtime_marker()


def test_music_service_host_is_the_overlay_shell(tmp_path):
    shell, _instance, _config = _make_overlay(tmp_path, template="legacy")
    try:
        facade = SpriteMenuFacade(shell)
        controller = facade.install_music_lyric()
        assert controller is shell._music_lyric
        assert shell.install_music_lyric() is controller      # 幂等
        assert facade._music_lyric is controller
    finally:
        shell.shutdown_music_lyric()
        shell._delete_runtime_marker()


# ---------------------------------------------------------------- 6. 点击路由
def test_menu_routes_legacy_service_semantics(tmp_path, monkeypatch):
    """逐项点击路由：每项落到与 legacy 窗侧同一服务/同一配置键。"""
    shell, instance, config = _make_overlay(tmp_path, template="legacy")
    manager_calls: list[tuple] = []
    spin_calls: list[str] = []
    reopened: list = []
    try:
        shell.agent_link_manager = type("_M", (), {
            "set_enabled": lambda self, key, on: (
                manager_calls.append((key, on)), True)[1]})()
        monkeypatch.setattr(shell, "trigger_golden_spin",
                            lambda sprite=None: spin_calls.append(sprite))
        monkeypatch.setattr(shell.overlay, "reopen_context_menu",
                            lambda menu: reopened.append(menu))

        # Claude Code 联动默认开（2026-11-14）：先关上，下面才是「勾选 = 打开」
        config.set("agent_link", {**config.get("agent_link"), "claude": False})
        menu = build_sprite_full_menu(shell)
        # AI 对话 / AI 设置 → PetInstance（无聊天变体整条不显示）
        _find(menu, "AI 对话").trigger()
        _find(menu, "AI 设置").trigger()
        assert ("open_chat",) in instance.calls
        assert ("open_chat_settings",) in instance.calls
        # 黄金回旋 → 壳的 sprite 版旋转（作用对象 = 被点 sprite；主宠菜单 = 主 sprite）
        _find(menu, "黄金回旋").trigger()
        assert spin_calls == [shell.sprite]
        # 边缘探头 → config 键（探头世界每 tick 热读）；勾选动作 = toggled
        probe = _find(menu, "边缘探头")
        probe.setChecked(True)
        assert config.get("edge_probe_enabled") is True
        # 大小四档 → sprite scale setter + 主配置（主宠菜单：作用对象 = 主 sprite）
        size = _find(menu, "大小").menu()
        target = next(a for a in size.actions() if a.text().endswith("px"))
        target.trigger()
        px = int(target.text()[:-2])
        expected_scale = next(s for s in SCALE_STEPS
                              if int(round(CANVAS_W * s)) == px)
        assert abs(shell.sprite.scale - expected_scale) < 1e-9
        assert config.get("scale") == shell.sprite.scale
        # Agent 联动 → 共享 manager.set_enabled
        link_menu = _find(menu, "Agent 联动").menu()
        _find(link_menu, "Claude Code").setChecked(True)
        assert manager_calls == [("claude", True)]
        # 切换到新版菜单 → 配置 + 原地重开
        switch = _find(menu, "切换到新版菜单")
        switch.trigger()
        assert config.get("context_menu_template") == "modern"
        assert reopened == [menu]
    finally:
        shell._delete_runtime_marker()


def test_menu_agent_link_rolls_back_when_manager_refuses(tmp_path):
    """set_enabled 返回 False（拒绝授权）→ 菜单勾选态回滚（legacy 同语义）。"""
    shell, _instance, _config = _make_overlay(tmp_path, template="legacy")

    class _Refusing:
        def set_enabled(self, key, on):
            return False

    try:
        shell.agent_link_manager = _Refusing()
        facade = SpriteMenuFacade(shell)
        action = QAction("Claude Code")
        action.setCheckable(True)
        action.setChecked(True)
        facade.toggle_agent_link("claude", True, action)
        assert action.isChecked() is False
    finally:
        shell._delete_runtime_marker()


def test_menu_repair_item_goes_through_the_shared_manager(tmp_path):
    """联动开着但缺 hooks：菜单多出的修复项落到共享 manager 的 ``repair_hooks``（它负责弹同意框）。"""
    shell, _instance, config = _make_overlay(tmp_path, template="legacy")
    repaired: list[str] = []

    class _Manager:
        agent_names = {"claude": "Claude Code"}

        def hooks_missing(self, key):
            return ("Stop",) if key == "claude" else ()

        def repair_hooks(self, key):
            repaired.append(key)
            return True

    try:
        config.set("agent_link", {**config.get("agent_link"), "claude": True})
        shell.agent_link_manager = _Manager()
        facade = SpriteMenuFacade(shell)
        assert facade.agent_hooks_missing("claude") is True
        assert facade.agent_hooks_missing("claude_wsl") is False

        link_menu = _find(build_sprite_full_menu(shell), "Agent 联动").menu()
        labels = [a.text() for a in link_menu.actions()]
        link_menu.actions()[labels.index("Claude Code") + 1].trigger()
        assert repaired == ["claude"]

        shell.agent_link_manager = object()      # 没有这个能力的管理器（旧替身）：菜单照常
        assert SpriteMenuFacade(shell).agent_hooks_missing("claude") is False
    finally:
        shell._delete_runtime_marker()


def test_menu_exit_this_kept_for_multi_pet(tmp_path):
    shell, _instance, _config = _make_overlay(tmp_path, template="legacy")
    try:
        shell.spawn_pet()
        menu = build_sprite_full_menu(shell, shell._spawned[0])
        assert _find(menu, "退出这只") is not None
        labels = [a.text() for a in menu.actions()]
        assert labels.index("退出这只") < labels.index("退出")
    finally:
        shell.clear_spawned_pets()
        shell._delete_runtime_marker()


# ---------------------------------------------------------------- 7. 菜单关闭后派发
def test_close_on_trigger_commands_dispatch_after_menu_exec(tmp_path):
    """close_on_trigger 命令必须派发（此前 overlay 整类静默失效）。"""
    shell, _instance, _config = _make_overlay(tmp_path, template="modern")
    calls: list[str] = []

    class _Menu:
        _deferred_callbacks = [lambda: calls.append("hidden")]

        def exec(self, *_args):
            return None

    try:
        shell.overlay._full_menu_builder = lambda target: _Menu()
        shell.overlay._dispatch_deferred_menu_callbacks(_Menu())
        assert calls == []                       # 0ms 定时器：菜单关闭后派发
        app.processEvents()
        assert calls == ["hidden"]
    finally:
        shell._delete_runtime_marker()


def test_open_full_menu_at_rebuilds_menu_at_position(tmp_path, monkeypatch):
    """模板切换后的原位重开：同一位置、同一被点 sprite 重新建菜单。"""
    shell, _instance, _config = _make_overlay(tmp_path, template="legacy")
    from PySide6.QtCore import QPoint

    seen: list = []
    shell.sprite.bind_clip("idle1")
    shell.sprite._rebuild_pixmap()
    anchor = shell.overlay.mapToGlobal(shell.sprite.rect().center())

    class _Menu:
        def exec(self, pos):
            seen.append(("exec", QPoint(pos)))

        def close(self):
            seen.append(("close", None))

        def pos(self):
            return QPoint(anchor)

    try:
        target_sprite = shell.sprite
        shell.overlay._full_menu_builder = (
            lambda target: seen.append(("build", target)) or _Menu())
        shell.overlay.reopen_context_menu(_Menu())
        assert ("close", None) in seen
        # 重开走 10ms 定时器：轮询状态 + 宽预算（不赌固定 sleep）
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            app.processEvents()
            if any(item[0] == "build" for item in seen):
                break
            time.sleep(0.005)
        builds = [item for item in seen if item[0] == "build"]
        assert builds and builds[0][1] is target_sprite
        assert any(item[0] == "exec" for item in seen)
    finally:
        shell._delete_runtime_marker()


def test_close_on_trigger_action_defers_then_dispatches(tmp_path, monkeypatch):
    """真实弹出菜单里点 close_on_trigger 条目：命令被挂起 → 关闭后派发。

    这条锁的是 overlay 此前整类静默失效的缺陷（defer_menu_callback 挂了却没人
    派发）；直接走 QMenu.popup() + action.trigger()，不 mock 挂起机制。
    """
    from PySide6.QtCore import QPoint

    shell, _instance, _config = _make_overlay(tmp_path, template="legacy")
    hidden: list[bool] = []
    try:
        monkeypatch.setattr(shell, "set_pet_visible",
                            lambda visible: hidden.append(visible))
        menu = build_sprite_full_menu(shell)
        action = _find(menu, "隐藏肥鱼")
        assert action.property("closeOnTrigger") is True
        menu.popup(QPoint(20, 20))
        app.processEvents()
        assert menu.isVisible(), "offscreen 下 popup 必须真的可见（否则测不到挂起）"
        action.trigger()
        assert hidden == [], "菜单可见时命令必须挂起（deferred），不能同步执行"
        shell.overlay._dispatch_deferred_menu_callbacks(menu)
        app.processEvents()
        assert hidden == [False]
        menu.close()
    finally:
        shell._delete_runtime_marker()


# ---------------------------------------------------------------- 8. 菜单入口的服务等价物
def test_golden_spin_rotates_once_and_restores(tmp_path):
    """「黄金回旋」→ sprite 整帧旋转一圈（golden_spin 常量 + 缓动）。"""
    shell, _instance, _config = _make_overlay(tmp_path, template="legacy")
    try:
        sprite = shell.sprite
        shell.trigger_golden_spin()
        assert shell._golden_spin_timer is not None
        assert shell._golden_spin_timer.isActive()
        assert sprite.throw_rotation == 0.0
        # 中途：缓动后应落在 (0, -360) 之间（逆时针）
        shell._golden_spin_started = time.monotonic() - 0.2
        shell._advance_golden_spin()
        assert -360.0 < sprite.throw_rotation < 0.0
        # 超过单圈时长：停表 + 回正
        shell._golden_spin_started = time.monotonic() - 1.0
        shell._advance_golden_spin()
        assert not shell._golden_spin_timer.isActive()
        assert sprite.throw_rotation == 0.0
    finally:
        shell._delete_runtime_marker()


def test_golden_spin_skips_while_throw_egg_active(tmp_path):
    """探头/彩蛋在跑时不叠加旋转（PetWindow「探头激活时不叠加」同纪律）。"""
    shell, _instance, _config = _make_overlay(tmp_path, template="legacy")

    class _BusyEgg:
        active = True

    try:
        shell._throw_egg = _BusyEgg()
        shell.trigger_golden_spin()
        assert shell._golden_spin_timer is None or not shell._golden_spin_timer.isActive()
    finally:
        shell._delete_runtime_marker()


def test_music_lyric_host_degrades_without_config(tmp_path):
    """歌词宿主默认不装（配置关）→ 不起轮询线程；开启后可幂等装上。"""
    shell, _instance, config = _make_overlay(tmp_path, template="legacy")
    try:
        shell.sync_music_lyric()
        assert shell._music_lyric is None
        config.set("music_lyric_enabled", True)
        shell.sync_music_lyric()
        assert shell._music_lyric is not None
        shell.shutdown_music_lyric()
    finally:
        shell._delete_runtime_marker()
