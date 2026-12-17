"""Agent 状态定义。"""

from __future__ import annotations

from langgraph.graph import MessagesState

__all__ = ["TravelAgentState"]


class TravelAgentState(MessagesState):
    """对话状态：消息列表 + 本轮知识库上下文。

    ``MessagesState`` 自带 ``messages: Annotated[list[AnyMessage], add_messages]``，
    新消息按 id 合并，不会重复追加。

    ``knowledge_context`` 由 ``retrieve`` 节点写入（**每轮覆盖**，不带 reducer），
    内容是已经拼好的「## 知识库参考」提示词片段；没有命中 / RAG 未启用时为空串。

    会话历史由前端随请求带来（见 ``docs/api-contract.md``），后端不落库；
    之后接入后端会话 API 时，在这里加字段即可。
    """

    knowledge_context: str
