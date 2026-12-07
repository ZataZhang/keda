"""Console SQLite loop memory jobs 持久化实现。"""

import sqlite3
from dataclasses import replace
from typing import Any
from backend.core.shared.interfaces.loop_memory import (
    LoopMemoryJob,
    LoopMemoryRevision,
)


class LoopMemoryJobStoreMixin:
    """提供 loop memory jobs 存储操作。"""

    def claim_loop_learning_job(
        self,
        *,
        now: str,
        lease_token: str,
        lease_until: str,
        repo_id: str | None = None,
        repo_ids: tuple[str, ...] | None = None,
        retry_deferred: bool = False,
    ) -> LoopMemoryJob | None:
        """在短事务里领取一项可执行工作并回收过期 lease。"""
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            query = """SELECT job.* FROM loop_memory_jobs job
                       JOIN loop_memory_scopes scope
                       ON scope.repository_identity=job.repository_identity
                       AND scope.scope_id=job.scope_id
                       JOIN loop_memory_runs run ON run.run_id=job.source_run_id
                       WHERE scope.learning_enabled=1
                       AND run.outcome IS NOT NULL
                       AND ((job.status='pending' AND
                            (job.next_attempt_at IS NULL OR job.next_attempt_at<=?))
                         OR (job.status='running' AND job.lease_until<=?)"""
            if retry_deferred:
                query += " OR job.status='deferred'"
            query += ")"
            parameters: list[Any] = [now, now]
            if repo_ids is not None:
                if not repo_ids:
                    return None
                placeholders = ",".join("?" for _ in repo_ids)
                query += f" AND job.repo_id IN ({placeholders})"
                parameters.extend(repo_ids)
            if repo_id is not None:
                query += " AND job.repo_id=?"
                parameters.append(repo_id)
            query += " ORDER BY job.created_at, job.job_id LIMIT 1"
            row = connection.execute(query, parameters).fetchone()
            if row is None:
                return None
            claimable = "status='pending' OR lease_until<=?"
            if retry_deferred:
                claimable += " OR status='deferred'"
            updated = connection.execute(
                f"""UPDATE loop_memory_jobs SET status='running', lease_token=?, lease_until=?,
                   updated_at=? WHERE job_id=? AND ({claimable})""",
                (lease_token, lease_until, now, row["job_id"], now),
            )
            if updated.rowcount != 1:
                return None
            claimed_row = connection.execute(
                "SELECT * FROM loop_memory_jobs WHERE job_id=?", (row["job_id"],)
            ).fetchone()
        return self._memory_job_from_row(claimed_row)

    def complete_loop_learning_job(
        self,
        *,
        job: LoopMemoryJob,
        lease_token: str,
        revision: LoopMemoryRevision,
        finished_at: str,
        agent: str,
        duration_seconds: float,
        cost_usd: float | None,
    ) -> bool:
        """校验当前 job lease 后提交 worker revision。"""
        return self.compare_and_swap_loop_memory_revision(
            repository_identity=job.repository_identity,
            scope_id=job.scope_id,
            expected_revision=job.expected_revision,
            expected_epoch=job.expected_epoch,
            revision=replace(
                revision,
                created_at=finished_at,
                source_coverage=revision.source_coverage,
            ),
            job=replace(
                job,
                agent=agent,
                duration_seconds=duration_seconds,
                cost_usd=cost_usd,
            ),
            lease_token=lease_token,
        )

    def fail_loop_learning_job(
        self,
        *,
        job: LoopMemoryJob,
        lease_token: str,
        error: str,
        next_attempt_at: str,
        agent: str | None,
        duration_seconds: float | None,
        cost_usd: float | None,
    ) -> str:
        """记录失败尝试；达到上限后转为 deferred。"""
        with self._connection() as connection:
            row = connection.execute(
                """SELECT attempts, max_attempts, lease_token FROM loop_memory_jobs
                   WHERE job_id=? AND status='running'""",
                (job.job_id,),
            ).fetchone()
            if row is None or row["lease_token"] != lease_token:
                return "stale"
            attempts = int(row["attempts"]) + 1
            status = "pending" if attempts < int(row["max_attempts"]) else "deferred"
            connection.execute(
                """UPDATE loop_memory_jobs SET status=?, attempts=?, lease_token=NULL,
                   lease_until=NULL, next_attempt_at=?, last_error=?, agent=?, duration_seconds=?,
                   cost_usd=?, updated_at=? WHERE job_id=? AND lease_token=?""",
                (
                    status,
                    attempts,
                    next_attempt_at if status == "pending" else None,
                    error,
                    agent,
                    duration_seconds,
                    cost_usd,
                    next_attempt_at,
                    job.job_id,
                    lease_token,
                ),
            )
        return status

    def defer_loop_learning_job(
        self,
        *,
        job: LoopMemoryJob,
        lease_token: str,
        reason: str,
        updated_at: str,
    ) -> bool:
        """记录 deferred 状态并释放属于当前 worker 的 lease。"""
        with self._connection() as connection:
            cursor = connection.execute(
                """UPDATE loop_memory_jobs SET status='deferred', lease_token=NULL,
                   lease_until=NULL, last_error=?, updated_at=?
                   WHERE job_id=? AND status='running' AND lease_token=?""",
                (reason, updated_at, job.job_id, lease_token),
            )
        return cursor.rowcount == 1

    @staticmethod
    def _insert_learning_job(connection: sqlite3.Connection, job: LoopMemoryJob) -> sqlite3.Cursor:
        """将 job 序列化写入调用方事务。"""
        return connection.execute(
            """INSERT OR IGNORE INTO loop_memory_jobs (
                job_id, repository_identity, repo_id, scope_id, source_run_id, source_cursor,
                operation, expected_revision, expected_epoch, status, attempts, max_attempts,
                lease_token, lease_until, next_attempt_at, last_error, agent, duration_seconds,
                cost_usd, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                job.job_id,
                job.repository_identity,
                job.repo_id,
                job.scope_id,
                job.source_run_id,
                job.source_cursor,
                "summarize",
                job.expected_revision,
                job.expected_epoch,
                job.status,
                job.attempts,
                job.max_attempts,
                job.lease_token,
                job.lease_until,
                job.next_attempt_at,
                job.last_error,
                job.agent,
                job.duration_seconds,
                job.cost_usd,
                job.created_at,
                job.updated_at or job.created_at,
            ),
        )
