# -*- coding: utf-8 -*-
"""独立设置进程（``python -m pet --settings``）里要自己补的那一点东西。

设置进程刻意不导入 ``pet.app``（不载素材库/ffmpeg/托盘/灵动岛），也没有 parent 窗口可读几何，所以「避让肥鱼位置」改读
配置目录里的 runtime 状态文件（肥鱼启动/移动时写的 ``pet-runtime-v2-*.json`` / ``runtime-*.json``）。

以前这里还有语音报时、节日提醒两页「立即试听」用的本地音频宿主（在设置进程里另起一套合成 + 播放）。2026-12-20 那两组
搬到配置全景后，试听由主进程办（页面上的动作 ``preview_chime`` / ``preview_festival``），那套宿主随之删掉——
设置进程从此不会再载入 ``voice_chime_service`` / ``festival_service``。
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)


def standalone_pet_geometry(config):
    """读配置目录 runtime 状态文件，返回一只活肥鱼窗口的几何矩形。

    设置进程没有 parent 窗口可读几何，只能取肥鱼自己留下的运行时标记。
    ``slot_manager.read_live_instances`` 同时认 ``pet-runtime-v2-*.json``（多窗）
    与旧 ``runtime-*.json``，并顺手清掉死进程/损坏的标记。读不到返回 None，
    调用方保持默认位置（不许因为读文件失败而崩）。
    """
    from PySide6.QtCore import QRect

    from . import slot_manager as slot_manager_mod

    try:
        instances = slot_manager_mod.read_live_instances(config.dir)
    except Exception:
        logger.debug("读取肥鱼运行时标记失败", exc_info=True)
        return None
    for _pid, x, y, w, h in instances:
        if w > 0 and h > 0:
            return QRect(int(x), int(y), int(w), int(h))
    return None
