"""工作流实时会话与人工控制回执的 SQLite 存储。"""

from __future__ import annotations

import json
import sqlite3
import uuid
from collections.abc import Sequence
from contextlib import AbstractContextManager
from datetime import datetime, timezone

from backend.core.shared.models.workflow import (
    WorkflowNodeExecution,
    WorkflowNodeState,
    WorkflowRunState,
)
from backend.core.shared.models.workflow_control import (
    WorkflowControlAction,
    WorkflowControlConflictError,
    WorkflowControlReceipt,
    WorkflowControlRegistration,
    WorkflowControlRequest,
    WorkflowControlStatus,
)
from backend.infrastructure.persistence.console_store_workflow_schema import (
    control_receipt_from_row as _control_receipt_from_row,
)

TERMINAL_RUN_STATES = (
    WorkflowRunState.SUCCEEDED.value,
    WorkflowRunState.FAILED.value,
    WorkflowRunState.CANCELLED.value,
)


class WorkflowControlMixin:
    """复用运行存储的事务边界，登记和完成控制请求。"""

    def _connection(self) -> AbstractContextManager[sqlite3.Connection]:
        raise NotImplementedError

    def _transaction(self) -> AbstractContextManager[sqlite3.Connection]:
        raise NotImplementedError

    def register_workflow_control(
        self,
        request: WorkflowControlRequest,
        *,
        run_id: str,
        repository_id: str,
    ) -> WorkflowControlRegistration:
        """原子核对目标、版本和幂等身份，登记至多一次投递。"""
        requested_at = _utc_now()
        with self._transaction() as connection:
            run_row = connection.execute(
                "SELECT repository_id, state FROM workflow_runs WHERE run_id = ?", (run_id,)
            ).fetchone()
            if run_row is None:
                raise FileNotFoundError(f"找不到工作流运行：{run_id}。")
            if run_row["repository_id"] != repository_id:
                raise WorkflowControlConflictError("所选仓库与该工作流运行不一致。")
            existing_row = connection.execute(
                "SELECT * FROM workflow_control_requests WHERE run_id = ? AND request_id = ?",
                (run_id, request.request_id),
            ).fetchone()
            if existing_row is not None:
                if existing_row["request_digest"] != request.request_digest:
                    raise WorkflowControlConflictError("request_id 已用于不同内容的控制请求。")
                existing_receipt = _control_receipt_from_row(existing_row)
                return WorkflowControlRegistration(
                    receipt=existing_receipt,
                    deliver=False,
                    session_id=None,
                    effective_agent_config={},
                    message=None,
                )
            if run_row["state"] in TERMINAL_RUN_STATES:
                raise WorkflowControlConflictError("终态运行拒绝新的控制请求。")
            execution_row = connection.execute(
                "SELECT * FROM workflow_node_executions WHERE execution_id = ? AND run_id = ?",
                (request.execution_id, run_id),
            ).fetchone()
            if execution_row is None:
                raise WorkflowControlConflictError("目标执行实例不属于当前运行。")
            attempt_row = connection.execute(
                "SELECT * FROM workflow_node_attempts WHERE execution_id = ? "
                "ORDER BY attempt_index DESC LIMIT 1",
                (request.execution_id,),
            ).fetchone()
            if attempt_row is None or attempt_row["attempt_id"] != request.attempt_id:
                raise WorkflowControlConflictError("目标尝试已过期，请重新读取运行详情。")
            latest_control_row = read_latest_control_row(connection, request.execution_id)
            current_version = (
                latest_control_row["receipt_id"]
                if latest_control_row is not None
                else execution_row["updated_at"]
            )
            if request.expected_state_version != current_version:
                raise WorkflowControlConflictError("控制状态版本已过期，请重新读取运行详情。")
            previous_action = (
                (latest_control_row["action"], latest_control_row["status"])
                if latest_control_row is not None
                else None
            )
            if request.action is WorkflowControlAction.CANCEL:
                pass
            elif request.action in {WorkflowControlAction.RESUME, WorkflowControlAction.FORK}:
                paused_parent = previous_action == (
                    WorkflowControlAction.PAUSE.value,
                    WorkflowControlStatus.APPLIED.value,
                )
                forked_parent = (
                    request.action is WorkflowControlAction.RESUME
                    and previous_action
                    == (
                        WorkflowControlAction.FORK.value,
                        WorkflowControlStatus.APPLIED.value,
                    )
                )
                if execution_row["state"] != WorkflowNodeState.WAITING.value or not (
                    paused_parent or forked_parent
                ):
                    raise WorkflowControlConflictError("只能从已确认暂停的等待点恢复或分叉。")
            else:
                if previous_action in {
                    (WorkflowControlAction.PAUSE.value, WorkflowControlStatus.REQUESTED.value),
                    (WorkflowControlAction.PAUSE.value, WorkflowControlStatus.UNKNOWN.value),
                    (WorkflowControlAction.PAUSE.value, WorkflowControlStatus.APPLIED.value),
                    (
                        WorkflowControlAction.INTERRUPT.value,
                        WorkflowControlStatus.REQUESTED.value,
                    ),
                    (WorkflowControlAction.INTERRUPT.value, WorkflowControlStatus.UNKNOWN.value),
                    (WorkflowControlAction.INTERRUPT.value, WorkflowControlStatus.APPLIED.value),
                }:
                    raise WorkflowControlConflictError("暂停或中断已接管该激活，不能覆盖其状态。")
                if request.action is not WorkflowControlAction.CANCEL and (
                    execution_row["state"] != WorkflowNodeState.RUNNING.value
                    or attempt_row["state"] != "running"
                ):
                    raise WorkflowControlConflictError("steer、pause 和 interrupt 需要活跃轮次。")
            checkpoint = (
                json.loads(execution_row["checkpoint_json"])
                if execution_row["checkpoint_json"]
                else {}
            )
            live_session = checkpoint.get("live_session", {})
            live_session_id = (
                live_session.get("session_id")
                if live_session.get("attempt_id") == request.attempt_id
                else None
            )
            goal_budget = checkpoint.get("goal_budget", {})
            session_id = live_session_id or goal_budget.get("session_id")
            if request.action is WorkflowControlAction.CANCEL:
                # 取消只打断本次在途尝试，不追踪预算里记录的历史线程。
                session_id = live_session_id if attempt_row["state"] == "running" else None
            effective_config = (
                json.loads(attempt_row["effective_agent_config_json"])
                if attempt_row["effective_agent_config_json"]
                else {}
            )
            receipt = WorkflowControlReceipt(
                receipt_id=str(uuid.uuid4()),
                state_version="",
                request_id=request.request_id,
                request_digest=request.request_digest,
                run_id=run_id,
                execution_id=request.execution_id,
                attempt_id=request.attempt_id,
                action=request.action,
                expected_state_version=request.expected_state_version,
                operator=request.operator,
                status=WorkflowControlStatus.REQUESTED,
                detail="控制意图已登记，等待真实回执。",
                message_sha256=request.message_digest,
                message_length=len(request.message) if request.message is not None else None,
                delivery_count=1,
                requested_at=requested_at,
                updated_at=requested_at,
            )
            receipt = receipt.model_copy(update={"state_version": receipt.receipt_id})
            connection.execute(
                "INSERT INTO workflow_control_requests "
                "(receipt_id, request_id, request_digest, run_id, execution_id, attempt_id, "
                "action, expected_state_version, operator, status, detail, message_sha256, "
                "message_length, delivery_count, child_thread_id, requested_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    receipt.receipt_id,
                    receipt.request_id,
                    receipt.request_digest,
                    receipt.run_id,
                    receipt.execution_id,
                    receipt.attempt_id,
                    receipt.action.value,
                    receipt.expected_state_version,
                    receipt.operator,
                    receipt.status.value,
                    receipt.detail,
                    receipt.message_sha256,
                    receipt.message_length,
                    receipt.delivery_count,
                    receipt.child_thread_id,
                    receipt.requested_at,
                    receipt.updated_at,
                ),
            )
        return WorkflowControlRegistration(
            receipt=receipt,
            deliver=True,
            session_id=session_id if isinstance(session_id, str) else None,
            effective_agent_config=effective_config,
            message=request.message,
        )

    def complete_workflow_control(
        self,
        receipt_id: str,
        *,
        status: str,
        detail: str,
        child_thread_id: str | None = None,
    ) -> WorkflowControlReceipt:
        """只更新已登记请求的回执，不能改变目标或重新派发。"""
        receipt_status = WorkflowControlStatus(status)
        updated_at = _utc_now()
        with self._transaction() as connection:
            row = connection.execute(
                "SELECT * FROM workflow_control_requests WHERE receipt_id = ?", (receipt_id,)
            ).fetchone()
            if row is None:
                raise FileNotFoundError(f"找不到控制请求：{receipt_id}。")
            if row["status"] != WorkflowControlStatus.REQUESTED.value:
                return _control_receipt_from_row(row)
            delivery_count = 0 if receipt_status is WorkflowControlStatus.REJECTED else 1
            changed = connection.execute(
                "UPDATE workflow_control_requests SET status = ?, detail = ?, "
                "delivery_count = ?, child_thread_id = ?, updated_at = ? "
                "WHERE receipt_id = ? AND status = ?",
                (
                    receipt_status.value,
                    detail,
                    delivery_count,
                    child_thread_id,
                    updated_at,
                    receipt_id,
                    WorkflowControlStatus.REQUESTED.value,
                ),
            ).rowcount
            if changed != 1:
                raise RuntimeError("控制回执已被其他进程更新，请重新读取。")
            updated_row = connection.execute(
                "SELECT * FROM workflow_control_requests WHERE receipt_id = ?", (receipt_id,)
            ).fetchone()
        return _control_receipt_from_row(updated_row)

    def list_workflow_controls(self, run_id: str) -> Sequence[WorkflowControlReceipt]:
        """独立读取一次运行的控制回执历史。"""
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT * FROM workflow_control_requests WHERE run_id = ? ORDER BY rowid",
                (run_id,),
            ).fetchall()
        return tuple(_control_receipt_from_row(row) for row in rows)

    def latest_workflow_control(self, execution_id: str) -> WorkflowControlReceipt | None:
        """读取激活的最新控制状态，用于阻止自动续做。"""
        with self._connection() as connection:
            row = read_latest_control_row(connection, execution_id)
        return _control_receipt_from_row(row) if row is not None else None

    def record_live_session(self, execution_id: str, attempt_id: str, session_id: str) -> None:
        """把执行器首次报告的会话身份绑定到仍在运行的尝试。"""
        if (
            not session_id
            or len(session_id) > 128
            or any(
                character
                not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._:@/+=-"
                for character in session_id
            )
        ):
            return
        with self._transaction() as connection:
            connection.execute(
                "UPDATE workflow_node_executions SET checkpoint_json = json_set("
                "coalesce(checkpoint_json, '{}'), '$.live_session', "
                "json_object('attempt_id', ?, 'session_id', ?)) "
                "WHERE execution_id = ? AND state = ? AND EXISTS ("
                "SELECT 1 FROM workflow_node_attempts WHERE attempt_id = ? "
                "AND execution_id = ? AND state = 'running')",
                (
                    attempt_id,
                    session_id,
                    execution_id,
                    WorkflowNodeState.RUNNING.value,
                    attempt_id,
                    execution_id,
                ),
            )


def resolve_workflow_step(
    connection: sqlite3.Connection, step: WorkflowNodeExecution, now: str, *, retire: bool
) -> None:
    """在持有运行权的事务内核对节点快照，接续原节点或结束旧运行。

    Args:
        connection: 已取得写锁的连接。
        step: 本次恢复决策使用的节点快照。
        now: 同一批运行共用的更新时间。
        retire: 是否保留原节点历史并取消运行，供新任务重新认领。

    Raises:
        RuntimeError: 运行已被接管或节点快照失效。
    """
    if step.state not in {"failed", "needs_reconciliation"}:
        raise RuntimeError("节点不处于可核对重试的状态。")
    if connection.execute(
        "SELECT 1 FROM workflow_runs AS current JOIN workflow_runs AS other "
        "ON current.repository_id = other.repository_id AND current.issue_number = other.issue_number "
        "WHERE current.run_id = ? AND other.run_id != current.run_id "
        "AND other.state NOT IN (?, ?, ?)",
        (step.run_id, *TERMINAL_RUN_STATES),
    ).fetchone():
        raise RuntimeError("已有其他工作流接手。")
    if retire:
        if (
            step.state != "needs_reconciliation"
            or connection.execute(
                "UPDATE workflow_runs SET state='cancelled', updated_at=? "
                "WHERE run_id=? AND state='needs_reconciliation' AND EXISTS ("
                "SELECT 1 FROM workflow_node_executions WHERE run_id=? "
                "AND execution_id=? AND state='needs_reconciliation' AND updated_at=?)",
                (now, step.run_id, step.run_id, step.execution_id, step.updated_at),
            ).rowcount
            != 1
        ):
            raise RuntimeError("失联节点已变化，拒绝取消原运行。")
        return
    changed = connection.execute(
        "UPDATE workflow_node_executions SET state='pending', result=NULL, "
        "outputs_json='{}', updated_at=? WHERE execution_id=? AND run_id=? "
        "AND state=? AND updated_at=?",
        (now, step.execution_id, step.run_id, step.state.value, step.updated_at),
    ).rowcount
    if (
        changed != 1
        or connection.execute(
            "UPDATE workflow_runs SET state='pending', updated_at=? WHERE run_id=? AND state=?",
            (now, step.run_id, step.state.value),
        ).rowcount
        != 1
    ):
        raise RuntimeError("失败节点状态已变化，请重新读取任务。")


def read_latest_control_row(
    connection: sqlite3.Connection, execution_id: str
) -> sqlite3.Row | None:
    """在同一事务或独立连接中读取最新控制记录。"""
    return connection.execute(
        "SELECT * FROM workflow_control_requests WHERE execution_id = ? "
        "ORDER BY rowid DESC LIMIT 1",
        (execution_id,),
    ).fetchone()


def _utc_now() -> str:
    """返回带 UTC 偏移的机器时间戳。"""
    return datetime.now(timezone.utc).isoformat()
