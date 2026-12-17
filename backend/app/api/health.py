"""健康检查：``GET /api/health``。

只返回「是否配置了」这类布尔信息，绝不返回密钥本身。
"""

from __future__ import annotations

from fastapi import APIRouter

from app.config import get_settings

__all__ = ["router"]

router = APIRouter(prefix="/api", tags=["health"])


@router.get("/health")
async def health() -> dict[str, object]:
    settings = get_settings()
    return {
        "status": "ok",
        "providers": ["ollama", "siliconflow"],
        # 第三方 Agent 工具是否已配置（只返回布尔，绝不返回密钥本身）
        "thirdPartyServices": {
            "amap": {"configured": bool(settings.amap_api_key.get_secret_value().strip())},
            "xinzhi": {"configured": bool(settings.xinzhi_api_key.get_secret_value().strip())},
            "tavily": {"configured": bool(settings.tavily_api_key.get_secret_value().strip())},
        },
        "serverDefaults": {
            "ollama": {
                "baseUrl": settings.ollama_base_url,
                "modelConfigured": bool(settings.ollama_model.strip()),
            },
            "siliconflow": {
                "baseUrl": settings.siliconflow_base_url,
                "apiKeyConfigured": bool(settings.siliconflow_api_key.get_secret_value().strip()),
                "modelConfigured": bool(settings.siliconflow_model.strip()),
            },
        },
    }
