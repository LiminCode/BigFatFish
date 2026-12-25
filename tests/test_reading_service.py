# -*- coding: utf-8 -*-
"""长材料朗读的 Qt 侧（pet/reading_service.py）：一次一个任务、后台线程合成、结果排回界面线程；复习笔记的音频进
肥鱼自己管的缓存（有上限、最旧的先删），收件箱文件的音频进朗读库（从不覆盖、从不自动删）。

纪律：**不调真的 MiniMax、不读真的钥匙串**——合成和取密钥都是注入的假函数；目录全在 ``tmp_path``；样例文字中性。
"""
from __future__ import annotations

import datetime as dt
import json
import os
import threading
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

from pet import i18n
from pet import minimax_tts as mm
from pet import reading, run_journal, run_recording
from pet import tts_settings as ts
from pet.capture_review import ReviewNote
from pet.config import Config
from pet.reading_service import JOB, ReadingService, review_text

app = QApplication.instance() or QApplication([])
KEY = "sk-api-test-0000000000"
LONG = "\n".join(char * 3000 + "。" for char in "甲乙丙")           # 三段，每段计费 6002：切成三段


def _note(path="9-Learning/Notes/habit.md", title="Habit stacking", points="- point one\n- point two", words="Small habits."):
    return ReviewNote(path, title, "post", "https://example.com/a", "2026-11-25", dt.date(2026, 11, 25), 1, 0, 0, points, words)


class _Synth:
    """假的合成：记下每次请求，回一小段字节；``fail_at`` 那一次抛指定的错。"""

    def __init__(self):
        self.calls: list[dict] = []
        self.fail_at, self.error = 0, None
        self.during = None

    def __call__(self, text, **kwargs):
        self.calls.append({"text": text, **kwargs})
        if self.during is not None:
            self.during(len(self.calls))
        if self.fail_at and len(self.calls) == self.fail_at:
            raise self.error
        return f"<mp3:{len(self.calls)}>".encode()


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
    library = tmp_path / "Reading"
    (library / "inbox").mkdir(parents=True)
    config = Config(base=tmp_path / "cfg")
    config.set(ts.CONFIG_KEY, {"reading_dir": str(library), "minimax_voice": "voice-a", "minimax_model": "speech-2.8-hd",
                               "minimax_region": "china"})
    synth = _Synth()
    ticks = iter(range(0, 10_000, 7))
    service = ReadingService(config, synth=synth, key=lambda: KEY, spawn=lambda job: job(), clock=lambda: float(next(ticks)))
    events = []
    service.started.connect(lambda manual: events.append(("started", manual)))
    service.finished.connect(lambda result, manual: events.append(("finished", result, manual)))
    yield service, config, synth, library, events
    service.stop()


def _adopt(service, library) -> dict:
    """页面数据那一步做的事：清点收件箱和朗读库，把标识表交给服务。返回 {文件名: 标识}。"""
    model = service.settings()["minimax_model"]
    inbox = {reading.item_id("i", entry.name): {
        "name": entry.name, "usd": 0.0 if entry.too_large else reading.estimate_usd(reading.speakable(reading.read_inbox(entry)), model)}
        for entry in reading.inbox_files(library)}
    shelf = {reading.item_id("l", entry.name): entry.path for entry in reading.library_files(library)}
    service.adopt(inbox, shelf)
    return {row["name"]: item for item, row in inbox.items()}


# ───────────────────────── 复习笔记：进缓存 ─────────────────────────

def test_a_review_note_is_synthesised_once_into_the_app_cache(setup):
    service, config, synth, library, events = setup
    note = _note()
    assert service.listen(note)["state"] == "idle"
    assert service.start_review(note.path) == {"state": "started"}
    (call,) = synth.calls
    assert call["text"] == review_text(note) == "Habit stacking.\n要点。\npoint one.\npoint two.\n我的话。\nSmall habits."
    assert (call["api_key"], call["model"], call["voice_id"], call["region"], call["bitrate"]) == (
        KEY, "speech-2.8-hd", "voice-a", "china", 64000), "朗读用设置里的 MiniMax 音色 / 模型 / 平台，码率 64 kbps"
    cache = config.dir / reading.CACHE_DIR
    (cached,) = list(cache.iterdir())
    key = reading.cache_key(review_text(note), voice="voice-a", model="speech-2.8-hd", bitrate=64000)
    assert cached.name == f"{key}.mp3" and cached.read_bytes() == b"<mp3:1>"
    state = service.listen(note)
    assert state["state"] == "ready" and service.audio_path(state["audio"]) == cached
    assert "habit" not in state["audio"] and ".." not in state["audio"]
    assert [event[0] for event in events] == ["started", "finished"] and events[0][1] is True
    result = events[1][1]
    assert (result.ok, result.state, result.source, result.chunks, result.bytes, result.model) == (True, "ok", "review", 1, 7, "speech-2.8-hd")
    assert result.chars == len(call["text"]) and result.billed == reading.billed_chars(call["text"]) and result.seconds == 7.0
    assert list(library.iterdir()) == [library / "inbox"], "复习笔记的音频不进朗读库"


def test_an_unchanged_note_is_a_cache_hit_and_is_not_synthesised_again(setup, tmp_path):
    service, config, synth, _library, events = setup
    note = _note()
    service.listen(note)
    service.start_review(note.path)
    ready = service.listen(note)
    again = service.start_review(note.path)
    assert again == {"state": "ready", "audio": ready["audio"]} and len(synth.calls) == 1 and len(events) == 2, "没起任务、没花钱"
    fresh = ReadingService(config, synth=synth, key=lambda: KEY, spawn=lambda job: job())      # 肥鱼重启之后
    assert fresh.listen(note)["state"] == "ready" and fresh.start_review(note.path)["state"] == "ready" and len(synth.calls) == 1
    edited = _note(words="Small habits compound.")
    assert service.listen(edited)["state"] == "idle", "笔记改了：是另一段音频"
    config.set(ts.CONFIG_KEY, {**config.get(ts.CONFIG_KEY), "minimax_voice": "voice-b"})
    assert service.listen(note)["state"] == "idle", "换了音色：也是另一段"
    fresh.stop()


def test_a_voice_changed_after_the_card_was_drawn_still_lands_under_the_right_fingerprint(setup):
    """卡片画出来之后、点「朗读」之前换了音色：合成用的是新音色，文件也得记在新音色的指纹下——不然下次又当没合成过，再花一次钱。"""
    service, config, synth, _library, _events = setup
    note = _note()
    service.listen(note)
    config.set(ts.CONFIG_KEY, {**config.get(ts.CONFIG_KEY), "minimax_voice": "voice-b"})
    assert service.start_review(note.path) == {"state": "started"} and synth.calls[0]["voice_id"] == "voice-b"
    key = reading.cache_key(review_text(note), voice="voice-b", model="speech-2.8-hd", bitrate=64000)
    assert [path.name for path in (config.dir / reading.CACHE_DIR).iterdir()] == [f"{key}.mp3"]
    assert service.listen(note)["state"] == "ready" and service.start_review(note.path)["state"] == "ready" and len(synth.calls) == 1


def test_only_notes_the_page_was_given_can_be_started(setup):
    service, _config, synth, _library, events = setup
    for path in ("9-Learning/Notes/habit.md", "../../config.json", "C:\\Windows\\win.ini", ""):
        assert service.start_review(path) == {"state": "missing"}
    assert synth.calls == [] and events == []
    assert service.audio_path("r-unknown") is None and service.audio_path("../x") is None


def test_progress_is_visible_while_generating(setup):
    service, _config, synth, _library, _events = setup
    note = _note(points=LONG)
    service.listen(note)
    seen, changes = [], []
    service.changed.connect(lambda: changes.append(1))
    synth.during = lambda count: seen.append(service.listen(note))
    service.start_review(note.path, confirmed=True)
    assert [(state["state"], state["progress"]) for state in seen] == [("generating", ""), ("generating", "1/3"), ("generating", "2/3")]
    assert service.listen(note)["state"] == "ready" and len(changes) >= 5, "开始、每段、结束都叫页面重画"


# ───────────────────────── 缓存自己管，朗读库不碰 ─────────────────────────

def test_the_cache_is_pruned_after_each_job_and_the_library_is_never_touched(setup, monkeypatch):
    service, config, _synth, library, _events = setup
    monkeypatch.setattr(ReadingService, "CACHE_UNIT", 1)                          # 「50 MB」当 50 字节用
    config.set(ts.CONFIG_KEY, {**config.get(ts.CONFIG_KEY), "reading_cache_mb": 50})
    cache = config.dir / reading.CACHE_DIR
    cache.mkdir(parents=True)
    for index in range(4):
        old = cache / f"old-{index}.mp3"
        old.write_bytes(b"x" * 20)
        os.utime(old, (1_700_000_000 + index, 1_700_000_000 + index))
    for name in ("book.mp3", "ancient.mp3"):
        (library / name).write_bytes(b"y" * 5000)
        os.utime(library / name, (1_600_000_000, 1_600_000_000))
    note = _note()
    service.listen(note)
    service.start_review(note.path)
    left = sorted(path.name for path in cache.iterdir())
    assert len(left) == 3 and left[-2:] == ["old-2.mp3", "old-3.mp3"], "最旧的两个走了，刚做的那个和较新的留着（7 + 20 + 20 ≤ 50）"
    assert service.listen(note)["state"] == "ready"
    assert sorted(path.name for path in library.iterdir()) == ["ancient.mp3", "book.mp3", "inbox"], "朗读库再大也不删"


# ───────────────────────── 收件箱文件：进朗读库 ─────────────────────────

def test_an_inbox_file_is_read_into_the_library_and_never_overwrites(setup):
    service, _config, synth, library, events = setup
    (library / "inbox" / "第三章 习惯.md").write_text("# 第三章\n\n把新习惯接在旧习惯后面。\n", encoding="utf-8")
    ids = _adopt(service, library)
    assert service.start_inbox(ids["第三章 习惯.md"]) == {"state": "started"}
    assert synth.calls[0]["text"] == "第三章。\n把新习惯接在旧习惯后面。" and synth.calls[0]["bitrate"] == 64000
    assert (library / "第三章 习惯.mp3").read_bytes() == b"<mp3:1>"
    result = events[-1][1]
    assert (result.state, result.source) == ("ok", "inbox") and service.audio_path(result.audio) == library / "第三章 习惯.mp3"
    assert service.start_inbox(ids["第三章 习惯.md"]) == {"state": "started"}
    assert (library / "第三章 习惯 (2).mp3").read_bytes() == b"<mp3:2>" and (library / "第三章 习惯.mp3").read_bytes() == b"<mp3:1>"
    assert (library / "inbox" / "第三章 习惯.md").exists(), "收件箱里的原文不动"
    assert not any(path.name.endswith(".part") for path in library.iterdir())


def test_inbox_ids_are_looked_up_never_joined_into_a_path(setup, tmp_path):
    service, _config, synth, library, _events = setup
    (tmp_path / "private.md").write_text("private", encoding="utf-8")
    (library / "inbox" / "a.md").write_text("ok", encoding="utf-8")
    _adopt(service, library)
    for bad in ("../private.md", str(tmp_path / "private.md"), "a.md", "i-0000", ""):
        assert service.start_inbox(bad) == {"state": "missing"}
    assert synth.calls == []


def test_an_expensive_item_wants_a_yes_first(setup):
    service, _config, synth, library, _events = setup
    (library / "inbox" / "book.txt").write_text("一本书。", encoding="utf-8")
    item = reading.item_id("i", "book.txt")
    service.adopt({item: {"name": "book.txt", "usd": 0.21}}, {})
    asked = service.start_inbox(item)
    assert asked["state"] == "needs_confirm" and asked["usd"] == 0.21 and synth.calls == []
    assert service.start_inbox(item, confirmed=True) == {"state": "started"} and len(synth.calls) == 1
    service.adopt({item: {"name": "book.txt", "usd": 0.20}}, {})
    assert service.start_inbox(item) == {"state": "started"}, "正好两毛不问"
    pricey = _note(points="贵" * 3000)                                             # 6000+ 计费字符 × $100 / 百万 > $0.20
    assert service.listen(pricey)["usd"] > reading.CONFIRM_USD
    assert service.start_review(pricey.path)["state"] == "needs_confirm"
    assert service.start_review(pricey.path, confirmed=True) == {"state": "started"}


@pytest.mark.parametrize("listed, confirmed", [(10, False), (1500, True)])
def test_a_file_that_grew_past_what_was_agreed_is_not_sent(setup, listed, confirmed):
    """列出来之后文件变长了：按列出来时的估价点的头（或者便宜得不用问），不能拿来念一个贵得多的。"""
    service, _config, synth, library, events = setup
    book = library / "inbox" / "book.txt"
    book.write_text("贵" * listed, encoding="utf-8")
    ids = _adopt(service, library)
    book.write_text("贵" * 60_000, encoding="utf-8")

    assert service.start_inbox(ids["book.txt"], confirmed=confirmed) == {"state": "started"}
    result = events[-1][1]
    assert (result.ok, result.state, result.chunks) == (False, "needs_confirm", 0) and synth.calls == []
    assert sorted(path.name for path in library.iterdir()) == ["inbox"]

    ids = _adopt(service, library)                      # 页面重新清点过，看到的是新的估价
    assert service.start_inbox(ids["book.txt"])["state"] == "needs_confirm"
    service.start_inbox(ids["book.txt"], confirmed=True)
    assert events[-1][1].ok and synth.calls


def test_one_network_error_does_not_throw_away_what_is_already_paid_for(setup, monkeypatch):
    service, _config, synth, _library, events = setup
    monkeypatch.setattr(reading, "RETRY_WAITS", (0.0,))
    synth.fail_at, synth.error = 3, mm.MiniMaxError(mm.NETWORK, "TimeoutError")
    note = _note(points=LONG)
    service.listen(note)
    service.start_review(note.path, confirmed=True)
    assert events[-1][1].ok and events[-1][1].chunks == 3
    assert [call["text"] for call in synth.calls[2:]] == [synth.calls[2]["text"]] * 2, "只重发断掉的那一段"


# ───────────────────────── 没成的各种样子 ─────────────────────────

def test_a_failure_leaves_no_partial_file_and_says_why(setup):
    service, config, synth, library, events = setup
    synth.fail_at, synth.error = 2, mm.MiniMaxError(1008, "insufficient balance")
    note = _note(points=LONG)
    service.listen(note)
    assert service.start_review(note.path, confirmed=True) == {"state": "started"}
    result = events[-1][1]
    assert (result.ok, result.state, result.code, result.chunks) == (False, "failed", 1008, 1), "第一段已经合成（也已经计费）"
    assert list((config.dir / reading.CACHE_DIR).iterdir()) == []
    failed = service.listen(note)
    assert (failed["state"], failed["error"], failed["code"]) == ("failed", "failed", 1008)
    (library / "inbox" / "long.txt").write_text(LONG, encoding="utf-8")
    ids = _adopt(service, library)
    synth.calls.clear()
    service.start_inbox(ids["long.txt"], confirmed=True)
    assert events[-1][1].state == "failed" and sorted(path.name for path in library.iterdir()) == ["inbox"]
    assert service.snapshot()["last"] == {"source": "inbox", "key": ids["long.txt"], "state": "failed", "code": 1008}
    synth.fail_at = 0
    service.start_review(note.path, confirmed=True)
    assert service.listen(note)["state"] == "ready", "再点一次就是重试"


def test_cancel_stops_before_the_next_chunk_and_leaves_nothing(setup):
    service, config, synth, _library, events = setup
    note = _note(points=LONG)
    service.listen(note)
    assert service.cancel() == "idle"
    answers = []
    synth.during = lambda count: answers.append(service.cancel()) if count == 1 else None
    service.start_review(note.path, confirmed=True)
    assert answers == ["stopping"] and len(synth.calls) == 1, "第一段合成完就停，不再发第二段"
    result = events[-1][1]
    assert (result.ok, result.state, result.chunks) == (False, "stopped", 1)
    assert list((config.dir / reading.CACHE_DIR).iterdir()) == [] and service.busy is False
    assert service.listen(note)["state"] == "idle", "取消不算失败"


def test_only_one_job_at_a_time(setup):
    service, config, synth, library, events = setup
    pending = []
    held = ReadingService(config, synth=synth, key=lambda: KEY, spawn=pending.append)
    (library / "inbox" / "a.md").write_text("ok", encoding="utf-8")
    ids = _adopt(held, library)
    first, second = _note(), _note(path="9-Learning/Notes/other.md", title="Other")
    held.listen(first)
    held.listen(second)
    assert held.source == "" and held.start_review(first.path) == {"state": "started"} and held.busy and held.source == "review"
    assert held.start_review(second.path) == {"state": "busy"} and held.start_inbox(ids["a.md"]) == {"state": "busy"}
    assert held.listen(first)["state"] == "generating" and held.listen(second)["state"] == "idle"
    pending.pop()()
    assert not held.busy and len(synth.calls) == 1 and held.start_review(second.path) == {"state": "started"}
    held.stop()


def test_without_a_key_nothing_is_sent(setup):
    service, config, synth, library, _events = setup
    keyless = ReadingService(config, synth=synth, key=lambda: "", spawn=lambda job: job())
    results = []
    keyless.finished.connect(lambda result, manual: results.append(result))
    note = _note()
    keyless.listen(note)
    assert keyless.start_review(note.path) == {"state": "started"}
    assert results[0].state == "no_key" and synth.calls == [] and keyless.listen(note)["error"] == "no_key"
    (library / "inbox" / "a.md").write_text("ok", encoding="utf-8")
    ids = _adopt(keyless, library)
    keyless.start_inbox(ids["a.md"])
    assert results[1].state == "no_key" and synth.calls == [] and not (library / "a.mp3").exists()
    keyless.stop()


def test_a_missing_folder_a_missing_drive_and_a_vanished_file_are_told_apart(setup, monkeypatch, tmp_path):
    service, config, synth, library, events = setup
    (library / "inbox" / "a.md").write_text("ok", encoding="utf-8")
    (library / "inbox" / "gone.md").write_text("ok", encoding="utf-8")
    ids = _adopt(service, library)
    (library / "inbox" / "gone.md").unlink()
    service.start_inbox(ids["gone.md"])
    assert events[-1][1].state == "missing"
    config.set(ts.CONFIG_KEY, {**config.get(ts.CONFIG_KEY), "reading_dir": str(tmp_path / "unplugged")})
    service.start_inbox(ids["a.md"])
    assert events[-1][1].state == "missing"
    monkeypatch.setattr(reading, "locate", lambda directory, **_kw: (tmp_path / "unplugged", "no_drive"))
    service.start_inbox(ids["a.md"])
    assert events[-1][1].state == "no_drive" and synth.calls == []
    assert not (tmp_path / "unplugged").exists(), "不替用户建目录"


def test_an_oversized_or_empty_inbox_file_is_refused_before_anything_is_sent(setup):
    service, _config, synth, library, events = setup
    (library / "inbox" / "huge.txt").write_bytes(b"x" * (reading.INBOX_MAX_BYTES + 1))
    (library / "inbox" / "blank.md").write_text("---\ntitle: nothing\n---\n\n```\ncode only\n```\n", encoding="utf-8")
    ids = _adopt(service, library)
    service.start_inbox(ids["huge.txt"])
    assert events[-1][1].state == "too_large"
    service.start_inbox(ids["blank.md"])
    assert events[-1][1].state == "empty" and synth.calls == []


# ───────────────────────── 线程、退出、运行记录 ─────────────────────────

def test_synthesis_runs_off_the_gui_thread_and_the_result_comes_back_on_it(tmp_path):
    config = Config(base=tmp_path / "cfg")
    gui, seen, release = threading.current_thread(), {}, threading.Event()

    def synth(text, **_kwargs):
        seen["synth"] = threading.current_thread()
        release.wait(15.0)
        return b"audio"

    service = ReadingService(config, synth=synth, key=lambda: KEY)
    service.finished.connect(lambda result, manual: seen.update(done=threading.current_thread(), result=result))
    note = _note()
    service.listen(note)
    assert service.start_review(note.path) == {"state": "started"}
    assert service.busy and "done" not in seen, "start 不等合成"
    release.set()
    assert _wait(lambda: "done" in seen)
    assert seen["synth"] is not gui and seen["done"] is gui and seen["result"].ok
    service.stop()


def test_a_result_that_arrives_after_stop_is_dropped(setup):
    _service, config, synth, _library, _events = setup
    pending, events = [], []
    held = ReadingService(config, synth=synth, key=lambda: KEY, spawn=pending.append)
    held.finished.connect(lambda result, manual: events.append(result))
    note = _note()
    held.listen(note)
    held.start_review(note.path)
    held.stop()
    pending.pop()()
    assert events == [] and synth.calls == [], "应用在退出：那一轮一上来就看到停止标志，不合成"


def test_the_run_journal_gets_counts_only(setup, tmp_path):
    service, _config, _synth, library, _events = setup
    journal = run_journal.Journal(tmp_path / "journal")
    recorder = run_recording.Recorder(journal, JOB, run_recording.reading_outcome)
    service.started.connect(recorder.started)
    service.finished.connect(recorder.finished)
    note = _note(title="A very private title", points="- a private point")
    service.listen(note)
    service.start_review(note.path)
    (library / "inbox" / "private-name.md").write_text("private body", encoding="utf-8")
    ids = _adopt(service, library)
    service.start_inbox(ids["private-name.md"])
    rows = journal.read()
    assert [(row["job"], row["trigger"], row["result"]) for row in rows] == [("reading", "manual", "ok")] * 2
    effect = rows[1]["effects"][0]
    assert effect == {"kind": "speech", "source": "review", "model": "speech-2.8-hd", "chars": effect["chars"],
                      "billed": effect["billed"], "chunks": 1, "bytes": 7, "seconds": 7.0}
    written = json.dumps(rows, ensure_ascii=False)
    for secret in ("private", "habit", "Notes", str(library), KEY):
        assert secret not in written, secret


def test_failures_and_cancels_are_journaled_as_such(tmp_path):
    from pet.reading_service import ReadingResult

    assert run_recording.reading_outcome(ReadingResult(state="stopped", source="inbox", chunks=2), True)[1:3] == ("skipped", "")
    manual, state, error, effects = run_recording.reading_outcome(
        ReadingResult(state="failed", source="inbox", code=1008, model="m"), True)
    assert (manual, state, error) == (True, "failed", "failed (MiniMax 1008)") and effects[0]["chunks"] == 0
    assert run_recording.reading_outcome(ReadingResult(state="no_key", source="review"), True)[1:3] == ("failed", "no_key")
