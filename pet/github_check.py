# -*- coding: utf-8 -*-
"""「检查」：个人知识库的克隆和 GitHub Token 现在能不能用（配置全景「GitHub 与知识库」那一组的按钮，ADR 0033）。

只读：先看克隆在不在、它的 origin 是不是 GitHub 上的仓库，再拿 Token 问 GitHub 两次——

1. ``GET /repos/<仓库>``：Token 认不认、看不看得到这个仓库；
2. 推送的第一步 ``info/refs?service=git-receive-pack``：让不让推。GitHub 在这一步就验写权限，而这时还什么都没传，
   所以问得出能不能写、又不留任何痕迹。接口回答里的 ``permissions`` 说的是人的角色，不是这个 Token 的权限，不能拿来用。

零 Qt。要联网，别在界面线程上调。Token 只进请求头，不进网址、不进日志、不进返回值。
"""
from __future__ import annotations

import base64
import logging
import urllib.error
import urllib.request
from typing import Callable

from . import personal_vault as pv
from .config_backup import clone_repo

log = logging.getLogger("big-fat-fish")

TIMEOUT_S = 15.0
#: 可能的回答；页面上各有一句话（``panorama.ui.form_check_vault_<回答>``）
STATES = ("works", "read_only", "rejected", "hidden", "no_token", "no_clone", "not_github", "unreachable")


def _status(url: str, headers: dict) -> int:
    """GET 一下，只要状态码。连不上抛 ``OSError``（``URLError`` 是它的子类）。"""
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=TIMEOUT_S) as response:
            return response.status
    except urllib.error.HTTPError as exc:
        with exc:
            return exc.code


def check(repo_dir, token: str, *, request: Callable[[str, dict], int] = _status) -> str:
    """返回 ``STATES`` 里的一个。"""
    if not pv.repo_ready(repo_dir):
        return "no_clone"
    repo = clone_repo(repo_dir)
    if not repo:
        return "not_github"
    token = str(token or "").strip()
    if not token:
        return "no_token"
    agent = {"User-Agent": "big-fat-fish"}
    basic = base64.b64encode(f"x-access-token:{token}".encode("utf-8")).decode("ascii")
    try:
        seen = request(f"https://api.github.com/repos/{repo}", {**agent, "Authorization": f"Bearer {token}"})
        if seen != 200:
            return {401: "rejected", 403: "hidden", 404: "hidden"}.get(seen, "unreachable")
        push = request(f"https://github.com/{repo}.git/info/refs?service=git-receive-pack", {**agent, "Authorization": f"Basic {basic}"})
    except OSError as exc:
        log.info("检查 GitHub Token：连不上（%s）", type(exc).__name__)
        return "unreachable"
    return {200: "works", 401: "read_only", 403: "read_only", 404: "read_only"}.get(push, "unreachable")
