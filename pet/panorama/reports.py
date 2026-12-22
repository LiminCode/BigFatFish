# -*- coding: utf-8 -*-
"""报告页：在浏览器里读一份「生成出来的内容」：工作简报（``work_briefing``）和个人简报（``personal_briefing``，2026-11-20）。

页面薄、不认功能（ADR 0014）：应用构造 ``PanoramaService`` 时按名字登记 provider（``reports={"work_briefing": …}``）。
provider 在**界面线程**上被调（它读 Qt 对象），返回页面要摆的那份字典：

- ``title`` / ``theme``（``dark`` / ``light``，跟「外观」里的偏好）；
- ``summary``（一句概要）、``generated``（「生成于 …」那一行）、``usage``（模型 / effort / 用时 / tokens / 花费，每项
  ``{key, text, tip}``）、``html``（全文，Markdown 已由 ``markdown.py`` 渲染成只含几个标签的 HTML）；
- ``busy`` / ``busy_text`` / ``empty_text`` / ``error``（上一次失败的原因，已翻成整句）；
- ``action``：底部那个按钮——``{name, report, label, hint}``，页面 ``POST /api/actions/<name>`` 时把 ``report`` 带回来；
  ``actions``：旁边再放几个按钮（同一种字典；个人简报的「在 Obsidian 打开 AI-Base」在肥鱼里开 Obsidian，动作回 ``opened``）；
- ``composer``：顶部的输入区（个人简报的「随手记」，2026-11-24 起替代 11-21 的「记灵感」；工作简报是 None）——``{placeholder, label, hint, status,
  failed, action{name, report}}``，页面 ``POST /api/actions/<name>`` 时带 ``{report, text}``，``status`` 是推送到哪一步了；
- ``available``：这台机器上有没有这项功能（工作简报要 WSL；没有就只显示一句说明）；
- ``sections``：全文按 ``<h3>`` 切成的几区 ``{id, source, title, html, count, p3, p2, p1, bugs, updated}``（``split_sections``）：
  页面用它画左栏的分区磁贴和右栏的每区一张卡；``source`` 只是按标题猜的来源（配色、图标用），猜不到是 ``other``。
  没有 ``<h3>`` 的内容是空列表，页面退回整段 ``html``；
- ``details``：「这次是怎么生成的」——几段 ``{title, html}``（服务端渲染、全部转义），页面折叠着摆在全文下面；
  ``settings_focus``：详情里「到设置里改」的链接要翻到配置全景的哪一组（页面自己拼带令牌的地址，替换 ``SETTINGS_URL`` 占位）。

隐私：报告内容只经带令牌的接口给本机浏览器，不落离线快照、不进日志（本机服务只记请求行）。
"""
from __future__ import annotations

import datetime as dt
import html
import re
from typing import Callable

from .. import capture_inbox as ci
from .. import work_briefing as wb
from ..i18n import t
from . import markdown
from .actions import ActionError
from .render import report_window_title

WORK_BRIEFING = "work_briefing"
WORK_BRIEFING_ICON = "briefing-icon.svg"      # 工作简报那扇应用窗口的图标（page/ 下，render.ASSETS 里登记）
PERSONAL_BRIEFING = "personal_briefing"
CAPTURE_ACTION = "add_capture"                     # 个人简报页顶部输入区的「记下」：写进 AI-Base 的收件箱并推送（add_capture）
ORGANIZE_ACTION = "organize_captures"              # 随手记磁贴上的「现在整理」（organize_captures）
OBSIDIAN_ACTION = "open_obsidian"                   # 个人简报页「在 Obsidian 打开 AI-Base」：在肥鱼里开 Obsidian（open_obsidian）
GENERATE_ACTION = "generate_report"                 # 页面上「重新生成」走的动作名（actions.generate_report）
USAGE_ORDER = ("model", "effort", "time", "tokens_in", "tokens_out", "cost")
SETTINGS_URL = "__SETTINGS_URL__"                   # 详情 HTML 里的占位：页面换成 /#<令牌>&settings=<组>
#: 分区标题里的关键词 → 来源 id（只用来配色和图标；提示词模板是用户可改的，所以按词猜，猜不到就是 other）
SOURCE_WORDS = (("sprint", ("sprint", "迭代")), ("jira", ("jira", "工单")), ("pr", ("pull request", "pr")), ("slack", ("slack",)),
                ("calendar", ("日程", "日历", "calendar", "schedule", "meeting")), ("email", ("邮件", "email", "mail")),
                ("suggestions", ("建议", "suggest", "first")))
_H3 = re.compile(r"<h3>(.*?)</h3>\n?", re.S)
_TAG = re.compile(r"<[^>]+>")
_STATUSES = ("connected", "needs-auth", "failed")


def work_briefing(service_of: Callable[[], object], config) -> Callable[[], dict]:
    """工作简报的 provider。``service_of()`` 给 ``WorkBriefingService``（这台机器没有 WSL 时是 None）。"""
    def build() -> dict:
        service = service_of()
        data = {
            "id": WORK_BRIEFING, "title": t("briefing.app"), "theme": theme(config), "available": service is not None,
            "summary": "", "generated": "", "usage": [], "html": "",
            "busy": False, "busy_text": t("briefing.busy"), "empty_text": t("briefing.empty"), "error": "",
            "action": {"name": GENERATE_ACTION, "report": WORK_BRIEFING,
                       "label": t("briefing.button.regenerate"), "hint": t("briefing.button.regenerate_hint")},
            "details": [], "settings_focus": WORK_BRIEFING, "sections": [], "actions": [], "composer": None,
        }
        if service is None:
            return data
        data["busy"] = bool(service.busy)
        error = str(service.last_error() or "")
        data["error"] = t("briefing.status.failed", error=error) if error else ""
        briefing = service.latest()
        if briefing is not None:
            rendered = markdown.render(briefing.markdown, bug_mark=wb.BUG_MARK)
            data.update(summary=briefing.summary, generated=generated_line(briefing.generated_at), usage=usage(briefing),
                        html=rendered, sections=split_sections(rendered))
        data["details"] = trace_sections(getattr(service, "last_trace", dict)() or {})
        return data

    # 和会话看板一样开在独立的应用窗口里、有自己的图标（service.open_report、window_icon.py）
    build.window = "app"                                 # type: ignore[attr-defined]
    build.icon = WORK_BRIEFING_ICON                      # type: ignore[attr-defined]
    build.window_title = lambda: report_window_title(t("briefing.app"))   # type: ignore[attr-defined]
    return build


def personal_briefing(service_of: Callable[[], object], config, review_of: Callable[[], object] | None = None) -> Callable[[], dict]:
    """个人简报的 provider。``service_of()`` 给 ``PersonalService``（没装聊天模块时是 None）。
    和工作简报同一张页；没有运行记录那套事件流，「这次是怎么生成的」只有一段：怎么连的、读了哪些文件、pull 成没成。
    ``review_of()`` 给 ``ReviewService``：今天有到期的笔记，副按钮里多一个「复习 N 条」，开复习页。"""
    def build() -> dict:
        service = service_of()
        data = {
            "id": PERSONAL_BRIEFING, "title": t("personal.app"), "theme": theme(config), "available": service is not None,
            "summary": "", "generated": "", "usage": [], "html": "", "sections": [],
            "busy": False, "busy_text": t("personal.busy", model="?", effort="?"), "empty_text": t("personal.empty"), "error": "",
            "action": {"name": GENERATE_ACTION, "report": PERSONAL_BRIEFING,
                       "label": t("personal.button.regenerate"), "hint": t("personal.button.regenerate_hint")},
            "actions": [{"name": OBSIDIAN_ACTION, "report": PERSONAL_BRIEFING,
                         "label": t("personal.button.obsidian"), "hint": t("personal.button.obsidian_hint")}],
            "composer": capture_composer(service), "details": [], "settings_focus": "personal",
        }
        review = review_of() if review_of is not None else None
        if review is not None and service is not None:
            try:
                count = review.due_count()
            except OSError:
                count = 0
            if count:
                data["actions"].insert(0, {"name": "open_report", "report": REVIEW, "label": t("review.button.open", n=count),
                                           "hint": t("review.button.open_hint")})
        if service is None:
            return data
        data["busy"] = bool(service.busy)
        if data["busy"]:
            data["busy_text"] = t("personal.busy", model=service.busy_model or "?", effort=service.busy_effort or "?")
        error = str(service.last_error() or "")
        data["error"] = t("personal.status.failed", error=error) if error else ""
        briefing = service.latest()
        if briefing is not None:
            rendered = markdown.render(briefing.markdown, bug_mark=wb.BUG_MARK)
            data.update(summary=briefing.summary, generated=generated_line(briefing.generated_at, "personal.generated"),
                        usage=usage(briefing), html=rendered, sections=split_sections(rendered), details=personal_details(briefing))
        return data
    return build


def personal_details(briefing) -> list[dict]:
    """个人简报的「这次是怎么生成的」：一段——怎么连的（自己的 key、只读本地克隆、没有连接器）、工具几轮、读了哪些文件、
    git pull 没成功的话是什么原因。全部转义。"""
    e = html.escape
    files = [str(name) for name in getattr(briefing, "files_read", None) or []]
    parts = [f"<p>{e(t('personal.meta.how'))}</p>",
             f"<p>{e(t('personal.trace.rounds', rounds=int(briefing.turns or 0), n=len(files)))}</p>"]
    if files:
        parts.append("<ul>" + "".join(f"<li><code>{e(name)}</code></li>" for name in files) + "</ul>")
    note = str(getattr(briefing, "pull_note", "") or "")
    if note:
        parts.append(f"<p class=\"bad\">{e(t('personal.meta.pull_failed', error=' '.join(note.split())[-120:]))}</p>")
    return [{"title": t("briefing.trace.section", when=_when(briefing.generated_at), state=""), "html": "".join(parts)}]


def generate_briefing(service_of: Callable[[], object]) -> Callable[[], str]:
    """页面上点了「重新生成」：``unavailable``（没接简报服务）/ ``busy`` / ``started`` / ``failed``。工作简报、个人简报同用。"""
    def run() -> str:
        service = service_of()
        if service is None:
            return "unavailable"
        if service.busy:
            return "busy"
        return "started" if service.generate_now() else "failed"
    return run


generate_work_briefing = generate_briefing      # 老名字


def capture_composer(service) -> dict:
    """个人简报页顶部的随手记输入区：占位、「记下」、一行说明、一行推送状态、收图的几句话（``images``：页面有它才收粘贴 /
    拖进 / 选择的图片）；``service`` 为 None（没接个人助理）时状态为空（页面那时整页只显示一句说明，输入区也藏着）。"""
    return {"placeholder": t("personal.capture.placeholder"), "label": t("personal.button.save"),
            "hint": t("personal.capture.hint"), "status": capture_status(service) if service is not None else "",
            "failed": service is not None and service.sync_state == "failed",
            "images": {"label": t("personal.capture.add_image"), "remove": t("personal.capture.remove_image"),
                       "max": ci.MAX_IMAGES, "full": t("personal.capture.images_full", n=ci.MAX_IMAGES),
                       "bad": t("personal.capture.bad_image")},
            "action": {"name": CAPTURE_ACTION, "report": PERSONAL_BRIEFING}}


def capture_status(service) -> str:
    """输入区下面那行：随手记下之后推送到哪一步了（正在推 / 已推送几点 / 没推上去为什么）；还没记过是空串。"""
    state = service.sync_state
    if state == "pushing":
        return t("personal.capture.saved", file=service.last_capture)
    if state == "pushed":
        return t("personal.capture.pushed", when=service.pushed_at)
    if state == "failed":
        return t("personal.capture.push_failed", error=" ".join(service.sync_error.split())[-160:])
    return ""


def add_capture(service_of: Callable[[], object]) -> Callable[[object], dict]:
    """个人简报页输入区的「记下」：``POST /api/actions/add_capture {report, text, images?}``，在界面线程上跑。
    ``images`` 是 ``[{type, data(base64)}]``（``capture_inbox.decode_images`` 检查类型、文件头、大小、张数）。
    回 ``{report, state, status}``：``saved`` / ``empty``（没字也没图）/ ``failed``（没记下，``status`` 写着原因：图片不收、
    仓库副本不在、写不进文件）。没接个人助理 503 ``unavailable``；报告名不对 400 ``bad_report``。记下之后服务自己后台
    commit + push，推送结果经 ``changed / synced`` → ``publish_report`` 让页面重画，输入区下面那行跟着变。"""
    def run(body) -> dict:
        report = body.get("report") if isinstance(body, dict) else None
        if report != PERSONAL_BRIEFING:
            raise ActionError(400, "bad_report")
        service = service_of()
        if service is None:
            raise ActionError(503, "unavailable")
        text = body.get("text")
        text = text if isinstance(text, str) else ""
        try:
            images = ci.decode_images(body.get("images"))
        except ci.CaptureError as exc:
            return {"report": report, "state": "failed", "status": t(f"personal.capture.{exc.code}", n=ci.MAX_IMAGES)}
        if not text.strip() and not images:
            return {"report": report, "state": "empty", "status": ""}
        saved = service.add_capture(text, images)
        return {"report": report, "state": "saved" if saved is not None else "failed", "status": capture_status(service)}
    return run


def organize_captures(organizer_of: Callable[[], object]) -> Callable[[object], dict]:
    """随手记磁贴上的「现在整理」：``POST /api/actions/organize_captures {}``，在界面线程上跑，只是叫整理任务现在开始。
    回 ``{state}``：``started`` / ``busy`` / ``empty``（收件箱是空的）/ ``missing``（克隆不在）/ ``failed``（没有能用的模型服务）。
    整理在后台跑几十秒，跑完运行记录多一行、全景重探，磁贴上的历史条跟着变。没接整理任务 503 ``unavailable``。"""
    def run(_body) -> dict:
        organizer = organizer_of()
        if organizer is None:
            raise ActionError(503, "unavailable")
        return {"state": organizer.organize_now()}
    return run


# ───────────────────────── 复习页 ─────────────────────────

REVIEW = "review"                                  # 复习页的报告名（/report/review）
REVIEW_ACTION = "review"                           # 复习页上的动作：打分 / 现在推送
REVIEW_PAGE = "review"
_KINDS = ("post", "book", "screenshot", "thought", "article")


def review_card(note, today: dt.date) -> dict:
    """一条到期的笔记 → 复习页的一张卡。要点和「我的话」渲染成 HTML（转义过）；每个回答带「下次几天后」。"""
    from .. import capture_review as cr

    state = {"interval": note.interval, "count": note.count, "lapses": note.lapses}
    choices = []
    for answer in cr.ANSWERS:
        days = cr.grade(state, answer, today)["interval"]
        choices.append({"answer": answer, "label": t(f"review.answer.{answer}"), "hint": t("review.answer.hint", n=days)})
    source = str(note.source or "")
    return {"path": note.path, "title": note.title, "kind": note.kind,
            "kind_text": t(f"review.kind.{note.kind}") if note.kind in _KINDS else note.kind,
            "captured": note.captured[:10], "source": source, "source_link": source.startswith(("http://", "https://")),
            "points_html": markdown.render(note.points) if note.points else "",
            "words_html": markdown.render(note.words) if note.words else "",
            "interval": note.interval, "count": note.count, "lapses": note.lapses, "choices": choices}


def review_sync_text(service) -> str:
    """推送那一行：正在推 / 几点推上去了 / 没推上去为什么 / 有几条打了分还没推（等这一轮打完，或停手两分钟）。"""
    state, pending = service.sync_state, len(service.pending())
    if state == "pushing":
        return t("review.sync.pushing")
    if state == "failed":
        return t("review.sync.failed", error=" ".join(str(service.sync_error).split())[-160:])
    if pending:
        return t("review.sync.waiting", n=pending)
    if state == "pushed":
        return t("review.sync.pushed", time=service.pushed_at)
    return ""


def review_page(service_of: Callable[[], object], config, *, now: Callable[[], dt.datetime] | None = None,
                reading_of: Callable[[], object] | None = None) -> Callable[[], dict]:
    """复习页的 provider。``service_of()`` 给 ``ReviewService``（没接个人助理时是 None）。数据只在打分 / 推送之后变，
    服务的 ``changed`` 让开着的页面重画。笔记内容只经带令牌的接口给本机浏览器，不进日志。
    ``reading_of()`` 给 ``ReadingService``（长材料朗读，ADR 0025）：接上了每张卡就多一项 ``listen``——能不能听、正在生成到
    第几段、上次为什么没成（``reading_page.listen_card``）；朗读服务的 ``changed`` 同样让这一页重画。"""
    from .reading_page import listen_card

    def build() -> dict:
        service = service_of()
        data = {"id": REVIEW, "page": REVIEW_PAGE, "title": t("review.title"), "theme": theme(config), "available": False,
                "unavailable_text": t("review.unavailable"), "empty_text": "", "cards": [], "counts": {"due": 0, "done": 0},
                "sync": {"text": "", "failed": False, "pending": 0}}
        if service is None:
            return data
        if not service.repo_ready():
            data["unavailable_text"] = t("review.no_repo", path=service.repo_dir())
            return data
        today = (now() if now else dt.datetime.now()).date()
        state = service.round()
        data["available"] = True
        data["cards"] = [review_card(note, today) for note in state["cards"]]
        reading = reading_of() if reading_of is not None else None
        if reading is not None:
            for card, note in zip(data["cards"], state["cards"]):
                card["listen"] = listen_card(reading, note)
        data["counts"] = {"due": state["due"], "done": state["done"]}
        data["empty_text"] = (t("review.empty_next", when=f"{state['next']:%m-%d}") if state["next"] else t("review.empty_none"))
        data["sync"] = {"text": review_sync_text(service), "failed": service.sync_state == "failed", "pending": len(service.pending())}
        return data
    build.page = REVIEW_PAGE  # type: ignore[attr-defined]
    return build


def review_action(service_of: Callable[[], object]) -> Callable[[object], dict]:
    """``POST /api/actions/review``，在界面线程上跑。``{op: grade, path, answer}`` → ``ReviewService.grade`` 的回答
    （``graded`` 带 ``next`` / ``busy`` / ``missing`` / ``failed``）；``{op: flush}`` → ``started`` / ``busy`` / ``empty`` / ``missing``。
    回答不认识 400 ``bad_answer``，动作不认识 400 ``bad_op``，没接复习 503 ``unavailable``。"""
    from .. import capture_review as cr

    def run(body) -> dict:
        body = body if isinstance(body, dict) else {}
        op = body.get("op")
        if op not in ("grade", "flush"):
            raise ActionError(400, "bad_op")
        service = service_of()
        if service is None:
            raise ActionError(503, "unavailable")
        if op == "flush":
            return {"op": op, "state": service.flush(manual=True)}
        path, answer = body.get("path"), body.get("answer")
        if not isinstance(path, str) or not path or answer not in cr.ANSWERS:
            raise ActionError(400, "bad_answer")
        return {"op": op, **service.grade(path, answer)}
    return run


def open_obsidian(controller_of: Callable[[], object]) -> Callable[[], str]:
    """个人简报页上点了「在 Obsidian 打开 AI-Base」：在肥鱼里开（``PersonalController.open_obsidian``：登记成库就开 Obsidian，
    没登记就开文件夹并冒气泡说明）。``opened`` / ``unavailable``（没接个人助理）。"""
    def run() -> str:
        controller = controller_of()
        if controller is None:
            return "unavailable"
        controller.open_obsidian()
        return "opened"
    return run


def generated_line(generated_at: str, key: str = "briefing.meta") -> str:
    """「生成于 … · 谁做的」那一行；个人简报用自己的句子（``personal.generated``）。"""
    try:
        when = f"{dt.datetime.fromisoformat(generated_at):%m-%d %H:%M}"
    except ValueError:
        when = "?"
    return t(key, when=when)


def usage(briefing: wb.Briefing) -> list[dict]:
    """和笔记页同一套数字（``note_meta_bar.usage_values``），按固定顺序，空的不给。
    个人简报没有花费这一项（自己的 key，Claude Code 才报 cost）：0 就不摆。"""
    from ..note_meta_bar import usage_values

    cost = float(getattr(briefing, "cost_usd", 0.0) or 0.0)
    values = usage_values(briefing.model, briefing.effort, briefing.tokens_in, briefing.tokens_out, cost, briefing.seconds)
    if not cost:
        values.pop("cost", None)
    return [{"key": key, "text": text, "tip": tip} for key in USAGE_ORDER
            for text, tip in [values.get(key, ("", ""))] if text]


def source_of(title: str) -> str:
    """分区标题 → 来源 id（``SOURCE_WORDS`` 的第一个命中；都不中是 ``other``）。"""
    low = title.lower()
    return next((source for source, words in SOURCE_WORDS if any(word in low for word in words)), "other")


def split_sections(rendered: str) -> list[dict]:
    """渲染好的全文按 ``<h3>``（Markdown 的 ``##``）切区，每区数一数顶层的条目：总数、三档优先级、bug、有更新。

    计数只看 ``markdown.render`` 产出的那几种标记：每行一个元素，``<ul>`` / ``<ol>`` 进一层、``</ul>`` / ``</ol>`` 出一层，
    第一层的 ``<li`` 是一条；那一行里的 ``class="star sN"`` 是优先级、``class="bug"`` 是 bug、``<strong>`` 是「有更新」。
    第一个 ``<h3>`` 之前的文字（如果有）算一区，标题空、来源 other。没有 ``<h3>`` 就是空列表。
    """
    if "<h3>" not in rendered:
        return []
    sections: list[dict] = []
    pieces = re.split(r"(?=<h3>)", rendered)
    for piece in pieces:
        if not piece.strip():
            continue
        heading = _H3.match(piece)
        title = _TAG.sub("", heading.group(1)).strip() if heading else ""
        body = piece[heading.end():] if heading else piece
        counts = {"count": 0, "p3": 0, "p2": 0, "p1": 0, "bugs": 0, "updated": 0}
        depth = 0
        for line in body.split("\n"):
            if line.startswith(("<ul>", "<ol>")):
                depth += 1
            elif line.startswith(("</ul>", "</ol>")):
                depth -= 1
            elif line.startswith("<li") and depth == 1:
                counts["count"] += 1
                star = re.search(r'class="star s([123])"', line)
                if star:
                    counts[f"p{star.group(1)}"] += 1
                if line.startswith('<li class="bug"'):
                    counts["bugs"] += 1
                if "<strong>" in line:
                    counts["updated"] += 1
        sections.append({"id": f"s{len(sections) + 1}", "source": source_of(title) if title else "other", "title": title,
                         "html": body.strip("\n"), **counts})
    return sections


def _when(iso: str) -> str:
    try:
        return f"{dt.datetime.fromisoformat(iso):%m-%d %H:%M}"
    except (TypeError, ValueError):
        return "?"


def trace_sections(trace: dict) -> list[dict]:
    """运行记录（``work_briefing.parse_trace`` + ``generate`` 填的命令 / 提示词 / 名单）→ 页面上折叠的几段。
    全部转义；只产出 p / table / ol / code / pre / a 这几个标签。没有记录就是空列表（老版本生成的简报）。"""
    if not trace:
        return []
    e = html.escape
    state = "" if trace.get("ok", True) else t("briefing.trace.failed_mark")
    parts = [f"<p class=\"chain\">{e(t('briefing.trace.chain', version=trace.get('version') or '?', model=trace.get('model') or '?', mode=trace.get('permission_mode') or '?', turns=int(trace.get('turns') or 0)))}</p>"]
    rows = []
    for item in trace.get("servers") or []:
        status, name = str(item.get("status") or ""), str(item.get("name") or "")
        label = t(f"briefing.trace.status.{status.replace('-', '_')}") if status in _STATUSES else status   # 字表键不能带连字符
        if item.get("calls"):
            note = t("briefing.trace.used", n=int(item["calls"]))
        elif status == "needs-auth":
            note = t("briefing.trace.needs_auth", name=name)
        elif item.get("allowed"):
            note = t("briefing.trace.allowed_unused")
        else:
            note = t("briefing.trace.not_allowed")
        cls = status if status in _STATUSES else "other"
        rows.append(f"<tr><td>{e(name)}</td><td class=\"st {cls}\">{e(label)}</td><td>{e(note)}</td></tr>")
    parts.append(f"<table class=\"servers\">{''.join(rows)}</table>" if rows else f"<p class=\"note\">{e(t('briefing.trace.no_servers'))}</p>")
    if int(trace.get("others") or 0):
        parts.append(f"<p class=\"note\">{e(t('briefing.trace.others', n=int(trace['others'])))}</p>")
    parts.append(f"<p class=\"note\">{e(t('briefing.trace.tools_present', present=len(trace.get('tools') or []), allowed=len(trace.get('allowed') or [])))}</p>")
    sections = [{"title": t("briefing.trace.section", when=_when(str(trace.get("at") or "")), state=state), "html": "".join(parts)}]

    calls = [call for call in trace.get("calls") or [] if isinstance(call, dict)]
    items = []
    for call in calls:
        tool = str(call.get("tool") or "")
        bits = tool.split("__") if tool.startswith("mcp__") else []
        short, server = (bits[-1], bits[1]) if len(bits) >= 3 else (tool, "")
        ok = call.get("ok")
        mark = '<span class="ok">✓</span>' if ok else ('<span class="bad">✗</span>' if ok is False else "")
        items.append(f"<li><code>{e(short)}</code> <span class=\"srv\">{e(server)}</span> {e(str(call.get('args') or ''))} {mark}</li>")
    body = f"<ol class=\"calls\">{''.join(items)}</ol>" if items else f"<p class=\"note\">{e(t('briefing.trace.no_calls'))}</p>"
    denied = [str(name) for name in trace.get("denied") or []]
    if denied:
        body += f"<p class=\"bad\">{e(t('briefing.trace.denied', names=', '.join(denied)))}</p>"
    sections.append({"title": t("briefing.trace.calls", n=len(calls)), "html": body})

    hooks = [str(name) for name in trace.get("hooks") or []]
    sections.append({"title": t("briefing.trace.hooks"),
                     "html": f"<p>{e(', '.join(hooks))}</p>" if hooks else f"<p class=\"note\">{e(t('briefing.trace.no_hooks'))}</p>"})
    command = "\n".join(str(part) for part in (trace.get("gh_command"), trace.get("command")) if part)
    sections.append({"title": t("briefing.trace.command"), "html": f"<pre>{e(command)}</pre>"})
    sections.append({"title": t("briefing.trace.prompt"),
                     "html": f"<p><a class=\"settings\" href=\"{SETTINGS_URL}\">{e(t('briefing.trace.edit_template'))}</a></p>"
                             f"<pre>{e(str(trace.get('prompt') or ''))}</pre>"})
    return sections


def theme(config) -> str:
    """页面的明暗：跟「外观」里的主题偏好（``system`` 按系统调色板定）。页面上不放改这个偏好的按钮——它只在一处改。

    会话看板和配置全景各有一个只管它自己的深色 / 浅色钮（记在浏览器本机，见 ``page/sessions.js`` / ``page/theme.js``）：没点过才用这里给的。"""
    from ..window_theme import resolve_dark, theme_preference

    return "dark" if resolve_dark(theme_preference(config)) else "light"
