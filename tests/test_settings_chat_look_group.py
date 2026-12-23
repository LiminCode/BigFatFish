# -*- coding: utf-8 -*-
"""「交流方式」搬到配置全景（2026-12-23，设置表里的 ``chat_look`` 组）：对话窗口的背景、两个不透明度、系统通知。

除了照搬原来的行为，守住几条：

- 背景可以是纯色、内置主题、自己的图片；自己的图片只能从肥鱼弹的系统对话框里来，页面编一个路径交上来不收；
- 旧配置里的图片路径（设置窗口时代手填的）原样有效，不动它就一直用着；
- 纯色背景时两个不透明度没有用处，变灰；
- 页面上改完，开着的对话窗口当场换上。
"""
from __future__ import annotations

import json
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from pathlib import Path

import pytest
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication

from pet import chat_background, i18n, settings_audit
from pet import settings_table as st
from pet.config import Config
from pet.panorama import actions, features, render, sources
from pet.panorama import settings_api as api
from tests import panorama_samples as samples
from tests.test_panorama_page import FAKE_DOM, _evaluate

app = QApplication.instance() or QApplication([])
GROUP = "chat_look"
BACKGROUND, STRENGTH, CARDS, NOTIFY = KEYS = [
    "modern_chat_background", "modern_chat_background_opacity", "modern_chat_card_opacity", "system_notifications_enabled"]
BODY = {"group": GROUP, "id": BACKGROUND, "value": ""}


@pytest.fixture(autouse=True)
def _clean():
    i18n.set_language("zh")
    chat_background.forget()
    yield
    chat_background.forget()
    i18n.set_language("zh")


@pytest.fixture
def config(tmp_path):
    made = Config(tmp_path / "cfg")
    assert made.save()
    return made


def _write(config, changes: dict) -> dict:
    return api.write(config, GROUP, {"base": api.read(config, GROUP)["version"], "changes": changes},
                     audit=settings_audit.AuditLog(Path(config.dir) / "settings-audit.jsonl"))


def _row(config, key: str) -> dict:
    return next(row for row in api.read(config, GROUP)["settings"] if row["id"] == key)


def _image(path: Path, width=4000, height=2000, color="#ff3366", fmt=QImage.Format.Format_RGB32) -> Path:
    image = QImage(width, height, fmt)
    image.fill(QColor(color))
    assert image.save(str(path))
    return path


def _pick(config, chosen: str, body=BODY) -> dict:
    def ask(_title, _start, _filter, done):
        done(chosen)
        return True

    return actions.pick_chat_background(lambda: config, lambda work: work(), ask)(body)


# ───────────────────────── 声明 ─────────────────────────

def test_the_group_holds_the_look_and_the_notifications():
    st.validate()
    group = st.group(GROUP)
    assert group.flat and [s.id for s in group.settings] == KEYS
    by_id = {s.id: s for s in group.settings}
    assert by_id[STRENGTH].bounds == by_id[CARDS].bounds == (10, 100)
    assert by_id[STRENGTH].depends_on == by_id[CARDS].depends_on == BACKGROUND


def test_the_defaults_are_the_ones_config_uses(tmp_path):
    defaults = st.group(GROUP).normalize({})
    assert defaults == {key: Config(tmp_path).get(key) for key in KEYS}


@pytest.mark.parametrize("language", ["zh", "en"])
def test_every_item_has_words_and_the_switch_says_what_else_it_silences(config, language):
    i18n.set_language(language)
    for row in api.read(config, GROUP)["settings"]:
        assert row["title"] and row["hint"], row["id"]
    hint = _row(config, NOTIFY)["hint"]
    assert ("待办" if language == "zh" else "to-do") in hint, "同一个开关也管肥鱼藏起来时的待办提醒"


def test_without_the_chat_module_the_whole_group_is_off(config, monkeypatch):
    from pet import island_settings

    monkeypatch.setattr(island_settings, "chat_available", lambda: False)
    assert api.read(config, GROUP)["available"] is False


def test_only_a_toggle_or_a_choice_with_an_empty_value_can_be_depended_on():
    group = st.group(GROUP)
    broken = st.Group("x", "chat", "", "personal", group.normalize, tuple(
        st.Setting(s.id, s.control, choices=s.choices, bounds=s.bounds, depends_on=CARDS if s.id == NOTIFY else "") for s in group.settings),
        flat=True)
    with pytest.raises(Exception, match="depends_on"):
        st.validate((broken,))


# ───────────────────────── 读写 ─────────────────────────

def test_the_background_offers_the_plain_color_and_the_built_in_themes(config):
    from pet.chat.themes import theme_names

    row = _row(config, BACKGROUND)
    assert row["value"] == "" and row["choices"] == ["", *(f"builtin:{key}" for key, _name in theme_names())]
    assert row["labels"][0] == "纯色背景" and "芙宁娜" in row["labels"] and row["plain"] is True


def test_a_page_write_changes_only_these_keys(config):
    before = json.loads(config.path.read_text(encoding="utf-8"))
    changes = {BACKGROUND: "builtin:furina", STRENGTH: 60, CARDS: 70, NOTIFY: False}
    assert set(_write(config, changes)["changed"]) == set(changes)
    after = json.loads(config.path.read_text(encoding="utf-8"))
    assert {key: after[key] for key in KEYS} == changes
    assert {k: v for k, v in after.items() if k not in KEYS} == {k: v for k, v in before.items() if k not in KEYS}
    with pytest.raises(api.SettingsError):
        _write(config, {CARDS: 5})


def test_a_path_from_the_old_settings_window_keeps_working(config, tmp_path):
    """以前是手填的绝对路径，不在肥鱼的目录里：照样是「我的图片」，改别的项不会把它冲掉。"""
    picture = str(_image(tmp_path / "old.png", 30, 20))
    config.set(BACKGROUND, picture)
    assert config.save()
    row = _row(config, BACKGROUND)
    assert row["value"] == picture and row["choices"][-1] == picture and row["labels"][-1] == "我的图片"
    _write(config, {CARDS: 50})
    assert config.get(BACKGROUND) == picture and Path(picture).is_file()
    Path(picture).unlink()
    assert _row(config, BACKGROUND)["labels"][-1] == "我的图片（文件找不到了）"


# ───────────────────────── 选图片 ─────────────────────────

def test_a_picked_image_is_copied_and_then_saved_like_any_other_choice(config, tmp_path):
    source = _image(tmp_path / "photo.jpg")
    out = _pick(config, str(source))
    assert out["state"] == "picked" and config.get(BACKGROUND) == "", "动作只给出值，存不存走改设置那条路"
    copy = Path(out["value"])
    assert copy.parent == Path(config.dir) / chat_background.FOLDER
    size = QImage(str(copy)).size()
    assert size.width() == chat_background.MAX_EDGE and size.width() == 2 * size.height(), "缩小、保持宽高比"
    assert _write(config, {BACKGROUND: out["value"]})["changed"] == [BACKGROUND]
    source.unlink()

    from pet.chat.themes import resolve_background_pixmap
    assert resolve_background_pixmap(Config(tmp_path / "cfg").get(BACKGROUND)) is not None, "原图删了也没事"


def test_see_through_parts_of_an_image_survive_the_copy(config, tmp_path):
    source = _image(tmp_path / "glass.png", 40, 40, "#00000000", QImage.Format.Format_ARGB32)
    assert QImage(_pick(config, str(source))["value"]).pixelColor(5, 5).alpha() == 0


def test_the_page_cannot_use_a_file_the_user_did_not_pick(config, tmp_path):
    with pytest.raises(api.SettingsError) as refused:
        _write(config, {BACKGROUND: str(_image(tmp_path / "other.png", 20, 20))})
    assert refused.value.detail["errors"] == [{"id": BACKGROUND, "code": "not_a_choice"}]


def test_cancelling_or_picking_something_else_changes_nothing(config, tmp_path):
    bogus = tmp_path / "notes.png"
    bogus.write_text("no", encoding="utf-8")
    assert _pick(config, "")["state"] == "cancelled" and _pick(config, str(bogus))["state"] == "unusable"
    assert not (Path(config.dir) / chat_background.FOLDER).exists()
    with pytest.raises(actions.ActionError):
        _pick(config, "", {"group": "island", "id": "icon"})


def test_an_older_copy_goes_but_the_users_own_file_never_does(config, tmp_path):
    own = _image(tmp_path / "mine.png", 30, 30)
    config.set(BACKGROUND, str(own))
    config.save()
    folder = Path(config.dir) / chat_background.FOLDER
    first = _pick(config, str(_image(tmp_path / "a.png", 30, 30, "#112233")))["value"]
    second = _pick(config, str(_image(tmp_path / "b.png", 30, 30, "#445566")))["value"]
    assert {p.name for p in folder.iterdir()} == {Path(second).name} and first != second
    assert own.is_file()


# ───────────────────────── 页面 ─────────────────────────

@pytest.fixture(scope="module")
def engine():
    from PySide6.QtQml import QJSEngine

    return QJSEngine()


@pytest.mark.parametrize("value, locked", [("", True), ("builtin:whale", False)])
def test_the_two_strengths_are_greyed_on_a_plain_background(engine, config, value, locked):
    config.set(BACKGROUND, value)
    desc = api.read(config, GROUP)
    html = _evaluate(engine, FAKE_DOM + render.bundle(("util.js", "form.js")) + f"""
        var host = document.getElementById('settings-form'); host.addEventListener = function () {{}};
        settingsForm(host, {json.dumps(render.page_strings(), ensure_ascii=False)}, null).show({json.dumps(desc, ensure_ascii=False)});
        return JSON.stringify({{html: host.innerHTML}});""")["html"]
    for key in (STRENGTH, CARDS):
        control = html.split(f'data-set="{key}"')[1].split(">")[0]
        assert ("disabled" in control) is locked, key
    assert "disabled" not in html.split(f'data-set="{NOTIFY}"')[1].split(">")[0]


@pytest.mark.parametrize("name", ["", "_working", "_cancelled", "_unusable", "_busy", "_failed"])
def test_the_pick_button_has_words_for_every_answer(name):
    assert render.page_strings()[f"form_pick_chat_background{name}"]


def test_it_is_a_card_inside_the_chat_tile():
    nodes = {node["id"]: node for node in sources.build(samples.facts())["nodes"]}
    card, chat = nodes["f_chat_look"], nodes["f_chat"]
    assert card["parent"] == "f_chat" and card["settings"] == GROUP and chat["folder"] is True and chat["settings"] == "chat_persona"
    assert not card.get("folder")


def test_the_card_says_which_background_and_whether_it_notifies():
    def facts(**cfg):
        read = features.read_all({**samples.all_on_config(), **cfg})
        node = next(n for n in sources.build({**samples.facts(), "features": read})["nodes"] if n["id"] == "f_chat_look")
        return dict(map(tuple, node["facts"]))

    plain, themed = facts(), facts(**{BACKGROUND: "builtin:furina", NOTIFY: False})
    assert plain["对话背景"] == "纯色背景" and plain["系统通知"] == "开"
    assert themed["对话背景"] == "内置主题" and themed["系统通知"] == "关"
    mine = facts(**{BACKGROUND: "D:/somewhere/private.png"})
    assert mine["对话背景"] == "我的图片" and "private" not in json.dumps(mine)


def test_turning_the_notifications_off_does_not_grey_the_whole_card():
    """背景一直在起作用，关掉系统通知只是其中一项，磁贴不能写成「未启用」。"""
    read = features.read_all({**samples.all_on_config(), NOTIFY: False})
    node = next(n for n in sources.build({**samples.facts(), "features": read})["nodes"] if n["id"] == "f_chat_look")
    assert read["chat_look"]["enabled"] is True and node["state"] != "off"


# ───────────────────────── 生效 ─────────────────────────

def test_an_open_chat_window_changes_when_the_settings_are_applied(config):
    from pet.chat.widgets import ChatWindow

    window = ChatWindow(config, "shenshen")
    try:
        assert window._bg_pixmap is None
        _write(config, {BACKGROUND: "builtin:whale", STRENGTH: 40})
        window.refresh_settings()                   # AppShell 的应用链对每个实例调它
        assert window._bg_pixmap is not None and window._bg_opacity == 0.4
    finally:
        window.close()


# ───────────────────────── 设置窗口只剩跳转 ─────────────────────────

@pytest.fixture
def dialog(config, monkeypatch):
    import pet.modern_settings_dialog as settings_mod

    monkeypatch.setattr(settings_mod.autostart_mod, "is_enabled", lambda: False)
    monkeypatch.setattr(settings_mod.autostart_mod, "set_enabled", lambda _on: None)
    made = settings_mod.ModernSettingsDialog(config, include_ai=True)
    yield made
    made.close()


def test_the_settings_window_only_points_to_the_page(dialog):
    from pet.settings_widgets import SettingRow

    row = dialog.findChild(SettingRow, "settingRow_chat_look_moved")
    assert row is not None and dialog.chat_look_open_panorama is not None
    aliases = row.property("searchAliases")
    assert all(word in aliases for word in ("背景", "不透明度", "系统通知"))
    for gone in ("chat_background", "chat_background_file", "chat_background_opacity", "modern_chat_card_opacity",
                 "system_notifications_enabled"):
        assert dialog.findChild(SettingRow, f"settingRow_{gone}") is None, gone


def test_saving_the_settings_window_keeps_what_the_page_changed(dialog, config):
    """设置窗口开着时页面改了这几项：窗口保存（先重读再写自己的）不能把它们盖回去。"""
    other = Config(Path(config.dir).parent)
    mine = {BACKGROUND: "builtin:furina", STRENGTH: 55, CARDS: 66, NOTIFY: False}
    _write(other, mine)
    dialog._save_only()
    saved = Config(Path(config.dir).parent)
    assert {key: saved.get(key) for key in KEYS} == mine
