"""在交付主图的认领下推进监督子图，等待期间不占用执行进程。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from backend.core.shared.models.workflow import (
    WorkflowCapability,
    WorkflowNodeKind,
    WorkflowNodeState,
    WorkflowRunState,
)
from backend.core.use_cases.workflow_execution import (
    WorkflowExecutionContext,
    WorkflowExecutionOutcome,
    WorkflowInvocationPlan,
    WorkflowOutcomeUnknownError,
)

if TYPE_CHECKING:
    from backend.engines.agent_runner.workflow_runtime import WorkflowRuntimeContext

SUPERVISION_CAPABILITY = WorkflowCapability(
    id="delivery.supervise",
    version="1",
    name="执行监督子图",
    kind=WorkflowNodeKind.TOOL,
    description="接续本次发布的 PR 监督运行",
    recovery="resume_child",
    inputs={"supervision_run_id": "监督运行编号"},
    outputs={"passed": "监督完成", "waiting": "等待检查", "failed": "监督未通过"},
)


@dataclass(frozen=True)
class DeliverySupervision:
    """首次发布与后台恢复共用同一个监督入口。"""

    runtime: WorkflowRuntimeContext

    def prepare(self, context: WorkflowExecutionContext) -> WorkflowInvocationPlan:
        """在实际推进前核实父子运行和工单归属。"""
        return WorkflowInvocationPlan(execute=lambda: self._advance(context))

    def _advance(self, context: WorkflowExecutionContext) -> WorkflowExecutionOutcome:
        from backend.core.use_cases.agent_runner_factory import (
            create_workflow_execution_service,
            create_workflow_run_store,
        )

        parent = context.run
        child_id = context.inputs.get("supervision_run_id")
        store = create_workflow_run_store()
        child = store.get_run(child_id) if isinstance(child_id, str) else None
        if (
            parent.selection_source != "builtin_default"
            or parent.workflow_id != "delivery"
            or self.runtime.issue is None
            or self.runtime.issue.number != parent.issue_number
            or self.runtime.repository_id != parent.repository_id
            or child is None
            or not child.is_supervision_child
            or child.repository_id != parent.repository_id
            or child.trigger_inputs.get("issue_number") != parent.issue_number
            or child.trigger_inputs.get("parent_run_id") != parent.run_id
        ):
            raise WorkflowOutcomeUnknownError("无法确认本次交付关联的监督运行，请核对 PR。")
        service = create_workflow_execution_service(self.runtime)
        completed = (
            child
            if self.runtime.recovered_execution_id == context.execution.execution_id
            else service.process_run(
                child.run_id,
                self.runtime.repository_root,
                force_waiting=True,
                propagate_failure=True,
                owner_run_id=parent.run_id,
                explicit_resume=context.explicit_resume,
            )
        )
        outputs = {"supervision_run_id": child.run_id}
        if completed.state == WorkflowRunState.WAITING:
            for step in store.list_executions(child.run_id):
                if step.state == WorkflowNodeState.WAITING and step.deadline and step.resume_after:
                    return WorkflowExecutionOutcome(
                        state="waiting",
                        result="waiting",
                        outputs=outputs,
                        checkpoint=outputs,
                        resume_after=step.resume_after,
                        deadline=step.deadline,
                        current_commit=completed.current_commit,
                    )
        if completed.state not in {
            WorkflowRunState.SUCCEEDED,
            WorkflowRunState.FAILED,
            WorkflowRunState.CANCELLED,
        }:
            raise WorkflowOutcomeUnknownError(f"监督运行 {child.run_id} 尚未核实，请核对 PR。")
        return WorkflowExecutionOutcome(
            result="passed" if completed.state == WorkflowRunState.SUCCEEDED else "failed",
            outputs=outputs,
            current_commit=completed.current_commit,
        )
