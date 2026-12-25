# -*- coding: utf-8 -*-
"""会话小鱼：每个在用的 Claude Code 会话一只临时 sprite（接线层）。

数据从 ``ClaudeCodeMonitor.session_update`` 来（见 ``pet/claude_hooks.py`` 的
``ClaudeSessionTracker``：会话第一次提问才出场、关闭会话才离场），到
``OverlayShell`` 的临时 sprite 去。主肥鱼照旧走 Agent 级的汇总状态管线——这里
只是给每个会话多一只各管各的小鱼，两条管线互不影响。

线程：监视器在 worker 线程里发信号；本类是 GUI 线程上的 QObject，
``on_session_update`` 以 bound method 连接，Qt 自动排队投递回 GUI 线程。
"""

from __future__ import annotations

import logging
import time
from typing import Any, Callable

from PySide6.QtCore import QObject, Qt, QTimer, Signal, Slot

from . import claude_hooks
from .session_fish_decisions import SessionFishDecisions

log = logging.getLogger(__name__)


def _record_awaited(key: tuple[str, str], item: dict) -> float:
    """按清单认领的本机会话：它的记录里最后说话的是不是 Claude、从哪一刻起（没有记录路径 = 不知道 = 0）。"""
    from . import session_board

    return session_board.awaiting_since_local(str((item or {}).get("transcript") or ""))


class SessionPetController(QObject):
    """``(agent_key, sessionId)`` → 一只会话小鱼：标签 + 保持动画 + 生灭。"""

    #: 忙：在这组里轮播；休息：循环这一段；做完了等用户来看：庆祝一下再东张西望。
    #: 素材库里没有的自动跳过（换了角色），一段都没有就不保持——小鱼退回普通的
    #: 随机行为，标签照常显示。
    WORK_CLIPS: tuple[str, ...] = ("写代码", "吃Token")
    REST_CLIPS: tuple[str, ...] = ("原地小憩沉眠",)
    REVIEW_CLIPS: tuple[str, ...] = ("工作状态-雀跃庆祝", "工作状态-原地踱步张望")
    #: 冻结（进程不在了的最近对话）：素材库里还没有这一段时退回休息那段并停住播放节拍——静止就是冻结
    FROZEN_CLIPS: tuple[str, ...] = ("冻结",)
    #: 「列队」的先后：要人看的在前，冻结的最后（用户 2026-11-02）
    LINEUP_RANK = {"waiting": 0, "review": 0, "working": 1, "resting": 2, "frozen": 3}
    #: 名册核对（最近 X 天的对话 ↔ 冻结的鱼）的周期；接上历史后第一次核对延后这么久——
    #: 接线发生在壳的 __init__ 里，那时 sprite 的落点 / 屏幕路由还没建好（实机 2026-11-02 启动失败）
    RECONCILE_MS = 60_000
    FIRST_RECONCILE_MS = 1_500
    PHASE_TEXT = claude_hooks.PHASE_TEXT
    AGENT_KEYS = ("claude", "claude_wsl")

    #: 在用的会话有增减 / 换阶段 / 换标签（灵动岛卡片据此刷新）
    sessions_changed = Signal()
    #: 一个会话离场了（``(agent_key, sessionId)``）：详情缓存、正开着的详情卡据此收掉
    session_gone = Signal(object)

    def __init__(self, shell, *, enabled: Callable[[], bool], parent: QObject | None = None,
                 decisions: SessionFishDecisions | None = None, keep_days: Callable[[], int] = lambda: 3,
                 clock: Callable[[], float] = time.time,
                 registry: Callable[[], dict] | None = None,
                 awaited: Callable[[tuple, dict], float] | None = None,
                 run_list_names: Callable[[], dict] | None = None) -> None:
        super().__init__(parent)
        self._shell = shell
        self._enabled = enabled
        self._keep_days = keep_days
        self._clock = clock
        # 本机运行清单里活着的会话 ``{(agent, sessionId): 认领项}``（``claude_session_info.adoptable_sessions``
        # 的形状）。冻结 = 进程不在了：清单说它还开着就不能冻结——联动通道关着（没人喂更新）时由这里
        # 按清单把它认领成活的（用户 2026-11-14：重启后正在用的对话显示「冻结」）。None = 不核对。
        self._registry = registry
        # 只要名字时的轻量读法 ``{(agent, sessionId): 名字}``：不查进程、不找记录文件（本机实测 0.6 ms，
        # 完整的认领读法 15 ms）。没给就从 ``registry`` 里取。
        self._run_list_names = run_list_names
        self._local_channel = None               # 本机 Claude Code 通道的监视器（``attach`` 之后才有）
        # 按清单认领一个休息中的会话时问一次它的记录：最后说话的是 Claude → 最后那条记录的时刻，不是 → 0
        # （``session_board.awaiting_since_local``）。只在第一次认领时问：一次读记录尾部，本机实测约 1 ms。
        self.awaited = awaited if awaited is not None else _record_awaited
        self._self_adopted: dict[tuple[str, str], dict] = {}     # 按清单认领的会话 → 上一次给的更新
        self._title_probes: dict[tuple[str, str], float] = {}    # 没名字的会话上一次去清单里找名字的时刻
        self._syncing = False
        # 用户的「关闭这只」决定（落盘、跨重启；会话再活跃就作废）
        self._decisions = decisions if decisions is not None else SessionFishDecisions(None)
        # 冻结层：最近 X 天开过、进程已不在的对话 → 一只静止的鱼（``attach_history`` 之后才有）
        self._history = None
        self._frozen: dict[tuple[str, str], Any] = {}
        self._frozen_info: dict[tuple[str, str], dict] = {}
        self._timer = QTimer(self)
        self._timer.setInterval(self.RECONCILE_MS)
        self._timer.timeout.connect(self.reconcile)
        self._pets: dict[tuple[str, str], Any] = {}
        self._phases: dict[tuple[str, str], str] = {}
        # 在用的会话登记表：与「有没有鱼」无关——功能关着、超出上限的会话也照记，
        # 灵动岛卡片要的是「有哪些会话」。
        self._sessions: dict[tuple[str, str], dict] = {}
        # 详情用的附加信息：完整工作目录、transcript 路径、最近调用的工具、当前阶段
        # 的起始时刻。不进 _sessions——那张表的内容变化会触发灵动岛刷新。
        self._extras: dict[tuple[str, str], dict] = {}
        # 回合结束了、用户还没回话的会话：显示成「等你回复」而不是「休息中」。到它的下一次提问为止——
        # 用户去看过不算回了（2026-12-17 定的）。只在内存里；重启 / 重新认领时由认领的那一方按对话记录补回来（``awaited_at``）。
        self._unseen: set[tuple[str, str]] = set()
        # 「等你回复」里不用再念的那些：按记录恢复出来的（不是刚答完）、用户去看过的。标签照旧，只是清单里带 ``quiet``，
        # 「等你时念一句」跳过它；它照样是「下一个」的候选，满员时和休息中的一样给干活的让位。
        self._quiet: set[tuple[str, str]] = set()
        # 是认领进来的、通道还没喂过它的会话：清单里带 ``adopted``。「下一个」据此分得清一个会话第一次出现就在干活，
        # 是用户刚给它发了第一句，还是肥鱼启动后把本来就在跑的认领了进来。
        self._adopted: set[tuple[str, str]] = set()
        # 该有鱼、却因为满员、被挤掉、开关关着而没有的活会话：有位置时先补它们（``_seat_fishless_live``）。
        # 只记这几种——第一次见到就在休息的、用户手动退掉的都不在这里，不会被补回来。
        self._unseated: set[tuple[str, str]] = set()
        # 用户点了「收起子肥鱼」、还没「召回」：空出来的位置不补（冻结的、认领来的都不出场），只有又活跃起来的会话
        # 自己带鱼回来。只在内存里，重启就忘。
        self.away = False

    # ------------------------------------------------------------ sprite ↔ 会话
    def key_of(self, sprite) -> tuple[str, str] | None:
        """这只 sprite 代表哪个会话（``(agent_key, sessionId)``）；不是会话小鱼 → None。"""
        for key, owned in self._pets.items():
            if owned is sprite:
                return key
        for key, owned in self._frozen.items():
            if owned is sprite:
                return key
        return None

    def sprite_of(self, key: tuple[str, str]):
        return self._pets.get(key) or self._frozen.get(key)

    def describe(self, key: tuple[str, str]) -> dict | None:
        """一个会话的已知信息：``sessions()`` 的那几项 + ``cwd / transcript / tool``。"""
        info = self._sessions.get(key)
        if info is None:
            return dict(self._frozen_info[key]) if key in self._frozen_info else None
        extras = self._extras.get(key, {})
        return {**info, **{k: v for k, v in extras.items() if k != "since"}}

    def is_frozen(self, key: tuple[str, str]) -> bool:
        return key in self._frozen

    def history_entry(self, key: tuple[str, str]):
        """这个会话在「最近的对话」里的那一行（冻结鱼恢复用）；没记录 / 没接历史 → None。"""
        return self._history.find(key) if self._history is not None else None

    def note_workspace(self, key: tuple[str, str], workspace: dict) -> bool:
        """详情里认出了这个 VS Code 会话开在哪个工作区：记进「最近的对话」，冻结后按它重开。"""
        if self._history is None or not workspace:
            return False
        note = getattr(self._history, "note_workspace", None)
        if not callable(note) or not note(key, workspace):
            return False
        entry = self.history_entry(key)
        if key in self._frozen_info and entry is not None:
            self._frozen_info[key]["workspace"] = dict(entry.workspace or {})   # 历史归一过的那份
        return True

    def since(self, key: tuple[str, str]) -> float | None:
        """当前阶段（工作中 / 等批准 / 休息中）是从什么时候开始的（Unix 秒）。

        「等你回复」与看过之后的「休息中」共用一个起点：回合结束的那一刻。"""
        return self._extras.get(key, {}).get("since")

    def lineup_rank(self, sprite) -> tuple[int, float] | None:
        """「列队」排序键 ``(状态档, 最近更新的 Unix 秒)``：状态档小的在前，同档里时间大的在前。
        不是会话小鱼 → None（壳把它们排到最后）。冻结鱼的时间是历史里最后一次活动。"""
        key = self.key_of(sprite)
        if key is None:
            return None
        if key in self._frozen:
            entry = self.history_entry(key)
            return (self.LINEUP_RANK["frozen"], float(entry.last_seen) if entry is not None else 0.0)
        phase = str((self._sessions.get(key) or {}).get("phase") or "")
        return (self.LINEUP_RANK.get(phase, self.LINEUP_RANK["resting"]), float(self.since(key) or 0.0))

    def acknowledge(self, key: tuple[str, str]) -> bool:
        """用户去看过这个会话了（点了「跳到对话」）：它还是「等你回复」——看过不等于回了——但不用再念它。

        返回是否真的改了——本来就不在等回复、已经看过、不认识返回 False。"""
        if key not in self._sessions or key not in self._unseen or key in self._quiet:
            return False
        self._quiet.add(key)
        log.info("会话已看过，不再念 agent=%s session=%s", key[0], key[1][:8])
        self.sessions_changed.emit()
        return True

    def dismiss(self, sprite) -> bool:
        """用户关掉这只：小鱼离场，决定落盘；到这个会话再活跃（提问 / 等批准）为止不再为它生小鱼。"""
        key = self.key_of(sprite)
        return self.dismiss_key(key) if key is not None else False

    def dismiss_key(self, key: tuple[str, str]) -> bool:
        """同 ``dismiss``，按会话的键：没有鱼的会话（超上限、还没出场）也记下决定——会话看板的「完成 / 搁置」走这里。

        关掉 = 用户说过现在不管它：它也不再算「等你回复」（落回休息中，不是「下一个」的候选），之后重新认领时
        也不按对话记录恢复（``_presented_phase``）。它再活跃时决定作废，下一次答完照常重新等。已经关着的返回 False。"""
        key = (str(key[0]), str(key[1]))
        info = self.describe(key) or {}
        if not self._decisions.dismiss(key, title=claude_hooks.session_label(key[0], info) if info else ""):
            return False
        log.info("用户关掉会话小鱼 agent=%s session=%s", key[0], key[1][:8])
        if key in self._frozen:
            self._retire_frozen(key)
        else:
            self._retire(key)
        if key in self._unseen and key in self._sessions:
            self._unseen.discard(key)
            self._quiet.discard(key)
            self._apply_update(key[0], {**self._sessions[key], **self._extras.get(key, {})})   # 回放：这回算出来是休息中
        return True

    def retitle(self, key: tuple[str, str], title: str) -> bool:
        """把一个在场会话的标题改成 ``title``（头顶的名字、灵动岛清单随之更新）。

        用在「读会话记录时发现用户改过名」：hook 要到下一轮对话才会把新名字报上来，
        会话空闲期间改的名字先由这里补上。返回是否真的改了。"""
        info = self._sessions.get(key)
        title = str(title or "").strip()
        if info is None or not title or info.get("title") == title:
            return False
        self._apply_update(key[0], {**info, **self._extras.get(key, {}), "title": title})   # 不算通道喂的：照旧跟着清单走
        return True

    def remodel(self, key: tuple[str, str], model: str) -> bool:
        """把一个在场会话在用的模型改成 ``model``（头顶的桂冠随之更新）。

        用在「读会话记录时发现模型换了」：hook 只在回合开始 / 结束时报模型，会话中途
        换了模型（/model、/fast）的那一轮，hook 报的还是上一轮的；详情卡是当场读记录，
        先由这里把桂冠对上。读不到模型（空串）不算换。返回是否真的改了。"""
        model = str(model or "").strip()
        if key not in self._sessions or not model:
            return False
        extras = self._extras.setdefault(key, {})
        if extras.get("model") == model:
            return False
        extras["model"] = model
        sprite = self._pets.get(key)
        if sprite is not None and self._shell.is_session_pet(sprite):
            self._shell.set_session_pet_caption(sprite, sprite.caption, tone=sprite.caption_tone,
                                                badge=self._badge_for(key), host=sprite.caption_host)
        return True

    def _badge_for(self, key: tuple[str, str]) -> str:
        """这个会话的小鱼该戴什么：跑着配置里点名的模型 → ``crown``；否则没有。"""
        from . import session_crown

        config = getattr(self._shell, "_config", None)          # 配置挂在壳上（控制器自己不持有）
        agent_cfg = (config.get("agent_link") if config is not None else None) or {}
        tokens = agent_cfg.get(session_crown.CONFIG_KEY)
        model = self._extras.get(key, {}).get("model", "")
        return "crown" if session_crown.is_crowned(model, session_crown.normalize_tokens(tokens)) else ""

    def _host_for(self, key: tuple[str, str]) -> str:
        """这个会话从哪开的（``vscode`` / ``desktop`` / ``terminal`` / ``wsl`` / ``script`` / 空）：标签最左边的
        图标。入口来自 hook 事件 / 运行清单（``entrypoint``），WSL 通道的会话没有入口也算 ``wsl``；规则与
        详情卡同一份（``claude_session_info.host_kind``）。"""
        from . import claude_session_info

        return claude_session_info.host_kind(self._extras.get(key, {}).get("entrypoint", ""), key[0] == "claude_wsl")   # Antigravity、Gemini 靠入口认

    def refresh_badges(self) -> None:
        """「桂冠给哪个模型」改了：在场的小鱼当场换。"""
        for key, sprite in self._pets.items():
            if key in self._sessions and self._shell.is_session_pet(sprite):
                self._shell.set_session_pet_caption(sprite, sprite.caption, tone=sprite.caption_tone,
                                                    badge=self._badge_for(key), host=sprite.caption_host)

    def sessions(self) -> list[dict]:
        """在用的会话：``{"agent", "sessionId", "phase", "title", "project"}``，按出场先后。

        「等你回复」里不用再念的（``_quiet``）多带两项：``quiet: True`` 和 ``since``（从哪一刻起等：恢复出来的是
        最后那条记录的时刻）。认领进来、通道还没喂过的多带 ``adopted: True``。别的行不带，样子和以前一样。"""
        return [{"agent": key[0], **info,
                 **({"quiet": True, "since": self.since(key)} if key in self._quiet and info.get("phase") == "review" else {}),
                 **({"adopted": True} if key in self._adopted else {})}
                for key, info in self._sessions.items()]

    def attach(self, manager) -> None:
        """订阅联动管理器里两个 Claude Code 通道的逐会话更新。"""
        monitors = getattr(manager, "monitors", None) or {}
        self._local_channel = monitors.get("claude")
        for key in self.AGENT_KEYS:
            signal = getattr(monitors.get(key), "session_update", None)
            if signal is not None:
                # 排队送：通道停掉时「离场」是在 GUI 线程上发的，不能插到监视线程已经发出、还没送到的前面
                signal.connect(self.on_session_update, Qt.ConnectionType.QueuedConnection)

    def send_away(self) -> None:
        """「收起子肥鱼」：在场的全部离场，位置空着，等 ``recall``。不是「关闭这只」——不落决定，也不影响「等你回复」。"""
        if not self._pets and not self._frozen:
            return                               # 本来就没有会话小鱼：没什么可召回的
        self.clear()
        self.away = True

    def recall(self) -> None:
        """「召回子肥鱼」：退掉的活会话先补位，再按名册补冻结的（``_reconcile_roster``）。"""
        if not self.away:
            return
        self.away = False
        if not self._enabled():
            return
        self._seat_fishless_live()
        self.reconcile()

    def clear(self) -> None:
        """所有会话小鱼离场（功能被关掉时）；再打开时在场的那些先补回来（``_unseated``）。"""
        self.away = False
        for key in list(self._pets):
            if self._shell.is_session_pet(self._pets[key]):      # 用户自己退掉的不算
                self._unseated.add(key)
            self._retire(key)
        for key in list(self._frozen):
            self._retire_frozen(key)

    # ------------------------------------------------------------ 冻结层：最近 X 天的对话
    def attach_history(self, service) -> None:
        """接上「最近的对话」：它变了、每隔一会儿、每次会话更新后，都核对一遍名册。"""
        self._history = service
        self._decisions.load()
        changed = getattr(service, "changed", None)
        if changed is not None:
            changed.connect(self.reconcile)
        self._timer.start()
        QTimer.singleShot(self.FIRST_RECONCILE_MS, self, self.reconcile)     # 别在壳的构造里就生鱼

    def _roster(self) -> list:
        """该冻结的对话：最近 ``keep_days`` 天开过、现在不在用的，最近的在前。"""
        if self._history is None:
            return []
        try:
            days = max(1, min(30, int(self._keep_days())))
        except (TypeError, ValueError):
            days = 3
        cutoff = self._clock() - days * 86400.0
        rows = [e for e in self._history.entries() if e.last_seen >= cutoff and e.key not in self._sessions]
        rows.sort(key=lambda e: -e.last_seen)
        return rows

    @Slot()
    def reconcile(self) -> None:
        """先按运行清单认领没人喂的活会话，再核对名册（见 ``_reconcile_roster``）。"""
        if self._history is None or self._syncing:
            return                               # 认领途中历史变了（同步信号）：认领完会核对
        self._sync_registry()
        self._reconcile_roster()

    def _sync_registry(self) -> None:
        """运行清单里活着、却没有联动通道在喂的会话：按清单的状态认领成活的鱼、跟着清单换阶段，
        进程走了（清单里没了）就按 ``gone`` 收掉——它随即落进名册成为冻结鱼。通道喂过的会话一律不碰：
        阶段和离场都归通道。完整读法要查进程、找记录文件，约 15 ms，在 GUI 线程上跑：本机通道开着、这里又
        没有认领过的会话时不读，只给没名字的会话用轻量读法找名字。"""
        if self._registry is None:
            return
        channel = self._local_channel
        if channel is not None and channel.is_running() and not self._self_adopted:
            for key in [key for key, info in self._sessions.items() if key[0] == "claude" and not info["title"]]:
                self.retitle(key, self._run_list_title(key))
            return
        try:
            live = dict(self._registry() or {})
        except Exception:  # noqa: BLE001 - 读不了清单只是少一条线索
            log.debug("会话小鱼：读取运行清单失败", exc_info=True)
            return
        self._syncing = True
        try:
            for key in list(self._self_adopted):
                if key not in live:
                    self._self_adopted.pop(key, None)
                    log.info("会话进程已不在（运行清单）agent=%s session=%s", key[0], key[1][:8])
                    self._apply_update(key[0], {"sessionId": key[1], "phase": "gone"})
            for key, item in live.items():
                if key in self._sessions and key not in self._self_adopted:
                    if not self._sessions[key].get("title") and item.get("title"):
                        self.retitle(key, str(item["title"]))   # 通道没报出名字：用清单里的（桌面版侧栏上那个）
                    continue                     # 阶段和离场归通道
                update = {"sessionId": key[1], "adopted": "1",
                          **{name: str(item.get(name) or "") for name in
                             ("phase", "title", "project", "cwd", "transcript", "entrypoint", "host_session")}}
                if not update["title"]:
                    entry = self.history_entry(key)
                    update["title"] = entry.title if entry is not None else ""
                previous = self._self_adopted.get(key)
                if previous == update:
                    continue                     # 清单没变
                self._self_adopted[key] = update
                if previous is None:
                    log.info("从运行清单认领会话小鱼 agent=%s session=%s phase=%s",
                             key[0], key[1][:8], update["phase"])
                    if update["phase"] == "resting" and key not in self._sessions:
                        update = {**update, "awaited_at": self._ask_record(key, item)}   # 不存进 _self_adopted：只问这一次
                self._apply_update(key[0], update)
                record = getattr(self._history, "on_session_update", None)
                if callable(record):
                    record(key[0], update)      # 桌面版 id 记进历史：将来冻结了还能深链回去
        finally:
            self._syncing = False

    def _reconcile_roster(self) -> None:
        """名册 = 在用的会话 ∪ 最近 X 天的对话。不在名册里的关闭决定忘掉；该冻结的生鱼、不该的收走。"""
        if self._history is None:
            return
        rows = self._roster()
        wanted = {e.key: e for e in rows}
        self._decisions.prune([*self._sessions, *wanted])
        for key in list(self._frozen):
            if key not in wanted or self._decisions.is_dismissed(key) or not self._enabled():
                self._retire_frozen(key)
        if not self._enabled() or self.away:
            return
        self._seat_fishless_live()
        shell = self._shell
        for entry in rows:
            key = entry.key
            if key in self._frozen or self._decisions.is_dismissed(key):
                continue
            try:
                sprite = shell.spawn_session_pet(key)
            except Exception:  # noqa: BLE001 - 冻结鱼是锦上添花，生不出来不能把壳带倒
                log.exception("冻结的会话小鱼生成失败")
                break
            if sprite is None:
                break                                # 到上限：更早的对话排不进来
            self._frozen[key] = sprite
            self._frozen_info[key] = {"sessionId": key[1], "phase": "frozen", "title": entry.title,
                                      "project": entry.project or entry.folder, "cwd": entry.cwd,
                                      "entrypoint": entry.entrypoint, "host_session": entry.host_session,
                                      "distro": entry.distro, "workspace": dict(entry.workspace or {})}
            shell.set_session_pet_caption(
                sprite, f"{claude_hooks.session_label(key[0], self._frozen_info[key])} · {self.PHASE_TEXT['frozen']}",
                tone="frozen", host=entry.host)
            if not self._hold(sprite, self.FROZEN_CLIPS):
                self._hold(sprite, self.REST_CLIPS)
                sprite.set_frozen(True)              # 没有「冻结」素材：停在休息的姿势上不动
            log.info("冻结的会话小鱼出场 agent=%s session=%s", key[0], key[1][:8])

    def _seat_fishless_live(self) -> None:
        """开着却没鱼的会话（超上限排在外面的、给干活的让过位的，见 ``_unseated``）：有空位或有冻结鱼可挤时
        先补上——活的优先于冻结的。把登记表里的内容按认领回放（休息中的也能出场；按休息中回放只挤冻结鱼），
        回放途中不再进名册核对（``_syncing``）。"""
        self._unseated &= set(self._sessions)
        waiting = [key for key in self._sessions if key in self._unseated and key not in self._pets]
        if not waiting:
            return
        syncing, self._syncing = self._syncing, True
        try:
            for key in waiting:
                if key not in self._sessions or key in self._pets:
                    continue
                self._apply_update(key[0], {**self._sessions[key], "adopted": "1"})
                if key not in self._pets:
                    break                            # 没位置了：更晚的也排不进来
        finally:
            self._syncing = syncing

    def _hold(self, sprite, clips: tuple[str, ...]) -> bool:
        """保持一组动画；素材库不认这些段名（换了角色 / 测试替身）就当没有，不让异常传出去。"""
        try:
            return bool(self._shell.behavior.hold(sprite, clips))
        except Exception:  # noqa: BLE001
            log.debug("会话小鱼：保持 %s 失败", clips, exc_info=True)
            return False

    def _retire_frozen(self, key: tuple[str, str]) -> None:
        sprite = self._frozen.pop(key, None)
        self._frozen_info.pop(key, None)
        if sprite is not None and self._shell.is_session_pet(sprite):
            self._shell.remove_session_pet(sprite)
            log.info("冻结的会话小鱼离场 agent=%s session=%s", key[0], key[1][:8])
        self.session_gone.emit(key)

    def _make_room(self, phase: str) -> bool:
        """活的会话要出场、上限满了：最旧的那只冻结鱼让位；没有冻结鱼、而进来的会话在干活
        （工作中 / 等批准）时，休息最久的那只「休息中」活鱼让位（会话照记，再干活时同样挤回来）。

        刚答完、还没看过的「等你回复」和在干活的鱼不让；不用再念的「等你回复」（``_quiet``：恢复出来的、看过的）
        和休息中的一样让——按记录恢复之后开着的对话大多是等你回复，都不让的话干活的又没有鱼了。
        认领来的休息中会话只挤冻结鱼——否则每轮认领互相挤来挤去。"""
        if self._frozen:
            seen = {key: float(getattr(self.history_entry(key), "last_seen", 0.0)) for key in self._frozen}
            self._retire_frozen(min(seen, key=seen.get))
            return True
        if phase not in ("working", "waiting"):
            return False
        resting = [key for key in self._pets if (self._sessions.get(key) or {}).get("phase") == "resting"
                   or ((self._sessions.get(key) or {}).get("phase") == "review" and key in self._quiet)]
        if not resting:
            return False
        victim = min(resting, key=lambda key: float(self.since(key) or 0.0))
        log.info("会话小鱼给干活的会话让位 agent=%s session=%s", victim[0], victim[1][:8])
        self._retire(victim)
        self._unseated.add(victim)
        return True

    def _retire(self, key: tuple[str, str]) -> None:
        sprite = self._pets.pop(key, None)
        self._phases.pop(key, None)
        if sprite is not None and self._shell.is_session_pet(sprite):
            self._shell.remove_session_pet(sprite)
            log.info("会话小鱼离场 agent=%s session=%s", key[0], key[1][:8])

    def _ask_record(self, key: tuple[str, str], item: dict) -> float:
        try:
            return float(self.awaited(key, item) or 0.0)
        except Exception:  # noqa: BLE001 - 读不了记录只是认成休息中
            log.debug("会话小鱼：认领时读对话记录失败", exc_info=True)
            return 0.0

    def _presented_phase(self, key: tuple[str, str], phase: str, previous: str, awaited: float = 0.0) -> str:
        """收敛器报的阶段 → 显示的阶段：回合结束后、用户回话之前是 ``review``。

        收敛器只知道「回合结束了」（``resting``）；「用户回了没有」是这一层的事。
        刚从干活 / 等批准转入休息的会话记为在等回复，到它的下一次提问为止（``acknowledge`` 不结束它，只让它安静）。
        ``awaited``：这是一次认领、认领的那一方查过记录说最后说话的是 Claude（> 0）——肥鱼启动时就已经停着的会话
        靠它认成在等回复；它是恢复出来的，不是刚答完，所以一进来就是安静的。用户关掉的（``dismiss_key``）不恢复。"""
        if phase == "review":       # 把自己登记表里的内容回放进来（retitle）
            phase = "resting"
        if phase != "resting":
            self._unseen.discard(key)
            self._quiet.discard(key)
            return phase
        if previous in ("working", "waiting"):
            self._unseen.add(key)
            self._quiet.discard(key)
            log.info("会话回合结束，等用户回话 agent=%s session=%s", key[0], key[1][:8])
        elif not previous and awaited > 0 and not self._decisions.is_dismissed(key):
            self._unseen.add(key)
            self._quiet.add(key)
            log.info("认领的会话记录里最后说话的是 Claude，等用户回话 agent=%s session=%s", key[0], key[1][:8])
        return "review" if key in self._unseen else "resting"

    #: 一个没名字的会话多久才再去运行清单里找一次名字（秒）：CLI 起的对话可能一直没有
    TITLE_PROBE_S = 30.0

    def _run_list_title(self, key: tuple[str, str]) -> str:
        """联动通道报来的会话没有标题：读一次运行清单（本机约 0.6 ms），用桌面版 / Claude Code 给它起的名字。
        同一个会话 ``TITLE_PROBE_S`` 秒内只读一次，找不到就等下一次。"""
        if self._registry is None and self._run_list_names is None:
            return ""
        now = self._clock()
        if now - self._title_probes.get(key, -self.TITLE_PROBE_S) < self.TITLE_PROBE_S:
            return ""
        self._title_probes[key] = now
        try:
            if self._run_list_names is not None:
                title = str(dict(self._run_list_names() or {}).get(key) or "")
            else:
                title = str((dict(self._registry() or {}).get(key) or {}).get("title") or "")
        except Exception:  # noqa: BLE001 - 读不了清单只是少一个名字
            log.debug("会话小鱼：读取运行清单里的名字失败", exc_info=True)
            return ""
        if title:
            log.info("会话名取自运行清单 agent=%s session=%s", key[0], key[1][:8])
        return title

    @Slot(str, object)
    def on_session_update(self, agent_key, update) -> None:
        """联动通道的逐会话更新：从此这个会话归通道管（运行清单不再替它认领 / 换阶段）。"""
        if isinstance(update, dict):
            key = (str(agent_key), str(update.get("sessionId") or ""))
            self._self_adopted.pop(key, None)
            if not update.get("adopted"):
                self._adopted.discard(key)
        self._apply_update(agent_key, update)

    def _apply_update(self, agent_key, update) -> None:
        if not isinstance(update, dict):
            return
        key = (str(agent_key), str(update.get("sessionId") or ""))
        phase = str(update.get("phase") or "")
        if phase != "gone" and phase not in self.PHASE_TEXT:
            return
        if phase == "gone":
            changed = self._sessions.pop(key, None) is not None
            self._extras.pop(key, None)
            self._title_probes.pop(key, None)
            self._unseen.discard(key)
            self._quiet.discard(key)
            self._adopted.discard(key)
            self.session_gone.emit(key)
        else:
            previous_info = self._sessions.get(key)
            previous_phase = previous_info["phase"] if previous_info is not None else ""
            try:
                awaited = float(update.get("awaited_at") or 0.0) if update.get("adopted") else 0.0
            except (TypeError, ValueError):
                awaited = 0.0
            was_quiet = key in self._quiet
            if update.get("adopted") and previous_info is None:
                self._adopted.add(key)
            phase = self._presented_phase(key, phase, previous_phase, awaited)
            # hook 截不到标题时报空串：那不是「没名字了」，已知的留着；一直没有就去运行清单里找桌面版给的名字
            title = (str(update.get("title") or "") or (previous_info or {}).get("title", "")
                     or ("" if update.get("adopted") else self._run_list_title(key)))
            if update.get("settled") and phase == "review":
                self._unseen.discard(key)        # 通道说答完时、或之后用户看过了，而这一家看过就不算等（Gemini）
                self._quiet.discard(key)
                phase = "resting"
            if update.get("viewed") and key in self._unseen:
                self._quiet.add(key)             # 通道说用户已经看过了（Antigravity 自己记着）：不再念它
            info = {"sessionId": key[1], "phase": phase, "title": title, "project": str(update.get("project") or "")}
            changed = previous_info != info or was_quiet != (key in self._quiet)
            self._sessions[key] = info
            extras = self._extras.setdefault(key, {})
            for name in ("cwd", "transcript", "tool", "model", "entrypoint", "host_session"):
                if update.get(name):
                    extras[name] = str(update[name])
            if previous_phase != phase:
                # 恢复出来的等你回复：起点是最后那条记录的时刻，不是认领它的这一刻
                extras["since"] = awaited if phase == "review" and not previous_phase and awaited > 0 else self._clock()
            if phase in ("working", "waiting") and self._decisions.revive(key):
                log.info("会话又活跃了，关闭决定作废 agent=%s session=%s", key[0], key[1][:8])
        if changed:
            self.sessions_changed.emit()
        if key in self._frozen:
            self._retire_frozen(key)         # 进程回来了（或被判定没了）：冻结的那只先走，下面按活的规则重生
        shell = self._shell
        sprite = self._pets.get(key)
        if sprite is not None and not shell.is_session_pet(sprite):
            # 用户手动把这只退掉了（「退出这只」/「收起子肥鱼」）：忘掉它
            self._pets.pop(key, None)
            self._phases.pop(key, None)
            sprite = None
        if phase == "gone" or not self._enabled() or self._decisions.is_dismissed(key):
            if phase == "gone" or self._decisions.is_dismissed(key):
                self._unseated.discard(key)
            elif phase in ("working", "waiting") or update.get("adopted"):
                self._unseated.add(key)      # 只是开关关着：打开时补上
            self._retire(key)
            self._after_update()
            return
        if sprite is None:
            if phase in ("resting", "review") and not update.get("adopted"):
                self._after_update()
                return  # 没赶上它干活（或刚被退掉）：不凭空生一只，等它下次提问（从清单认领来的例外：它确实开着）
            if self.away and phase in ("resting", "review"):
                self._unseated.add(key)
                self._after_update()
                return  # 用户刚把小肥鱼都退了：这只等「召回」（或它自己又活跃起来）
            sprite = shell.spawn_session_pet(key)
            if sprite is None and self._make_room(phase):
                sprite = shell.spawn_session_pet(key)
            if sprite is None:
                self._unseated.add(key)
                self._after_update()
                return  # 到上限：这个会话只体现在主肥鱼的汇总状态里，有位置时补上
            self._unseated.discard(key)
            self._pets[key] = sprite
            log.info("会话小鱼出场 agent=%s session=%s（在场 %d 只）", key[0], key[1][:8], len(self._pets))
        shell.set_session_pet_caption(
            sprite, f"{claude_hooks.session_label(key[0], self._sessions[key])} · {self.PHASE_TEXT[phase]}",
            tone=phase, badge=self._badge_for(key), host=self._host_for(key))
        previous = self._phases.get(key)
        if previous == phase:
            self._after_update()
            return  # 只是标签变了：不重启正在播的动画
        self._phases[key] = phase
        if phase == "resting":
            clips = self.REST_CLIPS
        elif phase == "review":
            clips = self.REVIEW_CLIPS
        elif phase == "working" or previous is None:
            clips = self.WORK_CLIPS
        else:
            self._after_update()
            return  # 干活途中转入等批准：姿势不变，只换标签
        if not shell.behavior.hold(sprite, clips):
            log.debug("会话小鱼：素材库里没有 %s，退回随机行为", clips)
        self._after_update()

    def _after_update(self) -> None:
        """会话有增减之后核对一次名册（会话没了 → 它的对话可能该冻结；回来了 → 冻结的该走）。
        按运行清单认领途中不核对：认领完 ``reconcile`` 自己核对一次。"""
        if self._history is not None and not self._syncing:
            self._reconcile_roster()
