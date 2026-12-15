"""Realistic Validation review 阶段的 daemon 软门禁。"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from pathlib import Path

from backend.core.shared.interfaces.agent_runner import IGitHubClient, IProcessRunner
from backend.core.shared.models.agent_runner import AppConfig, IssueSummary, PullRequestContext
from backend.core.use_cases.agent_runner_git_recovery import (
    GitRefMutationRequest,
    mutate_git_ref_with_recovery,
)
from backend.core.use_cases.agent_runner_events import (
    format_event_marker,
    parse_latest_event_marker,
    parse_latest_event_marker_for_phases,
)
from backend.core.use_cases.agent_runner_lifecycle import LifecycleEventType
from backend.core.use_cases.agent_runner_validation_identity import (
    EvidenceMarkerV2,
    PrChangeFingerprintRequest,
    compute_pr_change_fingerprint,
)

_logger = logging.getLogger(__name__)

#: 生命周期观测回调：``(issue, event_type, event_key, detail)``。
#: 由 run 入口注入；缺省为 ``None`` 时验证门禁保持零行为变化。
ValidationLifecycleCallback = Callable[[IssueSummary, LifecycleEventType, str, dict], None]


def build_validation_passed_comment(*, head_sha: str, pr_url: str) -> str:
    """构建人工完成验证签核后的审计评论。"""
    marker = format_event_marker(phase="validation_passed", cycle=1, head_sha=head_sha)
    return "\n".join(
        [
            marker,
            "",
            "## Realistic Validation Signed Off",
            "",
            f"- PR: {pr_url}",
            f"- Head SHA at sign-off: `{head_sha}`",
            "",
            "A human reviewer verified the validation evidence and ticked "
            "every Realistic Validation checklist item.",
        ]
    )


def build_validation_reset_comment(
    *,
    head_sha: str,
    evidence_head: str,
    evidence_patch_id: str | None = None,
    current_patch_id: str | None = None,
) -> str:
    """构建证据身份变化后重置签核的通知评论。

    Args:
        head_sha: 当前 PR head。
        evidence_head: 发布证据时的 PR head。
        evidence_patch_id: v2 marker 的原 PR 改动指纹。
        current_patch_id: 当前 PR 改动指纹；与原指纹一起提供时用于解释变化。
    """
    marker = format_event_marker(phase="validation_reset", cycle=1, head_sha=head_sha)
    if evidence_patch_id is not None and current_patch_id is not None:
        drift_detail = (
            f"- PR contribution changed from patch-id `{evidence_patch_id}` to "
            f"`{current_patch_id}` (evidence head `{evidence_head}`, current head "
            f"`{head_sha}`)."
        )
    else:
        drift_detail = (
            f"- New commits were pushed after evidence was captured at "
            f"`{evidence_head}` (PR head is now `{head_sha}`)."
        )
    return "\n".join(
        [
            marker,
            "",
            "## Realistic Validation Sign-off Reset",
            "",
            drift_detail,
            "- The checklist has been unticked. Fresh evidence and a new "
            "human sign-off are required before merge.",
        ]
    )


def _ensure_issue_validation_labels(
    *, issue: IssueSummary, config: AppConfig, github_client: IGitHubClient, target_passed: bool
) -> None:
    """幂等收敛 Issue 的验证标签状态。"""
    pending_label = config.labels.validation_pending
    passed_label = config.labels.validation_passed
    desired_label = passed_label if target_passed else pending_label
    obsolete_label = pending_label if target_passed else passed_label
    if desired_label in issue.labels and obsolete_label not in issue.labels:
        return
    github_client.edit_issue_labels(issue.number, add=[desired_label], remove=[obsolete_label])


def _mark_validation_pending(
    *, issue: IssueSummary, config: AppConfig, github_client: IGitHubClient
) -> None:
    """撤销过期验证结论，并把 Issue 留在待验证状态。"""
    _ensure_issue_validation_labels(
        issue=issue, config=config, github_client=github_client, target_passed=False
    )
    if config.labels.verifier_passed in issue.labels:
        github_client.edit_issue_labels(issue.number, remove=[config.labels.verifier_passed])


def _emit_validation_event(
    on_validation: ValidationLifecycleCallback | None,
    issue: IssueSummary,
    event_type: LifecycleEventType,
    event_key: str,
    detail: dict,
) -> None:
    """安全调用生命周期观测回调；观测失败绝不影响验证门禁。"""
    if on_validation is None:
        return
    try:
        on_validation(issue, event_type, event_key, detail)
    except Exception as exc:  # noqa: BLE001 - observation side channel only.
        _logger.warning("Validation lifecycle callback failed for Issue #%d: %s", issue.number, exc)


def _gate_single_issue(
    *,
    repo_path: Path,
    repo_id: str | None = None,
    issue: IssueSummary,
    config: AppConfig,
    github_client: IGitHubClient,
    process_runner: IProcessRunner,
    on_validation: ValidationLifecycleCallback | None = None,
) -> None:
    """运行一个 ``agent/automated-review-passed`` Issue 的验证软门禁。"""
    from backend.core.use_cases.agent_runner_validation import (
        find_unrecognized_validation_block_marker,
        parse_latest_evidence_marker,
        parse_validation_checklist_state,
        reset_validation_checklist,
    )

    issue_comments = github_client.list_issue_comments(issue.number)
    lifecycle_marker = parse_latest_event_marker(issue_comments)
    pr_branch = lifecycle_marker.pr_branch if lifecycle_marker else None
    if not pr_branch:
        return
    pr_context: PullRequestContext | None = github_client.get_pull_request_context(pr_branch)
    if pr_context is None or pr_context.number is None:
        return
    head_sha = pr_context.head_sha
    checklist_state = parse_validation_checklist_state(pr_context.body)
    from backend.core.use_cases.workflow_bound_steps import DeliveryTarget, run_bound_steps

    if (
        checklist_state is None
        and find_unrecognized_validation_block_marker(pr_context.body) is None
    ):
        return
    if checklist_state is not None and checklist_state.total == 0:
        return

    def check() -> str:
        if checklist_state is None:
            # 正文里有当前契约读不懂的签收区块（旧前缀或残缺 marker）时不能按"没有清单"
            # 放行：CI 门禁与自动勾选同样匹配不到它，三方都静默空转。此处 fail closed。
            unreadable_marker = find_unrecognized_validation_block_marker(pr_context.body)
            if unreadable_marker is None:
                return "closed"
            _logger.warning(
                "Issue #%d PR body carries an unreadable sign-off block marker %r; "
                "keeping validation pending.",
                issue.number,
                unreadable_marker,
            )
            _mark_validation_pending(issue=issue, config=config, github_client=github_client)
            _emit_validation_event(
                on_validation,
                issue,
                LifecycleEventType.VALIDATION_FAILED,
                f"validation_failed:{head_sha}",
                {
                    "head_sha": head_sha,
                    "reason": "unreadable_sign_off_block_marker",
                    "marker": unreadable_marker,
                },
            )
            return "closed"
        if checklist_state.total == 0:
            return "closed"
        _emit_validation_event(
            on_validation,
            issue,
            LifecycleEventType.VALIDATION_STARTED,
            f"validation_started:{head_sha}",
            {"head_sha": head_sha, "total": checklist_state.total},
        )
        if checklist_state.unchecked_count > 0:
            _ensure_issue_validation_labels(
                issue=issue, config=config, github_client=github_client, target_passed=False
            )
            _emit_validation_event(
                on_validation,
                issue,
                LifecycleEventType.VALIDATION_FAILED,
                f"validation_failed:{head_sha}",
                {"head_sha": head_sha, "unchecked_count": checklist_state.unchecked_count},
            )
            return "closed"

        pr_comments = github_client.list_pr_comments(pr_context.number)
        evidence_marker = parse_latest_evidence_marker(pr_comments)
        current_patch_id: str | None = None
        if isinstance(evidence_marker, EvidenceMarkerV2):
            if evidence_marker.head_sha != pr_context.head_sha:
                current_patch_id = compute_pr_change_fingerprint(
                    PrChangeFingerprintRequest(
                        repo_path=repo_path,
                        remote=config.git.remote,
                        base_sha=pr_context.base_sha,
                        head_sha=pr_context.head_sha,
                        process_runner=process_runner,
                    )
                )
                if current_patch_id is None:
                    _mark_validation_pending(
                        issue=issue, config=config, github_client=github_client
                    )
                    _emit_validation_event(
                        on_validation,
                        issue,
                        LifecycleEventType.VALIDATION_FAILED,
                        f"validation_failed:{head_sha}",
                        {"head_sha": head_sha, "reason": "evidence_identity_unavailable"},
                    )
                    return "closed"
            evidence_stale = (
                evidence_marker.head_sha != pr_context.head_sha
                and current_patch_id != evidence_marker.patch_id
            )
        else:
            evidence_stale = (
                evidence_marker is not None and evidence_marker.head_sha != pr_context.head_sha
            )

        if evidence_stale and evidence_marker is not None:
            github_client.update_pull_request_body(
                pr_context.number, reset_validation_checklist(pr_context.body)
            )
            github_client.comment_pr(
                pr_context.number,
                build_validation_reset_comment(
                    head_sha=pr_context.head_sha,
                    evidence_head=evidence_marker.head_sha,
                    evidence_patch_id=(
                        evidence_marker.patch_id
                        if isinstance(evidence_marker, EvidenceMarkerV2)
                        else None
                    ),
                    current_patch_id=current_patch_id,
                ),
            )
            _mark_validation_pending(issue=issue, config=config, github_client=github_client)
            _emit_validation_event(
                on_validation,
                issue,
                LifecycleEventType.VALIDATION_FAILED,
                f"validation_failed:{head_sha}",
                {"head_sha": head_sha, "reason": "evidence_stale"},
            )
            return "closed"

        return "passed"

    def audit() -> str:
        _ensure_issue_validation_labels(
            issue=issue, config=config, github_client=github_client, target_passed=True
        )
        audit_marker = parse_latest_event_marker_for_phases(
            issue_comments, {"validation_passed", "validation_reset"}
        )
        already_audited = (
            audit_marker is not None
            and audit_marker.phase == "validation_passed"
            and audit_marker.head_sha == pr_context.head_sha
        )
        if not already_audited:
            github_client.comment_issue(
                issue.number,
                build_validation_passed_comment(
                    head_sha=pr_context.head_sha, pr_url=pr_context.pr_url
                ),
            )
        _emit_validation_event(
            on_validation,
            issue,
            LifecycleEventType.VALIDATION_PASSED,
            f"validation_passed:{head_sha}",
            {"head_sha": head_sha},
        )
        return "passed"

    run_bound_steps(
        "validation",
        {"check": check, "audit": audit},
        request=DeliveryTarget(issue, repo_path, repo_id, pr_branch, head_sha),
    )


def cleanup_closed_issue_evidence_branches(
    *,
    repo_path: Path,
    config: AppConfig,
    github_client: IGitHubClient,
    process_runner: IProcessRunner,
) -> None:
    """删除已关闭 Issue 对应的远端证据分支。"""
    branch_prefix = config.validation.branch_prefix
    ls_remote_result = process_runner.run(
        ["git", "ls-remote", "--heads", config.git.remote, f"refs/heads/{branch_prefix}*"],
        cwd=repo_path,
        check=False,
    )
    if ls_remote_result.return_code != 0:
        return
    branch_issue_pattern = re.compile(rf"refs/heads/({re.escape(branch_prefix)}issue-(\d+))$")
    for ls_remote_line in ls_remote_result.stdout.splitlines():
        remote_fields = ls_remote_line.strip().split(maxsplit=1)
        if len(remote_fields) != 2:
            continue
        remote_sha, remote_ref = remote_fields
        branch_match = branch_issue_pattern.fullmatch(remote_ref)
        if not branch_match:
            continue
        branch_ref_name = branch_match.group(1)
        issue_number = int(branch_match.group(2))
        try:
            tracked_issue = github_client.get_issue(issue_number)
        except Exception as lookup_exc:  # noqa: BLE001 - 清理失败不应阻断轮询。
            _logger.info("Skipping evidence branch cleanup for #%d: %s", issue_number, lookup_exc)
            continue
        if tracked_issue.state.upper() != "CLOSED":
            continue
        mutate_git_ref_with_recovery(
            GitRefMutationRequest(
                issue=tracked_issue,
                worktree_path=repo_path,
                process_runner=process_runner,
                github_client=github_client,
                remote_name=config.git.remote,
                target_ref=remote_ref,
                desired_sha=None,
                expected_remote_sha=remote_sha,
            )
        )
        _logger.info(
            "Deleted evidence branch %s for closed Issue #%d.", branch_ref_name, issue_number
        )


def process_validation_gate(
    *,
    repo_path: Path,
    config: AppConfig,
    github_client: IGitHubClient,
    process_runner: IProcessRunner,
    max_issues: int = 20,
    repo_id: str | None = None,
    on_validation: ValidationLifecycleCallback | None = None,
) -> None:
    """跨 review 阶段 Issue 运行验证软门禁。

    Args:
        repo_path: 目标仓库路径。
        config: 应用配置。
        github_client: GitHub 客户端。
        process_runner: 进程运行器。
        max_issues: 单轮最多检查的 review Issue 数。
        on_validation: 可选生命周期观测回调；``None`` 时保持既有行为。
    """
    if not config.validation.enabled:
        return
    review_issues = github_client.list_review_candidate_issues([config.labels.review], max_issues)
    for review_issue in review_issues:
        try:
            _gate_single_issue(
                repo_id=repo_id,
                repo_path=repo_path,
                issue=review_issue,
                config=config,
                github_client=github_client,
                process_runner=process_runner,
                on_validation=on_validation,
            )
        except Exception as gate_exc:  # noqa: BLE001 - 单个 Issue 不应阻断其余轮询。
            _logger.error("Validation gate failed for Issue #%d: %s", review_issue.number, gate_exc)
    try:
        cleanup_closed_issue_evidence_branches(
            repo_path=repo_path,
            config=config,
            github_client=github_client,
            process_runner=process_runner,
        )
    except Exception as cleanup_exc:  # noqa: BLE001 - 清理失败不应阻断轮询。
        _logger.error("Evidence branch cleanup failed: %s", cleanup_exc)
