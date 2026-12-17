"""Tavily 联网搜索模块的领域异常。

三个异常都只携带**可直接展示给用户的中文文案**；上游原始报错、密钥、堆栈
不会出现在异常信息里（上游文本先经 :func:`app.security.redact_secrets` 脱敏）。
"""

from __future__ import annotations

__all__ = [
    "WebSearchError",
    "WebSearchNotConfiguredError",
    "WebSearchUpstreamError",
]


class WebSearchError(Exception):
    """联网搜索模块的基类异常，消息可直接展示给用户。"""


class WebSearchNotConfiguredError(WebSearchError):
    """未配置 Tavily API Key（请求配置与 backend/.env 都为空）。"""


class WebSearchUpstreamError(WebSearchError):
    """Tavily 上游异常：网络 / HTTP 状态码 / 返回体不合法。"""
