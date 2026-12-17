"""知识库入库：扫描 ``knowledge/`` → 切分 → 向量化 → 写入 Qdrant。

用法（在 ``backend/`` 目录下）::

    ..\\.venv\\Scripts\\python.exe -m app.knowledge.ingest --all --recreate
    ..\\.venv\\Scripts\\python.exe -m app.knowledge.ingest --kind guide --city jinan
    ..\\.venv\\Scripts\\python.exe -m app.knowledge.ingest --all --dry-run

设计要点：

- **可重复执行**：点 id 由 ``kind + city_slug + 文档相对路径 + 片段序号`` 决定
  （uuid5），重复入库是覆盖；每篇文档入库前先按 ``doc_path`` 删掉旧片段，
  这样文档变短也不会留下孤儿片段。
- **切分在 :mod:`app.knowledge.chunking`**，纯函数可单测；这里只负责 IO / 向量化 / 写库。
- **首次运行**会加载嵌入模型（约 11 秒）并从 hf 镜像拉取一次模型代码（几百 KB），之后可离线。
"""

from __future__ import annotations

import argparse
import logging
import re
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, Sequence

from app.knowledge.chunking import (
    DEFAULT_CHUNK_CHARS,
    DEFAULT_OVERLAP_CHARS,
    chunk_document,
    extract_title,
)
from app.knowledge.cities import CityRegistry
from app.knowledge.schemas import (
    KIND_DIRS,
    KIND_GUIDE,
    KIND_INSIGHTS,
    Chunk,
    Document,
    IngestReport,
    kind_dir_name,
)

__all__ = [
    "build_chunks",
    "discover_documents",
    "ingest",
    "ingest_documents",
    "main",
]

logger = logging.getLogger(__name__)

_SUPPORTED_SUFFIXES = {".md", ".markdown", ".txt"}
_ID_NAMESPACE = uuid.UUID("6f6d9a8e-9a0b-4b8e-8b1e-5b3f4b6a7c8d")
_BATCH_SIZE = 32


# ---------------------------------------------------------------------- #
# 发现文档                                                                #
# ---------------------------------------------------------------------- #


def _clean_city_slug(name: str) -> str:
    return re.sub(r"\s+", "", name).strip().lower()


def discover_documents(
    knowledge_root: Path,
    registry: CityRegistry | None = None,
    *,
    kinds: Iterable[str] | None = None,
    city_slugs: Iterable[str] | None = None,
) -> list[Document]:
    """扫描 ``knowledge/<类型目录>/<城市目录>/docs/*.{md,txt}``。"""
    registry = registry or CityRegistry.load(knowledge_root)
    kind_filter = set(kinds) if kinds else None
    city_filter = {slug.lower() for slug in city_slugs} if city_slugs else None

    documents: list[Document] = []
    for kind, dir_name in KIND_DIRS.items():
        if kind_filter is not None and kind not in kind_filter:
            continue
        kind_root = knowledge_root / dir_name
        if not kind_root.is_dir():
            logger.warning("资料目录不存在，跳过：%s", kind_root)
            continue
        for city_dir in sorted(path for path in kind_root.iterdir() if path.is_dir()):
            slug = _clean_city_slug(city_dir.name)
            if city_filter is not None and slug not in city_filter:
                continue
            city = registry.get(slug)
            city_name = city.display if city else city_dir.name
            for path in sorted(city_dir.rglob("*")):
                if not path.is_file() or path.suffix.lower() not in _SUPPORTED_SUFFIXES:
                    continue
                try:
                    text = path.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    logger.warning("读取文档失败，跳过：%s", path, exc_info=True)
                    continue
                if not text.strip():
                    continue
                relative_path = path.relative_to(knowledge_root.parent).as_posix()
                documents.append(
                    Document(
                        kind=kind,  # type: ignore[arg-type]
                        city=city_name,
                        city_slug=slug,
                        title=extract_title(text, path.stem),
                        relative_path=relative_path,
                        text=text,
                    )
                )
    return documents


def build_chunks(
    documents: Sequence[Document],
    *,
    max_chars: int = DEFAULT_CHUNK_CHARS,
    overlap: int = DEFAULT_OVERLAP_CHARS,
) -> list[Chunk]:
    """文档 → 片段（顺序稳定）。"""
    chunks: list[Chunk] = []
    for document in documents:
        chunks.extend(chunk_document(document, max_chars=max_chars, overlap=overlap))
    return chunks


def _point_id(chunk: Chunk) -> str:
    """确定性点 id：同一文档同一片段每次入库都覆盖同一个点。"""
    key = f"{chunk.document.kind}:{chunk.document.city_slug}:{chunk.document.relative_path}#{chunk.index}"
    return str(uuid.uuid5(_ID_NAMESPACE, key))


def _build_points(chunks: Sequence[Chunk], vectors: Sequence[Sequence[float]]):
    """片段 + 向量 → Qdrant 点。"""
    from qdrant_client.models import PointStruct

    ingested_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    points = []
    for chunk, vector in zip(chunks, vectors):
        payload = chunk.payload()
        payload["ingested_at"] = ingested_at
        points.append(PointStruct(id=_point_id(chunk), vector=list(vector), payload=payload))
    return points


# ---------------------------------------------------------------------- #
# 入库                                                                    #
# ---------------------------------------------------------------------- #


def ingest_documents(
    documents: Sequence[Document],
    *,
    settings=None,
    embedder=None,
    store=None,
    recreate: bool = False,
    dry_run: bool = False,
) -> list[IngestReport]:
    """把给定文档写入 Qdrant（上传接口与全量入库共用）。"""
    from app.config import get_settings
    from app.knowledge.embedder import get_embedder
    from app.knowledge.store import get_knowledge_store

    settings = settings or get_settings()
    started = time.monotonic()

    reports = {kind: IngestReport(kind=kind, collection="") for kind in (KIND_GUIDE, KIND_INSIGHTS)}
    chunks = build_chunks(documents)
    for chunk in chunks:
        report = reports[chunk.document.kind]
        report.chunks += 1
        if chunk.document.city not in report.cities:
            report.cities.append(chunk.document.city)

    by_kind: dict[str, list[Chunk]] = {kind: [] for kind in reports}
    for chunk in chunks:
        by_kind[chunk.document.kind].append(chunk)
    for kind, report in reports.items():
        report.documents = len({chunk.document.relative_path for chunk in by_kind[kind]})

    if dry_run:
        elapsed_ms = int((time.monotonic() - started) * 1000)
        for report in reports.values():
            report.elapsed_ms = elapsed_ms
        return list(reports.values())

    embedder = embedder or get_embedder(settings)
    store = store or get_knowledge_store(settings)
    for kind, report in reports.items():
        report.collection = store.collections[kind]

    if recreate:
        for kind, report in reports.items():
            if by_kind[kind]:
                store.drop(kind)
                logger.info("已删除旧集合：%s", report.collection)
    store.ensure_ready(embedder.dimension, kinds=[kind for kind in reports if by_kind[kind]])

    for kind, report in reports.items():
        kind_chunks = by_kind[kind]
        if not kind_chunks:
            continue
        # 先按文档清理旧片段（文档变短时不留孤儿）
        for doc_path in {chunk.document.relative_path for chunk in kind_chunks}:
            store.delete_document(kind, doc_path)
        texts = [chunk.text for chunk in kind_chunks]
        vectors: list[list[float]] = []
        for start in range(0, len(texts), _BATCH_SIZE):
            vectors.extend(embedder.encode_documents(texts[start : start + _BATCH_SIZE]))
        store.upsert(kind, _build_points(kind_chunks, vectors))
        logger.info(
            "已入库 %s：%d 篇文档 / %d 个片段 → %s",
            kind,
            report.documents,
            report.chunks,
            report.collection,
        )

    elapsed_ms = int((time.monotonic() - started) * 1000)
    for report in reports.values():
        report.elapsed_ms = elapsed_ms
    return list(reports.values())


def ingest(
    *,
    settings=None,
    kinds: Iterable[str] | None = None,
    city_slugs: Iterable[str] | None = None,
    recreate: bool = False,
    dry_run: bool = False,
    knowledge_root: Path | None = None,
) -> list[IngestReport]:
    """全量 / 按条件入库。"""
    from app.config import get_settings

    settings = settings or get_settings()
    root = Path(knowledge_root or settings.knowledge_root_dir)
    if not root.is_dir():
        raise FileNotFoundError(f"knowledge 目录不存在：{root}")
    registry = CityRegistry.load(root)
    documents = discover_documents(root, registry, kinds=kinds, city_slugs=city_slugs)
    logger.info("扫描到 %d 篇文档（目录：%s）", len(documents), root)
    return ingest_documents(
        documents,
        settings=settings,
        recreate=recreate,
        dry_run=dry_run,
    )


# ---------------------------------------------------------------------- #
# CLI                                                                     #
# ---------------------------------------------------------------------- #


def _format_report(reports: Sequence[IngestReport]) -> str:
    lines = ["", "类型    集合                 文档    片段    城市            耗时", "-" * 78]
    for report in reports:
        lines.append(
            f"{report.kind:<7} {report.collection:<20} {report.documents:>4} "
            f"{report.chunks:>6}    {'、'.join(report.cities) or '-':<14} {report.elapsed_ms:>6}ms"
        )
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    from app.config import get_settings

    parser = argparse.ArgumentParser(
        prog="python -m app.knowledge.ingest",
        description="把 knowledge/ 下的攻略 / 心得文档切分并写入 Qdrant 知识库",
    )
    parser.add_argument("--all", action="store_true", help="入库全部资料类型（默认）")
    parser.add_argument(
        "--kind",
        action="append",
        choices=[KIND_GUIDE, KIND_INSIGHTS],
        help="只入库某类资料，可重复",
    )
    parser.add_argument("--city", action="append", help="只入库某城市目录（slug，如 jinan），可重复")
    parser.add_argument("--recreate", action="store_true", help="先删除目标集合再重建（换模型/改切分后必用）")
    parser.add_argument("--dry-run", action="store_true", help="只扫描和切分，不加载模型、不写库")
    parser.add_argument("--knowledge-root", help="覆盖 knowledge 目录路径")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s [%(name)s] %(message)s")
    settings = get_settings()
    kinds = args.kind or None
    root = Path(args.knowledge_root) if args.knowledge_root else None
    try:
        reports = ingest(
            settings=settings,
            kinds=kinds,
            city_slugs=args.city,
            recreate=args.recreate,
            dry_run=args.dry_run,
            knowledge_root=root,
        )
    except Exception as exc:  # noqa: BLE001 - CLI 统一打印可读错误
        print(f"入库失败：{exc}", file=sys.stderr)
        logger.debug("入库异常详情", exc_info=True)
        return 1

    print(_format_report(reports))
    total = sum(report.chunks for report in reports)
    if args.dry_run:
        print(f"\n（dry-run）共切出 {total} 个片段，未写入 Qdrant。")
    else:
        url = settings.qdrant_url or f"本地 {settings.qdrant_path}"
        print(f"\n完成：{total} 个片段已写入 {url}")
    return 0


if __name__ == "__main__":  # pragma: no cover - CLI 入口
    raise SystemExit(main())
