# -*- coding: utf-8 -*-
"""把一段话里的密码、密钥、令牌换成一个记号。纯函数，认样子不认真假，宁可多盖一点。

认三类：写明了「密码 / password / token …」的值、几家常见令牌的固定开头、又长又混着大小写和数字的一整串。
认不出来的：没写明是密码、又短的（「root / abc123」这种）。所以它是一层保险，不是「这里面一定没有密码」的保证。
"""
from __future__ import annotations

import re

MASK = "[已打码]"

_LABEL = (r"(?:[\w-]*(?:password|passwd|passphrase|pwd|secret|token|api[ _-]?key|access[ _-]?key|private[ _-]?key)"
          r"|\bpass(?:code)?\b|密码|口令|密钥|令牌)")
#: 值：引号里的一串，或到空白 / 中文标点为止的一串；已经是记号的不再认
_VALUE = r"(?!\[已打码\])(?:\"[^\"\n]{4,}\"|'[^'\n]{4,}'|[^\s\"',，。；;、]{4,})"
#: 自己就看得出是密钥的
_TOKENS_RE = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)"
    r"|\b(?:gh[pousr]_|github_pat_|glpat-|sk-|ATATT|xox[abeoprs]-|xapp-|AIza)[A-Za-z0-9_=.-]{16,}"
    r"|\bAKIA[0-9A-Z]{16}\b"
    r"|\beyJ[\w-]{5,}\.[\w-]{5,}\.[\w-]{5,}"
    r"|(?<![\w/.-])(?=[A-Za-z0-9+=]*[a-z])(?=[A-Za-z0-9+=]*[A-Z])(?=[A-Za-z0-9+=]*\d)[A-Za-z0-9+=]{32,}(?![\w/.-])", re.DOTALL)
#: 位置说明了它是密钥的：网址里的 user:pass@、Bearer、命令行参数
_PLACES_RE = re.compile(
    r"(?P<head>://[^\s:/@]+:(?=[^\s/@]+@)|\bBearer\s+|\bsshpass\s+-p\s*|\bcurl\b[^\n]*?\s-u\s+[^\s:/]+:|--(?:password|passwd|token|secret|api-key)[ =])"
    r"(?P<value>(?!\[已打码\]|//)[^\s@]{4,})", re.IGNORECASE)
_LABELLED_RE = re.compile(
    rf"(?P<head>{_LABEL}[\"']?\s*(?P<sep>[:：=]|是|为|\bis\b|\bare\b)?\s*)(?P<value>{_VALUE})", re.IGNORECASE)


def mask(text: str) -> str:
    """密码 / 密钥换成 ``MASK``，别的字一个不动。再跑一遍结果不变。"""
    out = _TOKENS_RE.sub(MASK, str(text or ""))
    out = _PLACES_RE.sub(lambda m: m["head"] + MASK, out)
    return _LABELLED_RE.sub(_labelled, out)


def _labelled(match: re.Match) -> str:
    value = match["value"].strip("\"'")
    if not _looks_secret(value, assigned=(match["sep"] or "") in (":", "：", "=")):
        return match[0]
    return match["head"] + MASK


def _looks_secret(value: str, *, assigned: bool) -> bool:
    """「密码」后面那串像不像一个密码：只有英文字母和符号里混着数字或特殊字符的才算；用冒号 / 等号写明的，纯字母也算。
    「密码是什么」「token expired」「keys.md」这类不算。"""
    if not value.isascii() or "://" in value or value[0] in "(<$`{-_/.&|" or re.fullmatch(r"[\w./-]+\.(?:md|json|ya?ml|env|txt|py|sh)", value):
        return False
    if assigned:
        return len(value) >= 6 or any(c.isdigit() for c in value)
    return len(value) >= 6 and any(c.isdigit() for c in value) and any(not c.isdigit() for c in value)
