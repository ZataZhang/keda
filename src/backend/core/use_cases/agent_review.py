"""Pre-PR AI review gate for the agent runner."""

from __future__ import annotations

import logging
import json
import subprocess
import time
from collections.abc import Callable
from pathlib import Path
from shlex import quote

from backend.core.shared.interfaces.agent_runner import IGitHubClient, IProcessRunner
from backend.core.shared.models.agent_runner import (
    AppConfig,
    CommandResult,
    IssueSummary,
)
from backend.core.shared.models.agent_spec import AGENT_PROFILE_RUN
from backend.core.use_cases.invocation_node import runner_step
from backend.core.use_cases.agent_candidate_fallback import build_agent_candidates
from backend.core.use_cases.agent_review_comment import (
    build_pre_pr_review_result_comment,
)
from backend.core.use_cases.agent_invocation_tracing import (
    PHASE_REVIEW,
    RETRY_REASON_EXECUTOR_FALLBACK,
    link_next_invocation,
)
from backend.core.use_cases.agent_review_prompts import (
    DEFAULT_REVIEW_PROMPT_TEMPLATE as DEFAULT_REVIEW_PROMPT_TEMPLATE,
)
from backend.core.use_cases.agent_review_prompts import (
    READ_ONLY_REVIEW_MODE_LINES,
    SELF_REPAIR_MODE_LINES,
)
from backend.core.use_cases.agent_review_repair import (
    COMMIT_REQUEST_RELATIVE_PATH,
    build_commit_request_reminder_prompt,
    prepare_review_patch_retry,
    resolve_reviewer_profile,
    run_review_repair_agent,
)
from backend.core.use_cases.workflow_agent_policy import agent_session_phase, agent_timeouts
from backend.core.use_cases.agent_runner_session_store import (
    AgentSessionScope,
    mark_agent_session_complete,
    resolve_resumable_session_id,
)
from backend.core.use_cases.agent_runner_check_result import CheckActionDirective
from backend.core.use_cases.cross_repo_candidate_store import CandidateStackPausedError
from backend.core.use_cases.agent_runner_failure import (
    AgentExecutionError,
    AgentUnavailableError,
    HumanActionRequiredError,
    ProviderCapacityError,
    format_agent_execution_failure,
    is_provider_capacity_failure,
)
from backend.core.use_cases.run_agent_once import (
    EmptyCommitRequestError,
    VerificationFailedError,
    build_prd_review_reference,
    commit_requested_changes,
    extract_agent_response_text,
    format_verification_failure,
    get_head_sha,
    has_changes,
    repair_agent_is_self,
    resolve_repair_agent,
    resolve_reviewer_agent,
    run_agent_with_prompt_resilient,
    unstage_changes,
)

from backend.core.use_cases.agent_review_decisions import (
    _VALID_REVIEW_VERDICTS,
    _finalize_decision_counts,
    _int_field,
    ReviewerDecision,
    _normalize_review_verdict,
    _parse_findings_array,
    _merge_reviewer_decisions,
    is_human_blocker_repair,
    parse_reviewer_decision,
)
from backend.core.use_cases.agent_daemon_shutdown import raise_if_agent_daemon_stopping
from backend.core.use_cases.pr_supervisor_diff import _truncate_diff_text

_logger = logging.getLogger(__name__)
_REVIEW_DIFF_PREVIEW_CHARS = 8000


def _resolve_review_prompt_template(config: AppConfig) -> tuple[str, ...]:
    """Return the configured review rules template, falling back to default."""
    override = getattr(config.pre_pr_review, "review_prompt_template", ()) or ()
    if override:
        return tuple(str(line) for line in override)
    return DEFAULT_REVIEW_PROMPT_TEMPLATE


def build_review_packet(
    issue: IssueSummary,
    worktree_path: Path,
    config: AppConfig,
    process_runner: IProcessRunner,
    verification_results: list[CommandResult],
    head_sha: str,
    previous_commit_failure: str | None = None,
    *,
    read_only_review: bool = False,
) -> str:
    """Build the context packet sent to the pre-PR reviewer.

    当上一轮 reviewer 补丁在提交门禁（如 ``just lint --reuse`` / 验证命令）上失败时，
    通过 ``previous_commit_failure`` 把失败命令与输出回喂给本轮 reviewer，使其能针对
    真正的门禁失败调整做法，而不是蒙着眼重复同样的改动。

    ``read_only_review`` 用于"审-修分工"模式：提示词明确禁止审核者改代码或写提交
    请求，改代码交给独立的修复者（见 ``pre_pr_review.repair_agent``）。
    """
    prd_line = build_prd_review_reference(issue, worktree_path)

    review_range = f"{config.git.base_branch}...{head_sha}"
    diff_result = process_runner.run(
        ["git", "diff", review_range],
        cwd=worktree_path,
        check=False,
    )
    diff_text = diff_result.stdout if diff_result.return_code == 0 else "(diff unavailable)"
    committed_files_lines: list[str] = []
    if len(diff_text) > _REVIEW_DIFF_PREVIEW_CHARS:
        changed_files_result = process_runner.run(
            ["git", "-c", "core.quotepath=false", "diff", "--name-status", review_range, "--"],
            cwd=worktree_path,
            check=False,
        )
        if changed_files_result.return_code == 0 and changed_files_result.stdout.strip():
            committed_files_lines = [
                "Committed files:",
                "```",
                changed_files_result.stdout.strip(),
                "```",
                "",
            ]
        diff_preview_notice = [
            "This committed diff preview is truncated. Review the complete change before "
            f"giving a verdict: `git --no-pager diff {quote(review_range)} --`."
        ]
    else:
        diff_preview_notice = []

    status_result = process_runner.run(
        ["git", "status", "--short"],
        cwd=worktree_path,
        check=False,
    )
    worktree_status = status_result.stdout.strip() or "(no uncommitted changes)"

    verification_lines = "\n".join(
        f"- `{' '.join(result.command)}`: exit {result.return_code}"
        for result in verification_results
    )

    review_rules = "\n".join(_resolve_review_prompt_template(config))

    previous_failure_lines: list[str] = []
    if previous_commit_failure:
        previous_failure_lines = [
            "",
            "Previous reviewer patch was REJECTED by the commit gate. Its changes remain in "
            "the worktree (unstaged) for you to revise. Address the gate failure below, or "
            "change approach if it cannot be satisfied — do NOT resubmit the same patch:",
            "```",
            previous_commit_failure,
            "```",
        ]

    review_mode_lines = READ_ONLY_REVIEW_MODE_LINES if read_only_review else SELF_REPAIR_MODE_LINES

    return "\n".join(
        [
            f"Pre-PR Review for Issue #{issue.number}: {issue.title}",
            "",
            f"Issue URL: {issue.url}",
            prd_line,
            "",
            "Issue body:",
            issue.body,
            "",
            "Worktree status:",
            "```",
            worktree_status,
            "```",
            "",
            *committed_files_lines,
            "Diff:",
            *diff_preview_notice,
            "```diff",
            _truncate_diff_text(diff_text, _REVIEW_DIFF_PREVIEW_CHARS),
            "```",
            "",
            "Verification results:",
            verification_lines,
            *previous_failure_lines,
            "",
            "Review rules:",
            review_rules,
            *review_mode_lines,
        ]
    )


def _read_commit_request_decision(request_path: Path) -> ReviewerDecision | None:
    """Read optional reviewer metadata from a commit request JSON file."""
    try:
        with request_path.open("r", encoding="utf-8") as request_file:
            request_payload = json.load(request_file)
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(request_payload, dict):
        return None
    verdict = _normalize_review_verdict(request_payload.get("verdict"))
    if verdict not in _VALID_REVIEW_VERDICTS:
        return None
    findings = _parse_findings_array(request_payload.get("findings"))
    decision = ReviewerDecision(
        verdict=verdict,
        summary=str(request_payload.get("summary", "")),
        findings=findings,
        findings_critical=0,
        findings_high=_int_field(request_payload, "findings_high"),
        findings_medium=_int_field(request_payload, "findings_medium"),
        findings_low=_int_field(request_payload, "findings_low"),
    )
    return _finalize_decision_counts(decision)


@runner_step("review")
def run_pre_pr_review(
    *,
    issue: IssueSummary,
    worktree_path: Path,
    config: AppConfig,
    github_client: IGitHubClient,
    process_runner: IProcessRunner,
    selected_agent: str,
    head_sha_before: str,
    expected_branch: str,
    verification_results: list[CommandResult],
    push_callback: Callable[[], None] | None = None,
) -> tuple[str, list[CommandResult]]:
    """Run the pre-PR review gate and return the final head SHA and verification results.

    The review runs **after** the implementation commit has been pushed to the
    remote. Each successful reviewer patch is itself pushed via ``push_callback``
    so the remote branch always reflects the latest committed state when the
    Draft PR is created.

    Args:
        issue: The Issue being processed.
        worktree_path: Path to the worktree.
        config: Application configuration.
        github_client: GitHub client for comments.
        process_runner: Process runner for commands.
        selected_agent: Agent that implemented the Issue; also the default
            reviewer and the ``executor`` repair target.
        head_sha_before: SHA before review starts.
        expected_branch: Branch the worktree should be on.
        verification_results: Existing verification results from implementation.
        push_callback: Optional callable invoked after each reviewer patch is
            committed locally. Implementations should run the standard push
            safety checks and ``git push`` for ``expected_branch``.

    Returns:
        Tuple of (final_head_sha, final_verification_results).

    Raises:
        RuntimeError: If review does not converge within ``max_attempts``.
        UnknownAgentError: ``pre_pr_review.repair_agent`` names an unregistered agent.
    """
    from backend.core.use_cases.publication_continuation import active_publication_receipt
    from backend.core.use_cases.workflow_recovery_policy import active_session_observer
    from backend.core.use_cases.workflow_execution import WorkflowOutcomeUnknownError

    receipt = active_publication_receipt.get()
    review_config = config.pre_pr_review
    if receipt and not review_config.enabled:
        raise WorkflowOutcomeUnknownError("原审核配置已关闭，不能跳过审核。")
    if not review_config.enabled:
        _logger.info("Pre-PR review disabled for Issue #%d.", issue.number)
        return head_sha_before, verification_results

    config = config.for_next_agent_stage()
    reviewer_agent = resolve_reviewer_agent(issue, config, selected_agent)
    # review 阶段绑定的模型选择：只认 review 自己的绑定；换人（repair 交给
    # 别人 / 回退换 reviewer）即丢弃。逐候选现算，见下方候选遍历。
    from backend.core.use_cases.lifecycle_agent_resolution import (
        resolve_lifecycle_model_selection,
    )
    from backend.core.use_cases.run_agent_once import drop_model_selection_for_agent

    split_repair = not repair_agent_is_self(review_config.repair_agent)
    # 解析在循环之前：未注册的 repair_agent 必须在阶段开始前 fail-fast。
    repair_agent = resolve_repair_agent(
        review_config.repair_agent,
        issue=issue,
        config=config,
        reviewing_agent=reviewer_agent,
        executor_agent=selected_agent,
    )
    reviewer_profile = (
        resolve_reviewer_profile(reviewer_agent, config) if split_repair else AGENT_PROFILE_RUN
    )
    # 审核者候选链：主审核者"跑不起来"（CLI 缺失 / 额度耗尽 / 进程级失败 / 超时）
    # 时顺延下一个候选，而不是把整条 Issue 判死。候选恒 ≠ 本次 builder，独立性靠
    # 换人保证；游标跨 cycle 单调推进，避免每轮重锤已宕机的 agent。
    reviewer_candidates = build_agent_candidates(
        config, reviewer_agent, exclude_agent=selected_agent
    )
    reviewer_candidate_index = 0

    max_attempts = max(1, review_config.max_attempts)
    timeout_seconds, inactivity_timeout = agent_timeouts(
        config,
        PHASE_REVIEW,
        max(1, review_config.timeout_seconds),
        review_config.inactivity_timeout_seconds or None,
    )
    review_scope = AgentSessionScope(
        issue_number=issue.number, phase=agent_session_phase(PHASE_REVIEW)
    )
    current_head = head_sha_before
    current_verification = list(verification_results)
    last_failure_summary = "Pre-PR review did not approve the changes."
    last_decision: ReviewerDecision | None = None
    last_action_summary = last_failure_summary
    last_cycle_verdict = "changes_requested"
    last_cycle_reviewer_patch_ignored = False
    last_cycle_reviewer_left_changes = False
    # 上一轮补丁在提交门禁上失败时的命令与输出，回喂给下一轮 reviewer；成功或首轮为 None
    pending_commit_failure: str | None = None
    _logger.info(
        "Starting pre-PR review for Issue #%d with reviewer '%s' (profile=%s, "
        "repair_agent=%s, split_repair=%s, max_attempts=%d, timeout=%ds, head=%s).",
        issue.number,
        reviewer_agent,
        reviewer_profile,
        repair_agent,
        split_repair,
        max_attempts,
        timeout_seconds,
        head_sha_before,
    )

    for attempt_index in range(max_attempts):
        cycle = attempt_index + 1
        attempt_started_at = time.monotonic()
        _logger.info(
            "Pre-PR review cycle %d/%d for Issue #%d: building review packet.",
            cycle,
            max_attempts,
            issue.number,
        )
        review_prompt = build_review_packet(
            issue=issue,
            worktree_path=worktree_path,
            config=config,
            process_runner=process_runner,
            verification_results=current_verification,
            head_sha=current_head,
            previous_commit_failure=pending_commit_failure,
            read_only_review=split_repair,
        )
        # 反馈只投喂给紧接着的这一轮；若本轮再次失败，except 分支会重新填充
        pending_commit_failure = None
        max_inner_attempts = max(0, review_config.commit_request_reminder_attempts)
        # 只读模式下也要能点名"审核者仍然改了文件"：记录审核前的工作树状态。
        reviewer_started_dirty = has_changes(worktree_path, process_runner)
        for inner_attempt in range(max_inner_attempts + 1):
            _logger.info(
                "Pre-PR review cycle %d/%d for Issue #%d: running reviewer '%s' "
                "(inner attempt %d/%d).",
                cycle,
                max_attempts,
                issue.number,
                reviewer_agent,
                inner_attempt + 1,
                max_inner_attempts + 1,
            )
            candidate_agent = reviewer_candidates[reviewer_candidate_index]
            while True:
                candidate_profile = (
                    resolve_reviewer_profile(candidate_agent, config)
                    if split_repair
                    else AGENT_PROFILE_RUN
                )
                resume_session_id = resolve_resumable_session_id(
                    worktree_path,
                    config=config,
                    agent_name=candidate_agent,
                    scope=review_scope,
                )
                if receipt and (
                    candidate_agent != receipt.reviewer or resume_session_id != receipt.session_id
                ):
                    raise WorkflowOutcomeUnknownError("审核会话已变化，不能换新会话重放。")
                # 候选索引前进过就说明上一个审核者跑不起来、这里是换人回退：
                # 先声明替代关系，观测侧才会新建一条独立 invocation 并以 retry_of
                # 关联，而不是把两次调用合并成一条成功记录。
                if reviewer_candidate_index > 0:
                    link_next_invocation(RETRY_REASON_EXECUTOR_FALLBACK)
                try:
                    review_result = run_agent_with_prompt_resilient(
                        candidate_agent,
                        review_prompt,
                        worktree_path,
                        process_runner,
                        config=config,
                        capture_output=True,
                        timeout_seconds=timeout_seconds,
                        inactivity_timeout_seconds=inactivity_timeout,
                        issue=issue,
                        transient_retry_attempts=(config.runner.transient_retry_attempts),
                        transient_retry_delay_seconds=(config.runner.transient_retry_delay_seconds),
                        profile=candidate_profile,
                        resume_session_id=resume_session_id,
                        **({"require_same_session": True} if receipt else {}),
                        **(
                            {"session_observer": observer}
                            if (observer := active_session_observer.get())
                            else {}
                        ),
                        model_selection=drop_model_selection_for_agent(
                            candidate_agent,
                            resolve_lifecycle_model_selection("review", config, issue=issue),
                        ),
                        invocation_phase=PHASE_REVIEW,
                        invocation_attempt=cycle,
                    )
                    raise_if_agent_daemon_stopping()
                    if (
                        receipt
                        and review_result.session_id
                        and review_result.session_id != receipt.session_id
                    ):
                        raise WorkflowOutcomeUnknownError("执行器返回不同审核会话，停止接续。")
                    receipt = None
                    break
                except (
                    AgentUnavailableError,
                    subprocess.CalledProcessError,
                    OSError,
                    subprocess.TimeoutExpired,
                ) as exc:
                    # Transient blips are already retried inside the resilient
                    # wrapper.剩下的都是该审核者跑不起来（CLI 缺失 / 额度耗尽 /
                    # 墙钟或静默超时 / 进程级崩溃）：顺延下一个候选，而不是判死
                    # 整个 Issue；候选耗尽才复刻今日的 escalate 行为交给外层阶梯。
                    next_index = reviewer_candidate_index + 1
                    if next_index >= len(reviewer_candidates):
                        if isinstance(exc, AgentUnavailableError):
                            raise
                        if is_provider_capacity_failure(exc):
                            raise ProviderCapacityError(
                                format_agent_execution_failure(exc), []
                            ) from exc
                        raise AgentExecutionError(format_agent_execution_failure(exc), []) from exc
                    next_agent = reviewer_candidates[next_index]
                    _logger.warning(
                        "Pre-PR review: reviewer '%s' could not run for Issue #%d (%s); "
                        "switching to reviewer '%s'.",
                        candidate_agent,
                        issue.number,
                        f"timeout after {exc.timeout}s"
                        if isinstance(exc, subprocess.TimeoutExpired)
                        else exc,
                        next_agent,
                    )
                    # 崩溃的审核者可能残留提交请求，换人前清掉以免污染下一个候选。
                    leftover_request = worktree_path / COMMIT_REQUEST_RELATIVE_PATH
                    if leftover_request.is_file():
                        leftover_request.unlink()
                    reviewer_candidate_index = next_index
                    candidate_agent = next_agent
                    # repair 目标随实际审核者重算（"self" 模式下 repair == reviewer）。
                    reviewer_agent = next_agent
                    repair_agent = resolve_repair_agent(
                        review_config.repair_agent,
                        issue=issue,
                        config=config,
                        reviewing_agent=reviewer_agent,
                        executor_agent=selected_agent,
                    )
                    continue
            reviewer_text = extract_agent_response_text(review_result)
            stdout_decision = parse_reviewer_decision(reviewer_text)

            # Check if reviewer requested changes via commit request
            request_path = worktree_path / COMMIT_REQUEST_RELATIVE_PATH
            commit_request_decision = (
                _read_commit_request_decision(request_path) if request_path.is_file() else None
            )
            reviewer_decision = _merge_reviewer_decisions(
                stdout_decision,
                commit_request_decision,
            )
            _logger.info(
                "Pre-PR review cycle %d/%d for Issue #%d: parsed verdict=%s "
                "(inner attempt %d/%d, stdout_parseable=%s, "
                "commit_request_verdict=%s, findings=%d).",
                cycle,
                max_attempts,
                issue.number,
                reviewer_decision.verdict,
                inner_attempt + 1,
                max_inner_attempts + 1,
                stdout_decision.parseable,
                commit_request_decision.verdict if commit_request_decision else "none",
                len(reviewer_decision.findings),
            )

            if (
                not split_repair
                and not reviewer_decision.has_human_blockers
                and inner_attempt < max_inner_attempts
                and reviewer_decision.has_findings
                and reviewer_decision.verdict == "changes_requested"
                and prepare_review_patch_retry(worktree_path, process_runner)
            ):
                _logger.info(
                    "Pre-PR review cycle %d/%d for Issue #%d: reviewer reported "
                    "%d finding(s) without a patch and commit request; re-prompting.",
                    cycle,
                    max_attempts,
                    issue.number,
                    len(reviewer_decision.findings),
                )
                review_prompt = build_commit_request_reminder_prompt(
                    review_prompt,
                    reviewer_decision.findings,
                    reminder_index=inner_attempt + 1,
                )
                continue
            break

        # 审-修分工（``repair_agent`` 非 self）：审核者只出结论。它越权写出的
        # 提交请求一律丢弃、不触发提交；改代码交给解析出的修复者，本轮 findings
        # 原样进入修复提示词。审核者已改的文件不回滚，随修复者的提交一起落地。
        reviewer_patch_ignored = False
        reviewer_left_changes = False
        if split_repair:
            reviewer_left_changes = not reviewer_started_dirty and has_changes(
                worktree_path, process_runner
            )
            if reviewer_left_changes:
                _logger.warning(
                    "Pre-PR review cycle %d/%d for Issue #%d: reviewer '%s' edited "
                    "files despite read-only mode; edits stay in the worktree and are "
                    "carried into this cycle's repair commit.",
                    cycle,
                    max_attempts,
                    issue.number,
                    reviewer_agent,
                )
            if request_path.is_file():
                reviewer_patch_ignored = True
                request_path.unlink()
                _logger.warning(
                    "Pre-PR review cycle %d/%d for Issue #%d: reviewer '%s' ran in "
                    "read-only mode but wrote a commit request; discarding it.",
                    cycle,
                    max_attempts,
                    issue.number,
                    reviewer_agent,
                )
            if reviewer_decision.verdict == "changes_requested" and reviewer_decision.has_findings:
                run_review_repair_agent(
                    issue=issue,
                    worktree_path=worktree_path,
                    config=config,
                    process_runner=process_runner,
                    repair_agent=repair_agent,
                    findings=reviewer_decision.findings,
                )

        elapsed_seconds = time.monotonic() - attempt_started_at
        _logger.info(
            "Pre-PR review cycle %d/%d for Issue #%d: reviewer exited with code %d after %.1fs.",
            cycle,
            max_attempts,
            issue.number,
            review_result.return_code,
            elapsed_seconds,
        )
        cycle_verdict = reviewer_decision.verdict
        request_path_was_present = request_path.is_file()
        if request_path_was_present:
            # 审-修分工模式下写出补丁的是修复者，日志必须如实反映是谁提交的。
            patch_author = f"repairer '{repair_agent}'" if split_repair else "reviewer"
            _logger.info(
                "Pre-PR review cycle %d/%d for Issue #%d: %s wrote "
                "commit request; processing through commit proxy.",
                cycle,
                max_attempts,
                issue.number,
                patch_author,
            )
            cycle_verdict = "changes_requested"
            try:
                current_verification = commit_requested_changes(
                    issue,
                    worktree_path,
                    config,
                    process_runner,
                    expected_branch=expected_branch,
                )
                current_head = get_head_sha(worktree_path, process_runner)
                if push_callback is not None:
                    _logger.info(
                        "Pre-PR review cycle %d/%d for Issue #%d: pushing "
                        "%s patch from %s to remote.",
                        cycle,
                        max_attempts,
                        issue.number,
                        patch_author,
                        current_head,
                    )
                    push_callback()
                # commit_requested_changes 正常返回意味着补丁已通过 staging 后
                # 的 verification 重跑（失败会抛 VerificationFailedError）。
                # 因此 approved + 补丁提交成功应当轮收敛，而不是被强制降级为
                # changes_requested 后在最后一轮必然硬失败。
                if reviewer_decision.verdict == "approved":
                    cycle_verdict = "approved"
                    action_summary = "reviewer approved and runner committed follow-up patch"
                elif split_repair:
                    action_summary = (
                        f"repairer '{repair_agent}' patched and runner committed "
                        "follow-up changes"
                    )
                else:
                    action_summary = "reviewer patched and runner committed follow-up changes"
                last_failure_summary = action_summary
                _logger.info(
                    "Pre-PR review cycle %d/%d for Issue #%d: %s " "changes committed at head %s.",
                    cycle,
                    max_attempts,
                    issue.number,
                    patch_author,
                    current_head,
                )
            except EmptyCommitRequestError:
                # reviewer 写了 commit-request 却没有任何实际文件改动：这是良性
                # 空操作（例如建议的改动与现状一致，或上一轮 cycle 已提交修复），
                # 不应被当成 "patch failed" 而让整个 runner 硬失败。
                # 回退到 reviewer 解析出的真实 verdict：若为 approved 则收敛，
                # 若为 changes_requested 则继续循环并在用尽次数后走软失败路径。
                # commit_requested_changes 在抛出前已移除残留的 commit-request 文件。
                cycle_verdict = reviewer_decision.verdict
                if reviewer_decision.verdict == "approved":
                    action_summary = "reviewer approved with an empty commit request"
                elif split_repair:
                    action_summary = f"repairer '{repair_agent}' produced no committable diff"
                else:
                    action_summary = "reviewer requested changes but produced no committable diff"
                last_failure_summary = action_summary
                _logger.info(
                    "Pre-PR review cycle %d/%d for Issue #%d: empty commit "
                    "request handled as verdict=%s.",
                    cycle,
                    max_attempts,
                    issue.number,
                    reviewer_decision.verdict,
                )
            except CandidateStackPausedError:
                raise
            except Exception as exc:  # noqa: BLE001
                action_summary = f"{patch_author} patch failed to commit: {exc}"
                last_failure_summary = action_summary
                # 把门禁失败(命令+输出)回喂给下一轮 reviewer,并把失败补丁 unstage,
                # 让下一轮在干净索引上按反馈修订,而不是让残留的 staged 内容被 git
                # add -A 原样重提、无限撞同一堵墙。
                if isinstance(exc, VerificationFailedError):
                    pending_commit_failure = format_verification_failure(exc.verification_results)
                else:
                    pending_commit_failure = str(exc)
                unstage_changes(worktree_path, process_runner)
                _logger.exception(
                    "Pre-PR review cycle %d/%d for Issue #%d: reviewer commit request failed.",
                    cycle,
                    max_attempts,
                    issue.number,
                )
                github_client.comment_issue(
                    issue.number,
                    build_pre_pr_review_result_comment(
                        verdict="changes requested",
                        reviewer=reviewer_agent,
                        head_before=head_sha_before,
                        head_after=current_head,
                        verification_passed=False,
                        findings_high=0,
                        findings_medium=0,
                        findings_low=0,
                        action_summary=action_summary,
                        cycle=cycle,
                        repairer=repair_agent if split_repair else None,
                        reviewer_patch_ignored=reviewer_patch_ignored,
                        reviewer_left_changes=reviewer_left_changes,
                    ),
                )
                if cycle >= max_attempts:
                    if isinstance(exc, VerificationFailedError):
                        # 修复轮次用尽仍卡在提交门禁：再重跑也撞同一堵墙（门禁可能误判，
                        # 如把合并进来的 main 代码算作本次改动），转 blocked 交人判断。
                        raise HumanActionRequiredError(
                            issue.number,
                            CheckActionDirective(
                                block_type="pre_pr_review_commit_gate",
                                summary=(
                                    f"Pre-PR review patch failed the commit gate in the last "
                                    f"of {max_attempts} cycle(s): {pending_commit_failure}"
                                ),
                                next_action=(
                                    "Fix the gate failure (or the gate itself if it misfires), "
                                    "commit and push the branch, then run "
                                    f"`kc blocked-continue {issue.number}`."
                                ),
                            ),
                            [],
                        ) from exc
                    raise RuntimeError(f"Pre-PR review repair failed: {exc}") from exc
                continue
        else:
            if reviewer_decision.verdict == "approved":
                action_summary = "reviewer approved without changes"
            elif reviewer_decision.parseable:
                if split_repair and reviewer_decision.has_findings:
                    action_summary = (
                        "reviewer reported findings; the repairer produced no commit request"
                    )
                elif reviewer_decision.has_findings:
                    action_summary = "reviewer reported findings but produced no commit request"
                else:
                    action_summary = "reviewer requested changes without a commit request"
            else:
                action_summary = "reviewer returned no parseable verdict"
            last_failure_summary = action_summary

        comment_body = build_pre_pr_review_result_comment(
            verdict="approved" if cycle_verdict == "approved" else "changes requested",
            reviewer=reviewer_agent,
            head_before=head_sha_before,
            head_after=current_head,
            verification_passed=all(r.return_code == 0 for r in current_verification),
            findings_high=reviewer_decision.findings_high,
            findings_medium=reviewer_decision.findings_medium,
            findings_low=reviewer_decision.findings_low,
            action_summary=action_summary,
            cycle=cycle,
            findings=reviewer_decision.findings,
            findings_critical=reviewer_decision.findings_critical,
            repairer=repair_agent if split_repair else None,
            reviewer_patch_ignored=reviewer_patch_ignored,
            reviewer_left_changes=reviewer_left_changes,
            repair_report=reviewer_decision,
        )
        github_client.comment_issue(issue.number, comment_body)
        _logger.info(
            "Pre-PR review cycle %d/%d for Issue #%d: wrote result comment "
            "with verdict=%s and action=%s.",
            cycle,
            max_attempts,
            issue.number,
            "approved" if cycle_verdict == "approved" else "changes_requested",
            action_summary,
        )
        last_decision = reviewer_decision
        last_action_summary = action_summary
        last_cycle_verdict = cycle_verdict
        last_cycle_reviewer_patch_ignored = reviewer_patch_ignored
        last_cycle_reviewer_left_changes = reviewer_left_changes
        if reviewer_decision.repairs is not None and reviewer_decision.has_human_blockers:
            blocker_summary = "\n".join(
                f"{repair.finding.title}: {repair.blocker.strip()}"
                for repair in reviewer_decision.repairs
                if is_human_blocker_repair(repair)
            )
            raise HumanActionRequiredError(
                issue.number,
                CheckActionDirective(
                    block_type="pre_pr_review_repair",
                    summary=f"{reviewer_decision.summary}\n{blocker_summary}".strip(),
                    next_action="Resolve the recorded repair blockers, then continue the Issue.",
                ),
                [],
            )
        if action_summary.startswith("reviewer approved") and all(
            result.return_code == 0 for result in current_verification
        ):
            _logger.info(
                "Pre-PR review approved Issue #%d after %d cycle(s).",
                issue.number,
                cycle,
            )
            mark_agent_session_complete(
                worktree_path,
                agent_name=reviewer_agent,
                scope=review_scope,
            )
            return current_head, current_verification

    # 最后一轮仍有未解决问题时保留补丁和报告，不能将提交成功视为修复完成。
    final_decision = last_decision
    if final_decision is None:
        final_decision = ReviewerDecision(
            verdict="changes_requested",
            summary="Pre-PR review produced no parseable decision.",
        )
    # The per-cycle comment above already recorded findings for the last
    # attempt; only emit the trailing summary comment when no per-cycle
    # comment has been written yet (defensive guard for harness coverage
    # where cycles were skipped).
    if max_attempts == 0:
        github_client.comment_issue(
            issue.number,
            build_pre_pr_review_result_comment(
                verdict="changes requested",
                reviewer=reviewer_agent,
                head_before=head_sha_before,
                head_after=current_head,
                verification_passed=all(r.return_code == 0 for r in current_verification),
                findings_high=final_decision.findings_high,
                findings_medium=final_decision.findings_medium,
                findings_low=final_decision.findings_low,
                action_summary=last_action_summary,
                cycle=max_attempts,
                findings=final_decision.findings,
                findings_critical=final_decision.findings_critical,
                repairer=repair_agent if split_repair else None,
                reviewer_patch_ignored=last_cycle_reviewer_patch_ignored,
                reviewer_left_changes=last_cycle_reviewer_left_changes,
            ),
        )
    if last_cycle_verdict == "approved":
        _logger.info(
            "Pre-PR review accepted final approval for Issue #%d on the last cycle.",
            issue.number,
        )
        mark_agent_session_complete(
            worktree_path,
            agent_name=reviewer_agent,
            scope=review_scope,
        )
        return current_head, current_verification

    _logger.warning(
        "Pre-PR review did not approve Issue #%d after %d attempt(s): %s",
        issue.number,
        max_attempts,
        last_failure_summary,
    )
    raise RuntimeError(
        f"Pre-PR review did not approve after {max_attempts} attempt(s): {last_failure_summary}"
    )
