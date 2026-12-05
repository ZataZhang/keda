"""Console SQLite 中的 loop 记忆 schema 与持久化组合入口。"""

from backend.infrastructure.persistence.console_store_memory_jobs import LoopMemoryJobStoreMixin
from backend.infrastructure.persistence.console_store_memory_revision import (
    LoopMemoryRevisionStoreMixin,
)
from backend.infrastructure.persistence.console_store_memory_rows import LoopMemoryRowMappingMixin
from backend.infrastructure.persistence.console_store_memory_scope import LoopMemoryScopeStoreMixin


CREATE_LOOP_MEMORY_SCOPES = """
-- loop scope 的 canonical 开关与当前 revision。
CREATE TABLE IF NOT EXISTS loop_memory_scopes (
    repository_identity TEXT NOT NULL,
    scope_id TEXT NOT NULL,
    repo_id TEXT NOT NULL,
    loop_id TEXT NOT NULL,
    learning_enabled INTEGER NOT NULL DEFAULT 1,
    use_enabled INTEGER NOT NULL DEFAULT 1,
    epoch INTEGER NOT NULL DEFAULT 0,
    current_revision INTEGER NOT NULL DEFAULT 0,
    last_outcome TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (repository_identity, scope_id)
)
"""

CREATE_LOOP_MEMORY_REVISIONS = """
-- 不可变的 loop 记忆 canonical 快照。
CREATE TABLE IF NOT EXISTS loop_memory_revisions (
    repository_identity TEXT NOT NULL,
    scope_id TEXT NOT NULL,
    revision INTEGER NOT NULL,
    epoch INTEGER NOT NULL,
    summary TEXT NOT NULL,
    entries_json TEXT NOT NULL,
    covered_event_cursor INTEGER NOT NULL DEFAULT 0,
    source_coverage TEXT NOT NULL DEFAULT 'incomplete',
    last_outcome TEXT,
    created_at TEXT NOT NULL,
    PRIMARY KEY (repository_identity, scope_id, revision)
)
"""

CREATE_LOOP_MEMORY_EVENTS = """
-- 幂等来源事件账本；游标用于阻止重复回放。
CREATE TABLE IF NOT EXISTS loop_memory_events (
    event_cursor INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id TEXT NOT NULL,
    repository_identity TEXT NOT NULL,
    scope_id TEXT NOT NULL,
    source_run_id TEXT NOT NULL,
    source_event_id TEXT NOT NULL,
    operation TEXT NOT NULL,
    event_kind TEXT NOT NULL,
    occurred_at TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    UNIQUE (repository_identity, scope_id, source_run_id, source_event_id, operation)
)
"""

CREATE_LOOP_MEMORY_JOBS = """
-- 持久 worker 队列，保存 lease 与重试状态。
CREATE TABLE IF NOT EXISTS loop_memory_jobs (
    job_id TEXT PRIMARY KEY,
    repository_identity TEXT NOT NULL,
    repo_id TEXT NOT NULL,
    scope_id TEXT NOT NULL,
    source_run_id TEXT NOT NULL,
    source_cursor INTEGER NOT NULL,
    operation TEXT NOT NULL,
    expected_revision INTEGER NOT NULL,
    expected_epoch INTEGER NOT NULL,
    status TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    max_attempts INTEGER NOT NULL DEFAULT 2,
    lease_token TEXT,
    lease_until TEXT,
    next_attempt_at TEXT,
    last_error TEXT,
    agent TEXT,
    duration_seconds REAL,
    cost_usd REAL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (repository_identity, scope_id, source_cursor, operation)
)
"""

CREATE_LOOP_MEMORY_SUPPRESSIONS = """
-- 结构化 tombstone 阻止已删除条目被重新学习。
CREATE TABLE IF NOT EXISTS loop_memory_suppressions (
    suppression_id TEXT PRIMARY KEY,
    repository_identity TEXT NOT NULL,
    scope_id TEXT NOT NULL,
    deleted_entry_id TEXT NOT NULL,
    entry_summary TEXT NOT NULL,
    source_event_ids_json TEXT NOT NULL,
    epoch INTEGER NOT NULL,
    created_at TEXT NOT NULL
)
"""

CREATE_LOOP_MEMORY_RUNS = """
-- 活动 run 预登记与不可变上下文快照。
CREATE TABLE IF NOT EXISTS loop_memory_runs (
    run_id TEXT PRIMARY KEY,
    repo_id TEXT NOT NULL,
    issue_number INTEGER NOT NULL,
    issue_url TEXT NOT NULL,
    repository_identity TEXT NOT NULL,
    scope_id TEXT NOT NULL,
    started_at TEXT NOT NULL,
    snapshot_revision INTEGER NOT NULL,
    snapshot_epoch INTEGER NOT NULL,
    snapshot_event_cursor INTEGER NOT NULL DEFAULT 0,
    outcome TEXT,
    finished_at TEXT
)
"""

CREATE_LOOP_MEMORY_OCCURRENCES = """
-- 精确记录 loop 创建的 Issue 绑定；标签不用于身份判断。
CREATE TABLE IF NOT EXISTS loop_memory_occurrences (
    occurrence_id TEXT PRIMARY KEY,
    repo_id TEXT NOT NULL,
    issue_number INTEGER NOT NULL,
    issue_url TEXT NOT NULL,
    loop_id TEXT NOT NULL,
    scope_id TEXT NOT NULL,
    repository_identity TEXT NOT NULL,
    parameters_hash TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE (repo_id, issue_number),
    UNIQUE (repo_id, issue_url)
)
"""

CREATE_LOOP_MEMORY_INDEXES = (
    "CREATE INDEX IF NOT EXISTS idx_loop_memory_jobs_due "
    "ON loop_memory_jobs (status, next_attempt_at, lease_until, created_at)",
    "CREATE INDEX IF NOT EXISTS idx_loop_memory_events_scope "
    "ON loop_memory_events (repository_identity, scope_id, event_cursor)",
    "CREATE INDEX IF NOT EXISTS idx_loop_memory_runs_scope "
    "ON loop_memory_runs (repository_identity, scope_id, started_at)",
)


class LoopMemoryStoreMixin(
    LoopMemoryScopeStoreMixin,
    LoopMemoryRevisionStoreMixin,
    LoopMemoryJobStoreMixin,
    LoopMemoryRowMappingMixin,
):
    """为 ``SqliteConsoleStore`` 组合 loop memory 持久化端口。"""


__all__ = [
    "CREATE_LOOP_MEMORY_EVENTS",
    "CREATE_LOOP_MEMORY_INDEXES",
    "CREATE_LOOP_MEMORY_JOBS",
    "CREATE_LOOP_MEMORY_OCCURRENCES",
    "CREATE_LOOP_MEMORY_REVISIONS",
    "CREATE_LOOP_MEMORY_RUNS",
    "CREATE_LOOP_MEMORY_SCOPES",
    "CREATE_LOOP_MEMORY_SUPPRESSIONS",
    "LoopMemoryStoreMixin",
]
