# -*- coding: utf-8 -*-
"""闲置降帧（性能调研 §4.3）回归测试。

需求锁定：
- 用单调时钟记录最近一次交互；闲置超过阈值（默认 30s，可配置）且窗口可见
  时，动画按时间线隔帧呈现（24fps 素材 → 12fps 效果），动画时长不变；
- 任何交互（鼠标命中/点击/拖拽/菜单/键盘消费/联动事件）立刻回满帧率；
- Agent 联动忙碌（oc 在干活）视为活跃，不降帧；
- 隐藏/不可见维持现有全停语义，不降帧也不额外行为；
- 降帧必须按源时间线跳帧（elapsed time 算目标帧），不允许改播放速率让
  动画时间变慢/变快；帧号契约：frameChanged/currentFrameNumber 携带
  0-based 素材源时间线帧号（显示帧索引），与 1-based 播放计数分离，
  reader 队列满丢帧后显示帧索引仍锚定素材时间线（P1 复审）；
- 设置页开关默认关（灰度）。
- 批11 解码节流联动：闲置降帧激活时 WebMClip 消费端 interval ×divisor
  （消费速率减半）+ reader 入队由超时丢帧改为有界阻塞（背压不丢帧）——
  ffmpeg 解码速率随消费端联动下降到 ≈半帧率；节流比率可配（默认跟随
  IDLE_LOW_FPS_DIVISOR=2）；非闲置路径（divisor=1）行为逐位不变；
  帧号锚定语义在节流路径同样保持（显示帧索引 = 源时间线帧号）。
  全部用假时钟/计数断言，不用 sleep 计时。
"""
from __future__ import annotations

import queue

import pytest
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from pet.agent_link import AgentLinkManager
from pet.config import Config
from pet.modern_settings_dialog import ModernSettingsDialog
from pet.webm_clip import WebMClip
@pytest.fixture
def app():
    return QApplication.instance() or QApplication([])


class _FlakyQueue:
    """模拟 reader 有界队列：每隔 drop_every 次 put 抛 queue.Full（丢帧）。

    drop_every=0 表示永不丢帧。记录已交付项（reader 入队成功者）。
    """

    def __init__(self, drop_every: int):
        self._drop_every = drop_every
        self._puts = 0
        self.items = []

    def put(self, item, timeout=0):
        self._puts += 1
        if self._drop_every > 0 and self._puts % self._drop_every == 0:
            raise queue.Full
        self.items.append(item)


# ============================================================================
# 1. 配置：默认关、可持久化与归一化
# ============================================================================
class TestConfig:
    def test_defaults_off(self, tmp_path):
        cfg = Config(base=tmp_path)
        assert cfg.get("idle_low_fps_enabled") is False

    def test_round_trip(self, tmp_path):
        cfg = Config(base=tmp_path)
        cfg.set("idle_low_fps_enabled", True)
        cfg.save()
        reloaded = Config(base=tmp_path)
        assert reloaded.get("idle_low_fps_enabled") is True

    def test_string_bool_values_normalized(self, tmp_path):
        """字符串布尔（外部手改配置/旧版导出）按语义归一化（终审 P1-3）：
        bool("false") is True——配置层曾因此把 "false" 误归一为开。"""
        import json
        cfg = Config(base=tmp_path)
        cfg.path.parent.mkdir(parents=True, exist_ok=True)
        cfg.path.write_text(
            json.dumps({"version": 4, "idle_low_fps_enabled": "false"}),
            encoding="utf-8",
        )
        assert Config(base=tmp_path).get("idle_low_fps_enabled") is False
        cfg.path.write_text(
            json.dumps({"version": 4, "idle_low_fps_enabled": "true"}),
            encoding="utf-8",
        )
        assert Config(base=tmp_path).get("idle_low_fps_enabled") is True


# ============================================================================
# 3b. WebMClip 帧号契约：显示帧索引（0-based 源时间线）与播放计数（1-based）分离
# ============================================================================
class TestWebMClipFrameContract:
    """P1 复审：frameChanged/currentFrameNumber 携带素材源时间线 0-based 帧号，
    不是主线程消费序号；reader 队列满丢帧后源帧号照常推进。"""

    def test_stamp_source_indices_keeps_timeline_through_drops(self):
        # 队列满丢帧后，交付帧仍带素材源时间线 0-based 帧号——降帧相位
        # 锚定时间线而不是主线程消费序号（P1 复审）。
        q = _FlakyQueue(drop_every=2)
        WebMClip._stamp_source_indices(
            iter([b"f0", b"f1", b"f2", b"f3", b"f4", b"f5"]),
            q,
            lambda: False,
        )
        assert [item[0] for item in q.items] == [b"f0", b"f2", b"f4"]
        assert [item[1] for item in q.items] == [0, 2, 4]

    def test_stamp_source_indices_stops_when_stopped(self):
        q = _FlakyQueue(drop_every=0)  # 永不丢帧
        produced = {"n": 0}

        def frames():
            for i in range(20):
                produced["n"] += 1
                yield b"f%d" % i

        def is_stopped():
            return produced["n"] >= 3

        WebMClip._stamp_source_indices(frames(), q, is_stopped)
        # 停止检查在每轮循环顶部：第 3 帧产出时已停止，不再入队
        assert [item[1] for item in q.items] == [0, 1]

    def test_process_frame_emits_source_index_and_counts_playback(self, app, tmp_path):
        clip = WebMClip(str(tmp_path / "x.webm"))
        clip._w = 2
        clip._h = 2
        emitted = []
        clip.frameChanged.connect(emitted.append)
        try:
            clip._process_frame((bytes(16), 5))
            clip._process_frame((bytes(16), 6))
            clip._process_frame((bytes(16), 8))  # 源帧 7 被 reader 丢弃
            # frameChanged 携带素材源时间线 0-based 帧号（显示帧索引），
            # 不是主线程消费序号 1/2/3——丢帧后仍锚定素材时间线
            assert emitted == [5, 6, 8]
            assert clip.currentFrameNumber() == 8
            assert clip._frame_index == 3  # 播放计数 = 已消费帧数（1-based）
            assert clip.currentTimeSeconds() > 0
        finally:
            clip.cleanup()
            app.processEvents()

    def test_current_frame_number_is_source_index(self, app, tmp_path):
        clip = WebMClip(str(tmp_path / "x.webm"))
        clip._w = 2
        clip._h = 2
        try:
            assert clip.currentFrameNumber() == 0
            clip._process_frame((bytes(16), 42))
            # 显示帧索引与播放计数解耦：索引是源帧号 42，计数是 1
            assert clip.currentFrameNumber() == 42
            assert clip._frame_index == 1
        finally:
            clip.cleanup()
            app.processEvents()

    def test_jump_to_frame_resets_display_index(self, app, tmp_path):
        clip = WebMClip(str(tmp_path / "x.webm"))
        clip._w = 2
        clip._h = 2
        try:
            clip._first_image = QImage(2, 2, QImage.Format.Format_RGBA8888)
            clip._first_frame_done.set()
            clip._process_frame((bytes(16), 7))
            assert clip.currentFrameNumber() == 7
            clip.jumpToFrame(0)
            assert clip.currentFrameNumber() == 0
            assert clip._frame_index == 0
        finally:
            clip.cleanup()
            app.processEvents()


# ============================================================================
# 4. Agent 联动忙碌 = 活跃：不降帧
# ============================================================================
class TestAgentBusy:
    def test_any_busy_considers_running_monitors(self, tmp_path):
        cfg = Config(base=tmp_path)
        mgr = AgentLinkManager(None, cfg)
        assert mgr.any_busy() is False

        mon = mgr.monitors["opencode"]
        mon._running = True
        mgr._last_raw = {"opencode": "working"}
        assert mgr.any_busy() is True
        mgr._last_raw = {"opencode": "thinking"}
        assert mgr.any_busy() is True
        mgr._last_raw = {"opencode": "idle"}
        assert mgr.any_busy() is False

        # 已停用监视器的残留 busy 不计入（关掉联动 = 不再视为活跃）
        mon._running = False
        mgr._last_raw = {"opencode": "working"}
        assert mgr.any_busy() is False

# ============================================================================
# 5. 设置页开关（默认关）+ 保存即时生效
# ============================================================================
class TestSettings:
    def test_settings_toggle_round_trip(self, app, tmp_path):
        cfg_root = tmp_path / "appdata"
        cfg = Config(cfg_root)
        dialog = ModernSettingsDialog(cfg, include_ai=False)
        try:
            assert dialog.idle_low_fps_check.isChecked() is False  # 灰度默认关
            dialog.idle_low_fps_check.setChecked(True)
            ok = dialog._write_config()
            assert ok is True
        finally:
            dialog.deleteLater()
        reloaded = Config(cfg_root)
        assert reloaded.get("idle_low_fps_enabled") is True

# ============================================================================
# 6. 批11 解码节流：闲置降帧激活时消费/解码速率确实下降（假时钟/计数断言）
# ============================================================================
class TestPausedReader:
    """暂停期 reader 入队由超时丢帧改为有界阻塞（背压）——解码随之停步、帧不丢。"""

    def test_throttled_reader_blocks_never_drops(self):
        # 节流路径：队列满时 reader 有界重试同一帧（背压，不丢帧、不虚推进
        # 源帧号）——ffmpeg 解码速率随消费端联动下降的 reader 侧机制。
        attempts = {"n": 0}

        class _FullThenRoom:
            def __init__(self):
                self.items = []

            def put(self, item, timeout=0):
                attempts["n"] += 1
                if attempts["n"] < 3:
                    raise queue.Full  # 前两次队列满：必须阻塞重试同一帧
                self.items.append(item)

        q = _FullThenRoom()
        WebMClip._stamp_source_indices(
            iter([b"f0", b"f1"]), q, lambda: False, blocking=lambda: True,
        )
        # f0 试 3 次入队成功（前两次阻塞重试），f1 一次成功；源帧号连续
        assert [item[0] for item in q.items] == [b"f0", b"f1"]
        assert [item[1] for item in q.items] == [0, 1]
        assert attempts["n"] == 4

    def test_throttled_reader_stops_while_queue_full(self):
        # 队列恒满 + 收到停止信号：reader 必须尽快退出（不悬挂、不丢帧语义
        # 破坏）——停止检查夹在每次有界重试之间。
        class _AlwaysFull:
            def put(self, item, timeout=0):
                raise queue.Full

        checks = {"n": 0}

        def is_stopped():
            checks["n"] += 1
            return checks["n"] >= 3  # 首次 False 进入入队，随后停止

        WebMClip._stamp_source_indices(
            iter([b"f0"]), _AlwaysFull(), is_stopped, blocking=lambda: True,
        )
        assert checks["n"] >= 3  # 至少尝试过入队并检测到停止（无死等）

    def test_unthrottled_reader_keeps_drop_semantics(self):
        # throttled=None（默认/非闲置路径）：超时丢帧 + 源帧号照常推进
        # ——与历史行为逐位一致（防回归护栏）。
        q = _FlakyQueue(drop_every=2)
        WebMClip._stamp_source_indices(
            iter([b"f0", b"f1", b"f2", b"f3"]),
            q,
            lambda: False,
        )
        assert [item[0] for item in q.items] == [b"f0", b"f2"]
        assert [item[1] for item in q.items] == [0, 2]  # 丢帧后源帧号照常推进
