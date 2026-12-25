"""共享聊天纯函数：会话标题等字符串/数据变换。

聊天窗、快速对话都从这里取会话标题。
"""

from __future__ import annotations

from datetime import datetime
from ..i18n import t


def _short_title(session) -> str:
    """返回会话的显示标题。

    规则：
    1. 自定义标题优先（去空白后为空则忽略）；
    2. 否则取第一条非空 user 消息内容，压缩空白后截断到 24 字符（超长加 …）；
    3. 否则回退为「新会话 · HH:MM」（本地时间；存的是 UTC），created_at 解析失败则仅「新会话」。
    """
    if str(getattr(session, "custom_title", "")).strip():
        return str(session.custom_title).strip()
    for message in session.messages:
        if message.role == "user" and message.content.strip():
            text = " ".join(message.content.split())
            return text[:24] + ("…" if len(text) > 24 else "")
    try:
        created = datetime.fromisoformat(session.created_at).astimezone()
        return t("chat.session.new_session") + created.strftime("%H:%M")
    except (TypeError, ValueError):
        return t("chat.session.new_session_2")
