"""Trip 管理：索引存储 / 懒迁移 / 列表 / 编辑同步（预算 + 地图） / 删除。

全部离线：地图生成用 monkeypatch 替换，不访问高德；SQLite 用 tmp_path。
"""

from __future__ import annotations

from typing import Any

import pytest

from app.artifacts.schemas import normalize_budget, normalize_itinerary
from app.artifacts.store import ArtifactStore
from app.models.trip import TripEditConfig
from app.trips import service as trip_service
from app.trips.exceptions import TripNotFoundError, TripValidationError
from app.trips.store import TripStore, normalize_city


def _sample_itinerary_raw(cost: int = 200) -> dict[str, Any]:
    return {
        "destination": "杭州",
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
            {"day": 2, "spots": [{"id": "spot_2_1", "name": "灵隐寺", "category": "activity", "cost": 75}]},
        ],
    }


def _stores(tmp_path) -> tuple[TripStore, ArtifactStore]:
    return TripStore(tmp_path / "trips.db"), ArtifactStore(tmp_path / "trips.db")


async def _seed(
    tmp_path,
    *,
    session_id: str = "s-trip",
    itinerary_raw: dict[str, Any] | None = None,
    budget: dict[str, Any] | None = None,
    map_payload: dict[str, Any] | None = None,
) -> tuple[TripStore, ArtifactStore, dict[str, Any]]:
    trip_store, artifact_store = _stores(tmp_path)
    itinerary = normalize_itinerary(itinerary_raw or _sample_itinerary_raw())
    assert itinerary is not None
    await artifact_store.save(session_id, "itinerary", itinerary)
    if budget is None:
        budget = normalize_budget({"items": [{"category": "food", "amount": 200}]})
    if budget is not None:
        await artifact_store.save(session_id, "budget", budget)
    if map_payload is not None:
        await artifact_store.save(session_id, "map", map_payload)
    trip = await trip_service.sync_trip_from_artifacts(session_id, itinerary, trip_store=trip_store)
    assert trip is not None
    return trip_store, artifact_store, trip


# --------------------------------------------------------------------------- #
# 城市归一化 / 索引存储                                                       #
# --------------------------------------------------------------------------- #


def test_normalize_city() -> None:
    assert normalize_city("杭州") == "杭州"
    assert normalize_city(" 杭州市 ") == "杭州"
    assert normalize_city("北京市") == "北京"
    assert normalize_city("") == ""
    assert normalize_city(None) == ""


def test_trip_store_upsert_is_idempotent(tmp_path) -> None:
    store = TripStore(tmp_path / "trips.db")

    first = store.upsert_sync("s1", city="杭州", title="杭州 3 天行程", updated_at="2026-12-08T10:00:00+08:00")
    second = store.upsert_sync("s1", city="杭州市", title="杭州 2 天行程", updated_at="2026-12-08T11:00:00+08:00")

    assert first["id"] == second["id"]
    assert second["city"] == "杭州"
    assert second["title"] == "杭州 2 天行程"
    assert second["createdAt"] == "2026-12-08T10:00:00+08:00"
    assert second["updatedAt"] == "2026-12-08T11:00:00+08:00"
    assert store.get_by_session_sync("s1")["id"] == first["id"]
    assert store.get_by_id_sync(first["id"]) is not None
    assert store.list_sync() == [second]


def test_trip_store_delete(tmp_path) -> None:
    store = TripStore(tmp_path / "trips.db")
    trip = store.upsert_sync("s1", city="杭州", title="t")
    deleted = store.delete_sync(trip["id"])
    assert deleted is not None and deleted["sessionId"] == "s1"
    assert store.get_by_id_sync(trip["id"]) is None
    assert store.delete_sync(trip["id"]) is None


def test_same_city_allows_multiple_trips(tmp_path) -> None:
    trip_store, artifact_store = _stores(tmp_path)
    for session in ("s-a", "s-b"):
        itinerary = normalize_itinerary(_sample_itinerary_raw())
        assert itinerary is not None
        trip_store.upsert_sync(session, city="杭州", title="杭州行程", updated_at="2026-12-08T10:00:00+08:00")

    trips = trip_store.list_sync()
    assert len(trips) == 2
    assert len({trip["id"] for trip in trips}) == 2


# --------------------------------------------------------------------------- #
# 懒迁移 / 列表 / 详情                                                        #
# --------------------------------------------------------------------------- #


async def test_backfill_legacy_artifacts(tmp_path) -> None:
    trip_store, artifact_store = _stores(tmp_path)
    itinerary = normalize_itinerary(_sample_itinerary_raw())
    assert itinerary is not None
    await artifact_store.save("legacy-session", "itinerary", itinerary)

    payload = await trip_service.list_trips(trip_store=trip_store, artifact_store=artifact_store)

    assert payload["total"] == 1
    assert payload["trips"][0]["sessionId"] == "legacy-session"
    assert payload["cities"] == ["杭州"]

    # 再调一次不会重复注册
    again = await trip_service.list_trips(trip_store=trip_store, artifact_store=artifact_store)
    assert again["total"] == 1


async def test_list_trips_groups_and_filters(tmp_path) -> None:
    trip_store, artifact_store = _stores(tmp_path)
    await _seed(tmp_path, session_id="s-hz")
    itinerary_raw = _sample_itinerary_raw()
    itinerary_raw["destination"] = "成都"
    itinerary = normalize_itinerary(itinerary_raw)
    assert itinerary is not None
    await artifact_store.save("s-cd", "itinerary", itinerary)
    await trip_store.upsert("s-cd", city="成都", title="成都 2 天行程", updated_at="2026-12-08T12:00:00+08:00")

    everything = await trip_service.list_trips(trip_store=trip_store, artifact_store=artifact_store)
    assert everything["total"] == 2
    assert everything["cities"] == ["成都", "杭州"]

    only_hz = await trip_service.list_trips("杭州市", trip_store=trip_store, artifact_store=artifact_store)
    assert only_hz["total"] == 1
    assert only_hz["trips"][0]["sessionId"] == "s-hz"
    assert only_hz["cities"] == ["成都", "杭州"]  # cities 始终是全部城市


async def test_trip_summary_fields(tmp_path) -> None:
    trip_store, artifact_store, trip = await _seed(
        tmp_path,
        map_payload={"points": [{"id": "p1", "name": "断桥", "lng": 120.1, "lat": 30.2}], "route": None},
    )

    detail = await trip_service.get_trip_detail(trip["id"], trip_store=trip_store, artifact_store=artifact_store)

    assert detail is not None
    summary = detail["trip"]
    assert summary["dayCount"] == 2
    assert summary["spotCount"] == 3
    assert summary["budgetTotal"] == 200.0
    assert summary["hasMap"] is True
    assert summary["pointCount"] == 1
    assert detail["itinerary"]["destination"] == "杭州"
    assert detail["budget"] is not None
    assert detail["map"]["points"][0]["name"] == "断桥"
    assert detail["warnings"] == []


async def test_get_trip_missing_returns_none(tmp_path) -> None:
    trip_store, artifact_store = _stores(tmp_path)
    assert await trip_service.get_trip_detail("trip_missing", trip_store=trip_store, artifact_store=artifact_store) is None


# --------------------------------------------------------------------------- #
# 编辑：预算自动重算 + 地图自动重建                                            #
# --------------------------------------------------------------------------- #


async def test_update_trip_recomputes_budget_and_rebuilds_map(tmp_path, monkeypatch) -> None:
    trip_store, artifact_store, trip = await _seed(
        tmp_path,
        map_payload={"points": [{"id": "old", "name": "旧点位", "lng": 1.0, "lat": 1.0}], "route": None},
    )
    called: dict[str, Any] = {}
    new_map = {
        "points": [{"id": "new", "name": "新点位", "lng": 120.2, "lat": 30.3}],
        "route": None,
        "sourceUpdatedAt": "2026-12-09T08:00:00+08:00",
    }

    async def fake_build_map(itinerary, **kwargs):
        called["itinerary"] = itinerary
        called.update(kwargs)
        return new_map

    monkeypatch.setattr(trip_service, "build_map_payload", fake_build_map)

    raw = _sample_itinerary_raw(cost=500)
    raw["destination"] = "杭州市"
    detail = await trip_service.update_trip(
        trip["id"],
        raw,
        TripEditConfig(services={"amapKey": "trip-amap-key-123456"}),
        trip_store=trip_store,
        artifact_store=artifact_store,
    )

    assert detail["warnings"] == []
    assert detail["trip"]["budgetTotal"] == 575.0  # 500 餐饮 + 75 门票
    assert detail["trip"]["city"] == "杭州"
    assert detail["trip"]["title"] == "杭州 2 天行程"
    assert detail["itinerary"]["days"][0]["spots"][1]["cost"] == 500.0
    assert detail["map"] == new_map
    assert called["amap_key"] == "trip-amap-key-123456"
    assert called["itinerary"]["destination"] == "杭州市"

    stored = await artifact_store.load("s-trip", "map")
    assert stored == new_map


async def test_update_trip_without_amap_key_clears_map_with_warning(tmp_path) -> None:
    trip_store, artifact_store, trip = await _seed(
        tmp_path,
        map_payload={"points": [{"id": "p1", "name": "断桥", "lng": 120.1, "lat": 30.2}], "route": None},
    )

    detail = await trip_service.update_trip(
        trip["id"],
        _sample_itinerary_raw(),
        None,
        trip_store=trip_store,
        artifact_store=artifact_store,
    )

    assert detail["map"] is None
    assert any("高德" in warning for warning in detail["warnings"])
    assert await artifact_store.load("s-trip", "map") is None
    assert detail["budget"] is not None


async def test_update_trip_map_failure_clears_map(tmp_path, monkeypatch) -> None:
    trip_store, artifact_store, trip = await _seed(
        tmp_path,
        map_payload={"points": [{"id": "p1", "name": "断桥", "lng": 120.1, "lat": 30.2}], "route": None},
    )

    async def boom_build_map(itinerary, **kwargs):
        raise RuntimeError("amap down")

    monkeypatch.setattr(trip_service, "build_map_payload", boom_build_map)

    detail = await trip_service.update_trip(
        trip["id"],
        _sample_itinerary_raw(),
        TripEditConfig(services={"amapKey": "k"}),
        trip_store=trip_store,
        artifact_store=artifact_store,
    )

    assert detail["map"] is None
    assert any("地图生成失败" in warning for warning in detail["warnings"])


async def test_update_trip_without_costs_clears_budget(tmp_path) -> None:
    trip_store, artifact_store, trip = await _seed(tmp_path)

    raw = {"destination": "杭州", "days": [{"day": 1, "spots": [{"name": "免费公园"}]}]}
    detail = await trip_service.update_trip(
        trip["id"],
        raw,
        None,
        trip_store=trip_store,
        artifact_store=artifact_store,
    )

    assert detail["budget"] is None
    assert any("预算已清空" in warning for warning in detail["warnings"])


async def test_update_trip_keeps_empty_days(tmp_path) -> None:
    trip_store, artifact_store, trip = await _seed(tmp_path)
    raw = {
        "destination": "杭州",
        "days": [
            {"day": 1, "title": "空的一天", "spots": []},
            {"day": 2, "spots": [{"name": "灵隐寺", "cost": 75}]},
        ],
    }

    detail = await trip_service.update_trip(
        trip["id"],
        raw,
        None,
        trip_store=trip_store,
        artifact_store=artifact_store,
    )

    assert len(detail["itinerary"]["days"]) == 2
    assert detail["itinerary"]["days"][0]["spots"] == []
    assert detail["itinerary"]["days"][0]["title"] == "空的一天"


async def test_update_trip_validation_errors(tmp_path) -> None:
    trip_store, artifact_store, trip = await _seed(tmp_path)

    with pytest.raises(TripValidationError):
        await trip_service.update_trip(trip["id"], {}, None, trip_store=trip_store, artifact_store=artifact_store)

    with pytest.raises(TripNotFoundError):
        await trip_service.update_trip("trip_missing", _sample_itinerary_raw(), None, trip_store=trip_store, artifact_store=artifact_store)


async def test_update_trip_map_disabled_by_env(tmp_path, monkeypatch) -> None:
    from app.config import get_settings

    monkeypatch.setenv("ARTIFACT_MAP_ENABLED", "false")
    get_settings.cache_clear()
    trip_store, artifact_store, trip = await _seed(
        tmp_path,
        map_payload={"points": [{"id": "p1", "name": "断桥", "lng": 120.1, "lat": 30.2}], "route": None},
    )

    detail = await trip_service.update_trip(
        trip["id"],
        _sample_itinerary_raw(),
        TripEditConfig(services={"amapKey": "k"}),
        trip_store=trip_store,
        artifact_store=artifact_store,
    )

    assert detail["map"] is None
    assert any("已关闭" in warning for warning in detail["warnings"])


# --------------------------------------------------------------------------- #
# 删除：级联三件套，保留对话                                                  #
# --------------------------------------------------------------------------- #


async def test_delete_trip_clears_artifacts_but_keeps_conversation(tmp_path) -> None:
    from langchain_core.messages import HumanMessage

    from app.conversation.store import ConversationStore

    trip_store, artifact_store, trip = await _seed(tmp_path)
    conversation_path = tmp_path / "trips.db"  # 同一个 SQLite 文件
    conversations = ConversationStore(conversation_path)
    await conversations.append_messages("s-trip", [HumanMessage(content="帮我规划杭州")], "completed")

    deleted = await trip_service.delete_trip(trip["id"], trip_store=trip_store, artifact_store=artifact_store)

    assert deleted == {"deleted": True, "id": trip["id"], "sessionId": "s-trip"}
    assert await artifact_store.load_all("s-trip") == {}
    assert trip_store.get_by_id_sync(trip["id"]) is None
    snapshot = await conversations.load_context("s-trip")
    assert len(snapshot.messages) == 1  # 对话记录保留
    assert await trip_service.delete_trip(trip["id"], trip_store=trip_store, artifact_store=artifact_store) is None


async def test_sync_trip_from_artifacts_is_idempotent(tmp_path) -> None:
    trip_store, _ = _stores(tmp_path)
    itinerary = normalize_itinerary(_sample_itinerary_raw())
    assert itinerary is not None

    first = await trip_service.sync_trip_from_artifacts("s1", itinerary, trip_store=trip_store)
    second = await trip_service.sync_trip_from_artifacts("s1", itinerary, trip_store=trip_store)

    assert first is not None and second is not None
    assert first["id"] == second["id"]
    assert second["title"] == "杭州 2 天行程"
