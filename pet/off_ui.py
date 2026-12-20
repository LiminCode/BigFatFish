# -*- coding: utf-8 -*-
"""会卡的事不在界面线程上做：后台线程里做，结果排队回界面线程。

为什么要有：界面上有几处要碰 ``\\\\wsl.localhost`` 共享（看目录在不在、打开 WSL 里的文件夹、读 WSL 里的
工作区文件）。发行版「在运行」不等于会回话——虚拟机卡住时这些调用要等共享超时（2026-12-02 实测
90～110 秒），放在界面线程上整只鱼就「未响应」。菜单那份清单用的是 ``vscode_workspaces.BoundedListing``
（要当场给出一份清单，所以限时等）；这里给的是「点一下去做件事」的那一类：不等，做完再说。
"""
from __future__ import annotations

import logging
import threading
from typing import Callable

from PySide6.QtCore import QObject, Signal, Slot

log = logging.getLogger(__name__)


class OffUi(QObject):
    """一次只做一件。在界面线程上建、在界面线程上调 ``start``。

    ``start(work, done)``：``work()`` 在后台线程里跑，返回值交给 ``done``——``done`` 在本对象所在的线程
    （界面线程）上调，可以放心碰控件。上一件还没回来时 ``start`` 返回 False、什么都不起：WSL 不回话时
    一件要卡一两分钟，连点十下不该攒出十个线程，更不该等它回话时十件一起发作。

    本对象销毁后（设置窗关了、应用在退出）迟到的结果直接丢掉。
    """

    _finished = Signal(int, object)

    def __init__(self, parent: QObject | None = None, *, name: str = "pet-off-ui",
                 spawn: Callable[[Callable[[], None]], None] | None = None) -> None:
        super().__init__(parent)
        self._name = name
        self._spawn = spawn or self._thread
        self._done: Callable[[object], None] | None = None
        self._token = 0
        self._finished.connect(self._deliver)

    def _thread(self, target: Callable[[], None]) -> None:
        threading.Thread(target=target, name=self._name, daemon=True).start()

    def busy(self) -> bool:
        return self._done is not None

    def start(self, work: Callable[[], object], done: Callable[[object], None], *, on_error: object = None) -> bool:
        """``on_error``：``work`` 抛异常时交给 ``done`` 的值（异常记日志）。"""
        if self._done is not None:
            return False
        self._token += 1
        token, self._done = self._token, done

        def run() -> None:
            try:
                result = work()
            except Exception:  # noqa: BLE001 - 后台线程不许带病退出，界面那头还等着一句话
                log.exception("后台动作失败（%s）", self._name)
                result = on_error
            try:
                self._finished.emit(token, result)
            except RuntimeError:
                pass  # 本对象已经销毁：结果没人要了

        self._spawn(run)
        return True

    @Slot(int, object)
    def _deliver(self, token: int, result: object) -> None:
        if token != self._token or self._done is None:
            return
        done, self._done = self._done, None
        done(result)
