# -*- coding: utf-8 -*-
"""每只肥鱼的身份（slot）和它自己的配置文件，外加主进程留给设置进程的运行标记。零 Qt。

- slot 编号 ↔ 配置身份：0 是主肥鱼（``config.json``），N 是小肥鱼（``config-slot-N.json``）；
- 新的小肥鱼第一次出现时，从主配置抄一份给它（``seed_slot_config_from_main``）；
- 坏掉的配置文件换名留一份（``backup_corrupt_config``，``Config`` 读盘时用）；
- 运行标记 ``pet-runtime-v2-<pid>-slot-<N>.json``：主进程写肥鱼现在在哪，设置进程读了好避开它。
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import sys
import time
from pathlib import Path

from . import catalog
from .config import _bool_or_default, _read_json_dict, atomic_replace_with_retry


def _atomic_write_text(path: Path, text: str) -> None:
    """temp + ``os.replace`` 原子写入（缺陷 18）。失败上抛 OSError，由调用方处理。

    本文件的两处写盘（slot 落种 / runtime 标记）此前都是 ``path.write_text``
    直写：读者（主进程读配置、独立设置进程 read_live_instances）会在
    写盘中途读到半截 JSON。临时名带 PID 且以 ``.tmp`` 结尾（不匹配
    ``pet-runtime-v2-*.json``，不会被读侧当成标记）；替换走 config 的退避重试
    （骑过 Windows 读句柄造成的瞬时共享冲突），任何出口都清掉临时文件。
    """
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    try:
        tmp.write_text(text, encoding="utf-8")
        atomic_replace_with_retry(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def slot_to_instance_id(slot_id: int) -> str:
    """slot-0 映射为空 instance_id（主实例），slot-N 映射为 'slot-N'。"""
    return "" if slot_id == 0 else f"slot-{slot_id}"


def get_config_path_for_slot(config_dir: Path | str, slot_id: int) -> Path:
    """获取槽位对应的配置文件路径。"""
    config_path = Path(config_dir)
    return config_path / "config.json" if slot_id == 0 else config_path / f"config-slot-{slot_id}.json"


# 落种时剔除的每窗状态键：位置/朝向不继承，免得新鱼叠在主肥鱼身上；其余设置跟随主配置。
_SEED_EXCLUDE_KEYS = ("rx", "ry", "screen_name", "facing")


def seed_slot_config_from_main(config_dir: Path | str, slot_id: int) -> bool:
    """新 slot 的初始配置跟随主设置（大小另按 spawn_inherit_size / spawn_scale 定）。

    已经有配置文件的 slot 一个键都不碰：那是这只小肥鱼自己的记忆。
    返回 True 表示落了种；False 表示跳过（slot 0 / 已有配置）或读写失败。
    """
    if not slot_id:
        return False
    config_dir = Path(config_dir)
    slot_path = get_config_path_for_slot(config_dir, slot_id)
    if slot_path.exists():
        return False
    seed = _read_json_dict(config_dir / "config.json")
    if seed is None:
        return False
    seed["version"] = 4
    # 自启仅主槽
    seed["autostart_wanted"] = False
    # 生小肥鱼大小策略：开启继承 → 跟主配置 scale 走，默认再小一号
    # （spawn_smaller_than_main，主、小一眼可分）；
    # 关闭继承 → 用主配置里给“小肥鱼”单独选择的 spawn_scale。
    inherit_size = _bool_or_default(seed.get("spawn_inherit_size"), True)
    seed["spawn_inherit_size"] = inherit_size
    if not inherit_size:
        try:
            seed["scale"] = float(seed.get("spawn_scale", catalog.DEFAULT_SCALE))
        except (TypeError, ValueError):
            seed["scale"] = catalog.DEFAULT_SCALE
    elif _bool_or_default(seed.get("spawn_smaller_than_main"), True):
        try:
            seed["scale"] = catalog.smaller_scale_step(float(seed.get("scale") or catalog.DEFAULT_SCALE))
        except (TypeError, ValueError):
            seed["scale"] = catalog.smaller_scale_step(catalog.DEFAULT_SCALE)
    chat = seed.get("chat")
    if isinstance(chat, dict):
        providers = chat.get("providers")
        if isinstance(providers, dict):
            for provider in providers.values():
                if isinstance(provider, dict):
                    provider.pop("api_key", None)
                    provider.pop("vision_api_key", None)
    for key in _SEED_EXCLUDE_KEYS:
        seed.pop(key, None)
    try:
        _atomic_write_text(slot_path, json.dumps(seed, ensure_ascii=False, indent=2))
    except OSError:
        return False
    return True


def backup_corrupt_config(config_file: Path) -> Path | None:
    """损坏配置备份：使用毫秒时间戳加 PID 后缀，连续恢复不覆盖旧备份。"""
    if not config_file.is_file():
        return None
    timestamp = int(time.time() * 1000)
    backup_file = config_file.with_name(f"{config_file.name}.corrupt-{timestamp}-{os.getpid()}")
    try:
        shutil.copy2(config_file, backup_file)
        return backup_file
    except Exception as exc:
        logging.error("备份损坏配置文件失败: %s -> %s (%s)", config_file, backup_file, exc)
        return None


def pid_alive(pid: int) -> bool:
    """跨平台探活：Windows 用 OpenProcess + GetExitCodeProcess，其余用 kill(pid, 0)。"""
    if pid <= 0:
        return False
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.windll.kernel32
        # PROCESS_QUERY_LIMITED_INFORMATION（Vista+ 即可查退出码）
        handle = kernel32.OpenProcess(0x1000, False, pid)
        if not handle:
            return False
        try:
            # 句柄打得开 ≠ 进程还活着：进程被 TerminateProcess 后，只要还有人
            # 持着它的句柄（如父进程的 Popen 尚未 reap），进程对象不会销毁，
            # OpenProcess 一路成功。只有退出码仍是 STILL_ACTIVE 才算存活。
            code = wintypes.DWORD()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return False
            return code.value == 259  # STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


# --- 运行标记 --------------------------------------------------------------
_RUNTIME_V2_PREFIX = "pet-runtime-v2-"


def _slot_label(instance_id: str) -> str:
    """从 instance_id 提取 slot 标签（用于 runtime 标记文件名）。"""
    s = str(instance_id or "").strip()
    if not s or s == "slot-0":
        return "0"
    if s.startswith("slot-"):
        return s[len("slot-"):] or "0"
    return re.sub(r"[^A-Za-z0-9_-]", "_", s) or "0"


def runtime_marker_path(config_dir: Path | str, instance_id: str = "") -> Path:
    """返回某窗 runtime 标记的完整路径。"""
    return Path(config_dir) / f"{_RUNTIME_V2_PREFIX}{os.getpid()}-slot-{_slot_label(instance_id)}.json"


def write_runtime_marker(config_dir: Path | str, instance_id: str,
                         x: int, y: int, w: int, h: int,
                         *, versioned: bool = True) -> Path:
    """写入本窗 runtime 标记。``versioned`` 不起作用，只因为 ``overlay_shell`` 还在传。

    写入走 temp + 原子替换（缺陷 18）：设置进程的 read_live_instances 会在
    任意时刻读这些标记，直写会被它读到半截 JSON（旧行为据此把标记当陈旧删掉，
    活进程的避让几何凭空消失）。
    """
    path = runtime_marker_path(config_dir, instance_id)
    try:
        _atomic_write_text(path, json.dumps({
            'pid': os.getpid(),
            'x': int(x), 'y': int(y), 'w': int(w), 'h': int(h),
        }))
    except OSError:
        pass
    return path


def delete_runtime_marker(config_dir: Path | str, instance_id: str = "") -> None:
    """删除本窗 runtime 标记（「退出这只」必须显式删，否则活 pid 的陈旧标记会一直占着避让位置）。"""
    try:
        runtime_marker_path(config_dir, instance_id).unlink(missing_ok=True)
    except OSError:
        pass


def read_live_instances(
    config_dir: Path | str,
    *,
    pid_alive_fn=None,
) -> list[tuple[int, int, int, int, int]]:
    """读取目录内 runtime 标记，返回存活实例 (pid, x, y, w, h) 列表。

    **pid 已确认死亡的**标记顺手删除（避免越积越多）。pid_alive_fn 可注入（测试用）。

    缺陷 18：解析失败（半写文件）或字段非法（判不出 pid）的标记**只跳过、不删**
    ——写侧此刻可能正写到一半，删掉等于把活进程的避让标记清掉；只有确认 pid
    已死的标记才回收。
    """
    alive = pid_alive_fn if pid_alive_fn is not None else pid_alive
    instances: list[tuple[int, int, int, int, int]] = []
    try:
        files = list(Path(config_dir).glob(f'{_RUNTIME_V2_PREFIX}*.json'))
    except OSError:
        return instances
    for f in files:
        try:
            data = json.loads(f.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            continue  # 半写/损坏：判不出 pid，绝不删（可能是活进程正在写的文件）
        try:
            pid = int(data.get('pid', 0))
        except (AttributeError, TypeError, ValueError):
            continue  # 非对象 / pid 类型非法：同样只跳过不删
        if not alive(pid):
            # pid 已确认死亡：唯一的删除时机（陈旧标记不再虚增避让计数）。
            try:
                f.unlink()
            except OSError:
                pass
            continue
        try:
            x, y, w, h = (int(data.get(k, 0)) for k in ('x', 'y', 'w', 'h'))
        except (TypeError, ValueError):
            continue  # 进程还活着但几何非法：跳过并保留（下次写盘自然刷新）
        instances.append((pid, x, y, w, h))
    return instances
