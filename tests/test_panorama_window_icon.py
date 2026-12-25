# -*- coding: utf-8 -*-
"""会话看板的应用窗口要一个清楚的任务栏图标。

Chrome / Edge 的 ``--app`` 窗口拿 16 px 的页面图标放大当窗口图标，是糊的；任务栏又只在建按钮时读一次图标。
所以肥鱼找到那扇窗、换上按系统尺寸现画的图标、再让任务栏重建那个按钮（``window_icon.WindowIconKeeper``）。
这里测照看的节奏和服务怎么接上它；真窗口、真任务栏在 PR 的实机记录里。
"""
from __future__ import annotations

import sys
import threading
from types import SimpleNamespace

import pytest
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication

from pet import i18n
from pet.panorama import render, window_icon
from pet.panorama import sessions as panorama_sessions
from pet.panorama.service import PanoramaService
from tests import panorama_samples as samples

SVG = render.PAGE_DIR / "sessions-icon.svg"


@pytest.fixture(autouse=True)
def _app():
    yield QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def _icon_handles(monkeypatch):
    """``QImage.toHICON`` 只有 Windows 有；别的平台给个按边长区分的假句柄，照看的节奏照样测。"""
    if not hasattr(QImage, "toHICON"):
        monkeypatch.setattr(window_icon.WindowIconKeeper, "_icon", lambda self, size: 1000 + size)


class _Browser:
    """假的浏览器窗口：记着自己的大小图标；``revert`` 模拟浏览器把它那张糊的设回去。"""

    def __init__(self):
        self.icons = {window_icon.ICON_SMALL: 1, window_icon.ICON_BIG: 2}
        self.retabbed = 0

    def send(self, hwnd, msg, wparam, lparam):
        assert hwnd == 7
        if msg == window_icon.WM_GETICON:
            return self.icons[wparam]
        if msg == window_icon.WM_SETICON:
            self.icons[wparam] = lparam
            return 0
        raise AssertionError(msg)

    def retab(self, hwnd):
        assert hwnd == 7
        self.retabbed += 1

    def revert(self):
        self.icons = {window_icon.ICON_SMALL: 1, window_icon.ICON_BIG: 2}


def _keeper(browser, *, watched=lambda: True, now=None, title="会话看板 · 大肥鱼"):
    clock = now if now is not None else [0.0]
    asked = []

    def find(wanted):
        asked.append(wanted)
        return [7]

    keeper = window_icon.WindowIconKeeper(SVG, lambda: title, watched, find=find, sizes=lambda: (20, 40),
                                          send=browser.send, retab=browser.retab, clock=lambda: clock[0])
    return keeper, clock, asked


def test_the_window_gets_crisp_icons_and_the_taskbar_button_is_rebuilt_once():
    browser = _Browser()
    keeper, _clock, asked = _keeper(browser)
    keeper.watch()
    assert asked == ["会话看板 · 大肥鱼"], "按看板的窗口标题找"
    small, big = browser.icons[window_icon.ICON_SMALL], browser.icons[window_icon.ICON_BIG]
    assert small not in (0, 1) and big not in (0, 2) and small != big
    assert browser.retabbed == 1 and keeper.applied == 1, "任务栏只在建按钮时读图标：换完重建一次"
    keeper.check()
    assert browser.retabbed == 1 and keeper.applied == 1, "图标还是自己的：不再动它，按钮也不再重建"
    browser.revert()
    keeper.check()
    assert browser.icons[window_icon.ICON_BIG] == big and browser.retabbed == 2, "浏览器设回糊的那张（刷新 / 换 DPI）：再换回来"


def test_quitting_gives_the_browser_its_own_icons_back():
    browser = _Browser()
    keeper, _clock, _asked = _keeper(browser)
    keeper.watch()
    assert browser.icons[window_icon.ICON_BIG] != 2
    keeper.release()
    assert browser.icons == {window_icon.ICON_SMALL: 1, window_icon.ICON_BIG: 2}, "肥鱼画的图标随肥鱼进程没了，窗口不能剩个空的"
    assert browser.retabbed == 2 and not keeper.active
    keeper.release()
    assert browser.retabbed == 2, "还过了就不再动"


def test_fast_for_twenty_seconds_then_slow_while_the_board_is_open_then_stop():
    browser, watching = _Browser(), [True]
    keeper, clock, _asked = _keeper(browser, watched=lambda: watching[0])
    keeper.watch()
    assert keeper.active and keeper._timer.interval() == window_icon.FAST_MS
    clock[0] = window_icon.FAST_FOR_S - 1
    keeper.check()
    assert keeper._timer.interval() == window_icon.FAST_MS, "开窗后 20 秒内：页面载完、浏览器设完图标的那一刻要赶上"
    clock[0] = window_icon.FAST_FOR_S + 1
    keeper.check()
    assert keeper.active and keeper._timer.interval() == window_icon.SLOW_MS, "之后有页面开着：慢慢看"
    watching[0] = False
    keeper.check()
    assert not keeper.active, "没有页面开着：什么都不跑"


@pytest.mark.skipif(sys.platform != "win32", reason="window messages are a Windows thing")
def test_a_browser_window_that_hangs_does_not_hang_the_fish():
    """窗口那边的线程不收消息：问它图标要在限时内放弃，这一次就不动它。"""
    import ctypes

    ready, done, box = threading.Event(), threading.Event(), {}

    def window_that_never_answers():
        create = ctypes.WinDLL("user32").CreateWindowExW
        create.argtypes = [ctypes.c_ulong, ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_ulong, *[ctypes.c_int] * 4, *[ctypes.c_void_p] * 4]
        create.restype = ctypes.c_void_p
        box["hwnd"] = create(0, "STATIC", "hung", 0, 0, 0, 0, 0, ctypes.c_void_p(-3), None, None, None)     # HWND_MESSAGE：只收消息、看不见
        ready.set()
        done.wait(60)

    thread = threading.Thread(target=window_that_never_answers, daemon=True)
    thread.start()
    assert ready.wait(15) and box["hwnd"]
    retabbed = []
    keeper = window_icon.WindowIconKeeper(SVG, lambda: "x", lambda: False, find=lambda title: [box["hwnd"]], sizes=lambda: (20, 40),
                                          retab=retabbed.append)
    checked = threading.Thread(target=keeper.check, daemon=True)
    checked.start()
    checked.join(15)
    hung = checked.is_alive()
    done.set()
    thread.join(15)
    assert not hung and keeper.applied == 0 and retabbed == []


def test_a_failing_lookup_does_not_escape_to_the_gui_thread():
    browser = _Browser()
    keeper = window_icon.WindowIconKeeper(SVG, lambda: "x", lambda: False, find=lambda title: 1 / 0, sizes=lambda: (20, 40),
                                          send=browser.send, retab=browser.retab)
    keeper.watch()
    assert keeper.applied == 0 and keeper.active


def test_the_icon_is_drawn_at_the_size_asked_with_sharp_edges():
    image = window_icon.render_icon(SVG, 40)
    assert (image.width(), image.height()) == (40, 40)
    assert image.pixelColor(10, 20) == QColor("#ffffff"), "第一根柱子里是纯白"
    assert image.pixelColor(30, 30) == QColor("#2a8a80"), "柱子下面是底色"
    row = [image.pixelColor(x, 12) for x in range(4, 36)]
    blended = [c for c in row if c not in (QColor("#ffffff"), QColor("#2a8a80"))]
    assert len(blended) <= 6, f"三根柱子六条边，每条最多一个过渡像素（从 16 px 放大上来的会糊出一片）：{len(blended)}"


# ───────────────────────── 服务：看板开窗 / 页面载入时照看起来 ─────────────────────────

class _FakeServer:
    def start(self):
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

    def release(self):
        self.calls.append("release")
        self.active = False


def _service(tmp_path, *, icon="sessions-icon.svg", app_ok=True):
    keepers = []

    def provider():
        return {"title": "Board"}

    provider.window = "app"
    provider.off_gui = True
    if icon:
        provider.icon = icon
        provider.window_title = lambda: "Board · Fish"

    def make(svg, title, watched):
        keepers.append(_FakeKeeper(svg, title, watched))
        return keepers[-1]

    config = SimpleNamespace(data=samples.all_on_config(), path=tmp_path / "config.json", dir=tmp_path)
    service = PanoramaService(config, windows=lambda *a, **k: {}, wsl=dict, write=lambda graph, out_dir: out_dir / "p.html",
                              open_page=lambda url: None, open_app=lambda url: app_ok, spawn=lambda run: None,
                              server=_FakeServer(), reports={"board": provider}, icon_keeper=make)
    return service, keepers


def test_opening_the_board_window_starts_looking_after_its_icon(tmp_path):
    service, keepers = _service(tmp_path)
    assert service.open_report("board") is True
    assert len(keepers) == 1 and keepers[0].calls == ["watch"]
    assert keepers[0].svg == SVG and keepers[0].title() == "Board · Fish"
    assert keepers[0].watched() is False, "照看到什么时候：有页面挂在看板上等更新为止"
    service.stop()
    assert keepers[0].calls[-1] == "release", "肥鱼退出：把浏览器自己的图标还回去"


def test_a_page_load_or_refresh_restarts_the_watch_when_it_had_stopped(tmp_path):
    service, keepers = _service(tmp_path)
    service.report("board", None, 0)            # 页面载入 / F5：先要一份现成的
    QApplication.processEvents()                # 请求线程排给界面线程的那一下
    assert len(keepers) == 1 and keepers[0].calls == ["watch"], "肥鱼重启后开着的看板、刷新过的看板：也换回清楚的"
    service.report("board", None, 0)
    QApplication.processEvents()
    assert keepers[0].calls == ["watch"], "正照看着就不再从头来"


@pytest.mark.parametrize("opened_before", [False, True])
def test_a_page_load_that_arrives_after_stop_does_not_start_looking_again(tmp_path, opened_before):
    """页面载入是请求线程排给界面线程的；肥鱼正好在这中间停了服务。停了就是停了：图标已经还给浏览器，也不能再留一个
    在跑的计时器——没人会来停它，服务被别的线程回收时 Qt 停不掉它，到点就是原生崩溃（docs/troubleshooting.md）。"""
    service, keepers = _service(tmp_path)
    if opened_before:
        service.open_report("board")
    page = threading.Thread(target=lambda: service.report("board", None, 0), daemon=True)
    page.start()
    page.join(15)
    assert not page.is_alive()
    service.stop()
    QApplication.processEvents()                # 排着队的「页面载入了」现在才轮到
    assert len(keepers) == int(opened_before)
    assert all(keeper.calls[-1] == "release" for keeper in keepers)


def test_no_icon_or_no_app_window_means_nothing_to_look_after(tmp_path):
    service, keepers = _service(tmp_path, icon="")
    service.open_report("board")
    service.report("board", None, 0)
    QApplication.processEvents()
    assert keepers == []
    service, keepers = _service(tmp_path, app_ok=False)
    service.open_report("board")
    assert keepers == [], "退回了普通标签页：没有应用窗口可换"


def test_the_session_board_names_its_icon_and_window_title():
    build = panorama_sessions.provider(panorama_sessions.BoardScanner(), dict, lambda work: work())
    assert (render.PAGE_DIR / build.icon).is_file() and build.icon == "sessions-icon.svg"
    i18n.set_language("zh")
    assert build.window_title() == "会话看板 · 大肥鱼"
    i18n.set_language("en")
    assert build.window_title() == "Session board · Big Fat Fish"
    data = render.report_payload({"title": "Session board"}, page="sessions")
    assert b'"title":"Session board \\u00b7 Big Fat Fish"' in data or "Session board · Big Fat Fish".encode() in data, \
        "和页面自己设的窗口标题是同一句"
