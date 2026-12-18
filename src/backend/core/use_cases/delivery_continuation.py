"""从持久交付图识别原节点。仅在运行权、工作树和冻结输入均核实后接续。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
from pathlib import Path

from backend.core.shared.interfaces.workflow import IWorkflowRunStore
from backend.core.shared.models.agent_runner import IssueSummary, AppConfig
from backend.core.shared.models.publish_stage import PublishStage
from backend.core.shared.models.workflow import WorkflowNodeExecution, WorkflowRun
from backend.core.use_cases.agent_execution_request import AgentExecutionRequest
from backend.core.use_cases.agent_runner_commit import worktree_change_fingerprint
from backend.core.use_cases.agent_runner_git import get_current_branch, get_head_sha, has_changes
from backend.core.use_cases.agent_runner_session_store import load_agent_session_record
from backend.core.use_cases.workflow_execution import WorkflowOutcomeUnknownError

ORPHANED_DELIVERY = "原执行进程已退出，请核对工作树及远端操作。"


def workspace_identity(path: Path) -> str:
    """核对同一工作树，不将本机绝对路径带入运行历史。"""
    return sha256(str(path.resolve()).encode("utf-8")).hexdigest()


def execution_identity(request: AgentExecutionRequest) -> str:
    """仅持久化模型选择与检查命令的摘要，避免在节点详情暴露命令参数。"""
    settings = (request.model_selection, request.config.runner.verification_commands)
    return sha256(repr(settings).encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class DeliveryContinuation:
    """唯一仍在途的交付入口与提交子图，两个节点必须同时保留身份。"""

    root: WorkflowRun
    entry: WorkflowNodeExecution
    child: WorkflowRun
    step: WorkflowNodeExecution
    interruptions: int

    def validate_claim(
        self, fresh: IssueSummary, config: AppConfig, publish_stage: PublishStage
    ) -> None:
        """认领前确认工单仍可领取且原图未被替换。"""
        from backend.core.use_cases.agent_runner_factory import (
            load_delivery_steps,
            create_workflow_run_store,
        )
        from backend.core.use_cases.workflow_definitions import with_workflow_revision

        store = create_workflow_run_store()
        if (
            config.labels.ready not in fresh.labels
            or config.labels.running in fresh.labels
            or self.child.frozen_definition != with_workflow_revision(load_delivery_steps("commit"))
            or store.latest_issue_workflow(self.root.repository_id, fresh.number) != self.root
            or interrupted_delivery(store, self.root) != self
            or publish_stage != PublishStage.NORMAL
        ):
            raise WorkflowOutcomeUnknownError("工单已被接管或交付定义发生变化。")

    def validate_workspace(self, request: AgentExecutionRequest) -> None:
        """恢复前及重新认领后都核对原分支、提交、档位、执行器和会话。"""
        inputs = self.step.inputs
        path = request.worktree_path
        expected_head = inputs.get("commit_sha") or self.child.current_commit
        if (
            self.interruptions + int(inputs["recovery_attempt"])
            > request.config.runner.max_recovery_attempts
            or not self.child.current_commit
            or request.before_sha != self.child.current_commit
            or not request.expected_branch
            or request.expected_branch != self.child.trigger_inputs.get("branch")
            or get_current_branch(path, request.process_runner) != request.expected_branch
            or get_head_sha(path, request.process_runner) != expected_head
            or request.publish_stage.value != inputs.get("publish_stage")
            or request.selected_agent != self.child.trigger_inputs.get("agent")
            or workspace_identity(path) != self.child.trigger_inputs.get("worktree")
            or execution_identity(request) != self.child.trigger_inputs.get("execution_identity")
            or request.issue.title != self.child.trigger_inputs.get("title")
            or request.issue.url != self.root.trigger_inputs.get("url")
            or request.issue.body != self.child.trigger_inputs.get("body")
            or request.issue.state.upper() != "OPEN"
        ):
            raise WorkflowOutcomeUnknownError(
                "交付身份、分支、提交或档位已变化，保留原节点待核对。"
            )
        if self.step.node_id == "check":
            if inputs.get("worktree_digest") != worktree_change_fingerprint(
                path, request.process_runner
            ):
                raise WorkflowOutcomeUnknownError("检查输入已变化，保留原节点待核对。")
        elif self.step.node_id == "verifier":
            if (
                not inputs.get("commit_sha")
                or inputs.get("reexecute_evidence") != request.config.validation.reexecute_commands
                or inputs.get("independent_review") is not True
                or has_changes(path, request.process_runner)
            ):
                raise WorkflowOutcomeUnknownError("验证目标缺少已确认提交或存在未提交修改。")
        elif self.step.node_id == "implement":
            session = load_agent_session_record(path, request.selected_agent)
            if (
                not session
                or session.issue_number != request.issue.number
                or datetime.fromisoformat(session.updated_at)
                < datetime.fromisoformat(self.step.created_at)
                or request.latest_implementation_session() != session.session_id
            ):
                raise WorkflowOutcomeUnknownError("没有属于原执行的可续传会话，禁止重新启动编码。")


def _interrupted_step(store: IWorkflowRunStore, run: WorkflowRun) -> WorkflowNodeExecution | None:
    """只接受确认原进程退出的唯一在途尝试，不重放人工停止及结果不明的写入。"""
    if run.state != "needs_reconciliation" or run.selection_source != "builtin_default":
        return None
    unfinished = [
        step
        for step in store.list_executions(run.run_id)
        if step.state in {"pending", "waiting", "needs_reconciliation", "running"}
    ]
    if len(unfinished) != 1:
        return None
    step = unfinished[0]
    if (
        step.state != "needs_reconciliation"
        or (step.checkpoint or {}).get("reconciliation_reason") != ORPHANED_DELIVERY
    ):
        return None
    attempts = [
        attempt
        for attempt in store.list_attempts(run.run_id)
        if attempt.execution_id == step.execution_id
    ]
    if (
        not attempts
        or attempts[-1].state != "unknown"
        or attempts[-1].error_summary != ORPHANED_DELIVERY
    ):
        return None
    return step


def interrupted_delivery(
    store: IWorkflowRunStore, root: WorkflowRun
) -> DeliveryContinuation | None:
    """将主图原激活和唯一活跃提交子图配对，不按工单号猜测所属调用。"""
    if root.workflow_id != "delivery" or not root.issue_number:
        return None
    entry = _interrupted_step(store, root)
    if not entry or entry.node_id != "implement":
        return None
    children = [
        child
        for child in store.list_active_runs(root.repository_id)
        if child.trigger_inputs.get("parent_run_id") == root.run_id
    ]
    if len(children) != 1:
        return None
    child = children[0]
    if (
        child.workflow_id != "commit-stages"
        or child.issue_number is not None
        or child.trigger_inputs.get("issue_number") != root.issue_number
        or child.trigger_inputs.get("parent_execution_id") != entry.execution_id
        or not child.trigger_inputs.get("worktree")
    ):
        return None
    step = _interrupted_step(store, child)
    if not step or step.node_id not in {"implement", "check", "verifier"}:
        return None
    recovery = step.inputs.get("recovery_attempt")
    maximum = step.inputs.get("max_recovery_attempts")
    if type(recovery) is not int or type(maximum) is not int or not 0 <= recovery <= maximum:
        return None
    if step.node_id == "verifier" and not (step.checkpoint or {}).get("verification_ready"):
        return None
    interruptions = sum(
        attempt.state == "unknown" and attempt.error_summary == ORPHANED_DELIVERY
        for attempt in store.list_attempts(child.run_id)
    )
    if interruptions > maximum - recovery:
        return None
    return DeliveryContinuation(root, entry, child, step, interruptions)
