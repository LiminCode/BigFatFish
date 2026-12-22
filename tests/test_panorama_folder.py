# -*- coding: utf-8 -*-
"""配置全景的「大肥鱼设置」：只通到一组设置、图上没有线的那几块收在一块磁贴里，点开才展开成子磁贴。"""
from __future__ import annotations

import json
import re

import pytest
from PySide6.QtQml import QJSEngine
from PySide6.QtWidgets import QApplication

from pet import i18n, settings_table
from pet.panorama import features, render, sources
from tests import panorama_samples as samples
from tests.test_panorama_page import FAKE_DOM, _evaluate

FOLDER = sources.FOLDER_NODE
#: 能点的地图 + 记得住东西的浏览器存储 + 有服务可问的 api（只记下问了什么）
PAGE = FAKE_DOM + """
var saved = {}, localStorage = {getItem: function (k) { return k in saved ? saved[k] : null; }, setItem: function (k, v) { saved[k] = v; }};
var clicks = {}, asked = [];
['map', 'detail', 'quests'].forEach(function (id) { document.getElementById(id).addEventListener = function (type, fn) { if (type === 'click') clicks[id] = fn; }; });
function api(path) { asked.push(path); return {then: function () { return this; }}; }
api.patch = api.post = api;
function clickTile(id) { clicks.map({target: {closest: function (sel) { return sel === '.tile' ? {dataset: {id: id}} : null; }}}); }
function clickQuest(id) { clicks.quests({target: {closest: function (sel) { return sel === '[data-go]' ? {dataset: {go: id}} : null; }}}); }
function look(view) { var el = document.getElementById; return {map: el('map').innerHTML, detail: el('detail').innerHTML, height: view.height,
  width: view.width, selected: view.capture().selected, saved: saved, asked: asked}; }
"""


@pytest.fixture(autouse=True)
def _chinese():
    i18n.set_language("zh")
    yield
    i18n.set_language("zh")


@pytest.fixture(scope="module")
def engine():
    app = QApplication.instance() or QApplication([])      # 见 test_panorama_page.engine
    js = QJSEngine()
    yield js
    del js, app


def _graph() -> dict:
    return sources.build(samples.facts())


def _kids(graph: dict) -> list[str]:
    return [n["id"] for n in graph["nodes"] if n.get("parent") == FOLDER]


def _page(engine, steps: str, *, before: str = "", graph: dict | None = None, api: str = "api") -> dict:
    data = json.dumps(render.page_data(graph or _graph()), ensure_ascii=False)
    return _evaluate(engine, PAGE + before + render.bundle(render.MODULES[:-1]) + f"\nvar DATA = {data}; var view = start(DATA, undefined, {api});\n"
                     + steps + "\nreturn JSON.stringify(look(view));")


def _boxes(markup: str) -> dict:
    found = re.findall(r'class="tile [^"]*" data-id="([^"]+)" style="left:([\d.]+)px;top:([\d.]+)px;width:([\d.]+)px;height:([\d.]+)px', markup)
    return {node_id: tuple(float(v) for v in box) for node_id, *box in found}


# ───────────────────────── 图 ─────────────────────────

def test_the_fishs_own_settings_live_in_one_folder_at_the_end_of_its_column():
    graph = _graph()
    column = [n["id"] for n in graph["nodes"] if (n["region"], n["col"]) == ("win", 2)]
    assert {"f_general", "f_voice_chime", "f_link_sounds", "f_session_fish", "f_session_history"} == set(_kids(graph))
    assert column[column.index(FOLDER) + 1:] == _kids(graph), "子磁贴紧跟着它，它后面没有别的磁贴：展开时别的都不挪"
    folder = next(n for n in graph["nodes"] if n["id"] == FOLDER)
    assert folder["folder"] is True and folder["title"] == "大肥鱼设置" and "5" in folder["sub"]

    subs = {n["id"]: n["sub"] for n in graph["nodes"]}
    assert _kids(graph)[0] == "f_general" and subs["f_general"] == "开" and subs["f_session_fish"] == "监视 + hooks", "只有吃联动事件的才说 hooks"


def test_only_tiles_without_lines_and_with_a_settings_group_go_in():
    """收着的时候线画不出来，点开又只为了改设置：有线的、没有设置组的都不许收进去。"""
    graph = _graph()
    ends = {end for edge in graph["edges"] for end in (edge["from"], edge["to"])}
    assert not ends & {FOLDER, *_kids(graph)}
    groups = {group.id for group in settings_table.GROUPS}
    for feature in features.FEATURES:
        if feature.in_folder:
            assert feature.settings_group in groups and not feature.writes and feature.route == "link", feature.id


# ───────────────────────── 展开、收起 ─────────────────────────

def test_the_folder_starts_closed_and_a_click_unfolds_its_tiles_below_it(engine):
    kids = _kids(_graph())
    closed, opened = _page(engine, ""), _page(engine, f"clickTile('{FOLDER}');")
    assert not set(kids) & set(_boxes(closed["map"])) and FOLDER in _boxes(closed["map"])
    before, after = _boxes(closed["map"]), _boxes(opened["map"])
    assert set(after) == set(before) | set(kids)
    fx, fy, fw, fh = after[FOLDER]
    top = fy + fh
    for kid in kids:
        x, y, w, h = after[kid]
        assert x > fx and x + w == fx + fw and y >= top, f"{kid} 往里缩一点、接在下面"
        top = y + h
    sinks = {n["id"] for n in _graph()["nodes"] if n.get("anchor") == "bottom"}          # 贴底的那几块（知识库克隆）跟着底边走
    moved = {k for k in before if k not in sinks and before[k] != after[k]}
    assert not moved, "别的磁贴一块没动"
    assert opened["selected"] == FOLDER and opened["saved"]["panorama-folders"] == FOLDER
    assert "已连通" not in opened["detail"], "它不是一条线的一头，没有「连通」可说"
    assert opened["width"] == closed["width"], "不变宽：页面按总宽缩放"


def test_nothing_overlaps_when_it_is_open(engine):
    boxes = sorted(_boxes(_page(engine, f"clickTile('{FOLDER}');")["map"]).items())
    for index, (a, (ax, ay, aw, ah)) in enumerate(boxes):
        for b, (bx, by, bw, bh) in boxes[index + 1:]:
            assert ax + aw <= bx or bx + bw <= ax or ay + ah <= by or by + bh <= ay, f"{a} 和 {b} 叠在一起了"


def test_a_second_click_folds_it_back_to_exactly_the_first_picture(engine):
    """走线把算出来的东西记在线上：不带进下一次，来回一趟才和原来一样。"""
    closed = _page(engine, "")
    back = _page(engine, f"clickTile('{FOLDER}'); clickTile('{FOLDER}');")
    assert back["selected"] is None and back["saved"]["panorama-folders"] == ""
    assert _boxes(back["map"]) == _boxes(closed["map"])
    assert re.findall(r' d="([^"]+)"', back["map"]) == re.findall(r' d="([^"]+)"', closed["map"])


def test_it_stays_open_for_the_next_visit_and_when_new_data_arrives(engine):
    kids = set(_kids(_graph()))
    again = _page(engine, "", before=f"saved['panorama-folders'] = '{FOLDER}';")
    assert kids <= set(_boxes(again["map"]))
    data = json.dumps(render.page_data(_graph()), ensure_ascii=False)
    redrawn = _page(engine, f"clickTile('{FOLDER}'); clickTile('f_general'); var kept = view.capture(); view.dispose(); view = start({data}, kept, api);")
    assert kids <= set(_boxes(redrawn["map"])) and redrawn["selected"] == "f_general"


# ───────────────────────── 从别处找到收着的那块 ─────────────────────────

def test_the_jump_from_the_settings_window_unfolds_the_tile_and_opens_its_form(engine):
    out = _page(engine, "if (!view.openSettings('general')) throw new Error('refused');")
    assert out["asked"] == ["/api/settings/general"] and out["selected"] == "f_general" and "f_general" in _boxes(out["map"])


def test_going_to_a_folded_tile_unfolds_it(engine):
    for steps in ("view.select('f_voice_chime');", "clickQuest('f_voice_chime');"):
        out = _page(engine, steps)
        assert out["selected"] == "f_voice_chime" and "f_voice_chime" in _boxes(out["map"]), steps


def test_the_folders_own_details_open_each_group_directly(engine):
    out = _page(engine, f"clickTile('{FOLDER}');")
    assert [group for group in re.findall(r'data-settings="([^"]+)"', out["detail"])] == \
        [f.settings_group for f in features.FEATURES if f.in_folder]
    snapshot = _page(engine, f"view.select('{FOLDER}');", api="null")
    assert snapshot["detail"].count("disabled") == len(_kids(_graph())), "离线快照没有服务：按钮灰着"


def test_searching_lights_the_folder_when_the_hit_is_inside_it(engine):
    out = _page(engine, """
        var tiles = {}; ['%s', 'f_general', 'f_tts'].forEach(function (id) { tiles[id] = {dataset: {id: id}, classList: {toggle: function (c, on) { tiles[id][c] = !!on; }}}; });
        document.getElementById('map').querySelectorAll = function (sel) { return sel === '.tile' ? Object.keys(tiles).map(function (k) { return tiles[k]; }) : []; };
        var typed; document.getElementById('q').addEventListener = function (type, fn) { typed = fn; };
        view.dispose(); view = start(DATA, undefined, api); typed({target: {value: '语言、窗口'}});
        saved.lit = [tiles['%s'].on, tiles.f_tts.on];""" % (FOLDER, FOLDER))
    assert out["saved"]["lit"] == [True, False]
