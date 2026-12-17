"""知识库运行时：把「嵌入器 + Qdrant + 城市表 + 检索器」组装成一个可复用的服务。

两个入口：

- :func:`get_knowledge_runtime` —— 聊天（Agent 检索节点）与知识库 API 共用；
- :func:`warmup_knowledge` —— 进程启动时在后台线程预加载嵌入模型，避免首个请求等十几秒。

**降级策略**：RAG 关闭、Qdrant 连不上、嵌入模型加载失败时，``get_knowledge_runtime`` 返回
``None``（或检索返回「不可用」上下文），对话主流程照常进行 —— 和项目里「没配 Key 就不注册
工具」的哲学一致。
"""

from __future__ import annotations

import asyncio
import logging
import threading
from dataclasses import dataclass
from typing import Any

from app.knowledge.cities import CityRegistry
from app.knowledge.embedder import Embedder, get_embedder
from app.knowledge.retriever import (
    KnowledgeRetriever,
    RetrievalSettings,
    ERROR_BLOCK,
)
from app.knowledge.schemas import KnowledgeContext
from app.knowledge.store import (
    KnowledgeNotConfiguredError,
    KnowledgeStore,
    KnowledgeStoreError,
    get_knowledge_store,
)

__all__ = [
    "KnowledgeRuntime",
    "build_retrieval_settings",
    "get_knowledge_runtime",
    "reset_knowledge_runtime",
    "warmup_knowledge",
]

logger = logging.getLogger(__name__)


@dataclass
class KnowledgeRuntime:
    """一套可用的知识库组件（同一配置复用）。"""

    settings: Any
    store: KnowledgeStore
    cities: CityRegistry
    embedder: Embedder
    retriever: KnowledgeRetriever

    @property
    def collections(self) -> dict[str, str]:
        return self.store.collections

    def reload_cities(self) -> CityRegistry:
        """重新扫描城市（上传新城市后调用）。"""
        self.cities = _load_cities(self.settings, self.store)
        self.retriever = _build_retriever(self.settings, self.embedder, self.store, self.cities)
        return self.cities

    def retrieve(self, query: str) -> KnowledgeContext:
        """同步检索（调用方负责放进线程）。"""
        return self.retriever.retrieve(query)

    async def context_for(self, query: str) -> KnowledgeContext:
        """异步检索：CPU 编码 + 同步 Qdrant 调用都放进线程；超时降级。"""
        timeout = float(getattr(self.settings, "rag_timeout_seconds", 12.0))
        try:
            return await asyncio.wait_for(asyncio.to_thread(self.retrieve, query), timeout=timeout)
        except (asyncio.TimeoutError, TimeoutError):
            logger.warning("知识库检索超时（%.1fs）：query=%r", timeout, query)
            return KnowledgeContext(
                query=query,
                block=ERROR_BLOCK,
                hits=[],
                attempted=True,
                reason="timeout",
                elapsed_ms=int(timeout * 1000),
            )
        except Exception:  # noqa: BLE001 - 检索任何异常都不能拖垮对话
            logger.warning("知识库检索异常：query=%r", query, exc_info=True)
            return KnowledgeContext(
                query=query,
                block=ERROR_BLOCK,
                hits=[],
                attempted=True,
                reason="unavailable",
            )


def build_retrieval_settings(settings: Any) -> RetrievalSettings:
    """从全局配置构造检索参数。"""
    return RetrievalSettings(
        top_k=int(settings.rag_top_k),
        pool_size=int(settings.rag_pool_size),
        per_kind_max=int(settings.rag_per_kind_max),
        min_score=float(settings.rag_min_score),
        relative_cutoff=float(settings.rag_relative_cutoff),
        mmr_lambda=float(settings.rag_mmr_lambda),
        max_context_chars=int(settings.rag_max_context_chars),
        city_guard=bool(settings.rag_city_guard),
    )


def _load_cities(settings: Any, store: KnowledgeStore) -> CityRegistry:
    """城市表 = ``knowledge/cities.json`` + Qdrant 里实际出现过的城市目录。"""
    extra: list[str] = []
    try:
        extra = store.indexed_city_slugs()
    except Exception:  # noqa: BLE001 - Qdrant 不可用时只用文件里的城市表
        logger.debug("读取 Qdrant 城市失败，仅使用 cities.json", exc_info=True)
    return CityRegistry.load(settings.knowledge_root_dir, extra_slugs=extra)


def _build_retriever(
    settings: Any,
    embedder: Embedder,
    store: KnowledgeStore,
    cities: CityRegistry,
) -> KnowledgeRetriever:
    return KnowledgeRetriever(embedder, store, cities, settings=build_retrieval_settings(settings))


_runtime_cache: dict[tuple, KnowledgeRuntime] = {}
_runtime_lock = threading.Lock()


def _cache_key(settings: Any, config: Any) -> tuple:
    from app.knowledge.store import resolve_qdrant_target

    target = resolve_qdrant_target(settings, config)
    return (
        str(settings.embedding_backend),
        str(settings.embedding_model_dir),
        str(settings.knowledge_root_dir),
        target.url,
        target.path,
        tuple(sorted(target.collections.items())),
        int(settings.rag_top_k),
        int(settings.rag_per_kind_max),
        float(settings.rag_relative_cutoff),
    )


def get_knowledge_runtime(settings: Any = None, config: Any = None) -> KnowledgeRuntime | None:
    """构造/复用知识库运行时；未启用或初始化失败时返回 ``None``。"""
    from app.config import get_settings

    settings = settings or get_settings()
    if not bool(settings.rag_enabled):
        return None

    try:
        key = _cache_key(settings, config)
    except KnowledgeStoreError as exc:
        logger.warning("知识库配置不合法：%s", exc)
        return None

    with _runtime_lock:
        cached = _runtime_cache.get(key)
        if cached is not None:
            return cached
        try:
            store = get_knowledge_store(settings, config)
            embedder = get_embedder(settings)
            cities = _load_cities(settings, store)
            retriever = _build_retriever(settings, embedder, store, cities)
        except (KnowledgeNotConfiguredError, KnowledgeStoreError) as exc:
            logger.warning("知识库不可用（RAG 本轮降级）：%s", exc)
            return None
        except Exception:  # noqa: BLE001 - 任何初始化异常都不影响对话
            logger.warning("知识库初始化失败（RAG 本轮降级）", exc_info=True)
            return None
        runtime = KnowledgeRuntime(
            settings=settings,
            store=store,
            cities=cities,
            embedder=embedder,
            retriever=retriever,
        )
        _runtime_cache[key] = runtime
        logger.info(
            "知识库就绪：%s，已收录城市 %s",
            store.target.describe,
            [city.display for city in cities.cities()] or "无",
        )
        return runtime


def reset_knowledge_runtime() -> None:
    """清空运行时缓存（测试 / 重建索引后调用）。"""
    from app.knowledge.store import reset_knowledge_store

    with _runtime_lock:
        _runtime_cache.clear()
    reset_knowledge_store()


def warmup_knowledge(settings: Any = None) -> bool:
    """预加载嵌入模型（供启动时的后台线程调用），返回是否成功。"""
    from app.config import get_settings

    settings = settings or get_settings()
    if not bool(settings.rag_enabled):
        return False
    runtime = get_knowledge_runtime(settings)
    if runtime is None:
        return False
    try:
        if hasattr(runtime.embedder, "warmup"):
            runtime.embedder.warmup()  # type: ignore[attr-defined]
        for kind, collection in runtime.collections.items():
            if not runtime.store.collection_exists(kind):
                logger.warning("知识库集合不存在：%s（先运行 python -m app.knowledge.ingest --all）", collection)
        logger.info("知识库预热完成（集合：%s）", ", ".join(runtime.collections.values()))
        return True
    except Exception:  # noqa: BLE001 - 预热失败只是首个请求慢，不影响之后
        logger.warning("知识库预热失败（首个 RAG 请求会较慢）", exc_info=True)
        return False
