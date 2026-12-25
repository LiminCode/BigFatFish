# -*- coding: utf-8 -*-
"""VS Code（和同一系的编辑器）自己记的两样东西怎么读（纯逻辑 + 读小文件，零 Qt）。

- ``globalStorage/storage.json``：现在开着哪些窗口（``opened_windows``）；
- ``workspaceStorage/<id>/workspace.json``：那个状态目录是哪个文件夹 / 哪个工作区文件的（``storage_target``）。

地址是 ``file:///c%3A/…`` 或 ``vscode-remote://wsl%2B<发行版>/…``，``split_uri`` 拆开。这是编辑器的内部格式，会随版本变：
读不懂的一律跳过。「跳到对话」、右键菜单「VS Code 工作区」、桌面布局都从这里读，格式变了只改这一处。
"""
from __future__ import annotations

import json
import posixpath
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote, urlsplit

#: 各家 VS Code 系编辑器在 %APPDATA% 下的数据目录
DATA_DIRS = ("Code", "Code - Insiders", "Cursor", "Windsurf", "VSCodium")
WORKSPACE_SUFFIX = ".code-workspace"


@dataclass(frozen=True)
class Opened:
    """一个窗口（或一个状态目录）开的东西：文件夹的地址，或工作区文件的地址（``multi_root``）。"""
    uri: str
    multi_root: bool = False
    authority: str = ""            # 远程窗口：``wsl+<发行版>`` / ``ssh-remote+…``


def uri_path(uri: str) -> str:
    """地址里的路径部分（哪种远程都行，SSH 也算）；不成样子的是空。"""
    try:
        return unquote(urlsplit(str(uri)).path)
    except ValueError:
        return ""


def split_uri(uri: str) -> tuple[str, str, str] | None:
    """地址 → (``local`` / ``wsl``, 发行版, 路径)；别的远程（SSH 等）返回 None。"""
    try:
        parts = urlsplit(str(uri))
    except ValueError:
        return None
    path = unquote(parts.path)
    if parts.scheme == "file":
        if parts.netloc:                                   # file://server/share：UNC
            return "local", "", "//" + unquote(parts.netloc) + path
        return "local", "", path[1:] if len(path) > 2 and path[0] == "/" and path[2] == ":" else path
    if parts.scheme == "vscode-remote":
        kind, _plus, name = unquote(parts.netloc).partition("+")
        if kind == "wsl" and name:
            return "wsl", name, path
    return None


def norm(path: str) -> str:
    return posixpath.normpath(str(path).replace("\\", "/"))


def workspace_name(path: str) -> str:
    """工作区文件在窗口标题里的名字：文件名去掉后缀；没存过的（``Workspaces/<id>/workspace.json``）叫 ``Untitled``。"""
    name = posixpath.basename(norm(path))
    return name[:-len(WORKSPACE_SUFFIX)] if name.endswith(WORKSPACE_SUFFIX) else "Untitled"


def opened_windows(storage) -> list[Opened]:
    """``storage.json`` 的内容 → 开着的窗口（``lastActiveWindow`` 在前，它在 ``openedWindows`` 里还会再出现一次）。"""
    state = storage.get("windowsState") if isinstance(storage, dict) else None
    if not isinstance(state, dict):
        return []
    found = []
    for entry in (state.get("lastActiveWindow"), *(state.get("openedWindows") or [])):
        if not isinstance(entry, dict):
            continue
        identifier = entry.get("workspaceIdentifier")
        config = identifier.get("configURIPath") if isinstance(identifier, dict) else None
        uri = config if isinstance(config, str) else entry.get("folder")
        if isinstance(uri, str) and uri:
            found.append(Opened(uri, isinstance(config, str), str(entry.get("remoteAuthority") or "")))
    return found


def read_opened_windows(user_dir: Path) -> list[Opened]:
    """``<编辑器>/User`` 目录里记着的、开着的窗口；读不到是空。"""
    try:
        return opened_windows(json.loads((user_dir / "globalStorage" / "storage.json").read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return []


def storage_target(folder: Path) -> Opened | None:
    """一个状态目录（``workspaceStorage/<id>``）是谁的；读不懂返回 None。"""
    try:
        meta = json.loads((folder / "workspace.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(meta, dict):
        return None
    uri, multi_root = meta.get("folder"), False
    if not isinstance(uri, str):
        uri, multi_root = meta.get("workspace"), True
        if isinstance(uri, dict):
            uri = uri.get("configPath")
    return Opened(uri, multi_root) if isinstance(uri, str) and uri else None
