"""城市解析：目录名（slug） ↔ 中文显示名 ↔ 别名。

语料目录是 ``knowledge/Travel_Guide/jinan/docs/*.md`` 这种英文目录名，而用户问题里
是「济南」。这里用 ``knowledge/cities.json`` 做映射（没有该文件时退化成目录名扫描）：

```json
[
  {"slug": "jinan", "name": "济南", "aliases": ["泉城"]}
]
```

解析规则：**最长匹配优先**。例如问题「济南趵突泉门票多少」命中「济南」，
而「泉城广场怎么走」如果「泉城」是别名也会命中；纯 slug（``jinan``）按不区分大小写匹配。
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

__all__ = ["City", "CityRegistry", "DEFAULT_CITIES", "OTHER_CITIES", "detect_other_city"]

logger = logging.getLogger(__name__)

# 内置兜底：cities.json 缺失时至少能解析当前语料。
DEFAULT_CITIES: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("jinan", "济南", ("泉城",)),
)

OTHER_CITIES: tuple[str, ...] = (
    # 用于「城市守卫」：问题里点名了这些城市、但知识库没收录时，不硬塞其他城市的片段。
    # 只做常见旅游城市 / 省会，宁缺毋滥（误判代价是少检索一次，不会答错）。
    "北京", "上海", "天津", "重庆", "广州", "深圳", "珠海", "佛山", "东莞", "惠州", "汕头", "潮州",
    "南京", "苏州", "无锡", "扬州", "常州", "徐州", "南通", "杭州", "宁波", "温州", "绍兴",
    "嘉兴", "湖州", "舟山", "台州", "金华", "合肥", "黄山", "福州", "厦门", "泉州", "漳州",
    "南昌", "景德镇", "上饶", "九江", "武汉", "宜昌", "襄阳", "长沙", "张家界", "凤凰", "岳阳",
    "郑州", "洛阳", "开封", "新乡", "西安", "咸阳", "华山", "延安", "兰州", "敦煌", "嘉峪关",
    "西宁", "银川", "乌鲁木齐", "喀什", "伊犁", "拉萨", "林芝", "日喀则", "成都", "乐山",
    "峨眉山", "都江堰", "九寨沟", "绵阳", "昆明", "大理", "丽江", "西双版纳", "香格里拉", "腾冲",
    "贵阳", "遵义", "荔波", "桂林", "阳朔", "南宁", "北海", "海口", "三亚", "万宁", "琼海",
    "石家庄", "承德", "秦皇岛", "保定", "太原", "大同", "平遥", "五台山", "呼和浩特", "呼伦贝尔",
    "哈尔滨", "漠河", "长春", "沈阳", "大连", "丹东", "延吉", "青岛", "烟台", "威海", "日照",
    "临沂", "潍坊", "淄博", "枣庄", "东营", "泰安", "曲阜", "济宁", "德州", "聊城", "菏泽", "滨州",
)
"""城市守卫用的外部城市表（按长度降序匹配，避免「大理」抢「大理古城」之类的问题）。"""


def detect_other_city(text: str, registry: "CityRegistry") -> str | None:
    """在问题里找出「知识库未收录」的常见城市名。

    只在 ``registry.find(text)`` 没找到任何已收录城市时调用：返回命中的城市名（最长匹配），
    没有命中返回 ``None``。用于避免「问杭州却把济南片段当杭州资料」。
    """
    if not text:
        return None
    haystack = text.lower()
    for name in _OTHER_CITIES_BY_LEN:
        if name.lower() in haystack and registry.find(name) is None:
            return name
    return None


_OTHER_CITIES_BY_LEN: tuple[str, ...] = tuple(
    sorted(OTHER_CITIES, key=len, reverse=True)
)


@dataclass(frozen=True)
class City:
    """一个城市及其别名。"""

    slug: str
    name: str
    aliases: tuple[str, ...] = ()

    @property
    def display(self) -> str:
        return self.name or self.slug

    def matches(self, text: str) -> int:
        """返回在 ``text`` 中命中的关键词长度（0 表示未命中）。"""
        haystack = text.lower()
        best = 0
        for keyword in (self.name, self.slug, *self.aliases):
            keyword = keyword.strip()
            if not keyword:
                continue
            if keyword.lower() in haystack:
                best = max(best, len(keyword))
        return best


class CityRegistry:
    """城市名解析器（不可变、可安全共享）。"""

    def __init__(self, cities: Iterable[City]) -> None:
        unique: dict[str, City] = {}
        for city in cities:
            slug = city.slug.strip().lower()
            if not slug:
                continue
            unique[slug] = City(slug=slug, name=city.name.strip() or slug, aliases=city.aliases)
        self._by_slug: dict[str, City] = unique

    # ------------------------------------------------------------------ #
    # 构造                                                                #
    # ------------------------------------------------------------------ #

    @classmethod
    def load(cls, knowledge_root: Path, *, extra_slugs: Iterable[str] = ()) -> CityRegistry:
        """读取 ``cities.json``，再用语料目录名补齐未登记的城市。

        :param knowledge_root: ``knowledge/`` 目录
        :param extra_slugs: 额外发现的目录名（如 Qdrant 里已有的 city_slug）
        """
        cities: dict[str, City] = {}
        path = knowledge_root / "cities.json"
        if path.is_file():
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                logger.warning("knowledge/cities.json 解析失败，使用内置城市表", exc_info=True)
                raw = []
            for item in raw if isinstance(raw, list) else []:
                if not isinstance(item, dict):
                    continue
                slug = str(item.get("slug") or "").strip().lower()
                name = str(item.get("name") or "").strip()
                if not slug:
                    continue
                aliases = tuple(
                    str(alias).strip()
                    for alias in item.get("aliases") or []
                    if str(alias).strip()
                )
                cities[slug] = City(slug=slug, name=name or slug, aliases=aliases)

        for slug, name, aliases in DEFAULT_CITIES:
            cities.setdefault(
                str(slug),
                City(slug=str(slug), name=str(name), aliases=tuple(str(a) for a in aliases)),
            )
        # 目录名兜底：出现 cities.json 里没有的城市目录时，至少能按目录名检索。
        for slug in extra_slugs:
            cleaned = str(slug).strip().lower()
            if cleaned and cleaned not in cities:
                cities[cleaned] = City(slug=cleaned, name=str(slug).strip() or cleaned)

        return cls(cities.values())

    @classmethod
    def from_discovered(cls, known: "CityRegistry | None", slugs: Iterable[str]) -> CityRegistry:
        """在已有注册表上补齐 Qdrant 里发现的城市（用于运行时新上传的城市）。"""
        merged: dict[str, City] = dict(known._by_slug) if known else {}
        for slug in slugs:
            cleaned = str(slug).strip().lower()
            if cleaned and cleaned not in merged:
                merged[cleaned] = City(slug=cleaned, name=cleaned)
        return cls(merged.values())

    # ------------------------------------------------------------------ #
    # 查询                                                                #
    # ------------------------------------------------------------------ #

    def __len__(self) -> int:
        return len(self._by_slug)

    def slugs(self) -> list[str]:
        return sorted(self._by_slug)

    def cities(self) -> list[City]:
        return [self._by_slug[slug] for slug in sorted(self._by_slug)]

    def get(self, slug: str) -> City | None:
        return self._by_slug.get(str(slug).strip().lower())

    def display_name(self, slug: str) -> str:
        city = self.get(slug)
        return city.display if city else str(slug)

    def find(self, text: str) -> City | None:
        """在用户问题里找城市名；最长匹配优先。"""
        if not text:
            return None
        best: tuple[int, City] | None = None
        for city in self._by_slug.values():
            length = city.matches(text)
            if length and (best is None or length > best[0]):
                best = (length, city)
        return best[1] if best else None

    def resolve(self, text: str) -> City | None:
        """把用户输入（城市名 / slug / 别名）解析成 :class:`City`。

        与 :meth:`find` 的区别：这里要求**整串**就是城市名（用于上传接口的 ``city`` 字段）。
        """
        value = (text or "").strip()
        if not value:
            return None
        lowered = value.lower()
        for city in self._by_slug.values():
            if lowered == city.slug.lower() or value == city.name:
                return city
            if value in city.aliases:
                return city
        return None

    def alias_values(self, slug: str) -> tuple[str, ...]:
        """某城市所有可用于 payload 过滤的取值（名称 + slug）。"""
        city = self.get(slug)
        if city is None:
            return ()
        values = {city.display, city.slug}
        values.update(alias for alias in city.aliases if alias)
        return tuple(values)
