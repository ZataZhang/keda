"""Console SQLite loop memory scope 持久化实现。"""

from dataclasses import replace
from backend.core.shared.interfaces.loop_memory import (
    LoopMemoryEvent,
    LoopMemoryJob,
    LoopMemoryOccurrence,
    LoopMemoryRun,
    LoopMemoryScope,
    LoopMemoryView,
)


class LoopMemoryScopeStoreMixin:
    """提供 loop memory scope 存储操作。"""

    def ensure_loop_memory_scope(self, scope: LoopMemoryScope) -> LoopMemoryScope:
        """幂等创建 scope 和空 revision。"""
        with self._connection() as connection:
            connection.execute(
                """INSERT OR IGNORE INTO loop_memory_scopes (
                    repository_identity, scope_id, repo_id, loop_id, learning_enabled,
                    use_enabled, epoch, current_revision, last_outcome, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, 0, 0, NULL, ?, ?)""",
                (
                    scope.repository_identity,
                    scope.scope_id,
                    scope.repo_id,
                    scope.loop_id,
                    int(scope.learning_enabled),
                    int(scope.use_enabled),
                    scope.created_at,
                    scope.updated_at or scope.created_at,
                ),
            )
            connection.execute(
                """INSERT OR IGNORE INTO loop_memory_revisions (
                    repository_identity, scope_id, revision, epoch, summary, entries_json,
                    covered_event_cursor, source_coverage, last_outcome, created_at
                ) VALUES (?, ?, 0, 0, '', '[]', 0, 'incomplete', NULL, ?)""",
                (scope.repository_identity, scope.scope_id, scope.created_at),
            )
            row = connection.execute(
                "SELECT * FROM loop_memory_scopes WHERE repository_identity=? AND scope_id=?",
                (scope.repository_identity, scope.scope_id),
            ).fetchone()
        return self._memory_scope_from_row(row)

    def record_loop_memory_occurrence(self, occurrence: LoopMemoryOccurrence) -> None:
        """保存 loop Issue 到 scope 的稳定绑定。"""
        with self._connection() as connection:
            connection.execute(
                """INSERT OR IGNORE INTO loop_memory_occurrences (
                    occurrence_id, repo_id, issue_number, issue_url, loop_id, scope_id,
                    repository_identity, parameters_hash, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    occurrence.occurrence_id,
                    occurrence.repo_id,
                    occurrence.issue_number,
                    occurrence.issue_url,
                    occurrence.loop_id,
                    occurrence.scope_id,
                    occurrence.repository_identity,
                    occurrence.parameters_hash,
                    occurrence.created_at,
                ),
            )
            row = connection.execute(
                "SELECT scope_id, issue_url FROM loop_memory_occurrences "
                "WHERE repo_id=? AND issue_number=?",
                (occurrence.repo_id, occurrence.issue_number),
            ).fetchone()
            if row is None or row["scope_id"] != occurrence.scope_id:
                raise ValueError("Loop occurrence is already bound to another memory scope.")

    def find_loop_memory_occurrence(
        self, *, repo_id: str, issue_number: int
    ) -> LoopMemoryOccurrence | None:
        """按真实 Issue 身份读取 occurrence。"""
        with self._connection() as connection:
            row = connection.execute(
                "SELECT * FROM loop_memory_occurrences WHERE repo_id=? AND issue_number=?",
                (repo_id, issue_number),
            ).fetchone()
        return self._memory_occurrence_from_row(row) if row is not None else None

    def register_loop_memory_run(self, run: LoopMemoryRun) -> None:
        """预登记 run 并记录固定 revision 与 epoch。"""
        with self._connection() as connection:
            connection.execute(
                """INSERT OR IGNORE INTO loop_memory_runs (
                    run_id, repo_id, issue_number, issue_url, repository_identity, scope_id,
                    started_at, snapshot_revision, snapshot_epoch, snapshot_event_cursor
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    run.run_id,
                    run.repo_id,
                    run.issue_number,
                    run.issue_url,
                    run.repository_identity,
                    run.scope_id,
                    run.started_at,
                    run.snapshot_revision,
                    run.snapshot_epoch,
                    run.snapshot_event_cursor,
                ),
            )
            row = connection.execute(
                "SELECT repo_id, issue_number, issue_url, repository_identity, scope_id "
                "FROM loop_memory_runs WHERE run_id=?",
                (run.run_id,),
            ).fetchone()
            if row is None or (
                row["repo_id"],
                int(row["issue_number"]),
                row["issue_url"],
                row["repository_identity"],
                row["scope_id"],
            ) != (
                run.repo_id,
                run.issue_number,
                run.issue_url,
                run.repository_identity,
                run.scope_id,
            ):
                raise ValueError("Run ID is already registered to a different memory scope.")

    def get_loop_memory_run(self, run_id: str) -> LoopMemoryRun | None:
        """按 run id 读取真实预登记记录。"""
        with self._connection() as connection:
            row = connection.execute(
                "SELECT * FROM loop_memory_runs WHERE run_id=?", (run_id,)
            ).fetchone()
        if row is None:
            return None
        return LoopMemoryRun(
            run_id=str(row["run_id"]),
            repo_id=str(row["repo_id"]),
            issue_number=int(row["issue_number"]),
            issue_url=str(row["issue_url"]),
            repository_identity=str(row["repository_identity"]),
            scope_id=str(row["scope_id"]),
            started_at=str(row["started_at"]),
            snapshot_revision=int(row["snapshot_revision"]),
            snapshot_epoch=int(row["snapshot_epoch"]),
            snapshot_event_cursor=int(row["snapshot_event_cursor"]),
            outcome=row["outcome"],
        )

    def record_loop_memory_event(self, event: LoopMemoryEvent) -> int | None:
        """以来源与操作为幂等键记录事实。"""
        with self._connection() as connection:
            connection.execute(
                """INSERT OR IGNORE INTO loop_memory_events (
                    event_id, repository_identity, scope_id, source_run_id, source_event_id,
                    operation, event_kind, occurred_at, payload_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    event.event_id,
                    event.repository_identity,
                    event.scope_id,
                    event.source_run_id,
                    event.source_event_id,
                    event.operation,
                    event.event_kind,
                    event.occurred_at,
                    event.payload_json,
                ),
            )
            row = connection.execute(
                """SELECT event_cursor FROM loop_memory_events WHERE repository_identity=?
                   AND scope_id=? AND source_run_id=? AND source_event_id=? AND operation=?""",
                (
                    event.repository_identity,
                    event.scope_id,
                    event.source_run_id,
                    event.source_event_id,
                    event.operation,
                ),
            ).fetchone()
        return int(row["event_cursor"]) if row is not None else None

    def enqueue_loop_learning_job(self, job: LoopMemoryJob) -> bool:
        """幂等入队后台整理窗口。"""
        with self._connection() as connection:
            cursor = self._insert_learning_job(connection, job)
        return cursor.rowcount == 1

    def finish_loop_memory_run(
        self,
        *,
        run_id: str,
        outcome: str,
        event: LoopMemoryEvent,
        job: LoopMemoryJob | None,
    ) -> bool:
        """原子保存 run 终态来源并安排其后台整理。"""
        with self._connection() as connection:
            updated_run = connection.execute(
                "UPDATE loop_memory_runs SET outcome=?, finished_at=? WHERE run_id=?",
                (outcome, event.occurred_at, run_id),
            )
            if updated_run.rowcount != 1:
                return False
            connection.execute(
                """UPDATE loop_memory_scopes SET last_outcome=?, updated_at=?
                   WHERE repository_identity=? AND scope_id=?""",
                (outcome, event.occurred_at, event.repository_identity, event.scope_id),
            )
            connection.execute(
                """INSERT OR IGNORE INTO loop_memory_events (
                    event_id, repository_identity, scope_id, source_run_id, source_event_id,
                    operation, event_kind, occurred_at, payload_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    event.event_id,
                    event.repository_identity,
                    event.scope_id,
                    event.source_run_id,
                    event.source_event_id,
                    event.operation,
                    event.event_kind,
                    event.occurred_at,
                    event.payload_json,
                ),
            )
            cursor_row = connection.execute(
                """SELECT event_cursor FROM loop_memory_events WHERE repository_identity=?
                   AND scope_id=? AND source_run_id=? AND source_event_id=? AND operation=?""",
                (
                    event.repository_identity,
                    event.scope_id,
                    event.source_run_id,
                    event.source_event_id,
                    event.operation,
                ),
            ).fetchone()
            if cursor_row is None:
                return False
            if job is None:
                return True
            persisted_job = replace(job, source_cursor=int(cursor_row["event_cursor"]))
            insert_cursor = self._insert_learning_job(connection, persisted_job)
            if insert_cursor.rowcount == 1:
                return True
            existing_job = connection.execute(
                """SELECT 1 FROM loop_memory_jobs WHERE repository_identity=?
                   AND scope_id=? AND source_cursor=? AND operation='summarize'""",
                (
                    persisted_job.repository_identity,
                    persisted_job.scope_id,
                    persisted_job.source_cursor,
                ),
            ).fetchone()
        return existing_job is not None

    def get_loop_memory_view(
        self, *, repository_identity: str, scope_id: str, run_id: str | None = None
    ) -> LoopMemoryView | None:
        """读取当前或某次运行固定的摘要、来源与状态。"""
        with self._connection() as connection:
            scope_row = connection.execute(
                "SELECT * FROM loop_memory_scopes WHERE repository_identity=? AND scope_id=?",
                (repository_identity, scope_id),
            ).fetchone()
            if scope_row is None:
                return None
            selected_revision = int(scope_row["current_revision"])
            selected_event_cursor: int | None = None
            if run_id is not None:
                run_row = connection.execute(
                    """SELECT snapshot_revision, snapshot_event_cursor FROM loop_memory_runs WHERE run_id=?
                       AND repository_identity=? AND scope_id=?""",
                    (run_id, repository_identity, scope_id),
                ).fetchone()
                if run_row is None:
                    return None
                selected_revision = int(run_row["snapshot_revision"])
                selected_event_cursor = int(run_row["snapshot_event_cursor"])
            revision_row = connection.execute(
                """SELECT * FROM loop_memory_revisions WHERE repository_identity=?
                   AND scope_id=? AND revision=?""",
                (repository_identity, scope_id, selected_revision),
            ).fetchone()
            if revision_row is None:
                return None
            latest_event_cursor = int(
                connection.execute(
                    """SELECT COALESCE(MAX(event_cursor), 0) FROM loop_memory_events
                       WHERE repository_identity=? AND scope_id=?""",
                    (repository_identity, scope_id),
                ).fetchone()[0]
            )
            if selected_event_cursor is None:
                selected_event_cursor = latest_event_cursor
            event_rows = connection.execute(
                """SELECT * FROM loop_memory_events WHERE repository_identity=? AND scope_id=?
                   AND event_cursor>? AND event_cursor<=? ORDER BY event_cursor ASC LIMIT 21""",
                (
                    repository_identity,
                    scope_id,
                    int(revision_row["covered_event_cursor"]),
                    selected_event_cursor,
                ),
            ).fetchall()
            suppression_rows = connection.execute(
                """SELECT * FROM loop_memory_suppressions WHERE repository_identity=?
                   AND scope_id=? ORDER BY epoch, created_at""",
                (repository_identity, scope_id),
            ).fetchall()
            pending_count = int(
                connection.execute(
                    """SELECT COUNT(*) FROM loop_memory_jobs WHERE repository_identity=?
                       AND scope_id=? AND status IN ('pending', 'running')""",
                    (repository_identity, scope_id),
                ).fetchone()[0]
            )
            deferred_count = int(
                connection.execute(
                    """SELECT COUNT(*) FROM loop_memory_jobs WHERE repository_identity=?
                       AND scope_id=? AND status='deferred'""",
                    (repository_identity, scope_id),
                ).fetchone()[0]
            )
        has_older_events = len(event_rows) > 20
        selected_event_rows = event_rows[:20]
        return LoopMemoryView(
            scope=self._memory_scope_from_row(scope_row),
            revision=self._memory_revision_from_row(revision_row),
            latest_events=tuple(self._memory_event_from_row(row) for row in selected_event_rows),
            suppressions=tuple(self._memory_suppression_from_row(row) for row in suppression_rows),
            pending_count=pending_count,
            latest_event_cursor=selected_event_cursor,
            deferred_count=deferred_count,
            has_older_events=has_older_events,
        )

    def update_loop_memory_settings(
        self,
        *,
        repository_identity: str,
        scope_id: str,
        expected_revision: int,
        learning_enabled: bool | None,
        use_enabled: bool | None,
        updated_at: str,
    ) -> LoopMemoryScope | None:
        """使用 revision CAS 更新互相独立的学习/使用开关。"""
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                """SELECT * FROM loop_memory_scopes WHERE repository_identity=? AND scope_id=?""",
                (repository_identity, scope_id),
            ).fetchone()
            if row is None or int(row["current_revision"]) != expected_revision:
                return None
            new_learning = (
                bool(row["learning_enabled"]) if learning_enabled is None else learning_enabled
            )
            new_usage = bool(row["use_enabled"]) if use_enabled is None else use_enabled
            changed = int(new_learning) != int(row["learning_enabled"]) or int(new_usage) != int(
                row["use_enabled"]
            )
            new_epoch = int(row["epoch"]) + int(changed)
            current_revision = int(row["current_revision"])
            next_revision = current_revision + int(changed)
            if changed:
                revision_row = connection.execute(
                    """SELECT * FROM loop_memory_revisions WHERE repository_identity=?
                       AND scope_id=? AND revision=?""",
                    (repository_identity, scope_id, current_revision),
                ).fetchone()
                if revision_row is None:
                    return None
                connection.execute(
                    """INSERT INTO loop_memory_revisions (
                        repository_identity, scope_id, revision, epoch, summary, entries_json,
                        covered_event_cursor, source_coverage, last_outcome, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        repository_identity,
                        scope_id,
                        next_revision,
                        new_epoch,
                        revision_row["summary"],
                        revision_row["entries_json"],
                        revision_row["covered_event_cursor"],
                        revision_row["source_coverage"],
                        revision_row["last_outcome"],
                        updated_at,
                    ),
                )
            connection.execute(
                """UPDATE loop_memory_scopes SET learning_enabled=?, use_enabled=?, epoch=?,
                   current_revision=?, updated_at=? WHERE repository_identity=? AND scope_id=?
                   AND current_revision=?""",
                (
                    int(new_learning),
                    int(new_usage),
                    new_epoch,
                    next_revision,
                    updated_at,
                    repository_identity,
                    scope_id,
                    expected_revision,
                ),
            )
            if not new_learning:
                connection.execute(
                    """UPDATE loop_memory_jobs SET status='deferred', lease_token=NULL,
                       lease_until=NULL, last_error='Learning is paused.', updated_at=?
                       WHERE repository_identity=? AND scope_id=? AND status IN ('pending','running')""",
                    (updated_at, repository_identity, scope_id),
                )
            elif changed and new_learning:
                connection.execute(
                    """UPDATE loop_memory_jobs SET status='pending', lease_token=NULL,
                       lease_until=NULL, next_attempt_at=NULL, last_error=NULL, updated_at=?
                       WHERE repository_identity=? AND scope_id=? AND status='deferred'
                       AND last_error='Learning is paused.'""",
                    (updated_at, repository_identity, scope_id),
                )
            updated = connection.execute(
                "SELECT * FROM loop_memory_scopes WHERE repository_identity=? AND scope_id=?",
                (repository_identity, scope_id),
            ).fetchone()
        return self._memory_scope_from_row(updated)
