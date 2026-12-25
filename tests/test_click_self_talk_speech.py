# -*- coding: utf-8 -*-
"""点击自言自语朗读（self_talk_speak_enabled）的聚焦回归。

产品契约：
- 点击触发的自言自语在**文字真实显示**之后，把同一句交给音频通道
  （窗口的 ``on_self_talk_speak``，由 app 接线到 ``AppShell.speak_self_talk``）；
- 图片气泡没有可读文本 → 不出声；
- 朗读开关关闭 → 只出气泡；
- 宿主未接线（旧宿主 / 测试替身）或通道抛异常 → 静默降级，绝不影响点击本身。
"""

from __future__ import annotations

from pet import window_alerts


class _Cfg(dict):
    def click_talk_texts_for(self, character_id, click_name):
        return list(self.get("click_texts") or [])


class _Host:
    """最小宿主替身：只实现 show_click_self_talk 依赖的那几个接口。"""

    def __init__(self, *, texts=(), speak_enabled=True, on_speaker=None, fallback_text=None):
        self.cfg = _Cfg(
            {
                "character": "shenshen",
                "self_talk_speak_enabled": speak_enabled,
                "click_texts": list(texts),
                "fallback_text": fallback_text,
            }
        )
        self.shown = []
        self.spoken = []
        self._last_self_talk_text = None
        if on_speaker is not None:
            self.on_self_talk_speak = on_speaker

    # PetWindow 的薄委托：本测试只关心"显示了什么、朗读了什么"
    def _show_self_talk_text(self, text):
        self.shown.append(text)
        return True

    def _show_random_self_talk(self):
        """模拟回退路径：文本落地时记 _last_self_talk_text，图片落地时记 None。"""
        text = self.cfg.get("fallback_text")
        self._last_self_talk_text = text
        if text:
            self.shown.append(text)
        return True


def _record(host):
    return lambda text: host.spoken.append(text)


def test_click_talk_text_is_spoken_verbatim():
    host = _Host(texts=["今天也要好好吃饭。"])
    host.on_self_talk_speak = _record(host)

    assert window_alerts.show_click_self_talk(host, "click-1") is True

    assert host.shown == ["今天也要好好吃饭。"]
    assert host.spoken == host.shown  # 听到的 == 看到的


def test_random_text_fallback_is_spoken():
    host = _Host(fallback_text="再陪你一会儿。")
    host.on_self_talk_speak = _record(host)

    assert window_alerts.show_click_self_talk(host, "click-1") is True
    assert host.spoken == ["再陪你一会儿。"]


def test_image_bubble_stays_silent():
    host = _Host(fallback_text=None)  # 随机到图片：只弹图，没有可读文本
    host.on_self_talk_speak = _record(host)

    assert window_alerts.show_click_self_talk(host, "click-1") is True
    assert host.spoken == []


def test_speech_toggle_off_keeps_bubble_only():
    host = _Host(texts=["今天也要好好吃饭。"], speak_enabled=False)
    host.on_self_talk_speak = _record(host)

    assert window_alerts.show_click_self_talk(host, "click-1") is True
    assert host.shown == ["今天也要好好吃饭。"]
    assert host.spoken == []


def test_missing_channel_never_breaks_the_click():
    host = _Host(texts=["今天也要好好吃饭。"])  # 未接线：on_self_talk_speak 不存在

    assert window_alerts.show_click_self_talk(host, "click-1") is True
    assert host.shown == ["今天也要好好吃饭。"]


def test_channel_exception_is_swallowed():
    def boom(text):
        raise RuntimeError("audio device gone")

    host = _Host(texts=["今天也要好好吃饭。"], on_speaker=boom)

    assert window_alerts.show_click_self_talk(host, "click-1") is True
    assert host.shown == ["今天也要好好吃饭。"]


def test_missing_speak_key_at_runtime_reads_as_off():
    """运行时读取的缺省同样为关：老配置 / 配置损坏时不该突然出声（只出气泡）。

    config.py 的默认值与运行时读取各自独立读缺省，两处口径必须都是关。
    """
    host = _Host(texts=["今天也要好好吃饭。"])
    host.on_self_talk_speak = _record(host)
    del host.cfg["self_talk_speak_enabled"]

    assert window_alerts.self_talk_speak_enabled(host) is False
    assert window_alerts.show_click_self_talk(host, "click-1") is True
    assert host.shown == ["今天也要好好吃饭。"]
    assert host.spoken == []


def test_speak_setting_defaults_off_and_persists(tmp_path):
    """朗读是「额外出声」：默认关闭（与 config.py 默认值一致），打开后能落盘回读。"""
    from pet.config import Config

    config = Config(base=tmp_path)
    assert config.get("self_talk_speak_enabled") is False

    config.set("self_talk_speak_enabled", True)
    config.save()

    assert Config(base=tmp_path).get("self_talk_speak_enabled") is True


def test_missing_speak_key_normalizes_to_off(tmp_path):
    """配置文件里没写过这个键（老配置文件）→ 规范化后取关闭，不是沿用旧的开启。"""
    import json

    from pet.config import Config

    root = tmp_path / "appdata"
    cfg_dir = root / "big-fat-fish"
    cfg_dir.mkdir(parents=True)
    (cfg_dir / "config.json").write_text(json.dumps({"version": 4}), encoding="utf-8")

    assert Config(root).data["self_talk_speak_enabled"] is False


def test_stored_speak_choice_survives_default_flip(tmp_path):
    """默认值变更只动缺省与规范化：用户已存过的值（开、关都算）一律原样保留。"""
    import json

    from pet.config import Config

    for stored in (True, False):
        root = tmp_path / f"appdata-{stored}"
        cfg_dir = root / "big-fat-fish"
        cfg_dir.mkdir(parents=True)
        (cfg_dir / "config.json").write_text(
            json.dumps({"version": 4, "self_talk_speak_enabled": stored}),
            encoding="utf-8",
        )
        assert Config(root).data["self_talk_speak_enabled"] is stored


# --------------------------------------------------------------- 点击侧与周期气泡解耦


def test_click_speech_alone_asks_for_the_audio_channel():
    """音频通道存在性判定：只想要点击出声的用户也要拿到通道。"""
    from pet.app import AppShell

    class _Shell:
        def __init__(self, **values):
            self.config = _Cfg(values)

    def wanted(**values) -> bool:
        return AppShell._self_talk_speak_wanted(_Shell(**values))

    assert wanted(self_talk_speak_enabled=True, click_show_self_talk=True, self_talk_enabled=False) is True
    assert wanted(self_talk_speak_enabled=True, click_show_self_talk=False, self_talk_enabled=True) is False
    assert wanted(self_talk_speak_enabled=False, click_show_self_talk=True, self_talk_enabled=True) is False
    # 键缺失（老配置）→ 缺省为关，不因"读不到"就白建音频通道
    assert wanted(click_show_self_talk=True, self_talk_enabled=True) is False
