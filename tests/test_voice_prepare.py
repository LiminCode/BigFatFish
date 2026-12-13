# -*- coding: utf-8 -*-
"""语音通道的「先备好、到用时立即出声」：``VoiceChimeService.prepare()`` 与 ``speak_if_ready()``。

给「下一个在等的对话」用：那一句要在一秒内出声，现合成来不及（一句要一秒多），所以对话一开始等就先把音频
备进缓存；到用时缓存里有就播，没有就不出声（调用方只出气泡）。合成线程换成替身，不联网。
"""

from __future__ import annotations

import pytest
from PySide6.QtWidgets import QApplication

from pet import voice_chime_service as svc_mod
from pet.config import Config

app = QApplication.instance() or QApplication([])
SENTENCE = "改登录，等你回复"


class _Win:
    def __init__(self):
        self.bubbles: list[str] = []

    def show_bubble(self, text, timeout=None):
        self.bubbles.append(text)

    def isVisible(self):
        return True


class _App:
    def __init__(self, config):
        self.config = config
        self.win = _Win()


class _WorkerSpy:
    made: list["_WorkerSpy"] = []

    def __init__(self, text, voice, rate, pitch, out_path, on_done, backend=None):
        self.text, self.out_path, self.on_done, self.backend = text, out_path, on_done, backend
        _WorkerSpy.made.append(self)

    def start(self):
        pass

    def finish(self, *, error="", path=None):
        target = path or self.out_path
        if not error:
            target.write_bytes(b"audio")
        self.on_done(str(target), self.text, error)
        app.processEvents()


@pytest.fixture
def service(tmp_path, monkeypatch):
    _WorkerSpy.made = []
    cfg = Config(base=tmp_path)
    monkeypatch.setattr(svc_mod, "_TTSWorker", _WorkerSpy)
    monkeypatch.setattr(svc_mod, "_EDGE_TTS_AVAILABLE", True)
    service = svc_mod.VoiceChimeService(_App(cfg))
    service.cfg = cfg
    service.apply_config()
    service.played = []
    monkeypatch.setattr(service, "_play_only", lambda path: service.played.append(path) or True)
    yield service
    service.stop()


def test_prepare_synthesizes_into_the_cache_without_making_a_sound(service):
    assert service.speak_if_ready(SENTENCE) is False, "还没备"
    assert _WorkerSpy.made == [], "没备好时不现合成：来不及，调用方只出气泡"

    assert service.prepare(SENTENCE) is True
    (worker,) = _WorkerSpy.made
    assert worker.text == SENTENCE
    assert service.speak_if_ready(SENTENCE) is False, "还在合成"

    worker.finish()
    assert service.played == [] and service._app.win.bubbles == [], "备好了也不出声、不冒泡"

    assert service.speak_if_ready(SENTENCE) is True
    assert service.played == [str(worker.out_path)]


def test_prepare_is_free_when_the_sentence_is_already_cached_and_refuses_while_busy(service):
    assert service.prepare(SENTENCE) is True
    assert service.prepare("另一句") is False, "正在合成上一句：这次不接，调用方过一会儿再问"
    _WorkerSpy.made[0].finish()

    assert service.prepare(SENTENCE) is True
    assert len(_WorkerSpy.made) == 1, "缓存里有了，不再合成"
    assert service.prepare("") is False


def test_a_failed_preparation_stays_quiet_and_can_be_retried(service):
    assert service.prepare(SENTENCE) is True
    _WorkerSpy.made[0].finish(error="NoAudioReceived")
    assert service._app.win.bubbles == [] and service.played == [], "备不成不打扰人：到用时不出声就是了"
    assert service.speak_if_ready(SENTENCE) is False

    assert service.prepare(SENTENCE) is True and len(_WorkerSpy.made) == 2


def test_speak_if_ready_does_not_talk_over_something_already_playing(service, monkeypatch):
    service.prepare(SENTENCE)
    _WorkerSpy.made[0].finish()
    monkeypatch.setattr(service, "_player_busy", lambda: True)
    assert service.speak_if_ready(SENTENCE) is False and service.played == []


def test_with_the_paid_source_selected_the_fallback_recording_still_counts_as_ready(service):
    """选了 MiniMax 而那次合成退回了 edge-tts：音频在 edge-tts 的缓存位里，照样算备好。"""
    service.cfg.set("tts", {"provider": "minimax"})
    service.apply_config()
    assert service.prepare(SENTENCE) is True
    worker = _WorkerSpy.made[0]
    assert worker.backend is not None
    worker.finish(path=worker.backend["fallback_path"])

    assert service.speak_if_ready(SENTENCE) is True
    assert service.played == [str(worker.backend["fallback_path"])]
    assert service.prepare(SENTENCE) is True and len(_WorkerSpy.made) == 1, "已经有一份能播的，不为它再合成"
