"""回答流结束后，从对话中提取结构化行程 / 预算的兜底方案。

为什么需要兜底：结构化数据优先由模型主动调用 save_itinerary / save_budget 工具写入；
但部分模型（尤其小参数本地模型）不会主动调工具。这里在回答结束后，用同一个模型
再做一次「只输出 JSON」的提取，保证前端行程页 / 预算页仍有数据。

约束：

- 只提取对话里真实出现的信息（提示词明确要求不要编造）；
- 输出必须是严格 JSON，解析失败会重试一次，仍失败就放弃（不会发假数据）；
- 提取带超时；失败 / 超时只写日志，不影响已经流式输出的回答。
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from typing import Any, Sequence

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage

from app.artifacts.schemas import normalize_budget, normalize_itinerary

__all__ = ["extract_plan", "looks_like_travel_plan"]

logger = logging.getLogger(__name__)

MAX_ANSWER_CHARS = 12000
"""喂给提取器的助手回答最大字符数（防止超长回答把上下文撑爆）。"""

_DEFAULT_TIMEOUT = 30.0

_DAY_MARKER = re.compile(
    r"(?:Day\s*[0-9０-９一二三四五六七八九十]+|第\s*[0-9０-９一二三四五六七八九十]+\s*天|\bD[0-9]{1,2}\b)",
    re.IGNORECASE,
)
_PLAN_HINT = re.compile(r"(?:行程|预算|花费|费用|攻略|路线)", re.IGNORECASE)
_FENCE_PATTERN = re.compile(r"\x60{3}(?:json)?\s*([\s\S]*?)\x60{3}")
"""(?:json)? 代码块包裹的 JSON 文本；用 \x60 表示反引号，避免源码里出现三连反引号。"""

_SYSTEM_PROMPT = """你是旅行计划结构化提取器。请从对话中提取最终的旅行行程与预算估算，只输出一个 JSON 对象，不要输出 Markdown 代码块、不要解释。

JSON 结构：
{
  "itinerary": {
    "destination": "城市名或 null",
    "startDate": "YYYY-MM-DD 或 null",
    "endDate": "YYYY-MM-DD 或 null",
    "days": [
      {
        "day": 1,
        "title": "当天主题或 null",
        "date": "YYYY-MM-DD 或 null",
        "summary": "当天概述或 null",
        "spots": [
          {
            "name": "地点名称（必填）",
            "startTime": "HH:MM 或 null",
            "endTime": "HH:MM 或 null",
            "category": "sight / food / transport / hotel / activity 之一或 null",
            "address": "地址或 null",
            "cost": 数字或 null,
            "notes": "备注或 null"
          }
        ]
      }
    ]
  },
  "budget": {
    "currency": "CNY",
    "items": [
      {"category": "tickets / hotel / food / transport 之一", "label": "展示名或 null", "amount": 数字, "note": "说明或 null"}
    ]
  }
}

规则：
1. 只提取对话里真实出现的信息；没有的信息用 null 或省略，绝对不要编造日期、价格、地址。
2. 行程必须按天组织（Day 1 / Day 2 ...），地点名称与顺序要和助手回答一致。
3. 如果对话里没有行程，itinerary 输出 null；没有预算，budget 输出 null。
4. 只输出 JSON 本体，第一个字符必须是 {，最后一个字符必须是 }。"""


def looks_like_travel_plan(answer: str) -> bool:
    """回答是否像一份旅行计划（决定要不要做兜底提取，避免闲聊也多发一次模型请求）。"""
    text = (answer or "").strip()
    if len(text) < 40:
        return False
    if len(text) >= 120 and _DAY_MARKER.search(text):
        return True
    return bool(_PLAN_HINT.search(text)) and ("元" in text or "¥" in text)


def _message_text(message: Any) -> str:
    """取出模型回复的文本（兼容 str 与 content blocks）。"""
    content = getattr(message, "content", message)
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict) and isinstance(block.get("text"), str):
                parts.append(block["text"])
        return "".join(parts)
    return ""


def _extract_json(text: str) -> dict[str, Any] | None:
    """从模型输出里取第一个 JSON 对象（容忍代码块包裹与前后废话）。"""
    cleaned = (text or "").strip()
    fenced = _FENCE_PATTERN.search(cleaned)
    if fenced:
        cleaned = fenced.group(1).strip()
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start == -1 or end <= start:
        return None
    try:
        payload = json.loads(cleaned[start : end + 1])
    except ValueError:
        return None
    return payload if isinstance(payload, dict) else None


def _parse_payload(payload: dict[str, Any]) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """把提取 JSON 归一化成行程 / 预算 dict。"""
    itinerary_raw = payload.get("itinerary")
    if not isinstance(itinerary_raw, dict) and ("days" in payload or "spots" in payload):
        itinerary_raw = payload
    budget_raw = payload.get("budget")

    itinerary = normalize_itinerary(itinerary_raw) if isinstance(itinerary_raw, dict) else None
    budget = normalize_budget(budget_raw) if isinstance(budget_raw, dict) else None
    return itinerary, budget


def _build_prompt(user_message: str, answer_text: str) -> str:
    return (
        "【用户需求】\n"
        f"{(user_message or '').strip()[:2000]}\n\n"
        "【助手回答】\n"
        f"{(answer_text or '').strip()[:MAX_ANSWER_CHARS]}\n\n"
        "请提取并只输出 JSON。"
    )


async def extract_plan(
    model: BaseChatModel,
    *,
    user_message: str,
    answer_text: str,
    timeout: float = _DEFAULT_TIMEOUT,
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """从一轮对话中提取行程与预算；失败返回 (None, None)。

    :param model: 本轮对话使用的聊天模型（未绑定工具的原始模型即可）
    :param user_message: 本轮用户消息
    :param answer_text: 助手本轮回答（Markdown 文本）
    :param timeout: 整个提取过程（含一次重试）的超时秒数
    """
    answer = (answer_text or "").strip()
    if not answer:
        return None, None

    deadline = time.monotonic() + max(0.05, float(timeout))
    base_messages: Sequence[Any] = [
        SystemMessage(content=_SYSTEM_PROMPT),
        HumanMessage(content=_build_prompt(user_message, answer)),
    ]

    async def _call(messages: Sequence[Any]) -> str:
        remaining = deadline - time.monotonic()
        if remaining <= 0.5:
            raise asyncio.TimeoutError
        response = await asyncio.wait_for(model.ainvoke(list(messages)), timeout=remaining)
        return _message_text(response)

    try:
        text = await _call(base_messages)
    except asyncio.TimeoutError:
        logger.warning("结构化提取超时（%.1fs），本轮跳过行程/预算整理", timeout)
        return None, None
    except asyncio.CancelledError:
        raise
    except Exception:  # noqa: BLE001 - 提取失败不应影响已经生成的回答
        logger.warning("结构化提取调用失败，本轮跳过行程/预算整理", exc_info=True)
        return None, None

    payload = _extract_json(text)
    if payload is None:
        # 第一次输出不是合法 JSON：把输出还给模型，要求它只输出 JSON 再试一次
        retry_messages = [
            *base_messages,
            AIMessage(content=text[:4000]),
            HumanMessage(content="上面的输出不是合法 JSON。请只输出 JSON 对象，不要任何解释、不要代码块。"),
        ]
        try:
            retry_text = await _call(retry_messages)
        except asyncio.TimeoutError:
            logger.warning("结构化提取重试超时，本轮跳过行程/预算整理")
            return None, None
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            logger.warning("结构化提取重试失败，本轮跳过行程/预算整理", exc_info=True)
            return None, None
        payload = _extract_json(retry_text)
        if payload is None:
            logger.warning("结构化提取连续两次都不是合法 JSON，本轮跳过行程/预算整理")
            return None, None

    itinerary, budget = _parse_payload(payload)
    logger.info(
        "结构化提取完成：行程=%s（%d 天），预算=%s",
        "有" if itinerary else "无",
        len(itinerary.get("days") or []) if itinerary else 0,
        "有" if budget else "无",
    )
    return itinerary, budget
