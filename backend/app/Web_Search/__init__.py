"""Tavily 联网搜索第三方服务模块。

对外公开契约（主 Agent 按此导入）：

- :class:`TavilyClient`：Tavily /search 的异步客户端；
- :func:`resolve_api_key`：按「请求配置 > backend/.env > 空」解析 Key；
- :func:`build_web_search_tools`：未配置 Key 返回 []，否则返回 1 个 async 工具；
- 三个领域异常：`WebSearchError` / `WebSearchNotConfiguredError` /
  `WebSearchUpstreamError`。
"""

from __future__ import annotations

from app.Web_Search.client import TavilyClient, resolve_api_key
from app.Web_Search.exceptions import (
    WebSearchError,
    WebSearchNotConfiguredError,
    WebSearchUpstreamError,
)
from app.Web_Search.tools import build_web_search_tools

__all__ = [
    "TavilyClient",
    "WebSearchError",
    "WebSearchNotConfiguredError",
    "WebSearchUpstreamError",
    "build_web_search_tools",
    "resolve_api_key",
]
