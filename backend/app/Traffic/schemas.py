"""高德地图接口返回值的内部数据模型。

这些模型只做「数据承载」：字段全部来自高德返回体，因为高德很多数字字段是字符串、
且部分字段可能缺失，所以数值字段统一用 int | None / float | None，
在 client.py 里安全转换后再放进模型。

to_tool_dict() 负责转成对外（Agent 工具返回值）的紧凑 JSON：
- 地理编码结果保留完整字段；
- 路线步骤只保留 instruction / road / 距离 / 耗时 / 路况，不返回 polyline（太长）；
- 公交方案展开成「步行 / 乘坐」步骤。
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

__all__ = [
    "GeocodeResult",
    "RegeoResult",
    "RouteMode",
    "RoutePlan",
    "RouteStep",
    "TransitPlan",
    "TransitStep",
]

RouteMode = Literal["driving", "walking", "transit", "bicycling"]
"""支持的出行方式：driving 驾车 / walking 步行 / transit 公交 / bicycling 骑行。"""


class _TrafficModel(BaseModel):
    """内部模型基类：忽略多余字段（高德会返回很多用不到的字段）。"""

    model_config = ConfigDict(extra="ignore")


class GeocodeResult(_TrafficModel):
    """一条地理编码结果（地址 → 经纬度）。"""

    formatted_address: str = ""
    location: str = ""
    lng: float
    lat: float
    province: str = ""
    city: str = ""
    district: str = ""
    adcode: str = ""
    citycode: str = ""
    level: str = ""

    def to_tool_dict(self) -> dict[str, Any]:
        """转成工具返回用的紧凑字典。"""
        return {
            "formatted_address": self.formatted_address,
            "location": self.location,
            "lng": self.lng,
            "lat": self.lat,
            "province": self.province,
            "city": self.city,
            "district": self.district,
            "adcode": self.adcode,
            "citycode": self.citycode,
            "level": self.level,
        }


class RegeoResult(_TrafficModel):
    """逆地理编码结果（经纬度 → 城市 / adcode / citycode），公交模式推导城市用。"""

    formatted_address: str = ""
    province: str = ""
    city: str = ""
    district: str = ""
    adcode: str = ""
    citycode: str = ""

    def to_tool_dict(self) -> dict[str, Any]:
        """转成工具返回用的紧凑字典（当前不单独暴露工具，保留给调试 / 扩展）。"""
        return {
            "formatted_address": self.formatted_address,
            "province": self.province,
            "city": self.city,
            "district": self.district,
            "adcode": self.adcode,
            "citycode": self.citycode,
        }


class RouteStep(_TrafficModel):
    """驾车 / 步行 / 骑行路线里的一步。"""

    instruction: str = ""
    road: str = ""
    distance_m: int | None = None
    duration_s: int | None = None
    traffic_status: str | None = None
    """路况：取 steps[].tmcs[0].status（如「畅通」「缓行」），没有则为 None。"""

    polyline: str = ""
    """高德 polyline（"lng,lat;lng,lat;..."）。只给地图模块生成 GeoJSON 用，
    **不会**出现在工具返回值里（太长，浪费 token）。"""

    def to_tool_dict(self) -> dict[str, Any]:
        """转成工具返回用的紧凑字典（不含 polyline）。"""
        return {
            "instruction": self.instruction,
            "road": self.road,
            "distance_m": self.distance_m,
            "duration_s": self.duration_s,
            "traffic_status": self.traffic_status,
        }


class TransitStep(_TrafficModel):
    """公交方案里的一步：步行 / 公交 / 火车 / 打车。"""

    type: Literal["walk", "bus", "railway", "taxi"]
    instruction: str = ""

    def to_tool_dict(self) -> dict[str, Any]:
        """转成工具返回用的紧凑字典。"""
        return {"type": self.type, "instruction": self.instruction}


class TransitPlan(_TrafficModel):
    """一条完整公交方案。"""

    duration_s: int | None = None
    cost_yuan: float | None = None
    walking_distance_m: int | None = None
    steps: list[TransitStep] = Field(default_factory=list)

    def to_tool_dict(self) -> dict[str, Any]:
        """转成工具返回用的紧凑字典。"""
        return {
            "duration_s": self.duration_s,
            "cost_yuan": self.cost_yuan,
            "walking_distance_m": self.walking_distance_m,
            "steps": [step.to_tool_dict() for step in self.steps],
        }


class RoutePlan(_TrafficModel):
    """一次路线规划的完整结果（对外统一形态，具体字段随出行方式略有差异）。

    - 驾车 / 步行 / 骑行：steps 有值，transits 为空；
    - 公交：steps 为空，transits 最多 3 条。
    """

    mode: RouteMode
    origin: str = ""
    destination: str = ""
    origin_lng: float
    origin_lat: float
    destination_lng: float
    destination_lat: float
    distance_m: int | None = None
    duration_s: int | None = None
    duration_text: str = ""
    taxi_cost_yuan: float | None = None
    tolls_yuan: float | None = None
    traffic_lights: int | None = None
    steps: list[RouteStep] = Field(default_factory=list)
    steps_truncated: bool = False
    transits: list[TransitPlan] = Field(default_factory=list)
