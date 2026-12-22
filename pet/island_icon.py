# -*- coding: utf-8 -*-
"""灵动岛的图标：把用户挑的图收下来，并告诉设置表此刻能选哪几个（2026-10-20 要的，2026-12-22 起在配置全景上改）。

页面上点「选图片…」，肥鱼弹系统的选文件对话框（``panorama/actions.pick_island_icon``）：

- 选中的图缩到最长边 ``MAX_EDGE``、存成 PNG，复制进肥鱼配置目录下的 ``ICON_DIR``（文件名带内容哈希）。原文件以后移走 / 删掉
  都不影响；岛也不用常驻一张几十 MB 的大图；
- 页面只能选**这里列出来的**：默认头像、现在用着的、这次运行里刚挑的那一张（``offer``）。页面自己编一个路径交上来不收；
- 旧配置里的 emoji（下拉框时代选的）不动它就原样留着，岛照旧会画。

配置值沿用岛早就认的 ``img:<路径>``（``dynamic_island._ICON_IMG_PREFIX``）。
"""
from __future__ import annotations

import hashlib
import logging
from pathlib import Path

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QStandardPaths, Qt
from PySide6.QtGui import QImage

from .i18n import t

log = logging.getLogger(__name__)

#: 配置目录下放图标副本的子目录
ICON_DIR = "island-icons"
#: 副本的最长边（像素）。岛里图标画 22 逻辑像素，200% 缩放也只要 44
MAX_EDGE = 128
AUTO = "auto"
IMG_PREFIX = "img:"
#: 这次运行里刚从对话框挑的那一张（配置值），还没存上时也得能选
_offered = ""


def import_icon(source: str | Path, data_dir: str | Path) -> Path | None:
    """把 ``source`` 这张图缩好存进 ``data_dir/ICON_DIR``，返回副本路径；读不了返回 None。"""
    image = QImage(str(source))
    if image.isNull():
        return None
    if max(image.width(), image.height()) > MAX_EDGE:
        image = image.scaled(MAX_EDGE, MAX_EDGE, Qt.AspectRatioMode.KeepAspectRatio,
                             Qt.TransformationMode.SmoothTransformation)
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    if not image.save(buffer, "PNG"):
        return None
    buffer.close()
    payload = bytes(data.data())
    folder = Path(data_dir) / ICON_DIR
    target = folder / f"icon-{hashlib.sha1(payload).hexdigest()[:12]}.png"
    try:
        folder.mkdir(parents=True, exist_ok=True)
        if not target.exists():
            target.write_bytes(payload)
    except OSError:
        log.warning("灵动岛图标：写入副本失败 %s", target, exc_info=True)
        return None
    return target


def prune_icons(data_dir: str | Path, *keep: str) -> int:
    """删掉 ``ICON_DIR`` 里除 ``keep``（几个配置值）以外的副本。返回删了几个。"""
    folder = Path(data_dir) / ICON_DIR
    kept = {Path(value[len(IMG_PREFIX):]).name for value in keep if value.startswith(IMG_PREFIX)}
    removed = 0
    for path in folder.glob("icon-*.png") if folder.is_dir() else ():
        if path.name in kept:
            continue
        try:
            path.unlink()
            removed += 1
        except OSError:
            log.debug("灵动岛图标：删旧副本失败 %s", path, exc_info=True)
    return removed


def offer(copy: Path, data_dir: str | Path, in_use: str) -> str:
    """刚挑好的副本从此可选，返回它的配置值。更早的副本清掉，在用的（``in_use``）留着：这一张还不一定存得上。"""
    global _offered
    _offered = IMG_PREFIX + str(copy)
    prune_icons(data_dir, in_use, _offered)
    return _offered


def forget() -> None:
    """忘掉刚挑的那一张（测试用）。"""
    global _offered
    _offered = ""


def choices(current) -> tuple:
    """除了默认头像，此刻还能选什么（设置表的 ``live_choices``）：现在用着的、刚挑的。"""
    values = [value for value in dict.fromkeys((str(current or AUTO), _offered)) if value and value != AUTO]
    return tuple((value, _words(value)) for value in values)


def _words(value: str) -> str:
    if not value.startswith(IMG_PREFIX):
        return t("settings.island_icon.emoji")
    return t("settings.island_icon.custom" if Path(value[len(IMG_PREFIX):]).is_file() else "settings.island_icon.missing")


def start_dir() -> str:
    """对话框从哪打开：「图片」文件夹。"""
    pictures = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.PicturesLocation)
    return pictures if pictures and Path(pictures).is_dir() else str(Path.home())
