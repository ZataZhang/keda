"""与运行历史共用 SQLite 文件的协调计划草稿存储。"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Iterator
from uuid import uuid4

from backend.core.shared.interfaces.coordinated_merge_drafts import (
    CoordinatedMergeDraft,
    ICoordinatedMergeDraftStore,
)

_DRAFT_SCHEMA = """
CREATE TABLE IF NOT EXISTS coordinated_merge_drafts_v1 (
    draft_id TEXT PRIMARY KEY,
    state TEXT NOT NULL CHECK (state IN ('draft', 'cancelled')),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    preview_json TEXT NOT NULL,
    preview_digest TEXT NOT NULL
)
"""

_EVENT_SCHEMA = """
CREATE TABLE IF NOT EXISTS coordinated_merge_draft_events_v1 (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    draft_id TEXT NOT NULL REFERENCES coordinated_merge_drafts_v1(draft_id),
    action TEXT NOT NULL CHECK (action IN ('created', 'cancelled')),
    occurred_at TEXT NOT NULL,
    UNIQUE (draft_id, action)
)
"""


class SqliteCoordinatedMergeDraftStore(ICoordinatedMergeDraftStore):
    """保存本机草稿，不提供跨机器互斥或远端写入。

    Args:
        db_path: 现有 Console 历史数据库路径。
        read_only: 为状态查询禁用建库、迁移及写入。
    """

    def __init__(self, db_path: str | Path, *, read_only: bool = False) -> None:
        """打开指定的历史库，写模式下事务式建立草稿表。"""
        self._db_path = Path(db_path).expanduser()
        self._read_only = read_only
        if not read_only:
            self._db_path.parent.mkdir(parents=True, exist_ok=True)
            try:
                descriptor = os.open(self._db_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            except FileExistsError:
                pass
            else:
                os.close(descriptor)
            with self._transaction() as connection:
                connection.execute(_DRAFT_SCHEMA)
                connection.execute(_EVENT_SCHEMA)

    def _connect(self) -> sqlite3.Connection:
        if self._read_only:
            if not self._db_path.is_file():
                raise FileNotFoundError("Local coordinated draft database does not exist.")
            uri = f"{self._db_path.resolve().as_uri()}?mode=ro"
            connection = sqlite3.connect(uri, timeout=5, isolation_level=None, uri=True)
        else:
            connection = sqlite3.connect(str(self._db_path), timeout=5, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout=5000")
        connection.execute("PRAGMA foreign_keys=ON")
        return connection

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        if self._read_only:
            raise PermissionError("Read-only draft store cannot modify plans.")
        with closing(self._connect()) as connection:
            connection.execute("BEGIN IMMEDIATE")
            with connection:
                yield connection

    def create_draft(self, preview: dict[str, object]) -> CoordinatedMergeDraft:
        """事务内保存未获批准的快照与创建事件。"""
        if preview.get("execution_ready") is not False:
            raise ValueError("Only non-executable previews can be saved as drafts.")
        preview_json = json.dumps(
            preview, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        )
        preview_digest = hashlib.sha256(preview_json.encode("utf-8")).hexdigest()
        draft_id = uuid4().hex
        timestamp = datetime.now(UTC).isoformat()
        with self._transaction() as connection:
            connection.execute(
                "INSERT INTO coordinated_merge_drafts_v1 VALUES (?, 'draft', ?, ?, ?, ?)",
                (draft_id, timestamp, timestamp, preview_json, preview_digest),
            )
            connection.execute(
                "INSERT INTO coordinated_merge_draft_events_v1 (draft_id, action, occurred_at) "
                "VALUES (?, 'created', ?)",
                (draft_id, timestamp),
            )
            draft = self._read_draft(connection, draft_id)
            if draft is None:
                raise RuntimeError("Created coordinated draft could not be read back.")
            return draft

    def get_draft(self, draft_id: str) -> CoordinatedMergeDraft | None:
        """从本地历史库读取原始快照，不刷新远端状态。"""
        with closing(self._connect()) as connection, connection:
            connection.execute("BEGIN")
            return self._read_draft(connection, draft_id)

    def cancel_draft(self, draft_id: str) -> CoordinatedMergeDraft | None:
        """仅取消本机未执行草稿，重复取消不会追加重复事件。"""
        with self._transaction() as connection:
            draft = self._read_draft(connection, draft_id)
            if draft is None or draft.state == "cancelled":
                return draft
            if draft.state != "draft":
                raise RuntimeError("Only an unexecuted draft can be cancelled here.")
            timestamp = datetime.now(UTC).isoformat()
            connection.execute(
                "UPDATE coordinated_merge_drafts_v1 SET state='cancelled', updated_at=? "
                "WHERE draft_id=? AND state='draft'",
                (timestamp, draft_id),
            )
            connection.execute(
                "INSERT INTO coordinated_merge_draft_events_v1 (draft_id, action, occurred_at) "
                "VALUES (?, 'cancelled', ?)",
                (draft_id, timestamp),
            )
            return self._read_draft(connection, draft_id)

    @staticmethod
    def _read_draft(connection: sqlite3.Connection, draft_id: str) -> CoordinatedMergeDraft | None:
        table = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='coordinated_merge_drafts_v1'"
        ).fetchone()
        if table is None:
            return None
        row = connection.execute(
            "SELECT * FROM coordinated_merge_drafts_v1 WHERE draft_id=?", (draft_id,)
        ).fetchone()
        if row is None:
            return None
        preview_json = row["preview_json"]
        if hashlib.sha256(preview_json.encode("utf-8")).hexdigest() != row["preview_digest"]:
            raise RuntimeError("Stored coordinated draft failed its integrity check.")
        preview = json.loads(preview_json)
        if not isinstance(preview, dict) or preview.get("execution_ready") is not False:
            raise RuntimeError("Stored coordinated draft is not a valid non-executable preview.")
        event_rows = connection.execute(
            "SELECT action, occurred_at FROM coordinated_merge_draft_events_v1 "
            "WHERE draft_id=? ORDER BY event_id",
            (draft_id,),
        ).fetchall()
        actions = [event["action"] for event in event_rows]
        expected_actions = ["created", "cancelled"] if row["state"] == "cancelled" else ["created"]
        if actions != expected_actions:
            raise RuntimeError("Stored coordinated draft has an inconsistent event history.")
        return CoordinatedMergeDraft(
            draft_id=row["draft_id"],
            state=row["state"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            preview=preview,
            events=tuple(dict(event) for event in event_rows),
        )
