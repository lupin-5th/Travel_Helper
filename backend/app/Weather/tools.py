"""心知天气 Agent 工具（LangChain ``@tool``）。

两个工具：

- ``xinzhi_weather``：实况天气 + 未来 3 天逐日预报；
- ``xinzhi_life_index``：生活指数（穿衣 / 紫外线 / 旅游 / 感冒 / 运动 …）。

设计约定：

- 返回值永远是**紧凑 JSON 字符串**（``json.dumps(payload, ensure_ascii=False)``），
  成功 ``{"ok": true, ...}``，失败 ``{"ok": false, "error": "可读中文"}``；
- 工具内部捕获 ``WeatherError``（以及兜底的 ``Exception``），**绝不向 LangGraph 抛异常**；
- 没配置 Key 时 :func:`build_weather_tools` 返回空列表，Agent 不会注册这两个工具。
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx
from langchain_core.tools import BaseTool, tool

from app.config import get_settings
from app.models.config import TravelConfig
from app.Weather.client import SeniverseClient, clamp_days, normalize_location, resolve_api_key
from app.Weather.exceptions import WeatherError, WeatherNotConfiguredError
from app.Weather.schemas import (
    DailyItem,
    LifeSuggestion,
    NowWeather,
    WeatherLocation,
)

__all__ = ["LIFE_TYPE_NAMES", "build_weather_tools"]

LIFE_TYPE_NAMES: dict[str, str] = {
    "ac": "空调开启",
    "air_pollution": "空气污染扩散条件",
    "airing": "晾晒",
    "allergy": "过敏",
    "beer": "啤酒",
    "boating": "划船",
    "car_washing": "洗车",
    "chill": "风寒",
    "comfort": "舒适度",
    "dating": "约会",
    "dressing": "穿衣",
    "fishing": "钓鱼",
    "flu": "感冒",
    "hair_dressing": "美发",
    "kiteflying": "放风筝",
    "makeup": "化妆",
    "mood": "心情",
    "morning_sport": "晨练",
    "night_life": "夜生活",
    "road_condition": "路况",
    "shopping": "购物",
    "sport": "运动",
    "sunscreen": "防晒",
    "traffic": "交通",
    "travel": "旅游",
    "umbrella": "雨伞",
    "uv": "紫外线",
}
"""生活指数类型 → 中文名；**字典顺序就是工具输出的固定顺序**。"""


# --------------------------------------------------------------------------- #
# JSON 组装辅助                                                               #
# --------------------------------------------------------------------------- #


def _error_json(message: str) -> str:
    """统一的失败返回值（紧凑 JSON，不包含任何密钥）。"""
    return json.dumps({"ok": False, "error": message}, ensure_ascii=False)


def _location_json(location: WeatherLocation) -> dict[str, Any]:
    """城市展示信息（工具返回体里只保留 name / path / timezone）。"""
    return {
        "name": location.name,
        "path": location.path,
        "timezone": location.timezone,
    }


def _now_json(weather: NowWeather) -> dict[str, Any]:
    """实况天气 → 工具返回体的 ``now`` 字段（缺失值为 null，不编造）。"""
    condition = weather.now
    return {
        "text": condition.text,
        "code": condition.code,
        "temperature_c": condition.temperature_c,
        "feels_like_c": condition.feels_like_c,
        "humidity": condition.humidity,
        "wind_direction": condition.wind_direction,
        "wind_speed_kmh": condition.wind_speed_kmh,
        "wind_scale": condition.wind_scale,
        "pressure_hpa": condition.pressure_hpa,
        "visibility_km": condition.visibility_km,
        "updated_at": weather.last_update,
    }


def _daily_json(item: DailyItem) -> dict[str, Any]:
    """一天预报 → 工具返回体的 ``daily[]`` 元素。"""
    return {
        "date": item.date,
        "text_day": item.text_day,
        "text_night": item.text_night,
        "high_c": item.high_c,
        "low_c": item.low_c,
        "precip_pct": item.precip_pct,
        "humidity": item.humidity,
        "wind_direction": item.wind_direction,
        "wind_scale": item.wind_scale,
        "wind_speed_kmh": item.wind_speed_kmh,
    }


def _indices_json(suggestion: LifeSuggestion) -> list[dict[str, Any]]:
    """生活指数 → 固定顺序的列表；未识别类型追加在末尾且原样展示 type。"""
    indices: list[dict[str, Any]] = []
    for life_type, name in LIFE_TYPE_NAMES.items():
        item = suggestion.suggestion.get(life_type)
        if item is not None:
            indices.append(
                {"type": life_type, "name": name, "brief": item.brief, "details": item.details}
            )
    for life_type, item in suggestion.suggestion.items():
        if life_type not in LIFE_TYPE_NAMES:
            indices.append(
                {"type": life_type, "name": life_type, "brief": item.brief, "details": item.details}
            )
    return indices


# --------------------------------------------------------------------------- #
# 工具工厂                                                                    #
# --------------------------------------------------------------------------- #


def build_weather_tools(
    config: TravelConfig | None = None,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> list[BaseTool]:
    """构造心知天气工具列表。

    - 没配置 API Key（请求配置与 ``backend/.env`` 都为空）→ 返回 ``[]``，
      Agent 只靠模型自身知识回答，其余功能不受影响；
    - 配置了 Key → 返回 ``[xinzhi_weather, xinzhi_life_index]`` 两个工具。

    :param config: 前端随请求带来的配置（Key 优先取这里）。
    :param transport: 测试注入的 httpx 传输层（``httpx.MockTransport``），生产环境传 ``None``。
    """
    settings = get_settings()
    try:
        api_key = resolve_api_key(config)
    except WeatherNotConfiguredError:
        return []

    client = SeniverseClient(
        api_key,
        base_url=settings.xinzhi_base_url,
        timeout=settings.third_party_timeout_seconds,
        transport=transport,
    )

    @tool("xinzhi_weather")
    async def xinzhi_weather(location: str, days: int = 3) -> str:
        """查询指定地点的实况天气与未来逐日预报（心知天气）。

        什么时候用：用户问「某城市现在天气怎么样」「明天 / 后天 / 未来几天下雨吗」
        「温度多少、要不要带伞 / 穿外套」等需要**实时天气或短期预报**的问题时，先调用本工具，
        不要凭记忆回答实时天气。

        参数：
            location: 城市名（如「杭州」）、拼音（如「hangzhou」）、城市 ID，或经纬度
                「纬度:经度」（如「30.26:120.15」）；也兼容「经度,纬度」写法。
            days: 需要的预报天数，1~3（免费版最多 3 天），默认 3。

        返回：紧凑 JSON 字符串。成功时 ok=true，包含 location（城市信息）、now（实况）、
        daily（逐日列表）、days（实际天数）、updated_at；失败时 ok=false，error 是可读中文原因。
        """
        city = normalize_location(location)
        if not city:
            return _error_json("请提供城市名或经纬度，例如「杭州」「hangzhou」「30.26:120.15」。")
        target_days = clamp_days(days)
        try:
            now_weather, forecast = await asyncio.gather(
                client.now(city),
                client.daily(city, days=target_days),
            )
        except WeatherError as exc:
            return _error_json(str(exc))
        except Exception:  # noqa: BLE001 - 工具兜底：任何异常都不应该抛给 LangGraph
            return _error_json("心知天气工具执行失败，请稍后重试。")

        payload: dict[str, Any] = {
            "ok": True,
            "location": _location_json(now_weather.location),
            "now": _now_json(now_weather),
            "daily": [_daily_json(item) for item in forecast.daily],
            "days": target_days,
            "updated_at": now_weather.last_update or forecast.last_update,
        }
        return json.dumps(payload, ensure_ascii=False)

    @tool("xinzhi_life_index")
    async def xinzhi_life_index(location: str) -> str:
        """查询指定地点的生活指数（心知天气），例如穿衣、紫外线、旅游、感冒、运动。

        什么时候用：用户问「去杭州要穿什么」「紫外线强不强」「适不适合旅游 / 运动」
        「容不容易感冒」等需要**生活建议**的问题时调用。一般先调用 xinzhi_weather
        了解天气，再按需调用本工具获取生活指数。

        参数：
            location: 城市名（如「杭州」）、拼音（如「hangzhou」）、城市 ID，或经纬度
                「纬度:经度」（如「30.26:120.15」）；也兼容「经度,纬度」写法。

        返回：紧凑 JSON 字符串。成功时 ok=true，包含 location、indices（按固定顺序排列的
        指数列表，每项含 type / name / brief / details）与 updated_at；失败时 ok=false，
        error 是可读中文原因。免费版通常只有 6 项基本指数且只有 brief，details 为 null。
        """
        city = normalize_location(location)
        if not city:
            return _error_json("请提供城市名或经纬度，例如「杭州」「hangzhou」「30.26:120.15」。")
        try:
            suggestion = await client.life_suggestion(city)
        except WeatherError as exc:
            return _error_json(str(exc))
        except Exception:  # noqa: BLE001 - 工具兜底：任何异常都不应该抛给 LangGraph
            return _error_json("心知天气工具执行失败，请稍后重试。")

        payload: dict[str, Any] = {
            "ok": True,
            "location": _location_json(suggestion.location),
            "indices": _indices_json(suggestion),
            "updated_at": suggestion.last_update,
        }
        return json.dumps(payload, ensure_ascii=False)

    return [xinzhi_weather, xinzhi_life_index]
