"""系统提示词：外部工具说明 / 知识库上下文随本轮实际情况动态生成。"""

from __future__ import annotations

from datetime import date

from app.agents.prompts import SERVICE_LABELS, build_system_prompt


def test_no_tools_prompt_tells_model_not_to_fake() -> None:
    prompt = build_system_prompt()
    assert "没有任何外部工具可用" in prompt
    assert "不要编造" in prompt
    assert "知识库参考" in prompt  # 第 5 条说明「没有该小节 = 知识库不可用」


def test_tools_are_listed_with_labels() -> None:
    prompt = build_system_prompt(["amap_route", "xinzhi_weather", "tavily_search"])
    for name in ("amap_route", "xinzhi_weather", "tavily_search"):
        assert f"`{name}`" in prompt
    assert "路线规划" in prompt
    assert "实况天气" in prompt
    assert "联网实时搜索" in prompt


def test_unknown_tool_falls_back_to_generic_label() -> None:
    prompt = build_system_prompt(["some_unknown_tool"])
    assert "`some_unknown_tool`" in prompt
    assert "外部工具" in prompt


def test_qdrant_knowledge_has_label() -> None:
    prompt = build_system_prompt(["qdrant_knowledge"])
    assert "`qdrant_knowledge`" in prompt
    assert SERVICE_LABELS["qdrant_knowledge"] in prompt
    assert "本地知识库" in SERVICE_LABELS["qdrant_knowledge"]


def test_duplicate_tool_names_are_deduplicated() -> None:
    prompt = build_system_prompt(["tavily_search", "tavily_search", "tavily_search"])
    assert prompt.count("- `tavily_search`") == 1


def test_knowledge_block_is_appended() -> None:
    block = "## 知识库参考（本轮已检索）\n[1] 攻略·济南 Day1\n趵突泉门票 40 元。"
    prompt = build_system_prompt(["tavily_search"], block)
    assert block in prompt
    assert prompt.index("知识库参考") > prompt.index("可用工具")


def test_empty_knowledge_block_is_not_injected() -> None:
    prompt = build_system_prompt(["tavily_search"], "   ")
    assert "## 知识库参考（本轮已检索）" not in prompt


def test_prompt_contains_today() -> None:
    assert f"今天的日期：{date.today().isoformat()}" in build_system_prompt()
    assert f"今天的日期：{date.today().isoformat()}" in build_system_prompt(["tavily_search"])


def test_service_labels_are_chinese_descriptions() -> None:
    for name, label in SERVICE_LABELS.items():
        assert name
        assert any("\u4e00" <= char <= "\u9fff" for char in label)
