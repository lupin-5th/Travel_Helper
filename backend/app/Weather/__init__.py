"""心知天气（Seniverse）第三方服务模块。

对外只暴露四类东西：

- :class:`SeniverseClient`：三个只读接口的异步客户端；
- :func:`resolve_api_key`：解析「请求配置 > backend/.env」的 API Key；
- :func:`build_weather_tools`：构造两个 LangChain 工具（未配 Key 时返回 ``[]``）；
- 三个领域异常：``WeatherError`` / ``WeatherNotConfiguredError`` / ``WeatherUpstreamError``。

工具注册由主 Agent 在 ``app/services/tools/__init__.py`` 里完成，本模块不修改共享文件。
"""

from __future__ import annotations

from app.Weather.client import SeniverseClient, resolve_api_key
from app.Weather.exceptions import WeatherError, WeatherNotConfiguredError, WeatherUpstreamError
from app.Weather.tools import build_weather_tools

__all__ = [
    "SeniverseClient",
    "WeatherError",
    "WeatherNotConfiguredError",
    "WeatherUpstreamError",
    "build_weather_tools",
    "resolve_api_key",
]
