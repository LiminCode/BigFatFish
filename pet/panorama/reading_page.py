# -*- coding: utf-8 -*-
"""长材料朗读在配置全景上的那一半（ADR 0025，机制见 docs/reading.md）：

- **朗读页**（``/report/reading``，``provider``）：收件箱（每个文件多少字、大约多少钱、「朗读」）、朗读库（每个 mp3 多大、
  「播放」）、正在跑的任务（能取消）、占用（朗读库多大、朗读缓存多大和上限、超过提醒线的那句话）。页面上**没有删除**：
  朗读库是用户特意生成的，只告诉他占了多少、在哪，清理由他自己到文件夹里做。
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

from .. import minimax_tts, reading
from ..i18n import t
from .actions import ActionError

REPORT = "reading"                      # 朗读页的报告名（/report/reading）
PAGE = "reading"                        # 外壳和界面文字用哪一套（render.PAGE_SHELLS）
ACTION = "reading"                      # 页面上的动作名
SETTINGS_GROUP = "tts"                  # 「设置」翻到配置全景的哪一组
MB, GB = 1 << 20, 1 << 30
WARN_UNIT = GB                          # 设置里的提醒线按 GB 写
_MEASURE_MAX = 600                      # 「这个文件多少字」的缓存最多记这么多个
#: 服务的错误码 → 给人看的那句话的键（``reading.error.<键>``）；不在这里的码说「错误码 N」
_CODE_WORDS = {1008: "balance", 1004: "bad_key", 2049: "bad_key", reading.RATE_LIMIT_CODE: "rate_limit",
               minimax_tts.NETWORK: "network"}
_STATE_WORDS = ("no_key", "no_drive", "missing", "too_large", "empty")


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


def listen_card(service, note) -> dict:
    """（界面线程）复习页一张卡上的「朗读」：``{state, audio, progress, status, failed, confirm}``。
    ``confirm`` 非空 = 估价超过两毛，页面点「朗读」时先拿这句话问。"""
    info = service.listen(note)
    failed = info["state"] == "failed"
    confirm = t("reading.confirm.review", cost=f"{info['usd']:.2f}") if info["usd"] > reading.CONFIRM_USD and info["state"] != "ready" else ""
    return {"state": info["state"], "audio": info["audio"], "progress": info["progress"],
            "status": failure_text(info["error"], info["code"]) if failed else "", "failed": failed, "confirm": confirm}


def action(service_of: Callable[[], object]) -> Callable[[object], dict]:
    """``POST /api/actions/reading``，在界面线程上跑（只查表、起线程，不等合成）。回 ``{op, state, …}``：

    - ``start``：``ReadingService.start_review`` / ``start_inbox`` 的回答（started / ready 带 ``audio`` / busy / missing /
      failed），``needs_confirm`` 时带 ``confirm``（那句带数字的话）；
    - ``cancel``：``stopping`` / ``idle``。

    动作不认识 400 ``bad_op``，来源不认识 400 ``bad_source``，没给那一项的路径 / 标识 400 ``bad_item``，没接朗读服务 503
    ``unavailable``。页面送来的路径和标识只拿去查表（查不到是 ``missing``），不拼进任何文件路径。"""
    def run(body) -> dict:
        body = body if isinstance(body, dict) else {}
        op = body.get("op")
        if op not in ("start", "cancel"):
            raise ActionError(400, "bad_op")
        service = service_of()
        if service is None:
            raise ActionError(503, "unavailable")
        if op == "cancel":
            return {"op": op, "state": service.cancel()}
        source, confirmed = body.get("source"), body.get("confirmed") is True
        if source not in ("review", "inbox"):
            raise ActionError(400, "bad_source")
        item = body.get("path") if source == "review" else body.get("id")
        if not isinstance(item, str) or not item:
            raise ActionError(400, "bad_item")
        out = service.start_review(item, confirmed=confirmed) if source == "review" else service.start_inbox(item, confirmed=confirmed)
        answer = {"op": op, "state": out["state"]}
        if out.get("audio"):
            answer["audio"] = out["audio"]
        if out["state"] == "needs_confirm":
            answer["confirm"] = t("reading.confirm.generic", cost=f"{out['usd']:.2f}")
        return answer
    return run


def provider(service_of: Callable[[], object], config, on_gui: Callable[[Callable[[], object]], object], *,
             key: Callable[[], str] | None = None) -> Callable[[], dict]:
    """朗读页的 provider。``service_of()`` 给 ``ReadingService``（没接上是 None）；``on_gui`` 把一件事送到界面线程上办。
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
        data = {"id": REPORT, "page": PAGE, "title": t("reading.title"), "theme": "dark", "available": False,
                "unavailable_text": t("reading.unavailable"), "settings_focus": SETTINGS_GROUP, "notices": [], "job": None,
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
        data["job"] = _job_line(job)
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
    return build


def _when(seconds: float) -> str:
    try:
        return dt.datetime.fromtimestamp(seconds).strftime("%Y-%m-%d %H:%M")
    except (OSError, OverflowError, ValueError):
        return ""


def _job_line(job: dict | None) -> dict | None:
    """正在跑的那个任务，在页面顶上的一行：念的是谁、到第几段、是不是已经在停。"""
    if job is None:
        return None
    who = t("reading.job.inbox", name=job["name"]) if job["source"] == "inbox" else t("reading.job.review")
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
