# -*- coding: utf-8 -*-
"""公司侧每周总结（``pet/memory_distill_weekly.py``，ADR 0037）：看一个窗口、合并计数、只要全局的规矩、依据由程序数。"""
from __future__ import annotations

import datetime as dt
import json
from types import SimpleNamespace

import pytest

from pet import i18n
from pet import memory_distill as md
from pet import memory_distill_run as run
from pet import memory_distill_weekly as weekly

NOW = dt.datetime(2026, 12, 25, 21, 35)                # 周五
SETTINGS = md.side_settings(md.normalize({"enabled": True}), md.SIDE_WORK)


@pytest.fixture(autouse=True)
def _chinese():
    before = i18n.current_language()
    i18n.set_language("zh")
    yield
    i18n.set_language(before)


def _row(n: int, text: str, *, days_ago: float = 1, project: str = "/home/me/corp", session: str = "s1", side: str = md.SIDE_WORK,
         tag: str = md.TAG_TASK) -> dict:
    when = (NOW.astimezone() - dt.timedelta(days=days_ago)).astimezone(dt.timezone.utc)
    return {"id": f"r{n}", "time": when.isoformat().replace("+00:00", "Z"), "side": side, "project": project, "session_id": session,
            "before": "", "text": text, "tag": tag}


class _Model:
    def __init__(self, items, *, stop: str = "end_turn") -> None:
        self.text = items if isinstance(items, str) else json.dumps(items, ensure_ascii=False)
        self.prompts: list[str] = []
        self.stop = stop

    def __call__(self, prompt, *, model="", effort="", timeout=None, max_tokens=0):
        self.prompts.append(prompt)
        return SimpleNamespace(text=self.text, model="claude-sonnet", input_tokens=9, output_tokens=3, stop_reason=self.stop)


def _run(tmp_path, rows, items, *, state=None, memory="M", titles=(), now=NOW, settings=SETTINGS):
    model = items if isinstance(items, _Model) else _Model(items)
    store = run.ProposalStore(tmp_path)
    result, new_state = weekly.run_once(now, settings, rows, state or {}, store=store, complete=model, memory_fn=lambda: memory,
                                        entry_titles=titles)
    return SimpleNamespace(result=result, state=new_state, store=store, prompts=model.prompts, pending=store.pending())


# ---------------------------------------------------------------- 什么时候做


def _due(now: str, last: str = "", **state) -> bool:
    return weekly.is_due(SETTINGS, {"last_run_at": last, **state}, dt.datetime.fromisoformat(now))


def test_it_runs_once_a_week_and_catches_up_any_day_after_a_missed_slot():
    done = "2026-12-18T21:40:00"                        # 上周五做过
    assert not _due("2026-12-25 21:29", done) and _due("2026-12-25 21:30", done)
    assert _due("2026-12-26 00:30", done), "过了午夜也补（以前要等到第二天晚上）"
    assert _due("2026-12-29 14:00", done), "周末都没开机：周二下午补"
    assert not _due("2026-12-29 14:00", "2026-12-26T00:31:00"), "补过了就等下周五"
    assert _due("2026-12-28 10:00", "2026-11-10T15:48:40") and _due("2026-12-28 10:00"), "很久没做 / 从没做过"
    assert not weekly.is_due({**SETTINGS, "enabled": False}, {}, NOW)


def test_failures_rest_and_give_up_for_the_day():
    now = dt.datetime(2026, 12, 25, 22, 0)
    tried = {"attempt_date": "2026-12-25", "attempts": 1, "last_attempt": now.timestamp() - 60}
    assert not weekly.is_due(SETTINGS, tried, now)
    assert weekly.is_due(SETTINGS, {**tried, "last_attempt": now.timestamp() - 1300}, now)
    assert not weekly.is_due(SETTINGS, {**tried, "attempts": 3, "last_attempt": 0}, now)
    assert weekly.is_due(SETTINGS, {**tried, "attempts": 3}, now + dt.timedelta(days=1)), "第二天再试，不等下周"


def test_settings_reject_nonsense():
    bad = md.normalize({"work_weekday": "someday", "work_window_days": 3})
    assert (bad["work_weekday"], bad["work_window_days"]) == ("fri", 30)
    view = md.side_settings(md.normalize({"work_weekday": "mon", "work_window_days": 14}), md.SIDE_WORK)
    assert (view["weekday"], view["window_days"]) == ("mon", 14)
    assert "weekday" not in md.side_settings(md.normalize({}), md.SIDE_PERSONAL)


# ---------------------------------------------------------------- 送什么


def test_a_habit_spread_over_weeks_is_one_counted_line_even_though_it_was_seen_before(tmp_path):
    rows = [_row(n, text, days_ago=ago, session=f"s{n}", project=f"/home/me/p{n % 2}")
            for n, (text, ago) in enumerate([("explain in chinese", 25), ("Explain in Chinese.", 11), ("explain in  chinese", 1)])]
    rows += [_row(8, "太早的话", days_ago=31), _row(9, "个人侧的话", side=md.SIDE_PERSONAL)]
    state = {"last_candidate_time": NOW.isoformat(), "seen_ids": ["r0", "r1", "r2"], "last_run_at": "2026-12-18T21:40:00"}
    out = _run(tmp_path, rows, [{"action": "add", "title": "解释用中文", "how": "对话里用中文", "ids": [1]}], state=state)
    prompt = out.prompts[0]
    assert "×3 explain in chinese" in prompt and prompt.lower().count("explain in") == 1
    assert "太早的话" not in prompt and "个人侧的话" not in prompt
    assert "最近 30 天" in prompt and "{" + "candidates}" not in prompt and "最多 5 条" in prompt
    assert out.result.ok and out.result.candidates == 3 and out.result.added == 1
    proposal = out.pending[0]
    assert (proposal.side, proposal.scope, proposal.project) == (md.SIDE_WORK, "global", "")
    assert proposal.evidence[0].startswith("说过 3 次，3 个会话，2 个项目（") and "explain in chinese" in proposal.evidence[0]
    assert out.state["last_run_at"] == "2026-12-25T21:35:00" and out.state["last_error"] == ""


def test_old_rows_saved_before_masking_are_masked_before_they_leave(tmp_path):
    out = _run(tmp_path, [_row(1, "password: Tr0ub4dor$3 以后都用它")],
               [{"action": "add", "title": "用 token: Tr0ub4dor$3", "ids": ["#1"]}])
    assert "Tr0ub4dor" not in out.prompts[0] and "Tr0ub4dor" not in json.dumps(out.pending[0].to_dict())


def test_over_budget_the_repeated_ones_stay_and_the_oldest_singles_go():
    said = weekly.collect([_row(1, "说过两次", days_ago=20), _row(2, "很早说过一次", days_ago=19), _row(3, "昨天说的一次", days_ago=1),
                           _row(4, "说过两次", days_ago=18)], NOW, 30)
    full, _numbered = weekly.format_said(said)
    text, numbered = weekly.format_said(said, limit=len(full) - 5)
    assert "说过两次" in text and "昨天说的一次" in text and "很早说过一次" not in text
    assert sorted(numbered) == [1, 3], "编号不因为丢了一条就错位"


def test_the_model_is_told_what_is_pending_rejected_and_already_written(tmp_path):
    run.ProposalStore(tmp_path).add([
        run.Proposal(id="a", action="add", scope="global", project="", type="feedback", title="在等审的", side=md.SIDE_WORK),
        run.Proposal(id="b", action="add", scope="global", project="", type="feedback", title="跳过的", side=md.SIDE_WORK,
                     status=run.STATUS_SKIPPED),
        run.Proposal(id="c", action="add", scope="global", project="", type="feedback", title="拒过的", side=md.SIDE_WORK,
                     status=run.STATUS_REJECTED),
        run.Proposal(id="d", action="add", scope="global", project="", type="feedback", title="个人侧在等的")])
    prompt = _run(tmp_path, [_row(1, "x y z")], [], memory="全局记忆全文").prompts[0]
    waiting, rejected = prompt.split("已经提过")[1].split("被他拒掉的")
    assert "- 在等审的" in waiting and "- 跳过的" in waiting and "- 拒过的" in rejected.split("最多")[0]
    assert "全局记忆全文" in prompt and "个人侧在等的" not in prompt


# ---------------------------------------------------------------- 收什么


def test_only_global_rules_with_real_evidence_are_kept_and_at_most_five(tmp_path):
    rows = [_row(n, f"第 {n} 句话", session=f"s{n}") for n in range(1, 9)]
    items = [{"action": "add", "title": "只管一个项目", "scope": "project", "ids": [1]}, {"action": "add", "title": "编号是编的", "ids": [99, "x"]},
             {"action": "add", "title": "没有依据"}, {"action": "retire", "title": "作废他手写的"}, {"action": "??", "title": "z", "ids": [1]}, "不是对象",
             *[{"action": "add", "title": f"规矩 {n}", "ids": [n]} for n in range(1, 8)]]
    out = _run(tmp_path, rows, items)
    assert [p.title for p in out.pending] == [f"规矩 {n}" for n in range(1, 6)] and out.result.proposals == 5


def test_a_change_to_a_handwritten_line_is_flagged_and_one_to_our_own_entry_is_not(tmp_path):
    items = [{"action": "change", "title": "解释只用中文", "ids": [1], "replaces": "Prose is bilingual"},
             {"action": "change", "title": "先给计划再动手", "ids": [1], "replaces": "先给计划"},
             {"action": "retire", "title": "先给计划"}, {"action": "change", "title": "没有依据的修改", "replaces": "先给计划"}]
    by_hand, ours, gone = _run(tmp_path, [_row(1, "explain in chinese")], items, titles=["先给计划"]).pending
    assert by_hand.handwritten == "Prose is bilingual" and by_hand.replaces == ""
    assert ours.handwritten == "" and ours.replaces == "先给计划" and gone.action == "retire"
    assert run.Proposal.from_dict(by_hand.to_dict()).handwritten == "Prose is bilingual"


# ---------------------------------------------------------------- 放太久没审的


def _old(pid: str, title: str, run_at: str, *, side: str = md.SIDE_WORK, status: str = run.STATUS_PENDING) -> run.Proposal:
    return run.Proposal(id=pid, action="add", scope="global", project="", type="feedback", title=title, side=side, run_at=run_at,
                        status=status)


def test_proposals_left_for_four_weeks_are_put_away_and_can_come_back_with_new_evidence(tmp_path):
    again = run.proposal_id("add", "global", "", "还在说的", md.SIDE_WORK)
    store = run.ProposalStore(tmp_path)
    store.add([_old("a", "过时的", "2026-11-10T15:48:40"), _old(again, "还在说的", "2026-11-10T15:48:40"),
               _old("b", "三周前的", "2026-12-04T21:31:00"), _old("c", "个人侧的", "2026-11-10T15:48:40", side=md.SIDE_PERSONAL),
               _old("d", "接受过的", "2026-11-10T15:48:40", status=run.STATUS_ACCEPTED)])
    out = _run(tmp_path, [_row(1, "还在说的那句")], [{"action": "add", "title": "还在说的", "ids": [1]}])
    waiting = out.prompts[0].split("已经提过")[1].split("被他拒掉的")[0]
    assert "三周前的" in waiting and "过时的" not in waiting and "还在说的" not in waiting
    assert out.result.expired == 2 and out.result.added == 1 and out.state["last_result"]["expired"] == 2
    assert sorted(p.title for p in out.pending) == ["三周前的", "个人侧的", "还在说的"]
    assert store.get("a").status == run.STATUS_EXPIRED and store.get("d").status == run.STATUS_ACCEPTED
    assert store.get(again).evidence and store.get(again).run_at == "2026-12-25T21:35:00", "换成带新依据的那条，不留两份"
    assert store.dismissed_titles(md.SIDE_WORK) == [], "收起不等于拒绝"


def test_a_failed_run_puts_nothing_away(tmp_path):
    run.ProposalStore(tmp_path).add([_old("a", "很久了", "2026-11-10T15:48:40")])
    out = _run(tmp_path, [_row(1, "一句话")], "不是 JSON")
    assert not out.result.ok and [p.title for p in out.pending] == ["很久了"]


# ---------------------------------------------------------------- 失败与空


def test_unreadable_memory_stops_before_the_model_is_asked(tmp_path):
    model = _Model([])

    def broken() -> str:
        raise OSError("没读全")

    result, state = weekly.run_once(NOW, SETTINGS, [_row(1, "一句话")], {"last_run_at": "2026-12-18T21:40:00"},
                                    store=run.ProposalStore(tmp_path), complete=model, memory_fn=broken)
    assert not result.ok and result.error == "没读全" and model.prompts == []
    assert state["last_run_at"] == "2026-12-18T21:40:00" and state["attempts"] == 1, "没做成：歇一会再试"


def test_prose_instead_of_json_is_a_failure_and_an_empty_list_is_not(tmp_path):
    assert not _run(tmp_path, [_row(1, "一句话")], "**这件事**：没有可提的").result.ok
    empty = _run(tmp_path, [_row(1, "一句话")], [])
    assert empty.result.ok and empty.result.added == 0


def test_nothing_said_means_no_model_call(tmp_path):
    out = _run(tmp_path, [], [])
    assert out.result.ok and out.prompts == [] and out.state["last_run_at"]


@pytest.mark.parametrize("language", ["zh", "en"])
def test_the_builtin_prompt_leaves_no_placeholder_behind(language):
    prompt = weekly.build_prompt(SETTINGS, "C", "M", pending=[], dismissed=["r"], language=language)
    assert not [name for name in ("days", "candidates", "memory", "pending", "dismissed", "max_items") if "{" + name + "}" in prompt]
    assert '{"action": "add|change|retire"' in prompt
    assert weekly.build_prompt({**SETTINGS, f"prompt_{language}": "我改的 {candidates}"}, "C", "M", pending=[], dismissed=[],
                               language=language) == "我改的 C"
