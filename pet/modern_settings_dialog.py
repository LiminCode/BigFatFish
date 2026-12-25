# -*- coding: utf-8 -*-
"""肥鱼设置窗口：侧栏、搜索、行与行之间的显隐联动、保存与关窗。

各页放什么在 ``settings_pages``，控件在 ``settings_pet_controls``，表单怎么写进配置在 ``settings_form``。
"""

from __future__ import annotations

import logging

import shiboken6
from PySide6.QtCore import QEvent, QRect, QSize, Qt, Signal
from PySide6.QtGui import (
    QFontDatabase,
)
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QMenu,
    QScrollArea,
    QStackedWidget,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from . import autostart as autostart_mod
from .click_sound import warm_click_sound_effects
from .config import (
    DEFAULT_CONTEXT_MENU_APPEARANCE,
)
from .context_menus.icons import (
    vector_widget_icon,
)
from .context_menus.registry import MENU_ACTIONS
from .menu_layout import (
    resolve_menu_layout,
)
from .settings_widgets import (
    _system_font_families,
    SETTINGS_DOMAIN_NAV,
    domain_label,
    TiltButton,
    TiltItemDelegate,
    ToggleSwitch,
    configure_settings_action_popup,
    ModernSelect,
    CollapsibleGroup,
    SettingRow,
    SettingsCard,
    SettingsSection,
    SettingsTabContainer,
    _SettingsPageShell,
)
from .settings_theme_qss import _settings_stylesheet
from . import settings_form
from . import settings_little_fish
from . import settings_pages
from . import settings_pet_controls
from . import settings_save
from .i18n import t
from .window_theme import resolve_dark


class ModernSettingsDialog(QDialog):
    """Settings window matching Modern's sidebar and rounded-card hierarchy."""

    saved = Signal()    # 「保存」写盘成功（窗口还开着）：进程内宿主据此立刻应用

    def __init__(self, config, parent=None, *, include_ai: bool = True,
                 standalone: bool = False, initial_page: str | None = None):
        super().__init__(parent)
        self.config = config
        if settings_little_fish.is_little_fish(config):
            settings_little_fish.follow_main_look(config)
        self.include_ai = bool(include_ai)
        self._initial_focus_assigned = False
        # standalone=True：本对话框跑在独立设置进程（python -m pet --settings）里，
        # 没有肥鱼窗口/AppShell 可依附。只影响下面几处显式分支，默认 False 时
        # 全部行为与改动前逐位一致。
        self.standalone = bool(standalone)
        self.initial_page = str(initial_page or "").strip()
        self.setProperty("modernStyle", True)
        self.setProperty("menuStyle", "modern")
        self.setWindowTitle(t("settings.dlg.fish_settings"))
        self.resize(800, 560)
        self.setMinimumSize(720, 500)
        self._positioned_away = False
        self._saved_via_button = False
        self.setModal(False)
        self.setWindowModality(Qt.WindowModality.NonModal)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        font = QFontDatabase.systemFont(QFontDatabase.SystemFont.GeneralFont)
        font.setPixelSize(13)
        self.setFont(font)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)

        sidebar_pane = QFrame(self)
        sidebar_pane.setObjectName("sidebarPane")
        sidebar_pane.setFixedWidth(200)
        sidebar_layout = QVBoxLayout(sidebar_pane)
        sidebar_layout.setContentsMargins(12, 16, 12, 12)
        sidebar_layout.setSpacing(9)
        self.save_exit_button = TiltButton(t("settings.dlg.save_exit"), sidebar_pane)
        self.save_exit_button.setObjectName("saveAndExit")
        self.save_exit_button.setIcon(vector_widget_icon(self.save_exit_button, "back", 16))
        self.save_exit_button.clicked.connect(self._save)
        self.save_exit_button.setAutoDefault(False)
        self.save_exit_button.setDefault(False)
        sidebar_layout.addWidget(self.save_exit_button)
        # 「保存」：写盘不关窗，改动立刻生效（Ctrl+S 同义）；实现见 settings_save
        settings_save.install_save_button(self, sidebar_pane, sidebar_layout)
        self.search_edit = QLineEdit(sidebar_pane)
        self.search_edit.setObjectName("settingsSearch")
        self.search_edit.setPlaceholderText(t("settings.dlg.search_settings"))
        self.search_edit.addAction(
            vector_widget_icon(self, "search", 16),
            QLineEdit.ActionPosition.LeadingPosition,
        )
        self.search_edit.installEventFilter(self)
        sidebar_layout.addWidget(self.search_edit)
        self.search_status = QLabel("", sidebar_pane)
        self.search_status.setObjectName("searchStatus")
        self.search_status.setWordWrap(True)
        self.search_status.hide()
        sidebar_layout.addWidget(self.search_status)
        self.sidebar = QListWidget(sidebar_pane)
        self.sidebar.setObjectName("settingsSidebar")
        self.sidebar.setIconSize(QSize(18, 18))
        self.sidebar.setSpacing(2)
        TiltItemDelegate.install(self.sidebar)      # Metro：被悬停的侧栏项像磁贴一样朝光标倾斜
        sidebar_layout.addWidget(self.sidebar, 1)
        # 侧栏左下角的版本号 2026-10-14 去掉：从源码运行、不再发版，没有「版本」可言

        self.pages = QStackedWidget(self)
        body.addWidget(sidebar_pane)
        body.addWidget(self.pages, 1)
        root.addLayout(body, 1)

        self._build_pet_controls()

        domains = settings_pages.build_domains(self)
        for name, icon in SETTINGS_DOMAIN_NAV:
            if name in domains:
                self._add_page(domain_label(name), icon, self._page_shell(domain_label(name), domains[name]))
        self.sidebar.currentRowChanged.connect(self.pages.setCurrentIndex)
        self.sidebar.setCurrentRow(0)
        if self.initial_page:
            self.select_page(self.initial_page)
        self._search_rows = self.pages.findChildren(SettingRow)
        self._search_matches: list[SettingRow] = []
        self._search_index = -1
        self.search_edit.textChanged.connect(self._search_settings)

        self.self_talk_check.toggled.connect(self._update_self_talk_controls)
        self.menu_translucent_check.toggled.connect(self._update_translucency_controls)
        self.egg_enabled_check.toggled.connect(self._update_egg_controls)
        self.egg_enabled_check.toggled.connect(self._sync_menu_action_states)
        self.collision_enabled_check.toggled.connect(self._update_collision_controls)
        self.collision_sound_check.toggled.connect(self._update_collision_sound_controls)
        self.spawn_inherit_size_check.toggled.connect(self._update_spawn_size_controls)
        self.golden_spin_click_check.toggled.connect(self._update_golden_spin_controls)
        self.click_self_talk_check.toggled.connect(self._update_click_self_talk_controls)
        self._update_self_talk_controls(self.self_talk_check.isChecked())
        self._update_click_self_talk_controls(self.click_self_talk_check.isChecked())
        self._update_translucency_controls(self.menu_translucent_check.isChecked())
        self._update_egg_controls(self.egg_enabled_check.isChecked())
        self._sync_menu_action_states()
        self._update_collision_controls(self.collision_enabled_check.isChecked())
        self._update_spawn_size_controls(self.spawn_inherit_size_check.isChecked())
        # 初始同步须在全部 SettingRow 构建完成后执行，否则 findChild 找不到行
        self._update_click_sound_controls(self.click_sound_check.isChecked())
        self._update_golden_spin_controls(self.golden_spin_click_check.isChecked())

        self.menu_theme_select.currentIndexChanged.connect(self._apply_selected_theme)
        self._apply_selected_theme()
        # 行全部就位后收敛台词编辑可见性：初始层若为某 Agent 专属则隐藏公共事件行
        settings_pet_controls._apply_dialogue_scope_rows(self)
        #: 表单最近一次和配置一致时的样子：保存时只写和它不同的项
        self._form_saved = settings_form.collect(self)

    def _sync_menu_action_states(self, *_args) -> None:
        enabled = set(self.menu_available_actions)
        if not self.egg_enabled_check.isChecked():
            enabled.discard("ojingjing")
        self.menu_layout_editor.set_enabled_actions(enabled)

    def _build_pet_controls(self) -> None:
        """Compatibility delegation (settings_pet_controls.build_pet_controls)."""
        settings_pet_controls.build_pet_controls(self)

    def _update_self_talk_controls(self, enabled: bool) -> None:
        """周期气泡（``self_talk``）的细项显隐。

        点击侧（``click_self_talk*`` / ``click_talk_bindings``）**不在这里**：它们是
        独立开关的后续项，见 :meth:`_update_click_self_talk_controls`。绑在一起会让
        「只想点击听声」的用户在设置页里连开关都看不到。
        """
        keys = (
            "self_talk_duration",
            "self_talk_min",
            "self_talk_max",
            "self_talk_texts",
            "self_talk_images",
            "self_talk_image_scale",
            "self_talk_image_max_edge",
            "self_talk_image_chance",
        )
        self._set_setting_rows_visible(keys, enabled, dependency="self_talk")

    def _update_click_self_talk_controls(self, enabled: bool) -> None:
        """点击自言自语（``click_self_talk``）的后续项显隐。

        预缓存也跟这里：只有点击链路才会把台词**读出来**（周期气泡只显示不朗读），
        所以点击开关关着时预缓存没有意义。
        """
        keys = (
            "click_self_talk_speak",
            "click_self_talk_precache",
            "click_talk_bindings",
        )
        self._set_setting_rows_visible(keys, enabled, dependency="click_self_talk")

    def _update_egg_controls(self, enabled: bool) -> None:
        self._set_setting_rows_visible(
            ("egg_title", "egg_hint", "egg_avatar", "egg_image_dir"),
            enabled,
            dependency="egg_enabled",
        )

    def _update_collision_controls(self, enabled: bool) -> None:
        self._set_setting_rows_visible(
            (
                "collision_sound_enabled",
                "collision_restitution",
                "collision_friction",
                "collision_mass_scale",
                "collision_impulse_cap",
                "collision_sound_volume",
            ),
            enabled,
            dependency="collision_enabled",
        )
        self._update_collision_sound_controls(self.collision_sound_check.isChecked())

    def _update_collision_sound_controls(self, enabled: bool) -> None:
        self._set_setting_rows_visible(
            ("collision_sound_volume",),
            enabled,
            dependency="collision_sound_enabled",
        )

    def _set_setting_rows_visible(
        self,
        keys: tuple[str, ...],
        visible: bool,
        *,
        dependency: str,
    ) -> None:
        """一组跟着开关走的行一起显隐，顺手修卡片分隔线。``dependency`` 是那个开关的行 id：搜索命中藏着的行时翻到它。"""
        cards: set[SettingsCard] = set()
        sections: set[SettingsSection] = set()
        for key in keys:
            row = self.findChild(SettingRow, f"settingRow_{key}")
            if row is None:
                continue
            row.visibility_dependencies[dependency] = bool(visible)
            row.setVisible(all(row.visibility_dependencies.values()))
            card = row.parentWidget()
            if isinstance(card, SettingsCard):
                cards.add(card)
                section = card.parentWidget()
                if isinstance(section, SettingsSection):
                    sections.add(section)
        for section in sections:
            section.refresh_dependency_visibility()
        for card in cards:
            card.refresh_separators()

    def _populate_menu_fonts(self) -> None:
        if shiboken6.isValid(self) is False or self._menu_fonts_populated:
            return
        self._menu_fonts_populated = True
        appearance = self.config.get("context_menu_appearance", DEFAULT_CONTEXT_MENU_APPEARANCE)
        for family in _system_font_families():
            if self.menu_font_select.findData(family) < 0:
                self.menu_font_select.addItem(family, family)
        current_font = str(appearance.get("ui_font") or "system")
        if self.menu_font_select.findData(current_font) < 0:
            self.menu_font_select.addItem(current_font, current_font)
        self.menu_font_select.setCurrentData(current_font)

    def _open_click_talk_bindings(self) -> None:
        from .click_talk_dialog import ClickTalkBindingsDialog

        dialog = ClickTalkBindingsDialog(self.config, parent=self)
        dialog.exec()

    def _preview_click_sound(self) -> None:
        """试听当前选择的点击音效配置（不保存配置）。"""
        from .click_sound import choose_sound, play_sound, resolve_click_sound_candidates

        pack = self.click_sound_picker.value()
        candidates = resolve_click_sound_candidates(pack, self.config.dir)
        sound_file = choose_sound(candidates)
        if sound_file:
            vol = float(self.click_sound_volume_spin.value()) / 100.0
            play_sound(sound_file, volume=vol)

    def _import_dialogue_template_json(self) -> None:
        """Import a complete persona template from the inline JSON editor."""
        settings_pet_controls._import_dialogue_template_json(self)

    def _dialogue_flush_scope(self, scope: str | None = None) -> None:
        """把当前编辑区的文本快照写回 scope buffer（切换/保存前调用）。"""
        settings_pet_controls._dialogue_flush_scope(self, scope)

    def _adopt_builtin_phrases(self, confirm=None) -> bool:
        return settings_pet_controls._adopt_builtin_phrases(self, confirm)

    def _on_dialogue_scope_changed(self, index: int) -> None:
        """切换 global/某 Agent 专属文案编辑层：flush 当前层后载入目标层内容。"""
        settings_pet_controls._on_dialogue_scope_changed(self, index)

    def _dialogue_scope_values(self, scope: str) -> dict[str, list[str]]:
        """scope buffer 某层的非空事件 → list[str]（供保存/导出）。"""
        return settings_pet_controls._dialogue_scope_values(self, scope)

    def _current_dialogue_template(self) -> dict:
        return settings_pet_controls._current_dialogue_template(self)

    def _export_dialogue_template(self) -> None:
        """Export the complete current template to the clipboard (no file dialog)."""
        settings_pet_controls._export_dialogue_template(self)

    def _update_click_sound_controls(self, enabled: bool) -> None:
        self._set_setting_rows_visible(
            ("click_sound_pack", "click_sound_volume", "click_sound_preview"), enabled, dependency="click_sound")

    def _update_golden_spin_controls(self, enabled: bool) -> None:
        """“点击触发黄金回旋”总开关控制“跳过动画”子开关可见性。"""
        self._set_setting_rows_visible(("golden_spin_direct",), enabled, dependency="golden_spin_click")

    def _update_translucency_controls(self, enabled: bool) -> None:
        self._set_setting_rows_visible(("menu_opacity",), enabled, dependency="menu_translucent")

    def _update_spawn_size_controls(self, inherit_size: bool) -> None:
        """“生小肥鱼继承大小”关闭时才显示独立小肥鱼大小选择。"""
        self._set_setting_rows_visible(
            ("spawn_scale",),
            not bool(inherit_size),
            dependency="spawn_inherit_size",
        )
        self._set_setting_rows_visible(("spawn_smaller_than_main",), bool(inherit_size), dependency="spawn_inherit_size")

    def _on_clear_spawned_pets(self) -> None:
        """「收起子肥鱼」：设置窗口是独立进程，碰不到肥鱼，写一条指令由 ``OverlayShell`` 取走（只有主肥鱼的窗口有这一行）。

        不弹确认：它们的设置和数据都留着，可以再叫回来。
        """
        from .overlay_settings_command import CMD_EXIT_SPAWNED_PETS, write_command

        if write_command(self.config.dir, CMD_EXIT_SPAWNED_PETS):
            logging.info("收起子肥鱼：已写下指令，等主进程取走")
        else:
            logging.warning("收起子肥鱼：写指令文件失败，本次未执行")

    def _apply_click_sound_enabled_now(self, checked: bool) -> None:
        """点击音效开关即时生效，不等对话框关闭。"""
        self.config.set("click_sound_enabled", bool(checked))
        self.config.save()
        if bool(checked):
            # 开启后立即预热，保证不关闭对话框直接试听/点击也有声音。
            warm_click_sound_effects(
                self.config.get("click_sound_pack"),
                data_dir=self.config.dir,
            )

    def move_away_from_pet(self) -> None:
        """把窗口定位到不与肥鱼相交的位置。

        在 show() 之前调用（_present_dialog 的 before_present），窗口首帧
        即落在最终位置，避免 Windows 上"先显示默认位置再跳走"的两段式。
        """
        if self._positioned_away:
            return
        self._positioned_away = True
        parent = self.parentWidget()
        if parent is not None and parent.isVisible():
            self._move_away_from(parent.geometry())
            return
        if self.standalone:
            # 独立进程没有肥鱼窗口：改读配置目录 runtime 状态文件取肥鱼位置；
            # 读不到返回 None，保持默认位置（不许崩、也不许静默乱跳）。
            from .settings_standalone import standalone_pet_geometry

            pet_geo = standalone_pet_geometry(self.config)
            if pet_geo is not None:
                self._move_away_from(pet_geo)

    def showEvent(self, event) -> None:  # noqa: N802 (Qt 命名)
        super().showEvent(event)
        # 兜底：未经 _present_dialog 直接 show 的路径仍要避让肥鱼
        self.move_away_from_pet()
        if not self._initial_focus_assigned:
            self._initial_focus_assigned = True
            self.sidebar.setFocus(Qt.FocusReason.OtherFocusReason)

    def _move_away_from(self, pet_geo: QRect) -> None:
        """首次显示时把窗口移到不与肥鱼相交的位置（右侧优先，再左侧/下方/上方）"""
        size = self.size()
        screen = self.screen() or QApplication.primaryScreen()
        avail = screen.availableGeometry() if screen is not None else QRect()
        for rect in (
            QRect(pet_geo.right() + 12, pet_geo.top(), size.width(), size.height()),
            QRect(pet_geo.left() - 12 - size.width(), pet_geo.top(), size.width(), size.height()),
            QRect(pet_geo.left(), pet_geo.bottom() + 12, size.width(), size.height()),
            QRect(pet_geo.left(), pet_geo.top() - 12 - size.height(), size.width(), size.height()),
        ):
            if avail.contains(rect):
                self.move(rect.topLeft())
                return

    def _page_shell(self, title: str, content: QWidget) -> QWidget:
        content_max_width = int(content.property("contentMaxWidth") or 960)
        page = _SettingsPageShell(content_max_width, self.pages)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(30, 24, 28, 20)
        layout.setSpacing(12)
        heading_host = QWidget(page)
        heading_host.setObjectName("pageHeader")
        heading_host.setMaximumWidth(content_max_width)
        heading_host.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        heading_layout = QVBoxLayout(heading_host)
        heading_layout.setContentsMargins(0, 0, 0, 0)
        heading_layout.setSpacing(0)
        heading = QLabel(title, heading_host)
        heading.setObjectName("pageTitle")
        heading_layout.addWidget(heading)
        if settings_little_fish.is_little_fish(self.config):
            note = QLabel(t("settings.little_fish.others_in_main"), heading_host)
            note.setObjectName("settingHint")
            note.setWordWrap(True)
            heading_layout.addWidget(note)
        page.heading_host = heading_host
        layout.addWidget(heading_host, 0, Qt.AlignmentFlag.AlignHCenter)
        scroll = QScrollArea(page)
        scroll.setObjectName("settingsScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)
        content.setMaximumWidth(content_max_width)
        scroll.setWidget(content)
        layout.addWidget(scroll, 1)
        return page

    def select_page(self, label: str) -> bool:
        """按侧栏标题选中页面，供右键菜单/更新通知做深链接。"""
        target = str(label or "").strip()
        for index in range(self.sidebar.count()):
            if self.sidebar.item(index).text() in (target, domain_label(target)):
                self.sidebar.setCurrentRow(index)
                return True
        return False

    def _add_page(self, label: str, icon_name: str, page: QWidget) -> None:
        item = QListWidgetItem(vector_widget_icon(self, icon_name, 16), label)
        item.setSizeHint(QSize(0, 38))
        self.sidebar.addItem(item)
        self.pages.addWidget(page)

    def _clear_search_matches(self) -> None:
        for row in self._search_rows:
            if row.property("searchMatch"):
                row.setProperty("searchMatch", False)
                row.style().unpolish(row)
                row.style().polish(row)

    def _reachable_row(self, row: SettingRow) -> SettingRow | None:
        """搜索该落到的行：命中的行正被某个开关藏着就落到那个开关上；别的原因藏着的（如当前台词层用不到）不算命中。"""
        while row is not None and row.isHidden():
            switch = next((key for key, on in row.visibility_dependencies.items() if not on), None)
            row = self.findChild(SettingRow, f"settingRow_{switch}") if switch else None
        return row

    def _search_settings(self, query: str, *, advance: bool = False) -> None:
        query = query.strip().lower()
        self._clear_search_matches()
        if not query:
            self._search_matches = []
            self._search_index = -1
            self.search_status.hide()
            return
        found = [row for row in self._search_rows if query in
                 f"{row.label.text()} {row.hint_label.text()} {row.objectName()} {row.property('searchAliases') or ''}".lower()]
        matches = list(dict.fromkeys(row for row in map(self._reachable_row, found) if row is not None))
        if not matches:
            self._search_matches = []
            self._search_index = -1
            self.search_status.setText(t("settings.dlg.no_matching_settings"))
            self.search_status.show()
            return
        if matches != self._search_matches:
            self._search_matches = matches
            self._search_index = 0
        elif advance:
            self._search_index = (self._search_index + 1) % len(matches)
        row = matches[self._search_index]
        row.setProperty("searchMatch", True)
        row.style().unpolish(row)
        row.style().polish(row)
        page_index = 0
        for index in range(self.pages.count()):
            if self.pages.widget(index).isAncestorOf(row):
                page_index = index
                break
        self.sidebar.setCurrentRow(page_index)
        page = self.pages.widget(page_index)
        ancestor = row.parentWidget()
        while ancestor is not None and ancestor is not page:
            # 命中收着的组 / 折叠框里的行：先展开，否则搜到了却看不见
            if isinstance(ancestor, SettingsSection) and ancestor.toggle is not None:
                ancestor.toggle.setChecked(True)
            if isinstance(ancestor, CollapsibleGroup):
                ancestor.set_expanded(True)
            if isinstance(ancestor, SettingsTabContainer):
                ancestor.activate_for_descendant(row)
                break
            ancestor = ancestor.parentWidget()
        scroll = page.findChild(QScrollArea, "settingsScroll")
        if scroll is not None:
            scroll.ensureWidgetVisible(row, 0, 24)
        self.search_status.setText(f"{self._search_index + 1}/{len(matches)} · {row.label.text()}")
        self.search_status.show()

    def eventFilter(self, watched, event) -> bool:  # noqa: N802
        if watched is self.search_edit and event.type() == QEvent.Type.KeyPress and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self._search_settings(self.search_edit.text(), advance=True)
            return True
        return super().eventFilter(watched, event)

    def _apply_selected_theme(self, *_args) -> None:
        theme = str(self.menu_theme_select.currentData() or "system")
        self.setProperty("settingsDark", resolve_dark(theme))
        self.setStyleSheet(_settings_stylesheet(theme))
        for control in self.findChildren(ModernSelect):
            if control._popup is not None:
                control._popup.setStyleSheet(control.popupStyleSheet())
            control.update()
        for popup in self.findChildren(QMenu):
            if popup.property("settingsPopup"):
                configure_settings_action_popup(popup)
        for control in self.findChildren(ToggleSwitch):
            control.update()

    def _apply_autostart(self) -> None:
        """应用「开机自启」开关：仅在实际改动时写入系统登录项。

        保存按钮与直接关闭（X / Esc）共用，保证三条路径行为一致。
        """
        if self.autostart_check.isChecked() != self._autostart_initial:
            # set_enabled 返回 bool（enable()/disable()）；仅在明确失败时提示。
            ok = autostart_mod.set_enabled(self.autostart_check.isChecked())
            if ok is not False:
                # 已写入：之后再改回去要认这次的值（「保存」后窗口还开着）
                self._autostart_initial = self.autostart_check.isChecked()
            if ok is False:
                QMessageBox.warning(
                    self,
                    t("settings.dlg.couldn_t_set_start_at"),
                    t("settings.dlg.writing_start_at_sign_entry"),
                )

    def _save_only(self) -> None:
        """「保存」：写入配置但不关窗口（见 settings_save.save_without_exit）。"""
        settings_save.save_without_exit(self)

    def _save(self) -> None:
        """「保存并退出」：写入配置并关闭对话框。"""
        if not self._write_config():
            return
        self._saved_via_button = True
        self._apply_autostart()
        self.accept()

    def _write_config(self) -> bool:
        """把这扇窗里改过的值写入 config 并落盘（按钮与直接关闭共用）。

        保存前从磁盘重读，再只写表单里动过的项（``settings_form``）：设置开着期间右键菜单、
        配置全景改的设置，不会被这里还停在旧值上的控件盖回去。
        返回是否成功落盘；失败时提示用户。
        """
        menu_layout_value = self.menu_layout_editor.value()
        menu_validation = resolve_menu_layout(
            menu_layout_value,
            registered_actions=MENU_ACTIONS.ids,
            available_actions=MENU_ACTIONS.ids,
        )
        if menu_validation.source == "fallback":
            QMessageBox.warning(
                self,
                t("settings.dlg.invalid_menu_layout"),
                t("settings.dlg.menu_layout_not_saved") + "、".join(menu_validation.diagnostics),
            )
            return False
        self.config.reload()
        form = settings_form.collect(self)
        click_sound = (self.config.get("click_sound_enabled"), self.config.get("click_sound_pack"))
        settings_form.write_changes(self, form)
        # 开关或音效包变了才预热（开关从关到开已由勾选回调即时预热）：打开设置再关闭不该创建音频对象
        now = (self.config.get("click_sound_enabled"), self.config.get("click_sound_pack"))
        if now[0] and now != click_sound:
            warm_click_sound_effects(now[1], data_dir=self.config.dir)
        ok = self.config.save()
        if not ok:
            QMessageBox.warning(
                self,
                t("settings.dlg.save_failed"),
                t("settings.dlg.settings_couldn_t_written_disk") + str(self.config.path),
            )
        else:
            self._form_saved = form
        return ok

    def _save_before_closing(self) -> bool:
        """不点按钮直接关窗（X / Esc）也存一次。没存上返回 False：窗口留着，改过的还在。"""
        if self._saved_via_button:
            return True
        try:
            if not self._write_config():
                return False
            self._apply_autostart()
        except Exception:
            logging.exception("关闭设置时保存配置失败")
        self._saved_via_button = True        # X 会再走到 reject：别写第二遍
        return True

    def reject(self) -> None:  # noqa: N802 - Qt API
        if self._save_before_closing():
            super().reject()

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt API
        if not self._save_before_closing():
            event.ignore()
            return
        super().closeEvent(event)
