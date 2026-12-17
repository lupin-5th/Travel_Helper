"""结构化数据 / 行程编辑 / 导出路由。

- GET  /api/itinerary        读取某会话的结构化行程（前端行程页「刷新」）。
- POST /api/itinerary/edit   行程编辑（删除 / 上下移；新增、修改需要前端编辑表单，暂未开放）。
- POST /api/export           导出 PDF / 图片（文件由后端生成，前端下载）。

协议见 docs/api-contract.md；前端适配器是 frontend/src/lib/agent/httpAgentApi.ts。
"""

from __future__ import annotations

import asyncio
import logging
from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Response

from app.artifacts.budget import derive_budget
from app.artifacts.editor import ArtifactEditError, apply_itinerary_edit
from app.artifacts.store import get_artifact_store
from app.exporting import build_itinerary_pdf, build_itinerary_png
from app.models.config import CamelModel
from app.trips.service import get_trip_id_for_session, sync_trip_from_artifacts

__all__ = ["router"]

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api", tags=["artifacts"])


class EditItineraryRequest(CamelModel):
    """POST /api/itinerary/edit 的请求体（字段与前端 onEditItinerary 一致）。"""

    action: Literal["add", "remove", "move", "modify"]
    spot_id: str | None = None
    session_id: str | None = None
    day: int | None = None
    direction: Literal["up", "down"] | None = None


class ExportRequest(CamelModel):
    """POST /api/export 的请求体。"""

    type: Literal["pdf", "image"]
    session_id: str | None = None


def _require_session(session_id: str | None, *, purpose: str) -> str:
    cleaned = (session_id or "").strip()
    if not cleaned:
        raise HTTPException(status_code=400, detail=f"缺少 sessionId，无法{purpose}。")
    return cleaned


@router.get("/itinerary")
async def get_itinerary(session_id: str | None = Query(default=None, alias="sessionId")) -> dict:
    """读取某会话已保存的结构化行程（没有时返回 itinerary=null，前端显示空状态）。"""
    cleaned = (session_id or "").strip()
    if not cleaned:
        return {"itinerary": None, "budget": None}
    store = get_artifact_store()
    itinerary = await store.load(cleaned, "itinerary")
    budget = await store.load(cleaned, "budget")
    trip_id = await get_trip_id_for_session(cleaned)
    return {"itinerary": itinerary, "budget": budget, "tripId": trip_id}


@router.post("/itinerary/edit")
async def edit_itinerary(payload: EditItineraryRequest) -> dict:
    """行程编辑：删除景点 / 上移 / 下移，返回最新的行程。

    新增与修改需要前端编辑表单提供字段，当前返回 400 + 可读提示（不伪造成功）。
    """
    session_id = _require_session(payload.session_id, purpose="编辑行程")
    store = get_artifact_store()
    itinerary = await store.load(session_id, "itinerary")
    if not itinerary:
        raise HTTPException(
            status_code=404,
            detail="当前会话还没有行程数据，请先在对话中生成行程。",
        )

    try:
        updated = apply_itinerary_edit(
            itinerary,
            action=payload.action,
            spot_id=payload.spot_id,
            direction=payload.direction,
        )
    except ArtifactEditError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    message = updated.pop("_editMessage", "行程已更新。")
    await store.save(session_id, "itinerary", updated)
    # 预算随行程自动重算并覆盖（与 /api/trips 编辑保持一致）。
    derived_budget = derive_budget(updated)
    if derived_budget is not None:
        await store.save(session_id, "budget", derived_budget)
    else:
        await store.delete(session_id, "budget")
    # 行程变了，旧的缓存地图过期；删掉它，让下一次对话结束 / 地图生成时重建。
    await store.delete(session_id, "map")
    # 更新按城市管理的 Trip 索引（城市 / 标题 / 更新时间）。
    await sync_trip_from_artifacts(session_id, updated)
    logger.info(
        "行程编辑：session=%s action=%s spot=%s",
        session_id,
        payload.action,
        payload.spot_id,
    )
    return {"itinerary": updated, "message": message}


@router.post("/export")
async def export_itinerary(payload: ExportRequest) -> Response:
    """导出当前会话的行程（PDF / PNG，文件由后端根据结构化数据生成）。"""
    session_id = _require_session(payload.session_id, purpose="导出")
    store = get_artifact_store()
    itinerary = await store.load(session_id, "itinerary")
    if not itinerary:
        raise HTTPException(
            status_code=404,
            detail="当前会话还没有行程数据，无法导出。请先在对话中生成行程。",
        )
    budget = await store.load(session_id, "budget")

    try:
        # PDF / PNG 渲染是 CPU 密集的同步调用（PNG 约 200~500ms），放线程里避免阻塞事件循环。
        if payload.type == "pdf":
            content = await asyncio.to_thread(build_itinerary_pdf, itinerary, budget)
            media_type = "application/pdf"
            filename = "travel-itinerary.pdf"
        else:
            content = await asyncio.to_thread(build_itinerary_png, itinerary, budget)
            media_type = "image/png"
            filename = "travel-itinerary.png"
    except Exception as exc:  # noqa: BLE001 - 导出失败返回可读错误，不泄堆栈
        logger.exception("导出失败（session=%s type=%s）", session_id, payload.type)
        raise HTTPException(
            status_code=500,
            detail=f"生成导出文件失败（{type(exc).__name__}），请稍后重试。",
        ) from exc

    if not content:
        raise HTTPException(status_code=500, detail="生成导出文件失败：文件为空。")

    logger.info("导出行程：session=%s type=%s bytes=%d", session_id, payload.type, len(content))
    return Response(
        content=content,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
