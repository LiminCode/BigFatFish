# -*- coding: utf-8 -*-
"""跑一条命令，最多等这么久（零 Qt）：到点连它起的子进程一起结束。

``subprocess.run(timeout=)`` 到点只杀直接的那个进程，然后还要等管道关上；git 碰远端时起的 ``git-remote-https`` 手里
也握着这根管道，对方不说话它就一直不走，于是超时形同虚设。这里到点先结束整棵进程树，再收管道。
"""
from __future__ import annotations

import os
import signal
import subprocess
import sys

_WINDOWS = sys.platform == "win32"
_OWN_GROUP = {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)} if _WINDOWS else {"start_new_session": True}
#: 结束进程树之后，再等管道多久；还不关就不等了
_DRAIN_S = 5.0


def run(argv: list[str], *, timeout: float, env: dict | None = None) -> tuple[int, bytes]:
    """返回 (返回码, stdout+stderr)。到点抛 ``subprocess.TimeoutExpired``；起不来抛 ``OSError``。"""
    proc = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env, **_OWN_GROUP)
    try:
        out, _ = proc.communicate(timeout=timeout)
    except BaseException:
        _kill_tree(proc)
        try:
            proc.communicate(timeout=_DRAIN_S)
        except (subprocess.TimeoutExpired, OSError, ValueError):
            pass
        raise
    return proc.returncode, out


def _kill_tree(proc: subprocess.Popen) -> None:
    try:
        if _WINDOWS:
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           creationflags=_OWN_GROUP["creationflags"], timeout=_DRAIN_S)
        else:
            os.killpg(proc.pid, signal.SIGKILL)
    except (OSError, subprocess.SubprocessError):
        pass
    if proc.poll() is None:
        proc.kill()
