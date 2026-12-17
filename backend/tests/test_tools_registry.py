"""工具注册表：按配置注册 / 跳过服务，工具名与标签覆盖前端契约。"""

from __future__ import annotations

from app.config import get_settings
from app.models.config import ServiceKeys, TravelConfig
from app.services.tools import TOOL_LABELS, load_tools

# 三个模块全部配置后应注册的工具（顺序：高德 → 心知 → Tavily）
EXPECTED_ALL = {
    "amap_geocode",
    "amap_route",
    "xinzhi_weather",
    "xinzhi_life_index",
    "tavily_search",
}


def _names(config: TravelConfig | None) -> set[str]:
    return {tool.name for tool in load_tools(config)}


def test_no_keys_registers_no_tools(empty_config: TravelConfig) -> None:
    assert load_tools(empty_config) == []
    assert load_tools() == []


def test_all_services_configured(service_config: TravelConfig) -> None:
    tools = load_tools(service_config)
    assert {tool.name for tool in tools} == EXPECTED_ALL
    assert len(tools) == len(EXPECTED_ALL)


def test_partial_configuration_only_registers_configured_service() -> None:
    config = TravelConfig(services=ServiceKeys(tavily_key="test-tavily-key-0123456789"))
    assert _names(config) == {"tavily_search"}


def test_env_defaults_are_used_when_request_has_no_key(
    empty_config: TravelConfig, monkeypatch
) -> None:
    monkeypatch.setenv("AMAP_API_KEY", "env-amap-key-0123456789")
    get_settings.cache_clear()
    assert _names(empty_config) == {"amap_geocode", "amap_route"}


def test_request_config_overrides_env(monkeypatch) -> None:
    # 环境里只有一个空壳 Key：工具仍然会注册（是否有效由上游判定），这里只验证注册逻辑。
    monkeypatch.setenv("TAVILY_API_KEY", "")
    get_settings.cache_clear()
    config = TravelConfig(services=ServiceKeys(tavily_key="request-tavily-key-0123456789"))
    assert _names(config) == {"tavily_search"}


def test_frontend_contract_tool_names_registered(service_config: TravelConfig) -> None:
    # 前端 TOOL_META 里的工具名（docs/api-contract.md 第 5 节），必须保持兼容。
    assert {"amap_route", "xinzhi_weather", "tavily_search"} <= _names(service_config)


def test_labels_cover_every_registered_tool(service_config: TravelConfig) -> None:
    for tool in load_tools(service_config):
        assert tool.name in TOOL_LABELS
        assert TOOL_LABELS[tool.name]


def test_tools_expose_description_and_async_coroutine(service_config: TravelConfig) -> None:
    for tool in load_tools(service_config):
        assert tool.description and len(tool.description) >= 10
        # 工具必须是 async（Agent 在事件循环里调用，不能阻塞）
        assert tool.coroutine is not None
