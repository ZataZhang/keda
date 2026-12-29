"""PR 监督的「单次判定」与「单次修复」两个独立 core 用例。

本模块把原先藏在监督节点内部的修复循环拆成两个可单独调用的用例：

- :func:`evaluate_pr_supervision_once` 只做一次 PR 审查判定，**不修改** PR 分支，
  返回结构化判定（通过 / 等检查 / 需修复 / 需变基 / 需解冲突 / 转人工 / 失败）。
- :func:`execute_pr_rework_once` 只执行一次修复（修复 / 变基 / 解冲突）并推送新提交。

拆分之后，「是否修复」由**工作流连线**决定：工作流能力
``runner.post_pr_supervisor`` 只消费判定结果并输出分支；工作流定义里接了
``runner.repair_pr`` 才会真正进入修复，没接就把「需要修复」转交人工。
本模块不再读取任何全局开关或 Issue 策略标记。

修复轮数上限（``post_pr_supervisor.max_repair_attempts``）与同一 ``head_sha``
的幂等去重仍在本模块内兜底，避免上游主干本身失败时无限重试。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

from backend.core.shared.interfaces.agent_runner import (
    IGitHubClient,
    IProcessRunner,
)
from backend.core.shared.models.agent_labels import is_human_controlled
from backend.core.shared.models.agent_runner import (
    AppConfig,
    FindingDetail,
    IssueSummary,
    PullRequestContext,
)
from backend.core.use_cases.agent_runner_events import (
    parse_latest_pending_rework_marker,
    rework_request_key,
)
from backend.core.use_cases.agent_runner_git import (
    has_changes,
    stash_worktree_changes,
)
from backend.core.use_cases.agent_runner_issue_control import (
    autopilot_hold_blocks,
)
from backend.core.use_cases.backlog_ci_delivery import (
    REBASE_ACTIONS,
    count_ci_repair_rounds,
    count_rebase_rounds,
    enqueue_approved_auto_repair,
)
from backend.core.use_cases.pr_supervisor import (
    build_supervisor_result_comment,
    execute_rebase,
    execute_repair,
    guard_supervisor_action_for_pr_state,
    run_post_pr_supervisor_cycle,
)
from backend.core.use_cases.pr_supervisor_messages import (
    build_rebase_repair_complete_comment,
)
from backend.core.use_cases.run_agent_once import (
    get_head_sha,
    resolve_repair_agent,
)

_logger = logging.getLogger(__name__)

#: 判定结果：无需修复，可交人工或进入合并队列。
DECISION_APPROVED = "approved"
#: 判定结果：PR 检查尚未就绪，应回到等待检查节点。
DECISION_WAIT_FOR_CHECKS = "wait_for_checks"
#: 判定结果：需要修复 PR 分支（CI 失败范围）。
DECISION_REPAIR_CI = "repair_ci"
#: 判定结果：需要修复 PR 分支（代码审查范围）。
DECISION_REPAIR_REVIEW = "repair_review"
#: 判定结果：需要变基。
DECISION_REBASE = "rebase"
#: 判定结果：需要解决冲突。
DECISION_RESOLVE_CONFLICT = "resolve_conflict"
#: 判定结果：需要人工介入。
DECISION_BLOCKED = "blocked"
#: 判定结果：监督判定失败。
DECISION_FAILED = "failed"

#: 需要修复类判定的集合；这些判定可由独立修复节点消费。
REPAIR_DECISIONS = frozenset(
    {
        DECISION_REPAIR_CI,
        DECISION_REPAIR_REVIEW,
        DECISION_REBASE,
        DECISION_RESOLVE_CONFLICT,
    }
)

#: 修复类判定对应的 rework marker action。
_REWORK_ACTION_BY_DECISION = {
    DECISION_REPAIR_CI: "repair_pr_branch",
    DECISION_REPAIR_REVIEW: "repair_pr_branch",
    DECISION_REBASE: "rebase_pr_branch",
    DECISION_RESOLVE_CONFLICT: "resolve_conflict",
}


@dataclass(frozen=True)
class PrSupervisionDecision:
    """一次 PR 监督判定的结构化结果。

    Attributes:
        decision: 判定结论，取本模块的 ``DECISION_*`` 常量之一。
        summary: 判定摘要，供 Issue 评论与工作流输出使用。
        head_sha: 判定所基于的 PR head SHA。
        repair_scope: 修复范围（``ci`` 或 ``code_review``），仅修复类判定有意义。
        findings: 本轮的具体问题清单，仅修复类判定有意义。
        pr_branch: PR 分支名。
    """

    decision: str
    summary: str = ""
    head_sha: str | None = None
    repair_scope: str = "ci"
    findings: tuple[FindingDetail, ...] = ()
    pr_branch: str = ""

    @property
    def needs_repair(self) -> bool:
        """返回该判定是否属于可由独立修复节点消费的类型。"""
        return self.decision in REPAIR_DECISIONS


@dataclass(frozen=True)
class PrReworkOutcome:
    """一次 PR 修复执行的结果。

    Attributes:
        applied: 是否真的执行了修复并推送了新提交。
        head_sha: 修复后的提交 SHA；未执行时为原 head。
        detail: 人类可读的说明。
    """

    applied: bool
    head_sha: str | None
    detail: str
    pending_action: str = ""
    request_key: str | None = None


def map_supervisor_action_to_decision(action_result: object) -> str:
    """把 Supervisor Agent 的原始动作映射为节点化判定结论。

    Args:
        action_result: 带 ``action`` 与 ``repair_scope`` 属性的判定结果。

    Returns:
        本模块的 ``DECISION_*`` 之一。
    """
    action = getattr(action_result, "action", "")
    repair_scope = getattr(action_result, "repair_scope", "ci")
    if action == "approve_for_human_review":
        return DECISION_APPROVED
    if action == "wait_for_checks":
        return DECISION_WAIT_FOR_CHECKS
    if action == "request_human_input":
        return DECISION_BLOCKED
    if action == "mark_failed":
        return DECISION_FAILED
    if action == "rebase_pr_branch":
        return DECISION_REBASE
    if action == "resolve_conflict":
        return DECISION_RESOLVE_CONFLICT
    if action == "repair_pr_branch":
        if repair_scope == "code_review":
            return DECISION_REPAIR_REVIEW
        return DECISION_REPAIR_CI
    return DECISION_BLOCKED


def evaluate_pr_supervision_once(
    *,
    issue: IssueSummary,
    worktree_path: Path,
    config: AppConfig,
    github_client: IGitHubClient,
    process_runner: IProcessRunner,
    pr_context: PullRequestContext,
    supervisor_agent: str,
    builder_agent: str | None = None,
    repo_id: str | None = None,
    cycle: int = 1,
    instructions: str = "",
) -> PrSupervisionDecision:
    """执行一次 PR 监督判定，**不修改** PR 分支。

    判定只读：脏工作树会被临时 stash 后立即恢复，判定结束后工作树回到原状。
    是否执行修复由调用方（工作流连线）决定。

    Args:
        issue: 待监督的 Issue。
        worktree_path: 该 Issue 的隔离工作树。
        config: 应用配置。
        github_client: GitHub 端口。
        process_runner: 进程执行器。
        pr_context: 当前 PR 上下文。
        supervisor_agent: 执行判定的 supervisor Agent。
        builder_agent: 本次实现者；用于排除监督候选，保证监督独立性。
        repo_id: 注册表仓库 ID；人工接管闸门按它查询，查不到按有闸门处理。
        cycle: 本次判定轮次编号，用于事件标记。
        instructions: 当前工作流节点的补充审查要求。

    Returns:
        本次判定的结构化结果。
    """
    if is_human_controlled(issue.labels) or autopilot_hold_blocks(
        repo_id=repo_id, issue_number=issue.number
    ):
        _logger.info(
            "Issue #%d is under manual takeover hold; post-PR supervisor not started.",
            issue.number,
        )
        return PrSupervisionDecision(
            decision=DECISION_BLOCKED,
            summary="Issue 处于人工接管闸门，本轮不做自动监督判定。",
            head_sha=pr_context.head_sha,
            pr_branch=pr_context.branch,
        )

    if pr_context.mergeable is False and not has_changes(worktree_path, process_runner):
        return PrSupervisionDecision(
            decision=DECISION_RESOLVE_CONFLICT,
            summary="平台确认分支冲突，先变基再按新提交复核检查和审查意见。",
            head_sha=pr_context.head_sha,
            pr_branch=pr_context.branch,
        )
    if (
        pr_context.checks_state == "FAILURE"
        and pr_context.required_base_update == config.git.base_branch
        and pr_context.required_base_update
        and not has_changes(worktree_path, process_runner)
    ):
        return PrSupervisionDecision(
            decision=DECISION_REBASE,
            summary="当前 CI 明确要求同步目标分支，平台已确认基线落后，变基后复查。",
            head_sha=pr_context.head_sha,
            pr_branch=pr_context.branch,
        )
    stashed = False
    if has_changes(worktree_path, process_runner):
        stashed = stash_worktree_changes(worktree_path, process_runner, cycle)
        if not stashed:
            github_client.comment_issue(
                issue.number,
                build_supervisor_result_comment(
                    action="dirty_worktree_before_supervisor",
                    supervisor=supervisor_agent,
                    summary=(
                        "Worktree has uncommitted changes before read-only "
                        "supervisor cycle. Could not auto-stash; moving to blocked."
                    ),
                    findings_counts={},
                    verification_status="",
                    head_sha=pr_context.head_sha,
                    cycle=cycle,
                ),
            )
            return PrSupervisionDecision(
                decision=DECISION_BLOCKED,
                summary="工作树在只读监督判定前存在未提交变更且无法自动 stash。",
                head_sha=pr_context.head_sha,
                pr_branch=pr_context.branch,
            )
        github_client.comment_issue(
            issue.number,
            build_supervisor_result_comment(
                action="dirty_worktree_auto_stashed",
                supervisor=supervisor_agent,
                summary=(
                    "Worktree had uncommitted changes before read-only "
                    f"supervisor cycle. Auto-stashed them to continue cycle {cycle}."
                ),
                findings_counts={},
                verification_status="",
                head_sha=pr_context.head_sha,
                cycle=cycle,
            ),
        )

    try:
        action_result = run_post_pr_supervisor_cycle(
            issue=issue,
            worktree_path=worktree_path,
            config=config,
            github_client=github_client,
            process_runner=process_runner,
            pr_context=pr_context,
            supervisor_agent=supervisor_agent,
            builder_agent=builder_agent,
            instructions=instructions,
            cycle=cycle,
        )
    finally:
        if stashed:
            # 只读判定结束后立即恢复工作树；判定本身不留下任何改动。
            process_runner.run(
                ["git", "stash", "pop"],
                cwd=worktree_path,
                check=False,
            )

    action_result = guard_supervisor_action_for_pr_state(action_result, pr_context)
    decision = map_supervisor_action_to_decision(action_result)
    if decision == DECISION_APPROVED and has_changes(worktree_path, process_runner):
        github_client.comment_issue(
            issue.number,
            build_supervisor_result_comment(
                action="dirty_read_only_supervisor",
                supervisor=supervisor_agent,
                summary="Read-only supervisor left uncommitted changes. Moving to blocked.",
                findings_counts={},
                verification_status="",
                head_sha=pr_context.head_sha,
                cycle=cycle,
            ),
        )
        return PrSupervisionDecision(
            decision=DECISION_BLOCKED,
            summary="只读监督在工作树留下未提交变更，不能进入人工验收。",
            head_sha=pr_context.head_sha,
            pr_branch=pr_context.branch,
        )
    return PrSupervisionDecision(
        decision=decision,
        summary=action_result.summary,
        head_sha=pr_context.head_sha,
        repair_scope=action_result.repair_scope,
        findings=action_result.findings_detail,
        pr_branch=pr_context.branch,
    )


def execute_pr_rework_once(
    *,
    issue: IssueSummary,
    worktree_path: Path,
    config: AppConfig,
    github_client: IGitHubClient,
    process_runner: IProcessRunner,
    pr_context: PullRequestContext,
    decision: PrSupervisionDecision,
    supervisor_agent: str,
    executor_agent: str | None = None,
    resume_pending: bool = False,
) -> PrReworkOutcome:
    """执行一次 PR 修复 / 变基 / 解冲突并推送新提交。

    修复轮数上限（``post_pr_supervisor.max_repair_attempts``）与同一
    ``head_sha`` 的幂等去重在此兜底：超限或同一提交已请求过修复时拒绝执行，
    返回 ``applied=False``，由调用方转交人工。

    Args:
        issue: 待修复的 Issue。
        worktree_path: 该 Issue 的隔离工作树。
        config: 应用配置。
        github_client: GitHub 端口。
        process_runner: 进程执行器。
        pr_context: 当前 PR 上下文。
        decision: 上游判定结果；必须是修复类判定。
        supervisor_agent: supervisor Agent（``repair_agent=self`` 时也是修复者）。
        resume_pending: 仅在重新认领原失败节点时复用未完成的同一修复请求。
        executor_agent: 本次实现者；``repair_agent='executor'`` 时作为修复者。

    Returns:
        本次修复执行结果。
    """
    if not decision.needs_repair:
        return PrReworkOutcome(
            applied=False,
            head_sha=pr_context.head_sha,
            detail=f"判定 {decision.decision} 不需要修复。",
        )

    if is_human_controlled(github_client.get_issue(issue.number).labels):
        return PrReworkOutcome(
            applied=False, head_sha=pr_context.head_sha, detail="人工已接管，停止修复。"
        )

    action = _REWORK_ACTION_BY_DECISION[decision.decision]
    if pr_context.mergeable is False:
        action = "resolve_conflict"
    syncing = action in REBASE_ACTIONS
    policy = config.post_pr_supervisor
    max_repair = max(0, policy.max_rebase_rounds if syncing else policy.max_repair_attempts)
    repair_agent = resolve_repair_agent(
        config.post_pr_supervisor.repair_agent,
        issue=issue,
        config=config,
        reviewing_agent=supervisor_agent,
        executor_agent=executor_agent,
    )
    comments = github_client.list_issue_comments(issue.number, require_success=True)
    repair_rounds = count_rebase_rounds(comments) if syncing else count_ci_repair_rounds(comments)
    pending_rework = parse_latest_pending_rework_marker(comments) if resume_pending else None
    if pending_rework and (
        pending_rework.head_sha != pr_context.head_sha
        or pending_rework.pr_branch != pr_context.branch
        or pending_rework.action != action
        and not (syncing and pending_rework.action in REBASE_ACTIONS)
    ):
        raise RuntimeError("待处理的返工请求与原任务不一致。")
    if repair_rounds - int(pending_rework is not None) >= max_repair:
        reason = (
            "变基" if syncing else ""
        ) + f"修复轮数已耗尽（{repair_rounds}/{max_repair}）；停止新的自动修复。"
        github_client.comment_issue(
            issue.number,
            build_supervisor_result_comment(
                action="max_rebase_exceeded" if syncing else "max_repair_exceeded",
                supervisor=supervisor_agent,
                summary=reason,
                findings_counts={},
                verification_status="",
                head_sha=pr_context.head_sha,
                cycle=repair_rounds + 1,
            ),
        )
        return PrReworkOutcome(
            applied=False,
            head_sha=pr_context.head_sha,
            detail=reason,
        )

    if syncing and resume_pending and not pending_rework:
        raise RuntimeError("缺少对应的变基意图，禁止自动继续。")
    if not pending_rework:
        enqueued, enqueue_detail = enqueue_approved_auto_repair(
            issue=issue,
            pr_context=pr_context,
            config=config,
            github_client=github_client,
            pr_branch=pr_context.branch,
            execution_owner="supervisor",
            action=action,
        )
        if not enqueued:
            return PrReworkOutcome(
                applied=False,
                head_sha=pr_context.head_sha,
                detail=enqueue_detail,
            )

        pending_rework = parse_latest_pending_rework_marker(
            github_client.list_issue_comments(issue.number)
        )
    if syncing:
        if resume_pending:
            from backend.core.use_cases.agent_runner_worktree_branch import _ensure_worktree_branch
            from backend.core.use_cases.pr_supervisor import matches_interrupted_rebase

            if matches_interrupted_rebase(
                worktree_path, process_runner, pr_context.branch, pr_context.head_sha
            ):
                _ensure_worktree_branch(
                    worktree_path, pr_context.branch, issue, config, process_runner
                )
                if get_head_sha(worktree_path, process_runner) == pr_context.head_sha:
                    raise RuntimeError("中断的变基未取得进展，停止重复执行。")
        verification_results = execute_rebase(
            issue=issue,
            worktree_path=worktree_path,
            config=config,
            process_runner=process_runner,
            pr_branch=pr_context.branch,
            expected_head=pr_context.head_sha,
            supervisor_agent=supervisor_agent,
            github_client=github_client,
            model_selection=None,
        )
    else:
        verification_results = execute_repair(
            issue=issue,
            worktree_path=worktree_path,
            config=config,
            process_runner=process_runner,
            pr_branch=pr_context.branch,
            expected_head=pr_context.head_sha,
            repair_agent=repair_agent,
            github_client=github_client,
            pr_url=pr_context.pr_url,
            findings=decision.findings,
            model_selection=None,
        )
    completed_head = get_head_sha(worktree_path, process_runner)
    if syncing:
        if (
            not completed_head
            or completed_head == pr_context.head_sha
            or any(result.return_code for result in verification_results)
        ):
            return PrReworkOutcome(
                False, completed_head, "变基未产生已验证的新提交，停止重复执行。"
            )
        return PrReworkOutcome(
            True,
            completed_head,
            "等待平台核对变基后的提交与可合并性。",
            action,
            rework_request_key(pending_rework) if pending_rework else None,
        )
    github_client.comment_issue(
        issue.number,
        build_rebase_repair_complete_comment(
            action=action,
            head_sha=completed_head,
            rework_request_key=(rework_request_key(pending_rework) if pending_rework else None),
            verification_passed=all(result.return_code == 0 for result in verification_results),
        ),
    )
    return PrReworkOutcome(
        applied=True,
        head_sha=completed_head,
        detail=f"已推送修复提交 {completed_head[:12] if completed_head else ''}。",
    )


__all__ = [
    "DECISION_APPROVED",
    "DECISION_BLOCKED",
    "DECISION_FAILED",
    "DECISION_REBASE",
    "DECISION_REPAIR_CI",
    "DECISION_REPAIR_REVIEW",
    "DECISION_RESOLVE_CONFLICT",
    "DECISION_WAIT_FOR_CHECKS",
    "REPAIR_DECISIONS",
    "PrReworkOutcome",
    "PrSupervisionDecision",
    "evaluate_pr_supervision_once",
    "execute_pr_rework_once",
    "map_supervisor_action_to_decision",
]
