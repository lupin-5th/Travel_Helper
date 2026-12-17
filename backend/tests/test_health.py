"""健康检查：只报告第三方服务「是否已配置」，绝不回显密钥。"""

from __future__ import annotations

import json

from app.api.health import health
from app.config import get_settings


async def test_health_reports_third_party_not_configured() -> None:
    payload = await health()
    assert payload["status"] == "ok"
    assert payload["thirdPartyServices"] == {
        "amap": {"configured": False},
        "xinzhi": {"configured": False},
        "tavily": {"configured": False},
    }


async def test_health_reports_configured_without_leaking_keys(monkeypatch) -> None:
    monkeypatch.setenv("AMAP_API_KEY", "amap-secret-key-123456")
    monkeypatch.setenv("XINZHI_API_KEY", "xinzhi-secret-key-123456")
    get_settings.cache_clear()

    payload = await health()
    assert payload["thirdPartyServices"]["amap"]["configured"] is True
    assert payload["thirdPartyServices"]["xinzhi"]["configured"] is True
    assert payload["thirdPartyServices"]["tavily"]["configured"] is False

    text = json.dumps(payload, ensure_ascii=False)
    assert "amap-secret-key-123456" not in text
    assert "xinzhi-secret-key-123456" not in text


async def test_app_health_endpoint_ok() -> None:
    """整棵应用能装配起来：路由 + agents + 三个工具模块全部可导入，``/api/health`` 可访问。"""
    from httpx import ASGITransport, AsyncClient

    from app.main import app

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/api/health")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert "thirdPartyServices" in body
