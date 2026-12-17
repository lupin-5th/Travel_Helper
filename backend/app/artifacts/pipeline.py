"""一轮对话结束后的结构化数据流水线。

流程（只在「正常完成」的轮次里执行，用户中止 / 生成失败时不执行）：

1. 读取本会话已有的行程 / 预算（模型若在对话中调用过 save_itinerary / save_budget，
   此时已经写进 ArtifactStore）；
2. 如果本轮没有行程，且回答看起来像旅行计划 → 用模型做一次兜底提取（extraction）；
3. 如果还没有预算，但行程里有花费 → 由行程花费汇总出预算（budget.derive_budget）；
4. 依次产出 itinerary / budget SSE 事件；
5. 用高德生成地图点位与路线（有高德 Key 时；行程未变化则复用缓存），产出 map 事件。

返回的每个事件都是 (event_name, payload)，由 agents/runner 转成 SSE。
本模块任何失败都只写日志，不影响已经流式输出的回答。
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from typing import Any

from langchain_core.language_models import BaseChatModel

from app.artifacts import extraction
from app.artifacts.budget import derive_budget
from app.artifacts.map_builder import build_map_payload
from app.artifacts.store import ArtifactKind, ArtifactStore, get_artifact_store
from app.config import get_settings
from app.models.config import TravelConfig
from app.Traffic import TrafficNotConfiguredError
from app.Traffic import resolve_api_key as resolve_amap_key
from app.trips.service import sync_trip_from_artifacts

__all__ = ["ArtifactEvent", "build_artifact_events"]

logger = logging.getLogger(__name__)

ArtifactEvent = tuple[str, dict[str, Any]]
"""SSE 事件名（itinerary / budget / map）+ 事件数据。"""


def _resolve_amap_key(config: TravelConfig | None) -> str | None:
    """解析高德 Key（请求配置 > backend/.env）；没配置返回 None，不抛错。"""
    try:
        return resolve_amap_key(config)
    except TrafficNotConfiguredError:
        return None


async def _safe_save(
    store: ArtifactStore,
    session_id: str,
    kind: ArtifactKind,
    payload: dict[str, Any],
) -> None:
    """保存结构化数据；失败只记日志（不影响响应流）。"""
    try:
        await store.save(session_id, kind, payload)
    except Exception:  # noqa: BLE001 - 存储失败不应中断 SSE
        logger.warning("保存结构化数据失败（session=%s kind=%s）", session_id, kind, exc_info=True)


async def build_artifact_events(
    *,
    session_id: str,
    config: TravelConfig | None,
    model: BaseChatModel,
    user_message: str,
    answer_text: str,
    store: ArtifactStore | None = None,
) -> AsyncIterator[ArtifactEvent]:
    """产出一轮对话结束后的结构化数据事件。

    :param session_id: 当前会话 id
    :param config: 本次请求的配置（用于取高德 Key）
    :param model: 本轮使用的聊天模型（兜底提取用）
    :param user_message: 本轮用户消息
    :param answer_text: 助手本轮回答
    :param store: 覆盖用存储（测试注入）；缺省全局 ArtifactStore
    """
    artifact_store = store or get_artifact_store()
    settings = get_settings()

    existing = await artifact_store.load_all(session_id)
    itinerary: dict[str, Any] | None = existing.get("itinerary")
    budget: dict[str, Any] | None = existing.get("budget")

    # 1. 兜底提取：模型没有主动调用 save_itinerary 时
    if (
        itinerary is None
        and settings.artifact_extraction_enabled
        and extraction.looks_like_travel_plan(answer_text)
    ):
        try:
            extracted_itinerary, extracted_budget = await extraction.extract_plan(
                model,
                user_message=user_message,
                answer_text=answer_text,
                timeout=settings.artifact_extraction_timeout_seconds,
            )
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - 提取失败不影响回答
            logger.warning("结构化提取失败（session=%s）", session_id, exc_info=True)
            extracted_itinerary, extracted_budget = None, None

        if extracted_itinerary:
            await _safe_save(artifact_store, session_id, "itinerary", extracted_itinerary)
            itinerary = extracted_itinerary
        if extracted_budget:
            await _safe_save(artifact_store, session_id, "budget", extracted_budget)
            budget = extracted_budget

    # 2. 预算兜底：由行程条目花费汇总
    if itinerary is not None and budget is None:
        derived_budget = derive_budget(itinerary)
        if derived_budget:
            await _safe_save(artifact_store, session_id, "budget", derived_budget)
            budget = derived_budget

    # 3. 先发行程 / 预算事件（前端拿到后立即渲染）；并把行程登记到按城市管理的 Trip 索引
    if itinerary is not None:
        try:
            await sync_trip_from_artifacts(session_id, itinerary)
        except Exception:  # noqa: BLE001 - 索引失败不影响 SSE
            logger.warning("更新行程索引失败（session=%s）", session_id, exc_info=True)
        yield ("itinerary", itinerary)
    if budget is not None:
        yield ("budget", budget)

    # 4. 地图：行程 → 高德点位 / 路线（有 Key 时）
    if not settings.artifact_map_enabled or itinerary is None:
        return

    itinerary_updated_at = itinerary.get("updatedAt")
    cached_map = existing.get("map")
    if (
        isinstance(cached_map, dict)
        and cached_map.get("sourceUpdatedAt") == itinerary_updated_at
        and cached_map.get("points")
    ):
        yield ("map", cached_map)
        return

    amap_key = _resolve_amap_key(config)
    map_payload: dict[str, Any] | None = None
    # 没有 Key 也调用：行程里若已带坐标，map_builder 会直接出点位（不会联网）；
    # 没有坐标且没有 Key 时它很快返回 None。
    try:
        map_payload = await asyncio.wait_for(
            build_map_payload(
                itinerary,
                amap_key=amap_key,
                max_points=settings.artifact_map_max_points,
                max_route_segments=settings.artifact_map_max_route_segments,
                timeout=settings.artifact_map_timeout_seconds,
            ),
            timeout=settings.artifact_map_timeout_seconds + 2,
        )
    except asyncio.CancelledError:
        raise
    except Exception:  # noqa: BLE001 - 地图生成失败不影响回答
        logger.warning("地图生成失败（session=%s）", session_id, exc_info=True)
        map_payload = None

    if map_payload:
        await _safe_save(artifact_store, session_id, "map", map_payload)
        yield ("map", map_payload)
    elif isinstance(cached_map, dict) and cached_map.get("points"):
        # 行程变了但这次没生成出新地图（例如高德 Key 被移除）：清空旧地图，避免展示过期点位
        yield ("map", {"points": [], "route": None, "sourceUpdatedAt": itinerary_updated_at})
    else:
        logger.info("地图未生成（session=%s）：没有可用高德 Key 或行程没有可定位点位", session_id)
