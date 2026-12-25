# -*- coding: utf-8 -*-
"""给浏览器开的应用窗口换一个清楚的图标（Windows）。

肥鱼的页面开在 Chrome / Edge 的 ``--app`` 窗口里，浏览器拿页面图标当标题栏和任务栏图标。
但它总是取 16 px 的那一张、再放大到窗口要的尺寸（大图标 40 px 左右），给 SVG 或一整套大 PNG 都一样：边是糊的。
所以肥鱼自己来：找到那扇窗（类名 ``Chrome_WidgetWin_1`` + 标题正好是那张页的窗口标题），用 ``WM_SETICON`` 换上按系统
图标尺寸现画的 SVG（``page/`` 下那张页自己的图标，同一个源）。

任务栏只在**建按钮的时候**读一次窗口图标，之后的 ``WM_SETICON`` 它不理（2026-12-07 实机：标题栏换了，任务栏不变）。
所以换完图标再用 ``ITaskbarList`` 把那扇窗的按钮删掉、加回来（``DeleteTab`` / ``AddTab``）：窗口本身不动、不抢焦点，
按钮重建时读到的就是新图标；代价是按钮可能挪到任务栏末尾。只在真换了图标时做。

浏览器在页面载入、刷新（F5）、换 DPI 时会把它自己那张糊的再设回去，所以这不是设一次就完：

- ``watch()``：刚开窗、页面刚载入时调（肥鱼重启后，开着的页自己重连上来也算载入）。每 0.5 秒看一次、看 20 秒——页面载完、浏览器设完它那张以后，下一次就换回来。
- 之后只要有页面开着（``watched()``），每 10 秒看一次；没人看了就停，什么都不跑。

给窗口发消息要等它那边的线程回话。那边卡死了不能连累鱼：最多等 ``SEND_LIMIT_MS``，这一次就不动它，下次再看。

只在界面线程上用（``QTimer``、``QImage``）。不是 Windows 时什么都不做。
"""
from __future__ import annotations

import ctypes
import logging
import sys
import time
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QObject, QRectF, Qt, QTimer
from PySide6.QtGui import QImage, QPainter
from PySide6.QtSvg import QSvgRenderer

log = logging.getLogger(__name__)

WM_GETICON, WM_SETICON = 0x007F, 0x0080
ICON_SMALL, ICON_BIG = 0, 1
SMTO_ABORTIFHUNG, SEND_LIMIT_MS = 0x0002, 300
SM_CXICON, SM_CXSMICON = 11, 49
#: Chrome 和 Edge 的顶层窗口都是这个类名
BROWSER_CLASS = "Chrome_WidgetWin_1"
FAST_MS, FAST_FOR_S, SLOW_MS = 500, 20.0, 10_000
CLSID_TASKBARLIST = "{56FDF344-FD6D-11d0-958A-006097C9A090}"
IID_ITASKBARLIST = "{56FDF342-FD6D-11d0-958A-006097C9A090}"


def _user32():
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.EnumWindows.argtypes = [ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM), wintypes.LPARAM]
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.SendMessageTimeoutW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM, wintypes.UINT,
                                           wintypes.UINT, ctypes.POINTER(ctypes.c_size_t)]
    user32.SendMessageTimeoutW.restype = ctypes.c_ssize_t
    user32.GetSystemMetrics.argtypes = [ctypes.c_int]
    return user32


def send_message(hwnd: int, msg: int, wparam: int, lparam: int) -> int:
    """给一扇窗发消息、要回它的答复；它没在限时内回话（或者窗已经没了）抛 ``TimeoutError``。"""
    answer = ctypes.c_size_t()
    if not _user32().SendMessageTimeoutW(hwnd, msg, wparam, lparam, SMTO_ABORTIFHUNG, SEND_LIMIT_MS, ctypes.byref(answer)):
        raise TimeoutError(f"window {hwnd:#x} did not answer")
    return int(answer.value)


def find_windows(title: str) -> list[int]:
    """看得见的、浏览器类名的、标题正好是 ``title`` 的顶层窗口。"""
    from ctypes import wintypes

    user32 = _user32()
    found: list[int] = []
    text = ctypes.create_unicode_buffer(512)
    kind = ctypes.create_unicode_buffer(64)

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def visit(hwnd, _lparam):
        if user32.IsWindowVisible(hwnd) and user32.GetClassNameW(hwnd, kind, 64) and kind.value == BROWSER_CLASS:
            user32.GetWindowTextW(hwnd, text, 512)
            if text.value == title:
                found.append(int(hwnd))
        return True

    user32.EnumWindows(visit, 0)
    return found


def icon_sizes() -> tuple[int, int]:
    """（小图标, 大图标）的边长：和浏览器自己设图标时用的系统尺寸一样（按系统 DPI，125% 时是 20 / 40）。"""
    user32 = _user32()
    return max(16, int(user32.GetSystemMetrics(SM_CXSMICON))), max(32, int(user32.GetSystemMetrics(SM_CXICON)))


class _Guid(ctypes.Structure):
    _fields_ = [("d1", ctypes.c_ulong), ("d2", ctypes.c_ushort), ("d3", ctypes.c_ushort), ("d4", ctypes.c_ubyte * 8)]


class TaskbarTabs:
    """``ITaskbarList`` 的那两下：把一扇窗的任务栏按钮删掉再加回来，任务栏就重新读它的图标。界面线程上用（COM 已由 Qt 初始化）。"""

    def __init__(self) -> None:
        self._ptr = None
        self._vtbl = None

    def _ensure(self) -> bool:
        if self._ptr is not None:
            return True
        ole32 = ctypes.OleDLL("ole32")
        ole32.CoInitialize(None)                       # Qt 的界面线程上已经初始化过，这里只是 S_FALSE
        clsid, iid, ptr = _Guid(), _Guid(), ctypes.c_void_p()
        ole32.CLSIDFromString(ctypes.c_wchar_p(CLSID_TASKBARLIST), ctypes.byref(clsid))
        ole32.CLSIDFromString(ctypes.c_wchar_p(IID_ITASKBARLIST), ctypes.byref(iid))
        ole32.CoCreateInstance(ctypes.byref(clsid), None, 1, ctypes.byref(iid), ctypes.byref(ptr))   # CLSCTX_INPROC_SERVER
        vtbl = ctypes.cast(ctypes.cast(ptr, ctypes.POINTER(ctypes.c_void_p))[0], ctypes.POINTER(ctypes.c_void_p))
        ctypes.WINFUNCTYPE(ctypes.HRESULT, ctypes.c_void_p)(vtbl[3])(ptr)            # HrInit
        self._ptr, self._vtbl = ptr, vtbl
        return True

    def refresh(self, hwnd: int) -> None:
        from ctypes import wintypes

        self._ensure()
        call = ctypes.WINFUNCTYPE(ctypes.HRESULT, ctypes.c_void_p, wintypes.HWND)
        call(self._vtbl[5])(self._ptr, hwnd)      # DeleteTab
        call(self._vtbl[4])(self._ptr, hwnd)      # AddTab


def render_icon(svg: Path, size: int) -> QImage:
    """把 SVG 画成 ``size`` × ``size`` 的图（透明底、抗锯齿）。"""
    image = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    QSvgRenderer(str(svg)).render(painter, QRectF(0, 0, size, size))
    painter.end()
    return image


class WindowIconKeeper(QObject):
    """照看标题为 ``title()`` 的浏览器窗口，让它一直用 ``svg`` 画出来的图标（见模块说明）。"""

    def __init__(self, svg: Path, title: Callable[[], str], watched: Callable[[], bool], *,
                 find: Callable[[str], list[int]] | None = None, sizes: Callable[[], tuple[int, int]] | None = None,
                 send: Callable[[int, int, int, int], int] | None = None,
                 retab: Callable[[int], object] | None = None, clock: Callable[[], float] = time.monotonic,
                 parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._svg = svg
        self._title = title
        self._watched = watched
        self._find = find or find_windows
        self._sizes = sizes or icon_sizes
        self._send = send or send_message
        self._retab = retab or TaskbarTabs().refresh
        self._clock = clock
        self._icons: dict[int, int] = {}          # 边长 → HICON（画一次，进程活着就一直用）
        self._replaced: dict[int, tuple[int, int]] = {}   # 窗口 → 换掉的浏览器自己那对（小, 大）：肥鱼退出时还回去
        self._fast_until = 0.0
        self.applied = 0                          # 换过几次（测试和日志用）
        self._timer = QTimer(self)
        self._timer.timeout.connect(self.check)
        self._enabled = sys.platform == "win32" or find is not None

    @property
    def active(self) -> bool:
        return self._timer.isActive()

    def watch(self) -> None:
        """刚开了窗：接下来 20 秒每 0.5 秒看一次。"""
        if not self._enabled:
            return
        self._fast_until = self._clock() + FAST_FOR_S
        self._timer.start(FAST_MS)
        self.check()

    def release(self) -> None:
        """肥鱼要退出：把换掉的浏览器图标还回去。肥鱼画的图标归肥鱼进程，进程一退它就没了，窗口会剩一个空图标。
        被直接杀掉时来不及还：下次肥鱼起来、页面重连时（``PanoramaService`` 收到页面载入）再换上。"""
        self._timer.stop()
        for hwnd, (small, big) in self._replaced.items():
            try:
                self._send(hwnd, WM_SETICON, ICON_SMALL, small)
                self._send(hwnd, WM_SETICON, ICON_BIG, big)
                self._retab(hwnd)
            except Exception:                                # 退出路上，还不回去就算了
                log.debug("应用窗口图标：还原失败", exc_info=True)
        self._replaced.clear()

    def check(self) -> None:
        """看一次：找到的窗口图标不是自己的就换上；再按快 / 慢 / 停决定下一次。"""
        try:
            for hwnd in self._find(self._title()):
                self._apply(hwnd)
        except TimeoutError as exc:
            log.debug("应用窗口图标：%s，下次再看", exc)
        except Exception:                                    # 换不了图标只是难看，不能连累界面线程
            log.warning("应用窗口图标：照看失败", exc_info=True)
        fast = self._clock() < self._fast_until
        if fast:
            return
        if self._watched():
            if self._timer.interval() != SLOW_MS:
                self._timer.start(SLOW_MS)
        else:
            self._timer.stop()

    def _icon(self, size: int) -> int:
        if size not in self._icons:
            self._icons[size] = int(render_icon(self._svg, size).toHICON())
        return self._icons[size]

    def _apply(self, hwnd: int) -> None:
        small, big = self._sizes()
        big_icon = self._icon(big)
        current_big = self._send(hwnd, WM_GETICON, ICON_BIG, 0)
        if current_big == big_icon:
            return
        self._replaced[hwnd] = (self._send(hwnd, WM_GETICON, ICON_SMALL, 0), current_big)
        self._send(hwnd, WM_SETICON, ICON_SMALL, self._icon(small))
        self._send(hwnd, WM_SETICON, ICON_BIG, big_icon)
        self._retab(hwnd)                         # 任务栏只在建按钮时读图标：删掉再加回来，它才换
        self.applied += 1
        log.debug("应用窗口图标：换上 %d / %d px", small, big)
