"""行程管理 HTTP 接口：GET /api/trips、GET/PATCH/DELETE /api/trips/{id}。

全部离线：ASGI 直连 FastAPI app；地图生成 monkeypatch；SQLite 在 tmp_path（conftest 隔离）。
"""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from app.artifacts.schemas import normalize_itinerary
from app.artifacts.store import get_artifact_store
from app.main import app
from app.trips import service as trip_service
from app.trips.store import get_trip_store


def _client() -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


def _itinerary_raw(destination: str = "杭州", cost: int = 200) -> dict[str, Any]:
    return {
        "destination": destination,
        "startDate": "2026-12-20",
        "endDate": "2026-12-22",
        "days": [
            {
                "day": 1,
                "title": "西湖环线",
                "spots": [
                    {"id": "spot_1_1", "name": "西湖断桥", "category": "sight", "cost": 0},
                    {"id": "spot_1_2", "name": "楼外楼", "category": "food", "cost": cost},
                ],
            },
            {"day": 2, "spots": [{"name": "灵隐寺", "category": "activity", "cost": 75}]},
        ],
    }


async def _seed_trip(
    session_id: str = "s-api-trip",
    destination: str = "杭州",
    *,
    cost: int = 200,
    with_map: bool = False,
) -> dict[str, Any]:
    """通过全局存储种一份行程（模拟已生成）。"""
    artifact_store = get_artifact_store()
    trip_store = get_trip_store()
    itinerary = normalize_itinerary(_itinerary_raw(destination, cost))
    assert itinerary is not None
    await artifact_store.save(session_id, "itinerary", itinerary)
    if with_map:
        await artifact_store.save(
            session_id,
            "map",
            {"points": [{"id": "p1", "name": "断桥", "lng": 120.1, "lat": 30.2}], "route": None},
        )
    trip = await trip_service.sync_trip_from_artifacts(session_id, itinerary, trip_store=trip_store)
    assert trip is not None
    return trip


async def test_list_trips_empty() -> None:
    async with _client() as client:
        response = await client.get("/api/trips")

    assert response.status_code == 200
    assert response.json() == {"trips": [], "cities": [], "total": 0}


async def test_list_trips_backfills_legacy_artifacts() -> None:
    artifact_store = get_artifact_store()
    itinerary = normalize_itinerary(_itinerary_raw())
    assert itinerary is not None
    await artifact_store.save("legacy-session", "itinerary", itinerary)

    async with _client() as client:
        response = await client.get("/api/trips")

    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 1
    assert body["trips"][0]["sessionId"] == "legacy-session"
    assert body["cities"] == ["杭州"]


async def test_list_trips_filter_by_city() -> None:
    await _seed_trip("s-hz", "杭州")
    await _seed_trip("s-cd", "成都")

    async with _client() as client:
        everything = (await client.get("/api/trips")).json()
        only_cd = (await client.get("/api/trips", params={"city": "成都市"})).json()

    assert everything["total"] == 2
    assert set(everything["cities"]) == {"杭州", "成都"}
    assert only_cd["total"] == 1
    assert only_cd["trips"][0]["city"] == "成都"


async def test_get_trip_detail_and_404() -> None:
    trip = await _seed_trip(with_map=True)

    async with _client() as client:
        response = await client.get(f"/api/trips/{trip['id']}")
        missing = await client.get("/api/trips/trip_missing")

    assert response.status_code == 200
    body = response.json()
    assert body["trip"]["id"] == trip["id"]
    assert body["trip"]["dayCount"] == 2
    assert body["trip"]["spotCount"] == 3
    assert body["trip"]["hasMap"] is True
    assert body["itinerary"]["destination"] == "杭州"
    assert body["map"]["points"][0]["name"] == "断桥"
    assert body["warnings"] == []

    assert missing.status_code == 404
    assert "没有找到" in missing.json()["detail"]


async def test_patch_trip_recomputes_budget_and_map(monkeypatch) -> None:
    trip = await _seed_trip()
    new_map = {
        "points": [{"id": "new", "name": "新点位", "lng": 120.2, "lat": 30.3}],
        "route": {"type": "LineString", "coordinates": [[120.2, 30.3], [120.3, 30.4]]},
    }

    async def fake_build_map(itinerary, **kwargs):
        return {**new_map, "sourceUpdatedAt": itinerary.get("updatedAt")}

    monkeypatch.setattr(trip_service, "build_map_payload", fake_build_map)
    body = {
        "itinerary": _itinerary_raw(cost=500),
        "config": {"services": {"amapKey": "trip-amap-key-123456"}},
    }

    async with _client() as client:
        response = await client.patch(f"/api/trips/{trip['id']}", json=body)

    assert response.status_code == 200
    detail = response.json()
    assert detail["warnings"] == []
    assert detail["trip"]["budgetTotal"] == 575.0
    assert detail["itinerary"]["days"][0]["spots"][1]["cost"] == 500.0
    assert detail["map"]["points"][0]["name"] == "新点位"
    stored_map = await get_artifact_store().load("s-api-trip", "map")
    assert stored_map["points"][0]["name"] == "新点位"


async def test_patch_trip_without_amap_key_clears_map(monkeypatch) -> None:
    trip = await _seed_trip(with_map=True)
    body = {"itinerary": _itinerary_raw()}

    async with _client() as client:
        response = await client.patch(f"/api/trips/{trip['id']}", json=body)

    assert response.status_code == 200
    detail = response.json()
    assert detail["map"] is None
    assert any("高德" in warning for warning in detail["warnings"])
    assert await get_artifact_store().load("s-api-trip", "map") is None


async def test_patch_trip_invalid_itinerary_returns_400() -> None:
    trip = await _seed_trip()

    async with _client() as client:
        response = await client.patch(f"/api/trips/{trip['id']}", json={"itinerary": {}})

    assert response.status_code == 400
    assert "不合法" in response.json()["detail"]


async def test_patch_missing_trip_returns_404() -> None:
    async with _client() as client:
        response = await client.patch("/api/trips/trip_missing", json={"itinerary": _itinerary_raw()})

    assert response.status_code == 404


async def test_patch_missing_itinerary_field_returns_422() -> None:
    trip = await _seed_trip()

    async with _client() as client:
        response = await client.patch(f"/api/trips/{trip['id']}", json={"config": {}})

    assert response.status_code == 422


async def test_delete_trip_removes_artifacts() -> None:
    trip = await _seed_trip(with_map=True)

    async with _client() as client:
        deleted = await client.delete(f"/api/trips/{trip['id']}")
        detail_after = await client.get(f"/api/trips/{trip['id']}")
        again = await client.delete(f"/api/trips/{trip['id']}")

    assert deleted.status_code == 200
    assert deleted.json() == {"deleted": True, "id": trip["id"], "sessionId": "s-api-trip"}
    assert detail_after.status_code == 404
    assert again.status_code == 404
    assert await get_artifact_store().load_all("s-api-trip") == {}
    assert get_trip_store().get_by_id_sync(trip["id"]) is None


async def test_delete_missing_trip_returns_404() -> None:
    async with _client() as client:
        response = await client.delete("/api/trips/trip_missing")

    assert response.status_code == 404
