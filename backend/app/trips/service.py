"""Trip 业务层：列表 / 详情 / 编辑（预算与地图同步重算） / 删除 / 索引同步。

数据关系：

- artifacts 表：每个会话的 itinerary / budget / map 三种结构化数据（生成时写入）；
- trips 表：管理索引（id / session_id / city / title / 时间），与会话一对一；
- 本模块负责把两者组合成前端「行程管理」需要的结构，并保证：
  1. 每次生成出新行程，都会登记 / 更新 Trip 索引（sync_trip_from_artifacts）；
  2. 用户编辑行程后，**预算自动按景点花费重算、地图自动重建**（update_trip）；
  3. 删除 Trip 时级联删除该会话的三种结构化数据，但**保留对话记录**。

失败降级：地图重建失败 / 没有高德 Key 时，删除旧地图并返回 warnings，不伪造数据。
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from app.artifacts.budget import derive_budget
from app.artifacts.map_builder import build_map_payload
from app.artifacts.schemas import normalize_itinerary, now_iso
from app.artifacts.store import ArtifactStore, get_artifact_store
from app.config import get_settings
from app.models.trip import TripEditConfig
from app.trips.exceptions import TripNotFoundError, TripValidationError
from app.trips.store import TripStore, default_trip_title, get_trip_store, normalize_city

__all__ = [
    "delete_trip",
    "get_trip_detail",
    "get_trip_id_for_session",
    "list_trips",
    "sync_trip_from_artifacts",
    "update_trip",
]

logger = logging.getLogger(__name__)


def _resolve_amap_key(config: TripEditConfig | None) -> str | None:
    """解析高德 Key：编辑请求里的配置 > backend/.env；都没有返回 None。"""
    request_key = ""
    if config is not None:
        request_key = config.services.amap_key.get_secret_value().strip()
    if request_key:
        return request_key
    server_key = get_settings().amap_api_key.get_secret_value().strip()
    return server_key or None


def _itinerary_stats(itinerary: dict[str, Any] | None) -> tuple[int, int]:
    """返回 (天数, 景点数)。"""
    if not isinstance(itinerary, dict):
        return 0, 0
    days = itinerary.get("days") or []
    if not isinstance(days, list):
        return 0, 0
    day_count = len(days)
    spot_count = 0
    for day in days:
        if isinstance(day, dict) and isinstance(day.get("spots"), list):
            spot_count += len(day["spots"])
    return day_count, spot_count


def _summarize(
    trip: dict[str, Any],
    itinerary: dict[str, Any] | None,
    budget: dict[str, Any] | None,
    map_payload: dict[str, Any] | None,
) -> dict[str, Any]:
    """Trip 索引 + 结构化数据 → 前端列表用的摘要。"""
    day_count, spot_count = _itinerary_stats(itinerary)
    destination = itinerary.get("destination") if isinstance(itinerary, dict) else None
    start_date = itinerary.get("startDate") if isinstance(itinerary, dict) else None
    end_date = itinerary.get("endDate") if isinstance(itinerary, dict) else None
    points = map_payload.get("points") if isinstance(map_payload, dict) else None
    point_count = len(points) if isinstance(points, list) else 0
    budget_total = budget.get("total") if isinstance(budget, dict) else None
    return {
        "id": trip["id"],
        "sessionId": trip["sessionId"],
        "city": trip["city"],
        "title": trip["title"],
        "destination": destination,
        "startDate": start_date,
        "endDate": end_date,
        "dayCount": day_count,
        "spotCount": spot_count,
        "budgetTotal": budget_total,
        "hasMap": bool(point_count),
        "pointCount": point_count,
        "createdAt": trip["createdAt"],
        "updatedAt": trip["updatedAt"],
    }


async def _build_detail(
    trip: dict[str, Any],
    artifact_store: ArtifactStore,
    warnings: list[str] | None = None,
) -> dict[str, Any]:
    artifacts = await artifact_store.load_all(trip["sessionId"])
    return {
        "trip": _summarize(
            trip,
            artifacts.get("itinerary"),
            artifacts.get("budget"),
            artifacts.get("map"),
        ),
        "itinerary": artifacts.get("itinerary"),
        "budget": artifacts.get("budget"),
        "map": artifacts.get("map"),
        "warnings": list(warnings or []),
    }


async def sync_trip_from_artifacts(
    session_id: str,
    itinerary: dict[str, Any] | None,
    *,
    trip_store: TripStore | None = None,
) -> dict[str, Any] | None:
    """把一次生成出来的行程登记到 Trip 索引（同一会话覆盖更新）。

    agents/runner 的结构化数据流水线在写好 artifacts 后调用；失败只记日志，
    不影响对话与 SSE。
    """
    if not session_id or not isinstance(itinerary, dict):
        return None
    store = trip_store or get_trip_store()
    try:
        day_count, _ = _itinerary_stats(itinerary)
        city = normalize_city(itinerary.get("destination"))
        updated_at = itinerary.get("updatedAt") or now_iso()
        return await store.upsert(
            session_id,
            city=city,
            title=default_trip_title(city, day_count),
            updated_at=updated_at,
        )
    except Exception:  # noqa: BLE001 - 索引失败不影响主流程
        logger.warning("更新行程索引失败（session=%s）", session_id, exc_info=True)
        return None


async def _backfill_legacy_artifacts(
    trip_store: TripStore,
    artifact_store: ArtifactStore,
) -> None:
    """懒迁移：把旧的 artifacts 数据（本次功能之前生成的）注册成 Trip 索引。"""
    if trip_store.backfilled:
        return
    trip_store.backfilled = True
    try:
        rows = await artifact_store.list_by_kind("itinerary")
        if not rows:
            return
        existing = {trip["sessionId"] for trip in await trip_store.list()}
        migrated = 0
        for row in rows:
            session_id = row.get("sessionId")
            payload = row.get("payload")
            if not session_id or session_id in existing or not isinstance(payload, dict):
                continue
            day_count, _ = _itinerary_stats(payload)
            city = normalize_city(payload.get("destination"))
            fallback_time = row.get("updatedAt") or now_iso()
            await trip_store.upsert(
                session_id,
                city=city,
                title=default_trip_title(city, day_count),
                updated_at=payload.get("updatedAt") or fallback_time,
                created_at=fallback_time,
            )
            existing.add(session_id)
            migrated += 1
        if migrated:
            logger.info("行程索引懒迁移：已同步 %d 条旧结构化数据", migrated)
    except Exception:  # noqa: BLE001
        logger.warning("行程索引懒迁移失败", exc_info=True)


async def list_trips(
    city: str | None = None,
    *,
    trip_store: TripStore | None = None,
    artifact_store: ArtifactStore | None = None,
) -> dict[str, Any]:
    """按城市分组列出全部行程（按更新时间倒序）。

    :returns: {"trips": [摘要...], "cities": [全部城市...], "total": n}
        cities 始终是**全部**行程的城市（不受 city 过滤影响），方便前端做筛选。
    """
    store = trip_store or get_trip_store()
    artifacts = artifact_store or get_artifact_store()
    await _backfill_legacy_artifacts(store, artifacts)

    wanted_city = normalize_city(city) if city else ""
    all_trips = await store.list()
    cities = sorted({trip["city"] for trip in all_trips if trip["city"]})

    summaries: list[dict[str, Any]] = []
    for trip in all_trips:
        if wanted_city and trip["city"] != wanted_city:
            continue
        trip_artifacts = await artifacts.load_all(trip["sessionId"])
        summaries.append(
            _summarize(
                trip,
                trip_artifacts.get("itinerary"),
                trip_artifacts.get("budget"),
                trip_artifacts.get("map"),
            )
        )
    return {"trips": summaries, "cities": cities, "total": len(summaries)}


async def get_trip_detail(
    trip_id: str,
    *,
    trip_store: TripStore | None = None,
    artifact_store: ArtifactStore | None = None,
) -> dict[str, Any] | None:
    """读取单个行程的完整三件套；不存在返回 None。"""
    store = trip_store or get_trip_store()
    artifacts = artifact_store or get_artifact_store()
    trip = await store.get_by_id(trip_id)
    if trip is None:
        return None
    return await _build_detail(trip, artifacts)


async def get_trip_id_for_session(
    session_id: str,
    *,
    trip_store: TripStore | None = None,
) -> str | None:
    """按会话 id 找 Trip id（GET /api/itinerary 兼容返回用）。"""
    if not session_id:
        return None
    store = trip_store or get_trip_store()
    trip = await store.get_by_session(session_id)
    return trip["id"] if trip else None


async def _rebuild_map(
    itinerary: dict[str, Any],
    config: TripEditConfig | None,
) -> tuple[dict[str, Any] | None, list[str]]:
    """编辑后重建地图；返回 (map_payload, warnings)。"""
    settings = get_settings()
    if not settings.artifact_map_enabled:
        return None, ["地图生成已关闭（ARTIFACT_MAP_ENABLED=false），地图已清空。"]

    _, spot_count = _itinerary_stats(itinerary)
    if spot_count == 0:
        return None, ["行程里没有景点，地图已清空。"]

    amap_key = _resolve_amap_key(config)
    if not amap_key:
        return None, [
            "未配置高德地图 Key，地图已清空；在设置页填写高德 Key 后重新保存即可生成。"
        ]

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
    except Exception:  # noqa: BLE001 - 地图失败降级
        logger.warning("编辑行程后重建地图失败", exc_info=True)
        return None, ["地图生成失败，已清空旧地图；请检查高德 Key 或稍后重试。"]

    if not map_payload or not map_payload.get("points"):
        return None, ["没有可定位的景点坐标，地图已清空。"]
    return map_payload, []


async def update_trip(
    trip_id: str,
    itinerary_raw: Any,
    config: TripEditConfig | None = None,
    *,
    trip_store: TripStore | None = None,
    artifact_store: ArtifactStore | None = None,
) -> dict[str, Any]:
    """编辑行程：保存新行程 → 自动重算预算 → 自动重建地图。

    :param itinerary_raw: 前端提交的完整行程（camelCase dict）
    :param config: 可选配置（主要是高德 Key，用于重建地图）
    :returns: 与 GET /api/trips/{id} 相同结构 + warnings
    :raises TripNotFoundError: 行程不存在
    :raises TripValidationError: 行程数据不合法（至少需要一天）
    """
    store = trip_store or get_trip_store()
    artifacts = artifact_store or get_artifact_store()

    trip = await store.get_by_id(trip_id)
    if trip is None:
        raise TripNotFoundError("没有找到该行程，可能已被删除。")

    itinerary = normalize_itinerary(
        itinerary_raw,
        updated_at=now_iso(),
        require_spots=False,
        keep_empty_days=True,
    )
    if itinerary is None:
        raise TripValidationError("行程数据不合法：至少需要一天（每天可以有 0 个景点）。")

    warnings: list[str] = []

    # 1) 预算：自动按景点花费重算并覆盖（用户要求的同步策略）
    budget = derive_budget(itinerary)
    if budget is not None:
        await artifacts.save(trip["sessionId"], "budget", budget)
    else:
        await artifacts.delete(trip["sessionId"], "budget")
        warnings.append("行程里没有可汇总的花费信息，预算已清空。")

    # 2) 地图：自动重建（无 Key / 失败时清空旧地图并提示）
    map_payload, map_warnings = await _rebuild_map(itinerary, config)
    warnings.extend(map_warnings)
    if map_payload is not None:
        await artifacts.save(trip["sessionId"], "map", map_payload)
    else:
        await artifacts.delete(trip["sessionId"], "map")

    # 3) 保存行程 + 更新 Trip 索引（城市 / 标题 / 更新时间）
    await artifacts.save(trip["sessionId"], "itinerary", itinerary)
    day_count, _ = _itinerary_stats(itinerary)
    city = normalize_city(itinerary.get("destination"))
    updated_trip = await store.upsert(
        trip["sessionId"],
        city=city,
        title=default_trip_title(city, day_count),
        updated_at=itinerary.get("updatedAt") or now_iso(),
    )

    logger.info(
        "行程已编辑：trip=%s city=%s days=%d budget=%s map=%s",
        trip_id,
        updated_trip["city"],
        day_count,
        budget.get("total") if budget else "无",
        "有" if map_payload else "无",
    )
    return await _build_detail(updated_trip, artifacts, warnings)


async def delete_trip(
    trip_id: str,
    *,
    trip_store: TripStore | None = None,
    artifact_store: ArtifactStore | None = None,
) -> dict[str, Any] | None:
    """删除行程：级联删除该会话的行程 / 预算 / 地图，**保留对话记录**。

    :returns: {"deleted": True, "id": ..., "sessionId": ...}；不存在返回 None
    """
    store = trip_store or get_trip_store()
    artifacts = artifact_store or get_artifact_store()
    trip = await store.delete(trip_id)
    if trip is None:
        return None
    await artifacts.delete(trip["sessionId"])
    logger.info("行程已删除：trip=%s session=%s（对话记录保留）", trip_id, trip["sessionId"])
    return {"deleted": True, "id": trip_id, "sessionId": trip["sessionId"]}
