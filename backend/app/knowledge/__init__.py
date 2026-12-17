"""知识库（RAG）：攻略 / 心得两个向量集合的接入。

对外主要入口：

- :func:`app.knowledge.service.get_knowledge_runtime`：聊天检索节点与知识库 API 共用；
- :func:`app.knowledge.service.warmup_knowledge`：启动时后台预热嵌入模型；
- :mod:`app.knowledge.ingest`：``python -m app.knowledge.ingest --all --recreate`` 入库。

灌数据流程见 ``backend/app/knowledge/README.md``。
"""

from __future__ import annotations

from app.knowledge.schemas import (
    KIND_DIRS,
    KIND_GUIDE,
    KIND_INSIGHTS,
    KIND_LABELS,
    KnowledgeContext,
    KnowledgeHit,
    kind_label,
)
from app.knowledge.service import (
    KnowledgeRuntime,
    get_knowledge_runtime,
    reset_knowledge_runtime,
    warmup_knowledge,
)

__all__ = [
    "KIND_DIRS",
    "KIND_GUIDE",
    "KIND_INSIGHTS",
    "KIND_LABELS",
    "KnowledgeContext",
    "KnowledgeHit",
    "KnowledgeRuntime",
    "get_knowledge_runtime",
    "kind_label",
    "reset_knowledge_runtime",
    "warmup_knowledge",
]
