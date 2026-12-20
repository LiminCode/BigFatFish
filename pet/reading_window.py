# -*- coding: utf-8 -*-
"""「长文转语音」小窗：贴一大段字，选 MiniMax 模型和保存目录，切段、合成、接成一个 mp3。

切段和合成在 ``reading``，线程和「一次一个任务」在 ``ReadingService.start_text``（ADR 0025）；这里只有界面。
关掉窗口不停任务（停要点「取消」），再打开接着看进度。上次用的目录和模型记在配置键 ``tts`` 的 ``paste_dir`` / ``paste_model``。
音色和平台用配置全景「语音」那一组的，这里只显示。
"""
from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QButtonGroup, QFileDialog, QHBoxLayout, QLabel, QLineEdit, QMessageBox,
                               QPlainTextEdit, QVBoxLayout, QWidget)

from . import minimax_tts, reading, tts_settings
from .i18n import current_language, t
from .settings_widgets import TiltButton
from .window_theme import resolve_dark, theme_preference, window_tokens

log = logging.getLogger(__name__)

STATS_DELAY_MS = 300                    # 停手这么久才重新数字数和段数：几十万字时每敲一下都数会卡
_NAME_HEAD = 30                         # 默认文件名取第一行的这么多个字

_QSS = """
QWidget#readingPaste {{
    background: {page}; color: {text}; font-size: 13px;
    font-family: "Segoe UI", "PingFang SC", "Microsoft YaHei UI", sans-serif;
}}
QLabel {{ color: {text}; }}
QLabel#muted {{ color: {muted}; font-size: 12px; }}
QPlainTextEdit, QLineEdit {{
    background: {field}; color: {text}; border: 2px solid transparent; border-radius: 0; padding: 6px 8px;
}}
QPlainTextEdit:focus, QLineEdit:focus {{ border: 2px solid {accent}; }}
QPushButton {{
    background: transparent; color: {text}; border: 2px solid {outline}; border-radius: 0;
    min-height: 26px; padding: 2px 14px; font-weight: 600;
}}
QPushButton:hover {{ background: {tile_hover}; }}
QPushButton:pressed {{ background: {outline}; color: {page}; }}
QPushButton:checked {{ background: {selected}; color: {selected_text}; border-color: {selected}; }}
QPushButton:focus {{ border-color: {accent}; }}
QPushButton:disabled {{ color: {disabled}; border-color: {disabled}; }}
"""


def default_name(text: str, now: datetime) -> str:
    """没填文件名时叫什么：要念的第一行（截短）+ 月日。"""
    head = next((line.strip() for line in reading.speakable(text[:2000]).splitlines() if line.strip()), "")
    head = head[:_NAME_HEAD].strip(" 。.!！?？,，:：;；")
    return f"{head or t('reading.paste.untitled')} {now:%m-%d}"


class ReadingPasteWindow(QWidget):
    """``service`` = ``ReadingService``。``ask(title, question) -> bool`` 和 ``open_folder(path)`` 可替换（测试用）。"""

    def __init__(self, config, service, *, ask=None, choose_folder=None, open_folder=None, now=None,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent, Qt.WindowType.Window)
        self.setObjectName("readingPaste")
        self.language = current_language()              # 界面语言换了，壳会重建这扇窗
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setWindowTitle(t("reading.paste.title"))
        self.resize(640, 640)
        self.setMinimumSize(480, 440)
        self._config, self._service = config, service
        self._ask = ask or self._ask_box
        self._choose_folder = choose_folder or (lambda start: QFileDialog.getExistingDirectory(self, t("reading.paste.folder"), start))
        self._open_folder = open_folder or (lambda path: QDesktopServices.openUrl(QUrl.fromLocalFile(path)))
        self._now = now or datetime.now
        self._done_folder = ""
        settings = self._settings()

        self.text_edit = QPlainTextEdit(self)
        self.text_edit.setPlaceholderText(t("reading.paste.placeholder"))
        self.text_edit.setAccessibleName(t("reading.paste.placeholder"))
        self.text_edit.setTabChangesFocus(True)
        self.stats_label = self._muted("")

        model = settings["paste_model"] or settings["minimax_model"]
        self.model_group = QButtonGroup(self)
        self.model_buttons: dict[str, TiltButton] = {}
        models = QHBoxLayout()
        models.addWidget(QLabel(t("reading.paste.model"), self))
        for name in minimax_tts.MODELS:
            button = TiltButton(name, self)
            button.setCheckable(True)
            button.setChecked(name == model)
            button.clicked.connect(self._update_stats)
            self.model_group.addButton(button)
            self.model_buttons[name] = button
            models.addWidget(button)
        models.addStretch(1)

        self.folder_edit = QLineEdit(settings["paste_dir"] or settings["reading_dir"], self)
        self.folder_edit.setAccessibleName(t("reading.paste.folder"))
        self.browse_btn = TiltButton(t("reading.paste.browse"), self)
        self.browse_btn.clicked.connect(self._browse)
        folder = QHBoxLayout()
        folder.addWidget(QLabel(t("reading.paste.folder"), self))
        folder.addWidget(self.folder_edit, 1)
        folder.addWidget(self.browse_btn)

        self.name_edit = QLineEdit(self)
        self.name_edit.setAccessibleName(t("reading.paste.name"))
        self.name_edit.setPlaceholderText(t("reading.paste.name_hint"))
        naming = QHBoxLayout()
        naming.addWidget(QLabel(t("reading.paste.name"), self))
        naming.addWidget(self.name_edit, 1)

        self.voice_label = self._muted(t("reading.paste.voice", voice=settings["minimax_voice"]))
        self.status_label = QLabel("", self)
        self.status_label.setWordWrap(True)
        self.status_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

        self.start_btn = TiltButton(t("reading.paste.start"), self)
        self.start_btn.clicked.connect(self.start)
        self.cancel_btn = TiltButton(t("reading.paste.cancel"), self)
        self.cancel_btn.clicked.connect(self._cancel)
        self.open_btn = TiltButton(t("reading.paste.open_folder"), self)
        self.open_btn.clicked.connect(lambda: self._open_folder(self._done_folder))
        self.open_btn.setEnabled(False)
        actions = QHBoxLayout()
        actions.addWidget(self.start_btn)
        actions.addWidget(self.cancel_btn)
        actions.addStretch(1)
        actions.addWidget(self.open_btn)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(10)
        layout.addWidget(self.text_edit, 1)
        layout.addWidget(self.stats_label)
        layout.addLayout(models)
        layout.addLayout(folder)
        layout.addLayout(naming)
        layout.addWidget(self.voice_label)
        layout.addWidget(self.status_label)
        layout.addLayout(actions)

        self._stats_timer = QTimer(self)
        self._stats_timer.setSingleShot(True)
        self._stats_timer.setInterval(STATS_DELAY_MS)
        self._stats_timer.timeout.connect(self._update_stats)
        self.text_edit.textChanged.connect(self._stats_timer.start)
        service.changed.connect(self._refresh_job)
        service.finished.connect(self._on_finished)

        self.apply_theme()
        self._update_stats()
        self._refresh_job()

    # ---------------------------------------------------------- 显示
    def _muted(self, text: str) -> QLabel:
        label = QLabel(text, self)
        label.setObjectName("muted")
        label.setWordWrap(True)
        return label

    def _settings(self) -> dict:
        return tts_settings.normalize(self._config.get(tts_settings.CONFIG_KEY))

    def apply_theme(self) -> None:
        self.setStyleSheet(_QSS.format(**window_tokens(resolve_dark(theme_preference(self._config)))))

    def model(self) -> str:
        return next((name for name, button in self.model_buttons.items() if button.isChecked()), minimax_tts.DEFAULT_MODEL)

    def _update_stats(self) -> None:
        spoken = reading.speakable(self.text_edit.toPlainText())
        if not spoken.strip():
            self.stats_label.setText(t("reading.paste.stats_empty", limit=reading.CHUNK_BILLED))
            return
        self.stats_label.setText(t("reading.paste.stats", chars=len(spoken), billed=reading.billed_chars(spoken),
                                   chunks=len(reading.chunks(spoken)), usd=_money(reading.estimate_usd(spoken, self.model()))))

    def showEvent(self, event) -> None:  # noqa: N802
        self.apply_theme()                              # 主题和音色可能在关着的时候改过
        self.voice_label.setText(t("reading.paste.voice", voice=self._settings()["minimax_voice"]))
        super().showEvent(event)

    def _refresh_job(self) -> None:
        job = self._service.snapshot()["job"]
        mine = job is not None and job["source"] == "paste"
        self.start_btn.setEnabled(job is None)
        self.cancel_btn.setEnabled(mine and not job["stopping"])
        if mine:
            if job["stopping"]:
                self.status_label.setText(t("reading.paste.stopping"))
            elif job["total"]:
                self.status_label.setText(t("reading.paste.progress", done=job["done"], total=job["total"]))
            else:
                self.status_label.setText(t("reading.paste.starting"))

    # ---------------------------------------------------------- 动作
    def _browse(self) -> None:
        chosen = self._choose_folder(self.folder_edit.text())
        if chosen:
            self.folder_edit.setText(str(Path(chosen)))
            self._remember()

    def _remember(self) -> None:
        """记下这次用的目录和模型。写不进去只记日志：念书比记性重要。"""
        try:
            value = {**self._settings(), "paste_dir": self.folder_edit.text(), "paste_model": self.model()}
            self._config.set(tts_settings.CONFIG_KEY, tts_settings.normalize(value))
            self._config.save()
        except Exception:  # noqa: BLE001
            log.exception("长文转语音：记不下上次的目录")

    def start(self) -> None:
        text, folder = self.text_edit.toPlainText(), self.folder_edit.text().strip()
        name = self.name_edit.text().strip() or default_name(text, self._now())
        request = dict(model=self.model(), folder=folder, name=name)
        if not self._service.busy:                      # 先清掉上一次的「打开文件夹」：任务可能在下面这次调用里就跑完了
            self._done_folder = ""
            self.open_btn.setEnabled(False)
        out = self._service.start_text(text, **request)
        if out["state"] == "needs_confirm":
            if not self._ask(t("reading.paste.title"), t("reading.confirm.generic", cost=_money(out["usd"]))):
                return
            out = self._service.start_text(text, confirmed=True, **request)
        state = out["state"]
        if state == "started":
            self._remember()
            self._refresh_job()
            return
        key = {"busy": "reading.paste.busy", "empty": "reading.error.empty", "no_drive": "reading.paste.no_drive",
               "missing": "reading.paste.missing"}.get(state, "reading.error.failed")
        self.status_label.setText(t(key))

    def _cancel(self) -> None:
        self._service.cancel()

    def _on_finished(self, result, _manual: bool) -> None:
        if result.source != "paste":
            self._refresh_job()                         # 别处的任务跑完了：「开始」可以点了
            return
        if result.ok:
            self._done_folder = str(Path(result.path).parent)
            self.open_btn.setEnabled(True)
            self.status_label.setText(t("reading.paste.done", path=result.path, chunks=result.chunks))
        elif result.state == "stopped":
            self.status_label.setText(t("reading.paste.stopped", chunks=result.chunks))
        else:
            self.status_label.setText(_error_text(result) + (t("reading.paste.billed", chunks=result.chunks) if result.chunks else ""))
        self.start_btn.setEnabled(True)
        self.cancel_btn.setEnabled(False)

    def _ask_box(self, title: str, question: str) -> bool:
        return QMessageBox.question(self, title, question) == QMessageBox.StandardButton.Yes


def _money(usd: float) -> str:
    return t("reading.cost.tiny") if usd < 0.01 else t("reading.cost.about", usd=f"{usd:.2f}")


def _error_text(result) -> str:
    if result.state == "failed":
        key = {1008: "balance", 1004: "bad_key", 2049: "bad_key", reading.RATE_LIMIT_CODE: "rate_limit",
               minimax_tts.NETWORK: "network"}.get(result.code)
        if key:
            return t(f"reading.error.{key}")
        return t("reading.error.code", code=result.code) if result.code else t("reading.error.failed")
    key = {"no_key": "reading.error.no_key", "no_drive": "reading.paste.no_drive",
           "missing": "reading.paste.missing", "empty": "reading.error.empty"}.get(result.state, "reading.error.failed")
    return t(key)
