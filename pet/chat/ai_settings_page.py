# -*- coding: utf-8 -*-
"""设置窗口「AI 与对话」里剩下的那一块：模型服务的列表，只管加和删。

每个服务的名称、模型、Key、思考力度、地址……和「哪个在用」2026-12-23 都搬到了配置全景（``pet/model_services.py``），
这里不再有它们的控件，也不存它们：保存时只把攒着的增删合进盘上最新的配置，页面刚改的值不会被盖回去。
加和删等下一步也搬过去之后，这个文件就可以删掉。
"""
from __future__ import annotations

from PySide6.QtWidgets import QHBoxLayout, QPushButton, QSizePolicy, QVBoxLayout, QWidget

from .. import model_services
from ..i18n import t
from ..settings_widgets import ProviderList, SettingRow, SettingsSection


class _AiSettingsPage(QWidget):
    def __init__(self, config, parent=None):
        super().__init__(parent)
        self.setObjectName("aiSettingsContent")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.config = config
        self._added: dict[str, dict] = {}       # 这扇窗里新加、还没保存的
        self._deleted: list[str] = []           # 这扇窗里删掉、还没保存的

        self.provider_combo = ProviderList(self, width=300)
        self.add_provider_btn = QPushButton(t("settings.ai.add"), self)
        self.delete_provider_btn = QPushButton(t("settings.ai.delete"), self)
        services = QWidget(self)
        layout = QVBoxLayout(services)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        layout.addWidget(self.provider_combo)
        buttons = QHBoxLayout()
        buttons.setContentsMargins(0, 0, 0, 0)
        buttons.addWidget(self.add_provider_btn)
        buttons.addWidget(self.delete_provider_btn)
        buttons.addStretch(1)
        layout.addLayout(buttons)
        self._list_row = SettingRow("provider_list", t("settings.ai.api_list"), t("settings.ai.list_hint"), services, stacked=True)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.addWidget(SettingsSection(t("settings.ai.api_list"), [self._list_row], self))
        root.addStretch(1)

        self._fill(self._in_use())
        self.provider_combo.currentIndexChanged.connect(self._selected)
        self.add_provider_btn.clicked.connect(self._add_provider)
        self.delete_provider_btn.clicked.connect(self._delete_provider)

    # ------------------------------------------------------------ 列表
    def _saved(self) -> dict:
        return self.config.get("chat")["providers"]

    def _in_use(self) -> str:
        """聊天在用的那个，按配置里的说；和这里选中哪一行无关。"""
        return str(self.config.get("chat")["active_provider"])

    def _services(self) -> dict:
        """列表上该有的：配置里的，去掉要删的，加上新加的。"""
        kept = {service_id: raw for service_id, raw in self._saved().items() if service_id not in self._deleted}
        return {**kept, **self._added}

    def _label(self, service_id: str, raw: dict) -> str:
        """「名称 · 模型」，聊天在用的那一项后面加「（使用中）」。"""
        text = " · ".join(part for part in (str(raw.get("name") or service_id), str(raw.get("model") or "").strip()) if part)
        return text + t("settings.ai.in_use") if service_id == self._in_use() else text

    def _fill(self, selected: str) -> None:
        self.provider_combo.blockSignals(True)
        self.provider_combo.clear()
        for service_id, raw in self._services().items():
            self.provider_combo.addItem(self._label(service_id, raw), service_id)
            self.provider_combo.setItemToolTip(self.provider_combo.count() - 1, str(raw.get("base_url") or ""))
        self.provider_combo.setCurrentData(selected if selected in self._services() else self._in_use())
        self.provider_combo.blockSignals(False)
        self._update_buttons()

    def _selected(self, _index: int = -1) -> None:
        self._list_row.hint_label.setText(t("settings.ai.list_hint"))
        self._update_buttons()

    def _update_buttons(self) -> None:
        self.delete_provider_btn.setEnabled(self.provider_combo.currentData() not in (None, self._in_use()))

    def focus_group(self) -> str:
        """「到配置全景里改」翻到哪一个：选中的那个；新加的还没存，页面上没有它，就翻到使用中的。"""
        chosen = self.provider_combo.currentData()
        return model_services.group_id(chosen if chosen in self._saved() else self._in_use())

    # ------------------------------------------------------------ 加和删（存的时候才生效）
    def _add_provider(self) -> None:
        """照选中的那个抄一份（同一家换个模型最常见），Key 不抄。"""
        base = self._services()[self.provider_combo.currentData()]
        service_id = model_services.new_id({*self._saved(), *self._added, *self._deleted})
        made = model_services.copy_of(base, service_id, t("settings.ai.name_copy", name=str(base.get("name") or "")))
        self._added[service_id] = made
        self._fill(service_id)
        self._list_row.hint_label.setText(t("settings.ai.added_next_step", name=made["name"]))

    def _delete_provider(self) -> None:
        service_id = self.provider_combo.currentData()
        if service_id in (None, self._in_use()):
            return
        self._added.pop(service_id, None)
        self._deleted.append(service_id)        # 没存过的也记下：它的 id 不再给后面新加的用
        self._fill(self._in_use())

    def save(self) -> None:
        """宿主窗口写盘前叫：把增删合进配置（它刚重读过盘上的）。没有增删就一个字不碰。"""
        selected = self.provider_combo.currentData()
        model_services.apply_list(self.config, self._added, self._deleted)
        self._added = {}
        self._fill(selected)                    # 页面上改过的名字、换过的「使用中」也跟着显示出来
        self._list_row.hint_label.setText(t("settings.ai.list_hint"))
