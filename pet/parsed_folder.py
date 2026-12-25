# -*- coding: utf-8 -*-
"""一个文件夹里的 Markdown，每个只解析一次（零 Qt）：文件没变就用上次的结果。

工作笔记、Slack 存档、随手记的笔记只增不减，而提醒每分钟都要看一遍全部；一千个文件重新读一遍要一百多毫秒，还是在界面线程上。
拿修改时间和大小认「变没变」，每次只列一次目录。
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Callable


class ParsedFolder:
    """``read`` 回的对象是同一份，调用方不要就地改。"""

    def __init__(self) -> None:
        self._seen: dict[str, tuple[tuple[int, int], object]] = {}

    def read(self, folder: str | Path, parse: Callable[[Path], object | None]) -> list:
        """``folder`` 下的 ``.md`` 按文件名排好，各用 ``parse(路径)`` 解析；它回 ``None`` 的不要，抛 ``OSError`` 的这次跳过。"""
        try:
            with os.scandir(folder) as entries:
                found = sorted((entry.name, entry) for entry in entries if entry.name.lower().endswith(".md"))
        except OSError:
            found = []
        seen: dict[str, tuple[tuple[int, int], object]] = {}
        for _name, entry in found:
            try:
                if not entry.is_file():
                    continue
                stat = entry.stat()
                stamp = (stat.st_mtime_ns, stat.st_size)
                old = self._seen.get(entry.path)
                seen[entry.path] = old if old is not None and old[0] == stamp else (stamp, parse(Path(entry.path)))
            except OSError:
                continue
        self._seen = seen
        return [item for _stamp, item in seen.values() if item is not None]
