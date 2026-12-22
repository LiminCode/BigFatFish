# -*- coding: utf-8 -*-
"""配置全景左右两栏：地图单独缩放 / 拖动 / 复位（zoom.js），右栏单独滚动。"""
from __future__ import annotations

import json
import re

import pytest
from PySide6.QtQml import QJSEngine
from PySide6.QtWidgets import QApplication

from pet import i18n
from pet.panorama import render, sources
from tests import panorama_samples as samples
from tests.test_panorama_page import FAKE_DOM, _evaluate

#: 1000×500 的左栏，记得住东西的浏览器存储；wheel / drag / press 是鼠标在上面做的事
PAGE = FAKE_DOM + """
document.documentElement.dataset = {};
var saved = {}, localStorage = {getItem: function (k) { return k in saved ? saved[k] : null; }, setItem: function (k, v) { saved[k] = v; }};
var stage = document.getElementById('stage'), on = {}, buttons = {}, captured = 0, prevented = 0, stopped = 0, mapClick, questClick, draws = 0, markup = '';
stage.clientWidth = 1000; stage.clientHeight = 500;
stage.getBoundingClientRect = function () { return {left: 20, top: 100}; };
stage.setPointerCapture = function () { captured++; };
stage.addEventListener = function (type, fn) { on[type] = fn; };
['zoom-in', 'zoom-out', 'zoom-reset'].forEach(function (id) { document.getElementById(id).addEventListener = function (type, fn) { buttons[id] = fn; }; });
document.getElementById('map').addEventListener = function (type, fn) { if (type === 'click') mapClick = fn; };
document.getElementById('quests').addEventListener = function (type, fn) { questClick = fn; };
Object.defineProperty(document.getElementById('map'), 'innerHTML', {get: function () { return markup; }, set: function (v) { markup = v; draws++; }});
function target(kind, data) { return {closest: function (sel) { return sel === kind ? {dataset: data || {}} : null; }}; }
function wheel(dy, x, y, more) { on.wheel(Object.assign({deltaY: dy, deltaMode: 0, clientX: 20 + x, clientY: 100 + y, preventDefault: function () { prevented++; }}, more || {})); }
function press(x, y, kind) { on.pointerdown({button: 0, pointerId: 1, clientX: x, clientY: y, target: target(kind)}); }
function move(x, y) { on.pointermove({pointerId: 1, buttons: 1, clientX: x, clientY: y}); }
/* 松手，再照浏览器的规矩补一次点击：左栏先看（捕获），没拦下才到地图 */
function release(tile) { on.pointerup({pointerId: 1}); var stop = false; on.click({stopPropagation: function () { stop = true; stopped++; }});
  if (!stop) mapClick({target: tile ? target('.tile', {id: tile}) : target('nothing')}); }
function where() { var m = /translate\\((-?[\\d.]+)px,(-?[\\d.]+)px\\) scale\\(([\\d.]+)\\)/.exec(document.getElementById('map').style.transform); return {x: +m[1], y: +m[2], k: +m[3]}; }
function under(x, y) { var c = where(); return [(x - c.x) / c.k, (y - c.y) / c.k]; }
function look() { var el = document.getElementById; return {cam: where(), width: view.width, height: view.height, saved: saved['panorama-view'], label: el('zoom-now').textContent,
  reset: el('zoom-reset').disabled, out: el('zoom-out').disabled, selected: view.capture().selected, captured: captured, prevented: prevented, draws: draws, side: el('side').scrollTop}; }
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


def _page(engine, steps: str = "", *, before: str = "", extra: str = "null") -> dict:
    data = json.dumps(render.page_data(sources.build(samples.facts())), ensure_ascii=False)
    return _evaluate(engine, PAGE + before + render.bundle(render.MODULES[:-1]) + f"\nvar DATA = {data}; var view = start(DATA);\n"
                     + steps + f"\nvar out = look(); out.extra = {extra}; return JSON.stringify(out);")


def _whole(out: dict) -> float:
    return min(1.3, 1000 / out["width"], 500 / out["height"])


def test_the_whole_map_is_visible_until_the_user_zooms(engine):
    out = _page(engine)
    cam = out["cam"]
    assert cam["k"] == pytest.approx(_whole(out)) and out["reset"] and out["out"]
    assert cam["x"] == pytest.approx((1000 - out["width"] * cam["k"]) / 2, abs=.01) and cam["y"] == pytest.approx((500 - out["height"] * cam["k"]) / 2, abs=.01)
    assert out["label"] == f"{cam['k'] * 100:.0f}%"


def test_the_wheel_zooms_around_the_pointer_without_drawing_again(engine):
    out = _page(engine, "wheel(-600, 500, 250); wheel(-600, 500, 250); var a = under(400, 200); wheel(-100, 400, 200); var b = under(400, 200);", extra="[a, b]")
    assert out["cam"]["k"] > _whole(out) * 1.5 and out["draws"] == 1 and out["prevented"] == 3, "滚轮归地图，页面不跟着滚"
    assert out["extra"][0] == pytest.approx(out["extra"][1], abs=.05)
    assert not out["reset"] and out["saved"]


def test_zooming_stops_at_both_ends_and_the_far_end_is_the_reset(engine):
    near = _page(engine, "for (var i = 0; i < 60; i++) wheel(-300, 10, 10);")
    assert near["cam"]["k"] == 3
    far = _page(engine, "wheel(-300, 10, 10); for (var i = 0; i < 60; i++) wheel(300, 900, 400);")
    assert far["cam"] == _page(engine)["cam"] and far["saved"] == "" and far["reset"]


def test_dragging_moves_the_map_but_never_past_its_edges(engine):
    zoom = "for (var i = 0; i < 6; i++) wheel(-300, 500, 250); var a = where();"
    out = _page(engine, zoom + "press(300, 300); move(280, 290); move(260, 310); release('md_win');", extra="a")
    assert (out["cam"]["x"], out["cam"]["y"]) == pytest.approx((out["extra"]["x"] - 40, out["extra"]["y"] + 10), abs=.02)
    assert out["selected"] is None and out["captured"] == 1, "拖完松手不算点了磁贴"
    edge = _page(engine, zoom + "press(300, 300); move(9000, 9000); release();")
    assert (edge["cam"]["x"], edge["cam"]["y"]) == (0, 0)
    other = _page(engine, zoom + "press(300, 300); move(-9000, -9000); release();")
    k = other["cam"]["k"]
    assert (other["cam"]["x"], other["cam"]["y"]) == pytest.approx((1000 - other["width"] * k, 500 - other["height"] * k), abs=.02)


def test_a_click_that_shakes_a_little_is_still_a_click(engine):
    zoom = "for (var i = 0; i < 6; i++) wheel(-300, 500, 250);"
    assert _page(engine, zoom + "press(300, 300); move(302, 301); release('md_win');")["selected"] == "md_win"
    assert _page(engine, "press(300, 300); move(360, 300); release('md_win');")["selected"] == "md_win", "整张图都看得见时没什么可拖"
    after = _page(engine, zoom + "press(300, 300); move(360, 300); release(); press(300, 300); release('md_win');")
    assert after["selected"] == "md_win", "只吞拖完那一次"


def test_the_buttons_zoom_around_the_middle_and_reset(engine):
    out = _page(engine, "buttons['zoom-in'](); buttons['zoom-in']();")
    assert out["cam"]["k"] == pytest.approx(_whole(out) * 1.25 ** 2, rel=1e-3)
    back = _page(engine, "buttons['zoom-in'](); buttons['zoom-in'](); buttons['zoom-reset']();")
    assert back["cam"] == _page(engine)["cam"] and back["saved"] == ""


def test_the_view_survives_new_data_and_the_next_visit(engine):
    steps = "for (var i = 0; i < 5; i++) wheel(-300, 700, 100);"
    first = _page(engine, steps)
    redrawn = _page(engine, steps + "var kept = view.capture(); view.dispose(); view = start(DATA, kept);")
    assert redrawn["cam"] == first["cam"]
    again = _page(engine, before=f"saved['panorama-view'] = '{first['saved']}';")
    assert [again["cam"][key] for key in "xyk"] == pytest.approx([first["cam"][key] for key in "xyk"], abs=3)
    for junk in ("x", "0,1,2", "2,3", "NaN,1,1"):
        assert _page(engine, before=f"saved['panorama-view'] = '{junk}';")["cam"] == _page(engine)["cam"], junk


def test_when_the_pane_changes_size_the_same_spot_stays_in_the_middle(engine):
    out = _page(engine, "for (var i = 0; i < 6; i++) wheel(-300, 500, 250); var a = under(500, 250); stage.clientWidth = 700; stage.clientHeight = 420; cam_fit(); var b = under(350, 210);".replace("cam_fit()", "_resize()"),
                before="var _resize; addEventListener = function (type, fn) { if (type === 'resize') _resize = fn; };", extra="[a, b]")
    assert out["extra"][0] == pytest.approx(out["extra"][1], abs=.05)


def test_going_to_a_tile_outside_the_view_brings_it_in_and_leaves_a_visible_one_alone(engine):
    corner = "for (var i = 0; i < 9; i++) wheel(-300, 0, 0); var a = where(); document.getElementById('side').scrollTop = 400;"
    out = _page(engine, corner + "questClick({target: target('[data-go]', {go: 'f_general'})});", extra="a")
    fly = [float(v) for v in re.search(r'data-fly="f_settings" style="left:([\d.]+)px;top:([\d.]+)px;width:([\d.]+)px;height:([\d.]+)px', _markup(engine)).groups()]
    cam = out["cam"]
    assert out["selected"] == "f_general" and out["side"] == 0, "右栏回到最上面：详情在那儿"
    assert cam["k"] == out["extra"]["k"] and fly[0] * cam["k"] + cam["x"] >= 0 and fly[1] * cam["k"] + cam["y"] >= 0, "弹出的面板露出来了"
    seen = _page(engine, corner + "mapClick({target: target('.tile', {id: 'acct_personal'})});", extra="a")
    assert seen["cam"] == seen["extra"]


def _markup(engine) -> str:
    return _page(engine, extra="markup")["extra"]


def test_each_side_scrolls_on_its_own():
    css = re.sub(r"/\*.*?\*/", "", render.asset("app.css").decode("utf-8"), flags=re.S)
    rule = {name: re.search(r"(?m)^" + re.escape(name) + r"\{([^}]*)\}", css).group(1) for name in (".stage", "aside", ".layout")}
    assert "overflow-y:auto" in rule["aside"] and "overscroll-behavior:contain" in rule["aside"] and "min-height:0" in rule["aside"]
    assert "overflow:clip" in rule[".stage"], "clip 而不是 hidden：hidden 的框会被焦点跳转偷偷滚走"
    assert "flex:1" in rule[".layout"] and "minmax(0,1fr)" in rule[".layout"]


def test_zoom_words_exist_in_both_languages():
    for lang in ("zh", "en"):
        i18n.set_language(lang)
        strings = render.page_data(sources.build(samples.facts()))["strings"]
        assert all(strings[key] and not strings[key].startswith("panorama.") for key in ("zoom_in", "zoom_out", "zoom_reset", "zoom_tip")), lang
