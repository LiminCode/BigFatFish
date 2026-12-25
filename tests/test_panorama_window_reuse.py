# -*- coding: utf-8 -*-
"""肥鱼开的页面每张只有一扇窗：已经开着就调到前面（并换成最新内容），没开着才新开一扇。

认窗靠标题（``render.report_window_title``）。带着「翻到哪」的打开（某一组设置、某一条笔记）没法改别人窗口的网址，
所以跟着数据一起发布，页面收到自己翻过去。真的找窗、调前台在桌面上核对，这里换成假的。
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtQml import QJSEngine
from PySide6.QtWidgets import QApplication

from pet import i18n
from pet.panorama import activity, app_window, notes, reading_page, render, reports
from pet.panorama import service as service_module
from pet.panorama.service import PanoramaService
from tests import panorama_samples as samples
from tests.test_panorama_notes_page import _ok, _page, _payload
from tests.test_panorama_page import FAKE_BROWSER, FAKE_DOM, _evaluate

BOARD_URL = "http://127.0.0.1:1/report/board#TOKEN"
MAIN_URL = "http://127.0.0.1:1/#TOKEN"


@pytest.fixture(autouse=True)
def _app():
    app = QApplication.instance() or QApplication([])
    i18n.set_language("zh")
    yield app


class _Server:
    def __init__(self, resumed=True):
        self.resumed = resumed

    def start(self):
        return "http://127.0.0.1:1/"

    def page_url(self, path="/"):
        return f"http://127.0.0.1:1{path}#TOKEN"

    def stop(self):
        pass


class _Keeper:
    active = False

    def watch(self):
        pass

    def release(self):
        pass


def _facts(cfg, *, cfg_path, secret_get, api_health):
    facts = samples.facts(cfg=cfg, health=api_health[0])
    del facts["wsl"], facts["timing"]["wsl_s"]
    return facts


class _Desk:
    """假桌面：``windows`` 是 标题 → 窗口；服务开出去的新窗、调到前面的窗都记下来。"""

    def __init__(self, tmp_path, *, windows=None, server=None, reports=None, focus_ok=True, app_ok=True, spawn=None):
        self.windows = dict(windows or {})
        self.spawned, self.tabs, self.focused = [], [], []
        self.now = 100.0

        def focus(hwnd):
            self.focused.append(hwnd)
            return focus_ok

        def open_app(url):
            self.spawned.append(url)
            return app_ok

        config = SimpleNamespace(data=samples.all_on_config(), path=tmp_path / "config.json", dir=tmp_path)
        self.service = PanoramaService(
            config, health=lambda: ("ok", ""), secret_get=lambda ref: "", windows=_facts, wsl=samples.wsl_home,
            write=lambda graph, out_dir: out_dir / render.PAGE_NAME, open_page=self.tabs.append, open_app=open_app,
            find_windows=lambda title: list(self.windows.get(title, [])), focus_window=focus, clock=lambda: self.now,
            spawn=spawn or (lambda run: run()), server=server or _Server(), icon_keeper=lambda *a: _Keeper(),
            reports=reports or {"board": _board()})


def _board():
    def provider():
        return {"title": "看板"}

    return render.own_window(provider, "sessions-icon.svg", lambda: "看板")


def _data(service, name):
    return json.loads(service._report_feeds[name].latest())


# ───────────────────────── 开着就调前面，没开才新开 ─────────────────────────

def test_a_page_that_is_already_open_is_brought_forward_instead_of_opened_again(tmp_path):
    desk = _Desk(tmp_path, windows={"看板 · 大肥鱼": [11, 12]})
    assert desk.service.open_report("board") is True
    assert desk.focused == [11], "以前重复开出来的有好几扇：调最上面那一扇"
    assert desk.spawned == [] and desk.tabs == []


def test_a_page_that_is_not_open_gets_a_new_window(tmp_path):
    desk = _Desk(tmp_path, windows={"别的页 · 大肥鱼": [11]})
    assert desk.service.open_report("board") is True
    assert desk.focused == [] and desk.spawned == [BOARD_URL]


def test_the_panorama_itself_is_reused_too_and_still_collects_a_fresh_round(tmp_path):
    desk = _Desk(tmp_path, windows={"配置全景 · 大肥鱼": [7]})
    assert desk.service.open() is True
    assert desk.focused == [7] and desk.spawned == [] and desk.tabs == []
    assert desk.service.graph_payload() is not None, "照样采一轮：开着的那一页自己换成新的"


def test_a_window_windows_will_not_bring_forward_is_still_not_duplicated(tmp_path):
    desk = _Desk(tmp_path, windows={"看板 · 大肥鱼": [11]}, focus_ok=False)
    assert desk.service.open_report("board") is True
    assert desk.focused == [11] and desk.spawned == [], "系统不让换前台时它的任务栏按钮会闪；再开一扇还是重复"


def test_a_broken_window_lookup_falls_back_to_opening(tmp_path):
    desk = _Desk(tmp_path)

    def boom(title):
        raise OSError("no desktop")

    desk.service._find_windows = boom
    assert desk.service.open_report("board") is True and desk.spawned == [BOARD_URL]


def test_a_double_click_does_not_open_two_while_the_first_is_still_starting(tmp_path):
    desk = _Desk(tmp_path)
    desk.service.open_report("board")
    desk.now += 0.5                              # 浏览器还在起，窗口还没出来
    assert desk.service.open_report("board") is True
    assert desk.spawned == [BOARD_URL]
    desk.now += service_module.OPENING_S         # 过了这么久还没有窗：上一次大概没开成（或者被关掉了）
    desk.service.open_report("board")
    assert desk.spawned == [BOARD_URL, BOARD_URL]


def test_a_failed_start_does_not_swallow_the_next_click(tmp_path):
    desk = _Desk(tmp_path, app_ok=False)
    desk.service.open_report("board")
    desk.service.open_report("board")
    assert desk.tabs == [BOARD_URL, BOARD_URL], "没有应用窗口、退回普通标签页时照旧"


def test_reusing_an_off_gui_page_redoes_its_content_off_the_gui_thread(tmp_path):
    queued, built = [], []

    def provider():
        built.append(1)
        return {"title": "看板"}

    provider.off_gui = True
    render.own_window(provider, "sessions-icon.svg", lambda: "看板")
    desk = _Desk(tmp_path, windows={"看板 · 大肥鱼": [11]}, reports={"board": provider}, spawn=queued.append)
    desk.service._publish_off_gui("board")       # 那一页开过
    desk.service.open_report("board")
    assert desk.focused == [11] and built == [1] and len(queued) == 1, "新开一扇会重做内容，调前面也要；但不能占着界面线程"
    queued[0]()
    assert built == [1, 1]


# ───────────────────────── 换了端口 / 令牌：开着的窗已经接不上 ─────────────────────────

def test_windows_left_over_from_another_port_or_token_are_not_reused(tmp_path):
    desk = _Desk(tmp_path, windows={"看板 · 大肥鱼": [11]}, server=_Server(resumed=False))
    desk.service.open_report("board")
    assert desk.focused == [] and desk.spawned == [BOARD_URL], "那扇窗里是旧地址：调前面也只有一句「接不上了」"
    desk.windows["看板 · 大肥鱼"] = [22, 11]
    desk.service.open_report("board")
    assert desk.focused == [22] and len(desk.spawned) == 1, "之后开的那扇照常复用"


def test_the_real_server_says_whether_it_kept_the_port_and_token(tmp_path):
    from pet.panorama import server as srv

    path = tmp_path / "session.json"
    first = srv.PanoramaServer(srv.Router(), session=path, poll_seconds=0.02)
    first.start()
    first.stop()
    assert first.resumed is False
    second = srv.PanoramaServer(srv.Router(), session=path, poll_seconds=0.02)
    second.start()
    second.stop()
    assert second.resumed is True


# ───────────────────────── 带着「翻到哪」的打开 ─────────────────────────

def test_a_settings_jump_reaches_the_open_panorama_through_its_data(tmp_path):
    desk = _Desk(tmp_path, windows={"配置全景 · 大肥鱼": [7]})
    desk.service.open()
    assert "goto" not in json.loads(desk.service.graph_payload())["page"]
    desk.service.open(focus="work_briefing")
    first = json.loads(desk.service.graph_payload())["page"]["goto"]
    assert first["to"] == "work_briefing" and desk.spawned == []
    desk.service.open(focus="work_briefing")
    again = json.loads(desk.service.graph_payload())["page"]["goto"]
    assert again["to"] == "work_briefing" and again["id"] != first["id"], "同一组再跳一次也算新的一次"


def test_a_settings_jump_during_a_round_is_published_right_away(tmp_path):
    queued = []
    desk = _Desk(tmp_path, windows={"配置全景 · 大肥鱼": [7]})
    desk.service.open()
    desk.service._spawn = queued.append
    desk.service.open()                          # 这一轮还在路上
    assert desk.service.open(focus="work_briefing") is False
    assert json.loads(desk.service.graph_payload())["page"]["goto"]["to"] == "work_briefing"


def test_a_note_jump_reaches_the_open_notes_page_through_its_data(tmp_path):
    desk = _Desk(tmp_path, windows={"看板 · 大肥鱼": [11]})
    desk.service.open_report("board", note="某一条")
    assert _data(desk.service, "board")["page"]["goto"]["to"] == "某一条" and desk.focused == [11] and desk.spawned == []


def _boot(engine, pages: list[dict]) -> dict:
    responses = ", ".join(json.dumps({"status": 200, "data": page}) for page in pages)
    return _evaluate(engine, FAKE_DOM + FAKE_BROWSER + f"location.hash = '#TOK'; responses = [{responses}, {{\"hang\": true}}];"
                     + render.bundle(("client.js", "boot.js")) + "\nreturn JSON.stringify({opened: openedSettings});")


def _graph(revision, goto=None):
    page = {"lang": "zh-CN", "title": "t", **({"goto": goto} if goto else {})}
    return {"revision": revision, "meta": {}, "page": page}


@pytest.fixture(scope="module")
def engine():
    app = QApplication.instance() or QApplication([])
    js = QJSEngine()
    yield js
    del js, app


def test_the_open_panorama_turns_to_the_group_once_per_jump(engine):
    one, two = {"id": "a", "to": "voice"}, {"id": "b", "to": "personal"}
    assert _boot(engine, [_graph(1), _graph(2, one), _graph(3, one), _graph(4, two)])["opened"] == ["voice", "personal"]


def test_a_freshly_loaded_panorama_ignores_a_jump_that_was_made_before_it(engine):
    old = {"id": "a", "to": "voice"}
    assert _boot(engine, [_graph(1, old), _graph(2, old)])["opened"] == [], "刷新一下不该又跳回上次那组设置"


def test_the_open_notes_page_selects_the_note_it_is_sent_to(engine):
    later = json.loads(_payload(revision=2))
    later["page"]["goto"] = {"id": "a", "to": "n4"}
    out = _page(engine, [_ok(_payload()), _ok(json.dumps(later, ensure_ascii=False)), '{"hang": true}'])
    assert 'data-note="n4" aria-current="true"' in out["dom"]["rows"]


# ───────────────────────── 每张页都开成自己的窗 ─────────────────────────

def _all_reports():
    config = SimpleNamespace(data={}, get=lambda key, default=None: default)
    none = lambda: None  # noqa: E731
    return {"work_briefing": reports.work_briefing(none, config), "personal_briefing": reports.personal_briefing(none, config),
            "review": reports.review_page(none, config), "work_notes": notes.work_notes(none, config),
            "slack_watch": notes.slack_watch(none, none, config), "activity": activity.provider(None, dict, lambda work: work()),
            "reading": reading_page.provider(none, config, lambda work: work()),
            "reading_paste": reading_page.provider(none, config, lambda work: work(), paste=True)}


@pytest.mark.parametrize("name", ["work_briefing", "personal_briefing", "review", "work_notes", "slack_watch", "activity", "reading",
                                  "reading_paste"])
def test_every_page_opens_in_its_own_window_found_by_the_title_the_page_sets(name):
    build = _all_reports()[name]
    assert build.window == "app" and build.icon in render.ASSETS and (render.PAGE_DIR / build.icon).is_file()
    if name != "activity":                       # 时间轴要真的记录才建得出来；它的标题在 test_panorama_activity 里比
        assert json.loads(render.report_payload(build()))["page"]["title"] == build.window_title()


def test_no_two_pages_share_a_window_title():
    titles = [build.window_title() for build in _all_reports().values()] + [render.window_title()]
    assert len(set(titles)) == len(titles), "按标题认窗：重名就会调错窗"


def test_the_shell_already_carries_the_final_title(tmp_path):
    """数据要等一会儿（看板得去 WSL 读对话记录）：外壳一到标题就对，第二次点击才认得出它。"""
    assert "<title>看板 · 大肥鱼</title>" in render.report_shell("report", title="看板 · 大肥鱼")
    desk = _Desk(tmp_path)
    assert desk.service.report_title("board") == "看板 · 大肥鱼" and desk.service.report_title("nope") == ""


def test_the_page_modules_import_in_any_order():
    """``render → sources → activity``：谁先被导入由入口决定，另起进程才看得出循环导入（本进程里早就都导入过了）。"""
    root = Path(__file__).resolve().parent.parent
    out = subprocess.run([sys.executable, "-c", "import pet.panorama.render"], cwd=root, capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr[-500:]


# ───────────────────────── 接线：测试和旧接线碰不到真窗口 ─────────────────────────

def test_replacing_only_the_browser_never_touches_real_windows(tmp_path, monkeypatch):
    monkeypatch.setattr(app_window, "find_windows", lambda title: pytest.fail("不该去找真的窗口"))
    config = SimpleNamespace(data=samples.all_on_config(), path=tmp_path / "config.json", dir=tmp_path)
    opened = []
    service = PanoramaService(config, windows=lambda *a, **k: {}, wsl=dict, write=lambda graph, out_dir: out_dir / "p.html",
                              open_page=opened.append, spawn=lambda run: None, server=_Server(), reports={"board": _board()})
    assert service.open_report("board") is True and opened == [BOARD_URL]
