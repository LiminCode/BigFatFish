# -*- coding: utf-8 -*-
"""长材料朗读的纯逻辑（pet/reading.py）：Markdown → 能念的字、计费字数和估价、切段、一段段合成落盘、
收件箱 / 朗读库 / 缓存的清点和清理。

纪律：不联网、不碰钥匙串——合成一律用假的 ``synth``；目录全在 ``tmp_path``；样例文字中性。
"""
from __future__ import annotations

import os
import random
import sys

import pytest

from pet import minimax_tts as mm
from pet import reading


# ───────────────────────── Markdown → 能念的字 ─────────────────────────

@pytest.mark.parametrize("markdown, spoken", [
    ("", ""),
    ("   \n\n  ", ""),
    ("---\ntitle: x\ntags: [a]\n---\n# Hello\n\nWorld", "Hello.\nWorld"),
    ("before\n\n```python\nprint('never spoken')\n```\n\nafter", "before\nafter"),
    ("a\n\n~~~\ncode\n~~~\nb", "a\nb"),
    ("run `pip install x` now", "run pip install x now"),
    ("see ![alt text](http://example.com/b.png) here", "see here"),
    ("[the docs](https://example.com/a) rock", "the docs rock"),
    ("[the docs][ref] rock\n\n[ref]: https://example.com/a", "the docs rock"),
    ("go to https://example.com/x?y=1 today", "go to today"),
    ("见https://example.com/x，然后继续", "见，然后继续"),
    ("a <b>bold</b> move<br>", "a bold move"),
    ("a <!-- hidden\nstuff --> b", "a b"),
    ("a &amp; b", "a & b"),
    ("## 要点\n- 第一条\n- 第二条。\n1. 第三条", "要点。\n第一条。\n第二条。\n第三条。"),
    ("- [x] done\n- [ ] todo", "done.\ntodo."),
    ("| 名称 | 价格 |\n| --- | ---: |\n| 茶 | 3 元 |", "名称，价格。\n茶，3 元。"),
    ("| name | price |\n|---|---|\n| tea | 3 |", "name, price.\ntea, 3."),
    ("**加粗**和*斜体*，snake_case_name 不动，~~删掉~~", "加粗和斜体，snake_case_name 不动，删掉"),
    ("第一行\n第二行", "第一行第二行"),
    ("first line\nsecond line", "first line second line"),
    ("> 引用的话\n> 第二句", "引用的话第二句"),
    ("> [!note] 提示\n> 框里的话", "提示。\n框里的话"),
    ("Title\n=====\n\ntext\n\n---\n\nmore", "Title.\ntext\nmore"),
    ("见 [[笔记名|那篇笔记]] 和 [[另一篇]]", "见 那篇笔记 和 另一篇"),
    ("图 ![[shot.png]] 在这", "图 在这"),
    ("text[^1] goes on\n\n[^1]: the footnote", "text goes on"),
    ("a  \r\n\r\n\r\n   b\t\tc", "a\nb c"),
    ("2 * 3 = 6", "2 * 3 = 6"),
])
def test_speakable_keeps_the_words_and_drops_the_markup(markdown, spoken):
    assert reading.speakable(markdown) == spoken


def test_speakable_is_deterministic_and_never_keeps_code_or_addresses():
    note = ("---\nkind: post\n---\n# 习惯叠加\n\n把新习惯接在旧习惯后面。详见 [原文](https://example.com/habits)。\n\n"
            "```js\nconsole.log('secret-code')\n```\n\n- 刷牙之后\n- 冥想一分钟\n")
    first = reading.speakable(note)
    assert first == reading.speakable(note) == "习惯叠加。\n把新习惯接在旧习惯后面。详见 原文。\n刷牙之后。\n冥想一分钟。"
    assert "secret-code" not in first and "example.com" not in first and "kind" not in first
    assert reading.speakable(None) == ""


# ───────────────────────── 计费字数和估价 ─────────────────────────

def test_billing_counts_a_chinese_character_twice():
    assert reading.billed_chars("") == 0 and reading.billed_chars("abc 1") == 5
    assert reading.billed_chars("中文") == 4 and reading.billed_chars("a中，") == 4, "汉字算两个，全角标点算一个（官方规则）"
    assert reading.billed_chars("かな한") == 6, "官方没提的假名、谚文仍按两个算"
    assert reading.estimate_usd("中" * 500_000, "speech-2.8-turbo") == pytest.approx(60.0)
    assert reading.estimate_usd("a" * 1_000_000, "speech-2.8-hd") == pytest.approx(100.0)
    assert reading.estimate_usd("a" * 1_000_000, "some-new-model") == pytest.approx(100.0), "不认识的模型按贵的估"
    assert reading.estimate_usd("", "speech-2.8-turbo") == 0.0


# ───────────────────────── 切段 ─────────────────────────

def _same_text(parts: list[str], text: str) -> bool:
    return "".join("".join(part.split()) for part in parts) == "".join(text.split())


def _within(parts: list[str], limit: int) -> bool:
    return all(part and part == part.strip() and reading.billed_chars(part) <= limit and len(part) <= mm.TEXT_LIMIT for part in parts)


def test_short_text_is_one_chunk_and_nothing_is_no_chunk():
    assert reading.chunks("一句话。") == ["一句话。"]
    assert reading.chunks("") == [] and reading.chunks("  \n \n") == []


def test_chunks_break_between_paragraphs_first():
    paragraphs = ["甲" * 1999 + "。", "乙" * 1999 + "。", "丙" * 1999 + "。"]          # 每段计费 4000
    parts = reading.chunks("\n".join(paragraphs), 9000)
    assert parts == [paragraphs[0] + "\n" + paragraphs[1], paragraphs[2]]


def test_a_long_paragraph_breaks_at_sentence_ends_and_a_long_sentence_at_commas():
    sentences = [f"第{i}句" + "话" * 40 + "。" for i in range(60)]
    parts = reading.chunks("".join(sentences), 1000)
    assert len(parts) > 1 and _within(parts, 1000) and _same_text(parts, "".join(sentences))
    assert all(part.endswith("。") for part in parts), "只在句末断"
    clauses = "，".join("字" * 30 for _ in range(40)) + "。"
    parts = reading.chunks(clauses, 500)
    assert len(parts) > 1 and _within(parts, 500) and _same_text(parts, clauses)
    assert all(part.endswith(("，", "。")) for part in parts), "一句太长：在逗号处断"


def test_words_and_numbers_are_not_cut_in_half():
    words = [f"word{i:04}" for i in range(400)] + ["1234567.89", "3,000,000"] * 30
    random.Random(7).shuffle(words)
    text = " ".join(words)
    for limit in (50, 97, 333):
        parts = reading.chunks(text, limit)
        assert _within(parts, limit)
        assert " ".join(parts).split() == words, f"limit={limit}"


def test_one_endless_token_is_cut_anyway_and_nothing_is_lost():
    blob = "a" * 20_500
    parts = reading.chunks(blob, 9000)
    assert [len(part) for part in parts] == [9000, 9000, 2500] and "".join(parts) == blob


def test_a_chunk_never_exceeds_what_one_request_accepts_even_with_a_generous_limit():
    text = " ".join("word" for _ in range(8000))                                  # 39,999 个 ASCII 字符
    parts = reading.chunks(text, 50_000)
    assert len(parts) > 1 and all(len(part) <= mm.TEXT_LIMIT for part in parts) and _same_text(parts, text)


def test_chunking_holds_its_promises_on_mixed_text():
    rng = random.Random(20261213)
    pieces = ["中文的一句话。", "A plain English sentence. ", "逗号，分开，的，短语；", "word ", "\n", "\n\n", "数字 3.14159 和 2026-12-13！",
              "x" * 37, "没有标点的一长串字" * 9, "Question? ", "「引号里的话。」"]
    for _ in range(40):
        text = "".join(rng.choice(pieces) for _ in range(rng.randint(1, 120)))
        for limit in (40, 200, 9000):
            parts = reading.chunks(text, limit)
            assert _within(parts, limit) and _same_text(parts, text), (limit, text[:80])


# ───────────────────────── 一段段合成、落盘 ─────────────────────────

def test_synthesis_writes_the_chunks_in_order_and_reports_progress(tmp_path):
    text = "\n".join(["甲" * 30 + "。", "乙" * 30 + "。", "丙" * 30 + "。"])
    seen, progress = [], []

    def synth(chunk):
        seen.append(chunk)
        return f"<{len(seen)}>".encode()

    out = tmp_path / "note.mp3"
    info = reading.synthesize_to(text, out, synth=synth, on_progress=lambda done, total: progress.append((done, total)), limit=70)
    assert seen == text.split("\n") and out.read_bytes() == b"<1><2><3>"
    assert progress == [(1, 3), (2, 3), (3, 3)]
    assert info == {"path": out, "chunks": 3, "chars": 93, "billed": 183, "bytes": 9}, "字数按真正发出去的那几段算"
    assert [path.name for path in tmp_path.iterdir()] == ["note.mp3"], "临时文件不留"


def test_a_failure_or_a_stop_leaves_nothing_behind(tmp_path):
    text = "\n".join(["甲" * 30 + "。", "乙" * 30 + "。", "丙" * 30 + "。"])
    calls = []

    def breaks(chunk):
        calls.append(chunk)
        if len(calls) == 2:
            raise mm.MiniMaxError(1008, "insufficient balance")
        return b"audio"

    with pytest.raises(mm.MiniMaxError) as failed:
        reading.synthesize_to(text, tmp_path / "a.mp3", synth=breaks, limit=70)
    assert failed.value.code == 1008 and list(tmp_path.iterdir()) == []

    done = []
    with pytest.raises(reading.Stopped):
        reading.synthesize_to(text, tmp_path / "b.mp3", synth=lambda chunk: done.append(chunk) or b"audio",
                              should_stop=lambda: len(done) >= 1, limit=70)
    assert len(done) == 1 and list(tmp_path.iterdir()) == [], "停下来：不再合成下一段，半截文件删掉"

    with pytest.raises(mm.MiniMaxError) as empty:
        reading.synthesize_to("  \n ", tmp_path / "c.mp3", synth=lambda chunk: b"audio")
    assert empty.value.code == mm.BAD_INPUT and list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("code", [reading.RATE_LIMIT_CODE, mm.NETWORK])
def test_a_rate_limit_or_a_network_error_is_waited_out_a_few_times_then_given_up(tmp_path, code):
    slept, attempts = [], []

    def limited(chunk):
        attempts.append(chunk)
        if len(attempts) <= 2:
            raise mm.MiniMaxError(code, "try again")
        return b"ok"

    info = reading.synthesize_to("一句话。", tmp_path / "a.mp3", synth=limited, sleep=slept.append)
    assert info["bytes"] == 2 and len(attempts) == 3 and slept == list(reading.RETRY_WAITS[:2])

    slept.clear()

    def always(chunk):
        raise mm.MiniMaxError(code, "try again")

    with pytest.raises(mm.MiniMaxError):
        reading.synthesize_to("一句话。", tmp_path / "b.mp3", synth=always, sleep=slept.append)
    assert slept == list(reading.RETRY_WAITS) and not (tmp_path / "b.mp3").exists()

    other = []

    def denied(chunk):
        other.append(chunk)
        raise mm.MiniMaxError(2049, "invalid api key")

    with pytest.raises(mm.MiniMaxError):
        reading.synthesize_to("一句话。", tmp_path / "c.mp3", synth=denied, sleep=slept.append)
    assert len(other) == 1, "别的错误不重试"


# ───────────────────────── 几段 mp3 接成一个：每段自己的文件头要去掉 ─────────────────────────

def _frame(payload: bytes = b"") -> bytes:
    """一个 MPEG-1 Layer III、64 kbps、32 kHz 的帧（288 字节）：帧头 + 内容。"""
    return (bytes([0xFF, 0xFB, 0x58, 0xC0]) + payload).ljust(288, b"\x00")


def _id3(size: int = 20) -> bytes:
    return b"ID3\x04\x00\x00" + bytes([0, 0, 0, size]) + b"t" * size


AUDIO = _frame(b"first audio frame") + _frame(b"second audio frame")
INFO = _frame(b"\x00" * 17 + b"Info" + b"\x00" * 100)                             # 单声道：帧头后 17 字节边信息，然后是标记
XING = _frame(b"\x00" * 17 + b"Xing" + b"\x00" * 100)


@pytest.mark.parametrize("raw, cleaned", [
    (AUDIO, AUDIO),
    (_id3() + INFO + AUDIO, AUDIO),
    (XING + AUDIO, AUDIO),
    (_id3(90) + AUDIO, AUDIO),
    (_id3() + INFO + AUDIO + b"TAG" + b"x" * 125, AUDIO),
    (b"", b""), (b"<mp3:1>", b"<mp3:1>"), (b"ID3", b"ID3"),
    (b"ID3\x04\x00\x00\x00\x00\x7f\x7f" + AUDIO, b"ID3\x04\x00\x00\x00\x00\x7f\x7f" + AUDIO),     # 标签说自己比文件还长：不动
    (INFO, INFO),                                                                    # 只有那一帧：不能删成空的
], ids=["plain", "id3+info", "xing", "id3-only", "id3+info+id3v1", "empty", "not-mp3", "short", "lying-tag", "lone-info"])
def test_per_chunk_file_headers_are_stripped_and_anything_unrecognised_is_left_alone(raw, cleaned):
    assert reading.clean_mp3(raw) == cleaned


def test_a_real_mp3_loses_its_tag_and_its_length_frame_and_nothing_else():
    """仓库里随手一个真的 mp3（开头是 ID3v2 标签 + 一个 Xing 帧）：去掉这两样，剩下的原封不动、从帧同步字开始。"""
    from pathlib import Path

    sample = Path(reading.__file__).resolve().parent.parent / "assets" / "sounds" / "duck" / "Ya1.mp3"
    raw = sample.read_bytes()
    out = reading.clean_mp3(raw)
    assert raw[:3] == b"ID3" and b"Xing" in raw[:120], "样本变了：换一个带标签和 Xing 帧的"
    assert out[0] == 0xFF and out[1] & 0xE0 == 0xE0 and b"Xing" not in out[:120] and b"ID3" != out[:3]
    assert raw.endswith(out) and 0 < len(raw) - len(out) < 1500


def test_chunks_are_joined_without_their_headers_so_the_player_sees_one_stream(tmp_path):
    text = "\n".join(["甲" * 30 + "。", "乙" * 30 + "。"])
    info = reading.synthesize_to(text, tmp_path / "a.mp3", synth=lambda chunk: _id3() + INFO + AUDIO, limit=70)
    assert (tmp_path / "a.mp3").read_bytes() == AUDIO + AUDIO and info["bytes"] == len(AUDIO) * 2


def test_an_existing_file_is_never_overwritten(tmp_path):
    (tmp_path / "book.mp3").write_bytes(b"old")
    (tmp_path / "book (2).mp3").write_bytes(b"older")
    info = reading.synthesize_to("一句话。", tmp_path / "book.mp3", synth=lambda chunk: b"new")
    assert info["path"] == tmp_path / "book (3).mp3" and info["path"].read_bytes() == b"new"
    assert (tmp_path / "book.mp3").read_bytes() == b"old" and (tmp_path / "book (2).mp3").read_bytes() == b"older"
    assert reading.free_path(tmp_path, "fresh") == tmp_path / "fresh.mp3"


# ───────────────────────── 朗读目录在不在 ─────────────────────────

def test_the_directory_is_resolved_when_used_and_says_what_is_missing(tmp_path):
    assert reading.locate(str(tmp_path)) == (tmp_path, "ok")
    assert reading.locate(str(tmp_path / "nope")) == (tmp_path / "nope", "missing")
    assert reading.locate("")[1] == "missing" and reading.locate("relative/dir")[1] == "missing"


@pytest.mark.skipif(sys.platform != "win32", reason="盘符只有 Windows 有")
def test_a_missing_drive_is_told_apart_from_a_missing_folder():
    present = {"D:\\": False}
    assert reading.locate("D:\\Reading", isdir=lambda path: present.get(str(path), False))[1] == "no_drive", "盘符都不在"
    present["D:\\"] = True
    assert reading.locate("D:\\Reading", isdir=lambda path: present.get(str(path), False))[1] == "missing"
    present["D:\\Reading"] = True
    assert reading.locate("D:\\Reading", isdir=lambda path: present.get(str(path), False))[1] == "ok"


# ───────────────────────── 收件箱 ─────────────────────────

def _inbox(root, files: dict) -> None:
    for name, content in files.items():
        path = root / "inbox" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content if isinstance(content, bytes) else content.encode("utf-8"))


def test_the_inbox_lists_only_regular_text_files_directly_inside_it(tmp_path):
    _inbox(tmp_path, {"b-article.md": "# B", "A-book.TXT": "a", "notes.docx": "x", "sub/deep.md": "no", ".hidden.md": "no",
                      "~draft.txt": "no"})
    (tmp_path / "outside.md").write_text("no", encoding="utf-8")
    items = reading.inbox_files(tmp_path)
    assert [(item.name, item.size, item.too_large) for item in items] == [("A-book.TXT", 1, False), ("b-article.md", 3, False)]
    assert all(item.path.parent == tmp_path / "inbox" for item in items)
    assert reading.inbox_files(tmp_path / "missing") == []
    (tmp_path / "flat").mkdir()
    (tmp_path / "flat" / "inbox").write_text("a file, not a folder", encoding="utf-8")
    assert reading.inbox_files(tmp_path / "flat") == []


def test_links_in_the_inbox_are_not_followed(tmp_path):
    secret = tmp_path / "elsewhere" / "private.md"
    secret.parent.mkdir()
    secret.write_text("private", encoding="utf-8")
    _inbox(tmp_path, {"real.md": "ok"})
    try:
        os.symlink(secret, tmp_path / "inbox" / "link.md")
    except OSError:
        pytest.skip("这台机器上建不了符号链接")
    assert [item.name for item in reading.inbox_files(tmp_path)] == ["real.md"]
    linked = tmp_path / "linked"
    linked.mkdir()
    os.symlink(tmp_path / "inbox", linked / "inbox", target_is_directory=True)
    assert reading.inbox_files(linked) == [], "收件箱本身是链接：不进去"


def test_an_oversized_inbox_file_is_listed_but_refused(tmp_path):
    _inbox(tmp_path, {"small.md": "ok", "huge.txt": b"x" * 2048})
    items = {item.name: item for item in reading.inbox_files(tmp_path, max_bytes=1024)}
    assert items["huge.txt"].too_large is True and items["small.md"].too_large is False
    with pytest.raises(reading.TooLarge):
        reading.read_inbox(items["huge.txt"], max_bytes=1024)
    assert reading.read_inbox(items["small.md"], max_bytes=1024) == "ok"
    items["small.md"].path.write_bytes(b"y" * 4096)                              # 清点之后变大了：读的时候再量一次
    with pytest.raises(reading.TooLarge):
        reading.read_inbox(items["small.md"], max_bytes=1024)


def test_inbox_text_is_decoded_whatever_windows_saved_it_as(tmp_path):
    _inbox(tmp_path, {"utf8.md": "中文 text", "bom.txt": b"\xef\xbb\xbf" + "带签名".encode("utf-8"),
                      "gbk.txt": "记事本存的".encode("gbk")})
    items = {item.name: item for item in reading.inbox_files(tmp_path)}
    assert reading.read_inbox(items["utf8.md"]) == "中文 text"
    assert reading.read_inbox(items["bom.txt"]) == "带签名"
    assert reading.read_inbox(items["gbk.txt"]) == "记事本存的"
    items["utf8.md"].path.unlink()
    with pytest.raises(OSError):
        reading.read_inbox(items["utf8.md"])


# ───────────────────────── 朗读库和缓存 ─────────────────────────

def _mp3(folder, name: str, size: int, age: float) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_bytes(b"m" * size)
    os.utime(path, (1_800_000_000 - age, 1_800_000_000 - age))


def test_the_library_is_the_mp3_files_directly_in_the_directory_newest_first(tmp_path):
    _mp3(tmp_path, "old.mp3", 10, age=300)
    _mp3(tmp_path, "new.MP3", 30, age=100)
    _mp3(tmp_path, "half.mp3.part", 99, age=0)
    _mp3(tmp_path / "inbox", "not-mine.mp3", 99, age=0)
    (tmp_path / "cover.jpg").write_bytes(b"j" * 7)
    items = reading.library_files(tmp_path)
    assert [(item.name, item.size) for item in items] == [("new.MP3", 30), ("old.mp3", 10)]
    assert reading.usage(tmp_path) == {"files": 2, "bytes": 40}
    assert reading.usage(tmp_path / "nope") == {"files": 0, "bytes": 0} and reading.library_files(tmp_path / "nope") == []


def test_prune_removes_the_oldest_cache_files_until_it_fits(tmp_path):
    cache = tmp_path / reading.CACHE_DIR
    for index, age in enumerate((500, 400, 300, 200)):
        _mp3(cache, f"{index}.mp3", 100, age=age)
    _mp3(cache, "stale.mp3.part", 50, age=9000)
    assert reading.prune(cache, 250) == 2
    assert sorted(path.name for path in cache.iterdir()) == ["2.mp3", "3.mp3"], "最旧的先走；没写完的半截文件也清掉"
    assert reading.prune(cache, 250) == 0
    assert reading.prune(cache, 10, keep=cache / "3.mp3") == 1 and [path.name for path in cache.iterdir()] == ["3.mp3"], "刚做出来的那个不删"
    assert reading.prune(tmp_path / "nope" / reading.CACHE_DIR, 10) == 0


def test_prune_refuses_any_directory_that_is_not_the_app_cache(tmp_path):
    """朗读库（用户特意生成的）永远不自动删：清理函数只认那个叫 reading_cache 的目录。"""
    library = tmp_path / "Reading"
    _mp3(library, "book.mp3", 100, age=500)
    with pytest.raises(ValueError):
        reading.prune(library, 0)
    assert (library / "book.mp3").exists()


# ───────────────────────── 名字和标识 ─────────────────────────

@pytest.mark.parametrize("stem, safe", [
    ("第三章 习惯", "第三章 习惯"), ("a/b\\c:d*e?f\"g<h>i|j", "a b c d e f g h i j"), ("  trailing dots... ", "trailing dots"),
    ("CON", "_CON"), ("com1", "_com1"), ("", "reading"), ("...", "reading"), ("tab\tand\nnewline", "tab and newline"),
    ("x" * 300, "x" * 120),
])
def test_output_names_are_safe_on_windows(stem, safe):
    assert reading.safe_name(stem) == safe


def test_ids_are_opaque_stable_and_carry_no_name():
    first = reading.item_id("i", "第三章 习惯.md")
    assert first == reading.item_id("i", "第三章 习惯.md") != reading.item_id("l", "第三章 习惯.md")
    assert first.startswith("i-") and first[2:].isalnum() and "习惯" not in first and len(first) == 26
    key = reading.cache_key("要念的字", voice="v1", model="m1", bitrate=64000)
    assert key == reading.cache_key("要念的字", voice="v1", model="m1", bitrate=64000) and len(key) == 32
    assert len({key, reading.cache_key("要念的字。", voice="v1", model="m1", bitrate=64000),
                reading.cache_key("要念的字", voice="v2", model="m1", bitrate=64000),
                reading.cache_key("要念的字", voice="v1", model="m2", bitrate=64000),
                reading.cache_key("要念的字", voice="v1", model="m1", bitrate=128000)}) == 5, "字、音色、模型、码率，变一样就是另一段"


def test_audio_is_read_whole_up_to_the_cap(tmp_path):
    path = tmp_path / "a.mp3"
    path.write_bytes(b"m" * 2000)
    assert reading.read_audio(path, max_bytes=2000) == b"m" * 2000
    with pytest.raises(reading.TooLarge):
        reading.read_audio(path, max_bytes=1999)
    with pytest.raises(OSError):
        reading.read_audio(tmp_path / "gone.mp3")
    secret = tmp_path / "private.bin"
    secret.write_bytes(b"private")
    try:
        os.symlink(secret, tmp_path / "swapped.mp3")
    except OSError:
        return                                                                    # 这台机器上建不了符号链接
    with pytest.raises(OSError):
        reading.read_audio(tmp_path / "swapped.mp3")                              # 清点之后被换成了链接：不跟过去
