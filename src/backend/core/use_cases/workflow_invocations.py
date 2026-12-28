"""把冻结的工作流尝试与实际进程调用关联，避免使用计划标识推测调用。"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterator
from contextlib import contextmanager

from backend.core.shared.interfaces.workflow import IWorkflowRunStore
from backend.core.shared.models.workflow import (
    WorkflowNodeAttempt,
    WorkflowNodeExecution,
    WorkflowRun,
)
from backend.core.use_cases.agent_invocation_tracing import (
    InvocationTimelineRow,
    bound_invocation_trace_context,
    build_invocation_timeline,
    build_invocation_trace_context,
    resolve_invocation_store,
)
from backend.core.use_cases.invocation_node import InvocationNode, workflow_node
from backend.core.use_cases.workflow_agent_policy import bind_agent_budget
from backend.core.use_cases.workflow_budget import effective_workflow_deadline

_logger = logging.getLogger(__name__)

SENSITIVE_WORKFLOW_KEYS = frozenset(
    {
        "session_id",
        "child_thread_id",
        "thread_id",
        "command",
        "argv",
        "prompt",
        "prompt_text",
        "env",
        "environment",
        "credentials",
        "authorization",
        "api_key",
        "token",
    }
)


def redact_workflow_value(value: object, parent_key: str = "") -> object:
    """递归脱敏运行详情中的会话身份和完整命令。

    Args:
        value: 从运行记录读取的嵌套 JSON 值。
        parent_key: 当前对象的父字段名，用于隐藏 usage lane 中的会话标识。

    Returns:
        保留状态、计量和错误摘要的脱敏副本。
    """
    if isinstance(value, str) and "[agent tool] command" in value:
        return "[已脱敏：包含命令记录]"
    if isinstance(value, list):
        return [redact_workflow_value(child, parent_key) for child in value]
    if isinstance(value, dict):
        redacted: dict[str, object] = {}
        for index, (key, child) in enumerate(value.items()):
            if key in SENSITIVE_WORKFLOW_KEYS:
                redacted[key] = "[已脱敏]"
            elif parent_key == "lanes":
                redacted[f"线程 {index + 1}"] = redact_workflow_value(child, key)
            else:
                redacted[key] = redact_workflow_value(child, key)
        return redacted
    return value


def _ledger_id(run: WorkflowRun) -> str:
    """隔离工作流和普通任务的账本键。"""
    return f"workflow:{run.run_id}"


def workflow_issue_number(run: WorkflowRun) -> int | None:
    """读取实际工单号，子运行不占用主运行的工单认领字段。

    Args:
        run: 工作流运行快照。

    Returns:
        所属工单号，独立运行返回空。
    """
    issue_number = run.issue_number
    if (
        issue_number is None
        and run.selection_source == "builtin_default"
        and "parent_run_id" in run.trigger_inputs
    ):
        parent_issue = run.trigger_inputs.get("issue_number")
        if isinstance(parent_issue, int):
            issue_number = parent_issue
    return issue_number


@contextmanager
def trace_workflow_run(run: WorkflowRun, store: object | None) -> Iterator[None]:
    """恢复工单时先绑定原运行身份，重新仲裁不伪造节点尝试。"""
    trace = build_invocation_trace_context(
        repo_id=run.repository_id,
        issue_number=workflow_issue_number(run),
        run_history_store=store,
    )
    trace.run_id = _ledger_id(run)
    with bound_invocation_trace_context(trace if trace.store else None):
        yield


@contextmanager
def workflow_attempt_scope(
    run: WorkflowRun,
    attempt: WorkflowNodeAttempt,
    execution: WorkflowNodeExecution,
    store: object | None,
) -> Iterator[None]:
    """为同一次尝试里的所有调用绑定节点身份和不可后延的执行预算。"""
    node = next(node for node in run.frozen_definition.nodes if node.id == execution.node_id)
    identity = InvocationNode(
        source="workflow",
        workflow_id=run.workflow_id,
        node_id=node.id,
        capability_id=node.capability,
        workflow_run_id=run.run_id,
        execution_id=attempt.execution_id,
        attempt_id=attempt.attempt_id,
    )
    deadline = effective_workflow_deadline(node, execution, workflow_run=run)
    with (
        bind_agent_budget(node, execution.execution_id, deadline),
        workflow_node(identity),
        trace_workflow_run(run, store),
    ):
        yield


def workflow_child_progress(
    workflow_run: WorkflowRun, workflow_store: IWorkflowRunStore
) -> list[dict[str, object]]:
    """读取主运行的子流程进度，不受最近运行列表分页限制。

    Args:
        workflow_run: 当前运行快照。
        workflow_store: 工作流运行存储。

    Returns:
        每次子运行的最近节点及已完成步骤。
    """
    run_id = workflow_run.run_id
    children = []
    if workflow_run.issue_number is not None and workflow_run.selection_source == "builtin_default":
        linked = workflow_store.workflow_children([run_id])
        for child_id in linked.get(
            (workflow_run.repository_id, workflow_run.issue_number, run_id), []
        ):
            child = workflow_store.get_run(child_id)
            if child is None:
                continue
            steps = workflow_store.list_executions(child_id)
            latest = steps[-1] if steps else None
            children.append(
                {
                    "run_id": child_id,
                    "workflow_id": child.workflow_id,
                    "state": child.state,
                    "node_id": latest.node_id if latest else None,
                    "node_name": next(
                        (
                            node.name
                            for node in child.frozen_definition.nodes
                            if latest and node.id == latest.node_id
                        ),
                        None,
                    ),
                    "activation": latest.activation_index if latest else None,
                    "completed": sum(step.state == "succeeded" for step in steps),
                }
            )
    return children


def workflow_invocations(
    run: WorkflowRun, open_store: Callable[[], object]
) -> list[InvocationTimelineRow] | None:
    """读取当前冻结运行的调用；观测不可用时保留原有的执行回放能力。"""
    try:
        store = resolve_invocation_store(open_store())
        if store is None:
            return None
        events = store.list_invocation_events(run_id=_ledger_id(run))
        rows = build_invocation_timeline(
            [
                event
                for event in events
                if event.repo_id == run.repository_id
                and event.issue_number == workflow_issue_number(run)
            ]
        )
        return [
            row
            for row in rows
            if row.node_identity
            and row.node_identity.source == "workflow"
            and row.node_identity.workflow_run_id == run.run_id
            and row.node_identity.workflow_id == run.workflow_id
        ]
    except Exception:  # noqa: BLE001 - 旁路观测故障不得中断执行或回放。
        _logger.warning("无法读取工作流调用账本 %s", run.run_id, exc_info=True)
        return None
