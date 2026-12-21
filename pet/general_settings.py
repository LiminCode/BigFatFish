# -*- coding: utf-8 -*-
"""「常规」域里语言、窗口与系统那几项设置的默认值和清洗（不碰 Qt，不读写文件）。

这几项都是 config.json 的顶层键，各有各的消费者（``i18n``、overlay 壳的窗口能力、托盘、macOS Dock）。2026-12-20 起
它们在配置全景页面上改（设置表里的 ``general`` 组，平铺），这里是那一组的 ``normalize``：读、默认值、写入校验都走它。

默认值照抄 ``Config`` 里的那几行；``tests/test_settings_general_group.py`` 守着两边一致。
哪一项在哪种机器上有，不在这里判断——那是设置表里每一项的 ``available``。
"""
from __future__ import annotations

from . import i18n

#: 开关 → 没配时的值
SWITCHES = {
    "on_top": True,                         # 窗口置顶
    "auto_hide_fullscreen": True,           # 全屏时自动隐藏（Windows）
    "cursor_hidden_passthrough": True,      # 光标隐藏时自动穿透（Windows）
    "stream_capture_mode": False,           # 直播捕获兼容（Windows，只有每宠独立窗口的 legacy 拓扑吃它）
    "show_dock_icon": True,                 # 显示 Dock 图标（macOS）
}
TRAY_ICON_KEY = "tray_icon"                 # 自定义托盘图标：图片的绝对路径；空 = 用角色头像（pet/tray_icon.py）


def normalize_settings(raw) -> dict:
    """顶层键 → 生效值。读不出来的（键不在、存成了 ``null``）用默认值；别的顶层键不进来。"""
    raw = raw if isinstance(raw, dict) else {}
    out: dict = {i18n.CONFIG_KEY: i18n.normalize_language(raw.get(i18n.CONFIG_KEY))}
    for key, default in SWITCHES.items():
        value = raw.get(key)
        out[key] = default if value is None else bool(value)
    out[TRAY_ICON_KEY] = str(raw.get(TRAY_ICON_KEY) or "").strip()
    return out
