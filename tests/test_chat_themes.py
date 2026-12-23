# -*- coding: utf-8 -*-
"""聊天背景主题注册表完整性 + 解析。"""

import re
from pathlib import Path

from pet.chat.themes import (
    THEMES, build_modern_custom_overlay_qss, scale_background_pixmap, theme_names,
)

ASSETS = Path(__file__).resolve().parents[1] / 'assets' / 'chat'


def test_every_theme_has_art_file():
    for key, theme in THEMES.items():
        assert (ASSETS / theme['file']).is_file(), f'{key} 缺壁纸 {theme["file"]}'


def test_theme_fields_valid():
    for key, theme in THEMES.items():
        assert len(theme['focus']) == 4 and all(0 <= v <= 1 for v in theme['focus']), key
        assert re.fullmatch(r'#[0-9a-fA-F]{6}', theme['accent']), key
        assert len(theme['scrim']) == 4 and all(0 <= c <= 255 for c in theme['scrim']), key
        assert theme['name'], key


def test_modern_custom_background_uses_readable_message_cards_without_hiding_image():
    qss = build_modern_custom_overlay_qss('#3994ff')
    assert 'QFrame#message-bubble { background: transparent;' in qss
    assert 'QFrame#message-surface {' in qss
    assert 'padding: 12px 16px' in qss
    assert 'border-radius: 12px' in qss
    assert 'QFrame#message-surface[state="error"] {' in qss
    assert 'QWidget#message-timeline { background: transparent; }' in qss


def test_theme_names_unique_and_nonempty():
    keys = [k for k, _ in theme_names()]
    assert len(keys) == len(set(keys)) == len(THEMES)


def test_all_builtin_themes_resolve():
    import os
    os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
    from PySide6.QtWidgets import QApplication
    from pet.chat.widgets import ChatWindow
    from pet.chat import session_store
    from pet.config import Config
    import tempfile

    app = QApplication.instance() or QApplication([])
    for key in THEMES:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Config(tmp)
            cfg.set('modern_chat_background', f'builtin:{key}')
            win = ChatWindow(cfg, 'shenshen')
            assert win._bg_pixmap is not None and not win._bg_pixmap.isNull(), key
            assert win._bg_theme['accent'] == THEMES[key]['accent']
            win.close()
            # conftest 的 writer 收口在 fixture teardown，晚于本 with 块的
            # rmtree——必须在目录清理前排空并关闭后台写盘线程，否则 writer
            # 的 mkdir+写盘与 rmtree 竞态（CI windows-latest 实录 WinError 145）。
            assert session_store.close_all_writers() is True


# ---------------------------------------------------------- 取景框（focus/自定义裁切）
def test_cover_draw_offset_keeps_focus_rect_fully_visible():
    from pet.chat.themes import background_draw_offset

    # 200x100 源图 cover 进 100x100 窗口 → sw=200, sh=100；取景框 [0.25,0.75] 应完整可见
    x, y = background_draw_offset(0, 0, 100, 100, 200, 100, (0.25, 0.0, 0.5, 1.0))
    assert (x, y) == (-50, 0)
    # 取景框像素 [50,150] 平移后落在 [0,100]
    assert x + 0.25 * 200 >= 0 and x + 0.75 * 200 <= 100


def test_cover_draw_offset_custom_crop_left_edge():
    from pet.chat.themes import background_draw_offset

    # 自定义取景框贴左缘 [0,0.25]：应左对齐（x=0）而非居中
    x, y = background_draw_offset(0, 0, 100, 100, 200, 100, (0.0, 0.0, 0.25, 1.0))
    assert (x, y) == (0, 0)


def test_cover_draw_offset_clamped_to_cover_bounds():
    from pet.chat.themes import background_draw_offset

    # 取景框比窗口还大（fw=1.0）：居中于主体，且不超出 cover 边界 [-100, 0]
    x, y = background_draw_offset(0, 0, 100, 100, 200, 100, (0.0, 0.0, 1.0, 1.0))
    assert -100 <= x <= 0 and y == 0


def test_background_is_scaled_to_cover_the_window():
    from PySide6.QtGui import QPixmap
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    pixmap = QPixmap(100, 50)
    assert scale_background_pixmap(pixmap, 100, 100).size().toTuple() == (200, 100)
    assert scale_background_pixmap(pixmap, 400, 100).size().toTuple() == (400, 200)
    app.processEvents()


def test_a_custom_image_opens_in_the_widescreen_window(tmp_path):
    from PySide6.QtGui import QColor, QPixmap
    from PySide6.QtWidgets import QApplication
    from pet.chat.widgets import ChatWindow
    from pet.config import Config

    app = QApplication.instance() or QApplication([])
    custom = tmp_path / 'wallpaper.png'
    image = QPixmap(32, 32)
    image.fill(QColor('#123456'))
    assert image.save(str(custom))
    cfg = Config(tmp_path / 'config')
    plain = ChatWindow(cfg, 'shenshen')
    assert plain._bg_pixmap is None
    plain.close()
    cfg.set('modern_chat_background', str(custom.resolve()))
    window = ChatWindow(cfg, 'shenshen')
    assert window._bg_pixmap is not None and window._bg_theme is None
    assert 'QFrame#chat-main { background: transparent; }' in window.styleSheet()
    assert 'QFrame#deepseek-sidebar { background: rgba(' in window.styleSheet()
    window.close()
    app.processEvents()


def test_the_window_paints_the_background_around_the_theme_subject(tmp_path, monkeypatch):
    """聊天窗重写曾丢掉取景：paintEvent 必须把主题的主体框传给偏移计算。"""
    from PySide6.QtWidgets import QApplication
    from pet.chat import themes as chat_themes
    from pet.chat.widgets import ChatWindow
    from pet.config import Config

    app = QApplication.instance() or QApplication([])
    cfg = Config(tmp_path)
    cfg.set('modern_chat_background', 'builtin:whale')
    window = ChatWindow(cfg, 'shenshen')
    seen, original = [], chat_themes.background_draw_offset

    def spy(*args):
        seen.append(args[6])
        return original(*args)

    monkeypatch.setattr(chat_themes, 'background_draw_offset', spy)
    window.show()
    app.processEvents()
    window.grab()
    window.close()
    app.processEvents()
    assert seen and set(seen) == {THEMES['whale']['focus']}
    assert chat_themes.background_focus_rect(None) == chat_themes.DEFAULT_FOCUS
