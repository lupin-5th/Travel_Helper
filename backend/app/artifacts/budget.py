"""预算兜底：当模型没有单独给出预算时，从行程条目的花费汇总。

这不是「编预算」：只汇总行程里真实带 cost 的条目，按前端固定类别归类，
并注明「由行程条目预估花费汇总」，没有花费数据时返回 None。
"""

from __future__ import annotations

from collections import OrderedDict
from typing import Any, Mapping

from app.artifacts.schemas import normalize_budget

__all__ = ["CATEGORY_LABELS", "SPOT_TO_BUDGET_CATEGORY", "derive_budget"]

SPOT_TO_BUDGET_CATEGORY: dict[str, str] = {
    "sight": "tickets",
    "activity": "tickets",
    "food": "food",
    "hotel": "hotel",
    "transport": "transport",
}
"""行程景点类别 → 前端预算类别（activity 归到门票类）。"""

CATEGORY_LABELS: dict[str, str] = {
    "tickets": "景点门票",
    "hotel": "住宿",
    "food": "餐饮",
    "transport": "交通",
}
"""预算类别中文名（前端也有同样映射，这里写进 label 便于导出文件展示）。"""


def derive_budget(itinerary: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """从行程条目的花费汇总预算；没有任何有效花费时返回 None。"""
    if not isinstance(itinerary, Mapping):
        return None

    totals: "OrderedDict[str, float]" = OrderedDict()
    for day in itinerary.get("days") or []:
        if not isinstance(day, Mapping):
            continue
        for spot in day.get("spots") or []:
            if not isinstance(spot, Mapping):
                continue
            cost = spot.get("cost")
            if isinstance(cost, bool) or not isinstance(cost, (int, float)):
                continue
            if cost <= 0:
                continue
            category = SPOT_TO_BUDGET_CATEGORY.get(str(spot.get("category") or ""), "tickets")
            totals[category] = totals.get(category, 0.0) + float(cost)

    if not totals:
        return None

    items = [
        {
            "category": category,
            "label": CATEGORY_LABELS.get(category, category),
            "amount": round(amount, 2),
            "note": "由行程条目预估花费汇总",
        }
        for category, amount in totals.items()
    ]
    return normalize_budget({"currency": "CNY", "items": items})
