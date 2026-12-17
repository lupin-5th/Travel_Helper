r"""运行智能体，并把 LangGraph 的流式输出翻译成前端 SSE 事件。

多轮对话由 ``conversation``（SQLite）负责：每轮先把用户消息落库，再从库里取出
「未压缩的上下文」作为图输入；本轮模型 / 工具产生的消息在结束时落库
（用户中止时也保存已生成的部分），所以后续轮次能接着上一轮聊。

图由一个独立任务驱动（见 :func:`_pump`），客户端断开时取消该任务，
整条链路（含上游模型的 HTTP 连接）会立刻收尾。

前端协议见 ``docs/api-contract.md`` 第 3 节：

| event      | data                                            | 触发时机                      |
| ---------- | ----------------------------------------------- | ----------------------------- |
| ``status`` | ``{"phase": "thinking"\|"streaming"\|"tool"}``   | 开始 / 首个 token / 调用工具  |
| ``chunk``  | ``{"content": "..."}``                          | 模型输出的增量文本            |
| ``tool``   | ``{"id","tool","status","detail"}``             | 工具 running/completed/failed |
| ``done``   | ``{}``                                          | 正常结束                      |
| ``error``  | ``{"message": "..."}``                          | 失败（文案已脱敏）            |
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
import traceback
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any
from uuid import uuid4

import httpx
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from langgraph.constants import TAG_NOSTREAM

from app.agents.graph import TOOL_EVENT_KIND, ToolEventReporter, build_travel_agent
from app.artifacts.pipeline import build_artifact_events
from app.config import get_settings
from app.context import ContextManager, ContextWindowPolicy
from app.context.compression import SUMMARY_SOURCE
from app.conversation import ConversationStore, MessageStatus
from app.knowledge import get_knowledge_runtime
from app.models.chat import ChatRequest
from app.models.events import AssistantPhase, SseEvent
from app.security import redact_secrets
from app.services.providers import ProviderError, ResolvedProvider, build_chat_model
from app.services.tools import TOOL_LABELS, load_tools

__all__ = ["stream_agent_events"]

logger = logging.getLogger(__name__)

_AGENT_NODE = "agent"
_RECURSION_LIMIT = 12
_DISCONNECT_CHECK_INTERVAL = 0.3
_QUEUE_MAXSIZE = 256
_DETAIL_LIMIT = 200
_ERROR_LIMIT = 200
_STREAM_MODES = ["messages", "updates", "custom"]


def _is_summary_run(metadata: dict[str, Any]) -> bool:
    """是否为上下文压缩的那次模型调用（它的 token 不属于回答）。"""
    return metadata.get("lc_source") == SUMMARY_SOURCE or TAG_NOSTREAM in (metadata.get("tags") or [])


def _extract_text(chunk: Any) -> str:
    """取出消息片段里的文本（兼容 str 与 content blocks 两种形态）。"""
    content = getattr(chunk, "content", None)
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict) and block.get("type") == "text":
                text = block.get("text")
                if isinstance(text, str):
                    parts.append(text)
        return "".join(parts)
    return ""


def _summarize(value: Any, secrets: list[str]) -> str | None:
    """把工具入参 / 报错压成一行短文本，用作前端工具胶囊的悬浮提示。"""
    if value is None:
        return None
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    text = " ".join(redact_secrets(text, secrets).split())
    return text[:_DETAIL_LIMIT] or None


def _user_error_message(exc: BaseException, resolved: ResolvedProvider, secrets: list[str]) -> str:
    """把任意异常转成可以展示给用户的脱敏文案。"""
    if isinstance(exc, ProviderError):
        return str(exc)
    if isinstance(exc, (httpx.ConnectError, httpx.ConnectTimeout)):
        return f"无法连接到 {resolved.provider} 服务（{resolved.base_url}），请确认服务已启动。"

    status = getattr(exc, "status_code", None)
    if status is None:
        status = getattr(getattr(exc, "response", None), "status_code", None)
    if status in (401, 403):
        # 鉴权失败时完全不回显上游文本（上游可能把 Authorization 带进报错）。
        return f"模型服务鉴权失败（HTTP {status}），请检查 API Key 是否有效。"
    if status == 429:
        return "模型服务请求过于频繁或额度不足（HTTP 429），请稍后再试。"

    text = redact_secrets(str(exc) or type(exc).__name__, secrets)[:_ERROR_LIMIT]
    if status:
        return f"模型服务返回错误（HTTP {status}）：{text}"
    return f"生成失败：{text}"


def _safe_traceback(exc: BaseException, secrets: list[str]) -> str:
    """格式化异常堆栈（含异常链）并脱敏。"""
    return redact_secrets("".join(traceback.format_exception(exc)), secrets)


async def _pump(
    stream: AsyncIterator[tuple[str, Any]],
    queue: asyncio.Queue[tuple[str, Any]],
) -> None:
    """在独立任务里消费图的流式输出，并放进队列。

    为什么要单独一个任务：客户端断开时，本生成器只是被取消 / 关闭，挂在它身上的
    流会一直悬着，上游模型连接要等到垃圾回收才断开，白白继续生成。
    把流放进独立任务后，取消这个任务就能让整条链路立刻收尾。
    """
    try:
        async for item in stream:
            await queue.put(("item", item))
        await queue.put(("end", None))
    except Exception as exc:  # noqa: BLE001 - 交给消费方转成 SSE error 事件
        await queue.put(("error", exc))


async def _stop(producer: asyncio.Task[None]) -> None:
    """取消事件流任务并等它收尾（上游模型连接随之关闭）。"""
    producer.cancel()
    try:
        await producer
    except BaseException:  # noqa: BLE001 - 收尾时的异常不应盖掉正在传播的异常
        pass


_teardown_tasks: set[asyncio.Task[None]] = set()


def _schedule_stop(producer: asyncio.Task[None]) -> None:
    """把收尾交给独立任务执行。

    客户端断开时，本生成器所在的任务处在 anyio 的已取消作用域里（Starlette 的取消是
    电平触发的）：作用域内任何 ``await`` 都会立刻抛 ``CancelledError``，屏蔽作用域也挡不住
    已经投递到任务上的取消。所以收尾必须交给一个不受该作用域影响的任务，
    否则事件流任务收尾被打断，上游模型会继续把整段回答生成完。
    """
    task = asyncio.create_task(_stop(producer))
    _teardown_tasks.add(task)
    task.add_done_callback(_teardown_tasks.discard)


async def _persist_user_turn(store: ConversationStore, request: ChatRequest, session_id: str) -> None:
    """落库本轮用户消息；会话第一次出现时，先把前端带来的历史导入。"""
    if request.history and await store.message_count(session_id) == 0:
        seed = [
            HumanMessage(content=turn.content.strip())
            if turn.role == "user"
            else AIMessage(content=turn.content.strip())
            for turn in request.history
            if turn.content.strip()
        ]
        if seed:
            await store.append_messages(session_id, seed, "imported")
            logger.info("会话 session=%s：导入前端历史 %d 条", session_id, len(seed))
    await store.append_messages(
        session_id,
        [HumanMessage(content=request.message.strip())],
        "completed",
    )


async def _persist_outputs(
    store: ConversationStore,
    session_id: str,
    outputs: list[BaseMessage],
    status: MessageStatus,
) -> None:
    if not outputs:
        return
    try:
        await store.append_messages(session_id, outputs, status)
    except Exception:  # noqa: BLE001 - 落库失败不应影响已经生成的回复
        logger.exception("保存本轮回复失败（session=%s）", session_id)


def _persist_outputs_sync(
    store: ConversationStore,
    session_id: str,
    outputs: list[BaseMessage],
    status: MessageStatus,
) -> None:
    """请求被取消时使用：此时不能再 ``await``，直接同步写库。"""
    if not outputs:
        return
    try:
        store.append_messages_sync(session_id, outputs, status)
    except Exception:  # noqa: BLE001
        logger.exception("保存本轮回复失败（session=%s）", session_id)


async def stream_agent_events(
    request: ChatRequest,
    resolved: ResolvedProvider,
    *,
    is_disconnected: Callable[[], Awaitable[bool]],
    store: ConversationStore,
    policy: ContextWindowPolicy,
) -> AsyncIterator[SseEvent]:
    """运行智能体并产出 SSE 事件。

    ``resolved`` 已在路由层解析并校验过；这里负责落库、构造模型、跑图、翻译事件。
    客户端断开时静默结束，不发 ``error``。
    """
    secrets = [resolved.api_key] if resolved.api_key else []
    session_id = (request.session_id or "").strip() or uuid4().hex
    phase: AssistantPhase = "thinking"
    yield SseEvent("status", {"phase": phase})

    outputs: list[BaseMessage] = []
    streamed: list[str] = []
    persisted = False

    def collected() -> list[BaseMessage]:
        """本轮要落库的消息；图没给出完整消息时退回已流式输出的文本。"""
        if outputs:
            return outputs
        text = "".join(streamed)
        return [AIMessage(content=text)] if text else []

    try:
        model = build_chat_model(resolved)
        await _persist_user_turn(store, request, session_id)
        snapshot = await store.load_context(session_id)
        logger.info(
            "会话 session=%s：未压缩消息 %d 条（摘要覆盖到 #%d），窗口 %d tokens",
            session_id,
            len(snapshot.messages),
            snapshot.covered_id,
            policy.max_tokens,
        )

        # 按本次请求的配置注册外部工具：只有填了对应 Key 的服务才会出现在工具列表里。
        tools = load_tools(request.config, session_id=session_id)
        logger.info(
            "会话 session=%s：本轮启用工具 %s",
            session_id,
            [tool.name for tool in tools] or "无",
        )

        # 知识库（RAG）：首次调用会建立 Qdrant 连接 / 读取城市表，放线程里避免阻塞事件循环；
        # 未启用或不可用时返回 None，图里不会挂 retrieve 节点（行为与之前一致）。
        knowledge = await asyncio.to_thread(get_knowledge_runtime, None, request.config)
        if knowledge is None:
            logger.info("会话 session=%s：本轮未启用知识库检索", session_id)
        else:
            logger.info(
                "会话 session=%s：本轮知识库可用（集合 %s，城市 %s）",
                session_id,
                ", ".join(knowledge.collections.values()),
                [city.display for city in knowledge.cities.cities()] or "无",
            )

        graph = build_travel_agent(
            model,
            tools,
            context_manager=ContextManager(store, policy),
            session_id=session_id,
            knowledge=knowledge,
            knowledge_history_turns=get_settings().rag_query_history_turns,
        )
        stream = graph.astream(
            {"messages": snapshot.messages},
            config={
                "configurable": {"thread_id": session_id},
                "recursion_limit": _RECURSION_LIMIT,
                "callbacks": [ToolEventReporter(TOOL_LABELS)],
            },
            stream_mode=_STREAM_MODES,
        )

        last_check = time.monotonic()
        queue: asyncio.Queue[tuple[str, Any]] = asyncio.Queue(maxsize=_QUEUE_MAXSIZE)
        producer = asyncio.create_task(_pump(stream, queue))
        try:
            while True:
                item, payload = await queue.get()
                if item == "end":
                    break
                if item == "error":
                    raise payload

                now = time.monotonic()
                if now - last_check >= _DISCONNECT_CHECK_INTERVAL:
                    last_check = now
                    if await is_disconnected():
                        logger.info("客户端已断开，停止生成（session=%s）", session_id)
                        _persist_outputs_sync(store, session_id, collected(), "cancelled")
                        persisted = True
                        return

                mode, chunk = payload
                if mode == "messages":
                    message, metadata = chunk
                    metadata = metadata or {}
                    # 只转发 agent 节点自己的 token；工具内部若调用模型，不混入回答。
                    if metadata.get("langgraph_node") != _AGENT_NODE or _is_summary_run(metadata):
                        continue
                    text = _extract_text(message)
                    if not text:
                        continue
                    streamed.append(text)
                    if phase != "streaming":
                        phase = "streaming"
                        yield SseEvent("status", {"phase": phase})
                    yield SseEvent("chunk", {"content": text})
                elif mode == "updates":
                    # 节点产出的新消息（AI 回复 / 工具结果），用于落库。
                    for update in (chunk or {}).values():
                        if isinstance(update, dict):
                            outputs.extend(
                                message
                                for message in update.get("messages") or []
                                if isinstance(message, BaseMessage)
                            )
                elif mode == "custom" and isinstance(chunk, dict) and chunk.get("kind") == TOOL_EVENT_KIND:
                    status = chunk.get("status")
                    if status == "running" and phase != "tool":
                        phase = "tool"
                        yield SseEvent("status", {"phase": phase})
                    payload: dict[str, Any] = {
                        "id": chunk.get("id"),
                        "tool": chunk.get("tool") or "tool",
                        "status": status if status in ("completed", "failed") else "running",
                        "detail": _summarize(chunk.get("detail"), secrets),
                    }
                    # 可选：后端给出的中文工具文案，覆盖前端 TOOL_META 的默认文案。
                    label = chunk.get("label")
                    if label:
                        payload["label"] = str(label)
                    yield SseEvent("tool", payload)
        except BaseException:
            # 被取消 / 生成器被关闭 / 出错：这里不能再 await（见 _schedule_stop 的说明），
            # 交给独立任务去取消事件流任务并等它收尾。
            _schedule_stop(producer)
            raise
        else:
            await _stop(producer)

        # 先置位再 await：落库在线程里执行，被取消时它仍可能写完，不能再补写一遍。
        persisted = True
        await _persist_outputs(store, session_id, collected(), "completed")

        # 结构化数据：行程 / 预算 / 地图（模型主动调工具写入，或回答结束后兜底提取）。
        # 这一步失败只记日志，不能影响已经流式输出的回答。
        try:
            async for event_name, payload in build_artifact_events(
                session_id=session_id,
                config=request.config,
                model=model,
                user_message=request.message,
                answer_text="".join(streamed),
            ):
                yield SseEvent(event_name, payload)
        except (asyncio.CancelledError, GeneratorExit):
            raise
        except Exception:  # noqa: BLE001 - 结构化数据失败不影响回答
            logger.warning("结构化数据生成失败（session=%s）", session_id, exc_info=True)

        yield SseEvent("done", {})
    except (asyncio.CancelledError, GeneratorExit):
        # 用户点「停止生成」/ 关闭页面：请求被取消或生成器被关闭，
        # 此时不能再 await，直接同步保存已生成的部分。
        if not persisted:
            _persist_outputs_sync(store, session_id, collected(), "cancelled")
        raise
    except Exception as exc:  # noqa: BLE001 - 统一转成 SSE error 事件
        if not persisted:
            persisted = True
            await _persist_outputs(store, session_id, collected(), "error")
        message = _user_error_message(exc, resolved, secrets)
        logger.warning(
            "对话生成失败（provider=%s model=%s error=%s）：%s",
            resolved.provider,
            resolved.model,
            type(exc).__name__,
            message,
        )
        # 堆栈可能夹带上游回显的密钥（例如 401 报错里带 Authorization），
        # 所以格式化后先脱敏再输出，且只在 DEBUG 级别打印。
        logger.debug("异常详情：\n%s", _safe_traceback(exc, secrets))
        yield SseEvent("error", {"message": message})
