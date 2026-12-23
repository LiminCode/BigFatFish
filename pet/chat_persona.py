# -*- coding: utf-8 -*-
"""「人设与我」那一组设置的默认值和清洗（不碰 Qt，不读写文件，不导入 ``pet.chat``）。

四项都在 config.json 的 ``chat`` 键下，和模型服务的配置（``providers``、``active_provider`` …）做邻居。这里**只给出自己这四项**：
邻居不归这一组管，设置表里这一组标了 ``shared``，写的时候只换改了的那几个键。

内置人设只有这一份（``ChatSettings`` 和 ``Config`` 的默认值都取它）。人设存成空、或存的就是内置那一段，都算「在用内置」：
这里给空串，页面显示内置的文字；真正发给模型的在 ``ChatSettings.from_dict`` 里换回这一段。
"""
from __future__ import annotations

CONFIG_KEY = "chat"
BUILTIN_PERSONA = "你是一只可爱的桌面宠物，请用自然、友善的中文和用户交流。"
SWITCHES = ("knowledge_base_enabled", "github_connector")


def clean_persona(value) -> str:
    text = str(value or "").strip()
    return "" if text == BUILTIN_PERSONA else text


def normalize(raw) -> dict:
    raw = raw if isinstance(raw, dict) else {}
    return {"default_system_prompt": clean_persona(raw.get("default_system_prompt")),
            "about_user": str(raw.get("about_user") or "").strip(),
            **{key: bool(raw.get(key, False)) for key in SWITCHES}}
