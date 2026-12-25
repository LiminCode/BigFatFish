# -*- coding: utf-8 -*-
"""定时任务记在数据目录里的那个小 JSON（零 Qt）：上次什么时候跑的、今天试了几次、最近一份结果。

写不进去（磁盘满、文件被占着）时，这份状态留在内存里，之后的 ``load`` 先认它，直到下一次写成功。
不然「刚跑过」这件事就丢了，每分钟看一眼的定时器会把要花钱的任务一遍遍再跑。
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import os
from dataclasses import fields
from pathlib import Path

log = logging.getLogger(__name__)

#: 没写进磁盘的那几份：路径 → 状态
_unsaved: dict[str, dict] = {}


def load(path: str | Path) -> dict:
    """读不到、读坏了都是空字典。"""
    kept = _unsaved.get(str(path))
    if kept is not None:
        return dict(kept)
    try:
        state = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return state if isinstance(state, dict) else {}


def save(path: str | Path, state: dict) -> bool:
    """原子写。写不进去不抛：记一条日志、留在内存里，返回 ``False``。"""
    path = Path(path)
    tmp = path.with_suffix(".tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        log.warning("状态文件写不进去，先记在内存里：%s", path.name, exc_info=True)
        _unsaved[str(path)] = dict(state)
        return False
    _unsaved.pop(str(path), None)
    return True


def rebuild(cls, raw):
    """存成字典的 dataclass 变回来；多出来的键（别的版本写的）不要，拼不成就是 ``None``。"""
    if not isinstance(raw, dict):
        return None
    known = {item.name for item in fields(cls)}
    try:
        return cls(**{key: value for key, value in raw.items() if key in known})
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------- 什么时候再跑

def waited(state: dict, now: dt.datetime, seconds: float) -> bool:
    """距上次尝试够 ``seconds`` 秒了没有。没试过、或者上次在「未来」（时钟被往回拨了）都算够。"""
    return not 0 <= now.timestamp() - float(state.get("last_attempt") or 0.0) < seconds


def note_attempt(state: dict, started: dt.datetime, error: str) -> None:
    """一天一次的任务记下一次尝试。``started`` 是**开始**的时间：23:58 点的、过了零点才跑完，算前一天的。"""
    today = started.date().isoformat()
    attempts = int(state.get("attempts") or 0) + 1 if state.get("attempt_date") == today else 1
    state.update(attempt_date=today, attempts=attempts, last_attempt=started.timestamp(), error=error)
