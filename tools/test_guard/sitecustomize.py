# -*- coding: utf-8 -*-
"""测试进程一启动就装上的守卫：不许起真的外部程序。由 ``tools/run_tests.py`` 放进 PYTHONPATH，子进程也带着。

``conftest.py`` 的打桩是逐用例的，而且只拦 ``subprocess.run``；这里守在 ``Popen`` 上，漏打桩的用例只会报错，
不会去改真的 WSL 或打开窗口。假的同名程序请放在别的名字下，或注入 runner。
"""
import os
import subprocess

BLOCKED = {"claude", "code", "explorer", "gh", "obsidian", "wsl", "wt"}

_popen_init = subprocess.Popen.__init__


def _guarded_init(self, args, *rest, **kwargs):
    program = args if isinstance(args, (str, bytes, os.PathLike)) else next(iter(args), "")
    program = os.fsdecode(program).strip('"')
    if not os.path.exists(program):
        program = program.split(" ")[0]                 # 整条命令写成一个字符串
    name = os.path.splitext(program.replace("\\", "/").rsplit("/", 1)[-1])[0].lower()
    if name in BLOCKED:
        raise FileNotFoundError(2, "blocked by tools/test_guard", program)
    _popen_init(self, args, *rest, **kwargs)


def _no_startfile(*_args, **_kwargs):
    raise OSError("os.startfile is blocked by tools/test_guard")


subprocess.Popen.__init__ = _guarded_init
if hasattr(os, "startfile"):
    os.startfile = _no_startfile
