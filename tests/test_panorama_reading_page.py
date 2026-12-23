# -*- coding: utf-8 -*-
"""朗读页的页面脚本（pet/panorama/page/reading.js + player.js）：QJSEngine + 假 DOM，把真的脚本跑一遍。

看的是脚本产出的标记和它发出去的请求：收件箱 / 朗读库的每一行、按钮什么时候能点、估价超过两毛先问、
播放器拿到的是带令牌取回来的字节、blob: 网址用完还掉。页面上没有删除这回事。
"""
from __future__ import annotations

import json
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtQml import QJSEngine
from PySide6.QtWidgets import QApplication

from pet import i18n
from pet.panorama import render
from tests.test_panorama_page import FAKE_BROWSER, FAKE_DOM, _evaluate
from tests.test_panorama_review_page import NOTHING_NEW, PLAYER_DOM

app = QApplication.instance() or QApplication([])
HANG = '{"hang": true}'
LIBRARY_PATH = "D:\\Reading"
QUESTION = "念完「book.txt」大约要 $0.24（2,000 字，MiniMax 按字符收费）。现在开始吗？"


@pytest.fixture(autouse=True)
def _chinese():
    i18n.set_language("zh")
    yield
    i18n.set_language("zh")


@pytest.fixture(scope="module")
def engine():
    js = QJSEngine()
    yield js
    del js


READING_DOM = """
document.documentElement.dataset = {};
location.pathname = '/report/reading';
location.origin = 'http://127.0.0.1:1';
var clicks = {};
['inbox', 'library', 'cancel', 'paste-start', 'paste-voice', 'inbox-voice'].forEach(function (id) {
  document.getElementById(id).addEventListener = function (type, fn) { clicks[id + ':' + type] = fn; };
});
['paste-text', 'paste-voice-id', 'inbox-voice-id', 'paste-bar'].forEach(function (id) { document.getElementById(id).setAttribute = document.getElementById(id).removeAttribute = function () {}; });
var press = function (list, op, id) { clicks[list + ':click']({target: {closest: function () { return {disabled: false, dataset: {op: op, id: id}}; }}}); };
var dom = function () { var el = document.getElementById; return {title: el('title').textContent, status: el('status').textContent,
  statusClass: el('status').className, unavailable: el('unavailable').textContent, unavailableHidden: el('unavailable').hidden,
  notices: el('notices').innerHTML, jobHidden: el('job').hidden, job: el('job-text').textContent, cancel: el('cancel').textContent,
  cancelDisabled: !!el('cancel').disabled, inbox: el('inbox').innerHTML, library: el('library').innerHTML, listsHidden: el('lists').hidden,
  inboxEmpty: el('inbox-empty').textContent, libraryEmpty: el('library-empty').textContent, storage: el('storage').innerHTML,
  settings: el('settings').href, settingsText: el('settings').textContent, nowHidden: el('now').hidden, now: el('now-name').textContent,
  inboxTitle: el('inbox-title').textContent, libraryTitle: el('library-title').textContent, storageTitle: el('storage-title').textContent,
  other: el('other').href, otherText: el('other').textContent, pasteHidden: el('paste').hidden, pasteTitleHidden: el('paste-title').hidden,
  pasteVoices: el('paste-voice').innerHTML, pasteVoice: el('paste-voice').value, pasteIdHidden: el('paste-voice-id').hidden,
  inboxVoice: el('inbox-voice').value, inboxVoiceHidden: el('inbox-voice-line').hidden, lost: el('lost').hidden}; };
"""


def _report(**changes) -> dict:
    report = {
        "id": "reading", "page": "reading", "title": "朗读", "theme": "dark", "available": True, "unavailable_text": "",
        "settings_focus": "tts", "notices": [], "job": None,
        "inbox": [{"id": "i-aaa", "name": "note <1>.md", "detail": "120 字 · 不到 $0.01", "state": "idle", "status": "", "confirm": ""},
                  {"id": "i-bbb", "name": "book.txt", "detail": "2,000 字 · 约 $0.24", "state": "idle", "status": "", "confirm": QUESTION},
                  {"id": "i-ccc", "name": "huge.txt", "detail": "6.0 MB，超过上限 5 MB，不念", "state": "too_large", "status": "", "confirm": ""}],
        "inbox_empty": "",
        "library": [{"id": "l-one", "name": "one.mp3", "detail": "3.0 MB · 2026-12-13 10:00", "playable": True, "status": ""},
                    {"id": "l-two", "name": "two.mp3", "detail": "1.0 MB · 2026-12-12 09:00", "playable": True, "status": ""},
                    {"id": "l-big", "name": "big.mp3", "detail": "90.0 MB · 2026-12-11 08:00", "playable": False,
                     "status": "超过 64 MB，页面上播不了：到朗读目录里用播放器打开"}],
        "library_empty": "",
        "storage": {"library": f"朗读库：3 个文件 · 94.0 MB · {LIBRARY_PATH}（这里的文件肥鱼从不自动删，要清理请自己到文件夹里删）",
                    "cache": "朗读缓存：2 个文件 · 1.5 MB，上限 300 MB（复习笔记的音频，肥鱼自己清，最旧的先删）", "warn": ""},
    }
    report.update(changes)
    return report


def _payload(report: dict, revision: int = 1) -> str:
    return '{"status": 200, "data": ' + render.report_payload(report, revision=revision, page="reading").decode("utf-8") + "}"


def _page(engine, responses: list[str], steps: str = "", files: str = "{}") -> dict:
    setup = (READING_DOM + PLAYER_DOM + f"audioFiles = {files};\nlocation.hash = '#tok-1';\nresponses = [" + ",".join(responses) + "];\n")
    return _evaluate(engine, FAKE_DOM + FAKE_BROWSER + setup + render.bundle(render.READING_MODULES) + steps +
                     "\nreturn JSON.stringify({dom: dom(), player: listenDom(), requests: requests.map(function (r) { return {path: r.path, "
                     "method: r.method, token: r.headers['X-Panorama-Token'], body: r.body ? JSON.parse(r.body) : undefined}; })});")


def test_the_page_shows_the_inbox_the_library_and_the_storage_and_has_nothing_that_deletes(engine):
    out = _page(engine, [_payload(_report()), HANG])
    dom = out["dom"]
    assert [r["path"] for r in out["requests"]] == ["/api/report/reading", "/api/report/reading?after=1"]
    assert dom["title"] == "朗读" and dom["listsHidden"] is False and dom["unavailableHidden"] is True and dom["jobHidden"] is True
    assert (dom["inboxTitle"], dom["libraryTitle"], dom["storageTitle"]) == ("收件箱", "朗读库", "占用")
    assert "note &lt;1&gt;.md" in dom["inbox"] and "<1>" not in dom["inbox"], "文件名一律转义"
    assert dom["inbox"].count('data-op="start"') == 2 and 'data-id="i-ccc"' not in dom["inbox"], "太大的那个没有「朗读」"
    assert "2,000 字 · 约 $0.24" in dom["inbox"] and "超过上限 5 MB" in dom["inbox"]
    assert dom["library"].count('data-op="play"') == 2 and 'data-id="l-big"' not in dom["library"] and "页面上播不了" in dom["library"]
    assert LIBRARY_PATH in dom["storage"] and "从不自动删" in dom["storage"] and "上限 300 MB" in dom["storage"]
    assert 'class="warn"' not in dom["storage"]
    assert dom["settings"] == "http://127.0.0.1:1/#tok-1&settings=tts" and dom["settingsText"] == "设置"
    everything = json.dumps(dom, ensure_ascii=False)
    assert "delete" not in everything.lower() and "删除" not in everything, "页面上没有删除按钮：朗读库由用户自己清"
    assert out["player"]["made"] == [] and out["player"]["audioHidden"] is True


def test_notices_the_warning_and_the_empty_states_are_spelled_out(engine):
    report = _report(inbox=[], library=[], inbox_empty="收件箱是空的。把要念的 .md / .txt 放进 D:\\Reading\\inbox，这里就会列出来。",
                     library_empty="朗读库还是空的：念过的文件会出现在这里。",
                     notices=[{"kind": "no_key", "text": "系统钥匙串里没有 MiniMax 的密钥"}, {"kind": "no_inbox", "text": "建一个 D:\\Reading\\inbox"}],
                     storage={"library": "朗读库：0 个文件", "cache": "朗读缓存：0 个文件", "warn": "朗读库已经有 6.1 GB，超过了提醒线 5 GB。"})
    dom = _page(engine, [_payload(report), HANG])["dom"]
    assert dom["notices"].count('<p class="notice') == 2 and 'class="notice no_key"' in dom["notices"] and "建一个 D:\\Reading\\inbox" in dom["notices"]
    assert dom["inboxEmpty"].startswith("收件箱是空的") and dom["libraryEmpty"].startswith("朗读库还是空的")
    assert dom["storage"].startswith('<p class="warn">朗读库已经有 6.1 GB'), "超过提醒线：那句话在最上面"
    off = _report(available=False, unavailable_text="朗读服务没接上", inbox=[], library=[])
    dom = _page(engine, [_payload(off), HANG])["dom"]
    assert dom["unavailable"] == "朗读服务没接上" and dom["unavailableHidden"] is False and dom["listsHidden"] is True


def test_a_cheap_file_starts_at_once_and_an_expensive_one_asks_first_with_the_number(engine):
    started = '{"status": 200, "data": {"op": "start", "state": "started"}}'
    cheap = _page(engine, [_payload(_report()), HANG, started], "\npress('inbox', 'start', 'i-aaa');")
    assert cheap["requests"][-1] == {"path": "/api/actions/reading", "method": "POST", "token": "tok-1",
                                     "body": {"op": "start", "source": "inbox", "id": "i-aaa", "voice": "", "confirmed": False}}
    assert cheap["player"]["confirms"] == [] and cheap["dom"]["status"].startswith("开始生成") and cheap["dom"]["statusClass"] == "status ok"
    no = _page(engine, [_payload(_report()), HANG], "\nconfirmAnswer = false; press('inbox', 'start', 'i-bbb');")
    assert no["player"]["confirms"] == [QUESTION] and "$0.24" in QUESTION and len(no["requests"]) == 2, "点了取消：什么都不发"
    yes = _page(engine, [_payload(_report()), HANG, started], "\npress('inbox', 'start', 'i-bbb');")
    assert yes["player"]["confirms"] == [QUESTION] and yes["requests"][-1]["body"] == {"op": "start", "source": "inbox", "id": "i-bbb", "voice": "", "confirmed": True}
    asked = '{"status": 200, "data": {"op": "start", "state": "needs_confirm", "confirm": "念完大约要 $0.31。现在开始吗？"}}'
    late = _page(engine, [_payload(_report()), HANG, asked, started], "\npress('inbox', 'start', 'i-aaa');")
    assert late["player"]["confirms"] == ["念完大约要 $0.31。现在开始吗？"] and [r["body"]["confirmed"] for r in late["requests"][2:]] == [False, True]
    for state, words, cls in (("busy", "已经有一段在生成了", "status bad"), ("missing", "找不到了", "status bad")):
        answer = '{"status": 200, "data": {"op": "start", "state": "%s"}}' % state
        dom = _page(engine, [_payload(_report()), HANG, answer], "\npress('inbox', 'start', 'i-aaa');")["dom"]
        assert words in dom["status"] and dom["statusClass"] == cls
    lost = _page(engine, [_payload(_report()), HANG], "\npress('inbox', 'start', 'i-aaa');")["dom"]
    assert lost["status"] == "连不上肥鱼。" and "disabled" not in lost["inbox"]
    unknown = _page(engine, [_payload(_report()), HANG], "\npress('inbox', 'start', 'i-nope');")
    assert len(unknown["requests"]) == 2, "页面上没有的标识不发"


def test_while_a_job_runs_the_buttons_wait_and_it_can_be_cancelled(engine):
    running = _report(job={"text": "正在生成「book.txt」：2/5 段", "stopping": False})
    running["inbox"][1]["state"] = "generating"
    out = _page(engine, [_payload(running), HANG, '{"status": 200, "data": {"op": "cancel", "state": "stopping"}}'], "\nclicks['cancel:click']();")
    dom = out["dom"]
    assert dom["jobHidden"] is False and dom["job"] == "正在生成「book.txt」：2/5 段" and dom["cancel"] == "取消"
    assert dom["inbox"].count("disabled") == 2 and "正在生成…" in dom["inbox"], "一次一个：别的「朗读」都灰着"
    assert out["requests"][-1]["body"] == {"op": "cancel"} and dom["status"] == "合成完手上这一段就停…"
    stopping = _report(job={"text": "正在生成「book.txt」：2/5 段", "stopping": True})
    dom = _page(engine, [_payload(stopping), HANG])["dom"]
    assert dom["cancel"] == "合成完手上这一段就停…" and dom["cancelDisabled"] is True
    failed = _report()
    failed["inbox"][0].update(state="failed", status="MiniMax 余额不足，充值之后再点一次")
    dom = _page(engine, [_payload(failed), HANG])["dom"]
    assert '<div class="note bad">MiniMax 余额不足，充值之后再点一次</div>' in dom["inbox"] and dom["inbox"].count("disabled") == 0


def test_the_status_line_is_cleared_when_the_job_ends(engine):
    """点了「朗读」写着「开始生成…」；任务跑完那一刻这句旧话要拿掉——结果写在那一行上（2026-12-13 在真浏览器里看到它一直留着）。"""
    started = '{"status": 200, "data": {"op": "start", "state": "started"}}'
    running = _report(job={"text": "正在生成「note <1>.md」…", "stopping": False})
    done = _report()
    done["inbox"][0]["status"] = "念好了，在下面的朗读库里"
    during = _page(engine, [_payload(_report()), NOTHING_NEW, started, _payload(running, 2), HANG], "\npress('inbox', 'start', 'i-aaa'); tick();")
    assert during["dom"]["status"].startswith("开始生成") and during["dom"]["jobHidden"] is False
    after = _page(engine, [_payload(_report()), NOTHING_NEW, started, _payload(running, 2), NOTHING_NEW, _payload(done, 3), HANG],
                  "\npress('inbox', 'start', 'i-aaa'); tick(); tick();")
    assert after["dom"]["status"] == "" and after["dom"]["jobHidden"] is True and "念好了，在下面的朗读库里" in after["dom"]["inbox"]


def test_play_feeds_the_player_with_the_fetched_bytes_and_gives_object_urls_back(engine):
    files = '{"l-one": {status: 200, bytes: "BYTES-ONE"}, "l-two": {status: 200, bytes: "BYTES-TWO"}}'
    one = _page(engine, [_payload(_report()), HANG], "\npress('library', 'play', 'l-one');", files=files)
    assert one["requests"][-1] == {"path": "/api/audio/l-one", "method": "GET", "token": "tok-1"}, "带令牌头去取，令牌不进网址"
    assert one["player"]["made"] == ["BYTES-ONE"] and one["player"]["src"] == "blob:fake-1" and one["player"]["plays"] == 1
    assert one["dom"]["nowHidden"] is False and one["dom"]["now"] == "正在听：one.mp3" and 'class="row playing"' in one["dom"]["library"]
    assert one["player"]["audioHidden"] is False and one["player"]["revoked"] == [] and one["dom"]["status"] == ""
    two = _page(engine, [_payload(_report()), HANG], "\npress('library', 'play', 'l-one'); press('library', 'play', 'l-two');", files=files)
    assert two["player"]["made"] == ["BYTES-ONE", "BYTES-TWO"] and two["player"]["revoked"] == ["blob:fake-1"], "换一段：上一段的 blob 还掉"
    assert two["player"]["src"] == "blob:fake-2" and two["dom"]["now"] == "正在听：two.mp3"
    same = _page(engine, [_payload(_report()), HANG], "\npress('library', 'play', 'l-one'); press('library', 'play', 'l-one');", files=files)
    assert same["player"]["made"] == ["BYTES-ONE"] and same["player"]["plays"] == 2, "同一段再点：不重新取"
    fewer = _report(library=[_report()["library"][1]])
    gone = _page(engine, [_payload(_report()), NOTHING_NEW, _payload(fewer, 2), HANG], "\npress('library', 'play', 'l-one'); tick();", files=files)
    assert gone["player"]["revoked"] == ["blob:fake-1"] and gone["dom"]["nowHidden"] is True, "文件被用户拿走了：播放器收起来"
    for status, words in ((413, "太大"), (404, "已经不在了"), (500, "取不回来")):
        bad = _page(engine, [_payload(_report()), HANG], "\npress('library', 'play', 'l-one');", files='{"l-one": {status: %d, bytes: ""}}' % status)
        assert words in bad["dom"]["status"] and bad["dom"]["statusClass"] == "status bad" and bad["player"]["made"] == []


def test_speed_buttons_work_on_this_page_too(engine):
    files = '{"l-one": {status: 200, bytes: "B"}}'
    out = _page(engine, [_payload(_report()), HANG], "\npress('library', 'play', 'l-one');", files=files)
    assert out["player"]["rate"] == 1 and out["player"]["speeds"].count("data-rate") == 5 and out["player"]["speedsHidden"] is False
    fast = _page(engine, [_payload(_report()), HANG], "\npress('library', 'play', 'l-one'); "
                 "clicks['speeds:click']({target: {closest: function () { return {dataset: {rate: '2'}}; }}});", files=files)
    assert fast["player"]["rate"] == 2 and 'class="spd on" data-rate="2"' in fast["player"]["speeds"]


def test_the_page_script_follows_the_rules_the_bundler_and_the_tests_rely_on():
    for name in ("reading.js", "player.js"):
        text = render.asset(name).decode("utf-8")
        assert "async " not in text and "await " not in text, f"{name}：只用 .then"
        assert "innerHTML = " not in text or "esc(" in text
    assert render.bundle(render.READING_MODULES) and render.bundle(render.REVIEW_MODULES)


# ───────────────────────── 每次请求带一个音色 ─────────────────────────

def _voice(value="") -> dict:
    return {"label": "音色", "custom": "自定义…", "hint": "填 voice_id", "value": value,
            "options": [{"value": "", "text": "跟设置一样（甲）"}, {"value": "v <1>", "text": "绅士 <男>"}]}


def _paste_report(**changes) -> dict:
    return _report(id="reading_paste", title="长文转语音", lists=False, inbox=[], library=[], other={"report": "reading", "text": "朗读"},
                   paste={"words": {"title": "", "start": "开始生成"}, "models": ["m1"], "model": "m1", "folder": "D:\\Out", "picked": 0,
                          "busy": False, "voice": _voice(), "result": "", "bad": False, "can_open": False, "bill": "", "progress": None, **changes})


STARTED = '{"status": 200, "data": {"op": "start", "state": "started"}}'
STATS = '{"status": 200, "data": {"stats": "x"}}'
SAY = "document.getElementById('%s').value = %s;"


def test_the_paste_page_sends_the_chosen_voice_with_the_request(engine):
    here = "location.pathname = '/report/reading_paste';"
    def run(steps):
        page = [_payload(_paste_report()), STATS, HANG, STARTED]
        return _evaluate(engine, FAKE_DOM + FAKE_BROWSER + READING_DOM + PLAYER_DOM + here + "location.hash = '#tok-1'; responses = [" + ",".join(page) +
                         "];\n" + render.bundle(render.READING_MODULES) + steps + "\nreturn JSON.stringify({dom: dom(), requests: requests.map("
                         "function (r) { return {path: r.path, body: r.body ? JSON.parse(r.body) : undefined}; })});")

    start = "clicks['paste-start:click']();"
    out = run(start)
    assert out["requests"][0]["path"] == "/api/report/reading_paste", "哪一页的数据由地址定"
    dom = out["dom"]
    assert dom["listsHidden"] is True and dom["pasteHidden"] is False and dom["pasteTitleHidden"] is True, "页面标题已经是这几个字"
    assert dom["other"] == "http://127.0.0.1:1/report/reading#tok-1" and dom["otherText"] == "朗读"
    assert "绅士 &lt;男&gt;" in dom["pasteVoices"] and "自定义…" in dom["pasteVoices"] and dom["pasteIdHidden"] is True
    assert out["requests"][-1]["body"]["voice"] == "", "没动过 = 跟设置一样"

    chosen = run(SAY % ("paste-voice", "'v <1>'") + "clicks['paste-voice:change']();" + start)
    assert chosen["requests"][-1]["body"]["voice"] == "v <1>"
    custom = run(SAY % ("paste-voice", "'__custom__'") + "clicks['paste-voice:change']();" + SAY % ("paste-voice-id", "' my-clone '") + start)
    assert custom["dom"]["pasteIdHidden"] is False and custom["requests"][-1]["body"]["voice"] == "my-clone"


def test_the_inbox_has_one_voice_for_what_is_started_from_it(engine):
    out = _page(engine, [_payload(_report(voice=_voice("v <1>"))), HANG, STARTED], "press('inbox', 'start', 'i-aaa');")
    assert out["dom"]["inboxVoice"] == "v <1>" and out["dom"]["inboxVoiceHidden"] is False and out["dom"]["pasteHidden"] is True
    assert out["requests"][-1]["body"] == {"op": "start", "source": "inbox", "id": "i-aaa", "confirmed": False, "voice": "v <1>"}
    empty = _page(engine, [_payload(_report(voice=_voice(), inbox=[])), HANG])
    assert empty["dom"]["inboxVoiceHidden"] is True, "没有文件可念时不摆音色"


def test_new_data_does_not_undo_a_voice_picked_but_not_sent_yet(engine):
    fresh = _payload(_report(voice=_voice()), 2)
    out = _page(engine, [_payload(_report(voice=_voice())), fresh, HANG], "")
    assert out["dom"]["inboxVoice"] == ""
    changed = "document.getElementById('inbox-voice').value = 'v <1>'; clicks['inbox-voice:change'](); responses = [" + fresh + ", " + HANG + "]; timers.splice(0).forEach(function (f) { f(); });"
    assert _page(engine, [_payload(_report(voice=_voice())), '{"status": 500, "data": {}}'], changed)["dom"]["inboxVoice"] == "v <1>"
