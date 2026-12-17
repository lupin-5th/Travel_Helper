r"""高德地图模块（app/Traffic/）的离线测试。

约定（与 backend/tests/conftest.py 一致）：

- 不访问真实网络：所有 HTTP 都用 httpx.MockTransport 伪造；
- Key 用 conftest 的 service_config / empty_config fixture，不读 backend/.env；
- 错误文案断言「不含测试 Key」，保证密钥不会随报错泄露给用户。

运行：cd backend; ..\.venv\Scripts\python.exe -m pytest tests/test_traffic.py -q
"""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
from langchain_core.tools import BaseTool

from app.Traffic import (
    AmapClient,
    TrafficNotConfiguredError,
    TrafficUpstreamError,
    build_traffic_tools,
    resolve_api_key,
)
from app.config import get_settings

TEST_KEY = "test-amap-key-0123456789"
"""与 conftest 的 service_config 里的假 Key 保持一致（仅用于断言脱敏）。"""

def _client(handler: Any) -> AmapClient:
    """用 MockTransport 构造客户端，handler 里断言请求参数。"""
    return AmapClient(TEST_KEY, transport=httpx.MockTransport(handler))


def _json(payload: dict[str, Any]) -> httpx.Response:
    return httpx.Response(200, json=payload)


# ---------------------------------------------------------------------- #
# 固定响应体（字段形态参照高德真实返回，数字是字符串）                    #
# ---------------------------------------------------------------------- #
GEOCODE_RESPONSE: dict[str, Any] = {
    "status": "1",
    "info": "OK",
    "infocode": "10000",
    "count": "1",
    "geocodes": [
        {
            "formatted_address": "浙江省杭州市西湖区西湖风景名胜区",
            "province": "浙江省",
            "city": "杭州市",
            "district": "西湖区",
            "adcode": "330106",
            "citycode": "0571",
            "location": "120.146061,30.253233",
            "level": "兴趣点",
        }
    ],
}

REGEO_RESPONSE: dict[str, Any] = {
    "status": "1",
    "info": "OK",
    "infocode": "10000",
    "regeocode": {
        "formatted_address": "浙江省杭州市西湖区北山街道",
        "addressComponent": {
            "province": "浙江省",
            "city": "杭州市",
            "district": "西湖区",
            "adcode": "330106",
            "citycode": "0571",
        },
    },
}


def _driving_response(step_count: int = 2) -> dict[str, Any]:
    """构造驾车响应；steps 里带 tmcs（路况）和 polyline（不应出现在工具返回里）。"""
    steps: list[dict[str, Any]] = []
    for index in range(step_count):
        step: dict[str, Any] = {
            "instruction": f"第 {index + 1} 步",
            "road": "北山街",
            "distance": "500",
            "duration": "60",
            "polyline": "120.10,30.10;120.20,30.20",
            "action": "直行",
            "assistant_action": "",
        }
        if index == 0:
            step["tmcs"] = [{"status": "畅通", "distance": "500", "speed": "40"}]
        steps.append(step)
    return {
        "status": "1",
        "info": "OK",
        "infocode": "10000",
        "count": "1",
        "route": {
            "origin": "120.146,30.253",
            "destination": "120.2,30.29",
            "paths": [
                {
                    "distance": "8387",
                    "duration": "353",
                    "tolls": "0",
                    "toll_distance": "0",
                    "taxi_cost": "12.0",
                    "traffic_lights": [
                        {"lng": "120.16", "lat": "30.26"},
                        {"lng": "120.17", "lat": "30.27"},
                    ],
                    "steps": steps,
                }
            ],
        },
    }


DRIVING_RESPONSE: dict[str, Any] = _driving_response(2)

WALKING_RESPONSE: dict[str, Any] = {
    "status": "1",
    "info": "OK",
    "infocode": "10000",
    "route": {
        "paths": [
            {
                "distance": "1200",
                "duration": "600",
                "steps": [
                    {
                        "instruction": "沿北山街向东步行",
                        "road": "北山街",
                        "distance": "600",
                        "duration": "300",
                        "polyline": "120.1,30.1;120.2,30.2",
                    },
                    {
                        "instruction": "继续向东步行",
                        "road": "",
                        "distance": "600",
                        "duration": "300",
                        "polyline": "120.2,30.2;120.3,30.3",
                    },
                ],
            }
        ]
    },
}

TRANSIT_RESPONSE: dict[str, Any] = {
    "status": "1",
    "info": "OK",
    "infocode": "10000",
    "route": {
        "origin": "120.15,30.26",
        "destination": "120.2,30.29",
        "transits": [
            {
                "cost": "2.0",
                "duration": "3600",
                "walking_distance": "500",
                "segments": [
                    {
                        "walking": {
                            "origin": "120.15,30.26",
                            "destination": "120.152,30.262",
                            "distance": "300",
                            "duration": "240",
                            "steps": [],
                        }
                    },
                    {
                        "bus": {
                            "buslines": [
                                {
                                    "name": "3路",
                                    "type": "普通公交",
                                    "departure_stop": {"name": "西湖站", "location": "120.152,30.262"},
                                    "arrival_stop": {"name": "武林门站", "location": "120.17,30.27"},
                                    "via_num": "5",
                                    "distance": "4000",
                                    "duration": "1800",
                                    "polyline": "120.152,30.262;120.17,30.27",
                                }
                            ]
                        }
                    },
                    {
                        "walking": {
                            "origin": "120.17,30.27",
                            "destination": "120.2,30.29",
                            "distance": "200",
                            "duration": "160",
                            "steps": [],
                        }
                    },
                ],
            }
        ],
    },
}

BICYCLING_RESPONSE: dict[str, Any] = {
    "errcode": 0,
    "errmsg": "OK",
    "data": {
        "origin": "120.146,30.253",
        "destination": "120.2,30.29",
        "paths": [
            {
                "distance": "3000",
                "duration": "900",
                "steps": [
                    {
                        "instruction": "沿文三路骑行",
                        "road": "文三路",
                        "distance": "1500",
                        "duration": "450",
                        "polyline": "120.1,30.1;120.2,30.2",
                    }
                ],
            }
        ],
    },
}


# ---------------------------------------------------------------------- #
# geocode / regeo                                                         #
# ---------------------------------------------------------------------- #
async def test_geocode_success_parses_fields() -> None:
    seen: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v3/geocode/geo"
        seen["key"] = request.url.params["key"]
        seen["address"] = request.url.params["address"]
        return _json(GEOCODE_RESPONSE)

    results = await _client(handler).geocode("杭州西湖风景名胜区")

    assert seen == {"key": TEST_KEY, "address": "杭州西湖风景名胜区"}
    assert len(results) == 1
    result = results[0]
    assert result.formatted_address == "浙江省杭州市西湖区西湖风景名胜区"
    assert result.lng == pytest.approx(120.146061)
    assert result.lat == pytest.approx(30.253233)
    assert isinstance(result.lng, float)
    assert result.city == "杭州市"
    assert result.citycode == "0571"
    assert result.adcode == "330106"
    assert result.location == "120.146061,30.253233"


async def test_geocode_passes_city_filter() -> None:
    seen: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["city"] = request.url.params["city"]
        return _json(GEOCODE_RESPONSE)

    await _client(handler).geocode("西湖", city="杭州")
    assert seen["city"] == "杭州"


async def test_geocode_without_result_raises_readable_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return _json(
            {"status": "1", "info": "OK", "infocode": "10000", "count": "0", "geocodes": []}
        )

    with pytest.raises(TrafficUpstreamError) as excinfo:
        await _client(handler).geocode("火星基地一号")
    message = str(excinfo.value)
    assert "没有找到" in message
    assert "火星基地一号" in message


async def test_invalid_user_key_maps_to_chinese_message_and_redacts_key() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return _json({"status": "0", "info": "INVALID_USER_KEY", "infocode": "10001"})

    with pytest.raises(TrafficUpstreamError) as excinfo:
        await _client(handler).geocode("杭州西湖")

    message = str(excinfo.value)
    assert "Key" in message
    assert "无效" in message or "过期" in message
    assert TEST_KEY not in message


async def test_unknown_infocode_includes_upstream_info() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return _json({"status": "0", "info": "SOME_WEIRD_ERROR", "infocode": "99999"})

    with pytest.raises(TrafficUpstreamError) as excinfo:
        await _client(handler).geocode("杭州西湖")

    message = str(excinfo.value)
    assert "SOME_WEIRD_ERROR" in message
    assert "99999" in message


async def test_regeo_parses_city_and_citycode() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v3/geocode/regeo"
        assert request.url.params["location"] == "120.15,30.26"
        return _json(REGEO_RESPONSE)

    result = await _client(handler).regeo("120.15,30.26")
    assert result.city == "杭州市"
    assert result.citycode == "0571"
    assert result.district == "西湖区"
    assert result.formatted_address.startswith("浙江省杭州市")


# ---------------------------------------------------------------------- #
# 驾车 / 步行 / 公交 / 骑行                                                #
# ---------------------------------------------------------------------- #
async def test_driving_route_parses_distance_duration_steps_and_traffic() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v3/direction/driving"
        assert request.url.params["key"] == TEST_KEY
        assert request.url.params["origin"] == "120.146,30.253"
        assert request.url.params["destination"] == "120.2,30.29"
        assert request.url.params["extensions"] == "all"
        assert request.url.params["strategy"] == "0"
        return _json(DRIVING_RESPONSE)

    plan = await _client(handler).route("120.146,30.253", "120.2,30.29")

    assert plan.mode == "driving"
    assert plan.distance_m == 8387
    assert plan.duration_s == 353
    assert plan.duration_text == "5分53秒"
    assert plan.taxi_cost_yuan == pytest.approx(12.0)
    assert plan.tolls_yuan == pytest.approx(0.0)
    assert plan.traffic_lights == 2
    assert len(plan.steps) == 2
    assert plan.steps[0].instruction == "第 1 步"
    assert plan.steps[0].road == "北山街"
    assert plan.steps[0].distance_m == 500
    assert plan.steps[0].duration_s == 60
    assert plan.steps[0].traffic_status == "畅通"
    assert plan.steps[1].traffic_status is None
    assert plan.steps_truncated is False


async def test_driving_steps_are_truncated_to_20() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return _json(_driving_response(25))

    plan = await _client(handler).route("120.146,30.253", "120.2,30.29")
    assert len(plan.steps) == 20
    assert plan.steps_truncated is True


async def test_walking_route_uses_walking_endpoint() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v3/direction/walking"
        assert "extensions" not in request.url.params
        assert "strategy" not in request.url.params
        return _json(WALKING_RESPONSE)

    plan = await _client(handler).route("120.146,30.253", "120.2,30.29", mode="walking")

    assert plan.mode == "walking"
    assert plan.distance_m == 1200
    assert plan.duration_text == "10分0秒"
    assert len(plan.steps) == 2
    assert plan.steps[1].road == ""
    assert plan.taxi_cost_yuan is None


async def test_transit_route_derives_citycode_from_regeo() -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if request.url.path == "/v3/geocode/regeo":
            assert request.url.params["location"] == "120.15,30.26"
            return _json(REGEO_RESPONSE)
        assert request.url.path == "/v3/direction/transit/integrated"
        assert request.url.params["origin"] == "120.15,30.26"
        assert request.url.params["destination"] == "120.2,30.29"
        assert request.url.params["city"] == "0571"
        assert request.url.params["cityd"] == "0571"
        assert request.url.params["strategy"] == "0"
        return _json(TRANSIT_RESPONSE)

    plan = await _client(handler).route("120.15,30.26", "120.2,30.29", mode="transit")

    assert calls == ["/v3/geocode/regeo", "/v3/direction/transit/integrated"]
    assert plan.mode == "transit"
    assert plan.duration_s == 3600
    assert plan.duration_text == "1小时0分0秒"
    assert len(plan.transits) == 1
    transit = plan.transits[0]
    assert transit.cost_yuan == pytest.approx(2.0)
    assert transit.walking_distance_m == 500
    assert [step.type for step in transit.steps] == ["walk", "bus", "walk"]
    assert transit.steps[0].instruction == "步行 300 米"
    assert transit.steps[1].instruction == "乘坐 3路（西湖站 → 武林门站，5站）"


async def test_transit_keeps_at_most_three_plans() -> None:
    response = json.loads(json.dumps(TRANSIT_RESPONSE))
    response["route"]["transits"] = response["route"]["transits"] * 5

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v3/geocode/regeo":
            return _json(REGEO_RESPONSE)
        return _json(response)

    plan = await _client(handler).route("120.15,30.26", "120.2,30.29", mode="transit")
    assert len(plan.transits) == 3


async def test_bicycling_route_uses_v4_endpoint() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v4/direction/bicycling"
        assert request.url.params["origin"] == "120.146,30.253"
        assert request.url.params["destination"] == "120.2,30.29"
        return _json(BICYCLING_RESPONSE)

    plan = await _client(handler).route("120.146,30.253", "120.2,30.29", mode="bicycling")

    assert plan.mode == "bicycling"
    assert plan.distance_m == 3000
    assert plan.duration_text == "15分0秒"
    assert len(plan.steps) == 1
    assert plan.steps[0].instruction == "沿文三路骑行"
    assert plan.steps[0].traffic_status is None
    assert plan.taxi_cost_yuan is None


async def test_bicycling_v4_errcode_maps_to_readable_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return _json({"errcode": 20000, "errmsg": "INVALID_PARAMS"})

    with pytest.raises(TrafficUpstreamError) as excinfo:
        await _client(handler).route("120.146,30.253", "120.2,30.29", mode="bicycling")
    assert "参数错误" in str(excinfo.value)


async def test_route_without_paths_raises_route_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return _json(
            {"status": "1", "info": "OK", "infocode": "10000", "route": {"paths": []}}
        )

    with pytest.raises(TrafficUpstreamError) as excinfo:
        await _client(handler).route("120.146,30.253", "120.2,30.29")
    message = str(excinfo.value)
    assert "未能规划出" in message
    assert "驾车" in message


# ---------------------------------------------------------------------- #
# 地址 / 坐标解析                                                          #
# ---------------------------------------------------------------------- #
async def test_route_geocodes_addresses_before_planning() -> None:
    coordinates = {"杭州西湖": "120.146,30.253", "杭州东站": "120.212,30.291"}
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v3/geocode/geo":
            address = request.url.params["address"]
            calls.append(f"geocode:{address}")
            payload = json.loads(json.dumps(GEOCODE_RESPONSE))
            payload["geocodes"][0]["location"] = coordinates[address]
            return _json(payload)
        calls.append("driving")
        assert request.url.params["origin"] == "120.146,30.253"
        assert request.url.params["destination"] == "120.212,30.291"
        return _json(DRIVING_RESPONSE)

    plan = await _client(handler).route("杭州西湖", "杭州东站")

    assert calls == ["geocode:杭州西湖", "geocode:杭州东站", "driving"]
    assert plan.origin_lng == pytest.approx(120.146)
    assert plan.destination_lat == pytest.approx(30.291)


async def test_route_coordinate_inputs_skip_geocode() -> None:
    paths: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        paths.append(request.url.path)
        # 坐标输入必须原样转发坐标字符串（不能退化成地址、也不能丢精度）
        assert request.url.params["origin"] == "120.146061,30.253233"
        return _json(DRIVING_RESPONSE)

    plan = await _client(handler).route("120.146061,30.253233", "120.2,30.29")

    assert paths == ["/v3/direction/driving"]
    assert plan.origin_lng == pytest.approx(120.146061)
    assert plan.destination_lng == pytest.approx(120.2)


async def test_out_of_range_coordinate_is_treated_as_address() -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v3/geocode/geo":
            calls.append("geocode")
            assert request.url.params["address"] == "500,500"
            payload = json.loads(json.dumps(GEOCODE_RESPONSE))
            payload["geocodes"][0]["location"] = "100.0,30.0"
            return _json(payload)
        calls.append("driving")
        assert request.url.params["origin"] == "100.0,30.0"
        return _json(DRIVING_RESPONSE)

    plan = await _client(handler).route("500,500", "120.2,30.29")
    assert calls == ["geocode", "driving"]
    assert plan.origin_lng == pytest.approx(100.0)


# ---------------------------------------------------------------------- #
# 网络 / HTTP 层错误                                                      #
# ---------------------------------------------------------------------- #
async def test_connect_error_translated_to_readable_message() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    with pytest.raises(TrafficUpstreamError) as excinfo:
        await _client(handler).geocode("杭州西湖")
    assert "无法连接高德服务" in str(excinfo.value)


async def test_timeout_translated_to_readable_message() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timeout")

    with pytest.raises(TrafficUpstreamError) as excinfo:
        await _client(handler).geocode("杭州西湖")
    assert "超时" in str(excinfo.value)


async def test_http_500_redacts_key_from_body() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text=f"upstream internal error key={TEST_KEY}")

    with pytest.raises(TrafficUpstreamError) as excinfo:
        await _client(handler).geocode("杭州西湖")

    message = str(excinfo.value)
    assert "HTTP 500" in message
    assert TEST_KEY not in message
    assert "***" in message


async def test_non_json_body_raises_readable_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="<html>bad gateway</html>")

    with pytest.raises(TrafficUpstreamError) as excinfo:
        await _client(handler).geocode("杭州西湖")
    assert "不是合法 JSON" in str(excinfo.value)


# ---------------------------------------------------------------------- #
# Key 解析 / 工具工厂                                                      #
# ---------------------------------------------------------------------- #
def test_resolve_api_key_prefers_request_config(
    monkeypatch: pytest.MonkeyPatch, service_config: Any
) -> None:
    monkeypatch.setenv("AMAP_API_KEY", "env-amap-key-9876543210")
    get_settings.cache_clear()

    assert resolve_api_key(service_config) == TEST_KEY
    assert resolve_api_key(None) == "env-amap-key-9876543210"


def test_resolve_api_key_missing_raises(empty_config: Any) -> None:
    with pytest.raises(TrafficNotConfiguredError) as excinfo:
        resolve_api_key(empty_config)

    message = str(excinfo.value)
    assert "设置页" in message
    assert "AMAP_API_KEY" in message
    assert "Key" in message


def test_build_traffic_tools_without_key_returns_empty(empty_config: Any) -> None:
    assert build_traffic_tools(empty_config) == []


def test_build_traffic_tools_with_key_returns_two_tools(service_config: Any) -> None:
    tools = build_traffic_tools(service_config)
    assert len(tools) == 2
    assert [tool.name for tool in tools] == ["amap_geocode", "amap_route"]
    assert all(isinstance(tool, BaseTool) for tool in tools)


# ---------------------------------------------------------------------- #
# 工具层（模型真正调用的入口）                                             #
# ---------------------------------------------------------------------- #
async def test_geocode_tool_returns_ok_true(service_config: Any) -> None:
    transport = httpx.MockTransport(lambda request: _json(GEOCODE_RESPONSE))
    geocode_tool = build_traffic_tools(service_config, transport=transport)[0]

    payload = json.loads(await geocode_tool.ainvoke({"address": "杭州西湖风景名胜区"}))

    assert payload["ok"] is True
    assert payload["query"] == "杭州西湖风景名胜区"
    assert payload["count"] == 1
    assert payload["results"][0]["lng"] == pytest.approx(120.146061)
    assert payload["results"][0]["city"] == "杭州市"
    assert set(payload["results"][0]) == {
        "formatted_address",
        "location",
        "lng",
        "lat",
        "province",
        "city",
        "district",
        "adcode",
        "citycode",
        "level",
    }


async def test_geocode_tool_returns_ok_false_without_leaking_key(service_config: Any) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return _json({"status": "0", "info": "INVALID_USER_KEY", "infocode": "10001"})

    transport = httpx.MockTransport(handler)
    geocode_tool = build_traffic_tools(service_config, transport=transport)[0]

    raw = await geocode_tool.ainvoke({"address": "杭州西湖"})
    payload = json.loads(raw)

    assert payload["ok"] is False
    assert "Key" in payload["error"]
    assert TEST_KEY not in raw


async def test_route_tool_transit_output(service_config: Any) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v3/geocode/regeo":
            return _json(REGEO_RESPONSE)
        return _json(TRANSIT_RESPONSE)

    transport = httpx.MockTransport(handler)
    route_tool = build_traffic_tools(service_config, transport=transport)[1]

    raw = await route_tool.ainvoke(
        {"origin": "120.15,30.26", "destination": "120.2,30.29", "mode": "transit"}
    )
    payload = json.loads(raw)

    assert payload["ok"] is True
    assert payload["mode"] == "transit"
    assert payload["origin"] == {"input": "120.15,30.26", "lng": 120.15, "lat": 30.26}
    assert payload["steps"] == []
    assert payload["transits"][0]["duration_s"] == 3600
    assert payload["transits"][0]["steps"][0] == {"type": "walk", "instruction": "步行 300 米"}
    assert "polyline" not in raw


async def test_route_tool_upstream_failure_returns_ok_false(service_config: Any) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    transport = httpx.MockTransport(handler)
    route_tool = build_traffic_tools(service_config, transport=transport)[1]

    raw = await route_tool.ainvoke({"origin": "杭州西湖", "destination": "杭州东站"})
    payload = json.loads(raw)

    assert payload["ok"] is False
    assert "无法连接高德服务" in payload["error"]
    assert TEST_KEY not in raw
