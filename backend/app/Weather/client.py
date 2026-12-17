"""心知天气（Seniverse）v3 API 异步客户端。

三个只读接口（全部 GET，API Key 作为 query 参数 ``key``）：

- 实况：``/v3/weather/now.json``
- 逐日预报：``/v3/weather/daily.json``
- 生活指数：``/v3/life/suggestion.json``

官方文档：https://www.seniverse.com/docs

安全约定：

- Key 只保存在内存里，不写日志、不拼进任何错误文案；
- 上游返回的错误文本先过 :func:`app.security.redact_secrets` 脱敏，再截断到 200 字；
- 所有网络 / HTTP / 业务错误都转成 :class:`WeatherUpstreamError`，由工具层统一兜底。
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

import httpx

from app.config import get_settings
from app.models.config import TravelConfig
from app.security import redact_secrets
from app.Weather.exceptions import WeatherNotConfiguredError, WeatherUpstreamError
from app.Weather.schemas import DailyForecast, LifeSuggestion, NowWeather

__all__ = ["SeniverseClient", "clamp_days", "normalize_location", "resolve_api_key"]

_BODY_SNIPPET_LIMIT = 200
"""上游错误文本截断长度（脱敏之后计算）。"""

_NOT_CONFIGURED_MESSAGE = "未配置心知天气 API Key：请在设置页填写，或在 backend/.env 设置 XINZHI_API_KEY。"
"""未配置 Key 时的统一提示，产品文案在客户端与工具层共用。"""

_LANGUAGE = "zh-Hans"
"""心知天气返回语言：简体中文。"""

_UNIT = "c"
"""温度单位：摄氏度。"""

_MAX_FREE_DAYS = 3
"""免费版逐日预报最多 3 天。"""

_COLON_PATTERN = re.compile(r"^\s*(-?\d+(?:\.\d+)?)\s*:\s*(-?\d+(?:\.\d+)?)\s*$")
_COMMA_PATTERN = re.compile(r"^\s*(-?\d+(?:\.\d+)?)\s*[,，]\s*(-?\d+(?:\.\d+)?)\s*$")

_STATUS_CODE_MESSAGES: dict[str, str] = {
    "AP010001": "心知天气请求参数有误，请检查城市名或经纬度格式后重试。",
    "AP010002": "当前心知天气 API Key 没有该接口的访问权限，请在心知天气控制台确认套餐。",
    "AP010003": "心知天气 API Key 错误，请在设置页检查 Key 是否填写正确。",
    "AP010004": "心知天气签名错误，请确认 API Key 与签名配置是否匹配。",
    "AP010005": "心知天气接口不存在，请检查服务端 XINZHI_BASE_URL 配置是否正确。",
    "AP010006": "当前心知天气账号没有该地点的访问权限，请换一个城市或升级套餐。",
    "AP010008": "心知天气域名未绑定，请先在心知天气控制台绑定调用域名或服务器 IP。",
    "AP010010": "心知天气没有找到这个地点，请换一个城市名（例如「杭州」）后重试。",
    "AP010011": "心知天气无法根据 IP 定位城市，请直接指定城市名或经纬度。",
    "AP010012": "心知天气服务已过期，请到心知天气控制台续费或更换 API Key。",
    "AP010013": "心知天气访问量余额不足，请充值或稍后重试。",
    "AP010014": "心知天气请求频率超限，请稍后重试。",
    "AP010015": "心知天气暂不支持该城市的限行数据，请换一个城市或城市中心坐标。",
    "AP010017": "心知天气坐标超出支持范围，请检查经纬度是否正确。",
    "AP100001": "心知天气服务内部错误，请稍后重试。",
    "AP100002": "心知天气服务内部错误，请稍后重试。",
    "AP100003": "心知天气服务内部错误，请稍后重试。",
    "AP100004": "心知天气服务内部错误，请稍后重试。",
}
"""错误码 → 可操作的中文文案。"""


# --------------------------------------------------------------------------- #
# 地点归一化 / 天数夹取 / Key 解析                                            #
# --------------------------------------------------------------------------- #


def normalize_location(value: str) -> str:
    """把用户 / 模型给的地点归一化成心知天气支持的格式。

    心知天气支持：城市中文名 / 城市 ID / 拼音 / 经纬度（格式为 ``纬度:经度``）。
    模型经常把经纬度写成 ``经度,纬度``（百度 / 高德习惯）或 ``纬度,经度``，这里统一：

    - ``30.26:120.15``（纬度:经度）→ 原样返回；
    - ``120.15,30.26``（经度,纬度）→ 经度 > 60 判定为中国坐标，转成 ``30.26:120.15``；
    - ``30.26,120.15``（纬度,经度）→ 转成 ``30.26:120.15``；
    - 城市名 / 拼音 / 城市 ID → 原样返回。
    """
    text = str(value or "").strip()
    if not text:
        return text

    colon_match = _COLON_PATTERN.match(text)
    if colon_match:
        return f"{colon_match.group(1)}:{colon_match.group(2)}"

    comma_match = _COMMA_PATTERN.match(text)
    if comma_match:
        first, second = comma_match.group(1), comma_match.group(2)
        # 中国经度范围约为 73~135（> 60），纬度不会超过 60，据此识别「经度,纬度」写法。
        if abs(float(first)) > 60:
            return f"{second}:{first}"
        return f"{first}:{second}"

    return text


def clamp_days(days: int) -> int:
    """把预报天数夹到免费版支持的 1~3 天。"""
    try:
        value = int(days)
    except (TypeError, ValueError):
        return _MAX_FREE_DAYS
    return max(1, min(_MAX_FREE_DAYS, value))


def resolve_api_key(config: TravelConfig | None) -> str:
    """解析心知天气 API Key 优先级：请求配置 > ``backend/.env`` > 空（抛异常）。

    :param config: 前端随请求带来的配置，可能为 ``None``。
    :raises WeatherNotConfiguredError: 两处都没有配置 Key。
    """
    settings = get_settings()
    request_key = config.services.xinzhi_key.get_secret_value() if config is not None else ""
    api_key = request_key.strip() or settings.xinzhi_api_key.get_secret_value().strip()
    if not api_key:
        raise WeatherNotConfiguredError(_NOT_CONFIGURED_MESSAGE)
    return api_key


# --------------------------------------------------------------------------- #
# 客户端                                                                      #
# --------------------------------------------------------------------------- #


class SeniverseClient:
    """心知天气 v3 API 客户端（异步、只读、单例密钥）。

    ``transport`` 留给测试注入 :class:`httpx.MockTransport`；生产环境传 ``None``，
    由 ``httpx.AsyncClient`` 使用默认传输。
    """

    def __init__(
        self,
        api_key: str,
        *,
        base_url: str | None = None,
        timeout: float | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        settings = get_settings()
        api_key = api_key.strip()
        if not api_key:
            raise WeatherNotConfiguredError(_NOT_CONFIGURED_MESSAGE)

        self._api_key = api_key
        resolved_base_url = base_url if base_url is not None else settings.xinzhi_base_url
        self._base_url = resolved_base_url.strip().rstrip("/")
        self._timeout = float(timeout if timeout is not None else settings.third_party_timeout_seconds)
        self._transport = transport

    # ------------------------------ 公开接口 ------------------------------ #

    async def now(self, location: str) -> NowWeather:
        """查询实况天气。

        :param location: 已归一化的地点（城市名 / 城市 ID / 拼音 / ``纬度:经度``）。
        """
        payload = await self._get(
            "/v3/weather/now.json",
            {"location": location, "language": _LANGUAGE, "unit": _UNIT},
        )
        return NowWeather.from_payload(self._extract_result(payload, location))

    async def daily(self, location: str, days: int = 3, start: int = 0) -> DailyForecast:
        """查询逐日预报（免费版最多 3 天，多余天数会被夹取）。

        :param location: 已归一化的地点。
        :param days: 预报天数，自动夹到 1~3。
        :param start: 从今天起第几天开始（0 = 今天）。
        """
        payload = await self._get(
            "/v3/weather/daily.json",
            {
                "location": location,
                "language": _LANGUAGE,
                "unit": _UNIT,
                "start": str(max(0, int(start))),
                "days": str(clamp_days(days)),
            },
        )
        return DailyForecast.from_payload(self._extract_result(payload, location))

    async def life_suggestion(self, location: str) -> LifeSuggestion:
        """查询生活指数（穿衣 / 紫外线 / 旅游 / 感冒 / 运动 …）。

        :param location: 已归一化的地点。
        """
        payload = await self._get(
            "/v3/life/suggestion.json",
            {"location": location, "language": _LANGUAGE},
        )
        return LifeSuggestion.from_payload(self._extract_result(payload, location))

    # ------------------------------ 内部实现 ------------------------------ #

    async def _get(self, path: str, params: dict[str, str]) -> dict[str, Any]:
        """发起一次 GET 并返回 JSON dict；所有失败都转成 :class:`WeatherUpstreamError`。"""
        url = f"{self._base_url}{path}"
        query = {"key": self._api_key, **params}
        try:
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(self._timeout),
                transport=self._transport,
            ) as client:
                response = await client.get(url, params=query)
        except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
            raise WeatherUpstreamError("无法连接心知天气服务（网络异常），请检查网络后重试。") from exc
        except httpx.TimeoutException as exc:
            raise WeatherUpstreamError("心知天气接口请求超时，请稍后重试。") from exc
        except httpx.HTTPError as exc:
            raise WeatherUpstreamError("请求心知天气服务失败（网络异常），请检查网络后重试。") from exc

        if response.status_code != httpx.codes.OK:
            raise self._build_http_error(response)

        try:
            payload = response.json()
        except ValueError as exc:
            raise WeatherUpstreamError("心知天气返回的内容不是合法 JSON，请稍后重试。") from exc
        if not isinstance(payload, dict):
            raise WeatherUpstreamError("心知天气返回的数据格式不正确，请稍后重试。")
        return payload

    def _extract_result(self, payload: Mapping[str, Any], location: str) -> dict[str, Any]:
        """取出 ``results[0]``；为空时优先识别业务错误码。"""
        results = payload.get("results")
        if isinstance(results, list) and results:
            first = results[0]
            if isinstance(first, Mapping):
                return dict(first)
            raise WeatherUpstreamError("心知天气返回的数据格式不正确，请稍后重试。")

        status_code = payload.get("status_code")
        status_code_text = str(status_code).strip() if status_code is not None else ""
        if status_code_text:
            raise WeatherUpstreamError(self._describe_status_code(status_code_text, payload.get("status")))
        raise WeatherUpstreamError(f"心知天气没有返回「{location}」的数据，请换一个城市名。")

    def _build_http_error(self, response: httpx.Response) -> WeatherUpstreamError:
        """把非 200 响应转成可读错误：优先用 body 里的业务错误码映射。"""
        body: Any = None
        try:
            body = response.json()
        except ValueError:
            body = None
        if isinstance(body, Mapping):
            status_code = str(body.get("status_code") or "").strip()
            if status_code:
                return WeatherUpstreamError(self._describe_status_code(status_code, body.get("status")))
        snippet = redact_secrets(response.text, [self._api_key]).strip()[:_BODY_SNIPPET_LIMIT]
        return WeatherUpstreamError(f"心知天气返回 HTTP {response.status_code}：{snippet or '（无返回内容）'}")

    def _describe_status_code(self, status_code: str, status_text: Any = None) -> str:
        """把心知业务错误码翻译成可操作的中文文案（未知码展示上游原文 + 错误码）。"""
        message = _STATUS_CODE_MESSAGES.get(status_code)
        if message is not None:
            return message
        text = redact_secrets(str(status_text or "").strip(), [self._api_key])[:_BODY_SNIPPET_LIMIT]
        if text:
            return f"心知天气返回错误：{text}（错误码 {status_code}），请稍后重试或检查 API Key 配置。"
        return f"心知天气返回未知错误码 {status_code}，请稍后重试或检查 API Key 配置。"
