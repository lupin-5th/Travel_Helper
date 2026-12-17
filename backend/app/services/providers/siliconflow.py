"""硅基流动 SiliconFlow 供应商（OpenAI 兼容接口）。

- 模型列表：``GET {base_url}/models?sub_type=chat``（``Authorization: Bearer <API Key>``）
- 对话：LangChain ``ChatOpenAI``，走 ``POST {base_url}/chat/completions``
- API Key 来源：请求体 ``config.providers.siliconflow.apiKey``，缺省时回退到 ``backend/.env``

参考：https://docs.siliconflow.cn/docs/api/models-get
"""

from __future__ import annotations

import httpx
from langchain_core.language_models import BaseChatModel

from app.config import get_settings
from app.models.config import TravelConfig
from app.security import redact_secrets
from app.services.providers.base import (
    BaseProvider,
    ProviderNotConfiguredError,
    ResolvedProvider,
    UpstreamError,
    is_http_url,
)

__all__ = ["SiliconFlowProvider"]

_BODY_SNIPPET_LIMIT = 200
# 个别网关不认 sub_type 过滤参数时，去掉参数再试一次。
_RETRY_WITHOUT_FILTER = {httpx.codes.BAD_REQUEST, httpx.codes.NOT_FOUND, httpx.codes.UNPROCESSABLE_ENTITY}


class SiliconFlowProvider(BaseProvider):
    provider_id = "siliconflow"

    # ------------------------------------------------------------------ #
    # 配置解析                                                            #
    # ------------------------------------------------------------------ #

    def _api_key(self, config: TravelConfig | None) -> str:
        settings = get_settings()
        request_key = config.providers.siliconflow.api_key.get_secret_value() if config else ""
        return request_key.strip() or settings.siliconflow_api_key.get_secret_value().strip()

    def _base_url(self) -> str:
        base_url = get_settings().siliconflow_base_url.strip().rstrip("/")
        if not is_http_url(base_url):
            raise ProviderNotConfiguredError("服务端 SILICONFLOW_BASE_URL 不是合法的 http(s) 地址。")
        return base_url

    def resolve(self, config: TravelConfig | None) -> ResolvedProvider:
        settings = get_settings()
        base_url = self._base_url()
        api_key = self._api_key(config)
        if not api_key:
            raise ProviderNotConfiguredError("未填写硅基流动 API Key，请在设置页填写。")

        request_model = config.providers.siliconflow.model if config else ""
        model = (request_model or settings.siliconflow_model).strip()
        if not model:
            raise ProviderNotConfiguredError("未选择硅基流动模型，请在设置页选择或填写模型 ID。")

        return ResolvedProvider(
            provider=self.provider_id,
            model=model,
            base_url=base_url,
            api_key=api_key,
        )

    # ------------------------------------------------------------------ #
    # 模型列表                                                            #
    # ------------------------------------------------------------------ #

    async def list_models(self, config: TravelConfig | None) -> list[str]:
        base_url = self._base_url()
        api_key = self._api_key(config)
        if not api_key:
            raise ProviderNotConfiguredError("未填写硅基流动 API Key，无法获取模型列表。")

        timeout = get_settings().llm_timeout_seconds
        headers = {"Authorization": f"Bearer {api_key}", "Accept": "application/json"}

        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(timeout)) as client:
                response = await client.get(
                    f"{base_url}/models", headers=headers, params={"sub_type": "chat"}
                )
                if response.status_code in _RETRY_WITHOUT_FILTER:
                    response = await client.get(f"{base_url}/models", headers=headers)
        except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
            raise UpstreamError(f"无法连接到硅基流动（{base_url}），请检查网络或服务地址。") from exc
        except httpx.HTTPError as exc:
            raise UpstreamError(f"请求硅基流动模型列表失败：{type(exc).__name__}") from exc

        if response.status_code in (httpx.codes.UNAUTHORIZED, httpx.codes.FORBIDDEN):
            raise UpstreamError(f"硅基流动 API Key 无效或已过期（HTTP {response.status_code}）。")
        if response.status_code == httpx.codes.TOO_MANY_REQUESTS:
            raise UpstreamError("硅基流动请求过于频繁或额度不足（HTTP 429），请稍后再试。")
        if response.status_code != httpx.codes.OK:
            snippet = redact_secrets(response.text, [api_key])[:_BODY_SNIPPET_LIMIT]
            raise UpstreamError(f"硅基流动返回 HTTP {response.status_code}：{snippet}")

        try:
            payload = response.json()
        except ValueError as exc:
            raise UpstreamError("硅基流动返回的模型列表不是合法 JSON。") from exc

        models: list[str] = []
        data = payload.get("data") if isinstance(payload, dict) else None
        for item in data or []:
            if isinstance(item, dict):
                model_id = item.get("id")
                if isinstance(model_id, str) and model_id.strip():
                    models.append(model_id.strip())
            elif isinstance(item, str) and item.strip():
                models.append(item.strip())
        return sorted(set(models))

    # ------------------------------------------------------------------ #
    # 聊天模型                                                            #
    # ------------------------------------------------------------------ #

    def build_chat_model(self, resolved: ResolvedProvider) -> BaseChatModel:
        from langchain_openai import ChatOpenAI

        settings = get_settings()
        return ChatOpenAI(
            model=resolved.model,
            api_key=resolved.api_key,
            base_url=resolved.base_url,
            temperature=settings.llm_temperature,
            timeout=settings.llm_timeout_seconds,
            max_retries=1,
            # 硅基流动提供的是 OpenAI 兼容的 chat/completions 接口，不是 Responses API。
            use_responses_api=False,
        )
