# -*- coding: utf-8 -*-
"""捕获模式在 overlay 拓扑下的文案/消费口径回归（DS 审查 M15 / T4）。

overlay 拓扑不建 PetWindow，捕获依赖的窗旗标（``set_stream_capture_mode``）
在全仓没有 overlay 侧消费者，**重启也不生效**（审计 D：PHASE4_DESIGN 早期的
「重启级切换」设想从未落地）。故设置页文案改为如实说明不支持并置灰控件。
legacy 拓扑（PetWindow 唯一存在理由）文案与运行期切换路径保持不变。

纪律：offscreen；同步直调，不 sleep。
"""
from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from tests.test_overlay_dead_switches import _make_shell

app = QApplication.instance() or QApplication([])

# 文案那两条（overlay 下如实说不支持、legacy 下逐字不变）随这一项 2026-12-20 搬到配置全景一起撤了：
# overlay 下页面干脆不画它，见 tests/test_settings_general_group.py。


def test_overlay_topology_has_no_runtime_capture_switch(tmp_path, monkeypatch):
    """overlay 拓扑下不得触发 legacy 运行期切换路径（window.py:3826-3828）。

    该键在 overlay 侧只落 config，重启后由拓扑分流消费——壳上没有
    ``set_stream_capture_mode`` 这类运行期入口，refresh_settings 也不读它。
    """
    monkeypatch.setenv("PET_RENDER_TOPOLOGY", "overlay")
    shell, _lib = _make_shell(tmp_path, {"stream_capture_mode": False})
    try:
        assert not hasattr(shell, "set_stream_capture_mode")
        assert not hasattr(shell, "_stream_capture_mode")
        flags_before = shell.overlay.windowFlags()
        shell._config.set("stream_capture_mode", True)
        shell.refresh_settings()          # 不得抛错、不得改窗旗标
        assert shell.overlay.windowFlags() == flags_before
        assert shell._config.get("stream_capture_mode") is True
    finally:
        shell._delete_runtime_marker()
