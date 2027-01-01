# -*- coding: utf-8 -*-
"""指令清单（只读）：页面来要「这一侧的 Claude Code 每个会话都会加载哪些指令文件」，这里去读，连正文一起给。

读什么、怎么读都在 ``instruction_agent``（只用标准库的一个文件）里；这里只管**去哪一侧读**：

- ``win``：这台机器，直接调；
- ``wsl``：默认发行版里的那个家目录——把 ``instruction_agent`` 的源码加上一行 ``instr_main('{"op": "scan"}')`` 从标准输入
  喂给 ``python3 -``，结果是打印出来的一行 JSON。没给 ``run_wsl`` 的话那一侧读不了。

页面只能说要哪一侧，**指不了路径**：读哪些文件由磁盘上的 ``CLAUDE.md`` 和 ``rules`` 目录决定（见 ``instruction_agent`` 的说明）。
拒绝时沿用文件查看的短代码（``files.FileError``）：``not_viewable``（不认识的一侧、那一侧没法读）/ ``unavailable``（WSL 没回话）。

**只用标准库、不碰 Qt**。在本机服务的请求线程上跑。
"""
from __future__ import annotations

import json
from pathlib import Path

from . import instruction_agent
from .files import FileError

SIDES = ("win", "wsl")
WSL_TIMEOUT_S = 20.0        # 去 WSL 里扫一遍最多等这么久（发行版冷启动要几秒）


class InstructionReader:
    """``read(side)`` → ``{"side": 哪一侧, "files": [每个文件一行，带正文], "truncated": 是不是没列全}``。"""

    def __init__(self, *, home: str | Path, run_wsl=None) -> None:
        self._home = Path(home)
        self._run_wsl = run_wsl

    def read(self, side: str) -> dict:
        if side not in SIDES or (side == "wsl" and self._run_wsl is None):
            raise FileError("not_viewable")
        answer = instruction_agent.instr_scan(str(self._home)) if side == "win" else self._ask_wsl()
        return {"side": side, "files": list(answer.get("files") or []), "truncated": bool(answer.get("truncated"))}

    def _ask_wsl(self) -> dict:
        source = Path(instruction_agent.__file__).read_text(encoding="utf-8") + f"\ninstr_main({json.dumps({'op': 'scan'})!r})\n"
        try:
            code, out = self._run_wsl(["-e", "python3", "-"], input_text=source, timeout=WSL_TIMEOUT_S)
            start = out.find("{")
            answer = json.loads(out[start:]) if code == 0 and start >= 0 else None
        except Exception:  # noqa: BLE001 - 起不来、超时、回的不是 JSON：对页面都是「那边没回话」
            answer = None
        if not isinstance(answer, dict) or answer.get("error"):
            raise FileError("unavailable")
        return answer
