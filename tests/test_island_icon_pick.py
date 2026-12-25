# -*- coding: utf-8 -*-
"""给灵动岛换图标：页面上点「选图片…」，肥鱼弹系统的选文件对话框（2026-10-20 要的，2026-12-22 从设置窗口搬到配置全景）。

守住原来就有的几条：选中的图缩到最长边 128、存成 PNG、复制进肥鱼自己的配置目录（原图删了也没事）；不用的旧副本清掉；
选的不是图就不换并说一句；取消不改；「打开文件夹」没选过图也能打开。另外守搬家带来的：页面拿到的是一个**待存的值**，
照常走改设置那条路存；页面自己编一个路径交上来不收。
"""
from __future__ import annotations

import os
import threading

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from pathlib import Path

import pytest
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication

from pet import folder_picker, i18n, island_icon, settings_audit
from pet.config import Config
from pet.panorama import actions
from pet.panorama import settings_api as api

app = QApplication.instance() or QApplication([])
BODY = {"group": "island", "id": "icon", "value": "auto"}


@pytest.fixture(autouse=True)
def _clean():
    i18n.set_language("zh")
    island_icon.forget()
    yield
    island_icon.forget()
    i18n.set_language("zh")


def _image(path: Path, width=1000, height=600, color="#ff3366") -> Path:
    image = QImage(width, height, QImage.Format.Format_ARGB32)
    image.fill(QColor(color))
    assert image.save(str(path))
    return path


def _pick(config, chosen: str, asked: list | None = None, body=BODY) -> dict:
    """点一下「选图片…」，假装用户在系统对话框里选了 ``chosen``（空串 = 取消）。"""
    def ask(title, start, name_filter, done):
        if asked is not None:
            asked.append({"title": title, "start": start, "filter": name_filter})
        done(chosen)
        return True

    return actions.pick_island_icon(lambda: config, lambda work: work(), ask)(body)


def _write(config, value: str) -> dict:
    return api.write(config, "island", {"base": api.read(config, "island")["version"], "changes": {"icon": value}},
                     audit=settings_audit.AuditLog(Path(config.dir) / "settings-audit.jsonl"))


def _icon_row(config) -> dict:
    return next(row for row in api.read(config, "island")["settings"] if row["id"] == "icon")


def test_picking_the_same_image_again_repairs_a_half_written_copy(tmp_path):
    """写副本写到一半断电：文件名是内容哈希，再挑同一张图不能认下那个坏文件。"""
    config, photo = Config(tmp_path / "cfg"), str(_image(tmp_path / "my-photo.jpg"))
    stored = Path(_pick(config, photo)["value"][len("img:"):])
    whole = stored.read_bytes()
    stored.write_bytes(whole[:20])
    assert _pick(config, photo)["value"] == f"img:{stored}"
    assert stored.read_bytes() == whole
    assert [p.name for p in stored.parent.iterdir()] == [stored.name]


def test_picking_an_image_stores_a_small_copy_and_the_page_can_save_it(tmp_path):
    asked: list = []
    config = Config(tmp_path / "cfg")
    out = _pick(config, str(_image(tmp_path / "my-photo.jpg")), asked)
    assert out["state"] == "picked" and out["value"].startswith("img:")
    assert len(asked) == 1 and asked[0]["title"] == "选择灵动岛图标"
    assert "*.png" in asked[0]["filter"] and "*.jpg" in asked[0]["filter"] and Path(asked[0]["start"]).is_dir()
    stored = Path(out["value"][len("img:"):])
    assert stored.parent == Path(config.dir) / island_icon.ICON_DIR and stored.suffix == ".png"
    copy = QImage(str(stored))
    assert max(copy.width(), copy.height()) == island_icon.MAX_EDGE and copy.width() > copy.height(), "缩小、保持宽高比"
    assert config.get("dynamic_island")["icon"] == "auto", "动作只给出值，存不存走改设置那条路"

    assert _write(config, out["value"])["changed"] == ["icon"]
    assert Config(tmp_path / "cfg").get("dynamic_island")["icon"] == out["value"]
    row = _icon_row(config)
    assert row["choices"] == ["auto", out["value"]] and row["labels"] == ["鱼本体头像（默认）", "我的图片"]


def test_the_island_still_shows_the_icon_after_the_original_is_deleted(tmp_path):
    from pet.dynamic_island import DynamicIsland

    source = _image(tmp_path / "gone-later.png", 64, 64)
    config = Config(tmp_path / "cfg")
    _write(config, _pick(config, str(source))["value"])
    source.unlink()
    island = DynamicIsland(config)
    try:
        pixmap = island._icon_pixmap()
        assert pixmap is not None and pixmap.toImage().pixelColor(32, 32).name() == "#ff3366"
    finally:
        island.deleteLater()
        app.processEvents()


def test_the_page_cannot_point_the_icon_at_a_file_the_user_did_not_pick(tmp_path):
    config = Config(tmp_path / "cfg")
    other = _image(tmp_path / "other.png", 20, 20)
    with pytest.raises(api.SettingsError) as refused:
        _write(config, f"img:{other}")
    assert refused.value.detail["errors"] == [{"id": "icon", "code": "not_a_choice"}]


def test_cancelling_changes_nothing(tmp_path):
    config = Config(tmp_path / "cfg")
    assert _pick(config, "") == {"group": "island", "id": "icon", "state": "cancelled"}
    assert not (Path(config.dir) / island_icon.ICON_DIR).exists() and _icon_row(config)["choices"] == ["auto"]


def test_a_file_that_is_not_an_image_is_refused(tmp_path):
    bogus = tmp_path / "notes.png"
    bogus.write_text("not really a png", encoding="utf-8")
    config = Config(tmp_path / "cfg")
    assert _pick(config, str(bogus))["state"] == "unusable" and _icon_row(config)["choices"] == ["auto"]


def test_old_copies_are_cleaned_but_never_the_one_in_use(tmp_path):
    config = Config(tmp_path / "cfg")
    folder = Path(config.dir) / island_icon.ICON_DIR
    first = _pick(config, str(_image(tmp_path / "a.png", 50, 50, "#112233")))["value"]
    _write(config, first)
    second = _pick(config, str(_image(tmp_path / "b.png", 50, 50, "#445566")))["value"]
    assert {p.name for p in folder.glob("*.png")} == {Path(first[4:]).name, Path(second[4:]).name}, "还没存上：在用的那张不能删"
    _write(config, second)
    third = _pick(config, str(_image(tmp_path / "c.png", 50, 50, "#778899")))["value"]
    assert {p.name for p in folder.glob("*.png")} == {Path(second[4:]).name, Path(third[4:]).name}


def test_a_missing_copy_and_an_old_emoji_stay_until_the_user_changes_them(tmp_path):
    config = Config(tmp_path / "cfg")
    for value, words in ((f"img:{tmp_path / 'gone.png'}", "我的图片（文件找不到了）"), ("🐳", "表情图标（旧设置）")):
        config.set("dynamic_island", {**config.get("dynamic_island"), "icon": value})
        assert config.save()
        row = _icon_row(config)
        assert row["value"] == value and row["choices"] == ["auto", value] and row["labels"][-1] == words
        api.write(config, "island", {"base": api.read(config, "island")["version"], "changes": {"show_status": False}},
                  audit=settings_audit.AuditLog(tmp_path / "a.jsonl"))
        assert config.get("dynamic_island")["icon"] == value
        config.set("dynamic_island", {**config.get("dynamic_island"), "show_status": True})
        config.save()
    assert _write(config, "auto")["changed"] == ["icon"], "选回默认"


@pytest.mark.parametrize("body", [None, {}, {"group": "island", "id": "style"}, {"group": "tts", "id": "icon"}])
def test_only_the_icon_item_may_ask_for_the_dialog(tmp_path, body):
    config, asked = Config(tmp_path / "cfg"), []
    with pytest.raises(actions.ActionError) as refused:
        _pick(config, "", asked, body)
    assert refused.value.code == "bad_setting" and asked == []


def test_a_second_click_while_the_dialog_is_open_says_so_and_waiting_ends_by_itself(tmp_path):
    config = Config(tmp_path / "cfg")
    busy = actions.pick_island_icon(lambda: config, lambda work: work(), lambda *_a: False)
    assert busy(BODY)["state"] == "busy" and busy.off_gui is True, "等人挑图时不能占着界面线程"
    never = actions.pick_island_icon(lambda: config, lambda work: work(), lambda *_a: True, wait_s=0.01)
    assert never(BODY)["state"] == "cancelled"


def test_the_open_folder_button_works_before_any_icon_was_picked(tmp_path):
    config, opened = Config(tmp_path / "cfg"), []
    run = actions.open_island_icons(lambda: config, opened.append)
    assert run(BODY)["state"] == "opened"
    folder = Path(config.dir) / island_icon.ICON_DIR
    assert opened == [str(folder)] and folder.is_dir()


# ───────────────────────── 系统对话框 ─────────────────────────

def _ask_file(chosen):
    got, seen = [], []

    def choose(host, title, start, name_filter):
        seen.append((title, start, name_filter, host.isVisible()))
        assert folder_picker.ask_file("再开一个", "", "*", got.append) is False, "一次只开一个"
        if isinstance(chosen, Exception):
            raise chosen
        return chosen, ""

    assert folder_picker.ask_file("选一张", "C:/pics", "Images (*.png)", got.append, choose=choose) is True
    assert got == [], "马上返回，不等人挑"
    app.processEvents()
    return got, seen


@pytest.mark.parametrize("chosen, answer", [("C:/pics/a.png", str(Path("C:/pics/a.png"))), ("", ""), (RuntimeError("x"), "")])
def test_the_file_dialog_always_answers_exactly_once(chosen, answer):
    got, seen = _ask_file(chosen)
    assert got == [answer] and seen == [("选一张", "C:/pics", "Images (*.png)", True)], "取消、出错也要回话：有请求在等"


def test_the_answer_reaches_a_request_waiting_on_another_thread(tmp_path):
    config, results = Config(tmp_path / "cfg"), []
    source = _image(tmp_path / "p.png", 40, 40)
    asked = threading.Event()
    box: list = []

    def ask(_title, _start, _filter, done):
        box.append(done)
        asked.set()
        return True

    run = actions.pick_island_icon(lambda: config, lambda work: work(), ask)
    worker = threading.Thread(target=lambda: results.append(run(BODY)), daemon=True)
    worker.start()
    assert asked.wait(20)
    assert results == []
    box[0](str(source))
    worker.join(20)
    assert results and results[0]["state"] == "picked"
