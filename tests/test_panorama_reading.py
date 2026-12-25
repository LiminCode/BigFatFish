# -*- coding: utf-8 -*-
"""长材料朗读在配置全景这一侧（pet/panorama/reading_page.py）：朗读页的数据、复习卡上的「朗读」、页面上的动作，
以及取音频的接口——走真实的本机服务、真实的路由和守门。

纪律：不调真的 MiniMax、不读真的钥匙串（合成和取密钥都是假函数）；目录全在 ``tmp_path``；样例文字中性。
"""
from __future__ import annotations

import datetime as dt
import http.client
import os
import threading
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

from pet import i18n
from pet import personal_vault as pv
from pet import reading
from pet import tts_settings as ts
from pet.config import Config
from pet.panorama import actions, reading_page, render, reports, routes
from pet.panorama import server as srv
from pet.panorama.service import PanoramaService
from pet.reading_service import ReadingService
from pet.review_service import ReviewService
from tests.test_capture_review import _note

app = QApplication.instance() or QApplication([])
NOW = dt.datetime(2026, 11, 26, 9, 0)
WAIT = 30.0
KEY = "sk-api-test-0000000000"


@pytest.fixture(autouse=True)
def _chinese():
    i18n.set_language("zh")
    yield
    i18n.set_language("zh")


@pytest.fixture
def setup(tmp_path):
    library = tmp_path / "Reading"
    (library / "inbox").mkdir(parents=True)
    config = Config(base=tmp_path / "cfg")
    config.set(ts.CONFIG_KEY, {"reading_dir": str(library)})
    calls = []
    service = ReadingService(config, synth=lambda text, **kw: calls.append(text) or b"MP3-BYTES", key=lambda: KEY,
                             spawn=lambda job: job())
    yield service, config, library, calls
    service.stop()


def _page(service, config, **kwargs):
    kwargs.setdefault("key", lambda: KEY)
    return reading_page.provider(lambda: service, config, lambda work: work(), **kwargs)


def _row(rows: list[dict], name: str) -> dict:
    return next(row for row in rows if row["name"] == name)


# ───────────────────────── 朗读页的数据 ─────────────────────────

def test_the_page_lists_the_inbox_with_characters_and_cost_and_the_library_with_sizes(setup):
    service, config, library, _calls = setup
    (library / "inbox" / "第三章.md").write_text("# 第三章\n\n" + "习惯" * 1000 + "。\n\n[原文](https://example.com/x)\n", encoding="utf-8")
    (library / "inbox" / "short.txt").write_text("hello world", encoding="utf-8")
    (library / "old-book.mp3").write_bytes(b"m" * 3 * 1024 * 1024)
    build = _page(service, config)
    assert build.off_gui is True and build.page == "reading", "要读文件、读钥匙串：不在界面线程上做"
    data = build()
    assert data["available"] is True and data["title"] == "朗读" and data["settings_focus"] == "reading" and data["notices"] == []
    chapter, short = _row(data["inbox"], "第三章.md"), _row(data["inbox"], "short.txt")
    assert chapter["detail"] == "2,007 字 · 约 $0.24" and chapter["state"] == "idle"
    assert chapter["confirm"] == "念完「第三章.md」大约要 $0.24（2,007 字，MiniMax 按字符收费）。现在开始吗？", "超过两毛先问，数字给人看"
    assert short["detail"] == "10 字 · 不到 $0.01" and short["confirm"] == ""
    assert chapter["id"].startswith("i-") and "第三章" not in chapter["id"]
    (book,) = data["library"]
    assert book["name"] == "old-book.mp3" and book["detail"].startswith("3.0 MB · ") and book["playable"] is True
    assert service.audio_path(book["id"]) == library / "old-book.mp3", "清点完，标识表交给了服务"
    storage = data["storage"]
    assert storage["library"] == f"朗读库：1 个文件 · 3.0 MB · {library}（这里的文件肥鱼从不自动删，要清理请自己到文件夹里删）"
    assert storage["cache"] == "朗读缓存：0 个文件 · 0 B，上限 300 MB（复习笔记的音频，肥鱼自己清，最旧的先删）"
    assert storage["warn"] == "" and data["job"] is None
    assert str(library) not in str(data["inbox"]) and str(library) not in str(data["library"]), "条目里不带路径"


def test_the_page_warns_when_the_library_passes_the_threshold_and_offers_no_way_to_delete(setup, monkeypatch):
    service, config, library, _calls = setup
    (library / "a.mp3").write_bytes(b"m" * 2048)
    monkeypatch.setattr(reading_page, "WARN_UNIT", 1024)                                 # 「1 GB」当 1 KB 用
    config.set(ts.CONFIG_KEY, {**config.get(ts.CONFIG_KEY), "reading_warn_gb": 1})
    data = _page(service, config)()
    assert data["storage"]["warn"] == f"朗读库已经有 2.0 KB，超过了提醒线 1 GB。肥鱼不会替你删：到 {library} 里自己清理。"
    assert set(data["library"][0]) == {"id", "name", "detail", "playable", "status"} and (library / "a.mp3").exists(), "条目上没有删除这回事"
    (library / "a.mp3").write_bytes(b"m" * 512)
    assert _page(service, config)()["storage"]["warn"] == ""


def test_missing_folder_missing_drive_missing_inbox_and_missing_key_each_say_what_to_do(setup, monkeypatch, tmp_path):
    service, config, library, _calls = setup
    assert _page(service, config, key=lambda: "")()["notices"] == [
        {"kind": "no_key", "text": "系统钥匙串里没有 MiniMax 的密钥：在终端里运行 python -m pet.minimax_tts set-key 存一把。朗读总是用 MiniMax。"}]
    (library / "inbox").rmdir()
    (notice,) = _page(service, config)()["notices"]
    assert notice["kind"] == "no_inbox" and str(library / "inbox") in notice["text"]
    gone = tmp_path / "not-created"
    config.set(ts.CONFIG_KEY, {**config.get(ts.CONFIG_KEY), "reading_dir": str(gone)})
    data = _page(service, config)()
    assert [n["kind"] for n in data["notices"]] == ["missing"] and str(gone) in data["notices"][0]["text"]
    assert data["inbox"] == [] and data["library"] == [] and not gone.exists(), "只说该建什么，不替用户建"
    monkeypatch.setattr(reading, "locate", lambda directory, **_kw: (gone, "no_drive"))
    assert [n["kind"] for n in _page(service, config)()["notices"]] == ["no_drive"]
    off = reading_page.provider(lambda: None, config, lambda work: work(), key=lambda: KEY)()
    assert off["available"] is False and off["unavailable_text"]


def test_oversized_and_empty_inbox_files_are_shown_but_cannot_be_started(setup):
    service, config, library, _calls = setup
    (library / "inbox" / "huge.txt").write_bytes(b"x" * (reading.INBOX_MAX_BYTES + 1))
    (library / "inbox" / "blank.md").write_text("```\ncode only\n```\n", encoding="utf-8")
    data = _page(service, config)()
    huge, blank = _row(data["inbox"], "huge.txt"), _row(data["inbox"], "blank.md")
    assert huge["state"] == "too_large" and huge["detail"] == "5.0 MB，超过上限 5 MB，不念"
    assert blank["state"] == "empty" and blank["detail"] == "里面没有能念的字"


def test_the_running_job_and_the_last_failure_show_on_their_rows(setup):
    service, config, library, _calls = setup
    (library / "inbox" / "a.md").write_text("正文。", encoding="utf-8")
    pending = []
    held = ReadingService(config, synth=lambda text, **kw: b"x", key=lambda: "", spawn=pending.append)
    build = _page(held, config)
    item = _row(build()["inbox"], "a.md")["id"]
    assert held.start_inbox(item) == {"state": "started"}
    data = build()
    assert data["job"] == {"text": "正在生成「a.md」…", "stopping": False} and _row(data["inbox"], "a.md")["state"] == "generating"
    held.cancel()
    assert build()["job"]["stopping"] is True
    pending.pop()()
    held.start_inbox(item)                                                        # 钥匙串里没有密钥
    pending.pop()()
    row = _row(build()["inbox"], "a.md")
    assert row["state"] == "failed" and row["status"].startswith("系统钥匙串里没有 MiniMax 的密钥") and build()["job"] is None
    held.stop()


def test_measuring_an_unchanged_inbox_file_reads_it_only_once(setup, monkeypatch):
    service, config, library, _calls = setup
    (library / "inbox" / "a.md").write_text("正文。", encoding="utf-8")
    reads = []
    real = reading.read_inbox
    monkeypatch.setattr(reading, "read_inbox", lambda entry, **kw: reads.append(entry.name) or real(entry, **kw))
    build = _page(service, config)
    build()
    build()
    assert reads == ["a.md"], "名字、大小、修改时间都没变：不重读"
    (library / "inbox" / "a.md").write_text("正文改长了。", encoding="utf-8")
    assert _row(build()["inbox"], "a.md")["detail"].startswith("6 字") and reads == ["a.md", "a.md"]


# ───────────────────────── 复习卡上的「朗读」 ─────────────────────────

@pytest.fixture
def review(tmp_path, setup):
    service, config, _library, _calls = setup
    repo = tmp_path / "AI-Base"
    (repo / ".git").mkdir(parents=True)
    config.set(pv.CONFIG_KEY, {"repo_dir": str(repo)})
    reviews = ReviewService(config, spawn=lambda job: job(), now=lambda: NOW, sync=lambda *a, **k: (True, ""), head=lambda _r: "x")
    yield repo, reviews
    reviews.stop()


def test_each_review_card_says_whether_it_can_be_listened_to(setup, review):
    service, config, _library, calls = setup
    repo, reviews = review
    path = _note(repo, "habit", title="Habit stacking")
    build = reports.review_page(lambda: reviews, config, now=lambda: NOW, reading_of=lambda: service)
    card = build()["cards"][0]
    assert card["listen"] == {"state": "idle", "audio": "", "progress": "", "status": "", "failed": False, "confirm": ""}
    assert reading_page.action(lambda: service)({"op": "start", "source": "review", "path": path}) == {"op": "start", "state": "started"}
    assert len(calls) == 1 and calls[0].startswith("Habit stacking.")
    listen = build()["cards"][0]["listen"]
    assert listen["state"] == "ready" and listen["audio"].startswith("r-")
    again = reading_page.action(lambda: service)({"op": "start", "source": "review", "path": path})
    assert again == {"op": "start", "state": "ready", "audio": listen["audio"]} and len(calls) == 1
    without = reports.review_page(lambda: reviews, config, now=lambda: NOW)()["cards"][0]
    assert "listen" not in without, "没接朗读服务：卡上没有这一条"


def test_a_failed_review_reading_shows_the_reason_on_the_card(setup, review):
    _service, config, _library, _calls = setup
    repo, reviews = review
    path = _note(repo, "habit")
    from pet import minimax_tts as mm

    def broke(text, **_kw):
        raise mm.MiniMaxError(1008, "insufficient balance")

    failing = ReadingService(config, synth=broke, key=lambda: KEY, spawn=lambda job: job())
    build = reports.review_page(lambda: reviews, config, now=lambda: NOW, reading_of=lambda: failing)
    build()
    reading_page.action(lambda: failing)({"op": "start", "source": "review", "path": path})
    listen = build()["cards"][0]["listen"]
    assert (listen["state"], listen["failed"], listen["status"]) == ("failed", True, "MiniMax 余额不足，充值之后再点一次")
    for code, words in ((2049, "不认这把密钥"), (1004, "不认这把密钥"), (1002, "限流"), (mm.NETWORK, "连不上 MiniMax"), (1234, "错误码 1234")):
        assert words in reading_page.failure_text("failed", code), code
    for state in ("no_key", "no_drive", "missing", "too_large", "empty", "needs_confirm", "failed"):
        assert reading_page.failure_text(state, 0).strip(), state
    failing.stop()


# ───────────────────────── 动作 ─────────────────────────

def test_the_action_starts_asks_first_when_expensive_and_cancels(setup):
    service, config, library, calls = setup
    (library / "inbox" / "book.txt").write_text("贵" * 2000, encoding="utf-8")       # 4000 计费字符 × $60 / 百万 = $0.24
    act = reading_page.action(lambda: service)
    item = _row(_page(service, config)()["inbox"], "book.txt")["id"]
    asked = act({"op": "start", "source": "inbox", "id": item})
    assert asked == {"op": "start", "state": "needs_confirm", "confirm": "念完大约要 $0.24（MiniMax 按字符收费）。现在开始吗？"} and calls == []
    assert act({"op": "start", "source": "inbox", "id": item, "confirmed": True}) == {"op": "start", "state": "started"}
    assert len(calls) == 1 and (library / "book.mp3").read_bytes() == b"MP3-BYTES"
    assert act({"op": "cancel"}) == {"op": "cancel", "state": "idle"}
    assert act({"op": "start", "source": "inbox", "id": "i-not-issued"}) == {"op": "start", "state": "missing"}


def test_one_inbox_file_can_be_read_in_another_voice(tmp_path):
    """收件箱上面选的音色只管这一次请求；记住它给下次用，肥鱼自己出声用的那个不变。"""
    library = tmp_path / "Reading"
    (library / "inbox").mkdir(parents=True)
    config = Config(base=tmp_path / "cfg")
    config.set(ts.CONFIG_KEY, {"reading_dir": str(library), "minimax_voice": "voice-a"})
    voices = []
    service = ReadingService(config, synth=lambda text, **kw: voices.append(kw["voice_id"]) or b"MP3", key=lambda: KEY, spawn=lambda job: job())
    try:
        (library / "inbox" / "a.txt").write_text("你好。", encoding="utf-8")
        act, page = reading_page.action(lambda: service), _page(service, config)
        data = page()
        item = data["inbox"][0]["id"]
        assert data["voice"]["value"] == "" and data["voice"]["options"][0] == {"value": "", "text": "跟设置一样（voice-a）"}
        assert "暖心闺蜜（女，亲切清脆）" in [option["text"] for option in data["voice"]["options"]]
        for extra in ({}, {"voice": "Chinese (Mandarin)_Gentleman"}, {"voice": "my-clone"}, {"voice": 7}):
            assert act({"op": "start", "source": "inbox", "id": item, **extra})["state"] == "started"
        assert voices == ["voice-a", "Chinese (Mandarin)_Gentleman", "my-clone", "voice-a"]
        act({"op": "start", "source": "inbox", "id": item, "voice": " my-clone "})
        again = page()["voice"]
        assert voices[-1] == "my-clone" and again["value"] == "my-clone" and {"value": "my-clone", "text": "my-clone"} in again["options"]
        assert ts.normalize(config.get(ts.CONFIG_KEY))["minimax_voice"] == "voice-a"
    finally:
        service.stop()


@pytest.mark.parametrize("code, words", [(20132, "voice_id"), (2054, "voice_id"), (2042, "voice_id"), (2043, "模型")])
def test_a_voice_minimax_refuses_is_named_as_such(code, words):
    assert words in reading_page.failure_text("failed", code) and str(code) not in reading_page.failure_text("failed", code)


@pytest.mark.parametrize("body, status, code", [
    (None, 400, "bad_op"), ({"op": "delete", "id": "x"}, 400, "bad_op"), ({"op": "start", "source": "web", "id": "x"}, 400, "bad_source"),
    ({"op": "start", "source": "inbox"}, 400, "bad_item"), ({"op": "start", "source": "inbox", "id": 7}, 400, "bad_item"),
    ({"op": "start", "source": "review", "id": "x"}, 400, "bad_item"),
])
def test_the_action_rejects_what_it_does_not_understand(setup, body, status, code):
    service, _config, _library, calls = setup
    with pytest.raises(actions.ActionError) as error:
        reading_page.action(lambda: service)(body)
    assert (error.value.status, error.value.code) == (status, code) and calls == []


def test_the_action_is_unavailable_without_the_service():
    with pytest.raises(actions.ActionError) as error:
        reading_page.action(lambda: None)({"op": "cancel"})
    assert error.value.status == 503


# ───────────────────────── 取音频：真实的本机服务 ─────────────────────────

@pytest.fixture
def stack(setup):
    """真的 PanoramaService（主线程）+ 真的本机服务：音频接口整条路。"""
    service, config, library, _calls = setup
    panorama = PanoramaService(config, windows=lambda *a, **k: {}, wsl=dict, write=lambda facts, out_dir: out_dir / "p.html",
                               open_page=lambda target: None, spawn=lambda run: None,
                               audio=service.audio_path, actions={reading_page.ACTION: reading_page.action(lambda: service)},
                               reports={reading_page.REPORT: reading_page.provider(lambda: service, config,
                                                                                   lambda work: panorama.on_gui(work), key=lambda: KEY)})
    server = srv.PanoramaServer(routes.build_router(panorama._feed, settings=panorama), poll_seconds=0.02)
    server.start()
    yield server, panorama, service, library
    panorama.stop()
    server.stop()


def _get(server, path, *, token=True, headers=None):
    send = {"Host": f"127.0.0.1:{server.port}", **(headers or {})}
    if token:
        send[srv.TOKEN_HEADER] = server.token if token is True else token
    connection = http.client.HTTPConnection("127.0.0.1", server.port, timeout=WAIT)
    try:
        connection.request("GET", path, headers=send)
        response = connection.getresponse()
        return response.status, response.getheader("Content-Type", ""), response.read()
    finally:
        connection.close()


def _pump(call):
    """在工作线程里发请求，主线程转事件循环等它回来（和肥鱼里一样：查表在界面线程，读文件在请求线程）。"""
    box = {}
    worker = threading.Thread(target=lambda: box.update(out=call()), daemon=True)
    worker.start()
    deadline = time.monotonic() + WAIT
    while worker.is_alive() and time.monotonic() < deadline:
        app.processEvents()
        worker.join(0.005)
    assert not worker.is_alive(), "the request never came back"
    return box["out"]


def test_audio_is_served_as_mpeg_to_a_request_that_carries_the_token(stack):
    server, _panorama, service, library = stack
    (library / "book.mp3").write_bytes(b"ID3" + b"\x00\xff" * 5000)
    audio_id = reading.item_id("l", "book.mp3")
    service.adopt({}, {audio_id: library / "book.mp3"})
    status, content_type, body = _pump(lambda: _get(server, f"/api/audio/{audio_id}"))
    assert (status, content_type) == (200, "audio/mpeg") and body == (library / "book.mp3").read_bytes()
    assert _pump(lambda: _get(server, f"/api/audio/{audio_id}", token=False))[0] == 401, "和别的数据接口一样要令牌"
    assert _pump(lambda: _get(server, f"/api/audio/{audio_id}", token="wrong-token"))[0] == 401
    assert _pump(lambda: _get(server, f"/api/audio/{audio_id}?token={server.token}", token=False))[0] == 401, "令牌不认网址里的"
    assert _pump(lambda: _get(server, f"/api/audio/{audio_id}", headers={"Sec-Fetch-Site": "cross-site"}))[0] == 403


def test_unknown_and_path_like_ids_get_nothing(stack, tmp_path):
    server, _panorama, service, library = stack
    (library / "book.mp3").write_bytes(b"MP3-CONTENT")
    (library / "inbox" / "text.md").write_text("private", encoding="utf-8")
    service.adopt({}, {reading.item_id("l", "book.mp3"): library / "book.mp3"})
    for bad in ("l-000000000000000000000000", "book.mp3", "inbox", "..%2Fbook.mp3", "..", "%2e%2e%2fconfig.json", "inbox/text.md",
                "inbox%5Ctext.md", "C:%5CWindows%5Cwin.ini", "C:/Users/someone/Reading/book.mp3", ""):
        status, _type, body = _pump(lambda bad=bad: _get(server, f"/api/audio/{bad}"))
        assert status in (400, 404) and b"MP3-CONTENT" not in body and b"private" not in body, bad


def test_a_file_that_vanished_or_is_too_large_is_refused_cleanly(stack, monkeypatch):
    server, _panorama, service, library = stack
    (library / "big.mp3").write_bytes(b"m" * 4096)
    ids = {name: reading.item_id("l", name) for name in ("big.mp3", "gone.mp3")}
    service.adopt({}, {ids["big.mp3"]: library / "big.mp3", ids["gone.mp3"]: library / "gone.mp3"})
    monkeypatch.setattr(reading, "AUDIO_MAX_BYTES", 1024)
    status, _type, body = _pump(lambda: _get(server, f"/api/audio/{ids['big.mp3']}"))
    assert status == 413 and b"too_large" in body and len(body) < 100
    assert _pump(lambda: _get(server, f"/api/audio/{ids['gone.mp3']}"))[0] == 404


def test_without_an_audio_source_the_route_does_not_exist(setup):
    _service, config, _library, _calls = setup
    bare = PanoramaService(config, windows=lambda *a, **k: {}, wsl=dict, write=lambda facts, out_dir: out_dir / "p.html",
                           open_page=lambda target: None, spawn=lambda run: None)
    server = srv.PanoramaServer(routes.build_router(bare._feed, settings=bare), poll_seconds=0.02)
    server.start()
    try:
        assert _pump(lambda: _get(server, "/api/audio/l-000000000000000000000000"))[0] == 404
    finally:
        bare.stop()
        server.stop()


def test_the_page_data_and_the_action_work_through_the_real_service(stack):
    server, _panorama, _service, library = stack
    (library / "inbox" / "a.md").write_text("正文。", encoding="utf-8")
    status, content_type, body = _pump(lambda: _get(server, "/api/report/reading"))
    assert status == 200 and content_type.startswith("application/json")
    import json

    data = json.loads(body)
    assert data["report"]["inbox"][0]["name"] == "a.md" and data["strings"]["reading_listen"] == "朗读"
    status, _type, shell = _get(server, "/report/reading", token=False, headers={"Sec-Fetch-Site": "none"})
    assert status == 200 and b'src="/reading.js"' in shell and "正文".encode("utf-8") not in shell


# ───────────────────────── 外壳、静态文件、字表 ─────────────────────────

def test_the_shell_and_assets_are_served_and_every_page_string_exists_in_both_languages():
    shell = render.report_shell("reading")
    assert '<script type="module" src="/reading.js"></script>' in shell and 'id="inbox"' in shell and "<audio" in shell
    assert "<audio" in render.report_shell("review"), "复习页也有那个播放器"
    for name in render.READING_STYLES + render.READING_MODULES + render.REVIEW_MODULES:
        assert render.asset(name)
    assert "player.js" in render.READING_MODULES and "player.js" in render.REVIEW_MODULES
    for language in ("zh", "en"):
        table = i18n.table(language)
        for keys in (render.READING_KEYS, render.REVIEW_KEYS):
            assert [key for key in keys if not str(table.get(f"panorama.ui.{key}") or "").strip()] == []
        i18n.set_language(language)
        for state in ("no_key", "no_drive", "missing", "too_large", "empty", "needs_confirm", "failed"):
            assert reading_page.failure_text(state, 0) != f"reading.error.{state}"


def test_the_voice_tile_shows_the_runs_and_its_cards_open_the_pages():
    from pet.panorama import features

    by_id = {feature.id: feature for feature in features.FEATURES}
    assert by_id["tts"].jobs == ("reading",) and not by_id["tts"].report
    assert (by_id["reading"].report, by_id["reading_paste"].report) == (reading_page.REPORT, reading_page.PASTE_REPORT)


# ───────────────────────── 应用里的接线 ─────────────────────────

def test_the_app_wires_the_service_the_page_the_action_the_audio_route_and_the_journal(tmp_path, monkeypatch):
    """真的 AppShell 接线（不起任务：默认的合成函数是真的 MiniMax 客户端，这里一次都不许调到）。"""
    from pet import minimax_tts, run_journal
    from pet.reading_service import ReadingResult
    from tests.test_island_shell_wiring import _make_shell, _teardown_shell

    def never(*_args, **_kwargs):
        raise AssertionError("接线测试不许碰 MiniMax 和钥匙串")

    monkeypatch.setattr(minimax_tts, "synthesize", never)
    monkeypatch.setattr(minimax_tts, "api_key", never)
    shell = _make_shell(tmp_path)
    shell.app = app
    try:
        shell._start_reading()
        reading_service = shell._reading
        shell._start_reading()
        assert shell._reading is reading_service, "只接一次"
        panorama = shell._panorama()
        assert reading_page.ACTION in panorama.actions and panorama.has_report(reading_page.REPORT)
        assert panorama.report_page(reading_page.REPORT) == panorama.report_page(reading_page.PASTE_REPORT) == "reading"
        with pytest.raises(actions.ActionError) as unknown:
            panorama.read_audio("l-not-issued")
        assert unknown.value.status == 404
        (tmp_path / "a.mp3").write_bytes(b"MP3")
        reading_service.adopt({}, {"l-issued": tmp_path / "a.mp3"})
        assert panorama.read_audio("l-issued") == b"MP3"
        assert panorama.run_action(reading_page.ACTION, {"op": "cancel"}) == {"op": "cancel", "state": "idle"}
        redrawn = []
        monkeypatch.setattr(shell, "_publish_report", redrawn.append)
        for source in ("inbox", "paste", "review"):                              # 一段一段的进度：只有念复习笔记时复习页才变
            reading_service._source = source
            reading_service.changed.emit()                                       # 页面还没人开过：什么都不做，也不出错
        assert redrawn == ["review"]
        reading_service.started.emit(True)                                        # 运行记录接在服务的信号上
        reading_service.finished.emit(ReadingResult(ok=True, state="ok", source="inbox", model="m", chars=10, billed=20, chunks=1, bytes=3), True)
        (row,) = run_journal.Journal(shell.config.dir / run_journal.DIR_NAME).read(job="reading")
        assert (row["trigger"], row["result"], row["effects"][0]["kind"], row["effects"][0]["billed"]) == ("manual", "ok", "speech", 20)
    finally:
        panorama = getattr(shell, "_panorama_service", None)
        if panorama is not None:
            panorama.stop()
        _teardown_shell(shell)
