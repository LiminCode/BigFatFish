# -*- coding: utf-8 -*-
"""存用户内容的小 JSON 文件（蒸馏的条目库 / 提案库、会话看板的决定）：读不了就停下，绝不当成空的写回去。

「读不到就返回空、下一次改动把只剩一条的表存回去」会把整份库清掉，所以这里分三种：文件不存在 = 空；一时读不到
（杀毒、同步软件占着）或内容坏了（断电写了半截、形状不对）= 抛 ``StoreUnreadable``，坏的那份另存一份
``<文件名>.corrupt-<改动时间>-<内容校验>``，原文件不动。调用方把这句话给用户看。
"""
from __future__ import annotations

import json
import threading
import zlib
from pathlib import Path

from .i18n import t

#: 读、写、以及「读出来改一条再写回去」都拿着它：蒸馏线程和界面线程改的是同一份提案库
LOCK = threading.RLock()


class StoreUnreadable(OSError):
    """文件在、但读不出来或不是认得的形状；消息是给人看的（哪个文件、为什么、怎么办）。"""


def load_rows(path: Path, key: str, *, bare_list: bool = False) -> list[dict]:
    """``{key: [对象…]}`` 里的那些对象；文件不存在是空表。``bare_list``：整份就是一个数组的老样子也认。"""
    with LOCK:
        try:
            raw = path.read_bytes()
        except FileNotFoundError:
            return []
        except OSError as exc:
            raise StoreUnreadable(t("store.unreadable", path=path, error=exc)) from exc
        try:
            data = json.loads(raw.decode("utf-8"))
        except ValueError:
            data = None
        rows = data.get(key) if isinstance(data, dict) else data if bare_list else None
        if not isinstance(rows, list):
            raise StoreUnreadable(t("store.damaged", path=path, copy=_keep_copy(path, raw)))
        return [row for row in rows if isinstance(row, dict)]


def _keep_copy(path: Path, raw: bytes) -> str:
    """坏的那份另存一份，返回它的文件名；同一份坏文件反复读只存一次。

    名字里要有内容的校验：Windows 的改动时间一格十几毫秒，只按时间认，紧接着坏成另一种样子的那份就不会存。"""
    try:
        copy = path.with_name(f"{path.name}.corrupt-{path.stat().st_mtime_ns}-{zlib.crc32(raw):08x}")
        if not copy.exists():
            copy.write_bytes(raw)
        return copy.name
    except OSError:
        return "—"


def save(path: Path, data: dict) -> None:
    """临时文件写完再原子替换。"""
    with LOCK:
        path.parent.mkdir(parents=True, exist_ok=True)
        replace_bytes(path, json.dumps(data, ensure_ascii=False, indent=1).encode("utf-8"))


def replace_bytes(path: Path, data: bytes) -> None:
    """同目录临时文件 → 原子替换（别的程序正读着它时稍等再试）。"""
    from .config import atomic_replace_with_retry      # config 导入时就要用蒸馏那几个模块

    temp = path.with_name(path.name + ".tmp")
    temp.write_bytes(data)
    atomic_replace_with_retry(temp, path)
