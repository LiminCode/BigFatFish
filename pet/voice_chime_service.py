# -*- coding: utf-8 -*-
"""语音报时：调度服务 + edge-tts 合成 + QtMultimedia 播放（GUI 线程）。

架构（参考 pet/todo_reminder.py 与 pet/click_sound.py）：
- 模块顶层不 import Qt：QObject / QTimer / QtMultimedia 均在方法内惰性导入，
  保证纯逻辑层（voice_chime.py）可在无 Qt 环境测试；
- VoiceChimeService 不继承 QObject，持有无主 QTimer，由 AppShell 持有引用
  保证生命周期（同 TodoReminderService）；
- 报时调度 tick（20s）→ voice_chime.is_chime_minute 判定 + 槽位盖戳幂等；
- 文本双轨：语音用中文口播文本（build_chime_sentence，同时作为合成输入与
  缓存键），气泡用阿拉伯数字文本（build_bubble_sentence），两者解耦；
- 合成在后台线程跑 edge_tts（asyncio），完成后经 QObject 信号（queued）
  桥回 GUI 线程，用 QMediaPlayer + QAudioOutput 播放；
- edge_tts **懒加载**：模块顶层只做 find_spec 探测（不 import 本体），真正的
  import 推迟到 _TTSWorker 的合成线程里第一次合成时——edge_tts 首次 import
  实测 ~1.4s 且常驻内存，而语音报时默认关闭、服务可能整个不 start，顶层 import
  等于让每个用户白付这笔钱；
- 音频缓存于 config.dir/voice_chime_cache，按“文本+音色+语速+音调”哈希
  去重，同句不重复合成；
- 预合成降延迟：距下一报时点 ≤ 60s 时提前在后台线程合成该次报时音频并
  写缓存，到点直接播缓存实现近零延迟；预合成未及时完成则回退即时合成。
"""

from __future__ import annotations

import asyncio
import importlib.util
import logging
import os
import threading
import time
from datetime import datetime, timedelta
from functools import partial
from pathlib import Path

from . import edge_tts_endpoint, minimax_tts, tts_health, tts_settings
from .i18n import t
from .voice_chime import (
    DEFAULT_VOICE,
    VOICE_OPTIONS,
    build_bubble_sentence,
    build_chime_sentence,
    cache_key,
    chime_slot,
    clean_voice,
    edge_pitch_arg,
    edge_rate_arg,
    next_chime_in_seconds,
    normalize_chime_config,
    voice_label,
)

logger = logging.getLogger(__name__)

# 缓存清理最小间隔（秒）：报时/试听/设置保存都会触发 apply_config，而缓存目录
# 全量 glob+stat 属纯 IO 开销；节流到 5 分钟一次即可满足 200 文件上限的收敛。
_PRUNE_MIN_INTERVAL_S = 300.0
# 合成回调超时（秒）：worker 线程若异常未回调，_busy 会永久置位导致报时静默，
# 超过该时限在调度 tick 中复位（正常合成 3-8s 完成，45s 余量充足）。
_SYNTH_TIMEOUT_S = 45.0

# 合成线程里 edge_tts 导入失败时的回调错误码：GUI 侧据此走 _notify_missing_tts
# 降级（"请 pip install edge-tts"），而不是笼统的"合成失败"。
EDGE_TTS_MISSING = "edge-tts-missing"


def _edge_tts_available() -> bool:
    """**不 import 本体**地探测 edge-tts 是否可用（惰性探测）。

    ``importlib.util.find_spec`` 只问 import 系统找不找得到包，不执行模块代码，
    因此不付 edge_tts 的 ~1.4s 导入成本、也不占常驻内存。真正的 import 推迟到
    :class:`_TTSWorker` 的合成线程里第一次合成时；万一探测通过而 import 失败
    （半装/被禁用），worker 会在回调里带回错误码 :data:`EDGE_TTS_MISSING`，走
    同一套降级文案。
    """
    try:
        return importlib.util.find_spec("edge_tts") is not None
    except (ImportError, ValueError):
        # 父包缺失 / sys.modules 里被置 None 等异常形态：一律按不可用处理。
        return False


# 惰性探测结果（模块顶层，但不 import 本体）。测试可 monkeypatch 本标志。
_EDGE_TTS_AVAILABLE = _edge_tts_available()

# 合成失败的重试与间隔：微软这个接口在**连发**时会偶发返回空音频（实机：同一批
# en-US 音色间隔 6 秒逐个重试全部成功，连发则整批 NoAudioReceived）。
EDGE_RETRY_TIMES = 2
EDGE_RETRY_DELAY_S = 1.5
# 在线音色表缓存时长：厂家会下架音色，配置里存的是「当时有效」的值
VOICE_LIST_TTL_S = 6 * 3600
# 音色表拉不到时隔多久再问：接口不通时每一句都要先等满一次超时
VOICE_LIST_RETRY_S = 600

#: 同一条音色替换提示每个进程只弹一次（避免每次报时都刷屏）
_VOICE_SUBSTITUTION_NOTICES: set[str] = set()

_live_voices: frozenset[str] | None = None
_live_voices_at = 0.0
_voice_list_failed_at = 0.0
_voice_lock = threading.Lock()


def _bundled_voices() -> frozenset[str]:
    """内置（随包发布）音色集合——拿不到在线表时的校验集。"""
    return frozenset(value for value, _label in VOICE_OPTIONS)


def known_voices() -> frozenset[str]:
    """当前可用于校验的音色集合：有在线缓存就用在线表，否则退回内置清单。**不联网。**"""
    with _voice_lock:
        return _live_voices if _live_voices else _bundled_voices()


def refresh_voice_list(*, force: bool = False, timeout: float = 10.0) -> frozenset[str] | None:
    """拉一次微软在线音色表并缓存（**会联网**，只该在后台合成线程里调）。

    失败/超时返回 ``None`` 并保留旧缓存——联网失败不该让报时跟着失败；之后 ``VOICE_LIST_RETRY_S`` 秒内不再问。
    """
    global _live_voices, _live_voices_at, _voice_list_failed_at
    now = time.time()
    with _voice_lock:
        if not force and _live_voices and now - _live_voices_at < VOICE_LIST_TTL_S:
            return _live_voices
        if not force and 0 <= now - _voice_list_failed_at < VOICE_LIST_RETRY_S:
            return None
    try:
        import edge_tts

        raw = asyncio.run(asyncio.wait_for(edge_tts.list_voices(), timeout=timeout))
        voices = frozenset(str(item.get("ShortName") or "") for item in raw if item)
    except Exception as exc:  # noqa: BLE001 —— 拉不到不是错误，用旧的就够
        logger.debug("拉取在线音色表失败（沿用内置/旧表）：%s", exc)
        voices = frozenset()
    voices = frozenset(name for name in voices if name)
    if not voices:
        with _voice_lock:
            _voice_list_failed_at = now
        return None
    with _voice_lock:
        _live_voices = voices
        _live_voices_at = now
    return voices


def resolve_voice(configured) -> tuple[str, str]:
    """把配置音色解析成「这次真要用哪把嗓子」，必要时换成默认音色并给出说明。

    厂家会下架音色，而用户配置里存的是当时有效的值：配上已下架的音色时接口返回的
    是空音频（``NoAudioReceived``），用户只会觉得「声音没了」。这里**不联网**——
    用在线表缓存（没有就用内置清单）判定，联网刷新在后台合成线程里做。
    """
    voice = clean_voice(configured)
    if not _EDGE_TTS_AVAILABLE or voice in known_voices():
        return voice, ""
    note = t("voice.chime.voice_gone", voice=voice_label(voice), default=voice_label(DEFAULT_VOICE))
    return DEFAULT_VOICE, note


def _cache_hit(path: Path) -> bool:
    """缓存命中判定：文件存在**且非空**。

    合成先写进 ``.part``、成了才改名（见 ``_TTSWorker``），所以这个名字下面不会有半截音频；
    0 字节的旧文件不算，否则会一直播一声静音、不再重新合成。
    """
    try:
        return path.is_file() and path.stat().st_size > 0
    except OSError:
        return False


#: 付费来源这次没用上、退回 edge-tts 念的原因（后台线程写、GUI 线程在合成完成的回调里取走）
_fallback_notice = ""
_fallback_lock = threading.Lock()


def _note_fallback(reason: str) -> None:
    global _fallback_notice
    with _fallback_lock:
        _fallback_notice = str(reason or "")


def take_fallback_notice() -> str:
    """取走并清空「这次退回了 edge-tts」的原因；没有退回过返回空串。"""
    global _fallback_notice
    with _fallback_lock:
        notice, _fallback_notice = _fallback_notice, ""
    return notice


class _TTSWorker(threading.Thread):
    """后台线程：合成 mp3 后经回调返回。

    默认用 edge-tts。给了 ``backend``（语音来源选的是 MiniMax，见 pet/tts_settings.py）就先问 MiniMax；
    它没成（没密钥、余额不足、网络不通……）这一句仍然要出声：退回 edge-tts，写进 edge-tts 自己的缓存文件
    （``backend["fallback_path"]``）——MiniMax 的缓存位不留东西，问题解决后下一次重新合成。

    音频先写进同目录的 ``.part``，成了才改名：别处看缓存（``_cache_hit``）时不会碰上写到一半的文件，应用在合成中途
    退出也不留坏缓存。

    线程不直接碰 Qt 对象；完成后把结果交给 owner 提供的回调（owner 在
    GUI 线程，回调触发 queued 信号桥接）。
    """

    def __init__(self, text: str, voice: str, rate: str, pitch: str, out_path: Path, on_done,
                 backend: dict | None = None) -> None:
        super().__init__(daemon=True)
        self._text = text
        self._voice = voice
        self._rate = rate
        self._pitch = pitch
        self._on_done = on_done
        self._backend = backend
        self._aim(out_path)

    def _aim(self, out_path: Path) -> None:
        """这次的产物放哪。半截文件的名字带上本线程：超时作废的那一个可能还在写同一句。"""
        self._out_path = Path(out_path)
        self._part = self._out_path.with_name(f"{self._out_path.stem}.{id(self):x}.part")

    def _run_minimax(self) -> str:
        """问 MiniMax 要这一句。成了就回调并返回空串；没成返回原因（不带密钥）。"""
        backend = self._backend or {}
        try:
            audio = minimax_tts.synthesize(
                self._text, api_key=minimax_tts.api_key(), model=backend.get("model"),
                voice_id=backend.get("voice_id"), speed=backend.get("speed", 1.0), region=backend.get("region"))
            self._part.write_bytes(audio)
            os.replace(self._part, self._out_path)
        except minimax_tts.MiniMaxError as exc:
            reason = str(exc)
            tts_health.record(tts_health.MINIMAX, False, code=exc.code, detail=exc.message)
        except Exception as exc:  # noqa: BLE001 - 写盘失败之类：同样退回
            reason = f"MiniMax: {type(exc).__name__}"
        else:
            tts_health.record(tts_health.MINIMAX, True)
            self._on_done(str(self._out_path), self._text, "")
            return ""
        logger.warning("MiniMax 合成失败：%s", reason)
        self._discard_partial()
        return reason

    def run(self) -> None:  # noqa: D102
        minimax_error = ""
        if self._backend:
            minimax_error = self._run_minimax()
            if not minimax_error:
                return
            if not _EDGE_TTS_AVAILABLE:
                self._on_done(str(self._out_path), self._text, minimax_error)
                return
            self._aim(self._backend["fallback_path"])
            self._voice = str(self._backend["fallback_voice"])
        # 在线音色表顺手刷新（有网就更新缓存，失败无所谓）——只在这个后台线程里联网
        refresh_voice_list()
        # 主音色反复失败（下架 / 限流 / 参数被拒）时退到默认音色再试一轮
        candidates = [self._voice]
        if self._voice != DEFAULT_VOICE:
            candidates.append(DEFAULT_VOICE)
        errors: list[str] = []
        for candidate in candidates:
            for attempt in range(1, EDGE_RETRY_TIMES + 1):
                if errors:                      # 前面有一次没成：连发正是被拒绝的原因，等一下再试
                    time.sleep(EDGE_RETRY_DELAY_S)
                try:
                    asyncio.run(self._synthesize(candidate))
                    got_audio = _cache_hit(self._part)
                    if got_audio:
                        os.replace(self._part, self._out_path)
                except ImportError:
                    # edge_tts 本该在 _synthesize 里惰性导入（见 _edge_tts_available）：
                    # 探测通过但真导入失败（半装 / 被禁用）时也走这里，回 GUI 侧同一套
                    # "请 pip install edge-tts" 降级，而不是笼统的合成失败。
                    logger.warning("edge-tts 不可导入，降级为仅气泡提示")
                    self._on_done(str(self._out_path), self._text, EDGE_TTS_MISSING)
                    return
                except Exception as exc:  # noqa: BLE001
                    errors.append(f"{candidate} 第{attempt}次: {type(exc).__name__}: {exc}")
                    logger.warning("edge-tts 合成失败（%s 第%d次）：%s", candidate, attempt, exc)
                    self._discard_partial()
                    continue
                if got_audio:
                    if candidate != self._voice:
                        logger.warning(
                            "音色 %s 合成失败，已改用默认音色 %s", self._voice, candidate
                        )
                    if minimax_error:
                        _note_fallback(minimax_error)
                    tts_health.record(tts_health.EDGE, True)
                    self._on_done(str(self._out_path), self._text, "")
                    return
                # 服务端「成功」但没给音频（0 字节）：也算失败，别留下空缓存
                errors.append(f"{candidate} 第{attempt}次: 服务端未返回音频（空文件）")
                self._discard_partial()
        tts_health.record(tts_health.EDGE, False, detail=(errors[-1].split(": ", 2)[1] if errors and ": " in errors[-1] else ""))
        self._on_done(
            str(self._out_path), self._text,
            (f"{minimax_error}；" if minimax_error else "") + "edge-tts 合成失败 → " + "；".join(errors[-4:])
        )

    def _discard_partial(self) -> None:
        """删掉失败留下的半截产物。"""
        try:
            self._part.unlink(missing_ok=True)
        except OSError:
            logger.debug("清理半截合成产物失败：%s", self._part)

    async def _synthesize(self, voice: str) -> None:
        # 惰性导入：只在真的要合成的后台线程里付这笔 import 成本。
        import edge_tts

        async def save() -> None:
            communicate = edge_tts.Communicate(
                self._text,
                voice,
                rate=self._rate,
                pitch=self._pitch,
            )
            await communicate.save(str(self._part))

        try:
            await save()
        except Exception as exc:  # noqa: BLE001
            # 握手被服务端拒绝（401 / 403）说明这个端点不收了：换另一个再试一次。
            # 其它失败原样抛给上面的重试循环。见 pet/edge_tts_endpoint.py
            if not (edge_tts_endpoint.is_rejected(exc) and edge_tts_endpoint.switch()):
                raise
            self._discard_partial()
            await save()


class _AudioBridge:
    """QObject 信号桥：后台线程合成完成 → queued 信号回 GUI 线程。

    _Signals 实例本身即 QObject，随服务存活到进程退出；历史遗留的无主
    QObject（_obj）与其 destroy() 从未被调用，删除以免误导生命周期判断。

    信号对象在 GUI 线程创建（_start_worker 由 GUI 线程调用），PySide6 依其线程亲和
    把跨线程 emit 排到 GUI 线程执行——已在实机测过：后台 emit、槽在 GUI
    线程运行（不要把这里改成普通 Python 回调绕开信号）。
    """

    def __init__(self) -> None:
        from PySide6.QtCore import QObject, Signal

        class _Signals(QObject):
            synthesized = Signal(int, str, str, str)  # 第几个合成, path, text, error

        self.signals = _Signals()

    def on_synthesized(self, job: int, path: str, text: str, error: str) -> None:
        # 从后台线程调用：Qt 自动 queued 到 GUI 线程
        self.signals.synthesized.emit(job, path, text, error)


class VoiceChimeService:
    """语音报时服务（AppShell 持有，GUI 线程）。

    一条通道：同一时刻只有一个合成、一段播放。合成分四种用途（``role``）：``play`` 报时（出声 + 气泡）、``speak`` 替别处念一句
    （只出声，没成只记日志）、``preview`` 试听（只出声，没成要说）、``prepare`` / ``precache`` 只备进缓存。每个合成有自己的编号，
    超时作废之后才回来的结果按编号认出来、丢掉。

    配置：报时的开关、时间点、台词在 ``voice_chime_*``；来源、音色、语速、音调、音量在 ``tts``（见 pet/tts_settings.py）。
    """

    TICK_INTERVAL_MS = 20_000
    BUBBLE_DURATION_MS = 8000
    MAX_CACHE_FILES = 200
    # 预合成窗口：距下一报时点 ≤ 60s 时提前在后台合成并写缓存，到点直接播。
    PRECACHE_WINDOW_S = 60

    def __init__(self, app) -> None:
        from PySide6.QtCore import QTimer

        self._app = app
        config = getattr(app, "config", None)
        self._cache_dir = Path(getattr(config, "dir", Path("."))) / "voice_chime_cache"
        # 契约形状（enabled/schedule/custom_times/voice/rate/pitch/volume）：
        # 与 _on_tick/_fire 读取的键一致，勿用带 voice_chime_ 前缀的镜像默认值。
        self._cfg: dict = normalize_chime_config(None)
        self._tts: dict = tts_settings.normalize(None)
        self._last_slot: str | None = None
        self._busy = False
        # monotonic 时间戳：_busy_since 用于合成卡死自愈，_last_prune_at 用于
        # 缓存清理节流（两者都只做"多久没做过了"的判断，不参与业务语义）。
        self._busy_since = 0.0
        self._last_prune_at = 0.0
        self._job = 0                   # 最近一个合成的编号；回调带的不是它就是作废的
        self._synthesis_role = "play"   # 正在跑的合成是哪种用途（见类说明）
        # 预合成状态：目标槽位 / 语音文本 / 气泡文本 / 缓存文件（到点命中即零延迟播放）
        self._precache_slot: str | None = None
        self._precache_text: str | None = None
        self._precache_bubble: str | None = None
        self._precache_path: str | None = None
        # 已经为它问过付费来源的那个报时槽位：同一次报时不问第二次（问过就可能已经计费）
        self._paid_slot: str | None = None
        # 即时合成中的气泡文本：合成完成回调里与语音文本配对展示（二者解耦）
        self._pending_bubble: str | None = None
        # 停止作废标记：stop()（关闭开关/退出）后，飞行中的合成结果不再回放
        self._stopped = False
        # 外部播报（台词朗读、会话「等你」的那一句）经 speak() 复用本服务的音频通道：通道忙时进深度 1
        # 待播队列，当前一段播完再播——不打断、不叠音。None 表示无待播。
        self._pending_speech: str | None = None
        # 媒体终止态枚举；_ensure_player 成功时填充，未创建播放器时为空元组。
        self._terminal_statuses: tuple = ()
        self._bridge: _AudioBridge | None = None
        self._player = None
        self._audio_out = None
        # 通道忙时被拦下的那次播报（_fire 的参数），空出来就补播
        self._queued_fire: tuple | None = None
        self._timer = QTimer()
        self._timer.setInterval(self.TICK_INTERVAL_MS)
        self._timer.timeout.connect(self._on_tick)

    # ------------------------------------------------------------ 生命周期
    def start(self) -> None:
        self.apply_config()
        self._on_tick()
        self._timer.start()

    def stop(self) -> None:
        """停止调度；飞行中的合成结果一并作废（见 _on_synthesized）。"""
        self._stopped = True
        # 待播队列同样作废：关掉开关/退出后不该再补播一条排队的语音。
        self._pending_speech = None
        self._queued_fire = None
        self._timer.stop()

    def is_running(self) -> bool:
        """调度 tick 是否在跑（AppShell 的懒启停门控据此决定重启还是只刷配置）。"""
        return bool(self._timer.isActive())

    def apply_config(self) -> None:
        """重读配置（设置保存、右键开关后调用）。

        统一走纯逻辑层 normalize_chime_config：清洗/钳制规则只有一处实现，
        且 config.json 被手改成非法值时回落默认值而不是抛异常（本方法在
        start()（开机）与「立即报时」路径上执行，抛异常等于语音报时在启动期
        直接失败）。
        """
        config = getattr(self._app, "config", None)
        before = (self._cfg, self._tts)
        self._cfg = normalize_chime_config(config if config is not None else {})
        self._tts = tts_settings.normalize(config.get(tts_settings.CONFIG_KEY) if config is not None else None)
        if (self._cfg, self._tts) != before:
            # 音色、语速、台词、时间点变了：备好的那一段可能不对了，丢掉重来
            self._clear_precache()
            self._paid_slot = None
        self._prune_cache()

    # ------------------------------------------------------------ 对外入口
    def say_now(self, text: str = "") -> None:
        """手动报时（右键菜单「立即报时」/ 设置页试听共用）。

        text 留空时按当前时间组装“报时文本 + 台词/歌词”（台词每天整套换新、日内
        按序取用）；气泡用阿拉伯数字文本、语音保持中文数字口播，二者解耦。手动触发
        不占用调度槽位（与自动报时允许同分钟并存，由用户主动发起）。
        """
        self.apply_config()
        now = datetime.now()
        stripped = text.strip()
        if stripped:
            self._fire(stripped, now, stripped)
            return
        self._fire(build_chime_sentence(now, self._cfg), now, build_bubble_sentence(now, self._cfg))

    def speak(self, text: str, *, log_tag: str = "外部播报", report_failure: bool = False) -> bool:
        """向本服务（进程内唯一的音频通道）提交一段**纯语音**播报，不含气泡。

        供台词朗读等功能复用：合成、缓存、播放与报时**共用同一套**，因此结构上
        不可能与报时叠音。通道忙（合成中或正在出声）时不打断也不丢弃，进深度 1
        的待播队列，通道一空出来就播；队列已有待播时后来的覆盖前面的
        （只留最新一条，避免堆积出已过期的内容）。

        气泡刻意不在这里做：调用方有自己的气泡，若再走报时的 ``_bubble`` 会被
        ``voice_chime_show_bubble`` 二次影响，也会出现"两个气泡"。

        返回 False 仅表示文本为空；edge-tts 不可用、合成失败时只记日志、不出声（调用方的
        气泡照常）。用户点的「试听」给 ``report_failure=True``：念不出来要冒泡说为什么。
        """
        stripped = (text or "").strip()
        if not stripped:
            return False
        if self._busy or self._player_busy():
            self._pending_speech = stripped
            logger.info("%s：音频通道忙，已排队待播", log_tag)
            return True
        self._fire(stripped, datetime.now(), role="preview" if report_failure else "speak")
        return True

    def prepare(self, text: str, *, log_tag: str = "预先合成") -> bool:
        """把一句话合成进缓存，**不出声**——给之后要「立即出声」的调用方（见 ``speak_if_ready``）。

        返回 True = 这句话已经在缓存里，或者这就开始合成了；False = 这次没接（文本为空、没有可用的来源、
        正在合成别的）。不排队：没接的由调用方过一会儿再问。合成失败只记日志，不冒泡。"""
        stripped = (text or "").strip()
        if not stripped or not self._can_synthesize():
            return False
        if self._ready_path(stripped) is not None:
            return True
        if self._busy:
            return False
        logger.info("%s：%s", log_tag, stripped[:20])
        self._start_worker("prepare", stripped, *self._synthesis_target(stripped))
        return True

    def speak_if_ready(self, text: str, *, log_tag: str = "即时播报") -> bool:
        """这句话的音频已经在缓存里、通道又空着，就**立刻**播（纯语音，不含气泡）并返回 True；
        否则什么都不做、返回 False——不现合成（一句要一秒多，来不及），也不排队。"""
        stripped = (text or "").strip()
        path = self._ready_path(stripped) if stripped else None
        if path is None or self._player_busy():
            return False
        logger.info("%s：播放已备好的音频 %s", log_tag, path.name)
        return bool(self._play_only(str(path)))

    def _ready_path(self, sentence: str, *, fallback: bool = True) -> Path | None:
        """这句话现在能直接播的那个缓存文件；没有返回 None。选了付费来源时，退回 edge-tts 留下的那份也算
        （``fallback=False`` 不算：这一句值得再问一次付费来源）。"""
        out_path, _voice, backend = self._synthesis_target(sentence)
        if _cache_hit(out_path):
            return out_path
        if fallback and backend and _cache_hit(Path(backend["fallback_path"])):
            return Path(backend["fallback_path"])
        return None

    def play_file(self, path: str, *, log_tag: str = "本地语音") -> bool:
        """直接播放一个**本地音频文件**（预缓存台词走这条路：零延迟、不联网）。

        与 ``speak()`` 共用同一个播放器（进程内唯一音频通道），所以同样不会与
        报时叠音。区别是刻意**不排队**：预缓存的是点击台词，点击那一刻已经过去
        了，晚几秒才冒出来反而突兀——通道忙就直接放弃这次出声（返回 False），
        由调用方决定是否回退到在线合成。
        """
        target = Path(path)
        if not target.is_file():
            return False
        if self._busy or self._player_busy():
            logger.info("%s：音频通道忙，本次本地播报跳过：%s", log_tag, target.name)
            return False
        return self._play_only(str(target))

    # ------------------------------------------------------------ 调度
    def _on_tick(self, now: datetime | None = None) -> None:
        now = now or datetime.now()
        # 兜底自愈：合成线程若异常未回调，_busy 会永久置位（报时静默无声）。
        # tick 是 20s 周期的常驻入口，超时即复位。报时关着也要做：别处念的那一句用的是同一条通道。
        self._release_stale_busy()
        if not self._cfg.get("enabled"):
            return
        slot = chime_slot(now, self._cfg)
        if slot:
            if slot == self._last_slot:
                return
            self._last_slot = slot
            bubble = self._precache_bubble  # 消费前取用（consume 会清空预合成状态）
            sentence = self._consume_precache(slot)
            if sentence is None:
                sentence = build_chime_sentence(now, self._cfg)
                bubble = build_bubble_sentence(now, self._cfg)
            self._fire(sentence, now, bubble, paid=slot != self._paid_slot)
            return
        # 未命中：尝试为下一报时点预合成（距下一报时点 ≤ 窗口秒数）。
        self._maybe_precache(now)

    def _maybe_precache(self, now: datetime) -> None:
        """距下一报时点 ≤ 60s 时，提前在后台合成该次报时音频并写缓存。"""
        # 过期清理：预合成目标槽位已过（如配置变更/服务长时间暂停后恢复）。
        if self._precache_slot is not None:
            slot_time = self._precache_slot[:16]  # YYYY-MM-DDTHH:MM
            if now.strftime("%Y-%m-%dT%H:%M") > slot_time:
                self._clear_precache()
        next_secs = next_chime_in_seconds(now, self._cfg)
        if next_secs > self.PRECACHE_WINDOW_S:
            return
        next_at = now + timedelta(seconds=next_secs)
        next_slot = chime_slot(next_at, self._cfg)
        if not next_slot or next_slot == self._last_slot or next_slot == self._precache_slot:
            return
        if self._busy:
            return  # 合成中，下个 tick（20s 内）再试，窗口 60s 足够
        if not self._can_synthesize():
            return
        sentence = build_chime_sentence(next_at, self._cfg)
        bubble = build_bubble_sentence(next_at, self._cfg)
        paid = next_slot != self._paid_slot
        out_path, voice, backend = self._synthesis_target(sentence, paid=paid)
        ready = self._ready_path(sentence, fallback=not paid)
        # 先占位：即便本次合成未在报时点前完成，到点也会回退即时合成。
        self._precache_slot = next_slot
        self._precache_text = sentence
        self._precache_bubble = bubble
        self._precache_path = str(ready) if ready is not None else None
        if ready is not None:
            logger.info("预合成命中已有缓存：%s", ready.name)
            return
        if backend:
            self._paid_slot = next_slot
        logger.info("预合成下一报时音频（%ds 后）：%s", next_secs, out_path.name)
        self._start_worker("precache", sentence, out_path, voice, backend)

    def _clear_precache(self) -> None:
        self._precache_slot = self._precache_text = self._precache_bubble = self._precache_path = None

    def _consume_precache(self, slot: str) -> str | None:
        """到点取用预合成文本；未完成/文件丢失时清空并回退即时合成。

        无论命中与否都清空整组预合成状态（含气泡文本）：气泡文本由调用方
        ``_on_tick`` 在消费前取用，避免残留串到下一次报时。
        """
        text = None
        if self._precache_slot == slot and self._precache_path and Path(self._precache_path).is_file():
            text = self._precache_text
            logger.info("报时命中预合成缓存：%s", Path(self._precache_path).name)
        self._clear_precache()
        return text

    def _fire(self, sentence: str, now: datetime, bubble_text: str | None = None,
              *, role: str = "play", paid: bool = True) -> None:
        """播报一次。

        语音用口播文本 ``sentence``（同时作为合成输入与缓存键）；气泡用
        ``bubble_text``（阿拉伯数字为主，缺省按 ``now`` 现算），二者解耦。

        ``role``（见类说明）不是 ``play`` 的只出声、不出气泡，气泡由调用方自己管。
        ``paid=False``：这次报时已经问过付费来源了，有它退回 edge-tts 留下的那份就播，没有就直接用 edge-tts 合成。
        """
        if not self._can_synthesize():
            if role == "speak":
                logger.warning("没有可用的语音来源，这一句不出声")
            else:
                self._notify_missing_tts()
            return
        out_path, voice, backend = self._synthesis_target(sentence, paid=paid)
        ready = self._ready_path(sentence, fallback=not paid)
        # 已有音频的不用等别人合成完；正在出声时谁都要等。拦下的不丢：_last_slot 已盖戳，丢了这次报时就没了。
        if self._player_busy() or (self._busy and ready is None):
            self._queued_fire = (sentence, now, bubble_text, role, paid)
            logger.info("音频通道忙，排队待补：%s", sentence[:20])
            return
        bubble = None
        if role == "play":
            bubble = bubble_text if bubble_text is not None else build_bubble_sentence(now, self._cfg)
        if ready is None:
            self._pending_bubble = bubble
            self._start_worker(role, sentence, out_path, voice, backend)
        elif role == "play":
            self._play_and_bubble(str(ready), sentence, bubble)
        else:
            self._play_only(str(ready))

    def _start_worker(self, role: str, sentence: str, out_path: Path, voice: str, backend: dict | None) -> None:
        """起一个合成。调用方先看过 ``_busy``：同一时刻只有一个。"""
        self._busy = True
        self._busy_since = time.monotonic()
        self._synthesis_role = role
        # 新起的合成有效：清掉上一次 stop() 留下的作废标记，否则结果会被当成迟到的丢掉
        self._stopped = False
        self._job += 1
        if self._bridge is None:
            self._bridge = _AudioBridge()
            self._bridge.signals.synthesized.connect(self._on_synthesized)
        worker = _TTSWorker(
            sentence,
            voice,
            edge_rate_arg(self._cfg["rate"]),
            edge_pitch_arg(self._cfg["pitch"]),
            out_path,
            partial(self._bridge.on_synthesized, self._job),
            **({"backend": backend} if backend else {}),
        )
        worker.start()

    # ------------------------------------------------------------ 语音来源
    def _provider(self) -> str:
        return str(self._tts.get("provider") or tts_settings.DEFAULT_PROVIDER)

    def _can_synthesize(self) -> bool:
        """这会儿有没有能用的来源：edge-tts 要装了包；MiniMax 走 HTTP，不靠它（退路没了而已）。"""
        return self._provider() != tts_settings.DEFAULT_PROVIDER or _EDGE_TTS_AVAILABLE

    def _synthesis_target(self, sentence: str, *, paid: bool = True) -> tuple[Path, str, dict | None]:
        """这一句的 ``(缓存文件, 交给合成线程的音色, 后端)``；后端 None = edge-tts。``paid=False``：不用付费来源。

        选了 MiniMax 时后端里带着退路：edge-tts 的音色和它自己的缓存文件（两个来源各存各的）。"""
        edge_voice, note = resolve_voice(self._cfg["voice"])
        if note:
            self._announce_voice_substitution(note)
        self._cache_dir.mkdir(parents=True, exist_ok=True)
        edge_key = cache_key(sentence, {"voice": edge_voice, "rate": self._cfg["rate"], "pitch": self._cfg["pitch"]})
        edge_path = self._cache_dir / f"{edge_key}.mp3"
        if not paid or self._provider() != "minimax":
            return edge_path, edge_voice, None
        tts = self._tts
        key = cache_key(sentence, {"voice": tts["minimax_voice"], "rate": self._cfg["rate"], "pitch": self._cfg["pitch"],
                                   "provider": "minimax", "model": tts["minimax_model"]})
        backend = {"provider": "minimax", "model": tts["minimax_model"], "voice_id": tts["minimax_voice"],
                   "speed": minimax_tts.speed_from_rate(self._cfg["rate"]), "region": tts["minimax_region"],
                   "fallback_voice": edge_voice, "fallback_path": edge_path}
        return self._cache_dir / f"{key}.mp3", tts["minimax_voice"], backend

    # ------------------------------------------------------------ 播放
    def _on_synthesized(self, job: int, path: str, text: str, error: str) -> None:
        if job != self._job or not self._busy:
            take_fallback_notice()
            logger.warning("超时作废的合成回来了，丢弃：%s", Path(path).name)
            return
        role = self._synthesis_role
        self._synthesis_role = "play"
        self._busy = False
        try:
            self._handle_synthesized(role, path, text, error)
        finally:
            self._drain()           # 什么结局都要轮到下一个：不出声的合成没有「播完」这个时刻

    def _drain(self) -> None:
        """通道空出来了：先补播被拦下的那次播报，再轮到排队的一句。还在合成或出声就留着；stop() 之后一律丢掉。"""
        if self._stopped:
            self._queued_fire = self._pending_speech = None
            return
        queued = self._queued_fire
        if queued is not None and not self._busy and not self._player_busy():
            self._queued_fire = None
            sentence, now, bubble_text, role, paid = queued
            self._fire(sentence, now, bubble_text, role=role, paid=paid)
        pending = self._pending_speech
        if pending and not self._busy and not self._player_busy():
            self._pending_speech = None
            self._fire(pending, datetime.now(), role="speak")

    def _handle_synthesized(self, role: str, path: str, text: str, error: str) -> None:
        fallback = take_fallback_notice()       # 先取走：停了也别把这条留给下一次不相干的合成
        if self._stopped:
            # stop()（关闭开关 / 应用退出）之后才回来的结果：不再回放/气泡——
            # 否则「关掉语音报时之后又响一声」，退出路径上还可能触碰正在析构的窗口。
            logger.info("语音报时已停止，丢弃迟到的合成结果：%s", Path(path).name)
            return
        if not error:
            self._prune_cache()
        if fallback and not error:
            # 付费来源这次没用上、退回 edge-tts 念的：说一声为什么（同一个原因每个进程只弹一次）
            self._announce_voice_substitution(t("voice.tts.fell_back", reason=fallback))
        if role == "prepare":
            # 预先合成（prepare）：成了就在缓存里等着被用，不成到用时不出声——两头都不打扰人
            if error:
                logger.warning("预先合成失败（到用时不出声）：%s", error[:120])
            else:
                logger.info("预先合成完成：%s", Path(path).name)
            return
        if error:
            if error == EDGE_TTS_MISSING:
                # 运行期才发现 edge-tts 缺失（顶层只做 find_spec 探测）：清掉可能
                # 残留的预合成占位，再走既有缺依赖降级文案。
                if role == "precache":
                    self._clear_precache()
                if role == "speak":
                    logger.warning("edge-tts 不可用，这一句不出声")
                    return
                self._notify_missing_tts()
                return
            if role == "precache":
                # 预合成失败：丢弃占位，到点走即时合成回退。
                self._clear_precache()
                logger.warning("预合成失败，到点将即时合成：%s", error)
                return
            logger.warning("语音合成失败：%s", error)
            if role != "speak":
                self._bubble(t("voice.chime.synthesis_failed", reason=error[:40]))
            return
        if role == "precache":
            # 预合成完成：仅记录缓存路径，不播放（到点由 _fire 直接播缓存）。
            self._precache_path = str(path)
            logger.info("预合成完成：%s", Path(path).name)
            return
        if role != "play":
            # 替别处念的：只出声，气泡由调用方自己展示。
            self._play_only(path)
            return
        self._play_and_bubble(path, text, self._pending_bubble)

    def _play_and_bubble(self, path: str, text: str, bubble_text: str | None = None) -> None:
        """播放音频并展示气泡。

        ``text`` 为语音口播文本（中文数字）；气泡优先用 ``bubble_text``
        （阿拉伯数字文本），未传时回退 ``text`（兼容旧调用与测试）。
        """
        if not self._ensure_player():
            self._bubble(t("voice.chime.no_player"))
            return
        try:
            from PySide6.QtCore import QUrl

            self._audio_out.setVolume(self._cfg["volume"] / 100.0)
            self._player.setSource(QUrl.fromLocalFile(path))
            self._player.play()
        except Exception:
            logger.exception("语音报时播放失败：%s", path)
            self._bubble(t("voice.chime.playback_failed"))
            return
        self._bubble(bubble_text if bubble_text is not None else text)

    def _play_only(self, path: str) -> bool:
        """只播放音频、不展示气泡（外部播报用，气泡由调用方自己管）。

        返回是否成功起播；失败只记日志——外部的气泡/提示由调用方决定，
        这里再插一条报时风格的气泡会与对方的展示重复。
        """
        if not self._ensure_player():
            logger.warning("播放器不可用，外部播报跳过播放：%s", Path(path).name)
            return False
        try:
            from PySide6.QtCore import QUrl

            self._audio_out.setVolume(self._cfg["volume"] / 100.0)
            self._player.setSource(QUrl.fromLocalFile(path))
            self._player.play()
            return True
        except Exception:
            logger.exception("外部播报播放失败：%s", path)
            return False

    def _player_busy(self) -> bool:
        """音频通道当前是否正在出声（判断能否立即播报）。刚 ``play()`` 完文件还在加载时状态仍是「停止」，也算在出声；
        收到「播完」通知的那一刻算空出来了。"""
        if self._player is None:
            return False
        try:
            from PySide6.QtMultimedia import QMediaPlayer

            status = self._player.mediaStatus()
            if status in self._terminal_statuses:
                return False
            return (status == QMediaPlayer.MediaStatus.LoadingMedia
                    or self._player.playbackState() == QMediaPlayer.PlaybackState.PlayingState)
        except Exception:
            return False

    def _on_media_status(self, status) -> None:
        """一条音频播完（或者播不了）：轮到排队的。

        **刻意不在本方法里 import QtMultimedia**：终止态枚举在 ``_ensure_player``
        成功创建播放器时缓存到 ``self._terminal_statuses``。这样本方法没有 Qt
        导入（Linux 上 QtMultimedia 会拖 libpulse 等系统库，缺失即 ImportError），
        也让单元测试无需为了拿枚举值去导入 QtMultimedia——CI 的 ubuntu 作业正是
        因为测试里那次导入而红过。
        """
        if status in self._terminal_statuses:
            self._drain()

    def _ensure_player(self) -> bool:
        if self._player is not None:
            return True
        try:
            from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer

            self._player = QMediaPlayer()
            self._audio_out = QAudioOutput()
            self._player.setAudioOutput(self._audio_out)
            # 缓存终止态枚举，供 _on_media_status 判空时使用（见该方法的说明）。
            self._terminal_statuses = (
                QMediaPlayer.MediaStatus.EndOfMedia,
                QMediaPlayer.MediaStatus.InvalidMedia,
            )
            self._player.mediaStatusChanged.connect(self._on_media_status)
            return True
        except Exception:
            logger.exception("创建 QMediaPlayer 失败（检查 QtMultimedia ffmpegmediaplugin）")
            return False

    # ------------------------------------------------------------ 提示
    def _bubble(self, text: str) -> None:
        """肥鱼气泡展示报时文字（受 voice_chime_show_bubble 开关控制）。

        设置窗口打开等场景下 window.show_bubble 会被抑制（_bubble_suppressed），
        报时属用户主动关注事件，此时直接经肥鱼气泡位（_speech_bubble）展示，
        避免“只听声不见字”。

        飞行期是唯一的例外：这是**瞬时**状态（鱼被撞飞几秒），此时连直写也
        禁掉（鱼飞行过程中不弹气泡），也不排队、不改道系统通知——一次性播报
        丢弃即可，落地后正常。判据统一走 ``window_alerts`` 的门禁助手（惰性
        import：本模块顶层不 import Qt，见文件头）。
        """
        if not self._cfg.get("show_bubble", True):
            return
        from . import window_alerts
        app = self._app
        win = getattr(app, "win", None)
        if win is not None and win.isVisible():
            if window_alerts.sprite_in_flight(win):
                return
            suppressed = window_alerts.bubble_blocked(win)
            if not suppressed:
                try:
                    win.show_bubble(text, duration_ms=self.BUBBLE_DURATION_MS)
                    return
                except Exception:
                    logger.exception("气泡展示失败")
            try:
                bubble = getattr(win, "_speech_bubble", None)
                rect = win.visible_content_rect()
                scale = getattr(win, "scale", 1.0)
                if bubble is not None and rect is not None:
                    bubble.show_text(
                        text,
                        rect,
                        self.BUBBLE_DURATION_MS,
                        pet_scale=scale,
                        subtitle="",
                    )
                    return
            except Exception:
                logger.exception("报时气泡降级展示失败")
        notify = getattr(app, "system_notify", None)
        if callable(notify):
            try:
                notify(t("voice.chime.title"), text)
            except Exception:
                logger.exception("桌面通知失败")

    def _notify_missing_tts(self) -> None:
        msg = t("voice.chime.no_edge_tts")
        logger.warning(msg)
        self._bubble(msg)

    def _announce_voice_substitution(self, note: str) -> None:
        """配置音色已失效的说明：同一进程只弹一次，别每次报时都刷屏。"""
        if note in _VOICE_SUBSTITUTION_NOTICES:
            logger.debug("已提示过：%s", note)
            return
        _VOICE_SUBSTITUTION_NOTICES.add(note)
        logger.warning(note)
        self._bubble(note)

    def _release_stale_busy(self) -> None:
        """合成线程异常未回调时复位 _busy；否则报时/预合成会被永久跳过。"""
        if not self._busy:
            return
        if time.monotonic() - self._busy_since < _SYNTH_TIMEOUT_S:
            return
        logger.warning("语音合成超时未回调，复位合成锁（%.0fs）", _SYNTH_TIMEOUT_S)
        self._busy = False
        self._synthesis_role = "play"
        self._drain()

    # ------------------------------------------------------------ 缓存维护
    def _prune_cache(self) -> None:
        """缓存超上限时按修改时间清理最旧文件（节流，避免每次配置变更全扫）。"""
        now = time.monotonic()
        if self._last_prune_at and now - self._last_prune_at < _PRUNE_MIN_INTERVAL_S:
            return
        self._last_prune_at = now
        try:
            if not self._cache_dir.is_dir():
                return
            files = sorted(
                (p for p in self._cache_dir.glob("*.mp3")),
                key=lambda p: p.stat().st_mtime,
            )
            abandoned = [p for p in self._cache_dir.glob("*.part") if time.time() - p.stat().st_mtime > 3600]    # 合成中途退出留下的
            for old in files[: max(0, len(files) - self.MAX_CACHE_FILES)] + abandoned:
                try:
                    old.unlink(missing_ok=True)
                except OSError:
                    logger.debug("清理语音缓存失败：%s", old)
        except OSError:
            logger.debug("语音缓存目录不可访问：%s", self._cache_dir)
