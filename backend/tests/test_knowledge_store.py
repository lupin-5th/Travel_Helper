"""Qdrant 存取层：建库、写入、过滤检索、统计、删除、维度校验。

用 ``QDRANT_PATH`` 本地嵌入式模式跑（conftest 已把路径指到 tmp），不需要部署 Qdrant 服务。
"""

from __future__ import annotations

import pytest

from app.knowledge.schemas import KIND_GUIDE, KIND_INSIGHTS
from app.knowledge.store import (
    KnowledgeIndexMismatchError,
    get_knowledge_store,
    reset_knowledge_store,
)


def _point(
    *,
    vector: list[float],
    city: str = "济南",
    slug: str = "jinan",
    section: str = "Day1",
    doc_path: str = "knowledge/Travel_Guide/jinan/docs/a.md",
    text: str = "片段内容",
    kind: str = KIND_GUIDE,
    ingested_at: str = "2026-12-09T00:00:00+00:00",
):
    import uuid

    from qdrant_client.models import PointStruct

    return PointStruct(
        id=str(uuid.uuid5(uuid.NAMESPACE_URL, f"{kind}:{doc_path}:{section}:{text}")),
        vector=vector,
        payload={
            "kind": kind,
            "city": city,
            "city_slug": slug,
            "doc": "文档",
            "doc_path": doc_path,
            "section": section,
            "chunk_index": 0,
            "text": text,
            "char_len": len(text),
            "source_urls": [],
            "embedding_model": "fake-embedder",
            "ingested_at": ingested_at,
        },
    )


@pytest.fixture
def store():
    reset_knowledge_store()
    store = get_knowledge_store()
    store.ensure_ready(8)
    yield store
    reset_knowledge_store()


def test_ensure_ready_creates_both_collections(store) -> None:
    assert store.collection_exists(KIND_GUIDE)
    assert store.collection_exists(KIND_INSIGHTS)
    assert store.collections[KIND_GUIDE] == "travel_guide"
    assert store.collections[KIND_INSIGHTS] == "travel_insights"
    # 幂等
    store.ensure_ready(8)


def test_ensure_ready_rejects_dimension_mismatch(store) -> None:
    with pytest.raises(KnowledgeIndexMismatchError):
        store.ensure_ready(16)


def test_upsert_and_search_with_city_filter(store) -> None:
    store.upsert(
        KIND_GUIDE,
        [
            _point(vector=[1, 0, 0, 0, 0, 0, 0, 0], text="趵突泉门票", section="门票"),
            _point(
                vector=[0, 1, 0, 0, 0, 0, 0, 0],
                city="青岛",
                slug="qingdao",
                text="青岛栈桥",
                doc_path="knowledge/Travel_Guide/qingdao/docs/b.md",
                section="栈桥",
            ),
        ],
    )
    hits = store.search(KIND_GUIDE, [1, 0, 0, 0, 0, 0, 0, 0], limit=5)
    assert len(hits) == 2
    assert hits[0].score > hits[1].score
    assert hits[0].text == "趵突泉门票"

    jinan_hits = store.search(KIND_GUIDE, [1, 0, 0, 0, 0, 0, 0, 0], limit=5, city="济南")
    assert [hit.text for hit in jinan_hits] == ["趵突泉门票"]

    with_vectors = store.search(KIND_GUIDE, [1, 0, 0, 0, 0, 0, 0, 0], limit=1, with_vectors=True)
    assert len(with_vectors[0].vector) == 8


def test_search_missing_collection_returns_empty() -> None:
    reset_knowledge_store()
    store = get_knowledge_store()
    # 不 ensure_ready：集合不存在
    assert store.search(KIND_GUIDE, [1.0] * 8, limit=3) == []
    reset_knowledge_store()


def test_list_entries_and_stats(store) -> None:
    store.upsert(
        KIND_GUIDE,
        [
            _point(
                vector=[1, 0, 0, 0, 0, 0, 0, 0],
                doc_path="knowledge/Travel_Guide/jinan/docs/a.md",
                ingested_at="2026-12-01T00:00:00+00:00",
            ),
            _point(
                vector=[0.9, 0.1, 0, 0, 0, 0, 0, 0],
                section="Day2",
                doc_path="knowledge/Travel_Guide/jinan/docs/a.md",
                ingested_at="2026-12-02T00:00:00+00:00",
            ),
            _point(
                vector=[0, 1, 0, 0, 0, 0, 0, 0],
                city="青岛",
                slug="qingdao",
                doc_path="knowledge/Travel_Guide/qingdao/docs/b.md",
            ),
        ],
    )
    entries = store.list_entries(KIND_GUIDE)
    by_city = {entry.city: entry for entry in entries}
    assert by_city["济南"].documents == 1
    assert by_city["济南"].chunks == 2
    assert by_city["济南"].updated_at == "2026-12-02T00:00:00+00:00"
    assert by_city["济南"].entry_id == "travel_guide:jinan"
    assert by_city["青岛"].documents == 1

    stats = store.stats(KIND_GUIDE)
    assert stats.documents == 2
    assert stats.chunks == 3
    assert stats.cities == {"济南": 2, "青岛": 1}
    assert store.indexed_city_slugs() == ["jinan", "qingdao"]


def test_delete_document_and_city(store) -> None:
    store.upsert(
        KIND_GUIDE,
        [
            _point(vector=[1, 0, 0, 0, 0, 0, 0, 0], doc_path="a.md", section="s1"),
            _point(vector=[0.9, 0.1, 0, 0, 0, 0, 0, 0], doc_path="a.md", section="s2"),
            _point(vector=[0.8, 0.2, 0, 0, 0, 0, 0, 0], doc_path="b.md", section="s3"),
        ],
    )
    store.delete_document(KIND_GUIDE, "a.md")
    assert store.stats(KIND_GUIDE).chunks == 1

    store.upsert(
        KIND_GUIDE,
        [
            _point(vector=[1, 0, 0, 0, 0, 0, 0, 0], doc_path="a.md", section="s1"),
            _point(vector=[0.8, 0.2, 0, 0, 0, 0, 0, 0], doc_path="b.md", section="s3"),
        ],
    )
    removed = store.delete_city(KIND_GUIDE, "济南")
    assert removed >= 2
    assert store.stats(KIND_GUIDE).chunks == 0
