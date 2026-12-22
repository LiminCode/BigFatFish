# -*- coding: utf-8 -*-
"""在别家的桌面客户端（Electron / Chromium 窗口）里读显示出来的链接、按链接找到一个对话并点开它（UI 自动化，仅 Windows，零 Qt）。

Antigravity 和 Gemini 的侧栏都把每个对话画成一个链接，地址里带着对话 ID：按 ID 找、点它，比按标题认准（标题会重复、会被截断）。
阻塞（一次几十毫秒），只在后台线程里调。界面语言、改版都可能让它找不到：找不到就返回 False，调用方退回「窗口调到前台」。
"""
from __future__ import annotations

import logging
import sys
import time
from contextlib import contextmanager
from typing import Callable

log = logging.getLogger(__name__)


@contextmanager
def automation():
    """``(UIA 模块, IUIAutomation)``；用不了（非 Windows、没装 comtypes）给 ``(None, None)``。COM 按线程初始化、用完就还。"""
    if sys.platform != "win32":
        yield None, None
        return
    try:
        import comtypes
        import comtypes.client
    except ImportError:
        yield None, None
        return
    comtypes.CoInitialize()
    try:
        comtypes.client.GetModule("UIAutomationCore.dll")
        from comtypes.gen import UIAutomationClient as UIA

        yield UIA, comtypes.client.CreateObject(UIA.CUIAutomation, interface=UIA.IUIAutomation)
    finally:
        comtypes.CoUninitialize()


def open_link(hwnd: int, tail: str) -> bool:
    """在这个窗口里点开地址以 ``tail`` 结尾的那个链接。没找到、点不了都是 False。"""
    if not tail:
        return False
    try:
        with automation() as (UIA, uia):
            if uia is None:
                return False
            links = uia.ElementFromHandle(hwnd).FindAll(
                UIA.TreeScope_Descendants, uia.CreatePropertyCondition(UIA.UIA_ControlTypePropertyId, UIA.UIA_HyperlinkControlTypeId))
            for index in range(links.Length):
                link = links.GetElement(index)
                if str(link.GetCurrentPropertyValue(UIA.UIA_ValueValuePropertyId) or "").split("?")[0].endswith(tail):
                    link.GetCurrentPattern(UIA.UIA_InvokePatternId).QueryInterface(UIA.IUIAutomationInvokePattern).Invoke()
                    return True
    except Exception:  # noqa: BLE001 - 点不开只是退回「自己选」
        log.debug("在客户端里点开对话失败", exc_info=True)
    return False


def read_elements(hwnds) -> list[list[tuple[str, str, str, str]]] | None:
    """每个窗口里的文档、链接和按钮：``(document / link / button, 名字, 地址, 样式类名)``，按画面上的先后。

    属性跟着查找一次带回来（缓存请求），不然每个元素要多跨几次进程。用不了、读到一半窗口关了都是 ``None``。"""
    try:
        with automation() as (UIA, uia):
            if uia is None:
                return None
            kinds = {UIA.UIA_DocumentControlTypeId: "document", UIA.UIA_HyperlinkControlTypeId: "link", UIA.UIA_ButtonControlTypeId: "button"}
            wanted = None
            for kind in kinds:
                one = uia.CreatePropertyCondition(UIA.UIA_ControlTypePropertyId, kind)
                wanted = one if wanted is None else uia.CreateOrCondition(wanted, one)
            request = uia.CreateCacheRequest()
            for prop in (UIA.UIA_ControlTypePropertyId, UIA.UIA_NamePropertyId, UIA.UIA_ValueValuePropertyId, UIA.UIA_ClassNamePropertyId):
                request.AddProperty(prop)
            out = []
            for hwnd in hwnds:
                found = uia.ElementFromHandle(hwnd).FindAllBuildCache(UIA.TreeScope_Descendants, wanted, request)
                rows = []
                for index in range(found.Length):
                    item = found.GetElement(index)
                    rows.append((kinds.get(item.CachedControlType, ""), item.CachedName or "",
                                 str(item.GetCachedPropertyValue(UIA.UIA_ValueValuePropertyId) or ""), item.CachedClassName or ""))
                out.append(rows)
            return out
    except Exception:  # noqa: BLE001 - 窗口可能正在关
        log.debug("读客户端窗口失败", exc_info=True)
        return None


def open_chat(client: str, process: str, tail: str, *, launch: Callable[[], bool], windows=None, focus=None, click=None,
              sleep: Callable[[float], None] = time.sleep, wait_s: float = 20.0):
    """把 ``process`` 的窗口调到前台并点开地址以 ``tail`` 结尾的对话；没开着就先 ``launch()``，等侧栏出来。阻塞，后台线程里调。"""
    from . import claude_session_jump as jump
    from .i18n import t

    windows, focus, click = windows or jump.list_windows, focus or jump.focus_window, click or open_link

    def window():
        return next((item for item in windows() if item.process == process), None)

    target, tries = window(), 2                              # 第一次读可能赶上它刚打开辅助功能树，再来一次
    if target is None:
        if not launch():
            return jump.JumpResult(False, t("session_jump.ui.client_not_found", client=client))
        tries = max(1, int(wait_s))
    clicked = focused = False
    for attempt in range(tries):
        target = target or window()
        if target is not None:
            focused = focused or bool(focus(target.hwnd))
            clicked = bool(click(target.hwnd, tail))
            if clicked:
                break
        if attempt + 1 < tries:
            sleep(1.0)
    if clicked:
        return jump.JumpResult(True, t("session_jump.ui.client_opened", client=client))
    return jump.JumpResult(focused, t("session_jump.ui.client_pick" if focused else "session_jump.ui.client_not_found", client=client))
