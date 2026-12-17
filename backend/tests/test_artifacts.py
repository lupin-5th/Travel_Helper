"""结构化数据：清洗 / 存储 / 预算汇总 / 行程编辑。

全部离线：不访问网络，不写真实 backend/data（conftest 的 autouse fixture 已把
CONVERSATION_DB_PATH 指到 tmp_path）。
"""

from __future__ import annotations

import sqlite3

import pytest

from app.artifacts.budget import derive_budget
from app.artifacts.editor import ArtifactEditError, apply_itinerary_edit
from app.artifacts.schemas import (
    MAX_DAYS,
    MAX_SPOTS_PER_DAY,
    normalize_budget,
    normalize_itinerary,
)
from app.artifacts.store import ArtifactStore


def _sample_raw() -> dict:
    return {
        "destination": "杭州",
        "startDate": "2026-12-20",
        "endDate": "2026-12-22",
        "days": [
            {
                "day": 1,
                "title": "西湖环线",
                "summary": "步行 + 游船",
                "spots": [
                    {
                        "name": "西湖断桥",
                        "startTime": "9:30-11:00",
                        "category": "景点",
                        "address": "杭州市西湖区北山街",
                        "cost": "0",
                        "notes": "建议早到",
                    },
                    {"name": "楼外楼", "startTime": "11:30", "endTime": "13:00", "category": "food", "cost": 200},
                    {"name": "  ", "cost": 10},
                ],
            },
            {"day": 2, "spots": [{"name": "灵隐寺", "category": "activity", "cost": 75}]},
        ],
    }


# --------------------------------------------------------------------------- #
# 行程清洗                                                                    #
# --------------------------------------------------------------------------- #


def test_normalize_itinerary_cleans_fields() -> None:
    itinerary = normalize_itinerary(_sample_raw(), updated_at="2026-12-08T21:00:00+08:00")

    assert itinerary is not None
    assert itinerary["destination"] == "杭州"
    assert itinerary["startDate"] == "2026-12-20"
    assert itinerary["updatedAt"] == "2026-12-08T21:00:00+08:00"
    assert len(itinerary["days"]) == 2

    day1 = itinerary["days"][0]
    assert day1["day"] == 1
    assert day1["title"] == "西湖环线"
    # 空名称的景点被丢弃
    assert [spot["name"] for spot in day1["spots"]] == ["西湖断桥", "楼外楼"]

    first = day1["spots"][0]
    assert first["startTime"] == "09:30"
    assert first["endTime"] == "11:00"
    assert first["category"] == "sight"
    assert first["cost"] == 0.0
    assert first["day"] == 1
    assert first["id"] == "spot_1_1"

    food = day1["spots"][1]
    assert food["category"] == "food"
    assert food["cost"] == 200.0

    assert itinerary["days"][1]["spots"][0]["category"] == "activity"


def test_normalize_itinerary_renumbers_days_and_dedupes_ids() -> None:
    raw = {
        "days": [
            {"day": 5, "spots": [{"id": "same", "name": "A"}]},
            {"day": 2, "spots": [{"id": "same", "name": "B"}]},
        ]
    }
    itinerary = normalize_itinerary(raw)

    assert itinerary is not None
    assert [day["day"] for day in itinerary["days"]] == [1, 2]
    spot_ids = [spot["id"] for day in itinerary["days"] for spot in day["spots"]]
    assert len(spot_ids) == len(set(spot_ids)) == 2


def test_normalize_itinerary_accepts_flat_spots() -> None:
    raw = {"destination": "成都", "spots": [{"day": 2, "name": "宽窄巷子"}, {"day": 1, "name": "熊猫基地"}]}
    itinerary = normalize_itinerary(raw)

    assert itinerary is not None
    assert [day["day"] for day in itinerary["days"]] == [1, 2]
    assert [spot["name"] for spot in itinerary["days"][0]["spots"]] == ["熊猫基地"]


def test_normalize_itinerary_drops_invalid_values() -> None:
    raw = {
        "startDate": "2026/12/20",
        "days": [
            {
                "day": 1,
                "date": "not-a-date",
                "spots": [
                    {"name": "半坐标", "lng": 120.1},
                    {"name": "坏坐标", "lng": 999, "lat": 30},
                    {"name": "时间非法", "startTime": "25:90"},
                    {"name": "未知类别", "category": "shopping"},
                    {"name": "负花费", "cost": -20},
                ],
            }
        ],
    }
    itinerary = normalize_itinerary(raw)

    assert itinerary is not None
    assert "startDate" not in itinerary
    day = itinerary["days"][0]
    assert "date" not in day
    spots = day["spots"]
    assert "lng" not in spots[0] and "lat" not in spots[0]
    assert "lng" not in spots[1]
    assert "startTime" not in spots[2]
    assert "category" not in spots[3]
    assert spots[4]["cost"] == 0.0


def test_normalize_itinerary_limits_volume() -> None:
    raw_days = [
        {"day": index, "spots": [{"name": f"景点{index}-{spot}"} for spot in range(MAX_SPOTS_PER_DAY + 5)]}
        for index in range(1, MAX_DAYS + 5)
    ]
    itinerary = normalize_itinerary({"days": raw_days})

    assert itinerary is not None
    assert len(itinerary["days"]) == MAX_DAYS
    assert all(len(day["spots"]) <= MAX_SPOTS_PER_DAY for day in itinerary["days"])


def test_normalize_itinerary_accepts_empty_days_when_editing() -> None:
    raw = {"days": [{"day": 1, "spots": []}]}

    assert normalize_itinerary(raw) is None
    editing = normalize_itinerary(raw, require_spots=False, keep_empty_days=True)
    assert editing is not None
    assert editing["days"][0]["spots"] == []


def test_normalize_itinerary_returns_none_for_garbage() -> None:
    assert normalize_itinerary(None) is None
    assert normalize_itinerary("not-a-dict") is None
    assert normalize_itinerary({}) is None
    assert normalize_itinerary({"days": []}) is None


# --------------------------------------------------------------------------- #
# 预算清洗                                                                    #
# --------------------------------------------------------------------------- #


def test_normalize_budget_maps_categories_and_sums_total() -> None:
    budget = normalize_budget(
        {
            "currency": "cny",
            "items": [
                {"category": "门票", "amount": "320"},
                {"type": "food", "value": 180.5},
                {"category": "unknown-cat", "amount": 20},
                {"category": "tickets"},
            ],
        }
    )

    assert budget is not None
    assert budget["currency"] == "CNY"
    assert [item["category"] for item in budget["items"]] == ["tickets", "food", "unknown-cat"]
    assert budget["total"] == 520.5
    assert budget["items"][0]["amount"] == 320.0


def test_normalize_budget_keeps_given_total() -> None:
    budget = normalize_budget({"items": [{"category": "tickets", "amount": 100}], "total": 88})
    assert budget is not None
    assert budget["total"] == 88.0


def test_normalize_budget_returns_none_without_valid_items() -> None:
    assert normalize_budget(None) is None
    assert normalize_budget({}) is None
    assert normalize_budget({"items": [{"category": "tickets"}]}) is None


# --------------------------------------------------------------------------- #
# 预算兜底（由行程花费汇总）                                                   #
# --------------------------------------------------------------------------- #


def test_derive_budget_groups_spot_costs() -> None:
    itinerary = normalize_itinerary(_sample_raw())
    budget = derive_budget(itinerary)

    assert budget is not None
    by_category = {item["category"]: item["amount"] for item in budget["items"]}
    assert by_category["tickets"] == 75.0  # sight 0 + activity 75
    assert by_category["food"] == 200.0
    assert budget["total"] == 275.0
    assert all(item["note"] == "由行程条目预估花费汇总" for item in budget["items"])


def test_derive_budget_returns_none_without_costs() -> None:
    itinerary = normalize_itinerary({"days": [{"day": 1, "spots": [{"name": "免费公园"}]}]})
    assert derive_budget(itinerary) is None


# --------------------------------------------------------------------------- #
# 存储                                                                        #
# --------------------------------------------------------------------------- #


def test_store_roundtrip_and_overwrite(tmp_path) -> None:
    store = ArtifactStore(tmp_path / "artifacts.db")
    itinerary = normalize_itinerary(_sample_raw())
    assert itinerary is not None

    store.save_sync("s1", "itinerary", itinerary)
    loaded = store.load_sync("s1", "itinerary")
    assert loaded is not None and loaded["destination"] == "杭州"

    itinerary["destination"] = "苏州"
    store.save_sync("s1", "itinerary", itinerary)
    reloaded = store.load_sync("s1", "itinerary")
    assert reloaded is not None and reloaded["destination"] == "苏州"

    budget = normalize_budget({"items": [{"category": "tickets", "amount": 10}]})
    assert budget is not None
    store.save_sync("s1", "budget", budget)
    assert set(store.load_all_sync("s1")) == {"itinerary", "budget"}

    store.delete_sync("s1", "budget")
    assert store.load_sync("s1", "budget") is None
    assert store.load_sync("s1", "itinerary") is not None

    store.delete_sync("s1")
    assert store.load_all_sync("s1") == {}


def test_store_isolates_sessions_and_persists(tmp_path) -> None:
    path = tmp_path / "artifacts.db"
    first = ArtifactStore(path)
    itinerary = normalize_itinerary(_sample_raw())
    assert itinerary is not None
    first.save_sync("s1", "itinerary", itinerary)

    second = ArtifactStore(path)
    assert second.load_sync("s1", "itinerary") is not None
    assert second.load_sync("s2", "itinerary") is None
    assert first.load_sync("", "itinerary") is None


def test_store_ignores_corrupted_payload(tmp_path) -> None:
    path = tmp_path / "artifacts.db"
    store = ArtifactStore(path)
    with sqlite3.connect(path) as connection:
        connection.execute(
            "INSERT INTO artifacts (session_id, kind, payload, updated_at) VALUES ('s1', 'map', 'not-json', 'x')"
        )
    assert store.load_sync("s1", "map") is None


async def test_store_async_wrappers(tmp_path) -> None:
    store = ArtifactStore(tmp_path / "artifacts.db")
    itinerary = normalize_itinerary(_sample_raw())
    assert itinerary is not None

    await store.save("s1", "itinerary", itinerary)
    assert (await store.load("s1", "itinerary")) is not None
    assert "itinerary" in (await store.load_all("s1"))
    await store.delete("s1")
    assert (await store.load_all("s1")) == {}


# --------------------------------------------------------------------------- #
# 编辑                                                                        #
# --------------------------------------------------------------------------- #


def _stored_itinerary() -> dict:
    itinerary = normalize_itinerary(_sample_raw())
    assert itinerary is not None
    return itinerary


def test_edit_remove_spot() -> None:
    itinerary = _stored_itinerary()
    itinerary["updatedAt"] = "2026-01-01T00:00:00+08:00"
    spot_id = itinerary["days"][0]["spots"][0]["id"]

    updated = apply_itinerary_edit(itinerary, action="remove", spot_id=spot_id)

    assert [spot["name"] for spot in updated["days"][0]["spots"]] == ["楼外楼"]
    assert updated["updatedAt"] != itinerary["updatedAt"]
    assert updated["_editMessage"].startswith("已删除")


def test_edit_move_up_and_down() -> None:
    itinerary = _stored_itinerary()
    first_id = itinerary["days"][0]["spots"][0]["id"]

    moved_down = apply_itinerary_edit(itinerary, action="move", spot_id=first_id, direction="down")
    assert [spot["name"] for spot in moved_down["days"][0]["spots"]][0] == "楼外楼"

    moved_up = apply_itinerary_edit(moved_down, action="move", spot_id=first_id, direction="up")
    assert [spot["name"] for spot in moved_up["days"][0]["spots"]][0] == "西湖断桥"


def test_edit_move_at_boundary_is_noop_message() -> None:
    itinerary = _stored_itinerary()
    first_id = itinerary["days"][0]["spots"][0]["id"]

    updated = apply_itinerary_edit(itinerary, action="move", spot_id=first_id, direction="up")

    assert updated["_editMessage"] == "已经在最前 / 最后，无需移动。"
    assert [spot["name"] for spot in updated["days"][0]["spots"]][0] == "西湖断桥"


def test_edit_does_not_mutate_input() -> None:
    itinerary = _stored_itinerary()
    before = repr(itinerary)

    apply_itinerary_edit(itinerary, action="remove", spot_id=itinerary["days"][0]["spots"][0]["id"])

    assert repr(itinerary) == before


def test_edit_add_and_modify_need_editor_form() -> None:
    itinerary = _stored_itinerary()
    for action in ("add", "modify"):
        with pytest.raises(ArtifactEditError) as exc_info:
            apply_itinerary_edit(itinerary, action=action)
        assert "编辑表单" in str(exc_info.value)


def test_edit_errors() -> None:
    itinerary = _stored_itinerary()

    with pytest.raises(ArtifactEditError):
        apply_itinerary_edit(itinerary, action="remove")
    with pytest.raises(ArtifactEditError):
        apply_itinerary_edit(itinerary, action="remove", spot_id="missing")
    with pytest.raises(ArtifactEditError):
        apply_itinerary_edit(itinerary, action="move", spot_id=itinerary["days"][0]["spots"][0]["id"])
    with pytest.raises(ArtifactEditError):
        apply_itinerary_edit(itinerary, action="unknown", spot_id="x")
    with pytest.raises(ArtifactEditError):
        apply_itinerary_edit({"days": []}, action="remove", spot_id="x")
