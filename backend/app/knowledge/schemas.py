"""知识库（RAG）的数据结构。

分三类资料：

- ``guide``（攻略）：可执行的行程 / 票价 / 路线 / 美食清单，来自
  ``knowledge/Travel_Guide/<city>/docs/``；
- ``insights``（心得）：游记与体验，来自 ``knowledge/Travel_Insights/<city>/docs/``。

这里的对象都是**纯数据**，不依赖 Qdrant / torch，方便单元测试直接构造。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

__all__ = [
    "EMBEDDING_MODEL_ID",
    "KIND_DIRS",
    "KIND_LABELS",
    "Chunk",
    "ChunkKind",
    "Document",
    "IngestReport",
    "KnowledgeContext",
    "KnowledgeHit",
    "KIND_GUIDE",
    "KIND_INSIGHTS",
    "kind_dir_name",
    "kind_label",
]

ChunkKind = Literal["guide", "insights"]

KIND_GUIDE: ChunkKind = "guide"
KIND_INSIGHTS: ChunkKind = "insights"

KIND_DIRS: dict[str, str] = {
    KIND_GUIDE: "Travel_Guide",
    KIND_INSIGHTS: "Travel_Insights",
}
"""资料类型 → ``knowledge/`` 下的目录名（与现有语料目录保持一致）。"""

KIND_LABELS: dict[str, str] = {
    KIND_GUIDE: "攻略",
    KIND_INSIGHTS: "心得",
}
"""资料类型 → 中文名（提示词与前端展示用）。"""

EMBEDDING_MODEL_ID = "jina-clip-v2-text"
"""写入 payload 的嵌入模型标识；换模型或换维度时必须重建索引。"""


def kind_label(kind: str) -> str:
    """资料类型的中文名；未知类型原样返回。"""
    return KIND_LABELS.get(kind, kind)


def kind_dir_name(kind: str) -> str:
    """资料类型对应的目录名；未知类型抛 ``ValueError``。"""
    try:
        return KIND_DIRS[kind]
    except KeyError as exc:  # pragma: no cover - 调用方已校验
        raise ValueError(f"未知的资料类型：{kind}") from exc


@dataclass(frozen=True)
class Document:
    """一篇源文档（一个 Markdown / TXT 文件）。"""

    kind: ChunkKind
    city: str
    """城市显示名，例如「济南」。用于 Qdrant payload 过滤与引用。"""
    city_slug: str
    """城市目录名（小写），例如 ``jinan``；也是点 id 的一部分。"""
    title: str
    """文档标题（一级标题或文件名），引用时显示。"""
    relative_path: str
    """相对仓库根目录的路径，例如 ``Travel_Guide/jinan/docs/济南三天两晚旅游攻略.md``。"""
    text: str
    source_urls: tuple[str, ...] = ()
    """正文里出现过的外链（清洗 Markdown 时收集），用于溯源。"""

    @property
    def source_label(self) -> str:
        """引用标签，例如「攻略·济南 济南三天两晚旅游攻略」。"""
        return f"{kind_label(self.kind)}·{self.city} {self.title}"


@dataclass(frozen=True)
class Chunk:
    """一个可检索的片段。"""

    document: Document
    index: int
    section: str
    """所在小节标题（如「Day1｜泉水核心线」）；游记无小节时为空串。"""
    text: str

    @property
    def char_len(self) -> int:
        return len(self.text)

    @property
    def citation(self) -> str:
        """片段级引用标签，例如「攻略·济南 Day1｜泉水核心线」。"""
        if self.section:
            return f"{kind_label(self.document.kind)}·{self.document.city} {self.section}"
        return f"{kind_label(self.document.kind)}·{self.document.city} {self.document.title}"

    def payload(self) -> dict[str, Any]:
        """写入 Qdrant 的 payload（检索、引用、前端列表都从这里取）。"""
        return {
            "kind": self.document.kind,
            "city": self.document.city,
            "city_slug": self.document.city_slug,
            "doc": self.document.title,
            "doc_path": self.document.relative_path,
            "section": self.section,
            "chunk_index": self.index,
            "text": self.text,
            "char_len": self.char_len,
            "source_urls": list(self.document.source_urls),
            "embedding_model": EMBEDDING_MODEL_ID,
        }


@dataclass(frozen=True)
class KnowledgeHit:
    """一条召回结果。"""

    point_id: str
    kind: str
    city: str
    doc: str
    section: str
    text: str
    score: float
    source_urls: tuple[str, ...] = ()
    vector: tuple[float, ...] = ()
    """Qdrant 返回的向量（用于 MMR 去冗余）；不带向量时为空。"""

    @property
    def citation(self) -> str:
        """引用标签（写进提示词，模型回答时用它标注来源）。"""
        if self.section:
            return f"{kind_label(self.kind)}·{self.city} {self.section}"
        return f"{kind_label(self.kind)}·{self.city} {self.doc}"

    @classmethod
    def from_point(cls, point: Any, *, with_vector: bool = False) -> KnowledgeHit | None:
        """由 Qdrant 的 ``ScoredPoint`` 构造；payload 不完整时返回 ``None``。"""
        payload = getattr(point, "payload", None) or {}
        text = str(payload.get("text") or "").strip()
        if not text:
            return None
        source_urls = payload.get("source_urls") or []
        vector = ()
        raw_vector = getattr(point, "vector", None) if with_vector else None
        if isinstance(raw_vector, list) and raw_vector:
            vector = tuple(float(value) for value in raw_vector)
        return cls(
            point_id=str(getattr(point, "id", "")),
            kind=str(payload.get("kind") or ""),
            city=str(payload.get("city") or ""),
            doc=str(payload.get("doc") or ""),
            section=str(payload.get("section") or ""),
            text=text,
            score=float(getattr(point, "score", 0.0) or 0.0),
            source_urls=tuple(str(url) for url in source_urls if url),
            vector=vector,
        )


@dataclass(frozen=True)
class KnowledgeContext:
    """一次检索的完整结果（给 LangGraph 节点 / 提示词用）。"""

    query: str
    block: str
    """要注入系统提示词的文本块；空串表示本轮不注入（RAG 未启用）。"""
    hits: list[KnowledgeHit] = field(default_factory=list)
    attempted: bool = True
    reason: str = ""
    """``ok`` / ``empty`` / ``unavailable`` / ``disabled`` / ``timeout``。"""
    elapsed_ms: int = 0

    @property
    def counts(self) -> dict[str, int]:
        """各资料类型的命中数，例如 ``{"guide": 3, "insights": 1}``。"""
        counters: dict[str, int] = {}
        for hit in self.hits:
            counters[hit.kind] = counters.get(hit.kind, 0) + 1
        return counters

    def summary(self) -> dict[str, Any]:
        """给 SSE ``tool`` 事件 / 日志用的紧凑摘要。"""
        return {
            "hits": len(self.hits),
            "kinds": self.counts,
            "reason": self.reason,
            "elapsedMs": self.elapsed_ms,
        }


@dataclass
class IngestReport:
    """入库结果统计（CLI 打印 + API 返回）。"""

    kind: str
    collection: str
    documents: int = 0
    chunks: int = 0
    cities: list[str] = field(default_factory=list)
    skipped: int = 0
    elapsed_ms: int = 0

    def as_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "collection": self.collection,
            "documents": self.documents,
            "chunks": self.chunks,
            "cities": list(self.cities),
            "skipped": self.skipped,
            "elapsedMs": self.elapsed_ms,
        }
