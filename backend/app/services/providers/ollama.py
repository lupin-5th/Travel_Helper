"""Ollama（本地部署）供应商。

- 模型列表：``GET {base_url}/api/tags``
- 对话：LangChain ``ChatOllama``（底层调用 ``POST {base_url}/api/chat``）
- 不需要 API Key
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

__all__ = ["OllamaProvider"]

_BODY_SNIPPET_LIMIT = 200


class OllamaProvider(BaseProvider):
    provider_id = "ollama"

    # ------------------------------------------------------------------ #
    # 配置解析                                                            #
    # ------------------------------------------------------------------ #

    def _base_url(self, config: TravelConfig | None) -> str:
        settings = get_settings()
        request_value = config.providers.ollama.base_url if config else ""
        base_url = (request_value or settings.ollama_base_url).strip().rstrip("/")
        if not base_url:
            raise ProviderNotConfiguredError("未配置 Ollama 本地地址，请在设置页填写。")
        if not is_http_url(base_url):
            raise ProviderNotConfiguredError("Ollama 本地地址不是合法的 http(s) 地址。")
        return base_url

    def resolve(self, config: TravelConfig | None) -> ResolvedProvider:
        settings = get_settings()
        base_url = self._base_url(config)
        request_model = config.providers.ollama.model if config else ""
        model = (request_model or settings.ollama_model).strip()
        if not model:
            raise ProviderNotConfiguredError("未选择 Ollama 模型，请在设置页选择或填写模型名称。")
        return ResolvedProvider(provider=self.provider_id, model=model, base_url=base_url)

    # ------------------------------------------------------------------ #
    # 模型列表                                                            #
    # ------------------------------------------------------------------ #

    async def list_models(self, config: TravelConfig | None) -> list[str]:
        base_url = self._base_url(config)
        timeout = get_settings().llm_timeout_seconds

        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(timeout)) as client:
                response = await client.get(f"{base_url}/api/tags")
        except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
            raise UpstreamError(f"无法连接到 Ollama（{base_url}），请确认本地服务已启动。") from exc
        except httpx.HTTPError as exc:
            raise UpstreamError(f"请求 Ollama 模型列表失败：{type(exc).__name__}") from exc

        if response.status_code != httpx.codes.OK:
            snippet = redact_secrets(response.text)[:_BODY_SNIPPET_LIMIT]
            raise UpstreamError(f"Ollama 返回 HTTP {response.status_code}：{snippet}")

        try:
            payload = response.json()
        except ValueError as exc:
            raise UpstreamError("Ollama 返回的模型列表不是合法 JSON。") from exc

        models: list[str] = []
        for item in (payload.get("models") or []) if isinstance(payload, dict) else []:
            if not isinstance(item, dict):
                continue
            name = item.get("name") or item.get("model")
            if isinstance(name, str) and name.strip():
                models.append(name.strip())
        return sorted(set(models))

    # ------------------------------------------------------------------ #
    # 聊天模型                                                            #
    # ------------------------------------------------------------------ #

    def build_chat_model(self, resolved: ResolvedProvider) -> BaseChatModel:
        from langchain_ollama import ChatOllama

        settings = get_settings()
        return ChatOllama(
            model=resolved.model,
            base_url=resolved.base_url,
            temperature=settings.llm_temperature,
            num_ctx=settings.ollama_num_ctx,
            client_kwargs={"timeout": settings.llm_timeout_seconds},
        )
