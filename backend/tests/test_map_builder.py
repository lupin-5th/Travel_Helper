"""行程 → 地图点位 / 路线（app/artifacts/map_builder.py）的离线测试。

约定（与 backend/tests/conftest.py 一致）：

- 不访问真实网络：所有高德 HTTP 请求都用 httpx.MockTransport 伪造；
- 不读取 backend/.env：高德 Key 直接用测试常量传入；
- 每个测试覆盖 build_map_payload 的一条生成规则或失败路径，失败的请求
  一律记录在 handler 里做断言（没发请求就是空列表）。

运行：cd backend; python -m pytest tests/test_map_builder.py -q
"""

from __future__ import annotations

import asyncio
from typing import Any

import httpx
import pytest

from app.artifacts.map_builder import build_map_payload

TEST_KEY = "test-amap-key-0123456789"
"""测试用高德 Key（只用于断言请求参数 / 脱敏，不是真实 Key）。"""

UPDATED_AT = "2026-12-08T21:00:00+08:00"
"""前端行程的 updatedAt，用于断言 sourceUpdatedAt 原样透传。"""


# ---------------------------------------------------------------------- #
# 固定响应体与构造工具（字段形态参照高德真实返回，数字是字符串）          #
# ---------------------------------------------------------------------- #
def _json(payload: dict[str, Any]) -> httpx.Response:
    return httpx.Response(200, json=payload)


def _geocode_response(location: str = "120.146061,30.253233") -> dict[str, Any]:
    """地理编码响应；location 可替换成不同坐标。"""
    return {
        "status": "1",
        "info": "OK",
        "infocode": "10000",
        "count": "1",
        "geocodes": [
            {
                "formatted_address": "浙江省杭州市西湖区北山街",
                "province": "浙江省",
                "city": "杭州市",
                "district": "西湖区",
                "adcode": "330106",
                "citycode": "0571",
                "location": location,
                "level": "兴趣点",
            }
        ],
    }


def _driving_response(*polylines: str) -> dict[str, Any]:
    """驾车响应：每个 polyline 对应一个步骤（一条路线由多步拼成）。"""
    steps = [
        {
            "instruction": f"第 {index + 1} 步",
            "road": "北山街",
            "distance": "500",
            "duration": "60",
            "polyline": polyline,
        }
        for index, polyline in enumerate(polylines)
    ]
    return {
        "status": "1",
        "info": "OK",
        "infocode": "10000",
        "route": {
            "origin": "120.15,30.26",
            "destination": "120.16,30.27",
            "paths": [{"distance": "1000", "duration": "120", "steps": steps}],
        },
    }


def _spot(
    name: str,
    *,
    spot_id: str | None = None,
    lng: float | None = None,
    lat: float | None = None,
    address: str | None = None,
    start: str | None = None,
    end: str | None = None,
    notes: str | None = None,
) -> dict[str, Any]:
    """构造行程里的一个 spot（只带当前测试需要的字段，模拟 exclude_none 之后的形状）。"""
    spot: dict[str, Any] = {"name": name}
    if spot_id is not None:
        spot["id"] = spot_id
    if address is not None:
        spot["address"] = address
    if start is not None:
        spot["startTime"] = start
    if end is not None:
        spot["endTime"] = end
    if notes is not None:
        spot["notes"] = notes
    if lng is not None:
        spot["lng"] = lng
    if lat is not None:
        spot["lat"] = lat
    return spot


def _day(number: int, *spots: dict[str, Any], title: str = "西湖环线") -> dict[str, Any]:
    """构造行程里的一天。"""
    return {
        "day": number,
        "title": title,
        "date": "2026-12-20",
        "summary": "步行 + 游船",
        "spots": list(spots),
    }


def _itinerary(
    days: list[dict[str, Any]],
    *,
    destination: str = "杭州",
    updated_at: str | None = UPDATED_AT,
) -> dict[str, Any]:
    """构造前端格式（camelCase）的行程 dict。"""
    itinerary: dict[str, Any] = {
        "destination": destination,
        "startDate": "2026-12-20",
        "endDate": "2026-12-22",
        "days": days,
    }
    if updated_at is not None:
        itinerary["updatedAt"] = updated_at
    return itinerary


def _forbidden_transport() -> httpx.MockTransport:
    """断言「不应发起任何 HTTP 请求」的 transport：一旦被调用就让测试失败。"""

    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError(f"不应发起 HTTP 请求，实际请求了 {request.url}")

    return httpx.MockTransport(handler)


# ---------------------------------------------------------------------- #
# 点位：坐标优先 / 地理编码兜底                                            #
# ---------------------------------------------------------------------- #
async def test_coordinate_only_itinerary_makes_no_http_request() -> None:
    """已有坐标的 spot 直接用，即使有 Key 也不发地理编码 / 路线请求。"""
    requests: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(str(request.url))
        return httpx.Response(500)

    itinerary = _itinerary(
        [_day(1, _spot("西湖断桥", spot_id="spot_1_1", lng=120.15, lat=30.26))]
    )
    payload = await build_map_payload(
        itinerary, amap_key=TEST_KEY, transport=httpx.MockTransport(handler)
    )

    assert payload is not None
    assert [point["id"] for point in payload["points"]] == ["spot_1_1"]
    assert payload["points"][0]["name"] == "西湖断桥"
    assert payload["points"][0]["lng"] == pytest.approx(120.15)
    assert payload["points"][0]["lat"] == pytest.approx(30.26)
    assert payload["route"] is None
    assert requests == []


async def test_address_only_itinerary_geocodes_with_city() -> None:
    """只有地址的 spot 走 /v3/geocode/geo，address + city 都是行程里的值。"""
    seen: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append({"path": request.url.path, "params": dict(request.url.params)})
        return _json(_geocode_response("120.146061,30.253233"))

    itinerary = _itinerary([_day(1, _spot("断桥", address="杭州市西湖区北山街"))])
    payload = await build_map_payload(
        itinerary, amap_key=TEST_KEY, transport=httpx.MockTransport(handler)
    )

    assert payload is not None
    assert [item["path"] for item in seen] == ["/v3/geocode/geo"]
    assert seen[0]["params"]["address"] == "杭州市西湖区北山街"
    assert seen[0]["params"]["city"] == "杭州"
    assert seen[0]["params"]["key"] == TEST_KEY
    assert payload["points"][0]["lng"] == pytest.approx(120.146061)
    assert payload["points"][0]["lat"] == pytest.approx(30.253233)


async def test_geocode_uses_first_result() -> None:
    """地理编码返回多条结果时只取第一条坐标。"""
    response = _geocode_response("120.100000,30.100000")
    response["geocodes"].append(
        {**response["geocodes"][0], "location": "121.900000,31.900000"}
    )

    def handler(request: httpx.Request) -> httpx.Response:
        return _json(response)

    itinerary = _itinerary([_day(1, _spot("断桥", address="杭州市西湖区北山街"))])
    payload = await build_map_payload(
        itinerary, amap_key=TEST_KEY, transport=httpx.MockTransport(handler)
    )

    assert payload is not None
    assert payload["points"][0]["lng"] == pytest.approx(120.1)
    assert payload["points"][0]["lat"] == pytest.approx(30.1)


async def test_mixed_itinerary_geocodes_only_missing_coordinates() -> None:
    """混合行程里只给缺坐标的 spot 发地理编码，已有坐标的不发。"""
    geocoded: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v3/geocode/geo"
        geocoded.append(request.url.params["address"])
        return _json(_geocode_response("120.200000,30.300000"))

    itinerary = _itinerary(
        [
            _day(
                1,
                _spot("断桥", spot_id="spot_1_1", lng=120.15, lat=30.26),
                _spot("雷峰塔", spot_id="spot_1_2", address="杭州市西湖区南山路"),
            )
        ]
    )
    payload = await build_map_payload(
        itinerary,
        amap_key=TEST_KEY,
        max_route_segments=0,
        transport=httpx.MockTransport(handler),
    )

    assert payload is not None
    assert geocoded == ["杭州市西湖区南山路"]
    assert [point["id"] for point in payload["points"]] == ["spot_1_1", "spot_1_2"]
    assert payload["points"][1]["lng"] == pytest.approx(120.2)
    assert payload["points"][1]["lat"] == pytest.approx(30.3)


async def test_out_of_range_coordinates_are_geocoded_as_address() -> None:
    """超出经纬度范围的值不能当坐标用，要按地址去地理编码。"""
    geocoded: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        geocoded.append(request.url.params["address"])
        return _json(_geocode_response("120.150000,30.260000"))

    itinerary = _itinerary(
        [_day(1, _spot("火星基地", spot_id="spot_1_1", lng=500, lat=500, address="火星基地一号"))]
    )
    payload = await build_map_payload(
        itinerary, amap_key=TEST_KEY, max_route_segments=0, transport=httpx.MockTransport(handler)
    )

    assert payload is not None
    assert geocoded == ["火星基地一号"]
    assert payload["points"][0]["lng"] == pytest.approx(120.15)
    assert payload["points"][0]["lat"] == pytest.approx(30.26)


async def test_geocode_failure_skips_point_and_keeps_rest() -> None:
    """单个点地理编码失败（status=0）只跳过该点，其余点保留，整体不抛异常。"""
    geocode_calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal geocode_calls
        geocode_calls += 1
        return _json({"status": "0", "info": "INVALID_PARAMS", "infocode": "20000"})

    itinerary = _itinerary(
        [
            _day(
                1,
                _spot("找不到的地方", spot_id="spot_1_1", address="不存在的地址"),
                _spot("断桥", spot_id="spot_1_2", lng=120.15, lat=30.26),
                _spot("苏堤", spot_id="spot_1_3", lng=120.14, lat=30.25),
            )
        ]
    )
    payload = await build_map_payload(
        itinerary,
        amap_key=TEST_KEY,
        max_route_segments=0,
        transport=httpx.MockTransport(handler),
    )

    assert payload is not None
    assert geocode_calls == 1
    assert [point["id"] for point in payload["points"]] == ["spot_1_2", "spot_1_3"]
    assert payload["route"] is None


async def test_without_key_and_coordinates_returns_none() -> None:
    """没有 Key 也没有坐标 → 没有任何可用点位，返回 None 且不发请求。"""
    itinerary = _itinerary([_day(1, _spot("断桥", address="杭州市西湖区北山街"))])
    payload = await build_map_payload(itinerary, transport=_forbidden_transport())

    assert payload is None


async def test_without_key_but_with_coordinates_returns_points_only() -> None:
    """没有 Key 但 spot 自带坐标 → 只出点位，route 为 null，不发任何请求。"""
    itinerary = _itinerary(
        [
            _day(
                1,
                _spot("断桥", spot_id="spot_1_1", lng=120.15, lat=30.26),
                _spot("苏堤", spot_id="spot_1_2", lng=120.16, lat=30.27),
            )
        ]
    )
    payload = await build_map_payload(itinerary, transport=_forbidden_transport())

    assert payload is not None
    assert len(payload["points"]) == 2
    assert payload["route"] is None


# ---------------------------------------------------------------------- #
# 路线：同一天相邻点位 → MultiLineString                                   #
# ---------------------------------------------------------------------- #
async def test_same_day_points_are_connected_by_driving_route() -> None:
    """同一天相邻点位调用 /v3/direction/driving，polyline 解码并拼接成一条线。"""
    seen: list[dict[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v3/direction/driving"
        seen.append(dict(request.url.params))
        # 第二步的起点与第一步的终点重复：应该被去重。
        return _json(
            _driving_response(
                "120.15,30.26;120.16,30.27",
                "120.16,30.27;120.17,30.28",
            )
        )

    itinerary = _itinerary(
        [
            _day(
                1,
                _spot("断桥", lng=120.15, lat=30.26),
                _spot("苏堤", lng=120.16, lat=30.27),
            )
        ]
    )
    payload = await build_map_payload(
        itinerary, amap_key=TEST_KEY, transport=httpx.MockTransport(handler)
    )

    assert payload is not None
    assert len(seen) == 1
    assert seen[0]["origin"] == "120.15,30.26"
    assert seen[0]["destination"] == "120.16,30.27"
    assert seen[0]["key"] == TEST_KEY
    assert payload["route"] == {
        "type": "MultiLineString",
        "coordinates": [[[120.15, 30.26], [120.16, 30.27], [120.17, 30.28]]],
    }


async def test_route_is_not_built_across_days() -> None:
    """不同天之间的点位不连路线：每天只有 1 个点时一个 driving 请求都不发。"""
    itinerary = _itinerary(
        [
            _day(1, _spot("断桥", lng=120.15, lat=30.26)),
            _day(2, _spot("灵隐寺", lng=120.10, lat=30.24)),
            _day(3, _spot("雷峰塔", lng=120.14, lat=30.22)),
        ]
    )
    payload = await build_map_payload(
        itinerary, amap_key=TEST_KEY, transport=_forbidden_transport()
    )

    assert payload is not None
    assert len(payload["points"]) == 3
    assert payload["route"] is None


async def test_route_failure_keeps_points_and_returns_null_route() -> None:
    """路线接口失败 → 仍返回点位，route 为 null，不抛异常。"""
    driving_calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal driving_calls
        driving_calls += 1
        return _json({"status": "0", "info": "UNKNOWN_ERROR", "infocode": "20000"})

    itinerary = _itinerary(
        [
            _day(
                1,
                _spot("断桥", lng=120.15, lat=30.26),
                _spot("苏堤", lng=120.16, lat=30.27),
            )
        ]
    )
    payload = await build_map_payload(
        itinerary, amap_key=TEST_KEY, transport=httpx.MockTransport(handler)
    )

    assert payload is not None
    assert len(payload["points"]) == 2
    assert payload["route"] is None
    assert driving_calls == 1


# ---------------------------------------------------------------------- #
# 数量上限                                                                #
# ---------------------------------------------------------------------- #
async def test_max_points_truncates_in_itinerary_order() -> None:
    """点位按行程顺序截断到 max_points 个。"""
    spots = [
        _spot(f"地点{index}", spot_id=f"spot_{index}", lng=120.1 + index * 0.01, lat=30.2)
        for index in range(1, 6)
    ]
    itinerary = _itinerary([_day(1, *spots)])
    payload = await build_map_payload(
        itinerary,
        amap_key=TEST_KEY,
        max_points=2,
        max_route_segments=0,
        transport=_forbidden_transport(),
    )

    assert payload is not None
    assert [point["id"] for point in payload["points"]] == ["spot_1", "spot_2"]


async def test_max_route_segments_limits_driving_requests() -> None:
    """3 天 × 2 个点 + max_route_segments=1 → 只发 1 次 driving 请求。"""
    driving_calls: list[dict[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v3/direction/driving"
        driving_calls.append(dict(request.url.params))
        return _json(_driving_response("120.10,30.10;120.11,30.11"))

    itinerary = _itinerary(
        [
            _day(1, _spot("D1A", lng=120.10, lat=30.10), _spot("D1B", lng=120.11, lat=30.11)),
            _day(2, _spot("D2A", lng=120.12, lat=30.12), _spot("D2B", lng=120.13, lat=30.13)),
            _day(3, _spot("D3A", lng=120.14, lat=30.14), _spot("D3B", lng=120.15, lat=30.15)),
        ]
    )
    payload = await build_map_payload(
        itinerary,
        amap_key=TEST_KEY,
        max_route_segments=1,
        transport=httpx.MockTransport(handler),
    )

    assert payload is not None
    assert len(payload["points"]) == 6
    assert len(driving_calls) == 1
    assert driving_calls[0]["origin"] == "120.1,30.1"
    assert driving_calls[0]["destination"] == "120.11,30.11"
    assert payload["route"] is not None
    assert payload["route"]["type"] == "MultiLineString"
    assert len(payload["route"]["coordinates"]) == 1


# ---------------------------------------------------------------------- #
# 超时                                                                    #
# ---------------------------------------------------------------------- #
async def test_timeout_during_route_keeps_points_and_skips_route() -> None:
    """路线阶段超时 → 保住已取到的点位、route 为 null、不抛异常。"""

    async def handler(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(0.5)
        return _json(_driving_response("120.15,30.26;120.16,30.27"))

    itinerary = _itinerary(
        [
            _day(
                1,
                _spot("断桥", lng=120.15, lat=30.26),
                _spot("苏堤", lng=120.16, lat=30.27),
            )
        ]
    )
    payload = await build_map_payload(
        itinerary,
        amap_key=TEST_KEY,
        timeout=0.05,
        transport=httpx.MockTransport(handler),
    )

    assert payload is not None
    assert len(payload["points"]) == 2
    assert payload["route"] is None


async def test_tiny_timeout_during_geocode_returns_none_without_raising() -> None:
    """点位阶段就超时 → 返回 None（或已取到的部分），绝不抛异常。"""

    async def handler(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(0.5)
        return _json(_geocode_response())

    itinerary = _itinerary([_day(1, _spot("断桥", address="杭州市西湖区北山街"))])
    payload = await build_map_payload(
        itinerary,
        amap_key=TEST_KEY,
        timeout=0.001,
        transport=httpx.MockTransport(handler),
    )

    assert payload is None or payload["points"] == []


# ---------------------------------------------------------------------- #
# 空输入 / 边界                                                            #
# ---------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "itinerary",
    [
        None,
        {},
        {"days": []},
        {"destination": "杭州", "days": [{"day": 1, "spots": []}]},
        {"destination": "杭州", "days": [{"day": 1}]},
    ],
)
async def test_empty_itinerary_returns_none(itinerary: dict[str, Any] | None) -> None:
    """空行程 / 空 days / 空 spots → None，且不发起任何请求。"""
    payload = await build_map_payload(
        itinerary, amap_key=TEST_KEY, transport=_forbidden_transport()
    )
    assert payload is None


# ---------------------------------------------------------------------- #
# 字段细节                                                                #
# ---------------------------------------------------------------------- #
async def test_description_day_and_source_updated_at_are_preserved() -> None:
    """description 拼接 Day / 时间段 / notes（其次 address），并原样透传 sourceUpdatedAt。"""
    itinerary = _itinerary(
        [
            _day(
                1,
                _spot(
                    "西湖断桥",
                    spot_id="spot_1_1",
                    lng=120.15,
                    lat=30.26,
                    start="09:30",
                    end="11:00",
                    notes="建议早到",
                ),
                _spot(
                    "苏堤",
                    spot_id="spot_1_2",
                    lng=120.16,
                    lat=30.27,
                    address="杭州市西湖区南山路",
                ),
            ),
            _day(2, _spot("灵隐寺", spot_id="spot_2_1", lng=120.10, lat=30.24, start="08:00")),
        ]
    )
    payload = await build_map_payload(
        itinerary,
        amap_key=TEST_KEY,
        max_route_segments=0,
        transport=_forbidden_transport(),
    )

    assert payload is not None
    assert payload["sourceUpdatedAt"] == UPDATED_AT
    points = payload["points"]
    assert points[0]["description"] == "Day 1 · 09:30-11:00 · 建议早到"
    assert points[0]["day"] == 1
    assert points[1]["description"] == "Day 1 · 杭州市西湖区南山路"
    assert points[2]["description"] == "Day 2 · 08:00"
    assert points[2]["day"] == 2

    # 行程没有 updatedAt 时，sourceUpdatedAt 字段仍然存在、值为 None。
    no_updated = _itinerary(
        [_day(1, _spot("断桥", spot_id="spot_1_1", lng=120.15, lat=30.26))],
        updated_at=None,
    )
    payload = await build_map_payload(
        no_updated,
        amap_key=TEST_KEY,
        max_route_segments=0,
        transport=_forbidden_transport(),
    )
    assert payload is not None
    assert payload["sourceUpdatedAt"] is None


async def test_points_without_id_get_generated_ids() -> None:
    """spot 没有 id 时按结果顺序生成 point_1 / point_2。"""
    itinerary = _itinerary(
        [
            _day(
                1,
                _spot("断桥", lng=120.15, lat=30.26),
                _spot("苏堤", lng=120.16, lat=30.27),
            )
        ]
    )
    payload = await build_map_payload(
        itinerary,
        amap_key=TEST_KEY,
        max_route_segments=0,
        transport=_forbidden_transport(),
    )

    assert payload is not None
    assert [point["id"] for point in payload["points"]] == ["point_1", "point_2"]
