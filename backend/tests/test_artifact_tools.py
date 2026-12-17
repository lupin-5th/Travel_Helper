"""结构化数据工具：save_itinerary / save_budget 与注册表行为。"""

from __future__ import annotations

import json

import pytest

from app.artifacts.store import ArtifactStore
from app.artifacts.tools import build_artifact_tools
from app.config import get_settings
from app.models.config import ServiceKeys, TravelConfig
from app.services.tools import TOOL_LABELS, load_tools


def _tools(tmp_path, session_id: str = "s-tools"):
    store = ArtifactStore(tmp_path / "artifacts.db")
    return build_artifact_tools(session_id, store=store), store


def _sample_args() -> dict:
    return {
        "destination": "杭州",
        "start_date": "2026-12-20",
        "days": [
            {
                "title": "西湖环线",
                "summary": "步行 + 游船",
                "spots": [
                    {"name": "西湖断桥", "start_time": "09:30", "category": "sight", "address": "北山街", "cost": 0},
                    {"name": "楼外楼", "start_time": "11:30", "category": "food", "cost": 200},
                ],
            },
            {"title": "灵隐", "spots": [{"name": "灵隐寺", "category": "activity", "cost": 75}]},
        ],
    }


def test_build_requires_session_id() -> None:
    assert build_artifact_tools("") == []
    assert build_artifact_tools("   ") == []


async def test_save_itinerary_tool_persists_normalized_data(tmp_path) -> None:
    tools, store = _tools(tmp_path)
    save_itinerary = tools[0]

    payload = json.loads(await save_itinerary.ainvoke(_sample_args()))

    assert payload["ok"] is True
    assert payload["saved"] == "itinerary"
    assert payload["days"] == 2
    assert payload["spots"] == 3

    stored = await store.load("s-tools", "itinerary")
    assert stored is not None
    assert stored["destination"] == "杭州"
    assert stored["days"][0]["spots"][0]["startTime"] == "09:30"
    assert stored["days"][0]["spots"][0]["id"] == "spot_1_1"


async def test_save_itinerary_without_spots_returns_ok_false(tmp_path) -> None:
    tools, store = _tools(tmp_path)

    payload = json.loads(await tools[0].ainvoke({"destination": "杭州", "days": [{"title": "空"}]}))

    assert payload["ok"] is False
    assert "不完整" in payload["error"]
    assert await store.load("s-tools", "itinerary") is None


async def test_save_budget_tool_persists_and_sums_total(tmp_path) -> None:
    tools, store = _tools(tmp_path)
    save_budget = tools[1]

    payload = json.loads(
        await save_budget.ainvoke(
            {
                "items": [
                    {"category": "tickets", "label": "景点门票", "amount": 320},
                    {"category": "food", "amount": 180},
                ]
            }
        )
    )

    assert payload["ok"] is True
    assert payload["items"] == 2
    assert payload["total"] == 500.0

    stored = await store.load("s-tools", "budget")
    assert stored is not None
    assert stored["total"] == 500.0
    assert stored["items"][0]["category"] == "tickets"


async def test_save_budget_without_items_returns_ok_false(tmp_path) -> None:
    tools, store = _tools(tmp_path)

    payload = json.loads(await tools[1].ainvoke({"items": []}))

    assert payload["ok"] is False
    assert await store.load("s-tools", "budget") is None


def test_tool_schemas_expose_expected_fields(tmp_path) -> None:
    tools, _ = _tools(tmp_path)
    assert [tool.name for tool in tools] == ["save_itinerary", "save_budget"]
    assert "days" in tools[0].args_schema.model_json_schema()["properties"]
    assert "items" in tools[1].args_schema.model_json_schema()["properties"]
    assert "结构化" in (tools[0].description or "")


# --------------------------------------------------------------------------- #
# 注册表：无 session 不注册，有 session 额外注册两个结构化工具                   #
# --------------------------------------------------------------------------- #


def test_artifact_tools_only_registered_with_session(service_config: TravelConfig) -> None:
    without_session = {tool.name for tool in load_tools(service_config)}
    with_session = {tool.name for tool in load_tools(service_config, session_id="s1")}

    assert "save_itinerary" not in without_session
    assert "save_budget" not in without_session
    assert with_session == without_session | {"save_itinerary", "save_budget"}


def test_artifact_tools_registered_without_any_api_key(empty_config: TravelConfig) -> None:
    tools = load_tools(empty_config, session_id="s1")
    assert {tool.name for tool in tools} == {"save_itinerary", "save_budget"}


def test_labels_cover_artifact_tools(service_config: TravelConfig) -> None:
    for tool in load_tools(service_config, session_id="s1"):
        assert tool.name in TOOL_LABELS
        assert TOOL_LABELS[tool.name]


def test_env_flag_does_not_affect_registration(monkeypatch, service_config: TravelConfig) -> None:
    monkeypatch.setenv("AMAP_API_KEY", "env-key-123456789")
    get_settings.cache_clear()

    names = {tool.name for tool in load_tools(service_config, session_id="s1")}
    assert {"save_itinerary", "save_budget"} <= names
