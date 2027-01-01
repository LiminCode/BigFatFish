# -*- coding: utf-8 -*-
"""应用里的「打开配置全景」：后台采集、分两段发布、在 GUI 线程打开浏览器。

点一下之后：
1. 第一段采 Windows 这一侧（约 0.15 秒），WSL 那一侧先用上一轮的结果（没有就显示「正在探测…」），
   发布出去并打开浏览器——用户几乎立刻看到图。
2. 第二段去 WSL 里探测（``claude mcp list`` 逐个体检，6 秒上下），探完再发布一次。

**发布**是两件事：把数据交给本机服务（页面带着令牌向 ``/api/graph`` 要），同时写一份离线快照
（``panorama.html``，肥鱼没开时也能看）。浏览器打开的是本机服务的网址；服务起不来时退回打开快照文件。

本机服务跟着肥鱼起停，端口和令牌记在数据目录的 ``panorama-session.json`` 里：肥鱼重启后（``resume()``，启动时调）
用回同一个端口、同一个令牌，开着的标签页自己重连上来。重连时发布台是空的，服务就安静地采一轮给它（``collect_quietly``，
不开浏览器）。

两段都在一条 daemon 线程里；结果经信号排队回 GUI 线程（``ConfigBackupSync`` 同一个模式）。
配置在 GUI 线程上拷贝一份再交给线程，线程不碰活的 ``Config``。本机服务有自己的线程，只从发布台
（``feed.Feed``）取数据、等数据；每次发布是整份替换，不原地改。

**晚到的旧事实不盖新的。** 一轮采集、只重探一侧、设置改动后的重画会撞在一起，而探一次要几秒：发布在一把锁里排队，
体检结论和功能设置永远用界面线程上最近一次读到的，重探只换自己那一侧；一轮途中要的重探记下来，这一轮结束再做。
"""
from __future__ import annotations

import copy
import logging
import secrets
import threading
import time
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QObject, QThread, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QApplication

from . import SESSION_FILE, features, probes, render, reports, settings_api, sources
from .actions import ActionError
from .feed import Feed
from .settings_api import Busy

log = logging.getLogger(__name__)
#: 图标照看者表里全景图自己那一页的键（报告名都不是空串）
MAIN_PAGE = ""
#: 刚开出去的窗要过一会儿才出现在桌面上：这几秒里再点一次当成同一次，不另开
OPENING_S = 3.0


def _spawn_thread(target: Callable[[], None]) -> None:
    threading.Thread(target=target, daemon=True, name="pet-panorama").start()


def _open_in_browser(target: str) -> bool:
    """``target`` 是本机服务的网址，或者快照文件的路径。"""
    url = QUrl(target) if target.startswith("http://") else QUrl.fromLocalFile(target)
    return QDesktopServices.openUrl(url)


def _open_in_app_window(url: str) -> bool:
    from .app_window import open_app_window

    return open_app_window(url)


def _find_windows(title: str) -> list[int]:
    from . import app_window

    return app_window.find_windows(title)


def _focus_window(hwnd: int) -> bool:
    from . import app_window

    return app_window.focus_window(hwnd)


def _secret_get(ref: str) -> str:
    from ..chat.models import SecretStore

    return SecretStore().get(ref)


def _secret_set(ref: str, value: str) -> bool:
    from ..chat.models import SecretStore

    return bool(SecretStore().set(ref, value))


def _secret_delete(ref: str) -> bool:
    from ..chat.models import SecretStore

    return bool(SecretStore().delete(ref))


def _known_group(config, group_id: str) -> bool:
    """有这一组设置吗（网址里只放认识的组名）。"""
    from .. import settings_table

    try:
        settings_table.resolve(config, group_id)
    except KeyError:
        return False
    return True


class _GuiCall:
    """请求线程交给界面线程办的一件事，和等它办完用的那把锁。见 ``PanoramaService.on_gui``。"""

    def __init__(self, work: Callable[[], object]) -> None:
        self.work = work
        self.done = threading.Event()
        self.lock = threading.Lock()
        self.started = False
        self.cancelled = False
        self.result: object = None
        self.error: BaseException | None = None


class PanoramaService(QObject):
    """``finished(成功?, 快照路径或出错说明)``：一轮（含 WSL 那一段）结束。"""

    finished = Signal(bool, str)
    _stage = Signal(int, str, str)           # worker 线程 → GUI 线程：(第几轮, "page" | "done" | "error", 路径或说明)
    _call = Signal(object)                   # 请求线程 → GUI 线程：一个 _GuiCall
    _page_loaded = Signal(str)               # 请求线程 → GUI 线程：这份报告的页面刚载入 / 刷新（应用窗口要重新照看图标）
    GUI_TIMEOUT = 10.0                       # 请求线程等界面线程办一件事，最多等这么久

    def __init__(self, config, *, health: Callable[[], tuple[str, str]] | None = None,
                 secret_get: Callable[[str], str] | None = None, secret_set: Callable[[str, str], bool] | None = None,
                 secret_delete: Callable[[str], bool] | None = None,
                 windows: Callable[..., dict] | None = None,
                 wsl: Callable[[], dict] | None = None, write: Callable[[dict, Path], Path] | None = None,
                 open_page: Callable[[str], object] | None = None, open_app: Callable[[str], bool] | None = None,
                 spawn: Callable | None = None, find_windows: Callable[[str], list[int]] | None = None,
                 focus_window: Callable[[int], bool] | None = None, clock: Callable[[], float] = time.monotonic,
                 server=None, apply: Callable[[], object] | None = None, audit=None,
                 actions: dict | None = None, reports: dict | None = None, icon_keeper: Callable | None = None,
                 audio: Callable[[str], Path | None] | None = None, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._config = config
        self._health = health or (lambda: ("unknown", ""))
        self._secret_get = secret_get or _secret_get
        self._secret_set = secret_set or _secret_set        # 页面上存密钥（只进不出，ADR 0034）
        self._secret_delete = secret_delete or _secret_delete      # 删模型服务时连它的 Key 一起
        self._refreshes = {"win": 0, "wsl": 0}              # 每一侧重探的编号：先起的后回来，不许盖掉新的
        self._refresh_after: set[str] = set()               # 一轮采集途中要重探的那几侧：等这一轮结束再探
        self._windows = windows or probes.windows_side
        self._wsl = wsl or probes.wsl_side
        self._write = write or render.write                 # (图, 目录) → 快照路径
        self._open_page = open_page or _open_in_browser
        # 应用窗口：全景图自己那一页（_open_main）和 provider 标了 window = "app" 的报告（open_report）用它开。
        # 只换了 open_page 的调用方（测试、旧接线）没有应用窗口可开——不然会在那台机器上真起一个 Chrome。
        self._open_app = open_app or (_open_in_app_window if open_page is None else (lambda url: False))
        # 一张页一扇窗：按标题找开着的那扇，调到前面（_open_window）。换了 open_page / open_app 的调用方同样碰不到真窗口。
        real = open_page is None and open_app is None
        self._find_windows = find_windows or (_find_windows if real else (lambda title: []))
        self._focus_window = focus_window or (_focus_window if real else (lambda hwnd: False))
        self._clock = clock
        self._opened_at: dict[str, float] = {}  # 页 → 上一次开出新窗的时刻（见 OPENING_S）
        self._dead_windows: set[int] = set()    # 服务换了端口 / 令牌之前就开着的窗：里面是旧地址，接不上了，不复用
        self._goto: dict[str, dict] = {}        # 页 → 请开着的那一页翻到哪：{"id", "to"}，跟着数据发布（client.js 的 follow）
        self._spawn = spawn or _spawn_thread
        self._server = server                   # 第一次要开页面时才创建（见 _page_target）
        self._server_started = False
        self._theme = "dark"                    # 肥鱼的明暗：只在界面线程上读（要问系统调色板），发布时带给页面
        self._feed = Feed()                     # 发布台：采集线程往上放，本机服务的请求线程来取、来等
        self._publishing = threading.RLock()    # 采集线程和界面线程都会发布：从「拿最近那份事实」到「交给发布台」一次一个
        self._generation = 0
        self._busy = False
        self._last_wsl: dict | None = None      # 上一轮 WSL 的结果：下一次打开先拿它垫着
        self._last_wsl_seconds: float | None = None
        self._apply = apply                     # 设置改完之后要跑的应用链（应用传进来：_apply_external_config_change）
        self._audit = audit                     # 审计记录；不给就用数据目录里那一份（第一次用到时才建）
        self.actions: dict = dict(actions or {})   # 页面上的动作：名字 → 处理器（见 actions.py），应用登记
        self._reports: dict = dict(reports or {})  # 报告页：名字 → provider（见 reports.py），应用登记
        self._audio = audio                     # 朗读的音频：标识 → 文件（ReadingService.audio_path，界面线程上查）；None = 没接
        self._report_feeds = {name: Feed() for name in self._reports}   # 每份报告自己的发布台（页面挂在上面等更新）
        # 每份报告用哪种外壳 / 哪套界面文字：provider 函数的 page 属性（report = 简报那张页，notes = 笔记页）
        self._report_pages = {name: str(getattr(provider, "page", "") or "report") for name, provider in self._reports.items()}
        self._report_locks = {name: threading.Lock() for name in self._reports}   # off_gui 的报告在请求线程上做：同一份排队，不同的互不等
        self._api_health: dict | None = None                       # 体检器此刻的结论：每次发布都用它，见 health_changed
        self._features: dict | None = None                         # 界面线程上最近一次读到的功能设置：每次发布都用它
        self._last_published: tuple[dict, Path] | None = None       # 上一次发布用的事实和快照目录：设置改了之后拿它重画
        self._focus = ""                        # 这次打开要直接翻到的那一组设置（只用一次）
        self._show_page = True                  # 这一轮第一段发布后开不开浏览器（安静的一轮不开）
        self._stage.connect(self._on_stage)
        self._call.connect(self._run_call)      # 从别的线程 emit 时自动排队到本对象所在的界面线程
        # 应用窗口的图标照看（window_icon.py）：报告名 → keeper，第一次要用时才建
        self._make_icon_keeper = icon_keeper or self._default_icon_keeper
        self._icon_keepers: dict = {}
        self._stopped = False                   # stop() 过了：排着队迟到的「页面载入了」不许再把图标照看起来
        self._page_loaded.connect(self._on_page_loaded)
        app = QApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self.stop)

    @property
    def page_path(self) -> Path:
        return Path(self._config.dir) / render.OUT_SUBDIR / render.PAGE_NAME

    @property
    def session_path(self) -> Path:
        return Path(self._config.dir) / SESSION_FILE

    def resume(self) -> bool:
        """（界面线程，启动时）用过配置全景（会话文件在）就把本机服务按上次的端口和令牌起起来，开着的标签页好重连。
        不采集、不开浏览器；从没用过就什么都不做。返回服务是否在跑。"""
        if self._server is not None and self._server.running:
            return True
        if not self.session_path.is_file():
            return False
        return bool(self._server_url("/"))

    def collect_quietly(self) -> bool:
        """（界面线程）采一轮、照常发布，但不开浏览器：开着的标签页重连上来、发布台却是空的时候用。返回是否发起了。"""
        return self.open(show=False)

    def is_busy(self) -> bool:
        return self._busy

    def graph_payload(self) -> bytes | None:
        """最近一次发布的数据；还没发布过是 ``None``。"""
        return self._feed.latest()

    def stop(self) -> None:
        """应用要退出：在跑的那一轮作废（它写完的文件留着，只是不再打开浏览器、不再报完成），本机服务停掉。

        先关发布台：页面挂着的「等新数据」请求立刻放回去，服务才停得干净。
        """
        self._stopped = True
        self._generation += 1
        self._busy = False
        self._refresh_after.clear()
        for keeper in self._icon_keepers.values():
            keeper.release()                    # 肥鱼画的图标随进程没了：先把浏览器自己的还回去
        self._feed.close()
        for feed in self._report_feeds.values():
            feed.close()
        if self._server is not None:
            try:
                self._server.stop()
            except Exception:  # noqa: BLE001 - 退出路径上不抛
                log.exception("配置全景：停本机服务失败")

    def open(self, focus: str = "", *, show: bool = True) -> bool:
        """采一轮并打开页面；返回是否真的发起了新一轮。上一轮还没跑完时只把现有页面再打开一次。

        ``focus``：页面画完就直接翻到的那一组设置（设置表里的组 id）。不在设置表里的不认，当没给。
        ``show``：假 = 安静的一轮，照常发布，不开浏览器（见 ``collect_quietly``）。
        """
        if not show:
            if self._busy:
                return False
        else:
            self._focus = focus if focus and _known_group(self._config, focus) else ""
            if self._focus:
                self._go_to(MAIN_PAGE, self._focus)
        if self._busy:
            if self._feed.latest() is not None or self.page_path.is_file():
                if self._focus:
                    self._republish()           # 开着的那一页靠数据知道要翻到哪：不等这一轮跑完
                self._open_main(self._page_target(str(self.page_path)))
            else:
                self._show_page = True          # 在路上的是安静的一轮，还没发布过：等它第一段发布时替用户开
            return False
        try:
            cfg = copy.deepcopy(self._config.data)
            cfg_path, out_dir = Path(self._config.path), self.page_path.parent
            health = tuple(self._health())
            self._note_health(health)
            self._features = features.read_all(cfg)
            self._theme = reports.theme(self._config)
        except Exception:  # noqa: BLE001 - 配置读坏了也不能让菜单项抛异常
            log.exception("配置全景：读取配置失败")
            return False
        self._generation += 1
        generation = self._generation
        previous, previous_seconds = self._last_wsl, self._last_wsl_seconds
        self._busy = True
        self._show_page = show

        def emit(stage: str, text: str) -> None:
            try:
                self._stage.emit(generation, stage, text)
            except RuntimeError:
                pass  # 应用正在退出：本对象已销毁

        def run() -> None:
            try:
                # 本机服务的模块在这条后台线程上先载入（首次约 30 毫秒）：等 GUI 线程要起服务时已经在缓存里了
                from . import routes, server  # noqa: F401

                facts = self._windows(cfg, cfg_path=cfg_path, secret_get=self._secret_get, api_health=health)
                if previous is not None:
                    facts["wsl"], facts["refreshing"] = previous, True
                    if previous_seconds is not None:
                        facts["timing"]["wsl_s"] = previous_seconds
                else:
                    facts["wsl"] = {"pending": True}
                emit("page", self._publish(facts, out_dir))
            except Exception as exc:  # noqa: BLE001 - 第一段就失败：没有页面可看
                log.exception("配置全景：采集失败")
                emit("error", f"{type(exc).__name__}: {exc}")
                return
            started = time.perf_counter()
            try:
                wsl = self._wsl()
            except Exception as exc:  # noqa: BLE001 - 探针自己把失败折成了字典；这里兜住意料之外的
                log.exception("配置全景：WSL 探测失败")
                wsl = {"error": f"{type(exc).__name__}: {exc}"}
            seconds = round(time.perf_counter() - started, 2)
            facts.pop("refreshing", None)
            facts["wsl"] = wsl
            facts["timing"]["wsl_s"] = seconds
            try:
                path = self._publish(facts, out_dir)
            except Exception as exc:  # noqa: BLE001
                log.exception("配置全景：写页面失败")
                emit("error", f"{type(exc).__name__}: {exc}")
                return
            if generation == self._generation:      # 作废的那一轮不留结果给下一次垫底
                self._last_wsl, self._last_wsl_seconds = wsl, seconds
            emit("done", path)

        try:
            self._spawn(run)
        except Exception:  # noqa: BLE001 - 起线程失败也要释放忙状态
            log.exception("配置全景：启动线程失败")
            self._busy = False
            return False
        return True

    def _publish(self, facts: dict, out_dir: Path) -> str:
        """（任何线程）写离线快照，再把同一张图交给本机服务。返回快照路径。

        先写文件后发布：页面看到新的 ``revision`` 时，快照也已经是新的了。发布会叫醒页面挂着的「等新数据」请求。
        """
        with self._publishing:
            facts = {**facts, "api_health": self._api_health or facts.get("api_health")}     # 采集途中体检可能已经改口了
            if self._features is not None:                                                   # 设置也可能已经改过了
                facts["features"] = self._features
            graph = sources.build(facts)
            path = str(self._write(graph, out_dir))
            self._feed.publish(lambda revision: render.payload(graph, revision=revision, theme=self._theme,
                                                               goto=self._goto.get(MAIN_PAGE)))
            self._last_published = (facts, Path(out_dir))
        return path

    # ------------------------------------------------------------ 设置：读、改、审计（本机服务的请求线程来调）

    def on_gui(self, work: Callable[[], object]):
        """在界面线程上跑 ``work`` 并把结果带回来。``Config`` 只许界面线程碰，请求线程要读写设置都经这里。

        已经在界面线程上就直接跑。否则排一个队列信号，在这里等，最多 ``GUI_TIMEOUT`` 秒：

        - 等到了：返回结果，或者把 ``work`` 抛的异常原样抛出来；
        - 没等到、而且那边还没开始：把这次调用作废，抛 ``Busy``。作废之后界面线程轮到它也不会再跑——
          不然页面以为没改成，过一会儿设置却自己变了；
        - 没等到、但那边已经在跑了：接着等它跑完（一次落盘是毫秒级的），不撒手。
        """
        if QThread.currentThread() is self.thread():
            return work()
        call = _GuiCall(work)
        try:
            self._call.emit(call)
        except RuntimeError:                        # 应用正在退出：本对象已销毁
            raise Busy() from None
        if not call.done.wait(self.GUI_TIMEOUT):
            with call.lock:
                call.cancelled = not call.started
            if call.cancelled or not call.done.wait(self.GUI_TIMEOUT):
                raise Busy()
        if call.error is not None:
            raise call.error
        return call.result

    def _run_call(self, call: "_GuiCall") -> None:
        """（界面线程）跑一个排过来的调用；已经被等的人作废了就不跑。"""
        with call.lock:
            if call.cancelled:
                return
            call.started = True
        try:
            call.result = call.work()
        except BaseException as exc:  # noqa: BLE001 - 原样带回给等着的请求线程
            call.error = exc
        finally:
            call.done.set()

    def _audit_log(self):
        if self._audit is None:
            from ..settings_audit import FILE_NAME, AuditLog

            self._audit = AuditLog(Path(self._config.dir) / FILE_NAME)
        return self._audit

    def read_settings(self, group_id: str) -> dict:
        return self.on_gui(lambda: settings_api.read(self._config, group_id, secret_get=self._secret_get))

    def write_settings(self, group_id: str, body) -> dict:
        return self.on_gui(lambda: self._write_settings(group_id, body))

    def read_audit(self, limit: int) -> list[dict]:
        """审计记录只读文件，不碰 ``Config``：就在请求线程上读。"""
        return self._audit_log().read(limit)

    def run_action(self, name: str, body) -> dict:
        """页面上的一个动作（``POST /api/actions/<名字>``）：在界面线程上跑登记好的处理器。不认识的名字 404；
        处理器自己的拒绝（``ActionError``）原样回去；意料之外的异常记日志、回 500。

        处理器标了 ``off_gui`` 的（要联网、会等很久：「现在核对」的 fetch）就在这条请求线程上直接跑，不占界面线程；
        它要碰 ``Config`` 的那几步自己经 ``on_gui`` 回去。``actions`` 这张表建好之后只读，请求线程查它不用锁。"""
        if getattr(self.actions.get(str(name)), "off_gui", False):
            return self._run_action(name, body)
        return self.on_gui(lambda: self._run_action(name, body))

    def _run_action(self, name: str, body) -> dict:
        handler = self.actions.get(str(name))
        if handler is None:
            raise ActionError(404, "unknown_action")
        try:
            out = handler(body)
        except ActionError:
            raise
        except Exception:  # noqa: BLE001 - 处理器出错不能把连接挂死；页面要一个明确的回答
            log.exception("配置全景：动作 %s 出错", name)
            raise ActionError(500, "action_failed") from None
        log.info("配置全景：动作 %s 完成（%s）", name, out.get("state", "ok") if isinstance(out, dict) else "ok")
        return out

    def read_audio(self, audio_id: str) -> bytes:
        """（请求线程）``GET /api/audio/<标识>``：标识拿到界面线程上查表（一次字典查找），文件在这条线程上整个读进来。
        没接朗读、标识不认识、文件没了都是 404 ``unknown_audio``；文件超过 ``reading.AUDIO_MAX_BYTES`` 是 413 ``too_large``。"""
        if self._audio is None:
            raise ActionError(404, "unknown_audio")
        from .reading_page import audio_reader

        return audio_reader(self._audio, self.on_gui)(audio_id)

    def refresh(self, side: str) -> bool:
        """（界面线程）只重探一侧、不开浏览器，再发布一次。装完 hooks 之后用：那条断线要变回来，而 hooks 在不在是探针
        读文件得来的，``_republish`` 只重读功能、不重探。返回是否发起了。

        一轮完整采集正在路上：先记下，等它结束再探（它可能已经读过旧状态了）。还没发布过就不起（没有页面在看）。
        探的这几秒里别处可能又发布过：发布时拿最近那份事实，只换自己这一侧。
        """
        if side not in ("win", "wsl"):
            return False
        if self._busy:
            self._refresh_after.add(side)
            return True
        if self._last_published is None:
            return False
        try:
            cfg = copy.deepcopy(self._config.data)
            cfg_path, health = Path(self._config.path), tuple(self._health())
            self._note_health(health)
            self._features = features.read_all(cfg)
            self._theme = reports.theme(self._config)
        except Exception:  # noqa: BLE001
            log.exception("配置全景：读取配置失败")
            return False
        generation = self._generation
        self._refreshes[side] += 1
        turn = self._refreshes[side]

        def run() -> None:
            try:
                if side == "win":
                    fresh = self._windows(cfg, cfg_path=cfg_path, secret_get=self._secret_get, api_health=health)
                else:
                    wsl = self._wsl()
                with self._publishing:
                    if generation != self._generation or turn != self._refreshes[side]:     # 期间开了新的一轮、又重探了一次：那份更新
                        return
                    latest, out_dir = self._last_published
                    if side == "win":
                        fresh["wsl"] = latest.get("wsl", {"pending": True})
                        if "wsl_s" in latest.get("timing", {}):
                            fresh.setdefault("timing", {})["wsl_s"] = latest["timing"]["wsl_s"]
                    else:
                        fresh = {**latest, "wsl": wsl}
                        self._last_wsl = wsl                # 下一次打开先拿它垫着
                    self._publish(fresh, out_dir)
                log.info("配置全景：重探了 %s 一侧，页面已更新", side)
            except Exception:  # noqa: BLE001 - 重探失败：页面留着上一份
                log.exception("配置全景：重探 %s 一侧失败", side)

        try:
            self._spawn(run)
        except Exception:  # noqa: BLE001
            log.exception("配置全景：启动线程失败")
            return False
        return True

    def _write_settings(self, group_id: str, body) -> dict:
        """（界面线程）改一组设置。真的改了东西之后：跑应用链，再把图上的功能磁贴换成新值发布出去。"""
        out = settings_api.write(self._config, group_id, body, audit=self._audit_log(), secret_get=self._secret_get,
                                 secret_set=self._secret_set)
        if out["changed"]:
            log.info("配置全景：改了设置 %s（%s）", group_id, "、".join(out["changed"]))      # 只记是哪几项，不记值
            self._after_change(settings_api.st.resolve(self._config, group_id).reprobe)
        return out

    def _after_change(self, side: str) -> None:
        """（界面线程）设置存好之后：跑应用链，重画功能磁贴；``side`` 是磁贴上的东西靠探针读来的那一侧，要重探。"""
        if self._apply is not None:
            try:
                self._apply()
            except Exception:  # noqa: BLE001 - 设置已经存好了；应用链出错不该让页面以为没存上
                log.exception("配置全景：应用设置改动时出错")
        self._republish()
        if side:                                    # 磁贴上写的是探针读来的（末 4 位、克隆在不在）：只重画功能不会变
            self.refresh(side)

    def add_service(self, group_id: str) -> str:
        """（界面线程）照这个模型服务加一个新的，返回新的组 id。办不成抛 ``SettingsError``。"""
        new = settings_api.add_service(self._config, group_id, audit=self._audit_log(), secret_get=self._secret_get)
        self._after_change("win")
        return new

    def delete_service(self, group_id: str) -> None:
        """（界面线程）删一个模型服务，连它的 Key。办不成抛 ``SettingsError``，什么都没动。"""
        settings_api.delete_service(self._config, group_id, audit=self._audit_log(), secret_get=self._secret_get,
                                    secret_set=self._secret_set, secret_delete=self._secret_delete)
        self._after_change("win")

    def health_changed(self, *_verdict) -> None:
        """（界面线程）岛上的体检器改口了：把新结论换到图上，不重新探测。没有它，切了使用中的模型服务之后，
        那条线会一直停在「不知道」——切换那一刻体检才刚开始。还没有页面看过就只记下。"""
        self._note_health(tuple(self._health()))
        self._republish()

    def _note_health(self, health: tuple) -> None:
        self._api_health = {"state": health[0], "detail": health[1]}

    def _republish(self) -> None:
        """（界面线程）设置变了：把「功能」那一段按现在的配置重读，拿上一次发布用的事实再发布一次。不重新探测。
        有一轮正在路上、还没发布过：只重读，那一轮发布时用的就是新的。"""
        if self._last_published is None and not self._busy:
            return
        try:
            self._theme = reports.theme(self._config)
            self._features = features.read_all(copy.deepcopy(self._config.data))
            with self._publishing:
                if self._last_published is not None:
                    self._publish(*self._last_published)
        except Exception:  # noqa: BLE001 - 重画失败不影响已经存好的设置
            log.exception("配置全景：设置改动后重新发布失败")

    # ------------------------------------------------------------ 报告页（见 reports.py）

    def has_report(self, name: str) -> bool:
        return name in self._reports

    def report_page(self, name: str) -> str:
        """这份报告用哪种页面外壳（``render.PAGE_SHELLS`` 的键）；没登记的当 report。"""
        return self._report_pages.get(name, "report")

    def report(self, name: str, after: int | None, wait_seconds: float) -> bytes | None:
        """（请求线程）一份报告的数据。``after`` 是 None：要现成的，还没有就先到界面线程上做一份；
        否则等比 ``after`` 更新的那份，最多 ``wait_seconds`` 秒，没有就 None。不认识的名字抛 ``ActionError(404)``。

        带着编号来、这里却一份都没做过：编号是肥鱼重启之前的（页面那时藏在后台，没有请求断过，不知道要重新要）。
        光等等不到——没人开过的报告不会自己做，``refresh_report`` 也跳过它——所以当成第一次来要。"""
        feed = self._report_feeds.get(name)
        if feed is None:
            raise ActionError(404, "unknown_report")
        if after is None or feed.latest() is None:
            self._page_loaded.emit(name)            # 页面刚载入 / 刷新：浏览器会把应用窗口的图标设回糊的那张
            if getattr(self._reports.get(name), "off_gui", False):
                self._publish_off_gui(name)             # 每次打开 / 刷新都重做：它读的是 git 和文件，没有「生成结束」的信号可等
            elif feed.latest() is None:
                self.on_gui(lambda: self.publish_report(name, force=True))
            return feed.latest()
        return feed.wait_newer(after, wait_seconds)

    def _publish_off_gui(self, name: str) -> None:
        """（不在界面线程）重做一份 ``off_gui`` 报告并发布。provider 要起进程（时间轴页读 git），所以不许在界面线程上调它；
        它自己在需要时经 ``on_gui`` 回去读配置。同一份报告排队，一次做一份：先读的不会后发布；别的报告不用等它。"""
        feed, provider = self._report_feeds[name], self._reports[name]
        with self._report_locks[name]:
            data = provider()
            feed.publish(lambda revision: render.report_payload(data, revision=revision, page=self.report_page(name),
                                                                         goto=self._goto.get(name)))

    def refresh_report(self, name: str) -> bool:
        """（任何线程，但不该是界面线程）一份 ``off_gui`` 报告的内容变了（刚核对 / 同步完）：有人开过那一页就重做一份，
        页面挂着的「等更新的」请求立刻拿到。没人开过、或不是 ``off_gui`` 的报告，什么都不做。"""
        feed, provider = self._report_feeds.get(name), self._reports.get(name)
        if feed is None or feed.latest() is None or not getattr(provider, "off_gui", False):
            return False
        self._publish_off_gui(name)
        return True

    def publish_report(self, name: str, *, force: bool = False) -> bool:
        """（界面线程）重做一份报告的数据并发布，页面挂着的「等更新的」请求立刻拿到。

        ``force`` 为假时只在这份报告发布过（有人打开过页面）时才做：生成结束的信号每次都来，没有页面在看就不白做。"""
        feed, provider = self._report_feeds.get(name), self._reports.get(name)
        if feed is None or provider is None or (not force and feed.latest() is None):
            return False
        if getattr(provider, "off_gui", False):             # 这种报告不在界面线程上做：页面来要的时候在请求线程上做
            return False
        data = provider()
        feed.publish(lambda revision: render.report_payload(data, revision=revision, page=self.report_page(name),
                                                                     goto=self._goto.get(name)))
        return True

    def _default_icon_keeper(self, svg: Path, title: Callable[[], str], watched: Callable[[], bool]):
        from .window_icon import WindowIconKeeper

        return WindowIconKeeper(svg, title, watched, parent=self)

    def _icon_keeper(self, name: str):
        """（界面线程）这份报告的应用窗口图标的照看者；provider 没标 ``window = "app"`` 和 ``icon`` 的返回 None。
        ``MAIN_PAGE`` 是全景图自己那一页：图标和标题在 ``render`` 里，有页面挂在图上等更新就算有人看着。"""
        keeper = self._icon_keepers.get(name)
        if keeper is not None:
            return keeper
        if name == MAIN_PAGE:
            icon, title, watched = render.MAIN_ICON, render.window_title, lambda: self._feed.waiting > 0
        else:
            provider = self._reports.get(name)
            if getattr(provider, "window", "") != "app" or not getattr(provider, "icon", ""):
                return None
            icon, title, watched = provider.icon, provider.window_title, lambda: self.report_watched(name)
        keeper = self._icon_keepers[name] = self._make_icon_keeper(render.PAGE_DIR / icon, title, watched)
        return keeper

    def _open_main(self, target: str) -> None:
        """（界面线程）开全景图自己那一页：已经开着就调到前面，没开着就开成独立的应用窗口（和会话看板一样，``app_window``），
        开不了退回默认浏览器；离线快照是一个文件，只交给默认浏览器。"""
        if not (target.startswith("http://") and self._open_window(MAIN_PAGE, target)):
            self._open_page(target)

    def _window_title(self, name: str) -> str:
        """这张页的窗口标题；不开成应用窗口的（provider 没标）是空串。"""
        if name == MAIN_PAGE:
            return render.window_title()
        provider = self._reports.get(name)
        return provider.window_title() if getattr(provider, "window", "") == "app" and hasattr(provider, "window_title") else ""

    def _windows_of(self, name: str) -> list[int]:
        """这张页开着的窗，最上面的在前。"""
        title = self._window_title(name)
        try:
            return self._find_windows(title) if title else []
        except Exception:  # noqa: BLE001 - 找不了窗就当没开着，照常新开
            log.warning("配置全景：找开着的窗口失败", exc_info=True)
            return []

    def _open_window(self, name: str, url: str) -> bool:
        """（界面线程）一张页只有一扇应用窗口：开着就调到前面，没开着才新开。没有应用窗口可用时返回 False。"""
        hwnd = next((hwnd for hwnd in self._windows_of(name) if hwnd not in self._dead_windows), 0)
        if hwnd:
            front = self._focus_window(hwnd)
            log.info("配置全景：%s 已经开着，%s", name or "全景图", "调到前面" if front else "系统没让调到前面（任务栏按钮会闪）")
            return True
        now = self._clock()
        if now - self._opened_at.get(name, float("-inf")) < OPENING_S:
            return True
        if not self._open_app(url):
            return False
        self._opened_at[name] = now
        keeper = self._icon_keeper(name)
        if keeper is not None:
            keeper.watch()
        return True

    def _go_to(self, name: str, to: str) -> None:
        """请这张页翻到 ``to``：没法改别人窗口的网址，跟着下一次发布的数据过去。每次一个新编号，页面靠它分清是不是新的一次。"""
        self._goto[name] = {"id": secrets.token_hex(4), "to": to}

    def report_title(self, name: str) -> str:
        """这份报告的窗口标题（写进外壳）；没有就是空串。请求线程上也调：只读登记表和文案。"""
        return self._window_title(name) if name in self._reports else ""

    def report_icon(self, name: str) -> str:
        """这份报告自己的页面图标（provider 的 ``icon``）；没有就是空串。请求线程上也调：只读登记表。"""
        return str(getattr(self._reports.get(name), "icon", "") or "")

    def _on_page_loaded(self, name: str) -> None:
        """页面刚载入 / 刷新（打开、F5、肥鱼重启后页面自己接上）：没在照看就从快节奏照看起来；在照看了慢节奏会赶上。

        信号是请求线程排过来的，可能在 ``stop()`` 之后才轮到：那时图标已经还给浏览器，再照看起来就没人停它的计时器了。"""
        if self._stopped:
            return
        keeper = self._icon_keeper(name)
        if keeper is not None and not keeper.active:
            keeper.watch()

    def report_watched(self, name: str) -> bool:
        """有没有页面正挂在这份报告上等更新（= 用户正开着那一页看）。"""
        feed = self._report_feeds.get(name)
        return feed is not None and feed.waiting > 0

    def open_report(self, name: str, *, note: str = "") -> bool:
        """（界面线程）在浏览器里打开一份报告：起本机服务（**不**采集全景那一轮），开 ``/report/<名字>``。
        没登记这个名字、或服务起不来返回 False（报告没有离线快照可退）。
        ``note``：笔记页要直接选中的那一条（跟在令牌后面的 ``&note=<名字>`` 片段：不发给服务器、不进日志）。
        provider 标了 ``window = "app"``（``render.own_window``）：在独立的应用窗口里开，已经开着就把那扇调到前面、换上最新内容；
        开不了应用窗口退回默认浏览器。"""
        if name not in self._reports:
            return False
        if note:
            self._go_to(name, str(note))
        self.publish_report(name, force=True)
        url = self._server_url(f"/report/{name}")
        if not url:
            return False
        if note:
            from urllib.parse import quote

            url += "&note=" + quote(str(note), safe="")
        if getattr(self._reports[name], "window", "") == "app" and self._open_window(name, url):
            self._refresh_off_gui(name)
            return True
        self._open_page(url)
        return True

    def _refresh_off_gui(self, name: str) -> None:
        """（界面线程）``off_gui`` 的页新载入时会自己重做内容，调前面的那扇不会重新载入：在后台线程上替它重做一份。"""
        if not getattr(self._reports[name], "off_gui", False) or self._report_feeds[name].latest() is None:
            return

        def run() -> None:
            try:
                self.refresh_report(name)
            except Exception:  # noqa: BLE001 - 页面留着上一份
                log.exception("配置全景：重做 %s 失败", name)

        self._spawn(run)

    # ------------------------------------------------------------ 本机服务

    def _server_url(self, path: str) -> str:
        """（GUI 线程）起本机服务（第一次要用时才建），返回带令牌的网址；起不来返回空串（已记日志）。"""
        try:
            if self._server is None:
                from .files import Reader
                from .instructions import InstructionReader
                from .routes import build_router
                from .server import PanoramaServer

                from ..claude_hooks import run_wsl

                reader = Reader(config_dir=self._config.dir, home=Path.home(), run_wsl=run_wsl)
                self._server = PanoramaServer(build_router(self._feed, files=reader, settings=self,
                                                           instructions=InstructionReader(home=Path.home(), run_wsl=run_wsl,
                                                                                           loads_dir=Path(self._config.dir) / "agent-events"),
                                                           collect=lambda: self.on_gui(self.collect_quietly),
                                                           loaded=lambda: self._page_loaded.emit(MAIN_PAGE)),
                                              session=self.session_path)
            fresh = not self._server_started
            self._server.start()
            if fresh:
                self._server_started = True
                if not getattr(self._server, "resumed", True):
                    self._dead_windows = {hwnd for page in (MAIN_PAGE, *self._reports) for hwnd in self._windows_of(page)}
            return self._server.page_url() if path == "/" else self._server.page_url(path)
        except Exception:  # noqa: BLE001 - 端口绑不上之类
            log.exception("配置全景：本机服务起不来")
            return ""

    def _page_target(self, snapshot: str) -> str:
        """（GUI 线程）浏览器该打开什么：本机服务的网址；服务起不来就退回快照文件。"""
        url = self._server_url("/")
        if not url:
            log.warning("配置全景：改开离线快照")
            return snapshot
        # 组名跟在令牌后面，也在 # 片段里：不发给服务器、不进日志；页面取走令牌后整段从地址栏抹掉
        focus, self._focus = self._focus, ""
        return url + (f"&settings={focus}" if focus else "")

    def _on_stage(self, generation: int, stage: str, text: str) -> None:
        if generation != self._generation:
            return
        if stage == "page":
            if not self._show_page:
                log.info("配置全景：安静的一轮，Windows 一侧已发布（不开浏览器）")
                return
            target = self._page_target(text)
            # 网址里的 # 片段是令牌，不进日志
            log.info("配置全景：Windows 一侧已发布，打开浏览器 %s", target.split("#")[0])
            self._open_main(target)
            return
        self._busy = False
        if stage == "error":
            log.warning("配置全景没有生成：%s", text)
        else:
            log.info("配置全景：WSL 一侧探完，页面已更新（WSL 用了 %s 秒）", self._last_wsl_seconds)
        self.finished.emit(stage == "done", text)
        for side in ("win", "wsl"):             # 这一轮途中有人要过重探：现在补上
            if side in self._refresh_after:
                self._refresh_after.discard(side)
                self.refresh(side)
