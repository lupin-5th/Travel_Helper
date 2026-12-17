"""城市解析：cities.json、目录兜底、最长匹配、别名。"""

from __future__ import annotations

import json

from app.knowledge.cities import City, CityRegistry


def test_load_from_cities_json(tmp_path) -> None:
    root = tmp_path / "knowledge"
    root.mkdir()
    (root / "cities.json").write_text(
        json.dumps(
            [
                {"slug": "jinan", "name": "济南", "aliases": ["泉城", "Quancheng"]},
                {"slug": "hangzhou", "name": "杭州"},
            ],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    registry = CityRegistry.load(root)
    city = registry.get("jinan")
    assert city is not None
    assert city.name == "济南"
    assert registry.get("HANGZHOU").name == "杭州"
    assert registry.display_name("jinan") == "济南"
    assert len(registry) == 2


def test_load_falls_back_to_builtin_and_directory_names(tmp_path) -> None:
    root = tmp_path / "knowledge"
    root.mkdir()
    registry = CityRegistry.load(root, extra_slugs=["jinan", "Chengdu"])
    assert registry.get("jinan").name == "济南"
    assert registry.get("chengdu") is not None
    assert registry.get("chengdu").name == "Chengdu"  # 目录兜底：显示名用目录名原样


def test_find_longest_match_and_none(tmp_path) -> None:
    registry = CityRegistry(
        [
            City(slug="jinan", name="济南", aliases=("泉城",)),
            City(slug="quancheng", name="泉城新区"),
        ]
    )
    # 「泉城新区」比别名「泉城」更长，应优先匹配长名字
    assert registry.find("泉城新区怎么走").slug == "quancheng"
    assert registry.find("济南趵突泉门票多少钱").slug == "jinan"
    assert registry.find("杭州三天怎么玩") is None
    assert registry.find("") is None


def test_resolve_accepts_name_slug_and_alias(tmp_path) -> None:
    registry = CityRegistry.load(tmp_path)
    assert registry.resolve("济南").slug == "jinan"
    assert registry.resolve("JINAN").slug == "jinan"
    assert registry.resolve("泉城").slug == "jinan"
    assert registry.resolve("济南市") is None  # 整个字段必须是城市名
    assert registry.resolve("") is None


def test_alias_values_include_name_slug_and_aliases(tmp_path) -> None:
    registry = CityRegistry.load(tmp_path)
    values = registry.alias_values("jinan")
    assert "济南" in values and "jinan" in values and "泉城" in values
    assert registry.alias_values("unknown") == ()


def test_from_discovered_extends_known_registry(tmp_path) -> None:
    registry = CityRegistry.load(tmp_path)
    extended = CityRegistry.from_discovered(registry, ["jinan", "Qingdao"])
    assert extended.get("qingdao") is not None
    assert extended.get("jinan").name == "济南"  # 已有条目不被覆盖
