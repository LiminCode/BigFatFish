# -*- coding: utf-8 -*-
"""pytest 全局夹具。

1) 全局测试静音：跑测试时不许真实发声。
   play_sound 的取证日志照常记录（测试仍可断言"调用了播放"），但
   QSoundEffect/QMediaPlayer 的 play 被替换为空操作——测试套件在任何
   机器上跑都不应该让喇叭出声。

2) 无人值守环境（CI/自动化）下，模态 QMessageBox 弹窗会永久阻塞或直接崩溃
   （Fatal: Aborted）。设置对话框（如 modern_settings_dialog）保存开机自启失败时会弹模态
   QMessageBox.warning，所有调用 _save() 的测试在 CI 上都会因此卡死
   （定位手段：pytest -o timeout_method=thread --timeout=90 可 dump 出
   卡住的线程堆栈）。这里用 autouse fixture 全局把 QMessageBox 的静态弹窗
   方法替换为 no-op——任何测试都不会因模态弹窗卡死。需要断言弹窗行为的
   测试可自行 monkeypatch.setattr 覆盖。

   收窄（批 6-8a）：warning/information/critical/about 的返回值在产品代码中
   无分支用途，保持 no-op 即可；question() 是分支型 API，返回 None 不是合法
   StandardButton、会改变调用方分支语义，因此默认返回 StandardButton.No
   （安全拒绝，等同用户点“否”）。需要 Yes/No 特定答案的测试必须局部
   monkeypatch（test_agent_link / test_proactive 已如此）。
"""

import sys

import pytest


@pytest.fixture(autouse=True)
def _mute_qt_audio(monkeypatch):
    try:
        from PySide6.QtMultimedia import QMediaPlayer, QSoundEffect
    except Exception:
        return
    monkeypatch.setattr(QSoundEffect, "play", lambda self: None)
    monkeypatch.setattr(QMediaPlayer, "play", lambda self: None)
    # 阻止 QSoundEffect 真正异步加载音频源：headless CI 上即使不 play，
    # setSource 后的异步加载与 processEvents 也可能在 QtMultimedia 后端触发
    # 原生 access violation。把 status 直接置 Ready 也让预热等待循环零泵事件。
    monkeypatch.setattr(QSoundEffect, "setSource", lambda self, source: None)
    monkeypatch.setattr(QSoundEffect, "status", lambda self: QSoundEffect.Status.Ready)
    # Windows headless 上 WAV 之外的音效预热会启动真实 QAudioDecoder 异步解码，
    # 其 processEvents 等待循环可能原生崩溃（macOS/Linux 无此现象）。此全局
    # 打桩只作用于 Windows，避免影响其它平台 QtMultimedia 退出时的析构顺序。
    if sys.platform == "win32":
        # 测试如需验证音效逻辑，应像 test_click_sound 一样局部替换
        # click_sound._pool.qt_multimedia_classes 为假类。
        try:
            from pet import click_sound as _click_sound_mod
        except Exception:
            return
        monkeypatch.setattr(_click_sound_mod._pool, "qt_multimedia_classes", lambda: None)


@pytest.fixture(autouse=True)
def _mute_winmm_audio(monkeypatch):
    """winmm 直放后端在测试里必须"不可用"（对齐 _mute_qt_audio 的口径）。

    pet/sound_winmm.py 是真实触碰声卡的路径：不拦的话，"设置里点试听"这类
    用例会在跑测试时真的把 wav 交给 waveOut 发声，还会在无人值守 runner 上
    打开真实音频设备。默认把默认后端置为不可用，产品代码因此走与改动前
    逐位一致的 Qt 路径；要验证 winmm 语义的用例自行注入替身后端
    （tests/test_winmm_sound.py 用 _new_winmm_pool / WinmmSoundPool(api=...)）。
    """
    try:
        from pet import sound_winmm
    except Exception:
        return
    monkeypatch.setattr(sound_winmm, "default_api", lambda: None)


@pytest.fixture(autouse=True)
def _no_modal_message_boxes(monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    # 纯防卡桩：warning/information/critical/about 的返回值无分支用途，统一 no-op。
    for method in ("warning", "information", "critical", "about"):
        monkeypatch.setattr(QMessageBox, method, staticmethod(lambda *a, **k: None))
    # question() 是分支型 API（调用方按返回值走 Yes/No 分支，如 pet/agent_link.py
    # set_enabled），返回 None 不是合法 StandardButton、会改变分支语义。这里默认
    # 返回 StandardButton.No（安全拒绝，等同用户点“否”）；需要 Yes/No 特定答案的
    # 测试必须局部 monkeypatch（test_agent_link / test_proactive 已如此）。
    monkeypatch.setattr(
        QMessageBox,
        "question",
        staticmethod(lambda *a, **k: QMessageBox.StandardButton.No),
    )


@pytest.fixture(autouse=True)
def _no_real_dsh_profile_write(monkeypatch):
    """禁止测试触发对**真实** ~/.dsh/profiles 的桥接 link 自检。

    产品在启动路径会自检桥接 link（陈旧则跑 `pnpm add` 刷成当前构建，见
    DshMonitor.schedule_link_refresh_check）；测试若启用 dsh 联动又没打桩，
    那个后台线程会读到开发者/CI 机器上的真实 profile 并真的执行 pnpm，
    改写用户配置——测试绝对不许有这种副作用。这里只拦"起真线程"这一步，
    自检逻辑本身仍可测（用例自行注入 spawn，或直接调 refresh_stale_bridge_links）。
    """
    try:
        from pet.agent_link import DshMonitor
    except Exception:
        return
    monkeypatch.setattr(
        DshMonitor, "_spawn_link_check", staticmethod(lambda target: None),
    )


@pytest.fixture(autouse=True)
def _no_real_api_key_probe(monkeypatch):
    """灵动岛的 API 体检（pet/api_key_monitor.py）在测试里绝不真的联网。

    建岛就会排一次体检；默认 probe 走设置页「测试连接」那条路径，会向配置里的
    对话端点发请求。这里把默认 probe 换成不联网的替身，要测体检语义的用例自行注入
    probe（test_api_key_monitor.py）。
    """
    try:
        from pet import api_key_monitor
    except Exception:
        return
    monkeypatch.setattr(api_key_monitor, "_default_probe", lambda provider: (True, "测试替身：不联网"))


@pytest.fixture(autouse=True)
def _no_real_usage_measurement(monkeypatch):
    """灵动岛「今日用量」在测试里绝不真的去读 ``~/.claude`` 下的对话记录。

    默认的统计读的是开发者 / CI 机器上真实的 Claude Code 记录；这里换成恒为 0 的替身，
    要测统计本身的用例直接用 ``claude_usage.UsageMeter``（test_claude_usage.py，喂临时目录）。
    """
    try:
        from pet import claude_usage, claude_usage_monitor
    except Exception:
        return
    monkeypatch.setattr(claude_usage_monitor, "_default_measure", claude_usage.UsageTotals)


@pytest.fixture(autouse=True)
def _no_real_session_history_scan(monkeypatch, tmp_path):
    """「最近的对话」的回填在测试里绝不真的去读 ``~/.claude`` 或起 wsl.exe。

    建 overlay 壳就会排一次回填；默认扫描读的是开发者 / CI 机器上真实的 Claude Code
    对话记录。这里把服务的默认扫描换成空结果，要测扫描本身的用例直接调
    ``claude_session_history.scan_local``（test_claude_session_history.py，喂临时目录）。
    """
    # 真的 wsl.exe 一律不许起。很多函数把 ``claude_hooks.run_wsl`` 绑成默认 runner（换掉模块属性拦不住），
    # 漏打一个桩就会读写开发机发行版里真实的 ``~/.claude``：2026-11-14 一轮全量测试就这样把那边用户同意
    # 注入的 hooks 卸掉了。这里让它像「WSL 没有响应」一样失败（``run_wsl`` 折成非零返回码）；要测
    # ``run_wsl`` 本身的用例自己换掉 ``subprocess.run``。同样放在这个夹具里，不另加 autouse 夹具。
    import subprocess

    real_run = subprocess.run

    def _run_without_wsl(argv, *args, **kwargs):
        first = argv[0] if isinstance(argv, (list, tuple)) and argv else argv
        if str(first).replace("\\", "/").rsplit("/", 1)[-1].lower() in ("wsl.exe", "wsl"):
            raise OSError("tests must not start the real wsl.exe: inject a runner or stub subprocess.run")
        return real_run(argv, *args, **kwargs)

    monkeypatch.setattr(subprocess, "run", _run_without_wsl)
    try:
        from pet import session_history_service
    except Exception:
        return
    monkeypatch.setattr(session_history_service, "_default_scan_local", lambda **_kwargs: [])
    monkeypatch.setattr(session_history_service, "_default_scan_wsl", lambda **_kwargs: [])
    # 会话小鱼按本机运行清单（~/.claude/sessions）判断进程在不在：也换成空清单。放在这同一个
    # 夹具里，不另加 autouse 夹具（多加一个就会引出全量测试的潜伏原生崩溃）。
    try:
        from pet import overlay_shell
    except Exception:
        return
    monkeypatch.setattr(overlay_shell, "_local_run_list", lambda: {})
    monkeypatch.setattr(overlay_shell, "_local_run_list_names", lambda: {})
    # Claude Code 联动默认开：测试里建的管理器都会起监视器，同样不许认领真机清单上的会话
    from pet import agent_link
    monkeypatch.setattr(agent_link.ClaudeCodeMonitor, "ADOPT_FROM_REGISTRY", False)
    # 同理：管理器不许去读这台机器真实的 ~/.claude/settings.json 查 hooks 在不在
    # （要测这项检查的用例自己打开，见 test_claude_hooks_missing.py）
    monkeypatch.setattr(agent_link.AgentLinkManager, "CHECK_HOOKS_PRESENT", False)
    # 也不许写它：关联动时 2026-11-19 起会卸掉肥鱼装的 hooks（#84），真壳 / 真管理器的用例把 claude 关掉就会改写
    # 开发机上真实的 ~/.claude/settings.json（2026-11-20 凌晨跑 test_background_service_gates / test_harness_ownership
    # 就这样把本机 hooks 清掉了）。settings.json 的路径一律指到临时目录；要测装卸本身的用例自己再指到自己的文件。
    monkeypatch.setattr(agent_link.ClaudeCodeMonitor, "get_settings_path",
                        staticmethod(lambda: tmp_path / "claude-home" / "settings.json"))
    # Antigravity 的对话缺省就看：真壳用例不许去读开发机上真的那一份（读到了会凭空生出小鱼）。用例直接调 poll 来测
    from pet import antigravity_sessions, gemini_sessions

    monkeypatch.setattr(antigravity_sessions.AntigravitySessions, "start", lambda self: None)
    monkeypatch.setattr(gemini_sessions.GeminiSessions, "start", lambda self: None)


@pytest.fixture(autouse=True)
def _close_session_writers():
    """会话异步写盘（B8）：每个测试结束后关闭所有后台 writer，
    避免守护线程在 tmp_path 已清理后继续写盘（WinError 145 之类的 teardown 竞态）。"""
    yield
    try:
        from pet.chat import session_store
        session_store.reset_writers_for_tests()
    except Exception:
        pass


@pytest.fixture(autouse=True)
def _clear_click_sound_pool():
    """每测后清空点击音效池（测试债防线）。

    conftest 只静音了 play()，但设置保存等路径的 warm_click_sound_effects
    会真实创建 QSoundEffect/QMediaPlayer/QAudioOutput。这些 QtMultimedia
    原生对象跨测试累积后，在共享 QApplication 下随机 access violation /
    Fatal abort（全量套件崩溃点会漂移：click_sound 预热循环、气泡图片
    processEvents 均观测到）。每测后 clear() 复位原生对象缓存。
    """
    yield
    try:
        from pet import click_sound
        click_sound._pool.clear()
        click_sound._reset_caches_for_tests()
    except Exception:
        pass
    # 用例可能自建 winmm 池（替身后端也持句柄/可选 timer）：一并收口。
    try:
        from pet import sound_winmm
        sound_winmm._clear_live_pools_for_tests()
    except Exception:
        pass


@pytest.fixture(autouse=True)
def _close_qt_top_level_widgets():
    """在测试后收口仍存活的应用级后台资源与 collision IPC 会话。"""
    yield
    # 内存取证（DSPET_MEM_DEBUG）是进程级开关 + 常驻 ticker 线程：用例打开后
    # 不复位会让后续用例凭空多一条 60s 日志线（且 reader 登记表跨用例残留）。
    try:
        from pet import mem_debug as _mem_debug_mod
        _mem_debug_mod._reset_for_tests()
    except Exception:
        pass
    # webm_clip 的「会话结束」闸门是进程级 latch（issue #111）：测试里置位后
    # 不复位会让后续用例静默拒绝一切 reader 启动（报错点离真因很远）。
    try:
        from pet import webm_clip as _webm_clip_mod
        _webm_clip_mod._reset_session_ending_for_tests()
        # 首帧**跨库共享表**持有 QImage 强引用（同进程多库共用的首帧）：不逐用例
        # 清空会让上一个用例的首帧常驻到预算耗尽（内存噪声 + 命中计数被前序用例
        # 污染，用例断言随之不再自洽）。
        _webm_clip_mod.reset_first_frame_share()
    except Exception:
        pass
    # collision IPC：4.4b 随多进程多宠退役层删除——collision_ipc 会话不再存在，
    # 对应的 `_stop_live_sessions_for_tests` 收口一并移除。
    try:
        from pet.agent_link import AgentLinkManager, BaseAgentMonitor
        AgentLinkManager._shutdown_live_for_tests()
        BaseAgentMonitor._shutdown_live_for_tests()
    except Exception:
        pass
    # AppShell / 多窗共享子系统：待办服务的无主 QTimer 与共享全屏 watcher 的
    # timer/bridge 从 Qt C++ 侧强引用住整个 shell 对象图（Python gc 回收不掉），
    # 解释器退出 GC 才最终化 → 原生访问违规（test_single_process_shared 的
    # flag_on 族逐用例单独跑亦复现，崩溃点 "Garbage-collecting / no Python
    # frame"）。按同族防线逐对象停表 + 过继 QApplication。
    try:
        from pet.multi_window_shared import SharedSubsystems
        SharedSubsystems._shutdown_live_for_tests()
    except Exception:
        pass
    try:
        from pet.app import AppShell
        AppShell._shutdown_live_for_tests()
    except Exception:
        pass
    try:
        from pet.library import MovieLibrary
        MovieLibrary._shutdown_live_for_tests()
    except Exception:
        pass
    # OverlayShell：壳的 tick 驱动器/自言自语计时/监视器/配图加载线程/素材库
    # 全部要逐测试收口——否则它们漂过整个套件活到进程退出，撞上 Qt 对象树
    # 拆除就是原生段错误（macOS CI 3/3 同点复现 + Windows 本地 2/12 退出崩；
    # 崩点随套件进度漂移，与本防线的既有记录同族）。
    try:
        from pet.overlay_shell import OverlayShell
        OverlayShell._shutdown_live_for_tests()
    except Exception:
        pass
    # 销毁残留顶层窗口（QDialog/QWidget）：只用 deleteLater，绝不用 close()。
    # close() 会触发 closeEvent → _write_config → warm_click_sound_effects 的
    # 副作用（t4 曾因此崩溃）；deleteLater 走 DeferredDelete，Qt 安全销毁且不
    # 触发 closeEvent。清理掉泄漏的 C++ 对话框，避免其悬空事件在后续测试的
    # processEvents 引爆（崩溃点漂移、access violation）。
    # 逐对象定向派发自己排的 DeferredDelete，绝不调用共享 QApplication 的全局
    # processEvents()。全局冲刷会把其他测试遗留的排队事件（跨线程 queued 调用、
    # 历史 timer、别处排的删除任务）一并派发到正在销毁/已销毁的原生对象上，
    # 把历史 QObject 生命周期集中引爆在当前测试 —— 这正是全量套件偶发
    # 0xC0000005 access violation、且崩溃点随当前测试漂移的机制
    # （docs/troubleshooting.md「测试套件原生崩溃」：全局冲刷与
    # 进程级 sendPostedEvents 都已被否决；本轮崩溃点就是这里的 app.processEvents()）。
    try:
        import shiboken6
        from PySide6.QtCore import QCoreApplication, QEvent
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance()
        if app is not None:
            for widget in list(app.topLevelWidgets()):
                try:
                    if not shiboken6.isValid(widget):
                        continue  # C++ 侧已销毁的半死窗口：跳过
                    widget.deleteLater()
                    # 接收者定向：只处理这一个对象的 DeferredDelete，不触碰共享队列里
                    # 其他对象的删除任务与排队事件。
                    QCoreApplication.sendPostedEvents(widget, QEvent.Type.DeferredDelete)
                except RuntimeError:
                    pass
    except Exception:
        pass


@pytest.fixture(scope="session", autouse=True)
def _close_webm_readers_at_session_end():
    """session 结束强收口所有 webm reader（测试债 #2 防线）。

    全量套件偶发 Windows access violation 的根因是 webm_clip `_reader`
    线程/ffmpeg 进程在测试收尾时未死干净、与解释器进程退出竞态。本 fixture
    在所有测试 teardown 之后做有界收口，目标：套件结束时无 webm-reader-*
    线程存活。只做收口，不改产品代码行为。

    收口对象（两类都覆盖）：
    1. 孤儿注册表（_ORPHAN_REGISTRY.holders()）：模块级强引用持有所有
       「退役池非空」的 clip —— 对每个 clip 调公开 cleanup()；
    2. 仍存活的 webm-reader-* 线程（clip 从未 stop、不在注册表中）：从
       threading 枚举反向定位其 owner clip（reader 线程的 _target 是
       clip._reader 绑定方法，__self__ 即 clip），再调公开 cleanup()。

    每轮 cleanup 后 reap 注册表（有界 join，正常 terminate 后毫秒级退出），
    轮数只作病态场景兜底；仍有存活线程则告警（防线不因自身变红）。
    """
    yield
    import logging
    import threading

    logger = logging.getLogger("pytest.conftest.webm")
    try:
        from pet import webm_clip as webm_clip_mod

        registry = webm_clip_mod._ORPHAN_REGISTRY

        def _clips_with_live_readers():
            clips = set(registry.holders())
            for t in threading.enumerate():
                if t.is_alive() and t.name.startswith("webm-reader-"):
                    owner = getattr(getattr(t, "_target", None), "__self__", None)
                    if owner is not None:
                        clips.add(owner)
            return clips

        for _ in range(5):
            clips = _clips_with_live_readers()
            if not clips:
                break
            for clip in clips:
                try:
                    clip.cleanup()
                except Exception:
                    pass  # clip 已随 Qt C++ 侧销毁等：交由 GC/产品自身兜底
            registry.reap()
        survivors = [
            t.name for t in threading.enumerate()
            if t.is_alive() and t.name.startswith("webm-reader-")
        ]
        if survivors:
            logger.warning(
                "session 结束仍有 %d 个 webm reader 线程存活: %s",
                len(survivors), survivors,
            )
    except Exception:
        pass  # 防线 fixture：任何异常都不应让套件本身变红
    # 会话结束闸门是进程级 latch（issue #111）：在最靠后的收口点再复位一次，
    # 保证无论哪个用例置位过都不会串到后续用例（那会让 reader 静默拒绝启动，
    # 报错点离真因很远）。
    try:
        from pet import webm_clip as _webm_clip_mod
        _webm_clip_mod._reset_session_ending_for_tests()
    except Exception:
        pass
