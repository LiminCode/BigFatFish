# -*- coding: utf-8 -*-
"""会话看板在独立的应用窗口里开（Chrome / Edge 的 ``--app``：没有标签栏、地址栏、书签栏），好长时间挂着当看板。

服务按 provider 的 ``window`` 属性决定怎么开：``"app"`` 走应用窗口，起不来（没装 Chrome / Edge、起进程失败）退回默认浏览器；
其余报告照旧交给默认浏览器。
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QApplication

from pet import notification_center as nc
from pet.panorama import app_window
from pet.panorama import sessions as panorama_sessions
from pet.panorama.service import PanoramaService
from tests import panorama_samples as samples


@pytest.fixture(autouse=True)
def _app():
    yield QApplication.instance() or QApplication([])


class _FakeServer:
    def start(self):
        return "http://127.0.0.1:1/"

    def page_url(self, path="/"):
        return f"http://127.0.0.1:1{path}#TOKEN"

    def stop(self):
        pass


def _service(tmp_path, *, window, app_ok=True):
    opened, in_app = [], []

    def provider():
        return {}

    if window:
        provider.window = window

    def open_app(url):
        in_app.append(url)
        return app_ok

    config = SimpleNamespace(data=samples.all_on_config(), path=tmp_path / "config.json", dir=tmp_path)
    service = PanoramaService(config, windows=lambda *a, **k: {}, wsl=dict, write=lambda facts, out_dir: out_dir / "p.html",
                              open_page=opened.append, open_app=open_app, spawn=lambda run: None, server=_FakeServer(),
                              reports={"board": provider})
    return service, opened, in_app


# ───────────────────────── 服务：按 provider 的 window 选怎么开 ─────────────────────────

def test_a_report_marked_app_opens_in_an_app_window_not_a_tab(tmp_path):
    service, opened, in_app = _service(tmp_path, window="app")
    assert service.open_report("board") is True
    assert in_app == ["http://127.0.0.1:1/report/board#TOKEN"] and opened == []


def test_no_app_window_falls_back_to_the_default_browser(tmp_path):
    service, opened, in_app = _service(tmp_path, window="app", app_ok=False)
    assert service.open_report("board") is True
    assert in_app == ["http://127.0.0.1:1/report/board#TOKEN"] and opened == in_app, "开不了应用窗口：照旧开标签页"


def test_other_reports_still_open_in_the_default_browser(tmp_path):
    service, opened, in_app = _service(tmp_path, window="")
    assert service.open_report("board") is True
    assert opened == ["http://127.0.0.1:1/report/board#TOKEN"] and in_app == []


def test_the_session_board_is_marked_app():
    build = panorama_sessions.provider(panorama_sessions.BoardScanner(), dict, lambda work: work())
    assert getattr(build, "window", "") == "app"


# ───────────────────────── 起应用窗口 ─────────────────────────

def test_the_app_window_is_chrome_with_the_url_behind_app(monkeypatch):
    spawned = []
    monkeypatch.setattr(app_window, "browser_exe", lambda: r"C:\Chrome\chrome.exe")
    assert app_window.open_app_window("http://127.0.0.1:1/report/sessions#T", spawn=spawned.append) is True
    assert spawned == [[r"C:\Chrome\chrome.exe", "--app=http://127.0.0.1:1/report/sessions#T"]]


def test_no_browser_or_a_failed_spawn_says_no(monkeypatch):
    monkeypatch.setattr(app_window, "browser_exe", lambda: "")
    assert app_window.open_app_window("http://x/#T", spawn=lambda argv: pytest.fail("没有浏览器不该起进程")) is False

    def boom(argv):
        raise OSError("denied")

    monkeypatch.setattr(app_window, "browser_exe", lambda: r"C:\Chrome\chrome.exe")
    assert app_window.open_app_window("http://x/#T", spawn=boom) is False


def test_chrome_first_then_edge(monkeypatch, tmp_path):
    edge = tmp_path / "msedge.exe"
    edge.write_bytes(b"")
    monkeypatch.setattr(nc, "chrome_exe", lambda: r"C:\Chrome\chrome.exe")
    assert app_window.browser_exe() == r"C:\Chrome\chrome.exe"
    monkeypatch.setattr(nc, "chrome_exe", lambda: "")
    monkeypatch.setattr(nc, "_registry_app_path", lambda name: str(edge) if name == "msedge.exe" else "")
    assert app_window.browser_exe() == str(edge)
    monkeypatch.setattr(nc, "_registry_app_path", lambda name: "")
    monkeypatch.setattr(app_window, "EDGE_FALLBACKS", (str(tmp_path / "missing.exe"),))
    assert app_window.browser_exe() == ""
