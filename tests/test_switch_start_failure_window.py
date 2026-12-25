# -*- coding: utf-8 -*-
"""B7 审查修复回归：动画启动被拒（start() 返回 False）时窗口层的可观测降级。

锁定 P1-1 窗口层行为：
1. _switch 拿到 start() 失败必须回退到上一个可播放动画（或 idle），
   绝不留下 "anim 已切换但 movie 未在播" 的停滞态；
2. 失败后安排稍后重试被拒动画，reader 可回收后重试成功恢复；
3. 上一动画与 idle 都被拒（极端）时保留最后渲染帧、释放 click/interaction
   hold，并仍安排重试（用户可见的恢复路径，而非静默死停）。

以及 P1-2 库层：pause_warm（隐藏/切角色）必须取消在飞首帧预热。

B7 复审（R2）遗留修复：
4. _switch 返回明确 bool；移动路径感知切换失败——_try_move 不得按失败
   移动动画建立移动计划；_trigger_move 不得重复尝试（双重降级/重复计数）；
5. Agent 联动失败 retry 绑定请求来源与目标身份：Agent 回到 idle 取消联动
   重试；无关动画的成功切换不得吞掉待重试；新联动请求覆盖旧联动重试。
"""
from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication

@pytest.fixture
def app():
    return QApplication.instance() or QApplication([])


# ============================================================================
# issue #111：会话结束（关机/注销）时窗口层必须停止一切动画派生
# ============================================================================

def test_library_pause_warm_cancels_inflight_first_frame_warm(app, tmp_path, monkeypatch):
    """P1-2：pause_warm（隐藏/切角色）必须取消在飞的首帧预热。"""
    import pet.library as library_mod

    class CancelTrackingClip:
        def __init__(self, path, parent=None):
            self.path = Path(path)
            self.cancel_calls = 0

        def warm_meta(self):
            pass

        def warm_first_frame(self):
            pass

        def cancel_first_frame_warm(self):
            self.cancel_calls += 1

    monkeypatch.setattr(library_mod, "WebMClip", CancelTrackingClip)
    videos = tmp_path / "videos"
    folders = {
        "idle": ["待机呼吸休闲.webm"],
        "turn": ["东张西望.webm"],
        "move": ["螃蟹走路.webm"],
        "click": ["点击回应 - 开心跃动.webm"],
        "drag": ["被鼠标拖拽悬空反馈.webm"],
        "random": ["写代码.webm"],
    }
    for folder, files in folders.items():
        directory = videos / folder
        directory.mkdir(parents=True)
        for name in files:
            (directory / name).write_bytes(b"fake")
    lib = library_mod.MovieLibrary(asset_dir=videos)

    clips = list(lib._movies.values())
    assert clips, "库构造后应有已创建的 clip"
    assert all(c.cancel_calls == 0 for c in clips)

    lib.pause_warm()
    assert all(c.cancel_calls == 1 for c in clips), \
        "pause_warm 必须取消每个已创建 clip 的在飞首帧预热"
    app.processEvents()
