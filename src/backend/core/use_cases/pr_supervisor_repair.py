"""Post-PR supervisor 的修复分支执行流程。"""

from __future__ import annotations

import logging
import subprocess
from pathlib import Path

from backend.core.shared.interfaces.agent_runner import IGitHubClient, IProcessRunner
from backend.core.shared.models.agent_runner import (
    AppConfig,
    CommandResult,
    FindingDetail,
    IssueSummary,
)
from backend.core.use_cases.agent_candidate_fallback import build_agent_candidates
from backend.core.use_cases.agent_invocation import (
    ModelNotSupportedError,
    UnknownAgentError,
    UnknownExpanderError,
    UnknownProfileError,
)
from backend.core.use_cases.agent_invocation_tracing import (
    PHASE_SUPERVISOR_REPAIR,
    RETRY_REASON_EXECUTOR_FALLBACK,
    link_next_invocation,
)
from backend.core.use_cases.agent_runner_feedback import (
    VerificationFailedError,
    build_repair_prompt,
    build_recovery_prompt,
    failed_verification_results,
)
from backend.core.use_cases.agent_runner_failure import (
    AgentExecutionError,
    AgentUnavailableError,
    ProviderCapacityError,
    format_recovery_failure_summary,
    is_provider_capacity_failure,
)
from backend.core.use_cases.agent_runner_validation import (
    publish_validation_evidence_best_effort,
    resolve_issue_evidence_relpath,
)
from backend.core.shared.models.agent_model_preset import ModelSelection
from backend.core.use_cases.agent_runner_git_recovery import (
    GitRefMutationRequest,
    mutate_git_ref_with_recovery,
)
from backend.core.use_cases.run_agent_once import (
    EmptyCommitRequestError,
    commit_requested_changes,
    ensure_verification_passed,
    drop_model_selection_for_agent,
    has_changes,
    run_agent_with_prompt,
    run_verification,
    unstage_changes,
)

_logger = logging.getLogger(__name__)


def execute_repair(
    *,
    issue: IssueSummary,
    worktree_path: Path,
    config: AppConfig,
    process_runner: IProcessRunner,
    pr_branch: str,
    expected_head: str,
    repair_agent: str,
    github_client: IGitHubClient | None = None,
    findings: tuple[FindingDetail, ...] = (),
    model_selection: ModelSelection | None = None,
) -> list[CommandResult]:
    """在既有 PR 分支上运行修复 Agent 并提交变更。

    修复执行者由调用方按 ``post_pr_supervisor.repair_agent`` 解析后传入，
    与 supervisor 本身解耦；``findings`` 是本轮（或跨 cycle 累积）的具体问题
    清单，进共享修复提示词，让修复者不必自己重新推断要改什么。

    Args:
        issue: 正在修复的 Issue。
        worktree_path: Agent worktree 路径。
        config: 应用配置。
        process_runner: 命令执行器。
        github_client: 可选 GitHub 端口；提供时 PR 分支 push 使用严格恢复账本。
        pr_branch: PR 分支名称。
        expected_head: 修复前预期的 HEAD SHA。
        repair_agent: 执行修复的 Agent。
        findings: 本轮要修复的具体问题清单。

    Returns:
        修复提交后的验证结果；无实际改动时返回当前工作树的验证结果。
    """
    from backend.core.use_cases.agent_runner_git import get_current_branch, get_head_sha

    current_head = get_head_sha(worktree_path, process_runner)
    if current_head != expected_head:
        raise RuntimeError(
            f"Repair aborted: HEAD {current_head} does not match expected {expected_head}"
        )

    current_branch = get_current_branch(worktree_path, process_runner)
    if current_branch != pr_branch:
        raise RuntimeError(f"Repair aborted: on branch {current_branch}, expected {pr_branch}")

    repair_prompt = build_repair_prompt(
        issue=issue,
        worktree_path=worktree_path,
        findings=findings,
    )

    max_attempts = max(1, config.post_pr_supervisor.max_repair_attempts)
    verification_results: list[CommandResult] = []
    repair_candidates = build_agent_candidates(config, repair_agent)
    for attempt in range(1, max_attempts + 1):
        for candidate_index, candidate_agent in enumerate(repair_candidates):
            if candidate_index > 0:
                link_next_invocation(RETRY_REASON_EXECUTOR_FALLBACK)
            try:
                run_agent_with_prompt(
                    candidate_agent,
                    repair_prompt,
                    worktree_path,
                    process_runner,
                    config=config,
                    issue=issue,
                    model_selection=drop_model_selection_for_agent(
                        candidate_agent, model_selection
                    ),
                    invocation_phase=PHASE_SUPERVISOR_REPAIR,
                    invocation_attempt=attempt,
                )
                break
            except (
                AgentExecutionError,
                AgentUnavailableError,
                ProviderCapacityError,
                ModelNotSupportedError,
                UnknownAgentError,
                UnknownExpanderError,
                UnknownProfileError,
                OSError,
                subprocess.CalledProcessError,
                subprocess.TimeoutExpired,
            ) as exc:
                is_executor_specific_failure = isinstance(
                    exc,
                    (
                        AgentExecutionError,
                        AgentUnavailableError,
                        ProviderCapacityError,
                        ModelNotSupportedError,
                        UnknownAgentError,
                        UnknownExpanderError,
                        UnknownProfileError,
                        OSError,
                        subprocess.TimeoutExpired,
                    ),
                ) or is_provider_capacity_failure(exc)
                if not is_executor_specific_failure or candidate_index + 1 >= len(
                    repair_candidates
                ):
                    raise
                stale_commit_request = worktree_path / ".agent-runner" / "commit-request.json"
                if stale_commit_request.is_file():
                    stale_commit_request.unlink()
                _logger.warning(
                    "Post-PR repair agent '%s' could not execute Issue #%d (%s); "
                    "switching to '%s'.",
                    candidate_agent,
                    issue.number,
                    exc,
                    repair_candidates[candidate_index + 1],
                )
        else:
            raise RuntimeError("Post-PR repair executor fallback chain was empty.")

        request_path = worktree_path / ".agent-runner" / "commit-request.json"
        if request_path.is_file():
            try:
                verification_results = commit_requested_changes(
                    issue,
                    worktree_path,
                    config,
                    process_runner,
                    expected_branch=pr_branch,
                )
            except EmptyCommitRequestError:
                # 元数据修复可能只改 GitHub 上的 PR 标题或正文，不产生本地提交。
                # 验证当前 tree 后交回监督循环重新读取 PR，不能据此直接批准。
                _logger.info(
                    "Post-PR repair agent produced no file changes for Issue #%d; "
                    "verifying the current worktree before supervisor recheck.",
                    issue.number,
                )
                verification_results = run_verification(worktree_path, config, process_runner)
            except VerificationFailedError as exc:
                verification_results = exc.verification_results
        else:
            if has_changes(worktree_path, process_runner):
                raise RuntimeError(
                    "Repair agent changed files without writing .agent-runner/commit-request.json."
                )
            verification_results = run_verification(worktree_path, config, process_runner)
        if failed_verification_results(verification_results):
            if attempt >= max_attempts:
                ensure_verification_passed(verification_results)
            unstage_changes(worktree_path, process_runner, check=False)
            repair_prompt = build_recovery_prompt(
                issue,
                worktree_path,
                recovery_attempt=attempt,
                max_recovery_attempts=max_attempts,
                evidence_dir=resolve_issue_evidence_relpath(config, issue),
                failure_summary=format_recovery_failure_summary(
                    "Verification failed before repair commit.",
                    verification_results,
                ),
            )
            continue
        break
    else:
        ensure_verification_passed(verification_results)

    if github_client is None:
        process_runner.run(
            ["git", "push", config.git.remote, pr_branch],
            cwd=worktree_path,
        )
    else:
        mutate_git_ref_with_recovery(
            GitRefMutationRequest(
                issue=issue,
                worktree_path=worktree_path,
                process_runner=process_runner,
                github_client=github_client,
                remote_name=config.git.remote,
                target_ref=f"refs/heads/{pr_branch}",
                desired_sha=get_head_sha(worktree_path, process_runner),
            )
        )
        # 修复推送完成后，尽力同步最新验证证据到证据分支并刷新 PR 证据评论，
        # 避免下一轮审查仍看到修复前的旧证据导致空耗自动修复轮次。
        try:
            find_open_pr = getattr(github_client, "find_open_pr_by_head", None)
            pr_url = find_open_pr(pr_branch) if callable(find_open_pr) else None
            if pr_url:
                publish_validation_evidence_best_effort(
                    issue=issue,
                    worktree_path=worktree_path,
                    config=config,
                    github_client=github_client,
                    process_runner=process_runner,
                    pr_url=pr_url,
                )
        except Exception as exc:  # noqa: BLE001 - best-effort 证据发布不阻断修复推送结果。
            _logger.warning(
                "Issue #%d post-repair evidence publication failed (non-fatal): %s",
                issue.number,
                exc,
            )

    return verification_results
