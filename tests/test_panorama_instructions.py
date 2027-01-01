# -*- coding: utf-8 -*-
"""配置全景：指令清单——Claude Code 在用户级自动加载的文件（CLAUDE.md、它 @ 引用的、rules 目录里的），带正文，可全文搜索。

发现那一半读真的文件（临时目录里的假家目录）；WSL 一侧把真会送过去的那段源码用本机 Python 原样跑一遍；
接口走真实的本机服务；页面用 Qt 自带的 JS 引擎跑 ``instructions.js``。
"""
from __future__ import annotations

import ast
import http.client
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from PySide6.QtQml import QJSEngine
from PySide6.QtWidgets import QApplication

from pet import i18n
from pet.panorama import files, instruction_agent, instructions, render, routes
from pet.panorama import server as srv
from pet.panorama.feed import Feed
from tests.test_panorama_page import FAKE_DOM, _evaluate


@pytest.fixture(autouse=True)
def _chinese():
    i18n.set_language("zh")
    yield
    i18n.set_language("zh")


@pytest.fixture
def engine():
    app = QApplication.instance() or QApplication([])      # 必须是 QApplication：见 test_panorama_page.py 里同名夹具的说明
    js = QJSEngine()
    yield js
    del js, app


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8"))
    return path


CLAUDE_MD = """# Mine (dev@example.com)

Read the index first:
@~/kb/INDEX.md

```
@~/kb/in-a-code-block.md
```
Use `@~/kb/in-a-code-span.md` as an example, and ask @someone about it.
"""
RULE_WITH_HEAD = """---
title: "Reply format"
description: How to end a turn / 每次停下来怎么写
paths:
  - "src/**/*.py"
  - docs/*.md
---

## Reply format / 回复格式
- End with a 🟢 line.
"""


@pytest.fixture
def home(tmp_path):
    root = tmp_path / "home"
    _write(root / ".claude" / "CLAUDE.md", CLAUDE_MD)
    _write(root / "kb" / "INDEX.md", "# Index / 索引\n\n## Indicator / 指示灯\nShow 🟢 after each reply.\n@./more/deep.md\n")
    _write(root / "kb" / "more" / "deep.md", "deep page\n")
    _write(root / "kb" / "in-a-code-block.md", "NEVER-LOADED")
    _write(root / "kb" / "in-a-code-span.md", "NEVER-LOADED")
    _write(root / ".claude" / "rules" / "reply-format.md", RULE_WITH_HEAD)
    _write(root / ".claude" / "rules" / "team" / "python.md", "## Python\nuse pytest\n")
    _write(root / ".claude" / "rules" / "notes.txt", "not a rule: only .md files are")
    return root


def _scan(root: Path) -> list[dict]:
    return instruction_agent.instr_scan(str(root))["files"]


# ───────────────────────── 发现 ─────────────────────────

def test_scan_lists_claude_md_then_what_it_imports_then_the_rules_folder(home):
    rows = _scan(home)
    assert [(r["path"], r["origin"], r["depth"]) for r in rows] == [
        ("~/.claude/CLAUDE.md", "user", 0),
        ("~/kb/INDEX.md", "import", 1),
        ("~/kb/more/deep.md", "import", 2),
        ("~/.claude/rules/reply-format.md", "rule", 0),
        ("~/.claude/rules/team/python.md", "rule", 0),
    ]
    index, deep = rows[1], rows[2]
    assert (index["from"], index["line"]) == ("~/.claude/CLAUDE.md", 4)               # 谁引用的、在第几行
    assert (deep["from"], deep["line"]) == ("~/kb/INDEX.md", 5)                       # 相对路径按引用它的那个文件算
    assert all(r["state"] == "ok" for r in rows)
    assert "NEVER-LOADED" not in json.dumps(rows)                                     # 代码块、行内代码里的 @ 不算引用


def test_each_file_comes_with_its_text_and_what_the_list_shows(home):
    rows = {r["path"]: r for r in _scan(home)}
    index = rows["~/kb/INDEX.md"]
    assert index["text"].startswith("# Index / 索引\n") and "🟢" in index["text"]
    assert index["title"] == "Index / 索引" and index["lines"] == 5 and index["bytes"] == len(index["text"].encode("utf-8"))
    assert len(index["mtime"]) == 16 and index["truncated"] is False and index["real"] == ""
    assert index["headings"] == [{"line": 1, "text": "Index / 索引"}, {"line": 3, "text": "Indicator / 指示灯"}]
    rule = rows["~/.claude/rules/reply-format.md"]
    assert rule["title"] == "Reply format" and rule["description"] == "How to end a turn / 每次停下来怎么写"
    assert rule["paths"] == "src/**/*.py, docs/*.md"                                  # 带条件的规则：只在这些路径下生效
    assert rule["headings"] == [{"line": 9, "text": "Reply format / 回复格式"}]
    assert rows["~/.claude/rules/team/python.md"]["paths"] == ""


def test_an_import_that_is_not_there_is_listed_only_when_it_is_written_as_a_path(tmp_path):
    root = tmp_path / "home"
    _write(root / ".claude" / "CLAUDE.md", "@~/kb/gone.md\n@./also-gone.md\nthanks @someone and @anthropic-ai/sdk\n")
    rows = _scan(root)
    assert [(r["path"], r["state"], r["line"]) for r in rows[1:]] == [("~/kb/gone.md", "missing", 1), ("~/.claude/also-gone.md", "missing", 2)]
    assert all(r["text"] == "" and r["bytes"] == 0 for r in rows[1:])


def test_a_file_loaded_a_second_time_is_named_again_without_its_text(tmp_path):
    root = tmp_path / "home"
    _write(root / ".claude" / "CLAUDE.md", "@~/a.md\n@~/.claude/rules/r.md\n")
    _write(root / "a.md", "@~/b.md\n")
    _write(root / "b.md", "@~/a.md\nB-TEXT\n")                                       # 绕回去了
    _write(root / ".claude" / "rules" / "r.md", "R-TEXT\n")
    rows = _scan(root)
    assert [(r["path"], r["origin"], r["state"]) for r in rows] == [
        ("~/.claude/CLAUDE.md", "user", "ok"), ("~/a.md", "import", "ok"), ("~/b.md", "import", "ok"),
        ("~/a.md", "import", "repeat"), ("~/.claude/rules/r.md", "import", "ok"), ("~/.claude/rules/r.md", "rule", "repeat")]
    assert json.dumps(rows).count("R-TEXT") == 1 and json.dumps(rows).count("B-TEXT") == 1


def test_imports_are_followed_five_hops_and_no_further(tmp_path):
    root = tmp_path / "home"
    _write(root / ".claude" / "CLAUDE.md", "@~/p1.md\n")
    for n in range(1, 8):
        _write(root / f"p{n}.md", f"@~/p{n + 1}.md\n")
    assert [r["path"] for r in _scan(root)] == ["~/.claude/CLAUDE.md"] + [f"~/p{n}.md" for n in range(1, instruction_agent.INSTR_MAX_DEPTH + 1)]


def test_only_text_pages_are_read(tmp_path):
    """引用可以指向任何文件；这里只读文字页（.md / .markdown / .txt），别的只报名字——登录凭据这类东西一个字也不带。"""
    root = tmp_path / "home"
    _write(root / ".claude" / "CLAUDE.md", "@~/.claude/.credentials.json\n@~/picture.md\n@~/notes.txt\n")
    _write(root / ".claude" / ".credentials.json", '{"token": "SECRET-VALUE"}')
    (root / "picture.md").write_bytes(b"\x89PNG\x00\x00binary")
    _write(root / "notes.txt", "plain notes\n")
    rows = {r["path"]: r for r in _scan(root)}
    assert rows["~/.claude/.credentials.json"]["state"] == "not_text" and rows["~/picture.md"]["state"] == "not_text"
    assert rows["~/notes.txt"]["state"] == "ok" and rows["~/notes.txt"]["text"] == "plain notes\n"
    assert "SECRET-VALUE" not in json.dumps(list(rows.values())) and "PNG" not in json.dumps(list(rows.values()))


def test_a_big_file_is_cut_and_the_list_has_a_ceiling(tmp_path, monkeypatch):
    root = tmp_path / "home"
    _write(root / ".claude" / "CLAUDE.md", "x" * 50 + "\n")
    for n in range(6):
        _write(root / ".claude" / "rules" / f"r{n}.md", f"rule {n}\n")
    monkeypatch.setattr(instruction_agent, "INSTR_FILE_BYTES", 20)
    monkeypatch.setattr(instruction_agent, "INSTR_MAX_FILES", 4)
    out = instruction_agent.instr_scan(str(root))
    assert len(out["files"]) == 4 and out["truncated"] is True
    first = out["files"][0]
    assert first["truncated"] is True and first["text"] == "x" * 20 and first["bytes"] == 51


def test_a_home_without_claude_code_is_an_empty_list_not_an_error(tmp_path):
    out = instruction_agent.instr_scan(str(tmp_path / "nobody"))
    assert (out["files"], out["truncated"], out["hook"]) == ([], False, False)


def test_a_rules_folder_behind_a_link_is_read_and_says_where_it_really_is(tmp_path):
    """规则目录常常是指向知识库仓库的软链接：Claude Code 跟着链接加载，这里也跟，并把真实位置报出来。"""
    root = tmp_path / "home"
    _write(root / ".claude" / "CLAUDE.md", "# mine\n")
    _write(root / "repo" / "Rules" / "secrets.md", "## Secrets\nnever paste one\n")
    target, link = root / "repo" / "Rules", root / ".claude" / "rules"
    try:
        os.symlink(target, link, target_is_directory=True)
    except (OSError, NotImplementedError):              # Windows 没开开发者模式：退一步用目录联接，效果一样
        if os.name != "nt" or subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], capture_output=True).returncode != 0:
            pytest.skip("这台机器上建不了链接")
    rule = _scan(root)[1]
    assert (rule["path"], rule["real"], rule["origin"]) == ("~/.claude/rules/secrets.md", "~/repo/Rules/secrets.md", "rule")
    assert rule["text"].endswith("never paste one\n")


def test_the_scan_only_uses_the_standard_library():
    tree = ast.parse(Path(instruction_agent.__file__).read_text(encoding="utf-8"))
    imported = {alias.name.split(".")[0] for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
    imported |= {(node.module or "").split(".")[0] for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
    assert all(not isinstance(node, ast.ImportFrom) or node.level == 0 for node in ast.walk(tree))
    assert imported <= set(sys.stdlib_module_names) | {"__future__"}, sorted(imported)


# ───────────────────────── 两侧的读取器 ─────────────────────────

def _fake_wsl(root: Path):
    """假的 ``run_wsl``：把收到的源码交给本机 Python 跑，家目录指到 ``root``。记下每次调用。"""
    calls = []

    def run(args, *, input_text=None, timeout=30.0):
        calls.append({"args": args, "source": input_text})
        env = dict(os.environ, HOME=str(root), USERPROFILE=str(root), PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
        done = subprocess.run([sys.executable, *args[2:]], input=(input_text or "").encode("utf-8"), capture_output=True, env=env, timeout=60)
        return done.returncode, done.stdout.decode("utf-8", "replace")

    run.calls = calls
    return run


def test_this_machine_is_read_in_process_and_wsl_through_the_runner(home, tmp_path):
    other = tmp_path / "wslhome"
    _write(other / ".claude" / "CLAUDE.md", "# 公司\n@~/kb/INDEX.md\n")
    _write(other / "kb" / "INDEX.md", "## 指示灯\n每次回复后显示 🟢\n")
    runner = _fake_wsl(other)
    reader = instructions.InstructionReader(home=home, run_wsl=runner)
    win = reader.read("win")
    assert win["side"] == "win" and len(win["files"]) == 5 and win["truncated"] is False and runner.calls == []
    wsl = reader.read("wsl")
    assert [f["path"] for f in wsl["files"]] == ["~/.claude/CLAUDE.md", "~/kb/INDEX.md"]
    assert wsl["files"][1]["text"] == "## 指示灯\n每次回复后显示 🟢\n"                    # 非 ASCII 的字过得了管道
    call = runner.calls[0]
    assert call["args"] == ["-e", "python3", "-"]                                     # 命令行上什么都没有：请求在源码里
    assert call["source"].rstrip().endswith("instr_main('{\"op\": \"scan\"}')")


def test_a_side_that_is_not_known_or_does_not_answer_is_refused(home):
    with pytest.raises(files.FileError) as caught:
        instructions.InstructionReader(home=home).read("wsl")                         # 没给运行器：那一侧读不了
    assert caught.value.code == "not_viewable"
    with pytest.raises(files.FileError) as caught:
        instructions.InstructionReader(home=home, run_wsl=lambda *a, **k: (1, "")).read("wsl")
    assert caught.value.code == "unavailable"
    with pytest.raises(files.FileError) as caught:
        instructions.InstructionReader(home=home, run_wsl=lambda *a, **k: (0, "not json")).read("wsl")
    assert caught.value.code == "unavailable"
    for side in ("", "mac", "../win", "win/../../etc"):
        with pytest.raises(files.FileError) as caught:
            instructions.InstructionReader(home=home).read(side)
        assert caught.value.code == "not_viewable"


# ───────────────────────── 接口 ─────────────────────────

def _get(instance, path, *, token=True):
    headers = {"Host": f"127.0.0.1:{instance.port}"}
    if token:
        headers[srv.TOKEN_HEADER] = instance.token
    connection = http.client.HTTPConnection("127.0.0.1", instance.port, timeout=15.0)
    try:
        connection.request("GET", path, headers=headers)
        response = connection.getresponse()
        body = response.read()
        return response.status, (json.loads(body) if body else None)
    finally:
        connection.close()


@pytest.fixture
def served(home):
    feed = Feed()
    instance = srv.PanoramaServer(routes.build_router(feed, instructions=instructions.InstructionReader(home=home)), poll_seconds=0.02)
    instance.start()
    yield instance
    feed.close()
    instance.stop()


def test_the_instruction_api_gives_one_side_and_needs_the_token(served):
    status, body = _get(served, "/api/instructions?side=win")
    assert status == 200 and body["side"] == "win" and [f["path"] for f in body["files"]][:2] == ["~/.claude/CLAUDE.md", "~/kb/INDEX.md"]
    assert _get(served, "/api/instructions?side=win", token=False)[0] == 401


@pytest.mark.parametrize("query, status, code", [
    ("side=wsl", 404, "not_viewable"),              # 这个服务没给 WSL 运行器
    ("side=elsewhere", 404, "not_viewable"),
    ("", 404, "not_viewable"),
    ("side=win&path=..%2F..%2Fsecret", 200, None),  # 页面指不了路径：多给的参数没人看
])
def test_the_instruction_api_takes_a_side_and_nothing_else(served, query, status, code):
    got, body = _get(served, f"/api/instructions?{query}")
    assert got == status and (code is None or body["error"] == code)


def test_without_a_reader_the_instruction_api_does_not_exist():
    feed = Feed()
    instance = srv.PanoramaServer(routes.build_router(feed), poll_seconds=0.02)
    instance.start()
    try:
        assert _get(instance, "/api/instructions?side=win")[0] == 404
    finally:
        feed.close()
        instance.stop()


# ───────────────────────── 页面 ─────────────────────────

PANEL_ENV = """
var asked = [];
function done(value, failed) {
  return {then: function (ok, err) { var h = failed ? err : ok; if (!h) return done(value, failed);
    try { return done(h(value), false); } catch (e) { return done(e, true); } }};
}
function fakeApi(replies) {
  return function (path) { asked.push(path); var r = replies[path]; return r === undefined ? done(new Error('gone'), true) : done(r, false); };
}
var box = document.getElementById('instructions'), handlers = {};
box.addEventListener = function (type, fn) { handlers[type] = fn; };
function press(sel, data) { handlers.click({target: {closest: function (s) { return s === sel ? {dataset: data || {}} : null; }}}); }
function type(text) { handlers.input({target: {id: 'instr-q', value: text}}); }
"""
SIDES = {"memory": {"sides": [{"id": "win", "title": "个人 · 这台机器"}, {"id": "wsl", "title": "公司 · WSL"}]}}


def _row(path, text, origin="user", **extra) -> dict:
    return {"path": path, "real": "", "origin": origin, "from": "", "line": 0, "depth": 0, "state": "ok", "title": path.rsplit("/", 1)[-1],
            "description": "", "paths": "", "headings": [], "bytes": len(text.encode("utf-8")), "lines": text.count("\n") + 1,
            "mtime": "2026-01-02 03:04", "text": text, "truncated": False, **extra}


WIN_FILES = [_row("~/.claude/CLAUDE.md", "# Mine\nreply in Chinese\n")]
WSL_FILES = [
    _row("~/.claude/CLAUDE.md", "# Team\n@~/kb/INDEX.md\n"),
    _row("~/kb/INDEX.md", "# Index\n## Indicator / 指示灯\nShow 🟢 AI-Base after each reply.\nno match here\nanother 🟢 line\n", "import",
         **{"from": "~/.claude/CLAUDE.md", "line": 2, "depth": 1, "headings": [{"line": 2, "text": "Indicator / 指示灯"}]}),
    _row("~/.claude/rules/secrets.md", "## Secrets\n<script>alert(1)</script>\n", "rule", real="~/repo/Rules/secrets.md", paths="src/**"),
    _row("~/kb/gone.md", "", "import", state="missing", **{"from": "~/.claude/CLAUDE.md", "line": 9, "depth": 1}),
]
REPLIES = {"/api/instructions?side=win": {"side": "win", "files": WIN_FILES, "truncated": False},
           "/api/instructions?side=wsl": {"side": "wsl", "files": WSL_FILES, "truncated": False}}


def _panel(engine, steps: str, *, replies=REPLIES, api: bool = True, graph=SIDES) -> dict:
    """只跑指令清单这一个模块。``steps`` 里用 ``p`` 操作面板，``press`` 点、``type`` 往搜索框里打字。"""
    strings = json.dumps(render.page_strings(), ensure_ascii=False)
    source = f"fakeApi({json.dumps(replies, ensure_ascii=False)})" if api else "null"
    return _evaluate(engine, FAKE_DOM + PANEL_ENV + render.bundle(("util.js", "viewer.js", "repair.js", "instructions.js")) + f"""
        var S = {strings}, G = {json.dumps(graph, ensure_ascii=False)};
        var p = instructions(G, S, {{}}, {source});
        {steps}
        var el = document.getElementById;
        return JSON.stringify({{asked: asked, hidden: box.hidden, frame: box.innerHTML, body: el('instr-body').innerHTML,
          count: el('instr-count').textContent, q: el('instr-q').value}});""")


def test_panel_asks_each_side_once_and_lists_every_file_with_where_it_comes_from(engine):
    out = _panel(engine, "p.open();")
    assert out["asked"] == ["/api/instructions?side=win", "/api/instructions?side=wsl"] and out["hidden"] is False
    body = out["body"]
    assert body.count("<section>") == 2 and body.index("个人 · 这台机器") < body.index("公司 · WSL")
    work = body[body.index("公司 · WSL"):]
    assert work.index("~/.claude/CLAUDE.md") < work.index("~/kb/INDEX.md") < work.index("~/.claude/rules/secrets.md")
    assert "全局指令" in work and "@ 引用 · 来自 ~/.claude/CLAUDE.md 第 2 行" in work and "规则目录" in work
    assert "实际位置：~/repo/Rules/secrets.md" in work and "只在这些路径下生效：src/**" in work
    assert "小节：Indicator / 指示灯" in work and "文件不存在" in work
    assert "指令清单" in out["frame"] and "<pre>" not in body                           # 没搜、没展开：不摆正文


def test_search_looks_through_the_text_and_says_which_file_and_line(engine):
    out = _panel(engine, "p.open(); type('🟢');")
    body = out["body"]
    assert "~/kb/INDEX.md" in body and "~/.claude/rules/secrets.md" not in body and "个人 · 这台机器" in body
    assert body.count('class="ln hit"') == 2 and "<i>3</i><span>Show <mark>🟢</mark> AI-Base after each reply.</span>" in body and "<i>5</i>" in body
    assert "no match here" not in body
    assert out["count"] == "2 处，1 个文件"
    nothing = _panel(engine, "p.open(); type('zebra-crossing');")
    assert "没有找到" in nothing["body"] and nothing["count"] == "0 处，0 个文件"
    assert "reply in <mark>Chinese</mark>" in _panel(engine, "p.open(); type('  CHINESE ');")["body"]      # 不分大小写，两头的空白不算


def test_a_file_can_be_opened_in_place_and_its_text_is_never_markup(engine):
    out = _panel(engine, "p.open(); press('[data-show]', {show: 'wsl:2'});")
    body = out["body"]
    assert "<i>1</i><span>## Secrets</span>" in body and "&lt;script&gt;alert(1)&lt;/script&gt;" in body and "<script" not in body
    assert "收起" in body and body.count("<pre>") == 1
    assert "<pre>" not in _panel(engine, "p.open(); press('[data-show]', {show: 'wsl:2'}); press('[data-show]', {show: 'wsl:2'});")["body"]


def test_a_side_that_does_not_answer_says_so_and_the_other_side_still_shows(engine):
    out = _panel(engine, "p.open();", replies={"/api/instructions?side=win": REPLIES["/api/instructions?side=win"]})
    assert "这一侧没有回话" in out["body"] and "reply in Chinese" not in out["body"] and "~/.claude/CLAUDE.md" in out["body"]


def test_an_offline_snapshot_has_no_service_to_ask(engine):
    out = _panel(engine, "p.open();", api=False)
    assert out["asked"] == [] and "要肥鱼开着才能读" in out["body"]


def test_an_open_panel_survives_a_redraw_without_asking_again_or_losing_the_search(engine):
    """来了新数据，图整个重画、面板换成新的一份：开着的面板接着用已经读到的内容和搜索词，搜索框不重建（正在打字）。"""
    steps = "p.open(); type('secrets'); var frame = box.innerHTML; var p2 = instructions(G, S, {}, fakeApi({})); type('team');"
    out = _panel(engine, steps)
    assert len(out["asked"]) == 2 and out["count"] == "1 处，1 个文件" and "# <mark>Team</mark>" in out["body"]
    closed = _panel(engine, "p.open(); press('[data-close]');")
    assert closed["hidden"] is True and closed["frame"] == ""
    assert len(_panel(engine, "p.open(); press('[data-close]'); p.open();")["asked"]) == 4       # 重新打开：重新读，看到的是此刻的文件


@pytest.mark.parametrize("language", ["zh", "en"])
def test_instruction_text_exists_in_both_languages(language):
    i18n.set_language(language)
    strings = render.page_strings()
    mine = [key for key in render.PAGE_KEYS if key.startswith("instr_")]
    assert len(mine) >= 20 and all(strings[key] and "panorama." not in strings[key] for key in mine)
