# -*- coding: utf-8 -*-
"""Claude Code hooks 接入的纯逻辑层（零 Qt）。

``pet/agent_link.py`` 的 ``ClaudeCodeMonitor`` 只做 Qt 侧接线，下面四件事都在这里：

1. **hook 脚本**（``hook_script_text``）：POSIX sh，由 hook 命令 ``source`` 执行，
   只用 shell 内建命令。旧脚本每个事件都要起一次 PowerShell（实测中位数 284ms，
   Claude Code 同步等它跑完）；本脚本在 Git Bash 下比空壳多约 10ms、WSL 下约 4ms
   （2026-10-10 实测，n=10/100）。只读 stdin 前 4096 字节——``session_id`` /
   ``tool_name`` / ``notification_type`` 都排在载荷最前面，而 ``PostToolUse`` 的
   ``tool_response`` 可以有几百 KB（shell 的 ``read`` 逐字节读，300KB 实测 600ms）。
2. **settings.json 合并**（``merge_hooks`` / ``strip_hooks``）：只拿走命令里带我们
   脚本文件名的那几条；用户自己的命令原样保留，哪怕它和我们的在同一个 matcher 组里。
3. **WSL 通道**（``WslSettingsStore`` / ``to_wsl_path``）：肥鱼跑在 Windows，
   Claude Code 跑在 WSL 发行版里——读写发行版内的 ``~/.claude/settings.json``
   一律经 ``wsl.exe``，事件文件仍落在 Windows 侧（WSL 里看是 ``/mnt/c/…``）。
4. **会话收敛**（``ClaudeSessionTracker``）：同一个 Claude Code 可以同时开多个
   会话，全部写同一个事件文件。按 ``sessionId`` 分别记账，再收敛成一个 Agent 级
   状态——否则一个会话收工会被当成「全都干完了」。

5. **加载记录**（``LOAD_EVENT`` / ``loads_file`` / ``trim_loads``）：Claude Code 每加载一个指令文件报一次
   ``InstructionsLoaded``。这个事件和联动通不通无关，落在**另一个文件**里（``<agent>.loads.jsonl``），
   会话记账看不到它；配置全景的指令清单读它，显示「最近的会话实际加载了哪些文件」。

隐私口径（docs/agent-link-protocol.md §6）：脚本落时间戳 / 事件名 / 会话 ID /
工具名 / 通知类型，回合边界再落对话标题 / 项目文件夹名 / 工作目录 / 记录文件路径 / 模型名；
加载记录落指令文件的路径 / 类型 / 加载原因 / 谁引用的 / 工作目录。
提问、回答、代码、命令、指令文件的内容一律不写。
"""

from __future__ import annotations

import hashlib
import os
from collections.abc import Mapping
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable

from .i18n import t

#: 注入的 hook 事件。Stop / StopFailure 是回合边界；Notification 用来感知
#: 「在等用户批准」；SessionEnd 让关掉的会话不再占着「忙」。
HOOK_EVENTS = (
    "PreToolUse", "PostToolUse", "PostToolUseFailure", "Stop", "StopFailure",
    "SessionStart", "SessionEnd", "UserPromptSubmit", "Notification",
)
#: 加载记录的事件。**不在 ``HOOK_EVENTS`` 里**：以前装的 hooks 没有它，联动照样算通，不报「缺 hooks」；
#: 重新安装（菜单开联动、配置全景的「修复」、指令清单里的「装上加载记录」）时和别的一起写进去。
#: 没有 Git Bash 的 Windows（PowerShell 回退）不装：那份脚本不认这个事件。
LOAD_EVENT = "InstructionsLoaded"
EXTRA_HOOK_EVENTS = (LOAD_EVENT,)
LOADS_TRIM_BYTES = 1024 * 1024      # 加载记录超过这么大，启动时裁一次
LOADS_KEEP_BYTES = 512 * 1024       # 裁的时候留最新的这么多
HOOK_FLAG = "x-dsh-pet"            # 本肥鱼注入条目的结构化标记
HOOK_SCRIPT_NAME = "claude_event_hook.sh"
#: 肥鱼自己无界面跑 Claude Code 时（工作简报）带上这个环境变量：hook 认出来就什么都
#: 不落，这次运行不会冒出一只会话小鱼。
HEADLESS_ENV = "BIG_FAT_FISH_HEADLESS"
#: 命令里带这些脚本文件名才算我们的（前两个是早期版本 / 没有 Git Bash 时用的）。
_SCRIPT_MARKERS = ("claude_event_hook.ps1", "claude_event_hook.py", HOOK_SCRIPT_NAME)

_HOOK_SCRIPT = r"""# dsh-pet: Claude Code 事件 hook。由肥鱼生成、每次启动刷新，请勿手改。
# 由 hook 命令 source 执行；事件名 / Agent 名 / 输出文件经环境变量传入。
# 只落元数据：时间戳、事件名、会话 ID、工具名、通知类型、停下时还有没有后台 agent 在跑；回合边界另有对话标题、项目文件夹名、工作目录、
# 记录文件路径和模型名；加载了哪些指令文件另记一份（只有路径）。提问、回答、代码、命令一概不写。
if [ -n "${BASH_VERSION:-}" ]; then
    IFS= read -r -n 4096 _dp_in || :
else
    _dp_in=$(head -c 4096)
fi
[ -z "${BIG_FAT_FISH_HEADLESS:-}" ] || return 0   # 肥鱼自己起的无界面运行：不报
_dp_pick() {
    case $_dp_in in
        *"\"$1\":\""*) _dp_v=${_dp_in#*"\"$1\":\""}; _dp_v=${_dp_v%%\"*} ;;
        *) _dp_v= ;;
    esac
    case $_dp_v in *[!A-Za-z0-9_.:-]*) _dp_v= ;; esac
}
_dp_raw() {
    case $_dp_in in
        *"\"$1\":\""*) _dp_v=${_dp_in#*"\"$1\":\""}; _dp_v=${_dp_v%%\"*} ;;
        *) _dp_v= ;;
    esac
}
_dp_pick session_id
_dp_sid=$_dp_v
_dp_ts=${EPOCHREALTIME:-}
[ -n "$_dp_ts" ] || _dp_ts=$(date +%s)
case $_dp_ts in *,*) _dp_ts="${_dp_ts%,*}.${_dp_ts#*,}" ;; esac
# 加载了一个指令文件：记到另一个文件里（这个事件的 DSH_PET_OUT 指向 <agent>.loads.jsonl），到此为止。
# 路径是 stdin 里原样截出的 JSON 字符串片段，直接嵌回去；文件内容不在载荷里，也不去读。
if [ "${DSH_PET_EVENT:-}" = InstructionsLoaded ]; then
    _dp_raw file_path; _dp_file=$_dp_v
    _dp_pick memory_type; _dp_kind=$_dp_v
    _dp_pick load_reason; _dp_why=$_dp_v
    _dp_raw parent_file_path; _dp_parent=$_dp_v
    _dp_raw cwd
    { printf '{"ts":%s,"agent":"%s","sessionId":"%s","file":"%s","type":"%s","reason":"%s","parent":"%s","cwd":"%s"}\n' \
        "$_dp_ts" "${DSH_PET_AGENT:-claude}" "$_dp_sid" "$_dp_file" "$_dp_kind" "$_dp_why" "$_dp_parent" "$_dp_v" >> "$DSH_PET_OUT"; } 2>/dev/null || :
    return 0
fi
_dp_rec="\"sessionId\":\"$_dp_sid\""
case ${DSH_PET_EVENT:-} in
    PreToolUse|PostToolUse|PostToolUseFailure)
        _dp_pick tool_name
        [ -z "$_dp_v" ] || _dp_rec="$_dp_rec,\"tool\":\"$_dp_v\"" ;;
    Notification)
        _dp_pick notification_type
        [ -z "$_dp_v" ] || _dp_rec="$_dp_rec,\"ntype\":\"$_dp_v\"" ;;
    Stop)
        # 还在跑的后台任务排在整段回答后面，得读到末尾。只认 agent 和 workflow：它们干完会把会话叫起来；
        # 后台命令可能是一直开着的开发服务器。回答里照抄的同样字样带着转义的引号，对不上。
        _dp_end=$_dp_in$(tail -c 65536)
        case $_dp_end in
            *'"background_tasks":['*'"type":"subagent"'*|*'"background_tasks":['*'"type":"workflow"'*)
                _dp_rec="$_dp_rec,\"bg\":1" ;;
        esac ;;
esac
{ printf '{"ts":%s,"agent":"%s","event":"%s",%s}\n' \
    "$_dp_ts" "${DSH_PET_AGENT:-claude}" "${DSH_PET_EVENT:-unknown}" "$_dp_rec" >> "$DSH_PET_OUT"; } 2>/dev/null || :
# 回合边界（每回合两次）再补一行会话标签：项目文件夹名 + 会话的名字（用户改过名就是
# 改的那个，否则是 transcript 里最后一个 ai-title）。单独成行——值是原样截出来的 JSON 字符串片段，万一拼坏只丢这一行，
# 不连累上面的事件行。截到第一个反斜杠为止，所以片段里不会剩转义序列。
case ${DSH_PET_EVENT:-} in
    UserPromptSubmit|Stop)
        _dp_raw cwd
        _dp_cwd=$_dp_v
        _dp_proj=${_dp_v##*/}; _dp_proj=${_dp_proj##*\\}
        _dp_raw transcript_path
        _dp_path=$_dp_v; _dp_tpath=$_dp_v; _dp_title=; _dp_model=
        if [ -n "$_dp_path" ]; then
            # Windows 路径在 JSON 里是 C:\\Users\\…：还原成单反斜杠（bash 专有语法放进 eval，dash 不解析）
            [ -z "${BASH_VERSION:-}" ] || eval '_dp_path=${_dp_path//\\\\/\\}'
            _dp_tail=$(tail -c 131072 "$_dp_path" 2>/dev/null)
            # 用户给会话改过名（custom-title）就用它；改名之后自动标题（ai-title）照样
            # 继续追加，所以不能简单地取「最后一个标题」。
            case $_dp_tail in
                *'"customTitle":"'*)
                    _dp_title=${_dp_tail##*\"customTitle\":\"}
                    _dp_title=${_dp_title%%\"*}; _dp_title=${_dp_title%%\\*} ;;
                *'"aiTitle":"'*)
                    _dp_title=${_dp_tail##*\"aiTitle\":\"}
                    _dp_title=${_dp_title%%\"*}; _dp_title=${_dp_title%%\\*} ;;
            esac
            # 最近一轮用的模型（assistant 记录里的 "model":"claude-…"）：给小鱼戴桂冠用。
            # 只认 claude- 开头、字母数字点横线组成的；别的（含怪字符）当没有。
            case $_dp_tail in
                *'"model":"claude-'*)
                    _dp_model=${_dp_tail##*\"model\":\"}
                    _dp_model=${_dp_model%%\"*}
                    case $_dp_model in *[!A-Za-z0-9.-]*) _dp_model= ;; esac ;;
            esac
        fi
        # cwd / transcript 是 stdin 里原样截出的 JSON 字符串片段（Windows 路径的反斜杠
        # 已经是转义好的 \\），直接嵌回去；它们只是两条路径，不含对话内容。
        { printf '{"agent":"%s","event":"SessionMeta","sessionId":"%s","project":"%s","title":"%s","cwd":"%s","transcript":"%s","model":"%s"}\n' \
            "${DSH_PET_AGENT:-claude}" "$_dp_sid" "$_dp_proj" "$_dp_title" "$_dp_cwd" "$_dp_tpath" "$_dp_model" >> "$DSH_PET_OUT"; } 2>/dev/null || : ;;
esac
"""

# Windows 上没有 Git Bash 时的回退（Claude Code 这时用 PowerShell 跑 hook）。
# 慢（每事件起一次 PowerShell），但字段与 sh 脚本对齐。
_PS_HOOK_SCRIPT = (
    "param([string]$EventName = 'unknown', [string]$Agent = 'claude')\n"
    "$tool = ''; $sid = ''; $ntype = ''; $bg = $false\n"
    "if ([Console]::IsInputRedirected) {\n"
    "  try {\n"
    "    $raw = [Console]::In.ReadToEnd()\n"
    "    if ($raw) {\n"
    "      $j = $raw | ConvertFrom-Json -ErrorAction Stop\n"
    "      if ($j.tool_name) { $tool = [string]$j.tool_name }\n"
    "      if ($j.session_id) { $sid = [string]$j.session_id }\n"
    "      if ($j.notification_type) { $ntype = [string]$j.notification_type }\n"
    "      if ($EventName -eq 'Stop') { $bg = @($j.background_tasks | Where-Object { $_.type -in 'subagent','workflow' }).Count -gt 0 }\n"
    "    }\n"
    "  } catch {}\n"
    "}\n"
    "$file = Join-Path $PSScriptRoot ($Agent + '.jsonl')\n"
    "$rec = [ordered]@{ ts = [DateTimeOffset]::Now.ToUnixTimeMilliseconds() / 1000.0; agent = $Agent; event = $EventName; sessionId = $sid }\n"
    "if ($tool) { $rec['tool'] = $tool }\n"
    "if ($ntype) { $rec['ntype'] = $ntype }\n"
    "if ($bg) { $rec['bg'] = 1 }\n"
    "# ConvertTo-Json 负责全部转义，不手工拼 JSON\n"
    "Add-Content -Path $file -Value ($rec | ConvertTo-Json -Compress) -Encoding UTF8\n"
)


def ps_hook_script_text() -> str:
    return _PS_HOOK_SCRIPT


def write_hook_script(path: Path) -> None:
    """落地 sh 脚本。必须按字节写：``write_text`` 在 Windows 上会把 LF 换成 CRLF，
    而 dash 把行尾的 ``\\r`` 当成命令的一部分。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(_HOOK_SCRIPT.encode("utf-8"))


def loads_file(events_file: Path) -> Path:
    """这个通道的加载记录：和事件文件同一个目录，``<agent>.loads.jsonl``。"""
    return events_file.with_name(events_file.stem + ".loads.jsonl")


def trim_loads(path: Path, *, limit: int = LOADS_TRIM_BYTES, keep: int = LOADS_KEEP_BYTES) -> bool:
    """加载记录超过 ``limit`` 就只留最新的 ``keep`` 字节（从一行的开头起）。返回裁没裁。

    hook 每次都是打开、追加、关上，所以换掉文件不会卡住它；正好撞上的那一条可能丢，这份记录丢一条无关痛痒。"""
    try:
        if path.stat().st_size <= limit:
            return False
        with open(path, "rb") as handle:
            handle.seek(-keep, os.SEEK_END)
            tail = handle.read()
        tail = tail[tail.find(b"\n") + 1:]
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_bytes(tail)
        os.replace(tmp, path)
        return True
    except OSError:
        return False


def _sq(value: str) -> str:
    """sh 单引号字面量（路径里出现 ``$`` / 空格 / 反引号都安全）。"""
    return "'" + str(value).replace("'", "'\\''") + "'"


def sh_hook_command(script: str, out: str, agent: str, event: str) -> str:
    """hook 命令：脚本存在才 source，且永远以 0 退出。

    脚本缺失时（肥鱼卸载了但 hooks 还在）直接 ``.`` 一个不存在的文件会让非交互
    shell 报错退出，Claude Code 每个事件都要记一条 hook 失败——所以先 ``[ -r ]``。
    """
    return (
        f"f={_sq(script)}; [ -r \"$f\" ] && DSH_PET_EVENT={event} DSH_PET_AGENT={agent} "
        f"DSH_PET_OUT={_sq(out)} . \"$f\"; :"
    )


def ps_hook_command(script: str, agent: str, event: str) -> str:
    return f'powershell -NoProfile -ExecutionPolicy Bypass -File "{script}" {event} {agent}'


def hook_entry(command: str, shell: str | None = None) -> dict:
    """一条 matcher 组（Claude Code 要求的「数组对象」格式）。"""
    hook: dict[str, Any] = {"type": "command", "command": command}
    if shell:
        hook["shell"] = shell      # 仅 Windows 有意义：显式钉住执行 hook 的 shell
    return {"matcher": "", "hooks": [hook], HOOK_FLAG: True}


def find_git_bash() -> str | None:
    """Windows 上 Claude Code 默认拿来跑 hook 的 Git Bash；找不到返回 None。"""
    if sys.platform != "win32":
        return None
    candidates: list[Path] = []
    configured = os.environ.get("CLAUDE_CODE_GIT_BASH_PATH")
    if configured:
        candidates.append(Path(configured))
    git = shutil.which("git")
    if git:
        # git.exe 可能在 <Git>/cmd、<Git>/bin 或 <Git>/mingw64/bin 下
        for root in list(Path(git).resolve().parents)[:3]:
            candidates.append(root / "bin" / "bash.exe")
    for var in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
        base = os.environ.get(var)
        if base:
            sub = Path(base) / "Programs" if var == "LOCALAPPDATA" else Path(base)
            candidates.append(sub / "Git" / "bin" / "bash.exe")
    for path in candidates:
        try:
            if path.is_file():
                return str(path)
        except OSError:
            continue
    return None


# ---------------------------------------------------------------- settings.json 合并

def _is_our_command(hook: Any) -> bool:
    command = str(hook.get("command", "")) if isinstance(hook, dict) else ""
    return any(marker in command for marker in _SCRIPT_MARKERS)


def is_our_entry(entry: Any) -> bool:
    """这个 matcher 组里有没有本肥鱼的命令。

    认命令、不认 ``HOOK_FLAG``：标记贴在整个组上，用户往组里加、换成自己的命令时标记还在。"""
    return isinstance(entry, dict) and any(_is_our_command(hook) for hook in entry.get("hooks") or [])


def _without_our_commands(group: Any) -> Any:
    """拿走组里我们的命令和标记；一条命令都不剩返回 None。不是我们碰过的组原样返回。"""
    if not isinstance(group, dict) or not (is_our_entry(group) or group.get(HOOK_FLAG) is True):
        return group
    rest = [hook for hook in group.get("hooks") or [] if not _is_our_command(hook)]
    if not rest:
        return None
    return {**{key: value for key, value in group.items() if key != HOOK_FLAG}, "hooks": rest}


def strip_hooks(data: dict) -> dict:
    """移除本肥鱼的全部命令（就地改并返回）；清空的组和事件键一并删掉。"""
    hooks = data.get("hooks")
    if not isinstance(hooks, dict):
        return data
    for name in list(hooks.keys()):
        entries = hooks.get(name)
        if not isinstance(entries, list):
            continue
        kept = [group for group in map(_without_our_commands, entries) if group is not None]
        if kept:
            hooks[name] = kept
        else:
            del hooks[name]
    return data


def merge_hooks(data: dict, entries: dict[str, dict]) -> dict:
    """把 ``{事件名: matcher 组}`` 并入 settings（就地改并返回），幂等。

    先清掉我们以前注入的**所有**事件上的条目（含旧版本注入、现已不再使用的事件），
    再逐事件追加——升级后不会留下指向旧脚本的孤儿条目。
    """
    strip_hooks(data)
    hooks = data.get("hooks")
    if not isinstance(hooks, dict):
        hooks = {}
        data["hooks"] = hooks
    for name, entry in entries.items():
        existing = hooks.get(name)
        if not isinstance(existing, list):
            existing = []
        existing.append(entry)
        hooks[name] = existing
    return data


def missing_hook_events(data: Any, events: tuple[str, ...] = HOOK_EVENTS) -> list[str]:
    """``events`` 里哪些事件在 settings 上没有本肥鱼的条目（按 ``events`` 的顺序）。

    联动开着、hooks 却不在（被别的工具改写、被卸掉、或者从没同意过注入）时，桌宠靠它说出来。
    形状不对的 settings（不是对象、``hooks`` 不是对象、事件值不是列表）按「一条都没装」算。
    """
    hooks = data.get("hooks") if isinstance(data, dict) else None
    if not isinstance(hooks, dict):
        hooks = {}
    missing = []
    for name in events:
        groups = hooks.get(name)
        if not isinstance(groups, list) or not any(is_our_entry(group) for group in groups):
            missing.append(name)
    return missing


# ---------------------------------------------------------------- WSL 通道

_NO_WINDOW = int(getattr(subprocess, "CREATE_NO_WINDOW", 0))
_WSL_TIMEOUT_S = 30.0   # 发行版冷启动要几秒；调用方一律在后台线程
_MISSING = "__DSH_PET_NO_SETTINGS__"
_NO_CLAUDE = "__DSH_PET_NO_CLAUDE__"

WslRunner = Callable[..., "tuple[int, str]"]


def wsl_exe() -> str | None:
    if sys.platform != "win32":
        return None
    return shutil.which("wsl.exe")


def run_wsl(args: list[str], *, input_text: str | None = None,
            timeout: float = _WSL_TIMEOUT_S) -> tuple[int, str]:
    """在默认发行版里跑一条命令，返回 (返回码, stdout)。任何失败都折成非零返回码。

    ``CREATE_NO_WINDOW``：肥鱼由 pythonw / GUI exe 启动时没有控制台，不带它每次调用
    都会闪一个终端窗口。``WSL_UTF8=1``：否则 wsl.exe 自己的输出是 UTF-16。
    """
    exe = wsl_exe()
    if not exe:
        return 127, ""
    try:
        proc = subprocess.run(
            [exe, *args],
            input=None if input_text is None else input_text.encode("utf-8"),
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            env=dict(os.environ, WSL_UTF8="1"),
            creationflags=_NO_WINDOW, timeout=timeout,
        )
    except (OSError, subprocess.SubprocessError):
        return 1, ""
    return proc.returncode, proc.stdout.decode("utf-8", "replace")


def to_wsl_path(win_path: Path | str, *, runner: WslRunner = run_wsl) -> str | None:
    """Windows 路径 → 默认发行版里的路径（``wslpath -a``，尊重自定义 automount 根）。"""
    code, out = runner(["-e", "wslpath", "-a", str(win_path)])
    path = out.strip()
    return path if code == 0 and path.startswith("/") else None


class WslSettingsStore:
    """默认发行版里 ``~/.claude/settings.json`` 的读写（全部经 wsl.exe）。

    不走 ``\\\\wsl.localhost`` 共享：经共享 ``os.replace`` 出来的文件权限会被重置成
    644（实测 600 → 644），而 settings.json 的 ``env`` 里可能放着密钥。这里在发行版
    内写临时文件、照抄原文件权限再 ``mv``——原子替换，权限不变。文件是软链接时替换它指向的那份。

    读和写是两次 ``wsl.exe``，隔着几秒：``write`` 带上读到的内容的校验和，文件这中间变过就不写；
    送过去的字节数对不上（被截断）也不写。
    """

    _READ = ('f="$HOME/.claude/settings.json"; '
             f'[ -f "$f" ] || {{ printf %s {_MISSING}; exit 0; }}; cat "$f"')
    _PEEK = ('d="$HOME/.claude"; '
             f'[ -d "$d" ] || {{ printf %s {_NO_CLAUDE}; exit 0; }}; ' + _READ)
    #: ``$1`` = 该收到的字节数，``$2`` = 读到时的 sha256（空 = 那时还没有这个文件）
    _WRITE = ('d="$HOME/.claude"; f="$d/settings.json"; [ ! -L "$f" ] || f=$(readlink -f "$f"); '
              't="$f.dsh-pet.tmp"; trap \'rm -f "$t"\' EXIT; '
              'mkdir -p "$d" && umask 077 && cat > "$t" && [ "$(wc -c < "$t")" -eq "$1" ] && '
              '{ [ ! -e "$f" ] || chmod "$(stat -c %a "$f")" "$t"; } && '
              '{ now=; [ ! -e "$f" ] || now=$(sha256sum < "$f" | cut -c1-64); [ "$now" = "$2" ]; } && mv -f "$t" "$f"')

    def __init__(self, runner: WslRunner = run_wsl) -> None:
        self._run = runner
        self._seen = ""                 # 上一次 ``read`` 到的内容的 sha256

    def read(self) -> str | None:
        """文件内容；文件不存在返回 ``""``；**读失败返回 None**（调用方必须中止，
        绝不能拿空配置覆盖用户的 settings.json）。有解不出来的字节也算读失败：写回去就变样了。"""
        code, out = self._run(["-e", "sh", "-c", self._READ])
        if code != 0 or "\ufffd" in out:
            return None
        if out.strip() == _MISSING:
            self._seen = ""
            return ""
        self._seen = hashlib.sha256(out.encode("utf-8")).hexdigest()
        return out

    def peek(self) -> str | None:
        """同 ``read``，但发行版里连 ``~/.claude`` 都没有（没用过 Claude Code）时也返回 None。

        只读、一次 wsl.exe。给「联动开着但 hooks 不在」的检查用：没用过 Claude Code 的发行版
        不该被当成「缺 hooks」去提醒。"""
        code, out = self._run(["-e", "sh", "-c", self._PEEK])
        if code != 0 or out.strip() == _NO_CLAUDE:
            return None
        return "" if out.strip() == _MISSING else out

    def write(self, text: str) -> bool:
        """换成 ``text``。上一次 ``read`` 之后文件变过、或没写全 → False，原文件不动。"""
        size = str(len(text.encode("utf-8")))
        code, _out = self._run(["-e", "sh", "-c", self._WRITE, "sh", size, self._seen], input_text=text)
        return code == 0


# ---------------------------------------------------------------- 会话呈现文案

#: 逐会话阶段 → 标签上的状态文案（会话小鱼与灵动岛卡片共用）。
#: ``review``（回合结束、用户还没去看）不是收敛器报的：呈现层
#: （``SessionPetController``）在 ``resting`` 上按「看过没有」分出来的。
class _PhaseText(Mapping):
    """阶段 → 当前语言的状态文案（``session.phase.*``）。像字典一样用，但每次取都按当前语言。"""

    _PHASES = ("working", "waiting", "review", "resting", "frozen")

    def __getitem__(self, phase: str) -> str:
        if phase not in self._PHASES:
            raise KeyError(phase)
        return t(f"session.phase.{phase}")

    def __iter__(self):
        return iter(self._PHASES)

    def __len__(self) -> int:
        return len(self._PHASES)


PHASE_TEXT: Mapping[str, str] = _PhaseText()
#: 汇总时的排序：最需要人管的排最前
_PHASE_ORDER = ("waiting", "review", "working", "resting")
#: 灵动岛胶囊上的计数：阶段，按显示顺序（短标签见 ``session.capsule.*``）
_CAPSULE_PHASES = ("working", "resting", "review", "waiting")
#: 两个通道可能开着同名项目：WSL 那边的加个后缀区分
CHANNEL_SUFFIX = {"claude_wsl": " (WSL)"}


def session_label(agent: str, info: dict) -> str:
    """一个会话的显示名：标题 > 项目文件夹名 > 会话 ID 前 8 位。"""
    name = str(info.get("title") or info.get("project") or str(info.get("sessionId") or "")[:8]
               or "Claude Code")
    return f"{name}{CHANNEL_SUFFIX.get(str(agent), '')}"


def session_counts(sessions: list[dict]) -> list[tuple[str, str]]:
    """在用的会话按阶段计数：``[("working", "2 工作中"), ...]``；没有的阶段不出现。

    灵动岛胶囊用：一眼看出几个在干活、几个歇着、几个在等你。
    """
    counts = {phase: sum(1 for s in sessions if s.get("phase") == phase) for phase in _CAPSULE_PHASES}
    return [(phase, f"{counts[phase]} {t(f'session.capsule.{phase}')}") for phase in _CAPSULE_PHASES if counts[phase]]


def summarize_sessions(sessions: list[dict], *, detail_max: int = 2) -> tuple[str, str]:
    """把在用的会话汇总成两行：(各阶段计数, 前几个会话的「名 · 状态」)。

    灵动岛卡片用：第一行一眼看出有没有会话在等你，第二行点名最需要管的那几个。
    """
    live = [s for s in sessions if s.get("phase") in PHASE_TEXT]
    if not live:
        return t("session.none"), t("session.none_hint")
    counts = {phase: sum(1 for s in live if s["phase"] == phase) for phase in _PHASE_ORDER}
    others = any(not str(s.get("agent") or "claude").startswith("claude") for s in live)
    headline = (t("session.headline_all") if others else "Claude Code") + " · " + " · ".join(
        t(f"session.count.{phase}", n=counts[phase]) for phase in _PHASE_ORDER if counts[phase])
    ordered = sorted(live, key=lambda s: _PHASE_ORDER.index(s["phase"]))
    detail = " ｜ ".join(
        f"{session_label(str(s.get('agent') or ''), s)} · {PHASE_TEXT[s['phase']]}"
        for s in ordered[:detail_max])
    if len(ordered) > detail_max:
        detail += t("session.more", n=len(ordered))
    return headline, detail


# ---------------------------------------------------------------- 会话收敛

class ClaudeSessionTracker:
    """按会话记账，收敛成 Agent 级输出（纯逻辑，worker 线程内使用）。

    ``feed(record)`` 返回一串 ``(kind, payload)``：

    - ``("state", 状态)``：Agent 级状态，交给既有状态机；
    - ``("session_done", {...})``：一个会话收工，但同 Agent 还有别的会话在忙——
      只该弹一条提示，不能动状态机（否则肥鱼会切回待机）；
    - ``("approval_request" | "approval_resolved", {"approvalId": ...})``：
      会话停在权限确认上 / 之后又动了。

    与通用映射（``agent_link.DEFAULT_EVENT_STATE_MAP``）的差异，都是 Claude
    Code 的实际语义决定的：

    - ``PostToolUseFailure`` 算 **working**：工具失败（grep 没匹配、测试没过）是
      常态，回合照常继续。按通用映射算 error 的话，模型多想 0.8 秒肥鱼就会报
      「那边停了」。真正的回合失败是 ``StopFailure``。
    - ``SessionStart`` **不产生状态**：自动压缩上下文会在回合中途触发它
      （``source=compact``），当成 idle 会误报完成。
    - ``Stop`` 带着 ``bg``（停下来等自己派出去的后台 agent）仍算 **working**：它们干完会把会话叫起来，
      这时说「等你」是误报。
    - 非忙状态只在该会话**此前确实在忙**时才上报，避免空转会话的 Stop / SessionEnd
      打扰别的会话。
    """

    BUSY = ("thinking", "working")
    _EVENT_STATE = {
        "UserPromptSubmit": "thinking",
        "PreToolUse": "working",
        "PostToolUse": "working",
        "PostToolUseFailure": "working",
        "Stop": "attention",
        "StopFailure": "error",
        "SessionEnd": "idle",
    }
    _TURN_EVENTS = frozenset({"UserPromptSubmit", "Stop", "StopFailure", "SessionEnd"})
    _STATES = frozenset({"idle", "thinking", "working", "attention", "sleeping", "error"})
    #: 需要用户到 Claude Code 里点一下的通知类型
    _PROMPT_NTYPES = frozenset({"permission_prompt", "elicitation_dialog"})
    #: 会话表上限：被 Esc 打断的会话不发 Stop，会一直占着「忙」直到它的下一个事件。
    _MAX_SESSIONS = 64

    #: 标签文本（项目名 / 会话标题）的长度上限
    _LABEL_MAX = 40
    #: 路径（工作目录 / transcript）的长度上限
    _PATH_MAX = 520
    #: 随逐会话更新捎带的附加字段：有值才出现，值变了不单独触发一条更新
    #: （``tool`` 每次工具调用都变，单独上报会把呈现层刷爆）。
    _EXTRA_KEYS = ("cwd", "transcript", "tool", "model")

    #: 等后台 agent 的会话这么久没有一个事件，就当它们不会回来了（agent 被用户停掉时什么都不报）。
    #: 前台命令最长跑 10 分钟，agent 还在干活的话不会静这么久。
    QUIET_AGENTS_S = 15 * 60.0

    def __init__(self, *, clock=time.monotonic) -> None:
        self._clock = clock
        self._busy: dict[str, str] = {}       # 会话 ID → thinking / working
        self._agents: dict[str, float] = {}   # 停下来等后台 agent 的会话 → 它（或那些 agent）上一个事件的时刻
        self._waiting: set[str] = set()       # 停在权限确认上的会话
        # 已「出场」的会话（提过问 / 被看到在干活）→ {"phase", "title", "project"}。
        # 逐会话呈现（会话小鱼）的数据源，与上面收敛成 Agent 级状态的记账互不影响。
        self._sessions: dict[str, dict[str, str]] = {}
        self._extras: dict[str, dict[str, str]] = {}   # 会话 ID → 附加字段（见 _EXTRA_KEYS）
        self._updates: list[dict[str, str]] = []
        # 在运行清单里见过的会话 → 之后连着几轮没查到它。进程退出时 Claude Code 会删掉清单文件；
        # 被直接杀掉或肥鱼自己起的无界面运行（hook 不报 SessionEnd）都靠这个收场。
        self._registry_missed: dict[str, int] = {}
        self._hooked: set[str] = set()        # 来过 hook 事件的会话：阶段归事件管，不看清单

    #: 清单里连着这么多轮没查到才算没了（第一轮可能只是清单文件正在重写）
    _REGISTRY_MISSES = 2

    def reset(self) -> None:
        self._busy.clear()
        self._agents.clear()
        self._waiting.clear()
        self._sessions.clear()
        self._extras.clear()
        self._updates.clear()
        self._registry_missed.clear()
        self._hooked.clear()

    def mark_registry(self, sid: str) -> None:
        """这一轮在运行清单里看到了这个会话（活着或死了都算看到）。"""
        if sid:
            self._registry_missed[sid] = 0

    def registry_vanished(self, sid: str) -> bool:
        """这一轮清单里没有它：以前见过、且已经连着 ``_REGISTRY_MISSES`` 轮没有 → True（该按已关闭处理）。
        清单里从没见过的会话永远 False——没有记录不等于没了。"""
        if sid not in self._registry_missed:
            return False
        self._registry_missed[sid] += 1
        return self._registry_missed[sid] >= self._REGISTRY_MISSES

    def any_busy(self) -> bool:
        return bool(self._busy)

    def quiet_sessions(self) -> list[str]:
        """说是在等后台 agent、却静了 ``QUIET_AGENTS_S`` 的会话：该按停下处理。停在权限确认上的本来就没动静，不算。"""
        now = self._clock()
        return [sid for sid, seen in self._agents.items()
                if now - seen >= self.QUIET_AGENTS_S and sid not in self._waiting]

    def session_ids(self) -> list[str]:
        """记着的全部会话（已出场的 + 还占着「忙」的），存活核对用。"""
        return list(dict.fromkeys([*self._sessions, *self._busy]))

    def take_session_updates(self) -> list[dict[str, str]]:
        """取走自上次以来的逐会话更新：``{"sessionId", "phase", "title", "project"}``。

        ``phase``：``working``（在干活）/ ``waiting``（等用户批准）/ ``resting``
        （回合结束）/ ``gone``（会话关闭或被淘汰）。只在内容变化时产生一条；
        只开着没提过问的会话不出场。

        已知时另带 ``cwd``（完整工作目录）、``transcript``（会话记录文件路径）、
        ``tool``（最近一次调用的工具）——会话详情与跳转用。
        """
        updates, self._updates = self._updates, []
        return updates

    #: 能从运行清单认领进来的阶段（``claude_session_info.REGISTRY_PHASES`` 的值域）
    _ADOPT_PHASES = ("working", "waiting", "resting")

    def adopt(self, sid: str, *, phase: str, title: str = "", project: str = "", awaited: float = 0.0, **extras: str) -> bool:
        """从运行清单认领一个还没出场的会话。

        肥鱼重启后，空闲的会话一声不响——光靠 hook 事件它们永远不出场。更新里带 ``adopted="1"``：
        呈现层据此允许它以「休息中」出场。只管呈现，不进 ``_busy``：Agent 级状态仍只由事件决定。
        已出场的会话返回 False。

        ``awaited``：认领的那一方查过记录，最后说话的是 Claude、用户还没回——最后那条记录的时刻（Unix 秒，0 = 不是）。
        只有休息中的才带进这一条更新（``awaited_at``），呈现层据此把它认成「等你回复」；不进 ``_extras``，之后的更新不带。"""
        sid = str(sid or "")
        if not sid or sid in self._sessions or phase not in self._ADOPT_PHASES:
            return False
        self._sessions[sid] = {"phase": phase, "title": self._label(title), "project": self._label(project)}
        while len(self._sessions) > self._MAX_SESSIONS:
            self._session_gone(next(iter(self._sessions)))
        self._extras[sid] = {key: str(value)[:self._PATH_MAX] for key, value in extras.items() if value}
        update = {"sessionId": sid, **self._sessions[sid], **self._extras[sid], "adopted": "1"}
        if phase == "resting" and float(awaited or 0.0) > 0:
            update["awaited_at"] = float(awaited)
        self._updates.append(update)
        self.mark_registry(sid)
        return True

    def note_registry(self, sid: str, *, phase: str = "", **extras: str) -> bool:
        """已出场的会话从运行清单又知道了点什么（桌面版那边的会话 id、入口）：变了就补一条更新。
        不管变没变，都算这一轮在清单里见到了它。

        ``phase``：清单此刻说它在干什么。只对从没来过 hook 事件的会话算数（hooks 没装，或它在装之前就开着）；
        来过事件的不看：清单一分钟才读一次，拿它改会倒着走。"""
        sid = str(sid or "")
        if sid not in self._sessions:
            return False
        self.mark_registry(sid)
        info, listed_only = self._sessions[sid], sid not in self._hooked
        moved = listed_only and phase in self._ADOPT_PHASES and info["phase"] != phase
        if moved:
            info["phase"] = phase
        if not self._note_extra(sid, **extras) and not moved:
            return False
        self._updates.append({"sessionId": sid, **info, **self._extras.get(sid, {}),
                              **({"adopted": "1"} if listed_only else {})})
        return True

    def _session_update(self, sid: str, *, phase: str = "", title: str = "", project: str = "",
                        born: bool = False) -> None:
        """改一个会话的呈现信息（空串 = 不改），有变化才记一条更新。"""
        info = self._sessions.get(sid)
        if info is None:
            if not born:
                return
            info = {"phase": "", "title": "", "project": ""}
            self._sessions[sid] = info
            while len(self._sessions) > self._MAX_SESSIONS:
                self._session_gone(next(iter(self._sessions)))
        changed = False
        for key, value in (("phase", phase), ("title", title), ("project", project)):
            if value and info[key] != value:
                info[key] = value
                changed = True
        if changed:
            self._updates.append({"sessionId": sid, **info, **self._extras.get(sid, {})})

    def _note_extra(self, sid: str, **fields: str) -> bool:
        """记下附加字段（空值不覆盖已知值）；返回是否有路径类字段变了。"""
        if sid not in self._sessions:
            return False
        extras = self._extras.setdefault(sid, {})
        changed = False
        for key, value in fields.items():
            if value and extras.get(key) != value:
                extras[key] = value
                changed = changed or key != "tool"
        return changed

    def end_all(self) -> None:
        """所有已出场的会话离场（通道被关掉时用）。"""
        for sid in list(self._sessions):
            self._session_gone(sid)

    def _session_gone(self, sid: str) -> None:
        info = self._sessions.pop(sid, None)
        self._extras.pop(sid, None)
        self._registry_missed.pop(sid, None)
        self._agents.pop(sid, None)
        self._hooked.discard(sid)
        if info is not None:
            self._updates.append({"sessionId": sid, **info, "phase": "gone"})

    @classmethod
    def _label(cls, value: Any) -> str:
        return " ".join(str(value or "").split())[:cls._LABEL_MAX]

    @staticmethod
    def _approval(sid: str) -> dict:
        return {"approvalId": f"claude-permission:{sid}"}

    def feed(self, record: dict) -> list[tuple[str, Any]]:
        event = str(record.get("event") or "")
        sid = str(record.get("sessionId") or "")
        out: list[tuple[str, Any]] = []
        resolved = False
        if sid:
            self._hooked.add(sid)

        if event == "SessionMeta":
            paths_changed = self._note_extra(
                sid, cwd=str(record.get("cwd") or "")[:self._PATH_MAX],
                transcript=str(record.get("transcript") or "")[:self._PATH_MAX],
                model=self._label(record.get("model"))[:60])
            before = len(self._updates)
            self._session_update(sid, title=self._label(record.get("title")),
                                 project=self._label(record.get("project")))
            if paths_changed and len(self._updates) == before:
                # 标题 / 项目名没变但路径是新知道的：补一条，呈现层才拿得到路径
                self._updates.append({"sessionId": sid, **self._sessions[sid],
                                      **self._extras.get(sid, {})})
            return out
        if record.get("tool"):
            self._note_extra(sid, tool=self._label(record.get("tool")))
        left_agents = event == "Stop" and bool(record.get("bg"))
        if left_agents:
            self._agents[sid] = self._clock()
        elif event in self._TURN_EVENTS or record.get("ntype") == "idle_prompt":
            self._agents.pop(sid, None)
        elif sid in self._agents:
            self._agents[sid] = self._clock()      # agent 用工具、要批准，都报在这个会话名下
        if event == "Notification":
            ntype = str(record.get("ntype") or "")
            if ntype in self._PROMPT_NTYPES:
                if sid not in self._waiting:
                    self._waiting.add(sid)
                    out.append(("approval_request", self._approval(sid)))
                self._session_update(sid, phase="waiting", born=True)
                return out
            if ntype != "idle_prompt":
                return out
            # 「等输入已满 60 秒」：在忙的、停在确认上的其实早停了（按 Esc 打断，没有别的事件）
            if sid in self._waiting:
                self._waiting.discard(sid)
                out.append(("approval_resolved", self._approval(sid)))
                self._session_update(sid, phase="resting")
            if sid not in self._busy:
                return out
            state = "attention"
        else:
            explicit = str(record.get("state") or "")
            state = explicit if explicit in self._STATES else self._EVENT_STATE.get(event, "")
            if left_agents:
                state = "working"
            if sid in self._waiting:
                # 停在确认上的会话又有动静：用户已经答复（没有专门的「已答复」事件）
                self._waiting.discard(sid)
                out.append(("approval_resolved", self._approval(sid)))
                resolved = True
        if not state:
            if resolved:    # 答复了但这条记录不带状态：按它此刻是否还在忙归位
                self._session_update(sid, phase="working" if sid in self._busy else "resting")
            return out

        if state in self.BUSY:
            self._session_update(sid, phase="working", born=True)
            self._busy.pop(sid, None)
            self._busy[sid] = state            # 重新插到末尾：淘汰时先丢最久没动的
            while len(self._busy) > self._MAX_SESSIONS:
                self._busy.pop(next(iter(self._busy)))
            out.append(("state", state))
            return out

        if event == "SessionEnd":
            self._session_gone(sid)
        else:
            self._session_update(sid, phase="resting")
        was_busy = self._busy.pop(sid, None) is not None
        if not was_busy:
            return out
        if self._busy:
            if state != "idle":                # 会话被直接关掉（SessionEnd）不算收工
                out.append(("session_done", {"sessionId": sid, "state": state}))
            return out
        out.append(("state", state))
        return out
