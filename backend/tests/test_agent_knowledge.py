"""Agent 知识库接入：retrieve 节点注入上下文、SSE 事件、失败降级、runner 接线。

全部离线：模型用 ``ScriptedChatModel``，知识库用假 provider / 假 runtime。
"""

from __future__ import annotations

from typing import Any

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langchain_core.outputs import ChatGeneration, ChatResult

from app.agents.graph import KNOWLEDGE_TOOL_NAME, build_travel_agent
from app.knowledge.schemas import KnowledgeContext, KnowledgeHit


class ScriptedChatModel(BaseChatModel):
    """按顺序返回预设消息的假模型（不发网络请求）。"""

    responses: list[AIMessage]
    cursor: int = 0
    seen_inputs: list[list[Any]] = []

    @property
    def _llm_type(self) -> str:
        return "scripted-knowledge"

    def bind_tools(self, tools, **kwargs: Any):  # type: ignore[override]
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs: Any) -> ChatResult:
        self.seen_inputs.append(list(messages))
        message = self.responses[min(self.cursor, len(self.responses) - 1)]
        self.cursor += 1
        return ChatResult(generations=[ChatGeneration(message=message)])


class _FakeProvider:
    def __init__(self, block: str, *, reason: str = "ok", raise_error: bool = False) -> None:
        self.block = block
        self.reason = reason
        self.raise_error = raise_error
        self.queries: list[str] = []

    async def context_for(self, query: str) -> KnowledgeContext:
        self.queries.append(query)
        if self.raise_error:
            raise RuntimeError("knowledge down")
        return KnowledgeContext(query=query, block=self.block, hits=[], reason=self.reason)


def _knowledge_block() -> str:
    hit = KnowledgeHit(
        point_id="p1",
        kind="guide",
        city="济南",
        doc="济南三天两晚旅游攻略",
        section="Day1｜泉水核心线",
        text="趵突泉门票 40 元，学生半价。",
        score=0.78,
    )
    return f"## 知识库参考（本轮已检索）\n[1] {hit.citation}\n{hit.text}"


async def test_retrieve_node_injects_context_into_system_prompt() -> None:
    model = ScriptedChatModel(responses=[AIMessage(content="趵突泉门票 40 元（攻略·济南 Day1｜泉水核心线）。")])
    provider = _FakeProvider(_knowledge_block())
    graph = build_travel_agent(model, [], knowledge=provider)

    await graph.ainvoke({"messages": [HumanMessage(content="济南趵突泉门票多少钱")]})

    assert provider.queries == ["济南趵突泉门票多少钱"]
    system_message = model.seen_inputs[0][0]
    assert isinstance(system_message, SystemMessage)
    assert "## 知识库参考" in system_message.content
    assert "趵突泉门票 40 元" in system_message.content


async def test_retrieve_node_emits_tool_events() -> None:
    model = ScriptedChatModel(responses=[AIMessage(content="好的。")])
    provider = _FakeProvider(_knowledge_block())
    graph = build_travel_agent(model, [], knowledge=provider)

    events = [
        chunk
        async for chunk in graph.astream(
            {"messages": [HumanMessage(content="济南怎么玩")]},
            stream_mode="custom",
        )
    ]
    assert [event["status"] for event in events] == ["running", "completed"]
    assert all(event["tool"] == KNOWLEDGE_TOOL_NAME for event in events)
    assert events[0]["detail"]["query"] == "济南怎么玩"
    assert events[1]["detail"]["reason"] == "ok"


async def test_retrieve_failure_degrades_and_marks_tool_failed() -> None:
    model = ScriptedChatModel(responses=[AIMessage(content="我先按已知信息回答。")])
    provider = _FakeProvider("", raise_error=True)
    graph = build_travel_agent(model, [], knowledge=provider)

    events = [
        chunk
        async for chunk in graph.astream(
            {"messages": [HumanMessage(content="济南怎么玩")]},
            stream_mode="custom",
        )
    ]
    assert [event["status"] for event in events] == ["running", "failed"]

    result = await graph.ainvoke({"messages": [HumanMessage(content="济南怎么玩")]})
    assert result["messages"][-1].content == "我先按已知信息回答。"


async def test_no_knowledge_provider_keeps_old_behavior() -> None:
    model = ScriptedChatModel(responses=[AIMessage(content="你好。")])
    graph = build_travel_agent(model, [])

    events = [
        chunk
        async for chunk in graph.astream(
            {"messages": [HumanMessage(content="济南怎么玩")]},
            stream_mode="custom",
        )
    ]
    assert events == []
    system_message = model.seen_inputs[0][0]
    assert isinstance(system_message, SystemMessage)
    # 基础提示词里会说明「没有这个标题 = 知识库不可用」，但不应出现真正注入的分节
    assert "## 知识库参考（本轮已检索）" not in system_message.content


# ---------------------------------------------------------------------- #
# runner 接线                                                             #
# ---------------------------------------------------------------------- #


class _FakeRuntime:
    """runner 只用它做日志和 ``context_for``。"""

    def __init__(self, block: str) -> None:
        self.block = block
        self.collections = {"guide": "travel_guide", "insights": "travel_insights"}

        class _Cities:
            @staticmethod
            def cities():
                class _City:
                    display = "济南"

                return [_City()]

        self.cities = _Cities()

    async def context_for(self, query: str) -> KnowledgeContext:
        return KnowledgeContext(query=query, block=self.block, hits=[], reason="ok")


async def test_runner_wires_knowledge_runtime(tmp_path, monkeypatch) -> None:
    import app.agents.runner as runner_module
    from app.context import ContextWindowPolicy
    from app.conversation.store import ConversationStore
    from app.models.chat import ChatRequest
    from app.services.providers import ResolvedProvider

    model = ScriptedChatModel(responses=[AIMessage(content="趵突泉门票 40 元。")])
    block = _knowledge_block()

    async def _no_artifacts(**kwargs):
        if False:  # pragma: no cover - 让它成为异步生成器
            yield None

    monkeypatch.setattr(runner_module, "build_chat_model", lambda resolved: model)
    monkeypatch.setattr(runner_module, "get_knowledge_runtime", lambda *args, **kwargs: _FakeRuntime(block))
    monkeypatch.setattr(runner_module, "build_artifact_events", _no_artifacts)

    store = ConversationStore(tmp_path / "conversations.db")
    request = ChatRequest(message="济南趵突泉门票多少钱", session_id="s-rag-test")
    resolved = ResolvedProvider(
        provider="siliconflow", model="fake-model", base_url="http://fake.local", api_key="sk-fake"
    )

    async def never_disconnected() -> bool:
        return False

    events = [
        event
        async for event in runner_module.stream_agent_events(
            request,
            resolved,
            is_disconnected=never_disconnected,
            store=store,
            policy=ContextWindowPolicy.from_settings(),
        )
    ]

    tool_events = [event for event in events if event.event == "tool"]
    assert [event.data["tool"] for event in tool_events] == [KNOWLEDGE_TOOL_NAME, KNOWLEDGE_TOOL_NAME]
    assert [event.data["status"] for event in tool_events] == ["running", "completed"]
    assert events[-1].event == "done"

    system_message = model.seen_inputs[0][0]
    assert isinstance(system_message, SystemMessage)
    assert "知识库参考" in system_message.content
