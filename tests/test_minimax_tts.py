# -*- coding: utf-8 -*-
"""MiniMax 语音合成：HTTP 客户端（pet/minimax_tts.py）、语音来源的设置（pet/tts_settings.py），
以及语音通道按来源选后端、失败退回 edge-tts 的那一段（pet/voice_chime_service.py）。

网络全部替身：客户端在 ``_post_json`` 这一缝上换；通道在 ``_TTSWorker`` 上换。密钥只从钥匙串读，
测试里换掉 ``minimax_tts.api_key``——真钥匙串一次都不碰。
"""

from __future__ import annotations

import json
from datetime import datetime

import pytest
from PySide6.QtWidgets import QApplication

from pet import minimax_tts as mm
from pet import tts_settings as ts
from pet import voice_chime_service as svc_mod
from pet.config import Config
from pet.voice_chime import cache_key

app = QApplication.instance() or QApplication([])

KEY = "sk-api-test-0000000000"
MP3 = b"ID3\x03fake-mp3-bytes"


def _ok(audio: bytes = MP3, chars: int = 16) -> dict:
    return {"data": {"audio": audio.hex(), "status": 2},
            "extra_info": {"audio_length": 1200, "usage_characters": chars, "audio_format": "mp3"},
            "base_resp": {"status_code": 0, "status_msg": "success"}}


def _fail(code: int, msg: str) -> dict:
    return {"data": None, "base_resp": {"status_code": code, "status_msg": msg}}


# ---------------------------------------------------------------- 客户端

def test_synthesize_posts_one_request_and_returns_the_decoded_audio(monkeypatch):
    calls = []

    def fake_post(url, payload, api_key, timeout):
        calls.append((url, payload, api_key, timeout))
        return _ok()

    monkeypatch.setattr(mm, "_post_json", fake_post)

    audio = mm.synthesize("改登录，等你回复", api_key=KEY, model="speech-2.8-hd", voice_id="Chinese (Mandarin)_Gentleman",
                          speed=1.2)

    assert audio == MP3 and audio.billed == 16, "服务回的计费字符跟着音频走"
    ((url, payload, api_key, timeout),) = calls
    assert url == "https://api.minimax.io/v1/t2a_v2" and api_key == KEY and timeout > 0
    assert payload["model"] == "speech-2.8-hd" and payload["text"] == "改登录，等你回复"
    assert payload["stream"] is False and payload["output_format"] == "hex"
    assert payload["voice_setting"] == {"voice_id": "Chinese (Mandarin)_Gentleman", "speed": 1.2, "vol": 1, "pitch": 0}
    assert payload["audio_setting"]["format"] == "mp3", "缓存和播放器都按 mp3 来"
    assert payload["audio_setting"]["bitrate"] == 128000, "不说码率就是原来的 128 kbps"
    assert KEY not in json.dumps(payload), "密钥只在请求头里"


def test_the_bitrate_can_be_lowered_for_long_material(monkeypatch):
    payloads = []
    monkeypatch.setattr(mm, "_post_json", lambda url, payload, api_key, timeout: payloads.append(payload) or _ok())
    mm.synthesize("一章书", api_key=KEY, bitrate=64000)
    assert payloads[0]["audio_setting"] == {"sample_rate": 32000, "bitrate": 64000, "format": "mp3", "channel": 1}


def test_the_china_platform_is_a_different_host(monkeypatch):
    urls = []
    monkeypatch.setattr(mm, "_post_json", lambda url, payload, api_key, timeout: urls.append(url) or _ok())
    mm.synthesize("你好", api_key=KEY, region="china")
    mm.synthesize("你好", api_key=KEY, region="nowhere")
    assert urls == ["https://api.minimax.cn/v1/t2a_v2", "https://api.minimax.io/v1/t2a_v2"], "认不出的区域按国际站"


@pytest.mark.parametrize("response, code", [
    (_fail(1008, "insufficient balance"), 1008),
    (_fail(2049, "invalid api key"), 2049),
    ({"data": {"audio": ""}, "base_resp": {"status_code": 0, "status_msg": "success"}}, 0),   # 说成功但没给音频
    ({"data": None, "base_resp": {"status_code": 0}}, 0),
    ({}, 0),
])
def test_a_refusal_or_an_empty_answer_raises_with_the_services_code(monkeypatch, response, code):
    monkeypatch.setattr(mm, "_post_json", lambda *a: response)
    with pytest.raises(mm.MiniMaxError) as caught:
        mm.synthesize("你好", api_key=KEY)
    assert caught.value.code == code
    assert KEY not in str(caught.value)


def test_no_key_or_no_text_never_reaches_the_network(monkeypatch):
    def boom(*a):
        raise AssertionError("不该发请求")

    monkeypatch.setattr(mm, "_post_json", boom)
    with pytest.raises(mm.MiniMaxError) as caught:
        mm.synthesize("你好", api_key="")
    assert caught.value.code == mm.NO_KEY
    with pytest.raises(mm.MiniMaxError):
        mm.synthesize("   ", api_key=KEY)
    with pytest.raises(mm.MiniMaxError):
        mm.synthesize("长" * (mm.TEXT_LIMIT + 1), api_key=KEY)


def test_a_network_failure_is_reported_without_the_key(monkeypatch):
    import urllib.error

    def fake_urlopen(request, timeout=0, context=None):
        assert request.get_header("Authorization") == f"Bearer {KEY}"
        raise urllib.error.URLError("getaddrinfo failed")

    monkeypatch.setattr(mm.urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(mm.MiniMaxError) as caught:
        mm.synthesize("你好", api_key=KEY)
    assert caught.value.code == mm.NETWORK and KEY not in str(caught.value)


@pytest.mark.parametrize("status, body, code", [
    (401, b'{"error": "unauthorized"}', 401),
    (404, b"", 404),
    (502, b'{"message": "bad gateway"}', mm.NETWORK),
    (400, b'{"base_resp": {"status_code": 2013, "status_msg": "invalid params"}}', 2013),
])
def test_an_http_error_keeps_its_status(monkeypatch, status, body, code):
    """响应体里没有服务自己的错误码时，报 HTTP 状态，而不是「没有返回音频」。5xx 是对面一时不通，算网络问题。"""
    import io
    import urllib.error

    def fake_urlopen(request, timeout=0, context=None):
        raise urllib.error.HTTPError(request.full_url, status, "", {}, io.BytesIO(body))

    monkeypatch.setattr(mm.urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(mm.MiniMaxError) as caught:
        mm.synthesize("你好", api_key=KEY)
    assert caught.value.code == code
    assert code == 2013 or f"HTTP {status}" in str(caught.value)


def test_speed_follows_the_shared_rate_setting_within_the_services_range():
    assert mm.speed_from_rate(0) == 1.0
    assert mm.speed_from_rate(20) == 1.2 and mm.speed_from_rate(-30) == 0.7
    assert mm.speed_from_rate(100) == 2.0 and mm.speed_from_rate(-100) == 0.5, "服务只收 0.5 到 2"
    assert mm.speed_from_rate("abc") == 1.0


def test_the_key_comes_from_the_keychain_account_and_nowhere_else(monkeypatch):
    seen = []

    class Store:
        def get(self, ref):
            seen.append(ref)
            return KEY

    monkeypatch.setattr("pet.chat.models.SecretStore", Store)
    assert mm.api_key() == KEY and seen == ["connector/minimax"]


# ---------------------------------------------------------------- 设置

def test_settings_default_to_the_free_source_and_survive_garbage():
    assert ts.normalize(None) == {"provider": "edge", "minimax_model": "speech-2.8-turbo",
                                  "minimax_voice": "Chinese (Mandarin)_Warm_Bestie", "minimax_region": "global",
                                  "reading_dir": "D:\\Reading", "reading_cache_mb": 300, "reading_warn_gb": 5,
                                  "edge_voice": "zh-CN-XiaoxiaoNeural", "rate": 0, "pitch": 0, "volume": 80,
                                  "paste_dir": "", "paste_model": "", "paste_voice": "", "inbox_voice": ""}
    assert ts.normalize("junk") == ts.normalize(None)
    dirty = ts.normalize({"provider": "google", "minimax_model": "gpt", "minimax_voice": "  ", "minimax_region": 7})
    assert dirty == ts.normalize(None)
    kept = ts.normalize({"provider": "minimax", "minimax_model": "speech-2.8-hd",
                         "minimax_voice": " my-cloned-voice ", "minimax_region": "china", "api_key": KEY})
    assert kept == {"provider": "minimax", "minimax_model": "speech-2.8-hd", "minimax_voice": "my-cloned-voice",
                    "minimax_region": "china", "reading_dir": "D:\\Reading", "reading_cache_mb": 300,
                    "reading_warn_gb": 5, "edge_voice": "zh-CN-XiaoxiaoNeural", "rate": 0, "pitch": 0,
                    "volume": 80, "paste_dir": "", "paste_model": "", "paste_voice": "", "inbox_voice": ""}, "不认识的键（尤其是密钥）不留"


def test_the_reading_settings_are_clamped_and_never_touch_the_disk(monkeypatch):
    """朗读目录、缓存上限、提醒线：归一化是纯的（不看盘符在不在），数字夹在范围里，认不出的退回默认。"""
    import os

    def no_disk(*_args, **_kwargs):
        raise AssertionError("normalize 不许碰磁盘")

    raws = [{"reading_dir": "  Q:\\Audio Books  ", "reading_cache_mb": 800, "reading_warn_gb": 20},
            {"reading_dir": "", "reading_cache_mb": 1, "reading_warn_gb": 0},
            {"reading_cache_mb": 99999, "reading_warn_gb": 99999},
            {"reading_dir": 7, "reading_cache_mb": "big", "reading_warn_gb": True},
            {"reading_dir": "D:\\" + "x" * 500}]
    with monkeypatch.context() as patched:          # 只在调用的那一刻换掉：pytest 自己收尾也要用这些函数
        for name in ("stat", "listdir", "scandir"):
            patched.setattr(os, name, no_disk)
        patched.setattr(os.path, "isdir", no_disk)
        patched.setattr(os.path, "exists", no_disk)
        kept, low, high, junk, long = [ts.normalize(raw) for raw in raws]
    assert (kept["reading_dir"], kept["reading_cache_mb"], kept["reading_warn_gb"]) == ("Q:\\Audio Books", 800, 20)
    assert (low["reading_dir"], low["reading_cache_mb"], low["reading_warn_gb"]) == ("D:\\Reading", 50, 1)
    assert (high["reading_cache_mb"], high["reading_warn_gb"]) == (5000, 500)
    assert junk == ts.normalize(None)
    assert len(long["reading_dir"]) == 260


def test_the_setting_is_a_config_key_of_its_own_and_survives_save_and_reload(tmp_path):
    cfg = Config(base=tmp_path)
    assert cfg.get("tts") == ts.normalize(None)

    cfg.set("tts", {"provider": "minimax", "minimax_model": "speech-2.8-hd"})
    assert cfg.save()
    again = Config(base=tmp_path).get("tts")
    assert again["provider"] == "minimax" and again["minimax_model"] == "speech-2.8-hd"
    assert "sk-" not in cfg.path.read_text(encoding="utf-8")


def test_the_page_offers_the_source_as_a_dropdown():
    from pet import settings_table as st

    group = st.group("tts")
    assert group.config_key == "tts" and group.zone == "personal"
    by_id = {s.id: s for s in group.settings}
    assert list(by_id) == ["provider", "edge_voice", "rate", "pitch", "volume", "minimax_voice", "minimax_model", "minimax_region"]
    listen = st.group("reading")                # 朗读那三项另成一组（「语音」里的「朗读」卡片），存的还是同一个键
    assert listen.config_key == "tts" and st.group_for_config_key("tts") == "tts"
    by_id.update({s.id: s for s in listen.settings})
    assert [s.id for s in listen.settings] == ["reading_dir", "reading_cache_mb", "reading_warn_gb"]
    assert by_id["reading_dir"].control == "text"
    assert (by_id["reading_cache_mb"].control, by_id["reading_cache_mb"].bounds) == ("number", (50, 5000))
    assert (by_id["reading_warn_gb"].control, by_id["reading_warn_gb"].bounds) == ("number", (1, 500))
    final, errors = st.check_changes(listen, {}, {"reading_dir": "E:\\Listen", "reading_cache_mb": 500})
    assert errors == [] and final["reading_dir"] == "E:\\Listen" and final["reading_cache_mb"] == 500
    assert st.check_changes(listen, {}, {"reading_cache_mb": 10})[1] == [{"id": "reading_cache_mb", "code": "out_of_range"}]
    assert st.check_changes(listen, {}, {"reading_dir": "   "})[1] == [{"id": "reading_dir", "code": "rejected"}], "清空会被退回默认，所以不收"
    assert by_id["provider"].control == "choice" and by_id["provider"].choices == ("edge", "minimax")
    assert dict(by_id["provider"].labels) == {"edge": "settings.tts.provider.edge", "minimax": "settings.tts.provider.minimax"}
    assert by_id["minimax_voice"].control == "choice_or_text" and "Chinese (Mandarin)_Warm_Bestie" in by_id["minimax_voice"].choices
    assert by_id["minimax_model"].choices == mm.MODELS and by_id["minimax_region"].disclosure == "advanced"

    final, errors = st.check_changes(group, {}, {"provider": "minimax"})
    assert errors == [] and final["provider"] == "minimax"
    assert st.check_changes(group, {}, {"provider": "google"})[1] == [{"id": "provider", "code": "not_a_choice"}]
    final, errors = st.check_changes(group, {}, {"minimax_voice": "my-cloned-voice"})
    assert errors == [] and final["minimax_voice"] == "my-cloned-voice", "自己克隆的音色可以手填"


# ---------------------------------------------------------------- 缓存键

def test_the_cache_keeps_the_two_sources_apart_and_leaves_old_files_valid():
    base = {"voice": "zh-CN-XiaoxiaoNeural", "rate": 0, "pitch": 0}
    assert cache_key("你好", {**base, "provider": "edge"}) == cache_key("你好", base), "已有的缓存文件名不变"
    mini = cache_key("你好", {**base, "voice": "v", "provider": "minimax", "model": "speech-2.8-turbo"})
    assert mini != cache_key("你好", {**base, "voice": "v"})
    assert mini != cache_key("你好", {**base, "voice": "v", "provider": "minimax", "model": "speech-2.8-hd"})


# ---------------------------------------------------------------- 语音通道：按来源选后端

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
    """记下通道想让后台线程干什么；不起线程、不联网。"""

    made: list["_WorkerSpy"] = []

    def __init__(self, text, voice, rate, pitch, out_path, on_done, backend=None):
        self.text, self.voice, self.out_path, self.on_done, self.backend = text, voice, out_path, on_done, backend
        _WorkerSpy.made.append(self)

    def start(self):
        pass


@pytest.fixture
def service(tmp_path, monkeypatch):
    _WorkerSpy.made = []
    cfg = Config(base=tmp_path)
    monkeypatch.setattr(svc_mod, "_TTSWorker", _WorkerSpy)
    monkeypatch.setattr(svc_mod, "_EDGE_TTS_AVAILABLE", True)
    service = svc_mod.VoiceChimeService(_App(cfg))
    service.cfg = cfg
    yield service
    service.stop()


def _use_minimax(service, **extra):
    service.cfg.set("tts", {"provider": "minimax", **extra})
    service.apply_config()


def test_by_default_the_channel_still_uses_edge_tts(service):
    service.apply_config()
    service.speak("改登录，等你回复")
    (worker,) = _WorkerSpy.made
    assert worker.backend is None and worker.voice == "zh-CN-XiaoxiaoNeural"


def test_with_minimax_selected_the_worker_gets_a_minimax_backend_and_its_own_cache_file(service, monkeypatch):
    monkeypatch.setattr(service, "_play_only", lambda path: None)
    service.apply_config()
    service.speak("第一句")
    edge_path = _WorkerSpy.made[0].out_path
    _WorkerSpy.made[0].on_done(str(edge_path), "第一句", "")       # 让通道回到空闲
    app.processEvents()

    _use_minimax(service, minimax_model="speech-2.8-hd", minimax_voice="Chinese (Mandarin)_Gentleman")
    service.cfg.set("tts", {**service.cfg.get("tts"), "rate": 20})
    service.apply_config()
    service.speak("第一句")

    worker = _WorkerSpy.made[-1]
    assert worker.backend is not None and worker.backend["provider"] == "minimax"
    assert worker.backend["model"] == "speech-2.8-hd" and worker.backend["voice_id"] == "Chinese (Mandarin)_Gentleman"
    assert worker.backend["speed"] == 1.2 and worker.backend["region"] == "global"
    assert worker.out_path != edge_path, "同一句话，两个来源各存各的"
    assert worker.backend["fallback_voice"] == "zh-CN-XiaoxiaoNeural"
    assert worker.backend["fallback_path"].name != worker.out_path.name, "退回 edge-tts 时不写进 MiniMax 的缓存文件"


def test_minimax_does_not_need_edge_tts_installed(service, monkeypatch):
    monkeypatch.setattr(svc_mod, "_EDGE_TTS_AVAILABLE", False)
    _use_minimax(service)
    service.speak("改登录，等你回复")
    assert len(_WorkerSpy.made) == 1 and service._app.win.bubbles == [], "不弹「请装 edge-tts」"


# ---------------------------------------------------------------- 后台线程：MiniMax，失败退回 edge-tts

def _run_worker(tmp_path, monkeypatch, *, minimax, edge_ok=True):
    """跑一遍真的 ``_TTSWorker.run()``（同步调用，不起线程）；返回 ``(回调收到的, 出过的提醒)``。"""
    out, fallback = tmp_path / "mini.mp3", tmp_path / "edge.mp3"
    done = []

    def fake_synthesize(text, **kwargs):
        if isinstance(minimax, Exception):
            raise minimax
        return minimax

    monkeypatch.setattr(mm, "synthesize", fake_synthesize)
    monkeypatch.setattr(mm, "api_key", lambda: KEY)
    monkeypatch.setattr(svc_mod, "refresh_voice_list", lambda: None)
    monkeypatch.setattr(svc_mod, "_EDGE_TTS_AVAILABLE", True)
    monkeypatch.setattr(svc_mod, "EDGE_RETRY_DELAY_S", 0)

    async def fake_edge(self, voice):
        if not edge_ok:
            raise RuntimeError("NoAudioReceived")
        self._part.write_bytes(b"edge-audio")

    monkeypatch.setattr(svc_mod._TTSWorker, "_synthesize", fake_edge)
    backend = {"provider": "minimax", "model": "speech-2.8-turbo", "voice_id": "v", "speed": 1.0, "region": "global",
               "fallback_voice": "zh-CN-XiaoxiaoNeural", "fallback_path": fallback}
    svc_mod.take_fallback_notice()
    worker = svc_mod._TTSWorker("改登录，等你回复", "v", "+0%", "+0Hz", out, lambda *a: done.append(a), backend=backend)
    worker.run()
    return done, svc_mod.take_fallback_notice(), out, fallback


def test_the_worker_writes_minimax_audio_to_the_cache_file(tmp_path, monkeypatch):
    done, notice, out, fallback = _run_worker(tmp_path, monkeypatch, minimax=MP3)
    assert done == [(str(out), "改登录，等你回复", "")]
    assert out.read_bytes() == MP3 and not fallback.exists() and notice == ""


def test_when_minimax_refuses_the_sentence_is_still_spoken_by_edge_tts_and_the_reason_is_kept(tmp_path, monkeypatch):
    done, notice, out, fallback = _run_worker(tmp_path, monkeypatch, minimax=mm.MiniMaxError(1008, "insufficient balance"))
    assert done == [(str(fallback), "改登录，等你回复", "")], "播的是 edge-tts 那份"
    assert fallback.read_bytes() == b"edge-audio" and not out.exists(), "MiniMax 的缓存位不留东西，充值后下一次重新合成"
    assert "1008" in notice and "insufficient balance" in notice and KEY not in notice


def test_when_both_sources_fail_the_error_names_minimax_first(tmp_path, monkeypatch):
    done, _notice, out, fallback = _run_worker(tmp_path, monkeypatch, minimax=mm.MiniMaxError(2049, "invalid api key"),
                                               edge_ok=False)
    ((path, _text, error),) = done
    assert error.startswith("MiniMax 2049") and "edge-tts" in error
    assert not out.exists() and not fallback.exists()


def test_the_fallback_reason_reaches_the_user_once(service, monkeypatch):
    announced = []
    monkeypatch.setattr(service, "_announce_voice_substitution", announced.append)
    monkeypatch.setattr(service, "_play_only", lambda path: None)
    _use_minimax(service)

    for _ in range(2):
        service.speak("改登录，等你回复")
        worker = _WorkerSpy.made[-1]
        svc_mod._note_fallback("MiniMax 1008: insufficient balance")
        worker.on_done(str(worker.backend["fallback_path"]), "改登录，等你回复", "")
        app.processEvents()

    assert len(announced) == 2 and all("1008" in note for note in announced), "交给既有的「同一条只弹一次」去重"
    assert svc_mod.take_fallback_notice() == ""


def test_speaking_a_sentence_at_a_fixed_time_still_works_with_minimax(service):
    """整点报时走的也是这条通道：换了来源，同一个入口照样起一个带后端的合成。"""
    _use_minimax(service)
    service._fire("现在是三点整", datetime(2026, 12, 13, 15, 0), role="play")
    assert _WorkerSpy.made[-1].backend["provider"] == "minimax"
