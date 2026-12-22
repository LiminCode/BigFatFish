# -*- coding: utf-8 -*-
"""配置全景的深色 / 浅色：顶栏的钮只换这一张、记在浏览器里；没点过就跟肥鱼的主题；换主题不重画。"""
from __future__ import annotations

import json
import re

import pytest
from PySide6.QtQml import QJSEngine
from PySide6.QtWidgets import QApplication

from pet import i18n
from pet.panorama import render, sources
from pet.panorama.service import PanoramaService
from tests import panorama_samples as samples
from tests.test_panorama_page import FAKE_DOM, _evaluate
from tests.test_panorama_service import _config, _windows_facts

LIGHT = ':root[data-theme="light"]'
PAGE = FAKE_DOM + """
document.documentElement.dataset = {};
var saved = {}, localStorage = {getItem: function (k) { return k in saved ? saved[k] : null; }, setItem: function (k, v) { saved[k] = v; }};
var click; document.getElementById('theme').addEventListener = function (type, fn) { click = fn; };
var draws = 0, map = document.getElementById('map'), markup = '';
Object.defineProperty(map, 'innerHTML', {get: function () { return markup; }, set: function (v) { markup = v; draws++; }});
function look() { return {theme: document.documentElement.dataset.theme, text: document.getElementById('theme').textContent,
  tip: document.getElementById('theme').title, saved: saved['panorama-theme'], draws: draws}; }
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


def _page(engine, steps: str = "", *, theme: str = "dark", before: str = "") -> dict:
    data = json.dumps(render.page_data(sources.build(samples.facts()), theme=theme), ensure_ascii=False)
    return _evaluate(engine, PAGE + before + render.bundle(render.MODULES[:-1]) + f"\nvar early = document.documentElement.dataset.theme;"
                     f"var DATA = {data}; var view = start(DATA);\n" + steps + "\nvar out = look(); out.early = early || ''; return JSON.stringify(out);")


def test_until_the_button_is_used_the_map_follows_the_pets_theme(engine):
    dark, light = _page(engine), _page(engine, theme="light")
    assert (dark["theme"], dark["text"]) == ("dark", "浅色") and (light["theme"], light["text"]) == ("light", "深色"), "钮上写的是点了会换成什么"
    assert "saved" not in dark and dark["tip"]


def test_the_button_switches_only_this_page_without_drawing_the_map_again(engine):
    once, twice = _page(engine, "click();"), _page(engine, "click(); click();")
    assert (once["theme"], once["text"], once["saved"]) == ("light", "深色", "light")
    assert (twice["theme"], twice["saved"]) == ("dark", "dark")
    assert once["draws"] == _page(engine)["draws"] == 1


def test_a_choice_made_before_wins_over_the_pet_and_is_applied_before_the_data_arrives(engine):
    out = _page(engine, theme="dark", before="saved['panorama-theme'] = 'light';")
    assert out["early"] == "light" and out["theme"] == "light" and out["text"] == "深色"
    junk = _page(engine, theme="light", before="saved['panorama-theme'] = 'purple';")
    assert junk["early"] == "" and junk["theme"] == "light"


def test_the_choice_survives_new_data(engine):
    out = _page(engine, "click(); var kept = view.capture(); view.dispose(); view = start(DATA, kept);")
    assert out["theme"] == "light" and out["text"] == "深色"


@pytest.mark.parametrize("preference", ["light", "dark"])
def test_the_service_tells_the_page_which_theme_the_pet_uses(tmp_path, preference):
    class Config:
        data, path, dir = samples.all_on_config(), tmp_path / "config.json", tmp_path

        @staticmethod
        def get(key, default=None):
            return {"theme": preference} if key == "context_menu_appearance" else default

    service = PanoramaService(Config(), windows=_windows_facts, wsl=lambda: samples.facts()["wsl"], open_page=lambda url: None,
                              secret_get=lambda ref: "", spawn=lambda run: run(), server=False)
    service.open()
    assert json.loads(service._feed.latest())["page"]["theme"] == preference


# ───────────────────────── 样式表 ─────────────────────────

def _css() -> str:
    return re.sub(r"/\*.*?\*/", "", render.asset("app.css").decode("utf-8"), flags=re.S)


def _table(css: str, selector: str) -> dict:
    body = css[css.index(selector + "{") + len(selector) + 1:]
    return dict(part.strip().split(":", 1) for part in body[:body.index("}")].split(";") if part.strip())


def test_both_colour_tables_name_the_same_things():
    css = _css()
    dark, light = _table(css, ":root"), _table(css, LIGHT)
    assert set(dark) == set(light), set(dark) ^ set(light)
    assert dark["color-scheme"] == "dark" and light["color-scheme"] == "light"


def test_no_rule_outside_the_tables_brings_its_own_colour():
    """规则里写死一个颜色，那一处就只有一种主题好看。例外：磁贴（底色两套共用，上面是白字和亮的状态点）、开关上的圆钮。"""
    css = _css()
    rules = css[css.index("*{box-sizing"):]
    offenders = [f"{selector.strip()}: {colour}" for selector, body in re.findall(r"([^{}]+)\{([^{}]*)\}", rules)
                 for colour in re.findall(r"#[0-9a-fA-F]{3,8}\b", re.sub(r"color-mix\([^;]*", "", body))
                 if ".tile" not in selector and "role=switch" not in selector]
    assert offenders == []


def test_every_variable_the_page_and_the_timeline_use_is_defined():
    """右栏里的时间轴和报告页共用 ``activity.css``：它要的颜色在这张页面上也得有，不然那块底色悄悄没了、白字落在白底上。"""
    css, tokens = _css(), render.asset("tokens.css").decode("utf-8")
    known = set(_table(css, ":root")) | set(re.findall(r"(--m-[a-z-]+):", tokens)) | set(re.findall(r"[{;](--[a-z-]+):", css))
    drawn = render.asset("draw.js").decode("utf-8") + render.asset("interact.js").decode("utf-8")
    known |= set(re.findall(r"(--[a-z-]+):", drawn)) | {"--aside-w"}
    used = set(re.findall(r"var\((--[a-z0-9-]+)", css + render.asset("activity.css").decode("utf-8")))
    assert used <= known, sorted(used - known)


def _luminance(colour: str) -> float:
    r, g, b = (int(v) / 255 for v in re.findall(r"\d+", colour)) if colour.startswith("rgb") else \
        (int(colour.lstrip("#").ljust(6, colour[-1])[i:i + 2], 16) / 255 for i in (0, 2, 4))
    return sum(k * (v / 12.92 if v <= .03928 else ((v + .055) / 1.055) ** 2.4) for k, v in zip((.2126, .7152, .0722), (r, g, b)))


@pytest.mark.parametrize("selector", [":root", LIGHT])
@pytest.mark.parametrize("ink, paper, least", [("--text", "--panel", 7), ("--muted", "--panel", 4.5), ("--muted", "--bg", 4.5), ("--strong", "--chip-on", 7),
                                               ("--muted", "--chip", 4.5), ("--soft", "--sheet", 7), ("--warn", "--note-warn", 3.5), ("--bad", "--note-bad", 3.5)])
def test_text_is_readable_in_both_themes(selector, ink, paper, least):
    table = _table(_css(), selector)
    a, b = sorted((_luminance(table[ink]), _luminance(table[paper])), reverse=True)
    assert (a + .05) / (b + .05) >= least, f"{ink} 在 {paper} 上只有 {(a + .05) / (b + .05):.2f}"
