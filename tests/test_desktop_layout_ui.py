# -*- coding: utf-8 -*-
"""桌面布局的界面一侧：控制器写配置 / 冒气泡 / 开设置、配置全景的两个动作、右键菜单、设置组、磁贴、时间轴里那句话。"""
from __future__ import annotations

import copy
import os
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication, QMenu

from pet import desktop_layout as dl
from pet import i18n
from pet import run_recording
from pet import settings_table as st
from pet.config import Config
from pet.context_menus.registry import MENU_ACTIONS
from pet.context_menus.shared import add_desktop_layout_menu
from pet.desktop_layout_service import Report
from pet.desktop_layout_ui import DesktopLayoutController, report_text, restore_action, save_action
from pet.panorama import activity, features, sources
from pet.panorama.actions import ActionError
from tests import panorama_samples as samples

app = QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def _zh():
    i18n.set_language("zh")
    yield
    i18n.set_language("zh")


class FakeService(QObject):
    saved = Signal(object, bool)
    finished = Signal(object, bool)
    unsupported = Signal(str)

    def __init__(self, save="started", restore="started"):
        super().__init__()
        self.calls = []
        self._save, self._restore = save, restore

    def save_now(self, *, update=True):
        self.calls.append(("save", update))
        return self._save

    def restore_now(self):
        self.calls.append(("restore",))
        return self._restore


def _controller(tmp_path, **service):
    config = Config(base=tmp_path / "cfg")
    said, opened, changed = [], [], []
    fake = FakeService(**service)
    controller = DesktopLayoutController(config, fake, bubble=lambda text, ms: said.append(text),
                                         open_settings=lambda: opened.append(1), changed=lambda: changed.append(1))
    return controller, fake, config, said, opened, changed


def test_saving_writes_the_drafted_rules_into_config_and_opens_the_settings_group(tmp_path):
    controller, fake, config, said, opened, changed = _controller(tmp_path)
    assert controller.save() == "started" and fake.calls == [("save", True)]
    drafted = dl.normalize({"desktops": ["桌面 1", "Ops"], "rules": [{"desktop": "Ops", "process": "Code", "title": "acme-core"}]})
    fake.saved.emit(dl.Saved(drafted, added=1), True)
    assert dl.normalize(config.get(dl.CONFIG_KEY)) == drafted
    assert dl.normalize(Config(base=tmp_path / "cfg").get(dl.CONFIG_KEY)) == drafted, "落了盘"
    assert said == ["布局存好了：1 条规则（新加 1 条、改了 0 条），去看一眼"] and opened == [1] and changed == [1]
    fake.saved.emit(dl.Saved(drafted, added=0), False)
    assert said[-1] == "加了 0 条规则，现在一共 1 条" and opened == [1], "「从当前窗口添加」不再开设置页"
    fake.saved.emit(None, True)
    assert said[-1] == "没读出此刻的窗口，布局没存"


def test_restore_results_and_refusals_are_said_in_a_bubble(tmp_path):
    controller, fake, _config, said, _opened, _changed = _controller(tmp_path, restore="empty")
    assert controller.restore() == "empty" and said == ["还没有规则：先「保存当前布局」"]
    fake.finished.emit(Report(moved=2, placed=3, missing=["acme-core"], failed=["Docker Desktop"]), True)
    assert said[-1] == "桌面布局：挪了 2 个，3 个本来就在，1 个没开（acme-core），1 个挪不动（Docker Desktop）"
    fake.finished.emit(Report(placed=5), False)
    assert len(said) == 2, "启动后的监视什么都没挪就不吭声"
    fake.unsupported.emit("helper counted None")
    assert said[-1].startswith("这个 Windows 版本还不支持挪窗口")


def test_report_text_covers_skipped_and_nothing_to_do():
    assert report_text(Report(state="skipped")) == "这个 Windows 版本还不支持挪窗口：保存布局照常，恢复先停着"
    assert report_text(Report(state="noop")) == "桌面布局：窗口都在该在的地方"
    i18n.set_language("en")
    assert report_text(Report(moved=1, pinned=1, missing=["a", "b"])) == "Desktop layout: moved 1, pinned 1, 2 not open (a, b)"


def test_panorama_actions_start_the_controller_or_refuse(tmp_path):
    controller, fake, *_rest = _controller(tmp_path, save="busy")
    assert save_action(lambda: controller)({"update": False}) == {"state": "busy"} and fake.calls[-1] == ("save", False)
    assert restore_action(lambda: controller)({}) == {"state": "started"}
    with pytest.raises(ActionError) as missing:
        restore_action(lambda: None)({})
    assert missing.value.status == 503
    with pytest.raises(ActionError) as bad:
        save_action(lambda: controller)({"update": "yes"})
    assert bad.value.status == 400


def test_menu_entry_has_three_items_and_only_shows_when_the_shell_has_the_feature():
    calls = []
    pet = SimpleNamespace(desktop_layout_save=lambda: calls.append("save"), desktop_layout_restore=lambda: calls.append("restore"),
                          open_desktop_layout_settings=lambda: calls.append("settings"),
                          _shell=SimpleNamespace(desktop_layout=object()))
    menu = QMenu()
    sub = add_desktop_layout_menu(menu, pet)
    assert sub.title() == "桌面布局"
    actions = [a for a in sub.actions() if not a.isSeparator()]
    assert [a.text() for a in actions] == ["保存当前布局", "立即恢复", "设置…"]
    for action in actions:
        action.trigger()
    assert calls == ["save", "restore", "settings"]
    assert "desktop_layout" in MENU_ACTIONS.available_ids(pet)
    pet._shell = SimpleNamespace()
    assert add_desktop_layout_menu(QMenu(), pet) is None and "desktop_layout" not in MENU_ACTIONS.available_ids(pet)
    assert MENU_ACTIONS.label("desktop_layout") == "桌面布局"


def test_settings_group_round_trips_rules_and_rejects_what_normalize_would_change():
    group = st.group("desktop_layout")
    assert st.defaults(group) == {"restore_on_startup": True, "watch_minutes": 5, "launch_missing": False, "desktops": [], "rules": []}
    row = {"desktop": "Ops", "process": "Code", "title": "acme-core", "vscode_uri": "vscode-remote://wsl%2Bu/home/acme-core", "launch": ""}
    final, errors = st.check_changes(group, {}, {"rules": [row, {name: "" for name in dl.RULE_FIELDS}], "desktops": [" 主桌面 ", "Ops"]})
    assert errors == [] and final["rules"] == [row] and final["desktops"] == ["主桌面", "Ops"], "全空的行不要、首尾空白去掉"
    assert st.check_changes(group, {}, {"rules": [{**row, "process": ""}]})[1] == [{"id": "rules", "code": "rejected"}], "没有进程名"
    assert st.check_changes(group, {}, {"rules": [{**row, "process": "Code.exe"}]})[1] == [{"id": "rules", "code": "rejected"}]
    assert st.check_changes(group, {}, {"watch_minutes": 99})[1] == [{"id": "watch_minutes", "code": "out_of_range"}]


def test_tile_offers_the_three_actions_and_lists_rule_warnings():
    facts = copy.deepcopy(samples.facts())
    cfg = {dl.CONFIG_KEY: {"desktops": ["主桌面", "Ops"], "rules": [
        {"desktop": "Ops", "process": "Code", "title": "api", "vscode_uri": "vscode-remote://a/x/api"},
        {"desktop": "主桌面", "process": "Code", "title": "api", "vscode_uri": "vscode-remote://a/y/api"},
        {"desktop": "Ops", "process": "chrome", "title": "Alerts"}]}}
    facts["features"] = features.read_all(cfg)
    graph = sources.build(facts)
    tile = next(n for n in graph["nodes"] if n["id"] == "f_desktop_layout")
    assert tile["actions"] == [dict(a) for a in features.LAYOUT_ACTIONS] and "face" not in tile
    assert tile["settings"] == "desktop_layout" and tile["state"] == "ok"
    lines = {label: value for label, value in tile["facts"]}
    assert lines["规则"] == "3 条 · 2 个桌面"
    assert lines["同名工作区"].startswith("api：") and "浏览器" in lines
    empty = copy.deepcopy(samples.facts())
    empty["features"] = features.read_all({})
    assert next(n for n in sources.build(empty)["nodes"] if n["id"] == "f_desktop_layout")["state"] == "off", "没有规则 = 关"


def test_timeline_sentence_and_run_record_carry_counts_only():
    report = Report(moved=3, pinned=1, placed=5, missing=["acme-core"], failed=[], launched=["Termius"])
    manual, state, error, effects = run_recording.desktop_layout_outcome(report, True)
    assert (manual, state, error) == (True, "ok", "")
    assert effects == [{"kind": "windows", "moved": 3, "pinned": 1, "placed": 5, "missing": 1, "failed": 0, "created": 0,
                        "renamed": 0, "launched": 1}], "名字不进运行记录"
    run = {"job": "desktop_layout", "result": "ok", "effects": effects}
    assert activity.describe(run) == "挪 3 个 · 钉 1 个 · 本来就在 5 个 · 启动 1 个 · 1 个没出现"
    assert activity.describe({**run, "result": "skipped"}) == "这个 Windows 版本挪不了窗口"
    skipped = run_recording.desktop_layout_outcome(Report(state="skipped", error="helper counted None"))
    assert skipped[1:3] == ("skipped", "helper counted None")
