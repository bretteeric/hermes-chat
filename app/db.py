"""SQLite 資料存取層（Repository）。

只負責資料庫存取，不含串流／業務流程；所有 SQL 都集中在這裡。
每次操作使用短連線（open → 執行 → close），避免 Flask 串流 generator
跨請求存活時把連線綁在 request context 上。
"""

from __future__ import annotations

import os
import sqlite3
import uuid
from contextlib import closing
from datetime import datetime, timezone

SCHEMA = """
CREATE TABLE IF NOT EXISTS conversations (
    id         TEXT PRIMARY KEY,
    title      TEXT NOT NULL DEFAULT '新對話',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS messages (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    role            TEXT NOT NULL CHECK (role IN ('user', 'assistant', 'system')),
    content         TEXT NOT NULL DEFAULT '',
    created_at      TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_messages_conversation
    ON messages(conversation_id, id);
CREATE INDEX IF NOT EXISTS idx_conversations_updated
    ON conversations(updated_at DESC);
"""

DEFAULT_TITLE = "新對話"


# ----------------------------------------------------------------------
# 基礎設施
# ----------------------------------------------------------------------
def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect(db_path: str) -> sqlite3.Connection:
    directory = os.path.dirname(os.path.abspath(db_path))
    if directory:
        os.makedirs(directory, exist_ok=True)
    conn = sqlite3.connect(db_path, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA busy_timeout = 5000")
    return conn


def init_db(db_path: str) -> None:
    with closing(connect(db_path)) as conn:
        conn.executescript(SCHEMA)
        conn.commit()


def _path() -> str:
    from flask import current_app

    return current_app.config["DB_PATH"]


def _row_to_dict(row: sqlite3.Row | None) -> dict | None:
    return dict(row) if row is not None else None


# ----------------------------------------------------------------------
# Conversation
# ----------------------------------------------------------------------
def create_conversation(title: str | None = None) -> dict:
    conversation_id = uuid.uuid4().hex
    stamp = now_iso()
    with closing(connect(_path())) as conn:
        conn.execute(
            "INSERT INTO conversations (id, title, created_at, updated_at) VALUES (?, ?, ?, ?)",
            (conversation_id, (title or DEFAULT_TITLE).strip()[:60] or DEFAULT_TITLE, stamp, stamp),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM conversations WHERE id = ?", (conversation_id,)).fetchone()
    item = _row_to_dict(row) or {}
    item["message_count"] = 0
    return item


def list_conversations() -> list[dict]:
    with closing(connect(_path())) as conn:
        rows = conn.execute(
            """
            SELECT c.id, c.title, c.created_at, c.updated_at,
                   (SELECT COUNT(*) FROM messages m WHERE m.conversation_id = c.id) AS message_count
            FROM conversations c
            ORDER BY c.updated_at DESC, c.created_at DESC
            """
        ).fetchall()
    return [dict(row) for row in rows]


def get_conversation(conversation_id: str) -> dict | None:
    with closing(connect(_path())) as conn:
        row = conn.execute(
            "SELECT * FROM conversations WHERE id = ?", (conversation_id,)
        ).fetchone()
    return _row_to_dict(row)


def delete_conversation(conversation_id: str) -> bool:
    with closing(connect(_path())) as conn:
        cursor = conn.execute("DELETE FROM conversations WHERE id = ?", (conversation_id,))
        conn.commit()
        return cursor.rowcount > 0


def touch_conversation(conversation_id: str) -> None:
    with closing(connect(_path())) as conn:
        conn.execute(
            "UPDATE conversations SET updated_at = ? WHERE id = ?", (now_iso(), conversation_id)
        )
        conn.commit()


# ----------------------------------------------------------------------
# Message
# ----------------------------------------------------------------------
def add_message(conversation_id: str, role: str, content: str) -> int:
    if role not in {"user", "assistant", "system"}:
        raise ValueError(f"不支援的角色：{role}")
    stamp = now_iso()
    with closing(connect(_path())) as conn:
        cursor = conn.execute(
            "INSERT INTO messages (conversation_id, role, content, created_at) VALUES (?, ?, ?, ?)",
            (conversation_id, role, content, stamp),
        )
        message_id = int(cursor.lastrowid)
        conn.execute(
            "UPDATE conversations SET updated_at = ? WHERE id = ?", (stamp, conversation_id)
        )
        if role == "user":
            # 第一則使用者訊息自動成為對話標題（使用者之後可再自行建立新對話）。
            conn.execute(
                """
                UPDATE conversations
                   SET title = ?
                 WHERE id = ? AND (title = ? OR title = '' OR title IS NULL)
                """,
                (_auto_title(content), conversation_id, DEFAULT_TITLE),
            )
        conn.commit()
    return message_id


def _auto_title(content: str) -> str:
    title = " ".join(content.split())
    return title[:24] + ("…" if len(title) > 24 else "")


def list_messages(conversation_id: str) -> list[dict]:
    with closing(connect(_path())) as conn:
        rows = conn.execute(
            """
            SELECT id, conversation_id, role, content, created_at
              FROM messages
             WHERE conversation_id = ?
             ORDER BY id ASC
            """,
            (conversation_id,),
        ).fetchall()
    return [dict(row) for row in rows]
