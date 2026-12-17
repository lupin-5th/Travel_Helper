"""模型供应商路由：``POST /api/providers/models``。"""

from __future__ import annotations

import logging

from fastapi import APIRouter, HTTPException

from app.models.provider import ListModelsRequest, ListModelsResponse
from app.services.providers import ProviderNotConfiguredError, UpstreamError, list_models

__all__ = ["router"]

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api", tags=["providers"])


@router.post("/providers/models", response_model=ListModelsResponse)
async def list_provider_models(payload: ListModelsRequest) -> ListModelsResponse:
    """由后端代理拉取 Ollama / 硅基流动的模型列表（前端不直连第三方）。"""
    try:
        models = await list_models(payload.provider, payload.config)
    except ProviderNotConfiguredError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    logger.info("模型列表：provider=%s count=%d", payload.provider, len(models))
    return ListModelsResponse(provider=payload.provider, models=models)
