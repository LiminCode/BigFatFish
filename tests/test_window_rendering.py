# -*- coding: utf-8 -*-
"""窗口渲染 / 角色区域 / Windows 逐像素命中测试。"""
from __future__ import annotations

import os

from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QBitmap, QColor, QImage, QRegion
from PySide6.QtWidgets import QApplication



def _qapp() -> QApplication:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    return QApplication.instance() or QApplication([])


# ================================================================ B5：每帧重建降本
# _rebuild_frame 缓存缩放后 ARGB32 图 / 同帧跳过；Windows 的 _mask_bounds 从
# 「实际绘制用画布」算起：drawPixmap(rect, frame_pixmap) → createAlphaMask →
# 直接扫描 1bpp 掩码得包围盒（窗口裁剪/阈值/DPR/采样语义与旧路径天然一致）。
# 铁律：mask bounds 与旧 QRegion 路径逐帧一致（旧算法为 bounds 基准）。


def test_create_alpha_mask_threshold_boundary():
    """createAlphaMask 默认阈值（B5 铁律）：alpha=127 不进 mask、128 进。

    直接用 Qt 的 QRegion 路径验证（与生产 _sync_mask 同一链路）。
    """
    _qapp()

    def mask_bounds(img):
        return QRegion(QBitmap.fromImage(img.createAlphaMask())).boundingRect()

    low = QImage(2, 1, QImage.Format.Format_ARGB32)
    low.fill(Qt.GlobalColor.transparent)
    low.setPixelColor(0, 0, QColor(255, 255, 255, 127))
    low.setPixelColor(1, 0, QColor(255, 255, 255, 127))
    assert mask_bounds(low).isEmpty()  # 全 127：不进 mask

    high = QImage(2, 1, QImage.Format.Format_ARGB32)
    high.fill(Qt.GlobalColor.transparent)
    high.setPixelColor(0, 0, QColor(255, 255, 255, 128))
    high.setPixelColor(1, 0, QColor(255, 255, 255, 128))
    assert mask_bounds(high) == QRect(0, 0, 2, 1)  # 全 128：进 mask

    mixed = QImage(2, 1, QImage.Format.Format_ARGB32)
    mixed.fill(Qt.GlobalColor.transparent)
    mixed.setPixelColor(0, 0, QColor(255, 255, 255, 127))
    mixed.setPixelColor(1, 0, QColor(255, 255, 255, 128))
    assert mask_bounds(mixed) == QRect(1, 0, 1, 1)  # 只有 128 列进


# ================================================================ P1：跨屏 DPR 变化
# moveEvent 接入 _refresh_frame_for_screen_dpr：窗口跨屏（DPR 变化）→ 强制
# 按新 DPR 重建帧；DPR 未变的普通移动 → 零开销。

# ================================================================ 素材变更 → 帧签名失效（P1/P2 回归）
# 无缓存重建路径下，素材文件变化必须使 _frame_signature 变化并触发真实重建
# （移植自已删除的 test_frame_pixmap_cache.py，剥掉 FramePixmapCache 断言）。
