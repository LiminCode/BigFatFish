# -*- coding: utf-8 -*-
"""架构红线断言（结构线纪律的机器化）。

红了就是架构倒退，不许靠改测试放行：
1. 依赖方向：纯逻辑层（collision / physics / 设置表这类）不依赖 Qt。
2. 私有面冻结：肥鱼宿主（``OverlayShell``）的私有成员不许被 app.py / agent_link.py / context_menus/ 直接碰。
3. 已下线的模块不许回潮；设置对话框的行数只降不涨。
"""
from __future__ import annotations

import re
from pathlib import Path

PET_DIR = Path(__file__).resolve().parents[1] / "pet"

# modern_settings_dialog.py 行数预算 = 实测值，只许降不许涨：设置正在搬去配置全景（ADR 0014），新设置不进这个文件；
# 确实要加接线时，控件 / 说明 / 保存放到 settings_*.py，预算上调的理由写在 PR 里。
MODERN_SETTINGS_DIALOG_PY_LINE_BUDGET = 1460


def _read(name: str) -> str:
    return (PET_DIR / name).read_text(encoding="utf-8")


def test_pure_logic_modules_do_not_import_qt():
    # general_settings（设置表在没有 Qt 的进程里直接用它）同样零 Qt。
    # 2026-09-23 加入 overlay_settings_command：D12 指令通道的写/读/消费与拓扑门
    # 必须零 Qt——独立设置进程（pet/__main__.py --settings）禁止导入 pet.app/
    # overlay_shell，env 读取的唯一实现只能落在两侧都能 import 的轻模块里。
    # 2026-12-13 加入 reading：长材料朗读的切段 / 估价 / 清点是纯逻辑（ADR 0025），存储探针在没有 Qt 的进程里也要
    # 导入它；线程和信号在 reading_service 那一层。
    for name in (
        "collision.py", "physics.py",
        "general_settings.py", "overlay_settings_command.py", "reading.py",
    ):
        src = _read(name)
        assert "PySide6" not in src, f"{name} 引入了 Qt 依赖，破坏纯函数层定位"


# 多进程多宠退役层（PHASE4_DESIGN.md §3 T6 清单，4.4a 停用 / 4.4b 删除）。
# 4.4a 机器化守卫：**overlay 新路径**（单合成窗渲染面）必须零 import 这些
# 模块——新架构的多宠碰撞/身份/生命周期全部在进程内 sprite 世界自足，
# 一旦回潮就是"新路径又骑回多进程 IPC/文件锁"的架构倒退。
# 4.4b 追加守卫：这些模块文件本身必须**不存在**（删除刀不许被静默回退），
# 且全 pet/ 树（不只新路径）不得再 import 它们。
RETIRED_MULTIPROCESS_MODULES = (
    "collision_ipc",
    "collision_codec",
    "collision_client",
    "collision_debug",
    "instance_launcher",
    "child_pet_cleanup",
    # 2026-12-24 删掉的旧窗口渲染（ADR 0036）
    "window",
    "window_placement",
    "window_screen",
    "window_optional_services",
    "decode_fanout",
    "edge_probe",
    "throw_egg",
    "island_collision",
    "multi_window_shared",
)


def test_retired_multiprocess_layer_files_are_gone():
    """4.4b 机器化守卫：退役层文件必须不存在（防"删了又被合回来"）。"""
    present = [name for name in RETIRED_MULTIPROCESS_MODULES
               if (PET_DIR / f"{name}.py").exists()]
    assert not present, (
        "多进程多宠退役层文件回潮（T6 清单已删除）：\n" + "\n".join(present)
    )


def test_pet_tree_has_zero_retired_layer_imports():
    """4.4b 机器化守卫：整个 pet/ 树零 import 退役层模块。

    与上一条互补：文件不存在是"删干净"，本条约住"任何模块都不得再 import"
    （含函数级延迟 import 与 from pet.xxx 绝对写法）。
    """
    offenders = []
    for path in sorted(PET_DIR.rglob("*.py")):
        for lineno, line in enumerate(
                path.read_text(encoding="utf-8").splitlines(), 1):
            stripped = line.strip()
            if not (stripped.startswith("from ") or stripped.startswith("import ")):
                continue
            for retired in RETIRED_MULTIPROCESS_MODULES:
                if re.search(rf"\b{retired}\b", stripped):
                    offenders.append(f"{path.name}:{lineno}: {stripped}")
    assert not offenders, (
        "pet/ 内仍有 import 多进程多宠退役层（架构倒退）：\n"
        + "\n".join(offenders)
    )


def _overlay_new_path_modules() -> tuple[str, ...]:
    """新路径模块清单：overlay_* / sprite_* / pet_sprite / tick_* / island_bridge。

    按目录枚举（而不是硬编码文件名）——新路径新增模块自动纳入守卫，
    不会因为"忘了加名单"漏掉一次回潮。
    """
    patterns = ("overlay_*.py", "sprite_*.py", "tick_*.py")
    names = {"pet_sprite.py", "island_bridge.py"}
    for pattern in patterns:
        names.update(p.name for p in PET_DIR.glob(pattern))
    return tuple(sorted(names))


def test_overlay_new_path_has_zero_retired_layer_imports():
    """4.4a 停用刀：新路径零 import 多进程多宠退役层（T6）。"""
    offenders = []
    modules = _overlay_new_path_modules()
    assert "overlay_shell.py" in modules and "sprite_collision.py" in modules, (
        "新路径模块枚举失效（目录变动？），守卫清单必须非空"
    )
    for name in modules:
        for lineno, line in enumerate(_read(name).splitlines(), 1):
            stripped = line.strip()
            if not (stripped.startswith("from ") or stripped.startswith("import ")):
                continue  # 只查 import 语句，注释里的历史提及不算回潮
            for retired in RETIRED_MULTIPROCESS_MODULES:
                if re.search(rf"\b{retired}\b", stripped):
                    offenders.append(f"{name}:{lineno}: {stripped}")
    assert not offenders, (
        "overlay 新路径 import 了多进程多宠退役层模块（架构倒退）：\n"
        + "\n".join(offenders)
    )


def test_pet_host_private_surface_frozen():
    """肥鱼宿主的私有成员在以下文件中必须保持零命中（要用就先开公开方法）。"""
    pattern = re.compile(r"(?:win|pet|window)\._[a-z]")
    offenders = []
    for rel in ("app.py", "agent_link.py"):
        for lineno, line in enumerate(_read(rel).splitlines(), 1):
            if pattern.search(line):
                offenders.append(f"{rel}:{lineno}: {line.strip()}")
    for path in sorted((PET_DIR / "context_menus").glob("*.py")):
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if pattern.search(line):
                offenders.append(f"context_menus/{path.name}:{lineno}: {line.strip()}")
    assert not offenders, "宿主私有面回潮：\n" + "\n".join(offenders)


def test_modern_settings_dialog_py_line_budget():
    lines = len(_read("modern_settings_dialog.py").splitlines())
    assert lines <= MODERN_SETTINGS_DIALOG_PY_LINE_BUDGET, (
        f"modern_settings_dialog.py 涨到 {lines} 行（预算 {MODERN_SETTINGS_DIALOG_PY_LINE_BUDGET}）。"
        "新设置进配置全景，不进这个文件；请勿为达标压缩行宽 / 合并语句。"
    )


def test_modern_settings_dialog_no_top_level_chat_import():
    """no-chat 打包变体 excludes=['pet.chat']：modern_settings_dialog 顶层若直接
    import pet.chat.*，产物运行时点「肥鱼设置」会在模块
    导入期抛 ModuleNotFoundError，导致设置界面整体打不开（测试环境因 pet.chat
    齐全而全绿，属打包专属回归）。chat 依赖必须延迟到 include_ai 分支内的
    函数级 import，no-chat 时 include_ai=False 不触发。"""
    offenders = []
    for lineno, line in enumerate(_read("modern_settings_dialog.py").splitlines(), 1):
        if line[:1].isspace():
            continue  # 仅检查模块顶层（无缩进）import；函数内延迟 import 合法
        stripped = line.strip()
        if (stripped.startswith("from .chat")
                or stripped.startswith("from pet.chat")
                or stripped.startswith("import pet.chat")
                or stripped == "from . import chat"):
            offenders.append(f"modern_settings_dialog.py:{lineno}: {stripped}")
    assert not offenders, (
        "modern_settings_dialog 顶层 import pet.chat 回潮：no-chat 打包变体"
        "（excludes=['pet.chat']）运行时设置界面会打不开。chat 依赖须延迟到"
        " include_ai 分支内的函数级 import。\n" + "\n".join(offenders)
    )


def test_settings_widgets_orphan_cluster_guard():
    """孤儿簇（批6-7 拆分被上游合并静默回退的死文件）防再发：settings_widgets.py
    与 settings_styles*.qss 不允许「存在且零引用」态——要么已删除，要么被
    pet/ 内某模块 import/读取（read_text/QFile）。"""
    targets = (
        "settings_widgets.py",
        "settings_styles.qss",
        "settings_styles_dark.qss",
        "settings_styles_dark_browser.qss",
    )
    py_sources = [p.read_text(encoding="utf-8") for p in PET_DIR.rglob("*.py")]
    for name in targets:
        path = PET_DIR / name
        if not path.exists():
            continue  # 已删除：允许的终态
        needle = name[:-3] if name.endswith(".py") else name
        assert any(needle in src for src in py_sources), (
            f"{name} 存在但零引用——批6-7 孤儿簇回退态，须删除或恢复接线"
        )
