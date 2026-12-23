# -*- coding: utf-8 -*-
"""在独立的应用窗口里开一页：Chrome / Edge 的 ``--app=<网址>``——没有标签栏、地址栏、书签栏和扩展按钮，只剩标题栏。

肥鱼的页面都用它开（provider 的 ``window = "app"``，``render.own_window``）：一张页一扇窗，再点一次就把开着的那扇调到前面
（``find_windows`` / ``focus_window``，见 ``service._open_window``）。浏览器的标签页做不到：没在前面的标签页从外面认不出来。
先找 Chrome，再找 Edge（Windows 自带）；都没有、或起进程失败返回 False，调用方退回默认浏览器。

网址带着令牌（``#`` 片段），会出现在浏览器进程的命令行里——和交给默认浏览器时一样（系统也是把网址当参数起浏览器）。
不进日志。
"""
from __future__ import annotations

import logging
import os
import sys
from typing import Callable

log = logging.getLogger(__name__)

EDGE_FALLBACKS = (
    r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe",
    r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe",
)


def browser_exe() -> str:
    """能开应用窗口的浏览器：Chrome，没有就 Edge（``App Paths`` 登记的或常见安装位置）；都没有返回空。"""
    from .. import notification_center as nc

    chrome = nc.chrome_exe()
    if chrome:
        return chrome
    for candidate in (nc._registry_app_path("msedge.exe"), *(os.path.expandvars(p) for p in EDGE_FALLBACKS)):
        if candidate and os.path.isfile(candidate):
            return candidate
    return ""


def open_app_window(url: str, *, spawn: Callable[[list[str]], object] | None = None) -> bool:
    """（界面线程，用户刚点了菜单）用 ``--app`` 起浏览器开 ``url``。开出去了返回 True。"""
    exe = browser_exe()
    if not exe:
        log.info("应用窗口：没找到 Chrome / Edge，改开默认浏览器")
        return False
    if spawn is None:
        from ..notification_center import _spawn_detached as spawn    # 先放行前台权限再起：新窗口才能到前台
    try:
        spawn([exe, f"--app={url}"])
    except OSError:
        log.warning("应用窗口：起 %s 失败，改开默认浏览器", os.path.basename(exe), exc_info=True)
        return False
    log.info("应用窗口：用 %s 开 %s", os.path.basename(exe), url.split("#")[0])
    return True


def find_windows(title: str) -> list[int]:
    """标题正好是 ``title`` 的浏览器窗口，最上面的在前；不是 Windows 时没有。"""
    if sys.platform != "win32":
        return []
    from .window_icon import find_windows as find

    return find(title)


def focus_window(hwnd: int) -> bool:
    """把窗口调到前台，最小化的先还原。"""
    from ..claude_session_jump import focus_window as focus

    return focus(hwnd)
