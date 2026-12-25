"""工作流运行、节点激活和每次调用的严格 SQLite 持久化。"""

from __future__ import annotations

import json
import os
import socket
import sqlite3
import uuid
from collections.abc import Iterator, Sequence
from contextlib import ExitStack, contextmanager
from datetime import datetime, timezone
from pathlib import Path

from backend.core.shared.interfaces.workflow import IWorkflowRunStore, WorkflowIssueActiveError
from backend.core.shared.models.workflow import (
    WorkflowNodeAttempt,
    WorkflowNodeExecution,
    WorkflowNodeState,
    WorkflowRun,
    WorkflowRunState,
    WorkflowWaitingCheckpoint,
)
from backend.core.shared.models.workflow_control import (
    WorkflowControlAction,
    WorkflowControlStatus,
)
from backend.infrastructure.persistence.console_store_invocations import WorkflowChildrenMixin
from backend.infrastructure.persistence.console_store_workflow_controls import (
    TERMINAL_RUN_STATES as _TERMINAL_RUN_STATES,
)
from backend.infrastructure.persistence.console_store_workflow_controls import WorkflowControlMixin
from backend.infrastructure.persistence.console_store_workflow_schema import (
    CREATE_WORKFLOW_ATTEMPTS_SQL,
    CREATE_WORKFLOW_CONTROL_REQUESTS_SQL,
    CREATE_WORKFLOW_EXECUTIONS_SQL,
    CREATE_WORKFLOW_RUN_CLAIMS_SQL,
    CREATE_WORKFLOW_RUNS_SQL,
    migrate_nullable_issue_number,
)
from backend.infrastructure.persistence.console_store_workflow_schema import (
    attempt_from_row as _attempt_from_row,
)
from backend.infrastructure.persistence.console_store_workflow_schema import (
    execution_from_row as _execution_from_row,
)
from backend.infrastructure.persistence.console_store_workflow_schema import (
    workflow_owner_alive as _is_workflow_owner_alive,
)
from backend.infrastructure.persistence.console_store_workflow_schema import (
    workflow_run_from_row as _workflow_run_from_row,
)


class SqliteWorkflowRunStore(WorkflowControlMixin, WorkflowChildrenMixin, IWorkflowRunStore):
    """与 Console 历史和恢复账本共用文件的严格工作流存储。"""

    def __init__(self, db_path: str | Path) -> None:
        """初始化 SQLite 文件并幂等创建工作流表。"""
        self._db_path = Path(db_path).expanduser()
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._claim_tokens: dict[str, str] = {}
        migrate_nullable_issue_number(self._db_path)
        with self._transaction() as connection:
            connection.execute(CREATE_WORKFLOW_RUNS_SQL)
            connection.execute(CREATE_WORKFLOW_EXECUTIONS_SQL)
            connection.execute(CREATE_WORKFLOW_ATTEMPTS_SQL)
            connection.execute(CREATE_WORKFLOW_RUN_CLAIMS_SQL)
            connection.execute(CREATE_WORKFLOW_CONTROL_REQUESTS_SQL)
            claim_columns = {
                row["name"] for row in connection.execute("PRAGMA table_info(workflow_run_claims)")
            }
            if "owner_token" not in claim_columns:
                connection.execute("ALTER TABLE workflow_run_claims ADD COLUMN owner_token TEXT")
            if "claim_version" not in claim_columns:
                connection.execute(
                    "ALTER TABLE workflow_run_claims ADD COLUMN claim_version INTEGER"
                )
            connection.execute(
                "UPDATE workflow_run_claims SET owner_token = "
                "'legacy:' || owner_host || ':' || owner_pid || ':' || claimed_at, "
                "claim_version = 1 WHERE owner_token IS NULL OR claim_version IS NULL"
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_workflow_exec_run_state "
                "ON workflow_node_executions (run_id, state, created_at)"
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_workflow_attempt_execution "
                "ON workflow_node_attempts (execution_id, attempt_index)"
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_workflow_control_execution "
                "ON workflow_control_requests (execution_id, requested_at, receipt_id)"
            )

    def _connect(self) -> sqlite3.Connection:
        """打开启用 WAL 和外键约束的短连接。"""
        connection = sqlite3.connect(str(self._db_path), timeout=5, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA busy_timeout=5000")
        connection.execute("PRAGMA foreign_keys=ON")
        return connection

    def _assert_write_owner(self, connection: sqlite3.Connection, run_id: str) -> None:
        """在写事务内拒绝取消运行、旧认领及已释放的执行者。"""
        run_row = connection.execute(
            "SELECT state FROM workflow_runs WHERE run_id = ?", (run_id,)
        ).fetchone()
        if run_row is None or run_row["state"] == WorkflowRunState.CANCELLED.value:
            raise RuntimeError("工作流运行不存在或已由人工取消，拒绝写入。")
        claim_row = connection.execute(
            "SELECT owner_token FROM workflow_run_claims WHERE run_id = ?", (run_id,)
        ).fetchone()
        # 只有从未认领的兼容记录可无令牌写入。空令牌表示该版本已经释放。
        if claim_row is not None and (
            not claim_row["owner_token"]
            or self._claim_tokens.get(run_id) != claim_row["owner_token"]
        ):
            raise RuntimeError("当前执行者不是运行认领持有者，拒绝写入。")

    def _assert_execution_owner(self, connection: sqlite3.Connection, execution_id: str) -> None:
        """从执行身份解析所属运行并核对当前认领。"""
        execution_row = connection.execute(
            "SELECT run_id FROM workflow_node_executions WHERE execution_id = ?",
            (execution_id,),
        ).fetchone()
        if execution_row is None:
            raise RuntimeError("工作流节点不存在，拒绝写入。")
        self._assert_write_owner(connection, execution_row["run_id"])

    def _assert_attempt_owner(self, connection: sqlite3.Connection, attempt_id: str) -> None:
        """从尝试身份解析所属运行并核对当前认领。"""
        attempt_row = connection.execute(
            "SELECT execution.run_id FROM workflow_node_attempts AS attempt "
            "JOIN workflow_node_executions AS execution "
            "ON execution.execution_id = attempt.execution_id WHERE attempt.attempt_id = ?",
            (attempt_id,),
        ).fetchone()
        if attempt_row is None:
            raise RuntimeError("工作流尝试不存在，拒绝写入。")
        self._assert_write_owner(connection, attempt_row["run_id"])

    def claim_version(self, run_id: str) -> int:
        """返回当前实例对该运行持有认领的单调版本。"""
        owned_token = self._claim_tokens.get(run_id)
        with self._connection() as connection:
            row = connection.execute(
                "SELECT claim_version FROM workflow_run_claims WHERE run_id = ? AND owner_token = ?",
                (run_id, owned_token),
            ).fetchone()
        if owned_token is None or row is None:
            raise RuntimeError("当前进程不持有运行认领。")
        return int(row["claim_version"])

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        """运行严格写事务，SQLite 错误传播给调用方。"""
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            try:
                yield connection
            except BaseException:
                connection.rollback()
                raise
            else:
                connection.commit()
        finally:
            connection.close()

    def create_run(
        self,
        workflow_run: WorkflowRun,
        initial_executions: Sequence[WorkflowNodeExecution],
    ) -> WorkflowRun:
        """在一个事务中保存冻结定义和入口节点待办。"""
        run_payload = workflow_run.model_dump(mode="json")
        with self._transaction() as connection:
            # 在 BEGIN IMMEDIATE 内检查，避免两个入口同时观察到空闲后重复建单。
            if workflow_run.issue_number is not None:
                active_runs = connection.execute(
                    "SELECT run_id, state FROM workflow_runs WHERE repository_id = ? "
                    "AND issue_number = ? AND state NOT IN (?, ?, ?)",
                    (workflow_run.repository_id, workflow_run.issue_number, *_TERMINAL_RUN_STATES),
                ).fetchall()
                cleanup_only_recovery = (
                    workflow_run.workflow_id == "recovery"
                    and workflow_run.selection_source == "builtin_default"
                    and workflow_run.trigger_inputs.get("direct_pr_cleanup_only") is True
                )
                can_run_verified_cleanup = cleanup_only_recovery and all(
                    row["state"] == WorkflowRunState.NEEDS_RECONCILIATION.value
                    for row in active_runs
                )
                if active_runs and not can_run_verified_cleanup:
                    raise WorkflowIssueActiveError(
                        f"Issue #{workflow_run.issue_number} 已有活动工作流 {active_runs[0]['run_id']}。"
                    )
            connection.execute(
                "INSERT INTO workflow_runs "
                "(run_id, repository_id, issue_number, workflow_id, revision, definition_digest, "
                "frozen_definition_json, trigger_inputs_json, invocation_overrides_json, state, "
                "created_at, updated_at, current_commit) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    workflow_run.run_id,
                    workflow_run.repository_id,
                    workflow_run.issue_number,
                    workflow_run.workflow_id,
                    workflow_run.revision,
                    workflow_run.definition_digest,
                    _json_text(run_payload["frozen_definition"]),
                    _json_text(workflow_run.trigger_inputs),
                    _json_text(workflow_run.explicit_invocation_overrides),
                    workflow_run.state.value,
                    workflow_run.created_at,
                    workflow_run.updated_at,
                    workflow_run.current_commit,
                ),
            )
            for execution in initial_executions:
                self._insert_execution(connection, execution)
        return workflow_run

    def get_run(self, run_id: str) -> WorkflowRun | None:
        """读取冻结定义和当前运行状态。"""
        with self._connection() as connection:
            row = connection.execute(
                "SELECT * FROM workflow_runs WHERE run_id = ?", (run_id,)
            ).fetchone()
        if row is None:
            return None
        return _workflow_run_from_row(row)

    def list_runs(
        self,
        *,
        repository_id: str | None = None,
        workflow_id: str | None = None,
        state: str | None = None,
        standalone: bool | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> tuple[WorkflowRun, ...]:
        """按工作流、状态或独立运行标志列出最近运行。"""
        if not 0 <= offset <= 2**63 - 1:
            raise ValueError("工作流运行列表 offset 必须是非负整数。")
        if not 1 <= limit <= 1000:
            raise ValueError("工作流运行列表 limit 必须在 1 到 1000 之间。")
        filters: list[str] = []
        parameters: list[object] = []
        if repository_id is not None:
            filters.append("repository_id = ?")
            parameters.append(repository_id)
        if workflow_id is not None:
            filters.append("workflow_id = ?")
            parameters.append(workflow_id)
        if state is not None:
            filters.append("state = ?")
            parameters.append(state)
        if standalone is not None:
            filters.append("issue_number IS NULL" if standalone else "issue_number IS NOT NULL")
        where_clause = f"WHERE {' AND '.join(filters)}" if filters else ""
        with self._connection() as connection:
            rows = connection.execute(
                f"SELECT * FROM workflow_runs {where_clause} "
                "ORDER BY created_at DESC, run_id DESC LIMIT ? OFFSET ?",
                (*parameters, limit, offset),
            ).fetchall()
        return tuple(_workflow_run_from_row(row) for row in rows)

    def latest_issue_workflow(self, repository_id: str, issue_number: int) -> WorkflowRun | None:
        """只读本工单最近的主运行或监督子图，避免跨轮次回放旧失败。"""
        with self._connection() as connection:
            row = connection.execute(
                "SELECT * FROM workflow_runs WHERE repository_id = ? AND "
                "(issue_number = ? OR (issue_number IS NULL AND workflow_id = 'pr-supervision' "
                "AND json_extract(trigger_inputs_json, '$.issue_number') = ?)) "
                "ORDER BY created_at DESC, rowid DESC LIMIT 1",
                (repository_id, issue_number, issue_number),
            ).fetchone()
        return _workflow_run_from_row(row) if row else None

    def retry_failed_steps(self, steps: Sequence[WorkflowNodeExecution]) -> None:
        """同一事务重排已核对的失败节点及父图入口，保留各次尝试。"""
        # 接续入口通常只持有父运行。重排失败子图前单独认领，事务结束即归还。
        with ExitStack() as claims:
            for run_id in dict.fromkeys(step.run_id for step in steps):
                if run_id not in self._claim_tokens:
                    if not self.claim_run(run_id):
                        raise RuntimeError("无法取得失败节点所属运行的认领，拒绝重排。")
                    claims.callback(self.release_run, run_id)
            now = _utc_now()
            connection = claims.enter_context(self._transaction())
            for step in steps:
                self._assert_write_owner(connection, step.run_id)
                if step.state not in {"failed", "needs_reconciliation"}:
                    raise RuntimeError("节点不处于可核对重试的状态。")
                if connection.execute(
                    "SELECT 1 FROM workflow_runs AS current JOIN workflow_runs AS other "
                    "ON current.repository_id = other.repository_id AND current.issue_number = other.issue_number "
                    "WHERE current.run_id = ? AND other.run_id != current.run_id "
                    "AND other.state NOT IN (?, ?, ?)",
                    (step.run_id, *_TERMINAL_RUN_STATES),
                ).fetchone():
                    raise RuntimeError("已有其他工作流接手。")
                changed = connection.execute(
                    "UPDATE workflow_node_executions SET state='pending', result=NULL, "
                    "outputs_json='{}', updated_at=? WHERE execution_id=? AND run_id=? "
                    "AND state=? AND updated_at=?",
                    (now, step.execution_id, step.run_id, step.state.value, step.updated_at),
                ).rowcount
                if (
                    changed != 1
                    or connection.execute(
                        "UPDATE workflow_runs SET state='pending', updated_at=? "
                        "WHERE run_id=? AND state=?",
                        (now, step.run_id, step.state.value),
                    ).rowcount
                    != 1
                ):
                    raise RuntimeError("失败节点状态已变化，请重新读取任务。")

    def list_active_runs(self, repository_id: str) -> Sequence[WorkflowRun]:
        """列出后台调度器可扫描的未终结运行。"""
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT * FROM workflow_runs WHERE repository_id = ? AND state NOT IN (?, ?, ?) "
                "ORDER BY created_at, run_id",
                (repository_id, *_TERMINAL_RUN_STATES),
            ).fetchall()
        return tuple(_workflow_run_from_row(row) for row in rows)

    def claim_run(self, run_id: str) -> bool:
        """原子取得单个运行；若旧 owner 已退出则以新版本接替。"""
        owner_host = socket.gethostname()
        owner_pid = os.getpid()
        claimed_at = _utc_now()
        owner_token = str(uuid.uuid4())
        with self._transaction() as connection:
            run_row = connection.execute(
                "SELECT state FROM workflow_runs WHERE run_id = ?", (run_id,)
            ).fetchone()
            if run_row is None or run_row["state"] == WorkflowRunState.CANCELLED.value:
                return False
            claim_row = connection.execute(
                "SELECT owner_host, owner_pid, claim_version FROM workflow_run_claims "
                "WHERE run_id = ?",
                (run_id,),
            ).fetchone()
            if claim_row is not None and _is_workflow_owner_alive(claim_row):
                return False
            claim_version = int(claim_row["claim_version"] or 0) + 1 if claim_row else 1
            connection.execute(
                "INSERT INTO workflow_run_claims "
                "(run_id, owner_host, owner_pid, claimed_at, owner_token, claim_version) "
                "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(run_id) DO UPDATE SET "
                "owner_host = excluded.owner_host, owner_pid = excluded.owner_pid, "
                "claimed_at = excluded.claimed_at, owner_token = excluded.owner_token, "
                "claim_version = excluded.claim_version",
                (run_id, owner_host, owner_pid, claimed_at, owner_token, claim_version),
            )
        self._claim_tokens[run_id] = owner_token
        return True

    def release_run(self, run_id: str) -> None:
        """只释放本实例对该运行持有的令牌，保留无主墓碑维持版本高水位。"""
        owned_token = self._claim_tokens.pop(run_id, None)
        if owned_token is None:
            return
        try:
            with self._transaction() as connection:
                connection.execute(
                    "UPDATE workflow_run_claims SET owner_host = '', owner_pid = 0, "
                    "owner_token = '' WHERE run_id = ? AND owner_token = ?",
                    (run_id, owned_token),
                )
        finally:
            self._claim_tokens.pop(run_id, None)

    def list_executions(self, run_id: str) -> Sequence[WorkflowNodeExecution]:
        """按创建顺序读取节点激活历史。"""
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT * FROM workflow_node_executions WHERE run_id = ? "
                "ORDER BY created_at, node_id, activation_index",
                (run_id,),
            ).fetchall()
        return tuple(_execution_from_row(row) for row in rows)

    def list_attempts(self, run_id: str) -> Sequence[WorkflowNodeAttempt]:
        """读取运行中每个节点激活的真实调用记录。"""
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT attempt.* FROM workflow_node_attempts AS attempt "
                "JOIN workflow_node_executions AS execution "
                "ON execution.execution_id = attempt.execution_id "
                "WHERE execution.run_id = ? ORDER BY attempt.started_at, attempt.attempt_index",
                (run_id,),
            ).fetchall()
        return tuple(_attempt_from_row(row) for row in rows)

    def claim_next_execution(
        self, run_id: str, *, force_waiting: bool = False
    ) -> WorkflowNodeExecution | None:
        """以写锁和状态比较原子领取一个待办或明确续跑的等待节点。"""
        current_time = _utc_now()
        waiting_clause = (
            "state = ?"
            if force_waiting
            else (
                "(state = ? AND (julianday(resume_after) <= julianday(?) "
                "OR julianday(deadline) <= julianday(?)))"
            )
        )
        state_parameters: tuple[str, ...] = (WorkflowNodeState.WAITING.value,)
        if not force_waiting:
            state_parameters += (current_time, current_time)
        with self._transaction() as connection:
            self._assert_write_owner(connection, run_id)
            row = connection.execute(
                "SELECT * FROM workflow_node_executions WHERE run_id = ? AND "
                f"(state = ? OR {waiting_clause}) "
                "ORDER BY created_at, node_id, activation_index LIMIT 1",
                (run_id, WorkflowNodeState.PENDING.value, *state_parameters),
            ).fetchone()
            if row is None:
                return None
            latest_pause_control_row = connection.execute(
                "SELECT * FROM workflow_control_requests WHERE execution_id = ? "
                "AND action IN (?, ?, ?) ORDER BY rowid DESC LIMIT 1",
                (
                    row["execution_id"],
                    WorkflowControlAction.PAUSE.value,
                    WorkflowControlAction.INTERRUPT.value,
                    WorkflowControlAction.RESUME.value,
                ),
            ).fetchone()
            if latest_pause_control_row is not None:
                latest_pause_action = latest_pause_control_row["action"]
                latest_pause_status = latest_pause_control_row["status"]
                if (
                    latest_pause_action
                    in {
                        WorkflowControlAction.PAUSE.value,
                        WorkflowControlAction.INTERRUPT.value,
                    }
                    and latest_pause_status != WorkflowControlStatus.REJECTED.value
                ):
                    return None
                if (
                    latest_pause_action == WorkflowControlAction.RESUME.value
                    and latest_pause_status
                    in {
                        WorkflowControlStatus.REQUESTED.value,
                        WorkflowControlStatus.UNKNOWN.value,
                        WorkflowControlStatus.REJECTED.value,
                    }
                ):
                    return None
            changed = connection.execute(
                "UPDATE workflow_node_executions SET state = ?, updated_at = ? "
                "WHERE execution_id = ? AND state = ?",
                (
                    WorkflowNodeState.RUNNING.value,
                    current_time,
                    row["execution_id"],
                    row["state"],
                ),
            ).rowcount
            if changed != 1:
                return None
            connection.execute(
                "UPDATE workflow_runs SET state = ?, updated_at = ? WHERE run_id = ?",
                (WorkflowRunState.RUNNING.value, current_time, run_id),
            )
            claimed_row = connection.execute(
                "SELECT * FROM workflow_node_executions WHERE execution_id = ?",
                (row["execution_id"],),
            ).fetchone()
        return _execution_from_row(claimed_row)

    def start_attempt(
        self,
        execution_id: str,
        effective_agent_config: dict[str, object] | None,
        invocation_id: str | None,
    ) -> WorkflowNodeAttempt:
        """记录一次真实调用开始，配置快照与调用身份不可后改。"""
        started_at = _utc_now()
        attempt_id = str(uuid.uuid4())
        with self._transaction() as connection:
            execution_row = connection.execute(
                "SELECT run_id, state FROM workflow_node_executions WHERE execution_id = ?",
                (execution_id,),
            ).fetchone()
            if execution_row is None or execution_row["state"] != WorkflowNodeState.RUNNING.value:
                raise RuntimeError("只能为已认领的工作流节点记录调用。")
            self._assert_write_owner(connection, execution_row["run_id"])
            attempt_index = int(
                connection.execute(
                    "SELECT COALESCE(MAX(attempt_index), 0) + 1 FROM workflow_node_attempts "
                    "WHERE execution_id = ?",
                    (execution_id,),
                ).fetchone()[0]
            )
            connection.execute(
                "INSERT INTO workflow_node_attempts "
                "(attempt_id, execution_id, attempt_index, state, effective_agent_config_json, "
                "invocation_id, started_at) VALUES (?, ?, ?, 'running', ?, ?, ?)",
                (
                    attempt_id,
                    execution_id,
                    attempt_index,
                    _json_text(effective_agent_config)
                    if effective_agent_config is not None
                    else None,
                    invocation_id,
                    started_at,
                ),
            )
            row = connection.execute(
                "SELECT * FROM workflow_node_attempts WHERE attempt_id = ?", (attempt_id,)
            ).fetchone()
        return _attempt_from_row(row)

    def record_execution_inputs(
        self,
        execution_id: str,
        inputs: dict[str, object],
        input_fingerprint: str,
    ) -> WorkflowNodeExecution:
        """在调用开始前冻结该激活实际使用的输入。"""
        updated_at = _utc_now()
        with self._transaction() as connection:
            self._assert_execution_owner(connection, execution_id)
            changed = connection.execute(
                "UPDATE workflow_node_executions SET inputs_json = ?, input_fingerprint = ?, "
                "updated_at = ? WHERE execution_id = ? AND state = ?",
                (
                    _json_text(inputs),
                    input_fingerprint,
                    updated_at,
                    execution_id,
                    WorkflowNodeState.RUNNING.value,
                ),
            ).rowcount
            if changed != 1:
                raise RuntimeError("工作流节点执行权已丢失，无法冻结输入。")
            row = connection.execute(
                "SELECT * FROM workflow_node_executions WHERE execution_id = ?",
                (execution_id,),
            ).fetchone()
        return _execution_from_row(row)

    def finish_attempt(
        self,
        attempt_id: str,
        state: str,
        error_summary: str | None = None,
    ) -> WorkflowNodeAttempt:
        """持久结束调用并保留失败和结果未知状态。"""
        if state not in {"succeeded", "failed", "unknown"}:
            raise ValueError(f"无效的节点尝试状态：{state}。")
        finished_at = _utc_now()
        with self._transaction() as connection:
            self._assert_attempt_owner(connection, attempt_id)
            changed = connection.execute(
                "UPDATE workflow_node_attempts SET state = ?, error_summary = ?, finished_at = ? "
                "WHERE attempt_id = ? AND state = 'running'",
                (state, error_summary, finished_at, attempt_id),
            ).rowcount
            if changed != 1:
                raise RuntimeError("节点尝试不存在或已结束。")
            row = connection.execute(
                "SELECT * FROM workflow_node_attempts WHERE attempt_id = ?", (attempt_id,)
            ).fetchone()
        return _attempt_from_row(row)

    def retry_execution(self, execution_id: str) -> WorkflowNodeExecution:
        """将同一激活重新排队，历史失败尝试保留不变。"""
        updated_at = _utc_now()
        with self._transaction() as connection:
            self._assert_execution_owner(connection, execution_id)
            changed = connection.execute(
                "UPDATE workflow_node_executions SET state = ?, updated_at = ? "
                "WHERE execution_id = ? AND state = ?",
                (
                    WorkflowNodeState.PENDING.value,
                    updated_at,
                    execution_id,
                    WorkflowNodeState.RUNNING.value,
                ),
            ).rowcount
            if changed != 1:
                raise RuntimeError("工作流节点执行权已丢失，不能重试。")
            row = connection.execute(
                "SELECT run_id FROM workflow_node_executions WHERE execution_id = ?",
                (execution_id,),
            ).fetchone()
            connection.execute(
                "UPDATE workflow_runs SET state = ?, updated_at = ? WHERE run_id = ?",
                (WorkflowRunState.PENDING.value, updated_at, row["run_id"]),
            )
            updated_row = connection.execute(
                "SELECT * FROM workflow_node_executions WHERE execution_id = ?",
                (execution_id,),
            ).fetchone()
        return _execution_from_row(updated_row)

    def requeue_interrupted_execution(
        self,
        execution_id: str,
        *,
        allowed_states: Sequence[str],
        reason: str,
    ) -> bool:
        """将显式核对通过的活动节点重新排队，不丢弃旧 attempt。"""
        if not allowed_states:
            return False
        updated_at = _utc_now()
        state_placeholders = ",".join("?" for _state in allowed_states)
        with self._transaction() as connection:
            self._assert_execution_owner(connection, execution_id)
            row = connection.execute(
                "SELECT run_id, state, checkpoint_json FROM workflow_node_executions "
                f"WHERE execution_id = ? AND state IN ({state_placeholders})",
                (execution_id, *allowed_states),
            ).fetchone()
            if row is None:
                return False
            latest_attempt = connection.execute(
                "SELECT attempt_id, state FROM workflow_node_attempts WHERE execution_id = ? "
                "ORDER BY attempt_index DESC LIMIT 1",
                (execution_id,),
            ).fetchone()
            if latest_attempt is not None and latest_attempt["state"] == "running":
                connection.execute(
                    "UPDATE workflow_node_attempts SET state = 'unknown', error_summary = ?, "
                    "finished_at = ? WHERE attempt_id = ? AND state = 'running'",
                    (reason[:2000], updated_at, latest_attempt["attempt_id"]),
                )
            checkpoint = json.loads(row["checkpoint_json"]) if row["checkpoint_json"] else {}
            checkpoint["resume_reason"] = reason[:2000]
            changed = connection.execute(
                "UPDATE workflow_node_executions SET state = ?, checkpoint_json = ?, updated_at = ? "
                f"WHERE execution_id = ? AND state IN ({state_placeholders})",
                (
                    WorkflowNodeState.PENDING.value,
                    _json_text(checkpoint),
                    updated_at,
                    execution_id,
                    *allowed_states,
                ),
            ).rowcount
            if changed != 1:
                return False
            connection.execute(
                "UPDATE workflow_runs SET state = ?, updated_at = ? WHERE run_id = ?",
                (WorkflowRunState.PENDING.value, updated_at, row["run_id"]),
            )
        return True

    @contextmanager
    def guard_operation_start(self, execution_id: str, ownership_version: int) -> Iterator[None]:
        """与取消事务互斥，持锁到进程创建，查询及等待进程退出均在锁外。"""
        with self._transaction() as connection:
            self._assert_execution_owner(connection, execution_id)
            active = connection.execute(
                "SELECT e.checkpoint_json FROM workflow_node_executions e "
                "JOIN workflow_runs r ON r.run_id = e.run_id "
                "JOIN workflow_run_claims c ON c.run_id = e.run_id "
                "WHERE e.execution_id = ? AND e.state = ? AND r.state = ? AND c.claim_version = ?",
                (
                    execution_id,
                    WorkflowNodeState.RUNNING.value,
                    WorkflowRunState.RUNNING.value,
                    ownership_version,
                ),
            ).fetchone()
            if active is None or json.loads(active["checkpoint_json"] or "{}").get(
                "manual_takeover"
            ):
                raise RuntimeError("操作已失去运行认领或已由人工接管，拒绝启动写入。")
            yield

    def record_operation_intent(
        self,
        execution_id: str,
        attempt_id: str,
        checkpoint: dict[str, object],
    ) -> None:
        """在副作用前原子保存稳定操作标识、当前尝试与基线。"""
        updated_at = _utc_now()
        with self._transaction() as connection:
            self._assert_execution_owner(connection, execution_id)
            changed = connection.execute(
                "UPDATE workflow_node_executions SET checkpoint_json = ?, updated_at = ? "
                "WHERE execution_id = ? AND state = ?",
                (
                    _json_text(checkpoint),
                    updated_at,
                    execution_id,
                    WorkflowNodeState.RUNNING.value,
                ),
            ).rowcount
            if changed != 1:
                raise RuntimeError("操作意图失去执行权，拒绝开始外部写入。")
            attempt_row = connection.execute(
                "SELECT state FROM workflow_node_attempts WHERE attempt_id = ? AND execution_id = ?",
                (attempt_id, execution_id),
            ).fetchone()
            if attempt_row is None or attempt_row["state"] != "running":
                raise RuntimeError("操作意图必须关联当前正在执行的尝试。")

    def finish_execution(
        self,
        execution: WorkflowNodeExecution,
        successors: Sequence[WorkflowNodeExecution],
        run_state: WorkflowRunState,
        current_commit: str | None = None,
        attempt_id: str | None = None,
        *,
        attempt_error: str | None = None,
    ) -> Sequence[WorkflowNodeExecution]:
        """同一事务结束当前尝试与激活、创建后续节点并更新运行状态。"""
        with self._transaction() as connection:
            self._assert_write_owner(connection, execution.run_id)
            if attempt_id is not None:
                changed_attempt = connection.execute(
                    "UPDATE workflow_node_attempts SET state = ?, error_summary = ?, finished_at = ? "
                    "WHERE attempt_id = ? AND execution_id = ? AND state = 'running'",
                    (
                        "failed" if attempt_error else "succeeded",
                        attempt_error,
                        execution.updated_at,
                        attempt_id,
                        execution.execution_id,
                    ),
                ).rowcount
                if changed_attempt != 1:
                    raise RuntimeError("节点尝试不存在或已结束，不能提交节点结果。")
            changed = connection.execute(
                "UPDATE workflow_node_executions SET state = ?, input_fingerprint = ?, "
                "inputs_json = ?, outputs_json = ?, result = ?, checkpoint_json = ?, "
                "updated_at = ? WHERE execution_id = ? AND state = ?",
                (
                    execution.state.value,
                    execution.input_fingerprint,
                    _json_text(execution.inputs),
                    _json_text(execution.outputs),
                    execution.result,
                    _json_text(execution.checkpoint) if execution.checkpoint is not None else None,
                    execution.updated_at,
                    execution.execution_id,
                    WorkflowNodeState.RUNNING.value,
                ),
            ).rowcount
            if changed != 1:
                raise RuntimeError("工作流节点执行权已丢失或状态已改变。")
            for successor in successors:
                self._insert_execution(connection, successor)
            connection.execute(
                "UPDATE workflow_runs SET state = ?, updated_at = ?, "
                "current_commit = COALESCE(?, current_commit) WHERE run_id = ?",
                (run_state.value, execution.updated_at, current_commit, execution.run_id),
            )
            rows = connection.execute(
                "SELECT * FROM workflow_node_executions WHERE run_id = ? "
                "ORDER BY created_at, node_id, activation_index",
                (execution.run_id,),
            ).fetchall()
        return tuple(_execution_from_row(row) for row in rows)

    def save_waiting_checkpoint(
        self, waiting_checkpoint: WorkflowWaitingCheckpoint
    ) -> WorkflowNodeExecution:
        """同一事务落盘调用结果、外部目标与游标后释放执行权。"""
        execution_id = waiting_checkpoint.execution_id
        updated_at = _utc_now()
        with self._transaction() as connection:
            self._assert_execution_owner(connection, execution_id)
            row = connection.execute(
                "SELECT run_id FROM workflow_node_executions WHERE execution_id = ? AND state = ?",
                (execution_id, WorkflowNodeState.RUNNING.value),
            ).fetchone()
            if row is None:
                raise RuntimeError("等待节点没有持有执行权，无法保存 checkpoint。")
            if waiting_checkpoint.attempt_id is not None:
                changed_attempt = connection.execute(
                    "UPDATE workflow_node_attempts SET state = ?, error_summary = ?, finished_at = ? "
                    "WHERE attempt_id = ? AND state = 'running'",
                    (
                        waiting_checkpoint.attempt_state,
                        waiting_checkpoint.error_summary,
                        updated_at,
                        waiting_checkpoint.attempt_id,
                    ),
                ).rowcount
                if changed_attempt != 1:
                    raise RuntimeError("节点尝试不存在或已结束，不能提交等待状态。")
            connection.execute(
                "UPDATE workflow_node_executions SET state = ?, checkpoint_json = ?, "
                "resume_after = ?, deadline = ?, result = ?, outputs_json = ?, updated_at = ? "
                "WHERE execution_id = ?",
                (
                    WorkflowNodeState.WAITING.value,
                    _json_text(waiting_checkpoint.checkpoint),
                    waiting_checkpoint.resume_after,
                    waiting_checkpoint.deadline,
                    waiting_checkpoint.result,
                    _json_text(waiting_checkpoint.outputs),
                    updated_at,
                    execution_id,
                ),
            )
            connection.execute(
                "UPDATE workflow_runs SET state = ?, updated_at = ? WHERE run_id = ?",
                (WorkflowRunState.WAITING.value, updated_at, row["run_id"]),
            )
            updated_row = connection.execute(
                "SELECT * FROM workflow_node_executions WHERE execution_id = ?",
                (execution_id,),
            ).fetchone()
        return _execution_from_row(updated_row)

    def reopen_delivery(self, run: WorkflowRun, activation: WorkflowNodeExecution) -> None:
        """在原运行上追加返工入口，保留此前失败的节点和尝试。"""
        if (
            run.state != "failed"
            or run.workflow_id != "delivery"
            or not run.issue_number
            or activation.run_id != run.run_id
            or activation.node_id != "claim"
        ):
            raise ValueError("只能从失败的交付主运行开始返工。")
        with self._transaction() as connection:
            self._assert_write_owner(connection, run.run_id)
            changed = connection.execute(
                "UPDATE workflow_runs SET state='pending', updated_at=? "
                "WHERE run_id=? AND state='failed' AND updated_at=? AND run_id=("
                "SELECT run_id FROM workflow_runs WHERE repository_id=? AND issue_number=? "
                "ORDER BY created_at DESC, rowid DESC LIMIT 1) "
                "AND NOT EXISTS (SELECT 1 FROM workflow_runs WHERE repository_id=? "
                "AND issue_number=? AND state NOT IN (?, ?, ?))",
                (
                    activation.created_at,
                    run.run_id,
                    run.updated_at,
                    run.repository_id,
                    run.issue_number,
                    run.repository_id,
                    run.issue_number,
                    *_TERMINAL_RUN_STATES,
                ),
            ).rowcount
            if changed != 1:
                raise WorkflowIssueActiveError("交付已由其他运行接手，禁止重开旧工作流。")
            self._insert_execution(connection, activation)

    def checkpoint_verifier(self, execution_id: str) -> None:
        """仅在验证前置操作已返回、当前激活仍在运行时保存恢复边界。"""
        with self._transaction() as connection:
            self._assert_execution_owner(connection, execution_id)
            changed = connection.execute(
                "UPDATE workflow_node_executions SET checkpoint_json = "
                "json_set(coalesce(checkpoint_json, '{}'), '$.verification_ready', 1) "
                "WHERE execution_id=? AND node_id='verifier' AND state='running'",
                (execution_id,),
            ).rowcount
            if changed != 1:
                raise RuntimeError("验证节点已失去执行权。")

    def mark_needs_reconciliation(
        self,
        execution_id: str,
        reason: str,
        attempt_id: str | None = None,
        outputs: dict[str, object] | None = None,
        *,
        checkpoint: dict[str, object] | None = None,
    ) -> None:
        """原子将无法确认的调用、可选输出快照与节点标为待核对。"""
        updated_at = _utc_now()
        with self._transaction() as connection:
            self._assert_execution_owner(connection, execution_id)
            row = connection.execute(
                "SELECT run_id, checkpoint_json, outputs_json FROM workflow_node_executions "
                "WHERE execution_id = ? AND state = ?",
                (execution_id, WorkflowNodeState.RUNNING.value),
            ).fetchone()
            if row is None:
                raise RuntimeError("待核对节点没有持有执行权。")
            if attempt_id is not None:
                changed_attempt = connection.execute(
                    "UPDATE workflow_node_attempts SET state = 'unknown', error_summary = ?, "
                    "finished_at = ? WHERE attempt_id = ? AND state = 'running'",
                    (reason[:2000], updated_at, attempt_id),
                ).rowcount
                if changed_attempt != 1:
                    raise RuntimeError("节点尝试不存在或已结束，不能提交待核对状态。")
            checkpoint = {**json.loads(row["checkpoint_json"] or "{}"), **(checkpoint or {})}
            checkpoint["reconciliation_reason"] = reason
            connection.execute(
                "UPDATE workflow_node_executions SET state = ?, checkpoint_json = ?, "
                "outputs_json = ?, updated_at = ? WHERE execution_id = ?",
                (
                    WorkflowNodeState.NEEDS_RECONCILIATION.value,
                    _json_text(checkpoint),
                    _json_text(outputs) if outputs is not None else row["outputs_json"],
                    updated_at,
                    execution_id,
                ),
            )
            connection.execute(
                "UPDATE workflow_runs SET state = ?, updated_at = ? WHERE run_id = ?",
                (WorkflowRunState.NEEDS_RECONCILIATION.value, updated_at, row["run_id"]),
            )

    def cancel_run(self, run_id: str, *, reason: str) -> WorkflowRun:
        """以人工决定覆盖自动策略，并阻止旧执行者继续提交。"""
        updated_at = _utc_now()
        reason_text = reason.strip()[:2000] or "操作员接管并取消自动续跑。"
        with self._transaction() as connection:
            run_row = connection.execute(
                "SELECT state FROM workflow_runs WHERE run_id = ?", (run_id,)
            ).fetchone()
            if run_row is None:
                raise FileNotFoundError(f"找不到工作流运行：{run_id}。")
            if run_row["state"] == WorkflowRunState.CANCELLED.value:
                cancelled_row = connection.execute(
                    "SELECT * FROM workflow_runs WHERE run_id = ?", (run_id,)
                ).fetchone()
                return _workflow_run_from_row(cancelled_row)
            if run_row["state"] in _TERMINAL_RUN_STATES:
                raise RuntimeError("运行已经结束，不能重复取消。")
            changed = connection.execute(
                "UPDATE workflow_runs SET state = ?, updated_at = ? WHERE run_id = ? "
                "AND state NOT IN (?, ?, ?)",
                (
                    WorkflowRunState.CANCELLED.value,
                    updated_at,
                    run_id,
                    *_TERMINAL_RUN_STATES,
                ),
            ).rowcount
            if changed != 1:
                raise RuntimeError("运行状态已变化，请重新读取后再接管。")
            execution_rows = connection.execute(
                "SELECT execution_id, state, checkpoint_json FROM workflow_node_executions "
                "WHERE run_id = ? AND state IN (?, ?, ?, ?)",
                (
                    run_id,
                    WorkflowNodeState.PENDING.value,
                    WorkflowNodeState.RUNNING.value,
                    WorkflowNodeState.WAITING.value,
                    WorkflowNodeState.NEEDS_RECONCILIATION.value,
                ),
            ).fetchall()
            for execution_row in execution_rows:
                checkpoint = (
                    json.loads(execution_row["checkpoint_json"])
                    if execution_row["checkpoint_json"]
                    else {}
                )
                checkpoint["manual_takeover"] = True
                checkpoint["reconciliation_reason"] = reason_text
                next_state = (
                    WorkflowNodeState.NEEDS_RECONCILIATION.value
                    if execution_row["state"] == WorkflowNodeState.NEEDS_RECONCILIATION.value
                    else WorkflowNodeState.FAILED.value
                )
                connection.execute(
                    "UPDATE workflow_node_executions SET state = ?, result = ?, "
                    "checkpoint_json = ?, updated_at = ? WHERE execution_id = ?",
                    (
                        next_state,
                        "needs_human",
                        _json_text(checkpoint),
                        updated_at,
                        execution_row["execution_id"],
                    ),
                )
                connection.execute(
                    "UPDATE workflow_node_attempts SET state = 'unknown', error_summary = ?, "
                    "finished_at = ? WHERE execution_id = ? AND state = 'running'",
                    (reason_text, updated_at, execution_row["execution_id"]),
                )
            cancelled_row = connection.execute(
                "SELECT * FROM workflow_runs WHERE run_id = ?", (run_id,)
            ).fetchone()
        return _workflow_run_from_row(cancelled_row)

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        """提供一条查询连接并在退出时关闭。"""
        connection = self._connect()
        try:
            yield connection
        finally:
            connection.close()

    @staticmethod
    def _insert_execution(
        connection: sqlite3.Connection,
        execution: WorkflowNodeExecution,
    ) -> None:
        """插入一条节点激活，唯一键冲突会使推进事务整体失败。"""
        connection.execute(
            "INSERT INTO workflow_node_executions "
            "(execution_id, run_id, node_id, activation_index, state, input_fingerprint, "
            "inputs_json, outputs_json, result, checkpoint_json, resume_after, deadline, "
            "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                execution.execution_id,
                execution.run_id,
                execution.node_id,
                execution.activation_index,
                execution.state.value,
                execution.input_fingerprint,
                _json_text(execution.inputs),
                _json_text(execution.outputs),
                execution.result,
                _json_text(execution.checkpoint) if execution.checkpoint is not None else None,
                execution.resume_after,
                execution.deadline,
                execution.created_at,
                execution.updated_at,
            ),
        )


def _json_text(value: object) -> str:
    """使用稳定排序序列化 JSON 数据。"""
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _utc_now() -> str:
    """返回带 UTC 偏移的机器时间戳。"""
    return datetime.now(timezone.utc).isoformat()


__all__ = ["SqliteWorkflowRunStore"]
