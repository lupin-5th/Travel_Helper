"""结构化数据模型：与前端 Itinerary / BudgetBreakdown 对齐。

设计要点：

- 字段优先 camelCase（与前端契约一致），同时兼容 snake_case 输入
  （CamelModel 的 alias 生成器 + populate_by_name）；
- **先清洗再校验**：模型（LLM）或工具传来的数据可能缺字段、类型不对、甚至夹带脏数据，
  这里逐条清洗，坏条目直接丢弃，而不是整份数据报错（避免一条坏数据丢掉整个行程）；
- 输出统一 model_dump(by_alias=True, exclude_none=True)：缺省字段直接省略，前端解析器按需取用；
- updatedAt 由服务端生成，用于「行程是否变化 → 地图是否需要重建」的判断。
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Mapping

from pydantic import BaseModel, ConfigDict, ValidationError, field_validator, model_validator
from pydantic.alias_generators import to_camel

__all__ = [
    "MAX_BUDGET_ITEMS",
    "MAX_DAYS",
    "MAX_SPOTS_PER_DAY",
    "Budget",
    "BudgetItem",
    "Itinerary",
    "ItineraryDay",
    "ItinerarySpot",
    "normalize_budget",
    "normalize_itinerary",
    "now_iso",
]

MAX_DAYS = 14
"""行程最多天数（防止模型输出离谱数据把前端撑爆）。"""

MAX_SPOTS_PER_DAY = 20
"""每天最多景点数。"""

MAX_BUDGET_ITEMS = 30
"""预算最多明细条数。"""

MAX_TEXT = 500
"""单个文本字段最大长度。"""

_TIME_PATTERN = re.compile(r"^(\d{1,2})[:：](\d{2})(?::\d{2})?$")
_DATE_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_CURRENCY_PATTERN = re.compile(r"^[A-Z]{3}$")

_SPOT_CATEGORIES = frozenset({"sight", "food", "transport", "hotel", "activity"})
_SPOT_CATEGORY_ALIASES: dict[str, str] = {
    "景点": "sight",
    "游览": "sight",
    "观光": "sight",
    "餐饮": "food",
    "美食": "food",
    "吃饭": "food",
    "交通": "transport",
    "出行": "transport",
    "住宿": "hotel",
    "酒店": "hotel",
    "体验": "activity",
    "活动": "activity",
}

_BUDGET_CATEGORIES = frozenset({"tickets", "hotel", "food", "transport"})
_BUDGET_CATEGORY_ALIASES: dict[str, str] = {
    "门票": "tickets",
    "景点": "tickets",
    "酒店": "hotel",
    "住宿": "hotel",
    "餐饮": "food",
    "美食": "food",
    "交通": "transport",
    "出行": "transport",
}
"""预算类别中文 → 前端固定类别（未知类别原样保留）。"""


def now_iso() -> str:
    """当前本地时间（带时区），例如 2026-12-08T21:30:00+08:00。"""
    return datetime.now().astimezone().isoformat(timespec="seconds")


# --------------------------------------------------------------------------- #
# 清洗小工具                                                                  #
# --------------------------------------------------------------------------- #


def _text(value: Any, limit: int = MAX_TEXT) -> str | None:
    """任意值 → 去空白字符串；None / 空串返回 None。"""
    if value is None:
        return None
    text = str(value).strip()
    return text[:limit] if text else None


def _time(value: Any) -> str | None:
    """时间文本 → HH:MM；非法返回 None。"""
    if value is None:
        return None
    match = _TIME_PATTERN.match(str(value).strip())
    if match is None:
        return None
    hour, minute = int(match.group(1)), int(match.group(2))
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return None
    return f"{hour:02d}:{minute:02d}"


def _date(value: Any) -> str | None:
    """YYYY-MM-DD 日期文本；非法返回 None。"""
    if value is None:
        return None
    text = str(value).strip()[:10]
    return text if _DATE_PATTERN.match(text) else None


def _number(value: Any, *, low: float | None = None, high: float | None = None) -> float | None:
    """任意值 → 有限浮点数；非法返回 None。"""
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number != number or number in (float("inf"), float("-inf")):
        return None
    if low is not None:
        number = max(low, number)
    if high is not None:
        number = min(high, number)
    return round(number, 2)


def _coordinate(value: Any, low: float, high: float) -> float | None:
    """经纬度：范围外的值返回 None。"""
    number = _number(value)
    if number is None or not (low <= number <= high):
        return None
    return round(number, 6)


def _time_pair(start: Any, end: Any) -> tuple[str | None, str | None]:
    """归一化时间段：支持 09:30、09:30-11:00 两种写法。"""
    start_text = _time(start)
    end_text = _time(end)
    if start_text is None and isinstance(start, str):
        # 模型有时把时间段整个塞进 startTime："09:30-11:00" / "09:30 ~ 11:00"
        parts = re.split(r"\s*[-–—~至]\s*", start.strip(), maxsplit=1)
        if len(parts) == 2:
            start_text = _time(parts[0])
            if end_text is None:
                end_text = _time(parts[1])
    return start_text, end_text


def _spot_category(value: Any) -> str | None:
    """景点类别归一化：中文别名 → 前端英文枚举；无法识别返回 None。"""
    text = _text(value, limit=32)
    if not text:
        return None
    lowered = text.lower()
    if lowered in _SPOT_CATEGORIES:
        return lowered
    return _SPOT_CATEGORY_ALIASES.get(text)


def _budget_category(value: Any) -> str | None:
    """预算类别归一化：中文别名 → 前端固定类别；未知类别原样保留（前端也能展示）。"""
    text = _text(value, limit=32)
    if not text:
        return None
    lowered = text.lower()
    if lowered in _BUDGET_CATEGORIES:
        return lowered
    return _BUDGET_CATEGORY_ALIASES.get(text, text)


# --------------------------------------------------------------------------- #
# 行程模型                                                                    #
# --------------------------------------------------------------------------- #


class _CamelModel(BaseModel):
    """对外 JSON 用 camelCase，输入兼容 snake_case；忽略多余字段。"""

    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
        extra="ignore",
    )


class ItinerarySpot(_CamelModel):
    """行程里的一个景点 / 安排（对应前端 ItinerarySpot）。"""

    id: str = ""
    name: str
    day: int | None = None
    start_time: str | None = None
    end_time: str | None = None
    category: str | None = None
    address: str | None = None
    cost: float | None = None
    notes: str | None = None
    lng: float | None = None
    lat: float | None = None

    @field_validator("name", mode="before")
    @classmethod
    def _clean_name(cls, value: Any) -> str:
        text = _text(value, limit=120)
        if not text:
            raise ValueError("景点名称不能为空")
        return text

    @field_validator("start_time", "end_time", mode="before")
    @classmethod
    def _clean_time(cls, value: Any) -> str | None:
        return _time(value)

    @field_validator("category", mode="before")
    @classmethod
    def _clean_category(cls, value: Any) -> str | None:
        return _spot_category(value)

    @field_validator("address", mode="before")
    @classmethod
    def _clean_address(cls, value: Any) -> str | None:
        return _text(value, limit=300)

    @field_validator("notes", mode="before")
    @classmethod
    def _clean_notes(cls, value: Any) -> str | None:
        return _text(value)

    @field_validator("cost", mode="before")
    @classmethod
    def _clean_cost(cls, value: Any) -> float | None:
        return _number(value, low=0, high=10_000_000)

    @field_validator("lng", mode="before")
    @classmethod
    def _clean_lng(cls, value: Any) -> float | None:
        return _coordinate(value, -180.0, 180.0)

    @field_validator("lat", mode="before")
    @classmethod
    def _clean_lat(cls, value: Any) -> float | None:
        return _coordinate(value, -90.0, 90.0)

    @model_validator(mode="after")
    def _drop_half_coordinate(self) -> "ItinerarySpot":
        """经纬度只给一半时视为没有坐标（避免前端画出错误点位）。"""
        if self.lng is None or self.lat is None:
            self.lng = None
            self.lat = None
        return self


class ItineraryDay(_CamelModel):
    """行程中的一天（对应前端 ItineraryDay）。"""

    day: int
    title: str | None = None
    date: str | None = None
    summary: str | None = None
    spots: list[ItinerarySpot] = []

    @field_validator("title", mode="before")
    @classmethod
    def _clean_title(cls, value: Any) -> str | None:
        return _text(value, limit=100)

    @field_validator("date", mode="before")
    @classmethod
    def _clean_date(cls, value: Any) -> str | None:
        return _date(value)

    @field_validator("summary", mode="before")
    @classmethod
    def _clean_summary(cls, value: Any) -> str | None:
        return _text(value)


class Itinerary(_CamelModel):
    """一次旅行的完整行程（对应前端 Itinerary）。"""

    destination: str | None = None
    start_date: str | None = None
    end_date: str | None = None
    days: list[ItineraryDay] = []
    updated_at: str | None = None

    @field_validator("destination", mode="before")
    @classmethod
    def _clean_destination(cls, value: Any) -> str | None:
        return _text(value, limit=80)

    @field_validator("start_date", "end_date", mode="before")
    @classmethod
    def _clean_date(cls, value: Any) -> str | None:
        return _date(value)


class BudgetItem(_CamelModel):
    """一条预算明细（对应前端 BudgetItem）。"""

    category: str
    label: str | None = None
    amount: float
    note: str | None = None

    @field_validator("category", mode="before")
    @classmethod
    def _clean_category(cls, value: Any) -> str:
        text = _budget_category(value)
        if not text:
            raise ValueError("预算类别不能为空")
        return text

    @field_validator("amount", mode="before")
    @classmethod
    def _clean_amount(cls, value: Any) -> float:
        number = _number(value, low=0, high=100_000_000)
        if number is None:
            raise ValueError("预算金额必须是数字")
        return number

    @field_validator("label", mode="before")
    @classmethod
    def _clean_label(cls, value: Any) -> str | None:
        return _text(value, limit=80)

    @field_validator("note", mode="before")
    @classmethod
    def _clean_note(cls, value: Any) -> str | None:
        return _text(value)


class Budget(_CamelModel):
    """结构化预算（对应前端 BudgetBreakdown）。"""

    currency: str = "CNY"
    items: list[BudgetItem] = []
    total: float | None = None
    updated_at: str | None = None

    @field_validator("currency", mode="before")
    @classmethod
    def _clean_currency(cls, value: Any) -> str:
        text = _text(value, limit=8)
        if text:
            upper = text.upper()
            if _CURRENCY_PATTERN.match(upper):
                return upper
        return "CNY"

    @field_validator("total", mode="before")
    @classmethod
    def _clean_total(cls, value: Any) -> float | None:
        return _number(value, low=0, high=1_000_000_000)


# --------------------------------------------------------------------------- #
# 归一化入口                                                                  #
# --------------------------------------------------------------------------- #


def _int_day(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = int(float(value))
    except (TypeError, ValueError):
        return None
    return number if 1 <= number <= MAX_DAYS else None


def _clean_spot(raw: Any) -> dict[str, Any] | None:
    """清洗单个景点；没有名称直接丢弃。"""
    if not isinstance(raw, Mapping):
        return None
    name = _text(raw.get("name") or raw.get("title"), limit=120)
    if not name:
        return None
    start, end = _time_pair(
        raw.get("start_time") or raw.get("startTime") or raw.get("time"),
        raw.get("end_time") or raw.get("endTime"),
    )
    try:
        spot = ItinerarySpot(
            id=_text(raw.get("id"), limit=64) or "",
            name=name,
            day=_int_day(raw.get("day")),
            start_time=start,
            end_time=end,
            category=raw.get("category") or raw.get("type"),
            address=raw.get("address") or raw.get("location"),
            cost=raw.get("cost") if raw.get("cost") is not None else raw.get("price"),
            notes=raw.get("notes") or raw.get("note") or raw.get("description"),
            lng=raw.get("lng") if raw.get("lng") is not None else raw.get("longitude"),
            lat=raw.get("lat") if raw.get("lat") is not None else raw.get("latitude"),
        )
    except ValidationError:
        return None
    return spot.model_dump(by_alias=True, exclude_none=True)


def _clean_day(raw: Any) -> dict[str, Any] | None:
    """清洗一天；spots 全部无效时返回 None（由调用方决定是否保留空天）。"""
    if not isinstance(raw, Mapping):
        return None
    spots_raw = raw.get("spots")
    if not isinstance(spots_raw, list):
        spots_raw = raw.get("items") if isinstance(raw.get("items"), list) else []
    spots = []
    for spot_raw in spots_raw[:MAX_SPOTS_PER_DAY]:
        spot = _clean_spot(spot_raw)
        if spot is not None:
            spots.append(spot)
    if not spots:
        return None
    return {
        "day": _int_day(raw.get("day")) or 1,
        "title": _text(raw.get("title") or raw.get("theme"), limit=100),
        "date": _date(raw.get("date")),
        "summary": _text(raw.get("summary") or raw.get("description")),
        "spots": spots,
    }


def normalize_itinerary(
    raw: Any,
    *,
    updated_at: str | None = None,
    require_spots: bool = True,
    keep_empty_days: bool = False,
) -> dict[str, Any] | None:
    """把任意来源的行程数据清洗成前端可直接渲染的 dict。

    :param raw: LLM / 工具喂进来的任意结构（dict）
    :param updated_at: 覆盖 updatedAt；缺省用当前时间
    :param require_spots: True 时「一个景点都没有」视为无效行程（返回 None）
    :param keep_empty_days: 编辑场景保留没有景点的天（前端展示「这一天还没有安排」）
    :return: camelCase dict；完全无效时返回 None
    """
    if isinstance(raw, BaseModel):
        raw = raw.model_dump(by_alias=True, exclude_none=True)
    if not isinstance(raw, Mapping):
        return None

    days_raw = raw.get("days")
    if not isinstance(days_raw, list):
        # 兼容扁平 spots：按 spot.day 分组
        flat_spots = raw.get("spots")
        if not isinstance(flat_spots, list):
            return None
        grouped: dict[int, list[Any]] = {}
        for spot in flat_spots:
            day_no = _int_day(spot.get("day") if isinstance(spot, Mapping) else None) or 1
            grouped.setdefault(day_no, []).append(spot)
        days_raw = [{"day": day, "spots": spots} for day, spots in sorted(grouped.items())]

    days: list[Any] = []
    for day_raw in days_raw[:MAX_DAYS]:
        cleaned = _clean_day(day_raw)
        if cleaned is not None:
            days.append(cleaned)
        elif keep_empty_days and isinstance(day_raw, Mapping):
            days.append(
                {
                    "day": _int_day(day_raw.get("day")) or (len(days) + 1),
                    "title": _text(day_raw.get("title") or day_raw.get("theme"), limit=100),
                    "date": _date(day_raw.get("date")),
                    "summary": _text(day_raw.get("summary") or day_raw.get("description")),
                    "spots": [],
                }
            )
        if len(days) >= MAX_DAYS:
            break

    total_spots = sum(len(day["spots"]) for day in days)
    if not days:
        return None
    if require_spots and total_spots == 0:
        return None

    # 按 day 排序并重新编号；同时补全 id、day 字段
    days.sort(key=lambda day: day["day"])
    seen_ids: set[str] = set()
    for day_index, day in enumerate(days, start=1):
        day["day"] = day_index
        for spot_index, spot in enumerate(day["spots"], start=1):
            spot["day"] = day_index
            spot_id = spot.get("id") or f"spot_{day_index}_{spot_index}"
            while spot_id in seen_ids:
                spot_id = f"{spot_id}_x"
            seen_ids.add(spot_id)
            spot["id"] = spot_id

    itinerary = Itinerary(
        destination=raw.get("destination") or raw.get("city"),
        start_date=raw.get("start_date") or raw.get("startDate"),
        end_date=raw.get("end_date") or raw.get("endDate"),
        days=days,
        updated_at=_text(updated_at or raw.get("updated_at") or raw.get("updatedAt")) or now_iso(),
    )
    return itinerary.model_dump(by_alias=True, exclude_none=True)


def normalize_budget(raw: Any, *, updated_at: str | None = None) -> dict[str, Any] | None:
    """把任意来源的预算数据清洗成前端可直接渲染的 dict；没有有效明细返回 None。"""
    if isinstance(raw, BaseModel):
        raw = raw.model_dump(by_alias=True, exclude_none=True)
    if not isinstance(raw, Mapping):
        return None

    items_raw = raw.get("items")
    if not isinstance(items_raw, list):
        items_raw = raw.get("breakdown") if isinstance(raw.get("breakdown"), list) else []

    items: list[dict[str, Any]] = []
    for item_raw in items_raw[:MAX_BUDGET_ITEMS]:
        if not isinstance(item_raw, Mapping):
            continue
        try:
            item = BudgetItem(
                category=item_raw.get("category") or item_raw.get("type"),
                label=item_raw.get("label") or item_raw.get("name"),
                amount=(
                    item_raw.get("amount")
                    if item_raw.get("amount") is not None
                    else (
                        item_raw.get("value")
                        if item_raw.get("value") is not None
                        else item_raw.get("cost")
                    )
                ),
                note=item_raw.get("note") or item_raw.get("description"),
            )
        except ValidationError:
            continue
        items.append(item.model_dump(by_alias=True, exclude_none=True))

    if not items:
        return None

    total_given = _number(raw.get("total"), low=0, high=1_000_000_000)
    total = total_given if total_given is not None else round(sum(item["amount"] for item in items), 2)
    budget = Budget(
        currency=raw.get("currency"),
        items=items,
        total=total,
        updated_at=_text(updated_at or raw.get("updated_at") or raw.get("updatedAt")) or now_iso(),
    )
    return budget.model_dump(by_alias=True, exclude_none=True)
