"""行程 / 预算的 Agent 工具：把结构化数据写进 ArtifactStore，供前端页面展示。

两个工具只在有 sessionId 的对话请求里注册（见 app/services/tools/load_tools）：

- save_itinerary：模型给出按天行程时调用，保存完整行程；
- save_budget：模型给出费用估算时调用，保存预算明细。

设计约定与第三方工具一致：返回紧凑 JSON 字符串；失败返回 {"ok": false, "error": ...}，
绝不向 LangGraph 抛异常。工具只做数据校验 / 持久化，不影响文字回答。
"""

from __future__ import annotations

import json
import logging
from typing import Any

from langchain_core.tools import BaseTool, tool
from pydantic import BaseModel, Field

from app.artifacts.schemas import normalize_budget, normalize_itinerary
from app.artifacts.store import ArtifactStore, get_artifact_store

__all__ = [
    "SaveBudgetInput",
    "SaveBudgetItemInput",
    "SaveDayInput",
    "SaveItineraryInput",
    "SaveSpotInput",
    "build_artifact_tools",
]

logger = logging.getLogger(__name__)


class SaveSpotInput(BaseModel):
    """save_itinerary 工具里的一个景点。"""

    name: str = Field(description="景点 / 安排名称，必填")
    start_time: str | None = Field(default=None, description="开始时间，HH:MM，例如 09:30")
    end_time: str | None = Field(default=None, description="结束时间，HH:MM，例如 11:00")
    category: str | None = Field(
        default=None,
        description="类别：sight 景点 / food 餐饮 / transport 交通 / hotel 住宿 / activity 体验",
    )
    address: str | None = Field(default=None, description="地址，如已知")
    cost: float | None = Field(default=None, description="预估花费（元），只填回答里出现过的数字")
    notes: str | None = Field(default=None, description="备注 / 建议，如已知")


class SaveDayInput(BaseModel):
    """save_itinerary 工具里的一天。"""

    day: int | None = Field(default=None, description="第几天（1 开始），可省略，按顺序补全")
    title: str | None = Field(default=None, description="当天主题，例如 西湖环线")
    date: str | None = Field(default=None, description="日期 YYYY-MM-DD，如用户给了日期")
    summary: str | None = Field(default=None, description="当天概述")
    spots: list[SaveSpotInput] = Field(default_factory=list, description="当天的景点 / 安排列表")


class SaveItineraryInput(BaseModel):
    """save_itinerary 工具的完整参数。"""

    destination: str | None = Field(default=None, description="目的地城市，例如 杭州")
    start_date: str | None = Field(default=None, description="出发日期 YYYY-MM-DD，如已知")
    end_date: str | None = Field(default=None, description="返程日期 YYYY-MM-DD，如已知")
    days: list[SaveDayInput] = Field(default_factory=list, description="按天组织的行程")


class SaveBudgetItemInput(BaseModel):
    """save_budget 工具里的一条预算明细。"""

    category: str = Field(description="类别：tickets 门票 / hotel 酒店 / food 餐饮 / transport 交通")
    label: str | None = Field(default=None, description="展示名称，例如 景点门票")
    amount: float = Field(description="金额（元）")
    note: str | None = Field(default=None, description="说明")


class SaveBudgetInput(BaseModel):
    """save_budget 工具的完整参数。"""

    currency: str = Field(default="CNY", description="货币代码，默认 CNY")
    items: list[SaveBudgetItemInput] = Field(default_factory=list, description="预算明细")
    total: float | None = Field(default=None, description="总花费；省略时后端按明细求和")


def _dump(payload: dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False)


def _as_dict(item: Any) -> dict[str, Any]:
    """把 pydantic 模型 / dict 统一转成 dict（兼容不同 langchain 版本的传参形态）。"""
    if isinstance(item, BaseModel):
        return item.model_dump(by_alias=True, exclude_none=True)
    return dict(item) if isinstance(item, dict) else {}


def build_artifact_tools(
    session_id: str,
    *,
    store: ArtifactStore | None = None,
) -> list[BaseTool]:
    """构造两个结构化数据工具（绑定会话，按会话覆盖保存）。

    :param session_id: 当前对话会话 id（由 runner 传入）
    :param store: 覆盖用的存储（测试注入临时 SQLite）；缺省用全局 ArtifactStore
    :returns: [save_itinerary, save_budget]；session_id 为空时返回 []
    """
    cleaned_session = (session_id or "").strip()
    if not cleaned_session:
        return []
    artifact_store = store or get_artifact_store()

    @tool("save_itinerary", args_schema=SaveItineraryInput)
    async def save_itinerary(
        destination: str | None = None,
        start_date: str | None = None,
        end_date: str | None = None,
        days: list[Any] | None = None,
    ) -> str:
        """把本轮生成的按天行程保存为结构化数据，供前端「行程」页和地图使用。

        什么时候必须调用：你的回答里给出了按天行程（Day 1 / Day 2 ... 每天包含景点、
        餐饮、交通或住宿安排）时，在回答前调用一次本工具，把完整行程传进来。

        参数：destination 目的地；start_date / end_date 日期（已知才填）；days 按天列表，
        每天包含 day、title、date、summary 与 spots（景点名称必填，时间段、类别、地址、
        预估花费、备注按回答中真实出现的内容填写，没有的字段省略）。

        只保存回答里真实出现的信息，不要编造；本工具不会影响你给用户的文字回答。
        """
        try:
            raw_days = [_as_dict(item) for item in (days or [])]
            for day in raw_days:
                spots = day.get("spots")
                if isinstance(spots, list):
                    day["spots"] = [_as_dict(spot) for spot in spots]
            itinerary = normalize_itinerary(
                {
                    "destination": destination,
                    "start_date": start_date,
                    "end_date": end_date,
                    "days": raw_days,
                }
            )
        except Exception as exc:  # noqa: BLE001 - 校验失败返回可读错误给模型
            logger.warning("save_itinerary 数据校验失败：%s", type(exc).__name__)
            return _dump({"ok": False, "error": "行程数据格式不正确，请检查后重新调用（景点名称必填）。"})

        if itinerary is None:
            return _dump(
                {
                    "ok": False,
                    "error": "行程数据不完整（至少需要一天且每天至少一个带名称的景点），未保存。",
                }
            )

        try:
            await artifact_store.save(cleaned_session, "itinerary", itinerary)
        except Exception:  # noqa: BLE001 - 存储失败不能拖垮对话
            logger.exception("保存行程失败（session=%s）", cleaned_session)
            return _dump({"ok": False, "error": "行程保存失败，请稍后重试。"})

        spot_count = sum(len(day.get("spots") or []) for day in itinerary.get("days") or [])
        logger.info(
            "已保存行程（session=%s）：%d 天 / %d 个景点",
            cleaned_session,
            len(itinerary.get("days") or []),
            spot_count,
        )
        return _dump(
            {
                "ok": True,
                "saved": "itinerary",
                "days": len(itinerary.get("days") or []),
                "spots": spot_count,
                "note": "行程已保存，用户会在前端「行程」页看到；不需要再向用户复述工具调用。",
            }
        )

    @tool("save_budget", args_schema=SaveBudgetInput)
    async def save_budget(
        currency: str = "CNY",
        items: list[Any] | None = None,
        total: float | None = None,
    ) -> str:
        """把本轮给出的费用估算保存为结构化预算，供前端「预算」页和导出使用。

        什么时候必须调用：你的回答里给出了旅行费用估算（门票 / 酒店 / 餐饮 / 交通等金额）。
        参数：currency 货币（默认 CNY）；items 明细列表，每条包含 category（tickets 门票 /
        hotel 酒店 / food 餐饮 / transport 交通）、label 展示名、amount 金额、note 说明；
        total 总花费（省略时后端按明细求和）。只填回答里真实出现过的数字，没有就省略。

        本工具不会影响你给用户的文字回答。
        """
        try:
            raw_items = [_as_dict(item) for item in (items or [])]
            budget = normalize_budget({"currency": currency, "items": raw_items, "total": total})
        except Exception as exc:  # noqa: BLE001
            logger.warning("save_budget 数据校验失败：%s", type(exc).__name__)
            return _dump({"ok": False, "error": "预算数据格式不正确（每条需要 category 与数字 amount）。"})

        if budget is None:
            return _dump({"ok": False, "error": "预算没有有效明细（至少一条 category + amount），未保存。"})

        try:
            await artifact_store.save(cleaned_session, "budget", budget)
        except Exception:  # noqa: BLE001
            logger.exception("保存预算失败（session=%s）", cleaned_session)
            return _dump({"ok": False, "error": "预算保存失败，请稍后重试。"})

        logger.info("已保存预算（session=%s）：%d 条明细", cleaned_session, len(budget.get("items") or []))
        return _dump(
            {
                "ok": True,
                "saved": "budget",
                "items": len(budget.get("items") or []),
                "total": budget.get("total"),
                "note": "预算已保存，用户会在前端「预算」页看到；不需要再向用户复述工具调用。",
            }
        )

    return [save_itinerary, save_budget]
