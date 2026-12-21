# -*- coding: utf-8 -*-
"""常开的页面不该一直占着 CPU / 显卡：动效闸门（``page/motion.js``）和它在配置全景、会话看板两张页面上的接线。

一直循环的 CSS 动画是这两张页面常开时几乎全部的成本（数字在 ``docs/config-panorama.md`` / ``docs/session-board.md``）。
闸门的规矩：数据刚变、或者人在页面上动鼠标 / 键盘 → 放一小段（``AWAKE_MS``）；之后给 ``body`` 加 ``calm``，样式表把循环的动画停成
静止画面。这里跑三层：闸门自己（Qt 自带的 JS 引擎 + 假时钟、假闹钟）、两张页面有没有在该叫醒的时候叫醒它、样式表里每个循环的动画
是不是都被 ``calm`` 管住。
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from PySide6.QtQml import QJSEngine
from PySide6.QtWidgets import QApplication

from pet import i18n
from pet.panorama import render, sources
from tests import panorama_samples as samples
from tests.test_panorama_page import FAKE_BROWSER, FAKE_DOM, _evaluate
from tests.test_panorama_sessions import HANG, SESSIONS_DOM, _payload, _report

PAGE = Path(render.__file__).parent / "page"
AWAKE_MS = 12000
NOTHING_NEW = '{"status": 204}'


@pytest.fixture
def engine():
    # 每个测试一个引擎：这里要换掉 Date.now，不能漏给后面的测试。QApplication 的缘由见 test_panorama_page.py 的同名 fixture。
    app = QApplication.instance() or QApplication([])
    js = QJSEngine()
    yield js
    del js, app


#: 假时钟 + 记得住类名的 body。闸门的闹钟由 FAKE_DOM 收进 ``_calm``（[{fn, ms}]），``ring()`` 让最早的那个到点。
CLOCK = """
var clock = 1700000000000; Date.now = function () { return clock; };
var bodyClass = {};
document.body.classList = {add: function (c) { bodyClass[c] = true; }, remove: function (c) { delete bodyClass[c]; },
  contains: function (c) { return !!bodyClass[c]; }};
function ring() { _calm.shift().fn(); }
function look() { return {cls: Object.keys(bodyClass).sort(), alarms: _calm.map(function (t) { return t.ms; })}; }
"""


# ───────────────────────── 闸门自己 ─────────────────────────

def _gate(engine, steps: str) -> dict:
    return _evaluate(engine, FAKE_DOM + CLOCK + render.bundle(("motion.js",)) + steps)


def test_motion_plays_for_a_while_after_something_happens_and_then_stands_still(engine):
    out = _gate(engine, """
        var gate = motionGate(document), out = {born: look()};
        gate.wake(); out.woken = look();
        clock += 5000; gate.wake(); out.again = look();
        clock += 7000; ring(); out.early = look();
        clock += 5000; ring(); out.quiet = look();
        gate.wake(); out.back = look();
        return JSON.stringify(out);""")
    assert out["born"] == {"cls": [], "alarms": []}, "没人叫它就什么都不做：没有定时器在转"
    assert out["woken"] == {"cls": [], "alarms": [AWAKE_MS]}
    assert out["again"] == {"cls": [], "alarms": [AWAKE_MS]}, "醒着的时候又有动静：只把时刻往后推，不再定一个闹钟（鼠标一动就是上百次）"
    assert out["early"] == {"cls": [], "alarms": [5000]}, "闹钟到点时离上一次动静才 7 秒：接着等剩下的 5 秒"
    assert out["quiet"] == {"cls": ["calm"], "alarms": []}, "静够了：停成静止画面，之后没有任何定时器"
    assert out["back"] == {"cls": [], "alarms": [AWAKE_MS]}


def test_the_pointer_the_keyboard_and_coming_back_to_the_page_wake_it_but_a_parked_pointer_does_not(engine):
    out = _gate(engine, """
        var woke = 0, gate = motionGate(document, {onWake: function () { woke++; }}), out = {};
        function quiet() { clock += 12000; while (_calm.length) ring(); return look().cls; }
        gate.wake(); out.first = woke; gate.wake(); out.twice = woke;
        out.calm = quiet();
        _docListeners.pointermove({screenX: 10, screenY: 20}); out.moved = look(); out.wokeOnMove = woke;
        quiet();
        _docListeners.pointermove({screenX: 10, screenY: 20}); out.parked = look().cls;
        _docListeners.pointermove({screenX: 11, screenY: 20}); out.nudged = look().cls;
        out.others = ['pointerdown', 'keydown', 'wheel'].map(function (type) { quiet(); _docListeners[type]({}); return look().cls; });
        quiet();
        document.visibilityState = 'hidden'; _docListeners.visibilitychange(); out.hidden = look().cls;
        document.visibilityState = 'visible'; _docListeners.visibilitychange(); out.shown = look().cls;
        out.woke = woke;
        return JSON.stringify(out);""")
    assert out["first"] == 0 and out["twice"] == 0, "本来就醒着：不叫 onWake（页面在那里重对节拍，醒着时重对会跳拍）"
    assert out["calm"] == ["calm"]
    assert out["moved"] == {"cls": [], "alarms": [AWAKE_MS]} and out["wokeOnMove"] == 1
    assert out["parked"] == ["calm"], "指针没挪地方的 pointermove 不算（页面自己重画时浏览器会补发一个）：不然停在页面上的鼠标让它永远停不下来"
    assert out["nudged"] == []
    assert out["others"] == [[], [], []], "点一下、按键、滚轮都算有人在"
    assert out["hidden"] == ["calm"] and out["shown"] == [], "回到这张页面（标签页重新露出来）也放一段"
    assert out["woke"] == 6


def test_motion_off_is_remembered_and_turns_the_gate_off(engine):
    out = _gate(engine, """
        var saved = {'panorama-motion': 'off'}, out = {};
        var store = {get: function (k) { return k in saved ? saved[k] : null; }, set: function (k, v) { saved[k] = v; }};
        var gate = motionGate(document, {store: store, key: 'panorama-motion'});
        out.born = look(); out.bornStill = gate.still();
        gate.wake(); _docListeners.pointermove({screenX: 1, screenY: 1}); out.poked = look();
        out.on = gate.setStill(false); out.afterOn = look(); out.savedOn = saved['panorama-motion'];
        out.off = gate.setStill(true); out.afterOff = look().cls; out.savedOff = saved['panorama-motion'];
        var plain = motionGate(document); out.plain = plain.still(); plain.setStill(true); out.plainOff = plain.still();
        return JSON.stringify(out);""")
    assert out["born"] == {"cls": ["still"], "alarms": []} and out["bornStill"] is True, "上次选了「关」：页面一开就是静止的"
    assert out["poked"] == {"cls": ["still"], "alarms": []}, "关着的时候什么都不用管：不定闹钟"
    assert out["on"] is False and out["afterOn"] == {"cls": [], "alarms": [AWAKE_MS]} and out["savedOn"] == "on", "打开：马上放一段"
    assert out["off"] is True and "still" in out["afterOff"] and out["savedOff"] == "off"
    assert out["plain"] is False and out["plainOff"] is True, "没给存的地方（看板）：照样能关，只是不记"


def test_with_a_beat_it_stops_on_a_whole_beat_so_the_last_frame_is_the_resting_look(engine):
    out = _gate(engine, """
        var gate = motionGate(document, {beat: 4000}), out = {wall: gate.runningFor() === clock};
        gate.wake(); out.atStart = gate.runningFor();
        clock += 5000; gate.wake(); out.later = gate.runningFor();
        clock += 7000; ring();
        clock += 5000; ring(); out.offBeat = look();
        clock += 3600; ring(); out.late = look();
        gate.wake(); out.restarted = gate.runningFor();
        clock += 12040; ring(); out.onBeat = look();
        clock += 100; gate.wake(); clock += 3000; gate.wake(); clock += 9000; ring(); clock += 3000; ring(); out.waiting = look();
        clock += 500; gate.wake(); out.poked = look();
        clock += 500; ring(); out.stillUp = look();
        return JSON.stringify(out);""")
    assert out["wall"] is True and out["atStart"] == 0 and out["later"] == 5000, "runningFor：动效从（重新）开始到现在多久——页面拿它对节拍"
    assert out["offBeat"] == {"cls": [], "alarms": [3000]}, "17 秒到点，离上一个整拍 1 秒：再等 3 秒到 20 秒那一拍（动画回到起点 = 静止的样子）"
    assert out["late"] == {"cls": ["calm"], "alarms": []}, "只等这一次：闹钟来晚了（被降频的后台页面）也不再等下一拍"
    assert out["restarted"] == 0, "从静止里醒来：动画从头起，拍子也从这一刻重新数"
    assert out["onBeat"] == {"cls": ["calm"], "alarms": []}, "没人打断的一段正好是 3 拍：闹钟晚到几十毫秒算踩在拍上，直接停"
    assert out["waiting"] == {"cls": [], "alarms": [1000]}
    assert out["poked"] == {"cls": [], "alarms": [1000]} and out["stillUp"] == {"cls": [], "alarms": [11500]}, \
        "等整拍的那 1 秒里又有动静：不停了，从那一下起接着放满 12 秒"


# ───────────────────────── 会话看板 ─────────────────────────

BOARD = CLOCK + """
var synced = [];
document.getElementById('board').style.setProperty = function (name, value) { synced.push(name + '=' + value); };
"""


def _board(engine, responses: list[str], steps: str) -> dict:
    setup = SESSIONS_DOM + BOARD + "location.hash = '#tok-1';\nresponses = [" + ",".join(responses) + "];\nvar out = {};\n"
    return _evaluate(engine, FAKE_DOM + FAKE_BROWSER + setup + render.bundle(render.SESSIONS_MODULES) + steps + "\nreturn JSON.stringify(out);")


def test_the_board_breathes_for_a_while_after_new_data_or_a_pointer_move_and_then_stands_still(engine):
    out = _board(engine, [_payload(_report()), NOTHING_NEW, _payload(_report(), revision=2), HANG], """
        out.painted = look(); out.synced = synced.slice();
        clock += 5000; search(''); out.repainted = synced.slice(1);
        clock += 7000; ring(); out.quiet = look();
        clock += 600; _docListeners.pointermove({screenX: 3, screenY: 4}); out.moved = look(); out.resynced = synced.slice(2);
        clock += 6000; _docListeners.pointermove({screenX: 9, screenY: 9});
        clock += 6000; ring(); clock += 6000; ring(); out.offBeat = look();
        clock += 2000; ring(); out.quietAgain = look().cls;
        tick(); out.fresh = look(); out.requests = requests.length;""")
    assert out["painted"] == {"cls": [], "alarms": [AWAKE_MS]}, "来了一份数据：放一段"
    assert out["synced"] == ["--sync=0ms"], "拍子从动效开始的那一刻数起：第一帧是每个动画的起点"
    assert out["repainted"] == ["--sync=-5000ms"], "放到一半重画（打字搜索）：新的行接着这一拍，不跳回开头"
    assert out["quiet"] == {"cls": ["calm"], "alarms": []}, "没人动、数据没变：停成静止画面"
    assert out["moved"] == {"cls": [], "alarms": [AWAKE_MS]}, "鼠标在页面上动了"
    assert out["resynced"] == ["--sync=0ms"], "从静止里醒来：动画是从头起的，拍子也从这一刻重新数（静止的样子 = 每个动画的起点，接得上）"
    assert out["offBeat"] == {"cls": [], "alarms": [2000]}, \
        "到点时离醒来 18 秒，呼吸（4 秒一口气）正在半路：等 2 秒到整拍再停——那一刻它回到最亮，和静止的样子一样"
    assert out["quietAgain"] == ["calm"]
    assert out["fresh"]["cls"] == [] and out["fresh"]["alarms"] == [AWAKE_MS] and out["requests"] == 4, "数据变了（新的一份）：又放一段"


# ───────────────────────── 配置全景 ─────────────────────────

MAP = CLOCK + """
var localStore = {};
var localStorage = {getItem: function (k) { return k in localStore ? localStore[k] : null; }, setItem: function (k, v) { localStore[k] = String(v); }};
var motionClick = null, button = document.getElementById('motion');
button.addEventListener = function (type, fn) { motionClick = fn; };
function press() { motionClick({target: button}); return {cls: look().cls, alarms: look().alarms, text: button.textContent, saved: localStore['panorama-motion']}; }
"""


def _map(engine, steps: str, before: str = "") -> dict:
    i18n.set_language("zh")
    one, two = (json.dumps(render.page_data(sources.build(samples.facts(wsl=wsl))), ensure_ascii=False) for wsl in ("pending", "ready"))
    return _evaluate(engine, FAKE_DOM + MAP + before + render.bundle(render.MODULES[:-1]) +
                     f"\nvar one = {one}, two = {two}, out = {{}};\n" + steps + "\nreturn JSON.stringify(out);")


def test_the_map_moves_for_a_while_after_every_draw_and_then_stands_still(engine):
    out = _map(engine, """
        out.loaded = look();
        var view = start(one); out.drawn = look();
        clock += 12000; ring(); out.quiet = look();
        var kept = view.capture(); view.dispose(); start(two, kept); out.redrawn = look();
        _docListeners.pointermove({screenX: 5, screenY: 6}); out.moved = look();""")
    assert out["loaded"] == {"cls": [], "alarms": []}
    assert out["drawn"] == {"cls": [], "alarms": [AWAKE_MS]}, "图画出来：线流一段"
    assert out["quiet"] == {"cls": ["calm"], "alarms": []}
    assert out["redrawn"] == {"cls": [], "alarms": [AWAKE_MS]}, "数据变了、原地重画：又流一段"
    assert out["moved"] == out["redrawn"]


def test_the_motion_switch_on_the_map_is_remembered_in_this_browser(engine):
    fresh = _map(engine, "start(one); out.text = button.textContent; out.tip = button.title; out.off = press(); out.on = press();")
    assert fresh["text"] == "动效：开" and "12 秒" in fresh["tip"], "钮上的提示说清楚「开」不是一直动"
    assert fresh["off"] == {"cls": ["still"], "alarms": [AWAKE_MS], "text": "动效：关", "saved": "off"}
    assert fresh["on"]["cls"] == [] and fresh["on"]["text"] == "动效：开" and fresh["on"]["saved"] == "on"

    kept = _map(engine, "out.loaded = look(); start(one); out.drawn = look(); out.text = button.textContent; out.on = press();",
                before="localStore['panorama-motion'] = 'off';")
    assert kept["loaded"]["cls"] == ["still"], "上次选了「关」：图还没画就先静止，磁贴不先升一遍"
    assert kept["drawn"] == {"cls": ["still"], "alarms": []} and kept["text"] == "动效：关"
    assert kept["on"] == {"cls": [], "alarms": [AWAKE_MS], "text": "动效：开", "saved": "on"}


def test_the_motion_tip_exists_in_both_languages():
    assert "motion_tip" in render.PAGE_KEYS
    for lang in ("zh", "en"):
        table = json.loads((Path(i18n.__file__).parent / "locale" / f"{lang}.json").read_text(encoding="utf-8"))
        assert table.get("panorama.ui.motion_tip"), lang


# ───────────────────────── 样式表 ─────────────────────────

def _rules(css: str) -> list[tuple[str, str]]:
    """（选择器, 声明）一条条列出来；注释先去掉，``@media`` / ``@keyframes`` 的外壳不算。"""
    return re.findall(r"([^{}]+)\{([^{}]*)\}", re.sub(r"/\*.*?\*/", "", css, flags=re.S))


def test_every_endless_animation_on_the_map_stops_when_the_page_is_calm():
    css = (PAGE / "app.css").read_text(encoding="utf-8")
    endless = [selector.strip() for selectors, body in _rules(css) if re.search(r"animation:[^;]*\binfinite\b", body)
               for selector in selectors.split(",")]
    assert len(endless) >= 11, "线上的流动、断点、云、磁贴的高光、状态点、提示条：都是一直循环的"
    assert "body.calm *:not(.tile):not(.p-cloud),body.calm *::after{animation:none!important}" in css, \
        "静下来：循环的动画全停。停掉以后线还是那种虚线、点还是那个颜色——状态不靠动来认"
    assert not re.search(r"animation:[^;}]*infinite[^;}]*!important", css), "循环的动画自己不带 !important：不然上面那条压不住"
    for selector in endless:
        subject = selector.split()[-1]
        assert "::before" not in subject, f"{selector}：calm 只管元素和 ::after"
        assert not re.match(r"\.tile(?![\w-])(?!.*::after)", subject), f"{selector}：磁贴自己被 calm 放过了"
    # 两个例外：磁贴的入场动画只放一次——停了再放（醒来时）整张图会重新升一遍；云是 38 秒一趟的慢漂，停回原位会看到它跳一下，改成原地暂停
    assert re.search(r"\.tile\{[^}]*animation:rise [^;}]*backwards", css) and "infinite" not in re.search(r"animation:rise [^;}]*", css).group(0)
    assert "body.calm .region.p-cloud{animation-play-state:paused}" in css
    assert "body.still *,body.still *::after{animation:none!important}" in css, "用户自己关掉的：照旧全停，入场动画也不放"
    assert "@media (prefers-reduced-motion:reduce){*,*::after{animation:none!important}}" in css


def test_every_effect_on_the_board_stops_when_the_page_is_calm():
    css = (PAGE / "sessions.css").read_text(encoding="utf-8")
    rules = _rules(css)
    endless = {selector.strip() for selectors, body in rules if re.search(r"animation:[\w-]+ [^;]*\binfinite\b", body)
               for selector in selectors.split(",")}
    assert len(endless) == 8
    stopped = {selector.strip() for selectors, body in rules if body.strip() == "animation:none" and "body.calm" in selectors
               for selector in selectors.split(",")}
    assert stopped and all(selector.startswith("body.calm .") for selector in stopped)
    assert {selector.split()[-1] for selector in endless} <= {selector.split()[-1] for selector in stopped}, "每个循环的效果都被 calm 点到名"
    assert all(len(re.findall(r"[.#\[:]", selector)) <= 2 for selector in endless), \
        "body.calm .x 比它们都具体（多一个元素名）：.next .fx-edge 这种两段的也压得住"
    hidden = {selector.strip() for selectors, body in rules if body.strip() == "opacity:0" and "body.calm" in selectors
              for selector in selectors.split(",")}
    assert hidden == {"body.calm .fx-top", "body.calm .fx-bottom", "body.calm .fx-right"}, \
        "在跑的行边框上那三条光：不动的时候收起来（停在半路的一截光像坏了），只剩左边的绿色条"
    assert "transition:opacity" in {selector.strip(): body for selector, body in rules}[".fx"], "三条光是淡出去、淡回来的"
    # 呼吸和星星淡不了（动画被摘掉时浏览器直接跳到静止的值）：靠「每个动画的起点 = 静止的样子」+ 闸门停在整拍上（sessions.js 给 4 秒）
    plain = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    starts = {name: re.search(r"@keyframes %s\{(?:0%%[^{]*|from)\{([^}]*)\}" % name, plain).group(1)
              for name in re.findall(r"@keyframes ([\w-]+)\{", plain)}
    assert starts["breath-edge"] == starts["breath-fill"] == "opacity:1", "呼吸从最亮起：静止时这两层就是不透明的"
    assert starts["star-twinkle"] == "transform:scale(1) rotate(0deg);opacity:1" and "translateX(0)" in starts["run-x"] and "translateY(0)" in starts["run-y"]
    periods = [float(seconds) for seconds in re.findall(r"animation:[\w-]+ ([\d.]+)s ", plain)]
    assert len(periods) == 8 and all((4 / seconds).is_integer() for seconds in periods), "每 4 秒所有动画同时回到起点：闸门就停在这种时刻"
    assert "LONGEST_CYCLE_MS = 4000" in (PAGE / "sessions.js").read_text(encoding="utf-8")
    assert "body.calm" not in "".join(selector for selector, _body in rules if "row" in selector), "底色、色条、框是静态样式：停了以后几种行照样分得开"
