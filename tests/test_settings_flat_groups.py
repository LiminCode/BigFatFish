# -*- coding: utf-8 -*-
"""平铺的设置组（2026-12-20）：一组设置的每一项就是 config.json 的一个顶层键，不是某个键下的字典。

设置窗口里余下的域（语音、常规、通知……）几乎全是顶层平铺键；要把它们搬到配置全景，设置表得会读写这种组，
而不是先给每个功能做一次配置迁移。这里守四件事：

1. 表会读写平铺的组——凑成字典读、只动改了的那几个顶层键写，别的顶层键一个字不碰；
2. 语音报时、节日提醒两组的声明：哪几项、什么控件、范围和可选值来自功能自己；
3. 写入校验：时间点写错、次数超范围、清空会被退回默认的，都点名拒掉；
4. 经 ``settings_api`` 用真的 ``Config`` 写一遍：落盘、版本、别的进程刚存的键不被盖掉、存不上就退回。
"""
from __future__ import annotations

import json

import pytest

from pet import festival_settings as fs
from pet import i18n
from pet import settings_audit
from pet import settings_table as st
from pet import voice_chime as vc
from pet.config import Config
from pet.panorama import settings_api as api

CHIME_KEYS = ["voice_chime_enabled", "voice_chime_schedule", "voice_chime_custom_times", "voice_chime_show_bubble",
              "voice_chime_show_quote", "voice_chime_builtin_quotes_zh", "voice_chime_custom_quotes_zh",
              "voice_chime_builtin_quotes_en", "voice_chime_custom_quotes_en"]
FESTIVAL_KEYS = ["festival_reminder_enabled", "festival_reminder_cn", "festival_reminder_solar_terms", "festival_reminder_west",
                 "festival_reminder_speak", "festival_reminder_mode", "festival_reminder_count", "festival_reminder_times",
                 "festival_reminder_show_quote", "festival_custom_quotes_cn", "festival_custom_quotes_west"]


@pytest.fixture(autouse=True)
def _language():
    i18n.set_language("zh")
    yield
    i18n.set_language("zh")


class _Bag:
    """最小的配置：只有 get / set，记下动过哪些键。"""

    def __init__(self, **data):
        self.data, self.touched = dict(data), []

    def get(self, key, default=None):
        return self.data.get(key, default)

    def set(self, key, value):
        self.touched.append(key)
        self.data[key] = value


# ───────────────────────── 1. 表会读写平铺的组 ─────────────────────────

def test_a_flat_group_reads_its_top_level_keys_as_one_dictionary():
    group = st.group("voice_chime")
    assert group.flat and group.config_key == ""
    bag = _Bag(voice_chime_enabled=True, voice_chime_schedule="every_30", always_on_top=True, tts={"provider": "minimax"})
    raw = st.stored(group, bag)
    assert raw["voice_chime_enabled"] is True and raw["voice_chime_schedule"] == "every_30"
    assert set(raw) == set(CHIME_KEYS), "只取这一组自己的键，别的顶层键不进来"
    assert st.values(group, raw)["voice_chime_schedule"] == "every_30"


def test_a_flat_group_writes_only_the_keys_it_is_told_to():
    group = st.group("voice_chime")
    bag = _Bag(voice_chime_custom_times="8:30,  12:00", always_on_top=True)
    new, errors = st.check_changes(group, st.stored(group, bag), {"voice_chime_enabled": True})
    assert errors == []
    st.store(group, bag, new, ["voice_chime_enabled"])
    assert bag.touched == ["voice_chime_enabled"] and bag.data["voice_chime_enabled"] is True
    assert bag.data["voice_chime_custom_times"] == "8:30,  12:00", "没改的那一项照原样留着，不顺手规范化"
    assert bag.data["always_on_top"] is True


def test_a_nested_group_still_reads_and_writes_its_one_key():
    group = st.group("work_briefing")
    bag = _Bag(work_briefing={"time": "09:30"})
    assert not group.flat and st.stored(group, bag) == {"time": "09:30"}
    st.store(group, bag, {"time": "10:00"}, ["time"])
    assert bag.touched == ["work_briefing"] and bag.data["work_briefing"] == {"time": "10:00"}


def test_validate_knows_what_a_flat_group_must_look_like():
    group = st.group("voice_chime")

    def variant(**changes):
        return st.Group(**{**{f: getattr(group, f) for f in group.__dataclass_fields__}, **changes})

    st.validate((group,))
    with pytest.raises(ValueError, match="flat"):
        st.validate((variant(config_key="voice_chime"),))                   # 平铺的组没有「那一个键」
    with pytest.raises(ValueError, match="flat"):
        st.validate((variant(flat=False),))                                 # 不平铺却没写存在哪个键下
    assert st.group_for_config_key("") == "", "平铺的组不靠配置键找，功能磁贴自己写明是哪一组"


def test_no_top_level_key_is_editable_in_two_groups():
    """一项设置只有一个编辑入口：平铺的组各管各的顶层键，也不和别的组存的那个键撞。"""
    flat = [g for g in st.GROUPS if g.flat]
    owned = [key for g in flat for key in g.normalize({})]
    assert len(owned) == len(set(owned))
    assert not set(owned) & {g.config_key for g in st.GROUPS if not g.flat}


def test_every_flat_key_is_a_real_config_key_with_the_same_default(tmp_path):
    """表里的默认值就是配置的默认值；键不在 ``Config`` 的白名单里的话，页面存得进、下次启动读不回。"""
    config = Config(tmp_path)
    for group in (g for g in st.GROUPS if g.flat):
        for key, default in group.normalize({}).items():
            assert key in config.data, f"{group.id}.{key} 不是配置里的键"
            assert config.data[key] == default, f"{group.id}.{key}: 表里默认 {default!r}，配置默认 {config.data[key]!r}"
        assert st.values(group, st.stored(group, config)) == st.defaults(group)


# ───────────────────────── 2. 两组的声明 ─────────────────────────

def test_voice_chime_is_declared_from_the_features_own_tables():
    group = st.group("voice_chime")
    assert (group.domain, group.zone, group.title_key) == ("voice", "personal", "settings.dlg.spoken_time")
    assert group.normalize is vc.normalize_settings and group.available is None
    by_id = {s.id: s for s in group.settings}
    assert list(by_id) == CHIME_KEYS
    assert by_id["voice_chime_enabled"].control == "toggle" and by_id["voice_chime_enabled"].action == "preview_chime"
    schedule = by_id["voice_chime_schedule"]
    assert schedule.control == "choice" and schedule.choices == vc.SCHEDULE_KEYS
    assert dict(schedule.labels) == {key: f"settings.voice.schedule_{key}" for key in vc.SCHEDULE_KEYS}
    assert by_id["voice_chime_custom_times"].control == "text"
    for language in ("zh", "en"):
        builtin = by_id[f"voice_chime_builtin_quotes_{language}"]
        assert builtin.control == "long_text" and builtin.builtin({}) == vc.builtin_quotes_text(language)
        assert by_id[f"voice_chime_custom_quotes_{language}"].builtin is None, "自定义的那一份留空就是没有"
    assert st.defaults(group) == {
        "voice_chime_enabled": False, "voice_chime_schedule": "hourly", "voice_chime_custom_times": "",
        "voice_chime_show_bubble": True, "voice_chime_show_quote": True, "voice_chime_builtin_quotes_zh": "",
        "voice_chime_custom_quotes_zh": "", "voice_chime_builtin_quotes_en": "", "voice_chime_custom_quotes_en": ""}


def test_festival_is_declared_from_the_features_own_tables():
    group = st.group("festival")
    assert (group.domain, group.zone, group.title_key) == ("voice", "personal", "settings.dlg.festival_reminders")
    assert group.flat and group.normalize is fs.normalize_settings
    by_id = {s.id: s for s in group.settings}
    assert list(by_id) == FESTIVAL_KEYS
    assert by_id["festival_reminder_enabled"].action == "preview_festival"
    assert by_id["festival_reminder_mode"].choices == fs.MODE_KEYS
    assert dict(by_id["festival_reminder_mode"].labels) == {key: f"settings.festival.mode_{key}" for key in fs.MODE_KEYS}
    count = by_id["festival_reminder_count"]
    assert count.control == "number" and count.bounds == (fs.MIN_COUNT, fs.MAX_COUNT) and count.unit
    assert st.defaults(group) == {
        "festival_reminder_enabled": False, "festival_reminder_cn": True, "festival_reminder_solar_terms": True,
        "festival_reminder_west": True, "festival_reminder_speak": False, "festival_reminder_mode": "times",
        "festival_reminder_count": 2, "festival_reminder_times": "09:00", "festival_reminder_show_quote": True,
        "festival_custom_quotes_cn": "", "festival_custom_quotes_west": ""}


def test_the_festival_settings_module_agrees_with_the_feature_and_stays_light():
    """节日的设置清洗单独成一个轻模块：设置表导入它时不该把几份节日文案表一起带进来。"""
    import subprocess
    import sys
    from pathlib import Path

    from pet import festival

    assert (festival.MODE_KEYS, festival.MIN_COUNT, festival.MAX_COUNT, festival.DEFAULT_TIMES) == \
        (fs.MODE_KEYS, fs.MIN_COUNT, fs.MAX_COUNT, fs.DEFAULT_TIMES)
    assert festival.clean_mode is fs.clean_mode and festival.clean_count is fs.clean_count
    probe = ("import sys, pet.settings_table; "
             "print(sorted(m for m in sys.modules if m.startswith('pet.festival') or m.startswith('PySide6')))")
    done = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, cwd=Path(st.__file__).resolve().parents[1])
    assert done.returncode == 0 and done.stdout.strip() == "['pet.festival_settings']", done.stdout + done.stderr[-400:]


# ───────────────────────── 3. 写入校验 ─────────────────────────

@pytest.mark.parametrize("text", ["08:30", "8:30, 12:00", "08:30，12:00；18:05", "23:59 00:00", ""])
def test_times_the_feature_understands_are_stored_as_typed(text):
    new, errors = st.check_changes(st.group("voice_chime"), {}, {"voice_chime_custom_times": text})
    assert errors == [] and new["voice_chime_custom_times"] == text
    assert vc.clean_custom_times(text) == vc.clean_custom_times(new["voice_chime_custom_times"])


@pytest.mark.parametrize("text", ["25:00", "08:30, lunch", "8.30", "08:60"])
def test_a_time_the_feature_would_silently_drop_is_refused(text):
    assert st.check_changes(st.group("voice_chime"), {}, {"voice_chime_custom_times": text}) == \
        (None, [{"id": "voice_chime_custom_times", "code": "rejected"}])
    assert st.check_changes(st.group("festival"), {}, {"festival_reminder_times": text}) == \
        (None, [{"id": "festival_reminder_times", "code": "rejected"}])


def test_reading_a_half_valid_times_string_shows_what_the_feature_actually_uses():
    raw = {"voice_chime_custom_times": "8:30, nonsense, 12:00"}
    assert st.values(st.group("voice_chime"), raw)["voice_chime_custom_times"] == "08:30, 12:00"


def test_festival_writes_go_through_its_own_cleaning():
    group = st.group("festival")
    new, errors = st.check_changes(group, {}, {"festival_reminder_mode": "custom", "festival_reminder_count": 6,
                                               "festival_reminder_times": "9:00, 21:30", "festival_reminder_speak": True,
                                               "festival_custom_quotes_cn": "  一句\n另一句\n\n"})
    assert errors == [] and new["festival_reminder_mode"] == "custom" and new["festival_reminder_count"] == 6
    assert new["festival_reminder_times"] == "9:00, 21:30" and new["festival_custom_quotes_cn"] == "一句\n另一句"
    assert st.check_changes(group, {}, {"festival_reminder_count": 7}) == (None, [{"id": "festival_reminder_count", "code": "out_of_range"}])
    assert st.check_changes(group, {}, {"festival_reminder_count": 2.5}) == (None, [{"id": "festival_reminder_count", "code": "rejected"}])
    assert st.check_changes(group, {}, {"festival_reminder_mode": "hourly"}) == (None, [{"id": "festival_reminder_mode", "code": "not_a_choice"}])
    # 清空自定义时间：功能会退回 09:00，写的时候不能悄悄这样做
    assert st.check_changes(group, {}, {"festival_reminder_times": ""}) == (None, [{"id": "festival_reminder_times", "code": "rejected"}])
    assert st.check_changes(group, {}, {"voice_chime_enabled": True}) == (None, [{"id": "voice_chime_enabled", "code": "unknown"}])


def test_quote_text_keeps_its_lines_and_loses_only_outer_whitespace_and_carriage_returns():
    group = st.group("voice_chime")
    new, errors = st.check_changes(group, {}, {"voice_chime_custom_quotes_zh": "  歇一会儿\n喝口水  \n\n"})
    assert errors == [] and new["voice_chime_custom_quotes_zh"] == "歇一会儿\n喝口水"
    assert vc.normalize_settings({"voice_chime_custom_quotes_zh": "a\r\nb\rc"})["voice_chime_custom_quotes_zh"] == "a\nb\nc"
    assert st.check_changes(group, {}, {"voice_chime_builtin_quotes_zh": ""})[0]["voice_chime_builtin_quotes_zh"] == ""   # 空 = 用内置


def test_what_the_page_stores_is_what_the_running_feature_reads():
    """页面存下去的值，报时和节日服务按原来的读法读出来就是用户要的。"""
    from pet import festival

    chime, _ = st.check_changes(st.group("voice_chime"), {}, {
        "voice_chime_enabled": True, "voice_chime_schedule": "custom", "voice_chime_custom_times": "8:30, 12:00",
        "voice_chime_show_quote": False, "voice_chime_custom_quotes_zh": "歇一会儿\n喝口水"})
    running = vc.normalize_chime_config(chime)
    assert running["enabled"] and running["schedule"] == "custom" and running["custom_times"] == {"08:30", "12:00"}
    assert running["show_quote"] is False and running["custom_quotes_zh"] == ("歇一会儿", "喝口水")
    days, _ = st.check_changes(st.group("festival"), {}, {"festival_reminder_mode": "custom", "festival_reminder_times": "9:00, 21:30"})
    assert festival.reminder_times(festival.normalize_festival_config(days)) == ("09:00", "21:30")


# ───────────────────────── 4. 经 settings_api 用真的 Config 写 ─────────────────────────

def _audit(tmp_path):
    return settings_audit.AuditLog(tmp_path / "settings-audit.jsonl")


def test_a_page_write_lands_in_the_top_level_keys_on_disk(tmp_path):
    config = Config(tmp_path)
    before = api.read(config, "voice_chime")
    assert before["title"] == "语音报时" and [row["id"] for row in before["settings"]] == CHIME_KEYS
    builtin = next(row for row in before["settings"] if row["id"] == "voice_chime_builtin_quotes_zh")
    assert builtin["value"] == "" and builtin["builtin"] == vc.builtin_quotes_text("zh")
    schedule = next(row for row in before["settings"] if row["id"] == "voice_chime_schedule")
    assert schedule["labels"][0] == "整点报时" and schedule["action"] == ""

    out = api.write(config, "voice_chime", {"base": before["version"], "changes": {
        "voice_chime_enabled": True, "voice_chime_schedule": "every_30"}}, audit=_audit(tmp_path))
    assert out["changed"] == ["voice_chime_enabled", "voice_chime_schedule"] and out["version"] != before["version"]
    on_disk = json.loads(config.path.read_text(encoding="utf-8"))
    assert on_disk["voice_chime_enabled"] is True and on_disk["voice_chime_schedule"] == "every_30"
    assert "voice_chime" not in on_disk and "" not in on_disk, "没有多出一个装这一组的键"
    fresh = Config(tmp_path)
    assert fresh.get("voice_chime_enabled") is True and fresh.get("voice_chime_schedule") == "every_30"
    lines = [json.loads(line) for line in (tmp_path / "settings-audit.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [(e["group"], e["setting"], e["old"], e["new"]) for e in lines] == [
        ("voice_chime", "voice_chime_enabled", False, True), ("voice_chime", "voice_chime_schedule", "hourly", "every_30")]


def test_a_page_write_keeps_what_another_process_just_saved(tmp_path):
    """设置窗口是另一个进程：它刚存了别的顶层键，页面这次写入不能把它盖回去。"""
    config = Config(tmp_path)
    base = api.read(config, "festival")["version"]
    other = Config(tmp_path)
    other.set("chat_always_on_top", True)
    other.set("voice_chime_schedule", "every_15")
    assert other.save()
    api.write(config, "festival", {"base": base, "changes": {"festival_reminder_enabled": True}}, audit=_audit(tmp_path))
    on_disk = json.loads(config.path.read_text(encoding="utf-8"))
    assert on_disk["festival_reminder_enabled"] is True
    assert on_disk["chat_always_on_top"] is True and on_disk["voice_chime_schedule"] == "every_15"


def test_a_stale_page_and_a_bad_value_change_nothing(tmp_path):
    config = Config(tmp_path)
    base = api.read(config, "festival")["version"]
    with pytest.raises(api.SettingsError) as stale:
        api.write(config, "festival", {"base": "0" * 16, "changes": {"festival_reminder_enabled": True}}, audit=_audit(tmp_path))
    assert (stale.value.status, stale.value.code) == (409, "stale") and stale.value.detail["current"]["version"] == base
    with pytest.raises(api.SettingsError) as bad:
        api.write(config, "festival", {"base": base, "changes": {"festival_reminder_enabled": True, "festival_reminder_times": "25:00"}},
                  audit=_audit(tmp_path))
    assert (bad.value.status, bad.value.code) == (422, "invalid")
    assert bad.value.detail["errors"] == [{"id": "festival_reminder_times", "code": "rejected"}]
    assert config.get("festival_reminder_enabled") is False, "有一项不对，整次都不存"


def test_when_the_save_fails_the_running_values_go_back(tmp_path, monkeypatch):
    config = Config(tmp_path)
    base = api.read(config, "voice_chime")["version"]
    monkeypatch.setattr(config, "save", lambda: False)
    with pytest.raises(api.SettingsError) as failed:
        api.write(config, "voice_chime", {"base": base, "changes": {"voice_chime_enabled": True, "voice_chime_schedule": "every_5"}},
                  audit=_audit(tmp_path))
    assert (failed.value.status, failed.value.code) == (500, "save_failed")
    assert config.get("voice_chime_enabled") is False and config.get("voice_chime_schedule") == "hourly"


# ───────────────────────── 5. 页面的表单脚本照着真的描述画 ─────────────────────────

@pytest.fixture(scope="module")
def engine():
    from PySide6.QtQml import QJSEngine
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    js = QJSEngine()
    yield js
    del js, app


@pytest.mark.parametrize("language", ["zh", "en"])
@pytest.mark.parametrize("group_id, keys, switches", [("voice_chime", CHIME_KEYS, 3), ("festival", FESTIVAL_KEYS, 6)])
def test_the_page_form_draws_every_setting_of_the_two_groups(engine, tmp_path, language, group_id, keys, switches):
    """``form.js`` 不认识任何一项设置：照 ``settings_api`` 给的描述就画得出这两组，文字全来自字表。"""
    from tests.test_panorama_form import _run, _run_act

    config = Config(tmp_path)
    i18n.set_language(language)
    desc = api.read(config, group_id)
    html = _run(engine, desc, [], "", language=language)["html"]
    for key in keys:
        assert f'data-row="{key}"' in html, key
    assert html.count('role="switch"') == switches and "panorama." not in html and "settings." not in html
    with_act = _run_act(engine, desc, [], "")["html"]
    assert with_act.count("data-act=") == 1 and f'data-act="{keys[0]}"' in with_act, "只有总开关旁边有「试听」"


def test_the_page_form_shows_the_builtin_library_and_saves_blank_when_it_is_put_back(engine, tmp_path):
    from tests.test_panorama_form import _run

    config = Config(tmp_path)
    config.set("voice_chime_builtin_quotes_zh", "只留这句")
    desc = api.read(config, "voice_chime")
    builtin = vc.builtin_quotes_text("zh")
    assert builtin.splitlines()[0] in _run(engine, api.read(Config(tmp_path / "fresh"), "voice_chime"), [], "")["html"], \
        "没改过时框里显示的是内置库"
    steps = ("fire('click', {builtin: 'voice_chime_builtin_quotes_zh'}); "
             "fire('click', {save: 'voice_chime_builtin_quotes_zh'});")
    out = _run(engine, desc, [{"status": 200, "body": desc}], steps)
    assert out["sent"] == [{"changes": {"voice_chime_builtin_quotes_zh": ""}, "base": desc["version"]}], "恢复内置 = 存空串"
