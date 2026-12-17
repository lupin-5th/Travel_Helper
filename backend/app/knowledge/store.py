"""Qdrant 存取层：两个集合（``travel_guide`` / ``travel_insights``）的建库、写入、检索、统计。

集合划分按**资料类型**（攻略 / 心得），城市放在 payload 的 ``city`` 字段里做过滤：

- 优点：加城市只加数据不改结构；一次检索可以「攻略 + 心得」并召回后融合；
- 两个集合用同一套嵌入模型和维度，分数可比。

支持两种运行方式（与 ``backend/.env`` 对应）：

- ``QDRANT_URL``：连真实 Qdrant 服务（默认 ``http://127.0.0.1:6333``，推荐）；
- ``QDRANT_PATH``：Qdrant 本地嵌入式模式（无需部署，但**同一路径同一时间只能被一个进程打开**，
  入库脚本与后端服务不能同时用，测试则用它做隔离）。
"""

from __future__ import annotations

import logging
import re
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Sequence

from app.knowledge.schemas import KIND_GUIDE, KIND_INSIGHTS, KnowledgeHit

__all__ = [
    "CityEntry",
    "CollectionStats",
    "KnowledgeIndexMismatchError",
    "KnowledgeNotConfiguredError",
    "KnowledgeStore",
    "QdrantTarget",
    "build_knowledge_store",
    "get_knowledge_store",
    "reset_knowledge_store",
    "resolve_qdrant_target",
]

logger = logging.getLogger(__name__)

_COLLECTION_NAME_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_SCROLL_PAGE = 256
_MAX_SCROLL_POINTS = 50_000


class KnowledgeStoreError(RuntimeError):
    """知识库存取失败的基类。"""


class KnowledgeNotConfiguredError(KnowledgeStoreError):
    """没有配置 Qdrant（URL 与 PATH 都为空）。"""


class KnowledgeIndexMismatchError(KnowledgeStoreError):
    """已有集合的向量维度与当前嵌入模型不一致（需要重建索引）。"""


@dataclass(frozen=True)
class QdrantTarget:
    """Qdrant 连接目标（服务地址 / 本地路径 / 集合名）。"""

    url: str
    path: str
    api_key: str
    collections: dict[str, str]

    @property
    def describe(self) -> str:
        if self.url:
            return f"{self.url}（{self.collections[KIND_GUIDE]}, {self.collections[KIND_INSIGHTS]}）"
        return f"本机 {self.path}（{self.collections[KIND_GUIDE]}, {self.collections[KIND_INSIGHTS]}）"


@dataclass
class CityEntry:
    """一个 (资料类型, 城市) 组合的统计（知识库页面一行）。"""

    kind: str
    collection: str
    city: str
    city_slug: str
    documents: int = 0
    chunks: int = 0
    updated_at: str = ""

    @property
    def entry_id(self) -> str:
        """对外 id，形如 ``travel_guide:jinan``（前端原样传回来做删除）。"""
        return f"{self.collection}:{self.city_slug}"

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.entry_id,
            "city": self.city,
            "citySlug": self.city_slug,
            "kind": self.kind,
            "collection": self.collection,
            "documentCount": self.documents,
            "chunkCount": self.chunks,
            "updatedAt": self.updated_at,
        }


@dataclass
class CollectionStats:
    """一个集合的统计信息（日志 / 健康检查用）。"""

    kind: str
    collection: str
    documents: int = 0
    chunks: int = 0
    cities: dict[str, int] = field(default_factory=dict)
    """城市显示名 → 片段数。"""
    updated_at: str = ""
    """最近一次入库时间（ISO 字符串）。"""


class KnowledgeStore:
    """Qdrant 封装。所有方法都是同步的（调用方用 ``asyncio.to_thread`` 包一层）。"""

    def __init__(self, client: Any, target: QdrantTarget, *, owns_client: bool = True) -> None:
        self._client = client
        self.target = target
        self._owns_client = owns_client

    # ------------------------------------------------------------------ #
    # 生命周期                                                            #
    # ------------------------------------------------------------------ #

    @property
    def collections(self) -> dict[str, str]:
        return dict(self.target.collections)

    def close(self) -> None:
        if not self._owns_client:
            return
        try:
            self._client.close()
        except Exception:  # noqa: BLE001 - 关闭失败不影响业务
            logger.debug("关闭 Qdrant 客户端失败", exc_info=True)

    def collection_exists(self, kind: str) -> bool:
        return bool(self._client.collection_exists(self._collection(kind)))

    # ------------------------------------------------------------------ #
    # 建库 / 写入                                                         #
    # ------------------------------------------------------------------ #

    def ensure_ready(self, dimension: int, *, kinds: Iterable[str] | None = None) -> None:
        """确保目标集合存在且维度正确（入库前调用）。"""
        from qdrant_client.models import Distance, VectorParams

        for kind in kinds or (KIND_GUIDE, KIND_INSIGHTS):
            name = self._collection(kind)
            if self._client.collection_exists(name):
                info = self._client.get_collection(name)
                size = _vector_size(info)
                if size is not None and size != dimension:
                    raise KnowledgeIndexMismatchError(
                        f"集合 {name} 的向量维度是 {size}，当前嵌入模型是 {dimension} 维；"
                        f"请用 --recreate 重建索引。"
                    )
                continue
            self._client.create_collection(
                collection_name=name,
                vectors_config=VectorParams(size=dimension, distance=Distance.COSINE),
            )
            logger.info("已创建 Qdrant 集合：%s（%d 维，COSINE）", name, dimension)
            self._create_payload_indexes(name)

    def _create_payload_indexes(self, collection: str) -> None:
        """给 city / kind 建 payload 索引（服务模式有效；本地嵌入式模式是空操作）。"""
        try:
            from qdrant_client.models import PayloadSchemaType

            self._client.create_payload_index(collection, "city", field_schema=PayloadSchemaType.KEYWORD)
            self._client.create_payload_index(collection, "city_slug", field_schema=PayloadSchemaType.KEYWORD)
        except Exception:  # noqa: BLE001 - 本地模式会告警，不影响功能
            logger.debug("创建 payload 索引失败（本地模式可忽略）", exc_info=True)

    def upsert(self, kind: str, points: Sequence[Any]) -> None:
        if not points:
            return
        self._client.upsert(collection_name=self._collection(kind), points=list(points), wait=True)

    def delete_point_ids(self, kind: str, point_ids: Sequence[str]) -> None:
        if not point_ids:
            return
        from qdrant_client.models import PointIdsList

        self._client.delete(
            collection_name=self._collection(kind),
            points_selector=PointIdsList(points=list(point_ids)),
            wait=True,
        )

    def delete_document(self, kind: str, doc_path: str) -> None:
        """按 ``doc_path`` 删除一篇文档的全部片段（重新入库前清理旧片段）。"""
        from qdrant_client.models import FieldCondition, Filter, FilterSelector, MatchValue

        if not doc_path:
            return
        self._client.delete(
            collection_name=self._collection(kind),
            points_selector=FilterSelector(
                filter=Filter(must=[FieldCondition(key="doc_path", match=MatchValue(value=doc_path))])
            ),
            wait=True,
        )

    def delete_city(self, kind: str, city: str) -> int:
        """删除某城市在某资料类型下的全部片段，返回删除前的片段数。"""
        from qdrant_client.models import FieldCondition, Filter, FilterSelector, MatchValue

        name = self._collection(kind)
        before = self.stats(kind).chunks
        if before:
            self._client.delete(
                collection_name=name,
                points_selector=FilterSelector(
                    filter=Filter(must=[FieldCondition(key="city", match=MatchValue(value=city))])
                ),
                wait=True,
            )
        return before

    def drop(self, kind: str) -> None:
        name = self._collection(kind)
        if self._client.collection_exists(name):
            self._client.delete_collection(name)
            logger.info("已删除 Qdrant 集合：%s", name)

    # ------------------------------------------------------------------ #
    # 检索                                                                #
    # ------------------------------------------------------------------ #

    def search(
        self,
        kind: str,
        vector: Sequence[float],
        *,
        limit: int,
        city: str | None = None,
        with_vectors: bool = False,
    ) -> list[KnowledgeHit]:
        """在单个集合里做余弦检索；``city`` 给定时按 payload 过滤。"""
        name = self._collection(kind)
        if not self._client.collection_exists(name):
            return []
        query_filter = None
        if city:
            from qdrant_client.models import FieldCondition, Filter, MatchValue

            query_filter = Filter(must=[FieldCondition(key="city", match=MatchValue(value=city))])
        response = self._client.query_points(
            collection_name=name,
            query=list(vector),
            limit=max(1, int(limit)),
            query_filter=query_filter,
            with_payload=True,
            with_vectors=with_vectors,
        )
        hits: list[KnowledgeHit] = []
        for point in getattr(response, "points", []) or []:
            hit = KnowledgeHit.from_point(point, with_vector=with_vectors)
            if hit is not None:
                hits.append(hit)
        return hits

    # ------------------------------------------------------------------ #
    # 统计 / 城市                                                         #
    # ------------------------------------------------------------------ #

    def _scroll_payloads(self, kind: str, fields: Sequence[str]) -> list[dict[str, Any]]:
        """翻页读取集合里所有点的指定 payload 字段（语料规模有限，够用）。"""
        name = self._collection(kind)
        if not self._client.collection_exists(name):
            return []
        payloads: list[dict[str, Any]] = []
        offset = None
        while len(payloads) < _MAX_SCROLL_POINTS:
            records, offset = self._client.scroll(
                collection_name=name,
                limit=_SCROLL_PAGE,
                offset=offset,
                with_payload=list(fields),
                with_vectors=False,
            )
            for record in records or []:
                payloads.append(dict(getattr(record, "payload", None) or {}))
            if offset is None:
                break
        return payloads

    def list_entries(self, kind: str) -> list[CityEntry]:
        """按 (城市) 聚合一个集合：文档数 / 片段数 / 最近入库时间。"""
        collection = self._collection(kind)
        grouped: dict[tuple[str, str], dict[str, Any]] = {}
        for payload in self._scroll_payloads(kind, ("city", "city_slug", "doc_path", "ingested_at")):
            city = str(payload.get("city") or "").strip()
            slug = str(payload.get("city_slug") or "").strip().lower() or city
            if not city:
                continue
            key = (city, slug)
            bucket = grouped.setdefault(key, {"chunks": 0, "docs": set(), "updated": ""})
            bucket["chunks"] += 1
            doc_path = str(payload.get("doc_path") or "")
            if doc_path:
                bucket["docs"].add(doc_path)
            ingested_at = str(payload.get("ingested_at") or "")
            if ingested_at > bucket["updated"]:
                bucket["updated"] = ingested_at
        entries: list[CityEntry] = []
        for (city, slug), bucket in sorted(grouped.items()):
            entries.append(
                CityEntry(
                    kind=kind,
                    collection=collection,
                    city=city,
                    city_slug=slug,
                    documents=len(bucket["docs"]),
                    chunks=int(bucket["chunks"]),
                    updated_at=str(bucket["updated"]),
                )
            )
        return entries

    def stats(self, kind: str) -> CollectionStats:
        """统计一个集合的文档 / 片段 / 城市 / 最近入库时间。"""
        name = self._collection(kind)
        stats = CollectionStats(kind=kind, collection=name)
        latest = ""
        documents: set[str] = set()
        for entry in self.list_entries(kind):
            stats.chunks += entry.chunks
            stats.documents += entry.documents
            if entry.city:
                stats.cities[entry.city] = stats.cities.get(entry.city, 0) + entry.chunks
            if entry.updated_at > latest:
                latest = entry.updated_at
        stats.updated_at = latest
        return stats

    def indexed_city_slugs(self) -> list[str]:
        """两个集合里出现过的城市 slug（用于城市别名兜底）。"""
        slugs: set[str] = set()
        for kind in (KIND_GUIDE, KIND_INSIGHTS):
            for entry in self.list_entries(kind):
                if entry.city_slug:
                    slugs.add(entry.city_slug)
        return sorted(slugs)

    # ------------------------------------------------------------------ #
    # 内部                                                                #
    # ------------------------------------------------------------------ #

    def _collection(self, kind: str) -> str:
        try:
            return self.target.collections[kind]
        except KeyError as exc:
            raise KnowledgeStoreError(f"未知的资料类型：{kind}") from exc


def _vector_size(collection_info: Any) -> int | None:
    """从 Qdrant 的 collection info 里取出向量维度（兼容多种返回结构）。"""
    try:
        config = getattr(collection_info, "config", None)
        params = getattr(config, "params", None)
        vectors = getattr(params, "vectors", None)
        size = getattr(vectors, "size", None)
        if isinstance(size, int):
            return size
        if isinstance(vectors, dict):
            first = next(iter(vectors.values()), None)
            size = getattr(first, "size", None)
            if isinstance(size, int):
                return size
    except Exception:  # noqa: BLE001 - 结构不认识就当未知
        return None
    return None


# ---------------------------------------------------------------------- #
# 目标解析 / 单例                                                        #
# ---------------------------------------------------------------------- #


def resolve_qdrant_target(settings: Any, config: Any = None) -> QdrantTarget:
    """解析 Qdrant 连接目标。

    优先级：请求体 ``config.qdrant.url`` > ``.env`` 的 ``QDRANT_URL``；
    ``url`` 为空时退回 ``QDRANT_PATH`` 本地模式。
    集合名默认取 ``.env`` 的 ``QDRANT_COLLECTION_GUIDE/INSIGHTS``；
    请求体里的 ``config.qdrant.collection`` 作为**前缀**覆盖（``{prefix}_guide`` / ``{prefix}_insights``）。
    """
    request_url = ""
    request_prefix = ""
    if config is not None:
        request_url = str(getattr(config.qdrant, "url", "") or "").strip()
        request_prefix = str(getattr(config.qdrant, "collection", "") or "").strip()

    url = (request_url or str(settings.qdrant_url or "").strip()).rstrip("/")
    path = "" if url else str(settings.qdrant_path or "").strip()

    guide = str(settings.qdrant_collection_guide)
    insights = str(settings.qdrant_collection_insights)
    if request_prefix and _COLLECTION_NAME_RE.match(request_prefix):
        guide, insights = f"{request_prefix}_guide", f"{request_prefix}_insights"
    elif request_prefix:
        logger.warning("忽略非法的集合名前缀：%r（只允许字母数字下划线短横线）", request_prefix)

    if not _COLLECTION_NAME_RE.match(guide) or not _COLLECTION_NAME_RE.match(insights):
        raise KnowledgeStoreError(
            f"集合名不合法：{guide!r} / {insights!r}（只允许字母、数字、下划线和短横线）"
        )

    return QdrantTarget(
        url=url,
        path=path,
        api_key=_qdrant_api_key(settings),
        collections={KIND_GUIDE: guide, KIND_INSIGHTS: insights},
    )


def _qdrant_api_key(settings: Any) -> str:
    secret = getattr(settings, "qdrant_api_key", None)
    if secret is None:
        return ""
    if hasattr(secret, "get_secret_value"):
        return str(secret.get_secret_value()).strip()
    return str(secret).strip()


def build_knowledge_store(target: QdrantTarget, *, settings: Any = None) -> KnowledgeStore:
    """按目标创建 Qdrant 客户端（服务模式优先，其次本地嵌入式模式）。"""
    from qdrant_client import QdrantClient

    if target.url:
        timeout = float(getattr(settings, "rag_qdrant_timeout_seconds", 5.0))
        client = QdrantClient(
            url=target.url,
            api_key=target.api_key or None,
            timeout=timeout,
            prefer_grpc=False,
        )
    elif target.path:
        path = Path(target.path)
        path.mkdir(parents=True, exist_ok=True)
        client = QdrantClient(path=str(path))
    else:
        raise KnowledgeNotConfiguredError(
            "未配置 Qdrant：请在 backend/.env 设置 QDRANT_URL（推荐）或 QDRANT_PATH。"
        )
    return KnowledgeStore(client, target)


_store_cache: dict[tuple, KnowledgeStore] = {}
_store_lock = threading.Lock()


def get_knowledge_store(settings: Any = None, config: Any = None) -> KnowledgeStore:
    """进程级单例（同一目标复用连接）。"""
    from app.config import get_settings

    settings = settings or get_settings()
    target = resolve_qdrant_target(settings, config)
    key = (
        target.url,
        target.path,
        _qdrant_api_key(settings),
        tuple(sorted(target.collections.items())),
    )
    with _store_lock:
        cached = _store_cache.get(key)
        if cached is not None:
            return cached
        store = build_knowledge_store(target, settings=settings)
        _store_cache[key] = store
        logger.info("知识库已连接：%s", target.describe)
        return store


def reset_knowledge_store() -> None:
    """关闭并清空单例（测试 / 重建索引后用）。"""
    with _store_lock:
        for store in _store_cache.values():
            store.close()
        _store_cache.clear()
