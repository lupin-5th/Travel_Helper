"""心知天气模块测试。

全部离线：用 httpx.MockTransport 伪造心知天气响应，不访问真实网络。

运行（在 backend/ 目录下）：

    ..\\.venv\\Scripts\\python.exe -m pytest tests\\test_weather.py -q
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import httpx
import pytest

from app.config import get_settings
from app.Weather import (
    SeniverseClient,
    WeatherError,
    WeatherNotConfiguredError,
    WeatherUpstreamError,
    build_weather_tools,
    resolve_api_key,
)
from app.Weather.client import clamp_days, normalize_location

TEST_KEY = "test-xinzhi-key-0123456789"
"""与 conftest.service_config 里的假 Key 一致。"""

NOW_PATH = "/v3/weather/now.json"
DAILY_PATH = "/v3/weather/daily.json"
LIFE_PATH = "/v3/life/suggestion.json"


# --------------------------------------------------------------------------- #
# 伪造响应 / 辅助函数                                                         #
# --------------------------------------------------------------------------- #


def _location() -> dict[str, str]:
    """上游 results[].location 的最小合法结构。"""
    return {
        "id": "WM6N2PTX3NDD",
        "name": "杭州",
        "country": "中国",
        "path": "杭州,浙江,中国",
        "timezone": "Asia/Shanghai",
        "timezone_offset": "+08:00",
    }


def _now_result(now: dict[str, Any] | None = None) -> dict[str, Any]:
    """实况接口的完整响应；now 省略时返回「会员版」全字段。"""
    if now is None:
        now = {
            "text": "多云",
            "code": "4",
            "temperature": "14",
            "feels_like": "14",
            "pressure": "1018",
            "humidity": "76",
            "visibility": "16.09",
            "wind_direction": "西北",
            "wind_direction_degree": "340",
            "wind_speed": "8.05",
            "wind_scale": "2",
            "clouds": "90",
            "dew_point": "-12",
        }
    return {
        "results": [
            {
                "location": _location(),
                "now": now,
                "last_update": "2026-12-08T21:00:00+08:00",
            }
        ]
    }


def _daily_result(days: int = 3) -> dict[str, Any]:
    """逐日预报响应，默认 3 天。"""
    return {
        "results": [
            {
                "location": _location(),
                "daily": [
                    {
                        "date": f"2026-12-{9 + index:02d}",
                        "text_day": "多云",
                        "code_day": "4",
                        "text_night": "晴",
                        "code_night": "0",
                        "high": "26",
                        "low": "17",
                        "precip": "0",
                        "wind_direction": "",
                        "wind_direction_degree": "255",
                        "wind_speed": "9.66",
                        "wind_scale": "",
                        "rainfall": "0.0",
                        "humidity": "76",
                    }
                    for index in range(days)
                ],
                "last_update": "2026-12-08T18:00:00+08:00",
            }
        ]
    }


def _life_result() -> dict[str, Any]:
    """生活指数响应：suggestion 是 dict，免费版只有 brief。"""
    return {
        "results": [
            {
                "location": _location(),
                "suggestion": {
                    "dressing": {"brief": "较冷", "details": "建议着厚外套加毛衣等服装。"},
                    "uv": {"brief": "最弱"},
                    "travel": {"brief": "适宜"},
                    "flu": {"brief": "较易发"},
                    "sport": {"brief": "较适宜"},
                    "car_washing": {"brief": "不宜"},
                },
                "last_update": "2026-12-08T20:00:00+08:00",
            }
        ]
    }


def _router(
    routes: dict[str, Any],
    seen: list[httpx.Request] | None = None,
) -> Callable[[httpx.Request], httpx.Response]:
    """按 URL path 返回预置响应；值是 Exception 时直接抛出，模拟网络异常。"""

    def handler(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        payload = routes[request.url.path]
        if isinstance(payload, Exception):
            raise payload
        if isinstance(payload, httpx.Response):
            return payload
        return httpx.Response(200, json=payload)

    return handler


def _tool(tools: list[Any], name: str) -> Any:
    """按工具名从工厂结果里取工具。"""
    return next(item for item in tools if item.name == name)


# --------------------------------------------------------------------------- #
# 客户端：实况天气                                                            #
# --------------------------------------------------------------------------- #


async def test_now_parses_full_response() -> None:
    seen: list[httpx.Request] = []
    transport = httpx.MockTransport(_router({NOW_PATH: _now_result()}, seen))
    client = SeniverseClient(TEST_KEY, transport=transport)

    weather = await client.now("杭州")

    assert weather.location.name == "杭州"
    assert weather.location.path == "杭州,浙江,中国"
    assert weather.location.timezone == "Asia/Shanghai"
    assert weather.now.text == "多云"
    assert weather.now.code == "4"
    assert weather.now.temperature_c == 14.0
    assert weather.now.feels_like_c == 14.0
    assert weather.now.humidity == 76
    assert weather.now.pressure_hpa == 1018.0
    assert weather.now.visibility_km == pytest.approx(16.09)
    assert weather.now.wind_speed_kmh == pytest.approx(8.05)
    assert weather.now.wind_direction == "西北"
    assert weather.last_update == "2026-12-08T21:00:00+08:00"

    request = seen[0]
    assert request.url.path == NOW_PATH
    assert request.url.params["key"] == TEST_KEY
    assert request.url.params["location"] == "杭州"
    assert request.url.params["language"] == "zh-Hans"
    assert request.url.params["unit"] == "c"


async def test_now_supports_legacy_temp_field() -> None:
    transport = httpx.MockTransport(
        _router({NOW_PATH: _now_result(now={"text": "晴", "code": "0", "temp": "9"})})
    )
    weather = await SeniverseClient(TEST_KEY, transport=transport).now("杭州")

    assert weather.now.temperature_c == 9.0
    assert weather.now.feels_like_c is None


async def test_now_free_tier_minimal_fields_are_null() -> None:
    """免费版只返回 text / code / temperature，其余字段必须是 None 而不是 0。"""
    transport = httpx.MockTransport(
        _router({NOW_PATH: _now_result(now={"text": "多云", "code": "4", "temperature": "14"})})
    )
    weather = await SeniverseClient(TEST_KEY, transport=transport).now("杭州")

    assert weather.now.text == "多云"
    assert weather.now.temperature_c == 14.0
    assert weather.now.feels_like_c is None
    assert weather.now.humidity is None
    assert weather.now.wind_direction is None
    assert weather.now.wind_speed_kmh is None
    assert weather.now.wind_scale is None
    assert weather.now.pressure_hpa is None
    assert weather.now.visibility_km is None


# --------------------------------------------------------------------------- #
# 客户端：逐日预报                                                            #
# --------------------------------------------------------------------------- #


async def test_daily_parses_three_days() -> None:
    seen: list[httpx.Request] = []
    transport = httpx.MockTransport(_router({DAILY_PATH: _daily_result(3)}, seen))

    forecast = await SeniverseClient(TEST_KEY, transport=transport).daily("杭州", days=3)

    assert len(forecast.daily) == 3
    first = forecast.daily[0]
    assert first.date == "2026-12-09"
    assert first.text_day == "多云"
    assert first.text_night == "晴"
    assert first.high_c == 26.0
    assert first.low_c == 17.0
    assert first.precip_pct == 0
    assert first.humidity == 76
    assert first.wind_direction == ""
    assert first.wind_scale == ""
    assert first.wind_speed_kmh == pytest.approx(9.66)
    assert forecast.daily[2].date == "2026-12-11"
    assert forecast.last_update == "2026-12-08T18:00:00+08:00"

    params = seen[0].url.params
    assert params["location"] == "杭州"
    assert params["days"] == "3"
    assert params["start"] == "0"
    assert params["unit"] == "c"
    assert params["language"] == "zh-Hans"


@pytest.mark.parametrize(("requested", "expected"), [(0, 1), (1, 1), (2, 2), (9, 3)])
async def test_tool_clamps_days(service_config: Any, requested: int, expected: int) -> None:
    """工具把天数夹到 1~3，并断言真正发给上游的 days 参数。"""
    seen: list[httpx.Request] = []
    routes = {NOW_PATH: _now_result(), DAILY_PATH: _daily_result()}
    tools = build_weather_tools(service_config, transport=httpx.MockTransport(_router(routes, seen)))

    payload = json.loads(await _tool(tools, "xinzhi_weather").ainvoke({"location": "杭州", "days": requested}))

    assert payload["ok"] is True
    assert payload["days"] == expected
    daily_requests = [request for request in seen if request.url.path == DAILY_PATH]
    assert len(daily_requests) == 1
    assert daily_requests[0].url.params["days"] == str(expected)
    assert len(payload["daily"]) == 3


# --------------------------------------------------------------------------- #
# 客户端：生活指数                                                            #
# --------------------------------------------------------------------------- #


async def test_life_suggestion_dict_is_parsed(service_config: Any) -> None:
    seen: list[httpx.Request] = []
    transport = httpx.MockTransport(_router({LIFE_PATH: _life_result()}, seen))

    suggestion = await SeniverseClient(TEST_KEY, transport=transport).life_suggestion("杭州")

    assert set(suggestion.suggestion) == {"dressing", "uv", "travel", "flu", "sport", "car_washing"}
    assert suggestion.suggestion["dressing"].brief == "较冷"
    assert suggestion.suggestion["dressing"].details == "建议着厚外套加毛衣等服装。"
    assert suggestion.suggestion["uv"].details is None
    assert suggestion.last_update == "2026-12-08T20:00:00+08:00"
    assert seen[0].url.params["language"] == "zh-Hans"


async def test_life_index_tool_maps_type_names_in_fixed_order(service_config: Any) -> None:
    transport = httpx.MockTransport(_router({LIFE_PATH: _life_result()}))
    tools = build_weather_tools(service_config, transport=transport)

    payload = json.loads(await _tool(tools, "xinzhi_life_index").ainvoke({"location": "杭州"}))

    assert payload["ok"] is True
    assert payload["location"] == {"name": "杭州", "path": "杭州,浙江,中国", "timezone": "Asia/Shanghai"}
    assert [item["type"] for item in payload["indices"]] == [
        "car_washing",
        "dressing",
        "flu",
        "sport",
        "travel",
        "uv",
    ]
    assert [item["name"] for item in payload["indices"]] == ["洗车", "穿衣", "感冒", "运动", "旅游", "紫外线"]
    assert payload["indices"][1]["brief"] == "较冷"
    assert payload["indices"][1]["details"] == "建议着厚外套加毛衣等服装。"
    assert payload["indices"][5]["details"] is None
    assert payload["updated_at"] == "2026-12-08T20:00:00+08:00"


async def test_life_index_keeps_unknown_type(service_config: Any) -> None:
    result = _life_result()
    result["results"][0]["suggestion"]["alien"] = {"brief": "未知指数"}
    transport = httpx.MockTransport(_router({LIFE_PATH: result}))
    tools = build_weather_tools(service_config, transport=transport)

    payload = json.loads(await _tool(tools, "xinzhi_life_index").ainvoke({"location": "杭州"}))

    assert payload["indices"][-1] == {
        "type": "alien",
        "name": "alien",
        "brief": "未知指数",
        "details": None,
    }


# --------------------------------------------------------------------------- #
# 客户端：错误处理                                                            #
# --------------------------------------------------------------------------- #


async def test_empty_results_raises_readable_error() -> None:
    transport = httpx.MockTransport(_router({NOW_PATH: {"results": []}}))

    with pytest.raises(WeatherUpstreamError) as excinfo:
        await SeniverseClient(TEST_KEY, transport=transport).now("杭州")

    message = str(excinfo.value)
    assert "没有返回" in message
    assert "杭州" in message
    assert "换一个城市名" in message


async def test_ap010003_mentions_key_and_redacts_secret() -> None:
    body = {"status": f"invalid key {TEST_KEY}", "status_code": "AP010003"}
    transport = httpx.MockTransport(_router({NOW_PATH: httpx.Response(403, json=body)}))

    with pytest.raises(WeatherUpstreamError) as excinfo:
        await SeniverseClient(TEST_KEY, transport=transport).now("杭州")

    message = str(excinfo.value)
    assert "Key" in message
    assert TEST_KEY not in message


async def test_ap010010_suggests_another_city() -> None:
    body = {"status": "The location can not be found.", "status_code": "AP010010"}
    transport = httpx.MockTransport(_router({NOW_PATH: httpx.Response(404, json=body)}))

    with pytest.raises(WeatherUpstreamError) as excinfo:
        await SeniverseClient(TEST_KEY, transport=transport).now("不存在的城市")

    message = str(excinfo.value)
    assert "换一个城市" in message
    assert TEST_KEY not in message


async def test_http_500_without_status_code_mentions_http_code() -> None:
    transport = httpx.MockTransport(
        _router({NOW_PATH: httpx.Response(500, text="Internal Server Error")})
    )

    with pytest.raises(WeatherUpstreamError) as excinfo:
        await SeniverseClient(TEST_KEY, transport=transport).now("杭州")

    message = str(excinfo.value)
    assert "HTTP 500" in message
    assert "Internal Server Error" in message
    assert TEST_KEY not in message


async def test_unknown_status_code_shows_status_text_and_code() -> None:
    body = {"status": "Weird upstream failure", "status_code": "AP999999"}
    transport = httpx.MockTransport(_router({NOW_PATH: httpx.Response(500, json=body)}))

    with pytest.raises(WeatherUpstreamError) as excinfo:
        await SeniverseClient(TEST_KEY, transport=transport).now("杭州")

    message = str(excinfo.value)
    assert "Weird upstream failure" in message
    assert "AP999999" in message


async def test_connect_error_raises_upstream_error() -> None:
    transport = httpx.MockTransport(
        _router({NOW_PATH: httpx.ConnectError("connection refused")})
    )

    with pytest.raises(WeatherUpstreamError) as excinfo:
        await SeniverseClient(TEST_KEY, transport=transport).now("杭州")

    message = str(excinfo.value)
    assert "无法连接" in message
    assert "检查网络" in message


async def test_read_timeout_raises_timeout_message() -> None:
    transport = httpx.MockTransport(_router({NOW_PATH: httpx.ReadTimeout("read timed out")}))

    with pytest.raises(WeatherUpstreamError) as excinfo:
        await SeniverseClient(TEST_KEY, transport=transport).now("杭州")

    assert "超时" in str(excinfo.value)


async def test_custom_base_url_is_used() -> None:
    seen: list[httpx.Request] = []
    transport = httpx.MockTransport(_router({NOW_PATH: _now_result()}, seen))
    client = SeniverseClient(TEST_KEY, base_url="https://weather.example.test/", transport=transport)

    await client.now("杭州")

    assert seen[0].url.host == "weather.example.test"
    assert seen[0].url.path == NOW_PATH


# --------------------------------------------------------------------------- #
# location 归一化 / 天数夹取                                                  #
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("杭州", "杭州"),
        ("beijing", "beijing"),
        ("120.15,30.26", "30.26:120.15"),
        ("30.26,120.15", "30.26:120.15"),
        ("30.26:120.15", "30.26:120.15"),
        ("30.26，120.15", "30.26:120.15"),
        (" 30.26 : 120.15 ", "30.26:120.15"),
        ("", ""),
    ],
)
def test_normalize_location(value: str, expected: str) -> None:
    assert normalize_location(value) == expected


@pytest.mark.parametrize(("value", "expected"), [(0, 1), (1, 1), (2, 2), (3, 3), (9, 3)])
def test_clamp_days(value: int, expected: int) -> None:
    assert clamp_days(value) == expected


# --------------------------------------------------------------------------- #
# Key 解析 / 工具工厂                                                         #
# --------------------------------------------------------------------------- #


def test_resolve_api_key_request_config_wins(
    service_config: Any,
    empty_config: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """请求配置 > backend/.env（这里用环境变量模拟）。"""
    monkeypatch.setenv("XINZHI_API_KEY", "env-xinzhi-key-9876543210")
    get_settings.cache_clear()

    assert resolve_api_key(service_config) == TEST_KEY
    assert resolve_api_key(empty_config) == "env-xinzhi-key-9876543210"
    assert resolve_api_key(None) == "env-xinzhi-key-9876543210"


def test_resolve_api_key_missing_raises(empty_config: Any) -> None:
    with pytest.raises(WeatherNotConfiguredError) as excinfo:
        resolve_api_key(empty_config)
    assert "未配置心知天气 API Key" in str(excinfo.value)

    with pytest.raises(WeatherNotConfiguredError) as excinfo_none:
        resolve_api_key(None)
    assert "XINZHI_API_KEY" in str(excinfo_none.value)


def test_build_weather_tools_returns_empty_without_key(empty_config: Any) -> None:
    assert build_weather_tools(empty_config) == []
    assert build_weather_tools(None) == []


def test_build_weather_tools_returns_two_tools(service_config: Any) -> None:
    tools = build_weather_tools(service_config)
    assert [item.name for item in tools] == ["xinzhi_weather", "xinzhi_life_index"]


def test_exception_hierarchy() -> None:
    assert issubclass(WeatherNotConfiguredError, WeatherError)
    assert issubclass(WeatherUpstreamError, WeatherError)
    assert issubclass(WeatherError, Exception)


def test_client_rejects_empty_key(empty_config: Any) -> None:
    with pytest.raises(WeatherNotConfiguredError):
        SeniverseClient("")


# --------------------------------------------------------------------------- #
# 工具端到端（成功 / 失败 / 空地点）                                          #
# --------------------------------------------------------------------------- #


async def test_weather_tool_success(service_config: Any) -> None:
    routes = {NOW_PATH: _now_result(), DAILY_PATH: _daily_result()}
    tools = build_weather_tools(service_config, transport=httpx.MockTransport(_router(routes)))

    payload = json.loads(await _tool(tools, "xinzhi_weather").ainvoke({"location": "杭州"}))

    assert payload["ok"] is True
    assert payload["location"] == {"name": "杭州", "path": "杭州,浙江,中国", "timezone": "Asia/Shanghai"}
    assert payload["now"]["text"] == "多云"
    assert payload["now"]["code"] == "4"
    assert payload["now"]["temperature_c"] == 14.0
    assert payload["now"]["feels_like_c"] == 14.0
    assert payload["now"]["humidity"] == 76
    assert payload["now"]["pressure_hpa"] == 1018.0
    assert payload["now"]["updated_at"] == "2026-12-08T21:00:00+08:00"
    assert payload["daily"][0]["date"] == "2026-12-09"
    assert payload["daily"][0]["high_c"] == 26.0
    assert payload["daily"][0]["low_c"] == 17.0
    assert payload["days"] == 3
    assert payload["updated_at"] == "2026-12-08T21:00:00+08:00"


async def test_weather_tool_upstream_failure_returns_ok_false(service_config: Any) -> None:
    routes = {
        NOW_PATH: httpx.Response(
            403,
            json={"status": f"bad key {TEST_KEY}", "status_code": "AP010003"},
        ),
        DAILY_PATH: _daily_result(),
    }
    tools = build_weather_tools(service_config, transport=httpx.MockTransport(_router(routes)))

    raw = await _tool(tools, "xinzhi_weather").ainvoke({"location": "杭州"})
    payload = json.loads(raw)

    assert payload["ok"] is False
    assert "Key" in payload["error"]
    assert TEST_KEY not in raw


async def test_life_tool_upstream_failure_returns_ok_false(service_config: Any) -> None:
    routes = {
        LIFE_PATH: httpx.Response(500, json={"status": "server error", "status_code": "AP100001"})
    }
    tools = build_weather_tools(service_config, transport=httpx.MockTransport(_router(routes)))

    raw = await _tool(tools, "xinzhi_life_index").ainvoke({"location": "杭州"})
    payload = json.loads(raw)

    assert payload["ok"] is False
    assert "稍后重试" in payload["error"]
    assert TEST_KEY not in raw


async def test_weather_tool_blank_location_returns_error_without_request(service_config: Any) -> None:
    def handler(request: httpx.Request) -> httpx.Response:  # pragma: no cover - 不应被调用
        raise AssertionError("空白地点不应发起 HTTP 请求")

    tools = build_weather_tools(service_config, transport=httpx.MockTransport(handler))

    payload = json.loads(await _tool(tools, "xinzhi_weather").ainvoke({"location": "   "}))

    assert payload["ok"] is False
    assert "城市名" in payload["error"]

async def test_weather_tool_never_raises_on_unexpected_error(service_config: Any) -> None:
    """上游传输层抛出非 httpx 异常时，工具也要返回 ok=false 而不是把异常抛给 LangGraph。"""
    transport = httpx.MockTransport(_router({NOW_PATH: RuntimeError("boom")}))
    tools = build_weather_tools(service_config, transport=transport)

    payload = json.loads(await _tool(tools, "xinzhi_weather").ainvoke({"location": "杭州"}))

    assert payload["ok"] is False
    assert "稍后重试" in payload["error"]


async def test_life_tool_blank_location_returns_error(service_config: Any) -> None:
    def handler(request: httpx.Request) -> httpx.Response:  # pragma: no cover - 不应被调用
        raise AssertionError("空白地点不应发起 HTTP 请求")

    tools = build_weather_tools(service_config, transport=httpx.MockTransport(handler))

    payload = json.loads(await _tool(tools, "xinzhi_life_index").ainvoke({"location": ""}))

    assert payload["ok"] is False
    assert "城市名" in payload["error"]
