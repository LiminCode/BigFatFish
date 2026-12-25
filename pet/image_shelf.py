# -*- coding: utf-8 -*-
"""一项「选一张自己的图片」的设置：把用户挑的图收下来，并告诉设置表此刻能选哪几张。

配置全景的页面上点「选图片…」，肥鱼弹系统的选文件对话框（``panorama/actions.pick_image``）。每一项用一个 ``ImageShelf``
（灵动岛图标 ``island_icon.py``、对话背景 ``chat_background.py``）：

- 选中的图缩到最长边 ``max_edge``，复制进肥鱼配置目录下的 ``folder``（文件名带内容哈希）。原文件以后移走 / 删掉都不影响；
- 页面只能选**这里列出来的**：现在用着的、这次运行里刚挑的那一张（``offer``）。页面自己编一个路径交上来不收；
- 旧副本在下次挑图时清掉，只清 ``folder`` 里自己起的名字，用户自己的文件不碰。
"""
from __future__ import annotations

import hashlib
import logging
from pathlib import Path

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QStandardPaths, Qt
from PySide6.QtGui import QImageReader

from .config import _write_durably

log = logging.getLogger(__name__)


class ImageShelf:
    def __init__(self, folder: str, stem: str, max_edge: int, *, prefix: str = "", photos: bool = False) -> None:
        """``prefix``：配置值里路径前面的记号。``photos``：没有透明部分的存成 JPEG（大图存 PNG 要好几 MB）。"""
        self.folder, self.stem, self.max_edge, self.prefix, self.photos = folder, stem, max_edge, prefix, photos
        self._offered = ""                  # 这次运行里刚从对话框挑的那一张（配置值），还没存上时也得能选

    def path_of(self, value: str) -> Path:
        return Path(value[len(self.prefix):])

    def import_image(self, source: str | Path, data_dir: str | Path) -> Path | None:
        """把 ``source`` 这张图缩好存进 ``data_dir/folder``，返回副本路径；读不了返回 None。"""
        reader = QImageReader(str(source))
        reader.setAutoTransform(True)       # 手机照片的方向写在 EXIF 里
        reader.setDecideFormatFromContent(True)
        image = reader.read()
        if image.isNull():
            return None
        if max(image.width(), image.height()) > self.max_edge:
            image = image.scaled(self.max_edge, self.max_edge, Qt.AspectRatioMode.KeepAspectRatio,
                                 Qt.TransformationMode.SmoothTransformation)
        jpeg = self.photos and not image.hasAlphaChannel()
        data = QByteArray()
        buffer = QBuffer(data)
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        if not (image.save(buffer, "JPEG", 92) if jpeg else image.save(buffer, "PNG")):
            return None
        buffer.close()
        payload = bytes(data.data())
        folder = Path(data_dir) / self.folder
        target = folder / f"{self.stem}-{hashlib.sha1(payload).hexdigest()[:12]}.{'jpg' if jpeg else 'png'}"
        try:
            folder.mkdir(parents=True, exist_ok=True)
            _write_durably(target, payload)     # 已经有同名的也重写：上次可能写到一半断电
        except OSError:
            log.warning("收下图片：写入副本失败 %s", target, exc_info=True)
            return None
        return target

    def prune(self, data_dir: str | Path, *keep: str) -> int:
        """删掉 ``folder`` 里除 ``keep``（几个配置值）以外的副本。返回删了几个。"""
        folder = Path(data_dir) / self.folder
        kept = {self.path_of(value).name for value in keep if value and value.startswith(self.prefix)}
        removed = 0
        for path in folder.glob(f"{self.stem}-*.*") if folder.is_dir() else ():
            if path.name in kept:
                continue
            try:
                path.unlink()
                removed += 1
            except OSError:
                log.debug("收下图片：删旧副本失败 %s", path, exc_info=True)
        return removed

    def offer(self, copy: Path, data_dir: str | Path, in_use: str) -> str:
        """刚挑好的副本从此可选，返回它的配置值。更早的副本清掉，在用的（``in_use``）留着：这一张还不一定存得上。"""
        self._offered = self.prefix + str(copy)
        self.prune(data_dir, in_use, self._offered)
        return self._offered

    def forget(self) -> None:
        """忘掉刚挑的那一张（测试用）。"""
        self._offered = ""

    def values(self, current, *fixed: str) -> list[str]:
        """除了 ``fixed`` 那几个固定的，此刻还能选什么：现在用着的、刚挑的。"""
        return [value for value in dict.fromkeys((str(current or ""), self._offered)) if value and value not in fixed]


def start_dir() -> str:
    """对话框从哪打开：「图片」文件夹。"""
    pictures = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.PicturesLocation)
    return pictures if pictures and Path(pictures).is_dir() else str(Path.home())
