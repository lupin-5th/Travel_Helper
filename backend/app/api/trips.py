"""行程管理路由：按城市管理生成出来的行程 / 预算 / 地图。

- GET    /api/trips?city=   列表（按城市分组 / 过滤，含摘要）
- GET    /api/trips/{id}    详情（行程 + 预算 + 地图）
- PATCH  /api/trips/{id}    修改行程（自动重算预算、重建地图）
- DELETE /api/trips/{id}    删除行程（只删三件套，对话记录保留）

编辑请求可携带 config.services.amapKey 用于重建地图；不传时回退 backend/.env 的高德 Key。
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, HTTPException, Query

from app.models.trip import UpdateTripRequest
from app.trips import service as trip_service
from app.trips.exceptions import TripNotFoundError, TripValidationError

__all__ = ["router"]

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api", tags=["trips"])


@router.get("/trips")
async def list_trips(city: str | None = Query(default=None)) -> dict:
    """按城市列出全部行程（按更新时间倒序）。

    city 为空时返回全部；返回里的 cities 始终是全部城市，方便前端做筛选。
    """
    return await trip_service.list_trips(city)


@router.get("/trips/{trip_id}")
async def get_trip(trip_id: str) -> dict:
    """读取单个行程的完整三件套。"""
    detail = await trip_service.get_trip_detail(trip_id)
    if detail is None:
        raise HTTPException(status_code=404, detail="没有找到该行程，可能已被删除。")
    return detail


@router.patch("/trips/{trip_id}")
async def update_trip(trip_id: str, payload: UpdateTripRequest) -> dict:
    """修改行程：保存后自动重算预算、重建地图；返回最新三件套 + warnings。"""
    try:
        detail = await trip_service.update_trip(trip_id, payload.itinerary, payload.config)
    except TripNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except TripValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    logger.info(
        "行程编辑接口：trip=%s warnings=%d",
        trip_id,
        len(detail.get("warnings") or []),
    )
    return detail


@router.delete("/trips/{trip_id}")
async def delete_trip(trip_id: str) -> dict:
    """删除行程（级联删除行程 / 预算 / 地图，保留对话记录）。"""
    deleted = await trip_service.delete_trip(trip_id)
    if deleted is None:
        raise HTTPException(status_code=404, detail="没有找到该行程，可能已被删除。")
    return deleted
