"""结构化数据 HTTP 接口：GET /api/itinerary、POST /api/itinerary/edit、POST /api/export。

全部离线：ASGI 直连 FastAPI app，不启动服务器、不访问网络；结构化数据写在
conftest 隔离出来的 tmp SQLite 里。
"""

from __future__ import annotations

import httpx
import pytest

from app.artifacts.schemas import normalize_itinerary
from app.artifacts.store import get_artifact_store
from app.main import app


def _client() -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


def _sample_itinerary() -> dict:
    itinerary = normalize_itinerary(
        {
            "destination": "杭州",
            "startDate": "2026-12-20",
            "days": [
                {
                    "day": 1,
                    "title": "西湖环线",
                    "spots": [
                        {"name": "西湖断桥", "startTime": "09:30", "category": "sight", "cost": 0},
                        {"name": "楼外楼", "startTime": "11:30", "category": "food", "cost": 200},
                    ],
                },
                {"day": 2, "spots": [{"name": "灵隐寺", "category": "activity", "cost": 75}]},
            ],
        },
        updated_at="2026-12-08T21:00:00+08:00",
    )
    assert itinerary is not None
    return itinerary


async def _seed(session_id: str = "s-api") -> dict:
    itinerary = _sample_itinerary()
    store = get_artifact_store()
    await store.save(session_id, "itinerary", itinerary)
    return itinerary


# --------------------------------------------------------------------------- #
# GET /api/itinerary                                                          #
# --------------------------------------------------------------------------- #


async def test_get_itinerary_returns_null_when_missing() -> None:
    async with _client() as client:
        response = await client.get("/api/itinerary", params={"sessionId": "unknown"})

    assert response.status_code == 200
    assert response.json()["itinerary"] is None


async def test_get_itinerary_returns_saved_data() -> None:
    itinerary = await _seed()

    async with _client() as client:
        response = await client.get("/api/itinerary", params={"sessionId": "s-api"})

    assert response.status_code == 200
    payload = response.json()["itinerary"]
    assert payload["destination"] == "杭州"
    assert payload["days"][0]["spots"][0]["name"] == itinerary["days"][0]["spots"][0]["name"]


async def test_get_itinerary_without_session_id_returns_null() -> None:
    async with _client() as client:
        response = await client.get("/api/itinerary")

    assert response.status_code == 200
    assert response.json()["itinerary"] is None


# --------------------------------------------------------------------------- #
# POST /api/itinerary/edit                                                    #
# --------------------------------------------------------------------------- #


async def test_edit_remove_spot() -> None:
    itinerary = await _seed()
    spot_id = itinerary["days"][0]["spots"][0]["id"]

    async with _client() as client:
        response = await client.post(
            "/api/itinerary/edit",
            json={"action": "remove", "sessionId": "s-api", "spotId": spot_id},
        )

    assert response.status_code == 200
    body = response.json()
    assert [spot["name"] for spot in body["itinerary"]["days"][0]["spots"]] == ["楼外楼"]
    assert body["message"].startswith("已删除")

    stored = await get_artifact_store().load("s-api", "itinerary")
    assert [spot["name"] for spot in stored["days"][0]["spots"]] == ["楼外楼"]


async def test_edit_move_spot() -> None:
    itinerary = await _seed()
    spot_id = itinerary["days"][0]["spots"][0]["id"]

    async with _client() as client:
        response = await client.post(
            "/api/itinerary/edit",
            json={
                "action": "move",
                "sessionId": "s-api",
                "spotId": spot_id,
                "direction": "down",
            },
        )

    assert response.status_code == 200
    names = [spot["name"] for spot in response.json()["itinerary"]["days"][0]["spots"]]
    assert names == ["楼外楼", "西湖断桥"]


async def test_edit_add_returns_readable_400() -> None:
    await _seed()

    async with _client() as client:
        response = await client.post(
            "/api/itinerary/edit",
            json={"action": "add", "sessionId": "s-api", "day": 1},
        )

    assert response.status_code == 400
    assert "编辑表单" in response.json()["detail"]


async def test_edit_missing_spot_returns_400() -> None:
    await _seed()

    async with _client() as client:
        response = await client.post(
            "/api/itinerary/edit",
            json={"action": "remove", "sessionId": "s-api", "spotId": "missing"},
        )

    assert response.status_code == 400
    assert "没有找到" in response.json()["detail"]


async def test_edit_without_itinerary_returns_404() -> None:
    async with _client() as client:
        response = await client.post(
            "/api/itinerary/edit",
            json={"action": "remove", "sessionId": "no-trip", "spotId": "x"},
        )

    assert response.status_code == 404


async def test_edit_without_session_returns_400() -> None:
    async with _client() as client:
        response = await client.post("/api/itinerary/edit", json={"action": "remove", "spotId": "x"})

    assert response.status_code == 400


# --------------------------------------------------------------------------- #
# POST /api/export                                                            #
# --------------------------------------------------------------------------- #


async def test_export_pdf() -> None:
    await _seed()

    async with _client() as client:
        response = await client.post("/api/export", json={"type": "pdf", "sessionId": "s-api"})

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/pdf")
    assert "travel-itinerary.pdf" in response.headers["content-disposition"]
    assert response.content.startswith(b"%PDF")
    assert len(response.content) > 800


async def test_export_image() -> None:
    await _seed()

    async with _client() as client:
        response = await client.post("/api/export", json={"type": "image", "sessionId": "s-api"})

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("image/png")
    assert "travel-itinerary.png" in response.headers["content-disposition"]
    assert response.content.startswith(b"\x89PNG\r\n\x1a\n")
    assert len(response.content) > 3000


async def test_export_includes_budget() -> None:
    await _seed()
    await get_artifact_store().save(
        "s-api",
        "budget",
        {"currency": "CNY", "items": [{"category": "food", "amount": 200}], "total": 200},
    )

    async with _client() as client:
        response = await client.post("/api/export", json={"type": "pdf", "sessionId": "s-api"})

    assert response.status_code == 200
    assert len(response.content) > 800


async def test_export_without_itinerary_returns_404() -> None:
    async with _client() as client:
        response = await client.post("/api/export", json={"type": "pdf", "sessionId": "no-trip"})

    assert response.status_code == 404


async def test_export_without_session_returns_400() -> None:
    async with _client() as client:
        response = await client.post("/api/export", json={"type": "pdf"})

    assert response.status_code == 400
