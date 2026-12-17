"""心知天气模块的领域异常。

约定：``SeniverseClient`` 只抛本模块异常；``tools`` 捕获后转成
``{"ok": false, "error": "..."}`` JSON 字符串，保证异常不会冒泡到 LangGraph。
"""

from __future__ import annotations

__all__ = ["WeatherError", "WeatherNotConfiguredError", "WeatherUpstreamError"]


class WeatherError(Exception):
    """心知天气模块异常基类。"""


class WeatherNotConfiguredError(WeatherError):
    """未配置心知天气 API Key（请求配置与服务端 ``backend/.env`` 都为空）。"""


class WeatherUpstreamError(WeatherError):
    """心知天气上游异常：网络 / HTTP / 业务错误码 / 返回体不合法。"""
