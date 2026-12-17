"""Agent 工具注册表。

四类工具各自是独立包（功能解耦，方便单独维护 / 替换）：

| 能力 | 模块位置 | 工具 | 需要配置 |
| --- | --- | --- | --- |
| 高德地图 · 交通信息 | app/Traffic | amap_geocode / amap_route | AMAP_API_KEY |
| 心知天气 | app/Weather | xinzhi_weather / xinzhi_life_index | XINZHI_API_KEY |
| Tavily 联网搜索 | app/Web_Search | tavily_search | TAVILY_API_KEY |
| 行程 / 预算结构化 | app/artifacts | save_itinerary / save_budget | 无（有 sessionId 即可） |

Key 优先级：请求体 config.services.* > backend/.env > 空。
**没有配置 Key 的服务不会注册工具**：模型看不到对应工具，也就不会假装调用；
系统提示词（agents/prompts.py）只列出本轮真实可用的工具。

结构化工具只在有 sessionId 的对话请求里注册（runner 会传），它们把行程 / 预算写进
ArtifactStore，一轮回答结束后由 artifacts/pipeline.py 转成 SSE itinerary / budget / map 事件。
"""

from __future__ import annotations

import logging

from langchain_core.tools import BaseTool

from app.artifacts.tools import build_artifact_tools
from app.models.config import TravelConfig
from app.Traffic import build_traffic_tools
from app.Weather import build_weather_tools
from app.Web_Search import build_web_search_tools

__all__ = ["TOOL_LABELS", "load_tools"]

logger = logging.getLogger(__name__)

TOOL_LABELS: dict[str, str] = {
    "amap_geocode": "正在解析高德地图坐标",
    "amap_route": "请求高德地图路线",
    "xinzhi_weather": "正在查询心知天气",
    "xinzhi_life_index": "正在查询心知生活指数",
    "tavily_search": "正在调用 Tavily 搜索",
    "save_itinerary": "正在整理行程结构",
    "save_budget": "正在整理预算数据",
}
"""工具名 → 前端工具胶囊文案（SSE tool 事件的 label 字段）。"""


def load_tools(
    config: TravelConfig | None = None,
    *,
    session_id: str | None = None,
) -> list[BaseTool]:
    """按本次请求的配置返回启用的工具列表；未配置 Key 的服务自动跳过。

    :param config: 前端随请求带来的配置（Key 优先取这里）
    :param session_id: 当前会话 id；给出时额外注册行程 / 预算结构化工具
    """
    tools: list[BaseTool] = [
        *build_traffic_tools(config),
        *build_weather_tools(config),
        *build_web_search_tools(config),
    ]
    if session_id and session_id.strip():
        tools.extend(build_artifact_tools(session_id.strip()))
    logger.info("本轮启用工具：%s", [tool.name for tool in tools] or "无")
    return tools
