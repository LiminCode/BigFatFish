# -*- coding: utf-8 -*-
"""后台音乐/音频播放检测（Windows）。

通过 pycaw 读取默认音频输出设备的瞬时峰值电平：系统正在输出声音（音乐、
视频、游戏等）峰值就会高于静音阈值。峰值只能说明"有声音在出"，所以还叠加
一道**否决**：当前 SMTC 会话被明确判定为视频（``playback_type=VIDEO``），或
（设置里关掉"浏览器媒体会话参与歌词"时）来自已知浏览器，就不触发唱歌动画。

为什么要按来源否决而不是只看类型：浏览器把网页里的**视频**也上报成
``MUSIC(1)``（2026-10 实测 Edge / Chromium 播放 B 站视频，类型恒为 1，且
artist/album/subtitle 全空，SMTC 里没有任何字段能把它与网页音乐分开）。

没有 SMTC 会话时维持旧行为（只看峰值）：游戏这类不上报会话的声音照常触发。
判定结果由 ``now_playing`` 的常驻探针在非主线程产出，本模块只读缓存——主线程
同步查 SMTC 实测会永久阻塞窗口（见 ``music_lyric_controller`` 采样线程说明）。
"""

from __future__ import annotations

import sys
import time

# 峰值电平阈值：0.0=静音，1.0=满幅。取 0.02 过滤极低电平/数字静音。
MUSIC_PEAK_THRESHOLD = 0.02


# 每隔这么久重新找一次默认输出设备：换了耳机 / 音箱之后，旧设备的电平一直是静音。
METER_REOPEN_SECONDS = 60.0


_meter = None
_meter_at = 0.0

# 「浏览器媒体会话参与歌词与唱歌」：由宿主每拍按配置推送（见
# ``set_browser_media_enabled``）。默认关闭——浏览器对视频恒报音乐类型，
# 不否决就会对着 B 站视频唱《视频标题》。
_browser_media_enabled = False


def set_browser_media_enabled(on: bool) -> None:
    """推送「浏览器媒体会话是否参与歌词/唱歌」开关（宿主在轮询里按配置更新）。

    刻意做成"每拍推送"而不是一次性初始化：开关在设置页可以随时改，读配置的
    地方只有宿主（``window_alerts.check_music_sing`` 有 cfg），多存一份本地
    副本就多一处会过期的状态。
    """
    global _browser_media_enabled
    _browser_media_enabled = bool(on)


def session_vetoed() -> bool:
    """当前 SMTC 会话是否被唱歌链路**明确否决**（视频 / 开关关时的浏览器）。

    只读 ``now_playing`` 的后台探针缓存，**绝不在这里查 SMTC**：本函数在 Qt
    主线程（唱歌定时器槽）被调用。没有判定数据时返回 False（放行）——门故障
    不许误伤，宁可多唱一次。
    """
    try:
        from . import now_playing

        return now_playing.song_session_accepted(_browser_media_enabled) is False
    except Exception:
        return False


def _open_meter():
    """打开当前默认输出设备的电平表；没有设备或没装 pycaw 返回 ``None``。"""
    try:
        import comtypes
        from pycaw.pycaw import AudioUtilities, IAudioMeterInformation

        device = AudioUtilities.GetSpeakers()._dev
        interface = device.Activate(
            IAudioMeterInformation._iid_, comtypes.CLSCTX_ALL, None
        )
        # 不能用 ctypes.cast 换类型：换出来的那个不登记引用，两个对象各还一次，第二次碰的是已经释放的内存
        return interface.QueryInterface(IAudioMeterInformation)
    except Exception:
        return None


def _get_meter():
    """复用同一个电平表，每 ``METER_REOPEN_SECONDS`` 重开一次。

    不能每次检测都 Activate：COM 接口句柄会持续累积，长时间运行可能导致崩溃。
    """
    global _meter, _meter_at
    now = time.monotonic()
    if _meter is None or now - _meter_at >= METER_REOPEN_SECONDS:
        _meter, _meter_at = _open_meter(), now
    return _meter


def is_music_playing() -> bool:
    """系统是否正在播放**音乐**（Windows；其他平台恒 False）。

    两个条件同时成立才算：默认输出设备有声音，且当前 SMTC 会话没有被否决
    （见 :func:`session_vetoed`）。没有会话、或会话类型是音乐/未上报时，退化成
    只看峰值——即旧行为。
    """
    global _meter
    if sys.platform != 'win32':
        return False
    try:
        meter = _get_meter()
        if meter is None:
            return False
        if meter.GetPeakValue() <= MUSIC_PEAK_THRESHOLD:
            return False
    except Exception:
        # 设备没了（耳机拔掉、音箱断开）：这个电平表再也读不出来，丢掉，下次开当前的默认设备
        _meter = None
        return False
    return not session_vetoed()
