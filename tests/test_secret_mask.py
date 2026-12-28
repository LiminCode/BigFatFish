# -*- coding: utf-8 -*-
"""原话里的密码、密钥打码（``pet/secret_mask.py``）；公司侧抽取时就打。样例全是编的。"""
from __future__ import annotations

import json

import pytest

from pet import memory_distill as md
from pet.secret_mask import MASK, mask

FAKE = "Tr0ub4dor$3!"


@pytest.mark.parametrize("text", [
    f"shell 密码 是 {FAKE} , 测试一下", f"密码：{FAKE}", f"password: {FAKE}", f"the password is {FAKE}", f"DB_PASSWORD={FAKE}",
    f'"password": "{FAKE}"', f"passwd = '{FAKE}'", f"用户名 root 密码{FAKE}", f"api key: {FAKE}", f"curl -u admin:{FAKE} http://x",
    f"sshpass -p {FAKE} ssh host", f"tool --password {FAKE}", f"postgres://app:{FAKE}@db/x", f"password:\n{FAKE}",
    f"user: bob pass: {FAKE}", f"Authorization: Bearer {FAKE}abcdefgh",
])
def test_labelled_secrets_are_masked(text):
    out = mask(text)
    assert FAKE not in out and MASK in out, out


@pytest.mark.parametrize("secret", [
    "ghp_" + "a1B2" * 9, "github_pat_" + "a1B2" * 9, "xoxb-" + "123456789012-abcdefABCDEF", "AKIA" + "ABCDEFGH12345678",
    "sk-ant-" + "a1B2" * 8, "ATATT3x" + "a1B2" * 8, "glpat-" + "a1B2c3" * 4, "eyJhbGciOi.eyJzdWIiOi.c2lnbmF0dXJl",
    "-----BEGIN RSA PRIVATE KEY-----\nMIIabc\n-----END RSA PRIVATE KEY-----", "Zx9" + "aB3dE6gH" * 5,
])
def test_known_token_shapes_are_masked_without_a_label(secret):
    out = mask(f"用这个 {secret} 试试")
    assert secret not in out and out.startswith("用这个 ") and out.endswith(" 试试")


@pytest.mark.parametrize("text", [
    "explain in chinese", "密码 是 什么意思", "is the token expired?", "check the api key rotation doc", "secret 放在 keys.md 里",
    "https://example.slack.com/archives/C0ABCDEFGH1/p1795910144919859", "commit 72ac0a2b9d8e7f6a5b4c3d2e1f0a9b8c7d6e5f4a",
    "ssh -p 2222 host", "curl -u https://example.com", "password is wrong again", "http://demo-host:5678/healthz 200", "generate_password(length: int = 12)",
    "分支 ABC-1234-hide-the-secret-Of-every-command-Part2", "PASSWORD=$DB_PASSWORD_1", "tests pass 100 times",
    "/home/me/projects/some-long-directory-name/with/more",
])
def test_ordinary_sentences_are_left_alone(text):
    assert mask(text) == text


def test_masking_twice_changes_nothing_more():
    once = mask(f"password: {FAKE} and token={FAKE}")
    assert mask(once) == once and once.count(MASK) == 2


def _line(uuid: str, text: str, *, cwd: str, kind: str = "user", **extra) -> str:
    return json.dumps({"type": kind, "uuid": uuid, "timestamp": "2026-12-01T10:00:00Z", "cwd": cwd, "sessionId": "s",
                       "message": {"content": text}, **extra}, ensure_ascii=False) + "\n"


def test_work_rows_are_masked_and_lose_injected_text_while_personal_rows_stay_as_they_were():
    def rows(cwd: str):
        return md.extract(
            _line("a", f"password: {FAKE} 已经设好", cwd=cwd, kind="assistant") + _line("u", f"新密码：{FAKE}", cwd=cwd)
            + _line("m", "Base directory for this skill: /x always never", cwd=cwd, isMeta=True), work_roots=())

    work, state = rows("/home/me/corp")
    assert [c.id for c in work] == ["u"], "技能说明这类自动插进来的字不是我说的"
    assert FAKE not in json.dumps([c.__dict__ for c in work]) and MASK in work[0].text and MASK in work[0].before
    assert FAKE not in state.before, "游标里也存着上一条正文"
    personal, _state = rows(r"C:\Users\me\Pet")
    assert [c.id for c in personal] == ["u", "m"] and FAKE in personal[0].text


def test_work_answers_are_masked_too():
    record = json.dumps({"type": "user", "uuid": "q", "timestamp": "2026-12-01T10:00:00Z", "cwd": "/home/me/corp",
                         "message": {"content": [{"type": "tool_result"}]},
                         "toolUseResult": {"answers": {"password?": f"password: {FAKE}"}}}) + "\n"
    found, _state = md.extract(record, work_roots=())
    assert len(found) == 1 and FAKE not in json.dumps(found[0].__dict__)
