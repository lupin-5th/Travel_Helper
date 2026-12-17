"""Agent 工具链集成测试：模型 → 工具 → 模型，以及 runner 的 SSE ``tool`` 事件。

全部离线执行：

- 工具内部的 HTTP 用 ``httpx.MockTransport`` 伪造，不访问高德真实接口；
- 模型用 :class:`ScriptedChatModel` 按顺序返回预设消息，不调用真实 LLM；
- 会话落库用 pytest 的 ``tmp_path`` 上的临时 SQLite。

这些测试验证的是「接线」：工具确实被注册进 LangGraph、模型发起的 tool_call 能执行、
工具结果能回到模型、SSE 事件与落库符合协议。
"""

from __future__ import annotations

import json
from typing import Any

import httpx
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult

from app.agents.graph import ToolEventReporter, build_travel_agent
from app.agents.runner import stream_agent_events
from app.context import ContextWindowPolicy
from app.conversation.store import ConversationStore
from app.models.chat import ChatRequest
from app.services.providers import ResolvedProvider
from app.services.tools import TOOL_LABELS
from app.Traffic import build_traffic_tools

AMAP_KEY = "test-amap-key-0123456789"


class ScriptedChatModel(BaseChatModel):
    """按顺序返回预设 ``AIMessage`` 的假模型（不发网络请求）。"""

    responses: list[AIMessage]
    cursor: int = 0
    seen_inputs: list[list[Any]] = []
    bound_tools: list[str] = []

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def bind_tools(self, tools, **kwargs: Any):  # type: ignore[override]
        self.bound_tools = [getattr(tool, "name", str(tool)) for tool in tools]
        return self

    def _generate(
        self,
        messages: list[Any],
        stop: list[str] | None = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> ChatResult:
        self.seen_inputs.append(list(messages))
        message = self.responses[min(self.cursor, len(self.responses) - 1)]
        self.cursor += 1
        return ChatResult(generations=[ChatGeneration(message=message)])


def _route_tool_call() -> AIMessage:
    return AIMessage(
        content="",
        tool_calls=[
            {
                "name": "amap_route",
                "args": {"origin": "杭州西湖", "destination": "杭州东站", "mode": "driving"},
                "id": "call_route_1",
                "type": "tool_call",
            }
        ],
    )


def _amap_transport(calls: list[str]) -> httpx.MockTransport:
    """伪造高德：2 次地理编码 + 1 次驾车路径规划。"""

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if request.url.path == "/v3/geocode/geo":
            address = request.url.params.get("address", "")
            location = "120.1500,30.2600" if "西湖" in address else "120.2030,30.2900"
            return httpx.Response(
                200,
                json={
                    "status": "1",
                    "info": "OK",
                    "infocode": "10000",
                    "count": "1",
                    "geocodes": [
                        {
                            "formatted_address": address,
                            "province": "浙江省",
                            "city": "杭州市",
                            "district": "西湖区",
                            "adcode": "330100",
                            "citycode": "0571",
                            "location": location,
                            "level": "兴趣点",
                        }
                    ],
                },
            )
        if request.url.path == "/v3/direction/driving":
            return httpx.Response(
                200,
                json={
                    "status": "1",
                    "info": "OK",
                    "infocode": "10000",
                    "route": {
                        "origin": "120.1500,30.2600",
                        "destination": "120.2030,30.2900",
                        "taxi_cost": "12",
                        "paths": [
                            {
                                "distance": "8387",
                                "duration": "353",
                                "tolls": "0",
                                "traffic_lights": [{"h": 23}],
                                "steps": [
                                    {
                                        "instruction": "沿北山街向西行驶",
                                        "road": "北山街",
                                        "distance": "500",
                                        "duration": "60",
                                        "polyline": "120.15,30.26;120.16,30.27",
                                        "tmcs": [{"status": "畅通", "distance": "500", "speed": "40"}],
                                    }
                                ],
                            }
                        ],
                    },
                },
            )
        return httpx.Response(404, json={"status": "0", "info": "NOT_FOUND", "infocode": "404"})

    return httpx.MockTransport(handler)


async def test_agent_calls_amap_route_tool_then_answers(service_config) -> None:
    calls: list[str] = []
    tools = build_traffic_tools(service_config, transport=_amap_transport(calls))
    model = ScriptedChatModel(
        responses=[
            _route_tool_call(),
            AIMessage(content="从西湖到杭州东站驾车约 8.4 公里，约 6 分钟。"),
        ]
    )

    graph = build_travel_agent(model, tools)
    result = await graph.ainvoke({"messages": [HumanMessage(content="杭州西湖到杭州东站开车多久？")]})
    messages = result["messages"]

    tool_messages = [message for message in messages if isinstance(message, ToolMessage)]
    assert len(tool_messages) == 1
    payload = json.loads(tool_messages[0].content)
    assert payload["ok"] is True
    assert payload["distance_m"] == 8387
    assert payload["steps"][0]["traffic_status"] == "畅通"

    assert messages[-1].content.startswith("从西湖到杭州东站")
    assert calls == ["/v3/geocode/geo", "/v3/geocode/geo", "/v3/direction/driving"]

    # 模型看到了 bind_tools 注入的工具，系统提示词里也列出了本轮可用工具
    assert model.bound_tools == ["amap_geocode", "amap_route"]
    system_message = model.seen_inputs[0][0]
    assert isinstance(system_message, SystemMessage)
    assert "amap_route" in system_message.content
    assert "可用工具" in system_message.content


async def test_tool_events_include_frontend_label(service_config) -> None:
    calls: list[str] = []
    tools = build_traffic_tools(service_config, transport=_amap_transport(calls))
    model = ScriptedChatModel(
        responses=[_route_tool_call(), AIMessage(content="路线已查询完成。")]
    )
    graph = build_travel_agent(model, tools)
    reporter = ToolEventReporter(TOOL_LABELS)

    events = [
        chunk
        async for chunk in graph.astream(
            {"messages": [HumanMessage(content="杭州西湖到杭州东站怎么走？")]},
            config={"callbacks": [reporter]},
            stream_mode="custom",
        )
    ]
    running = [event for event in events if event.get("status") == "running"]
    completed = [event for event in events if event.get("status") == "completed"]

    assert running and completed
    assert running[0]["tool"] == "amap_route"
    assert running[0]["label"] == TOOL_LABELS["amap_route"]


async def test_agent_without_tools_does_not_fake_tool_use() -> None:
    model = ScriptedChatModel(responses=[AIMessage(content="请先告诉我目的地和出行时间。")])
    # 测试环境没有配置任何 Key：load_tools() 返回空列表，图里不会挂 tools 节点
    graph = build_travel_agent(model)

    result = await graph.ainvoke({"messages": [HumanMessage(content="帮我规划一次旅行")]})
    assert all(not isinstance(message, ToolMessage) for message in result["messages"])

    system_message = model.seen_inputs[0][0]
    assert isinstance(system_message, SystemMessage)
    assert "没有任何外部工具可用" in system_message.content


async def test_runner_streams_tool_events_and_persists(
    tmp_path, monkeypatch, service_config
) -> None:
    import app.agents.runner as runner_module

    calls: list[str] = []
    transport = _amap_transport(calls)
    model = ScriptedChatModel(
        responses=[_route_tool_call(), AIMessage(content="从西湖到杭州东站驾车约 8.4 公里。")]
    )

    monkeypatch.setattr(runner_module, "build_chat_model", lambda resolved: model)
    monkeypatch.setattr(
        runner_module,
        "load_tools",
        lambda config, *, session_id=None: build_traffic_tools(config, transport=transport),
    )

    store = ConversationStore(tmp_path / "conversations.db")
    policy = ContextWindowPolicy.from_settings()
    request = ChatRequest(
        message="杭州西湖到杭州东站开车多久？",
        config=service_config,
        session_id="s-tool-test",
    )
    resolved = ResolvedProvider(
        provider="siliconflow",
        model="fake-model",
        base_url="http://fake.local",
        api_key="sk-fake",
    )

    async def never_disconnected() -> bool:
        return False

    events = [
        event
        async for event in stream_agent_events(
            request,
            resolved,
            is_disconnected=never_disconnected,
            store=store,
            policy=policy,
        )
    ]

    names = [event.event for event in events]
    assert names[0] == "status"
    assert "tool" in names
    assert "done" in names
    assert names[-1] == "done"

    tool_events = [event for event in events if event.event == "tool"]
    assert {event.data["status"] for event in tool_events} == {"running", "completed"}
    assert tool_events[0].data["tool"] == "amap_route"
    assert tool_events[0].data["label"] == TOOL_LABELS["amap_route"]

    chunks = "".join(
        event.data["content"] for event in events if event.event == "chunk"
    )
    assert chunks.startswith("从西湖到杭州东站")

    snapshot = await store.load_context("s-tool-test")
    assert len(snapshot.messages) >= 3
    assert any(isinstance(message, ToolMessage) for message in snapshot.messages)

def _save_itinerary_tool_call() -> AIMessage:
    return AIMessage(
        content="",
        tool_calls=[
            {
                "name": "save_itinerary",
                "args": {
                    "destination": "杭州",
                    "days": [
                        {
                            "title": "西湖环线",
                            "spots": [
                                {"name": "西湖断桥", "start_time": "09:30", "category": "sight", "cost": 0},
                                {"name": "楼外楼", "category": "food", "cost": 200},
                            ],
                        }
                    ],
                },
                "id": "call_save_plan",
                "type": "tool_call",
            }
        ],
    )


async def test_runner_emits_artifact_events_after_saving_itinerary(
    tmp_path, monkeypatch, service_config
) -> None:
    """模型调用 save_itinerary 后，runner 会在 done 前补发 itinerary / budget 事件。"""
    import app.agents.runner as runner_module
    import app.artifacts.pipeline as pipeline_module
    from app.artifacts.store import get_artifact_store

    model = ScriptedChatModel(
        responses=[_save_itinerary_tool_call(), AIMessage(content="行程已生成，可在「行程」页查看。")]
    )

    async def fake_map_builder(itinerary, **kwargs):
        return None  # 不访问真实高德接口

    monkeypatch.setattr(pipeline_module, "build_map_payload", fake_map_builder)
    monkeypatch.setattr(runner_module, "build_chat_model", lambda resolved: model)

    store = ConversationStore(tmp_path / "conversations.db")
    policy = ContextWindowPolicy.from_settings()
    request = ChatRequest(
        message="帮我规划杭州两天的行程",
        config=service_config,
        session_id="s-artifacts",
    )
    resolved = ResolvedProvider(
        provider="siliconflow",
        model="fake-model",
        base_url="http://fake.local",
        api_key="sk-fake",
    )

    async def never_disconnected() -> bool:
        return False

    events = [
        event
        async for event in stream_agent_events(
            request,
            resolved,
            is_disconnected=never_disconnected,
            store=store,
            policy=policy,
        )
    ]

    names = [event.event for event in events]
    assert names[-1] == "done"
    assert "itinerary" in names
    assert "budget" in names
    # 结构化事件必须发生在 done 之前（前端 done 之后不再接收数据）
    assert names.index("itinerary") < names.index("done")
    assert names.index("budget") < names.index("done")

    itinerary_event = next(event for event in events if event.event == "itinerary")
    assert itinerary_event.data["destination"] == "杭州"
    assert itinerary_event.data["days"][0]["spots"][0]["name"] == "西湖断桥"

    budget_event = next(event for event in events if event.event == "budget")
    assert budget_event.data["total"] == 200.0

    tool_events = [event for event in events if event.event == "tool"]
    assert any(event.data["tool"] == "save_itinerary" for event in tool_events)

    saved = await get_artifact_store().load("s-artifacts", "itinerary")
    assert saved is not None and saved["destination"] == "杭州"
