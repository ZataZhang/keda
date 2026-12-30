"""Shared human-readable rendering for persisted workflow runs."""

from __future__ import annotations

from backend.api.cli_console import console
from backend.core.shared.interfaces.workflow import IWorkflowRunStore
from backend.core.shared.models.workflow import WorkflowRun


def workflow_run_payload(
    run_store: IWorkflowRunStore,
    workflow_run: WorkflowRun,
) -> dict[str, object]:
    """从持久存储读取一次运行及其节点历史。"""
    return {
        "run": workflow_run.model_dump(mode="json"),
        "executions": [
            execution.model_dump(mode="json")
            for execution in run_store.list_executions(workflow_run.run_id)
        ],
        "attempts": [
            attempt.model_dump(mode="json")
            for attempt in run_store.list_attempts(workflow_run.run_id)
        ],
        "controls": [
            control.model_dump(mode="json")
            for control in run_store.list_workflow_controls(workflow_run.run_id)
        ],
    }


def render_workflow_run_result(payload: dict[str, object]) -> None:
    """输出工作流运行 ID、版本与节点状态。"""
    run_payload = payload["run"]
    assert isinstance(run_payload, dict)
    console.print(
        f"Run {run_payload['run_id']} · workflow={run_payload['workflow_id']} "
        f"source={run_payload['selection_source']} revision={run_payload['revision']} "
        f"· state={run_payload['state']}"
    )
    executions_payload = payload["executions"]
    assert isinstance(executions_payload, list)
    for execution_payload in executions_payload:
        assert isinstance(execution_payload, dict)
        console.print(
            f"  {execution_payload['node_id']}#{execution_payload['activation_index']} "
            f"{execution_payload['state']} result={execution_payload['result'] or '—'}"
        )


__all__ = ["render_workflow_run_result", "workflow_run_payload"]
