# -*- coding: utf-8 -*-
"""长材料朗读的纯逻辑：把一篇 Markdown / 文本变成能念的字、估价、切段、一段段合成成一个 mp3，以及清点朗读目录。

**不依赖 Qt，自己不联网**：合成由调用方把 ``synth(一段字) -> mp3 字节`` 传进来（``reading_service`` 传的是
``minimax_tts.synthesize``）。决定见 docs/adr/0025-long-form-reading.md，机制见 docs/reading.md。

两种存放，两条容量规矩：

- **朗读缓存**（``<数据目录>/reading_cache/<指纹>.mp3``）：复习笔记的音频，肥鱼自己生成、自己管——超过上限就从最旧的删起
  （``prune``，它只认这个名字的目录）；
- **朗读库**（设置里的朗读目录，默认 ``D:\\Reading``）：用户特意让它念的文件，**永远不自动删**。这里只有清点
  （``library_files`` / ``usage``），没有任何一个函数会删朗读库里的东西。

收件箱是 ``<朗读目录>/inbox``：只认直接放在里面的 ``.md`` / ``.txt`` 普通文件——不进子目录、不跟链接、超过
``INBOX_MAX_BYTES`` 的不读。要读哪个文件只能从 ``inbox_files`` 的结果里拿（``read_inbox`` 收的是那一项，不是路径）。
"""
from __future__ import annotations

import hashlib
import html
import os
import re
import stat
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from . import minimax_tts

CACHE_DIR = "reading_cache"             # 数据目录下的朗读缓存（data_stores 的 reading_cache）
INBOX_DIR = "inbox"
INBOX_SUFFIXES = (".md", ".txt")
AUDIO_SUFFIX = ".mp3"
PART_SUFFIX = ".part"                   # 正在写的那个文件：<名字>.mp3.part，写完改名
INBOX_MAX_BYTES = 5 << 20               # 收件箱里一个文件最多读这么大（5 MiB 的中文约 170 万字，已经远超一次该念的量）
LIST_MAX = 500                          # 收件箱 / 朗读库一次最多列这么多个
#: 一段最多多少「计费字符」。服务一次收不到一万字符；不确定它按哪种算法数，所以两种都卡：计费字符 ≤ 这个数，
#: 原始长度 ≤ ``minimax_tts.TEXT_LIMIT``。
CHUNK_BILLED = 9_000
#: 长材料用 64 kbps（单声道人声够用）：一分钟约 0.48 MB、一小时约 29 MB。报时那种短句仍是 128 kbps。
BITRATE = 64_000
#: 每百万计费字符的美元价（2026-12 的官方价）；不认识的模型按最贵的估
USD_PER_MILLION = {"speech-2.8-turbo": 60.0, "speech-2.8-hd": 100.0, "speech-2.6-turbo": 60.0}
CONFIRM_USD = 0.20                      # 估价超过它，页面先问一句、把数字给人看
RATE_LIMIT_CODE = 1002                  # 服务的「限流」（每分钟 60 次）
RETRY_WAITS = (2.0, 5.0, 15.0)          # 撞上限流、一时连不上：同一段等这几次再试，还不行就算失败
_RETRY_CODES = (RATE_LIMIT_CODE, minimax_tts.NETWORK)
#: 页面里播放是把整个文件取成一段 blob，所以一次响应有上限：64 MiB ≈ 64 kbps 下 2 小时 20 分。更大的文件照样在
#: 朗读库里，只是页面上不能播（回 413），用播放器打开。
AUDIO_MAX_BYTES = 64 << 20
_NAME_MAX = 120
_RESERVED = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))}


class Stopped(Exception):
    """用户点了取消（或者应用在退出）：这一次不做了，半截文件已经删掉。"""


class TooLarge(Exception):
    """文件超过上限：收件箱里的不读，朗读库里的不在页面上播。"""


@dataclass(frozen=True)
class Entry:
    """清点出来的一个文件。``path`` 只在肥鱼自己手里传，不出进程、不进页面数据。"""

    name: str
    path: Path
    size: int
    mtime: float
    too_large: bool = False


# ───────────────────────── Markdown → 能念的字 ─────────────────────────

_WIDE = r"\u1100-\u115f\u2e80-\ua4cf\uac00-\ud7a3\uf900-\ufaff\ufe30-\ufe4f\uff00-\uff60\uffe0-\uffe6\U00020000-\U0003fffd"
_WIDE_RUN = re.compile(f"[{_WIDE}]+")
#: 计费时算两个字符的：汉字（官方规则写明），以及官方没提的假名、谚文（宁可估多）。全角标点、全角字母数字按一个算。
_DOUBLE_RUN = re.compile(r"[\u1100-\u115f\u2e80-\u2fff\u3005-\u3007\u3040-\ua4cf\uac00-\ud7a3\uf900-\ufaff\U00020000-\U0003fffd]+")
_FRONT = re.compile(r"\A\ufeff?---[ \t]*\n.*?\n(?:---|\.\.\.)[ \t]*(?:\n|\Z)", re.S)
_COMMENT = re.compile(r"<!--.*?-->", re.S)
_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
_HEADING = re.compile(r"^ {0,3}#{1,6}[ \t]+(.*?)[ \t#]*$")
_UNDERLINE = re.compile(r"^ {0,3}(?:=+|-+)[ \t]*$")
_RULE = re.compile(r"^ {0,3}(?:(?:\*[ \t]*){3,}|(?:-[ \t]*){3,}|(?:_[ \t]*){3,})$")
_QUOTE = re.compile(r"^[ \t]*(?:>[ \t]?)+")
_CALLOUT = re.compile(r"^\[![^\]]*\][+-]?[ \t]*")
_LIST = re.compile(r"^[ \t]*(?:[-*+]|\d{1,9}[.)])[ \t]+(?:\[[ xX]\][ \t]+)?(.*)$")
_DEFINITION = re.compile(r"^ {0,3}\[[^\]]+\]:[ \t]*\S")
_TABLE_RULE = re.compile(r"^[ \t]*\|?[ \t]*:?-+:?[ \t]*(?:\|[ \t]*:?-+:?[ \t]*)*\|?[ \t]*$")
_INLINE = (
    (re.compile(r"!\[\[[^\]]*\]\]"), ""),                               # Obsidian 嵌入的图
    (re.compile(r"!\[[^\]]*\]\([^)]*\)"), ""),                          # 图片：什么都不念
    (re.compile(r"!\[[^\]]*\]\[[^\]]*\]"), ""),
    (re.compile(r"\[\[[^\]|]*\|([^\]]*)\]\]"), r"\1"),                   # [[笔记|叫法]] → 叫法
    (re.compile(r"\[\[([^\]]*)\]\]"), r"\1"),
    (re.compile(r"\[\^[^\]]+\]"), ""),                                  # 脚注的记号
    (re.compile(r"\[([^\]]*)\]\([^)]*\)"), r"\1"),                      # [字](网址) → 字
    (re.compile(r"\[([^\]]+)\]\[[^\]]*\]"), r"\1"),
    (re.compile(r"<https?://[^>\s]*>"), ""),
    (re.compile(r"</?[A-Za-z][^<>]*>"), ""),                            # HTML 标签（「a < b」不是标签，留着）
)
_URL = re.compile(r"(?:https?://|www\.)[A-Za-z0-9\-._~:/?#\[\]@!$&'()*+,;=%]+")
_URL_TAIL = ".,;:!?)'\""
_CODE_TICKS = re.compile(r"`+")
_STRONG = re.compile(r"\*\*|~~")
_STAR = re.compile(r"(?<![\s*])\*|\*(?![\s*])")
_UNDERSCORE = re.compile(r"(?<![A-Za-z0-9])_{1,2}(?=\S)|(?<=\S)_{1,2}(?![A-Za-z0-9])")
_SPACES = re.compile(r"[ \t\u00a0\u3000]+")
_ENDS = "。！？!?.…；;：:，,、"
_CLOSERS = "”’\"')）」』】》"


def _wide(char: str) -> bool:
    return bool(char) and _WIDE_RUN.match(char) is not None


def _bare_url(match: re.Match) -> str:
    url = match.group(0)
    return url[len(url.rstrip(_URL_TAIL)):]                # 网址不念；它后面跟着的句读留下


def _inline(text: str) -> str:
    for pattern, replacement in _INLINE:
        text = pattern.sub(replacement, text)
    text = _URL.sub(_bare_url, text)
    text = _CODE_TICKS.sub("", text)
    text = _UNDERSCORE.sub("", _STAR.sub("", _STRONG.sub("", text)))
    return _SPACES.sub(" ", html.unescape(text)).strip()


def _stop(text: str) -> str:
    """标题、列表项、表格行：后面补一个句读，念出来才有停顿。本来就以句读结尾的不动。"""
    if not text or text.rstrip(_CLOSERS)[-1:] in _ENDS:
        return text
    return text + ("。" if _WIDE_RUN.search(text) else ".")


def _cells(line: str) -> list[str]:
    return [cell for cell in (_inline(part) for part in line.strip().strip("|").split("|")) if cell]


def _row(cells: list[str]) -> str:
    return _stop(("，" if any(_WIDE_RUN.search(cell) for cell in cells) else ", ").join(cells))


def speakable(markdown) -> str:
    """Markdown（或纯文本）→ 一行一段的、能直接交给语音合成的字。同样的输入永远得到同样的输出。

    不念的：开头的 front matter、代码块、图片、网址、HTML 标签和注释、链接定义和脚注定义。留字去记号的：标题、列表、
    引用、强调、行内代码、``[字](网址)``。标题、列表项、表格的每一行各成一段并补上句读；段内的换行按空格接上
    （两边都是汉字就直接接）。"""
    text = str(markdown or "").replace("\r\n", "\n").replace("\r", "\n")
    text = _COMMENT.sub(" ", _FRONT.sub("", text, count=1))
    out: list[str] = []                 # 已经定下来的段
    para: list[str] = []                # 正在攒的那一段里的行
    fence = ""                          # 正在哪种围栏的代码块里
    table = False                       # 上一行是表格的一部分

    def flush() -> None:
        if para:
            joined = para[0]
            for line in para[1:]:
                joined += ("" if _wide(joined[-1:]) and _wide(line[:1]) else " ") + line
            out.append(joined)
            para.clear()

    def block(piece: str) -> None:
        flush()
        if piece:
            out.append(piece)

    for raw in text.split("\n"):
        opener = _FENCE.match(raw)
        if fence:
            if opener and opener.group(1)[0] == fence[0] and len(opener.group(1)) >= len(fence) and not raw.strip(" `~"):
                fence = ""
            continue
        if opener:
            flush()
            fence, table = opener.group(1), False
            continue
        line = _QUOTE.sub("", raw).rstrip()
        callout = _CALLOUT.match(line)
        if callout:                                         # > [!note] 标题：标题自己成一段
            block(_stop(_inline(line[callout.end():])))
            table = False
            continue
        if not line.strip():
            flush()
            table = False
            continue
        if _TABLE_RULE.match(line) and "|" in line:
            if para and "|" in para[-1]:                    # 表头那一行没有外侧竖线：刚才当成了普通行
                header = para.pop()
                block(_row([cell for cell in (part.strip() for part in header.split("|")) if cell]))
            table = True
            continue
        if line.lstrip().startswith("|") or (table and "|" in line):
            block(_row(_cells(line)))
            table = True
            continue
        table = False
        if _UNDERLINE.match(line) and para:                 # 上一行是标题（Setext 写法）
            title = _stop(para.pop())
            block(title)
            continue
        if _RULE.match(line) or _DEFINITION.match(line):
            flush()
            continue
        heading = _HEADING.match(line)
        if heading:
            block(_stop(_inline(heading.group(1))))
            continue
        item = _LIST.match(line)
        if item:
            block(_stop(_inline(item.group(1))))
            continue
        plain = _inline(line)
        if plain:
            para.append(plain)
    flush()
    return "\n".join(out)


# ───────────────────────── 计费字数和估价 ─────────────────────────

def billed_chars(text: str) -> int:
    """服务按字符计费。官方规则（2026-12）：一个汉字算两个，字母、数字、标点、空格、换行算一个。这只是事前估计，
    合成完以服务回的 ``usage_characters`` 为准（``minimax_tts.Audio.billed``）。"""
    text = str(text or "")
    return len(text) + sum(len(run) for run in _DOUBLE_RUN.findall(text))


def estimate_usd(text: str, model: str) -> float:
    """念完这段字大约多少美元（按 ``USD_PER_MILLION``；实际以服务的账单为准）。"""
    rate = USD_PER_MILLION.get(str(model), max(USD_PER_MILLION.values()))
    return billed_chars(text) * rate / 1_000_000


# ───────────────────────── 切段 ─────────────────────────

_SPLITTERS = (
    re.compile(r"[^\n]*\n+|[^\n]+\Z"),                                                    # 段
    re.compile(r".*?(?:[。！？!?；;]+[”’\"')）」』】》]*|\.(?=\s))\s*|.+\Z", re.S),             # 句
    re.compile(r".*?(?:[，、：]+|[,:](?=\s)\s*|\s+)|.+\Z", re.S),                           # 逗号、空白
)
_WORD = re.compile(r"[A-Za-z0-9_.,'\-]")


def _hard(text: str, fits: Callable[[str], bool]) -> list[str]:
    """哪种停顿都没有的一长串：按长度硬切，切点尽量不落在一个英文词 / 数字中间。"""
    out = []
    while text:
        low, high = 1, len(text)
        while low < high:                                   # 最长的、还装得下的前缀
            mid = (low + high + 1) // 2
            low, high = (mid, high) if fits(text[:mid]) else (low, mid - 1)
        cut = low
        if cut < len(text):
            back = cut
            while back > 0 and _WORD.match(text[back - 1]) and _WORD.match(text[back]):
                back -= 1
            cut = back or cut                               # 整段就是一个词：只能硬切
        out.append(text[:cut])
        text = text[cut:]
    return out


def chunks(text: str, limit: int = CHUNK_BILLED) -> list[str]:
    """把要念的字切成几段，每段一次请求。先在段落之间切，一段太长在句末切，一句太长在逗号 / 空白处切，都没有才硬切。

    每段都满足：计费字符 ≤ ``limit``、长度 ≤ ``minimax_tts.TEXT_LIMIT``、非空、两头没有空白；按顺序拼起来就是原文
    （只差空白）。"""
    limit = max(1, int(limit))

    def fits(piece: str) -> bool:
        return len(piece) <= minimax_tts.TEXT_LIMIT and billed_chars(piece) <= limit

    done: list[str] = []
    held: list[str] = []                # 正在攒的那一段的各块；下面两个数是它们的长度和计费字符之和（含两头的空白）
    held_len = held_billed = 0

    def close() -> None:
        nonlocal held_len, held_billed
        joined = "".join(held).strip()
        if joined:
            done.append(joined)
        held.clear()
        held_len = held_billed = 0

    def hold(piece: str, size: int, cost: int) -> None:
        nonlocal held_len, held_billed
        held.append(piece)
        held_len, held_billed = held_len + size, held_billed + cost

    def add(piece: str, level: int) -> None:
        size, cost = len(piece), billed_chars(piece)
        if held_len + size <= minimax_tts.TEXT_LIMIT and held_billed + cost <= limit:
            hold(piece, size, cost)                         # 绝大多数走这里：只做加法，不重新数整段
            return
        if held and fits(("".join(held) + piece).strip()):  # 只差两头的空白：去掉就装得下
            hold(piece, size, cost)
            return
        stripped = piece.strip()
        if fits(stripped):
            close()
            hold(piece, size, cost)
            return
        if level >= len(_SPLITTERS):
            close()
            parts = _hard(stripped, fits)
            done.extend(parts[:-1])
            if parts:
                hold(parts[-1], len(parts[-1]), billed_chars(parts[-1]))
            return
        for part in _SPLITTERS[level].findall(piece):
            add(part, level + 1)

    add(str(text or ""), 0)
    close()
    return done


# ───────────────────────── 一段 mp3 的文件头 ─────────────────────────

#: MPEG 音频帧头里的码率表（Layer III，kbps）：MPEG-1 一张，MPEG-2 / 2.5 一张；采样率按版本位查
_MP3_KBPS = {True: (0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320, 0),
             False: (0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160, 0)}
_MP3_HZ = {3: (44100, 48000, 32000), 2: (22050, 24000, 16000), 0: (11025, 12000, 8000)}
_LENGTH_TAGS = (b"Xing", b"Info", b"VBRI")


def _frame_length(header: bytes) -> int:
    """一个 Layer III 帧有多少字节（看帧头的四个字节）；不像帧头就是 0。"""
    if len(header) < 4 or header[0] != 0xFF or header[1] & 0xE0 != 0xE0:
        return 0
    version, layer, rate_index = (header[1] >> 3) & 3, (header[1] >> 1) & 3, (header[2] >> 2) & 3
    if version == 1 or layer != 1 or rate_index == 3:
        return 0
    kbps = _MP3_KBPS[version == 3][header[2] >> 4]
    if not kbps:
        return 0
    return (144 if version == 3 else 72) * kbps * 1000 // _MP3_HZ[version][rate_index] + ((header[2] >> 1) & 1)


def clean_mp3(audio: bytes) -> bytes:
    """一段合成结果接进长文件之前，去掉它自带的「我是一个完整文件」的那几样：开头的 ID3v2 标签、紧跟着的 Xing / Info / VBRI
    帧（里面写着这一段自己有多少帧、拖动用的索引）、结尾的 ID3v1 标签。剩下的是一帧接一帧的声音。

    不去掉的话，几段接起来播放器只认第一段的那份索引：总时长和拖动都对不上（2026-12-13 用 ffmpeg 做的样本在浏览器里实测：
    22 秒的文件拖到 15 秒，播完时显示 31 秒）。认不出来的字节原样返回——宁可留着文件头，也不删错。"""
    data = bytes(audio or b"")
    if data[:3] == b"ID3" and len(data) > 10 and all(byte < 0x80 for byte in data[6:10]):
        end = 10 + (data[6] << 21 | data[7] << 14 | data[8] << 7 | data[9]) + (10 if data[5] & 0x10 else 0)
        if end < len(data):
            data = data[end:]
    length = _frame_length(data[:4])
    if 0 < length < len(data) and any(tag in data[:48] for tag in _LENGTH_TAGS):
        data = data[length:]
    if len(data) > 128 and data[-128:-125] == b"TAG":
        data = data[:-128]
    return data


# ───────────────────────── 一段段合成、落盘 ─────────────────────────

def synthesize_to(text: str, out_path, *, synth: Callable[[str], bytes], should_stop: Callable[[], bool] = lambda: False,
                  on_progress: Callable[[int, int], object] | None = None, sleep: Callable[[float], object] = time.sleep,
                  limit: int = CHUNK_BILLED) -> dict:
    """把 ``text`` 切段、逐段 ``synth``、接成一个 mp3。先写 ``<out_path>.part``，全部成了才改名；失败或被叫停什么都不留。

    每段都是同样的采样率和码率，mp3 是一帧一帧的，所以几段的声音帧接起来就是一个能播的文件；每段自带的文件头先去掉
    （``clean_mp3``），不然播放器的总时长和拖动对不上。撞上限流或网络出错（``_RETRY_CODES``）时同一段按 ``RETRY_WAITS``
    等几次再试，别的错误不重试。``out_path`` 已经有文件就换个名字
    （``名字 (2).mp3``），绝不覆盖。返回 ``{path（实际写到哪）, chunks, chars, billed, bytes}``；被叫停抛 ``Stopped``。
    目录要先在：这里不建目录。会联网、会等，只该在后台线程里调。"""
    parts = chunks(text, limit)
    if not parts:
        raise minimax_tts.MiniMaxError(minimax_tts.BAD_INPUT, "没有要念的字")
    out_path = Path(out_path)
    part_path = out_path.with_name(out_path.name + PART_SUFFIX)
    written = 0
    try:
        with open(part_path, "wb") as handle:
            for index, chunk in enumerate(parts):
                audio = clean_mp3(_synth_with_retry(synth, chunk, should_stop, sleep))
                handle.write(audio)
                written += len(audio)
                if on_progress is not None:
                    on_progress(index + 1, len(parts))
        if should_stop():
            raise Stopped()
        final = out_path if not out_path.exists() else free_path(out_path.parent, out_path.stem)
        os.replace(part_path, final)
    except BaseException:
        try:
            part_path.unlink()
        except OSError:
            pass
        raise
    return {"path": final, "chunks": len(parts), "chars": sum(len(chunk) for chunk in parts),
            "billed": sum(billed_chars(chunk) for chunk in parts), "bytes": written}


def _synth_with_retry(synth, chunk: str, should_stop, sleep) -> bytes:
    """超时的那一次服务可能已经计费：重试最多多花一段的钱，整个任务作废要赔上前面所有段的。"""
    for wait in (*RETRY_WAITS, None):
        if should_stop():
            raise Stopped()
        try:
            return synth(chunk)
        except minimax_tts.MiniMaxError as exc:
            if exc.code not in _RETRY_CODES or wait is None:
                raise
            sleep(wait)
    raise AssertionError("unreachable")


# ───────────────────────── 朗读目录：在不在、里面有什么 ─────────────────────────

def locate(directory, *, isdir: Callable[[object], bool] = os.path.isdir) -> tuple[Path, str]:
    """设置里那个朗读目录此刻的样子：``ok`` / ``no_drive``（盘符都不在：移动硬盘没插、盘符变了）/ ``missing``
    （没有这个文件夹，或者写的不是完整路径）。设置的归一化不碰磁盘，所以在用的时候才看。**不替用户建目录。**"""
    path = Path(os.path.expandvars(str(directory or "").strip()))
    if not path.is_absolute():
        return path, "missing"
    if not isdir(Path(path.anchor)):
        return path, "no_drive"
    return path, "ok" if isdir(path) else "missing"


def _real_dir(path: Path) -> bool:
    """是个真目录：不是符号链接、不是目录联接（联接和链接一样能把人带到别处）。"""
    try:
        if path.is_symlink() or getattr(os.path, "isjunction", lambda _p: False)(path):
            return False
        return stat.S_ISDIR(os.lstat(path).st_mode)
    except OSError:
        return False


def _regular_files(folder: Path, suffixes: tuple[str, ...]) -> list[Entry]:
    """``folder`` 里直接放着的、后缀对得上的普通文件（不进子目录、不跟链接、点和波浪号开头的不算）。"""
    if not _real_dir(folder):
        return []
    found = []
    try:
        with os.scandir(folder) as entries:
            for entry in entries:
                name = entry.name
                if name.startswith((".", "~")) or not name.lower().endswith(suffixes):
                    continue
                try:
                    if entry.is_symlink() or not entry.is_file(follow_symlinks=False):
                        continue
                    info = entry.stat(follow_symlinks=False)
                except OSError:
                    continue
                found.append(Entry(name, Path(entry.path), int(info.st_size), float(info.st_mtime)))
    except OSError:
        return []
    return found


def inbox_files(directory, *, max_bytes: int = INBOX_MAX_BYTES) -> list[Entry]:
    """收件箱（``<朗读目录>/inbox``）里能念的文件，按名字排。太大的也列出来，标着 ``too_large``（``read_inbox`` 不读它）。"""
    found = _regular_files(Path(directory) / INBOX_DIR, INBOX_SUFFIXES)
    found.sort(key=lambda entry: (entry.name.casefold(), entry.name))
    return [Entry(e.name, e.path, e.size, e.mtime, e.size > max_bytes) for e in found[:LIST_MAX]]


def read_inbox(entry: Entry, *, max_bytes: int = INBOX_MAX_BYTES) -> str:
    """读收件箱里的一个文件。只收 ``inbox_files`` 给出来的那一项；读的时候再看一次：还是普通文件、还没超过上限。
    编码先按 UTF-8（带不带签名都行），不是就按 GB18030（Windows 记事本存的中文），再不行把坏字节换掉。"""
    descriptor = os.open(entry.path, os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0))
    with os.fdopen(descriptor, "rb") as handle:
        info = os.fstat(handle.fileno())
        if not stat.S_ISREG(info.st_mode):
            raise OSError("not a regular file")
        if info.st_size > max_bytes:
            raise TooLarge(entry.name)
        raw = handle.read(max_bytes + 1)
    if len(raw) > max_bytes:
        raise TooLarge(entry.name)
    for encoding in ("utf-8-sig", "gb18030"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "replace")


def library_files(directory) -> list[Entry]:
    """朗读库：朗读目录里直接放着的 mp3，新的在前。只清点，不动它们。"""
    found = _regular_files(Path(directory), (AUDIO_SUFFIX,))
    found.sort(key=lambda entry: (-entry.mtime, entry.name))
    return found[:LIST_MAX]


def usage(directory) -> dict:
    """一个目录里直接放着的 mp3 一共几个、多大：``{"files", "bytes"}``。朗读库和朗读缓存都用它量。"""
    found = _regular_files(Path(directory), (AUDIO_SUFFIX,))
    return {"files": len(found), "bytes": sum(entry.size for entry in found)}


def prune(cache_dir, max_bytes: int, *, keep=None) -> int:
    """朗读缓存超过 ``max_bytes`` 就从最旧的删起，删到装得下；顺手清掉没写完的半截文件。返回删了几个 mp3。

    **只认名字是 ``CACHE_DIR`` 的目录**——朗读库是用户特意生成的，永远不自动删，传别的目录进来直接抛 ``ValueError``。
    ``keep``：刚做出来的那个文件，再挤也不删它。"""
    cache_dir = Path(cache_dir)
    if cache_dir.name != CACHE_DIR:
        raise ValueError(f"prune only manages the app cache ({CACHE_DIR}), not {cache_dir.name!r}")
    for half in _regular_files(cache_dir, (AUDIO_SUFFIX + PART_SUFFIX,)):
        _remove(half.path)
    found = sorted(_regular_files(cache_dir, (AUDIO_SUFFIX,)), key=lambda entry: (entry.mtime, entry.name))
    total, removed = sum(entry.size for entry in found), 0
    keep = Path(keep) if keep is not None else None
    for entry in found:
        if total <= max_bytes:
            break
        if keep is not None and entry.path == keep:
            continue
        if _remove(entry.path):
            total -= entry.size
            removed += 1
    return removed


def _remove(path: Path) -> bool:
    try:
        path.unlink()
        return True
    except OSError:
        return False


def read_audio(path, *, max_bytes: int = AUDIO_MAX_BYTES) -> bytes:
    """整个读进来给页面（页面把它当一段 blob 播）。超过 ``max_bytes`` 抛 ``TooLarge``，不读。
    清点时它是个普通文件；读的时候要是变成了链接（被人换掉了）就不跟过去，按文件不在算。"""
    if Path(path).is_symlink():
        raise FileNotFoundError(Path(path).name)
    with open(path, "rb") as handle:
        info = os.fstat(handle.fileno())
        if not stat.S_ISREG(info.st_mode):
            raise FileNotFoundError(Path(path).name)
        if info.st_size > max_bytes:
            raise TooLarge(Path(path).name)
        return handle.read()


# ───────────────────────── 名字和标识 ─────────────────────────

def safe_name(stem: str) -> str:
    """输出文件的名字（不带后缀）：去掉 Windows 文件名里不许有的字符和结尾的点、空格，保留名前面加下划线，最长 120 个字符。"""
    name = _SPACES.sub(" ", re.sub(r'[<>:"/\\|?*\x00-\x1f\x7f]+', " ", str(stem or ""))).strip(" .")[:_NAME_MAX].rstrip(" .")
    if not name:
        return "reading"
    return "_" + name if name.split(".")[0].lower() in _RESERVED else name


def free_path(directory, stem: str) -> Path:
    """``<目录>/<名字>.mp3``；已经有了就 ``名字 (2).mp3``、``名字 (3).mp3``……朗读库里的文件从不覆盖。"""
    directory = Path(directory)
    candidate, number = directory / f"{stem}{AUDIO_SUFFIX}", 1
    while candidate.exists():
        number += 1
        candidate = directory / f"{stem} ({number}){AUDIO_SUFFIX}"
    return candidate


def item_id(kind: str, name: str) -> str:
    """给页面用的不透明标识：一个字母的种类 + 名字的指纹。页面只拿它回来问，肥鱼在自己的表里查，查不到就是没有。"""
    return f"{kind}-{hashlib.sha256(str(name).encode('utf-8')).hexdigest()[:24]}"


def cache_key(text: str, *, voice: str, model: str, bitrate: int) -> str:
    """复习笔记音频的缓存名：要念的字 + 音色 + 模型 + 码率的指纹。笔记没改、设置没换，就还是同一个文件，不再合成。"""
    material = "\x1f".join(("reading-v1", str(voice), str(model), str(int(bitrate)), str(text)))
    return hashlib.sha256(material.encode("utf-8")).hexdigest()[:32]
