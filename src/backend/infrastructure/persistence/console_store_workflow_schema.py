"""工作流 SQLite 表结构定义与行记录解析辅助。"""

from __future__ import annotations

import json
import os
import socket
import sqlite3
from pathlib import Path

from backend.core.shared.models.workflow import (
    WorkflowNodeAttempt,
    WorkflowNodeExecution,
    WorkflowNodeState,
    WorkflowRun,
    WorkflowRunState,
)

CREATE_WORKFLOW_RUNS_SQL = """
CREATE TABLE IF NOT EXISTS workflow_runs (
    run_id TEXT PRIMARY KEY,
    repository_id TEXT NOT NULL,
    issue_number INTEGER,
    workflow_id TEXT NOT NULL,
    revision TEXT NOT NULL,
    definition_digest TEXT NOT NULL,
    frozen_definition_json TEXT NOT NULL,
    trigger_inputs_json TEXT NOT NULL,
    invocation_overrides_json TEXT NOT NULL,
    state TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    current_commit TEXT
)
"""

CREATE_WORKFLOW_EXECUTIONS_SQL = """
CREATE TABLE IF NOT EXISTS workflow_node_executions (
    execution_id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES workflow_runs(run_id) ON DELETE CASCADE,
    node_id TEXT NOT NULL,
    activation_index INTEGER NOT NULL,
    state TEXT NOT NULL,
    input_fingerprint TEXT NOT NULL,
    inputs_json TEXT NOT NULL,
    outputs_json TEXT NOT NULL,
    result TEXT,
    checkpoint_json TEXT,
    resume_after TEXT,
    deadline TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (run_id, node_id, activation_index)
)
"""

CREATE_WORKFLOW_ATTEMPTS_SQL = """
CREATE TABLE IF NOT EXISTS workflow_node_attempts (
    attempt_id TEXT PRIMARY KEY,
    execution_id TEXT NOT NULL REFERENCES workflow_node_executions(execution_id) ON DELETE CASCADE,
    attempt_index INTEGER NOT NULL,
    state TEXT NOT NULL,
    effective_agent_config_json TEXT,
    invocation_id TEXT,
    error_summary TEXT,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    UNIQUE (execution_id, attempt_index)
)
"""

CREATE_WORKFLOW_RUN_CLAIMS_SQL = """
CREATE TABLE IF NOT EXISTS workflow_run_claims (
    run_id TEXT PRIMARY KEY REFERENCES workflow_runs(run_id) ON DELETE CASCADE,
    owner_host TEXT NOT NULL,
    owner_pid INTEGER NOT NULL,
    claimed_at TEXT NOT NULL,
    owner_token TEXT NOT NULL,
    claim_version INTEGER NOT NULL
)
"""

CREATE_WORKFLOW_CONTROL_REQUESTS_SQL = """
CREATE TABLE IF NOT EXISTS workflow_control_requests (
    receipt_id TEXT PRIMARY KEY,
    request_id TEXT NOT NULL,
    request_digest TEXT NOT NULL,
    run_id TEXT NOT NULL REFERENCES workflow_runs(run_id) ON DELETE CASCADE,
    execution_id TEXT NOT NULL REFERENCES workflow_node_executions(execution_id) ON DELETE CASCADE,
    attempt_id TEXT NOT NULL REFERENCES workflow_node_attempts(attempt_id) ON DELETE CASCADE,
    action TEXT NOT NULL,
    expected_state_version TEXT NOT NULL,
    operator TEXT NOT NULL,
    status TEXT NOT NULL,
    detail TEXT NOT NULL,
    message_sha256 TEXT,
    message_length INTEGER,
    delivery_count INTEGER NOT NULL,
    child_thread_id TEXT,
    requested_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (run_id, request_id)
)
"""


def execution_from_row(row: sqlite3.Row) -> WorkflowNodeExecution:
    """把 SQLite 执行行转换为工作流节点激活模型。"""
    return WorkflowNodeExecution(
        execution_id=row["execution_id"],
        run_id=row["run_id"],
        node_id=row["node_id"],
        activation_index=row["activation_index"],
        state=WorkflowNodeState(row["state"]),
        input_fingerprint=row["input_fingerprint"],
        inputs=json.loads(row["inputs_json"]),
        outputs=json.loads(row["outputs_json"]),
        result=row["result"],
        checkpoint=json.loads(row["checkpoint_json"]) if row["checkpoint_json"] else None,
        resume_after=row["resume_after"],
        deadline=row["deadline"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def workflow_run_from_row(row: sqlite3.Row) -> WorkflowRun:
    """把 SQLite 工作流运行行转换为运行模型。"""
    invocation_overrides = json.loads(row["invocation_overrides_json"])
    selection_source = invocation_overrides.get("workflow_selection_source", "unknown")
    if not isinstance(selection_source, str):
        selection_source = "unknown"
    return WorkflowRun(
        run_id=row["run_id"],
        repository_id=row["repository_id"],
        issue_number=row["issue_number"],
        workflow_id=row["workflow_id"],
        selection_source=selection_source,
        revision=row["revision"],
        definition_digest=row["definition_digest"],
        frozen_definition=json.loads(row["frozen_definition_json"]),
        trigger_inputs=json.loads(row["trigger_inputs_json"]),
        explicit_invocation_overrides=invocation_overrides,
        state=WorkflowRunState(row["state"]),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        current_commit=row["current_commit"],
    )


def attempt_from_row(row: sqlite3.Row) -> WorkflowNodeAttempt:
    """把 SQLite 尝试行转换为工作流尝试模型。"""
    return WorkflowNodeAttempt(
        attempt_id=row["attempt_id"],
        execution_id=row["execution_id"],
        attempt_index=row["attempt_index"],
        state=row["state"],
        effective_agent_config=(
            json.loads(row["effective_agent_config_json"])
            if row["effective_agent_config_json"]
            else None
        ),
        invocation_id=row["invocation_id"],
        error_summary=row["error_summary"],
        started_at=row["started_at"],
        finished_at=row["finished_at"],
    )


def control_receipt_from_row(row: sqlite3.Row) -> object:
    """把 SQLite 控制记录转换为不含原始指令的公开回执。"""
    from backend.core.shared.models.workflow_control import WorkflowControlReceipt

    return WorkflowControlReceipt(
        receipt_id=row["receipt_id"],
        state_version=row["receipt_id"],
        request_id=row["request_id"],
        request_digest=row["request_digest"],
        run_id=row["run_id"],
        execution_id=row["execution_id"],
        attempt_id=row["attempt_id"],
        action=row["action"],
        expected_state_version=row["expected_state_version"],
        operator=row["operator"],
        status=row["status"],
        detail=row["detail"],
        message_sha256=row["message_sha256"],
        message_length=row["message_length"],
        delivery_count=row["delivery_count"],
        child_thread_id=row["child_thread_id"],
        requested_at=row["requested_at"],
        updated_at=row["updated_at"],
    )


def workflow_owner_alive(row: sqlite3.Row) -> bool:
    """判断运行认领行指向的本机进程是否仍然存活。"""
    owner_host = row["owner_host"]
    owner_pid = row["owner_pid"]
    if owner_host != socket.gethostname() or not isinstance(owner_pid, int) or owner_pid <= 0:
        return False
    try:
        os.kill(owner_pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def migrate_nullable_issue_number(db_path: Path) -> None:
    """无损重建旧的 issue_number NOT NULL 运行表。"""
    connection = sqlite3.connect(str(db_path), timeout=5, isolation_level=None)
    try:
        connection.execute("PRAGMA busy_timeout=5000")
        connection.execute("PRAGMA foreign_keys=OFF")
        existing_table = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'workflow_runs'"
        ).fetchone()
        if existing_table is None:
            return
        issue_column = next(
            (
                column
                for column in connection.execute("PRAGMA table_info(workflow_runs)")
                if column[1] == "issue_number"
            ),
            None,
        )
        if issue_column is None or issue_column[3] == 0:
            return
        connection.execute("BEGIN IMMEDIATE")
        connection.execute(CREATE_WORKFLOW_RUNS_SQL.replace("workflow_runs", "workflow_runs_new"))
        connection.execute(
            "INSERT INTO workflow_runs_new SELECT run_id, repository_id, issue_number, "
            "workflow_id, revision, definition_digest, frozen_definition_json, "
            "trigger_inputs_json, invocation_overrides_json, state, created_at, updated_at, "
            "current_commit FROM workflow_runs"
        )
        connection.execute("DROP TABLE workflow_runs")
        connection.execute("ALTER TABLE workflow_runs_new RENAME TO workflow_runs")
        connection.commit()
    except BaseException:
        connection.rollback()
        raise
    finally:
        connection.close()
