"""Tavily 联网搜索客户端。

Tavily 的 `/search` 接口用于为 LLM / Agent 提供实时联网检索能力：一次请求返回
若干条网页结果（标题、链接、正文摘要、相关度分数），可选附带一段 Tavily 生成的
answer 摘要。

- 接口地址：`POST {base_url}/search`（默认 https://api.tavily.com）
- 鉴权方式：请求头 `Authorization: Bearer <API Key>`，Key **不放进**请求体
- 官方文档：https://docs.tavily.com/documentation/api-reference/endpoint/search

本模块只负责「发请求 + 解析响应 + 把上游异常翻译成可读中文」，Agent 工具层见
`app.Web_Search.tools`。
"""

from __future__ import annotations

from typing import Any

import httpx

from app.config import get_settings
from app.models.config import TravelConfig
from app.security import redact_secrets
from app.Web_Search.exceptions import (
    WebSearchError,
    WebSearchNotConfiguredError,
    WebSearchUpstreamError,
)
from app.Web_Search.schemas import SearchItem, SearchResult

__all__ = ["TavilyClient", "resolve_api_key"]

DEFAULT_BASE_URL = "https://api.tavily.com"
"""Tavily 官方接口地址（backend/.env 未配置 TAVILY_BASE_URL 时使用）。"""

MAX_RESULTS_MIN = 1
MAX_RESULTS_MAX = 10
"""结果条数夹取范围：Tavily 官方支持 0~20，工具层收紧到 1~10 以控制 token。"""

DAYS_MIN = 1
DAYS_MAX = 365
"""topic=news 时 days 的夹取范围。"""

CONTENT_LIMIT = 1200
"""单条结果的正文摘要最大字符数。"""

TRUNCATED_SUFFIX = "…（已截断）"
"""正文超长时追加的提示。"""

_BODY_SNIPPET_LIMIT = 200
"""上游错误体脱敏后最多保留的字符数。"""

_NOT_CONFIGURED_MESSAGE = (
    "未配置 Tavily API Key：请在设置页填写，或在 backend/.env 设置 TAVILY_API_KEY。"
)

_VALID_SEARCH_DEPTHS = frozenset({"basic", "advanced"})
_VALID_TOPICS = frozenset({"general", "news"})


def _clamp(value: int, low: int, high: int) -> int:
    """把整数夹取到 [low, high]。"""
    return max(low, min(high, int(value)))


def resolve_api_key(config: TravelConfig | None) -> str:
    """解析本次请求使用的 Tavily API Key。

    优先级与项目其它第三方服务一致：请求体 `config.services.tavilyKey` >
    backend/.env 的 `TAVILY_API_KEY` > 空；都为空时抛
    :class:`WebSearchNotConfiguredError`（调用方据此决定是否注册工具）。
    """
    request_key = ""
    if config is not None:
        request_key = config.services.tavily_key.get_secret_value().strip()
    if request_key:
        return request_key

    env_key = get_settings().tavily_api_key.get_secret_value().strip()
    if env_key:
        return env_key

    raise WebSearchNotConfiguredError(_NOT_CONFIGURED_MESSAGE)


class TavilyClient:
    """Tavily /search 接口的异步客户端。

    每个请求内部新建 `httpx.AsyncClient`，客户端本身不持有连接，可安全复用；
    测试通过 transport 注入 `httpx.MockTransport`，完全不访问真实网络。
    """

    def __init__(
        self,
        api_key: str,
        *,
        base_url: str | None = None,
        timeout: float | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        """初始化客户端。

        :param api_key: Tavily API Key（只保存在内存，不进日志 / 异常 / 返回值）
        :param base_url: 接口地址，缺省读 settings.tavily_base_url
        :param timeout: 单次请求超时（秒），缺省读 settings.third_party_timeout_seconds
        :param transport: 自定义 httpx transport（测试注入 MockTransport）
        """
        cleaned_key = (api_key or "").strip()
        if not cleaned_key:
            raise WebSearchNotConfiguredError(_NOT_CONFIGURED_MESSAGE)

        settings = get_settings()
        self._api_key = cleaned_key
        self._base_url = self._resolve_base_url(base_url)
        raw_timeout = timeout if timeout is not None else settings.third_party_timeout_seconds
        self._timeout = max(0.1, float(raw_timeout))
        self._transport = transport

    @staticmethod
    def _resolve_base_url(base_url: str | None) -> str:
        """规范化接口地址：去掉尾部斜杠，空值回退到官方地址。"""
        raw = (base_url if base_url is not None else get_settings().tavily_base_url).strip()
        if not raw:
            return DEFAULT_BASE_URL
        normalized = raw.rstrip("/")
        if not normalized.startswith(("http://", "https://")):
            raise WebSearchNotConfiguredError("服务端 TAVILY_BASE_URL 不是合法的 http(s) 地址。")
        return normalized

    @property
    def base_url(self) -> str:
        """当前使用的接口地址。"""
        return self._base_url

    def _headers(self) -> dict[str, str]:
        """构造请求头；Key 只出现在 Authorization 头里。"""
        return {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }

    def _sanitize(self, text: str) -> str:
        """脱敏并截断上游文本（最多 200 字）。"""
        cleaned = redact_secrets(text or "", [self._api_key]).strip()
        return cleaned[:_BODY_SNIPPET_LIMIT]

    def _error_detail(self, response: httpx.Response) -> str:
        """从错误响应体里提取可读的 detail 文本（已脱敏、截断）。"""
        try:
            payload: Any = response.json()
        except ValueError:
            return self._sanitize(response.text)

        detail: Any = payload.get("detail") if isinstance(payload, dict) else None
        if isinstance(detail, dict):
            for key in ("error", "message", "detail"):
                value = detail.get(key)
                if isinstance(value, str) and value.strip():
                    return self._sanitize(value)
            return self._sanitize(str(detail))
        if isinstance(detail, str) and detail.strip():
            return self._sanitize(detail)
        return self._sanitize(response.text)

    def _build_http_error(self, response: httpx.Response) -> WebSearchUpstreamError:
        """把非 200 响应翻译成可展示给用户的中文异常（不含 Key）。"""
        code = response.status_code
        if code == httpx.codes.UNAUTHORIZED:
            return WebSearchUpstreamError(
                "Tavily API Key 无效或未授权，请检查设置页的 Tavily Key。"
            )
        if code == httpx.codes.FORBIDDEN:
            return WebSearchUpstreamError("Tavily 拒绝访问（HTTP 403），请检查 Key 权限。")
        if code == httpx.codes.TOO_MANY_REQUESTS:
            return WebSearchUpstreamError("Tavily 请求频率或额度超限，请稍后重试。")
        if code in (httpx.codes.BAD_REQUEST, httpx.codes.UNPROCESSABLE_ENTITY):
            detail = self._error_detail(response)
            if detail:
                return WebSearchUpstreamError(f"Tavily 请求参数不合法：{detail}")
            return WebSearchUpstreamError("Tavily 请求参数不合法，请检查查询参数后重试。")
        if 500 <= code < 600:
            return WebSearchUpstreamError(
                f"Tavily 服务暂时不可用（HTTP {code}），请稍后重试。"
            )
        snippet = self._sanitize(response.text)
        return WebSearchUpstreamError(f"Tavily 返回 HTTP {code}：{snippet}")

    @staticmethod
    def _parse_score(value: Any) -> float | None:
        """把响应里的 score / response_time 转成 float；非法值返回 None。"""
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        return float(value)

    def _parse_item(self, item: dict[str, Any]) -> SearchItem:
        """解析单条搜索结果：标题去空白、url 原样、content 去空白并截断。"""
        title = str(item.get("title") or "").strip()
        raw_url = item.get("url")
        url = raw_url if isinstance(raw_url, str) else ""
        content = str(item.get("content") or "").strip()
        if len(content) > CONTENT_LIMIT:
            content = content[:CONTENT_LIMIT] + TRUNCATED_SUFFIX
        return SearchItem(
            title=title,
            url=url,
            content=content,
            score=self._parse_score(item.get("score")),
        )

    def _parse_payload(self, query: str, payload: Any) -> SearchResult:
        """校验并解析 Tavily 成功响应体；空 results 视为成功。"""
        if not isinstance(payload, dict):
            raise WebSearchUpstreamError("Tavily 返回的搜索数据格式不合法。")

        raw_results = payload.get("results")
        if raw_results is None:
            raw_results = []
        if not isinstance(raw_results, list):
            raise WebSearchUpstreamError("Tavily 返回的搜索数据格式不合法。")

        items = [self._parse_item(item) for item in raw_results if isinstance(item, dict)]
        answer = payload.get("answer")
        request_id = payload.get("request_id")
        echoed_query = payload.get("query")
        final_query = (
            echoed_query.strip()
            if isinstance(echoed_query, str) and echoed_query.strip()
            else query
        )
        return SearchResult(
            query=final_query,
            answer=answer if isinstance(answer, str) and answer.strip() else None,
            results=items,
            response_time=self._parse_score(payload.get("response_time")),
            request_id=request_id if isinstance(request_id, str) else None,
        )

    async def search(
        self,
        query: str,
        *,
        max_results: int = 5,
        search_depth: str = "basic",
        topic: str = "general",
        days: int | None = None,
        include_answer: bool = False,
    ) -> SearchResult:
        """调用 Tavily /search 检索实时网页信息。

        :param query: 检索词（不能为空）
        :param max_results: 返回条数，夹取到 1~10
        :param search_depth: basic（快，1 credit）或 advanced（更深入，2 credits）
        :param topic: general（通用）或 news（新闻）
        :param days: 仅 topic="news" 时生效，夹取到 1~365
        :param include_answer: 是否让 Tavily 附带一段归纳性 answer
        :return: 解析后的 :class:`SearchResult`；results 为空也算成功
        :raises WebSearchError: query 为空
        :raises WebSearchUpstreamError: 网络 / HTTP / 返回体异常（文案已脱敏）
        """
        keyword = (query or "").strip()
        if not keyword:
            raise WebSearchError("搜索关键词不能为空。")

        depth = search_depth if search_depth in _VALID_SEARCH_DEPTHS else "basic"
        chosen_topic = topic if topic in _VALID_TOPICS else "general"
        body: dict[str, Any] = {
            "query": keyword,
            "search_depth": depth,
            "topic": chosen_topic,
            "max_results": _clamp(max_results, MAX_RESULTS_MIN, MAX_RESULTS_MAX),
            "include_answer": bool(include_answer),
            "include_raw_content": False,
        }
        if chosen_topic == "news" and days is not None:
            body["days"] = _clamp(days, DAYS_MIN, DAYS_MAX)

        try:
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(self._timeout),
                transport=self._transport,
            ) as client:
                response = await client.post(
                    f"{self._base_url}/search",
                    headers=self._headers(),
                    json=body,
                )
        except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
            raise WebSearchUpstreamError(
                "无法连接 Tavily 服务（网络异常），请检查网络后重试。"
            ) from exc
        except httpx.TimeoutException as exc:
            raise WebSearchUpstreamError("Tavily 搜索请求超时，请稍后重试。") from exc
        except httpx.HTTPError as exc:
            raise WebSearchUpstreamError(
                f"请求 Tavily 服务失败（{type(exc).__name__}），请稍后重试。"
            ) from exc

        if response.status_code != httpx.codes.OK:
            raise self._build_http_error(response)

        try:
            payload = response.json()
        except ValueError as exc:
            raise WebSearchUpstreamError("Tavily 返回的不是合法 JSON。") from exc

        return self._parse_payload(keyword, payload)
