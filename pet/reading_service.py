# -*- coding: utf-8 -*-
"""长材料朗读的 Qt 侧：一次一个任务、在哪个线程合成、结果怎么回界面线程。切段、合成、清点都在 ``reading``（ADR 0025）。

三种来源：

- **复习笔记**（``start_review``）：标题 + 要点 + 我的话念成一段，存进肥鱼自己管的朗读缓存
  ``<数据目录>/reading_cache/<指纹>.mp3``。指纹盖着要念的字、音色、模型、码率，所以笔记没改就不再合成；每个
  复习任务跑完按设置里的上限清一次缓存（最旧的先删）。
- **收件箱文件**（``start_inbox``）：``<朗读目录>/inbox`` 里的一个 ``.md`` / ``.txt``，念成 ``<朗读目录>/<文件名>.mp3``，
  已经有同名的就加 `` (2)``。朗读库里的东西这里只会多、不会少。
- **贴一段字**（``start_text``，朗读页最上面那一块）：用户贴进来的一大段字，模型、保存目录、文件名在页面上选；同样从不覆盖。
  目录是用户在窗口里指的那个，不建目录。页面发不起这一种。

**朗读总是用 MiniMax**（设置里的音色 / 模型 / 平台，码率 64 kbps；收件箱和贴字的每次请求可以另带一个音色），不管「用哪个服务合成语音」选的是谁——那个选择管的是
肥鱼自己出声；长材料要的是稳定的音色和不限长度，免费的那个接口两样都不保证。没有密钥就是 ``no_key``，不退回别的服务。

线程：``start_*`` / ``cancel`` / ``listen`` / ``adopt`` 都在界面线程上，只查表、看一眼缓存文件在不在、起线程；读钥匙串、读收件箱文件、
联网合成、写文件、清缓存全在 daemon 线程里，结果和进度经排队信号回来。``stop()`` 之后晚到的结果作废。

页面只拿得到不透明的标识：复习笔记按「这张卡给过页面」的表查（``listen`` 登记）、收件箱和朗读库按最近一次清点的表查
（``adopt``）。页面送回来的字符串从不拼进路径。

信号 ``started(手动?)`` / ``finished(ReadingResult, 手动?)`` 和别的服务同一个样子，运行记录接在上面
（``run_recording.reading_outcome``：只记字数、段数、秒数、字节数，不记标题、路径、正文）。
"""
from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication

from . import minimax_tts, reading, tts_health
from . import tts_settings
from .i18n import t

log = logging.getLogger(__name__)

JOB = "reading"                         # 运行记录里的任务名（= run_recording.READING）
SYNTH_TIMEOUT_S = 180.0                 # 一段最长九千计费字符，合成比报时那种短句慢得多：等久一点
_REVIEW_KNOWN_MAX = 200                 # 「给过页面的卡」这张表最多记这么多条
_REVIEW_AUDIO_MAX = 500                 # 缓存音频的标识表最多记这么多条（缓存被清掉的那些查到了也读不出来，404）


def _spawn_thread(target: Callable[[], None]) -> None:
    threading.Thread(target=target, daemon=True, name="pet-reading").start()


@dataclass
class ReadingResult:
    """一次朗读任务的结果。``state``：ok / stopped（取消）/ no_key / no_drive / missing / too_large / empty /
    needs_confirm（收件箱文件变长了，比点头时的估价贵，没发出去）/ failed。
    几个数是**真的发出去**的量（失败、取消时是已经合成的那几段——它们已经计费了）。"""

    ok: bool = False
    state: str = "failed"
    source: str = ""                    # review / inbox / paste
    model: str = ""
    chars: int = 0
    billed: int = 0                     # 事前按规则估的计费字符
    actual: int = 0                     # 服务回的计费字符之和；有一段没回就是 0（不拿半截数冒充）
    chunks: int = 0
    bytes: int = 0
    seconds: float = 0.0
    code: int = 0                       # 失败时服务给的错误码（MiniMaxError.code）；别的失败是 0
    audio: str = ""                     # 做出来的那段音频给页面用的标识（不进运行记录）
    path: str = ""                      # 写出来的文件：只给朗读页的「贴一段字」用（写明存哪了、打开文件夹），不进运行记录和日志


def review_text(note) -> str:
    """一条复习笔记念什么：标题、要点、我的话（两个小标题跟界面语言）。"""
    parts = [f"# {note.title}"]
    if str(note.points or "").strip():
        parts += [f"## {t('panorama.ui.review_points')}", str(note.points)]
    if str(note.words or "").strip():
        parts += [f"## {t('panorama.ui.review_words')}", str(note.words)]
    return reading.speakable("\n\n".join(parts))


class ReadingService(QObject):
    changed = Signal()                  # 页面该重画了：任务开始、每合成完一段、结束、取消
    started = Signal(bool)
    finished = Signal(object, bool)
    _progress = Signal(int, int, int)   # 后台线程 → 界面线程：(第几轮, 做完几段, 一共几段)
    _done = Signal(int, object, object)  # 后台线程 → 界面线程：(第几轮, ReadingResult, 写出来的文件或 None)

    CACHE_UNIT = 1 << 20                # 设置里的上限按 MB 写

    def __init__(self, config, *, synth: Callable | None = None, key: Callable[[], str] | None = None,
                 spawn: Callable | None = None, clock: Callable[[], float] | None = None, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._config = config
        self._synth = synth or minimax_tts.synthesize
        self._key = key or minimax_tts.api_key
        self._spawn = spawn or _spawn_thread
        self._clock = clock or time.monotonic
        self._generation = 0
        self._job: dict | None = None               # 正在跑的那个：{source, key, name, done, total, stopping}
        self._last: dict | None = None              # 上一个跑完的：{source, key, state, code}，贴的字再带 {chunks, path, model, billed, actual}
        self.picked = 0                             # 页面上「选择…」挑过几次目录：页面看它变了才换输入框里的字
        self._stop = threading.Event()
        self._source = ""
        self._review: dict[str, str] = {}                 # 给过页面的卡：笔记路径 → 要念的字
        self._review_audio: dict[str, Path] = {}          # 音频标识 → 缓存里的文件
        self._inbox: dict[str, dict] = {}                 # 最近一次清点的收件箱：标识 → {name, usd}
        self._library_audio: dict[str, Path] = {}         # 最近一次清点的朗读库：标识 → 文件
        self._progress.connect(self._on_progress)
        self._done.connect(self._on_done)
        app = QApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self.stop)

    # ---------------------------------------------------------- 读
    def settings(self) -> dict:
        return tts_settings.normalize(self._config.get(tts_settings.CONFIG_KEY))

    def cache_dir(self) -> Path:
        return Path(self._config.dir) / reading.CACHE_DIR

    @property
    def busy(self) -> bool:
        return self._job is not None

    @property
    def source(self) -> str:
        """最近一个任务（正在跑的，或者刚跑完的）念的是哪一种：review / inbox / paste；还没跑过是空串。
        应用拿它决定 ``changed`` 之后要不要重画复习页——一本书几十段，犯不上每段都把笔记重读一遍。"""
        return self._source

    def snapshot(self) -> dict:
        """（界面线程）朗读页的 provider 在请求线程上干活，开头回来拿这一份：设置、正在跑的、上一个的结果、缓存目录。"""
        return {"settings": self.settings(), "job": dict(self._job) if self._job else None,
                "last": dict(self._last) if self._last else None, "cache_dir": str(self.cache_dir()), "picked": self.picked}

    def listen(self, note) -> dict:
        """（界面线程）复习页的一张卡此刻能不能听：``{state, audio, progress, error, code, usd}``。

        ``state``：idle（还没合成过）/ generating（正在合成，``progress`` 是「2/5」）/ ready（缓存里有，``audio`` 是标识）/
        failed（上一次没成，``error`` 是那次的结果、``code`` 是服务的错误码）。顺手把这张卡记进「给过页面的卡」——
        ``start_review`` 只认这张表里的路径。花的是一次算指纹和一次看文件在不在。"""
        settings = self.settings()
        text = review_text(note)
        key = self._fingerprint(text, settings)
        self._review.pop(note.path, None)
        self._review[note.path] = text
        while len(self._review) > _REVIEW_KNOWN_MAX:
            self._review.pop(next(iter(self._review)))
        out = {"state": "idle", "audio": "", "progress": "", "error": "", "code": 0,
               "usd": reading.estimate_usd(text, settings["minimax_model"])}
        job, last = self._job, self._last
        if job is not None and job["source"] == "review" and job["key"] == note.path:
            out.update(state="generating", progress=f"{job['done']}/{job['total']}" if job["total"] else "")
        elif self._cached(key).is_file():
            out.update(state="ready", audio=self._adopt_cached(key))
        elif last is not None and last["source"] == "review" and last["key"] == note.path and last["state"] not in ("ok", "stopped"):
            out.update(state="failed", error=last["state"], code=last["code"])
        return out

    def adopt(self, inbox: dict, library: dict) -> None:
        """（界面线程）朗读页刚清点完：收件箱 ``{标识: {name, usd}}`` 和朗读库 ``{标识: 文件}`` 整张换掉。"""
        self._inbox = {str(item): {"name": str(row["name"]), "usd": float(row.get("usd") or 0.0)} for item, row in inbox.items()}
        self._library_audio = {str(item): Path(path) for item, path in library.items()}

    def audio_path(self, audio_id: str) -> Path | None:
        """（界面线程）页面要听这个标识：在自己的两张表里查，查不到就是没有。只查表，不碰磁盘。"""
        return self._review_audio.get(audio_id) or self._library_audio.get(audio_id)

    @staticmethod
    def _fingerprint(text: str, settings: dict) -> str:
        """这段字按**此刻**的设置念出来，缓存里叫什么。每次都现算：卡片画出来之后换了音色，文件也记在新音色下。"""
        return reading.cache_key(text, voice=settings["minimax_voice"], model=settings["minimax_model"], bitrate=reading.BITRATE)

    def _cached(self, key: str) -> Path:
        return self.cache_dir() / f"{key}{reading.AUDIO_SUFFIX}"

    def _adopt_cached(self, key: str) -> str:
        audio_id = f"r-{key[:24]}"
        self._review_audio.pop(audio_id, None)
        self._review_audio[audio_id] = self._cached(key)
        while len(self._review_audio) > _REVIEW_AUDIO_MAX:
            self._review_audio.pop(next(iter(self._review_audio)))
        return audio_id

    # ---------------------------------------------------------- 开始、取消
    def start_review(self, note_path: str, *, confirmed: bool = False) -> dict:
        """念一条复习笔记。``{state}``：started / ready（缓存里有，带 ``audio``，不合成）/ busy / missing（这张卡没给过页面）/
        needs_confirm（估价超过 ``reading.CONFIRM_USD``，带 ``usd``；页面问过之后带 ``confirmed`` 再来）/ failed（线程起不来）。"""
        if self._job is not None:
            return {"state": "busy"}
        text = self._review.get(note_path) if isinstance(note_path, str) else None
        if text is None:
            return {"state": "missing"}
        settings = self.settings()
        key = self._fingerprint(text, settings)
        if self._cached(key).is_file():
            return {"state": "ready", "audio": self._adopt_cached(key)}
        usd = reading.estimate_usd(text, settings["minimax_model"])
        if usd > reading.CONFIRM_USD and not confirmed:
            return {"state": "needs_confirm", "usd": usd}
        return self._launch("review", note_path, name="", text=text, target=self._cached(key))

    def start_inbox(self, file_id: str, *, voice: str = "", confirmed: bool = False) -> dict:
        """念收件箱里的一个文件。``{state}``：started / busy / missing（标识不在最近一次清点里）/ needs_confirm / failed。
        文件此刻还在不在、多大、目录在不在，到后台线程里才看（结果里的 no_drive / missing / too_large / empty）；
        清点之后变长了、比点头的估价贵的也在那里拦下（结果里的 needs_confirm）。
        ``voice``：只管这一次的音色，空 = 设置里的。"""
        if self._job is not None:
            return {"state": "busy"}
        known = self._inbox.get(file_id) if isinstance(file_id, str) else None
        if known is None:
            return {"state": "missing"}
        if known["usd"] > reading.CONFIRM_USD and not confirmed:
            return {"state": "needs_confirm", "usd": known["usd"]}
        return self._launch("inbox", file_id, name=known["name"], text=None, target=None, voice=voice,
                            agreed_usd=max(known["usd"], reading.CONFIRM_USD))

    def start_text(self, text: str, *, model: str, folder: str, name: str, voice: str = "", confirmed: bool = False) -> dict:
        """（界面线程，朗读页贴的一段字）把一段贴进来的字念成 ``<folder>/<name>.mp3``，已经有同名的就加 `` (2)``。
        ``{state}``：started / busy / empty / no_drive / missing（目录不在，这里不建）/ needs_confirm（带 ``usd``）/ failed。
        平台用设置里的；模型和音色用页面上选的（模型认不出、音色是空的按设置里的）。"""
        if self._job is not None:
            return {"state": "busy"}
        spoken = reading.speakable(str(text or ""))
        if not spoken.strip():
            return {"state": "empty"}
        root, where = reading.locate(folder)
        if where != "ok":
            return {"state": where}
        if model not in minimax_tts.MODELS:
            model = self.settings()["minimax_model"]
        usd = reading.estimate_usd(spoken, model)
        if usd > reading.CONFIRM_USD and not confirmed:
            return {"state": "needs_confirm", "usd": usd}
        target = root / f"{reading.safe_name(name)}{reading.AUDIO_SUFFIX}"
        return self._launch("paste", "paste", name="", text=spoken, target=target, model=model, voice=voice)

    def remember(self, **picked: str) -> None:
        """（界面线程）记下页面上这次选的（``paste_dir`` / ``paste_model`` / ``paste_voice`` / ``inbox_voice``），没变就不写盘。
        写不进去只记日志：念书比记性重要。"""
        try:
            before = self.settings()
            value = tts_settings.normalize({**before, **picked})
            if value == before:
                return
            self._config.set(tts_settings.CONFIG_KEY, value)
            self._config.save(refresh=False)      # 这几项只有朗读自己读，现取现用
        except Exception:  # noqa: BLE001
            log.exception("朗读：记不下页面上这次选的")

    def folder_picked(self, folder: str) -> None:
        """（界面线程）系统的选文件夹对话框挑好了：记下，让朗读页换上。"""
        self.picked += 1
        self.remember(paste_dir=folder)
        self.changed.emit()

    def cancel(self) -> str:
        """取消正在跑的任务：``stopping``（合成完手上这一段就停，半截文件删掉）/ ``idle``（没有任务）。"""
        if self._job is None:
            return "idle"
        self._stop.set()
        self._job["stopping"] = True
        self.changed.emit()
        return "stopping"

    def stop(self) -> None:
        """应用要退出：叫停、作废晚到的结果。"""
        self._generation += 1
        self._stop.set()
        self._job = None

    # ---------------------------------------------------------- 跑
    def _launch(self, source: str, key: str, *, name: str, text: str | None, target: Path | None,
                model: str = "", voice: str = "", agreed_usd: float = 0.0) -> dict:
        self._generation += 1
        generation, settings, stop = self._generation, self.settings(), threading.Event()
        if model:
            settings = {**settings, "minimax_model": model}
        if voice:
            settings = {**settings, "minimax_voice": voice}
        self._stop, self._source = stop, source
        self._job = {"source": source, "key": key, "name": name, "done": 0, "total": 0, "stopping": False}
        if source == "paste":                           # 页面的进度条从第一段起就要知道一共几段
            self._job["total"] = len(reading.chunks(text))
        synth, key_of, clock = self._synth, self._key, self._clock
        cache_dir, cap = self.cache_dir(), settings["reading_cache_mb"] * self.CACHE_UNIT
        self.started.emit(True)
        self.changed.emit()

        def progress(done: int, total: int) -> None:
            try:
                self._progress.emit(generation, done, total)
            except RuntimeError:
                pass  # 应用正在退出

        def run() -> None:
            result, out = _work(source, name, text, target, settings, synth=synth, key_of=key_of, clock=clock, stop=stop,
                                on_progress=progress, cache_dir=cache_dir, cache_cap=cap, agreed_usd=agreed_usd)
            try:
                self._done.emit(generation, result, out)
            except RuntimeError:
                pass  # 应用正在退出

        try:
            self._spawn(run)
        except Exception:  # noqa: BLE001
            log.exception("朗读：启动后台线程失败")
            self._job = None
            self.finished.emit(ReadingResult(source=source, model=settings["minimax_model"]), True)
            self.changed.emit()
            return {"state": "failed"}
        return {"state": "started"}

    def _on_progress(self, generation: int, done: int, total: int) -> None:
        if generation != self._generation or self._job is None:
            return
        self._job["done"], self._job["total"] = done, total
        self.changed.emit()

    def _on_done(self, generation: int, result: ReadingResult, out) -> None:
        if generation != self._generation or self._job is None:
            return
        job, self._job = self._job, None
        self._last = {"source": job["source"], "key": job["key"], "state": result.state, "code": result.code}
        if job["source"] == "paste":                    # 页面要写明合成了几段、花了多少、存到哪了
            self._last.update(chunks=result.chunks, path="", model=result.model, billed=result.billed, actual=result.actual)
        if result.ok and out is not None:
            if job["source"] == "paste":
                result.path = self._last["path"] = str(out)
            elif job["source"] == "inbox":               # 新文件马上能在页面上播，不用等下一次清点
                result.audio = reading.item_id("l", Path(out).name)
                self._library_audio[result.audio] = Path(out)
            else:
                result.audio = self._adopt_cached(Path(out).stem)
        log.info("朗读%s（%s）：%d 段 · %d 字符（预计计费 %d，服务报 %d）· %d 字节 · %.0f 秒%s",
                 "完成" if result.ok else "没成", result.source, result.chunks, result.chars, result.billed, result.actual,
                 result.bytes,
                 result.seconds, "" if result.ok else f" · {result.state} {result.code or ''}".rstrip())
        self.finished.emit(result, True)
        self.changed.emit()


def _work(source: str, name: str, text: str | None, target: Path | None, settings: dict, *, synth, key_of, clock, stop,
          on_progress, cache_dir: Path, cache_cap: int, agreed_usd: float) -> tuple[ReadingResult, Path | None]:
    """（后台线程）一个任务从头到尾。不碰 Qt、不抛：结果都折进 ``ReadingResult``。``agreed_usd``：收件箱文件最多花到这个数。"""
    result = ReadingResult(source=source, model=str(settings["minimax_model"]))
    started, out = clock(), None
    reported: list[int] = []

    def one(chunk: str) -> bytes:
        audio = synth(chunk, api_key=api_key, model=settings["minimax_model"], voice_id=settings["minimax_voice"],
                      region=settings["minimax_region"], bitrate=reading.BITRATE, timeout=SYNTH_TIMEOUT_S)
        result.chunks += 1
        result.chars += len(chunk)
        result.billed += reading.billed_chars(chunk)
        usage = getattr(audio, "billed", 0)
        if usage:
            reported.append(usage)
        result.actual = sum(reported) if len(reported) == result.chunks else 0
        return audio

    try:
        if stop.is_set():
            raise reading.Stopped()
        api_key = key_of()
        if not api_key:
            result.state = "no_key"
            return result, None
        if source == "inbox":
            root, where = reading.locate(settings["reading_dir"])
            if where != "ok":
                result.state = where
                return result, None
            entry = next((item for item in reading.inbox_files(root) if item.name == name), None)
            if entry is None:
                result.state = "missing"
                return result, None
            text = reading.speakable(reading.read_inbox(entry))
            if reading.estimate_usd(text, settings["minimax_model"]) > agreed_usd:
                result.state = "needs_confirm"
                return result, None
            target = root / f"{reading.safe_name(Path(name).stem)}{reading.AUDIO_SUFFIX}"
        elif source == "review":
            cache_dir.mkdir(parents=True, exist_ok=True)
        if not str(text or "").strip():
            result.state = "empty"
            return result, None
        info = reading.synthesize_to(text, target, synth=one, should_stop=stop.is_set, on_progress=on_progress, sleep=stop.wait)
        out, result.bytes, result.ok, result.state = info["path"], info["bytes"], True, "ok"
        tts_health.record(tts_health.MINIMAX, True)
    except reading.Stopped:
        result.state = "stopped"
    except reading.TooLarge:
        result.state = "too_large"
    except minimax_tts.MiniMaxError as exc:
        result.state, result.code = ("no_key", 0) if exc.code == minimax_tts.NO_KEY else ("failed", exc.code)
        if exc.code not in (minimax_tts.NO_KEY, minimax_tts.BAD_INPUT):     # 这两种不是服务的问题
            tts_health.record(tts_health.MINIMAX, False, code=exc.code, detail=exc.message)
    except FileNotFoundError:
        result.state = "missing"
    except Exception as exc:  # noqa: BLE001 - 线程不许带病退出。日志里只记异常的种类：它的文字里可能带着文件名
        log.warning("朗读：任务出错（%s）", type(exc).__name__)
        result.state = "failed"
    finally:
        result.seconds = round(clock() - started, 2)
        if source == "review":
            try:
                reading.prune(cache_dir, cache_cap, keep=out)
            except (OSError, ValueError):
                log.warning("朗读：清缓存失败", exc_info=True)
    return result, out
