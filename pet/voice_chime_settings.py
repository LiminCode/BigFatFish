# -*- coding: utf-8 -*-
"""语音报时设置页（现代设置对话框侧栏页）。

配置键（config.py 顶层平铺键）：
    voice_chime_enabled / voice_chime_schedule / voice_chime_custom_times /
    voice_chime_show_bubble / voice_chime_show_quote /
    voice_chime_custom_quotes_zh / voice_chime_custom_quotes_en /
    voice_chime_builtin_quotes_zh / voice_chime_builtin_quotes_en

音色 / 语速 / 音调 / 音量 2026-12-19 搬到了配置全景的「语音」（配置键 ``tts``），原处留一行跳过去的按钮。

台词/歌词每天整套换新、当天内每次报时按序取不同条目。内置库（中 / 英各一份）在页上
看得见、改得了：编辑框预填代码里的内置库，保存时和内置原文一样就存空串（留空 = 代码
里的原样，以后版本加新句子还能跟上），改过就整份存进 ``voice_chime_builtin_quotes_*``；
「恢复内置」一键还原。自定义台词**追加**在内置库后面一起轮换（用户 2026-10-21），留空
就只用内置库。气泡报时文字以阿拉伯数字展示（如“现在下午 15:45”），语音口播仍为中文数字。

自含 QWidget 页，
提供 apply_to_config，
由 modern_settings_dialog.py 注册为侧边栏「语音」总域下的「语音报时」分组并参与
_write_config 保存。
"""

from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from .modern_settings_dialog import (
    SettingRow,
    SettingsSection,
    ToggleSwitch,
)
from .settings_moved import moved_row
from .settings_widgets import ModernSelect
from .voice_chime import (
    DEFAULT_SHOW_BUBBLE,
    DEFAULT_SHOW_QUOTE,
    SCHEDULE_KEYS,
    SCHEDULE_LABELS,
    builtin_quotes_text,
    clean_schedule,
)
from .i18n import maybe_t, t


class VoiceChimeSettingsPage(QWidget):
    """自含语音报时设置页。"""

    # 用户点击「试听」时发出（payload: 当前试听文案，空串表示按当前时间组装）
    preview_requested = Signal(str)

    def __init__(self, config, parent: QWidget | None = None):
        super().__init__(parent)
        self.config = config

        # ---- 基础设置 ----
        self.enabled_check = ToggleSwitch(self)
        self.enabled_check.setChecked(bool(self.config.get("voice_chime_enabled", False)))

        # ---- 调度 ----
        self.schedule_select = ModernSelect(self, width=170)
        for key in SCHEDULE_KEYS:
            self.schedule_select.addItem(maybe_t(f"settings.voice.schedule_{key}") if key in SCHEDULE_LABELS else key, key)
        self.schedule_select.setCurrentData(clean_schedule(self.config.get("voice_chime_schedule", "hourly")))

        self.custom_edit = QLineEdit(self)
        self.custom_edit.setText(str(self.config.get("voice_chime_custom_times", "") or ""))
        self.custom_edit.setPlaceholderText(t("settings.voice.e_g_08_30_12"))
        self.schedule_select.currentIndexChanged.connect(self._refresh_custom_enabled)

        self.bubble_check = ToggleSwitch(self)
        self.bubble_check.setChecked(bool(self.config.get("voice_chime_show_bubble", DEFAULT_SHOW_BUBBLE)))

        self.quote_check = ToggleSwitch(self)
        self.quote_check.setChecked(bool(self.config.get("voice_chime_show_quote", DEFAULT_SHOW_QUOTE)))

        # ---- 内置台词/歌词（中 / 英各一份，看得见、改得了；「恢复内置」还原）----
        self.builtin_zh_edit, self.restore_zh_btn, self.builtin_zh_box = self._builtin_editor("zh")
        self.builtin_en_edit, self.restore_en_btn, self.builtin_en_box = self._builtin_editor("en")

        # ---- 自定义台词/歌词（一行一条；追加在内置库后面）----
        self.custom_zh_edit = QPlainTextEdit(self)
        self.custom_zh_edit.setMinimumSize(280, 84)
        self.custom_zh_edit.setMaximumHeight(180)
        self.custom_zh_edit.setPlaceholderText(
            t("settings.voice.one_per_line_example_another")
        )
        self.custom_zh_edit.setPlainText(str(self.config.get("voice_chime_custom_quotes_zh", "") or ""))

        self.custom_en_edit = QPlainTextEdit(self)
        self.custom_en_edit.setMinimumSize(280, 84)
        self.custom_en_edit.setMaximumHeight(180)
        self.custom_en_edit.setPlaceholderText(
            "One quote per line, e.g.\nTake a short break and stretch.\nYou've got this!"
        )
        self.custom_en_edit.setPlainText(str(self.config.get("voice_chime_custom_quotes_en", "") or ""))

        self.preview_btn = QPushButton(t("settings.voice.preview_now"), self)
        self.preview_btn.setToolTip(t("settings.voice.speak_one_time_announcement_line"))
        self.preview_btn.clicked.connect(self._on_preview_clicked)

        # ---- Layout ----
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(18)

        root.addWidget(
            SettingsSection(
                t("settings.voice.basics"),
                [
                    SettingRow("voice_chime_enabled", t("settings.voice.enable_spoken_time"), t("settings.voice.when_time_announced_aloud_schedule"), self.enabled_check),
                    SettingRow("voice_chime_schedule", t("settings.voice.announcement_frequency"), t("settings.voice.hour_every_30_min_every"), self.schedule_select),
                    SettingRow("voice_chime_custom_times", t("settings.voice.custom_times"), t("settings.voice.only_used_custom_times_mode"), self.custom_edit),
                ],
                self,
            )
        )

        root.addWidget(
            SettingsSection(
                t("settings.voice.voice"),
                [
                    moved_row(self, "tts"),
                    SettingRow("voice_chime_show_bubble", t("settings.voice.announcement_bubble"), t("settings.voice.show_announcement_text_line_lyric"), self.bubble_check),
                    SettingRow("voice_chime_show_quote", t("settings.voice.lines_lyrics"), t("settings.voice.add_line_lyric_each_announcement"), self.quote_check),
                    SettingRow("voice_chime_preview", t("settings.voice.preview_now"), t("settings.voice.speak_one_time_announcement_line_2"), self.preview_btn),
                ],
                self,
            )
        )

        root.addWidget(
            SettingsSection(
                t("settings.voice.lines_lyrics"),
                [
                    SettingRow(
                        "voice_chime_builtin_quotes_zh",
                        t("settings.voice.builtin_lines_lyrics_chinese"),
                        t("settings.voice.builtin_lines_hint_zh"),
                        self.builtin_zh_box,
                        stacked=True,
                    ),
                    SettingRow(
                        "voice_chime_custom_quotes_zh",
                        t("settings.voice.custom_lines_lyrics_chinese"),
                        t("settings.voice.one_per_line_if_filled"),
                        self.custom_zh_edit,
                        stacked=True,
                    ),
                    SettingRow(
                        "voice_chime_builtin_quotes_en",
                        t("settings.voice.builtin_lines_lyrics_english"),
                        t("settings.voice.builtin_lines_hint_en"),
                        self.builtin_en_box,
                        stacked=True,
                    ),
                    SettingRow(
                        "voice_chime_custom_quotes_en",
                        t("settings.voice.custom_lines_lyrics_english"),
                        t("settings.voice.one_per_line_same_rules"),
                        self.custom_en_edit,
                        stacked=True,
                    ),
                ],
                self,
            )
        )

        self._refresh_custom_enabled()

    # ------------------------------------------------------------ 内置库编辑框
    def _builtin_editor(self, language: str) -> tuple[QPlainTextEdit, QPushButton, QWidget]:
        """一个预填内置库的多行框 + 「恢复内置」按钮（没改过时置灰）。配置里存了改过的就显示改过的。"""
        default = builtin_quotes_text(language)
        stored = str(self.config.get(f"voice_chime_builtin_quotes_{language}", "") or "").strip()
        edit = QPlainTextEdit(self)
        edit.setMinimumSize(280, 120)
        edit.setMaximumHeight(220)
        edit.setPlainText(stored or default)
        edit.setAccessibleName(t("settings.voice.builtin_lines_lyrics_chinese" if language == "zh"
                                 else "settings.voice.builtin_lines_lyrics_english"))
        restore = QPushButton(t("settings.voice.restore_builtin"), self)
        restore.setToolTip(t("settings.voice.restore_builtin_hint"))
        restore.setAccessibleDescription(t("settings.voice.restore_builtin_hint"))
        restore.clicked.connect(lambda: edit.setPlainText(default))
        edit.textChanged.connect(lambda: restore.setEnabled(edit.toPlainText().strip() != default))
        restore.setEnabled(edit.toPlainText().strip() != default)
        box = QWidget(self)
        layout = QVBoxLayout(box)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        layout.addWidget(edit)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        buttons.addWidget(restore)
        layout.addLayout(buttons)
        return edit, restore, box

    @staticmethod
    def _builtin_value(edit: QPlainTextEdit, language: str) -> str:
        """保存值：和代码里的内置库一字不差就存空串（= 原样，跟着以后的版本更新），改过才整份存。"""
        text = edit.toPlainText().strip()
        return "" if text == builtin_quotes_text(language) else text

    # ------------------------------------------------------------ 交互
    def _on_preview_clicked(self) -> None:
        # 先落盘当前控件值，再发试听信号（服务端按最新配置合成播放）
        self.apply_to_config()
        self.preview_requested.emit("")

    def _refresh_custom_enabled(self) -> None:
        is_custom = self.schedule_select.currentData() == "custom"
        self.custom_edit.setEnabled(is_custom)

    # ------------------------------------------------------------ 配置读写
    def apply_to_config(self) -> None:
        """把控件值合并写回 config（仅写语音报时 9 键）。"""
        if self.config is None:
            return
        self.config.set("voice_chime_enabled", self.enabled_check.isChecked())
        self.config.set("voice_chime_schedule", self.schedule_select.currentData() or "hourly")
        self.config.set("voice_chime_custom_times", self.custom_edit.text().strip())
        self.config.set("voice_chime_show_bubble", self.bubble_check.isChecked())
        self.config.set("voice_chime_show_quote", self.quote_check.isChecked())
        self.config.set("voice_chime_custom_quotes_zh", self.custom_zh_edit.toPlainText().strip())
        self.config.set("voice_chime_custom_quotes_en", self.custom_en_edit.toPlainText().strip())
        self.config.set("voice_chime_builtin_quotes_zh", self._builtin_value(self.builtin_zh_edit, "zh"))
        self.config.set("voice_chime_builtin_quotes_en", self._builtin_value(self.builtin_en_edit, "en"))
