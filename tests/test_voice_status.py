# -*- coding: utf-8 -*-
"""语音两个来源的状态：记录（``tts_health``）、「现在检查」这个动作、图上的两块磁贴、迁移后的设置。"""
from __future__ import annotations

import pytest

from pet import i18n, minimax_tts, settings_table as st, tts_health
from pet import tts_settings as ts
from pet.panorama import actions, sources
from tests import panorama_samples as samples

KEY = "sk-api-secret-0000000000ABCD"


@pytest.fixture(autouse=False)
def clean():
    previous = i18n.current_language()
    i18n.set_language("zh")
    tts_health.reset()
    yield
    tts_health.reset()
    i18n.set_language(previous)


def test_a_check_synthesizes_one_character_and_remembers_the_answer(clean):
    seen = []

    def synth(text, **kwargs):
        seen.append((text, kwargs["model"], kwargs["voice_id"], kwargs["region"]))
        return b"mp3"

    settings = ts.normalize({"minimax_model": "speech-2.6-turbo"})
    assert tts_health.check_minimax(settings, key=KEY, synth=synth)
    assert seen == [("好", "speech-2.6-turbo", settings["minimax_voice"], "global")]
    assert tts_health.snapshot()["minimax"]["ok"] is True

    def broke(_text, **_kwargs):
        raise minimax_tts.MiniMaxError(1008, "insufficient balance")

    assert not tts_health.check_minimax(settings, key=KEY, synth=broke)
    row = tts_health.snapshot()["minimax"]
    assert (row["ok"], row["code"]) == (False, 1008)
    assert KEY not in str(tts_health.snapshot())


def test_an_edge_answer_with_no_audio_is_a_failure(clean):
    assert not tts_health.check_edge("zh-CN-XiaoxiaoNeural", probe=lambda _voice: 0)
    assert tts_health.snapshot()["edge"]["ok"] is False
    assert tts_health.check_edge("zh-CN-XiaoxiaoNeural", probe=lambda _voice: 512)
    assert tts_health.snapshot()["edge"]["ok"] is True


def test_check_now_skips_minimax_without_a_key_and_reprobes_this_machine(clean):
    calls = []
    run = actions.check_voice(lambda: ts.normalize(None), lambda work: work(), lambda side: calls.append(("refresh", side)),
                              key=lambda: "", check_minimax=lambda *a, **k: calls.append("minimax"),
                              check_edge=lambda voice: calls.append(("edge", voice)))
    assert run.off_gui, "要联网，不能占界面线程"
    assert run({}) == {"state": "checked"}
    assert calls == [("edge", "zh-CN-XiaoxiaoNeural"), ("refresh", "win")]


def _facts(*, present: bool, provider: str = "edge", health: dict | None = None) -> dict:
    facts = samples.facts()
    facts["voice"] = {"key": {"present": present, "tail": "ABCD" if present else ""}, "health": health or {}}
    facts["features"]["tts"]["tts"] = ts.normalize({"provider": provider})
    return facts


def _node(graph, node_id):
    return next(node for node in graph["nodes"] if node["id"] == node_id)


def test_each_voice_source_is_a_tile_that_only_turns_live_after_it_worked(clean):
    graph = sources.build(_facts(present=True))
    assert _node(graph, "voice_minimax")["state"] == "unknown", "有密钥但没试过：不许绿"
    assert _node(graph, "voice_edge")["state"] == "unknown"
    region = next(r for r in graph["regions"] if r["id"] == "cloud_shared")
    assert region["zone"] == "shared", "给所有 AI 用的接口：不挂在任何一个账号下面"
    for node_id in ("voice_minimax", "voice_edge"):
        assert (_node(graph, node_id)["region"], _node(graph, node_id)["kind"]) == ("cloud_shared", "speech")
    assert [z["id"] for z in graph["zones"]] == ["personal", "work", "shared"]
    assert _node(graph, "f_tts")["sub"] == "edge-tts", "功能磁贴写在用哪个来源，不套联动那句话"
    assert any("ABCD" in line for line in _node(graph, "voice_minimax")["lines"])
    assert {(edge["from"], edge["to"]) for edge in graph["edges"]} >= {("f_tts", "voice_minimax"), ("f_tts", "voice_edge")}

    health = {"minimax": {"ok": True, "code": 0, "detail": "", "at": 0},
              "edge": {"ok": False, "code": 0, "detail": "WSServerHandshakeError 403", "at": 0}}
    graph = sources.build(_facts(present=True, health=health))
    assert _node(graph, "voice_minimax")["state"] == "live"
    assert _node(graph, "voice_edge")["state"] == "bad"
    assert any(quest["node"] == "voice_edge" for quest in graph["quests"])


def test_choosing_minimax_without_a_key_is_red_and_says_so(clean):
    graph = sources.build(_facts(present=False, provider="minimax"))
    assert _node(graph, "voice_minimax")["state"] == "bad"
    assert any(quest["node"] == "voice_minimax" and quest["sev"] == "bad" for quest in graph["quests"])


def test_the_voice_parameters_are_declared_on_the_page(clean):
    group = st.group("tts")
    final, errors = st.check_changes(group, {}, {"edge_voice": "zh-CN-YunxiNeural", "rate": 20, "pitch": -5, "volume": 40})
    assert errors == [] and final["rate"] == 20
    assert st.check_changes(group, {}, {"volume": 101})[1] == [{"id": "volume", "code": "out_of_range"}]
    assert next(s for s in group.settings if s.id == "provider").action == actions.PREVIEW_VOICE_ACTION
