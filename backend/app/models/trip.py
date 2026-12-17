"""行程管理接口的请求模型（对应 PATCH /api/trips/{id}）。"""

from __future__ import annotations

from typing import Any

from pydantic import Field, SecretStr

from app.models.config import CamelModel

__all__ = ["TripEditConfig", "TripServiceKeys", "UpdateTripRequest"]


class TripServiceKeys(CamelModel):
    """编辑行程时前端带来的第三方密钥（目前只需要高德 Key 重建地图）。"""

    amap_key: SecretStr = SecretStr("")


class TripEditConfig(CamelModel):
    """编辑请求里的配置片段（和对话请求的 config.services 字段保持一致）。"""

    services: TripServiceKeys = Field(default_factory=TripServiceKeys)


class UpdateTripRequest(CamelModel):
    """PATCH /api/trips/{id} 请求体：前端发送完整行程 + 可选配置。"""

    itinerary: dict[str, Any]
    config: TripEditConfig = Field(default_factory=TripEditConfig)
