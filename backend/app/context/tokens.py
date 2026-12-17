"""Token 估算（与具体模型的分词器无关）。

LangChain 的 ``count_tokens_approximately`` 统一按「4 字符 ≈ 1 token」估算，
对中文会低估约 4 倍。这里按字符类型分别估算：

- CJK 字符：按 1 token / 字（偏保守，宁可早一点压缩）；
- 其他字符：按 0.25 token / 字符；
- 每条消息再加 4 token 的固定开销（角色与分隔符）。

它是**估算**，不是某个模型的精确分词结果；触发阈值留了 20% 余量来吸收误差。
需要精确计数时，把 :func:`count_tokens` 换成模型自己的分词器即可。
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Iterable

from langchain_core.messages import AIMessage, BaseMessage, ToolMessage

__all__ = ["count_message_tokens", "count_tokens", "estimate_text_tokens"]

_CJK_PATTERN = re.compile(r"[\u3000-\u303f\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\uff00-\uffef]")
_TOKENS_PER_CJK_CHAR = 1.0
_TOKENS_PER_OTHER_CHAR = 0.25
_TOKENS_PER_MESSAGE = 4


def estimate_text_tokens(text: str) -> int:
    """估算一段文本的 token 数。"""
    if not text:
        return 0
    cjk = len(_CJK_PATTERN.findall(text))
    other = len(text) - cjk
    return math.ceil(cjk * _TOKENS_PER_CJK_CHAR + other * _TOKENS_PER_OTHER_CHAR)


def count_message_tokens(message: BaseMessage) -> int:
    """估算一条消息的 token 数（正文 + 工具调用参数 + 工具调用 id + 固定开销）。"""
    tokens = _TOKENS_PER_MESSAGE + estimate_text_tokens(str(message.text))
    if isinstance(message, AIMessage) and message.tool_calls:
        tokens += estimate_text_tokens(
            json.dumps(message.tool_calls, ensure_ascii=False, default=str)
        )
    if isinstance(message, ToolMessage) and message.tool_call_id:
        tokens += estimate_text_tokens(message.tool_call_id)
    return tokens


def count_tokens(messages: Iterable[BaseMessage]) -> int:
    """估算消息列表的总 token 数。

    签名与 ``langchain_core.messages.utils.trim_messages(token_counter=...)`` 兼容。
    """
    return sum(count_message_tokens(message) for message in messages)
