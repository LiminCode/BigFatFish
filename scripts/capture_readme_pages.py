# -*- coding: utf-8 -*-
"""README 的网页截图（会话看板、配置全景、时间轴、简报、笔记、复习、朗读）：真页面 + 演示数据，中 / 英各一套。

用法：``python scripts/capture_readme_pages.py [输出目录] [--only 名字,名字]``，默认输出到
``docs/images/readme/``。桌面上的那几张（小鱼、灵动岛、弹窗……）在 ``capture_readme_shots.py``。

- 走真的那条路：provider → 本机服务（``routes`` / ``PanoramaServer``）→ 页面脚本，用 Qt WebEngine 打开后抓图。
  和肥鱼里唯一的不同是数据来源：服务层全是本文件里的假对象，不读对话记录、知识库、钥匙串，不联网。
- 配置全景的事实借测试用的虚构样例（``tests/panorama_samples.py``）。
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "windows")
os.environ.setdefault("QT_SCALE_FACTOR", "1.5")
os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", "--disable-gpu --log-level=3")
os.environ["APPDATA"] = tempfile.mkdtemp(prefix="bff-pages-")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from PySide6.QtCore import QPoint, QUrl, Qt  # noqa: E402
from PySide6.QtWebEngineWidgets import QWebEngineView  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from pet import tts_settings  # noqa: E402
from pet import capture_review as cr  # noqa: E402
from pet import i18n, reading  # noqa: E402
from pet import session_board as sb  # noqa: E402
from pet import work_briefing as wb  # noqa: E402
from pet import work_notes as wn  # noqa: E402
from pet.panorama import activity, notes, reading_page, render, reports, sessions, sources  # noqa: E402
from pet.panorama.feed import Feed  # noqa: E402
from pet.panorama.routes import build_router  # noqa: E402
from pet.panorama.server import PanoramaServer  # noqa: E402

LANGS = ("en", "zh")
MAX_WIDTH = 2000
NOW = dt.datetime.now().replace(second=0, microsecond=0)
CONFIG = SimpleNamespace(data={"ui_theme": "dark"}, get=lambda key, default=None: {"ui_theme": "dark"}.get(key, default))


def on_gui(work):
    return work()


def ago(**delta) -> str:
    return (NOW - dt.timedelta(**delta)).isoformat()


def journal_time(**delta) -> str:
    return f"{NOW - dt.timedelta(**delta):%Y-%m-%d %H:%M:%S}"


def L(lang: str, en: str, zh: str) -> str:
    return en if lang == "en" else zh


# ---------------------------------------------------------------- 会话看板
def board_provider(lang: str):
    stamp = time.time()

    def row(n, title, prompt, reply, hours, *, agent="claude", entry="claude-vscode", branch="", cwd=r"C:\Users\me\Github\demo-app",
            awaiting=False):
        return {"agent": agent, "session_id": f"0000000{n}-demo-4000-8000-000000000000", "title": title, "last_prompt": prompt,
                "last_reply": reply, "cwd": cwd, "entrypoint": entry, "git_branch": branch, "seen": stamp - hours * 3600,
                "size": 200_000, "path": rf"C:\Users\me\.claude\projects\demo\{n}.jsonl",
                "awaiting": awaiting, "distro": "Ubuntu-24.04" if agent == "claude_wsl" else ""}

    rows = [
        row(1, L(lang, "Fix login white screen", "修登录页白屏"), L(lang, "Why is the page blank after sign-in?", "登录之后为什么是白屏？"),
            L(lang, "It is the router guard. I need your OK to run the tests.", "是路由守卫的问题。要跑测试，等你批准。"), 0.1,
            branch="fix/APP-142-blank-page", entry="cli"),
        row(2, L(lang, "Write release notes", "写发布说明"), L(lang, "Draft the notes for 2.3.0", "起草 2.3.0 的发布说明"),
            L(lang, "The draft is ready. Should breaking changes go first?", "草稿好了。要把不兼容改动放最前面吗？"), 0.6,
            branch="release/2.3", awaiting=True),
        row(3, L(lang, "Refactor settings page", "重构设置页"), L(lang, "Add a Save button that keeps the window open", "加一个不关窗口的保存按钮"),
            L(lang, "Adding the button and the Ctrl+S binding now.", "正在加按钮和 Ctrl+S。"), 0.02, branch="feature/settings-save"),
        row(4, L(lang, "Upgrade dependencies", "升级依赖"), L(lang, "Bump PySide6 and run everything", "升级 PySide6 然后全跑一遍"),
            L(lang, "All green. One deprecation warning remains.", "全部通过，还剩一条弃用警告。"), 30, entry="claude-desktop"),
        row(5, L(lang, "Speed up the CI cache", "给 CI 缓存提速"), L(lang, "The pip cache never hits", "pip 缓存一直不命中"),
            L(lang, "The key includes the run id, so it changes every time.", "缓存键里带了运行号，每次都不一样。"), 50, agent="claude_wsl",
            entry="cli", cwd="/home/me/workspace/ci", branch="APP-97-cache"),
        row(6, L(lang, "API error handling", "接口错误处理"), L(lang, "Return problem+json everywhere", "统一返回 problem+json"),
            L(lang, "Done for 14 of 17 endpoints.", "17 个接口改完了 14 个。"), 110, cwd=r"C:\Users\me\Github\demo-api"),
        row(7, L(lang, "Data export design", "数据导出方案"), L(lang, "Compare CSV and Parquet", "比较 CSV 和 Parquet"),
            L(lang, "Parquet is smaller; CSV is what finance can open.", "Parquet 更小；财务能打开的是 CSV。"), 260, entry="claude-desktop"),
        row(8, L(lang, "Onboarding checklist", "上手清单"), L(lang, "List what a new teammate needs", "列出新同事需要什么"),
            L(lang, "Here are the nine steps.", "一共九步。"), 420, agent="claude_wsl", entry="cli", cwd="/home/me/workspace/docs"),
    ]
    key = {n: (rows[n - 1]["agent"], rows[n - 1]["session_id"]) for n in range(1, len(rows) + 1)}
    live = {key[1]: {"phase": "waiting", "since": stamp - 360, "title": rows[0]["title"]},
            key[2]: {"phase": "resting", "since": stamp - 2160, "title": rows[1]["title"]},
            key[3]: {"phase": "working", "since": stamp - 90, "title": rows[2]["title"]}}
    decisions = {
        key[4]: {"state": "", "fav": True, "note": "", "until": 0, "at": stamp, "sig": sb.digest(rows[3]["last_prompt"])},
        key[6]: {"state": "", "note": L(lang, "Finish the last three endpoints", "补完剩下三个接口"), "until": 0, "at": stamp,
                 "sig": sb.digest(rows[5]["last_prompt"])},
        key[7]: {"state": "parked", "until": stamp + 3 * 86400, "note": "", "at": stamp, "sig": sb.digest(rows[6]["last_prompt"])},
        key[8]: {"state": "done", "until": 0, "note": "", "at": stamp, "sig": sb.digest(rows[7]["last_prompt"])},
    }
    scanner = sessions.BoardScanner(local=lambda: [r for r in rows if r["agent"] == "claude"],
                                    wsl=lambda: [r for r in rows if r["agent"] == "claude_wsl"],
                                    tabs=lambda: {rows[2]["session_id"]: {"label": "demo-app", "open": True}})
    return sessions.provider(scanner, lambda: {"theme": "dark", "live": live, "decisions": decisions, "workspaces": {}, "wsl": True},
                             on_gui)


# ---------------------------------------------------------------- 时间轴
class _Journal:
    def __init__(self, lang: str) -> None:
        def run(minutes, job, trigger, result, seconds, effects=(), steps=()):
            return {"at": journal_time(minutes=minutes), "job": job, "trigger": trigger, "result": result, "seconds": seconds,
                    "effects": list(effects), "steps": [{"name": n, "seconds": s} for n, s in steps]}

        self.rows = [
            run(12, "vault_sync", "idle", "ok", 3.1, [{"kind": "git", "op": "sync", "pulled": 2, "pushed": 1, "files": 3}],
                [("check", 0.3), ("commit", 0.2), ("fetch", 1.4), ("push", 1.2)]),
            run(72, "vault_sync", "schedule", "noop", 1.2), run(132, "vault_sync", "schedule", "noop", 1.1),
            run(190, "capture_organize", "feature", "ok", 41, [{"kind": "notes", "organized": 3},
                                                              {"kind": "model", "model": "claude-sonnet-5", "tokens_in": 18200, "tokens_out": 1900}]),
            run(300, "work_briefing", "schedule", "ok", 96, [{"kind": "model", "model": "claude-sonnet-5", "tokens_in": 61000, "tokens_out": 3400}]),
            run(330, "slack_watch", "schedule", "ok", 22, [{"kind": "found", "new": 2}]),
            run(1500, "vault_sync", "wake", "needs_you", 2.4, [{"kind": "git", "op": "sync", "conflicts": 1}]),
            run(1620, "reading", "manual", "ok", 54, [{"kind": "speech", "chunks": 6, "chars": 5400, "billed": 9800, "model": "speech-2.8-hd"}]),
            run(1700, "personal_briefing", "schedule", "failed", 8.0),
        ]

    def read(self, limit=None, **_kw):
        return self.rows[:limit]


def timeline_provider(lang: str):
    return activity.provider(_Journal(lang), lambda: {"repo_dir": "", "work_repo_dir": "", "work_clone": "", "theme": "dark"},
                             on_gui)


# ---------------------------------------------------------------- 简报
def briefing_provider(lang: str):
    text = L(lang, """## Current sprint
- ★★★ [APP-142] Blank page after sign-in (bug) — **updated**: reproduced on staging
- ★★ [APP-151] Export to CSV — in review
- ★ [APP-97] CI cache never hits

## Pull requests
- ★★★ demo-app#88 waits for your review
- ★★ demo-api#41 — **updated**: two comments to answer

## Slack
- ★★ #release: Amy asks whether 2.3.0 can ship today

## Calendar
- ★ 11:00 Release sync
- ★ 15:30 1:1
""", """## 当前 Sprint
- ★★★ [APP-142] 登录后白屏（bug）— **有更新**：在预发布环境复现了
- ★★ [APP-151] 导出 CSV — 评审中
- ★ [APP-97] CI 缓存一直不命中

## PR
- ★★★ demo-app#88 等你评审
- ★★ demo-api#41 — **有更新**：两条评论要回

## Slack
- ★★ #发布：Amy 问 2.3.0 今天能不能发

## 日程
- ★ 11:00 发布同步会
- ★ 15:30 一对一
""")
    briefing = wb.Briefing(ok=True, summary=L(lang, "One bug and one review wait for you; 2.3.0 is ready to ship.",
                                              "有一个 bug 和一个评审在等你；2.3.0 可以发了。"),
                           markdown=text, generated_at=NOW.replace(hour=9, minute=0).isoformat(), seconds=96, model="claude-sonnet-5",
                           effort="medium", tokens_in=61000, tokens_out=3400, cost_usd=0.21)
    service = SimpleNamespace(busy=False, last_error=lambda: "", latest=lambda: briefing, last_trace=dict)
    return reports.work_briefing(lambda: service, CONFIG)


# ---------------------------------------------------------------- 笔记
def notes_provider(lang: str):
    items = [
        wn.Note(name="a", created=ago(hours=2), kind="slack", title=L(lang, "Confirm the release window", "确认发布时间窗"),
                summary=L(lang, "Amy wants a yes or no before 3pm.", "Amy 要在下午 3 点前得到答复。"),
                details=L(lang, "- Build 2.3.0 is green\n- QA signed off\n- Needs your go-ahead",
                          "- 2.3.0 构建通过\n- QA 验过了\n- 等你点头"),
                original="https://example.slack.com/archives/C0/p1", links=["https://example.slack.com/archives/C0/p1"],
                remind_at=(NOW + dt.timedelta(hours=1)).isoformat(), reason=L(lang, "before the 3pm deadline", "赶在 3 点前"),
                tags=["release"], model="claude-sonnet-5", tokens_in=4200, tokens_out=380, cost_usd=0.012, seconds=14),
        wn.Note(name="b", created=ago(days=1), kind="jira", title=L(lang, "APP-151 export format", "APP-151 导出格式"),
                summary=L(lang, "Finance needs CSV, not Parquet.", "财务要 CSV，不要 Parquet。"), tags=["export"], original="APP-151"),
        wn.Note(name="c", created=ago(days=2), kind="text", title=L(lang, "Ask about the staging database", "问一下预发布库"),
                summary=L(lang, "It was reset on Monday.", "周一被重置过。"), original="", status=wn.STATUS_DONE),
    ]
    service = SimpleNamespace(busy_names=[], notes=lambda: list(items), settings=lambda: {"repo_dir": r"C:\Users\me\notes"},
                              repo_ready=lambda: True, last_error=lambda: "")
    return notes.work_notes(lambda: service, CONFIG)


# ---------------------------------------------------------------- 复习
def review_provider(lang: str):
    note = cr.ReviewNote(
        path="9-Learning/Notes/demo.md", title=L(lang, "Why prompt caching needs a stable prefix", "提示缓存为什么要求前缀稳定"),
        kind="article", source="https://example.com/caching", captured=ago(days=8), next=NOW.date(), interval=7, count=2, lapses=0,
        points=L(lang, "- The cache matches the request from the start\n- Anything that changes must come **after** the fixed part",
                 "- 缓存从请求开头逐段匹配\n- 会变的东西要放在固定部分**后面**"),
        words=L(lang, "So the current time goes at the end, not in the system prompt.", "所以当前时间放在末尾，不写进 system。"))
    service = SimpleNamespace(repo_ready=lambda: True, repo_dir=lambda: "", round=lambda: {"cards": [note], "due": 3, "done": 2, "next": None},
                              sync_state="", sync_error="", pushed_at="", pending=lambda: [])
    voice = SimpleNamespace(listen=lambda _note: {"state": "idle", "audio": "", "progress": "", "error": "", "code": 0, "usd": 0.01})
    return reports.review_page(lambda: service, CONFIG, reading_of=lambda: voice)


# ---------------------------------------------------------------- 朗读
def reading_provider(lang: str):
    """朗读页读磁盘的那几步换成假的：页面上不能出现这台机器的路径。"""
    root = Path("D:/Reading")
    entry = lambda name, size, days: reading.Entry(name, root / name, size, time.time() - days * 86400, False)  # noqa: E731
    inbox = [entry(L(lang, "designing-data-systems-ch5.md", "数据系统设计-第五章.md"), 64_000, 1),
             entry(L(lang, "weekly-reading.txt", "每周阅读.txt"), 9_000, 3)]
    shelf = [entry(L(lang, "caching-notes.mp3", "缓存笔记.mp3"), 3_400_000, 2),
             entry(L(lang, "the-twelve-factors.mp3", "十二要素.mp3"), 11_800_000, 9)]
    reading.locate = lambda _directory, **_kw: (root, "ok")
    reading.inbox_files = lambda _directory, **_kw: inbox
    reading.library_files = lambda _directory: shelf
    reading.read_inbox = lambda item, **_kw: ("缓存" if lang == "zh" else "cache ") * (item.size // 8)
    reading.usage = lambda directory: {"files": 2, "bytes": 15_200_000} if str(directory) == str(root) else {"files": 14, "bytes": 42_000_000}
    is_dir = Path.is_dir
    Path.is_dir = lambda self: True if self == root / reading.INBOX_DIR else is_dir(self)
    service = SimpleNamespace(snapshot=lambda: {"settings": {"reading_dir": str(root), "minimax_model": "speech-2.8-hd",
                                                             "minimax_voice": tts_settings.normalize({})["minimax_voice"],
                                                             "paste_dir": "", "paste_model": "", "paste_voice": "", "inbox_voice": "",
                                                             "reading_warn_gb": 5, "reading_cache_mb": 300},
                                                "job": None, "last": None, "cache_dir": "cache"},
                              adopt=lambda _inbox, _shelf: None)
    return reading_page.provider(lambda: service, CONFIG, on_gui, key=lambda: "demo")


def paste_script(lang: str) -> str:
    """往「长文转语音」里贴一段演示文字；发一个 input 事件，字数和估价由页面自己向 ``_Port.run_action`` 要。"""
    title = L(lang, "# Why prompt caching needs a stable prefix\n\n", "# 为什么提示缓存要求前缀稳定\n\n")
    paragraph = L(lang, "A cache is compared from the start of the request, so one changed character early on throws away "
                        "everything after it. Put what never changes first and what changes last.\n\n",
                  "缓存从请求开头往后比对，只要前面有一个字不一样，后面的就全部作废。所以固定不变的内容放在最前面，会变的放在最后面。\n\n")
    text = title + paragraph * 150
    return (f"var box = document.getElementById('paste-text'); box.value = {json.dumps(text)};"
            "box.dispatchEvent(new Event('input', {bubbles: true}));")


# ---------------------------------------------------------------- 配置全景
def graph() -> dict:
    import panorama_samples as samples

    facts = samples.facts()
    # 样本里没有语音的两块来源磁贴，这里补上演示数据：两边都试通过
    facts["features"].setdefault("tts", {})["tts"] = tts_settings.normalize({"provider": "edge"})
    tried = {"ok": True, "at": time.time() - 600}
    facts["voice"] = {"key": {"present": True, "tail": "9z9z"}, "health": {"minimax": tried, "edge": tried}}
    return sources.build(facts)


#: 截图名 → (报告名, provider 的工厂；None = 配置全景地图本身, 页面宽, 页面高, 缩放, 画完后跑的脚本或按语言给脚本的函数)
#: 时间轴页用窄窗口（单栏版式）
PAGES = {
    "board": (sessions.REPORT, board_provider, 1400, 1000, 1.0, ""),
    "panorama": ("", None, 1920, 1100, 0.85, ""),
    "timeline": (activity.REPORT, timeline_provider, 940, 760, 1.0, ""),
    "briefing": (reports.WORK_BRIEFING, briefing_provider, 1280, 860, 1.0, ""),
    "notes": (notes.WORK_NOTES, notes_provider, 1200, 700, 1.0, ""),
    "review": (reports.REVIEW, review_provider, 900, 600, 1.0,
               "document.querySelector('button[data-op=show]').click();"),
    "reading": (reading_page.REPORT, reading_provider, 1000, 1200, 1.0, paste_script),
}


class _Port:
    """本机服务要的那几样里，看页面用得到的部分。"""

    def __init__(self) -> None:
        self.name, self.page, self.body = "", "report", b""

    def run_action(self, _name, body):
        """看页面时唯一会发的动作：长文转语音算字数。"""
        return {"state": "ok", "stats": reading_page.paste_stats(str(body.get("text") or ""), str(body.get("model") or ""))}

    def has_report(self, name):
        return name == self.name

    def report_page(self, _name):
        return self.page

    def report_icon(self, _name):
        return ""

    def report_title(self, _name):
        return ""

    def report(self, _name, after, _wait):
        if after is None:
            return self.body
        time.sleep(1.0)
        return None


def pump(seconds: float) -> None:
    app = QApplication.instance()
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.01)


def capture(name: str, lang: str, out: Path) -> Path:
    report, factory, width, height, zoom, script = PAGES[name]
    i18n.set_language(lang)
    feed, port = Feed(), _Port()
    if factory is None:
        feed.publish(lambda revision: render.payload(graph(), revision=revision))
    else:
        provider = factory(lang)
        port.name, port.page = report, str(getattr(provider, "page", "") or "report")
        data = provider()
        port.body = render.report_payload(data, revision=1, page=port.page)
        json.loads(port.body)
    server = PanoramaServer(build_router(feed, settings=port, wait_seconds=1.0))
    server.start()
    view = QWebEngineView()
    view.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
    view.setWindowFlags(Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint)
    view.resize(width, height)
    view.move(QPoint(-20000, -20000))
    view.show()
    loaded: list[bool] = []
    view.loadFinished.connect(loaded.append)
    view.load(QUrl(server.page_url("/" if factory is None else f"/report/{report}")))
    view.setZoomFactor(zoom)
    pump(3.0)
    if loaded != [True]:
        raise RuntimeError(f"{name}-{lang}：页面没打开（{loaded}）")
    if script:
        view.page().runJavaScript(script(lang) if callable(script) else script)
        pump(1.5)
    image = view.grab().toImage()
    if image.width() > MAX_WIDTH:                           # 进仓库的图不用比这更宽
        image = image.scaledToWidth(MAX_WIDTH, Qt.TransformationMode.SmoothTransformation)
    view.close()
    view.deleteLater()
    feed.close()
    server.stop()
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"{name}-{lang}.png"
    image.save(str(path))
    return path


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("out", nargs="?", default=str(ROOT / "docs" / "images" / "readme"))
    parser.add_argument("--only", default="")
    args = parser.parse_args()
    app = QApplication.instance() or QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    wanted = [name for name in args.only.split(",") if name] or list(PAGES)
    out = Path(args.out)
    # 朗读那一页改了模块里的几个函数和 Path.is_dir：放在最后抓
    wanted.sort(key=lambda name: name == "reading")
    for lang in LANGS:
        for name in wanted:
            path = capture(name, lang, out)
            print(path, path.stat().st_size)
    i18n.set_language("zh")


if __name__ == "__main__":
    main()
