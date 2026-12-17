"""LangGraph 智能体图。

结构（有知识库时多一个前置检索节点）::

    START ──► retrieve ──► agent ──(有 tool_calls)──► tools ──► agent
                                 └──(没有 tool_calls)──► END

- ``retrieve``（可选）：把本轮用户问题向量化、到 Qdrant 召回攻略 / 心得片段，
  拼成「## 知识库参考」写进 state，并通过 ``custom`` 流发一条 ``tool`` 事件
  （前端复用现有的工具胶囊文案「正在检索 Qdrant 攻略知识库」）。
  知识库未启用 / 不可用时这个节点不加进图，行为与之前完全一致。
- 检索是**每轮固定发生一次**的，不交给模型决定：保证「涉及攻略信息时一定有素材」，
  也少一次模型决策往返。检索失败只降级，不影响回答。

流式输出不走 ``astream_events``：它内部用后台任务跑图，被取消时上游模型连接会悬着。
这里由 runner 直接以 ``stream_mode=["messages", "updates", "custom"]`` 驱动图，
工具生命周期由 :class:`ToolEventReporter` 写进 ``custom`` 流。
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from typing import Any, Protocol, runtime_checkable

from langchain_core.callbacks import AsyncCallbackHandler
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import SystemMessage
from langchain_core.tools import BaseTool
from langgraph.config import get_stream_writer
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.prebuilt import ToolNode, tools_condition

from app.agents.prompts import build_system_prompt
from app.agents.state import TravelAgentState
from app.context import ContextManager
from app.knowledge.retriever import build_query
from app.knowledge.schemas import KnowledgeContext
from app.services.tools import TOOL_LABELS, load_tools

__all__ = [
    "KNOWLEDGE_TOOL_NAME",
    "KnowledgeProvider",
    "TOOL_EVENT_KIND",
    "ToolEventReporter",
    "build_travel_agent",
]

TOOL_EVENT_KIND = "tool"
"""自定义流里工具事件的 ``kind`` 值。"""

KNOWLEDGE_TOOL_NAME = "qdrant_knowledge"
"""知识库检索在 SSE ``tool`` 事件里的工具名（与前端 TOOL_META 对齐）。"""


@runtime_checkable
class KnowledgeProvider(Protocol):
    """前置检索节点的依赖（生产用 ``KnowledgeRuntime``，测试可注入假实现）。"""

    async def context_for(self, query: str) -> KnowledgeContext:
        """给定查询，返回要注入提示词的上下文（失败时返回「不可用」块，不抛异常）。"""


def _emit(payload: dict[str, Any]) -> None:
    """往 LangGraph ``custom`` 流写事件；不在图执行上下文里时静默忽略。"""
    try:
        get_stream_writer()(payload)
    except Exception:  # noqa: BLE001 - 没有 writer 说明不在图里，忽略即可
        pass


class ToolEventReporter(AsyncCallbackHandler):
    """把工具调用的开始 / 结束 / 失败写成 LangGraph 自定义流事件。

    runner 以 ``stream_mode="custom"`` 收到后转成 SSE ``tool`` 事件。
    """

    def __init__(self, labels: dict[str, str] | None = None) -> None:
        self._names: dict[str, str] = {}
        # 工具名 → 前端工具胶囊文案；前端 TOOL_META 也有兜底文案，这里可覆盖。
        self._labels = dict(labels or {})

    @staticmethod
    def _emit(payload: dict[str, Any]) -> None:
        try:
            get_stream_writer()(payload)
        except Exception:  # noqa: BLE001 - 不在图执行上下文里时没有 writer，忽略即可
            pass

    async def on_tool_start(
        self,
        serialized: dict[str, Any] | None,
        input_str: str,
        *,
        run_id: Any,
        inputs: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> None:
        name = (serialized or {}).get("name") or "tool"
        self._names[str(run_id)] = name
        event: dict[str, Any] = {
            "kind": TOOL_EVENT_KIND,
            "id": str(run_id),
            "tool": name,
            "status": "running",
            "detail": inputs if inputs is not None else input_str,
        }
        label = self._labels.get(name)
        if label:
            event["label"] = label
        self._emit(event)

    async def on_tool_end(self, output: Any, *, run_id: Any, **kwargs: Any) -> None:
        name = self._names.pop(str(run_id), "tool")
        self._emit({"kind": TOOL_EVENT_KIND, "id": str(run_id), "tool": name, "status": "completed"})

    async def on_tool_error(self, error: BaseException, *, run_id: Any, **kwargs: Any) -> None:
        name = self._names.pop(str(run_id), "tool")
        self._emit(
            {
                "kind": TOOL_EVENT_KIND,
                "id": str(run_id),
                "tool": name,
                "status": "failed",
                "detail": str(error),
            }
        )


def build_travel_agent(
    model: BaseChatModel,
    tools: Sequence[BaseTool] | None = None,
    *,
    context_manager: ContextManager | None = None,
    session_id: str | None = None,
    knowledge: KnowledgeProvider | None = None,
    knowledge_history_turns: int = 1,
) -> CompiledStateGraph:
    """用给定聊天模型（已按 Provider 配置好）构造智能体。

    ``tools`` 省略时读取 :func:`app.services.tools.load_tools`。
    ``context_manager`` 给出时，agent 节点每次调用模型前都先让它按窗口策略挑选输入
    （系统提示词 + 摘要 + 未压缩的最近消息）；省略时整段历史原样发送。
    ``knowledge`` 给出时，在 agent 之前插入 ``retrieve`` 节点做一次知识库检索。
    """
    active_tools = list(tools if tools is not None else load_tools())
    model_with_tools = model.bind_tools(active_tools) if active_tools else model

    tool_names = [tool.name for tool in active_tools]

    async def retrieve_node(state: TravelAgentState) -> dict[str, str]:
        """固定前置检索：生成本轮知识库上下文（失败只降级，不中断对话）。"""
        assert knowledge is not None
        query = build_query(state["messages"], history_turns=knowledge_history_turns)
        if not query.strip():
            return {}
        label = TOOL_LABELS.get(KNOWLEDGE_TOOL_NAME)
        event_id = uuid.uuid4().hex
        running: dict[str, Any] = {
            "kind": TOOL_EVENT_KIND,
            "id": event_id,
            "tool": KNOWLEDGE_TOOL_NAME,
            "status": "running",
            "detail": {"query": query[:120]},
        }
        if label:
            running["label"] = label
        _emit(running)

        try:
            context = await knowledge.context_for(query)
        except Exception:  # noqa: BLE001 - 检索绝不能拖垮回答
            _emit(
                {
                    "kind": TOOL_EVENT_KIND,
                    "id": event_id,
                    "tool": KNOWLEDGE_TOOL_NAME,
                    "status": "failed",
                    "detail": "知识库检索失败，已跳过本轮检索",
                }
            )
            return {"knowledge_context": ""}

        status = "failed" if context.reason in ("unavailable", "timeout") else "completed"
        done: dict[str, Any] = {
            "kind": TOOL_EVENT_KIND,
            "id": event_id,
            "tool": KNOWLEDGE_TOOL_NAME,
            "status": status,
            "detail": context.summary(),
        }
        if label:
            done["label"] = label
        _emit(done)
        return {"knowledge_context": context.block}

    async def agent_node(state: TravelAgentState) -> dict[str, list]:
        # 系统提示词只列出本轮真实注册的工具：没配 Key 的服务不会出现，模型就不会假装调用。
        system_prompt = build_system_prompt(tool_names, state.get("knowledge_context", ""))
        if context_manager is not None:
            model_input = await context_manager.build_model_input(
                session_id or "",
                state["messages"],
                model=model,
                system_prompt=system_prompt,
            )
        else:
            # 系统提示词只在这一层注入，不写进 state，避免污染前端带来的历史消息。
            model_input = [SystemMessage(content=system_prompt), *state["messages"]]
        response = await model_with_tools.ainvoke(model_input)
        return {"messages": [response]}

    graph = StateGraph(TravelAgentState)
    graph.add_node("agent", agent_node)
    if knowledge is not None:
        graph.add_node("retrieve", retrieve_node)
        graph.add_edge(START, "retrieve")
        graph.add_edge("retrieve", "agent")
    else:
        graph.add_edge(START, "agent")

    if active_tools:
        graph.add_node("tools", ToolNode(active_tools))
        graph.add_conditional_edges("agent", tools_condition, {"tools": "tools", END: END})
        graph.add_edge("tools", "agent")
    else:
        graph.add_edge("agent", END)

    return graph.compile()
