# -*- coding: utf-8 -*-
"""配置全景的设置表单（``page/form.js``）：按本机服务给的描述画六种通用控件，改了就按保存时机交出去，
服务的每一种回答（存上了、值已经变了、哪几项不对、忙、连接断了）都有对应的样子。

页面上还没有入口（路线图 M3 第 4 步才接上），所以这里直接在 Qt 自带的 JS 引擎里跑这个模块：
一个假的宿主元素记下事件监听，测试自己触发事件；``send`` 是假的，同步返回、记下每次交出去的改动。
表单的描述有两种来源：手写的（覆盖每一种控件和边角），和 Python 那边 ``settings_api.describe`` 真给的（两边对得上）。
"""
from __future__ import annotations

import json

import pytest

from pet import i18n
from pet import settings_table as st
from pet import work_briefing as wb
from pet.panorama import render
from pet.panorama import settings_api as api
from tests.test_panorama_page import FAKE_DOM, _evaluate


@pytest.fixture(scope="module")
def engine():
    from PySide6.QtQml import QJSEngine
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])                # 不能是 QCoreApplication，见 test_panorama_page 的同名夹具
    js = QJSEngine()
    yield js
    del js, app

#: 假的宿主元素和事件；``send`` 按 ``replies`` 依次回答（没有了 = 连接断了；``"hang"`` = 一直不回）
HARNESS = """
var listeners = {}, sent = [];
var host = {innerHTML: '', addEventListener: function (t, fn) { listeners[t] = fn; },
  querySelector: function () { return null; }, querySelectorAll: function () { return []; }};
function done(value, failed) {
  return {then: function (ok, err) {
    var handler = failed ? err : ok;
    if (!handler) return done(value, failed);
    try { return done(handler(value), false); } catch (e) { return done(e, true); }
  }};
}
function sender(replies) {
  return function (changes, base) {
    sent.push({changes: changes, base: base});
    var r = replies.shift();
    if (r === 'hang') return {then: function () { return this; }};
    return r === undefined ? done(new Error('gone'), true) : done(r, false);
  };
}
function target(data, value, checked) {
  var t = {dataset: data, value: value === undefined ? '' : value, checked: !!checked};
  t.closest = function (sel) {
    var m = sel.match(/^\\[data-([a-z-]+)\\]$/);
    if (!m) return null;
    var key = m[1].replace(/-([a-z])/g, function (_, c) { return c.toUpperCase(); });
    return key in t.dataset ? t : null;
  };
  return t;
}
function fire(type, data, value, checked) { listeners[type]({type: type, target: target(data, value, checked), preventDefault: function () {}}); }
"""

REPORT = "return JSON.stringify({html: host.innerHTML, sent: sent, state: f.state()});"


def _desc(**changes) -> dict:
    """一份手写的描述：六种控件各一项，外加一项依赖开关的、一项收在「高级」里的。"""
    def row(sid, control, value, **extra):
        return {"id": sid, "control": control, "title": f"T:{sid}", "hint": f"H:{sid}", "value": value, "default": value,
                "choices": [], "commit": "on_finish" if control in ("text", "long_text") else "immediate",
                "disclosure": "primary", "depends_on": "", "builtin": None, **extra}

    desc = {"group": "demo", "title": "Demo", "zone": "work", "available": True, "unavailable": "", "version": "v1", "settings": [
        row("on", "toggle", False),
        row("level", "choice", "high", choices=["low", "high"]),
        row("time", "choice_or_text", "09:00", choices=["09:00", "10:00"]),
        row("count", "number", 3),
        row("name", "text", "abc"),
        row("prompt", "long_text", "", builtin="BUILTIN TEXT", disclosure="advanced"),
        row("rules", "long_text", "old rules", depends_on="on"),
    ]}
    desc.update(changes)
    return desc


def _ok(desc: dict, **values) -> dict:
    """服务对一次成功写入的回答：新的描述 + 真的变了的那几项。"""
    body = json.loads(json.dumps(desc))
    body["version"] = "v2"
    for row in body["settings"]:
        if row["id"] in values:
            row["value"] = values[row["id"]]
    body["changed"] = list(values)
    return {"status": 200, "body": body}


def _run(engine, desc: dict, replies: list, steps: str, *, language: str = "zh") -> dict:
    i18n.set_language(language)
    strings = json.dumps(render.page_strings(), ensure_ascii=False)
    return _evaluate(engine, FAKE_DOM + HARNESS + render.bundle(("util.js", "form.js")) + f"""
        var f = settingsForm(host, {strings}, sender({json.dumps(replies, ensure_ascii=False)}), {{}});
        f.show({json.dumps(desc, ensure_ascii=False)});
        {steps}
        {REPORT}""")


@pytest.fixture(autouse=True)
def _chinese():
    i18n.set_language("zh")
    yield
    i18n.set_language("zh")


# ───────────────────────── 画 ─────────────────────────

def test_every_setting_is_drawn_with_its_title_hint_and_value_in_order(engine):
    out = _run(engine, _desc(), [], "")
    html = out["html"]
    for sid in ("on", "level", "time", "count", "name", "rules"):
        assert f'data-row="{sid}"' in html and f"T:{sid}" in html and f"H:{sid}" in html
    assert html.index('data-row="on"') < html.index('data-row="level"') < html.index('data-row="rules"')
    assert 'role="switch"' in html and 'value="high" selected' in html and 'value="3"' in html and 'value="abc"' in html
    assert ">old rules</textarea>" in html
    assert 'data-row="prompt"' not in html and "高级（1）" in html               # 「高级」默认收着，说有几项


def test_the_advanced_section_opens_and_shows_the_builtin_text_when_the_value_is_empty(engine):
    html = _run(engine, _desc(), [], "fire('click', {advanced: ''});")["html"]
    assert 'data-row="prompt"' in html and ">BUILTIN TEXT</textarea>" in html and "正在用内置的" in html
    assert 'data-builtin="prompt"' in html


def test_labels_point_at_their_controls_and_the_status_line_is_announced(engine):
    html = _run(engine, _desc(), [], "")["html"]
    assert '<label for="f-demo-time"' in html and 'id="f-demo-time"' in html
    assert 'role="status"' in html and 'aria-live="polite"' in html


def test_text_from_the_service_is_escaped_everywhere(engine):
    desc = _desc()
    desc["settings"][0].update(title="<b>t</b>", hint="<img src=x onerror=1>")
    desc["settings"][1].update(choices=["<x>", "high"], value="high")
    desc["settings"][4]["value"] = '"><script>1</script>'
    html = _run(engine, desc, [], "")["html"]
    assert "<b>t" not in html and "<img" not in html and "<script>" not in html and 'value="<x>"' not in html
    assert "&lt;b&gt;t&lt;/b&gt;" in html and "&quot;&gt;&lt;script&gt;" in html


# ───────────────────────── 开关和下拉：一动就存 ─────────────────────────

def test_a_toggle_is_sent_at_once_with_the_version_and_the_reply_is_shown(engine):
    desc = _desc()
    out = _run(engine, desc, [_ok(desc, on=True)], "fire('change', {set: 'on'}, '', true);")
    assert out["sent"] == [{"changes": {"on": True}, "base": "v1"}]
    assert out["state"]["version"] == "v2" and "已保存" in out["html"] and 'data-set="on" checked' in out["html"]


def test_a_choice_is_sent_as_its_value(engine):
    desc = _desc()
    out = _run(engine, desc, [_ok(desc, level="low")], "fire('change', {set: 'level'}, 'low');")
    assert out["sent"][0]["changes"] == {"level": "low"} and 'value="low" selected' in out["html"]


def test_choosing_custom_opens_a_text_box_and_only_its_value_is_sent(engine):
    desc = _desc()
    out = _run(engine, desc, [_ok(desc, time="07:05")], """
        fire('change', {set: 'time'}, '__custom__');
        var opened = host.innerHTML;
        fire('change', {custom: 'time'}, '  07:05 ');""")
    assert out["sent"] == [{"changes": {"time": "07:05"}, "base": "v1"}]
    assert 'data-custom="time"' in out["html"] and 'value="07:05"' in out["html"]


def test_a_value_outside_the_choices_shows_up_in_the_custom_box(engine):
    html = _run(engine, _desc(), [], "")["html"]
    assert 'data-custom="time"' not in html                              # 09:00 在可选值里：不开自填框
    desc = _desc()
    desc["settings"][2]["value"] = "07:45"
    html = _run(engine, desc, [], "")["html"]
    assert 'value="__custom__" selected' in html and 'data-custom="time"' in html and 'value="07:45"' in html


def test_a_number_is_sent_as_a_number_and_a_non_number_is_not_sent(engine):
    desc = _desc()
    out = _run(engine, desc, [_ok(desc, count=5)], "fire('change', {set: 'count'}, '5'); fire('change', {set: 'count'}, 'abc');")
    assert out["sent"] == [{"changes": {"count": 5}, "base": "v1"}]
    assert out["state"]["errors"] == {"count": "type"} and "类型不对" in out["html"]


def _bounded(**extra) -> dict:
    desc = _desc()
    desc["settings"][3].update({"min": 5, "max": 240, "unit": "分钟", **extra})
    return desc


def test_a_number_with_bounds_shows_them_and_its_unit(engine):
    html = _run(engine, _bounded(), [], "")["html"]
    assert 'min="5"' in html and 'max="240"' in html and 'step="1"' in html and ">分钟<" in html
    plain = _run(engine, _desc(), [], "")["html"]
    assert 'min="' not in plain and 'class="funit"' not in plain              # 没声明的不画


def test_a_number_outside_its_bounds_is_not_sent_and_the_row_says_the_range(engine):
    desc = _bounded()
    out = _run(engine, desc, [_ok(desc, count=30)], """
        fire('change', {set: 'count'}, '3'); fire('change', {set: 'count'}, '241'); fire('change', {set: 'count'}, '7.5');
        fire('change', {set: 'count'}, '30');""")
    assert out["sent"] == [{"changes": {"count": 30}, "base": "v1"}]
    assert out["state"]["errors"] == {}
    bad = _run(engine, desc, [], "fire('change', {set: 'count'}, '3');")
    assert bad["state"]["errors"] == {"count": "out_of_range"} and "5" in bad["html"] and "240" in bad["html"]
    assert "{min}" not in bad["html"]


def test_the_service_naming_a_number_out_of_range_shows_the_range(engine):
    desc = _bounded()
    out = _run(engine, desc, [{"status": 422, "body": {"error": "invalid", "errors": [{"id": "count", "code": "out_of_range"}]}}],
               "fire('change', {set: 'count'}, '30');")
    assert out["state"]["errors"] == {"count": "out_of_range"} and "240" in out["html"]


# ───────────────────────── 文本：等用户点保存 ─────────────────────────

def test_typing_in_text_does_not_send_marks_it_unsaved_and_save_sends_it(engine):
    desc = _desc()
    desc["settings"][0]["value"] = True                                   # rules 依赖这个开关
    out = _run(engine, desc, [_ok(desc, rules="new rules")], """
        fire('input', {draft: 'rules'}, 'new rules  ');
        var before = sent.length, dirty = f.state().dirty;
        fire('click', {save: 'rules'});
        sent.push({before: before, dirty: dirty});""")
    assert out["sent"][-1] == {"before": 0, "dirty": ["rules"]}
    assert out["sent"][0] == {"changes": {"rules": "new rules"}, "base": "v1"}
    assert out["state"]["dirty"] == [] and ">new rules</textarea>" in out["html"]


def test_revert_drops_an_unsaved_edit(engine):
    out = _run(engine, _desc(), [], "fire('input', {draft: 'name'}, 'typed'); fire('click', {revert: 'name'});")
    assert out["sent"] == [] and out["state"]["dirty"] == [] and 'value="abc"' in out["html"]


def test_saving_the_builtin_text_unchanged_stores_empty_and_restore_puts_the_builtin_back(engine):
    desc = _desc()
    desc["settings"][5]["value"] = "my own prompt"
    out = _run(engine, desc, [_ok(desc, prompt="")], """
        fire('click', {advanced: ''});
        fire('click', {builtin: 'prompt'});
        fire('click', {save: 'prompt'});""")
    assert out["sent"] == [{"changes": {"prompt": ""}, "base": "v1"}]
    plain = _run(engine, _desc(), [], "fire('click', {advanced: ''}); fire('input', {draft: 'prompt'}, ' BUILTIN TEXT\\n');")
    assert plain["state"]["dirty"] == []                                  # 内置文字原样：不算改过


def test_unsaved_text_survives_a_save_of_another_setting(engine):
    desc = _desc()
    out = _run(engine, desc, [_ok(desc, on=True)], "fire('input', {draft: 'name'}, 'half typed'); fire('change', {set: 'on'}, '', true);")
    assert out["state"]["dirty"] == ["name"] and 'value="half typed"' in out["html"]


# ───────────────────────── 服务说不 ─────────────────────────

def test_an_invalid_reply_marks_the_fields_and_keeps_what_was_typed(engine):
    reply = {"status": 422, "body": {"error": "invalid", "errors": [{"id": "name", "code": "rejected"}]}}
    out = _run(engine, _desc(), [reply], "fire('input', {draft: 'name'}, 'bad name'); fire('click', {save: 'name'});")
    assert out["state"]["errors"] == {"name": "rejected"} and out["state"]["dirty"] == ["name"]
    assert "肥鱼不认这个值" in out["html"] and 'value="bad name"' in out["html"] and "没存上" in out["html"]


def test_an_invalid_toggle_goes_back_to_what_is_stored(engine):
    reply = {"status": 422, "body": {"error": "invalid", "errors": [{"id": "on", "code": "type"}]}}
    out = _run(engine, _desc(), [reply], "fire('change', {set: 'on'}, '', true);")
    assert 'data-set="on" checked' not in out["html"] and out["state"]["errors"] == {"on": "type"}


def test_a_stale_reply_takes_the_current_values_and_keeps_unsaved_text(engine):
    current = _desc(version="v9")
    current["settings"][1]["value"] = "low"
    reply = {"status": 409, "body": {"error": "stale", "current": current}}
    out = _run(engine, _desc(), [reply], "fire('input', {draft: 'name'}, 'mine'); fire('click', {save: 'name'});")
    assert out["state"]["version"] == "v9" and 'value="low" selected' in out["html"] and "值已经变了" in out["html"]
    assert out["state"]["dirty"] == ["name"]


@pytest.mark.parametrize("reply, words", [
    ({"status": 503, "body": {"error": "busy"}}, "肥鱼忙"),
    ({"status": 409, "body": {"error": "unavailable"}}, "用不了"),
    ({"status": 500, "body": {"error": "save_failed"}}, "没存上"),
    (None, "连接断了"),
])
def test_other_refusals_say_what_happened_and_change_nothing(engine, reply, words):
    out = _run(engine, _desc(), [reply] if reply else [], "fire('change', {set: 'on'}, '', true);")
    assert words in out["html"] and out["state"]["version"] == "v1" and 'data-set="on" checked' not in out["html"]


# ───────────────────────── 不能改的时候 ─────────────────────────

def test_while_a_save_is_on_its_way_everything_is_disabled_and_nothing_else_is_sent(engine):
    out = _run(engine, _desc(), ["hang"], "fire('change', {set: 'on'}, '', true); fire('change', {set: 'level'}, 'low');")
    assert len(out["sent"]) == 1 and "保存中" in out["html"] and out["html"].count(" disabled") >= 7


def test_a_group_that_cannot_work_here_says_why_and_offers_nothing_to_change(engine):
    out = _run(engine, _desc(available=False, unavailable="这台机器没有 WSL"), [], "fire('change', {set: 'on'}, '', true);")
    assert out["sent"] == [] and "这台机器没有 WSL" in out["html"] and out["html"].count(" disabled") >= 6


def test_a_setting_that_depends_on_a_switch_is_disabled_while_the_switch_is_off(engine):
    off = _run(engine, _desc(), [], "fire('input', {draft: 'rules'}, 'x'); fire('click', {save: 'rules'});")
    assert off["sent"] == [] and 'data-draft="rules" disabled' in off["html"]
    desc = _desc()
    desc["settings"][0]["value"] = True
    assert 'data-draft="rules" disabled' not in _run(engine, desc, [], "")["html"]


# ───────────────────────── 和 Python 那边对得上 ─────────────────────────

@pytest.mark.parametrize("language", ["zh", "en"])
def test_the_real_description_of_the_work_briefing_draws_every_setting(engine, monkeypatch, language):
    monkeypatch.setattr(st.claude_hooks, "wsl_exe", lambda: "wsl.exe")
    i18n.set_language(language)
    desc = api.describe(st.group("work_briefing"), wb.normalize({"time": "07:05", "model": "claude-sonnet-5-5"}))
    out = _run(engine, desc, [], "fire('click', {advanced: ''});", language=language)
    html = out["html"]
    for row in desc["settings"]:
        assert f'data-row="{row["id"]}"' in html, row["id"]
    assert html.count('role="switch"') == 9                               # 开关、只在工作日、7 个来源（#94 加了「当前 Sprint」）
    assert 'data-custom="time"' in html and 'value="07:05"' in html and 'data-custom="model"' in html
    assert html.count('data-builtin="') == 2                              # 两种语言的提示词
    assert "panorama." not in html


@pytest.mark.parametrize("language", ["zh", "en"])
def test_the_real_description_of_slack_watch_draws_every_setting(engine, monkeypatch, language):
    from pet import slack_watch as sw

    monkeypatch.setattr(st.claude_hooks, "wsl_exe", lambda: "wsl.exe")
    i18n.set_language(language)
    desc = api.describe(st.group("slack_watch"), {"interval_minutes": 30, "model": "claude-haiku-5-5"})
    out = _run(engine, desc, [], "fire('click', {advanced: ''});", language=language)
    html = out["html"]
    for row in desc["settings"]:
        assert f'data-row="{row["id"]}"' in html, row["id"]
    assert html.count('role="switch"') == 1 and 'value="30"' in html and 'data-custom="model"' in html
    assert f'max="{sw.INTERVAL_RANGE[1]}"' in html and html.count('class="funit"') == 2
    assert html.count('data-builtin="') == 1 and "settings." not in html.replace("data-", "")


@pytest.mark.parametrize("language", ["zh", "en"])
def test_the_real_description_of_work_notes_draws_every_setting(engine, monkeypatch, language):
    monkeypatch.setattr(st.claude_hooks, "wsl_exe", lambda: "wsl.exe")
    i18n.set_language(language)
    desc = api.describe(st.group("work_notes"), {"repo_dir": r"D:\notes", "model": "claude-haiku-5-5"})
    out = _run(engine, desc, [], "fire('click', {advanced: ''});", language=language)
    html = out["html"]
    for row in desc["settings"]:
        assert f'data-row="{row["id"]}"' in html, row["id"]
    assert html.count('role="switch"') == 1 and 'value="D:\\notes"' in html and 'data-custom="model"' in html
    assert html.count('data-builtin="') == 2                              # 两种语言的提示词
    assert "settings." not in html.replace("data-", "") and "notes.settings" not in html


@pytest.mark.parametrize("language, follow, medium", [("zh", "跟 AI 对话一致", "中 · medium"), ("en", "Same as AI chat", "Medium · medium")])
def test_the_real_description_of_personal_shows_choice_labels(engine, language, follow, medium):
    i18n.set_language(language)
    desc = api.describe(st.group("personal"), {"time": "07:05"})
    rows = {r["id"]: r for r in desc["settings"]}
    assert len(rows["effort"]["labels"]) == len(rows["effort"]["choices"]) and rows["time"]["labels"] == []
    out = _run(engine, desc, [], "", language=language)
    html = out["html"]
    for row in desc["settings"]:
        assert f'data-row="{row["id"]}"' in html, row["id"]
    assert f'<option value="" selected>{follow}</option>' in html               # 模型、effort 默认都跟着聊天
    assert html.count(f'>{follow}</option>') == 2 and f'<option value="medium">{medium}</option>' in html
    assert '<option value="claude-haiku-5-5">claude-haiku-5-5</option>' in html  # 没写文字的选项照原样
    assert 'data-custom="time"' in html and 'value="07:05"' in html
    assert "personal.settings" not in html


# ───────────────────────── 一行一个的列表（会话记忆蒸馏的公司目录） ─────────────────────────

def _lines_desc() -> dict:
    desc = _desc()
    desc["settings"].append({"id": "roots", "control": "lines", "title": "T:roots", "hint": "H:roots", "value": ["/corp/a", "/corp/b"],
                             "default": ["/corp/a"], "choices": [], "commit": "on_finish", "disclosure": "primary",
                             "depends_on": "", "builtin": None})
    return desc


def test_a_list_is_drawn_one_item_per_line_and_saved_as_a_list(engine):
    first = _run(engine, _lines_desc(), [], "")["html"]
    assert 'data-row="roots"' in first and ">/corp/a\n/corp/b</textarea>" in first and 'data-save="roots"' in first
    desc = _lines_desc()
    out = _run(engine, desc, [_ok(desc, roots=["/only", "/two"])], """
        fire('input', {draft: 'roots'}, ' /only \\n\\n /two\\n');
        var dirty = f.state().dirty;
        fire('click', {save: 'roots'});
        sent.push({dirty: dirty});""")
    assert out["sent"][-1] == {"dirty": ["roots"]}
    assert out["sent"][0] == {"changes": {"roots": ["/only", "/two"]}, "base": "v1"}, "去掉首尾空白和空行"
    assert out["state"]["dirty"] == [] and ">/only\n/two</textarea>" in out["html"]


def test_a_list_typed_back_to_the_same_lines_is_not_unsaved(engine):
    out = _run(engine, _lines_desc(), [], "fire('input', {draft: 'roots'}, '/corp/a  \\n  /corp/b\\n\\n');")
    assert out["state"]["dirty"] == [] and out["sent"] == []


@pytest.mark.parametrize("language", ["zh", "en"])
@pytest.mark.parametrize("group_id", ["distill_personal", "distill_work"])
def test_the_real_description_of_memory_distill_draws_every_setting(engine, monkeypatch, language, group_id):
    from pet import claude_hooks

    monkeypatch.setattr(claude_hooks, "wsl_exe", lambda: "wsl.exe")
    i18n.set_language(language)
    desc = api.describe(st.group(group_id), {"work_roots": ["/corp/a", "/corp/b"], "daily_at": "07:05"})
    assert desc["available"] is True
    out = _run(engine, desc, [], "fire('click', {advanced: ''});", language=language)
    html = out["html"]
    for row in desc["settings"]:
        assert f'data-row="{row["id"]}"' in html and row["title"] and row["hint"], row["id"]
    assert "distill.settings" not in html and "settings.distill_" not in html and "settings.unit" not in html
    if group_id == "distill_personal":
        assert ">/corp/a\n/corp/b</textarea>" in html and 'data-custom="daily_at"' in html
        assert 'max="3650"' in html and ("天" if language == "zh" else "days") in html
        assert html.count("{candidates}") >= 2, "两份内置提示词都摆出来"
    else:
        assert '<option value="sonnet" selected>sonnet</option>' in html

def test_every_form_string_exists_in_both_languages():
    keys = [key for key in render.PAGE_KEYS if key.startswith("form_")]
    assert len(keys) >= 15
    for language in ("zh", "en"):
        table = i18n.table(language)
        assert [key for key in keys if not str(table.get(f"panorama.ui.{key}") or "").strip()] == []


def test_an_integer_choice_is_sent_back_as_a_number(engine):
    """下拉的值可以是整数（详情卡文字大小 85 / 100 / 115 / 130）：<option> 的值是字串，交回去得换回原来的类型。"""
    desc = _desc()
    desc["settings"].append({"id": "size", "control": "choice", "title": "T:size", "hint": "", "value": 100, "default": 100,
                             "choices": [85, 100, 115, 130], "labels": ["small", "", "large", ""], "commit": "immediate",
                             "disclosure": "primary", "depends_on": "", "builtin": None})
    out = _run(engine, desc, [_ok(desc, size=115)], "fire('change', {set: 'size'}, '115');")
    assert out["sent"][0]["changes"] == {"size": 115}
    assert 'value="115" selected' in out["html"] and ">small · 85<" in out["html"] and ">100<" in out["html"]



# ───────────────────────── 一项旁边的动作按钮（试听，2026-11-21） ─────────────────────────

ACT_HARNESS = """
var acted = [];
function actor(replies) {
  return function (name, body) {
    acted.push({name: name, body: body});
    var r = replies.shift();
    return r === undefined ? done(new Error('gone'), true) : done(r, false);
  };
}
"""


def _run_act(engine, desc: dict, replies: list, steps: str, *, with_act: bool = True) -> dict:
    i18n.set_language("zh")
    strings = json.dumps(render.page_strings(), ensure_ascii=False)
    actor = f"actor({json.dumps(replies)})" if with_act else "undefined"
    return _evaluate(engine, FAKE_DOM + HARNESS + ACT_HARNESS + render.bundle(("util.js", "form.js")) + f"""
        var f = settingsForm(host, {strings}, sender([]), {{}}, {actor});
        f.show({json.dumps(desc, ensure_ascii=False)});
        {steps}
        return JSON.stringify({{html: host.innerHTML, acted: acted, sent: sent}});""")


def _desc_with_action() -> dict:
    desc = _desc()
    for row in desc["settings"]:
        row["action"] = "preview_sound" if row["id"] == "time" else ""
    return desc


def test_a_setting_with_an_action_gets_a_button_and_the_others_do_not(engine):
    html = _run_act(engine, _desc_with_action(), [], "")["html"]
    assert html.count("data-act=") == 1 and 'data-act="time"' in html and ">试听<" in html
    assert 'data-act=' not in _run_act(engine, _desc_with_action(), [], "", with_act=False)["html"], "没有 act 就不画动作按钮"
    assert 'data-act=' not in _run(engine, _desc(), [], "")["html"]


def test_clicking_the_action_sends_the_groups_id_and_the_shown_value_and_reports_the_outcome(engine):
    desc = _desc_with_action()
    out = _run_act(engine, desc, [{"status": 200, "body": {"state": "played"}}], "fire('click', {act: 'time'});")
    assert out["acted"] == [{"name": "preview_sound", "body": {"group": "demo", "id": "time", "value": "09:00"}}]
    assert out["sent"] == [] and "放过了" in out["html"] and 'fstatus ok' in out["html"]
    missing = _run_act(engine, desc, [{"status": 200, "body": {"state": "missing"}}], "fire('click', {act: 'time'});")["html"]
    assert "找不到这个音频文件" in missing and 'fstatus bad' in missing
    failed = _run_act(engine, desc, [{"status": 400, "body": {"error": "bad_setting"}}], "fire('click', {act: 'time'});")["html"]
    assert "没放出来" in failed
    lost = _run_act(engine, desc, [], "fire('click', {act: 'time'});")["html"]
    assert "连接" in lost or "断" in lost or "连不上" in lost


def test_the_action_button_is_disabled_and_inert_while_its_setting_is_locked(engine):
    desc = _desc_with_action()
    for row in desc["settings"]:
        if row["id"] == "time":
            row["depends_on"] = "on"            # 开关 on 是关着的
    out = _run_act(engine, desc, [{"status": 200, "body": {"state": "played"}}], "fire('click', {act: 'time'});")
    assert 'data-act="time" disabled' in out["html"] and out["acted"] == []


def test_an_action_that_brings_back_a_value_saves_it_like_any_other_change(engine):
    """「选图片…」：肥鱼弹系统对话框，挑好了把值带回来，页面照常存。文字按动作名取。"""
    desc = _desc()
    for row in desc["settings"]:
        if row["id"] == "level":
            row.update(action="pick_island_icon", more_actions=["open_island_icons"], plain=True, labels=["低", "高"])
    html = _run_act(engine, desc, [], "")["html"]
    assert html.count("data-act=") == 2 and ">选图片…<" in html and ">打开文件夹<" in html
    assert ">高<" in html and "高 · high" not in html, "plain：选项上只写文字，不带值"
    click = "fire('click', {act: 'level', name: 'pick_island_icon'});"
    out = _run_act(engine, desc, [{"status": 200, "body": {"state": "picked", "value": "low"}}], click)
    assert out["acted"][0]["name"] == "pick_island_icon" and out["sent"] == [{"changes": {"level": "low"}, "base": "v1"}]
    for state, words in (("cancelled", "没有选"), ("unusable", "不是肥鱼读得了的图片"), ("busy", "已经开着")):
        out = _run_act(engine, desc, [{"status": 200, "body": {"state": state}}], click)
        assert out["sent"] == [] and words in out["html"], state
    out = _run_act(engine, desc, [{"status": 200, "body": {"state": "opened"}}], "fire('click', {act: 'level', name: 'open_island_icons'});")
    assert out["acted"][0]["name"] == "open_island_icons" and out["sent"] == [] and "fstatus ok" in out["html"]
    assert _run_act(engine, desc, [], "fire('click', {act: 'level', name: 'repair_hooks'});")["acted"] == [], "只认这一项声明了的动作"


def test_a_switch_that_is_off_greys_everything_behind_it_not_just_the_next_one(engine):
    desc = _desc()
    rows = {row["id"]: row for row in desc["settings"]}
    rows["on"]["value"] = False
    desc["settings"].append({**rows["on"], "id": "inner", "value": True, "depends_on": "on"})
    rows["count"]["depends_on"] = "inner"
    html = _run(engine, desc, [], "")["html"]
    assert 'data-set="count" value="3" disabled' in html


# ───────────────────────── 这个功能怎么运作 ─────────────────────────

def test_a_group_can_carry_an_explanation_that_stays_folded_until_asked(engine):
    """说明默认收着，点一下展开；存一项（整张重画）之后还开着。只认 <b> 和 <br>，别的照样转义。"""
    help_text = "<b>流程</b><br>1. 读 & 写 <img src=x onerror=1>"
    desc = {**_desc(), "help": help_text}
    folded = _run(engine, desc, [], "")["html"]
    assert "这个功能怎么运作" in folded and 'data-help="" aria-expanded="false"' in folded and "流程" not in folded.replace("流程图", "")
    opened = _run(engine, desc, [], "fire('click', {help: ''});")["html"]
    assert 'aria-expanded="true"' in opened
    assert "<b>流程</b><br>1. 读 &amp; 写 &lt;img src=x onerror=1&gt;" in opened
    saved = _run(engine, desc, [{"status": 200, "body": {**desc, "version": "v2"}}], "fire('click', {help: ''}); fire('change', {set: 'on'}, '', true);")["html"]
    assert "<b>流程</b>" in saved and "已保存" in saved
    assert "data-help" not in _run(engine, _desc(), [], "")["html"], "没有说明的组不出这一行"


@pytest.mark.parametrize("language, words", [("zh", ("只读", "Claude")), ("en", ("read-only", "Claude"))])
def test_the_briefing_groups_explain_how_they_work(language, words):
    """这几段原来只在 Qt 设置窗口里；窗口那边删了，网页上就必须有。"""
    i18n.set_language(language)
    for group_id in ("work_briefing", "slack_watch", "work_notes", "personal"):
        text = api.describe(st.group(group_id), None)["help"]
        assert all(word in text for word in words), group_id
        assert "简报窗口" not in text and "briefing window" not in text, "Qt 的简报窗口 2026-11-21 就删了"
    for group_id in ("distill_personal", "distill_work"):
        assert "<b>" in api.describe(st.group(group_id), None)["help"]
    assert api.describe(st.group("general"), None)["help"] == ""
