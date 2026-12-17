"""对话路由：``POST /api/chat/stream``（SSE 流式回复）。"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse

from app.agents import stream_agent_events
from app.api.sse import encode_sse
from app.context import ContextWindowPolicy
from app.conversation import get_conversation_store
from app.models.chat import ChatRequest
from app.services.providers import ProviderNotConfiguredError, resolve_active_provider

__all__ = ["router"]

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api", tags=["chat"])

_SSE_HEADERS = {
    "Cache-Control": "no-cache",
    "Connection": "keep-alive",
    # 让反向代理（Nginx 等）不要缓冲，保证 token 实时到达浏览器。
    "X-Accel-Buffering": "no",
}


@router.post("/chat/stream")
async def chat_stream(payload: ChatRequest, request: Request) -> StreamingResponse:
    """发送一条消息并以 ``text/event-stream`` 流式返回助手回复。

    配置缺失属于请求问题，直接返回 400（前端会显示 ``detail``）；
    生成过程中的失败走 SSE ``error`` 事件。
    """
    if not payload.message.strip():
        raise HTTPException(status_code=400, detail="消息内容不能为空。")

    try:
        resolved = resolve_active_provider(payload.config)
    except ProviderNotConfiguredError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    logger.info(
        "对话请求：provider=%s model=%s session=%s history=%d",
        resolved.provider,
        resolved.model,
        payload.session_id,
        len(payload.history),
    )

    policy = ContextWindowPolicy.from_settings(max_tokens=payload.context_window)
    store = get_conversation_store()

    async def event_stream() -> AsyncIterator[str]:
        async for event in stream_agent_events(
            payload,
            resolved,
            is_disconnected=request.is_disconnected,
            store=store,
            policy=policy,
        ):
            yield encode_sse(event)

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers=_SSE_HEADERS,
    )
