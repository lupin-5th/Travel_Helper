"""结构化数据流水线：行程 / 预算 / 地图事件产出、兜底提取与缓存。

全部离线：extraction 与 map_builder 都被 monkeypatch，不访问模型 / 网络。
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from typing import Any

import pytest
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult

import app.artifacts.pipeline as pipeline_module
from app.artifacts.pipeline import build_artifact_events
from app.artifacts.schemas import normalize_itinerary
from app.artifacts.store import ArtifactStore
from app.config import get_settings
from app.models.config import TravelConfig

SAMPLE_ITINERARY_RAW: dict[str, Any] = {
    "destination": "杭州",
    "startDate": "2026-12-20",
    "days": [
        {
            "day": 1,
            "title": "西湖环线",
            "spots": [
                {"name": "西湖断桥", "category": "sight", "cost": 0},
                {"name": "楼外楼", "category": "food", "cost": 200},
            ],
        }
    ],
}

PLAN_ANSWER = (
    "## 杭州 3 天行程\n\n"
    "Day 1 西湖环线：上午断桥，下午游船。\n"
    "Day 2 灵隐寺 + 龙井村，晚上河坊街。\n"
    "Day 3 西溪湿地，下午返程。\n"
    "预算约 3000 元，其中酒店 1500 元、餐饮 800 元。\n"
)

CHITCHAT_ANSWER = "你好呀，我是行迹 AI，可以帮你规划旅行。"

SAMPLE_MAP: dict[str, Any] = {
    "points": [{"id": "spot_1_1", "name": "西湖断桥", "lng": 120.15, "lat": 30.26, "day": 1}],
    "route": None,
    "sourceUpdatedAt": "2026-12-08T21:00:00+08:00",
}


class ScriptedChatModel(BaseChatModel):
    responses: list[str]
    cursor: int = 0

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        index = min(self.cursor, len(self.responses) - 1)
        self.cursor += 1
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content=self.responses[index]))])


async def _collect(events: AsyncIterator[tuple[str, dict]]) -> list[tuple[str, dict]]:
    return [event async for event in events]


async def _run_pipeline(
    monkeypatch,
    tmp_path,
    *,
    answer: str = CHITCHAT_ANSWER,
    config: TravelConfig | None = None,
    map_payload: dict | None = None,
    extracted: tuple[dict | None, dict | None] = (None, None),
    model: ScriptedChatModel | None = None,
    seeded: dict[str, dict] | None = None,
) -> tuple[list[tuple[str, dict]], ArtifactStore, dict[str, Any]]:
    """跑一次流水线，返回（事件列表, store, 调用记录）。"""
    store = ArtifactStore(tmp_path / "artifacts.db")
    for kind, payload in (seeded or {}).items():
        await store.save("s1", kind, payload)  # type: ignore[arg-type]

    calls: dict[str, Any] = {"map": [], "extract": 0}

    async def fake_builder(itinerary: dict, **kwargs: Any) -> dict | None:
        calls["map"].append({"itinerary": itinerary, **kwargs})
        return map_payload

    async def fake_extract(model_: Any, **kwargs: Any) -> tuple[dict | None, dict | None]:
        calls["extract"] += 1
        return extracted

    monkeypatch.setattr(pipeline_module, "build_map_payload", fake_builder)
    monkeypatch.setattr(pipeline_module.extraction, "extract_plan", fake_extract)

    events = await _collect(
        build_artifact_events(
            session_id="s1",
            config=config or TravelConfig(),
            model=model or ScriptedChatModel(responses=["x"]),
            user_message="帮我规划杭州三天行程",
            answer_text=answer,
            store=store,
        )
    )
    return events, store, calls


async def test_emits_itinerary_budget_and_map(monkeypatch, tmp_path, service_config) -> None:
    itinerary = normalize_itinerary(SAMPLE_ITINERARY_RAW, updated_at="2026-12-08T21:00:00+08:00")
    assert itinerary is not None

    events, store, calls = await _run_pipeline(
        monkeypatch,
        tmp_path,
        config=service_config,
        map_payload=SAMPLE_MAP,
        seeded={"itinerary": itinerary},
    )

    assert [name for name, _ in events] == ["itinerary", "budget", "map"]
    assert events[0][1]["destination"] == "杭州"
    budget = events[1][1]
    assert {item["category"]: item["amount"] for item in budget["items"]} == {"tickets": 0.0, "food": 200.0} or {
        item["category"]: item["amount"] for item in budget["items"]
    } == {"food": 200.0}
    assert events[2][1] == SAMPLE_MAP

    # 生成行程后应同步登记到按城市管理的 Trip 索引
    from app.trips.store import get_trip_store

    trip = get_trip_store().get_by_session_sync("s1")
    assert trip is not None
    assert trip["city"] == "杭州"

    # 地图用请求配置里的高德 Key 构建，并写入缓存
    assert len(calls["map"]) == 1
    assert calls["map"][0]["amap_key"] == service_config.services.amap_key.get_secret_value()
    assert (await store.load("s1", "map")) == SAMPLE_MAP
    assert (await store.load("s1", "budget")) is not None


async def test_derives_budget_from_spot_costs(monkeypatch, tmp_path) -> None:
    itinerary = normalize_itinerary(SAMPLE_ITINERARY_RAW)
    assert itinerary is not None

    events, store, _ = await _run_pipeline(
        monkeypatch,
        tmp_path,
        map_payload=None,
        seeded={"itinerary": itinerary},
    )

    assert [name for name, _ in events] == ["itinerary", "budget"]
    budget = events[1][1]
    assert budget["total"] == 200.0
    assert budget["items"][0]["note"] == "由行程条目预估花费汇总"
    assert (await store.load("s1", "budget")) == budget


async def test_no_itinerary_no_extraction_for_chitchat(monkeypatch, tmp_path) -> None:
    events, _, calls = await _run_pipeline(monkeypatch, tmp_path, answer=CHITCHAT_ANSWER)

    assert events == []
    assert calls["extract"] == 0
    assert calls["map"] == []


async def test_extracts_when_answer_looks_like_plan(monkeypatch, tmp_path) -> None:
    itinerary = normalize_itinerary(SAMPLE_ITINERARY_RAW)
    budget = {"currency": "CNY", "items": [{"category": "tickets", "label": "门票", "amount": 320}], "total": 320}

    events, store, calls = await _run_pipeline(
        monkeypatch,
        tmp_path,
        answer=PLAN_ANSWER,
        extracted=(itinerary, budget),
        map_payload=None,
    )

    assert calls["extract"] == 1
    assert [name for name, _ in events] == ["itinerary", "budget"]
    assert (await store.load("s1", "itinerary")) is not None
    assert (await store.load("s1", "budget")) is not None


async def test_extraction_returns_nothing(monkeypatch, tmp_path) -> None:
    events, _, calls = await _run_pipeline(
        monkeypatch,
        tmp_path,
        answer=PLAN_ANSWER,
        extracted=(None, None),
    )
    assert calls["extract"] == 1
    assert events == []


async def test_extraction_disabled_by_env(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("ARTIFACT_EXTRACTION_ENABLED", "false")
    get_settings.cache_clear()

    events, _, calls = await _run_pipeline(
        monkeypatch,
        tmp_path,
        answer=PLAN_ANSWER,
        extracted=(normalize_itinerary(SAMPLE_ITINERARY_RAW), None),
    )

    assert calls["extract"] == 0
    assert events == []


async def test_cached_map_is_reused_when_itinerary_unchanged(
    monkeypatch, tmp_path, service_config
) -> None:
    itinerary = normalize_itinerary(SAMPLE_ITINERARY_RAW, updated_at="2026-12-08T21:00:00+08:00")
    assert itinerary is not None
    cached_map = {**SAMPLE_MAP, "sourceUpdatedAt": itinerary["updatedAt"]}

    events, _, calls = await _run_pipeline(
        monkeypatch,
        tmp_path,
        config=service_config,
        map_payload={"points": [], "route": None, "sourceUpdatedAt": itinerary["updatedAt"]},
        seeded={"itinerary": itinerary, "map": cached_map},
    )

    assert calls["map"] == []
    assert ("map", cached_map) in events


async def test_stale_map_is_rebuilt(monkeypatch, tmp_path, service_config) -> None:
    itinerary = normalize_itinerary(SAMPLE_ITINERARY_RAW, updated_at="2026-12-09T08:00:00+08:00")
    assert itinerary is not None
    cached_map = {**SAMPLE_MAP, "sourceUpdatedAt": "2026-01-01T00:00:00+08:00"}

    events, store, calls = await _run_pipeline(
        monkeypatch,
        tmp_path,
        config=service_config,
        map_payload=SAMPLE_MAP,
        seeded={"itinerary": itinerary, "map": cached_map},
    )

    assert len(calls["map"]) == 1
    assert ("map", SAMPLE_MAP) in events
    assert (await store.load("s1", "map")) == SAMPLE_MAP


async def test_map_disabled_by_env(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("ARTIFACT_MAP_ENABLED", "false")
    get_settings.cache_clear()
    itinerary = normalize_itinerary(SAMPLE_ITINERARY_RAW)
    assert itinerary is not None

    events, _, calls = await _run_pipeline(
        monkeypatch,
        tmp_path,
        map_payload=SAMPLE_MAP,
        seeded={"itinerary": itinerary},
    )

    assert calls["map"] == []
    assert "map" not in {name for name, _ in events}


async def test_map_builder_returns_none(monkeypatch, tmp_path) -> None:
    itinerary = normalize_itinerary(SAMPLE_ITINERARY_RAW)
    assert itinerary is not None

    events, store, calls = await _run_pipeline(
        monkeypatch,
        tmp_path,
        map_payload=None,
        seeded={"itinerary": itinerary},
    )

    assert len(calls["map"]) == 1
    assert "map" not in {name for name, _ in events}
    assert (await store.load("s1", "map")) is None


async def test_stale_map_cleared_when_rebuild_fails(monkeypatch, tmp_path) -> None:
    itinerary = normalize_itinerary(SAMPLE_ITINERARY_RAW, updated_at="2026-12-09T08:00:00+08:00")
    assert itinerary is not None
    cached_map = {**SAMPLE_MAP, "sourceUpdatedAt": "2026-01-01T00:00:00+08:00"}

    events, _, _ = await _run_pipeline(
        monkeypatch,
        tmp_path,
        map_payload=None,
        seeded={"itinerary": itinerary, "map": cached_map},
    )

    map_events = [payload for name, payload in events if name == "map"]
    assert map_events == [{"points": [], "route": None, "sourceUpdatedAt": itinerary["updatedAt"]}]


async def test_pipeline_never_raises_when_map_builder_raises(monkeypatch, tmp_path) -> None:
    itinerary = normalize_itinerary(SAMPLE_ITINERARY_RAW)
    assert itinerary is not None

    async def boom_builder(itinerary_: dict, **kwargs: Any) -> dict | None:
        raise RuntimeError("amap down")

    monkeypatch.setattr(pipeline_module, "build_map_payload", boom_builder)

    events = await _collect(
        build_artifact_events(
            session_id="s1",
            config=TravelConfig(),
            model=ScriptedChatModel(responses=["x"]),
            user_message="x",
            answer_text=CHITCHAT_ANSWER,
            store=_seeded_store(tmp_path, itinerary),
        )
    )

    assert "itinerary" in {name for name, _ in events}


def _seeded_store(tmp_path, itinerary: dict) -> ArtifactStore:
    store = ArtifactStore(tmp_path / "artifacts-2.db")
    store.save_sync("s1", "itinerary", itinerary)
    return store
