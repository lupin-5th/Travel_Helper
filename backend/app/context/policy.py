"""上下文窗口策略：什么时候压缩、压缩后保留多少、压缩失败怎么兜底。

思路参考 LangChain 的 ``SummarizationMiddleware``（``trigger=("fraction", 0.8)``、
``keep=("fraction", 0.3)``、保护 AI/Tool 配对），裁剪直接复用它的 ``trim_messages``。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage
from langchain_core.messages.utils import trim_messages

from app.config import MAX_WINDOW_TOKENS, MIN_WINDOW_TOKENS, Settings, get_settings
from app.context.tokens import count_message_tokens, count_tokens

__all__ = [
    "MAX_WINDOW_TOKENS",
    "MIN_WINDOW_TOKENS",
    "ContextWindowPolicy",
    "find_cutoff",
    "safe_cutoff",
    "trim_to_fit",
]


@dataclass(frozen=True, slots=True)
class ContextWindowPolicy:
    """一次请求的上下文窗口策略。

    - ``max_tokens``：最大上下文窗口（系统提示词 + 摘要 + 历史消息的总预算）。
    - ``trigger_fraction``：估算用量超过窗口的多少比例时触发压缩。
    - ``keep_fraction``：压缩后保留多少比例的窗口给原始消息（其余变成摘要）。
    - ``summary_max_tokens``：摘要长度上限。
    - ``summary_input_tokens``：单次摘要调用最多输入多少 token 的对话。
    """

    max_tokens: int = 1_000_000
    trigger_fraction: float = 0.8
    keep_fraction: float = 0.3
    summary_max_tokens: int = 4000
    summary_input_tokens: int = 8000

    def __post_init__(self) -> None:
        if not MIN_WINDOW_TOKENS <= self.max_tokens <= MAX_WINDOW_TOKENS:
            raise ValueError(
                f"上下文窗口必须在 {MIN_WINDOW_TOKENS} ~ {MAX_WINDOW_TOKENS} tokens 之间，"
                f"当前为 {self.max_tokens}"
            )
        if not 0 < self.trigger_fraction <= 1:
            raise ValueError("触发比例必须在 (0, 1] 之间")
        if not 0 < self.keep_fraction < self.trigger_fraction:
            raise ValueError("保留比例必须大于 0 且小于触发比例")

    @classmethod
    def from_settings(
        cls,
        settings: Settings | None = None,
        *,
        max_tokens: int | None = None,
    ) -> ContextWindowPolicy:
        """从服务端配置构造；``max_tokens`` 用于单次请求覆盖窗口大小。"""
        settings = settings or get_settings()
        return cls(
            max_tokens=settings.context_window_tokens if max_tokens is None else max_tokens,
            trigger_fraction=settings.context_trigger_fraction,
            keep_fraction=settings.context_keep_fraction,
            summary_max_tokens=settings.context_summary_max_tokens,
            summary_input_tokens=settings.context_summary_input_tokens,
        )

    @property
    def trigger_tokens(self) -> int:
        return max(1, int(self.max_tokens * self.trigger_fraction))

    @property
    def keep_tokens(self) -> int:
        return max(1, int(self.max_tokens * self.keep_fraction))

    @property
    def summary_budget_tokens(self) -> int:
        """摘要的长度预算：不超过配置上限，也不超过窗口的 5%。"""
        return max(128, min(self.summary_max_tokens, self.max_tokens // 20))


def safe_cutoff(messages: Sequence[BaseMessage], cutoff: int) -> int:
    """保证切分点不会把「工具调用」和「工具结果」拆开。

    切分点落在工具结果上时，回退到发起该调用的 AI 消息；找不到就越过所有工具结果。
    """
    if cutoff >= len(messages) or not isinstance(messages[cutoff], ToolMessage):
        return cutoff

    tool_call_ids: set[str] = set()
    index = cutoff
    while index < len(messages) and isinstance(messages[index], ToolMessage):
        if messages[index].tool_call_id:
            tool_call_ids.add(messages[index].tool_call_id)
        index += 1

    for candidate in range(cutoff - 1, -1, -1):
        message = messages[candidate]
        if isinstance(message, AIMessage) and message.tool_calls:
            ids = {call.get("id") for call in message.tool_calls if call.get("id")}
            if tool_call_ids & ids:
                return candidate
    return index


def find_cutoff(messages: Sequence[BaseMessage], keep_tokens: int) -> int:
    """返回切分下标：``messages[:cutoff]`` 需要压缩，``messages[cutoff:]`` 原样保留。

    在保留预算内尽量多留最近的消息；最后一条消息（当前用户消息）一定会保留。
    """
    total = len(messages)
    if total == 0:
        return 0

    used = 0
    cutoff = total
    for index in range(total - 1, -1, -1):
        cost = count_message_tokens(messages[index])
        if cutoff < total and used + cost > keep_tokens:
            break
        used += cost
        cutoff = index
    return safe_cutoff(messages, cutoff)


def trim_to_fit(messages: Sequence[BaseMessage], max_tokens: int) -> list[BaseMessage]:
    """压缩后仍超出窗口时的兜底：直接丢掉最早的消息，但至少保留本轮用户消息。"""
    if not messages:
        return []
    trimmed = trim_messages(
        list(messages),
        max_tokens=max(max_tokens, 1),
        token_counter=count_tokens,
        strategy="last",
        start_on="human",
        include_system=False,
        allow_partial=False,
    )
    if trimmed:
        return trimmed
    for index in range(len(messages) - 1, -1, -1):
        if isinstance(messages[index], HumanMessage):
            return list(messages[index:])
    return [messages[-1]]
