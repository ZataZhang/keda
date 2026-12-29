"""失联直发任务在普通队列重新领取前释放已核对的父子运行。"""

from __future__ import annotations

from typing import TYPE_CHECKING
from pathlib import Path

from backend.core.shared.models.agent_runner import IssueSummary
from backend.core.shared.models.publish_stage import PublishStage
from backend.core.use_cases import agent_runner_factory as factory
from backend.core.use_cases.active_issue_etag_poller import parse_repo_slug_from_issue_url
from backend.core.use_cases.agent_runner_direct_pr_round import read_direct_pr_round
from backend.core.use_cases.agent_runner_git import get_current_branch, get_head_sha, has_changes
from backend.core.use_cases.agent_runner_reclaim import ClaimMarkerDetail
from backend.core.use_cases.delivery_continuation import interrupted_delivery, workspace_identity
from backend.core.use_cases.issue_workspace import has_issue_workspace_binding
from backend.core.use_cases.workflow_execution import WorkflowOutcomeUnknownError

if TYPE_CHECKING:
    from backend.core.use_cases.agent_runner_reconcile import _ReconcilePass


def reconcile_delivery_requeue(
    context: _ReconcilePass, issue: IssueSummary, claim: ClaimMarkerDetail, path: Path | None
) -> None:
    """仅释放尚未产生改动或进入发布的直发首次实现。

    Args:
        context: 持有工单监督锁的对账上下文。
        issue: 当前失联工单。
        claim: 已确认失效的认领。
        path: 对账探测到的原工作树。

    Raises:
        WorkflowOutcomeUnknownError: 无法确认当前认领可安全重新排队。
    """
    assert context.repo_id
    store = factory.create_workflow_run_store()
    root = store.latest_issue_workflow(context.repo_id, issue.number)
    if not root or root.state != "needs_reconciliation":
        return
    pair = interrupted_delivery(store, root)
    if not pair or context.invocation_run != f"workflow:{root.run_id}":
        raise WorkflowOutcomeUnknownError("无法匹配原交付认领，保留待核对。")
    stage = pair.step.inputs.get("publish_stage")
    if stage == PublishStage.NORMAL:
        # 普通交付可在原激活上启动新会话，保留已通过的检查及返工预算。
        return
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
