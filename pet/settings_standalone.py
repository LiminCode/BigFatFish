# -*- coding: utf-8 -*-
"""独立设置进程（``python -m pet --settings``）里要自己补的那一点东西。

设置进程不导入 ``pet.app``，也没有 parent 窗口可读几何，所以「避让肥鱼位置」改读配置目录里的 runtime 状态文件
（肥鱼启动 / 移动时写的 ``pet-runtime-v2-*.json``）。
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)


def standalone_pet_geometry(config):
    """读配置目录 runtime 状态文件，返回正在跑的肥鱼的几何矩形。

    ``slot_manager.read_live_instances`` 顺手清掉死进程的标记。读不到返回 None，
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
