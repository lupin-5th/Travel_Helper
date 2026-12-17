"""上下文压缩：把较早的消息压成一段**增量摘要**。

设计参考 LangChain 的 ``SummarizationMiddleware``：

- 摘要提示词按「角色 / 目标 / 指令 / 小节」组织，要求模型只输出摘要正文；
- 增量压缩：把「已有摘要」和「新增的待压缩消息」一起交给模型，产出新的完整摘要；
- 摘要调用使用非流式 ``ainvoke``，并打上 ``lc_source=summarization`` 标记，
  runner 不会把它的 token 当作回答推给前端；
- 摘要输入本身超出模型窗口时（``ContextOverflowError``），砍掉中段再试一次。

与 LangChain 不同的是：摘要不写进图状态，而是持久化到 SQLite（见 ``conversation``），
这样下一轮对话、以及同一轮里的多次工具调用都能复用同一份摘要。
"""

from __future__ import annotations

import logging
from collections.abc import Sequence

from langchain_core.exceptions import ContextOverflowError
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import BaseMessage
from langchain_core.messages.utils import get_buffer_string
from langgraph.constants import TAG_NOSTREAM

from app.context.tokens import estimate_text_tokens

__all__ = ["SUMMARY_PROMPT", "SUMMARY_RUN_NAME", "SUMMARY_SOURCE", "summarize"]

logger = logging.getLogger(__name__)

SUMMARY_SOURCE = "summarization"
"""压缩调用的 metadata 标记。"""

SUMMARY_RUN_NAME = "context_summary"
"""压缩调用的 run name（runner 用它和上面的标记一起识别摘要调用）。"""

_SUMMARY_CONFIG = {
    "tags": [TAG_NOSTREAM],
    "metadata": {"lc_source": SUMMARY_SOURCE},
    "run_name": SUMMARY_RUN_NAME,
}

SUMMARY_PROMPT = """<role>
对话上下文提取助手
</role>

<primary_objective>
你的唯一目标是从下面的对话历史中提取最重要、最相关的信息，生成一份可以取代原历史的摘要。
</primary_objective>

<objective_information>
对话历史即将超出模型可接受的输入长度。这份摘要会取代下面的对话历史，
所以只保留对继续完成用户目标最重要的内容。
</objective_information>

<instructions>
请按以下小节组织摘要，每一节都要填写；没有内容时写「无」：

## 用户意图
用户的核心目标与需求：目的地、出行时间与天数、同行人、偏好、预算等。

## 已确认的信息
已经确定的结论、行程安排、预算、选择与理由，以及被否决的方案和原因。

## 待办
还有哪些问题没有回答、哪些事情还没有做。

写作要求：
- 只保留事实与结论，不寒暄，不逐句复述对话。
- 保留具体的地名、日期、金额、人数等关键信息，不要改写成模糊说法。
- 不要编造对话里没有出现的信息。
- 全文控制在 {max_tokens} tokens 以内。
- 直接输出摘要正文，前后不要加任何说明。
</instructions>

<previous_summary>
之前的摘要（如果有）：
{previous_summary}
</previous_summary>

<messages>
需要压缩的对话：
{messages}
</messages>"""


def _truncate_middle(text: str, keep_chars: int) -> str:
    """保留开头 1/4 与结尾 3/4，砍掉中段（开头通常交代了目标，结尾最新）。"""
    if keep_chars <= 0 or len(text) <= keep_chars:
        return text
    head = keep_chars // 4
    tail = keep_chars - head
    return f"{text[:head]}\n\n[... 中间部分已省略 ...]\n\n{text[-tail:]}"


def _render(transcript: str, previous_summary: str | None, max_tokens: int) -> str:
    return SUMMARY_PROMPT.format(
        previous_summary=previous_summary or "（无）",
        messages=transcript,
        max_tokens=max_tokens,
    )


async def summarize(
    model: BaseChatModel,
    messages: Sequence[BaseMessage],
    previous_summary: str | None,
    *,
    max_tokens: int,
    input_tokens: int,
) -> str:
    """把 ``messages`` 合并进 ``previous_summary``，返回新的摘要文本。

    ``max_tokens`` 是摘要的长度预算；``input_tokens`` 是单次调用最多输入的对话量，
    超过时先砍掉对话中段（待压缩消息里最早的部分通常已经在旧摘要里了）。
    """
    transcript = get_buffer_string(list(messages), format="xml")
    transcript_tokens = estimate_text_tokens(transcript)
    if transcript_tokens > input_tokens:
        reduced = _truncate_middle(transcript, len(transcript) * input_tokens // transcript_tokens)
        logger.info("待压缩对话约 %d tokens，超过摘要输入上限 %d，截断为 %d 字符", transcript_tokens, input_tokens, len(reduced))
        transcript = reduced

    try:
        response = await model.ainvoke(_render(transcript, previous_summary, max_tokens), config=_SUMMARY_CONFIG)
    except ContextOverflowError:
        reduced = _truncate_middle(transcript, max(1, len(transcript) // 2))
        logger.warning("摘要输入超出模型窗口，截断到 %d 字符后重试", len(reduced))
        response = await model.ainvoke(_render(reduced, previous_summary, max_tokens), config=_SUMMARY_CONFIG)

    summary = str(response.text).strip()
    if not summary:
        raise ValueError("模型返回了空摘要")
    return summary
