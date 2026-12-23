# -*- coding: utf-8 -*-
"""旧的「AI 设置」弹窗已删（2026-12-22）：模型、Key、人设、聊天背景各只有一处能改。

它和设置窗口改的是同一批键，保存时把打开那一刻的人设整段写回去——设置往配置全景搬的时候，页面上刚改的值会被它盖掉。
入口（菜单 / 托盘的「AI 设置」、聊天里鉴权失败的提醒）都留着，现在打开配置全景里使用中的那个模型服务
（``tests/test_settings_model_service_group.py``）。
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

PET_DIR = Path(__file__).resolve().parent.parent / "pet"


def test_the_old_dialog_and_its_wiring_are_gone():
    assert not (PET_DIR / "chat" / "settings_dialog.py").exists()
    offenders = [f"{path.relative_to(PET_DIR)}:{number}" for path in sorted(PET_DIR.rglob("*.py"))
                 for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
                 if "ChatSettingsDialog" in line or "chat_settings_dialog" in line]
    assert offenders == []


@pytest.mark.parametrize("language", ["zh", "en"])
def test_its_texts_are_gone(language):
    texts = json.loads((PET_DIR / "locale" / f"{language}.json").read_text(encoding="utf-8"))
    assert [key for key in texts if key.startswith("chat.settings.")] == []


@pytest.mark.parametrize("language", ["zh", "en"])
def test_help_texts_no_longer_mention_removed_features(language):
    """看屏幕、拖文件解读（ADR 0016）和节日提醒（ADR 0030）都删了，设置页的说明不能还在讲它们。"""
    texts = json.loads((PET_DIR / "locale" / f"{language}.json").read_text(encoding="utf-8"))
    removed = ("看看屏幕", "识屏", "文件解读", "节日的台词", "look at the screen", "screen replies", "file interpretation",
               "file-interpretation", "festival lines")
    offenders = [(key, word) for key, text in texts.items() if key.startswith("settings.") for word in removed if word in text]
    assert offenders == []
