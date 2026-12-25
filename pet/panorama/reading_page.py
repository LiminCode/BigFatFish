# -*- coding: utf-8 -*-
"""长材料朗读在配置全景上的那一半（ADR 0025，机制见 docs/reading.md）：

- **朗读页**（``/report/reading``，``provider``）：收件箱（每个文件多少字、大约多少钱、「朗读」）、朗读库（每个 mp3 多大、
  「播放」）、正在跑的任务（能取消）、占用（朗读库多大、朗读缓存多大和上限、超过提醒线的那句话）。页面上**没有删除**：
  朗读库是用户特意生成的，只告诉他占了多少、在哪，清理由他自己到文件夹里做。
- **长文转语音**（``/report/reading_paste``，``provider(paste=True)``，2026-12-22 从朗读页分出来，外壳和脚本共用）：贴进来的长文切段合成、接成一个 mp3，存到选的文件夹。动作里的 ``measure`` 数字数和段数、
  ``browse`` 让肥鱼弹系统的选文件夹对话框（浏览器拿不到本机路径）、``start``（``source: paste``）开始、``open_folder`` 打开
  刚写出文件的那个文件夹（路径在服务手里，页面不送）。
- **音色按次选**：上面两页各有一个音色下拉（默认「跟设置一样」），``start`` 带着 ``voice``，只管这一次请求；选过的记在
  ``tts.inbox_voice`` / ``tts.paste_voice``。复习卡不选：它的缓存按音色存，换一次就要重新花一次钱。
- **复习卡上的「朗读」**（``listen_card``，``reports.review_page`` 调）：这张卡能不能听、正在生成到第几段、上次为什么没成。
- **动作** ``POST /api/actions/reading``（``action``）：``{op: start, source: review, path}`` / ``{op: start, source: inbox, id}`` /
  ``{op: cancel}``。估价超过 ``reading.CONFIRM_USD`` 而请求里没带 ``confirmed``，回 ``needs_confirm`` 和那句带数字的话——
  页面先问（它手里本来就有那句话，这一道是兜底），用户点了「是」再带着 ``confirmed`` 来。

provider 要读收件箱里的文件（数字数）、读钥匙串（有没有密钥），所以标了 ``off_gui``：服务在请求线程上调它，它只回两次
界面线程——开头拿设置和任务状态（``ReadingService.snapshot``），结尾把清点出来的标识表交回去（``adopt``）。
条目的标识是不透明的（``reading.item_id``），页面数据里不带任何路径；朗读目录本身的路径只出现在说明文字里。

隐私：文件名和笔记内容只经带令牌的接口给本机浏览器，不进日志、不进运行记录。
"""
from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Callable

from .. import minimax_tts, reading, tts_settings
from ..i18n import t
from .actions import ActionError
from .render import own_window

REPORT = "reading"                      # 朗读页的报告名（/report/reading）
PASTE_REPORT = "reading_paste"          # 长文转语音那一页（/report/reading_paste）
PAGE = "reading"                        # 外壳和界面文字用哪一套（render.PAGE_SHELLS）
ACTION = "reading"                      # 页面上的动作名
SETTINGS_GROUP = "reading"              # 「设置」翻到配置全景的哪一组：朗读页看目录和容量，贴字那一页看音色和模型
PASTE_SETTINGS_GROUP = "tts"
MB, GB = 1 << 20, 1 << 30
WARN_UNIT = GB                          # 设置里的提醒线按 GB 写
_MEASURE_MAX = 600                      # 「这个文件多少字」的缓存最多记这么多个
_NAME_HEAD = 30                         # 贴一段字没填文件名时，取第一行的这么多个字
#: ``start_text`` 没开始的几种 → 给人看的那句话
_PASTE_REFUSED = {"busy": "reading.paste.busy", "empty": "reading.error.empty", "no_drive": "reading.paste.no_drive",
                  "missing": "reading.paste.missing"}
#: 服务的错误码 → 给人看的那句话的键（``reading.error.<键>``）；不在这里的码说「错误码 N」
_CODE_WORDS = {1008: "balance", 1004: "bad_key", 2049: "bad_key", reading.RATE_LIMIT_CODE: "rate_limit",
               minimax_tts.NETWORK: "network", 20132: "bad_voice", 2054: "bad_voice", 2042: "bad_voice", 2043: "voice_model"}
_STATE_WORDS = ("no_key", "no_drive", "missing", "too_large", "empty", "needs_confirm")


def size_text(count: int) -> str:
    for unit, step in (("GB", GB), ("MB", MB), ("KB", 1 << 10)):
        if count >= step:
            return f"{count / step:.1f} {unit}"
    return f"{count} B"


def money(usd: float) -> str:
    """估价怎么写：不到一分钱不写成 $0.00。"""
    return t("reading.cost.tiny") if usd < 0.01 else t("reading.cost.about", usd=f"{usd:.2f}")


def failure_text(state: str, code: int = 0) -> str:
    """一次没成的朗读 → 一句整话（没密钥、盘不在、余额不足、限流、断网……）。"""
    if state in _STATE_WORDS:
        return t(f"reading.error.{state}", limit=reading.INBOX_MAX_BYTES // MB)
    if code in _CODE_WORDS:
        return t(f"reading.error.{_CODE_WORDS[code]}")
    return t("reading.error.code", code=code) if code else t("reading.error.failed")


def default_name(text: str, now: dt.datetime) -> str:
    """没填文件名时叫什么：要念的第一行（截短）+ 月日。"""
    head = next((line.strip() for line in reading.speakable(text[:2000]).splitlines() if line.strip()), "")
    head = head[:_NAME_HEAD].strip(" 。.!！?？,，:：;；")
    return f"{head or t('reading.paste.untitled')} {now:%m-%d}"


def paste_stats(text: str, model: str) -> str:
    """贴进来的字下面那一行：多少字、计费字符、切成几段、大约多少钱。"""
    spoken = reading.speakable(text)
    if not spoken.strip():
        return t("reading.paste.stats_empty", limit=reading.CHUNK_BILLED)
    return t("reading.paste.stats", chars=len(spoken), billed=reading.billed_chars(spoken),
             chunks=len(reading.chunks(spoken)), usd=money(reading.estimate_usd(spoken, model)))


def listen_card(service, note) -> dict:
    """（界面线程）复习页一张卡上的「朗读」：``{state, audio, progress, status, failed, confirm}``。
    ``confirm`` 非空 = 估价超过两毛，页面点「朗读」时先拿这句话问。"""
    info = service.listen(note)
    failed = info["state"] == "failed"
    confirm = t("reading.confirm.review", cost=f"{info['usd']:.2f}") if info["usd"] > reading.CONFIRM_USD and info["state"] != "ready" else ""
    return {"state": info["state"], "audio": info["audio"], "progress": info["progress"],
            "status": failure_text(info["error"], info["code"]) if failed else "", "failed": failed, "confirm": confirm}


def action(service_of: Callable[[], object], *, choose_folder: Callable[[str], None] | None = None,
           open_folder: Callable[[str], None] | None = None,
           now: Callable[[], dt.datetime] = dt.datetime.now) -> Callable[[object], dict]:
    """``POST /api/actions/reading``，在界面线程上跑（只查表、起线程，不等合成）。回 ``{op, state, …}``：

    - ``measure`` ``{text, model}``：回 ``stats`` 那一行字；``browse`` ``{folder}``：弹系统对话框，马上回 ``opened``
      （挑好了服务会发 ``changed``，页面自己换上）；``open_folder``：打开上次贴一段字写出文件的文件夹；
    - ``start`` 都能带 ``voice``（MiniMax 的 voice_id，只管这一次；没给或空 = 设置里的），复习笔记不看它；
    - ``start`` ``{source: paste, text, model, folder, name}``：``ReadingService.start_text``，没开始时带 ``message``；
    - ``start``：``ReadingService.start_review`` / ``start_inbox`` 的回答（started / ready 带 ``audio`` / busy / missing /
      failed），``needs_confirm`` 时带 ``confirm``（那句带数字的话）；
    - ``cancel``：``stopping`` / ``idle``。

    动作不认识 400 ``bad_op``，来源不认识 400 ``bad_source``，没给那一项的路径 / 标识 400 ``bad_item``，没接朗读服务 503
    ``unavailable``。页面送来的路径和标识只拿去查表（查不到是 ``missing``），不拼进任何文件路径。"""
    def run(body) -> dict:
        body = body if isinstance(body, dict) else {}
        op = body.get("op")
        if op not in ("start", "cancel", "measure", "browse", "open_folder"):
            raise ActionError(400, "bad_op")
        service = service_of()
        if service is None:
            raise ActionError(503, "unavailable")
        if op == "cancel":
            return {"op": op, "state": service.cancel()}

        def field(name: str) -> str:
            value = body.get(name)
            return value if isinstance(value, str) else ""

        if op == "measure":
            model = field("model") if field("model") in minimax_tts.MODELS else service.settings()["minimax_model"]
            return {"op": op, "state": "ok", "stats": paste_stats(field("text"), model)}
        if op == "browse":
            if choose_folder is None:
                raise ActionError(503, "unavailable")
            choose_folder(field("folder"))
            return {"op": op, "state": "opened"}
        if op == "open_folder":
            last = service.snapshot()["last"]
            if open_folder is None or not last or not last.get("path"):
                return {"op": op, "state": "missing"}
            open_folder(str(Path(last["path"]).parent))
            return {"op": op, "state": "opened"}
        if body.get("source") == "paste":
            return _start_paste(service, field, body.get("confirmed") is True, now)
        source, confirmed = body.get("source"), body.get("confirmed") is True
        if source not in ("review", "inbox"):
            raise ActionError(400, "bad_source")
        item = body.get("path") if source == "review" else body.get("id")
        if not isinstance(item, str) or not item:
            raise ActionError(400, "bad_item")
        if source == "review":
            out = service.start_review(item, confirmed=confirmed)
        else:
            voice = tts_settings.clean_voice_id(body.get("voice"))
            out = service.start_inbox(item, voice=voice, confirmed=confirmed)
            if out["state"] == "started":
                service.remember(inbox_voice=voice)
        answer = {"op": op, "state": out["state"]}
        if out.get("audio"):
            answer["audio"] = out["audio"]
        if out["state"] == "needs_confirm":
            answer["confirm"] = t("reading.confirm.generic", cost=f"{out['usd']:.2f}")
        return answer
    return run


def _start_paste(service, field: Callable[[str], str], confirmed: bool, now: Callable[[], dt.datetime]) -> dict:
    text, folder, model = field("text"), field("folder").strip(), field("model")
    voice = tts_settings.clean_voice_id(field("voice"))
    out = service.start_text(text, model=model, folder=folder, name=field("name").strip() or default_name(text, now()),
                             voice=voice, confirmed=confirmed)
    answer = {"op": "start", "state": out["state"]}
    if out["state"] == "started":
        service.remember(paste_dir=folder, paste_voice=voice, **({"paste_model": model} if model in minimax_tts.MODELS else {}))
    elif out["state"] == "needs_confirm":
        answer["confirm"] = t("reading.confirm.generic", cost=f"{out['usd']:.2f}")
    else:
        answer["message"] = t(_PASTE_REFUSED.get(out["state"], "reading.error.failed"))
    return answer


def _usd(chars: int, rate: float) -> str:
    usd = chars * rate / 1_000_000
    return f"${usd:.2f}" if usd >= 0.01 else f"${usd:.4f}"


def bill_text(last: dict) -> str:
    """一次贴字合成花了多少：服务回了计费字符就按它算（旁边写上事前估计），没回就只能按估计。一段都没合成是空。"""
    estimate, actual = last.get("billed", 0), last.get("actual", 0)
    if not last.get("chunks") or not estimate:
        return ""
    rate = reading.USD_PER_MILLION.get(last.get("model", ""), max(reading.USD_PER_MILLION.values()))
    words = {"rate": f"{rate:g}", "model": last.get("model", ""), "estimate": f"{estimate:,}", "est_usd": _usd(estimate, rate)}
    if actual:
        return t("reading.paste.bill.actual", actual=f"{actual:,}", usd=_usd(actual, rate), **words)
    return t("reading.paste.bill.estimate", **words)


def _voice_block(settings: dict, chosen: str) -> dict:
    """页面上的「音色」下拉：第一个是「跟设置一样」（值是空串），然后内置的；上次手填的 voice_id 也列着。"""
    listed = [*minimax_tts.VOICES, *([chosen] if chosen and chosen not in minimax_tts.VOICES else [])]
    default = t("reading.voice.default", name=tts_settings.voice_name(settings["minimax_voice"]))
    return {"label": t("reading.voice.label"), "custom": t("reading.voice.custom"), "hint": t("reading.voice.custom_hint"), "value": chosen,
            "options": [{"value": "", "text": default}, *({"value": voice, "text": tts_settings.voice_name(voice)} for voice in listed)]}


def _paste_block(settings: dict, root: Path, job: dict | None, last: dict | None, picked: int) -> dict:
    """贴字那一页的主体：界面上的字、上次用的目录和模型、上一次贴的结果。"""
    words = {key: t(f"reading.paste.{key}") for key in
             ("placeholder", "model", "folder", "browse", "name", "name_hint", "start", "open_folder")}
    block = {"words": words, "models": list(minimax_tts.MODELS), "model": settings["paste_model"] or settings["minimax_model"],
             "folder": settings["paste_dir"] or str(root), "picked": picked, "busy": job is not None,
             "voice": _voice_block(settings, settings["paste_voice"]), "result": "", "bad": False, "can_open": False,
             "bill": "", "progress": None}
    if job is not None and job["source"] == "paste":
        done, total = job["done"], job["total"]
        block["progress"] = {"done": done, "total": total,
                             "text": t("reading.paste.stopping") if job["stopping"]
                             else t("reading.paste.progress", done=done, total=total)}
    if job is None and last is not None and last["source"] == "paste":
        chunks = last.get("chunks", 0)
        block["bill"] = bill_text(last)
        if last["state"] == "ok":
            block.update(result=t("reading.paste.done", path=last["path"], chunks=chunks), can_open=True)
        elif last["state"] == "stopped":
            block["result"] = t("reading.paste.stopped", chunks=chunks)
        else:
            billed = t("reading.paste.billed", chunks=chunks) if chunks else ""
            block.update(result=failure_text(last["state"], last["code"]) + billed, bad=True)
    return block


def provider(service_of: Callable[[], object], config, on_gui: Callable[[Callable[[], object]], object], *,
             key: Callable[[], str] | None = None, paste: bool = False) -> Callable[[], dict]:
    """朗读页的 provider；``paste`` = 长文转语音那一页（同一份数据的样子，只有贴字那一块，不碰收件箱和朗读库）。``service_of()`` 给 ``ReadingService``（没接上是 None）；``on_gui`` 把一件事送到界面线程上办。
    ``key``：钥匙串里有没有 MiniMax 的密钥怎么看（默认 ``minimax_tts.api_key``，用的时候才取；只看有没有，值不进页面数据）。

    「这个文件多少字、大约多少钱」要把文件读一遍、去掉标记：按（名字, 大小, 修改时间）记着，文件没动就不重读——
    任务每合成完一段页面就重画一次，不能每次都把收件箱读一遍。"""
    measured: dict[tuple, dict] = {}

    def measure(entry: reading.Entry, model: str) -> dict:
        """一个收件箱文件：念出来多少字（不算空白）、估价。读不了 / 太大 / 没字各有各的样子。"""
        slot = (entry.name, entry.size, entry.mtime, model)
        if slot not in measured:
            if entry.too_large:
                fact = {"state": "too_large", "chars": 0, "usd": 0.0}
            else:
                try:
                    text = reading.speakable(reading.read_inbox(entry))
                    fact = {"state": "idle" if text else "empty", "chars": len("".join(text.split())),
                            "usd": reading.estimate_usd(text, model)}
                except reading.TooLarge:
                    fact = {"state": "too_large", "chars": 0, "usd": 0.0}
                except OSError:
                    return {"state": "empty", "chars": 0, "usd": 0.0}       # 刚好被拿走了：这次不记，下次再看
            while len(measured) >= _MEASURE_MAX:
                measured.pop(next(iter(measured)))
            measured[slot] = fact
        return measured[slot]

    def build() -> dict:
        from .reports import theme

        service = service_of()
        titles = {REPORT: t("reading.title"), PASTE_REPORT: t("reading.paste.title")}
        mine, other = (PASTE_REPORT, REPORT) if paste else (REPORT, PASTE_REPORT)
        data = {"id": mine, "page": PAGE, "title": titles[mine], "other": {"report": other, "text": titles[other]}, "lists": not paste,
                "paste": None, "voice": None, "theme": "dark", "available": False,
                "unavailable_text": t("reading.unavailable"), "settings_focus": PASTE_SETTINGS_GROUP if paste else SETTINGS_GROUP,
                "notices": [], "job": None,
                "inbox": [], "inbox_empty": "", "library": [], "library_empty": "", "storage": {"library": "", "cache": "", "warn": ""}}
        if service is None:
            data["theme"] = on_gui(lambda: theme(config))
            return data
        snap = on_gui(lambda: {**service.snapshot(), "theme": theme(config)})
        settings, job, last = snap["settings"], snap["job"], snap["last"]
        data.update(theme=snap["theme"], available=True)
        root, where = reading.locate(settings["reading_dir"])
        if not (key or minimax_tts.api_key)():
            data["notices"].append({"kind": "no_key", "text": t("reading.error.no_key")})
        data["job"] = _job_line(job)
        if paste:                       # 到此为止：标识表（adopt）是朗读页那一份的，这一页不清点就不许交回去
            data["paste"] = _paste_block(settings, root, job, last, snap.get("picked", 0))
            return data
        data["voice"] = _voice_block(settings, settings["inbox_voice"])
        inbox_dir = root / reading.INBOX_DIR
        if where != "ok":
            data["notices"].append({"kind": where, "text": t(f"reading.notice.{where}", path=str(root), inbox=str(inbox_dir))})
        elif not inbox_dir.is_dir():
            data["notices"].append({"kind": "no_inbox", "text": t("reading.notice.no_inbox", inbox=str(inbox_dir))})
        inbox = reading.inbox_files(root) if where == "ok" else []
        shelf = reading.library_files(root) if where == "ok" else []
        known_inbox, known_shelf = {}, {}
        for entry in inbox:
            item, fact = reading.item_id("i", entry.name), measure(entry, settings["minimax_model"])
            known_inbox[item] = {"name": entry.name, "usd": fact["usd"]}
            data["inbox"].append(_inbox_row(item, entry, fact, job, last))
        for entry in shelf:
            item = reading.item_id("l", entry.name)
            known_shelf[item] = entry.path
            playable = entry.size <= reading.AUDIO_MAX_BYTES
            data["library"].append({"id": item, "name": entry.name, "playable": playable,
                                    "detail": t("reading.library.detail", size=size_text(entry.size), when=_when(entry.mtime)),
                                    "status": "" if playable else t("reading.library.too_large", limit=reading.AUDIO_MAX_BYTES // MB)})
        on_gui(lambda: service.adopt(known_inbox, known_shelf))
        data["inbox_empty"] = t("reading.inbox.empty", inbox=str(inbox_dir)) if where == "ok" and not inbox else ""
        data["library_empty"] = t("reading.library.empty") if where == "ok" and not shelf else ""
        used = reading.usage(root) if where == "ok" else {"files": 0, "bytes": 0}
        cached = reading.usage(snap["cache_dir"])
        over = used["bytes"] > settings["reading_warn_gb"] * WARN_UNIT
        data["storage"] = {
            "library": t("reading.storage.library", n=used["files"], size=size_text(used["bytes"]), path=str(root)),
            "cache": t("reading.storage.cache", n=cached["files"], size=size_text(cached["bytes"]), cap=settings["reading_cache_mb"]),
            "warn": t("reading.storage.warn", size=size_text(used["bytes"]), limit=settings["reading_warn_gb"], path=str(root)) if over else ""}
        return data

    build.off_gui = True            # type: ignore[attr-defined]
    build.page = PAGE               # type: ignore[attr-defined]
    return own_window(build, "reading-icon.svg", lambda: t("reading.paste.title" if paste else "reading.title"))


def _when(seconds: float) -> str:
    try:
        return dt.datetime.fromtimestamp(seconds).strftime("%Y-%m-%d %H:%M")
    except (OSError, OverflowError, ValueError):
        return ""


def _job_line(job: dict | None) -> dict | None:
    """正在跑的那个任务，在页面顶上的一行：念的是谁、到第几段、是不是已经在停。"""
    if job is None:
        return None
    who = (t("reading.job.inbox", name=job["name"]) if job["source"] == "inbox"
           else t("reading.job.paste") if job["source"] == "paste" else t("reading.job.review"))
    progress = t("reading.job.progress", done=job["done"], total=job["total"]) if job["total"] else t("reading.job.starting")
    return {"text": who + progress, "stopping": bool(job["stopping"])}


def _inbox_row(item: str, entry: reading.Entry, fact: dict, job: dict | None, last: dict | None) -> dict:
    """收件箱的一行。``state``：idle / generating / failed / too_large / empty；后两种没有「朗读」按钮。"""
    state, status = fact["state"], ""
    if state == "too_large":
        detail = t("reading.inbox.too_large", size=size_text(entry.size), limit=reading.INBOX_MAX_BYTES // MB)
    elif state == "empty":
        detail = t("reading.inbox.no_text")
    else:
        detail = t("reading.inbox.detail", chars=f"{fact['chars']:,}", cost=money(fact["usd"]))
        if job is not None and job["source"] == "inbox" and job["key"] == item:
            state = "generating"
        elif last is not None and last["source"] == "inbox" and last["key"] == item:
            if last["state"] == "ok":
                status = t("reading.inbox.done")
            elif last["state"] != "stopped":
                state, status = "failed", failure_text(last["state"], last["code"])
    confirm = (t("reading.confirm.inbox", name=entry.name, cost=f"{fact['usd']:.2f}", chars=f"{fact['chars']:,}")
               if fact["usd"] > reading.CONFIRM_USD else "")
    return {"id": item, "name": entry.name, "detail": detail, "state": state, "status": status, "confirm": confirm}


def audio_reader(lookup: Callable[[str], Path | None], on_gui: Callable[[Callable[[], object]], object]) -> Callable[[str], bytes]:
    """``GET /api/audio/<标识>`` 背后的那一步（``PanoramaService.read_audio`` 用）：标识拿到界面线程上查表（``lookup`` 是
    ``ReadingService.audio_path``），文件在这条请求线程上读。查不到 / 文件没了 404 ``unknown_audio``；超过
    ``reading.AUDIO_MAX_BYTES`` 413 ``too_large``（页面是把整个文件取成一段 blob 来播的）。"""
    def read(audio_id: str) -> bytes:
        path = on_gui(lambda: lookup(str(audio_id)))
        if path is None:
            raise ActionError(404, "unknown_audio")
        try:
            return reading.read_audio(path, max_bytes=reading.AUDIO_MAX_BYTES)
        except reading.TooLarge:
            raise ActionError(413, "too_large") from None
        except OSError:
            raise ActionError(404, "unknown_audio") from None
    return read
