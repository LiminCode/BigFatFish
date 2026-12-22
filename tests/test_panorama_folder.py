# -*- coding: utf-8 -*-
"""配置全景的「大肥鱼设置」：只通到一组设置、图上没有线的那几块收在一块磁贴里，点开时子磁贴
浮在地图上面，整张图的布局不动。"""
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
function at(kind, data) { return {target: {closest: function (sel) { return sel === kind ? {dataset: data} : null; }}}; }
function clickTile(id) { clicks.map(at('.tile', {id: id})); }
function clickMap(kind) { clicks.map(at(kind || 'nothing', {})); }
function clickQuest(id) { clicks.quests(at('[data-go]', {go: id})); }
function esc_(used) { _docListeners.keydown({key: 'Escape', defaultPrevented: !!used, preventDefault: function () {}}); }
/* 地图里的磁贴和悬浮面板：只记 class 的开关 */
var classes = {}, draws = 0, markup = '', map = document.getElementById('map');
function node(kind, id) { var key = kind + id; return {dataset: kind === 'fly' ? {fly: id} : {id: id}, classList: {toggle: function (c, on) { (classes[key] = classes[key] || {})[c] = !!on; }}}; }
map.querySelectorAll = function (sel) { return sel === '.fly' ? [node('fly', 'f_settings')] : sel === '.tile.folder' ? [node('tile', 'f_settings')]
  : sel === '.tile' ? ['f_settings', 'f_general', 'f_tts'].map(function (id) { return node('tile', id); }) : []; };
Object.defineProperty(map, 'innerHTML', {get: function () { return markup; }, set: function (v) { markup = v; draws++; }});
function look(view) { var el = document.getElementById; return {map: markup, detail: el('detail').innerHTML, height: view.height, draws: draws, classes: classes,
  open: !!(classes.flyf_settings || {}).open, pop: !!(classes.flyf_settings || {}).pop, width: view.width, selected: view.capture().selected, saved: saved, asked: asked}; }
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


def _tiles(markup: str) -> dict:
    found = re.findall(r'class="tile [^"]*" data-id="([^"]+)" style="left:([\d.]+)px;top:([\d.]+)px;width:([\d.]+)px;height:([\d.]+)px', markup)
    return {node_id: tuple(float(v) for v in box) for node_id, *box in found}


def _split(markup: str) -> tuple[dict, dict, dict]:
    """→ (地图上的磁贴, 面板里的磁贴, 面板)。面板画在最后；里面的坐标相对面板。"""
    before, _, inside = markup.partition('<div class="fly ')
    panel = re.match(r'(\w+)" data-fly="([^"]+)" style="left:([\d.]+)px;top:([\d.]+)px;width:([\d.]+)px;height:([\d.]+)px;--ay:([\d.]+)px', inside)
    side, owner, *box = panel.groups()
    return _tiles(before), _tiles(inside), {"side": side, "owner": owner, "box": tuple(map(float, box[:4])), "ay": float(box[4])}


# ───────────────────────── 图 ─────────────────────────

def test_the_fishs_own_settings_live_in_one_folder_at_the_end_of_its_column():
    graph = _graph()
    column = [n["id"] for n in graph["nodes"] if (n["region"], n["col"]) == ("win", 2)]
    assert {"f_general", "f_voice_chime", "f_link_sounds", "f_session_fish", "f_session_history", "f_notifications", "f_island"} == set(_kids(graph))
    assert column[column.index(FOLDER) + 1:] == _kids(graph), "它排在这一列最后，子磁贴按功能表的先后"
    folder = next(n for n in graph["nodes"] if n["id"] == FOLDER)
    assert folder["folder"] is True and folder["title"] == "大肥鱼设置" and "7" in folder["sub"]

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


# ───────────────────────── 悬浮面板 ─────────────────────────

def test_the_tiles_inside_take_no_room_on_the_map(engine):
    """有没有子磁贴，整张图（大小、每块磁贴、每条线）都一样。"""
    graph, bare = _graph(), _graph()
    bare["nodes"] = [n for n in bare["nodes"] if n.get("parent") != FOLDER]
    full, empty = _page(engine, "", graph=graph), _page(engine, "", graph=bare)
    assert (full["width"], full["height"]) == (empty["width"], empty["height"])
    assert _split(full["map"])[0] == _split(empty["map"])[0]
    for pattern in (r'class="rail" d="([^"]+)"', r'class="(?:region|band|frame)[^>]*style="([^"]+)"'):
        assert re.findall(pattern, full["map"]) == re.findall(pattern, empty["map"]) != []


@pytest.mark.parametrize("wsl", [True, False])
def test_the_panel_sits_beside_its_tile_inside_the_map(engine, wsl):
    graph = _graph() if wsl else sources.build({**samples.facts(), "wsl": None})
    out = _page(engine, "", graph=graph)
    tiles, inside, panel = _split(out["map"])
    (x, y, w, h), (fx, fy, fw, fh) = panel["box"], tiles[FOLDER]
    assert panel["owner"] == FOLDER and set(inside) == set(_kids(graph))
    assert x >= fx + fw or x + w <= fx, "不盖住它自己那块：再点一次要点得到"
    assert 0 <= x and x + w <= out["width"] and 0 <= y and y + h <= out["height"]
    assert y + panel["ay"] == fy + fh / 2 and 7 <= panel["ay"] <= h - 7, "小三角对着那块磁贴"
    boxes = sorted(inside.items())
    for index, (a, (ax, ay, aw, ah)) in enumerate(boxes):
        assert 0 < ax and ax + aw < w and 0 < ay and ay + ah < h, a
        for b, (bx, by, bw, bh) in boxes[index + 1:]:
            assert ax + aw <= bx or bx + bw <= ax or ay + ah <= by or by + bh <= ay, f"{a} 和 {b} 叠在一起了"


def test_a_click_opens_it_and_a_second_click_closes_it_without_drawing_again(engine):
    closed, opened = _page(engine, ""), _page(engine, f"clickTile('{FOLDER}');")
    assert not closed["open"] and opened["open"] and opened["pop"] and opened["classes"]["tile" + FOLDER]["open"]
    assert opened["selected"] == FOLDER and "已连通" not in opened["detail"], "它不是一条线的一头，没有「连通」可说"
    assert opened["draws"] == 1 and opened["map"] == closed["map"] and opened["height"] == closed["height"]
    back = _page(engine, f"clickTile('{FOLDER}'); clickTile('{FOLDER}');")
    assert not back["open"] and back["selected"] is None and back["saved"].get("panorama-folders") is None


def test_picking_a_tile_inside_keeps_it_open_and_everything_else_closes_it(engine):
    start = f"clickTile('{FOLDER}'); clickTile('f_general');"
    inside = _page(engine, start)
    assert inside["open"] and inside["selected"] == "f_general"
    again = _page(engine, start + "clickTile('f_general');")
    assert again["open"] and again["selected"] == FOLDER, "再点子磁贴是退回那一块，不是整个收起"
    assert _page(engine, start + "clickMap('.fly');")["selected"] == "f_general", "点在面板的空隙里什么也不发生"
    for close in (f"clickTile('{FOLDER}');", "clickMap();", "clickTile('f_tts');", "esc_();"):
        assert not _page(engine, start + close)["open"], close
    assert _page(engine, start + "esc_(true);")["open"], "这次 Esc 是关上面那个窗口用的"


def test_new_data_keeps_it_open_without_popping_again_and_a_new_visit_starts_closed(engine):
    data = json.dumps(render.page_data(_graph()), ensure_ascii=False)
    redrawn = _page(engine, f"clickTile('{FOLDER}'); clickTile('f_general'); var kept = view.capture(); view.dispose(); view = start({data}, kept, api);")
    assert redrawn["open"] and not redrawn["pop"] and redrawn["selected"] == "f_general"
    assert not _page(engine, "", before=f"saved['panorama-folders'] = '{FOLDER}';")["open"]


# ───────────────────────── 从别处找到收着的那块 ─────────────────────────

def test_the_jump_from_the_settings_window_shows_the_tile_and_opens_its_form(engine):
    out = _page(engine, "if (!view.openSettings('general')) throw new Error('refused');")
    assert out["asked"] == ["/api/settings/general"] and out["selected"] == "f_general" and out["open"]


def test_going_to_a_tile_inside_opens_the_panel(engine):
    for steps in ("view.select('f_voice_chime');", "clickQuest('f_voice_chime');"):
        out = _page(engine, steps)
        assert out["selected"] == "f_voice_chime" and out["open"], steps


def test_the_folders_own_details_open_each_group_directly(engine):
    out = _page(engine, f"clickTile('{FOLDER}');")
    assert [group for group in re.findall(r'data-settings="([^"]+)"', out["detail"])] == \
        [f.settings_group for f in features.FEATURES if f.in_folder]
    snapshot = _page(engine, f"view.select('{FOLDER}');", api="null")
    assert snapshot["detail"].count("disabled") == len(_kids(_graph())), "离线快照没有服务：按钮灰着"


def test_searching_lights_the_folder_when_the_hit_is_inside_it(engine):
    out = _page(engine, "typed({target: {value: '语言、窗口'}});",
                before="var typed; document.getElementById('q').addEventListener = function (type, fn) { typed = fn; };")
    assert out["classes"]["tile" + FOLDER]["on"] and out["classes"]["tilef_general"]["on"] and not out["classes"]["tilef_tts"]["on"]
    assert not out["open"]
