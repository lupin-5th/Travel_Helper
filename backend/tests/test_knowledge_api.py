"""知识库 API：列表 / 上传 / 检索 / 删除（假嵌入 + 临时 Qdrant + 临时语料目录）。"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.config import get_settings


@pytest.fixture
def client(monkeypatch, knowledge_docs):
    """打开 RAG、使用临时语料目录，构造 TestClient（lifespan 不预热：RAG_WARMUP=0）。"""
    monkeypatch.setenv("RAG_ENABLED", "1")
    get_settings.cache_clear()
    from app.main import app
    from app.knowledge.service import reset_knowledge_runtime

    reset_knowledge_runtime()
    with TestClient(app) as test_client:
        yield test_client
    reset_knowledge_runtime()


def test_list_collections_empty(client) -> None:
    response = client.get("/api/knowledge/collections")
    assert response.status_code == 200
    payload = response.json()
    assert payload["collections"] == []
    assert payload["available"] is True


def test_upload_list_search_delete(client) -> None:
    content = (
        "# 济南补充攻略\n\n## 住宿建议\n\n建议住在泉城广场、大明湖附近，多数核心景点步行可达。\n"
    )
    response = client.post(
        "/api/knowledge/documents",
        files={"file": ("补充攻略.md", content.encode("utf-8"), "text/markdown")},
        data={"city": "济南", "kind": "guide"},
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["ok"] is True
    assert payload["kind"] == "guide"
    assert payload["city"] == "济南"
    assert payload["chunkCount"] >= 1

    listing = client.get("/api/knowledge/collections").json()["collections"]
    entry = next(item for item in listing if item["kind"] == "guide")
    assert entry["city"] == "济南"
    assert entry["documentCount"] == 1
    assert entry["id"] == "travel_guide:jinan"

    found = client.post("/api/knowledge/search", json={"query": "济南住宿住在哪里"})
    assert found.status_code == 200
    hits = found.json()["hits"]
    assert hits
    assert any("泉城广场" in hit["text"] for hit in hits)

    deleted = client.delete(f"/api/knowledge/collections/{entry['id']}")
    assert deleted.status_code == 200
    assert deleted.json()["deleted"] >= 1
    assert client.get("/api/knowledge/collections").json()["collections"] == []


def test_upload_rejects_unsupported_types(client) -> None:
    response = client.post(
        "/api/knowledge/documents",
        files={"file": ("攻略.pdf", b"%PDF-1.4", "application/pdf")},
        data={"city": "济南", "kind": "guide"},
    )
    assert response.status_code == 400
    assert "Markdown" in response.json()["detail"]


def test_upload_rejects_bad_kind_and_empty_city(client) -> None:
    bad_kind = client.post(
        "/api/knowledge/documents",
        files={"file": ("a.md", "# 标题\n\n内容\n", "text/markdown")},
        data={"city": "济南", "kind": "unknown"},
    )
    assert bad_kind.status_code == 400

    empty_city = client.post(
        "/api/knowledge/documents",
        files={"file": ("a.md", "# 标题\n\n内容\n", "text/markdown")},
        data={"city": "  ", "kind": "guide"},
    )
    assert empty_city.status_code == 400


def test_delete_rejects_unknown_id(client) -> None:
    assert client.delete("/api/knowledge/collections/not-a-real-id").status_code == 400
    assert client.delete("/api/knowledge/collections/unknown_collection:jinan").status_code == 400


def test_search_rejects_blank_query(client) -> None:
    assert client.post("/api/knowledge/search", json={"query": ""}).status_code == 422


def test_reindex_rebuilds_from_knowledge_dir(client) -> None:
    response = client.post("/api/knowledge/reindex", json={"recreate": True})
    assert response.status_code == 200, response.text
    reports = response.json()["reports"]
    assert {report["kind"] for report in reports} == {"guide", "insights"}
    assert all(report["chunks"] > 0 for report in reports)

    listing = client.get("/api/knowledge/collections").json()["collections"]
    assert {item["kind"] for item in listing} == {"guide", "insights"}
