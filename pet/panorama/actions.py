# -*- coding: utf-8 -*-
"""配置全景页面上的**动作**：不是改一项设置，而是请主进程做一件事：给联动通道装 hooks、重新生成报告、试听一个提示音……

一个动作 = 一个处理器 ``handler(body) -> dict``，由应用构造 ``PanoramaService`` 时登记（``actions={"名字": handler}``），
页面 ``POST /api/actions/<名字>`` 来调；服务把它转到界面线程上跑（和改设置同一条路，见 ``PanoramaService.on_gui``）。
要联网、会等很久的动作给处理器标 ``off_gui = True``：服务就在请求线程上直接调它，由它自己在需要时回界面线程（``check_remote``）。
处理器自己校验参数，拒绝就抛 ``ActionError``（状态码 + 代码），意料之外的异常由服务翻成 500 ``action_failed``。

**装 hooks 每次都要用户同意（ADR 0006）。** 同意框在页面上（``repair.js`` 的 ``confirm()``，文案同右键菜单那条路的 Qt 弹框）；
这里拿到的请求就是「用户点了是」，于是只调管理器的「装」那一半（``install_hooks_consented``），不再弹 Qt 的问题框。
打开通道的开关永远只是起监视器，装 hooks 永远是这另一次明确的点击——所以它是独立的 POST，不藏在 PATCH 设置里。
"""
from __future__ import annotations

import logging
import queue
import threading
import weakref
from pathlib import Path
from typing import Callable

from .. import chat_background, github_check, minimax_tts, model_services, personal_vault, tts_health, vault_sync
from ..i18n import t
from .. import settings_table as st
from ..click_sound import play_sound, resolve_builtin_sound

log = logging.getLogger(__name__)

#: 要靠 hooks 的两条通道 → 它们在图上的哪一侧（装完重探那一侧）
HOOKED_SIDES = {"claude": "win", "claude_wsl": "wsl"}
#: 待处理里「现在核对」走的动作名（``sources.repositories`` 写在那条待处理的 action 里）
CHECK_REMOTE_ACTION = "check_remote"
#: 「现在核对」在运行记录里的任务名（和「只看不动」模式的定时运行是同一个任务，只是触发原因不同）
CHECK_JOB = vault_sync.CHECK_JOB
#: 待处理和磁贴详情里「现在同步」走的动作名
SYNC_VAULT_ACTION = "sync_vault"
#: 磁贴上「时间轴」走的动作名：在浏览器里开一张报告页
OPEN_REPORT_ACTION = "open_report"
#: 设置表里 ``Setting.action`` 写的名字：一项音效设置旁边的「试听」
PREVIEW_SOUND_ACTION = "preview_sound"
#: 语音那一组里的「试听」：按存着的设置念一句
PREVIEW_VOICE_ACTION = "preview_voice"
#: 语音来源磁贴上的「现在检查」
CHECK_VOICE_ACTION = "check_voice"
#: 语音报时总开关旁边的「试听」：现在报一次
PREVIEW_CHIME_ACTION = "preview_chime"
#: 灵动岛「图标」旁边的两个：弹系统对话框挑一张图、打开放副本的文件夹
PICK_ISLAND_ICON_ACTION = "pick_island_icon"
OPEN_ISLAND_ICONS_ACTION = "open_island_icons"
#: 「对话背景」旁边的：弹系统对话框挑一张图
PICK_CHAT_BACKGROUND_ACTION = "pick_chat_background"
#: GitHub Token 旁边的「检查」：克隆在不在、Token 认不认、让不让推
CHECK_VAULT_ACTION = "check_vault"
#: 模型服务的 API Key 旁边的「测试连接」
CHECK_SERVICE_ACTION = "check_service"
CHECK_SERVICE_TIMEOUT_S = 10.0
#: 模型服务磁贴上的「照这个添加」「删除」
ADD_SERVICE_ACTION, DELETE_SERVICE_ACTION = "add_service", "delete_service"
#: 没办成时按钮上说哪一种；别的（存不上、钥匙串不让删）都是 failed
_SERVICE_REFUSALS = {"unknown_group": "missing", "in_use": "in_use"}


def _only(body, group_id: str, setting_id: str) -> dict:
    if not isinstance(body, dict) or (body.get("group"), body.get("id")) != (group_id, setting_id):
        raise ActionError(400, "bad_setting")
    return {"group": group_id, "id": setting_id}


def pick_image(group_id: str, setting_id: str, shelf_of: Callable[[], object], title_key: str, config_of: Callable[[], object],
               on_gui: Callable[[Callable[[], object]], object], ask: Callable[..., bool], *, wait_s: float = 600.0) -> Callable[[object], dict]:
    """「选图片…」：请肥鱼弹系统的选文件对话框（浏览器给不出真实路径），等人挑完，把图缩小复制进配置目录。
    ``shelf_of()`` 是那一项的 ``image_shelf.ImageShelf``（惰性：它要 Qt）；``ask(标题, 从哪打开, 过滤器, done)`` 是 ``folder_picker.ask_file``。

    **不存设置**：回 ``picked`` 和 ``value``（副本的配置值），页面拿着它照常走改设置那条路（版本、校验、审计都一样）。
    别的回答：``cancelled``（点了取消，或等了 ``wait_s`` 秒没人理）/ ``unusable``（不是读得了的图）/ ``busy``（对话框已经开着）。

    **不在界面线程上跑**：人挑图可能要几分钟，占住的只是这一条请求线程；缩图也在这条线程上做。只有弹框和读配置回界面线程。"""
    def run(body) -> dict:
        out, answer = _only(body, group_id, setting_id), queue.Queue()

        def start() -> tuple:
            from ..image_shelf import start_dir

            opened = ask(t(title_key), start_dir(), t("settings.ui.filter_images"), answer.put)
            return opened, config_of().dir, shelf_of()

        opened, data_dir, shelf = on_gui(start)
        if not opened:
            return {**out, "state": "busy"}
        try:
            chosen = answer.get(timeout=wait_s)
        except queue.Empty:
            chosen = ""
        if not chosen:
            return {**out, "state": "cancelled"}
        copy = shelf.import_image(chosen, data_dir)
        if copy is None:
            return {**out, "state": "unusable"}

        def offer() -> str:
            group = st.group(group_id)
            return shelf.offer(copy, data_dir, str(st.values(group, st.stored(group, config_of()))[setting_id]))

        return {**out, "state": "picked", "value": on_gui(offer)}

    run.off_gui = True
    return run


def pick_island_icon(config_of, on_gui, ask, **options) -> Callable[[object], dict]:
    """灵动岛「图标」旁边的「选图片…」。"""
    def shelf():
        from .. import island_icon

        return island_icon.SHELF
    return pick_image("island", "icon", shelf, "settings.island_icon.choose_title", config_of, on_gui, ask, **options)


def pick_chat_background(config_of, on_gui, ask, **options) -> Callable[[object], dict]:
    """「对话背景」旁边的「选图片…」。"""
    return pick_image("chat_look", chat_background.BACKGROUND, chat_background.shelf, "settings.chat_look.choose_title",
                      config_of, on_gui, ask, **options)


def open_island_icons(config_of: Callable[[], object], open_folder: Callable[[str], object]) -> Callable[[object], dict]:
    """「打开文件夹」：放图标副本的那个目录，还没选过图也先建好。"""
    def run(body) -> dict:
        from .. import island_icon

        out, folder = _only(body, "island", "icon"), Path(config_of().dir) / island_icon.ICON_DIR
        folder.mkdir(parents=True, exist_ok=True)
        open_folder(str(folder))
        return {**out, "state": "opened"}
    return run


def preview_voice(speak: Callable[[], bool]) -> Callable[[object], dict]:
    """「试听」语音：让肥鱼按**存着的**来源、音色、语速、音量念一句固定的话（``speak``，界面线程上调）。
    下拉和数字一动就存，所以听到的就是页面上看到的。回 ``played`` / ``failed``。"""
    def run(body) -> dict:
        if not isinstance(body, dict) or body.get("group") != "tts":
            raise ActionError(400, "bad_setting")
        return {"group": "tts", "id": str(body.get("id") or ""), "state": "played" if speak() else "failed"}
    return run


def preview_now(group_id: str, trigger: Callable[[], object]) -> Callable[[object], dict]:
    """一组设置总开关旁边的「试听」：请肥鱼**现在**做一次——报一次时（``preview_chime``）。
    ``trigger`` 在界面线程上调，按存着的设置办，不看那一组的总开关（和右键菜单「立即报时」同一个入口）。
    只认自己那一组发来的请求，别的 400。回 ``played``；``trigger`` 抛了由服务翻成 500。"""
    def run(body) -> dict:
        if not isinstance(body, dict) or body.get("group") != group_id:
            raise ActionError(400, "bad_setting")
        trigger()
        return {"group": group_id, "id": str(body.get("id") or ""), "state": "played"}
    return run


def check_voice(settings: Callable[[], dict], on_gui: Callable[[Callable[[], object]], object], refresh: Callable[[str], object], *,
                key: Callable[[], str] | None = None, check_minimax: Callable | None = None,
                check_edge: Callable | None = None) -> Callable[[object], dict]:
    """「现在检查」：两个语音来源各合成一个字，记下通不通（``tts_health``），再重探本机一侧让磁贴改口。
    ``settings()`` 给语音那一组此刻的设置（读配置，经 ``on_gui``）。**不在界面线程上跑**（要联网）。

    MiniMax 那一下按字符计费（约万分之一美元），没有密钥就不试——磁贴上本来就写着没有密钥。回 ``checked`` / ``busy``。"""
    running = threading.Lock()

    def run(_body) -> dict:
        if not running.acquire(blocking=False):
            return {"state": "busy"}
        try:
            current = on_gui(settings)
            secret = (key or minimax_tts.api_key)()
            if secret:
                (check_minimax or tts_health.check_minimax)(current, key=secret)
            (check_edge or tts_health.check_edge)(current["edge_voice"])
            try:
                on_gui(lambda: refresh("win"))
            except Exception:  # noqa: BLE001 - 重探没发起：页面留着旧图，下次打开会是新的
                log.info("配置全景：检查语音来源之后没能重探本机一侧", exc_info=True)
            return {"state": "checked"}
        finally:
            running.release()

    run.off_gui = True
    return run


def check_vault(repo_dir_of: Callable[[], str], on_gui: Callable[[Callable[[], object]], object], *,
                check: Callable[[str, str], str] = github_check.check,
                token: Callable[[], str] = personal_vault.github_token) -> Callable[[object], dict]:
    """「检查」（GitHub 与知识库）：按**存着的**克隆目录和 Token 问一次 GitHub，回 ``github_check.STATES`` 里的一个，
    或者 ``busy``（上一次还没回来）。要联网，所以不占界面线程，只回去读一下目录。页面打了一半、还没存的 Token 不参与。"""
    running = threading.Lock()

    def run(body) -> dict:
        if not isinstance(body, dict) or (body.get("group"), body.get("id")) != ("vault", "token"):
            raise ActionError(400, "bad_setting")
        if not running.acquire(blocking=False):
            return {"state": "busy"}
        try:
            return {"state": check(str(on_gui(repo_dir_of)), token())}
        finally:
            running.release()

    run.off_gui = True
    return run


def check_service(config_of: Callable[[], object], on_gui: Callable[[Callable[[], object]], object], *,
                  test: Callable | None = None, passed: Callable[[], object] | None = None) -> Callable[[object], dict]:
    """「测试连接」：按这个模型服务**存着的**地址、模型和 Key 发一个最小的请求。回 ``works`` / ``refused``（带 ``message``：
    对方怎么说的）/ ``busy``。页面上打了一半、还没存的不参与——存下的那一份才是聊天真正在用的。

    要联网，不占界面线程，只回去读一下配置。回答里不会有 Key：对方把它抄在报错里也会被抹掉；测试自己抛的异常只报类型
    （它的文字里可能带着请求头）。``passed``：测的是使用中的那个、而且通了时在界面线程上叫一声（岛上的体检结论跟着改）。"""
    running = threading.Lock()

    def run(body) -> dict:
        gid = body.get("group") if isinstance(body, dict) else None
        if not isinstance(gid, str) or not gid.startswith(model_services.PREFIX) or body.get("id") != "key":
            raise ActionError(400, "bad_setting")
        if not running.acquire(blocking=False):
            return {"group": gid, "id": "key", "state": "busy", "message": ""}
        try:
            try:
                provider, in_use = on_gui(lambda: model_services.provider(config_of(), gid))
            except KeyError:
                raise ActionError(404, "unknown_group") from None
            try:
                if test is None:
                    from ..chat.anthropic_provider import test_connection as probe
                else:
                    probe = test
                ok, message = probe(provider, timeout=CHECK_SERVICE_TIMEOUT_S)
            except Exception as exc:  # noqa: BLE001 - 不论抛什么都要给页面一个回答
                log.warning("配置全景：测试模型服务 %s 时出错（%s）", gid, type(exc).__name__)
                ok, message = False, type(exc).__name__
            message = str(message)
            if provider.api_key:
                message = message.replace(provider.api_key, "…")
            if ok and in_use and passed is not None:
                try:
                    on_gui(passed)
                except Exception:  # noqa: BLE001 - 岛没跟上不算测试失败
                    log.info("配置全景：测试通过之后没能更新体检结论", exc_info=True)
            return {"group": gid, "id": "key", "state": "works" if ok else "refused", "message": message}
        finally:
            running.release()

    run.off_gui = True
    return run


def _service_change(change: Callable[[str], dict]) -> Callable[[object], dict]:
    from .settings_api import SettingsError

    def run(body) -> dict:
        gid = body.get("group") if isinstance(body, dict) else None
        if not isinstance(gid, str) or not gid.startswith(model_services.PREFIX):
            raise ActionError(400, "bad_group")
        try:
            return change(gid)
        except SettingsError as exc:
            log.warning("配置全景：模型服务 %s 没加上 / 没删掉（%s）", gid, exc.code)
            return {"state": _SERVICE_REFUSALS.get(exc.code, "failed")}

    return run


def add_service(add: Callable[[str], str]) -> Callable[[object], dict]:
    """「照这个添加」：回 ``added`` 和 ``open``（新的那一组，页面接着打开它的设置）。"""
    return _service_change(lambda gid: {"state": "added", "open": add(gid)})


def delete_service(delete: Callable[[str], object]) -> Callable[[object], dict]:
    """「删除」：页面已经问过了，拿到请求就删。回 ``deleted`` / ``in_use``（使用中的不能删）/ ``missing`` / ``failed``（什么都没动）。"""
    def change(gid: str) -> dict:
        delete(gid)
        return {"state": "deleted"}

    return _service_change(change)


def preview_sound(config_of: Callable[[], object | None], play: Callable[..., object] = play_sound) -> Callable[[object], dict]:
    """「试听」：请求体 ``{group, id, value?}``——哪一组、哪一项、页面上此刻选着的值（不给就放存着的）。

    值是 ``builtin:<id>`` 就按内置表找文件，否则当作音频文件的路径；文件不在回 ``missing``（页面说一句，不算错误），
    放了回 ``played``。音量取那一组存着的 ``sound_volume``（没有这一项的组按 1.0）。只认设置表里标了 ``action="preview_sound"``
    的项，别的项 400。**不存配置、不碰联动的冷却**：它和 ``AgentLinkManager._emit_sound`` 只共用 ``play_sound`` 这一个出口。
    必须在界面线程上跑（服务的 ``on_gui`` 保证）：``play_sound`` 退到 QtMultimedia 时只能在那条线程上建对象。"""
    def run(body) -> dict:
        if not isinstance(body, dict):
            raise ActionError(400, "bad_request")
        try:
            group = st.group(str(body.get("group")))
        except KeyError:
            raise ActionError(404, "unknown_group") from None
        setting = next((item for item in group.settings if item.id == body.get("id")), None)
        if setting is None or setting.action != PREVIEW_SOUND_ACTION:
            raise ActionError(400, "bad_setting")
        config = config_of()
        if config is None:
            raise ActionError(503, "no_config")
        values = st.values(group, st.stored(group, config))
        value = body.get("value", values[setting.id])
        if not isinstance(value, str):
            raise ActionError(400, "bad_value")
        value = value.strip()
        if value.startswith("builtin:"):
            path = resolve_builtin_sound(value)
        else:
            path = Path(value).expanduser() if value else None
        if path is None or not path.is_file():
            return {"group": group.id, "id": setting.id, "state": "missing"}
        volume = values.get("sound_volume", 1.0)
        play(path, volume=float(volume))
        return {"group": group.id, "id": setting.id, "state": "played"}

    return run


def generate_report(generators: dict) -> Callable[[object], dict]:
    """报告页上的「重新生成」。``generators``：报告名 → 返回 ``started`` / ``busy`` / ``failed`` / ``unavailable`` 的函数
    （工作简报的在 ``reports.generate_work_briefing``）。不认识的报告名 400 ``bad_report``。"""
    def run(body) -> dict:
        report = body.get("report") if isinstance(body, dict) else None
        if not isinstance(report, str) or report not in generators:
            raise ActionError(400, "bad_report")
        return {"report": report, "state": str(generators[report]())}
    return run


def check_remote(repos: dict, on_gui: Callable[[Callable[[], object]], object], refresh: Callable[[str], object], *,
                 fetch: Callable[..., "tuple[bool, str]"] = personal_vault.fetch,
                 token: Callable[[], str] = personal_vault.github_token, journal=None,
                 state: Callable[[str], dict] = personal_vault.upstream_state, lock=None,
                 after: Callable[[], object] | None = None) -> Callable[[object], dict]:
    """「现在核对」：让一个本地克隆去问一次远端（``git fetch``，不动工作区和本地分支），然后重探本机一侧，磁贴上的
    「领先 / 落后几个提交」才是此刻的。请求体 ``{repo}``；``repos``：名字 → 返回克隆目录的函数（读配置，所以经 ``on_gui`` 调）。

    **不在界面线程上跑**（处理器标了 ``off_gui``，服务就在请求线程上直接调它）：fetch 要联网，可能等上几十秒。它只在两处
    回界面线程——读克隆目录、让服务重探（``refresh`` 要碰 ``Config``）。

    回 ``checked`` / ``failed``（没连上）/ ``missing``（目录不是克隆，不 fetch）/ ``busy``（上一次还没回来）。**没连上也重探**：
    git 已经把 ``FETCH_HEAD`` 清空了，磁贴要改口说「上次核对没连上」。重探没发起（界面线程正忙、还没有页面在看）不算核对
    失败，记一行日志。失败原因只进日志（末 200 个字符，是 git 的报错，不含仓库内容）。

    给了 ``journal``（``run_journal.Journal``）就把这次核对记成运行记录里的一行（任务 ``vault_check``、触发 ``manual``）：
    fetch 前后各问一次 ``state``（远端分支指向哪、差几个提交），远端分支动了 = ``ok``，没动 = ``noop``，没连上 = ``failed``。
    真的 fetch 了才记；``busy`` / ``missing`` 什么都没跑，不记。没给 ``journal`` 时不多问那两次。

    ``lock``：和同步器共用的那把锁（``VaultSync.lock``）——同一个克隆上核对和同步不同时跑；不给就自己一把。
    ``after``：真的跑过之后在这条线程上叫一声（时间轴页开着的话要重画）；它出错不算核对失败。
    """
    running = lock if lock is not None else threading.Lock()

    def run(body) -> dict:
        repo = body.get("repo") if isinstance(body, dict) else None
        if not isinstance(repo, str) or repo not in repos:
            raise ActionError(400, "bad_repo")
        if not running.acquire(blocking=False):
            return {"repo": repo, "state": "busy"}
        try:
            repo_dir = str(on_gui(repos[repo]))
            if not personal_vault.repo_ready(repo_dir):
                return {"repo": repo, "state": "missing"}
            ok, reason = vault_sync.check_once(repo_dir, repo=repo, trigger="manual", journal=journal, token=token(), fetch=fetch, state=state)
            if not ok:
                log.warning("配置全景：核对 %s 没连上远端：%s", repo, reason[-200:])
            try:
                on_gui(lambda: refresh("win"))
            except Exception:  # noqa: BLE001 - 重探没发起：页面留着旧图，下次打开会是新的
                log.info("配置全景：核对 %s 之后没能重探本机一侧", repo, exc_info=True)
            _notify(after)
            return {"repo": repo, "state": "checked" if ok else "failed"}
        finally:
            running.release()

    run.off_gui = True
    return run


def _notify(after: Callable[[], object] | None) -> None:
    """动作跑完之后叫一声旁人（时间轴页要重画）。旁人出错不能把一次办成了的动作变成失败。"""
    if after is None:
        return
    try:
        after()
    except Exception:  # noqa: BLE001
        log.info("配置全景：动作之后的通知没发出去", exc_info=True)


def open_report(open_of: Callable[[str], bool]) -> Callable[[object], dict]:
    """在浏览器里开一张报告页（磁贴上的「时间轴」）。请求体 ``{report}``；``open_of(名字)`` 是 ``PanoramaService.open_report``
    （界面线程上调，所以这个动作不标 ``off_gui``）。开了回 ``opened``，名字没登记或服务起不来回 ``failed``。"""
    def run(body) -> dict:
        report = body.get("report") if isinstance(body, dict) else None
        if not isinstance(report, str) or not report:
            raise ActionError(400, "bad_report")
        return {"report": report, "state": "opened" if open_of(report) else "failed"}
    return run


def sync_vault(repos: dict, on_gui: Callable[[Callable[[], object]], object], refresh: Callable[[str], object],
               syncer, after: Callable[[], object] | None = None) -> Callable[[object], dict]:
    """「现在同步」：把一个本地克隆和远端对齐一次——提交本地改动、拉取、推送（``vault_sync.VaultSync.sync``）。

    请求体 ``{repo}``。页面在发之前已经 ``confirm()`` 过，所以这里带 ``approved=True``：有删除、改动很多也照提交
    （点之前待处理里写着几个文件、其中删除几个）。和「现在核对」一样不占界面线程（``off_gui``），只回去读克隆目录和重探。

    回 ``{repo, state, files, deletions, pulled, pushed, conflicts}``，``state`` 就是同步器的结果：``synced`` / ``noop`` /
    ``conflict``（有冲突、已撤回，本地提交留着）/ ``blocked``（克隆在半截状态）/ ``failed`` / ``busy`` / ``missing``。
    真的跑过（不是 ``busy`` / ``missing``）就重探本机一侧。失败原因在运行记录和日志里，不回给页面。
    """
    def run(body) -> dict:
        repo = body.get("repo") if isinstance(body, dict) else None
        if not isinstance(repo, str) or repo not in repos:
            raise ActionError(400, "bad_repo")
        out = syncer.sync(str(on_gui(repos[repo])), repo=repo, trigger="manual", approved=True)
        if out.state == "failed":
            log.warning("配置全景：同步 %s 没办成：%s", repo, out.error[-200:])
        if out.state not in ("busy", "missing"):
            try:
                on_gui(lambda: refresh("win"))
            except Exception:  # noqa: BLE001 - 重探没发起：页面留着旧图，下次打开会是新的
                log.info("配置全景：同步 %s 之后没能重探本机一侧", repo, exc_info=True)
            _notify(after)
        return {"repo": repo, "state": out.state, "files": out.files, "deletions": out.deletions, "pulled": out.pulled,
                "pushed": out.pushed, "conflicts": out.conflicts}

    run.off_gui = True
    return run


class ActionError(Exception):
    """动作没办成。``status`` 和 ``code`` 给页面。"""

    def __init__(self, status: int, code: str) -> None:
        super().__init__(code)
        self.status, self.code = status, code


def repair_hooks(manager_of: Callable[[], object | None], refresh: Callable[[str], object]) -> Callable[[object], dict]:
    """「修复」动作的处理器。``manager_of()`` 给当前的 ``AgentLinkManager``（没有就是 None）；``refresh(side)`` 让服务只重探那一侧。

    本机那条当场写完 → ``installed``，马上重探本机一侧（那条断线要变回来，而 hooks 在不在是探针读文件得来的）。
    WSL 那条要起 wsl.exe，管理器后台装 → ``pending``；装完它发 ``install_finished``，接到成功的那一下再重探 WSL 一侧。
    同一个管理器只接一次信号（WeakSet 记着），免得点两次修复、装完重探两遍。写不进去 → ``failed``，什么都不重探。
    """
    watched: "weakref.WeakSet" = weakref.WeakSet()

    def on_finished(agent_key: str, ok: bool, _message: str, _token: int) -> None:
        if ok and agent_key == "claude_wsl":
            refresh("wsl")

    def run(body) -> dict:
        agent = body.get("agent") if isinstance(body, dict) else None
        if not isinstance(agent, str) or agent not in HOOKED_SIDES:
            raise ActionError(400, "bad_agent")
        manager = manager_of()
        if manager is None:
            raise ActionError(503, "no_manager")
        state = str(manager.install_hooks_consented(agent))
        if state == "installed":
            refresh(HOOKED_SIDES[agent])
        elif state == "pending" and manager not in watched:
            watched.add(manager)
            manager.install_finished.connect(on_finished)
        return {"agent": agent, "state": state}

    return run
