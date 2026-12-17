"""Tavily 搜索的数据结构（字段与工具返回 JSON 一一对应）。"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

__all__ = ["SearchItem", "SearchResult"]


class SearchItem(BaseModel):
    """一条搜索结果。"""

    title: str = ""
    """网页标题（已去除首尾空白）。"""

    url: str = ""
    """网页链接（原样保留，不做改写）。"""

    content: str = ""
    """正文摘要（去空白后最多 1200 字，超出追加「…（已截断）」）。"""

    score: float | None = None
    """Tavily 给出的相关度分数（0~1），缺失时为 None。"""


class SearchResult(BaseModel):
    """一次 Tavily 搜索的完整结果。"""

    query: str
    """实际发出的检索词。"""

    answer: str | None = None
    """Tavily 生成的归纳答案；未请求或没有答案时为 None。"""

    results: list[SearchItem] = Field(default_factory=list)
    """搜索结果列表；空列表也是成功结果（模型可换 query 再搜）。"""

    response_time: float | None = None
    """Tavily 侧耗时（秒）。"""

    request_id: str | None = None
    """Tavily 请求 ID，便于排查问题。"""

    @property
    def result_count(self) -> int:
        """结果条数。"""
        return len(self.results)

    def to_payload(self) -> dict[str, Any]:
        """转成 Agent 工具返回的紧凑字典（不含任何密钥）。"""
        return {
            "ok": True,
            "query": self.query,
            "answer": self.answer,
            "results": [item.model_dump() for item in self.results],
            "result_count": self.result_count,
            "response_time": self.response_time,
        }
