"""将已失联的内置检查交还常规恢复队列，保留原工作树及历史。"""

from datetime import UTC, datetime

from backend.core.shared.interfaces.workflow import IWorkflowRunStore
from backend.core.shared.models.agent_labels import is_human_controlled
from backend.core.shared.models.agent_runner import IssueSummary, PublishRecoveryResult
from backend.core.shared.models.workflow import WorkflowNodeState, WorkflowRun, WorkflowRunState
from backend.core.use_cases import agent_runner_factory
from backend.core.use_cases.agent_runner_blocked_claim import (
    _acquire_blocked_claim_lock,
    _release_blocked_claim_lock,
    worktree_claim_lock_path,
)
from backend.core.use_cases.agent_runner_claim_lease import (
    _latest_trusted_claim,
    classify_remote_lease,
)
from backend.core.use_cases.agent_runner_git import get_current_branch, get_head_sha
from backend.core.use_cases.agent_runner_issue_control import autopilot_hold_blocks
from backend.core.use_cases.agent_runner_reclaim import is_pid_alive, parse_claim_session
from backend.core.use_cases.agent_runner_workflow import workflow_state_labels
from backend.core.use_cases.agent_runner_worktree_probe import _find_worktree_path_for_issue
from backend.core.use_cases.coordination_heartbeat import current_machine_id
from backend.core.use_cases.issue_recovery import IssueRecovery
from backend.core.use_cases.issue_workspace import resolve_issue_branch


def is_validation_candidate(store: IWorkflowRunStore, run: WorkflowRun) -> bool:
    """仅识别随包交付图的唯一在途检查，未知写操作仍由原图隔离。

    Args:
        store: 当前调度使用的工作流存储。
        run: 待核对的持久运行。

    Returns:
        是否需要进一步核对执行权。
    """
    if (
        not run.issue_number
        or run.workflow_id != "delivery"
        or run.state != "running"
        or run.selection_source not in {"manual", "repository_default", "issue_label"}
        or not run.current_commit
    ):
        return False
    active = [
        step
        for step in store.list_executions(run.run_id)
        if step.state not in {"succeeded", "failed"}
    ]
    return (
        len(active) == 1
        and active[0].node_id == "check"
        and active[0].state == "running"
        and run.frozen_definition
        == agent_runner_factory.create_workflow_definition_service().builtin("delivery")
    )


def _check_identity(recovery: IssueRecovery, run: WorkflowRun, issue: IssueSummary) -> int:
    context = recovery.context
    record, claim, lease = _latest_trusted_claim(recovery.client, issue.number)
    if (
        issue.state.lower() != "open"
        or is_human_controlled(issue.labels)
        or issue.url != run.trigger_inputs.get("url")
        or issue.number != run.issue_number
        or context.repo_id != run.repository_id
        or autopilot_hold_blocks(repo_id=context.repo_id, issue_number=issue.number)
        or parse_claim_session(record.body) != f"workflow:{run.run_id}"
        or not lease
        or lease.machine_id != current_machine_id()
        or claim.pid <= 0
        or is_pid_alive(claim.pid)
        or classify_remote_lease(
            updated_at=record.updated_at, lease=lease, now=datetime.now(UTC)
        ).state
        != "expired"
    ):
        raise RuntimeError("未确认本机检查已中断，保留原工作流。")
    return record.comment_id


def recover_validation(
    recovery: IssueRecovery, store: IWorkflowRunStore, run: WorkflowRun, issue: IssueSummary
) -> PublishRecoveryResult:
    """在调用方的工单监督锁内核对工作流、工作树及认领，按既有预算恢复。

    Args:
        recovery: 当前仓库的恢复服务。
        store: 工作流存储及执行权持有者。
        run: 待核对的原交付图。
        issue: 最新工单状态。

    Returns:
        交还队列的结果。

    Raises:
        RuntimeError: 执行权、工作树或工单状态无法确认。
    """
    context = recovery.context
    config = context.config
    if not store.claim_run(run.run_id):
        raise RuntimeError("原工作流仍有执行者。")
    try:
        if store.latest_issue_workflow(
            context.repo_id, issue.number
        ) != run or not is_validation_candidate(store, run):
            raise RuntimeError("原检查已变化。")
        previous = _check_identity(recovery, run, issue)
        step = next(step for step in store.list_executions(run.run_id) if step.state == "running")
        attempts = [
            attempt for attempt in store.list_attempts(run.run_id) if attempt.state == "running"
        ]
        if len(attempts) != 1 or attempts[0].execution_id != step.execution_id:
            raise RuntimeError("无法确认原检查尝试。")
        path = _find_worktree_path_for_issue(context.repo_path, issue, config, recovery.runner)
        lock = worktree_claim_lock_path(path)
        _acquire_blocked_claim_lock(lock, issue.number)
        try:
            if (
                get_current_branch(path, recovery.runner)
                != resolve_issue_branch(context.repo_path, issue, worktree_path=path)
                or get_head_sha(path, recovery.runner) != run.current_commit
            ):
                raise RuntimeError("原检查分支或提交已变化。")
            labels = workflow_state_labels(config)
            state = set(issue.labels).intersection(labels)
            if state == {config.labels.running}:
                result = recovery.recover_running(issue, expected_claim=previous)
            elif state == {config.labels.ready}:
                # 定向 run 可能在进入工作流调度前已完成远端对账。
                result = PublishRecoveryResult(
                    issue.number, "", "", "", False, detail="已解除中断检查占用，任务已排队。"
                )
            else:
                raise RuntimeError("任务已不在执行或排队状态。")
            fresh = recovery.client.get_issue(issue.number)
            if (
                set(fresh.labels).intersection(labels) != {config.labels.ready}
                or _check_identity(recovery, run, fresh) != previous
            ):
                raise RuntimeError("执行权发生变化，停止恢复。")
            store.finish_execution(
                step.model_copy(
                    update={
                        "state": WorkflowNodeState.FAILED,
                        "result": "failed",
                        "updated_at": datetime.now(UTC).isoformat(),
                    }
                ),
                [],
                WorkflowRunState.FAILED,
                attempt_id=attempts[0].attempt_id,
                attempt_error="检查进程退出且租约过期，已交还恢复队列。",
            )
            return result
        finally:
            _release_blocked_claim_lock(lock)
    finally:
        store.release_run(run.run_id)
