# -*- coding: utf-8 -*-
"""弹弓瞄准中按 Esc：合成窗不抢焦点，收不到自己的按键，靠应用级过滤器接（offscreen）。

应用级过滤器每个事件都要过一遍 Python（重绘 + 定时器 + 输入，每秒几千次；2026-09 实测占过
界面线程 9.4%），所以只在瞄准的几秒里挂着。这里真发按键事件到别的控件上，不直调处理器。
"""
from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, Qt, Signal
from PySide6.QtGui import QImage, QKeyEvent, QMouseEvent
from PySide6.QtWidgets import QApplication, QWidget

from pet.overlay_shell import OverlayShell
from pet.overlay_window import OverlayWindow
from pet.pet_sprite import INTERACTION_NORMAL, PetSprite
from tests.test_overlay_shell import FakeInstance, FakeLibrary, FakeScreen

app = QApplication.instance() or QApplication([])


# ---------------------------------------------------------------- 可按素材：真 PetSprite
class _FakeClip(QObject):
    """最小 clip：一帧不透明图（命中测试要真 alpha，故不能用 FakeSprite）。"""

    frameChanged = Signal(int)
    finished = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.frame = 0
        self.image = QImage(640, 360, QImage.Format.Format_ARGB32)
        self.image.fill(0xFF112233)

    def currentFrameNumber(self):
        return self.frame

    def currentImage(self):
        return self.image

    def frameCount(self):
        return 1

    def start(self):
        return True

    def stop(self):
        return True


class _ClipLibrary(FakeLibrary):
    """在 FakeLibrary 之上补 ``movie``/``no_mirror``（sprite 绑 clip 的两处依赖）。"""

    def __init__(self) -> None:
        super().__init__()
        self.no_mirror: set[str] = set()
        self._clip = _FakeClip()

    def movie(self, name):
        return self._clip


class _ClipInstance(FakeInstance):
    """用可按素材建库的实例（其余契约同 FakeInstance）。"""

    def _create_library(self, character_id):
        self.created_character_ids.append(character_id)
        return _ClipLibrary()


def _make_shell() -> OverlayShell:
    """真 sprite 的 OverlayShell（sprite_factory 走产品默认构造）。"""
    return OverlayShell(
        app, _ClipInstance(),
        screen=FakeScreen((0, 0, 1920, 1080), (0, 0, 1920, 1040)),
        sprite_factory=lambda lib, pos, scale: PetSprite(lib, pos=pos, scale=scale))


def _mouse(etype, pos, button=Qt.MouseButton.LeftButton, buttons=None):
    btns = button if buttons is None else buttons
    point = QPointF(float(pos[0]), float(pos[1]))
    return QMouseEvent(etype, point, point, button, btns,
                       Qt.KeyboardModifier.NoModifier)


def _right_press(pos):
    return _mouse(QEvent.Type.MouseButtonPress, pos, Qt.MouseButton.RightButton,
                  Qt.MouseButton.LeftButton | Qt.MouseButton.RightButton)


def _key(key: Qt.Key) -> QKeyEvent:
    return QKeyEvent(QEvent.Type.KeyPress, key, Qt.KeyboardModifier.NoModifier)


def _enter_aim(shell: OverlayShell):
    """真鼠标链路进瞄准：按下 → 拖动 → 右键；返回 (光标点, 锚点位置)。"""
    overlay = shell.overlay
    sprite = shell.sprite
    sprite.bind_clip("idle")
    sprite._rebuild_pixmap()
    center = sprite.rect().center()
    overlay.mousePressEvent(_mouse(QEvent.Type.MouseButtonPress,
                                   (center.x(), center.y())))
    assert overlay._mouse_grab is sprite
    moved = QPoint(center.x() + 24, center.y())
    overlay.mouseMoveEvent(_mouse(QEvent.Type.MouseMove, (moved.x(), moved.y()),
                                  Qt.MouseButton.NoButton,
                                  Qt.MouseButton.LeftButton))
    overlay.mousePressEvent(_right_press((moved.x(), moved.y())))
    assert overlay.slingshot.aiming, "真鼠标链路进瞄准失败"
    return moved, QPointF(sprite.pos)


def _press_key_elsewhere(key: Qt.Key) -> None:
    """按键落在别的控件上（合成窗没有焦点时就是这样）。"""
    other = QWidget()
    app.sendEvent(other, _key(key))
    other.deleteLater()


def test_escape_during_aim_cancels_the_shot():
    """瞄准中 Esc：取消会话、回锚点、收掉 grab，过滤器随之摘掉。"""
    shell = _make_shell()
    overlay = shell.overlay
    sprite = shell.sprite
    moved, anchored = _enter_aim(shell)
    # 先拉一段，制造非零 progress（取消路径里的回弹反馈分支）
    overlay.mouseMoveEvent(_mouse(QEvent.Type.MouseMove,
                                  (moved.x() - 60, moved.y() - 40),
                                  Qt.MouseButton.NoButton,
                                  Qt.MouseButton.LeftButton))
    assert overlay.slingshot.pull != QPointF(0, 0)

    _press_key_elsewhere(Qt.Key.Key_A)
    assert overlay.slingshot.aiming is True, "别的键不管"
    _press_key_elsewhere(Qt.Key.Key_Escape)

    assert overlay.slingshot.aiming is False
    assert overlay.slingshot.sprite is None
    assert sprite.pos == anchored                    # 回锚点（resume_drag=False）
    assert sprite.interaction_state == INTERACTION_NORMAL
    assert overlay._mouse_grab is None               # 会话结束：grab 收尾
    assert overlay._press_global is None


def test_the_application_filter_is_only_there_while_aiming(monkeypatch):
    """平时一个事件都不经过它：启动不挂，瞄准才挂，取消 / 关窗就摘。"""
    seen: list = []
    real = OverlayWindow.eventFilter
    monkeypatch.setattr(OverlayWindow, "eventFilter",
                        lambda self, watched, event: (seen.append(event.type()), real(self, watched, event))[1])
    shell = _make_shell()
    shell.start()
    _press_key_elsewhere(Qt.Key.Key_Escape)
    assert seen == []

    _enter_aim(shell)
    _press_key_elsewhere(Qt.Key.Key_Escape)
    assert QEvent.Type.KeyPress in seen
    assert shell.overlay.slingshot.aiming is False
    seen.clear()
    _press_key_elsewhere(Qt.Key.Key_Escape)
    assert seen == []

    _enter_aim(shell)
    shell.overlay.close()
    seen.clear()
    _press_key_elsewhere(Qt.Key.Key_Escape)
    assert seen == []
    shell.stop()
