"""前端 ``TravelConfig`` 的后端镜像（字段名与前端 JSON 完全一致）。

密钥字段用 ``SecretStr``：即使模型被打印或被序列化进异常上下文，也只会显示 ``**********``。
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, SecretStr
from pydantic.alias_generators import to_camel

from app.config import ProviderId

__all__ = [
    "CamelModel",
    "OllamaSettings",
    "ProviderId",
    "ProviderSettings",
    "QdrantSettings",
    "ServiceKeys",
    "SiliconFlowSettings",
    "TravelConfig",
]


class CamelModel(BaseModel):
    """对外 JSON 用 camelCase（与前端契约一致），同时兼容 snake_case 输入。

    ``extra="ignore"``：前端以后加字段不会让后端 422。
    """

    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
        extra="ignore",
    )


class OllamaSettings(CamelModel):
    """本地 Ollama：地址 + 模型名，无需 API Key。"""

    base_url: str = ""
    model: str = ""


class SiliconFlowSettings(CamelModel):
    """硅基流动：API Key + 模型 ID。"""

    api_key: SecretStr = SecretStr("")
    model: str = ""


class ProviderSettings(CamelModel):
    """供应商配置；``active`` 决定本次对话使用哪个。"""

    active: ProviderId = "ollama"
    ollama: OllamaSettings = Field(default_factory=OllamaSettings)
    siliconflow: SiliconFlowSettings = Field(default_factory=SiliconFlowSettings)


class ServiceKeys(CamelModel):
    """第三方服务密钥（后续工具接入时使用）。"""

    amap_key: SecretStr = SecretStr("")
    xinzhi_key: SecretStr = SecretStr("")
    tavily_key: SecretStr = SecretStr("")


class QdrantSettings(CamelModel):
    """Qdrant 向量数据库配置。"""

    url: str = ""
    collection: str = ""


class TravelConfig(CamelModel):
    """前端随请求发来的完整配置。"""

    providers: ProviderSettings = Field(default_factory=ProviderSettings)
    services: ServiceKeys = Field(default_factory=ServiceKeys)
    qdrant: QdrantSettings = Field(default_factory=QdrantSettings)
