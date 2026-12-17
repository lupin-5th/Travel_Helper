"""结构化数据存储：按 sessionId 持久化行程 / 预算 / 地图。

与多轮对话共用同一个 SQLite 文件（CONVERSATION_DB_PATH），只新增一张 artifacts 表：
一个会话的每种结构化数据只保留**最新一份**（覆盖写），由 agents/runner 在每轮结束时写入。

设计沿用 conversation/store.py：同步核心 + 异步封装（asyncio.to_thread），
每次调用各自开连接，天然线程安全。
"""

from __future__ import annotations

import asyncio
import json
import logging
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from app.config import BACKEND_ROOT, get_settings

__all__ = [
    "ARTIFACT_KINDS",
    "ArtifactStore",
    "ArtifactKind",
    "get_artifact_store",
]

logger = logging.getLogger(__name__)

ArtifactKind = Literal["itinerary", "budget", "map"]
"""结构化数据种类。"""

ARTIFACT_KINDS: tuple[ArtifactKind, ...] = ("itinerary", "budget", "map")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS artifacts (
    session_id  TEXT NOT NULL,
    kind        TEXT NOT NULL CHECK (kind IN ('itinerary', 'budget', 'map')),
    payload     TEXT NOT NULL,
    updated_at  TEXT NOT NULL,
    PRIMARY KEY (session_id, kind)
);
"""


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class ArtifactStore:
    """结构化数据存储（SQLite，按 (session_id, kind) 唯一）。"""

    def __init__(self, path: str | Path) -> None:
        self._path = Path(path)
        self._init_schema()

    @property
    def path(self) -> Path:
        return self._path

    def _connect(self) -> sqlite3.Connection:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self._path, timeout=30)
        connection.row_factory = sqlite3.Row
        return connection

    def _init_schema(self) -> None:
        with closing(self._connect()) as connection, connection:
            connection.executescript(_SCHEMA)

    # ------------------------------------------------------------------ #
    # 同步核心                                                            #
    # ------------------------------------------------------------------ #

    def save_sync(self, session_id: str, kind: ArtifactKind, payload: dict[str, Any]) -> None:
        """保存（覆盖）某会话的一种结构化数据。"""
        if not session_id:
            raise ValueError("session_id 不能为空")
        if kind not in ARTIFACT_KINDS:
            raise ValueError(f"未知的结构化数据类型：{kind}")
        data = json.dumps(payload, ensure_ascii=False)
        with closing(self._connect()) as connection, connection:
            connection.execute(
                """
                INSERT INTO artifacts (session_id, kind, payload, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT (session_id, kind) DO UPDATE SET
                    payload = excluded.payload,
                    updated_at = excluded.updated_at
                """,
                (session_id, kind, data, _utc_now()),
            )

    def load_sync(self, session_id: str, kind: ArtifactKind) -> dict[str, Any] | None:
        """读取某会话的一种结构化数据；没有则返回 None。"""
        if not session_id:
            return None
        with closing(self._connect()) as connection:
            row = connection.execute(
                "SELECT payload FROM artifacts WHERE session_id = ? AND kind = ?",
                (session_id, kind),
            ).fetchone()
        return self._decode(row["payload"]) if row else None

    def load_all_sync(self, session_id: str) -> dict[str, dict[str, Any]]:
        """读取某会话的全部结构化数据（只含存在的种类）。"""
        if not session_id:
            return {}
        with closing(self._connect()) as connection:
            rows = connection.execute(
                "SELECT kind, payload FROM artifacts WHERE session_id = ?",
                (session_id,),
            ).fetchall()
        result: dict[str, dict[str, Any]] = {}
        for row in rows:
            payload = self._decode(row["payload"])
            if payload is not None:
                result[row["kind"]] = payload
        return result

    def list_by_kind_sync(self, kind: ArtifactKind) -> list[dict[str, Any]]:
        """读取某一类结构化数据的全部记录（用于 Trip 懒迁移 / 列表聚合）。

        :returns: [{"sessionId": ..., "payload": dict, "updatedAt": 数据库更新时间}, ...]
        """
        if kind not in ARTIFACT_KINDS:
            raise ValueError(f"未知的结构化数据类型：{kind}")
        with closing(self._connect()) as connection:
            rows = connection.execute(
                "SELECT session_id, payload, updated_at FROM artifacts WHERE kind = ?",
                (kind,),
            ).fetchall()
        results: list[dict[str, Any]] = []
        for row in rows:
            payload = self._decode(row["payload"])
            if payload is None:
                continue
            results.append(
                {"sessionId": row["session_id"], "payload": payload, "updatedAt": row["updated_at"]}
            )
        return results

    def delete_sync(self, session_id: str, kind: ArtifactKind | None = None) -> None:
        """删除某会话的结构化数据（kind 为空时删除全部）。"""
        with closing(self._connect()) as connection, connection:
            if kind is None:
                connection.execute("DELETE FROM artifacts WHERE session_id = ?", (session_id,))
            else:
                connection.execute(
                    "DELETE FROM artifacts WHERE session_id = ? AND kind = ?",
                    (session_id, kind),
                )

    @staticmethod
    def _decode(raw: str) -> dict[str, Any] | None:
        try:
            payload = json.loads(raw)
        except (TypeError, ValueError):
            logger.warning("结构化数据损坏，已忽略（内容不是合法 JSON）")
            return None
        return payload if isinstance(payload, dict) else None

    # ------------------------------------------------------------------ #
    # 异步封装                                                            #
    # ------------------------------------------------------------------ #

    async def save(self, session_id: str, kind: ArtifactKind, payload: dict[str, Any]) -> None:
        await asyncio.to_thread(self.save_sync, session_id, kind, payload)

    async def load(self, session_id: str, kind: ArtifactKind) -> dict[str, Any] | None:
        return await asyncio.to_thread(self.load_sync, session_id, kind)

    async def load_all(self, session_id: str) -> dict[str, dict[str, Any]]:
        return await asyncio.to_thread(self.load_all_sync, session_id)

    async def delete(self, session_id: str, kind: ArtifactKind | None = None) -> None:
        await asyncio.to_thread(self.delete_sync, session_id, kind)

    async def list_by_kind(self, kind: ArtifactKind) -> list[dict[str, Any]]:
        return await asyncio.to_thread(self.list_by_kind_sync, kind)


@lru_cache(maxsize=1)
def get_artifact_store() -> ArtifactStore:
    """进程内共用的结构化数据存储；数据库路径与多轮对话一致。"""
    configured = Path(get_settings().conversation_db_path)
    path = configured if configured.is_absolute() else BACKEND_ROOT / configured
    logger.info("结构化数据存储：%s", path)
    return ArtifactStore(path)
