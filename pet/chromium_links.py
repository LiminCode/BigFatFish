# -*- coding: utf-8 -*-
"""在别家的桌面客户端（Electron / Chromium 窗口）里按链接找到一个对话并点开它（UI 自动化，仅 Windows，零 Qt）。

Antigravity 的侧栏把每个对话画成一个链接，地址里带着对话 ID：按 ID 找、点它，比按标题认准（标题会重复、会被截断）。
阻塞（一次几十毫秒），只在后台线程里调。界面语言、改版都可能让它找不到：找不到就返回 False，调用方退回「窗口调到前台」。
"""
from __future__ import annotations

import logging
import sys
from contextlib import contextmanager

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
