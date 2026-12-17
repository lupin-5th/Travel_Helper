"""行程编辑：删除 / 上下移动（新增与修改需要前端编辑表单，暂未开放）。

前端行程页的编辑按钮只带 action / spotId / day / direction 四个参数
（见 frontend/src/types/index.ts 的 onEditItinerary 契约），没有景点内容字段，
所以：

- remove、move 可以完整实现；
- add、modify 需要前端先提供编辑表单（名称 / 时间 / 花费等），当前返回可读的 400，
  前端会 Toast 提示，不会假装成功。

所有操作都在归一化后的 camelCase dict 上做（days / spots / id / updatedAt 等键）。
"""

from __future__ import annotations

import copy
from typing import Any, Mapping

from app.artifacts.schemas import normalize_itinerary, now_iso

__all__ = ["ArtifactEditError", "apply_itinerary_edit"]


class ArtifactEditError(Exception):
    """行程编辑失败；str(exc) 可以直接展示给用户。"""


def _find_spot(
    days: list[Mapping[str, Any]], spot_id: str
) -> tuple[int, int, str]:
    """返回 (第几天下标, 景点下标, 景点名)；找不到抛 ArtifactEditError。"""
    for day_index, day in enumerate(days):
        spots = day.get("spots") or []
        if not isinstance(spots, list):
            continue
        for spot_index, spot in enumerate(spots):
            if not isinstance(spot, Mapping):
                continue
            if str(spot.get("id")) == str(spot_id):
                return day_index, spot_index, str(spot.get("name") or "该景点")
    raise ArtifactEditError("没有找到要编辑的景点，请刷新行程后重试。")


def apply_itinerary_edit(
    itinerary: Mapping[str, Any],
    *,
    action: str,
    spot_id: str | None = None,
    direction: str | None = None,
) -> dict[str, Any]:
    """对已保存的行程应用一次编辑，返回**新的**归一化行程 dict。

    :param itinerary: 已保存的归一化行程（camelCase dict）
    :param action: remove / move（add / modify 需要编辑表单，暂未开放）
    :param spot_id: 要编辑的景点 id（前端来自 ItinerarySpot.id）
    :param direction: move 时必填，up / down
    :raises ArtifactEditError: 参数不合法 / 找不到景点 / 操作后行程为空
    """
    normalized_action = (action or "").strip().lower()
    if normalized_action in ("add", "modify"):
        raise ArtifactEditError(
            "新增 / 修改景点需要前端编辑表单提供景点信息（名称、时间、花费等），"
            "当前前端还没有该表单；接口已预留，后续接入编辑器后开放。"
        )
    if normalized_action not in ("remove", "move"):
        raise ArtifactEditError(f"不支持的行程编辑动作：{action}")

    if not spot_id:
        raise ArtifactEditError("缺少 spotId，无法定位要编辑的景点。")

    updated: dict[str, Any] = copy.deepcopy(dict(itinerary))
    days = updated.get("days")
    if not isinstance(days, list) or not days:
        raise ArtifactEditError("当前会话还没有行程数据，请先在对话中生成行程。")

    day_index, spot_index, spot_name = _find_spot(days, spot_id)
    day = days[day_index]
    spots = day.setdefault("spots", [])

    message: str
    if normalized_action == "remove":
        spots.pop(spot_index)
        message = f"已删除景点「{spot_name}」。"
    else:  # move
        if direction not in ("up", "down"):
            raise ArtifactEditError("上移 / 下移需要 direction=up 或 down。")
        target_index = spot_index - 1 if direction == "up" else spot_index + 1
        if target_index < 0 or target_index >= len(spots):
            message = "已经在最前 / 最后，无需移动。"
        else:
            spots[spot_index], spots[target_index] = spots[target_index], spots[spot_index]
            message = f"已{'上移' if direction == 'up' else '下移'}景点「{spot_name}」。"

    normalized = normalize_itinerary(
        updated,
        updated_at=now_iso(),
        require_spots=False,
        keep_empty_days=True,
    )
    if normalized is None:
        raise ArtifactEditError("编辑后的行程数据为空，无法保存。")

    # 把操作提示挂到返回值外面由调用方使用（不写进 payload，避免污染前端解析）
    normalized["_editMessage"] = message
    return normalized
