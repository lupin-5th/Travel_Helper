"""高德地图 Agent 工具（LangChain async tools）。

对模型暴露两个工具（名字固定，系统提示词 / 前端都按名字展示）：

- amap_geocode：地点 → 经纬度（高德地理编码 v3）
- amap_route：起点 → 终点路线规划（驾车 / 步行 / 公交 / 骑行）

约定（与项目其它第三方工具模块一致）：

1. 工具返回**紧凑 JSON 字符串**（json.dumps(..., ensure_ascii=False)），
   Graph / 前端只读这个字符串，不需要再解析成对象；
2. 工具内部捕获本模块的领域异常，返回 {"ok": false, "error": "可读中文"}，
   **绝不向 LangGraph 抛异常**（否则整轮对话会变成 error 事件）；
3. 错误文案里不会出现 API Key：上游报错在 client 层已脱敏；
4. 没有配置 Key 时 build_traffic_tools 返回空列表，Agent 只靠模型知识回答。
"""

from __future__ import annotations

import json
import logging
from typing import Any, Literal

import httpx
from langchain_core.tools import BaseTool, tool

from app.config import get_settings
from app.models.config import TravelConfig
from app.Traffic.client import AmapClient, resolve_api_key
from app.Traffic.exceptions import TrafficError, TrafficNotConfiguredError
from app.Traffic.schemas import RoutePlan

__all__ = ["build_traffic_tools"]

logger = logging.getLogger(__name__)

_GEOCODE_RESULT_LIMIT = 5
"""地理编码工具最多返回 5 条候选（更少更利于模型阅读）。"""


def _error_payload(message: str) -> str:
    """工具失败时统一的返回体：模型能读懂，前端可直接展示。"""
    return json.dumps({"ok": False, "error": message}, ensure_ascii=False)


def _route_payload(plan: RoutePlan, origin_input: str, destination_input: str) -> dict[str, Any]:
    """把 RoutePlan 转成工具契约里的紧凑字典。"""
    return {
        "ok": True,
        "mode": plan.mode,
        "origin": {"input": origin_input, "lng": plan.origin_lng, "lat": plan.origin_lat},
        "destination": {
            "input": destination_input,
            "lng": plan.destination_lng,
            "lat": plan.destination_lat,
        },
        "distance_m": plan.distance_m,
        "duration_s": plan.duration_s,
        "duration_text": plan.duration_text,
        "taxi_cost_yuan": plan.taxi_cost_yuan,
        "tolls_yuan": plan.tolls_yuan,
        "traffic_lights": plan.traffic_lights,
        "steps": [step.to_tool_dict() for step in plan.steps],
        "steps_truncated": plan.steps_truncated,
        "transits": [transit.to_tool_dict() for transit in plan.transits],
    }


def _unexpected_error(tool_name: str, error: Exception) -> str:
    """非领域异常兜底：只记录异常类型，绝不把堆栈 / 上游文本暴露给模型。"""
    logger.warning("高德工具 %s 出现非预期异常（%s），请检查代码逻辑。", tool_name, type(error).__name__)
    return _error_payload(f"调用高德 {tool_name} 时发生未知错误，请稍后重试。")


def _build_geocode_tool(client: AmapClient) -> BaseTool:
    """构造地理编码工具（绑定已经解析好 Key 的客户端）。"""

    @tool("amap_geocode")
    async def amap_geocode(address: str, city: str = "") -> str:
        """把地点名称 / 地址转换成经纬度坐标（高德地理编码）。

        什么时候用：
        - 用户提到某个景点、车站、酒店，需要用坐标在地图上标注或计算距离；
        - 路线工具报「没有找到坐标」时，可以先用本工具确认地名的正确写法。

        参数：
        - address：结构化地址或 POI 名称，例如「杭州西湖风景名胜区」「北京南站」。
        - city：可选，城市名 / adcode / citycode，用于缩小同名地点的范围（如「杭州」）。

        返回紧凑 JSON 字符串，成功形如：
        {"ok": true, "query": "杭州西湖", "count": 1, "results": [{"formatted_address": "...",
         "location": "120.146061,30.253233", "lng": 120.146061, "lat": 30.253233,
         "province": "浙江省", "city": "杭州市", "district": "西湖区", "adcode": "330106",
         "citycode": "0571", "level": "兴趣点"}]}
        失败时返回 {"ok": false, "error": "可读中文原因"}，此时不要编造坐标。
        """
        try:
            results = await client.geocode(address, city)
        except TrafficError as exc:
            return _error_payload(str(exc))
        except Exception as exc:  # noqa: BLE001 - 工具不允许向 LangGraph 抛异常
            return _unexpected_error("amap_geocode", exc)

        selected = results[:_GEOCODE_RESULT_LIMIT]
        payload = {
            "ok": True,
            "query": address,
            "count": len(selected),
            "results": [result.to_tool_dict() for result in selected],
        }
        return json.dumps(payload, ensure_ascii=False)

    return amap_geocode


def _build_route_tool(client: AmapClient) -> BaseTool:
    """构造路线规划工具（绑定已经解析好 Key 的客户端）。"""

    @tool("amap_route")
    async def amap_route(
        origin: str,
        destination: str,
        mode: Literal["driving", "walking", "transit", "bicycling"] = "driving",
        city: str = "",
    ) -> str:
        """规划两点之间的路线，返回距离、耗时、路况和分步导航（高德路径规划）。

        什么时候用：
        - 用户问「从 A 到 B 怎么走 / 多远 / 多久 / 打车多少钱 / 坐公交怎么换乘」；
        - 安排行程时估算景点之间的通行时间，判断一天能否走完。

        参数：
        - origin：起点，地址（如「杭州西湖」）或坐标（如 "120.15,30.26"）。
        - destination：终点，格式同 origin。
        - mode：出行方式，driving 驾车（默认）/ walking 步行 / transit 公交 / bicycling 骑行。
        - city：可选，城市名 / adcode / citycode；公交模式下作为城市参数，其它模式用于
          地址消歧。跨城公交建议传起点城市。

        返回紧凑 JSON 字符串，成功形如：
        {"ok": true, "mode": "driving",
         "origin": {"input": "杭州西湖", "lng": 120.15, "lat": 30.26},
         "destination": {"input": "杭州东站", "lng": 120.2, "lat": 30.29},
         "distance_m": 8387, "duration_s": 353, "duration_text": "5分53秒",
         "taxi_cost_yuan": 12.0, "tolls_yuan": 0.0, "traffic_lights": 8,
         "steps": [{"instruction": "沿北山街向西行驶", "road": "北山街",
                    "distance_m": 500, "duration_s": 60, "traffic_status": "畅通"}],
         "steps_truncated": false, "transits": []}
        公交模式额外在 transits 里给出最多 3 条方案（每条的 steps 是「步行 / 乘坐」）。
        失败时返回 {"ok": false, "error": "可读中文原因"}，请把原因转告用户，不要编造数据。
        """
        try:
            plan = await client.route(origin, destination, mode=mode, city=city)
        except TrafficError as exc:
            return _error_payload(str(exc))
        except Exception as exc:  # noqa: BLE001 - 工具不允许向 LangGraph 抛异常
            return _unexpected_error("amap_route", exc)

        return json.dumps(_route_payload(plan, origin, destination), ensure_ascii=False)

    return amap_route


def build_traffic_tools(
    config: TravelConfig | None = None,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> list[BaseTool]:
    """按配置构造高德工具列表。

    Key 优先级：请求配置 config.services.amapKey > backend/.env 的 AMAP_API_KEY。
    没有配置 Key（或 AMAP_BASE_URL 不合法）时返回空列表，不抛错——这样即使没配
    第三方服务，对话也能正常进行。

    :param config: 前端随请求带来的配置；None 表示只看 backend/.env。
    :param transport: 仅测试用，注入 httpx.MockTransport 伪造响应。
    :returns: [amap_geocode, amap_route]；未配置 Key 时为 []。
    """
    try:
        api_key = resolve_api_key(config)
        settings = get_settings()
        client = AmapClient(
            api_key,
            base_url=settings.amap_base_url,
            timeout=settings.third_party_timeout_seconds,
            transport=transport,
        )
    except TrafficNotConfiguredError as exc:
        logger.debug("高德地图工具未注册：%s", str(exc))
        return []

    return [_build_geocode_tool(client), _build_route_tool(client)]
