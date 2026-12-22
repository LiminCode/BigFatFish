# -*- coding: utf-8 -*-
"""灵动岛上的名字（2026-11-14 用户问「为什么是 shenshen、在哪改」）。

- 岛上的名字和右键菜单 / 聊天窗 / 主动识屏用的是同一个「角色显示名」：
  用户起的名字优先，没起就用角色包 manifest 里的 name，再没有才是角色 id。
  以前岛自己拼 ``别名 or 角色id``，跳过了 manifest（Claude 角色显示成小写 claude）。
- 在配置全景「灵动岛」那一组里改（``tests/test_settings_island_group.py``）；右键菜单「重命名当前角色…」改的是同一个值。
"""
from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from pet.config import Config
from pet.dynamic_island import DynamicIsland

app = QApplication.instance() or QApplication([])


def _island(config: Config) -> DynamicIsland:
    island_cfg = dict(config.get("dynamic_island") or {})
    island_cfg.update({"enabled": True, "show_name": True, "x": 400, "y": 300})
    config.set("dynamic_island", island_cfg)
    return DynamicIsland(config)


def _close(widget):
    widget.close()
    widget.deleteLater()
    app.processEvents()


# ------------------------------------------------------------ 岛上显示什么


def test_island_name_falls_back_to_manifest_name_not_raw_id(tmp_path):
    config = Config(tmp_path)
    config.set("character", "claude")  # manifest.json 里 name = "Claude"
    island = _island(config)
    try:
        assert island._character_name() == "Claude"
    finally:
        _close(island)


def test_island_name_uses_user_alias_first(tmp_path):
    config = Config(tmp_path)
    config.set("character", "shenshen")
    config.set_character_alias("shenshen", "大肥鱼")
    island = _island(config)
    try:
        assert island._character_name() == "大肥鱼"
    finally:
        _close(island)


def test_island_reads_manifest_once_per_character_but_alias_live(tmp_path, monkeypatch):
    """每帧绘制都会取名字：manifest 不能每帧读盘；换角色要重新取；改名立刻生效。"""
    from pet import catalog

    calls = []
    real = catalog.character_display_name

    def counting(character_id):
        calls.append(character_id)
        return real(character_id)

    monkeypatch.setattr(catalog, "character_display_name", counting)
    config = Config(tmp_path)
    config.set("character", "claude")
    island = _island(config)
    try:
        for _ in range(50):
            assert island._character_name() == "Claude"
        assert calls == ["claude"]  # 建岛时取过一次，之后都不再读盘
        config.set("character", "shenshen")
        assert island._character_name() == "shenshen"
        assert calls == ["claude", "shenshen"]
        config.set_character_alias("shenshen", "大肥鱼")
        assert island._character_name() == "大肥鱼"
    finally:
        _close(island)
