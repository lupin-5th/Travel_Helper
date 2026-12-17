"""Tavily 联网搜索的 LangChain 工具。

工具工厂 :func:`build_web_search_tools` 在**未配置 Key 时返回空列表**
（Agent 只靠模型自身知识回答），配置了才返回 `tavily_search` 工具。

工具内部捕获所有领域异常并返回紧凑 JSON（`{"ok": false, "error": "..."}`），
绝不向 LangGraph 抛异常；上游报错文本已在 client 层脱敏、不含 Key。
"""

from __future__ import annotations

import json
from typing import Any, Literal

import httpx
from langchain_core.tools import BaseTool, tool

from app.models.config import TravelConfig
from app.Web_Search.client import (
    DAYS_MAX,
    DAYS_MIN,
    MAX_RESULTS_MAX,
    MAX_RESULTS_MIN,
    TavilyClient,
    resolve_api_key,
)
from app.Web_Search.exceptions import WebSearchError, WebSearchNotConfiguredError

__all__ = ["build_web_search_tools"]

_UNEXPECTED_ERROR_MESSAGE = "Tavily 搜索执行失败，请稍后重试。"


def _dump(payload: dict[str, Any]) -> str:
    """把工具结果序列化成紧凑 JSON 字符串（中文不转义）。"""
    return json.dumps(payload, ensure_ascii=False)


def _clamp(value: int, low: int, high: int) -> int:
    """把整数夹取到 [low, high]。"""
    return max(low, min(high, int(value)))


def _make_tool(client: TavilyClient) -> BaseTool:
    """用给定客户端创建 tavily_search 工具（Key 藏在闭包里，不进工具参数）。"""

    @tool("tavily_search")
    async def tavily_search(
        query: str,
        max_results: int = 5,
        search_depth: Literal["basic", "advanced"] = "basic",
        topic: Literal["general", "news"] = "general",
        days: int | None = None,
    ) -> str:
        """联网搜索实时信息（Tavily Search），用于查询景点门票价格、开放时间、最新攻略、交通政策等会随时间变化的内容。

        何时使用：
        - 用户问门票价格 / 优惠政策 / 预约方式 / 开放时间 / 闭馆日；
        - 需要最新攻略、季节活动、当地交通或签证政策；
        - 模型自身知识可能过时，需要联网核实。

        参数：
        - query：一句具体检索词，最好包含城市与对象，例如「杭州西湖 2025 门票价格 预约」；
        - max_results：返回条数，默认 5，自动夹取到 1~10；
        - search_depth：basic（默认，快）或 advanced（更深、消耗更多额度）；
        - topic：general（默认，通用）或 news（新闻，适合近期动态）；
        - days：仅 topic="news" 时生效，限制最近几天的内容（1~365）。

        返回：紧凑 JSON 字符串，包含 answer（可能为 null）、results 列表
        （title / url / content / score）、result_count 与 response_time。
        注意：搜索结果可能过期或存在错误；回答用户时请注明来源链接与本次查询时间，
        不要编造没有搜到的信息。
        """
        keyword = (query or "").strip()
        if not keyword:
            return _dump({"ok": False, "error": "搜索关键词不能为空。"})

        clamped_results = _clamp(max_results, MAX_RESULTS_MIN, MAX_RESULTS_MAX)
        effective_days = _clamp(days, DAYS_MIN, DAYS_MAX) if days is not None else None

        try:
            result = await client.search(
                keyword,
                max_results=clamped_results,
                search_depth=search_depth,
                topic=topic,
                days=effective_days,
            )
        except WebSearchError as exc:
            return _dump({"ok": False, "error": str(exc)})
        except Exception as exc:  # noqa: BLE001 - 工具层兜底，绝不向 LangGraph 抛异常
            return _dump(
                {"ok": False, "error": f"{_UNEXPECTED_ERROR_MESSAGE}（{type(exc).__name__}）"}
            )

        return _dump(result.to_payload())

    return tavily_search


def build_web_search_tools(
    config: TravelConfig | None = None,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> list[BaseTool]:
    """构建 Tavily 联网搜索工具列表。

    Key 优先级：请求体 `config.services.tavilyKey` > backend/.env 的
    `TAVILY_API_KEY`；都为空时返回空列表（不注册工具、也不抛错），
    对话仍可只靠模型自身知识回答。

    :param config: 前端随请求带来的配置（可为 None，只用服务端 .env）
    :param transport: 自定义 httpx transport，测试注入 MockTransport 用
    :return: 0 或 1 个 LangChain 工具（名字固定为 `tavily_search`）
    """
    try:
        api_key = resolve_api_key(config)
    except WebSearchNotConfiguredError:
        return []

    try:
        client = TavilyClient(api_key, transport=transport)
    except WebSearchError:
        # 接口地址等配置不合法时同样不注册工具，避免对话一开始就报错。
        return []

    return [_make_tool(client)]
