# -*- coding: utf-8 -*-
"""MiniMax 语音合成（T2A v2）的 HTTP 客户端：一句话进，一段 mp3 出。

不依赖 Qt，也不知道语音通道的存在：语音通道（``voice_chime_service._TTSWorker``）是它的第一个调用方，
长材料朗读（``pet/reading.py`` 切段、``reading_service`` 逐段调这里的 ``synthesize``，单次不到一万字符）是第二个。
服务的异步接口（``/v1/t2a_async_v2``）没接：切段之后同步接口就够用。接口形状读自官方文档（2026-12）：

- ``POST https://<主机>/v1/t2a_v2``，``Authorization: Bearer <密钥>``，不再要 GroupId；
- 成败看响应体里的 ``base_resp.status_code``（0 = 成功），HTTP 状态码几乎总是 200；
- 音频在 ``data.audio``，十六进制字符串。

密钥只存在系统钥匙串里（账号 ``connector/minimax``），不进 config.json、不进日志、不进报错文字。
在终端里设置或更换：``python -m pet.minimax_tts set-key``（输入时不回显）；``python -m pet.minimax_tts check`` 看通不通。
"""

from __future__ import annotations

import json
import ssl
import sys
import urllib.error
import urllib.request

#: 钥匙串里的账号名（服务名是 SecretStore 的 big-fat-fish）；落在 data_stores 的 ``connector/*`` 那一项里
SECRET_REF = "connector/minimax"
#: 两个平台各发各的密钥，互不通用；密钥的样子（sk-api-…）分不出是哪边的
HOSTS = {"global": "api.minimax.io", "china": "api.minimax.cn"}
REGIONS = tuple(HOSTS)
DEFAULT_REGION = "global"
MODELS = ("speech-2.8-turbo", "speech-2.8-hd", "speech-2.6-turbo")
DEFAULT_MODEL = MODELS[0]
#: 下拉里给的几个普通话系统音色（两个平台都有）；自己克隆的音色在页面上手填 voice_id
VOICES = (
    "Chinese (Mandarin)_Warm_Bestie",
    "Chinese (Mandarin)_News_Anchor",
    "Chinese (Mandarin)_Sweet_Lady",
    "Chinese (Mandarin)_Warm_Girl",
    "Chinese (Mandarin)_Gentleman",
    "Chinese (Mandarin)_Radio_Host",
    "Chinese (Mandarin)_Male_Announcer",
    "Chinese (Mandarin)_Reliable_Executive",
)
DEFAULT_VOICE = VOICES[0]
#: 同步接口一次收不到一万字符
TEXT_LIMIT = 9_999
TIMEOUT_S = 30.0
#: 默认码率（报时、台词这类短句）。长材料朗读传 64000：单声道人声够用，文件小一半（一分钟约 0.48 MB）
DEFAULT_BITRATE = 128_000

#: 不是服务给的错误码（服务的码都是正数）
NO_KEY = -1
NETWORK = -2
BAD_INPUT = -3


class MiniMaxError(Exception):
    """合成没成。``code`` 是服务的 ``base_resp.status_code``（1008 余额不足、2049 / 1004 密钥无效、1002 限流……），
    或者上面三个负数之一；HTTP 层就被拒（4xx，响应体里没有服务自己的码）时是那个状态码。文字里永远不带密钥。"""

    def __init__(self, code: int, message: str) -> None:
        self.code = int(code)
        self.message = str(message or "")[:120]
        super().__init__(f"MiniMax {self.code}: {self.message}")


def api_key() -> str:
    """钥匙串里的密钥；没有（或钥匙串不可用）返回空串。"""
    from .chat import models

    return str(models.SecretStore().get(SECRET_REF) or "")


def speed_from_rate(rate) -> float:
    """语音设置里的语速（百分比，-100~100）→ 服务的 ``speed``（0.5~2）。"""
    try:
        percent = float(rate)
    except (TypeError, ValueError):
        return 1.0
    return round(max(0.5, min(2.0, 1.0 + percent / 100.0)), 2)


def _url(region: str, path: str) -> str:
    return f"https://{HOSTS.get(str(region), HOSTS[DEFAULT_REGION])}{path}"


def _ssl_context():
    try:
        import certifi

        return ssl.create_default_context(cafile=certifi.where())
    except Exception:  # noqa: BLE001 - 没有 certifi 就用系统的 CA
        return ssl.create_default_context()


def _post_json(url: str, payload: dict, key: str, timeout: float) -> dict:
    """发一次请求，返回响应体（字典）。跟随系统代理（与 edge-tts 一样：海外服务，不绕过）。测试在这一缝上换。"""
    request = urllib.request.Request(
        url, data=json.dumps(payload, ensure_ascii=False).encode("utf-8"), method="POST",
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
    status = 0
    try:
        with urllib.request.urlopen(request, timeout=timeout, context=_ssl_context()) as response:
            raw = response.read()
    except urllib.error.HTTPError as exc:
        status = int(exc.code)
        try:
            raw = exc.read()
        except Exception:  # noqa: BLE001
            raw = b""
    except (urllib.error.URLError, OSError, ValueError) as exc:
        # 只报异常的种类和原因：这两样里没有请求头
        reason = getattr(exc, "reason", "") or ""
        raise MiniMaxError(NETWORK, f"{type(exc).__name__} {reason}".strip()) from None
    try:
        data = json.loads(raw.decode("utf-8", "replace"))
    except ValueError:
        if not status:
            raise MiniMaxError(NETWORK, "响应不是 JSON") from None
        data = None
    data = data if isinstance(data, dict) else {}
    if status and not isinstance(data.get("base_resp"), dict):      # 5xx 是对面一时不通，当网络问题
        raise MiniMaxError(NETWORK if status >= 500 else status, f"HTTP {status}")
    return data


def _checked(data: dict) -> dict:
    base = data.get("base_resp") if isinstance(data.get("base_resp"), dict) else {}
    code = base.get("status_code", 0)
    if code:
        raise MiniMaxError(code, base.get("status_msg") or "")
    return data


class Audio(bytes):
    """合成出来的 mp3 字节，带上服务自己报的计费字符数（``extra_info.usage_characters``；没报是 0）。"""

    billed: int = 0


def synthesize(text: str, *, api_key: str, model: str = DEFAULT_MODEL, voice_id: str = DEFAULT_VOICE,
               speed: float = 1.0, region: str = DEFAULT_REGION, timeout: float = TIMEOUT_S,
               bitrate: int = DEFAULT_BITRATE) -> bytes:
    """把 ``text`` 合成一段 mp3 并返回字节。没成就抛 ``MiniMaxError``。会联网，只该在后台线程里调。
    ``bitrate``：mp3 的码率（bps），服务认 32000 / 64000 / 128000 / 256000。"""
    text = str(text or "").strip()
    if not api_key:
        raise MiniMaxError(NO_KEY, "钥匙串里没有密钥（python -m pet.minimax_tts set-key）")
    if not text:
        raise MiniMaxError(BAD_INPUT, "没有要念的字")
    if len(text) > TEXT_LIMIT:
        raise MiniMaxError(BAD_INPUT, f"一次最多 {TEXT_LIMIT} 个字符")
    payload = {
        "model": model, "text": text, "stream": False, "language_boost": "auto", "output_format": "hex",
        "voice_setting": {"voice_id": voice_id, "speed": speed, "vol": 1, "pitch": 0},
        "audio_setting": {"sample_rate": 32000, "bitrate": int(bitrate), "format": "mp3", "channel": 1},
    }
    data = _checked(_post_json(_url(region, "/v1/t2a_v2"), payload, api_key, timeout))
    body = data.get("data") if isinstance(data.get("data"), dict) else {}
    try:
        audio = bytes.fromhex(str(body.get("audio") or ""))
    except ValueError:
        audio = b""
    if not audio:
        raise MiniMaxError(0, "服务没有返回音频")
    out = Audio(audio)
    extra = data.get("extra_info") if isinstance(data.get("extra_info"), dict) else {}
    usage = extra.get("usage_characters")
    out.billed = usage if isinstance(usage, int) and usage > 0 else 0
    return out


def list_voices(*, api_key: str, region: str = DEFAULT_REGION, timeout: float = TIMEOUT_S) -> list[dict]:
    """这个账号能用的系统音色 ``[{"voice_id", "voice_name", "description"}, ...]``（不计费，也用来验密钥）。"""
    if not api_key:
        raise MiniMaxError(NO_KEY, "钥匙串里没有密钥")
    data = _checked(_post_json(_url(region, "/v1/get_voice"), {"voice_type": "system"}, api_key, timeout))
    voices = data.get("system_voice")
    return [voice for voice in voices if isinstance(voice, dict)] if isinstance(voices, list) else []


def main(argv: list[str] | None = None) -> int:
    """``set-key``：把密钥存进钥匙串（不回显、不落盘）；``check``：密钥在不在、哪个平台认它。"""
    from .chat import models

    args = list(sys.argv[1:] if argv is None else argv)
    command = args[0] if args else "check"
    store = models.SecretStore()
    if command == "set-key":
        import getpass

        value = getpass.getpass("MiniMax API key: ").strip()
        if not value:
            print("没有输入，什么都没改。")
            return 1
        if not store.set(SECRET_REF, value):
            print("系统钥匙串不可用，没有存下。")
            return 1
        print("已存进系统钥匙串。")
        return 0
    if command == "check":
        key = api_key()
        if not key:
            print("钥匙串里没有密钥：python -m pet.minimax_tts set-key")
            return 1
        print(f"密钥在钥匙串里（末 4 位 …{key[-4:]}）。")
        for region in REGIONS:
            try:
                print(f"  {HOSTS[region]}: 认这把密钥，{len(list_voices(api_key=key, region=region))} 个系统音色")
            except MiniMaxError as exc:
                print(f"  {HOSTS[region]}: {exc}")
        return 0
    print("用法：python -m pet.minimax_tts [set-key | check]")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
