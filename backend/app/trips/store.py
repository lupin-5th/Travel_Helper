"""行程索引存储：按城市管理「行程 / 预算 / 地图」的索引表。

一个会话（sessionId）对应一个 Trip（UNIQUE 约束）。同一个城市允许多个 Trip
（不同会话生成的不同行程）；列表按 city 分组、按更新时间倒序。

表结构只存管理信息（id / session_id / city / title / 时间），
具体行程 / 预算 / 地图仍放在 artifacts 表（按 session_id 关联），
这样旧的 artifacts 数据可以懒迁移成 Trip，删除 Trip 时级联删除三种数据。
"""

from __future__ import annotations

import asyncio
import logging
import sqlite3
import uuid
from contextlib import closing
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any

from app.config import BACKEND_ROOT, get_settings

__all__ = [
    "TripStore",
    "default_trip_title",
    "get_trip_store",
    "new_trip_id",
    "normalize_city",
]

logger = logging.getLogger(__name__)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS trips (
    id          TEXT PRIMARY KEY,
    session_id  TEXT NOT NULL UNIQUE,
    city        TEXT NOT NULL DEFAULT '',
    title       TEXT NOT NULL DEFAULT '',
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_trips_city ON trips (city);
CREATE INDEX IF NOT EXISTS idx_trips_updated ON trips (updated_at DESC);
"""

_CITY_SUFFIXES = ("市",)
"""城市归一化时去掉的后缀（「杭州市」→「杭州」，用于分组；展示仍用行程目的地原文）。"""


def new_trip_id() -> str:
    """生成稳定的行程 ID（trip_ + 12 位十六进制）。"""
    return f"trip_{uuid.uuid4().hex[:12]}"


def normalize_city(value: Any) -> str:
    """城市归一化：去首尾空白、去掉末尾「市」；空值返回空串。"""
    if value is None:
        return ""
    text = str(value).strip()
    for suffix in _CITY_SUFFIXES:
        if len(text) > len(suffix) and text.endswith(suffix):
            text = text[: -len(suffix)]
            break
    return text


def default_trip_title(city: str, day_count: int) -> str:
    """默认行程标题：「杭州 3 天行程」；没有城市时退回「3 天行程」。"""
    days = max(0, int(day_count or 0))
    if city:
        return f"{city} {days} 天行程" if days else f"{city} 行程"
    return f"{days} 天行程" if days else "未命名行程"


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _now_local_iso() -> str:
    """与行程 updatedAt 一致：本地时区 ISO 字符串。"""
    return datetime.now().astimezone().isoformat(timespec="seconds")


class TripStore:
    """行程索引存储（SQLite，trip 与 session_id 一对一）。"""

    def __init__(self, path: str | Path) -> None:
        self._path = Path(path)
        self._init_schema()
        # 懒迁移标记：service 第一次列表时会把旧 artifacts 注册成 Trip
        self.backfilled = False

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

    @staticmethod
    def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "sessionId": row["session_id"],
            "city": row["city"],
            "title": row["title"],
            "createdAt": row["created_at"],
            "updatedAt": row["updated_at"],
        }

    # ------------------------------------------------------------------ #
    # 同步核心                                                            #
    # ------------------------------------------------------------------ #

    def upsert_sync(
        self,
        session_id: str,
        *,
        city: str,
        title: str,
        updated_at: str | None = None,
        created_at: str | None = None,
    ) -> dict[str, Any]:
        """按 sessionId 新建或更新行程索引（同一会话永远只有一条 Trip）。"""
        cleaned_session = (session_id or "").strip()
        if not cleaned_session:
            raise ValueError("session_id 不能为空")
        cleaned_city = normalize_city(city)
        cleaned_title = (title or "").strip() or default_trip_title(cleaned_city, 0)
        updated = updated_at or _now_local_iso()
        with closing(self._connect()) as connection, connection:
            existing = connection.execute(
                "SELECT * FROM trips WHERE session_id = ?", (cleaned_session,)
            ).fetchone()
            if existing is not None:
                connection.execute(
                    "UPDATE trips SET city = ?, title = ?, updated_at = ? WHERE session_id = ?",
                    (cleaned_city, cleaned_title, updated, cleaned_session),
                )
                row = connection.execute(
                    "SELECT * FROM trips WHERE session_id = ?", (cleaned_session,)
                ).fetchone()
                return self._row_to_dict(row)
            trip = {
                "id": new_trip_id(),
                "session_id": cleaned_session,
                "city": cleaned_city,
                "title": cleaned_title,
                "created_at": created_at or updated,
                "updated_at": updated,
            }
            connection.execute(
                "INSERT INTO trips (id, session_id, city, title, created_at, updated_at)"
                " VALUES (:id, :session_id, :city, :title, :created_at, :updated_at)",
                trip,
            )
        return {
            "id": trip["id"],
            "sessionId": trip["session_id"],
            "city": trip["city"],
            "title": trip["title"],
            "createdAt": trip["created_at"],
            "updatedAt": trip["updated_at"],
        }

    def get_by_id_sync(self, trip_id: str) -> dict[str, Any] | None:
        with closing(self._connect()) as connection:
            row = connection.execute("SELECT * FROM trips WHERE id = ?", (trip_id,)).fetchone()
        return self._row_to_dict(row) if row is not None else None

    def get_by_session_sync(self, session_id: str) -> dict[str, Any] | None:
        with closing(self._connect()) as connection:
            row = connection.execute(
                "SELECT * FROM trips WHERE session_id = ?", (session_id,)
            ).fetchone()
        return self._row_to_dict(row) if row is not None else None

    def list_sync(self) -> list[dict[str, Any]]:
        with closing(self._connect()) as connection:
            rows = connection.execute(
                "SELECT * FROM trips ORDER BY updated_at DESC, created_at DESC"
            ).fetchall()
        return [self._row_to_dict(row) for row in rows]

    def delete_sync(self, trip_id: str) -> dict[str, Any] | None:
        """删除行程索引，返回被删除的记录（不存在返回 None）。"""
        with closing(self._connect()) as connection, connection:
            row = connection.execute("SELECT * FROM trips WHERE id = ?", (trip_id,)).fetchone()
            if row is None:
                return None
            connection.execute("DELETE FROM trips WHERE id = ?", (trip_id,))
        return self._row_to_dict(row)

    # ------------------------------------------------------------------ #
    # 异步封装                                                            #
    # ------------------------------------------------------------------ #

    async def upsert(self, session_id: str, **kwargs: Any) -> dict[str, Any]:
        return await asyncio.to_thread(self.upsert_sync, session_id, **kwargs)

    async def get_by_id(self, trip_id: str) -> dict[str, Any] | None:
        return await asyncio.to_thread(self.get_by_id_sync, trip_id)

    async def get_by_session(self, session_id: str) -> dict[str, Any] | None:
        return await asyncio.to_thread(self.get_by_session_sync, session_id)

    async def list(self) -> list[dict[str, Any]]:
        return await asyncio.to_thread(self.list_sync)

    async def delete(self, trip_id: str) -> dict[str, Any] | None:
        return await asyncio.to_thread(self.delete_sync, trip_id)


@lru_cache(maxsize=1)
def get_trip_store() -> TripStore:
    """进程内共用的行程索引存储；数据库路径与多轮对话 / 结构化数据一致。"""
    configured = Path(get_settings().conversation_db_path)
    path = configured if configured.is_absolute() else BACKEND_ROOT / configured
    logger.info("行程索引存储：%s", path)
    return TripStore(path)
