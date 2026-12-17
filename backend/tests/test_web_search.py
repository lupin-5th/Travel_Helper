"""Tavily 联网搜索模块测试（全部离线：httpx.MockTransport 伪造响应）。

约定：
- 走 conftest 的 `service_config` / `empty_config` 夹具，不读真实 backend/.env；
- 不访问真实网络，所有 HTTP 都由 MockTransport 伪造；
- 断言错误文案**不包含**测试 Key。
"""

from __future__ import annotations

import json
from collections.abc import Callable

import httpx
import pytest
from langchain_core.tools import BaseTool

from app.config import get_settings
from app.models.config import TravelConfig
from app.Web_Search import (
    TavilyClient,
    WebSearchNotConfiguredError,
    WebSearchUpstreamError,
    build_web_search_tools,
    resolve_api_key,
)
from app.Web_Search.client import CONTENT_LIMIT, TRUNCATED_SUFFIX

TEST_KEY = "test-tavily-key-0123456789"
ENV_KEY = "env-tavily-key-9876543210"

SUCCESS_BODY: dict[str, object] = {
    "query": "杭州西湖 门票",
    "answer": "西湖大部分区域免费，部分景点单独收费。",
    "results": [
        {
            "title": "  西湖门票与开放时间  ",
            "url": "https://example.com/xihu",
            "content": "  西湖景区大部分免费，部分景点单独收费。  ",
            "score": 0.81,
            "raw_content": None,
            "published_date": None,
        },
        {
            "title": "西湖游船",
            "url": "https://example.com/boat",
            "content": "游船票价约 55 元。",
            "score": 0.63,
        },
    ],
    "response_time": 1.2,
    "request_id": "req-1",
}


def _mock_client(handler: Callable[[httpx.Request], httpx.Response]) -> TavilyClient:
    """构造注入了 MockTransport 的客户端。"""
    return TavilyClient(TEST_KEY, transport=httpx.MockTransport(handler))


def _mock_tools(
    config: TravelConfig | None, handler: Callable[[httpx.Request], httpx.Response]
) -> list[BaseTool]:
    """构造注入了 MockTransport 的工具列表。"""
    return build_web_search_tools(config, transport=httpx.MockTransport(handler))


# --------------------------------------------------------------------------- #
# 客户端：请求构造与成功响应解析                                               #
# --------------------------------------------------------------------------- #


async def test_search_success_parses_response_and_sends_expected_request() -> None:
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["method"] = request.method
        captured["path"] = request.url.path
        captured["authorization"] = request.headers.get("authorization")
        captured["content_type"] = request.headers.get("content-type")
        captured["body"] = json.loads(request.content)
        return httpx.Response(200, json=SUCCESS_BODY)

    result = await _mock_client(handler).search("杭州西湖 门票")

    assert captured["method"] == "POST"
    assert captured["path"] == "/search"
    assert captured["authorization"] == f"Bearer {TEST_KEY}"
    assert str(captured["content_type"]).startswith("application/json")

    body = captured["body"]
    assert body["query"] == "杭州西湖 门票"
    assert body["search_depth"] == "basic"
    assert body["topic"] == "general"
    assert body["max_results"] == 5
    assert body["include_answer"] is False
    assert body["include_raw_content"] is False
    assert "days" not in body

    assert result.query == "杭州西湖 门票"
    assert result.answer == "西湖大部分区域免费，部分景点单独收费。"
    assert result.result_count == 2
    assert result.response_time == pytest.approx(1.2)
    assert result.request_id == "req-1"
    assert result.results[0].title == "西湖门票与开放时间"
    assert result.results[0].url == "https://example.com/xihu"
    assert result.results[0].content == "西湖景区大部分免费，部分景点单独收费。"
    assert result.results[0].score == pytest.approx(0.81)


@pytest.mark.parametrize(("requested", "expected"), [(0, 1), (99, 10), (-5, 1), (3, 3)])
async def test_search_clamps_max_results(requested: int, expected: int) -> None:
    bodies: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        return httpx.Response(200, json={"query": "x", "results": []})

    await _mock_client(handler).search("x", max_results=requested)

    assert bodies[0]["max_results"] == expected


async def test_search_news_topic_passes_days() -> None:
    bodies: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        return httpx.Response(200, json={"results": []})

    await _mock_client(handler).search("杭州 限行", topic="news", days=7)

    assert bodies[0]["topic"] == "news"
    assert bodies[0]["days"] == 7


@pytest.mark.parametrize(("requested", "expected"), [(0, 1), (999, 365)])
async def test_search_news_days_clamped(requested: int, expected: int) -> None:
    bodies: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        return httpx.Response(200, json={"results": []})

    await _mock_client(handler).search("x", topic="news", days=requested)

    assert bodies[0]["days"] == expected


async def test_search_general_topic_omits_days() -> None:
    bodies: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        return httpx.Response(200, json={"results": []})

    await _mock_client(handler).search("x", topic="general", days=7)

    assert "days" not in bodies[0]


async def test_search_truncates_long_content() -> None:
    long_text = "长" * (CONTENT_LIMIT + 300)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "title": "  标题  ",
                        "url": "https://example.com/long",
                        "content": f"  {long_text}  ",
                        "score": 0.5,
                    }
                ]
            },
        )

    result = await _mock_client(handler).search("x")

    content = result.results[0].content
    assert content.endswith(TRUNCATED_SUFFIX)
    assert len(content) == CONTENT_LIMIT + len(TRUNCATED_SUFFIX)
    assert content.startswith("长" * CONTENT_LIMIT)
    assert result.results[0].title == "标题"


async def test_search_empty_results_is_success() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"query": "x", "answer": None, "results": []})

    result = await _mock_client(handler).search("x")

    assert result.results == []
    assert result.result_count == 0
    assert result.answer is None


async def test_search_malformed_results_is_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"results": "not-a-list"})

    with pytest.raises(WebSearchUpstreamError) as exc_info:
        await _mock_client(handler).search("x")

    assert "格式不合法" in str(exc_info.value)


# --------------------------------------------------------------------------- #
# 客户端：错误处理（文案可读、不含 Key）                                       #
# --------------------------------------------------------------------------- #


async def test_search_401_reports_invalid_key_without_leaking_key() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"detail": {"error": f"Invalid API key: {TEST_KEY}"}})

    with pytest.raises(WebSearchUpstreamError) as exc_info:
        await _mock_client(handler).search("x")

    message = str(exc_info.value)
    assert "Key" in message
    assert TEST_KEY not in message


async def test_search_429_reports_rate_limit() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, json={"detail": "rate limit exceeded"})

    with pytest.raises(WebSearchUpstreamError) as exc_info:
        await _mock_client(handler).search("x")

    message = str(exc_info.value)
    assert "频率" in message or "额度" in message
    assert TEST_KEY not in message


async def test_search_400_includes_redacted_detail() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            400,
            json={"detail": {"error": f"query invalid: too long; key={TEST_KEY}"}},
        )

    with pytest.raises(WebSearchUpstreamError) as exc_info:
        await _mock_client(handler).search("x")

    message = str(exc_info.value)
    assert "参数" in message
    assert "query invalid" in message
    assert TEST_KEY not in message


async def test_search_500_reports_unavailable() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, json={"detail": "upstream error"})

    with pytest.raises(WebSearchUpstreamError) as exc_info:
        await _mock_client(handler).search("x")

    message = str(exc_info.value)
    assert "服务暂时不可用" in message
    assert "503" in message


async def test_search_network_error_raises_upstream_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    with pytest.raises(WebSearchUpstreamError) as exc_info:
        await _mock_client(handler).search("x")

    message = str(exc_info.value)
    assert "网络" in message
    assert TEST_KEY not in message


async def test_search_timeout_raises_upstream_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out")

    with pytest.raises(WebSearchUpstreamError) as exc_info:
        await _mock_client(handler).search("x")

    assert "超时" in str(exc_info.value)


async def test_search_non_json_response_raises_upstream_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="<html>not json</html>")

    with pytest.raises(WebSearchUpstreamError) as exc_info:
        await _mock_client(handler).search("x")

    assert "JSON" in str(exc_info.value)


# --------------------------------------------------------------------------- #
# Key 解析：请求配置 > backend/.env > 空                                        #
# --------------------------------------------------------------------------- #


def test_resolve_api_key_prefers_request_config(
    service_config: TravelConfig, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TAVILY_API_KEY", ENV_KEY)
    get_settings.cache_clear()

    assert resolve_api_key(service_config) == TEST_KEY
    assert resolve_api_key(None) == ENV_KEY


def test_resolve_api_key_falls_back_to_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TAVILY_API_KEY", ENV_KEY)
    get_settings.cache_clear()

    assert resolve_api_key(None) == ENV_KEY


def test_resolve_api_key_missing_raises(empty_config: TravelConfig) -> None:
    with pytest.raises(WebSearchNotConfiguredError) as exc_info:
        resolve_api_key(empty_config)

    message = str(exc_info.value)
    assert "未配置 Tavily API Key" in message
    assert "backend/.env" in message
    assert "设置页" in message


# --------------------------------------------------------------------------- #
# 工具工厂：无 Key 不注册，有 Key 返回 1 个工具                                 #
# --------------------------------------------------------------------------- #


def test_build_tools_without_key_returns_empty(empty_config: TravelConfig) -> None:
    assert build_web_search_tools(empty_config) == []
    assert build_web_search_tools(None) == []


def test_build_tools_with_key_returns_one(service_config: TravelConfig) -> None:
    tools = build_web_search_tools(service_config)

    assert len(tools) == 1
    assert tools[0].name == "tavily_search"
    assert "联网" in (tools[0].description or "")


def test_build_tools_uses_env_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TAVILY_API_KEY", ENV_KEY)
    get_settings.cache_clear()

    tools = build_web_search_tools(None)

    assert len(tools) == 1
    assert tools[0].name == "tavily_search"


# --------------------------------------------------------------------------- #
# 工具层：成功 / 失败 / 参数夹取 都返回紧凑 JSON，不抛异常                     #
# --------------------------------------------------------------------------- #


async def test_tool_ainvoke_success_returns_compact_json(service_config: TravelConfig) -> None:
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["authorization"] = request.headers.get("authorization")
        captured["body"] = json.loads(request.content)
        return httpx.Response(200, json=SUCCESS_BODY)

    tools = _mock_tools(service_config, handler)
    raw = await tools[0].ainvoke(
        {
            "query": "杭州西湖 门票",
            "max_results": 3,
            "search_depth": "advanced",
            "topic": "news",
            "days": 7,
        }
    )

    assert isinstance(raw, str)
    assert "\\n" not in raw
    payload = json.loads(raw)
    assert payload["ok"] is True
    assert payload["query"] == "杭州西湖 门票"
    assert payload["result_count"] == 2
    assert payload["answer"] == SUCCESS_BODY["answer"]
    assert payload["response_time"] == pytest.approx(1.2)
    first = payload["results"][0]
    assert first["title"] == "西湖门票与开放时间"
    assert first["url"] == "https://example.com/xihu"
    assert first["content"] == "西湖景区大部分免费，部分景点单独收费。"
    assert first["score"] == pytest.approx(0.81)
    assert TEST_KEY not in raw

    body = captured["body"]
    assert body["max_results"] == 3
    assert body["search_depth"] == "advanced"
    assert body["topic"] == "news"
    assert body["days"] == 7
    assert captured["authorization"] == f"Bearer {TEST_KEY}"


async def test_tool_ainvoke_upstream_error_returns_ok_false(service_config: TravelConfig) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"detail": {"error": f"invalid key {TEST_KEY}"}})

    tools = _mock_tools(service_config, handler)
    raw = await tools[0].ainvoke({"query": "x"})

    payload = json.loads(raw)
    assert payload["ok"] is False
    assert "Key" in payload["error"]
    assert TEST_KEY not in raw


async def test_tool_ainvoke_empty_query_returns_ok_false(service_config: TravelConfig) -> None:
    def handler(request: httpx.Request) -> httpx.Response:  # pragma: no cover - 不应被调用
        raise AssertionError("query 为空时不应发起请求")

    tools = _mock_tools(service_config, handler)
    payload = json.loads(await tools[0].ainvoke({"query": "   "}))

    assert payload["ok"] is False
    assert "关键词" in payload["error"]


async def test_tool_clamps_max_results(service_config: TravelConfig) -> None:
    bodies: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        return httpx.Response(200, json={"results": []})

    tools = _mock_tools(service_config, handler)
    await tools[0].ainvoke({"query": "x", "max_results": 0})
    await tools[0].ainvoke({"query": "x", "max_results": 999})

    assert bodies[0]["max_results"] == 1
    assert bodies[1]["max_results"] == 10


async def test_tool_days_only_passed_for_news(service_config: TravelConfig) -> None:
    bodies: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        return httpx.Response(200, json={"results": []})

    tools = _mock_tools(service_config, handler)
    await tools[0].ainvoke({"query": "x", "topic": "news", "days": 999})
    await tools[0].ainvoke({"query": "x", "days": 7})

    assert bodies[0]["topic"] == "news"
    assert bodies[0]["days"] == 365
    assert "days" not in bodies[1]


async def test_tool_empty_results_is_ok(service_config: TravelConfig) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"query": "x", "results": []})

    tools = _mock_tools(service_config, handler)
    payload = json.loads(await tools[0].ainvoke({"query": "x"}))

    assert payload["ok"] is True
    assert payload["result_count"] == 0
    assert payload["results"] == []
