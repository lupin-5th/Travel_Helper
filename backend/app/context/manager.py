"""上下文窗口管理：决定每次调用模型时实际发送哪些内容。

流程（参考 LangChain ``SummarizationMiddleware``，摘要改为持久化到 SQLite）：

1. 估算「系统提示词 + 已有摘要 + 未压缩消息」的 token；
2. 没超过触发阈值（默认窗口的 80%）→ 原样发送；
3. 超过 → 把较早的消息压成一段增量摘要（与旧摘要合并后落库），只保留最近的消息；
4. 压缩失败、或压缩后仍超出窗口 → 直接裁剪最早的消息，保证不超过窗口。

原始消息永远保留在 SQLite 里，压缩只影响"这次发给模型的内容"。
"""

from __future__ import annotations

import logging
from collections.abc import Sequence

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import BaseMessage, HumanMessage, SystemMessage

from app.context.compression import SUMMARY_SOURCE, summarize
from app.context.policy import ContextWindowPolicy, find_cutoff, trim_to_fit
from app.context.tokens import count_tokens
from app.conversation.store import ConversationStore, parse_db_message_id

__all__ = ["ContextManager", "build_summary_message"]

logger = logging.getLogger(__name__)


def build_summary_message(summary: str) -> HumanMessage:
    """摘要以一条「用户消息」的形式注入（与 LangChain 的做法一致）。"""
    return HumanMessage(
        content=f"以下是到目前为止的对话摘要：\n\n{summary}",
        additional_kwargs={"lc_source": SUMMARY_SOURCE},
    )


def _is_covered(message: BaseMessage, covered_id: int) -> bool:
    row_id = parse_db_message_id(getattr(message, "id", None))
    return row_id is not None and row_id <= covered_id


def _last_db_id(messages: Sequence[BaseMessage]) -> int | None:
    for message in reversed(messages):
        row_id = parse_db_message_id(getattr(message, "id", None))
        if row_id is not None:
            return row_id
    return None


class ContextManager:
    """按窗口策略为一次模型调用挑选输入。"""

    def __init__(self, store: ConversationStore, policy: ContextWindowPolicy) -> None:
        self._store = store
        self._policy = policy

    @property
    def policy(self) -> ContextWindowPolicy:
        return self._policy

    async def build_model_input(
        self,
        session_id: str,
        messages: Sequence[BaseMessage],
        *,
        model: BaseChatModel,
        system_prompt: str,
    ) -> list[BaseMessage]:
        """返回本次调用模型的消息列表：系统提示词 +（摘要）+ 未压缩的最近消息。

        ``messages`` 是图状态里的全部消息（库里的历史 + 本轮新产生的消息）；
        已被摘要覆盖的库消息会被剔除，摘要只需压缩一次、之后直接复用。
        """
        summary, covered_id = await self._store.load_summary(session_id)
        recent = [message for message in messages if not _is_covered(message, covered_id)]

        system_message = SystemMessage(content=system_prompt)
        summary_message = build_summary_message(summary) if summary else None
        overhead = count_tokens([system_message]) + (count_tokens([summary_message]) if summary_message else 0)

        total = overhead + count_tokens(recent)
        if total <= self._policy.trigger_tokens:
            return [system_message, *([summary_message] if summary_message else []), *recent]

        # ---- 超出触发阈值：压缩较早的消息 ----
        cutoff = find_cutoff(recent, self._policy.keep_tokens)
        to_summarize, preserved = recent[:cutoff], recent[cutoff:]
        if to_summarize:
            logger.info(
                "上下文压缩：session=%s 待压缩 %d 条消息（约 %d tokens）",
                session_id,
                len(to_summarize),
                count_tokens(to_summarize),
            )
            try:
                new_summary = await summarize(
                    model,
                    to_summarize,
                    summary,
                    max_tokens=self._policy.summary_budget_tokens,
                    input_tokens=self._policy.summary_input_tokens,
                )
            except Exception as exc:  # noqa: BLE001 - 压缩失败不应让对话失败，退回裁剪
                logger.warning("上下文压缩失败，改为裁剪（session=%s）：%s", session_id, type(exc).__name__)
                logger.debug("压缩失败详情", exc_info=True)
            else:
                covered = _last_db_id(to_summarize)
                if covered is not None and covered > covered_id:
                    await self._store.save_summary(session_id, new_summary, covered)
                    summary, covered_id = new_summary, covered
                    summary_message = build_summary_message(summary)
                    overhead = count_tokens([system_message, summary_message])
                    recent = preserved
                    logger.info(
                        "上下文压缩完成：session=%s 摘要约 %d tokens，保留最近 %d 条消息",
                        session_id,
                        count_tokens([summary_message]),
                        len(recent),
                    )
                else:
                    logger.warning("待压缩消息不在会话存储里，跳过压缩（session=%s）", session_id)

        # ---- 兜底：仍然超出窗口就硬裁剪 ----
        window = [system_message, *([summary_message] if summary_message else []), *recent]
        if count_tokens(window) > self._policy.max_tokens:
            trimmed = trim_to_fit(recent, self._policy.max_tokens - overhead)
            logger.warning(
                "压缩后仍超出窗口，裁剪掉最早的 %d 条消息（session=%s）",
                len(recent) - len(trimmed),
                session_id,
            )
            window = [system_message, *([summary_message] if summary_message else []), *trimmed]
        return window
