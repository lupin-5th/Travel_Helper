"""模型列表接口模型（对应 ``POST /api/providers/models``）。"""

from __future__ import annotations

from pydantic import Field

from app.models.config import CamelModel, ProviderId, TravelConfig

__all__ = ["ListModelsRequest", "ListModelsResponse"]


class ListModelsRequest(CamelModel):
    """前端 ``onListModels(provider, config)`` 的请求体。"""

    provider: ProviderId
    config: TravelConfig = Field(default_factory=TravelConfig)


class ListModelsResponse(CamelModel):
    provider: ProviderId
    models: list[str]
