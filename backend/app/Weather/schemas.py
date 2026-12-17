"""心知天气返回体的数据结构（pydantic 模型）。

心知天气把**数值也返回成字符串**（例如 ``"temperature": "14"``），而且免费版会
省略大量字段。这里统一处理：

- 缺失字段 → ``None``（不编造 0，前端 / 模型能区分「没数据」和「数据是 0」）；
- 数值字段 → ``float`` / ``int``；
- 字符串字段保留原样（上游显式返回的空串也保留，例如预报里的 ``wind_direction: ""``）。

模型只在模块内部使用，对外暴露的是 ``client`` 的三类返回值与 ``tools`` 的紧凑 JSON。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from pydantic import BaseModel, ConfigDict

__all__ = [
    "DailyForecast",
    "DailyItem",
    "LifeSuggestion",
    "LifeSuggestionItem",
    "NowCondition",
    "NowWeather",
    "WeatherLocation",
]


# --------------------------------------------------------------------------- #
# 类型转换小工具：心知天气的数值字段都是字符串，且可能缺失                    #
# --------------------------------------------------------------------------- #


def _text(value: Any) -> str | None:
    """转成字符串：``None`` 表示字段缺失，空串原样保留。"""
    if value is None:
        return None
    return str(value).strip()


def _number(value: Any) -> float | None:
    """转成浮点数：缺失或不是数字时返回 ``None``。"""
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _integer(value: Any) -> int | None:
    """转成整数：缺失或不是数字时返回 ``None``。"""
    number = _number(value)
    return None if number is None else int(round(number))


def _first_number(*values: Any) -> float | None:
    """按顺序取第一个能转成数字的值（用于 ``temperature`` / 旧版 ``temp`` 兼容）。"""
    for value in values:
        number = _number(value)
        if number is not None:
            return number
    return None


class _FrozenModel(BaseModel):
    """解析结果不可变，避免工具层误改。"""

    model_config = ConfigDict(frozen=True)


# --------------------------------------------------------------------------- #
# 城市信息                                                                    #
# --------------------------------------------------------------------------- #


class WeatherLocation(_FrozenModel):
    """``results[].location``：城市标识与展示信息。"""

    id: str | None = None
    name: str | None = None
    country: str | None = None
    path: str | None = None
    timezone: str | None = None
    timezone_offset: str | None = None

    @classmethod
    def from_payload(cls, payload: Any) -> WeatherLocation:
        """从上游 dict 解析；缺字段（或整个 location 缺失）时各字段为 ``None``。"""
        data = payload if isinstance(payload, Mapping) else {}
        return cls(
            id=_text(data.get("id")),
            name=_text(data.get("name")),
            country=_text(data.get("country")),
            path=_text(data.get("path")),
            timezone=_text(data.get("timezone")),
            timezone_offset=_text(data.get("timezone_offset")),
        )


# --------------------------------------------------------------------------- #
# 实况天气                                                                    #
# --------------------------------------------------------------------------- #


class NowCondition(_FrozenModel):
    """``results[].now``：实况天气。

    免费版只返回 ``text`` / ``code`` / ``temperature`` 三项，其余字段为 ``None``。
    """

    text: str | None = None
    code: str | None = None
    temperature_c: float | None = None
    feels_like_c: float | None = None
    humidity: int | None = None
    wind_direction: str | None = None
    wind_speed_kmh: float | None = None
    wind_scale: str | None = None
    pressure_hpa: float | None = None
    visibility_km: float | None = None

    @classmethod
    def from_payload(cls, payload: Any) -> NowCondition:
        """解析实况；旧版文档的温度字段叫 ``temp``，这里与 ``temperature`` 同时兼容。"""
        data = payload if isinstance(payload, Mapping) else {}
        return cls(
            text=_text(data.get("text")),
            code=_text(data.get("code")),
            temperature_c=_first_number(data.get("temperature"), data.get("temp")),
            feels_like_c=_number(data.get("feels_like")),
            humidity=_integer(data.get("humidity")),
            wind_direction=_text(data.get("wind_direction")),
            wind_speed_kmh=_number(data.get("wind_speed")),
            wind_scale=_text(data.get("wind_scale")),
            pressure_hpa=_number(data.get("pressure")),
            visibility_km=_number(data.get("visibility")),
        )


class NowWeather(_FrozenModel):
    """``now.json`` 的完整结果：城市 + 实况 + 更新时间。"""

    location: WeatherLocation = WeatherLocation()
    now: NowCondition = NowCondition()
    last_update: str | None = None

    @classmethod
    def from_payload(cls, payload: Mapping[str, Any]) -> NowWeather:
        """从 ``results[0]`` 解析。"""
        return cls(
            location=WeatherLocation.from_payload(payload.get("location")),
            now=NowCondition.from_payload(payload.get("now")),
            last_update=_text(payload.get("last_update")),
        )


# --------------------------------------------------------------------------- #
# 逐日预报                                                                    #
# --------------------------------------------------------------------------- #


class DailyItem(_FrozenModel):
    """``results[].daily[]``：一天的预报。"""

    date: str | None = None
    text_day: str | None = None
    text_night: str | None = None
    high_c: float | None = None
    low_c: float | None = None
    precip_pct: int | None = None
    humidity: int | None = None
    wind_direction: str | None = None
    wind_scale: str | None = None
    wind_speed_kmh: float | None = None

    @classmethod
    def from_payload(cls, payload: Any) -> DailyItem:
        """解析一天；缺失字段为 ``None``。"""
        data = payload if isinstance(payload, Mapping) else {}
        return cls(
            date=_text(data.get("date")),
            text_day=_text(data.get("text_day")),
            text_night=_text(data.get("text_night")),
            high_c=_number(data.get("high")),
            low_c=_number(data.get("low")),
            precip_pct=_integer(data.get("precip")),
            humidity=_integer(data.get("humidity")),
            wind_direction=_text(data.get("wind_direction")),
            wind_scale=_text(data.get("wind_scale")),
            wind_speed_kmh=_number(data.get("wind_speed")),
        )


class DailyForecast(_FrozenModel):
    """``daily.json`` 的完整结果：城市 + 逐日列表 + 更新时间。"""

    location: WeatherLocation = WeatherLocation()
    daily: list[DailyItem] = []
    last_update: str | None = None

    @classmethod
    def from_payload(cls, payload: Mapping[str, Any]) -> DailyForecast:
        """从 ``results[0]`` 解析，非 dict 的条目直接跳过。"""
        raw_daily = payload.get("daily")
        daily: list[DailyItem] = []
        if isinstance(raw_daily, list):
            daily = [DailyItem.from_payload(item) for item in raw_daily if isinstance(item, Mapping)]
        return cls(
            location=WeatherLocation.from_payload(payload.get("location")),
            daily=daily,
            last_update=_text(payload.get("last_update")),
        )


# --------------------------------------------------------------------------- #
# 生活指数                                                                    #
# --------------------------------------------------------------------------- #


class LifeSuggestionItem(_FrozenModel):
    """单项生活指数：免费版通常只有 ``brief``，``details`` 为 ``None``。"""

    brief: str | None = None
    details: str | None = None

    @classmethod
    def from_payload(cls, payload: Any) -> LifeSuggestionItem:
        """解析单项；非 dict 时返回空对象。"""
        data = payload if isinstance(payload, Mapping) else {}
        return cls(brief=_text(data.get("brief")), details=_text(data.get("details")))


class LifeSuggestion(_FrozenModel):
    """``suggestion.json`` 的完整结果：城市 + ``{类型: 指数}`` 字典 + 更新时间。

    注意：上游的 ``suggestion`` 是 **dict 不是数组**，因此这里用字典保存，
    类型字幕的大小写 / 未知类型都原样保留，由工具层决定展示顺序与中文名。
    """

    location: WeatherLocation = WeatherLocation()
    suggestion: dict[str, LifeSuggestionItem] = {}
    last_update: str | None = None

    @classmethod
    def from_payload(cls, payload: Mapping[str, Any]) -> LifeSuggestion:
        """从 ``results[0]`` 解析。"""
        raw_suggestion = payload.get("suggestion")
        suggestion: dict[str, LifeSuggestionItem] = {}
        if isinstance(raw_suggestion, Mapping):
            suggestion = {
                str(life_type): LifeSuggestionItem.from_payload(item)
                for life_type, item in raw_suggestion.items()
            }
        return cls(
            location=WeatherLocation.from_payload(payload.get("location")),
            suggestion=suggestion,
            last_update=_text(payload.get("last_update")),
        )
