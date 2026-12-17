"""知识库 API（前端知识库页面用）。

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | ``/api/knowledge/collections`` | 集合 / 城市 / 文档数列表（按资料类型 + 城市聚合） |
| DELETE | ``/api/knowledge/collections/{id}`` | 删除某城市某类型的数据（id 形如 ``travel_guide:jinan``） |
| POST | ``/api/knowledge/documents`` | 上传 Markdown/TXT → 写入 ``knowledge/`` → 增量入库 |
| POST | ``/api/knowledge/search`` | 调试/验收用：直接看召回片段与分数（不经过大模型） |
| POST | ``/api/knowledge/reindex`` | 重建索引（等价于 CLI ``--all``；演示/维护用） |

约定：

- 所有耗时操作（向量化、Qdrant）都放进线程池，不阻塞事件循环；
- Qdrant / 模型不可用时列表接口返回空列表（前端展示空状态），写操作返回 503 + 中文原因；
- 上传只接受 Markdown / TXT（PDF / Word 解析不在本轮范围，明确返回 400）。
"""

from __future__ import annotations

import asyncio
import logging
import re
from pathlib import Path

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, Field

from app.config import get_settings
from app.knowledge.chunking import chunk_document, extract_title
from app.knowledge.ingest import ingest as run_ingest
from app.knowledge.ingest import ingest_documents
from app.knowledge.schemas import (
    KIND_DIRS,
    KIND_GUIDE,
    KIND_INSIGHTS,
    Document,
    kind_label,
)
from app.knowledge.service import get_knowledge_runtime, reset_knowledge_runtime

__all__ = ["router"]

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/knowledge", tags=["knowledge"])

_ALLOWED_SUFFIXES = {".md", ".markdown", ".txt"}
_MAX_UPLOAD_BYTES = 1_000_000
_UPLOAD_TIMEOUT_SECONDS = 300.0
_REINDEX_TIMEOUT_SECONDS = 600.0
_SAFE_NAME_RE = re.compile(r'[\\/:*?"<>|\x00-\x1f]')


class SearchRequest(BaseModel):
    """``POST /api/knowledge/search`` 的请求体。"""

    query: str = Field(min_length=1, max_length=2000, description="检索问题")
    top_k: int | None = Field(default=None, ge=1, le=20, description="最多返回几条")


class SearchHit(BaseModel):
    """一条召回片段（调试接口返回）。"""

    citation: str
    kind: str
    city: str
    doc: str
    section: str
    score: float
    text: str
    source_urls: list[str] = []


class ReindexRequest(BaseModel):
    """``POST /api/knowledge/reindex`` 的请求体。"""

    recreate: bool = Field(default=False, description="先删集合再重建（换模型/改切分后用）")


# ---------------------------------------------------------------------- #
# 列表 / 删除                                                             #
# ---------------------------------------------------------------------- #


@router.get("/collections")
async def list_collections() -> dict[str, object]:
    """知识库列表：每个 (资料类型, 城市) 一行，文档数按去重后的文档路径统计。"""
    runtime = get_knowledge_runtime()
    if runtime is None:
        return {"collections": [], "available": False, "reason": "知识库未启用或暂不可用"}

    def _collect() -> list[dict[str, object]]:
        rows: list[dict[str, object]] = []
        for kind in (KIND_GUIDE, KIND_INSIGHTS):
            rows.extend(entry.as_dict() for entry in runtime.store.list_entries(kind))
        return rows

    try:
        rows = await asyncio.to_thread(_collect)
    except Exception:  # noqa: BLE001 - Qdrant 抖动不应让页面报错
        logger.warning("读取知识库列表失败", exc_info=True)
        return {"collections": [], "available": False, "reason": "Qdrant 读取失败"}

    return {
        "collections": rows,
        "available": True,
        "collections_kind": list(runtime.collections.values()),
        "cities": [city.display for city in runtime.cities.cities()],
    }


@router.delete("/collections/{collection_id}")
async def delete_collection(collection_id: str) -> dict[str, object]:
    """删除某城市某类型下的全部片段；``collection_id`` 形如 ``travel_guide:jinan``。"""
    runtime = get_knowledge_runtime()
    if runtime is None:
        raise HTTPException(status_code=503, detail="知识库未启用或暂不可用，无法删除。")

    collection, _, city_slug = collection_id.partition(":")
    kind = next(
        (name for name, value in runtime.collections.items() if value == collection),
        None,
    )
    if kind is None or not city_slug:
        raise HTTPException(status_code=400, detail=f"无法识别的知识库 id：{collection_id}")

    def _delete() -> dict[str, object]:
        entry = next(
            (row for row in runtime.store.list_entries(kind) if row.city_slug == city_slug.lower()),
            None,
        )
        if entry is None:
            return {"deleted": 0, "id": collection_id}
        removed = runtime.store.delete_city(kind, entry.city)
        return {
            "deleted": removed,
            "id": collection_id,
            "city": entry.city,
            "kind": kind,
        }

    try:
        result = await asyncio.to_thread(_delete)
    except Exception as exc:  # noqa: BLE001
        logger.warning("删除知识库失败：%s", collection_id, exc_info=True)
        raise HTTPException(status_code=503, detail=f"删除知识库失败：{type(exc).__name__}") from exc
    return result


# ---------------------------------------------------------------------- #
# 上传                                                                    #
# ---------------------------------------------------------------------- #


def _safe_filename(filename: str) -> str:
    base = Path(filename or "").name.strip() or "document.md"
    cleaned = _SAFE_NAME_RE.sub("_", base)
    stem, suffix = Path(cleaned).stem, Path(cleaned).suffix.lower()
    if suffix not in _ALLOWED_SUFFIXES:
        raise HTTPException(
            status_code=400,
            detail="当前只支持 Markdown（.md/.markdown）和纯文本（.txt）；PDF / Word 解析尚未接入。",
        )
    stem = stem[:80] or "document"
    return f"{stem}{suffix}"


def _city_dir_name(runtime, city: str) -> tuple[str, str]:
    """返回 ``(城市显示名, 目录名)``；未知城市按输入名建目录。"""
    resolved = runtime.cities.resolve(city)
    if resolved is not None:
        return resolved.display, resolved.slug
    cleaned = _SAFE_NAME_RE.sub("_", city.strip())[:40] or "unknown"
    return city.strip(), cleaned


@router.post("/documents")
async def upload_document(
    file: UploadFile = File(..., description="Markdown 或 TXT 文档"),
    city: str = Form(..., description="城市名，例如 济南"),
    kind: str = Form(KIND_GUIDE, description="资料类型：guide（攻略）/ insights（心得）"),
) -> dict[str, object]:
    """上传资料：落盘到 ``knowledge/<类型>/<城市>/docs/``，然后增量入库。"""
    if kind not in KIND_DIRS:
        raise HTTPException(status_code=400, detail=f"资料类型只能是 guide 或 insights：{kind}")
    city_name = (city or "").strip()
    if not city_name:
        raise HTTPException(status_code=400, detail="城市名不能为空。")
    filename = _safe_filename(file.filename or "")

    runtime = get_knowledge_runtime()
    if runtime is None:
        raise HTTPException(status_code=503, detail="知识库未启用或暂不可用，无法上传。")

    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="文件内容为空。")
    if len(content) > _MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=400, detail="文件过大（上限 1MB）。")

    settings = get_settings()
    display_city, dir_name = _city_dir_name(runtime, city_name)
    target_dir = settings.knowledge_root_dir / KIND_DIRS[kind] / dir_name / "docs"
    target_path = target_dir / filename
    relative_path = target_path.relative_to(settings.knowledge_root_dir.parent).as_posix()

    def _write_and_ingest() -> dict[str, object]:
        target_dir.mkdir(parents=True, exist_ok=True)
        target_path.write_bytes(content)
        text = content.decode("utf-8", errors="replace")
        document = Document(
            kind=kind,  # type: ignore[arg-type]
            city=display_city,
            city_slug=dir_name.lower(),
            title=extract_title(text, target_path.stem),
            relative_path=relative_path,
            text=text,
        )
        preview_chunks = chunk_document(document)
        reports = ingest_documents(
            [document],
            settings=settings,
            embedder=runtime.embedder,
            store=runtime.store,
            recreate=False,
        )
        runtime.reload_cities()
        report = next((item for item in reports if item.kind == kind), None)
        return {
            "ok": True,
            "kind": kind,
            "kindLabel": kind_label(kind),
            "city": display_city,
            "slug": dir_name.lower(),
            "doc": document.title,
            "path": relative_path,
            "chunkCount": len(preview_chunks),
            "collection": report.collection if report else runtime.collections.get(kind, ""),
        }

    try:
        return await asyncio.wait_for(
            asyncio.to_thread(_write_and_ingest),
            timeout=_UPLOAD_TIMEOUT_SECONDS,
        )
    except asyncio.TimeoutError as exc:
        raise HTTPException(status_code=504, detail="入库超时（首次加载嵌入模型较慢，请稍后重试）。") from exc
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001 - 入库失败给出可读原因
        logger.warning("上传资料失败：%s", filename, exc_info=True)
        raise HTTPException(status_code=500, detail=f"入库失败：{type(exc).__name__}: {exc}") from exc


# ---------------------------------------------------------------------- #
# 调试检索 / 重建索引                                                     #
# ---------------------------------------------------------------------- #


@router.post("/search")
async def search_knowledge(payload: SearchRequest) -> dict[str, object]:
    """直接返回召回片段（不经过大模型），用于验收 / 调参。"""
    runtime = get_knowledge_runtime()
    if runtime is None:
        raise HTTPException(status_code=503, detail="知识库未启用或暂不可用。")

    def _retrieve():
        return runtime.retrieve(payload.query)

    context = await asyncio.to_thread(_retrieve)
    hits = context.hits[: payload.top_k or len(context.hits)]
    return {
        "query": context.query,
        "reason": context.reason,
        "elapsedMs": context.elapsed_ms,
        "counts": context.counts,
        "hits": [
            SearchHit(
                citation=hit.citation,
                kind=hit.kind,
                city=hit.city,
                doc=hit.doc,
                section=hit.section,
                score=round(hit.score, 4),
                text=hit.text,
                source_urls=list(hit.source_urls),
            ).model_dump()
            for hit in hits
        ],
        "promptBlock": context.block,
    }


@router.post("/reindex")
async def reindex(payload: ReindexRequest) -> dict[str, object]:
    """按 ``knowledge/`` 目录重建索引（演示 / 维护用；等价于 CLI ``--all``）。"""
    settings = get_settings()

    def _run() -> list[dict[str, object]]:
        reset_knowledge_runtime()
        reports = run_ingest(settings=settings, recreate=payload.recreate)
        reset_knowledge_runtime()  # 让下一次请求重新读城市表与统计
        return [report.as_dict() for report in reports]

    try:
        reports = await asyncio.wait_for(
            asyncio.to_thread(_run),
            timeout=_REINDEX_TIMEOUT_SECONDS,
        )
    except asyncio.TimeoutError as exc:
        raise HTTPException(status_code=504, detail="重建索引超时。") from exc
    except Exception as exc:  # noqa: BLE001
        logger.warning("重建索引失败", exc_info=True)
        raise HTTPException(status_code=500, detail=f"重建索引失败：{exc}") from exc
    return {"ok": True, "reports": reports}
