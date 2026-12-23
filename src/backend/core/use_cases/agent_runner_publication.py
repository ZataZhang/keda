"""Agent Runner 发布流程。

本模块包含 Issue 实现完成后的发布逻辑，包括：
- 评论构建函数
- 发布完成处理（新实现路径和恢复路径）
- 本地 commit 复用逻辑

主要函数：
- `build_implementation_complete_comment`: 构建实现完成评论
- `build_draft_pr_created_comment`: 构建 Draft PR 创建评论
- `_reuse_existing_local_commit`: 复用已有的本地 commit
- `_finish_implementation_publication`: 完成新实现的发布流程
- `_finish_existing_commit_publication`: 完成已存在 commit 的恢复发布流程
"""

from __future__ import annotations

import logging
import subprocess
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path

from backend.core.shared.interfaces.agent_runner import (
    GitHubApiPermissionError,
    GitHubApiRateLimitError,
    GitHubApiUnavailableError,
    IContentGenerator,
    IGitHubClient,
    IProcessRunner,
)
from backend.core.shared.models.agent_runner import (
    AgentCommitResult,
    AppConfig,
    CommandResult,
    IssueSummary,
    PublishFailureCategory,
)
from backend.core.shared.models.publish_stage import PublishStage
from backend.core.use_cases.agent_review import run_pre_pr_review
from backend.core.use_cases.agent_runner_claim_lease import ClaimLeaseLost
from backend.core.use_cases.agent_runner_direct_pr_label import (
    DirectPrLabelPublicationRequest,
    consume_label_after_publication,
)
from backend.core.use_cases.agent_runner_direct_pr_round import (
    DirectPrPublicationCandidate,
    complete_direct_pr_round,
)
from backend.core.use_cases.agent_runner_failure import PublishFailureError
from backend.core.use_cases.agent_runner_final_verification import (
    FinalVerificationRequest,
    ensure_final_verifier_verdict,
)
from backend.core.use_cases.agent_runner_issue_control import (
    VerifierCancelledByHumanError,
    clear_verifier_hold_after_green,
    discard_stale_verdict,
    finalize_verifier_takeover,
    mark_verifier_pr_merged,
)
from backend.core.use_cases.agent_runner_local_commit_reuse import (
    LocalCommitReuseRequest,
    _count_local_commits_since_base,
    _reuse_existing_local_commit,
    _reuse_local_commit,
)
from backend.core.use_cases.agent_runner_publication_comments import (
    build_draft_pr_created_comment,
    build_implementation_complete_comment,
)
from backend.core.use_cases.agent_runner_publish import (
    DraftPRCreationError,
    create_draft_pr,
    push_changes,
)
from backend.core.use_cases.loop_memory import record_active_loop_memory_fact
from backend.core.use_cases.agent_runner_recovery import (
    persist_validation_stage_success,
    resolve_validation_stage_context,
)
from backend.core.use_cases.agent_runner_validation import (
    ValidationCommandFailure,
    format_validation_evidence_failure,
    publish_validation_evidence_artifacts,
    publish_validation_evidence_best_effort,
    resolve_issue_evidence_relpath,
)
from backend.core.use_cases.agent_runner_verifier_publication import (
    VerifierPublicationDependencies,
    _VerifiedPrPublication,
    publish_verified_pr,
)
from backend.core.use_cases.agent_runner_workflow import (
    build_transition_labels,
    issue_requires_human_review,
    workflow_state_labels,
)
from backend.core.use_cases.run_agent_once import (
    ensure_verification_passed,
    get_head_sha,
    resolve_supervisor_agent,
)
from backend.core.use_cases.run_verifier_agent import (
    ValidationVerdict,
    apply_verifier_verdict_to_pr,
)

__all__ = [
    "ExistingCommitPublicationRequest",
    "LocalCommitReuseRequest",
    "PreVerifierDraftPublicationRequest",
    "_count_local_commits_since_base",
    "_reuse_existing_local_commit",
    "_reuse_local_commit",
    "build_draft_pr_created_comment",
    "build_implementation_complete_comment",
    "publish_draft_pr_before_verifier",
]

_logger = logging.getLogger(__name__)


def _review_handoff_label_updates(
    issue: IssueSummary,
    config: AppConfig,
) -> tuple[list[str], list[str]]:
    """返回进入自动审查通过状态时要添加和移除的标签。"""
    next_labels = build_transition_labels(
        issue.labels,
        config,
        config.labels.review,
        human_review_required=issue_requires_human_review(issue, config),
    )
    return (
        [label for label in next_labels if label not in issue.labels],
        [label for label in issue.labels if label not in next_labels],
    )


@dataclass(frozen=True)
class _PushChangesRequest:
    """分支 push 与清理旧 verifier 标签所需的发布上下文。"""

    issue: IssueSummary
    worktree_path: Path
    config: AppConfig
    github_client: IGitHubClient
    process_runner: IProcessRunner
    expected_branch: str


@dataclass(frozen=True)
class PreVerifierDraftPublicationRequest:
    """独立 verifier 启动前创建 Draft PR 所需的上下文。"""

    issue: IssueSummary
    worktree_path: Path
    config: AppConfig
    github_client: IGitHubClient
    process_runner: IProcessRunner
    expected_branch: str
    publish_stage: PublishStage
    content_generator: IContentGenerator | None = None

    @classmethod
    def from_local_commit_reuse(
        cls,
        reuse_request: LocalCommitReuseRequest,
        github_client: IGitHubClient,
        expected_branch: str,
        content_generator: IContentGenerator | None,
    ) -> PreVerifierDraftPublicationRequest:
        """从已有提交复用上下文构建发布前置请求。

        Args:
            reuse_request: 本地提交复用所需的 Issue 与 worktree 上下文。
            github_client: 当前仓库的 GitHub 客户端。
            expected_branch: 预期的 Issue 分支。
            content_generator: 可选的 PR 描述生成器。

        Returns:
            同一工作现场对应的 Draft PR 发布前置请求。
        """
        return cls(
            issue=reuse_request.issue,
            worktree_path=reuse_request.worktree_path,
            config=reuse_request.config,
            github_client=github_client,
            process_runner=reuse_request.process_runner,
            expected_branch=expected_branch,
            publish_stage=reuse_request.publish_stage,
            content_generator=content_generator,
        )


@dataclass(frozen=True)
class ExistingCommitPublicationRequest:
    """从本地提交复用上下文恢复已有提交所需的附加信息。"""

    reuse_request: LocalCommitReuseRequest
    selected_agent: str
    github_client: IGitHubClient
    expected_branch: str
    commit_result: AgentCommitResult
    content_generator: IContentGenerator | None
    direct_pr_label: str | None


def _push_changes_with_recovery_context(request: _PushChangesRequest) -> str:
    """推送分支并在更新已有 PR 前清除过期的 verifier 通过标签。"""
    try:
        existing_pr_context = request.github_client.get_pull_request_context(
            request.expected_branch, require_success=True
        )
        if existing_pr_context is not None:
            if existing_pr_context.number is None:
                raise RuntimeError(
                    "无法清理分支 "
                    f"{request.expected_branch} 上 PR 的 verifier 状态：GitHub 响应缺少 PR 编号。"
                )
            request.github_client.edit_issue_labels(
                existing_pr_context.number,
                remove=(request.config.labels.verifier_passed,),
            )
        return push_changes(
            request.issue,
            request.worktree_path,
            request.config,
            request.process_runner,
            github_client=request.github_client,
            expected_branch=request.expected_branch,
        )
    except ClaimLeaseLost:
        raise
    except Exception as exc:  # 标签清理与 push 都是发布边界。
        if isinstance(
            exc,
            (GitHubApiPermissionError, GitHubApiRateLimitError, GitHubApiUnavailableError),
        ):
            raise
        raise PublishFailureError(
            str(exc),
            worktree_path=request.worktree_path,
            failure_category=PublishFailureCategory.PUSH,
        ) from exc


def publish_draft_pr_before_verifier(request: PreVerifierDraftPublicationRequest) -> None:
    """本地验证通过后先发布 Draft PR；失败时留给最终发布阶段重试。

    Args:
        request: Draft PR 提前发布所需的 Issue、worktree 与发布依赖。
    """
    if request.publish_stage is not PublishStage.NORMAL:
        return
    try:
        _push_changes_with_recovery_context(
            _PushChangesRequest(
                issue=request.issue,
                worktree_path=request.worktree_path,
                config=request.config,
                github_client=request.github_client,
                process_runner=request.process_runner,
                expected_branch=request.expected_branch,
            )
        )
        _create_draft_pr_with_recovery_context(
            issue=request.issue,
            worktree_path=request.worktree_path,
            config=request.config,
            github_client=request.github_client,
            process_runner=request.process_runner,
            expected_branch=request.expected_branch,
            content_generator=request.content_generator,
            publish_stage=request.publish_stage,
        )
        try:
            evidence_upload = publish_validation_evidence_artifacts(
                issue=request.issue,
                worktree_path=request.worktree_path,
                config=request.config,
                process_runner=request.process_runner,
                github_client=request.github_client,
            )
        except ClaimLeaseLost:
            raise
        except Exception as evidence_error:  # noqa: BLE001 - 预览证据不得阻塞 verifier。
            _logger.warning(
                "Could not publish review evidence for Issue #%d before verifier; "
                "verification will continue: %s",
                request.issue.number,
                evidence_error,
            )
        else:
            if evidence_upload is not None:
                _logger.info(
                    "Published review evidence for Issue #%d on %s before verifier.",
                    request.issue.number,
                    evidence_upload.branch,
                )
    except (GitHubApiPermissionError, GitHubApiRateLimitError, GitHubApiUnavailableError):
        raise
    except ClaimLeaseLost:
        raise
    except Exception as exc:  # noqa: BLE001 - 提前发布失败不应改变 verifier 结论。
        _logger.warning(
            "Could not create the pre-verifier Draft PR for Issue #%d; "
            "the final publication stage will retry: %s",
            request.issue.number,
            exc,
        )


def _create_draft_pr_with_recovery_context(
    *,
    issue: IssueSummary,
    worktree_path: Path,
    config: AppConfig,
    github_client: IGitHubClient,
    process_runner: IProcessRunner,
    expected_branch: str,
    content_generator: IContentGenerator | None,
    publish_stage: PublishStage = PublishStage.NORMAL,
) -> tuple[str, str]:
    """创建或复用 Draft PR，并将失败归类为可恢复的 PR 创建错误。"""
    try:
        return create_draft_pr(
            issue,
            worktree_path,
            config,
            github_client,
            process_runner,
            expected_branch=expected_branch,
            content_generator=content_generator,
            publish_stage=publish_stage,
        )
    except DraftPRCreationError as exc:
        if isinstance(
            exc.__cause__,
            (GitHubApiPermissionError, GitHubApiRateLimitError, GitHubApiUnavailableError),
        ):
            raise exc.__cause__ from exc
        raise PublishFailureError(
            str(exc),
            worktree_path=worktree_path,
            failure_category=PublishFailureCategory.PR_CREATE,
        ) from exc
    except ClaimLeaseLost:
        raise
    except (RuntimeError, OSError, subprocess.CalledProcessError) as exc:
        if isinstance(
            exc,
            (GitHubApiPermissionError, GitHubApiRateLimitError, GitHubApiUnavailableError),
        ):
            raise
        raise PublishFailureError(
            str(exc),
            worktree_path=worktree_path,
            failure_category=PublishFailureCategory.PR_CREATE,
        ) from exc


def _make_push_callback(request: _PushChangesRequest) -> Callable[[], None]:
    """为 :func:`run_pre_pr_review` 构建无参数 push 回调。

    审查循环会在每次 reviewer commit 后调用它；push 失败时会抛出
    :class:`PublishFailureError`，由 runner 按可恢复发布错误处理。
    """

    def _push() -> None:
        _push_changes_with_recovery_context(request)

    return _push


def _edit_issue_labels_after_publish(
    *,
    issue_number: int,
    add_labels: list[str],
    remove_labels: list[str],
    worktree_path: Path,
    github_client: IGitHubClient,
) -> None:
    """Update labels and preserve recovery context on GitHub failures."""
    try:
        github_client.edit_issue_labels(
            issue_number,
            add=add_labels,
            remove=remove_labels,
        )
    except Exception as exc:  # surface category for recovery.
        if isinstance(exc, (GitHubApiRateLimitError, GitHubApiUnavailableError)):
            raise
        raise PublishFailureError(
            f"Failed to update labels after publish: {exc}",
            worktree_path=worktree_path,
            failure_category=PublishFailureCategory.LABEL_UPDATE,
        ) from exc


def _comment_issue_after_publish(
    *,
    issue_number: int,
    comment_body: str,
    worktree_path: Path,
    github_client: IGitHubClient,
) -> None:
    """Post a publish comment and preserve recovery context on GitHub failures."""
    try:
        github_client.comment_issue(issue_number, comment_body)
    except Exception as exc:  # surface category for recovery.
        if isinstance(exc, (GitHubApiRateLimitError, GitHubApiUnavailableError)):
            raise
        raise PublishFailureError(
            f"Failed to post draft PR comment: {exc}",
            worktree_path=worktree_path,
            failure_category=PublishFailureCategory.COMMENT_UPDATE,
        ) from exc


def _publish_validation_evidence_after_pr(
    *,
    issue: IssueSummary,
    worktree_path: Path,
    config: AppConfig,
    github_client: IGitHubClient,
    process_runner: IProcessRunner,
    pr_url: str,
) -> None:
    """Upload evidence and post the PR evidence comment after PR creation.

    Best-effort (see :func:`publish_validation_evidence_best_effort`): the
    push/PR/label transitions above this call have already succeeded, so a
    failure here must not roll the Issue back to ``agent/failed``.
    """
    publish_validation_evidence_best_effort(
        issue=issue,
        worktree_path=worktree_path,
        config=config,
        github_client=github_client,
        process_runner=process_runner,
        pr_url=pr_url,
        head_sha=get_head_sha(worktree_path, process_runner),
    )


@dataclass(frozen=True)
class _PublicationReviewRequest:
    """两条发布路径共用的审核与最终复核上下文。"""

    verification_request: FinalVerificationRequest
    github_client: IGitHubClient
    expected_branch: str
    verification_results: list[CommandResult]
    push_callback: Callable[[], None]
    content_generator: IContentGenerator | None


def _verify_reviewed_head(request: _PublicationReviewRequest) -> ValidationVerdict | None:
    """最终提交的 RV 命令失败时，从当前工作树定向恢复一次。"""
    verification = request.verification_request
    try:
        return ensure_final_verifier_verdict(verification)
    except ValidationCommandFailure as failure:
        if verification.config.runner.max_recovery_attempts <= 0:
            raise
        from backend.core.use_cases.agent_runner_verification_recovery import (
            run_recovery_after_verification_failure,
        )

        head_sha = get_head_sha(verification.worktree_path, verification.process_runner)
        _logger.warning(
            "Final RV failed at HEAD %s; requesting one recovery.\n%s", head_sha, failure
        )
        results = run_recovery_after_verification_failure(
            issue=verification.issue,
            worktree_path=verification.worktree_path,
            config=verification.config,
            process_runner=verification.process_runner,
            supervisor_agent=verification.selected_agent,
            verification_results=[],
            pr_branch=request.expected_branch,
            recovery_attempt=1,
            max_recovery_attempts=1,
            expected_head=head_sha,
            failure_summary_override=format_validation_evidence_failure(
                f"Failed phase: final RV after pre-PR review\nHEAD: {head_sha}\n{failure}",
                resolve_issue_evidence_relpath(verification.config, verification.issue),
            ),
        )
        ensure_verification_passed(results)
        verdict = ensure_final_verifier_verdict(verification)
        if get_head_sha(verification.worktree_path, verification.process_runner) != head_sha:
            request.push_callback()
        return verdict


def _run_review_stage(request: _PublicationReviewRequest) -> None:
    """执行发布前代码审核（DIRECT 档跳过）。"""
    verification_request = request.verification_request
    if verification_request.publish_stage.skips_review_and_repo_verification:
        _logger.info(
            "Direct-pr track (PublishStage.DIRECT): skipping the pre-PR review agent "
            "for Issue #%d; CI on the Draft PR is the gate.",
            verification_request.issue.number,
        )
        return
    run_pre_pr_review(
        issue=verification_request.issue,
        worktree_path=verification_request.worktree_path,
        config=verification_request.config,
        github_client=request.github_client,
        process_runner=verification_request.process_runner,
        selected_agent=verification_request.selected_agent,
        head_sha_before=verification_request.verified_sha
        or get_head_sha(verification_request.worktree_path, verification_request.process_runner),
        expected_branch=request.expected_branch,
        verification_results=request.verification_results,
        push_callback=request.push_callback,
    )


def _verify_and_create_draft_pr(request: _PublicationReviewRequest) -> _VerifiedPrPublication:
    """复核最终提交并创建或复用 Draft PR。"""
    verification_request = request.verification_request
    final_verdict = _verify_reviewed_head(request)
    branch, pr_url = _create_draft_pr_with_recovery_context(
        issue=verification_request.issue,
        worktree_path=verification_request.worktree_path,
        config=verification_request.config,
        github_client=request.github_client,
        process_runner=verification_request.process_runner,
        expected_branch=request.expected_branch,
        content_generator=request.content_generator,
        publish_stage=verification_request.publish_stage,
    )
    return _VerifiedPrPublication(
        verification_request=verification_request,
        github_client=request.github_client,
        branch=branch,
        pr_url=pr_url,
        verdict=final_verdict,
    )


def _review_verify_create_pr(request: _PublicationReviewRequest) -> _VerifiedPrPublication:
    """审核、复核最终提交，随后创建 Draft PR。"""
    _run_review_stage(request)
    return _verify_and_create_draft_pr(request)


def _verify_and_create_draft_pr_with_takeover_handoff(
    request: _PublicationReviewRequest,
) -> _VerifiedPrPublication | None:
    """最终复核 + 建 PR；被人工接管时交班并返回 ``None``（Issue #278）。"""
    try:
        return _verify_and_create_draft_pr(request)
    except VerifierCancelledByHumanError:
        verification_request = request.verification_request
        finalize_verifier_takeover(
            repo_id=verification_request.repo_id,
            issue=verification_request.issue,
            config=verification_request.config,
            github_client=request.github_client,
            expected_branch=request.expected_branch,
        )
        _logger.info(
            "Issue #%d: independent verifier taken over by a human during final "
            "verification; publication stopped and handed to manual review.",
            verification_request.issue.number,
        )
        return None


def _review_verify_create_pr_with_takeover_handoff(
    request: _PublicationReviewRequest,
) -> _VerifiedPrPublication | None:
    """审核 + 最终复核 + 建 PR；被人工接管时交班并返回 ``None``（Issue #278）。

    最终复核（:func:`ensure_final_verifier_verdict`）会在 HEAD 变化后**重跑**独立
    verifier，因此它与首跑一样开放接管窗口。取消不是发布流程可以继续消化的失败：
    进程树已回收、控制行已落闸，收敛 GitHub 事实后调用方必须直接返回——绝不建 PR、
    不发结论、不进监督。

    Returns:
        正常发布上下文；本次运行已被人工接管时为 ``None``。
    """
    try:
        return _review_verify_create_pr(request)
    except VerifierCancelledByHumanError:
        verification_request = request.verification_request
        finalize_verifier_takeover(
            repo_id=verification_request.repo_id,
            issue=verification_request.issue,
            config=verification_request.config,
            github_client=request.github_client,
            expected_branch=request.expected_branch,
        )
        _logger.info(
            "Issue #%d: independent verifier taken over by a human during final "
            "verification; publication stopped and handed to manual review.",
            verification_request.issue.number,
        )
        return None


def _publish_verified_pr(request: _VerifiedPrPublication) -> bool:
    """委托独立 verifier 发布用例，保留发布流程的依赖入口。"""
    return publish_verified_pr(
        request,
        VerifierPublicationDependencies(
            get_head_sha=get_head_sha,
            apply_verifier_verdict_to_pr=apply_verifier_verdict_to_pr,
            clear_verifier_hold_after_green=clear_verifier_hold_after_green,
            discard_stale_verdict=discard_stale_verdict,
            mark_verifier_pr_merged=mark_verifier_pr_merged,
            comment_issue_after_publish=_comment_issue_after_publish,
            draft_pr_created_comment=build_draft_pr_created_comment,
            publish_validation_evidence_after_pr=_publish_validation_evidence_after_pr,
        ),
    )


def _persist_verified_stage_before_publication(
    *,
    issue: IssueSummary,
    worktree_path: Path,
    config: AppConfig,
    process_runner: IProcessRunner,
    commit_result: AgentCommitResult,
    publish_stage: PublishStage,
    repo_id: str | None,
    github_client: IGitHubClient,
) -> None:
    """在任何发布写入前严格保存通过验证的阶段前提。"""
    if (
        publish_stage.skips_review_and_repo_verification
        or not repo_id
        or not config.runner.verification_commands
        or len(commit_result.verification_results) != len(config.runner.verification_commands)
        or any(result.return_code != 0 for result in commit_result.verification_results)
    ):
        return
    recovery_store = getattr(github_client, "recovery_store", None)
    if recovery_store is None:
        return
    stage_context = resolve_validation_stage_context(
        repository_id=repo_id,
        issue_number=issue.number,
        worktree_path=worktree_path,
        config=config,
        process_runner=process_runner,
    )
    persist_validation_stage_success(
        recovery_store=recovery_store,
        stage_context=stage_context,
    )


def _should_run_post_pr_supervisor(
    config: AppConfig,
    publish_stage: PublishStage,
    issue_number: int,
) -> bool:
    """判断本次发布是否进入 PR 后监督循环。

    直发档（``--direct-pr``）不进监督：那是 Draft PR 之后的又一次 agent 调用，而该
    档位的承诺是「建完 PR 只剩机械状态」，因此与未启用监督走同一分支（直接落到
    ``agent/automated-review-passed``），并留下旗标来源可追溯的审计日志。

    Args:
        config: 应用配置（提供 ``post_pr_supervisor.enabled`` 与 workflow 标签）。
        publish_stage: 本次运行的发布档位。
        issue_number: 目标 Issue 编号（仅用于日志）。

    Returns:
        是否启动 PR 后监督循环。
    """
    if not config.post_pr_supervisor.enabled:
        return False
    if publish_stage.skips_review_and_repo_verification:
        _logger.info(
            "Direct-pr track (PublishStage.DIRECT): skipping the post-PR supervisor "
            "for Issue #%d; the Draft PR goes straight to %s and CI on it is the gate.",
            issue_number,
            config.labels.review,
        )
        return False
    return True


def _handoff_published_pr(
    request: FinalVerificationRequest,
    github_client: IGitHubClient,
    branch: str,
    *,
    run_supervisor: bool,
    delivery_run_id: str | None,
) -> None:
    """持有监督权后公布交接状态，避免值守线程抢跑并覆盖标签。"""
    from backend.core.use_cases.agent_runner_supervisor import start_published_pr_supervision

    issue = request.issue
    config = request.config
    with github_client.issue_supervision_lock(issue.number) as owns_supervision:
        if not owns_supervision:
            _logger.info(
                "Issue #%d is already supervised; leaving publication state unchanged.",
                issue.number,
            )
            return
        if not run_supervisor:
            review_add_labels, review_remove_labels = _review_handoff_label_updates(issue, config)
            _edit_issue_labels_after_publish(
                issue_number=issue.number,
                add_labels=review_add_labels,
                remove_labels=review_remove_labels,
                worktree_path=request.worktree_path,
                github_client=github_client,
            )
            return
        _edit_issue_labels_after_publish(
            issue_number=issue.number,
            add_labels=[config.labels.supervising],
            remove_labels=[
                label
                for label in workflow_state_labels(config)
                if label != config.labels.supervising
            ],
            worktree_path=request.worktree_path,
            github_client=github_client,
        )
        pr_context = github_client.get_pull_request_context(branch)
        if pr_context is None:
            _logger.warning(
                "Deferring post-PR supervisor for Issue #%d branch %s: "
                "complete PR context is unavailable.",
                issue.number,
                branch,
            )
            return
        supervisor_config = config.for_next_agent_stage()
        supervisor_agent = resolve_supervisor_agent(
            issue, supervisor_config, "auto", fallback_agent=request.selected_agent
        )
        start_published_pr_supervision(
            issue=issue,
            worktree_path=request.worktree_path,
            config=supervisor_config,
            github_client=github_client,
            process_runner=request.process_runner,
            pr_context=pr_context,
            supervisor_agent=supervisor_agent,
            executor_agent=request.selected_agent,
            repo_id=request.repo_id,
            delivery_run_id=delivery_run_id,
        )


def _finish_implementation_publication(
    *,
    issue: IssueSummary,
    worktree_path: Path,
    config: AppConfig,
    selected_agent: str,
    github_client: IGitHubClient,
    process_runner: IProcessRunner,
    expected_branch: str,
    commit_result: AgentCommitResult,
    content_generator: IContentGenerator | None = None,
    publish_stage: PublishStage = PublishStage.NORMAL,
    direct_pr_label: str | None = None,
    repo_id: str | None = None,
    recovered: bool = False,
) -> None:
    """完成新实现的发布流程（完整路径）。

    处理流程：
    1. 评论实现完成信息和验证结果
    2. verifier 前已尽力发布未签核的 Draft PR；此处再次 push 确保分支最新
    3. 运行 pre-PR code review（reviewer 修复会清除旧标签并即时 push）
    4. review 收敛后复用 Draft PR，并对最终 HEAD 做必要复核
    5. 消费 Issue 上的直发标签（命中过标签时）
    6. 启动 PR 后监督循环（或直接进入 review 标签）

    Args:
        recovered: 复用旧提交时不能沿用实现阶段的验证基线。
        issue: Issue 对象
        worktree_path: worktree 目录
        config: 应用配置
        selected_agent: 选定的 AI Agent
        github_client: GitHub 客户端
        process_runner: 进程运行器
        expected_branch: 预期的分支名
        commit_result: Agent 提交结果
        content_generator: 可选的 AI 内容生成器（用于 PR description）
        publish_stage: 发布档位：非 ``NORMAL`` 时跳过发布前的最终 RV / verifier
            复核，PR 正文打未验证标注；``DIRECT`` 连 pre-PR review agent 也不跑。
        direct_pr_label: 本次认领命中的直发标签名；确认 Draft PR 与本次发布同次后由
            认领赢家移除该标签。``None`` 表示档位来自调用侧（如 CLI 旗标）而非标签，
            此时不写任何标签。
        repo_id: 稳定的仓库 registry id，用于读取对应的短期执行记忆。
    """
    verification_results = commit_result.verification_results
    after_sha = get_head_sha(worktree_path, process_runner)
    record_active_loop_memory_fact(
        {
            "head_sha": after_sha,
            "verification_status": (
                "passed"
                if verification_results
                and all(result.return_code == 0 for result in verification_results)
                else "incomplete_or_failed"
            ),
        }
    )
    _persist_verified_stage_before_publication(
        issue=issue,
        worktree_path=worktree_path,
        config=config,
        process_runner=process_runner,
        commit_result=commit_result,
        publish_stage=publish_stage,
        repo_id=repo_id,
        github_client=github_client,
    )

    final_verification_request = FinalVerificationRequest(
        issue=issue,
        worktree_path=worktree_path,
        config=config,
        process_runner=process_runner,
        selected_agent=selected_agent,
        verified_sha=None if recovered else after_sha,
        verifier_verdict=commit_result.verifier_verdict,
        publish_stage=publish_stage,
        repo_id=repo_id,
    )

    push_callback: Callable[[], None] | None = None
    reviewed_pr: _VerifiedPrPublication | None = None
    published = False
    pending_red_error = None
    active_reverify_constraints = None
    force_reverify = False
    current_verified_sha: str | None = None if recovered else after_sha
    last_pushed_sha: str | None = None
    workflow_repository_id = repo_id or worktree_path.name

    from backend.core.use_cases.delivery_node_record import record_delivery_outputs
    from backend.core.use_cases.workflow_bound_steps import resolve_delivery_recovery_budget

    def push() -> str:
        nonlocal push_callback, last_pushed_sha
        # 步骤 0: 评论实现完成信息
        github_client.comment_issue(
            issue.number,
            build_implementation_complete_comment(
                agent=selected_agent,
                branch=expected_branch,
                head_sha=after_sha,
                verification_results=verification_results,
                attempt_results=commit_result.attempt_results,
            ),
        )

        # 步骤 2: verifier 前已经尽力发布 Draft PR；再次 push 确认当前分支可见。
        # 后续 reviewer 修复也通过 push_callback 走同一条路径，并先清除旧 verifier 标签。
        push_request = _PushChangesRequest(
            issue=issue,
            worktree_path=worktree_path,
            config=config,
            github_client=github_client,
            process_runner=process_runner,
            expected_branch=expected_branch,
        )
        _push_changes_with_recovery_context(push_request)
        last_pushed_sha = after_sha
        record_delivery_outputs(pushed_sha=after_sha)
        record_active_loop_memory_fact({"submission_status": "pushed"})

        def tracked_push_callback() -> None:
            nonlocal last_pushed_sha
            _make_push_callback(push_request)()
            last_pushed_sha = get_head_sha(worktree_path, process_runner)

        push_callback = tracked_push_callback

        # 步骤 3: 审核后仅对改变的 HEAD 重新取 RV 与 verifier 结论（快速通道跳过）。
        return "passed"

    def review() -> str:
        if push_callback is None:
            raise RuntimeError("尚未完成推送。")
        _run_review_stage(
            _PublicationReviewRequest(
                verification_request=final_verification_request,
                github_client=github_client,
                expected_branch=expected_branch,
                verification_results=verification_results,
                push_callback=push_callback,
                content_generator=content_generator,
            )
        )
        return "passed"

    def final_verify(*, max_repair_attempts: int) -> str:
        nonlocal reviewed_pr, pending_red_error, current_verified_sha
        from backend.core.use_cases.agent_runner_verdict import VerifierRedVerdictError
        from backend.core.use_cases.verifier_led_repair import (
            VerifierRedContext,
            select_verifier_repair_actor,
        )

        if push_callback is None:
            raise RuntimeError("尚未完成推送。")
        stage_verification_request = replace(
            final_verification_request,
            verified_sha=current_verified_sha,
            reverify_constraints=active_reverify_constraints,
            force_reverify=force_reverify,
        )
        try:
            reviewed_pr = _verify_and_create_draft_pr_with_takeover_handoff(
                _PublicationReviewRequest(
                    verification_request=stage_verification_request,
                    github_client=github_client,
                    expected_branch=expected_branch,
                    verification_results=verification_results,
                    push_callback=push_callback,
                    content_generator=content_generator,
                )
            )
        except VerifierRedVerdictError as exc:
            current_verified_sha = None
            budget = resolve_delivery_recovery_budget(
                repository_id=workflow_repository_id,
                issue_number=issue.number,
                default_max_attempts=max(0, config.runner.max_recovery_attempts),
            )
            remaining_budget = budget.remaining_for_publication(max_repair_attempts)
            if remaining_budget <= 0:
                record_delivery_outputs(
                    failed_sha=exc.commit_sha,
                    stop_reason="repair_budget_exhausted",
                    remaining_budget=0,
                    recovery_attempts_used=budget.used_attempts,
                    max_recovery_attempts=budget.max_attempts,
                )
                raise
            red_context = VerifierRedContext(
                issue=issue,
                worktree_path=worktree_path,
                config=config,
                process_runner=process_runner,
                expected_branch=expected_branch,
                builder_agent=selected_agent,
                red_error=exc,
                stage_name="publication",
                publish_stage=publish_stage,
                repo_id=repo_id,
                expected_remote_sha=last_pushed_sha,
            )
            actor_decision = select_verifier_repair_actor(red_context)
            if not actor_decision.can_repair:
                record_delivery_outputs(
                    failed_sha=exc.commit_sha,
                    repair_strategy=actor_decision.strategy,
                    stop_reason=actor_decision.reason,
                )
                raise
            pending_red_error = exc
            record_delivery_outputs(
                failed_sha=exc.commit_sha,
                repair_strategy=actor_decision.strategy,
                remaining_budget=remaining_budget,
                recovery_attempts_used=budget.used_attempts,
                max_recovery_attempts=budget.max_attempts,
            )
            _logger.warning(
                "Final independent verifier returned RED for Issue #%d at %s; "
                "routing to publication verifier-led repair (%s, remaining=%d).",
                issue.number,
                exc.commit_sha,
                actor_decision.strategy,
                remaining_budget,
            )
            return "repair"
        if reviewed_pr is None:
            # 人工接管（Issue #278）：交班已完成，发布流程到此为止。
            record_active_loop_memory_fact({"publication_status": "submitted_unpublished"})
            return "closed"
        return "passed"

    def repair() -> str:
        nonlocal \
            pending_red_error, \
            active_reverify_constraints, \
            force_reverify, \
            current_verified_sha
        from backend.core.use_cases.agent_runner_structured_evidence import (
            ValidationEvidenceError,
        )
        from backend.core.use_cases.verifier_led_repair import (
            VerifierRedContext,
            run_verifier_led_repair,
        )

        if pending_red_error is None:
            raise ValidationEvidenceError("Missing final verifier RED context for repair.")
        red_error = pending_red_error
        pending_red_error = None
        outcome = run_verifier_led_repair(
            VerifierRedContext(
                issue=issue,
                worktree_path=worktree_path,
                config=config,
                process_runner=process_runner,
                expected_branch=expected_branch,
                builder_agent=selected_agent,
                red_error=red_error,
                stage_name="publication",
                publish_stage=publish_stage,
                repo_id=repo_id,
                expected_remote_sha=last_pushed_sha,
            )
        )
        budget = resolve_delivery_recovery_budget(
            repository_id=workflow_repository_id,
            issue_number=issue.number,
            default_max_attempts=max(0, config.runner.max_recovery_attempts),
        )
        record_delivery_outputs(
            repair_strategy=outcome.actor_decision.strategy,
            repair_agent=outcome.actor_decision.agent or "",
            repaired=outcome.repaired,
            evidence_only=outcome.evidence_only,
            new_head_sha=outcome.new_head_sha,
            recovery_attempts_used=budget.used_attempts,
            max_recovery_attempts=budget.max_attempts,
        )
        if not outcome.repaired:
            record_delivery_outputs(stop_reason=outcome.stop_reason or "repair_blocked")
            raise ValidationEvidenceError(
                f"Final verifier-led repair stopped ({outcome.stop_reason or 'blocked'})."
            ) from red_error
        if not outcome.evidence_only and push_callback is not None:
            push_callback()
        active_reverify_constraints = outcome.build_reverify_constraints(red_error)
        force_reverify = True
        current_verified_sha = None
        return "passed"

    def publish() -> str:
        nonlocal published
        if reviewed_pr is None:
            raise RuntimeError("缺少已审核的 PR。")
        if _publish_verified_pr(reviewed_pr) is False:
            # PR 已被外部合并/关闭或 HEAD 漂移：不切换 Issue 标签、不启动后续阶段。
            record_active_loop_memory_fact({"publication_status": "external_state_changed"})
            return "closed"
        record_active_loop_memory_fact(
            {
                "publication_status": "published",
                "pr_url": reviewed_pr.pr_url,
                "published_head_sha": get_head_sha(worktree_path, process_runner),
            }
        )

        # 直发标签的消费点：Draft PR 已确认（同仓、同 Issue 分支、同 head、正文带指认本
        # Issue 的 `kc:direct-pr` marker）才移除标签。放在 workflow 标签切换之前——删除
        # 失败时 Issue 仍停在 running，下一轮认领会确认同一个 PR 并只补清理，而不是重复
        # 构建或重复建 PR。
        consume_label_after_publication(
            DirectPrLabelPublicationRequest(
                github_client=github_client,
                issue_number=issue.number,
                direct_pr_label=direct_pr_label,
                candidate=DirectPrPublicationCandidate(
                    branch=reviewed_pr.branch, head=get_head_sha(worktree_path, process_runner)
                ),
                pr_url=reviewed_pr.pr_url,
            )
        )

        published = True
        record_delivery_outputs(publication_status="published")
        return "passed"

    from backend.core.use_cases.workflow_bound_steps import DeliveryTarget, run_bound_steps

    def publication_stage_inputs(_node_id: str) -> dict[str, object]:
        budget = resolve_delivery_recovery_budget(
            repository_id=workflow_repository_id,
            issue_number=issue.number,
            default_max_attempts=max(0, config.runner.max_recovery_attempts),
        )
        return {
            "publish_stage": publish_stage.value,
            "recovery_attempts_used": budget.used_attempts,
            "max_recovery_attempts": budget.max_attempts,
        }

    run_bound_steps(
        "publication",
        {
            "push": push,
            "review": review,
            "final_verify": final_verify,
            "repair": repair,
            "publish": publish,
        },
        request=DeliveryTarget(issue, worktree_path, repo_id, expected_branch, after_sha),
        stage_inputs=publication_stage_inputs,
    )
    if not published or reviewed_pr is None:
        return
    from backend.core.use_cases.workflow_bound_steps import bind_publication

    def handoff(delivery_run_id: str | None) -> None:
        _handoff_published_pr(
            final_verification_request,
            github_client,
            reviewed_pr.branch,
            delivery_run_id=delivery_run_id,
            run_supervisor=_should_run_post_pr_supervisor(config, publish_stage, issue.number),
        )

        if direct_pr_label is not None:
            complete_direct_pr_round(github_client, issue)

        _logger.info(
            "Published Issue #%d from %s at %s after implementation head %s.",
            issue.number,
            reviewed_pr.branch,
            get_head_sha(worktree_path, process_runner),
            after_sha,
        )

    bind_publication(handoff)


def _finish_existing_commit_publication_from_request(
    request: ExistingCommitPublicationRequest,
) -> None:
    """使用已有的发布上下文完成已提交成果的恢复发布。

    Args:
        request: 预 verifier 发布上下文、已验证提交与认领信息。
    """
    reuse_request = request.reuse_request
    _finish_existing_commit_publication(
        issue=reuse_request.issue,
        worktree_path=reuse_request.worktree_path,
        config=reuse_request.config,
        selected_agent=request.selected_agent,
        github_client=request.github_client,
        process_runner=reuse_request.process_runner,
        expected_branch=request.expected_branch,
        commit_result=request.commit_result,
        content_generator=request.content_generator,
        publish_stage=reuse_request.publish_stage,
        direct_pr_label=request.direct_pr_label,
        repo_id=reuse_request.repo_id,
    )


def _finish_existing_commit_publication(
    *,
    publish_stage: PublishStage = PublishStage.NORMAL,
    issue: IssueSummary,
    worktree_path: Path,
    config: AppConfig,
    selected_agent: str,
    github_client: IGitHubClient,
    process_runner: IProcessRunner,
    expected_branch: str,
    commit_result: AgentCommitResult,
    content_generator: IContentGenerator | None = None,
    direct_pr_label: str | None = None,
    repo_id: str | None = None,
) -> None:
    """完成已存在本地 commit 的恢复发布流程。

    与 _finish_implementation_publication 类似，但不调用 Agent。
    用于 runner 重启后发现 worktree 已有干净的本地提交的情况。

    处理流程：
    1. 评论实现完成信息（标记为 recovered）
    2. verifier 前已尽力发布未签核的 Draft PR；此处再次 push 确保分支最新
    3. 运行 pre-PR code review（reviewer 修复会清除旧标签并即时 push）
    4. review 收敛后复用 Draft PR，并对最终 HEAD 做必要复核
    5. 消费 Issue 上的直发标签（命中过标签时）
    6. 启动 PR 后监督循环（或直接进入 review 标签）

    Args:
        publish_stage: 恢复发布路径下的发布档位：非 ``NORMAL`` 时同样跳过发布前 RV /
            verifier 复核并打未验证标注。
        direct_pr_label: 本次认领命中的直发标签名；确认 Draft PR 与本次发布同次后由
            认领赢家移除。``None`` 表示档位来自调用侧旗标，不写任何标签。
        issue: Issue 对象
        worktree_path: worktree 目录
        config: 应用配置
        selected_agent: 选定的 AI Agent
        github_client: GitHub 客户端
        process_runner: 进程运行器
        expected_branch: 预期的分支名
        commit_result: 已存在的提交结果
        content_generator: 可选的 AI 内容生成器
        repo_id: 稳定仓库标识（Issue #278），透传给 verdict 发布前的
            merged/HEAD 复核；``None`` 时复核照常但过期结论不落闸。
    """
    _finish_implementation_publication(
        issue=issue,
        worktree_path=worktree_path,
        config=config,
        selected_agent=selected_agent,
        github_client=github_client,
        process_runner=process_runner,
        expected_branch=expected_branch,
        commit_result=commit_result,
        content_generator=content_generator,
        publish_stage=publish_stage,
        direct_pr_label=direct_pr_label,
        repo_id=repo_id,
        recovered=True,
    )
