# -*- coding: utf-8 -*-
"""桌面布局：记住哪个窗口在哪个虚拟桌面上，登录后把它们放回去（机制见 docs/desktop-layout.md）。

Windows 11 重启后会留下虚拟桌面本身、它们的名字和壁纸，但不记得哪个窗口在哪一个桌面上：重新打开的窗口全落在第一个桌面。
这个模块只有规则、匹配和计划——**纯函数，不碰 Qt、不碰 Win32、不读写文件**。读窗口、挪窗口在
``desktop_layout_backend``，启动后的监视循环在 ``desktop_layout_service``。

一条规则（配置 ``desktop_layout.rules`` 里的一行，全是字符串，配置全景上是一张 ``records`` 小表）：

- ``desktop``：放到哪个桌面，写 ``desktops`` 里的名字；``*`` = 在所有桌面上显示（钉住）；
- ``process``：进程名（不带 ``.exe``，不分大小写），必填；
- ``title``：标题关键字。空 = 这个进程的任何窗口；``re:`` 开头 = 正则（不分大小写）；否则是子串（不分大小写）。
  VS Code 的规则（进程是 Code、填了 ``vscode_uri`` 或标题像工作区名）按**前缀**认：标题是 ``<名字>`` 本身，或以
  ``<名字> [`` / ``<名字> - `` 开头——``acme`` 和 ``acme-dev`` 不会互相认错；
- ``vscode_uri``：VS Code 工作区的完整地址（``vscode-remote://wsl%2B…/home/…`` 或 ``….code-workspace``）。保存布局时从
  VS Code 自己的 ``storage.json`` 抄来；启动后一直没出现、又开了「启动没出现的」，就用 ``code --folder-uri`` 打开它；
- ``launch``：启动后一直没出现时用来启动它的命令（可选，同样要开「启动没出现的」）。

**第一条认得出的规则说了算**；哪条都认不出的窗口不动。两条一模一样的规则（同进程、同关键字，比如两个都叫 ``Ubuntu-24.04``
的终端）各认一个窗口：已经在某条规则那个桌面上的窗口先归那一条，其余按出现的先后分。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Callable, Iterable
from urllib.parse import unquote, urlsplit

CONFIG_KEY = "desktop_layout"
JOB = "desktop_layout"                 # 运行记录里的任务名（立即恢复、启动后的监视各记一行）
PIN = "*"                              # 规则的 desktop 写这个 = 钉在所有桌面上
RULE_FIELDS = ("desktop", "process", "title", "vscode_uri", "launch")
WATCH_RANGE = (1, 30)
DEFAULT_WATCH = 5
LAUNCH_AFTER_SECONDS = 90              # 启动后多久还没出现的才去启动（Chrome / VS Code 自己恢复得慢）
MAX_DESKTOPS = 20
MAX_RULES = 200
VSCODE_PROCESS = "code"
BROWSERS = {"chrome": " - Google Chrome", "msedge": " - Microsoft Edge", "firefox": " — Mozilla Firefox"}
_DEFAULT_NAME_RE = re.compile(r"^\s*(desktop|桌面)\s*\d+\s*$", re.IGNORECASE)
_REGEX_PREFIX = "re:"


# ───────────────────────── 配置 ─────────────────────────

def _clamp(value, bounds: tuple[int, int], default: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return max(bounds[0], min(bounds[1], number))


def _rule(raw) -> dict | None:
    """一条规则的规范样子：五个字段全是去了首尾空白的字符串；没有进程名的不要。
    也认最初设计稿里的写法：``title_contains`` = ``title``，``pin: true`` = ``desktop: "*"``。"""
    if not isinstance(raw, dict):
        return None
    out = {name: str(raw.get(name) or "").strip() for name in RULE_FIELDS}
    if not out["title"] and raw.get("title_contains"):
        out["title"] = str(raw["title_contains"]).strip()
    if raw.get("pin") is True:
        out["desktop"] = PIN
    out["process"] = process_name(out["process"])
    return out if out["process"] else None


def normalize(value) -> dict:
    """``desktop_layout`` 这个配置键。启动后恢复（默认开：没有规则时什么都不做）、监视几分钟（默认 5）、
    启动没出现的（默认关：它会替你开程序）、桌面名字（按顺序，第几个就是第几个桌面）、规则。"""
    data = value if isinstance(value, dict) else {}
    desktops = data.get("desktops") if isinstance(data.get("desktops"), list) else []
    rules = data.get("rules") if isinstance(data.get("rules"), list) else []
    return {
        "restore_on_startup": data.get("restore_on_startup", True) is not False,
        "watch_minutes": _clamp(data.get("watch_minutes"), WATCH_RANGE, DEFAULT_WATCH),
        "launch_missing": data.get("launch_missing") is True,
        "desktops": [str(name).strip() for name in desktops if isinstance(name, str) and str(name).strip()][:MAX_DESKTOPS],
        "rules": [rule for rule in (_rule(item) for item in rules) if rule is not None][:MAX_RULES],
    }


def process_name(name: str) -> str:
    """``Code.exe`` → ``Code``：去掉扩展名，大小写照原样留着（比较时不分大小写）。"""
    text = str(name or "").strip()
    return text[:-4] if text.lower().endswith(".exe") else text


def is_default_name(name: str) -> bool:
    """「桌面 3」「Desktop 3」这种是 Windows 给没起名的桌面显示的名字：恢复时不当真去改名。"""
    return bool(_DEFAULT_NAME_RE.match(str(name or "")))


# ───────────────────────── 窗口与匹配 ─────────────────────────

@dataclass(frozen=True)
class Window:
    hwnd: int
    process: str                       # 不带 .exe，原样大小写
    title: str
    desktop: str = ""                  # 所在桌面的 GUID（小写、不带花括号）；"" = 读不到
    pinned: bool = False               # 在所有桌面上显示


def _same_process(a: str, b: str) -> bool:
    return process_name(a).lower() == process_name(b).lower()


def is_vscode(process: str) -> bool:
    return process_name(process).lower() == VSCODE_PROCESS


def vscode_title_matches(label: str, title: str) -> bool:
    """VS Code 窗口标题以工作区名开头（``window.title`` = ``${rootName}${separator}${activeEditorShort}``）：
    标题就是它，或者它后面紧跟 `` [``（``[WSL: …]``）/ `` - ``（分隔符）。区分大小写：Linux 上文件夹名区分大小写。"""
    label, title = str(label or ""), str(title or "")
    return bool(label) and (title == label or title.startswith(label + " [") or title.startswith(label + " - "))


def vscode_label(title: str) -> str:
    """从 VS Code 窗口标题里取出工作区名：``acme-core [WSL: Ubuntu-24.04] - x.py`` → ``acme-core``；
    ``team-tools (Workspace) [WSL: …]`` → ``team-tools (Workspace)``。没有工作区的窗口（``Welcome``、
    ``Visual Studio Code``）取不出来，返回空串。"""
    text = str(title or "").strip()
    if " [" in text:
        return text.split(" [", 1)[0].strip()
    if " - " in text:
        head = text.split(" - ", 1)[0].strip()
        return "" if head.lower() in ("visual studio code", "welcome") else head
    return ""


def title_matches(pattern: str, title: str) -> bool:
    pattern = str(pattern or "")
    if not pattern:
        return True
    if pattern.lower().startswith(_REGEX_PREFIX):
        try:
            return re.search(pattern[len(_REGEX_PREFIX):], title or "", re.IGNORECASE) is not None
        except re.error:
            return False
    return pattern.lower() in str(title or "").lower()


def _vscode_rule(rule: dict) -> bool:
    return is_vscode(rule["process"]) and bool(rule["title"]) and not rule["title"].lower().startswith(_REGEX_PREFIX)


def matches(rule: dict, window: Window) -> bool:
    if not _same_process(rule["process"], window.process):
        return False
    if _vscode_rule(rule):
        return vscode_title_matches(rule["title"], window.title)
    return title_matches(rule["title"], window.title)


def _key(rule: dict) -> tuple:
    return process_name(rule["process"]).lower(), rule["title"], rule["vscode_uri"]


def assign(windows: Iterable[Window], rules: list[dict], desktop_index: Callable[[Window], int | None],
           target_index: Callable[[dict], int | None], fixed: dict[int, int] | None = None) -> dict[int, int]:
    """每个窗口归哪条规则：``{hwnd: 规则下标}``。认不出的窗口不在里面。

    ``desktop_index(窗口)`` 是它此刻在第几个桌面；``target_index(规则)`` 是规则要的那个桌面（钉住的是 None）。
    ``fixed`` 是已经定下来的归属（启动后的监视里先前认过的窗口），原样保留，它们占着的规则不再分给别人。

    一模一样的几条规则（``_key`` 相同）算一组，一条只认一个窗口：已经在某条规则那个桌面上的先归它（免得两个终端互换位置），
    其余按 ``windows`` 的先后（出现的先后）分给还空着的；多出来的窗口归这一组的第一条。
    """
    fixed = dict(fixed or {})
    windows = list(windows)
    groups: dict[tuple, list[int]] = {}
    for index, rule in enumerate(rules):
        if rule["desktop"] != PIN:
            groups.setdefault(_key(rule), []).append(index)
    out: dict[int, int] = {hwnd: index for hwnd, index in fixed.items() if 0 <= index < len(rules)}
    contested: dict[tuple, list[Window]] = {}
    for window in windows:
        if window.hwnd in out:
            continue
        first = next((index for index, rule in enumerate(rules) if matches(rule, window)), None)
        if first is None:
            continue
        group = groups.get(_key(rules[first]), [])
        if len(group) > 1 and first in group:
            contested.setdefault(_key(rules[first]), []).append(window)
        else:
            out[window.hwnd] = first
    for key, waiting in contested.items():
        free = [index for index in groups[key] if index not in out.values()]
        rest: list[Window] = []
        for window in waiting:
            here = desktop_index(window)
            home = next((index for index in free if here is not None and target_index(rules[index]) == here), None)
            if home is None:
                rest.append(window)
                continue
            out[window.hwnd] = home
            free.remove(home)
        for window in rest:
            out[window.hwnd] = free.pop(0) if free else groups[key][0]
    return out


# ───────────────────────── 桌面 ─────────────────────────

def desktop_ops(current: list[str], wanted: list[str]) -> tuple[int, list[tuple[int, str]]]:
    """要把桌面变成配置里那样：先建几个（只往后加，不删），再给哪几个改名。``current`` 是此刻每个桌面的名字（没起名是空串）。
    配置里写的是「桌面 N」这种默认名的不改名——那是 Windows 自己显示的，改了反而把「没起名」变成了「起了个一样的名」。"""
    create = max(0, len(wanted) - len(current))
    names = list(current) + [""] * create
    renames = [(index, name) for index, name in enumerate(wanted) if not is_default_name(name) and names[index] != name]
    return create, renames


def target_of(rule: dict, desktops: list[str]) -> int | None | str:
    """规则要的桌面：第几个（从 0 数）；钉住返回 ``PIN``；名字不在 ``desktops`` 里返回 None。名字不分大小写。"""
    if rule["desktop"] == PIN:
        return PIN
    lowered = [name.lower() for name in desktops]
    name = rule["desktop"].lower()
    return lowered.index(name) if name in lowered else None


# ───────────────────────── 计划一次恢复 ─────────────────────────

@dataclass
class Plan:
    moves: list[tuple[Window, int]] = field(default_factory=list)       # (窗口, 去第几个桌面)
    pins: list[Window] = field(default_factory=list)
    placed: list[Window] = field(default_factory=list)                   # 已经在该在的地方
    missing: list[int] = field(default_factory=list)                     # 一个窗口都没认到的规则（下标）
    unknown: list[int] = field(default_factory=list)                     # 桌面名字不在 desktops 里的规则（下标）
    claims: dict[int, int] = field(default_factory=dict)                 # hwnd → 规则下标


def plan(windows: list[Window], settings: dict, desktop_ids: list[str], fixed: dict[int, int] | None = None) -> Plan:
    """按规则算出这一轮要挪谁。``desktop_ids`` 是此刻每个桌面的 GUID（顺序 = 第几个桌面）。"""
    rules, desktops = settings["rules"], settings["desktops"]
    position = {guid: index for index, guid in enumerate(desktop_ids)}

    def here(window: Window) -> int | None:
        return position.get(window.desktop)

    def wanted(rule: dict) -> int | None:
        target = target_of(rule, desktops)
        return None if target == PIN else target

    claims = assign(windows, rules, here, wanted, fixed)
    out = Plan(claims=claims)
    claimed_rules = set(claims.values())
    for window in windows:
        index = claims.get(window.hwnd)
        if index is None:
            continue
        target = target_of(rules[index], desktops)
        if target is None:
            if index not in out.unknown:
                out.unknown.append(index)
        elif target == PIN:
            (out.placed if window.pinned else out.pins).append(window)
        elif target >= len(desktop_ids):
            if index not in out.unknown:
                out.unknown.append(index)
        elif window.pinned or here(window) != target:
            out.moves.append((window, target))
        else:
            out.placed.append(window)
    out.missing = [index for index in range(len(rules)) if index not in claimed_rules]
    return out


# ───────────────────────── 保存布局：从此刻的窗口起草规则 ─────────────────────────

@dataclass(frozen=True)
class Workspace:
    """VS Code 自己记着的一个开着的窗口（``storage.json``）。"""
    uri: str
    label: str                       # 标题里的那个名字
    workspace: bool = False          # 多文件夹工作区（.code-workspace）


def _uri_name(uri: str) -> str:
    path = urlsplit(uri).path if "://" in uri else uri
    return unquote(path.rstrip("/").rsplit("/", 1)[-1])


def vscode_workspaces(storage) -> list[Workspace]:
    """VS Code 的 ``%APPDATA%\\Code\\User\\globalStorage\\storage.json``：``windowsState`` 下的 ``lastActiveWindow`` 和
    ``openedWindows[]``，每个窗口是 ``folder``（一个地址）或 ``workspace.configPath``（``.code-workspace`` 的地址）。
    工作区窗口在标题里叫 ``<文件名> (Workspace)``。读不出来的条目跳过；同一个地址只留一条。"""
    state = storage.get("windowsState") if isinstance(storage, dict) else None
    if not isinstance(state, dict):
        return []
    entries = [state.get("lastActiveWindow"), *(state.get("openedWindows") or [])]
    out: list[Workspace] = []
    seen: set[str] = set()
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        folder = entry.get("folder") or entry.get("folderUri")
        workspace = entry.get("workspace") if isinstance(entry.get("workspace"), dict) else None
        if isinstance(folder, str) and folder:
            item = Workspace(folder, _uri_name(folder))
        elif workspace and isinstance(workspace.get("configPath"), str):
            uri = workspace["configPath"]
            name = _uri_name(uri)
            name = name[: -len(".code-workspace")] if name.lower().endswith(".code-workspace") else name
            item = Workspace(uri, f"{name} (Workspace)", workspace=True)
        else:
            continue
        if item.uri not in seen and item.label:
            seen.add(item.uri)
            out.append(item)
    return out


def browser_keyword(process: str, title: str) -> str:
    """浏览器标题去掉末尾的「 - Google Chrome」（和它后面的用户名）：剩下的是当前标签页的标题。"""
    suffix = BROWSERS.get(process_name(process).lower(), "")
    text = str(title or "").strip()
    if suffix and suffix in text:
        text = text[: text.rindex(suffix)]
    return text.strip()


def draft(window: Window, desktop: str, workspaces: list[Workspace], *, whole_process: bool = False) -> dict | None:
    """一个窗口起草成一条规则。VS Code：关键字是工作区名，地址从 ``workspaces`` 里按名字找；没有工作区的窗口（Welcome）
    不起草。浏览器：当前标签页的标题。钉住的、且这个进程的窗口全是钉住的（``whole_process``，Slack 这种标题天天变的）：
    只要进程名。其余：整个标题——只写进程名的规则会把这个进程以后开的每个窗口都挪走。"""
    process = process_name(window.process)
    rule = {name: "" for name in RULE_FIELDS}
    rule["process"] = process
    rule["desktop"] = PIN if window.pinned else desktop
    if is_vscode(process):
        label = vscode_label(window.title)
        if not label:
            return None
        found = [item for item in workspaces if item.label == label]
        rule["title"] = label
        rule["vscode_uri"] = found[0].uri if len(found) == 1 else ""
        return rule
    if window.pinned and whole_process:
        return rule
    rule["title"] = browser_keyword(process, window.title) if process.lower() in BROWSERS else str(window.title).strip()
    return rule if rule["title"] else None


def desktop_names(current: list[str], configured: list[str], default_name: Callable[[int], str]) -> list[str]:
    """保存布局时的桌面名字：Windows 里起了名的照抄；没起名的沿用配置里那个位置原来写的，再没有就是「桌面 N」。"""
    return [name or (configured[index] if index < len(configured) else "") or default_name(index + 1)
            for index, name in enumerate(current)]


@dataclass
class Saved:
    settings: dict
    added: int = 0
    updated: int = 0
    skipped: int = 0                 # 起草不出规则的窗口（Welcome、没标题、桌面读不到）


def save(settings: dict, windows: list[Window], current_names: list[str], desktop_ids: list[str],
         workspaces: list[Workspace], default_name: Callable[[int], str], *, update: bool = True) -> Saved:
    """「保存当前布局」（``update=True``）和「从当前窗口添加」（``update=False``）。

    两者都先把认不出的窗口起草成新规则加在最后（同一条不加两遍）。``update`` 时还把认得出的窗口的规则改成它此刻所在的桌面——
    你改过的关键字、启动命令都留着，只改「放哪」；一条规则认到几个不同桌面上的窗口时，第一个窗口的桌面归它，其余各起一条。
    没认到任何窗口的规则原样留着（那个程序此刻没开）。
    """
    names = desktop_names(current_names, settings["desktops"], default_name) if update or not settings["desktops"] \
        else list(settings["desktops"])
    rules = [dict(rule) for rule in settings["rules"]]
    position = {guid: index for index, guid in enumerate(desktop_ids)}
    out = Saved({**settings, "desktops": names, "rules": rules})

    def where(window: Window) -> str | None:
        if window.pinned:
            return PIN
        index = position.get(window.desktop)
        return names[index] if index is not None and index < len(names) else None

    def here(window: Window) -> int | None:
        return position.get(window.desktop)

    claims = assign(windows, rules, here, lambda rule: target_of(rule, names) if rule["desktop"] != PIN else None)
    unpinned = {process_name(window.process).lower() for window in windows if not window.pinned}
    taken: dict[int, str] = {}
    for window in windows:
        desktop = where(window)
        index = claims.get(window.hwnd)
        if desktop is None:
            out.skipped += 1
            continue
        if index is not None:
            if not update:
                continue
            if index not in taken:
                taken[index] = desktop
                if rules[index]["desktop"] != desktop:
                    rules[index]["desktop"] = desktop
                    out.updated += 1
                continue
            if taken[index] == desktop:
                continue
            rule = {**rules[index], "desktop": desktop}
        else:
            rule = draft(window, desktop, workspaces, whole_process=process_name(window.process).lower() not in unpinned)
            if rule is None:
                out.skipped += 1
                continue
        if rule not in rules:
            rules.append(rule)
            out.added += 1
    out.settings["rules"] = rules[:MAX_RULES]
    return out


# ───────────────────────── 设置页上的提醒 ─────────────────────────

def warnings(settings: dict) -> list[tuple[str, str]]:
    """规则表里值得提醒的地方：``[(种类, 涉及的名字)]``。

    - ``same_label``：两条 VS Code 规则的工作区名一样、地址却不同——标题里分不出来是哪一个。可以把 VS Code 的 ``window.title``
      改成带 ``${folderPath}``，再把关键字写成 ``re:`` 开头的完整路径；
    - ``unknown_desktop``：规则写的桌面不在桌面名字表里；
    - ``browser``：浏览器规则按当前标签页的标题认，标签页一换就认不出了。
    """
    out: list[tuple[str, str]] = []
    labels: dict[str, set[str]] = {}
    for rule in settings["rules"]:
        if _vscode_rule(rule):
            labels.setdefault(rule["title"], set()).add(rule["vscode_uri"])
    out += [("same_label", label) for label, uris in labels.items() if len(uris) > 1]
    for rule in settings["rules"]:
        if target_of(rule, settings["desktops"]) is None and ("unknown_desktop", rule["desktop"]) not in out:
            out.append(("unknown_desktop", rule["desktop"]))
    if any(process_name(rule["process"]).lower() in BROWSERS and rule["title"] for rule in settings["rules"]):
        out.append(("browser", ""))
    return out


# ───────────────────────── 启动后的监视 ─────────────────────────

class Watch:
    """登录后肥鱼起来的头几分钟：窗口一个个冒出来（Chrome、VS Code 恢复得慢），每冒出一个认得出的就放到它的桌面上。

    每一轮 ``step`` 给它此刻的窗口和桌面，它回这一轮要挪的、要钉的、要启动的。一个窗口认过一次就不再管——
    之后你自己把它挪走了，监视不会跟你抢。认不出的窗口下一轮再看（标题可能还没定下来）。
    ``launch_missing`` 时，过了 ``launch_after`` 秒还一个窗口都没认到的规则，有 ``launch`` 或 ``vscode_uri`` 的各启动一次。
    """

    def __init__(self, settings: dict, started: float, *, launch_after: float = LAUNCH_AFTER_SECONDS) -> None:
        self.settings = settings
        self.started = started
        self.deadline = started + settings["watch_minutes"] * 60
        self.launch_after = launch_after
        self.claims: dict[int, int] = {}
        self.launched: set[int] = set()
        self.seen: set[int] = set()                  # 认到过窗口的规则（窗口后来关了也算：它出现过，不用替它启动）
        self.moved = 0
        self.pinned = 0
        self.placed = 0

    def done(self, now: float) -> bool:
        return now >= self.deadline

    def step(self, windows: list[Window], desktop_ids: list[str], now: float) -> tuple[list[tuple[Window, int]], list[Window], list[int]]:
        alive = {window.hwnd for window in windows}
        self.claims = {hwnd: index for hwnd, index in self.claims.items() if hwnd in alive}
        fresh = [window for window in windows if window.hwnd not in self.claims]
        result = plan(windows, self.settings, desktop_ids, fixed=self.claims)
        moves = [(window, target) for window, target in result.moves if window in fresh]
        pins = [window for window in result.pins if window in fresh]
        self.placed += sum(1 for window in result.placed if window in fresh)
        for window in fresh:
            if window.hwnd in result.claims and result.claims[window.hwnd] not in result.unknown:
                self.claims[window.hwnd] = result.claims[window.hwnd]
        self.seen.update(result.claims.values())
        launches: list[int] = []
        if self.settings["launch_missing"] and now - self.started >= self.launch_after:
            for index, rule in enumerate(self.settings["rules"]):
                if index in self.seen or index in self.launched or not (rule["launch"] or rule["vscode_uri"]):
                    continue
                self.launched.add(index)
                launches.append(index)
        return moves, pins, launches


def vscode_open_args(code: str, uri: str) -> list[str]:
    """``code --folder-uri <地址>``；多文件夹工作区（``.code-workspace``）用 ``--file-uri``。"""
    flag = "--file-uri" if uri.lower().rstrip("/").endswith(".code-workspace") else "--folder-uri"
    return [code, flag, uri]
