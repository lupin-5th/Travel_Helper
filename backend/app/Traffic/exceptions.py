"""高德地图模块的领域异常。

三个异常与 app/services/providers/base 里的模型供应商异常保持同样的设计：

- 所有异常都继承 TrafficError，str(exc) 是可以直接展示给用户的中文文案；
- 文案里不会出现 API Key（上游报错文本在包装前先过 redact_secrets）；
- 工具层只捕获 TrafficError，绝不把异常抛进 LangGraph。
"""

from __future__ import annotations

__all__ = ["TrafficError", "TrafficNotConfiguredError", "TrafficUpstreamError"]


class TrafficError(Exception):
    """高德地图模块错误基类。

    str(exc) 可以直接展示给用户：它一定是不含密钥的中文提示，
    并且会告诉用户下一步能做什么（填 Key / 检查网络 / 稍后重试 / 换个地址）。
    """


class TrafficNotConfiguredError(TrafficError):
    """配置缺失：没有填写高德 API Key，或服务端接口地址不是合法的 http(s) 地址。"""


class TrafficUpstreamError(TrafficError):
    """调用高德服务失败。

    覆盖：网络连不上、请求超时、HTTP 非 200、返回体不是合法 JSON、
    高德业务错误（Key 无效 / 超限 / 无权限 / 参数错误 / 无法规划路线）等。
    """
