"""Console SQLite loop memory revision 持久化实现。"""

import json
from dataclasses import replace
from backend.core.shared.interfaces.loop_memory import (
    LoopMemoryJob,
    LoopMemoryRevision,
    LoopMemorySuppression,
)


class LoopMemoryRevisionStoreMixin:
    """提供 loop memory revision 存储操作。"""

    def compare_and_swap_loop_memory_revision(
        self,
        *,
        repository_identity: str,
        scope_id: str,
        expected_revision: int,
        expected_epoch: int,
        revision: LoopMemoryRevision,
        suppressions: tuple[LoopMemorySuppression, ...] = (),
        job: LoopMemoryJob | None = None,
        lease_token: str | None = None,
    ) -> bool:
        """校验 revision、epoch、lease 后原子提交新版本。"""
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            scope_row = connection.execute(
                """SELECT current_revision, epoch, learning_enabled FROM loop_memory_scopes
                   WHERE repository_identity=? AND scope_id=?""",
                (repository_identity, scope_id),
            ).fetchone()
            if scope_row is None:
                return False
            if (
                int(scope_row["current_revision"]) != expected_revision
                or int(scope_row["epoch"]) != expected_epoch
            ):
                if job is not None:
                    lease_row = connection.execute(
                        "SELECT status, lease_token FROM loop_memory_jobs WHERE job_id=?",
                        (job.job_id,),
                    ).fetchone()
                    if (
                        lease_row is not None
                        and lease_row["status"] == "running"
                        and lease_row["lease_token"] == lease_token
                    ):
                        next_status = (
                            "pending" if bool(scope_row["learning_enabled"]) else "deferred"
                        )
                        connection.execute(
                            """UPDATE loop_memory_jobs SET status=?, expected_revision=?,
                               expected_epoch=?, lease_token=NULL, lease_until=NULL,
                               next_attempt_at=NULL, last_error=?, updated_at=?
                               WHERE job_id=? AND lease_token=?""",
                            (
                                next_status,
                                int(scope_row["current_revision"]),
                                int(scope_row["epoch"]),
                                "Memory changed while this worker was learning; source reloaded.",
                                revision.created_at,
                                job.job_id,
                                lease_token,
                            ),
                        )
                return False
            if job is not None:
                lease_row = connection.execute(
                    """SELECT lease_token, status FROM loop_memory_jobs WHERE job_id=?""",
                    (job.job_id,),
                ).fetchone()
                if (
                    lease_row is None
                    or lease_row["status"] != "running"
                    or lease_row["lease_token"] != lease_token
                    or not bool(scope_row["learning_enabled"])
                ):
                    return False
                current_revision_row = connection.execute(
                    """SELECT summary, entries_json, covered_event_cursor, source_coverage,
                              last_outcome
                       FROM loop_memory_revisions WHERE repository_identity=? AND scope_id=?
                         AND revision=?""",
                    (repository_identity, scope_id, expected_revision),
                ).fetchone()
                if current_revision_row is None:
                    return False
                no_memory_change = (
                    revision.summary == current_revision_row["summary"]
                    and self._entries_to_json(revision.entries)
                    == current_revision_row["entries_json"]
                    and revision.covered_event_cursor
                    <= int(current_revision_row["covered_event_cursor"])
                    and revision.source_coverage == current_revision_row["source_coverage"]
                    and revision.last_outcome == current_revision_row["last_outcome"]
                )
                if no_memory_change:
                    connection.execute(
                        """UPDATE loop_memory_jobs SET status='done', lease_token=NULL,
                           lease_until=NULL, last_error=NULL, agent=?, duration_seconds=?,
                           cost_usd=?, updated_at=? WHERE job_id=? AND lease_token=?""",
                        (
                            job.agent,
                            job.duration_seconds,
                            job.cost_usd,
                            revision.created_at,
                            job.job_id,
                            lease_token,
                        ),
                    )
                    return True
            next_epoch = expected_epoch + (1 if suppressions else 0)
            next_revision = expected_revision + 1
            persisted_revision = replace(
                revision,
                revision=next_revision,
                epoch=next_epoch,
            )
            connection.execute(
                """INSERT INTO loop_memory_revisions (
                    repository_identity, scope_id, revision, epoch, summary, entries_json,
                    covered_event_cursor, source_coverage, last_outcome, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    repository_identity,
                    scope_id,
                    next_revision,
                    next_epoch,
                    persisted_revision.summary,
                    self._entries_to_json(persisted_revision.entries),
                    persisted_revision.covered_event_cursor,
                    persisted_revision.source_coverage,
                    persisted_revision.last_outcome,
                    persisted_revision.created_at,
                ),
            )
            for suppression in suppressions:
                connection.execute(
                    """INSERT INTO loop_memory_suppressions (
                        suppression_id, repository_identity, scope_id, deleted_entry_id,
                        entry_summary, source_event_ids_json, epoch, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        suppression.suppression_id,
                        repository_identity,
                        scope_id,
                        suppression.deleted_entry_id,
                        suppression.entry_summary,
                        json.dumps(suppression.source_event_ids, ensure_ascii=False),
                        next_epoch,
                        suppression.created_at,
                    ),
                )
            connection.execute(
                """UPDATE loop_memory_scopes SET current_revision=?, epoch=?,
                   last_outcome=?, updated_at=? WHERE repository_identity=? AND scope_id=?""",
                (
                    next_revision,
                    next_epoch,
                    persisted_revision.last_outcome,
                    persisted_revision.created_at,
                    repository_identity,
                    scope_id,
                ),
            )
            if job is not None:
                connection.execute(
                    """UPDATE loop_memory_jobs SET status='done', lease_token=NULL,
                       lease_until=NULL, last_error=NULL, agent=?, duration_seconds=?,
                       cost_usd=?, updated_at=? WHERE job_id=? AND lease_token=?""",
                    (
                        job.agent,
                        job.duration_seconds,
                        job.cost_usd,
                        persisted_revision.created_at,
                        job.job_id,
                        lease_token,
                    ),
                )
        return True
