# -*- coding: utf-8 -*-
"""Modern settings AI 设置页 _AiSettingsPage。

从 modern_settings_dialog.py 纯机械搬移。现位于 pet/chat/ 下，原 `from .chat.xxx`
相对导入改为 `from .xxx`（级别变化）。
"""
from __future__ import annotations

import threading

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ..settings_widgets import (
    ModernSelect,
    ProviderList,
    _line_edit,
    BrowserSpinBox,
    BrowserDoubleSpinBox,
    ToggleSwitch,
    ResourcePathPicker,
    SettingsSection,
    SettingRow,
    SettingsCard,
)
from ..settings_help import help_row
from .themes import theme_names
from .utils import _safe_emit
from ..i18n import t


class _AiSettingsPage(QWidget):
    test_done = Signal(bool, str)
    kb_sync_done = Signal(bool, str)

    def __init__(self, config, parent=None):
        super().__init__(parent)
        self.setObjectName("aiSettingsContent")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        # No-chat bundles exclude pet.chat and never construct this optional page.
        from .models import ProviderConfig, SecretStore
        from .anthropic_provider import test_connection
        from .connectors import GITHUB_TOKEN_REF
        from . import knowledge_base

        self.config = config
        self._provider_config_type = ProviderConfig
        self._secret_store_type = SecretStore
        self._test_connection = test_connection
        self._github_token_ref = GITHUB_TOKEN_REF
        self._kb = knowledge_base
        self._kb_sync = knowledge_base.sync
        self._kb_sync_thread = None
        self.settings = config.chat_settings()
        provider = self.settings.active_config
        self._test_thread = None
        self._tested_unsaved = False   # 正在测的是不是还没保存的表单（通过时提醒「保存后才生效」）
        self._provider_drafts: dict[str, dict] = {}
        self._deleted_provider_ids: set[str] = set()
        self._loading_provider = False
        self.test_done.connect(self._on_test_done)
        self.kb_sync_done.connect(self._on_kb_sync_done)

        # 模型服务一行一个（2026-11-14：「每添加一个模型 API，都放在一个列表中」）
        self.provider_combo = ProviderList(self, width=300)
        self.add_provider_btn = QPushButton(t("settings.ai.add"), self)
        self.delete_provider_btn = QPushButton(t("settings.ai.delete"), self)
        #: 聊天在用的那一项（盘上的 active_provider）：下拉框里标「使用中」，保存后跟着选中项走
        self._in_use_provider = self.settings.active_provider
        for pid, provider_item in self.settings.providers.items():
            self._add_provider_row(provider_item)
        self.provider_combo.setCurrentData(self.settings.active_provider)

        self.name = _line_edit(provider.name)
        self.url = _line_edit(provider.base_url)
        self.model = _line_edit(provider.model)
        # 保存过的 Key 打开时就填好（遮着）；「显示」看明文。2026-11-14：用户以为 Key 没存上——
        # 其实一直在系统钥匙串里，只是输入框打开时永远是空的。
        self.key = _line_edit(self._stored_key(provider), password=True)
        self.key_reveal = QPushButton(t("settings.ai.show_key"), self)
        self.key_reveal.setObjectName("apiKeyReveal")
        self.key_reveal.setCheckable(True)
        self.key_reveal.setAccessibleName(t("settings.ai.show_key"))
        self.key_reveal.toggled.connect(self._on_key_reveal_toggled)
        self.prompt = QPlainTextEdit(self.settings.default_system_prompt)
        self.prompt.setMinimumSize(240, 80)
        self.about_user = QPlainTextEdit(self.settings.about_user)
        self.about_user.setMinimumSize(240, 80)
        self.timeout = BrowserSpinBox()
        self.timeout.setRange(1, 600)
        self.timeout.setSuffix(t("settings.ai.s"))
        self.timeout.setValue(int(provider.timeout))
        self.temperature = BrowserDoubleSpinBox()
        self.temperature.setRange(0.0, 2.0)
        self.temperature.setSingleStep(0.1)
        self.temperature.setValue(provider.temperature)
        self.tokens = BrowserSpinBox()
        self.tokens.setRange(1, 32768)
        self.tokens.setValue(provider.max_tokens)
        self.skip_ssl = ToggleSwitch()
        self.skip_ssl.setChecked(not provider.verify_ssl)
        self.effort = ModernSelect(self, width=160)
        for label, value in ((t("settings.ai.low"), "low"), (t("settings.ai.medium_default"), "medium"), (t("settings.ai.high"), "high"),
                             (t("settings.ai.very_high"), "xhigh"), (t("settings.ai.max"), "max")):
            self.effort.addItem(label, value)
        self.effort.setCurrentData(provider.effort)
        self.system_notify_check = ToggleSwitch()
        # 系统通知键：构造期快照无条件回写会把打开期间外部（别的进程，
        # 比如肥鱼主进程）对该键的改动静默回滚，所以只在用户实际拨动过
        # （脏标记）时才写；toggled 连接晚于这里的 setChecked，构造期不会误标。
        self._system_notify_dirty = False
        self.system_notify_check.setChecked(bool(config.get("system_notifications_enabled", True)))
        self.github_connector = ToggleSwitch()
        self.github_connector.setChecked(bool(self.settings.github_connector))
        self.github_token = _line_edit(password=True)
        self.knowledge_base = ToggleSwitch()
        self.knowledge_base.setChecked(bool(self.settings.knowledge_base_enabled))
        self.knowledge_base_repo = _line_edit(self.settings.knowledge_base_repo)
        self.knowledge_base_sync = QPushButton(t("settings.ai.sync_now"), self)
        self.knowledge_base_sync.clicked.connect(self._run_kb_sync)

        self._background_themes = list(theme_names())
        self.background_select = ModernSelect(self, width=180)
        self.background_picker = ResourcePathPicker(
            "",
            parent=self,
        )
        self.background_opacity = BrowserSpinBox(self)
        self.background_opacity.setRange(10, 100)
        self.background_opacity.setSuffix(" %")
        self.background_opacity.setValue(int(config.get("modern_chat_background_opacity", 100) or 100))
        self.message_card_opacity = BrowserSpinBox(self)
        self.message_card_opacity.setRange(10, 100)
        self.message_card_opacity.setSuffix(" %")
        self.message_card_opacity.setValue(
            int(config.get("modern_chat_card_opacity", 84) or 84)
        )
        # 背景（图片 + 不透明度）：构造期快照无条件回写会把打开期间别的进程的改动静默回滚，所以只在
        # 用户实际动过时才写；两个键一起写。连接晚于这里的赋值，构造期不会误标。
        self._background_dirty = False
        self._fill_background_options(str(config.get("modern_chat_background", "") or ""))
        self.background_select.currentIndexChanged.connect(self._on_background_edited)
        self.background_picker.edit.textChanged.connect(self._on_background_edited)
        self.background_opacity.valueChanged.connect(self._on_background_edited)
        self.test_button = QPushButton(t("settings.ai.test_connection"))
        self.test_button.clicked.connect(self._run_test)
        self.test_result = QLabel(t("settings.ai.check_current_provider_api_address"))
        self.test_result.setWordWrap(True)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(18)
        provider_row = QWidget(self)
        provider_layout = QVBoxLayout(provider_row)
        provider_layout.setContentsMargins(0, 0, 0, 0)
        provider_layout.setSpacing(8)
        provider_layout.addWidget(self.provider_combo)
        provider_buttons = QHBoxLayout()
        provider_buttons.setContentsMargins(0, 0, 0, 0)
        provider_buttons.addWidget(self.add_provider_btn)
        provider_buttons.addWidget(self.delete_provider_btn)
        provider_buttons.addStretch(1)
        provider_layout.addLayout(provider_buttons)
        self._provider_list_row = SettingRow(
            "provider_list", t("settings.ai.api_list"),
            t("settings.ai.pick_model_service_edit_switch"),
            provider_row, stacked=True,
        )
        key_field = QWidget(self)
        key_layout = QHBoxLayout(key_field)
        key_layout.setContentsMargins(0, 0, 0, 0)
        key_layout.setSpacing(6)
        key_layout.addWidget(self.key, 1)
        key_layout.addWidget(self.key_reveal)
        root.addWidget(SettingsSection(t("settings.ai.api_list"), [self._provider_list_row], self))
        root.addWidget(SettingsSection(t("settings.ai.model_connection"), [
            SettingRow("provider_name", t("settings.ai.provider_name"), t("settings.ai.tells_model_services_apart"), self.name),
            SettingRow("api_url", t("settings.ai.api_address"), t("settings.ai.address_openai_chat_completions_compatib"), self.url),
            SettingRow("model", t("settings.ai.model"), t("settings.ai.model_identifier_sent_each_request"), self.model),
            SettingRow("api_key", "API Key", t("settings.ai.credentials_are_stored_system_keychain"), key_field),
            SettingRow("connection_test", t("settings.ai.connection_test"), self.test_result.text(), self.test_button),
        ], self))
        # 人设与「关于我」是全局的一份，不随服务商切换；和「文案风格与模板」（固定台词，不经模型）是两套互不相干
        # 的系统——行提示里写明各自影响哪些功能，折叠的说明行讲全貌。设置窗口会按行 id 重新分节。
        root.addWidget(SettingsSection(t("settings.ai.persona_section"), [
            SettingRow("system_prompt", t("settings.ai.persona_prompt"), t("settings.ai.defines_fish_identity_tone_behavior"),
                       self.prompt, stacked=True),
            SettingRow(
                "about_user", t("settings.ai.about_me"),
                t("settings.ai.tell_fish_who_you_are"),
                self.about_user, stacked=True,
            ),
            help_row(self, "persona_help", t("settings.ai.persona_help_hint"), t("settings.ai.persona_help_body"),
                     t("settings.ai.persona_help")),
        ], self))
        root.addWidget(SettingsSection(t("settings.ai.system_notifications"), [
            SettingRow(
                "system_notifications_enabled", t("settings.ai.system_notifications"),
                t("settings.ai.when_reply_finishes_fails_needs"),
                self.system_notify_check,
            ),
        ], self))
        self._github_token_row = SettingRow(
            "github_token", "GitHub Token",
            t("settings.ai.personal_access_token_shared_by"),
            self.github_token,
        )
        root.addWidget(SettingsSection(t("settings.ai.connectors"), [
            SettingRow(
                "github_connector", t("settings.ai.github_read_only"),
                t("settings.ai.lets_fish_look_up_your"),
                self.github_connector,
            ),
            self._github_token_row,
        ], self))
        self._kb_rows = [
            SettingRow(
                "knowledge_base_repo", t("settings.ai.github_repo"),
                t("settings.ai.owner_repo_repo_url_only"),
                self.knowledge_base_repo,
            ),
            SettingRow(
                "knowledge_base_sync", t("settings.ai.sync"),
                self._kb.describe(config.dir, self._kb.parse_repo(self.settings.knowledge_base_repo)),
                self.knowledge_base_sync,
            ),
        ]
        self.knowledge_base_status = self._kb_rows[1].hint_label
        root.addWidget(SettingsSection(t("settings.ai.knowledge_base"), [
            SettingRow(
                "knowledge_base_enabled", t("settings.ai.local_knowledge_base"),
                t("settings.ai.use_github_repo_as_your"),
                self.knowledge_base,
            ),
            *self._kb_rows,
        ], self))
        self.github_connector.toggled.connect(self._update_github_visibility)
        self.knowledge_base.toggled.connect(self._update_github_visibility)
        self._update_github_visibility()
        # 用户拨动系统通知开关才置脏；连接晚于构造期 setChecked，程序化赋值不置脏。
        self.system_notify_check.toggled.connect(self._on_system_notify_edited)
        self._test_row = self.findChild(SettingRow, "settingRow_connection_test")
        if self._test_row is not None:
            self.test_result = self._test_row.hint_label
        root.addWidget(SettingsSection(t("settings.ai.generation_parameters_advanced"), [
            SettingRow("timeout", t("settings.ai.request_timeout"), t("settings.ai.longest_wait_model_service_respond"), self.timeout),
            SettingRow("temperature", "Temperature", t("settings.ai.higher_values_give_more_random"), self.temperature),
            SettingRow("max_tokens", t("settings.ai.max_output_tokens"), t("settings.ai.caps_length_single_reply"), self.tokens),
            SettingRow("effort", t("settings.ai.effort"), t("settings.ai.claude_channel_only_higher_thinks"), self.effort),
            SettingRow("skip_ssl", t("settings.ai.skip_ssl_certificate_verification"), t("settings.ai.only_local_gateways_self_signed"), self.skip_ssl),
        ], self, advanced=True))
        self.provider_combo.currentIndexChanged.connect(self._on_provider_changed)
        # 下拉框里那一项跟着名称 / 模型的编辑走（2026-11-13：「添加了模型，保存后看不到在哪里」）
        self.name.textChanged.connect(self._refresh_current_label)
        self.model.textChanged.connect(self._refresh_current_label)
        self.add_provider_btn.clicked.connect(self._add_provider)
        self.delete_provider_btn.clicked.connect(self._delete_provider)
        self._update_provider_buttons()
        root.addStretch(1)

    def appearance_rows(self) -> list[SettingRow]:
        """Controls visually owned by the Appearance page, persisted with AI settings.

        行建在本页上（``parent=self``，上游 a8bc79e3）：下面那句 ``_update_background_visibility``
        在返回之前就按当前背景值决定详情行显隐——无父控件的 ``setVisible(True)`` 会当场开出
        一个顶层窗口（用户点设置时看到的无标题小窗），进卡片之前无人回收。
        """
        rows = [
            SettingRow(
                "chat_background", t("settings.ai.chat_background"),
                t("settings.ai.background_choices"),
                self.background_select, parent=self,
            ),
            SettingRow("chat_background_file", t("settings.ai.custom_background_image"), t("settings.ai.common_image_formats_use_absolute"), self.background_picker, parent=self),
            SettingRow("chat_background_opacity", t("settings.ai.image_opacity"), t("settings.ai.how_strongly_background_image_shows"), self.background_opacity, parent=self),
            SettingRow(
                "modern_chat_card_opacity", t("settings.ai.message_card_opacity"),
                t("settings.ai.how_much_fish_widescreen_message"),
                self.message_card_opacity, parent=self,
            ),
        ]
        self._background_file_row, self._background_opacity_row = rows[1], rows[2]
        self.background_select.currentIndexChanged.connect(self._update_background_visibility)
        self._update_background_visibility()
        return rows

    def _current_background_value(self) -> str:
        value = self.background_select.currentData()
        return self.background_picker.text() if value == "custom" else str(value or "")

    def _fill_background_options(self, value: str) -> None:
        self.background_select.addItem(t("settings.ai.solid_color"), "")
        for key, label in self._background_themes:
            self.background_select.addItem(label, f"builtin:{key}")
        self.background_select.addItem(t("settings.ai.custom_image"), "custom")
        if value and not (value.startswith("builtin:") and self.background_select.findData(value) >= 0):
            self.background_picker.setText(value)
            value = "custom"
        self.background_select.setCurrentData(value)

    def _on_background_edited(self, *_args) -> None:
        self._background_dirty = True

    def _on_system_notify_edited(self, _checked: bool = False) -> None:
        """用户拨动系统通知开关 → 该键落盘脏标记（未拨动则保留外部即存值）。"""
        self._system_notify_dirty = True

    def _update_github_visibility(self, _checked: bool = False) -> None:
        kb_on = self.knowledge_base.isChecked()
        # Token 行两处共用：连接器要它，知识库同步私有仓库也要它
        self._github_token_row.setVisible(self.github_connector.isChecked() or kb_on)
        for row in self._kb_rows:
            row.setVisible(kb_on)
        for row in (self._github_token_row, self._kb_rows[0]):
            card = row.parentWidget()
            if isinstance(card, SettingsCard):
                card.refresh_separators()

    def _run_kb_sync(self) -> None:
        if self._kb_sync_thread is not None and self._kb_sync_thread.is_alive():
            return
        repo = self._kb.parse_repo(self.knowledge_base_repo.text())
        if not repo:
            self.knowledge_base_status.setText(t("settings.ai.write_repo_as_owner_repo"))
            return
        # 用表单里的值：刚填的仓库和 Token 不必先保存就能试
        token = self.github_token.text().strip() or self._secret_store_type().get(self._github_token_ref)
        self.knowledge_base_sync.setEnabled(False)
        self.knowledge_base_sync.setText(t("settings.ai.syncing"))
        self.knowledge_base_status.setText(t("settings.ai.downloading_repo_from_github", repo=repo))
        self._kb_sync_thread = threading.Thread(
            target=self._run_kb_sync_worker, args=(self.config.dir, repo, token),
            daemon=True, name="pet-settings-knowledge-sync",
        )
        self._kb_sync_thread.start()

    def _run_kb_sync_worker(self, config_dir, repo: str, token: str) -> None:
        try:
            self._kb_sync(config_dir, repo, token)
            result = (True, self._kb.describe(config_dir, repo))
        except Exception as exc:  # noqa: BLE001 - 无论抛什么都要把按钮恢复回来
            result = (False, t("settings.ai.sync_failed_exc", exc=exc))
        _safe_emit(self, "kb_sync_done", *result)   # 窗口可能已在同步途中关闭销毁

    def _on_kb_sync_done(self, _ok: bool, message: str) -> None:
        self.knowledge_base_sync.setEnabled(True)
        self.knowledge_base_sync.setText(t("settings.ai.sync_now"))
        self.knowledge_base_status.setText(message)
        self._kb_sync_thread = None

    def _update_background_visibility(self, _index: int = -1) -> None:
        self._background_file_row.setVisible(self.background_select.currentData() == "custom")
        self._background_opacity_row.setVisible(bool(self.background_select.currentData()))
        card = self._background_file_row.parentWidget()
        if isinstance(card, SettingsCard):
            card.refresh_separators()

    # ------------------------------------------------------------ API 列表管理
    @staticmethod
    def _provider_label(p) -> str:
        name = str(p.name or p.provider_id)
        model = str(p.model or '').strip()
        return f"{name} · {model}" if model else name

    def _combo_label(self, p, *, name: str | None = None, model: str | None = None) -> str:
        """下拉框里的一项：「名称 · 模型」，聊天在用的那一项后面加「（使用中）」。"""
        name = (p.name if name is None else name) or p.provider_id
        model = ((p.model if model is None else model) or "").strip()
        label = f"{name} · {model}" if model else str(name)
        return label + t("settings.ai.in_use") if p.provider_id == self._in_use_provider else label

    def _add_provider_row(self, p) -> None:
        self.provider_combo.addItem(self._combo_label(p), p.provider_id)
        self.provider_combo.setItemToolTip(self.provider_combo.count() - 1, p.base_url)

    def _stored_key(self, p) -> str:
        """这一项保存过的 API Key：系统钥匙串优先，钥匙串不可用时是本次运行内存里的那份。"""
        return self._secret_store_type().get(p.api_key_ref) or p.api_key

    def _on_key_reveal_toggled(self, shown: bool) -> None:
        self.key.setEchoMode(QLineEdit.EchoMode.Normal if shown else QLineEdit.EchoMode.Password)
        label = t("settings.ai.hide_key") if shown else t("settings.ai.show_key")
        self.key_reveal.setText(label)
        self.key_reveal.setAccessibleName(label)

    def _refresh_current_label(self, _text: str = "") -> None:
        pid = self.provider_combo.currentData()
        p = self.settings.providers.get(pid)
        if p is None:
            return
        self.provider_combo.setItemText(
            self.provider_combo.currentIndex(),
            self._combo_label(p, name=self.name.text().strip(), model=self.model.text().strip()))

    def _relabel_providers(self) -> None:
        for index in range(self.provider_combo.count()):
            p = self.settings.providers.get(self.provider_combo.itemData(index))
            if p is not None:
                self.provider_combo.setItemText(index, self._combo_label(p))

    def _set_provider_hint(self, text: str) -> None:
        self._provider_list_row.hint_label.setText(text)

    def _capture_current_draft(self) -> None:
        pid = self.settings.active_provider
        if not pid or pid not in self.settings.providers:
            return
        existing = self._provider_drafts.get(pid, {})
        key_text = self.key.text()
        self._provider_drafts[pid] = {
            "name": self.name.text().strip(),
            "base_url": self.url.text().strip(),
            "model": self.model.text().strip(),
            # 输入框为空表示“不修改/不覆盖”，保留草稿里已录入但尚未保存的 Key；
            # 否则 _load_provider_ui() 清空输入框后会把草稿 Key 覆盖成空。
            "key": key_text if key_text else existing.get("key", ""),
            "timeout": float(self.timeout.value()),
            "temperature": float(self.temperature.value()),
            "max_tokens": int(self.tokens.value()),
            "effort": str(self.effort.currentData() or "medium"),
            "verify_ssl": not self.skip_ssl.isChecked(),
        }

    def _load_provider_ui(self, provider_id: str) -> None:
        p = self.settings.providers.get(provider_id)
        if p is None:
            return
        draft = self._provider_drafts.get(provider_id, {})
        self.settings.active_provider = provider_id
        self.name.setText(draft.get("name") if draft.get("name") is not None else p.name)
        self.url.setText(draft.get("base_url") if draft.get("base_url") is not None else p.base_url)
        self.model.setText(draft.get("model") if draft.get("model") is not None else p.model)
        self.key.setText(draft.get("key") or self._stored_key(p))
        self.key_reveal.setChecked(False)           # 换一项就重新遮上
        self.timeout.setValue(int(draft.get("timeout", p.timeout)))
        self.temperature.setValue(float(draft.get("temperature", p.temperature)))
        self.tokens.setValue(int(draft.get("max_tokens", p.max_tokens)))
        self.effort.setCurrentData(str(draft.get("effort", p.effort) or "medium"))
        self.skip_ssl.setChecked(not bool(draft.get("verify_ssl", p.verify_ssl)))
        self._update_provider_buttons()

    def _on_provider_changed(self, _index: int = -1) -> None:
        if self._loading_provider:
            return
        self._capture_current_draft()
        pid = self.provider_combo.currentData()
        if pid and pid in self.settings.providers:
            self._load_provider_ui(pid)
        self._set_provider_hint(t("settings.ai.pick_model_service_edit_switch"))

    def _new_provider_id(self) -> str:
        # 避免复用已删除的 provider_id：否则保存合并时新建项会被删除集合过滤掉。
        used = set(self.settings.providers) | set(self._deleted_provider_ids)
        i = len(self.settings.providers) + 1
        while f"api-{i}" in used:
            i += 1
        return f"api-{i}"

    def _add_provider(self) -> None:
        self._capture_current_draft()
        base = self.settings.active_config
        new_id = self._new_provider_id()
        new = self._provider_config_type(
            new_id,
            name=t("settings.ai.name_copy", name=base.name),
            base_url=base.base_url,
            chat_path=base.chat_path,
            model=base.model,
            api_key_ref=f"provider/{new_id}",
            timeout=base.timeout,
            temperature=base.temperature,
            max_tokens=base.max_tokens,
            effort=base.effort,
            verify_ssl=base.verify_ssl,
        )
        self.settings.providers[new_id] = new
        self._provider_drafts[new_id] = {
            "name": new.name,
            "base_url": new.base_url,
            "model": new.model,
            "key": "",
            "timeout": new.timeout,
            "temperature": new.temperature,
            "max_tokens": new.max_tokens,
            "effort": new.effort,
            "verify_ssl": new.verify_ssl,
        }
        self._loading_provider = True
        try:
            self._add_provider_row(new)
            self.provider_combo.setCurrentIndex(self.provider_combo.count() - 1)
        finally:
            self._loading_provider = False
        self.settings.active_provider = new_id
        self._load_provider_ui(new_id)
        self._update_provider_buttons()
        # 告诉用户下一步，并把名称全选：直接打字就替换掉「副本」
        self._set_provider_hint(t("settings.ai.added_next_step", name=self.name.text()))
        self.name.setFocus(Qt.FocusReason.OtherFocusReason)
        self.name.selectAll()

    def _delete_provider(self) -> None:
        if len(self.settings.providers) <= 1:
            return
        pid = self.provider_combo.currentData()
        if not pid or pid not in self.settings.providers:
            return
        self.settings.providers.pop(pid, None)
        self._provider_drafts.pop(pid, None)
        self._deleted_provider_ids.add(pid)
        self._loading_provider = True
        try:
            self.provider_combo.clear()
            for p in self.settings.providers.values():
                self._add_provider_row(p)
            self.settings.active_provider = next(iter(self.settings.providers))
            self.provider_combo.setCurrentData(self.settings.active_provider)
        finally:
            self._loading_provider = False
        self._load_provider_ui(self.settings.active_provider)
        self._update_provider_buttons()

    def _update_provider_buttons(self) -> None:
        self.delete_provider_btn.setEnabled(len(self.settings.providers) > 1)

    def _apply_draft_to_provider(self, provider_id: str) -> None:
        p = self.settings.providers.get(provider_id)
        draft = self._provider_drafts.get(provider_id)
        if p is None or not draft:
            return
        if draft.get("name"):
            p.name = draft["name"]
        p.base_url = draft.get("base_url") or p.base_url
        p.model = draft.get("model") or p.model
        p.timeout = float(draft.get("timeout", p.timeout))
        p.temperature = float(draft.get("temperature", p.temperature))
        p.max_tokens = int(draft.get("max_tokens", p.max_tokens))
        p.effort = str(draft.get("effort", p.effort) or "medium")
        p.verify_ssl = bool(draft.get("verify_ssl", p.verify_ssl))
        key = str(draft.get("key") or "")
        if key and key != self._stored_key(p):     # 输入框里是原样的 Key：不重写钥匙串
            p.api_key_ref = p.api_key_ref or f"provider/{provider_id}"
            if not self._secret_store_type().set(p.api_key_ref, key):
                p.api_key = key
                QMessageBox.warning(self, t("settings.ai.secure_storage_unavailable"), t("settings.ai.system_secure_storage_can_t"))

    def provisional_config(self):
        provider = self.settings.active_config
        return self._provider_config_type(
            provider.provider_id,
            self.name.text().strip() or provider.name,
            self.url.text().strip(),
            provider.chat_path,
            self.model.text().strip(),
            provider.api_key_ref,
            # 表单未填时回退钥匙串：凭据默认存系统钥匙串，直接读 api_key 为空
            self.key.text() or provider.api_key or self._secret_store_type().get(provider.api_key_ref),
            float(self.timeout.value()),
            float(self.temperature.value()),
            int(self.tokens.value()),
            verify_ssl=not self.skip_ssl.isChecked(),
            api_format=provider.api_format,
            effort=str(self.effort.currentData() or "medium"),
        )

    def _form_differs_from_saved(self) -> bool:
        """表单里这一项和聊天 / 灵动岛此刻在用的（盘上的 ``active_provider``）连接是否不同。

        只比影响连接的字段（地址、模型、Key、证书校验）：名称改了不影响连不连得上。
        """
        pid = self.provider_combo.currentData()
        if pid != self._in_use_provider:
            return True                         # 选中的不是在用的那一项：保存后才切过去
        saved = self.config.chat_settings().providers.get(pid)
        if saved is None:
            return True                         # 新加的，还没写进配置
        key = self.key.text()
        stored_key = self._secret_store_type().get(saved.api_key_ref) or saved.api_key
        return (self.url.text().strip() != saved.base_url
                or self.model.text().strip() != saved.model
                or (bool(key) and key != stored_key)
                or self.skip_ssl.isChecked() == bool(saved.verify_ssl))

    def _run_test(self) -> None:
        if self._test_thread is not None and self._test_thread.is_alive():
            return
        self._tested_unsaved = self._form_differs_from_saved()
        self.test_button.setEnabled(False)
        self.test_button.setText(t("settings.ai.testing"))
        self.test_result.setText(t("settings.ai.connecting_model_service"))
        self._test_thread = threading.Thread(
            target=self._run_test_worker,
            args=(self.provisional_config(),),
            daemon=True,
            name="pet-modern-settings-connection-test",
        )
        self._test_thread.start()

    def _run_test_worker(self, provider) -> None:
        try:
            result = self._test_connection(provider, timeout=10.0)
        except Exception as exc:
            # 无论测试抛什么都要把结果送回去：否则这个线程悄悄死掉，按钮永远停在
            # 「测试中…」（且是禁用态），只能关掉设置窗口重开。
            result = (False, t("settings.ai.test_failed_exc", exc=exc))
        # 对话框可能在测试在飞时被关闭销毁（WA_DeleteOnClose）：直接
        # self.test_done.emit 会对已删 C++ 对象 RuntimeError。
        _safe_emit(self, "test_done", *result)

    def _on_test_done(self, ok: bool, message: str) -> None:
        self.test_button.setEnabled(True)
        self.test_button.setText(t("settings.ai.test_connection"))
        if ok and self._tested_unsaved:
            # 2026-11-14：测试通过了，岛还是红的——岛查的是已保存的那一项。说清楚要保存。
            message = f"{message}\n{t('settings.ai.test_ok_not_saved')}"
        self.test_result.setText(message)
        self.test_result.setStyleSheet("color: #16843b;" if ok else "color: #c9362b;")
        self._test_thread = None

    def save(self) -> None:
        # 保存前基于磁盘最新配置重取快照：别的进程
        # 可能在本窗口打开期间改过 Provider 结构；先保留本窗口的 provider 草稿/
        # 新增/删除，再与磁盘快照合并，避免覆盖其它窗口新增的结构。
        old_settings = self.settings
        self._capture_current_draft()
        self.settings = self.config.chat_settings()
        for pid in list(self.settings.providers):
            if pid in self._deleted_provider_ids:
                self.settings.providers.pop(pid, None)
        for pid, provider in old_settings.providers.items():
            if pid not in self.settings.providers and pid not in self._deleted_provider_ids:
                self.settings.providers[pid] = provider
        active_pid = self.provider_combo.currentData()
        if active_pid in self.settings.providers:
            self.settings.active_provider = active_pid
        elif self.settings.providers:
            self.settings.active_provider = next(iter(self.settings.providers))
        for pid in list(self.settings.providers):
            self._apply_draft_to_provider(pid)
        # 保存后选中的那一项就是聊天在用的：「使用中」标记跟过去，各项文字换成存下的值
        self._in_use_provider = self.settings.active_provider
        self._relabel_providers()
        self._set_provider_hint(t("settings.ai.pick_model_service_edit_switch"))
        self.settings.default_system_prompt = self.prompt.toPlainText().strip()
        self.settings.about_user = self.about_user.toPlainText().strip()
        github_enabled = self.github_connector.isChecked()
        github_token = self.github_token.text().strip()
        if github_token and not self._secret_store_type().set(self._github_token_ref, github_token):
            # 与 API Key 不同，这里不留「仅本次运行」的内存兜底：开着却没有 Token 的连接器
            # 什么都不会做，不如明说没存上。
            github_enabled = False
            QMessageBox.warning(self, t("settings.ai.secure_storage_unavailable"), t("settings.ai.system_secure_storage_can_t_2"))
        self.settings.github_connector = github_enabled
        repo_text = self.knowledge_base_repo.text().strip()
        self.settings.knowledge_base_enabled = self.knowledge_base.isChecked()
        self.settings.knowledge_base_repo = self._kb.parse_repo(repo_text) or repo_text
        if self._background_dirty:
            self.config.set("modern_chat_background", self._current_background_value())
            self.config.set("modern_chat_background_opacity", self.background_opacity.value())
        self.config.set("modern_chat_card_opacity", self.message_card_opacity.value())
        # 系统通知按脏标记合并：未拨动开关保持磁盘最新值（宿主 save 前已 reload），
        # 打开期间外部（别的进程）对该键的改动不被构造期快照回滚。
        if self._system_notify_dirty:
            self.config.set("system_notifications_enabled", self.system_notify_check.isChecked())
        self.config.set_chat_settings(self.settings)
