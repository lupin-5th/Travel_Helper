"""行程 → 地图点位 / 路线（GeoJSON MultiLineString）。

把前端「行程」结构化数据（camelCase，pydantic model_dump(by_alias=True) 的结果）
转成前端地图页可以直接渲染的 map 事件数据：

- points：按行程顺序的地点。行程里 spot 自带合法经纬度的直接用；
  缺坐标且有高德 Key 时走地理编码（地址优先、名称兜底），取不到就跳过该点；
- route：同一天相邻点位之间的驾车路线，拼成 GeoJSON MultiLineString；
  一条路线里所有步骤的 polyline 首尾相接成一条线，连续重复点去重；
- sourceUpdatedAt：原样透传行程的 updatedAt，供前端判断数据新旧。

设计要点：

1. **全程不抛异常**：单点 / 单段路线失败只跳过并 logging.warning；
   整理超时返回已经拿到的点位（route 置 null）；调用方拿到的永远是 None 或合法 dict。
2. **两阶段 + 总超时预算**：先取点位、再做路线，两个阶段都包在 asyncio.wait_for
   里；路线阶段只使用「总超时 - 点位阶段已用时间」的剩余预算，保证整体不超时，
   且超时时优先保住已经取到的点位。
3. **只在需要时联网**：有坐标的 spot 不发地理编码请求；没有高德 Key 时一个请求都不发。
4. **不打印 Key / 完整上游响应**：上游报错文本在 AmapClient 里已脱敏并截断，
   这里只记录点位名称、天数和错误摘要。
5. 单个点位 / 单条路线失败不影响其它点位 / 路线；任何异常都收敛成「少几个点」。
"""

from __future__ import annotations

import asyncio
import logging
import math
from typing import Any

import httpx

from app.Traffic.client import AmapClient
from app.Traffic.exceptions import TrafficError
from app.Traffic.schemas import RoutePlan

__all__ = ["build_map_payload"]

logger = logging.getLogger(__name__)

_DEFAULT_TIMEOUT_SECONDS = 20.0
"""timeout 不是合法正数时的兜底值（与函数默认值保持一致）。"""

_DESCRIPTION_SEPARATOR = " · "
"""description 各部分的连接符：Day 1 · 09:30-11:00 · 建议早到。"""

_LNG_RANGE = (-180.0, 180.0)
_LAT_RANGE = (-90.0, 90.0)
"""合法经纬度范围；行程里超范围的值按「没有坐标」处理，转去地理编码。"""


# ---------------------------------------------------------------------- #
# 小工具：安全类型转换                                                    #
# ---------------------------------------------------------------------- #
def _as_text(value: Any) -> str:
    """把任意值转成去掉首尾空白的字符串（None / bool / 容器 → 空串）。"""
    if value is None or isinstance(value, (bool, dict, list, tuple, set)):
        return ""
    return str(value).strip()


def _as_float(value: Any) -> float | None:
    """安全转 float：接受数字和数字字符串，bool / 非法值返回 None。"""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            return float(text)
        except ValueError:
            return None
    return None


def _as_int(value: Any) -> int | None:
    """安全转 int：接受 "1" / 1.0 / 1，bool / 非法值返回 None。"""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    number = _as_float(value)
    if number is None:
        return None
    try:
        return int(number)
    except (OverflowError, ValueError):
        return None


def _validate_coordinate(lng: float, lat: float) -> tuple[float, float] | None:
    """校验经纬度范围（同时挡掉 NaN / inf），非法返回 None。"""
    if not (_LNG_RANGE[0] <= lng <= _LNG_RANGE[1]):
        return None
    if not (_LAT_RANGE[0] <= lat <= _LAT_RANGE[1]):
        return None
    return lng, lat


def _spot_coordinates(spot: dict[str, Any]) -> tuple[float, float] | None:
    """取 spot 自带的合法经纬度；缺失 / 非法返回 None（调用方会尝试地理编码）。"""
    lng = _as_float(spot.get("lng"))
    lat = _as_float(spot.get("lat"))
    if lng is None or lat is None:
        return None
    return _validate_coordinate(lng, lat)


def _format_coordinate(lng: float, lat: float) -> str:
    """格式化成高德路线接口要求的 "lng,lat"。"""
    return f"{lng},{lat}"


def _point_limit(value: Any, default: int) -> int:
    """点位数量上限：非法值用默认值，负数按 0 处理。"""
    number = _as_int(value)
    if number is None:
        return default
    return max(number, 0)


def _segment_limit(value: Any, default: int) -> int:
    """路线线段数量上限：非法值用默认值，负数按 0（不请求路线）处理。"""
    number = _as_int(value)
    if number is None:
        return default
    return max(number, 0)


def _timeout_seconds(value: Any) -> float:
    """总超时（秒）：非法 / 非有限值用默认值，<= 0 原样返回（立即超时）。"""
    if value is None:
        return _DEFAULT_TIMEOUT_SECONDS
    try:
        budget = float(value)
    except (TypeError, ValueError):
        return _DEFAULT_TIMEOUT_SECONDS
    if not math.isfinite(budget):
        return _DEFAULT_TIMEOUT_SECONDS
    return budget if budget > 0 else 0.0


# ---------------------------------------------------------------------- #
# 点位                                                                    #
# ---------------------------------------------------------------------- #
def _build_description(day: int, spot: dict[str, Any]) -> str:
    """拼接点位描述：Day 1 · 09:30-11:00 · 建议早到（没有的部分省略）。"""
    parts = [f"Day {day}"]

    start = _as_text(spot.get("startTime"))
    end = _as_text(spot.get("endTime"))
    if start and end:
        parts.append(f"{start}-{end}")
    elif start or end:
        parts.append(start or end)

    # 备注优先，其次地址：两者都塞进去对地图 tooltip 来说太长。
    extra = _as_text(spot.get("notes")) or _as_text(spot.get("address"))
    if extra:
        parts.append(extra)

    return _DESCRIPTION_SEPARATOR.join(parts)


def _create_client(
    amap_key: Any, transport: httpx.AsyncBaseTransport | None
) -> AmapClient | None:
    """按需创建高德客户端；没有 Key / 配置不合法时返回 None（只用地标坐标）。"""
    key = _as_text(amap_key)
    if not key:
        return None
    try:
        return AmapClient(key, transport=transport)
    except TrafficError as exc:
        # AmapClient 的构造错误文案不含 Key，可以直接记录。
        logger.warning("初始化高德客户端失败，地图只使用行程里已有的坐标：%s", exc)
        return None


async def _make_point(
    spot: dict[str, Any],
    *,
    day: int,
    index: int,
    destination: str,
    client: AmapClient | None,
) -> dict[str, Any] | None:
    """把一个 spot 转成地图点位；没有可用坐标时返回 None（跳过该点）。"""
    coordinates = _spot_coordinates(spot)
    if coordinates is None:
        if client is None:
            return None
        address = _as_text(spot.get("address")) or _as_text(spot.get("name"))
        if not address:
            return None
        try:
            results = await client.geocode(address, city=destination)
        except TrafficError as exc:
            logger.warning("地理编码失败，跳过点位「%s」：%s", address, exc)
            return None
        except Exception as exc:  # noqa: BLE001 - 单点失败不能影响整张地图
            logger.warning("地理编码异常，跳过点位「%s」：%s", address, type(exc).__name__)
            return None
        if not results:
            return None
        first = results[0]
        coordinates = _validate_coordinate(float(first.lng), float(first.lat))
        if coordinates is None:
            return None

    lng, lat = coordinates
    point: dict[str, Any] = {
        "id": _as_text(spot.get("id")) or f"point_{index}",
        "name": _as_text(spot.get("name")) or _as_text(spot.get("address")),
        "lng": lng,
        "lat": lat,
    }
    description = _build_description(day, spot)
    if description:
        point["description"] = description
    point["day"] = day
    return point


async def _collect_points(
    days: list[Any],
    *,
    destination: str,
    client: AmapClient | None,
    limit: int,
    points: list[dict[str, Any]],
) -> None:
    """按行程顺序收集点位，结果追加到调用方传入的 points。

    points 由外部持有：即使本协程被 asyncio.wait_for 取消，
    调用方仍能拿到已经收集到的部分点位。
    """
    for day_index, raw_day in enumerate(days, start=1):
        if len(points) >= limit:
            return
        if not isinstance(raw_day, dict):
            continue

        day_number = _as_int(raw_day.get("day"))
        if day_number is None or day_number <= 0:
            day_number = day_index

        spots = raw_day.get("spots")
        if not isinstance(spots, list):
            continue
        for spot in spots:
            if len(points) >= limit:
                return
            if not isinstance(spot, dict):
                continue
            point = await _make_point(
                spot,
                day=day_number,
                index=len(points) + 1,
                destination=destination,
                client=client,
            )
            if point is not None:
                points.append(point)


# ---------------------------------------------------------------------- #
# 路线                                                                    #
# ---------------------------------------------------------------------- #
def _decode_polyline(polyline: str) -> list[list[float]]:
    """解码高德 polyline（"lng,lat;lng,lat;..."）→ [[lng,lat], ...]。

    单个坐标非法就跳过该坐标（不废掉整条线）；连续重复点去重。
    """
    coordinates: list[list[float]] = []
    for token in (polyline or "").split(";"):
        text = token.strip().replace("，", ",")
        if not text:
            continue
        parts = text.split(",")
        if len(parts) != 2:
            continue
        lng = _as_float(parts[0])
        lat = _as_float(parts[1])
        if lng is None or lat is None:
            continue
        pair = _validate_coordinate(lng, lat)
        if pair is None:
            continue
        coordinate = [pair[0], pair[1]]
        if coordinates and coordinates[-1] == coordinate:
            continue
        coordinates.append(coordinate)
    return coordinates


def _decode_route_polyline(plan: RoutePlan) -> list[list[float]]:
    """把一条路线所有步骤的 polyline 首尾相接成一条线（连续重复点去重）。"""
    coordinates: list[list[float]] = []
    for step in plan.steps:
        for coordinate in _decode_polyline(step.polyline):
            if coordinates and coordinates[-1] == coordinate:
                continue
            coordinates.append(coordinate)
    return coordinates


async def _build_route_segments(
    points: list[dict[str, Any]],
    *,
    client: AmapClient | None,
    limit: int,
) -> list[list[list[float]]]:
    """同一天相邻点位两两规划驾车路线，返回 MultiLineString 的各条线。

    limit 限制的是**请求次数**（总线段数上限）：失败的段也计入次数，
    超过后不再请求，避免上游异常时反复排队。
    """
    segments: list[list[list[float]]] = []
    if client is None or limit <= 0:
        return segments

    last_point_by_day: dict[int, dict[str, Any]] = {}
    attempts = 0
    for point in points:
        day = point.get("day")
        previous = last_point_by_day.get(day)
        last_point_by_day[day] = point
        if previous is None:
            continue
        if attempts >= limit:
            break
        attempts += 1

        origin = _format_coordinate(previous["lng"], previous["lat"])
        destination = _format_coordinate(point["lng"], point["lat"])
        try:
            plan = await client.route(origin=origin, destination=destination, mode="driving")
        except TrafficError as exc:
            logger.warning("路线规划失败，跳过 Day %s 的一段路线：%s", day, exc)
            continue
        except Exception as exc:  # noqa: BLE001 - 单段失败不能影响整张地图
            logger.warning("路线规划异常，跳过 Day %s 的一段路线：%s", day, type(exc).__name__)
            continue

        coordinates = _decode_route_polyline(plan)
        if len(coordinates) < 2:
            # 高德没给 polyline / 坐标太少时这条线画不出来，跳过。
            continue
        segments.append(coordinates)
    return segments


def _compose_route(segments: list[list[list[float]]]) -> dict[str, Any] | None:
    """把各条线组装成 GeoJSON MultiLineString；一条线都没有时返回 None。"""
    lines = [segment for segment in segments if len(segment) >= 2]
    if not lines:
        return None
    return {"type": "MultiLineString", "coordinates": lines}


# ---------------------------------------------------------------------- #
# 对外入口                                                                #
# ---------------------------------------------------------------------- #
async def build_map_payload(
    itinerary: dict | None,
    *,
    amap_key: str | None = None,
    max_points: int = 20,
    max_route_segments: int = 8,
    transport: httpx.AsyncBaseTransport | None = None,
    timeout: float = 20.0,
) -> dict | None:
    """由已归一化的行程 dict 生成地图数据（前端 SSE map 事件的数据）。

    :param itinerary: 前端格式的行程（camelCase）；为空 / 没有可用点位时返回 None。
    :param amap_key: 高德 Web 服务 Key；为空时只使用行程里自带的坐标，且不生成路线。
    :param max_points: 点位数量上限，按行程顺序截断。
    :param max_route_segments: 路线请求次数上限（0 表示不生成路线）。
    :param transport: 仅供测试注入 httpx.MockTransport；生产传 None。
    :param timeout: 整个构建过程的总超时（秒）；超时返回已取到的点位、route 为 null。
    :returns: {"points": [...], "route": {...} | None, "sourceUpdatedAt": ...}
        或 None（没有任何可用点位 / 行程为空）。
    """
    if not isinstance(itinerary, dict):
        return None
    source_updated_at = itinerary.get("updatedAt")

    points: list[dict[str, Any]] = []
    try:
        days = itinerary.get("days")
        if not isinstance(days, list) or not days:
            return None

        point_limit = _point_limit(max_points, default=20)
        if point_limit <= 0:
            return None
        segment_limit = _segment_limit(max_route_segments, default=8)
        budget = _timeout_seconds(timeout)
        destination = _as_text(itinerary.get("destination"))
        client = _create_client(amap_key, transport)
        loop = asyncio.get_running_loop()
        started = loop.time()

        # 阶段一：收集点位。points 是外部列表，超时取消也能保住已取到的点。
        try:
            await asyncio.wait_for(
                _collect_points(
                    days,
                    destination=destination,
                    client=client,
                    limit=point_limit,
                    points=points,
                ),
                timeout=budget,
            )
        except asyncio.TimeoutError:
            logger.warning("地图点位生成超时（%.3fs），已取到 %d 个点位", budget, len(points))

        if not points:
            return None

        # 阶段二：路线。只用剩余预算，保证整个构建不超过 timeout。
        route: dict[str, Any] | None = None
        if client is not None and segment_limit > 0:
            remaining = budget - (loop.time() - started)
            if remaining > 0:
                try:
                    segments = await asyncio.wait_for(
                        _build_route_segments(points, client=client, limit=segment_limit),
                        timeout=remaining,
                    )
                except asyncio.TimeoutError:
                    logger.warning(
                        "地图路线生成超时（剩余 %.3fs），本次只返回 %d 个点位",
                        remaining,
                        len(points),
                    )
                else:
                    route = _compose_route(segments)

        return {"points": points, "route": route, "sourceUpdatedAt": source_updated_at}

    except Exception as exc:  # noqa: BLE001 - 兜底：绝不把异常抛给对话流
        logger.warning("生成地图数据失败：%s", type(exc).__name__)
        if points:
            return {"points": points, "route": None, "sourceUpdatedAt": source_updated_at}
        return None
