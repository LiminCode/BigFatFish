# -*- coding: utf-8 -*-
"""节日提醒的设置：11 个顶层配置键的默认值、取值范围和清洗。

配置键（config.py 顶层平铺键）：
    festival_reminder_enabled / festival_reminder_cn / festival_reminder_solar_terms / festival_reminder_west /
    festival_reminder_speak / festival_reminder_mode / festival_reminder_count / festival_reminder_times /
    festival_reminder_show_quote / festival_custom_quotes_cn / festival_custom_quotes_west

2026-12-20 起这一组在配置全景上改（``pet/settings_table.py`` 的 ``festival`` 组，决定见 docs/adr/0014）；这个文件以前是
设置窗口里的那一页，控件删了，剩下的就是这些纯函数。``pet/festival.py`` 从这里取常量和清洗函数。

**不依赖 Qt，也不导入 ``pet.festival``**：设置表要在没有 Qt 的进程里导入它，而 ``pet.festival`` 会连带载入几份节日文案表
（约 3 MB，节日提醒关着时不该常驻）。语音播报（``festival_reminder_speak``）用的是语音那一组的声音设置，这里没有音色。
"""
from __future__ import annotations

from typing import Any

from .voice_chime import clean_flag, clean_quotes_text, clean_times_text

# —— 提醒方式（二选一）——
MODE_TIMES = "times"
MODE_CUSTOM = "custom"
MODE_KEYS: tuple[str, ...] = (MODE_TIMES, MODE_CUSTOM)
MODE_LABELS: dict[str, str] = {
    MODE_TIMES: "按提醒次数",
    MODE_CUSTOM: "自定义提醒时间",
}
DEFAULT_MODE = MODE_TIMES

# —— 提醒次数（MODE_TIMES）——
DEFAULT_COUNT = 2
MIN_COUNT = 1
MAX_COUNT = 6

# —— 自定义时间点（MODE_CUSTOM）——
DEFAULT_TIMES = "09:00"

DEFAULT_SHOW_QUOTE = True


def clean_mode(value) -> str:
    """清洗提醒方式；非法回落「按提醒次数」。"""
    text = str(value or "").strip()
    return text if text in MODE_KEYS else DEFAULT_MODE


def clean_count(value) -> int:
    """清洗提醒次数：非整数或非法值回落默认，结果钳制在 [MIN_COUNT, MAX_COUNT]。"""
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        return DEFAULT_COUNT
    return max(MIN_COUNT, min(MAX_COUNT, number))


def normalize_settings(raw: Any) -> dict:
    """设置表用：读、默认值、写入校验都是它。键就是配置里的顶层键，值是存下去的样子。

    两处和运行时的读法（``festival.normalize_festival_config``）不一样，都是为了写入校验：自定义时间点留着用户打的那段字
    （有一段不合法才改写，见 ``voice_chime.clean_times_text``），清空则退回 ``DEFAULT_TIMES``——运行时本来也是这样回落的，
    这里让它在页面上看得见。
    """
    raw = raw if isinstance(raw, dict) else {}
    return {
        "festival_reminder_enabled": clean_flag(raw.get("festival_reminder_enabled"), False),
        "festival_reminder_cn": clean_flag(raw.get("festival_reminder_cn"), True),
        "festival_reminder_solar_terms": clean_flag(raw.get("festival_reminder_solar_terms"), True),
        "festival_reminder_west": clean_flag(raw.get("festival_reminder_west"), True),
        "festival_reminder_speak": clean_flag(raw.get("festival_reminder_speak"), False),
        "festival_reminder_mode": clean_mode(raw.get("festival_reminder_mode")),
        "festival_reminder_count": clean_count(raw.get("festival_reminder_count")),
        "festival_reminder_times": clean_times_text(raw.get("festival_reminder_times"), DEFAULT_TIMES),
        "festival_reminder_show_quote": clean_flag(raw.get("festival_reminder_show_quote"), DEFAULT_SHOW_QUOTE),
        "festival_custom_quotes_cn": clean_quotes_text(raw.get("festival_custom_quotes_cn")),
        "festival_custom_quotes_west": clean_quotes_text(raw.get("festival_custom_quotes_west")),
    }
