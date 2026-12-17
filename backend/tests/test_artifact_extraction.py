"""结构化提取兜底（extraction）：启发式、JSON 解析与重试、失败降级。"""

from __future__ import annotations

import asyncio

import pytest
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult

from app.artifacts.extraction import extract_plan, looks_like_travel_plan


class ScriptedChatModel(BaseChatModel):
    """按顺序返回预设内容的假模型（离线，不调用真实 LLM）。"""

    responses: list[str]
    cursor: int = 0

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def _generate(self, messages, stop=None, run_manager=None, **kwargs) -> ChatResult:
        index = min(self.cursor, len(self.responses) - 1)
        self.cursor += 1
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content=self.responses[index]))])


_VALID_JSON = """{
  "itinerary": {
    "destination": "杭州",
    "days": [
      {"day": 1, "title": "西湖", "spots": [
        {"name": "断桥", "startTime": "09:30", "category": "sight", "cost": 0},
        {"name": "楼外楼", "startTime": "11:30", "category": "food", "cost": 200}
      ]}
    ]
  },
  "budget": {"items": [{"category": "tickets", "amount": 320}]}
}"""

_LONG_PLAN = """## 杭州 3 天行程

Day 1 西湖环线：上午断桥，下午游船。
Day 2 灵隐寺 + 龙井村，晚上河坊街。
Day 3 西溪湿地，下午返程。
预算约 3000 元，其中酒店 1500 元、餐饮 800 元、门票 400 元、交通 300 元。
"""


def test_looks_like_travel_plan() -> None:
    assert looks_like_travel_plan(_LONG_PLAN)
    assert not looks_like_travel_plan("你好，有什么可以帮你？")
    assert not looks_like_travel_plan("Day 1")  # 太短
    assert looks_like_travel_plan(
        "这次旅行预算大概 3000 元，主要花在酒店和交通上，具体可以按你的偏好再调整。"
    )


async def test_extract_plan_parses_json() -> None:
    model = ScriptedChatModel(responses=[_VALID_JSON])

    itinerary, budget = await extract_plan(model, user_message="帮我规划杭州行程", answer_text=_LONG_PLAN)

    assert itinerary is not None and budget is not None
    assert itinerary["destination"] == "杭州"
    assert itinerary["days"][0]["spots"][0]["name"] == "断桥"
    assert itinerary["days"][0]["spots"][1]["cost"] == 200.0
    assert budget["items"][0]["category"] == "tickets"


async def test_extract_plan_accepts_code_fenced_json() -> None:
    model = ScriptedChatModel(responses=["这是结果：\n\n" + chr(96) * 3 + "json\n" + _VALID_JSON + "\n" + chr(96) * 3])

    itinerary, budget = await extract_plan(model, user_message="x", answer_text=_LONG_PLAN)

    assert itinerary is not None
    assert budget is not None


async def test_extract_plan_retries_after_invalid_json() -> None:
    model = ScriptedChatModel(responses=["抱歉，我不会输出 JSON", _VALID_JSON])

    itinerary, _ = await extract_plan(model, user_message="x", answer_text=_LONG_PLAN)

    assert itinerary is not None
    assert model.cursor == 2


async def test_extract_plan_gives_up_after_two_invalid_outputs() -> None:
    model = ScriptedChatModel(responses=["no json", "still no json"])

    assert await extract_plan(model, user_message="x", answer_text=_LONG_PLAN) == (None, None)


async def test_extract_plan_accepts_bare_itinerary_payload() -> None:
    model = ScriptedChatModel(
        responses=['{"destination": "成都", "days": [{"day": 1, "spots": [{"name": "熊猫基地"}]}]}']
    )

    itinerary, budget = await extract_plan(model, user_message="x", answer_text=_LONG_PLAN)

    assert itinerary is not None and budget is None
    assert itinerary["destination"] == "成都"


async def test_extract_plan_returns_none_for_empty_answer() -> None:
    model = ScriptedChatModel(responses=[_VALID_JSON])
    assert await extract_plan(model, user_message="x", answer_text="   ") == (None, None)


async def test_extract_plan_swallows_model_errors() -> None:
    class BoomModel(ScriptedChatModel):
        def _generate(self, messages, stop=None, run_manager=None, **kwargs):
            raise RuntimeError("upstream boom")

    model = BoomModel(responses=["x"])
    assert await extract_plan(model, user_message="x", answer_text=_LONG_PLAN) == (None, None)


async def test_extract_plan_respects_timeout() -> None:
    class SlowModel(BaseChatModel):
        @property
        def _llm_type(self) -> str:
            return "slow"

        def _generate(self, messages, stop=None, run_manager=None, **kwargs):
            return ChatResult(generations=[ChatGeneration(message=AIMessage(content=_VALID_JSON))])

        async def _agenerate(self, messages, stop=None, run_manager=None, **kwargs):
            await asyncio.sleep(0.4)
            return ChatResult(generations=[ChatGeneration(message=AIMessage(content=_VALID_JSON))])

    started = asyncio.get_event_loop().time()
    result = await extract_plan(SlowModel(), user_message="x", answer_text=_LONG_PLAN, timeout=0.05)
    elapsed = asyncio.get_event_loop().time() - started

    assert result == (None, None)
    assert elapsed < 0.4
