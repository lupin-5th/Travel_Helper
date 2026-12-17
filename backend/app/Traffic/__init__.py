"""高德地图（Amap）第三方服务模块。

为 Agent 提供两个工具：

- amap_geocode：地理编码（地址 → 经纬度）
- amap_route：路线规划（驾车 / 步行 / 公交 / 骑行，含距离、耗时、路况、步骤）

模块结构：

- exceptions.py：领域异常（TrafficError / TrafficNotConfiguredError / TrafficUpstreamError）
- schemas.py：接口返回值的内部数据模型
- client.py：高德 Web 服务客户端 + Key 解析
- tools.py：LangChain async 工具与工厂函数

Agent 侧只需要：build_traffic_tools(config, transport=None) -> list[BaseTool]
没有配置高德 Key 时返回空列表（不抛错）。
"""

from __future__ import annotations

from app.Traffic.client import AmapClient, resolve_api_key
from app.Traffic.exceptions import (
    TrafficError,
    TrafficNotConfiguredError,
    TrafficUpstreamError,
)
from app.Traffic.tools import build_traffic_tools

__all__ = [
    "AmapClient",
    "TrafficError",
    "TrafficNotConfiguredError",
    "TrafficUpstreamError",
    "build_traffic_tools",
    "resolve_api_key",
]
