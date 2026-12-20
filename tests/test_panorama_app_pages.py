# -*- coding: utf-8 -*-
"""配置全景和工作简报也开在独立的应用窗口里（Chrome / Edge 的 ``--app``），各有自己的图标——和会话看板同一套机制。

- 全景图自己那一页（``/``）：本机服务的网址开成应用窗口，开不了退回默认浏览器；离线快照是文件，只交给默认浏览器。
- 工作简报：provider 标 ``window = "app"`` + 图标 + 窗口标题；报告外壳是几份报告共用的，图标按 provider 写进去。
- 两扇窗的图标都由 ``WindowIconKeeper`` 照看（开窗、页面载入 / 刷新时照看起来）。
"""
from __future__ import annotations

import http.client
import threading
import time
from types import SimpleNamespace
from xml.etree import ElementTree

import pytest
from PySide6.QtWidgets import QApplication

from pet import i18n
from pet.panorama import app_window, render, routes
from pet.panorama import reports as panorama_reports
from pet.panorama import server as srv
from pet.panorama.feed import Feed
from pet.panorama.service import PanoramaService
from tests import panorama_samples as samples

WAIT = 15.0
MAIN_URL = "http://127.0.0.1:1/#TOKEN"


@pytest.fixture(autouse=True)
def _app():
    app = QApplication.instance() or QApplication([])
    i18n.set_language("zh")
    yield app


class _FakeServer:
    def __init__(self, *, fail=False):
        self.fail = fail

    def start(self):
        if self.fail:
            raise OSError("no port for you")
        return "http://127.0.0.1:1/"

    def page_url(self, path="/"):
        return f"http://127.0.0.1:1{path}#TOKEN"

    def stop(self):
        pass


class _FakeKeeper:
    def __init__(self, svg, title, watched):
        self.svg, self.title, self.watched = svg, title, watched
        self.calls = []
        self.active = False

    def watch(self):
        self.calls.append("watch")
        self.active = True

    def stop(self):
        self.active = False

    def release(self):
        self.calls.append("release")
        self.active = False


def _windows_facts(cfg, *, cfg_path, secret_get, api_health):
    facts = samples.facts(cfg=cfg, health=api_health[0])
    del facts["wsl"], facts["timing"]["wsl_s"]
    return facts


class _Harness:
    def __init__(self, tmp_path, *, app_ok=True, server="fake", wsl=None, reports=None, **extra):
        self.opened, self.in_app, self.keepers = [], [], []

        def open_app(url):
            self.in_app.append(url)
            return app_ok

        def make(svg, title, watched):
            self.keepers.append(_FakeKeeper(svg, title, watched))
            return self.keepers[-1]

        config = SimpleNamespace(data=samples.all_on_config(), path=tmp_path / "config.json", dir=tmp_path)
        kwargs = {"open_page": self.opened.append, "open_app": open_app, "icon_keeper": make, **extra}
        self.service = PanoramaService(
            config, health=lambda: ("ok", "fine"), secret_get=lambda ref: "", windows=_windows_facts,
            wsl=wsl or samples.wsl_home, write=lambda facts, out_dir: out_dir / render.PAGE_NAME,
            spawn=lambda run: run(), server=_FakeServer() if server == "fake" else server, reports=reports or {},
            **kwargs)


# ───────────────────────── 全景图自己那一页：怎么开 ─────────────────────────

def test_the_panorama_page_opens_in_an_app_window_not_a_tab(tmp_path):
    h = _Harness(tmp_path)
    assert h.service.open() is True
    assert h.in_app == [MAIN_URL] and h.opened == []


def test_no_app_window_means_the_panorama_page_opens_in_the_default_browser(tmp_path):
    h = _Harness(tmp_path, app_ok=False)
    assert h.service.open() is True
    assert h.in_app == [MAIN_URL] and h.opened == [MAIN_URL], "没装 Chrome / Edge、起进程失败：照旧开标签页"
    assert h.keepers == [], "退回了普通标签页：没有应用窗口可换图标"


def test_opening_again_while_a_round_is_running_is_an_app_window_too(tmp_path):
    box = {}

    def wsl():
        box["again"] = box["h"].service.open()      # WSL 那一段还在路上：用户又点了一次菜单
        return samples.wsl_home()

    h = box["h"] = _Harness(tmp_path, wsl=wsl)
    assert h.service.open() is True and box["again"] is False
    assert h.in_app == [MAIN_URL, MAIN_URL] and h.opened == []


def test_the_offline_snapshot_is_a_file_and_only_the_default_browser_opens_it(tmp_path):
    h = _Harness(tmp_path, server=_FakeServer(fail=True))
    assert h.service.open() is True
    assert h.in_app == [], "--app 窗口开文件没有意义：离线快照照旧交给默认浏览器"
    assert h.opened == [str(tmp_path / "panorama" / render.PAGE_NAME)] or (len(h.opened) == 1 and h.opened[0].endswith(render.PAGE_NAME))


def test_a_quiet_round_opens_nothing(tmp_path):
    h = _Harness(tmp_path)
    assert h.service.open(show=False) is True
    assert h.in_app == [] and h.opened == []


def test_the_settings_group_still_rides_along_in_the_fragment(tmp_path):
    h = _Harness(tmp_path)
    h.service.open(focus="work_briefing")
    assert h.in_app == [MAIN_URL + "&settings=work_briefing"]


def test_replacing_only_the_browser_never_launches_a_real_app_window(tmp_path, monkeypatch):
    """接线的规矩：只换了 ``open_page`` 的调用方（别的测试、旧接线）不该在这台机器上真起一个 Chrome。"""
    monkeypatch.setattr(app_window, "open_app_window", lambda url, **kw: pytest.fail("不该真的起浏览器"))
    opened = []
    config = SimpleNamespace(data=samples.all_on_config(), path=tmp_path / "config.json", dir=tmp_path)
    service = PanoramaService(config, health=lambda: ("ok", "fine"), secret_get=lambda ref: "", windows=_windows_facts,
                              wsl=samples.wsl_home, write=lambda facts, out_dir: out_dir / render.PAGE_NAME,
                              open_page=opened.append, spawn=lambda run: run(), server=_FakeServer())
    assert service.open() is True
    assert opened == [MAIN_URL]


# ───────────────────────── 全景图自己那一页：图标的照看 ─────────────────────────

def test_opening_the_panorama_window_starts_looking_after_its_icon(tmp_path):
    h = _Harness(tmp_path)
    h.service.open()
    assert len(h.keepers) == 1 and h.keepers[0].calls == ["watch"]
    assert h.keepers[0].svg == render.PAGE_DIR / "panorama-icon.svg"
    assert h.keepers[0].title() == "配置全景 · 大肥鱼", "按窗口标题找窗：和页面自己设的是同一句"
    assert h.keepers[0].watched() is False, "照看到什么时候：有页面挂在全景图上等更新为止"
    h.service.stop()
    assert h.keepers[0].calls[-1] == "release", "肥鱼退出：把浏览器自己的图标还回去"


def _get(server, path, *, token=True):
    headers = {"Host": f"127.0.0.1:{server.port}"}
    if token:
        headers[srv.TOKEN_HEADER] = server.token
    connection = http.client.HTTPConnection("127.0.0.1", server.port, timeout=WAIT)
    try:
        connection.request("GET", path, headers=headers)
        response = connection.getresponse()
        return response.status, response.read()
    finally:
        connection.close()


def _pump(app, call):
    box = {}
    worker = threading.Thread(target=lambda: box.update(out=call()), daemon=True)
    worker.start()
    deadline = time.monotonic() + WAIT
    while worker.is_alive() and time.monotonic() < deadline:
        app.processEvents()
        worker.join(0.005)
    assert not worker.is_alive(), "the request never came back"
    app.processEvents()
    return box["out"]


def test_the_graph_route_says_when_the_page_has_just_loaded():
    feed, loaded = Feed(), []
    feed.publish(lambda revision: b"{}")
    server = srv.PanoramaServer(routes.build_router(feed, wait_seconds=0.05, loaded=lambda: loaded.append(1)), poll_seconds=0.02)
    server.start()
    try:
        assert _get(server, "/api/graph")[0] == 200 and loaded == [1], "不带编号 = 页面刚载入 / 刷新"
        assert _get(server, "/api/graph?after=1")[0] == 204 and loaded == [1], "带编号是在等更新：不算载入"
        assert _get(server, "/api/graph", token=False)[0] == 401 and loaded == [1], "没令牌的不算"
    finally:
        feed.close()
        server.stop()


def test_a_page_load_or_refresh_restarts_the_watch_on_the_panorama_window(tmp_path, _app):
    """走真实的本机服务：页面（重）载入时向 ``/api/graph`` 要现成的那份，服务把照看重新起来（肥鱼重启后开着的窗、F5）。"""
    h = _Harness(tmp_path, server=None)          # 不给假的：服务自己建真的那一个
    try:
        h.service.open()
        assert h.keepers[0].calls == ["watch"]
        h.keepers[0].active = False              # 20 秒快节奏过了、也没人看着：照看停了
        server = h.service._server
        assert _pump(_app, lambda: _get(server, "/api/graph"))[0] == 200
        assert h.keepers[0].calls == ["watch", "watch"]
        assert _pump(_app, lambda: _get(server, "/api/graph"))[0] == 200
        assert h.keepers[0].calls == ["watch", "watch"], "正照看着就不再从头来"
    finally:
        h.service.stop()


# ───────────────────────── 工作简报 ─────────────────────────

def test_the_work_briefing_is_marked_app_with_its_own_icon_and_window_title():
    build = panorama_reports.work_briefing(lambda: None, SimpleNamespace(data={}))
    assert getattr(build, "window", "") == "app"
    assert build.icon == "briefing-icon.svg" and (render.PAGE_DIR / build.icon).is_file()
    assert build.window_title() == "工作简报 · 大肥鱼"
    data = render.report_payload(build())
    assert "工作简报 · 大肥鱼".encode() in data, "和页面自己设的窗口标题是同一句"
    i18n.set_language("en")
    assert build.window_title() == "Daily Briefing · Big Fat Fish"


def test_the_personal_briefing_stays_a_browser_tab():
    build = panorama_reports.personal_briefing(lambda: None, SimpleNamespace(data={}))
    assert getattr(build, "window", "") == "", "只说了工作简报：个人简报照旧开标签页"


def test_opening_the_work_briefing_is_an_app_window_with_a_looked_after_icon(tmp_path):
    build = panorama_reports.work_briefing(lambda: None, SimpleNamespace(data={}))
    h = _Harness(tmp_path, reports={"work_briefing": build})
    assert h.service.open_report("work_briefing") is True
    assert h.in_app == ["http://127.0.0.1:1/report/work_briefing#TOKEN"] and h.opened == []
    assert len(h.keepers) == 1 and h.keepers[0].calls == ["watch"]
    assert h.keepers[0].svg == render.PAGE_DIR / "briefing-icon.svg" and h.keepers[0].title() == "工作简报 · 大肥鱼"


def test_the_report_shell_carries_the_icon_of_the_report_that_names_one(tmp_path):
    link = '<link rel="icon" type="image/svg+xml" href="/briefing-icon.svg">'
    assert link in render.report_shell("report", icon="briefing-icon.svg")
    assert 'rel="icon"' not in render.report_shell("report"), "外壳是几份报告共用的：没点名图标的不带"
    assert 'rel="icon"' not in render.report_shell("report", icon="../render.py"), "只认登记过的静态文件"
    assert render.report_shell("sessions", icon="sessions-icon.svg").count('rel="icon"') == 1, "看板外壳里本来就有：不写两遍"

    build = panorama_reports.work_briefing(lambda: None, SimpleNamespace(data={}))
    h = _Harness(tmp_path, reports={"work_briefing": build, "plain": lambda: {}})
    assert h.service.report_icon("work_briefing") == "briefing-icon.svg"
    assert h.service.report_icon("plain") == "" and h.service.report_icon("nope") == ""
    server = srv.PanoramaServer(routes.build_router(Feed(), settings=h.service, wait_seconds=0.05), poll_seconds=0.02)
    server.start()
    try:
        status, body = _get(server, "/report/work_briefing", token=False)
        assert status == 200 and link.encode() in body
        status, body = _get(server, "/report/plain", token=False)
        assert status == 200 and b'rel="icon"' not in body
    finally:
        server.stop()


# ───────────────────────── 图标本身 ─────────────────────────

def _tile(name: str) -> str:
    svg = ElementTree.fromstring(render.asset(name))
    background = svg.find("{http://www.w3.org/2000/svg}rect")
    assert svg.get("viewBox") == "0 0 32 32" and background.get("width") == "32" and background.get("height") == "32"
    return background.get("fill")


def test_each_window_has_its_own_solid_tile_icon():
    names = ("sessions-icon.svg", "panorama-icon.svg", "briefing-icon.svg")
    for name in names:
        assert render.ASSETS[name] == "image/svg+xml", "公开的静态文件：浏览器取页面图标时不带令牌"
        text = render.asset(name).decode("utf-8")
        assert "currentColor" not in text, "任务栏里没有字色可继承，颜色要写死"
        assert "<script" not in text and "href" not in text
    assert len({_tile(name) for name in names}) == 3, "三扇窗在任务栏上靠底色分开"


def test_the_panorama_shell_names_its_icon_and_the_offline_snapshot_does_not():
    link = '<link rel="icon" type="image/svg+xml" href="/panorama-icon.svg">'
    assert link in render.shell()
    snapshot = render.render({"nodes": [], "edges": [], "meta": {}})
    assert "panorama-icon.svg" not in snapshot, "离线快照是一个文件：/panorama-icon.svg 在它那儿不存在"
