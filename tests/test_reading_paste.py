# -*- coding: utf-8 -*-
"""「长文转语音」小窗：贴进来的字经 ``ReadingService.start_text`` 切段合成；窗口记住上次的目录和模型。

合成一律是假函数，不调 MiniMax、不读钥匙串。
"""
from __future__ import annotations

import time
from datetime import datetime
from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication, QWidget

from pet import folder_picker, i18n, minimax_tts, reading
from pet import tts_settings as ts
from pet.config import Config
from pet.reading_service import ReadingService
from pet.panorama import reading_page

app = QApplication.instance() or QApplication([])
KEY = "sk-api-secret-0000000000ABCD"
NOW = datetime(2026, 12, 19, 21, 0)


@pytest.fixture(autouse=True)
def _chinese():
    i18n.set_language("zh")
    yield
    i18n.set_language("zh")


def _wait(predicate, budget=15.0):
    deadline = time.monotonic() + budget
    while not predicate() and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.01)
    return predicate()


@pytest.fixture
def setup(tmp_path):
    out = tmp_path / "audio"
    out.mkdir()
    config = Config(base=tmp_path / "cfg")
    config.set(ts.CONFIG_KEY, {"reading_dir": str(out), "minimax_voice": "voice-a"})
    calls: list[dict] = []

    def synth(text, **kwargs):
        calls.append({"text": text, **kwargs})
        return f"<mp3:{len(calls)}>".encode()

    service = ReadingService(config, synth=synth, key=lambda: KEY, spawn=lambda job: job())
    yield service, config, calls, out
    service.stop()


def test_a_long_paste_is_split_and_joined_into_one_file_with_the_chosen_model(setup):
    service, _config, calls, out = setup
    text = "这是一句话。" * 2000                       # 计费字符两万多：要切成几段
    results = []
    service.finished.connect(lambda result, _manual: results.append(result))

    assert service.start_text(text, model="speech-2.6-turbo", folder=str(out), name="长文", confirmed=True) == {"state": "started"}
    assert _wait(lambda: results)

    result = results[0]
    assert (result.ok, result.source, result.model) == (True, "paste", "speech-2.6-turbo")
    assert len(calls) == result.chunks >= 3
    assert all(call["model"] == "speech-2.6-turbo" and reading.billed_chars(call["text"]) <= reading.CHUNK_BILLED for call in calls)
    assert Path(result.path) == out / "长文.mp3"
    assert Path(result.path).read_bytes() == b"".join(f"<mp3:{i}>".encode() for i in range(1, len(calls) + 1))


def test_it_never_overwrites_and_never_creates_the_folder(setup):
    service, _config, calls, out = setup
    (out / "a.mp3").write_bytes(b"keep")
    assert service.start_text("你好。", model="speech-2.8-hd", folder=str(out), name="a")["state"] == "started"
    assert _wait(lambda: (out / "a (2).mp3").is_file())
    assert (out / "a.mp3").read_bytes() == b"keep"

    assert service.start_text("你好。", model="speech-2.8-hd", folder=str(out / "nope"), name="a") == {"state": "missing"}
    assert not (out / "nope").exists()
    assert service.start_text("  \n ", model="speech-2.8-hd", folder=str(out), name="a") == {"state": "empty"}
    assert len(calls) == 1


def _action(service, **kwargs):
    return reading_page.action(lambda: service, now=lambda: NOW, **kwargs)


def _page(service, config):
    build = reading_page.provider(lambda: service, config, lambda work: work(), key=lambda: KEY, paste=True)
    return build()["paste"]


def _paste(folder, text, **extra):
    return {"op": "start", "source": "paste", "text": text, "model": "speech-2.6-turbo", "folder": str(folder), "name": "", **extra}


def test_an_expensive_paste_asks_first_and_no_means_nothing_is_sent(setup):
    service, _config, calls, out = setup
    answer = _action(service)(_paste(out, "字" * 4000))          # 8000 计费字符，超过 $0.20
    assert answer["state"] == "needs_confirm" and "$" in answer["confirm"]
    assert calls == [] and list(out.iterdir()) == []


def test_the_page_starts_a_paste_remembers_the_choice_and_says_where_it_saved(setup, tmp_path):
    service, config, _calls, _out = setup
    other = tmp_path / "other"
    other.mkdir()
    opened = []
    action = _action(service, open_folder=opened.append)
    assert action({"op": "open_folder"})["state"] == "missing"

    assert action(_paste(other, "# 第一章\n\n很久以前。"))["state"] == "started"
    assert _wait(lambda: not service.busy)
    saved = other / "第一章 12-19.mp3"
    block = _page(service, config)
    assert saved.is_file() and str(saved) in block["result"] and block["can_open"] and not block["bad"]
    assert action({"op": "open_folder", "path": "C:\\Windows"})["state"] == "opened"
    assert opened == [str(other)], "开哪个文件夹由服务定，页面送来的路径不认"

    settings = ts.normalize(config.get(ts.CONFIG_KEY))
    assert (settings["paste_dir"], settings["paste_model"]) == (str(other), "speech-2.6-turbo")
    assert settings["minimax_model"] == "speech-2.8-turbo", "页面上选的模型不改肥鱼自己出声用的那个"
    assert (block["folder"], block["model"]) == (str(other), "speech-2.6-turbo")


def test_a_paste_can_carry_its_own_voice_and_the_page_remembers_it(setup):
    service, config, calls, out = setup
    action = _action(service)
    assert _page(service, config)["voice"]["value"] == ""
    assert action(_paste(out, "你好。", voice="Chinese (Mandarin)_Radio_Host"))["state"] == "started"
    assert _page(service, config)["voice"]["value"] == "Chinese (Mandarin)_Radio_Host"
    assert action(_paste(out, "你好。", voice=""))["state"] == "started"
    assert _page(service, config)["voice"]["value"] == "", "选回「跟设置一样」也要记住"
    assert [call["voice_id"] for call in calls] == ["Chinese (Mandarin)_Radio_Host", "voice-a"]
    assert ts.normalize(config.get(ts.CONFIG_KEY))["minimax_voice"] == "voice-a"


def test_the_paste_page_never_forgets_what_the_reading_page_handed_out(setup, monkeypatch):
    """两张页共用一个服务：贴字那张不清点收件箱，也不许把朗读页发出去的标识表冲掉。"""
    service, config, _calls, out = setup
    service.adopt({}, {"l-one": out / "one.mp3"})
    monkeypatch.setattr(reading, "inbox_files", lambda *_a: (_ for _ in ()).throw(AssertionError("不该读收件箱")))
    data = reading_page.provider(lambda: service, config, lambda work: work(), key=lambda: KEY, paste=True)()
    assert data["title"] == "长文转语音" and data["lists"] is False and data["settings_focus"] == "tts"
    assert service.audio_path("l-one") == out / "one.mp3"


def test_a_paste_that_cannot_start_says_why_and_nothing_is_remembered(setup, tmp_path):
    service, config, calls, _out = setup
    answer = _action(service)(_paste(tmp_path / "nope", "你好。"))
    assert answer["state"] == "missing" and "没有这个文件夹" in answer["message"]
    assert not calls and not ts.normalize(config.get(ts.CONFIG_KEY))["paste_dir"]


def test_the_stats_line_counts_parts_and_cost(setup):
    service, _config, _calls, _out = setup
    answer = _action(service)({"op": "measure", "text": "这是一句话。" * 2000, "model": "speech-2.8-hd"})
    assert "段" in answer["stats"] and "22000" in answer["stats"], "2000 句：汉字 10000 个算两个，句号 2000 个算一个"


def test_choosing_a_folder_answers_at_once_and_the_pick_reaches_the_page(setup, tmp_path):
    service, config, _calls, _out = setup
    other = tmp_path / "picked"
    other.mkdir()
    seen, changed = [], []

    def choose(parent, _title, start):
        assert isinstance(parent, QWidget)
        seen.append(start)
        return str(other)

    service.changed.connect(lambda: changed.append(True))
    action = _action(service, choose_folder=lambda start: folder_picker.ask_folder("选", start, service.folder_picked, choose=choose))
    before = _page(service, config)["picked"]
    assert action({"op": "browse", "folder": "D:\\old"}) == {"op": "browse", "state": "opened"}
    assert seen == [], "对话框还没弹：请求先回去"
    assert _wait(lambda: changed)
    block = _page(service, config)
    assert seen == ["D:\\old"] and block["folder"] == str(other) and block["picked"] == before + 1


def test_the_bill_uses_what_minimax_reports_and_progress_shows_while_generating(setup, tmp_path):
    out = setup[3]
    config = setup[1]
    held, seen = [], []

    def synth(text, **_kwargs):
        audio = minimax_tts.Audio(b"mp3")
        audio.billed = 1000
        return audio

    service = ReadingService(config, synth=synth, key=lambda: KEY, spawn=held.append)
    try:
        assert _action(service)(_paste(out, "这是一句话。" * 2000, confirmed=True))["state"] == "started"
        block = _page(service, config)
        assert block["progress"] == {"done": 0, "total": 3, "text": "已完成 0/3 段"} and not block["bill"]
        service.changed.connect(lambda: seen.append((_page(service, config)["progress"] or {}).get("text")))
        held[0]()
        assert _wait(lambda: not service.busy)
        assert [text for text in seen if text] == ["已完成 1/3 段", "已完成 2/3 段", "已完成 3/3 段"]
        block = _page(service, config)
        assert block["progress"] is None
        assert "3,000" in block["bill"] and "$0.18" in block["bill"] and "22,000" in block["bill"] and "$1.32" in block["bill"]
    finally:
        service.stop()


def test_without_a_reported_count_the_bill_says_it_is_an_estimate():
    text = reading_page.bill_text({"chunks": 2, "billed": 1000, "actual": 0, "model": "speech-2.8-hd"})
    assert "没回实际计费字符" in text and "$0.10" in text
    assert reading_page.bill_text({"chunks": 0, "billed": 0}) == ""


def test_the_default_name_is_the_first_line_and_the_date():
    assert reading_page.default_name("\n\n## 读书笔记：习惯。\n正文", NOW) == "读书笔记：习惯 12-19"
    assert reading_page.default_name("```\ncode only\n```", NOW).endswith(" 12-19")
    assert len(reading_page.default_name("长" * 500, NOW)) == 36
    assert set(minimax_tts.MODELS) == set(reading.USD_PER_MILLION), "每个能选的模型都要有价钱"
