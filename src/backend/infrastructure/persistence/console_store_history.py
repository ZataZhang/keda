"""管理终端运行历史的 SQLite 读模型与查询适配。"""

from __future__ import annotations

import json
import logging
import sqlite3
from dataclasses import dataclass

from backend.infrastructure.persistence.console_store_lifecycle import (
    PrdLifecycleEventRecord,
    lifecycle_event_from_row,
)

_logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class RunRecord:
    """一次 Issue 处理的运行结果与身份快照（与 core 同构）。"""

    repo_id: str
    repo_path: str
    issue_number: int
    trigger: str
    agent: str
    outcome: str
    error_summary: str | None
    started_at: str
    finished_at: str
    duration_seconds: float
    issue_title: str | None = None
    issue_url: str | None = None
    record_id: int | None = None
    invocation_run_id: str | None = None


@dataclass(frozen=True)
class AttemptRecord:
    """一次 agent execution attempt 的本地记录（与 core 同构）。"""

    repo_id: str
    issue_number: int
    agent: str
    attempt_number: int
    failure_type: str
    recovered: bool
    detail: str
    started_at: str
    finished_at: str
    duration_seconds: float
    preset: str | None = None
    model: str | None = None
    failure_phase: str | None = None
    phase_durations: tuple[tuple[str, float], ...] = ()


@dataclass(frozen=True)
class AuditEntry:
    """一次管理终端写操作的审计条目（与 core 同构）。"""

    occurred_at: str
    actor: str
    action: str
    repo_id: str | None
    issue_number: int | None
    params_json: str
    result: str
    detail: str | None


@dataclass(frozen=True)
class DailyRunTrendEntry:
    """运行历史按天聚合的一个数据点。"""

    day: str
    completed: int
    failed: int
    blocked: int
    average_duration_seconds: float | None


@dataclass(frozen=True)
class FailureAttemptRecord:
    """失败诊断所需的执行器、尝试状态与错误摘要。"""

    agent: str
    failure_type: str
    detail: str


@dataclass(frozen=True)
class PerformanceAttemptRecord:
    """供 Agent 表现汇总使用的最小 attempt 行。"""

    repo_id: str
    agent: str
    failure_type: str
    duration_seconds: float
    preset: str | None
    model: str | None


@dataclass(frozen=True)
class PerformanceRunRecord:
    """供整项任务耗时汇总使用的最小 run 行。"""

    repo_id: str
    outcome: str
    duration_seconds: float


@dataclass(frozen=True)
class AgentPerformanceRecords:
    """一次窗口查询返回的 attempt 与 run 投影。"""

    attempts: tuple[PerformanceAttemptRecord, ...]
    runs: tuple[PerformanceRunRecord, ...]


_RUN_RECORD_COLUMNS = (
    "id, repo_id, repo_path, issue_number, trigger, agent, outcome, "
    "error_summary, started_at, finished_at, duration_seconds, issue_title, issue_url, "
    "invocation_run_id"
)


def _run_record_from_row(record_row: sqlite3.Row) -> RunRecord:
    """把 SQLite 运行记录行转换为接口模型。"""
    return RunRecord(
        repo_id=record_row["repo_id"],
        repo_path=record_row["repo_path"],
        issue_number=int(record_row["issue_number"]),
        trigger=record_row["trigger"],
        agent=record_row["agent"],
        outcome=record_row["outcome"],
        error_summary=record_row["error_summary"],
        started_at=record_row["started_at"],
        finished_at=record_row["finished_at"],
        duration_seconds=float(record_row["duration_seconds"]),
        issue_title=record_row["issue_title"],
        issue_url=record_row["issue_url"],
        record_id=int(record_row["id"]),
        invocation_run_id=record_row["invocation_run_id"],
    )


class RunHistoryReadMixin:
    """为 SQLite console store 提供只读运行历史查询。"""

    def list_failure_diagnostic_records(
        self, *, repo_id: str | None, started_from: str | None, started_before: str | None
    ) -> tuple[list[RunRecord], list[FailureAttemptRecord]]:
        """在同一个 SQLite 快照中读取两类统计记录。

        Args:
            repo_id: 仓库过滤；None 表示所有仓库。
            started_from: 包含的 UTC 起始时刻；None 表示无下界。
            started_before: 不包含的 UTC 截止时刻；None 表示无上界。

        Returns:
            匹配窗口的运行与尝试记录。
        """
        filters: list[str] = []
        query_params: list[str] = []
        if repo_id is not None:
            filters.append("repo_id = ?")
            query_params.append(repo_id)
        # 账本时刻均为 UTC。统一旧 ISO 格式的分隔符与秒精度，避免 SQLite
        # 日期函数把午夜前的亚秒记录舍入到下一天。
        started_at = "substr(replace(started_at, 'T', ' '), 1, 19)"
        if started_from is not None:
            filters.append(f"{started_at} >= ?")
            query_params.append(started_from.replace("T", " ")[:19])
        if started_before is not None:
            filters.append(f"{started_at} < ?")
            query_params.append(started_before.replace("T", " ")[:19])
        where_clause = " WHERE " + " AND ".join(filters) if filters else ""
        with self._connection() as connection:
            connection.execute("BEGIN")
            table_names = {
                row["name"]
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                    " AND name IN ('run_records', 'attempt_records')"
                )
            }
            if "run_records" in table_names:
                run_rows = connection.execute(
                    "SELECT id, repo_id, repo_path, issue_number, trigger, agent, outcome, "
                    "error_summary, started_at, finished_at, duration_seconds, "
                    "NULL AS issue_title, NULL AS issue_url, NULL AS invocation_run_id "
                    f"FROM run_records{where_clause}",
                    query_params,
                ).fetchall()
            else:
                run_rows = []
            if "attempt_records" in table_names:
                attempt_rows = connection.execute(
                    f"SELECT agent, failure_type, detail FROM attempt_records{where_clause}",
                    query_params,
                ).fetchall()
            else:
                attempt_rows = []
        return (
            [_run_record_from_row(run_row) for run_row in run_rows],
            [FailureAttemptRecord(**dict(attempt_row)) for attempt_row in attempt_rows],
        )

    def get_latest_lifecycle_terminal(
        self, *, repo_id: str, issue_number: int
    ) -> PrdLifecycleEventRecord | None:
        """跨生命周期 run 查询 Issue 最近一次终态。

        Args:
            repo_id: 目标仓库标识。
            issue_number: 目标 Issue 编号。

        Returns:
            最近终态事件；后续已解阻、无记录或能力不可用时返回 None。
        """
        with self._connection() as connection:
            event_row = connection.execute(
                "SELECT event.* FROM prd_lifecycle_runs AS run "
                "JOIN prd_lifecycle_events AS event ON event.run_id = run.run_id "
                "WHERE run.repo_id = ? AND run.issue_number = ? "
                "AND event.event_type IN "
                "('merged', 'archived', 'failed', 'blocked', 'deferred', 'unblocked') "
                "ORDER BY event.occurred_at DESC, event.id DESC LIMIT 1",
                (repo_id, issue_number),
            ).fetchone()
        if event_row is None or event_row["event_type"] == "unblocked":
            return None
        return lifecycle_event_from_row(event_row)

    def list_recent_runs(self, *, repo_id: str | None = None, limit: int = 100) -> list[RunRecord]:
        """倒序列出最近的运行记录。"""
        query = f"SELECT {_RUN_RECORD_COLUMNS} FROM run_records"
        query_params: list[object] = []
        if repo_id is not None:
            query += " WHERE repo_id = ?"
            query_params.append(repo_id)
        query += " ORDER BY id DESC LIMIT ?"
        query_params.append(limit)
        with self._connection() as connection:
            record_rows = connection.execute(query, query_params).fetchall()
        return [_run_record_from_row(record_row) for record_row in record_rows]

    def list_runs_in_window(
        self,
        *,
        repo_id: str | None,
        since_started_at: str,
        before_started_at: str,
        limit: int = 10000,
    ) -> list[RunRecord]:
        """按开始时间读取指定 UTC 半开区间内的运行记录。

        Args:
            repo_id: 仓库过滤；``None`` 表示全部仓库。
            since_started_at: 包含的 ISO-8601 UTC 下界。
            before_started_at: 不包含的 ISO-8601 UTC 上界。
            limit: 最多返回的运行条数。

        Returns:
            按开始时间倒序排列的运行记录。
        """
        query = (
            f"SELECT {_RUN_RECORD_COLUMNS} "
            "FROM run_records WHERE started_at >= ? AND started_at < ?"
        )
        query_params: list[object] = [since_started_at, before_started_at]
        if repo_id is not None:
            query += " AND repo_id = ?"
            query_params.append(repo_id)
        query += " ORDER BY started_at DESC, id DESC LIMIT ?"
        query_params.append(max(1, limit))
        with self._connection() as connection:
            record_rows = connection.execute(query, query_params).fetchall()
        return [_run_record_from_row(record_row) for record_row in record_rows]

    def list_runs_overlapping_window_start(
        self, *, repo_id: str | None, start_at: str
    ) -> list[RunRecord]:
        """读取窗口开始前启动且在窗口内仍存续的执行。"""
        query = (
            f"SELECT {_RUN_RECORD_COLUMNS} "
            "FROM run_records WHERE started_at < ? AND (finished_at IS NULL OR finished_at >= ?)"
        )
        query_params: list[object] = [start_at, start_at]
        if repo_id is not None:
            query += " AND repo_id = ?"
            query_params.append(repo_id)
        with self._connection() as connection:
            record_rows = connection.execute(query, query_params).fetchall()
        return [_run_record_from_row(record_row) for record_row in record_rows]

    def list_recent_runs_by_issue(
        self, *, repo_id: str, since_started_at: str, limit: int = 100
    ) -> list[RunRecord]:
        """按起始时间筛选，并为每个 Issue 返回最新写入的一条运行记录。"""
        query = (
            "SELECT recent_run.* "
            "FROM run_records AS recent_run "
            "JOIN ("
            "SELECT MAX(id) AS latest_id FROM run_records "
            "WHERE repo_id = ? AND started_at >= ? "
            "GROUP BY issue_number ORDER BY latest_id DESC LIMIT ?"
            ") AS latest_issue_run ON latest_issue_run.latest_id = recent_run.id "
            "ORDER BY recent_run.id DESC"
        )
        with self._connection() as connection:
            record_rows = connection.execute(query, (repo_id, since_started_at, limit)).fetchall()
        return [_run_record_from_row(record_row) for record_row in record_rows]

    def list_issue_attempts(
        self, *, repo_id: str, issue_number: int, limit: int = 100
    ) -> list[AttemptRecord]:
        """按时间正序列出某个 Issue 的 attempt 记录；失败时降级为空列表。"""
        try:
            with self._connection() as connection:
                attempt_rows = connection.execute(
                    "SELECT repo_id, issue_number, agent, attempt_number, failure_type, "
                    "recovered, detail, started_at, finished_at, duration_seconds, "
                    "preset, model, failure_phase, phase_durations_json "
                    "FROM attempt_records WHERE repo_id = ? AND issue_number = ? "
                    "ORDER BY id DESC LIMIT ?",
                    (repo_id, issue_number, limit),
                ).fetchall()
        except Exception as exc:  # noqa: BLE001 - 旁路历史读取失败不阻断 runner。
            _logger.warning("Failed to list attempt records from %s: %s", self._db_path, exc)
            return []
        issue_attempts: list[AttemptRecord] = []
        for attempt_row in reversed(attempt_rows):
            try:
                phase_duration_payload = json.loads(attempt_row["phase_durations_json"] or "[]")
            except (json.JSONDecodeError, TypeError):
                phase_duration_payload = []
            phase_durations = (
                tuple(
                    (phase_entry["name"], float(phase_entry["seconds"]))
                    for phase_entry in phase_duration_payload
                    if isinstance(phase_entry, dict)
                    and isinstance(phase_entry.get("name"), str)
                    and phase_entry["name"]
                    and isinstance(phase_entry.get("seconds"), int | float)
                    and not isinstance(phase_entry["seconds"], bool)
                )
                if isinstance(phase_duration_payload, list)
                else ()
            )
            issue_attempts.append(
                AttemptRecord(
                    repo_id=attempt_row["repo_id"],
                    issue_number=int(attempt_row["issue_number"]),
                    agent=attempt_row["agent"],
                    attempt_number=int(attempt_row["attempt_number"]),
                    failure_type=attempt_row["failure_type"],
                    recovered=bool(attempt_row["recovered"]),
                    detail=attempt_row["detail"],
                    started_at=attempt_row["started_at"],
                    finished_at=attempt_row["finished_at"],
                    duration_seconds=float(attempt_row["duration_seconds"]),
                    preset=attempt_row["preset"],
                    model=attempt_row["model"],
                    failure_phase=attempt_row["failure_phase"],
                    phase_durations=phase_durations,
                )
            )
        return issue_attempts

    def list_recent_audits(self, *, limit: int = 100) -> list[AuditEntry]:
        """倒序列出最近的审计条目。"""
        with self._connection() as connection:
            audit_rows = connection.execute(
                "SELECT occurred_at, actor, action, repo_id, issue_number, "
                "params_json, result, detail "
                "FROM audit_logs ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [
            AuditEntry(
                occurred_at=audit_row["occurred_at"],
                actor=audit_row["actor"],
                action=audit_row["action"],
                repo_id=audit_row["repo_id"],
                issue_number=(
                    int(audit_row["issue_number"])
                    if audit_row["issue_number"] is not None
                    else None
                ),
                params_json=audit_row["params_json"],
                result=audit_row["result"],
                detail=audit_row["detail"],
            )
            for audit_row in audit_rows
        ]

    def daily_run_trend(self, *, repo_id: str | None, days: int) -> list[DailyRunTrendEntry]:
        """按天聚合最近 ``days`` 天的运行结果。"""
        query = (
            "SELECT date(started_at) AS day, "
            "SUM(CASE WHEN outcome = 'completed' THEN 1 ELSE 0 END) AS completed, "
            "SUM(CASE WHEN outcome = 'failed' THEN 1 ELSE 0 END) AS failed, "
            "SUM(CASE WHEN outcome = 'blocked' THEN 1 ELSE 0 END) AS blocked, "
            "AVG(duration_seconds) AS average_duration_seconds "
            "FROM run_records "
            "WHERE date(started_at) >= date('now', ?)"
        )
        query_params: list[object] = [f"-{max(days, 1)} days"]
        if repo_id is not None:
            query += " AND repo_id = ?"
            query_params.append(repo_id)
        query += " GROUP BY day ORDER BY day ASC"
        with self._connection() as connection:
            trend_rows = connection.execute(query, query_params).fetchall()
        return [
            DailyRunTrendEntry(
                day=trend_row["day"],
                completed=int(trend_row["completed"] or 0),
                failed=int(trend_row["failed"] or 0),
                blocked=int(trend_row["blocked"] or 0),
                average_duration_seconds=(
                    float(trend_row["average_duration_seconds"])
                    if trend_row["average_duration_seconds"] is not None
                    else None
                ),
            )
            for trend_row in trend_rows
        ]

    def list_agent_performance_records(
        self, *, repo_id: str | None, since_date: str
    ) -> AgentPerformanceRecords:
        """按 UTC 日历窗口读取必要字段，不加载长 attempt 详情。"""
        repo_clause = " AND repo_id = ?" if repo_id is not None else ""
        query_params: list[object] = [since_date]
        if repo_id is not None:
            query_params.append(repo_id)
        with self._connection() as connection:
            attempt_rows = connection.execute(
                "SELECT repo_id, agent, failure_type, duration_seconds, preset, model "
                "FROM attempt_records WHERE date(started_at) >= date(?)" + repo_clause,
                query_params,
            ).fetchall()
            run_rows = connection.execute(
                "SELECT repo_id, outcome, duration_seconds FROM run_records "
                "WHERE date(started_at) >= date(?) "
                "AND outcome IN ('completed', 'failed', 'blocked')" + repo_clause,
                query_params,
            ).fetchall()
        return AgentPerformanceRecords(
            attempts=tuple(
                PerformanceAttemptRecord(
                    repo_id=attempt_row["repo_id"],
                    agent=attempt_row["agent"],
                    failure_type=attempt_row["failure_type"],
                    duration_seconds=float(attempt_row["duration_seconds"]),
                    preset=attempt_row["preset"],
                    model=attempt_row["model"],
                )
                for attempt_row in attempt_rows
            ),
            runs=tuple(
                PerformanceRunRecord(
                    repo_id=run_row["repo_id"],
                    outcome=run_row["outcome"],
                    duration_seconds=float(run_row["duration_seconds"]),
                )
                for run_row in run_rows
            ),
        )
