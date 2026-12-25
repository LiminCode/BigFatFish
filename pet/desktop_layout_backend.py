# -*- coding: utf-8 -*-
"""桌面布局的 Windows 一侧：读窗口和虚拟桌面、挪窗口、钉窗口、建桌面、改桌面名（规则和计划在 ``desktop_layout``）。

**读**全走公开接口，任何 Windows 11 都能用：

- 窗口：``EnumWindows``，只要可见、没有所有者、不是工具窗口、有标题的顶层窗口。在别的桌面上的窗口被系统「藏」起来
  （``DWMWA_CLOAKED`` = ``DWM_CLOAKED_SHELL``）——它们照样要，被程序自己藏起来的不要；
- 窗口在哪个桌面：公开 COM ``IVirtualDesktopManager::GetWindowDesktopId``；
- 有哪些桌面、叫什么：注册表 ``HKCU\\…\\Explorer\\VirtualDesktops`` 的 ``VirtualDesktopIDs``（16 字节一个 GUID，顺序就是
  第几个桌面）和 ``Desktops\\{GUID}\\Name``（没起名的没有这一项）。

**写**要靠内部接口：公开的 ``MoveWindowToDesktop`` 只能挪自己进程的窗口。内部 COM 接口的 GUID 随 Windows 版本变，所以
不在 Python 里手写，而是用 ``tools/virtual_desktop/`` 里抄来的 MScholtes/VirtualDesktop（MIT）C# 源码，第一次用时拿系统
自带的 .NET Framework ``csc.exe`` 编译到数据目录（``desktop-layout/VirtualDesktop-<源码指纹>.exe``），之后每次挪窗口起它一次。
不随仓库带二进制。

``probe()`` 起它数一次桌面：数对了才算「能挪」。这台 Windows 的内部接口对不上时它会崩或数错，``Backend.can_move`` 就是假：
保存布局照常（只读），恢复停着，由服务冒一句「这个 Windows 版本还不支持挪窗口」。**这里的任何失败都不往外抛**：
读不到返回空，写不成返回假。
"""
from __future__ import annotations

import hashlib
import logging
import os
import subprocess
import sys
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .desktop_layout import Window, process_name

log = logging.getLogger(__name__)

SOURCE = Path(__file__).resolve().parent.parent / "tools" / "virtual_desktop" / "VirtualDesktop11-24H2.cs"
HELPER_DIR = "desktop-layout"                     # 数据目录下放编译结果的地方（缓存：源码在仓库里，删了下次再编）
HELPER_NAME = "VirtualDesktop-{}.exe"
#: 「钉在所有桌面上」的窗口，GetWindowDesktopId 回的是这两个之一（按程序钉 / 按窗口钉）
PINNED_IDS = frozenset({"bb64d5b7-4de3-4ab2-a87c-db7601aea7dc", "c2ddea68-66f2-4cf9-8264-1bfd00fbbbac"})
_REG_PATH = r"Software\Microsoft\Windows\CurrentVersion\Explorer\VirtualDesktops"
_NO_WINDOW = 0x08000000
_TIMEOUT = 20


def csc_path() -> Path | None:
    """系统自带的 C# 编译器（.NET Framework 4.x，Windows 10 / 11 都有）。"""
    root = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Microsoft.NET"
    for arch in ("Framework64", "Framework"):
        candidate = root / arch / "v4.0.30319" / "csc.exe"
        if candidate.is_file():
            return candidate
    return None


def source_digest(source: Path = SOURCE) -> str:
    return hashlib.sha256(source.read_bytes()).hexdigest()[:12]


def helper_path(data_dir, source: Path = SOURCE) -> Path:
    return Path(data_dir) / HELPER_DIR / HELPER_NAME.format(source_digest(source))


def build_helper(data_dir, *, source: Path = SOURCE, csc: Path | None = None,
                 run: Callable[..., subprocess.CompletedProcess] = subprocess.run) -> tuple[Path | None, str]:
    """编译好的帮手在哪；还没编（或源码变了）就现在编。返回（路径或 None, 没成的原因）。旧指纹的编译结果顺手删掉。"""
    try:
        target = helper_path(data_dir, source)
    except OSError as exc:
        return None, f"source: {exc}"
    if target.is_file():
        return target, ""
    compiler = csc or csc_path()
    if compiler is None:
        return None, "csc.exe not found"
    partial = target.with_name(f"{target.stem}.partial.exe")      # 编到一半被杀掉的不能留在正式的名字上
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        done = run([str(compiler), "-nologo", "-optimize", "-target:exe", f"-out:{partial}", str(source)],
                   capture_output=True, text=True, timeout=120, creationflags=_NO_WINDOW)
        if done.returncode != 0 or not partial.is_file():
            return None, f"csc exit {done.returncode}: {(done.stdout or '')[-300:]}"
        os.replace(partial, target)
    except (OSError, subprocess.SubprocessError) as exc:
        return None, f"csc: {exc}"
    for old in target.parent.glob(HELPER_NAME.format("*")):
        if old != target:
            try:
                old.unlink()
            except OSError:
                pass
    return target, ""


# ───────────────────────── 读：注册表里的桌面 ─────────────────────────

@dataclass(frozen=True)
class Desktop:
    id: str                    # GUID，小写、不带花括号
    name: str                  # 没起名是空串


def desktops() -> list[Desktop]:
    """此刻有哪些桌面（顺序 = 第几个）。不是 Windows / 读不到返回空表。"""
    if sys.platform != "win32":
        return []
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _REG_PATH) as key:
            raw, _kind = winreg.QueryValueEx(key, "VirtualDesktopIDs")
    except OSError:
        return []
    ids = [str(uuid.UUID(bytes_le=bytes(raw[i:i + 16]))) for i in range(0, len(raw) - len(raw) % 16, 16)]
    out = []
    for guid in ids:
        name = ""
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, rf"{_REG_PATH}\Desktops\{{{guid.upper()}}}") as key:
                name = str(winreg.QueryValueEx(key, "Name")[0] or "")
        except OSError:
            pass
        out.append(Desktop(guid, name))
    return out


# ───────────────────────── 读：窗口 ─────────────────────────

class _DesktopIdReader:
    """公开 COM ``IVirtualDesktopManager``，只用 ``GetWindowDesktopId``（虚表第 4 项）。每条线程自己建一个：COM 对象跟线程走。"""

    CLSID = "{aa509086-5ca9-4c25-8f95-589d3c07b48a}"
    IID = "{a5cd92ff-29be-454c-8d04-d82879fb3f1b}"

    def __init__(self) -> None:
        import ctypes
        from ctypes import wintypes as wt

        class GUID(ctypes.Structure):
            _fields_ = [("Data1", wt.DWORD), ("Data2", wt.WORD), ("Data3", wt.WORD), ("Data4", ctypes.c_ubyte * 8)]

        self._ctypes, self._GUID = ctypes, GUID
        ole32 = ctypes.OleDLL("ole32")
        try:
            ole32.CoInitializeEx(None, 0x2)                 # COINIT_APARTMENTTHREADED；已初始化过回 S_FALSE
        except OSError:
            pass                                            # RPC_E_CHANGED_MODE：这条线程已经是别的套间，照样能用
        clsid, iid = GUID(), GUID()
        ole32.CLSIDFromString(self.CLSID, ctypes.byref(clsid))
        ole32.CLSIDFromString(self.IID, ctypes.byref(iid))
        self._ptr = ctypes.c_void_p()
        ole32.CoCreateInstance(ctypes.byref(clsid), None, 0x1 | 0x4, ctypes.byref(iid), ctypes.byref(self._ptr))
        vtable = ctypes.cast(self._ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        self._get = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, wt.HWND, ctypes.POINTER(GUID))(vtable[4])
        self._release = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(vtable[2])

    def desktop_of(self, hwnd: int) -> str:
        guid = self._GUID()
        if self._get(self._ptr, hwnd, self._ctypes.byref(guid)) != 0:
            return ""
        raw = bytes(self._ctypes.string_at(self._ctypes.addressof(guid), 16))
        text = str(uuid.UUID(bytes_le=raw))
        return "" if text == "00000000-0000-0000-0000-000000000000" else text

    def close(self) -> None:
        if self._ptr:
            self._release(self._ptr)
            self._ptr = self._ctypes.c_void_p()


def _process_names(pids: set[int]) -> dict[int, str]:
    out: dict[int, str] = {}
    try:
        import psutil
    except ImportError:
        return out
    for pid in pids:
        try:
            out[pid] = process_name(psutil.Process(pid).name())
        except psutil.Error:
            out[pid] = ""
    return out


def windows() -> list[Window]:
    """此刻所有「应用窗口」和它们在哪个桌面。读不到桌面的窗口（系统的、不归虚拟桌面管的）不要。"""
    if sys.platform != "win32":
        return []
    import ctypes
    from ctypes import wintypes as wt

    user32, dwm = ctypes.windll.user32, ctypes.windll.dwmapi
    found: list[tuple[int, int, str]] = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, wt.HWND, wt.LPARAM)
    def visit(hwnd, _lparam):
        if not user32.IsWindowVisible(hwnd) or user32.GetWindow(hwnd, 4):      # GW_OWNER
            return True
        if user32.GetWindowLongW(hwnd, -20) & 0x80:                            # GWL_EXSTYLE & WS_EX_TOOLWINDOW
            return True
        cloaked = wt.DWORD()
        if dwm.DwmGetWindowAttribute(hwnd, 14, ctypes.byref(cloaked), 4) == 0 and cloaked.value & ~0x2:
            return True                                                         # 程序自己藏的；DWM_CLOAKED_SHELL(2) = 在别的桌面
        length = user32.GetWindowTextLengthW(hwnd)
        if not length:
            return True
        buffer = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buffer, length + 1)
        pid = wt.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        found.append((int(hwnd), int(pid.value), buffer.value))
        return True

    user32.EnumWindows(visit, 0)
    names = _process_names({pid for _h, pid, _t in found})
    try:
        reader = _DesktopIdReader()
    except OSError:
        log.warning("桌面布局：建不起 IVirtualDesktopManager", exc_info=True)
        return []
    try:
        out = []
        for hwnd, pid, title in found:
            desktop = reader.desktop_of(hwnd)
            if not desktop or not names.get(pid):
                continue
            pinned = desktop in PINNED_IDS
            out.append(Window(hwnd, names[pid], title, "" if pinned else desktop, pinned))
        return out
    finally:
        reader.close()


# ───────────────────────── 写：帮手进程 ─────────────────────────

@dataclass
class Result:
    ok: bool
    output: str = ""


class Helper:
    """起编译好的 VirtualDesktop.exe。一次调用可以串好几步（它的「管道」：``/gd:2 /mwh:123`` = 取第 3 个桌面、把窗口 123 挪过去），
    ``/q`` 不打印过程、``/co`` 一步出错接着做下一步——挪没挪成由调用方事后用公开接口读一遍核对，不靠它的退出码
    （它的退出码是「最后一步的结果」，比如桌面个数）。"""

    def __init__(self, exe: Path, *, run: Callable[..., subprocess.CompletedProcess] = subprocess.run) -> None:
        self.exe = Path(exe)
        self._run = run

    def call(self, *steps: str) -> Result:
        try:
            done = self._run([str(self.exe), "/q", "/co", *steps], capture_output=True, text=True, timeout=_TIMEOUT,
                             creationflags=_NO_WINDOW, encoding="utf-8", errors="replace")
        except (OSError, subprocess.SubprocessError) as exc:
            return Result(False, str(exc))
        return Result(True, f"exit {done.returncode}: {(done.stdout or '')[-300:]}{(done.stderr or '')[-300:]}".strip())

    def count(self) -> int | None:
        """它数出来的桌面个数（退出码）；崩了 / 超时是 None。"""
        try:
            done = self._run([str(self.exe), "/q", "/Count"], capture_output=True, text=True, timeout=_TIMEOUT,
                             creationflags=_NO_WINDOW, encoding="utf-8", errors="replace")
        except (OSError, subprocess.SubprocessError):
            return None
        return done.returncode if 0 < done.returncode < 1000 else None

    def move(self, moves: list[tuple[int, int]], pins: list[int]) -> Result:
        steps: list[str] = []
        for hwnd, index in moves:
            steps += [f"/gd:{index}", f"/mwh:{hwnd}"]
        steps += [f"/pwh:{hwnd}" for hwnd in pins]
        return self.call(*steps) if steps else Result(True)

    def unpin(self, hwnds: list[int]) -> Result:
        return self.call(*(f"/upwh:{hwnd}" for hwnd in hwnds)) if hwnds else Result(True)

    def create(self, names: list[str]) -> Result:
        steps: list[str] = []
        for name in names:
            steps += ["/New", f"/Name:{name}"] if name else ["/New"]
        return self.call(*steps) if steps else Result(True)

    def rename(self, renames: list[tuple[int, str]]) -> Result:
        steps: list[str] = []
        for index, name in renames:
            steps += [f"/gd:{index}", f"/Name:{name}"]
        return self.call(*steps) if steps else Result(True)


@dataclass
class Backend:
    """一次会话里的后端：读的三个函数 + 能挪时的帮手。``can_move`` 假时 ``helper`` 是 None，``reason`` 写着为什么。"""
    helper: Helper | None
    reason: str = ""
    read_windows: Callable[[], list[Window]] = windows
    read_desktops: Callable[[], list[Desktop]] = desktops

    @property
    def can_move(self) -> bool:
        return self.helper is not None


def probe(data_dir, *, build: Callable[..., tuple[Path | None, str]] = build_helper,
          read_desktops: Callable[[], list[Desktop]] = desktops,
          make: Callable[[Path], Helper] = Helper) -> Backend:
    """编译（第一次）并试一次帮手：它数出来的桌面个数和注册表里的对得上才算能挪。几秒钟，放后台线程里调。"""
    if sys.platform != "win32":
        return Backend(None, "not windows", read_desktops=read_desktops)
    exe, reason = build(data_dir)
    if exe is None:
        log.warning("桌面布局：帮手编译不出来：%s", reason)
        return Backend(None, reason, read_desktops=read_desktops)
    helper = make(exe)
    expected = len(read_desktops())
    counted = helper.count()
    if not expected or counted != expected:
        reason = f"helper counted {counted}, registry has {expected}"
        log.warning("桌面布局：这台 Windows 上挪不了窗口（%s）", reason)
        return Backend(None, reason, read_desktops=read_desktops)
    return Backend(helper, read_desktops=read_desktops)
