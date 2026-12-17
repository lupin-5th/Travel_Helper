"""高德地图 Web 服务客户端。

封装本模块用到的四个高德 Web 服务接口（全部是 GET，Key 作为 query 参数）：

- 地理编码：GET /v3/geocode/geo（地址 → 经纬度）
- 逆地理编码：GET /v3/geocode/regeo（经纬度 → 城市 / adcode / citycode，公交推导城市用）
- 路径规划（v3）：GET /v3/direction/{driving,walking,transit/integrated}
- 骑行路径规划（v4）：GET /v4/direction/bicycling

设计要点：

1. API Key 只在内存里流转：只作为请求参数出现，不进日志、不进异常文案；
   上游报错文本先过 redact_secrets(..., [self._api_key]) 再截断到 200 字。
2. 所有上游失败都转成 TrafficUpstreamError；str(exc) 可直接展示给用户。
3. 高德数字字段大多是字符串、且可能缺失：统一用 _as_int / _as_float 安全转换。
4. 起点 / 终点既可以传地址（内部先 geocode），也可以传 "lng,lat" 坐标（跳过 geocode）。
   看起来像坐标但超出中国范围的字符串（如 "500,500"）按普通地址处理。
"""

from __future__ import annotations

import logging
import re
from typing import Any
from urllib.parse import urlparse

import httpx

from app.config import get_settings
from app.models.config import TravelConfig
from app.security import redact_secrets
from app.Traffic.exceptions import (
    TrafficError,
    TrafficNotConfiguredError,
    TrafficUpstreamError,
)
from app.Traffic.schemas import (
    GeocodeResult,
    RegeoResult,
    RouteMode,
    RoutePlan,
    RouteStep,
    TransitPlan,
    TransitStep,
)

__all__ = ["AmapClient", "resolve_api_key"]

logger = logging.getLogger(__name__)

_BODY_SNIPPET_LIMIT = 200
"""上游报错文本脱敏后最多保留的字数。"""

_NOT_CONFIGURED_MESSAGE = "未配置高德地图 API Key：请在设置页填写，或在 backend/.env 设置 AMAP_API_KEY。"

_COORDINATE_PATTERN = re.compile(
    r"^\s*(-?(?:\d+(?:\.\d+)?|\.\d+))\s*[,，]\s*(-?(?:\d+(?:\.\d+)?|\.\d+))\s*$"
)
"""坐标文本："lng,lat"，允许中英文逗号和首尾空格。"""

_LNG_RANGE = (70.0, 140.0)
_LAT_RANGE = (0.0, 60.0)
"""中国大致经纬度范围；超出的「坐标」按普通地址处理。"""

_MODE_LABELS: dict[str, str] = {
    "driving": "驾车",
    "walking": "步行",
    "transit": "公交",
    "bicycling": "骑行",
}

_STEP_LIMITS: dict[str, int] = {"driving": 20, "walking": 15, "bicycling": 20}
"""工具返回的步骤条数上限：驾车 20、步行 15、骑行 20（超出置 steps_truncated）。"""

_TRANSIT_PLAN_LIMIT = 3
"""公交方案最多返回 3 条。"""

_INFOCODE_MESSAGES: dict[str, str] = {
    # Key 无效 / 过期
    "10001": "高德 API Key 无效或已过期，请在设置页更新 Key 后重试。",
    # 日调用量超限
    "10003": "高德 Key 的日调用量已超限，请稍后重试或更换 Key。",
    "10029": "高德 Key 的日调用量已超限，请稍后重试或更换 Key。",
    # 调用过于频繁
    "10004": "高德接口调用过于频繁，请稍后重试。",
    "10014": "高德接口调用过于频繁，请稍后重试。",
    "10021": "高德接口调用过于频繁，请稍后重试。",
    # Key 配置（IP / 域名 / 签名 / 平台）不正确
    "10005": "高德 Key 的 IP 白名单校验失败，请检查 Key 的 IP 白名单配置。",
    "10006": "高德 Key 的域名白名单校验失败，请检查 Key 的域名白名单配置。",
    "10007": "高德 Key 的数字签名校验失败，请检查 Key 的签名配置。",
    "10009": "高德 Key 的平台类型不正确，请使用「Web 服务」类型的 Key。",
    # 当前 Key 没有该接口权限
    "10012": "当前高德 Key 没有该接口的权限，请在高德控制台为 Key 开通对应服务。",
    "10041": "当前高德 Key 没有该接口的权限，请在高德控制台为 Key 开通对应服务。",
    # 服务暂不可用
    "10002": "高德服务暂时不可用，请稍后重试。",
    "10016": "高德服务暂时不可用，请稍后重试。",
    "10020": "高德服务暂时不可用，请稍后重试。",
    # Key 被限制
    "10013": "高德 Key 已被限制使用，请在高德控制台检查 Key 状态。",
    # 网关超时
    "10015": "高德网关超时，请稍后重试。",
    # 请求被拒绝
    "10017": "高德接口拒绝了本次请求，请稍后重试。",
    # 参数错误
    "10018": "高德接口参数错误，请检查地址、城市等参数后重试。",
    "10026": "高德接口参数错误，请检查地址、城市等参数后重试。",
    "20000": "高德接口参数错误，请检查地址、城市等参数后重试。",
    # 未能规划出路线
    "20800": "未能规划出路线，请检查起点和终点是否可达或距离是否过远。",
    "20801": "未能规划出路线，请检查起点和终点是否可达或距离是否过远。",
    "20802": "未能规划出路线，请检查起点和终点是否可达或距离是否过远。",
    "20803": "未能规划出路线，请检查起点和终点是否可达或距离是否过远。",
}
"""高德 infocode / errcode → 可展示中文提示（错误文案不包含 Key）。"""


# ---------------------------------------------------------------------- #
# 小工具：安全类型转换 / 坐标解析 / 耗时格式化                            #
# ---------------------------------------------------------------------- #
def _as_text(value: Any) -> str:
    """把高德返回的任意字段转成去掉首尾空白的字符串（None / 容器 → 空串）。"""
    if value is None or isinstance(value, (dict, list, tuple, set)):
        return ""
    return str(value).strip()


def _as_int(value: Any) -> int | None:
    """安全转 int：支持 "8387"、"8387.0"、数字，非法值返回 None。"""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, (float, str)):
        text = str(value).strip()
        if not text:
            return None
        try:
            return int(float(text))
        except (TypeError, ValueError):
            return None
    return None


def _as_float(value: Any) -> float | None:
    """安全转 float：非法值返回 None。"""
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


def _parse_location(value: Any) -> tuple[float, float] | None:
    """解析高德 "lng,lat" 字段（如 "120.146061,30.253233"）；非法返回 None。"""
    text = _as_text(value)
    if not text:
        return None
    parts = re.split(r"[,，]", text, maxsplit=1)
    if len(parts) != 2:
        return None
    lng = _as_float(parts[0])
    lat = _as_float(parts[1])
    if lng is None or lat is None:
        return None
    return lng, lat


def _parse_coordinate_text(text: str) -> tuple[float, float] | None:
    """判断文本是否为合法的 "lng,lat" 坐标；不是或超出中国范围都返回 None。"""
    match = _COORDINATE_PATTERN.match(text or "")
    if match is None:
        return None
    lng = float(match.group(1))
    lat = float(match.group(2))
    if not (_LNG_RANGE[0] <= lng <= _LNG_RANGE[1]):
        return None
    if not (_LAT_RANGE[0] <= lat <= _LAT_RANGE[1]):
        return None
    return lng, lat


def _format_duration(seconds: int | None) -> str:
    """秒 → "X小时Y分Z秒" / "Y分Z秒" / "Z秒"；None 返回空串。"""
    if seconds is None:
        return ""
    total = max(int(seconds), 0)
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    if hours:
        return f"{hours}小时{minutes}分{secs}秒"
    if minutes:
        return f"{minutes}分{secs}秒"
    return f"{secs}秒"


def _format_coordinate(lng: float, lat: float) -> str:
    """把经纬度格式化成高德接口要求的 "lng,lat"（保留原始精度，去掉多余的小数零）。"""
    return f"{lng},{lat}"


# ---------------------------------------------------------------------- #
# Key 解析                                                                #
# ---------------------------------------------------------------------- #
def resolve_api_key(config: TravelConfig | None) -> str:
    """解析本次调用使用的高德 API Key。

    优先级：请求配置 config.services.amapKey > backend/.env 的 AMAP_API_KEY > 空。
    都没有时抛 TrafficNotConfiguredError（工具工厂会据此返回空工具列表）。
    """
    request_key = ""
    if config is not None:
        request_key = config.services.amap_key.get_secret_value().strip()
    if request_key:
        return request_key
    server_key = get_settings().amap_api_key.get_secret_value().strip()
    if server_key:
        return server_key
    raise TrafficNotConfiguredError(_NOT_CONFIGURED_MESSAGE)


# ---------------------------------------------------------------------- #
# 客户端                                                                  #
# ---------------------------------------------------------------------- #
class AmapClient:
    """高德 Web 服务客户端（地理编码 / 逆地理编码 / 路径规划）。

    同一个实例只使用一个 Key；每个请求自建 httpx.AsyncClient，用完即关。
    transport 只在测试时注入 httpx.MockTransport，生产环境留空。
    """

    def __init__(
        self,
        api_key: str,
        *,
        base_url: str | None = None,
        timeout: float | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        """构造客户端；Key 为空或接口地址不合法时抛 TrafficNotConfiguredError。"""
        key = (api_key or "").strip()
        if not key:
            raise TrafficNotConfiguredError(_NOT_CONFIGURED_MESSAGE)

        settings = get_settings()
        raw_base_url = (base_url if base_url is not None else settings.amap_base_url).strip()
        resolved_base_url = raw_base_url.rstrip("/")
        parsed = urlparse(resolved_base_url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise TrafficNotConfiguredError(
                "服务端 AMAP_BASE_URL 不是合法的 http(s) 地址，请检查 backend/.env 的配置。"
            )

        self._api_key = key
        self._base_url = resolved_base_url
        self._timeout = (
            float(timeout) if timeout is not None else float(settings.third_party_timeout_seconds)
        )
        self._transport = transport

    # ------------------------------------------------------------------ #
    # HTTP 基础设施                                                        #
    # ------------------------------------------------------------------ #
    def _clean(self, text: Any) -> str:
        """脱敏 + 截断上游文本；任何要展示出去的报错文本都要先过这里。"""
        cleaned = redact_secrets(str(text or ""), [self._api_key])
        return cleaned[:_BODY_SNIPPET_LIMIT]

    async def _get(self, path: str, params: dict[str, str]) -> dict[str, Any]:
        """发一次 GET 请求，处理网络异常 / 非 200 / 非 JSON，返回解析后的 dict。"""
        url = f"{self._base_url}{path}"
        query = {"key": self._api_key, **params}
        try:
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(self._timeout),
                transport=self._transport,
            ) as client:
                response = await client.get(url, params=query)
        except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
            raise TrafficUpstreamError("无法连接高德服务（网络异常），请检查网络后重试。") from exc
        except httpx.TimeoutException as exc:
            raise TrafficUpstreamError("高德接口请求超时，请稍后重试。") from exc
        except httpx.HTTPError as exc:
            raise TrafficUpstreamError("请求高德服务失败，请检查网络后重试。") from exc

        if response.status_code != httpx.codes.OK:
            snippet = self._clean(response.text)
            raise TrafficUpstreamError(f"高德接口返回 HTTP {response.status_code}：{snippet}")

        try:
            payload = response.json()
        except ValueError as exc:
            raise TrafficUpstreamError("高德接口返回的不是合法 JSON。") from exc
        if not isinstance(payload, dict):
            raise TrafficUpstreamError("高德接口返回的数据格式不正确。")
        return payload

    def _ensure_v3_success(self, payload: dict[str, Any]) -> None:
        """校验 v3 接口的 status 字段；失败时按 infocode 映射成中文提示并抛出。"""
        status = _as_text(payload.get("status"))
        if status == "1":
            return
        infocode = _as_text(payload.get("infocode"))
        info = self._clean(payload.get("info"))
        message = _INFOCODE_MESSAGES.get(infocode)
        if message is None:
            detail = info or "未知错误"
            suffix = f"（infocode {infocode}）" if infocode else ""
            message = f"高德接口返回错误：{detail}{suffix}，请稍后重试。"
        raise TrafficUpstreamError(message)

    def _ensure_v4_success(self, payload: dict[str, Any]) -> dict[str, Any]:
        """校验 v4（骑行）接口的 errcode 字段；成功时返回 data 部分。"""
        errcode = _as_int(payload.get("errcode"))
        if errcode is None:
            raise TrafficUpstreamError("高德接口返回的数据格式不正确（缺少 errcode）。")
        if errcode != 0:
            code = str(errcode)
            message = _INFOCODE_MESSAGES.get(code)
            if message is None:
                errmsg = self._clean(payload.get("errmsg")) or "未知错误"
                message = f"高德接口返回错误：{errmsg}（errcode {code}），请稍后重试。"
            raise TrafficUpstreamError(message)
        data = payload.get("data")
        if not isinstance(data, dict):
            raise TrafficUpstreamError("高德骑行路线规划返回的数据格式不正确。")
        return data

    # ------------------------------------------------------------------ #
    # 地理编码 / 逆地理编码                                                #
    # ------------------------------------------------------------------ #
    async def geocode(self, address: str, city: str = "") -> list[GeocodeResult]:
        """地址 → 经纬度（GET /v3/geocode/geo）。

        :param address: 结构化地址或 POI 名称，例如「杭州西湖风景名胜区」。
        :param city: 可选城市过滤（城市名 / adcode / citycode），用于消歧同名地点。
        :returns: 按高德返回顺序的结果列表（至少一条，不含解析失败项）。
        :raises TrafficError: 地址为空。
        :raises TrafficUpstreamError: 请求失败或没有找到对应坐标。
        """
        cleaned_address = (address or "").strip()
        if not cleaned_address:
            raise TrafficError("请提供要查询的地址。")

        params: dict[str, str] = {"address": cleaned_address}
        cleaned_city = (city or "").strip()
        if cleaned_city:
            params["city"] = cleaned_city

        payload = await self._get("/v3/geocode/geo", params)
        self._ensure_v3_success(payload)

        raw_results = payload.get("geocodes")
        results: list[GeocodeResult] = []
        if isinstance(raw_results, list):
            for item in raw_results:
                if not isinstance(item, dict):
                    continue
                location = _as_text(item.get("location"))
                coordinates = _parse_location(location)
                if coordinates is None:
                    continue
                results.append(
                    GeocodeResult(
                        formatted_address=_as_text(item.get("formatted_address")),
                        location=location,
                        lng=coordinates[0],
                        lat=coordinates[1],
                        province=_as_text(item.get("province")),
                        city=_as_text(item.get("city")),
                        district=_as_text(item.get("district")),
                        adcode=_as_text(item.get("adcode")),
                        citycode=_as_text(item.get("citycode")),
                        level=_as_text(item.get("level")),
                    )
                )

        if not results:
            raise TrafficUpstreamError(
                f"没有找到「{cleaned_address}」对应的坐标，请换一个更具体的地址。"
            )
        return results

    async def regeo(self, location: str) -> RegeoResult:
        """经纬度 → 城市 / adcode / citycode（GET /v3/geocode/regeo）。

        :param location: "lng,lat" 坐标文本，例如 "120.15,30.26"。
        :raises TrafficError: 坐标格式不合法。
        :raises TrafficUpstreamError: 请求失败或没有返回地址信息。
        """
        text = (location or "").strip()
        coordinates = _parse_coordinate_text(text)
        if coordinates is None:
            raise TrafficError("逆地理编码需要「经度,纬度」格式的坐标，例如 120.15,30.26。")

        payload = await self._get(
            "/v3/geocode/regeo",
            {"location": _format_coordinate(*coordinates), "extensions": "base"},
        )
        self._ensure_v3_success(payload)

        regeocode = payload.get("regeocode")
        if not isinstance(regeocode, dict):
            raise TrafficUpstreamError("高德逆地理编码没有返回地址信息，请稍后重试。")
        component = regeocode.get("addressComponent")
        if not isinstance(component, dict):
            component = {}

        return RegeoResult(
            formatted_address=_as_text(regeocode.get("formatted_address")),
            province=_as_text(component.get("province")),
            city=_as_text(component.get("city")),
            district=_as_text(component.get("district")),
            adcode=_as_text(component.get("adcode")),
            citycode=_as_text(component.get("citycode")),
        )

    # ------------------------------------------------------------------ #
    # 路径规划                                                            #
    # ------------------------------------------------------------------ #
    async def route(
        self,
        origin: str,
        destination: str,
        *,
        mode: RouteMode = "driving",
        city: str = "",
    ) -> RoutePlan:
        """路线规划：支持驾车 / 步行 / 公交 / 骑行。

        :param origin: 起点，地址或 "lng,lat" 坐标。
        :param destination: 终点，地址或 "lng,lat" 坐标。
        :param mode: driving / walking / transit / bicycling。
        :param city: 可选城市（城市名 / adcode / citycode）：
            非公交模式作为 geocode 的 city 过滤，提升同名地址解析准确率；
            公交模式直接作为 city / cityd 参数（不传则用 regeo 从起点推导 citycode）。
        :returns: 统一的 RoutePlan（公交方案在 transits 字段里）。
        :raises TrafficError: 参数不合法（出行方式不支持 / 起点终点为空）。
        :raises TrafficUpstreamError: 网络 / 上游 / Key / 无路线等错误。
        """
        if mode not in _MODE_LABELS:
            raise TrafficError(
                f"不支持的出行方式：{mode}，可选 driving / walking / transit / bicycling。"
            )
        origin_text = (origin or "").strip()
        destination_text = (destination or "").strip()
        if not origin_text or not destination_text:
            raise TrafficError("请同时提供起点和终点（地址或「经度,纬度」坐标）。")
        city_text = (city or "").strip()

        origin_point = await self._resolve_point(origin_text, city_text)
        destination_point = await self._resolve_point(destination_text, city_text)
        origin_coordinate = _format_coordinate(*origin_point)
        destination_coordinate = _format_coordinate(*destination_point)

        if mode == "bicycling":
            payload = await self._get(
                "/v4/direction/bicycling",
                {"origin": origin_coordinate, "destination": destination_coordinate},
            )
            data = self._ensure_v4_success(payload)
            return self._parse_bicycling(
                origin_coordinate, destination_coordinate, origin_point, destination_point, data
            )

        if mode == "transit":
            transit_city = city_text or await self._transit_citycode(origin_coordinate)
            payload = await self._get(
                "/v3/direction/transit/integrated",
                {
                    "origin": origin_coordinate,
                    "destination": destination_coordinate,
                    "city": transit_city,
                    "cityd": transit_city,
                    "strategy": "0",
                },
            )
            self._ensure_v3_success(payload)
            return self._parse_transit(
                origin_coordinate, destination_coordinate, origin_point, destination_point, payload
            )

        path = "/v3/direction/driving" if mode == "driving" else "/v3/direction/walking"
        params: dict[str, str] = {
            "origin": origin_coordinate,
            "destination": destination_coordinate,
        }
        if mode == "driving":
            # extensions=all 才会返回 tmcs（路况）；strategy=0 是「速度优先」策略。
            params["extensions"] = "all"
            params["strategy"] = "0"
        payload = await self._get(path, params)
        self._ensure_v3_success(payload)
        return self._parse_direction(
            mode, origin_coordinate, destination_coordinate, origin_point, destination_point, payload
        )

    # ------------------------------------------------------------------ #
    # 路径规划内部实现                                                    #
    # ------------------------------------------------------------------ #
    async def _resolve_point(self, text: str, city: str) -> tuple[float, float]:
        """把地址或坐标解析成 (lng, lat)；坐标输入不会发起网络请求。"""
        coordinates = _parse_coordinate_text(text)
        if coordinates is not None:
            return coordinates
        results = await self.geocode(text, city)
        first = results[0]
        return first.lng, first.lat

    async def _transit_citycode(self, origin_coordinate: str) -> str:
        """公交模式：用逆地理编码从起点坐标推导 citycode / adcode。"""
        result = await self.regeo(origin_coordinate)
        city_code = result.citycode or result.adcode
        if not city_code:
            raise TrafficUpstreamError(
                "无法确定起点所在的城市，公交路线规划需要城市信息，请换一个更具体的起点地址后重试。"
            )
        return city_code

    def _parse_direction(
        self,
        mode: RouteMode,
        origin_coordinate: str,
        destination_coordinate: str,
        origin_point: tuple[float, float],
        destination_point: tuple[float, float],
        payload: dict[str, Any],
    ) -> RoutePlan:
        """解析驾车 / 步行（v3）响应。"""
        label = _MODE_LABELS[mode]
        route_payload = payload.get("route")
        paths = route_payload.get("paths") if isinstance(route_payload, dict) else None
        if not isinstance(paths, list) or not paths or not isinstance(paths[0], dict):
            raise TrafficUpstreamError(
                f"未能规划出{label}路线，请检查起点和终点是否可达或距离是否过远。"
            )
        first_path = paths[0]

        steps = self._parse_route_steps(first_path.get("steps"))
        limit = _STEP_LIMITS.get(mode, 20)
        steps_truncated = len(steps) > limit
        if steps_truncated:
            steps = steps[:limit]

        duration_s = _as_int(first_path.get("duration"))
        return RoutePlan(
            mode=mode,
            origin=origin_coordinate,
            destination=destination_coordinate,
            origin_lng=origin_point[0],
            origin_lat=origin_point[1],
            destination_lng=destination_point[0],
            destination_lat=destination_point[1],
            distance_m=_as_int(first_path.get("distance")),
            duration_s=duration_s,
            duration_text=_format_duration(duration_s),
            taxi_cost_yuan=_as_float(first_path.get("taxi_cost")),
            tolls_yuan=_as_float(first_path.get("tolls")),
            traffic_lights=self._count_traffic_lights(first_path.get("traffic_lights")),
            steps=steps,
            steps_truncated=steps_truncated,
        )

    def _parse_bicycling(
        self,
        origin_coordinate: str,
        destination_coordinate: str,
        origin_point: tuple[float, float],
        destination_point: tuple[float, float],
        data: dict[str, Any],
    ) -> RoutePlan:
        """解析骑行（v4）响应。"""
        paths = data.get("paths")
        if not isinstance(paths, list) or not paths or not isinstance(paths[0], dict):
            raise TrafficUpstreamError(
                "未能规划出骑行路线，请检查起点和终点是否可达或距离是否过远。"
            )
        first_path = paths[0]

        steps = self._parse_route_steps(first_path.get("steps"))
        limit = _STEP_LIMITS["bicycling"]
        steps_truncated = len(steps) > limit
        if steps_truncated:
            steps = steps[:limit]

        duration_s = _as_int(first_path.get("duration"))
        return RoutePlan(
            mode="bicycling",
            origin=origin_coordinate,
            destination=destination_coordinate,
            origin_lng=origin_point[0],
            origin_lat=origin_point[1],
            destination_lng=destination_point[0],
            destination_lat=destination_point[1],
            distance_m=_as_int(first_path.get("distance")),
            duration_s=duration_s,
            duration_text=_format_duration(duration_s),
            steps=steps,
            steps_truncated=steps_truncated,
        )

    def _parse_transit(
        self,
        origin_coordinate: str,
        destination_coordinate: str,
        origin_point: tuple[float, float],
        destination_point: tuple[float, float],
        payload: dict[str, Any],
    ) -> RoutePlan:
        """解析公交（v3 transit/integrated）响应，最多保留 3 条方案。"""
        route_payload = payload.get("route")
        transits = route_payload.get("transits") if isinstance(route_payload, dict) else None
        if not isinstance(transits, list) or not transits:
            raise TrafficUpstreamError(
                "未能规划出公交路线，请检查起点和终点是否可达或换一种出行方式。"
            )

        plans: list[TransitPlan] = []
        for item in transits[:_TRANSIT_PLAN_LIMIT]:
            if not isinstance(item, dict):
                continue
            plans.append(self._parse_transit_plan(item))
        if not plans:
            raise TrafficUpstreamError("未能规划出公交路线，请稍后重试或换一种出行方式。")

        duration_s = plans[0].duration_s
        return RoutePlan(
            mode="transit",
            origin=origin_coordinate,
            destination=destination_coordinate,
            origin_lng=origin_point[0],
            origin_lat=origin_point[1],
            destination_lng=destination_point[0],
            destination_lat=destination_point[1],
            duration_s=duration_s,
            duration_text=_format_duration(duration_s),
            transits=plans,
        )

    def _parse_transit_plan(self, item: dict[str, Any]) -> TransitPlan:
        """解析一条公交方案（segments → 步行 / 公交 步骤）。"""
        steps: list[TransitStep] = []
        segments = item.get("segments")
        if isinstance(segments, list):
            for segment in segments:
                if isinstance(segment, dict):
                    self._collect_transit_steps(segment, steps)

        return TransitPlan(
            duration_s=_as_int(item.get("duration")),
            cost_yuan=_as_float(item.get("cost")),
            walking_distance_m=_as_int(item.get("walking_distance")),
            steps=steps,
        )

    def _collect_transit_steps(self, segment: dict[str, Any], steps: list[TransitStep]) -> None:
        """把一段换乘拆成可读步骤：walking / bus / railway / taxi。"""
        walking = segment.get("walking")
        if isinstance(walking, dict):
            distance = _as_int(walking.get("distance"))
            instruction = f"步行 {distance} 米" if distance is not None else "步行前往下一站"
            steps.append(TransitStep(type="walk", instruction=instruction))

        bus = segment.get("bus")
        if isinstance(bus, dict):
            buslines = bus.get("buslines")
            if isinstance(buslines, list):
                for busline in buslines:
                    if not isinstance(busline, dict):
                        continue
                    steps.append(TransitStep(type="bus", instruction=self._bus_instruction(busline)))

        railway = segment.get("railway")
        if isinstance(railway, dict):
            steps.append(TransitStep(type="railway", instruction=self._railway_instruction(railway)))

        taxi = segment.get("taxi")
        if isinstance(taxi, dict):
            distance = _as_int(taxi.get("distance"))
            instruction = f"打车 {distance} 米" if distance is not None else "打车前往目的地"
            steps.append(TransitStep(type="taxi", instruction=instruction))

    @staticmethod
    def _stop_name(value: Any) -> str:
        """从 {"name": ...} 形式的上/下车站点里取站点名。"""
        if isinstance(value, dict):
            return _as_text(value.get("name"))
        return _as_text(value)

    def _bus_instruction(self, busline: dict[str, Any]) -> str:
        """公交段文案：乘坐 3路（西湖站 → 武林门站，5站）。"""
        name = _as_text(busline.get("name")) or "公交"
        departure = self._stop_name(busline.get("departure_stop"))
        arrival = self._stop_name(busline.get("arrival_stop"))
        via_num = _as_int(busline.get("via_num"))

        if departure and arrival:
            stops = f"，{via_num}站" if via_num is not None else ""
            return f"乘坐 {name}（{departure} → {arrival}{stops}）"
        return f"乘坐 {name}"

    def _railway_instruction(self, railway: dict[str, Any]) -> str:
        """火车段文案：乘坐 G1234（杭州东站 → 上海虹桥站）。"""
        name = _as_text(railway.get("name")) or "火车"
        departure = self._stop_name(railway.get("departure_stop"))
        arrival = self._stop_name(railway.get("arrival_stop"))
        if departure and arrival:
            return f"乘坐 {name}（{departure} → {arrival}）"
        return f"乘坐 {name}"

    @staticmethod
    def _parse_route_steps(raw_steps: Any) -> list[RouteStep]:
        """解析 steps 数组；跳过非 dict 项，traffic_status 取 tmcs 里的 status。"""
        if not isinstance(raw_steps, list):
            return []
        steps: list[RouteStep] = []
        for item in raw_steps:
            if not isinstance(item, dict):
                continue
            traffic_status: str | None = None
            tmcs = item.get("tmcs")
            if isinstance(tmcs, list):
                for tmc in tmcs:
                    if not isinstance(tmc, dict):
                        continue
                    status = _as_text(tmc.get("status"))
                    if status:
                        traffic_status = status
                        break
            steps.append(
                RouteStep(
                    instruction=_as_text(item.get("instruction")),
                    road=_as_text(item.get("road")),
                    distance_m=_as_int(item.get("distance")),
                    duration_s=_as_int(item.get("duration")),
                    traffic_status=traffic_status,
                    polyline=_as_text(item.get("polyline")),
                )
            )
        return steps

    @staticmethod
    def _count_traffic_lights(value: Any) -> int | None:
        """高德的 traffic_lights 可能是坐标数组，也可能直接是数量。"""
        if isinstance(value, list):
            return len(value)
        return _as_int(value)
