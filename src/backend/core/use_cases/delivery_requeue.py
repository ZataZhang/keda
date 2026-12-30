"""普通队列重新领取前复核交付的进程、会话及外部写入。"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from backend.core.shared.models.agent_runner import IssueSummary
from backend.core.shared.models.publish_stage import PublishStage
from backend.core.use_cases import agent_runner_factory as factory
from backend.core.use_cases.active_issue_etag_poller import parse_repo_slug_from_issue_url
from backend.core.use_cases.agent_execution_request import AgentExecutionRequest
from backend.core.use_cases.agent_model_selection import resolve_implementation_model_selection
from backend.core.use_cases.agent_runner_direct_pr_round import read_direct_pr_round
from backend.core.use_cases.agent_runner_git import get_current_branch, get_head_sha, has_changes
from backend.core.use_cases.agent_runner_reclaim import ClaimMarkerDetail
from backend.core.use_cases.delivery_continuation import interrupted_delivery, workspace_identity
from backend.core.use_cases.issue_workspace import has_issue_workspace_binding, resolve_issue_branch
from backend.core.use_cases.workflow_execution import WorkflowOutcomeUnknownError

if TYPE_CHECKING:
    from backend.core.use_cases.agent_runner_reconcile import _ReconcilePass


@dataclass(frozen=True)
class DeliveryRequeueProbe:
    """旧认领的工作树探测结果，已有续传会话时不得取消直发主图。"""

    claim: ClaimMarkerDetail
    path: Path | None
    resume: bool


def reconcile_delivery_requeue(
    context: _ReconcilePass, issue: IssueSummary, probe: DeliveryRequeueProbe
) -> bool:
    """核实原发布会话或释放未写入的直发首次实现，返回是否应接续原审核。

    Args:
        context: 持有工单监督锁的对账上下文。
        issue: 当前失联工单。
        probe: 对账已确认的旧认领、工作树及会话判定。

    Raises:
        WorkflowOutcomeUnknownError: 无法确认当前认领可安全重新排队。
    """
    claim, path = probe.claim, probe.path
    assert context.repo_id
    store = factory.create_workflow_run_store()
    root = store.latest_issue_workflow(context.repo_id, issue.number)
    if not root or root.state != "needs_reconciliation":
        return False
    pair = interrupted_delivery(store, root)
    if probe.resume and (not pair or not pair.resumes_publication):
        return False
    if not pair or context.invocation_run != f"workflow:{root.run_id}":
        raise WorkflowOutcomeUnknownError("无法匹配原交付认领，保留待核对。")
    if pair.resumes_publication:
        if not path or not claim.agent or context.pid_alive(claim.pid):
            raise WorkflowOutcomeUnknownError("审核工作树或进程归属不明。")
        request = AgentExecutionRequest(
            selected_agent=claim.agent,
            issue=issue,
            config=context.config,
            worktree_path=path,
            process_runner=context.process_runner,
            before_sha=pair.expected_head,
            expected_branch=resolve_issue_branch(context.repo_path, issue, worktree_path=path),
            github_client=context.github_client,
            repo_id=context.repo_id,
            model_selection=resolve_implementation_model_selection(
                claim.agent, context.config, issue=issue
            ),
        )
        pair.validate_workspace(request)
        return True
    stage = pair.step.inputs.get("publish_stage")
    if stage == PublishStage.NORMAL:
        # 普通交付可在原激活上启动新会话，保留已通过的检查及返工预算。
        return False
    branch = pair.child.trigger_inputs.get("branch")
    if (
        context.pid_alive(claim.pid)
        or stage != PublishStage.DIRECT
        or pair.step.node_id != "implement"
        or pair.step.inputs.get("recovery_attempt") != 0
        or pair.expected_head != pair.child.current_commit
        or pair.child.trigger_inputs.get("agent") != claim.agent
        or root.trigger_inputs.get("url") != issue.url
        or not path
        or workspace_identity(path) != pair.child.trigger_inputs.get("worktree")
        or not isinstance(branch, str)
        or not has_issue_workspace_binding(path, issue, branch)
        or get_current_branch(path, context.process_runner) != branch
        or get_head_sha(path, context.process_runner) != pair.expected_head
        or has_changes(path, context.process_runner)
    ):
        raise WorkflowOutcomeUnknownError("无法确认原实现工作树安全，保留待核对。")
    publication = read_direct_pr_round(context.github_client, issue)
    repository = parse_repo_slug_from_issue_url(issue.url)
    ledger = factory.create_runner_recovery_store()
    if (
        not publication
        or publication.round != str(context.claim_comment_id)
        or publication.abandoned
        or publication.head
        or publication.label not in issue.labels
        or not repository
        or any(
            ledger.list_unresolved_operations(f"repo:{key}:issue:{issue.number}")
            for key in {repository, context.repo_id}
        )
    ):
        raise WorkflowOutcomeUnknownError("直发轮次或外部操作尚未核实，保留待核对。")
    assert context.confirm_recovery
    context.confirm_recovery()
    store.retire_interrupted_steps([pair.entry, pair.step])
    return False
