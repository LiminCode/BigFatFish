# -*- coding: utf-8 -*-
"""配置全景：本机那一层按公司分节——谁家的程序、设置、规矩文件、记忆和落盘数据在一列里，列头写着是谁家的。"""
from __future__ import annotations

import re

import pytest
from PySide6.QtQml import QJSEngine
from PySide6.QtWidgets import QApplication

from pet import i18n
from pet.panorama import render, sources
from tests import panorama_samples as samples
from tests.test_panorama_page import _run


@pytest.fixture(autouse=True)
def _chinese():
    i18n.set_language("zh")
    yield
    i18n.set_language("zh")


@pytest.fixture(scope="module")
def engine():
    app = QApplication.instance() or QApplication([])      # 见 test_panorama_page.engine：不能是光秃的 QCoreApplication
    js = QJSEngine()
    yield js
    del js, app


def _everything() -> dict:
    """两侧都装齐了的样子：Claude、Antigravity（CLI 和桌面版）、Gemini。"""
    agy = {"version": "1.5.22", "email": "dev@work.example", "auth_method": "consumer", "seen_at": "2026-01-02 10:00",
           "login_file": True, "settings_path": "/home/dev/.gemini/antigravity-cli/settings.json"}
    return {**samples.facts(wsl={**samples.wsl_home(), "antigravity": agy}),
            "gemini_desktop": {"version": "1.21.1", "account_slot": 0, "emails": ["dev@home.example"], "settings_path": ""},
            "antigravity_desktop": {"version": "2.37.0", "email": "dev@home.example", "signed_in": True, "settings_path": ""}}


def _node(graph: dict, node_id: str) -> dict:
    return next(n for n in graph["nodes"] if n["id"] == node_id)


def _column(graph: dict, region: str, col: int) -> list[str]:
    return [n["id"] for n in graph["nodes"] if (n["region"], n["col"]) == (region, col)]


def _column_options(graph: dict, region: str, col: int) -> dict:
    merged: dict = {}
    for options in graph["columns"]:
        if (options["region"], options["col"]) == (region, col):
            merged.update(options)
    return merged


def test_each_company_has_its_own_column_on_this_machine_with_its_name_on_top():
    graph = sources.build(_everything())
    for region in ("win", "wsl"):
        assert (_column_options(graph, region, 0)["caption"], _column_options(graph, region, 0)["icon"]) == ("Claude", "claude")
        assert (_column_options(graph, region, 1)["caption"], _column_options(graph, region, 1)["icon"]) == ("Google", "google")
    claude = _column(graph, "win", 0)
    assert claude[:7] == ["cc_win", "desktop", "set_win", "md_win", "mem_win", "ws_win", "plug_win"], "程序在上，它的文件跟在下面"
    assert all(node_id.startswith("st_cc_win_") for node_id in claude[7:]) and len(claude) > 7, "Claude 的落盘数据也在它这一列"
    assert _column(graph, "win", 1)[:2] == ["agy_app", "gemini_app"]


def test_the_wsl_side_no_longer_buries_the_other_cli_among_claudes_things():
    graph = sources.build(_everything())
    claude = _column(graph, "wsl", 0)
    assert claude[:7] == ["cc_wsl", "set_wsl", "md_wsl", "mem_wsl", "ws_wsl", "mcp_wsl", "plug_wsl"]
    assert all(node_id.startswith("st_cc_wsl_") for node_id in claude[7:]) and len(claude) > 7
    assert _column(graph, "wsl", 1) == ["agy_wsl"]
    assert _column(graph, "wsl", 2) == ["tools_wsl", "vault_wsl"], "不属于哪一家的：命令行凭据和知识库克隆"
    assert _column_options(graph, "wsl", 2)["caption"] == "公用 · 不属于哪一家"


def test_the_programs_wear_their_company_mark():
    graph = sources.build(_everything())
    icons = {node_id: _node(graph, node_id).get("icon") for node_id in ("cc_win", "desktop", "cc_wsl", "agy_app", "agy_wsl", "gemini_app")}
    assert icons == {"cc_win": "claude", "desktop": "claude", "cc_wsl": "claude", "agy_app": "antigravity", "agy_wsl": "antigravity",
                     "gemini_app": "gemini"}
    drawn = render.asset("util.js").decode("utf-8")
    for icon in (*icons.values(), "google"):
        assert re.search(rf"^\s*{icon}:'", drawn, re.M), f"页面没有 {icon} 这个图标，会悄悄退成一个圆点"


@pytest.mark.parametrize("node_id", ["set_win", "md_win", "mem_win", "ws_win", "plug_win", "set_wsl", "md_wsl", "mem_wsl", "ws_wsl",
                                     "mcp_wsl", "plug_wsl"])
def test_a_programs_files_are_smaller_than_the_program_and_say_whose_they_are(node_id):
    """项目记忆、项目与会话这些是 Claude Code 的：以后别家也有同名的东西时不会认错。"""
    graph = sources.build(_everything())
    tile = _node(graph, node_id)
    assert tile["size"] == "row" and _node(graph, "cc_win")["size"] == "std"
    assert ["属于", "Claude Code"] in tile["facts"]


def test_the_knowledge_base_clones_sit_together_under_their_own_heading():
    graph = sources.build(_everything())
    assert [n for n in _column(graph, "win", 3) if _node(graph, n).get("anchor") == "bottom"] == ["vault_personal", "mirror_work", "vault_work"]
    assert _node(graph, "vault_personal")["heading"] == "知识库克隆" and "heading" not in _node(graph, "vault_work")
    assert _node(graph, "vault_wsl")["heading"] == "知识库克隆"


def test_the_fishs_data_under_the_google_column_gets_its_own_heading():
    graph = sources.build(_everything())
    fish = [n for n in _column(graph, "win", 1) if n.startswith("st_fish_")]
    assert [_node(graph, n).get("heading") for n in fish] == ["肥鱼的数据", *[None] * (len(fish) - 1)]
    assert not any(_node(graph, n).get("heading") for n in _column(graph, "win", 0)), "Claude 的数据就在 Claude 那一列里，不用再说"


def _tiles(markup: str) -> dict:
    found = re.findall(r'class="tile [^"]*" data-id="([^"]+)" style="left:([\d.]+)px;top:([\d.]+)px;width:([\d.]+)px;height:([\d.]+)px', markup)
    return {node_id: tuple(float(v) for v in box) for node_id, *box in found}


@pytest.mark.parametrize("wsl", ["ready", "absent"])
def test_the_page_draws_the_headers_and_nothing_overlaps(engine, wsl):
    facts = _everything() if wsl == "ready" else {**_everything(), "wsl": samples.facts(wsl="absent")["wsl"]}
    graph = sources.build(facts)
    out = _run(engine, graph)
    tiles = _tiles(out["map"].partition('<div class="fly ')[0])      # 悬浮面板里的见 test_panorama_folder
    assert len(tiles) == len([n for n in graph["nodes"] if not n.get("parent")])
    boxes = sorted(tiles.items())
    for index, (a, (ax, ay, aw, ah)) in enumerate(boxes):
        for b, (bx, by, bw, bh) in boxes[index + 1:]:
            assert ax + aw <= bx or bx + bw <= ax or ay + ah <= by or by + bh <= ay, f"{a} 和 {b} 叠在一起了"
    captions = re.findall(r'<div class="cap[^"]*" style="left:([\d.]+)px;top:([\d.]+)px">(.*?)</div>', out["map"])
    by_text = {re.sub(r"<svg.*?</svg>", "", text): (float(x), float(y), "<svg" in text) for x, y, text in captions}
    assert by_text["Claude"][2] and by_text["Google"][2], "公司的列头带图标"
    x, y, _ = by_text["肥鱼的数据"]
    first = next(n["id"] for n in graph["nodes"] if n.get("heading") == "肥鱼的数据")
    assert (x, y) == (tiles[first][0] + 2, tiles[first][1] - 18), "小节标题贴在它那块磁贴上方"
    above = [box for node_id, box in tiles.items() if box[0] == tiles[first][0] and box[1] < tiles[first][1]]
    assert all(top + height <= y for _, top, _, height in above), "小节标题没压在上一块磁贴上"


def test_the_sections_do_not_make_the_map_wider_or_the_local_row_taller(engine):
    """页面按总宽缩放整张图：分节不能多占一列。文件磁贴矮一档，换来的高度差不多够放列头。"""
    before = {"width": 1964, "height": 1052}                 # 分节之前（#124）样例数据那张图的大小
    facts = samples.facts()
    del facts["voice"]                                       # 语音接口那一列是后加的；这里量的是分节
    out = _run(engine, sources.build(facts))
    # 公司云端也按公司分列之后（Claude 的 connector 到了 Claude 账号下面）：没装 Antigravity 时少一列、云端多一行 connector（92）
    # 桌面布局是后加的一块功能磁贴（44 + 间距 10）：本机那一列多一块，整张图跟着高 54
    # 只通到一组设置的那几块（语音报时、语言窗口与系统……）2026-12-21 收进「大肥鱼设置」一块里，平时不占地方
    assert out["width"] == before["width"] - 252 and out["height"] <= before["height"] + 36 + 92 + 54, \
        "最多高出一行列头、一行 connector 和一块功能磁贴"
    widths = {region["id"]: len({n["col"] for n in sources.build(_everything())["nodes"] if n["region"] == region["id"]})
              for region in sources.build(_everything())["regions"]}
    assert widths["win"] == 4 and widths["wsl"] == 3 and widths["cloud_work"] == 3 and widths["cloud_personal"] == 4 + ("voice" in _everything())
