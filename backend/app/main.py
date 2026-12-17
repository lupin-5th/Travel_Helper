"""FastAPI 应用入口。

在 ``backend/`` 目录下启动::

    uvicorn app.main:app --reload
    # 或
    python run.py

启动时的知识库预热：``RAG_ENABLED=true`` 且 ``RAG_WARMUP=true`` 时，后台线程会预加载
本地嵌入模型（约 11 秒）并检查 Qdrant 集合是否存在；预热失败只打日志，不影响对话。
"""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from typing import AsyncIterator

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app import __version__
from app.api import artifacts, chat, health, knowledge, providers, trips
from app.config import get_settings
from app.knowledge.service import warmup_knowledge
from app.security import redact_secrets

__all__ = ["app", "create_app"]

logger = logging.getLogger(__name__)


def _configure_logging(level: str) -> None:
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
    )


async def _validation_exception_handler(
    request: Request,
    exc: RequestValidationError,
) -> JSONResponse:
    """422 响应只给出字段位置与原因，不回显请求体。

    请求体里可能带着 API Key，而 FastAPI 默认的 422 会把原始输入值带进响应。
    """
    problems: list[str] = []
    for error in exc.errors():
        location = ".".join(str(part) for part in error.get("loc", ()) if part != "body")
        problems.append(f"{location or '请求体'}：{error.get('msg', '参数不合法')}")
    detail = redact_secrets(
        "请求参数不合法：" + "；".join(problems),
        get_settings().known_secrets(),
    )
    return JSONResponse(status_code=422, content={"detail": detail})


@asynccontextmanager
async def _lifespan(application: FastAPI) -> AsyncIterator[None]:
    """启动时后台预热知识库；关闭时取消未完成的预热任务。"""
    settings = get_settings()
    warmup_task: asyncio.Task[bool] | None = None
    if settings.rag_enabled and settings.rag_warmup:
        # 放线程里跑：模型加载是阻塞操作，不能卡住事件循环 / 端口监听。
        warmup_task = asyncio.create_task(asyncio.to_thread(warmup_knowledge, settings))
        logger.info("知识库预热已在后台启动（首次启动需要加载嵌入模型）")
    yield
    if warmup_task is not None and not warmup_task.done():
        logger.info("后端关闭：取消未完成的知识库预热")
        warmup_task.cancel()


def create_app() -> FastAPI:
    settings = get_settings()
    _configure_logging(settings.log_level)

    application = FastAPI(
        title="行迹 AI 后端",
        description="智能旅行规划助手：LangGraph 智能体 + Ollama / 硅基流动模型供应商 + Qdrant 知识库。",
        version=__version__,
        lifespan=_lifespan,
    )

    # 密钥随请求体发给后端，所以只放行配置里列出的前端来源，不用 "*"。
    application.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    application.add_exception_handler(RequestValidationError, _validation_exception_handler)

    application.include_router(health.router)
    application.include_router(chat.router)
    application.include_router(providers.router)
    application.include_router(artifacts.router)
    application.include_router(trips.router)
    application.include_router(knowledge.router)

    logger.info(
        "后端已启动：默认供应商=%s，CORS 放行=%s，知识库=%s",
        settings.default_provider,
        settings.cors_origin_list,
        "开启" if settings.rag_enabled else "关闭",
    )
    return application


app = create_app()
