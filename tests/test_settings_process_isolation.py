# -*- coding: utf-8 -*-
"""设置页进程隔离（PostMerge P1）聚焦测试。

覆盖规格里的六件事：
1. --settings 入口分流（免 pet.app、standalone 标志、单实例锁）；
2. standalone 保存前 reload 合并（不覆盖主进程中途改的盘）；
3. config 目录 watcher 触发应用链；
4. 主进程单实例锁（已持有不再拉起）与 startDetached 失败回退进程内；
5. 独立设置进程存活期气泡抑制；
6. standalone 试听接线 / 无 parent 时的 runtime 避让。

时序纪律：watcher 测试用「有界轮询 + processEvents」而不是固定 sleep 猜时序
（CI runner 是本地数倍慢，见 AGENTS.md 的 CI cost discipline）。
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from unittest import mock

from PySide6.QtCore import QEvent, QEventLoop, QLockFile, QRect, QTimer
from PySide6.QtWidgets import QApplication, QDialog

from pet import config as config_mod
from pet import slot_manager as slot_manager_mod
from pet.app import AppShell, PetInstance
from pet.config import Config


def _qapp() -> QApplication:
    return QApplication.instance() or QApplication([])


def _bare_shell(config: Config) -> AppShell:
    """最小 AppShell 桩（__new__ 绕过完整初始化，只接设置进程/监视链路）。"""
    shell = AppShell.__new__(AppShell)
    shell.config = config
    shell.instance = mock.Mock()
    shell._overlay_shell = None
    shell._settings_child_active = False
    shell._settings_launch_at = 0.0
    shell._config_watcher = None
    shell._config_reload_timer = None
    shell._settings_watch_timer = None
    return shell


# ---------------------------------------------------------------- 1. 入口分流

def test_main_routes_settings_flag_to_settings_process(monkeypatch):
    """`python -m pet --settings` 走独立设置进程分支。"""
    import pet.__main__ as entry

    calls = []
    monkeypatch.setattr(entry, "_run_settings", lambda: calls.append(1) or 0)
    monkeypatch.setattr(sys, "argv", ["pet", "--settings"])
    assert entry._main() == 0
    assert calls == [1]


def test_settings_instance_id_parsing():
    """--instance 解析（多窗场景主进程显式传参用）。"""
    import pet.__main__ as entry

    assert entry._settings_instance_id(["pet", "--settings"]) == ""
    assert entry._settings_instance_id(["pet", "--settings", "--instance", "slot-2"]) == "slot-2"
    assert entry._settings_instance_id(["pet", "--settings", "--instance"]) == ""


class _AutoCloseDialog(QDialog):
    """假对话框：show() 后立刻让事件循环退出（避免测试真阻塞）。"""

    captured: dict = {}

    def __init__(self, config, parent=None, *, include_ai=True, standalone=False):
        super().__init__(parent)
        type(self).captured = {
            "config": config,
            "parent": parent,
            "include_ai": include_ai,
            "standalone": standalone,
        }

    def show(self) -> None:  # noqa: N802 - Qt API
        super().show()
        app = QApplication.instance()
        if app is not None:
            QTimer.singleShot(0, app.quit)


def _run_settings_here(config: Config) -> int:
    """在测试进程里跑一遍设置进程的主体，跑完把共用的 QApplication 恢复原样。

    ``app.quit()`` 关掉最后一个窗口时，Qt 会再排一个 Quit 事件，而这时 ``exec()`` 已经要返回了。真的设置进程
    跟着就结束，没有影响；测试进程还活着，之后谁 ``processEvents()`` 一下就会执行它，把主线程标成「已退出」，
    从此每个 ``QEventLoop.exec()`` 都立刻返回 -1（2026-12-28：CI 单进程跑全量时 test_waiting_callout 因此失败）。
    """
    import pet.__main__ as entry

    app = _qapp()
    previous = app.quitOnLastWindowClosed()
    try:
        return entry._run_settings(config)
    finally:
        app.setQuitOnLastWindowClosed(previous)
        app.removePostedEvents(app, QEvent.Type.Quit.value)


def test_exec_settings_builds_standalone_dialog(tmp_path, monkeypatch):
    """--settings 主体：parent=None + standalone=True，退出时释放 settings.lock。"""
    import pet.modern_settings_dialog as settings_mod

    monkeypatch.setattr(settings_mod, "ModernSettingsDialog", _AutoCloseDialog)
    _AutoCloseDialog.captured = {}
    config = Config(base=tmp_path)
    assert _run_settings_here(config) == 0
    assert _AutoCloseDialog.captured["standalone"] is True
    assert _AutoCloseDialog.captured["parent"] is None
    assert _AutoCloseDialog.captured["include_ai"] is True
    # 锁文件用完即释放（QLockFile 解锁会删文件），主进程据此判定设置页已关闭
    assert not (config.dir / "settings.lock").exists()


def test_exec_settings_exits_when_another_settings_process_holds_lock(tmp_path, monkeypatch):
    """单实例：锁已被持有（另一个设置进程在跑）时不再开第二个对话框。"""
    import pet.__main__ as entry
    import pet.modern_settings_dialog as settings_mod

    config = Config(base=tmp_path)
    config.dir.mkdir(parents=True, exist_ok=True)
    held = QLockFile(str(config.dir / "settings.lock"))
    assert held.tryLock(0)
    created = []
    monkeypatch.setattr(settings_mod, "ModernSettingsDialog", lambda *a, **k: created.append(1))
    try:
        assert entry._exec_settings(_qapp(), config) == 0
    finally:
        held.unlock()
    assert created == []


def test_run_settings_disables_ai_page_without_chat_module(tmp_path, monkeypatch):
    """no-chat 打包变体（pet.chat 被 excludes）里 include_ai 必须回落 False。"""
    import pet.__main__ as entry
    import pet.modern_settings_dialog as settings_mod

    monkeypatch.setattr(settings_mod, "ModernSettingsDialog", _AutoCloseDialog)
    monkeypatch.setattr(entry, "_chat_available", lambda: False)
    _AutoCloseDialog.captured = {}
    assert _run_settings_here(Config(base=tmp_path)) == 0
    assert _AutoCloseDialog.captured["include_ai"] is False


def test_running_the_settings_body_here_leaves_event_loops_working(tmp_path, monkeypatch):
    """跑完之后，同一个进程里后面的测试还能等事件（见 ``_run_settings_here``）。"""
    import pet.modern_settings_dialog as settings_mod

    monkeypatch.setattr(settings_mod, "ModernSettingsDialog", _AutoCloseDialog)
    assert _run_settings_here(Config(base=tmp_path)) == 0
    _qapp().processEvents()
    loop = QEventLoop()
    QTimer.singleShot(0, lambda: loop.exit(7))
    assert loop.exec() == 7, "立刻返回 -1 = 主线程被标成「已退出」了"


# ------------------------------------------------- 2. standalone 保存前 reload

def test_standalone_save_merges_external_disk_change(tmp_path):
    """主进程中途改盘 → 设置页保存不覆盖该键（standalone 保存前 reload）。

    用设置页不暴露的 character_aliases 做探针：没有 reload 的话内存里的旧空值会把
    外部改动写回覆盖掉（回归点）。
    """
    from pet.modern_settings_dialog import ModernSettingsDialog

    _qapp()
    config = Config(base=tmp_path)
    assert config.get("character_aliases") == {}
    dialog = ModernSettingsDialog(config, include_ai=False, standalone=True)
    try:
        external = Config(base=tmp_path)
        external.set("character_aliases", {"shenshen": "探针"})
        assert external.save()
        assert dialog._write_config()
        assert config.get("character_aliases") == {"shenshen": "探针"}
        on_disk = json.loads(Path(config.path).read_text(encoding="utf-8"))
        assert on_disk["character_aliases"] == {"shenshen": "探针"}
    finally:
        dialog.deleteLater()


# ------------------------------------------------------------ 3. config watcher

def test_config_watcher_reloads_and_applies_external_change(tmp_path):
    """外部写 config.json → watcher 去抖后 reload 并触发应用链。"""
    app = _qapp()
    config = Config(base=tmp_path)
    shell = _bare_shell(config)
    shell._install_config_watcher()
    applied = []
    try:
        shell._apply_external_config_change = lambda: applied.append(1)
        external = Config(base=tmp_path)
        external.set("character_aliases", {"shenshen": "探针"})
        assert external.save()
        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline and not applied:
            app.processEvents()
            time.sleep(0.02)
        assert applied, "外部写盘后 watcher 未触发应用链"
        assert shell.config.get("character_aliases") == {"shenshen": "探针"}
    finally:
        shell._teardown_config_watcher()


def test_own_quiet_save_does_not_run_the_apply_chain(tmp_path):
    """本进程自己存的位置之类：不重读、不跑应用链；没存的改动也不会被重读冲掉。普通保存照旧跑一次。"""
    app = _qapp()
    config = Config(base=tmp_path)
    assert config.save()
    config.refresh_due = False
    shell = _bare_shell(config)
    shell._install_config_watcher()
    applied, reloads, handled = [], [], []
    real_reload = config.reload
    config.reload = lambda: reloads.append(1) or real_reload()
    shell._config_reload_timer.timeout.connect(lambda: handled.append(1))

    def pump_until(done) -> None:
        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline and not done():
            app.processEvents()
            time.sleep(0.02)
        assert done()

    def apply() -> None:
        config.refresh_due = False
        applied.append(1)

    try:
        shell._apply_external_config_change = apply
        config.get("dynamic_island")["x"] = 7
        assert config.save(refresh=False)
        config.set("playback_speed", 2.0)          # 改了还没存
        pump_until(lambda: handled)
        assert (applied, reloads) == ([], [])
        assert config.get("playback_speed") == 2.0
        assert config.save()
        pump_until(lambda: applied)
        assert (applied, reloads) == ([1], [])
    finally:
        shell._teardown_config_watcher()


def test_config_that_cannot_be_read_is_tried_again(tmp_path, monkeypatch):
    """设置进程存完、文件正被占着：记着再来，不能当成已经看过。"""
    app = _qapp()
    config = Config(base=tmp_path)
    assert config.save()
    shell = _bare_shell(config)
    shell._install_config_watcher()
    applied, blocked, real = [], [config.path], Path.read_bytes

    def read_bytes(self):
        if self in blocked:
            raise PermissionError(13, "in use", str(self))
        return real(self)

    monkeypatch.setattr(Path, "read_bytes", read_bytes)
    try:
        shell._apply_external_config_change = lambda: applied.append(1)
        config.path.write_text(json.dumps({"version": 4, "pet_opacity": 55}), encoding="utf-8")
        shell._on_config_change_debounced()
        assert applied == [] and shell._config_reload_timer.isActive()
        blocked.clear()
        shell._arm_config_reload(0)
        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline and not applied:
            app.processEvents()
            time.sleep(0.02)
        assert applied and config.get("pet_opacity") == 55
    finally:
        shell._teardown_config_watcher()


def test_config_watcher_ignores_unrelated_directory_churn(tmp_path):
    """目录里非 config.json 的变动不得触发应用链（basename 过滤）。"""
    app = _qapp()
    config = Config(base=tmp_path)
    config.dir.mkdir(parents=True, exist_ok=True)
    assert config.save()
    shell = _bare_shell(config)
    shell._install_config_watcher()
    applied = []
    try:
        shell._apply_external_config_change = lambda: applied.append(1)
        # 触发目录变动但不是 config.json：例如设置页锁文件的出现
        (config.dir / "settings.lock").write_text("x", encoding="utf-8")
        deadline = time.monotonic() + 1.5
        while time.monotonic() < deadline:
            app.processEvents()
            time.sleep(0.02)
        assert applied == []
    finally:
        shell._teardown_config_watcher()


def test_apply_external_config_change_reaches_the_overlay_and_the_instance(tmp_path, monkeypatch):
    """应用链：合成窗刷新设置，动画预热与聊天窗跟着同步。"""
    import pet.app as app_mod

    shell = _bare_shell(Config(base=tmp_path))
    shell._overlay_shell = mock.Mock()
    for name in ("_sync_dynamic_island", "_sync_todo_service", "_sync_chime_service"):
        setattr(shell, name, lambda: None)
    monkeypatch.setattr(app_mod, "_mac_set_dock_icon_visible", lambda *a, **k: None)
    shell._apply_external_config_change()
    shell._overlay_shell.refresh_settings.assert_called_once_with()
    shell.instance._sync_animation_prewarm.assert_called_once_with()
    shell.instance._refresh_chat_windows.assert_called_once_with()


# ------------------------------------------------------- 4. 单实例 / 降级回退

def test_open_settings_process_skips_when_lock_already_held(tmp_path):
    """主进程单实例：settings.lock 已被持有 → 不再拉起（日志路径）。"""
    config = Config(base=tmp_path)
    config.dir.mkdir(parents=True, exist_ok=True)
    shell = _bare_shell(config)
    launched = []
    shell._launch_settings_process = lambda instance=None: launched.append(1) or True
    held = QLockFile(str(config.dir / "settings.lock"))
    assert held.tryLock(0)
    try:
        assert shell.open_settings_process(object()) is True
    finally:
        held.unlock()
        shell._teardown_config_watcher()
    assert launched == []
    assert shell._settings_child_active is True


def test_open_settings_process_disabled_by_config(tmp_path):
    """settings_process_isolation=False → 完全走旧路径（不拉起、不装 watcher）。"""
    config = Config(base=tmp_path)
    config.set("settings_process_isolation", False)
    shell = _bare_shell(config)
    launched = []
    shell._launch_settings_process = lambda instance=None: launched.append(1) or True
    assert shell.open_settings_process(object()) is False
    assert launched == []
    assert shell._config_watcher is None


def test_open_modern_settings_falls_back_when_launch_fails(tmp_path, monkeypatch):
    """startDetached 失败 → 回退进程内对话框（功能绝不丢）。"""
    import pet.modern_settings_dialog as settings_mod

    _qapp()
    owner = PetInstance.__new__(PetInstance)
    owner.config = Config(base=tmp_path)
    owner.shell = AppShell.__new__(AppShell)
    owner.shell.enable_chat = True
    owner.shell.open_settings_process = lambda instance, page=None: False
    owner.shell._overlay_shell = mock.Mock()
    owner.modern_settings_dialog = None
    created = []
    monkeypatch.setattr(
        settings_mod, "ModernSettingsDialog",
        lambda *a, **k: created.append((a, k)) or mock.Mock(),
    )
    owner._present_dialog = lambda dialog, before_present=None: None
    owner.open_modern_settings()
    assert created, "拉起独立进程失败必须回退进程内对话框"
    args, kwargs = created[0]
    assert args[0] is owner.config and args[1] is owner.shell._overlay_shell.overlay
    assert kwargs.get("include_ai") is True


def test_open_modern_settings_does_not_build_inprocess_dialog_when_launched(tmp_path, monkeypatch):
    """拉起成功 → 不再构造进程内对话框。"""
    import pet.modern_settings_dialog as settings_mod

    _qapp()
    owner = PetInstance.__new__(PetInstance)
    owner.config = Config(base=tmp_path)
    owner.shell = AppShell.__new__(AppShell)
    owner.shell.enable_chat = True
    owner.shell.open_settings_process = lambda instance, page=None: True
    owner.shell._overlay_shell = mock.Mock()
    owner.modern_settings_dialog = None
    created = []
    monkeypatch.setattr(settings_mod, "ModernSettingsDialog", lambda *a, **k: created.append(1))
    owner.open_modern_settings()
    assert created == []
    assert owner.modern_settings_dialog is None


def test_launch_settings_process_uses_source_command(tmp_path, monkeypatch):
    """源码运行：python -m pet --settings（工作目录取仓库根）。"""
    import pet.app as app_mod

    shell = _bare_shell(Config(base=tmp_path))
    calls = []
    monkeypatch.setattr(app_mod.sys, "frozen", False, raising=False)
    from PySide6.QtCore import QProcess

    monkeypatch.setattr(
        QProcess, "startDetached",
        staticmethod(lambda program, arguments, workdir: calls.append((program, arguments, workdir)) or (True, 4242)),
    )
    assert shell._launch_settings_process() is True
    program, arguments, workdir = calls[0]
    assert program == sys.executable
    assert arguments == ["-m", "pet", "--settings"]
    assert Path(workdir) == Path(app_mod.__file__).resolve().parent.parent


def test_launch_settings_process_failure_is_reported(tmp_path, monkeypatch):
    """startDetached 返回失败 → _launch_settings_process 返回 False（触发回退）。"""
    import pet.app as app_mod
    from PySide6.QtCore import QProcess

    shell = _bare_shell(Config(base=tmp_path))
    monkeypatch.setattr(app_mod.sys, "frozen", False, raising=False)
    monkeypatch.setattr(
        QProcess, "startDetached",
        staticmethod(lambda program, arguments, workdir: (False, 0)),
    )
    assert shell._launch_settings_process() is False


# ------------------------------------------------------------- 5. 气泡抑制

def test_bubble_suppressed_while_external_settings_process_runs(tmp_path):
    """独立设置进程存活期抑制气泡；锁释放后恢复。"""
    owner = PetInstance.__new__(PetInstance)
    owner.config = Config(base=tmp_path)
    owner.shell = AppShell.__new__(AppShell)
    owner.shell._settings_child_active = True
    owner.modern_settings_dialog = None
    calls = []
    owner.shell._overlay_shell = mock.Mock()
    owner.shell._overlay_shell.set_bubble_suppressed = lambda value: calls.append(value)
    owner._update_bubble_suppression_for_settings()
    assert calls == [True]
    owner.shell._settings_child_active = False
    owner._update_bubble_suppression_for_settings()
    assert calls == [True, False]


def test_poll_settings_process_clears_suppression_after_child_exit(tmp_path):
    """轮询兜底：锁文件消失（设置进程退出）→ 解除存活标记与抑制。"""
    config = Config(base=tmp_path)
    shell = _bare_shell(config)
    owner = PetInstance.__new__(PetInstance)
    owner.config = config
    owner.shell = shell
    owner.modern_settings_dialog = None
    suppressed = []
    shell._overlay_shell = mock.Mock()
    shell._overlay_shell.set_bubble_suppressed = lambda value: suppressed.append(value)
    shell.instance = owner
    shell._install_config_watcher()
    try:
        shell._mark_settings_child(True)
        assert shell._settings_child_active is True
        assert suppressed == [True]
        # 子进程"刚启动"窗口内不误判（锁还没建好）
        shell._settings_launch_at = time.monotonic()
        shell._poll_settings_process()
        assert shell._settings_child_active is True
        # 启动窗口过后锁仍不存在 → 判定子进程已退出，解除抑制
        shell._settings_launch_at = time.monotonic() - 10.0
        shell._poll_settings_process()
        assert shell._settings_child_active is False
        assert suppressed == [True, False]
    finally:
        shell._teardown_config_watcher()


def test_modern_settings_finished_delegates_to_shell_apply_chain(tmp_path):
    """ finished 走 AppShell._apply_external_config_change。"""
    _qapp()
    owner = PetInstance.__new__(PetInstance)
    owner.shell = AppShell.__new__(AppShell)
    calls = []
    owner.shell._apply_external_config_change = lambda: calls.append(1)
    owner.modern_settings_dialog = object()
    owner.config = Config(base=tmp_path)
    owner.win = None
    PetInstance._modern_settings_finished(owner, 0)
    assert calls == [1]
    assert owner.modern_settings_dialog is None


# ------------------------------------------- 6. standalone 试听 / runtime 避让

def test_the_settings_process_no_longer_hosts_a_local_audio_channel(tmp_path):
    """语音报时搬到配置全景后（2026-12-20），试听由主进程办：设置进程里不再有本地音频宿主。"""
    import sys

    import pet.modern_settings_dialog as settings_mod
    import pet.settings_standalone as standalone_mod

    _qapp()
    dialog = settings_mod.ModernSettingsDialog(Config(base=tmp_path), include_ai=False, standalone=True)
    try:
        assert dialog.standalone is True
        assert not hasattr(dialog, "_standalone_host")
        assert not hasattr(dialog, "voice_chime_page")
        for gone in ("preview_voice_chime", "install_standalone_hooks", "show_transient_notice"):
            assert not hasattr(standalone_mod, gone), gone
        assert callable(standalone_mod.standalone_pet_geometry)
    finally:
        dialog.deleteLater()
    probe = ("import sys; from PySide6.QtWidgets import QApplication; app = QApplication([]); "
             "from pet.config import Config; from pet.modern_settings_dialog import ModernSettingsDialog; "
             f"d = ModernSettingsDialog(Config(base=r'{tmp_path / 'probe'}'), include_ai=False, standalone=True); "
             "print(sorted(m for m in sys.modules if m in ('pet.voice_chime_service', 'pet.app')))")
    import os
    import subprocess

    done = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, encoding="utf-8", errors="replace",
                          cwd=Path(__file__).resolve().parents[1], env={**os.environ, "QT_QPA_PLATFORM": "offscreen"})
    assert done.returncode == 0 and done.stdout.strip().splitlines()[-1] == "[]", done.stdout[-300:] + done.stderr[-600:]


def test_standalone_runtime_marker_drives_move_away(tmp_path):
    """无 parent 时按 runtime 状态文件避让肥鱼位置。"""
    from pet.modern_settings_dialog import ModernSettingsDialog

    _qapp()
    config = Config(base=tmp_path)
    config.dir.mkdir(parents=True, exist_ok=True)
    slot_manager_mod.write_runtime_marker(config.dir, "", 111, 222, 200, 300)
    dialog = ModernSettingsDialog(config, include_ai=False, standalone=True)
    moved = []
    dialog._move_away_from = lambda rect: moved.append(rect)
    try:
        dialog.move_away_from_pet()
        assert moved == [QRect(111, 222, 200, 300)]
    finally:
        dialog.deleteLater()


def test_standalone_move_away_without_marker_does_not_crash(tmp_path):
    """读不到 runtime 状态文件时保持默认位置，不许崩。"""
    from pet.modern_settings_dialog import ModernSettingsDialog

    _qapp()
    dialog = ModernSettingsDialog(Config(base=tmp_path), include_ai=False, standalone=True)
    moved = []
    dialog._move_away_from = lambda rect: moved.append(rect)
    try:
        dialog.move_away_from_pet()  # 不抛
        assert dialog._positioned_away is True
        assert moved == []
    finally:
        dialog.deleteLater()


def test_standalone_geometry_ignores_dead_process_markers(tmp_path):
    """死者留下的 runtime 标记不算肥鱼位置（返回 None）。"""
    import pet.settings_standalone as standalone_mod

    config = Config(base=tmp_path)
    config.dir.mkdir(parents=True, exist_ok=True)
    marker = config.dir / "pet-runtime-v2-999999-slot-0.json"
    marker.write_text(
        json.dumps({"pid": 999999, "x": 1, "y": 2, "w": 30, "h": 40}),
        encoding="utf-8",
    )
    # pid 999999 必然不存活（Windows 上上限远低于该值；POSIX 同理）
    assert standalone_mod.standalone_pet_geometry(config) is None


# ------------------------------------------------------------ 配置键契约

def test_settings_process_isolation_default_true_and_normalized(tmp_path):
    """默认 True；脏值字符串 "false" 必须归一为 False（bool("false") 陷阱）。"""
    assert Config(base=tmp_path / "fresh").get("settings_process_isolation") is True
    cfg_dir = tmp_path / config_mod.APP_DIR_NAME
    cfg_dir.mkdir(parents=True, exist_ok=True)
    (cfg_dir / "config.json").write_text(
        json.dumps({"version": 4, "settings_process_isolation": "false"}),
        encoding="utf-8",
    )
    assert Config(base=tmp_path).get("settings_process_isolation") is False


def test_settings_process_isolation_survives_reload(tmp_path):
    """reload 白名单必须认这个键（否则外部写盘会被内存旧值盖回去）。"""
    config = Config(base=tmp_path)
    external = Config(base=tmp_path)
    external.set("settings_process_isolation", False)
    assert external.save()
    config.reload()
    assert config.get("settings_process_isolation") is False


def test_settings_standalone_module_does_not_import_heavy_modules():
    """pet.settings_standalone 任何一层都不得 import voice_chime_service / pet.app。

    以前试听的本地宿主允许在函数里惰性 import 它们；宿主删了以后（试听搬到主进程），这个模块里一行都不该再有。
    """
    path = Path(__file__).resolve().parents[1] / "pet" / "settings_standalone.py"
    for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        stripped = line.strip()
        if not (stripped.startswith("import ") or stripped.startswith("from ")):
            continue
        for heavy in ("voice_chime_service", "pet.app", ".app "):
            assert heavy not in stripped, f"settings_standalone.py:{lineno} import 回潮：{stripped}"


# ------------------------------------------------- 7. D12「退出子肥鱼」指令分流

def _clear_dialog(config):
    """standalone 设置页= 独立设置进程形态。"""
    from pet.modern_settings_dialog import ModernSettingsDialog

    _qapp()
    return ModernSettingsDialog(config, include_ai=False, standalone=True)


def test_clear_spawned_pets_write_failure_is_not_fatal(tmp_path, monkeypatch, caplog):
    """指令写失败（只读盘/占位文件）：留日志、不抛、不误回退杀进程。"""

    from pet import overlay_settings_command as cmd

    config = Config(base=tmp_path)
    dialog = _clear_dialog(config)
    monkeypatch.setattr(cmd, "write_command", lambda *a, **k: False)
    try:
        dialog._on_clear_spawned_pets()          # 不抛
    finally:
        dialog.deleteLater()


def test_clear_spawned_pets_chain_consumed_by_overlay_shell(tmp_path, monkeypatch):
    """全链：设置页写指令 → OverlayShell 消费 → 子肥鱼真的退出（无真进程）。"""
    import tests.test_overlay_window_capabilities as cap
    import tests.test_sprite_menu_facade as fac
    from pet import overlay_settings_command as cmd
    from pet.overlay_shell import OverlayShell
    from pet.pet_sprite import PetSprite

    from pet.config import Config as RealConfig

    config = RealConfig(base=tmp_path)
    instance = cap.CapInstance(config)
    screen = cap.FakeScreen((0, 0, 1920, 1080), (0, 0, 1920, 1040))
    shell = OverlayShell(
        QApplication.instance() or QApplication([]), instance, screen=screen,
        sprite_factory=lambda lib, pos, scale: PetSprite(lib, pos=pos, scale=scale))
    shell.lib = fac.RichLibrary()
    shell.sprite.library = shell.lib
    shell._create_main_library = lambda: fac.RichLibrary()
    dialog = _clear_dialog(config)
    try:
        shell.spawn_pet()
        assert len(shell._spawned) == 1
        dialog._on_clear_spawned_pets()              # 设置进程侧：只写文件
        assert len(shell._spawned) == 1
        shell._consume_settings_command()            # 主进程侧：消费
        assert shell._spawned == []
        assert not cmd.command_path(config.dir).exists()
    finally:
        dialog.deleteLater()
        shell._teardown_settings_command_watch()
        shell._delete_runtime_marker()


# ---------------------------------------------------------------- 重启前就开着的设置窗口（M3：设置一组一组搬到配置全景）

def test_a_settings_window_left_open_across_a_restart_gets_a_warning(tmp_path):
    """重启肥鱼（多半是升级）时开着的设置窗口还跑着旧代码，里面可能还有已经搬到配置全景的那几组；
    它一保存就把页面上改的值盖回去。主进程起来时发现它在，提醒一句关掉重开。"""
    config = Config(base=tmp_path)
    shell = _bare_shell(config)
    shown = []
    shell.system_notify = lambda title, text: shown.append((title, text))
    shell._warn_settings_window_from_before()
    assert shown == []                                                  # 没开着：不吭声
    config.dir.mkdir(parents=True, exist_ok=True)
    held = QLockFile(str(config.dir / "settings.lock"))
    assert held.tryLock(0)
    try:
        shell._warn_settings_window_from_before()
        assert len(shown) == 1 and "重新打开" in shown[0][1]
    finally:
        held.unlock()


def test_the_warning_respects_the_notification_switch(tmp_path):
    config = Config(base=tmp_path)
    config.set("system_notifications_enabled", False)
    shell = _bare_shell(config)
    shown = []
    shell.system_notify = lambda title, text: shown.append(text)
    config.dir.mkdir(parents=True, exist_ok=True)
    held = QLockFile(str(config.dir / "settings.lock"))
    assert held.tryLock(0)
    try:
        shell._warn_settings_window_from_before()
        assert shown == []
    finally:
        held.unlock()


def test_settings_process_page_deep_link_is_passed(tmp_path, monkeypatch):
    """设置页深链：``open_settings_process(page=…)`` 把要翻到的页交给设置进程。"""
    from pet.app import AppShell
    from pet.config import Config

    shell = AppShell.__new__(AppShell)
    shell.config = Config(tmp_path)
    shell._settings_process_running = lambda: False
    shell._settings_launch_pending = lambda: False
    shell._install_config_watcher = lambda: None
    shell._mark_settings_child = lambda active: None
    calls = []
    monkeypatch.setattr(
        shell,
        "_launch_settings_process",
        lambda instance=None, *, page=None: calls.append((instance, page)) or True,
    )
    instance = object()
    assert shell.open_settings_process(instance, page="语音") is True
    assert calls == [(instance, "语音")]
