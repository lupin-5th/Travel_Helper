"""SSE 事件模型。

事件协议见 ``docs/api-contract.md`` 第 3 节：

| event    | data                                          | 触发时机                      |
| -------- | --------------------------------------------- | ----------------------------- |
| ``status`` | ``{"phase": "thinking"\|"streaming"\|"tool"}`` | 开始 / 首个 token / 调用工具  |
| ``chunk``  | ``{"content": "..."}``                        | 模型输出的增量文本            |
| ``tool``   | ``{"id","tool","status","detail"}``           | 工具 running/completed/failed |
| ``done``   | ``{}``                                        | 正常结束                      |
| ``error``  | ``{"message": "..."}``                        | 失败（文案已脱敏）            |

目前后端只发出上面五种；结构化数据（``itinerary`` / ``budget`` / ``map``）
在后续功能里补上即可，前端解析器已就绪。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

__all__ = ["AssistantPhase", "SseEvent", "ToolStatus"]

AssistantPhase = Literal["thinking", "streaming", "tool"]
ToolStatus = Literal["running", "completed", "failed"]


@dataclass(frozen=True, slots=True)
class SseEvent:
    """一条待编码的 SSE 消息：``event`` 是事件名，``data`` 会被编码成 JSON。"""

    event: str
    data: dict[str, Any]
