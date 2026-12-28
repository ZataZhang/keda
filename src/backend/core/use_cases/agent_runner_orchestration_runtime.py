"""Agent Runner 的单轮队列调度实现。"""

from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta
from pathlib import Path

from backend.core.shared.interfaces.agent_runner import (
    GitHubApiPermissionError,
    GitHubApiRateLimitError,
    GitHubApiUnavailableError,
    GitHubOperationOutcomeUnknownError,
)
from backend.core.shared.interfaces.runner_claim_guard import clear_active_runner_claim_guard
from backend.core.shared.interfaces.workflow import WorkflowIssueActiveError
from backend.core.shared.models.agent_runner import TokenUsage
from backend.core.shared.models.publish_stage import PublishStage
from backend.core.shared.models.runner_recovery import (
    RecoveryFailureCategory,
    RecoveryFailureRecord,
    RecoveryRunRecord,
)
from backend.core.shared.models.workflow import WorkflowRunState
from backend.core.use_cases.agent_daemon_shutdown import (
    AgentDaemonShutdownInterrupt,
    _skip_issue_on_daemon_shutdown,
)
from backend.core.use_cases.agent_runner_blocked_claim import BlockedWorktreeClaimedError
from backend.core.use_cases.agent_runner_claim_arbitration import ClaimArbitrationLost
from backend.core.use_cases.agent_runner_claim_lease import ClaimLeaseLost
from backend.core.use_cases.agent_runner_direct_pr_label import PublishStageSelection
from backend.core.use_cases.agent_runner_events import sanitize_recovery_diagnostic
from backend.core.use_cases.agent_runner_factory import RecoveryStorageError
from backend.core.use_cases.agent_runner_failure_marking import (
    _mark_issue_blocked,
    _mark_issue_failed,
)
from backend.core.use_cases.agent_runner_issue_admission import _has_published_direct_pr_handoff
from backend.core.use_cases.agent_runner_lifecycle import (
    LifecycleEventType,
    build_attempt_event_detail,
    record_lifecycle_event,
    record_lifecycle_terminal,
    resolve_lifecycle_prd_path,
)
from backend.core.use_cases.agent_runner_orchestrate import (
    AppConfig,
    AttemptResult,
    DependencyEnvironmentBlockedError,
    ForbiddenBlockedError,
    HumanActionRequiredError,
    IContentGenerator,
    IGitHubClient,
    IProcessRunner,
    IRunHistoryStore,
    IRunnerLiveView,
    IssueBlockedDuringNoChangeError,
    IssueSummary,
    _append_run_record_locked,
    _find_worktree_path_for_issue,
    _guard_blocked_issue_has_resolution,
    _guard_running_issue_is_rework,
    _logger,
    _persist_attempt_result,
    choose_agent,
    run_blocked_graph,
    run_delivery_graph,
    run_publication_recovery_graph,
    run_rework_graph,
)
from backend.core.use_cases.agent_runner_orchestration_models import (
    RunOnceRequest,
)
from backend.core.use_cases.agent_runner_prd_activity import (
    PrdActivityConflictError,
    PrdActivityLease,
)
from backend.core.use_cases.agent_runner_recovery_policy import (
    classify_recovery_failure,
    find_cause,
    has_cause,
)
from backend.core.use_cases.agent_runner_recovery_report import (
    _local_recovery_report_path,
    _write_recovery_report,
)
from backend.core.use_cases.agent_runner_validation_gate import process_validation_gate
from backend.core.use_cases.agent_runner_workflow import (
    transition_issue_workflow_state,
)
from backend.core.use_cases.agent_invocation_tracing import active_invocation_trace_context
from backend.core.use_cases.agent_runner_worktree_probe import (
    _has_existing_local_commit_ready_for_publish,
    _read_issue_worktree_head,
    _worktree_needs_rebase_recovery,
)
from backend.core.use_cases.coordination_heartbeat import active_coordination_heartbeat
from backend.core.use_cases.issue_retry_overrides import (
    IssueRetryOverrideRequest,
    prepare_issue_retry_override,
)
from backend.core.use_cases.lifecycle_agent_resolution import attach_prd_lifecycle_overrides
from backend.core.use_cases.monitor_issue_refresh import (
    bind_monitor_issue_refresh_context,
    reset_monitor_issue_refresh_context,
    trigger_bound_monitor_issue_refresh,
)
from backend.core.use_cases.workflow_execution import WorkflowOutcomeUnknownError
from backend.core.use_cases.workflow_selection import (
    WorkflowSelection,
    start_selected_issue_workflow,
)
from backend.core.use_cases.worktree_dependency_context import (
    escalate_dependency_environment_failure,
)

__all__ = [
    "RunOnceRequest",
    "_has_existing_local_commit_ready_for_publish",
    "_has_published_direct_pr_handoff",
    "_worktree_needs_rebase_recovery",
    "process_validation_gate",
    "run_once",
]

RUNTIME_DEPENDENCY_NAMES = (
    "run_delivery_graph",
    "run_rework_graph",
    "run_blocked_graph",
    "run_publication_recovery_graph",
    "choose_agent",
    "_find_worktree_path_for_issue",
    "_worktree_needs_rebase_recovery",
    "_has_existing_local_commit_ready_for_publish",
)

_RECOVERY_BUDGET_SECONDS = 30 * 60
_RECOVERY_MAX_ATTEMPTS = 6


def _recovery_schedule(
    *,
    category: RecoveryFailureCategory,
    occurred_at: datetime,
    previous_attempts: int,
    github_client: IGitHubClient,
) -> tuple[datetime | None, datetime | None]:
    """同时返回下次调度和明确的限流解除时间，普通退避仍占用恢复预算。"""
    if category not in {
        RecoveryFailureCategory.TRANSIENT_NETWORK,
        RecoveryFailureCategory.RATE_LIMITED,
        RecoveryFailureCategory.OUTCOME_UNKNOWN,
    }:
        return None, None
    retry_at = occurred_at + timedelta(seconds=min(60 * (2**previous_attempts), 300))
    if category is RecoveryFailureCategory.RATE_LIMITED:
        api_budget = getattr(github_client, "_api_budget", None)
        pause_remaining_seconds = getattr(api_budget, "pause_remaining_seconds", None)
        if callable(pause_remaining_seconds):
            try:
                remaining_seconds = pause_remaining_seconds()
            except (OSError, ValueError):
                remaining_seconds = 0
            if (
                isinstance(remaining_seconds, (int, float))
                and math.isfinite(remaining_seconds)
                and remaining_seconds > 0
            ):
                reset_at = occurred_at + timedelta(seconds=remaining_seconds)
                return max(retry_at, reset_at), reset_at
    return retry_at, None


def run_issue_workflow(
    issue: IssueSummary,
    issue_kind: str,
    *,
    repo_path: Path,
    config: AppConfig,
    agent: str,
    github_client: IGitHubClient,
    process_runner: IProcessRunner,
    content_generator: IContentGenerator | None,
    run_history_store: IRunHistoryStore | None,
    run_trigger: str,
    effective_repo_id: str,
    output_view: IRunnerLiveView,
    publish_stage: PublishStage = PublishStage.NORMAL,
    selection: WorkflowSelection | None = None,
    prd_target: bool = False,
) -> int:
    """Process one discovered Issue end-to-end.

    Extracted from :func:`run_once` so it can run either sequentially or inside
    a thread pool. All failures are caught and recorded here; the function never
    raises, so the caller treats the return value as this Issue's exit-code
    contribution.

    Returns:
        ``0`` on success or skip, ``1`` on a recorded failure/block.
    """
    # 同步 worker 线程可能复用；先清除上一条 Issue 的上下文认领核验。
    clear_active_runner_claim_guard()
    monitor_refresh_token = bind_monitor_issue_refresh_context(
        store=run_history_store,
        repo_id=effective_repo_id,
        repo_path=repo_path,
        config=config,
    )
    # 在 worktree 创建前从 Issue 引用的 PRD 解析 lifecycle_agents 覆盖。
    issue = attach_prd_lifecycle_overrides(
        issue,
        repo_path,
        process_runner=process_runner,
        git_remote=config.git.remote,
    )
    issue, retry_override_claim = prepare_issue_retry_override(
        IssueRetryOverrideRequest(
            issue=issue,
            issue_kind=issue_kind,
            repo_id=effective_repo_id,
            config=config,
            run_history_store=run_history_store,
        )
    )
    lifecycle_prd_path = resolve_lifecycle_prd_path(issue)
    selected_agent = choose_agent(issue, config, agent)
    if retry_override_claim is not None:
        retry_override_claim.validate_selected_executor(selected_agent)
    output_view.register_issue(issue.number, selected_agent)
    run_started_at = datetime.now(UTC)
    used_agent = selected_agent
    lifecycle_start_detail = {
        "agent": selected_agent,
        "issue_kind": issue_kind,
        "run_trigger": run_trigger,
        "issue_url": issue.url,
    }
    recovery_store = getattr(github_client, "recovery_store", None)
    recovery_run_key = f"repo:{effective_repo_id}:issue:{issue.number}"
    storage_write_failed = False
    release_claim_on_exit = True
    claim_unverified = False
    claim_throttled = False

    def _record_started_and_claimed_events() -> None:
        # run id 与 backlog 启动侧一致，避免重复创建生命周期记录。
        for event_type in (LifecycleEventType.STARTED, LifecycleEventType.CLAIMED):
            record_lifecycle_event(
                store=run_history_store,
                repo_id=effective_repo_id,
                prd_path=lifecycle_prd_path,
                issue_number=issue.number,
                trigger=run_trigger,
                event_type=event_type,
                actor="runner",
                occurred_at=run_started_at.isoformat(),
                detail=lifecycle_start_detail,
            )

    def _on_attempt_recorded(result: AttemptResult, attempt_results: list[AttemptResult]) -> None:
        _persist_attempt_result(
            result=result,
            attempt_results=attempt_results,
            repo_id=effective_repo_id,
            issue_number=issue.number,
            github_client=github_client,
            run_history_store=run_history_store,
        )
        # 生命周期观测（旁路）：每次 Agent attempt 落一条事件；重试与恢复作为
        # 独立事件追加，后续成功不覆盖早先的失败历史。detail 形状唯一事实源
        # 见 :func:`build_attempt_event_detail`（含 token_usage，如可用）。
        attempt_detail = build_attempt_event_detail(result)
        record_lifecycle_event(
            store=run_history_store,
            repo_id=effective_repo_id,
            prd_path=lifecycle_prd_path,
            issue_number=issue.number,
            trigger=run_trigger,
            event_type=LifecycleEventType.ATTEMPT,
            actor="runner",
            occurred_at=result.started_at or None,
            event_key=f"attempt:{result.agent}:{result.attempt_number}:{result.started_at}",
            detail=attempt_detail,
        )
        if result.attempt_number > 1:
            record_lifecycle_event(
                store=run_history_store,
                repo_id=effective_repo_id,
                prd_path=lifecycle_prd_path,
                issue_number=issue.number,
                trigger=run_trigger,
                event_type=LifecycleEventType.RETRY,
                actor="runner",
                occurred_at=result.started_at or None,
                event_key=f"retry:{result.agent}:{result.attempt_number}",
                detail=attempt_detail,
            )
        if result.recovered:
            record_lifecycle_event(
                store=run_history_store,
                repo_id=effective_repo_id,
                prd_path=lifecycle_prd_path,
                issue_number=issue.number,
                trigger=run_trigger,
                event_type=LifecycleEventType.RECOVERED,
                actor="runner",
                occurred_at=result.finished_at or None,
                event_key=f"recovered:{result.agent}:{result.attempt_number}",
                detail=attempt_detail,
            )

    def _emit_agent_usage_event(flow: str, agent_name: str, usage: TokenUsage) -> None:
        """生命周期观测（旁路）：非 attempt 主体的 agent 调用用量落一条观测事件。

        观测事件不推进阶段、不占时长（lifecycle 侧过滤）；写入失败不阻断主流程
        （record_lifecycle_event 内部容错）。
        """
        record_lifecycle_event(
            store=run_history_store,
            repo_id=effective_repo_id,
            prd_path=lifecycle_prd_path,
            issue_number=issue.number,
            trigger=run_trigger,
            event_type=LifecycleEventType.AGENT_TOKEN_USAGE,
            actor="runner",
            event_key=(f"agent-token-usage:{flow}:{datetime.now(UTC).isoformat()}"),
            detail={
                "flow": flow,
                "agent": agent_name,
                "token_usage": {
                    "input_tokens": usage.input_tokens,
                    "output_tokens": usage.output_tokens,
                    "cache_read_input_tokens": usage.cache_read_input_tokens,
                    "cache_creation_input_tokens": usage.cache_creation_input_tokens,
                },
            },
        )

    def _record_interruption(
        reason: str,
        *,
        event: LifecycleEventType = LifecycleEventType.BLOCKED,
        head_sha: str | None = None,
    ) -> None:
        """同步本轮暂缓或阻塞终态，避免看板沿用之前的失败记录。"""
        record_lifecycle_terminal(
            store=run_history_store,
            repo_id=effective_repo_id,
            prd_path=lifecycle_prd_path,
            issue_number=issue.number,
            trigger=run_trigger,
            event_type=event,
            outcome=event.value,
            actor="runner",
            event_key=f"{event.value}:{run_started_at.isoformat()}",
            detail={"error_summary": reason, "head_sha": head_sha},
        )
        _append_run_record_locked(
            run_history_store=run_history_store,
            repo_id=effective_repo_id,
            repo_path=repo_path,
            issue=issue,
            trigger=run_trigger,
            agent=selected_agent,
            outcome=event.value,
            error_summary=reason,
            started_at=run_started_at,
        )

    def _record_recovery_failure(
        exc: Exception,
        *,
        local_only: bool = False,
    ) -> tuple[RecoveryRunRecord | None, Path | None]:
        """严格保存外部故障预算与人工交接报告。"""
        nonlocal storage_write_failed, release_claim_on_exit
        if recovery_store is None:
            return None, None
        occurred_at = datetime.now(UTC)
        safe_diagnostic = sanitize_recovery_diagnostic(str(exc))
        if isinstance(exc, GitHubApiRateLimitError):
            category = RecoveryFailureCategory.RATE_LIMITED
        elif isinstance(exc, GitHubApiPermissionError):
            category = RecoveryFailureCategory.AUTH
        elif isinstance(exc, GitHubOperationOutcomeUnknownError):
            category = RecoveryFailureCategory.OUTCOME_UNKNOWN
        elif isinstance(exc, RecoveryStorageError) or "conflict" in safe_diagnostic.lower():
            category = RecoveryFailureCategory.FATAL_STATE
        elif isinstance(exc, GitHubApiUnavailableError) and exc.is_write is False:
            category = classify_recovery_failure(
                diagnostic_text=safe_diagnostic,
                is_write=False,
            ).category
        else:
            category = classify_recovery_failure(
                diagnostic_text=safe_diagnostic,
                is_write=True,
            ).category
        report_path = repo_path / ".agent-runner" / "recovery" / f"issue-{issue.number}.md"
        try:
            previous_run = recovery_store.get_run(recovery_run_key)
            previous_attempts = (
                previous_run.recovery_attempts
                if previous_run is not None and previous_run.recovery_state == "waiting"
                else 0
            )
            retry_after, rate_limit_reset_at = _recovery_schedule(
                category=category,
                occurred_at=occurred_at,
                previous_attempts=previous_attempts,
                github_client=github_client,
            )
            recovery_run = recovery_store.record_failure(
                RecoveryFailureRecord(
                    run_key=recovery_run_key,
                    repository_id=effective_repo_id,
                    issue_number=issue.number,
                    occurred_at=occurred_at,
                    retry_after=retry_after,
                    rate_limit_reset_at=rate_limit_reset_at,
                    max_attempts=_RECOVERY_MAX_ATTEMPTS,
                    budget_seconds=_RECOVERY_BUDGET_SECONDS,
                    category=category,
                    error_summary=safe_diagnostic,
                    report_path=report_path.as_posix(),
                )
            )
            saved_path, report_text = _write_recovery_report(
                repo_path=repo_path,
                issue=issue,
                issue_kind=issue_kind,
                recovery_run=recovery_run,
                recovery_store=recovery_store,
            )
        except RecoveryStorageError as store_error:
            storage_write_failed = True
            release_claim_on_exit = False
            diagnostic = sanitize_recovery_diagnostic(str(store_error))
            fallback_run = RecoveryRunRecord(
                run_key=recovery_run_key,
                repository_id=effective_repo_id,
                issue_number=issue.number,
                first_failure_at=occurred_at,
                budget_deadline=occurred_at,
                resume_at=None,
                recovery_attempts=0,
                recovery_state="needs_human",
                failure_category=RecoveryFailureCategory.FATAL_STATE,
                error_summary=diagnostic,
                report_path=report_path.as_posix(),
            )
            try:
                saved_path, _ = _write_recovery_report(
                    repo_path=repo_path,
                    issue=issue,
                    issue_kind=issue_kind,
                    recovery_run=fallback_run,
                    recovery_store=recovery_store,
                    storage_error=diagnostic,
                )
            except OSError as report_error:
                _logger.error(
                    "Issue #%d recovery storage and local report both failed: %s",
                    issue.number,
                    report_error,
                )
                return fallback_run, None
            _logger.error(
                "Issue #%d strict recovery storage failed; business writes stopped. Report: %s",
                issue.number,
                saved_path,
            )
            return fallback_run, saved_path
        except OSError as report_error:
            storage_write_failed = True
            release_claim_on_exit = False
            _logger.error(
                "Issue #%d recovery state was saved but local report could not be written: %s",
                issue.number,
                report_error,
            )
            return recovery_run, None

        _logger.warning(
            "Issue #%d recovery state=%s category=%s report=%s",
            issue.number,
            recovery_run.recovery_state,
            recovery_run.failure_category.value,
            saved_path,
        )
        if (
            not local_only
            and recovery_run.recovery_state == "needs_human"
            and recovery_run.failure_category is not RecoveryFailureCategory.FATAL_STATE
        ):
            release_claim_on_exit = False
            try:
                github_client.comment_issue(issue.number, report_text)
            except Exception as notification_error:  # noqa: BLE001 - 同一报告留待后续续投。
                _logger.warning(
                    "Issue #%d handoff notification was not delivered; local report remains at %s: %s",
                    issue.number,
                    saved_path,
                    notification_error,
                )
            try:
                transition_issue_workflow_state(
                    github_client, issue.number, config, config.labels.blocked
                )
            except Exception as label_error:  # noqa: BLE001 - 标签切换失败不影响本地 handoff 状态。
                _logger.warning(
                    "Issue #%d could not be transitioned to %s after handoff: %s",
                    issue.number,
                    config.labels.blocked,
                    label_error,
                )
        return recovery_run, saved_path

    def _finish_api_failure(exc: Exception, *, local_only: bool = False) -> int:
        """统一记录 GitHub 故障的延期或阻塞结果。"""
        nonlocal storage_write_failed, release_claim_on_exit
        recovery_run, report_path = _record_recovery_failure(exc, local_only=local_only)
        if recovery_run is None:
            if isinstance(exc, GitHubApiPermissionError):
                _logger.error(
                    "Blocked Issue #%d on GitHub permission failure: %s", issue.number, exc
                )
                output_view.update_status(issue.number, "blocked")
                return 1
            _logger.warning("Deferred Issue #%d after GitHub API failure: %s", issue.number, exc)
            output_view.update_status(issue.number, "deferred")
            return 0
        if report_path is None:
            storage_write_failed = True
            release_claim_on_exit = False
        needs_human = recovery_run.recovery_state == "needs_human"
        _record_interruption(
            recovery_run.error_summary,
            event=LifecycleEventType.BLOCKED if needs_human else LifecycleEventType.DEFERRED,
        )
        output_view.update_status(issue.number, "blocked" if needs_human else "deferred")
        _logger.warning(
            "Issue #%d %s; recovery report: %s",
            issue.number,
            "requires human action" if needs_human else "deferred for recovery",
            report_path or "unavailable",
        )
        return 1 if needs_human else 0

    prd_activity_lease = PrdActivityLease(repo_path, lifecycle_prd_path, issue, selected_agent)

    recovery_graph = issue_kind in {
        "blocked_resolution",
        "running_publish_recovery",
        "direct_pr_cleanup",
    }
    claimed = issue_kind != "ready" and not recovery_graph
    outer_trace = active_invocation_trace_context()

    def _on_issue_claimed() -> None:
        nonlocal claimed
        claimed = True
        prd_activity_lease.start()
        # 认领成功后，首次交付、原节点接续和返工都将终态记录关联到实际主图。
        trace = active_invocation_trace_context()
        if (
            trace
            and outer_trace
            and trace.run_id.startswith("workflow:")
            and (trace.repo_id, trace.issue_number) == (effective_repo_id, issue.number)
        ):
            outer_trace.run_id = trace.run_id
        _record_started_and_claimed_events()
        if issue_kind == "blocked_resolution":
            record_lifecycle_event(
                store=run_history_store,
                repo_id=effective_repo_id,
                prd_path=lifecycle_prd_path,
                issue_number=issue.number,
                trigger=run_trigger,
                event_type=LifecycleEventType.UNBLOCKED,
                actor="runner",
                occurred_at=run_started_at.isoformat(),
                detail={"issue_kind": issue_kind},
            )
        if retry_override_claim is not None:
            retry_override_claim.consume()

    stage_selection = PublishStageSelection()
    try:
        if recovery_store is not None:
            persisted_recovery = recovery_store.get_run(recovery_run_key)
            is_daemon_trigger = "daemon" in run_trigger.lower()
            if (
                persisted_recovery is not None
                and persisted_recovery.recovery_state == "needs_human"
            ):
                if is_daemon_trigger:
                    safe_report_path = _local_recovery_report_path(
                        repo_path=repo_path,
                        issue_number=issue.number,
                        stored_path=persisted_recovery.report_path,
                    )
                    if (
                        safe_report_path is not None
                        and persisted_recovery.failure_category
                        is not RecoveryFailureCategory.FATAL_STATE
                    ):
                        try:
                            report_body = safe_report_path.read_text(encoding="utf-8")
                            github_client.comment_issue(issue.number, report_body)
                        except Exception as notification_error:  # noqa: BLE001 - 本地报告保留续投。
                            _logger.warning(
                                "Issue #%d handoff report remains undelivered at %s: %s",
                                issue.number,
                                persisted_recovery.report_path,
                                notification_error,
                            )
                    elif safe_report_path is None:
                        _logger.error(
                            "Issue #%d recovery report path is invalid; refusing to read or post it.",
                            issue.number,
                        )
                    if (
                        persisted_recovery.failure_category
                        is not RecoveryFailureCategory.FATAL_STATE
                    ):
                        try:
                            transition_issue_workflow_state(
                                github_client, issue.number, config, config.labels.blocked
                            )
                        except Exception as label_error:  # noqa: BLE001 - 切标失败留待后续重试。
                            _logger.warning(
                                "Issue #%d could not be transitioned to %s during daemon handoff: %s",
                                issue.number,
                                config.labels.blocked,
                                label_error,
                            )
                    output_view.update_status(issue.number, "blocked")
                    return 0
                # 显式 CLI 重跑代表人已处理阻塞；预算开启新周期，未决副作用身份不变，
                # 各写入口仍须先对账旧 operation_key。
                recovery_store.finish_run(recovery_run_key)
            elif (
                persisted_recovery is not None
                and persisted_recovery.recovery_state == "waiting"
                and persisted_recovery.resume_at is not None
                and persisted_recovery.resume_at > datetime.now(UTC)
                and is_daemon_trigger
            ):
                output_view.update_status(issue.number, "deferred")
                return 0
        # Ready Issue 先完成 claim election，再取得 PRD 锁。并发的 daemon 与
        # 定向 run 只有赢家会持锁，落败者不会误报失败或释放赢家的锁。
        if claimed:
            prd_activity_lease.start()
            _record_started_and_claimed_events()
        if selection is None:
            from backend.core.use_cases.agent_runner_factory import (
                create_workflow_definition_service,
            )
            from backend.core.use_cases.workflow_selection import (
                recovery_workflow,
                resolve_issue_workflow,
            )

            selection = (
                recovery_workflow(issue_kind)
                if issue_kind != "ready"
                else resolve_issue_workflow(
                    repository_root=repo_path,
                    issue=issue,
                    config=config,
                    github_client=github_client,
                    definition_service=create_workflow_definition_service(),
                    prd_target=prd_target,
                )
            )
        if selection.source != "builtin_default":
            from dataclasses import asdict

            from backend.core.shared.models.agent_runner_config import CLI_PRESET_NAME
            from backend.core.use_cases.agent_runner_factory import WorkflowRuntimeContext

            overrides: dict[str, object] = {"agent": selected_agent}
            startup_preset = config.agent_presets.get(CLI_PRESET_NAME)
            if startup_preset is not None:
                overrides["resolved_preset"] = asdict(startup_preset)
            runtime = WorkflowRuntimeContext(
                repository_id=effective_repo_id,
                repository_root=repo_path,
                config=config,
                issue=issue,
                github_client=github_client,
                process_runner=process_runner,
                recovery_store=recovery_store,
                content_generator=content_generator,
                on_claimed=_on_issue_claimed,
                supervision_locked=True,
            )
            try:
                workflow_run = start_selected_issue_workflow(
                    runtime, selection, overrides, prd_target=prd_target
                )
            except Exception as exc:
                if isinstance(exc, (ClaimArbitrationLost, ClaimLeaseLost)):
                    raise
                if not claimed and not isinstance(exc, WorkflowIssueActiveError):
                    _logger.error("Issue #%d workflow admission failed: %s", issue.number, exc)
                    return 1
                try:
                    path = _find_worktree_path_for_issue(repo_path, issue, config, process_runner)
                except Exception:  # noqa: BLE001 - 诊断不可掩盖原始执行错误。
                    path = None
                if path is not None:
                    attributed = escalate_dependency_environment_failure(exc, path)
                    if attributed is not exc:
                        raise attributed from exc
                raise
            if workflow_run.state != WorkflowRunState.SUCCEEDED:
                output_view.update_status(issue.number, workflow_run.state.value)
                _logger.info(
                    "Issue #%d workflow %s: %s",
                    issue.number,
                    workflow_run.run_id,
                    workflow_run.state.value,
                )
                return int(
                    workflow_run.state
                    in {
                        WorkflowRunState.FAILED,
                        WorkflowRunState.NEEDS_RECONCILIATION,
                        WorkflowRunState.CANCELLED,
                    }
                )
        elif selection.definition.id == "delivery":
            try:
                used_agent = run_delivery_graph(
                    selection=selection,
                    prd_target=prd_target,
                    issue=issue,
                    repo_path=repo_path,
                    config=config,
                    github_client=github_client,
                    process_runner=process_runner,
                    content_generator=content_generator,
                    publish_stage=publish_stage,
                    stage_selection=stage_selection,
                    repo_id=effective_repo_id,
                    on_claimed=_on_issue_claimed,
                    agent=selected_agent,
                    on_attempt_recorded=_on_attempt_recorded,
                    on_agent_usage=_emit_agent_usage_event,
                )
            except Exception as execution_exc:
                if not claimed:
                    raise
                # 依赖准备是「可恢复的准备 + 诊断」，绝不提前终止 Issue；因此当执行
                # 确实失败且能归因到记录在案的环境缺口（缺可执行文件 / 验证命令 127）
                # 时，改判为可恢复阻塞，而不是 agent/failed。
                dependency_block_exc: BaseException = execution_exc
                try:
                    claimed_worktree_path = _find_worktree_path_for_issue(
                        repo_path, issue, config, process_runner
                    )
                except Exception as locate_exc:  # noqa: BLE001 - 定位不到 worktree 就不做归属
                    _logger.debug(
                        "Issue #%d: worktree path not locatable, skipping dependency "
                        "environment attribution: %s",
                        issue.number,
                        locate_exc,
                    )
                else:
                    dependency_block_exc = escalate_dependency_environment_failure(
                        execution_exc, claimed_worktree_path
                    )
                if dependency_block_exc is not execution_exc:
                    raise dependency_block_exc from execution_exc
                raise
        elif selection.definition.id == "rework":
            _, marker = _guard_running_issue_is_rework(issue, config, github_client)
            if marker is None:
                output_view.update_status(issue.number, "skipped")
                return 0
            # 生命周期观测：rework 标记未被消费说明这是同一 PRD 的一次重做。
            record_lifecycle_event(
                store=run_history_store,
                repo_id=effective_repo_id,
                prd_path=lifecycle_prd_path,
                issue_number=issue.number,
                trigger=run_trigger,
                event_type=LifecycleEventType.RETRY,
                actor="runner",
                occurred_at=run_started_at.isoformat(timespec="seconds"),
                event_key=f"rework:{issue.number}:{marker.phase}:{marker.cycle}",
                detail={"marker_phase": marker.phase, "cycle": marker.cycle},
            )
            run_rework_graph(
                issue=issue,
                repo_path=repo_path,
                config=config,
                github_client=github_client,
                process_runner=process_runner,
                marker=marker,
                repo_id=effective_repo_id,
                agent=selected_agent,
            )
        elif selection.definition.id == "blocked":
            marker = _guard_blocked_issue_has_resolution(issue, github_client)
            if marker is None:
                output_view.update_status(issue.number, "skipped")
                return 0
            used_agent = run_blocked_graph(
                on_claimed=_on_issue_claimed,
                issue=issue,
                repo_path=repo_path,
                config=config,
                github_client=github_client,
                process_runner=process_runner,
                content_generator=content_generator,
                marker=marker,
                publish_stage=publish_stage,
                stage_selection=stage_selection,
                repo_id=effective_repo_id,
                agent=selected_agent,
                on_attempt_recorded=_on_attempt_recorded,
                on_agent_usage=_emit_agent_usage_event,
            )
        elif selection.definition.id == "recovery":
            run_publication_recovery_graph(
                on_claimed=_on_issue_claimed,
                cleanup_only=issue_kind == "direct_pr_cleanup",
                issue=issue,
                repo_path=repo_path,
                config=config,
                github_client=github_client,
                process_runner=process_runner,
                content_generator=content_generator,
                publish_stage=publish_stage,
                stage_selection=stage_selection,
                repo_id=effective_repo_id,
                agent=selected_agent,
            )
        else:
            raise ValueError("没有匹配的内置图绑定。")
        _logger.info("Completed Issue #%d: %s", issue.number, issue.title)
        output_view.update_status(issue.number, "completed")
        record_lifecycle_event(
            store=run_history_store,
            repo_id=effective_repo_id,
            prd_path=lifecycle_prd_path,
            issue_number=issue.number,
            trigger=run_trigger,
            event_type=LifecycleEventType.IMPLEMENTATION_COMPLETED,
            actor="runner",
            detail={"agent": used_agent},
        )
        _append_run_record_locked(
            run_history_store=run_history_store,
            repo_id=effective_repo_id,
            repo_path=repo_path,
            issue=issue,
            trigger=run_trigger,
            agent=used_agent,
            outcome="completed",
            error_summary=None,
            started_at=run_started_at,
        )
        if recovery_store is not None:
            recovery_store.finish_run(recovery_run_key)
        return 0
    except AgentDaemonShutdownInterrupt:
        _skip_issue_on_daemon_shutdown(issue.number, output_view)
        return 0
    except (GitHubApiRateLimitError, GitHubApiUnavailableError, GitHubApiPermissionError) as exc:
        if _skip_issue_on_daemon_shutdown(issue.number, output_view):
            return 0
        claim_throttled = isinstance(exc, GitHubApiRateLimitError)
        return _finish_api_failure(exc)

    except (
        ForbiddenBlockedError,
        HumanActionRequiredError,
        IssueBlockedDuringNoChangeError,
        DependencyEnvironmentBlockedError,
    ) as exc:
        # 这些情况都是「等人」而非「执行失败」：Issue 进入可恢复的 agent/blocked，
        # 人给出决定后 `kc blocked-continue` 继续，不占用 agent/failed 语义。
        blocked_head_sha = _read_issue_worktree_head(repo_path, issue, config, process_runner)
        _mark_issue_blocked(
            issue=issue,
            config=config,
            github_client=github_client,
            exc=exc,
        )
        _logger.error("Blocked Issue #%d: %s", issue.number, exc)
        output_view.log(str(exc))
        output_view.update_status(issue.number, "blocked")
        _record_interruption(str(exc), head_sha=blocked_head_sha)
        return 1

    except WorkflowIssueActiveError as exc:
        output_view.update_status(issue.number, "skipped")
        _logger.info("%s", exc)
        return 0
    except WorkflowOutcomeUnknownError as exc:
        output_view.update_status(issue.number, "needs_reconciliation")
        _logger.warning("Issue #%d 需要核对，暂停自动操作：%s", issue.number, exc)
        return 1
    except PrdActivityConflictError as exc:
        # Fresh lock means another execution path owns the PRD. Skip without
        # marking the shared Issue failed or changing the holder's workflow label.
        _logger.info("Issue #%d PRD activity lock is held; skipping: %s", issue.number, exc)
        output_view.update_status(issue.number, "skipped")
        return 0

    except ClaimArbitrationLost as exc:
        # 首次领取仲裁落败：Issue 归更早的认领者。这里既不能标 failed 也不能改
        # 标签（会把赢家的 running 覆盖掉），按 skip 返回 0。
        _logger.info("Issue #%d claim arbitration lost, skipping: %s", issue.number, exc)
        output_view.update_status(issue.number, "skipped")
        return 0

    except BlockedWorktreeClaimedError as exc:
        _logger.info(
            "Issue #%d worktree already claimed by another runner, skipping: %s",
            issue.number,
            exc,
        )
        output_view.update_status(issue.number, "skipped")
        return 0
    except RecoveryStorageError as exc:
        # 严格恢复账本不可写时禁止继续用 best-effort GitHub 标记掩盖故障。
        storage_write_failed = True
        release_claim_on_exit = False
        _record_recovery_failure(exc)
        _logger.error(
            "Issue #%d stopped because strict recovery storage is unavailable: %s",
            issue.number,
            exc,
        )
        output_view.update_status(issue.number, "blocked")
        return 1
    except Exception as exc:  # noqa: BLE001 - report queue failures and continue.
        if _skip_issue_on_daemon_shutdown(issue.number, output_view):
            return 0
        if lost := find_cause(exc, ClaimLeaseLost):
            # 只认失权异常的直接原因，不能把已换人或人工接管误判为暂时读失败。
            cause = lost.__cause__
            heartbeat = active_coordination_heartbeat()
            if (
                cause is None
                and heartbeat is not None
                and heartbeat.lost_to_rate_limit(
                    github_client=github_client, issue_number=issue.number
                )
                is True
            ):
                cause = GitHubApiRateLimitError("GitHub rate limit prevented lease renewal.")
            if isinstance(cause, GitHubApiRateLimitError) or (
                isinstance(cause, GitHubApiUnavailableError) and cause.is_write is False
            ):
                claim_unverified = True
                claim_throttled = isinstance(cause, GitHubApiRateLimitError)
                return _finish_api_failure(cause, local_only=True)
            # 已失权时停止交付，禁止修改新持有者的标签和评论。
            _logger.warning(
                "Issue #%d claim lease lost; abandoning delivery: %s", issue.number, exc
            )
            output_view.update_status(issue.number, "failed")
            return 1
        if _is_transient_github_failure(exc):
            # 直发交接的瞬时读失败被包进业务异常后，仍要留下现场，不能写成实现失败。
            _logger.warning(
                "Deferred Issue #%d after a transient GitHub read; "
                "leaving the publication scene: %s",
                issue.number,
                exc,
            )
            output_view.update_status(issue.number, "deferred")
            return 0
        if not claimed:
            _logger.error("Issue #%d 尚未认领，未修改工单：%s", issue.number, exc)
            return 1
        try:
            _mark_issue_failed(issue=issue, config=config, github_client=github_client, exc=exc)
        except GitHubApiRateLimitError as throttled:
            _logger.warning("Issue #%d failure transition deferred after %s", issue.number, exc)
            _record_recovery_failure(throttled, local_only=True)
            output_view.update_status(issue.number, "deferred")
            return 1
        _logger.error("Failed Issue #%d: %s", issue.number, exc)
        output_view.update_status(issue.number, "failed")
        record_lifecycle_terminal(
            store=run_history_store,
            repo_id=effective_repo_id,
            prd_path=lifecycle_prd_path,
            issue_number=issue.number,
            trigger=run_trigger,
            event_type=LifecycleEventType.FAILED,
            outcome="failed",
            actor="runner",
            detail={"error_summary": str(exc)},
        )
        _append_run_record_locked(
            run_history_store=run_history_store,
            repo_id=effective_repo_id,
            repo_path=repo_path,
            issue=issue,
            trigger=run_trigger,
            agent=selected_agent,
            outcome="failed",
            error_summary=str(exc),
            started_at=run_started_at,
        )
        return 1

    finally:
        trigger_bound_monitor_issue_refresh(github_client, issue.number)
        reset_monitor_issue_refresh_context(monitor_refresh_token)
        clear_active_runner_claim_guard()
        prd_activity_lease.close()
        heartbeat = active_coordination_heartbeat()
        if heartbeat is not None and release_claim_on_exit and not storage_write_failed:
            heartbeat.release_claim(
                github_client=github_client,
                issue_number=issue.number,
                unverified=claim_unverified,
                throttled=claim_throttled,
            )


def _is_transient_github_failure(exc: BaseException) -> bool:
    """识别被业务异常包住的限流或暂时读失败。"""
    return has_cause(exc, (GitHubApiUnavailableError, GitHubApiRateLimitError))


def run_once(request: RunOnceRequest) -> int:
    """发现候选 Issue 并完成一轮处理。

    Args:
        request: 本轮调度配置、运行依赖和目标 Issue。

    Returns:
        本轮的退出码。
    """
    from backend.core.use_cases.agent_runner_orchestration_queue_pass import run_queue_pass

    return run_queue_pass(request)
