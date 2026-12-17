"""对话请求模型（对应 ``POST /api/chat/stream``）。"""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from app.config import MAX_WINDOW_TOKENS, MIN_WINDOW_TOKENS
from app.models.config import CamelModel, TravelConfig

__all__ = ["ChatRequest", "ConversationTurn"]


class ConversationTurn(CamelModel):
    """本轮之前的一条历史消息。"""

    role: Literal["user", "assistant"]
    content: str = ""


class ChatRequest(CamelModel):
    """前端 ``onSendMessage`` 的请求体。

    - ``history``：本轮之前的历史。多轮对话由后端 SQLite 负责，这里只用于给
      「后端第一次见到的会话」补齐上下文（会话已有记录时以数据库为准）。
    - ``contextWindow``：可选，覆盖本次请求的最大上下文窗口（token）。
    """

    message: str = Field(min_length=1, max_length=32000)
    config: TravelConfig = Field(default_factory=TravelConfig)
    session_id: str | None = None
    history: list[ConversationTurn] = Field(default_factory=list)
    context_window: int | None = Field(default=None, ge=MIN_WINDOW_TOKENS, le=MAX_WINDOW_TOKENS)
