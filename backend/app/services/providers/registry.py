"""供应商注册表与业务层入口。"""

from __future__ import annotations

from langchain_core.language_models import BaseChatModel

from app.config import ProviderId, get_settings
from app.models.config import TravelConfig
from app.services.providers.base import BaseProvider, ResolvedProvider
from app.services.providers.ollama import OllamaProvider
from app.services.providers.siliconflow import SiliconFlowProvider

__all__ = [
    "BaseProvider",
    "ResolvedProvider",
    "build_chat_model",
    "get_provider",
    "list_models",
    "resolve_active_provider",
]

_PROVIDERS: dict[ProviderId, BaseProvider] = {
    "ollama": OllamaProvider(),
    "siliconflow": SiliconFlowProvider(),
}


def get_provider(provider_id: ProviderId) -> BaseProvider:
    return _PROVIDERS[provider_id]


def resolve_active_provider(config: TravelConfig | None) -> ResolvedProvider:
    """按 ``config.providers.active`` 解析本次对话使用的供应商（缺省用服务端默认值）。"""
    provider_id: ProviderId = config.providers.active if config else get_settings().default_provider
    return get_provider(provider_id).resolve(config)


def build_chat_model(resolved: ResolvedProvider) -> BaseChatModel:
    return get_provider(resolved.provider).build_chat_model(resolved)


async def list_models(provider_id: ProviderId, config: TravelConfig | None) -> list[str]:
    """由后端代理拉取指定供应商的模型列表。"""
    return await get_provider(provider_id).list_models(config)
