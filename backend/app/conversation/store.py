"""多轮对话存储：会话、消息与增量摘要都落在 SQLite 里。

设计要点：

- 会话由前端生成的 ``sessionId`` 标识，后端只负责按它归档消息。
- 消息按 ``seq`` 顺序追加；``id`` 是自增主键，同时作为 LangChain 消息 id（``m{id}``），
  上下文管理据此判断「哪些消息已经被摘要覆盖」。
- 摘要采用**增量摘要**：``sessions.summary`` 保存当前摘要，
  ``summary_covered_id`` 记录摘要覆盖到的最后一条消息；原始消息永远保留、不被改写。

本模块只依赖标准库 ``sqlite3``：每次调用各自开连接，因此天然线程安全；
对外的异步方法把同步核心放进线程池，不阻塞事件循环。
"""

from __future__ import annotations

import asyncio
import json
import logging
import sqlite3
from collections.abc import Iterable
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Literal

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage

from app.config import BACKEND_ROOT, get_settings

__all__ = [
    "ContextSnapshot",
    "ConversationStore",
    "MessageStatus",
    "db_message_id",
    "get_conversation_store",
    "parse_db_message_id",
]

logger = logging.getLogger(__name__)

MessageStatus = Literal["completed", "cancelled", "error", "imported"]
"""消息状态：正常完成 / 用户中止 / 生成失败 / 从前端历史导入。"""

_ID_PREFIX = "m"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    id                  TEXT PRIMARY KEY,
    created_at          TEXT NOT NULL,
    updated_at          TEXT NOT NULL,
    summary             TEXT,
    summary_covered_id  INTEGER NOT NULL DEFAULT 0,
    summary_updated_at  TEXT
);

CREATE TABLE IF NOT EXISTS messages (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id    TEXT NOT NULL REFERENCES sessions (id) ON DELETE CASCADE,
    seq           INTEGER NOT NULL,
    role          TEXT NOT NULL CHECK (role IN ('user', 'assistant', 'tool')),
    content       TEXT NOT NULL DEFAULT '',
    tool_calls    TEXT,
    tool_call_id  TEXT,
    status        TEXT NOT NULL DEFAULT 'completed',
    created_at    TEXT NOT NULL,
    UNIQUE (session_id, seq)
);

CREATE INDEX IF NOT EXISTS idx_messages_session_seq ON messages (session_id, seq);
"""


def db_message_id(row_id: int) -> str:
    """数据库行号 → LangChain 消息 id。"""
    return f"{_ID_PREFIX}{row_id}"


def parse_db_message_id(message_id: object) -> int | None:
    """LangChain 消息 id → 数据库行号；不是库里的消息（模型运行时生成的 id）返回 ``None``。"""
    if not isinstance(message_id, str) or not message_id.startswith(_ID_PREFIX):
        return None
    suffix = message_id[len(_ID_PREFIX) :]
    return int(suffix) if suffix.isdigit() else None


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _to_record(
    message: BaseMessage,
) -> tuple[str, str, str | None, str | None] | None:
    """``BaseMessage`` → ``(role, content, tool_calls_json, tool_call_id)``。

    不值得落库的消息（系统消息、空消息）返回 ``None``。
    """
    if isinstance(message, HumanMessage):
        role = "user"
    elif isinstance(message, AIMessage):
        role = "assistant"
    elif isinstance(message, ToolMessage):
        role = "tool"
    else:
        return None

    content = str(message.text)
    tool_calls: str | None = None
    tool_call_id: str | None = None
    if isinstance(message, AIMessage) and message.tool_calls:
        tool_calls = json.dumps(message.tool_calls, ensure_ascii=False, default=str)
    if isinstance(message, ToolMessage):
        tool_call_id = message.tool_call_id or None

    if not content.strip() and not tool_calls:
        return None
    return role, content, tool_calls, tool_call_id


def _row_to_message(row: sqlite3.Row) -> BaseMessage:
    message_id = db_message_id(int(row["id"]))
    role = row["role"]
    if role == "user":
        return HumanMessage(content=row["content"], id=message_id)
    if role == "tool":
        return ToolMessage(
            content=row["content"],
            tool_call_id=row["tool_call_id"] or "",
            id=message_id,
        )
    tool_calls = json.loads(row["tool_calls"]) if row["tool_calls"] else []
    return AIMessage(content=row["content"], tool_calls=tool_calls, id=message_id)


@dataclass(frozen=True, slots=True)
class ContextSnapshot:
    """某个会话当前**未压缩**的上下文：增量摘要 + 摘要之后的消息。"""

    session_id: str
    summary: str | None
    covered_id: int
    messages: list[BaseMessage]


class ConversationStore:
    """SQLite 持久化的会话存储。

    ``*_sync`` 方法是同步核心（每次调用各自开连接）；同名异步方法把它们放进线程池。
    """

    def __init__(self, path: str | Path) -> None:
        self._path = Path(path)
        self._init_schema()

    @property
    def path(self) -> Path:
        return self._path

    # ------------------------------------------------------------------ #
    # 连接与建表                                                          #
    # ------------------------------------------------------------------ #

    def _connect(self) -> sqlite3.Connection:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self._path, timeout=30)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA journal_mode = WAL")
        connection.execute("PRAGMA synchronous = NORMAL")
        return connection

    def _init_schema(self) -> None:
        with closing(self._connect()) as connection, connection:
            connection.executescript(_SCHEMA)

    # ------------------------------------------------------------------ #
    # 同步核心                                                            #
    # ------------------------------------------------------------------ #

    def append_messages_sync(
        self,
        session_id: str,
        messages: Iterable[BaseMessage],
        status: MessageStatus = "completed",
    ) -> list[int]:
        """把消息追加到会话末尾（会话不存在则创建），返回新消息的行号。"""
        records = [record for record in map(_to_record, messages) if record is not None]
        if not records:
            return []

        now = _utc_now()
        ids: list[int] = []
        with closing(self._connect()) as connection, connection:
            connection.execute(
                """
                INSERT INTO sessions (id, created_at, updated_at) VALUES (?, ?, ?)
                ON CONFLICT (id) DO UPDATE SET updated_at = excluded.updated_at
                """,
                (session_id, now, now),
            )
            last_seq = connection.execute(
                "SELECT COALESCE(MAX(seq), 0) FROM messages WHERE session_id = ?",
                (session_id,),
            ).fetchone()[0]
            for offset, (role, content, tool_calls, tool_call_id) in enumerate(records, start=1):
                cursor = connection.execute(
                    """
                    INSERT INTO messages
                        (session_id, seq, role, content, tool_calls, tool_call_id, status, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        session_id,
                        last_seq + offset,
                        role,
                        content,
                        tool_calls,
                        tool_call_id,
                        status,
                        now,
                    ),
                )
                ids.append(int(cursor.lastrowid))
        return ids

    def load_summary_sync(self, session_id: str) -> tuple[str | None, int]:
        """返回 ``(摘要, 摘要覆盖到的消息行号)``；会话不存在时返回 ``(None, 0)``。"""
        with closing(self._connect()) as connection:
            row = connection.execute(
                "SELECT summary, summary_covered_id FROM sessions WHERE id = ?",
                (session_id,),
            ).fetchone()
        if row is None:
            return None, 0
        return row["summary"] or None, int(row["summary_covered_id"] or 0)

    def load_context_sync(self, session_id: str) -> ContextSnapshot:
        """读取会话当前未压缩的上下文（摘要 + 摘要之后的消息）。"""
        with closing(self._connect()) as connection:
            session = connection.execute(
                "SELECT summary, summary_covered_id FROM sessions WHERE id = ?",
                (session_id,),
            ).fetchone()
            if session is None:
                return ContextSnapshot(session_id=session_id, summary=None, covered_id=0, messages=[])
            covered_id = int(session["summary_covered_id"] or 0)
            rows = connection.execute(
                """
                SELECT id, role, content, tool_calls, tool_call_id
                FROM messages
                WHERE session_id = ? AND id > ?
                ORDER BY seq
                """,
                (session_id, covered_id),
            ).fetchall()
        return ContextSnapshot(
            session_id=session_id,
            summary=session["summary"] or None,
            covered_id=covered_id,
            messages=[_row_to_message(row) for row in rows],
        )

    def save_summary_sync(self, session_id: str, summary: str, covered_id: int) -> None:
        """保存新的增量摘要，并记录它覆盖到的最后一条消息。"""
        now = _utc_now()
        with closing(self._connect()) as connection, connection:
            connection.execute(
                """
                INSERT INTO sessions
                    (id, created_at, updated_at, summary, summary_covered_id, summary_updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT (id) DO UPDATE SET
                    updated_at = excluded.updated_at,
                    summary = excluded.summary,
                    summary_covered_id = excluded.summary_covered_id,
                    summary_updated_at = excluded.summary_updated_at
                """,
                (session_id, now, now, summary, covered_id, now),
            )

    def message_count_sync(self, session_id: str) -> int:
        with closing(self._connect()) as connection:
            return int(
                connection.execute(
                    "SELECT COUNT(*) FROM messages WHERE session_id = ?",
                    (session_id,),
                ).fetchone()[0]
            )

    # ------------------------------------------------------------------ #
    # 异步封装                                                            #
    # ------------------------------------------------------------------ #

    async def append_messages(
        self,
        session_id: str,
        messages: Iterable[BaseMessage],
        status: MessageStatus = "completed",
    ) -> list[int]:
        return await asyncio.to_thread(self.append_messages_sync, session_id, messages, status)

    async def load_summary(self, session_id: str) -> tuple[str | None, int]:
        return await asyncio.to_thread(self.load_summary_sync, session_id)

    async def load_context(self, session_id: str) -> ContextSnapshot:
        return await asyncio.to_thread(self.load_context_sync, session_id)

    async def save_summary(self, session_id: str, summary: str, covered_id: int) -> None:
        await asyncio.to_thread(self.save_summary_sync, session_id, summary, covered_id)

    async def message_count(self, session_id: str) -> int:
        return await asyncio.to_thread(self.message_count_sync, session_id)


@lru_cache(maxsize=1)
def get_conversation_store() -> ConversationStore:
    """进程内共用的会话存储；数据库文件路径来自 ``CONVERSATION_DB_PATH``。"""
    configured = Path(get_settings().conversation_db_path)
    path = configured if configured.is_absolute() else BACKEND_ROOT / configured
    logger.info("会话存储：%s", path)
    return ConversationStore(path)
