"""模型供应商抽象层。

每个供应商负责三件事：
1. 把「请求里的配置 + 服务端默认值」解析成一次调用真正要用的参数；
2. 由后端代理拉取模型列表（前端不直连第三方）；
3. 构造 LangChain ``BaseChatModel`` 供 Agent 使用。

新增供应商（前端已预留「新增供应商」入口）时，继承 :class:`BaseProvider` 并在
``registry.py`` 里注册即可。
"""

from __future__ import annotations

import abc
from dataclasses import dataclass
from urllib.parse import urlparse

from langchain_core.language_models import BaseChatModel

from app.config import ProviderId
from app.models.config import TravelConfig

__all__ = [
    "BaseProvider",
    "ProviderError",
    "ProviderNotConfiguredError",
    "ResolvedProvider",
    "UpstreamError",
    "is_http_url",
]


class ProviderError(Exception):
    """供应商相关错误。``str(exc)`` 是可以直接展示给用户的文案（不含密钥）。"""


class ProviderNotConfiguredError(ProviderError):
    """配置缺失：地址 / 模型 / API Key 没填。"""


class UpstreamError(ProviderError):
    """调用上游服务失败：连不上、非 2xx、返回体不合法等。"""


@dataclass(frozen=True)
class ResolvedProvider:
    """一次请求实际使用的供应商参数。

    ``api_key`` 只在内存里流转：不要写进日志、异常信息或响应体。
    """

    provider: ProviderId
    model: str
    base_url: str
    api_key: str | None = None


class BaseProvider(abc.ABC):
    """供应商接口。"""

    provider_id: ProviderId

    @abc.abstractmethod
    def resolve(self, config: TravelConfig | None) -> ResolvedProvider:
        """解析并校验对话所需的参数；缺配置时抛 :class:`ProviderNotConfiguredError`。"""

    @abc.abstractmethod
    async def list_models(self, config: TravelConfig | None) -> list[str]:
        """拉取可用模型名列表；失败时抛 :class:`UpstreamError`。"""

    @abc.abstractmethod
    def build_chat_model(self, resolved: ResolvedProvider) -> BaseChatModel:
        """构造 LangChain 聊天模型。"""


def is_http_url(value: str) -> bool:
    """是否为合法的 http(s) 地址。"""
    parsed = urlparse(value)
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)
