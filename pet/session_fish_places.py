# -*- coding: utf-8 -*-
"""会话小鱼待过的位置：按会话记，重启之后、换成冻结鱼再换回来之后都回到原位（纯逻辑 + 一个 JSON 文件，零 Qt）。

手动生的小肥鱼有自己的 ``config-slot-N.json``，位置记在那里；会话小鱼是临时的，没有配置文件，记在这里。

- 位置是「身体中心占可用区的比例 + 朝向 + 哪块副屏」，和 ``config-slot-N.json`` 里的同名键一个意思；
- 只在内存里改（``note``），由壳定时、拖完、退出时 ``save``，没变就不写；
- **不跟名册走**：WSL、Antigravity 的会话启动后过一会儿才认领进来，按名册清会把它们的位置清掉。
  改成按时间清：不在场满 ``KEEP_DAYS`` 天的，下一次写盘时丢掉；
- 启动后的 ``RESERVE_S`` 秒里，上次的位置给还没出场的留着（``expected``），没有记录的新鱼不往那里站。

文件：``session-fish-places.json``，只存会话 ID、通道、位置和时间，不存标题和内容。
"""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from typing import Callable, Iterable

from .config import _write_durably
from .overlay_spawn_state import _clean_geometry, _read_bytes
from .session_fish_decisions import Key, _as_key

log = logging.getLogger(__name__)

PLACES_FILE = "session-fish-places.json"
KEEP_DAYS = 30
RESERVE_S = 120.0
_FIELDS = ("rx", "ry", "facing", "screen_name")


def _clean(geometry) -> dict:
    """只留位置那几项；缺 rx / ry（或不是有限数）= 没有位置，返回空 dict。大小跟着主肥鱼走，不记。"""
    place = {name: value for name, value in _clean_geometry(geometry).items() if name in _FIELDS}
    return place if "rx" in place and "ry" in place else {}


class SessionFishPlaces:
    """``{(agent, sessionId): 位置}``。不是线程安全的：只在 GUI 线程上用。"""

    def __init__(self, path: Path | str | None = None, *, clock: Callable[[], float] = time.time) -> None:
        self._path = Path(path) if path else None
        self._clock = clock
        self._places: dict[Key, dict] = {}
        self._seen: dict[Key, float] = {}           # 最后一次写盘时还在场的时刻
        self._dirty = False
        self._load()
        self._expected: set[Key] = set(self._places)
        self._reserve_until = clock() + RESERVE_S

    def get(self, key) -> dict:
        """上次的位置（可以直接交给 ``_spawn_sprite_pos``）；没记过 → 空 dict。"""
        return dict(self._places.get(_as_key(key), {}))

    def claim(self, key) -> None:
        """这个会话的鱼出场了：不用再替它留位置。"""
        self._expected.discard(_as_key(key))

    def expected(self) -> list[dict]:
        """上次在、这次还没出场的那些位置；启动过了 ``RESERVE_S`` 秒就不再留。"""
        if self._expected and self._clock() > self._reserve_until:
            self._expected.clear()
        return [dict(self._places[key]) for key in self._expected if key in self._places]

    def note(self, key, geometry) -> None:
        """记下这个会话的鱼此刻的位置（只改内存）。"""
        key, place = _as_key(key), _clean(geometry)
        if key is None or not place or self._places.get(key) == place:
            return
        self._places[key] = place
        self._seen[key] = float(self._clock())
        self._dirty = True

    def save(self, present: Iterable) -> bool:
        """有变化才写盘，返回有没有写。``present`` = 此刻在场的会话：它们算「刚见过」，不会因为一直没挪地方而过期。"""
        if self._path is None or not self._dirty:
            return False
        now = float(self._clock())
        for key in present:
            if key in self._places:
                self._seen[key] = now
        cutoff = now - KEEP_DAYS * 86400.0
        for key in [key for key in self._places if self._seen.get(key, 0.0) < cutoff]:
            del self._places[key]
            self._seen.pop(key, None)
        rows = [{"agent": key[0], "session_id": key[1], "at": self._seen.get(key, now), **place}
                for key, place in self._places.items()]
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            _write_durably(self._path, json.dumps({"version": 1, "places": rows}, ensure_ascii=False, indent=1).encode("utf-8"))
        except OSError:
            log.warning("会话小鱼：写入 %s 失败", self._path, exc_info=True)
            return False                            # 还是脏的：下一次再写
        self._dirty = False
        return True

    def _load(self) -> None:
        if self._path is None:
            return
        try:
            data = json.loads((_read_bytes(self._path) or b"{}").decode("utf-8"))
        except (OSError, ValueError):
            log.warning("会话小鱼：读不出 %s，这次都按没有记录处理", self._path)
            return
        rows = data.get("places") if isinstance(data, dict) else None
        for row in rows if isinstance(rows, list) else []:
            key = _as_key((row.get("agent"), row.get("session_id"))) if isinstance(row, dict) else None
            place = _clean(row)
            if key is None or not place:
                continue
            try:
                seen = float(row.get("at") or 0.0)
            except (TypeError, ValueError):
                seen = 0.0
            self._places[key], self._seen[key] = place, seen
