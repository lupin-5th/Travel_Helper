"""SSE 编码。"""

from __future__ import annotations

import json

from app.models.events import SseEvent

__all__ = ["encode_sse"]


def encode_sse(event: SseEvent) -> str:
    """编码成一条 SSE 消息：``event:`` 行 + ``data:`` 行 + 空行。

    ``json.dumps`` 会把内容里的换行转义成 ``\\n``，因此一条消息不会意外分成多块。
    """
    payload = json.dumps(event.data, ensure_ascii=False)
    return f"event: {event.event}\ndata: {payload}\n\n"
