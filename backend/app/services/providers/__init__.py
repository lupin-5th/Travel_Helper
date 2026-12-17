"""模型供应商：Ollama 本地部署 / 硅基流动。"""

from app.services.providers.base import (
    BaseProvider,
    ProviderError,
    ProviderNotConfiguredError,
    ResolvedProvider,
    UpstreamError,
)
from app.services.providers.registry import (
    build_chat_model,
    get_provider,
    list_models,
    resolve_active_provider,
)

__all__ = [
    "BaseProvider",
    "ProviderError",
    "ProviderNotConfiguredError",
    "ResolvedProvider",
    "UpstreamError",
    "build_chat_model",
    "get_provider",
    "list_models",
    "resolve_active_provider",
]
