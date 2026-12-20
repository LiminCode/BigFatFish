# -*- coding: utf-8 -*-
"""「长文转语音」小窗：贴进来的字经 ``ReadingService.start_text`` 切段合成；窗口记住上次的目录和模型。

合成一律是假函数，不调 MiniMax、不读钥匙串。
"""
from __future__ import annotations

import time
from datetime import datetime
from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication

from pet import i18n, minimax_tts, reading
from pet import tts_settings as ts
from pet.config import Config
from pet.reading_service import ReadingService
from pet.reading_window import ReadingPasteWindow, default_name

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


def _window(service, config, **kwargs):
    kwargs.setdefault("ask", lambda _title, _question: True)
    return ReadingPasteWindow(config, service, now=lambda: NOW, **kwargs)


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


def test_an_expensive_paste_asks_first_and_no_means_nothing_is_sent(setup):
    service, config, calls, out = setup
    asked = []
    window = _window(service, config, ask=lambda _title, question: asked.append(question) or False)
    window.text_edit.setPlainText("字" * 4000)          # 8000 计费字符，超过 $0.20
    window.start()
    assert asked and "$" in asked[0]
    assert calls == [] and list(out.iterdir()) == []


def test_the_window_remembers_the_folder_and_model_and_reports_where_it_saved(setup, tmp_path):
    service, config, _calls, _out = setup
    other = tmp_path / "other"
    other.mkdir()
    opened = []
    window = _window(service, config, choose_folder=lambda _start: str(other), open_folder=opened.append)
    window.browse_btn.click()
    window.model_buttons["speech-2.6-turbo"].click()
    window.text_edit.setPlainText("# 第一章\n\n很久以前。")
    window.start()
    assert _wait(window.open_btn.isEnabled)

    saved = other / "第一章 12-19.mp3"
    assert saved.is_file() and str(saved) in window.status_label.text()
    window.open_btn.click()
    assert opened == [str(other)]

    settings = ts.normalize(config.get(ts.CONFIG_KEY))
    assert (settings["paste_dir"], settings["paste_model"]) == (str(other), "speech-2.6-turbo")
    assert settings["minimax_model"] == "speech-2.8-turbo", "窗口里选的模型不改肥鱼自己出声用的那个"
    reopened = _window(service, config)
    assert reopened.folder_edit.text() == str(other) and reopened.model() == "speech-2.6-turbo"


def test_the_stats_line_counts_parts_and_cost(setup):
    service, config, _calls, _out = setup
    window = _window(service, config)
    window.text_edit.setPlainText("这是一句话。" * 2000)
    assert _wait(lambda: "段" in window.stats_label.text() and "24000" in window.stats_label.text())


def test_the_default_name_is_the_first_line_and_the_date():
    assert default_name("\n\n## 读书笔记：习惯。\n正文", NOW) == "读书笔记：习惯 12-19"
    assert default_name("```\ncode only\n```", NOW).endswith(" 12-19")
    assert len(default_name("长" * 500, NOW)) == 36
    assert set(minimax_tts.MODELS) == set(reading.USD_PER_MILLION), "每个能选的模型都要有价钱"
