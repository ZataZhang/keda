"""Multi-repository runner — single polling pass across all targets."""

from __future__ import annotations

import logging
from collections.abc import Callable
from pathlib import Path

from backend.core.shared.models.agent_labels import is_human_controlled
from backend.core.shared.interfaces.agent_runner import (
    IAgentTranscriptRunner,
    IContentGenerator,
    IGitHubClient,
    IProcessRunner,
)
from backend.core.shared.interfaces.loop_scheduler import ILoopStateStore
from backend.core.shared.interfaces.runner_console import IRunHistoryStore
from backend.core.shared.models.agent_runner import RepositoryRunContext
from backend.core.shared.models.agent_runner_progress import RunProgressEvent
from backend.core.shared.models.publish_stage import PublishStage
from backend.core.use_cases.agent_runner_orchestrate import run_once

_logger = logging.getLogger(__name__)

# Hints in stderr/exception text that indicate a transient GitHub API/network
# failure rather than a logic error. Used to surface actionable recovery steps.
_TRANSIENT_NETWORK_ERROR_HINTS: tuple[str, ...] = (
    "api.github.com/graphql",
    'Post "https://api.github.com/graphql"',
    "connection reset by peer",
    "broken pipe",
    "Temporary failure in name resolution",
    "timeout",
    "EOF",
)

_RECOVERY_MESSAGE = (
    "Recovery: this appears to be a transient GitHub API network error; "
    "no issue labels were changed. Run `kc run` again to retry."
)


def _is_transient_network_error(exc: Exception) -> bool:
    """Return True when the exception looks like a transient network failure."""
    exc_text = f"{exc}"
    return any(hint.lower() in exc_text.lower() for hint in _TRANSIENT_NETWORK_ERROR_HINTS)


def run_agent_repositories_once(
    *,
    contexts: list[RepositoryRunContext],
    dry_run: bool,
    agent: str,
    max_issues: int,
    process_runner: IProcessRunner,
    github_client_factory: Callable[[Path], IGitHubClient],
    content_generator: IContentGenerator | None = None,
    run_history_store: IRunHistoryStore | None = None,
    loop_state_store_factory: Callable[[], ILoopStateStore] | None = None,
    run_trigger: str = "cli_run",
    max_prd_issues: int = 1,
    transcript_runner_factory: Callable[[Path], IAgentTranscriptRunner] | None = None,
    max_deliberation_issues: int = 1,
    target_issue: int | None = None,
    prd_target: bool = False,
    takeover_requested: bool = False,
    publish_stage: PublishStage = PublishStage.NORMAL,
    aggregate_pr: bool = False,
    progress_callback: Callable[[RunProgressEvent], None] | None = None,
) -> int:
    """Run one polling pass across all target repositories.

    Args:
        contexts: Resolved repository targets with merged configurations.
        dry_run: If True, only list ready issues without processing.
        agent: Agent override (auto, codex, claude).
        max_issues: Maximum issues to process per repository.
        process_runner: Runner for executing subprocess commands.
        github_client_factory: Factory that creates an IGitHubClient for a repo path.
        content_generator: Optional content generator for AI-generated PR content.
        run_history_store: Optional side-channel run history store.
        run_trigger: Trigger source recorded with each run record.
        max_prd_issues: Maximum rework-prd issues to process per repository.
        transcript_runner_factory: Optional factory that returns an
            :class:`IAgentTranscriptRunner` for a repo path. When omitted, the
            Phase 0 deliberation queue is skipped (zero regression for callers
            that do not assemble a runner).
        max_deliberation_issues: Maximum ``agent/deliberate`` Issues to process
            per Phase 0 pass.
        target_issue: 定向目标 Issue 编号（``kc run --issue``）。非 ``None``
            时每仓只处理该 Issue（仍走依赖门禁与 claim），其余 ready Issue
            一律不动；``None`` 保持既有"按优先级捞队列"行为。
        publish_stage: 发布档位（``kc run --fast-merge`` / ``--direct-pr``），仅本次
            运行生效；默认 ``NORMAL`` 与今天完全一致。
        aggregate_pr: 仅在 ``kc run --all-ready --aggregate-pr`` 下启用；全部选中
            Issue 成功后才将本轮冻结集合交给共享批次聚合用例。
        progress_callback: 可选的前台生命周期阶段通知回调。

    Returns:
        Exit code (0 on success, 1 if any repository failed).
    """
    from backend.core.use_cases.agent_onboarding import assert_run_gate
    from backend.core.use_cases.agent_runner_orchestrate import (
        process_prd_rework_issues,
    )

    aggregated_exit_code = 0
    loop_state_store = loop_state_store_factory() if loop_state_store_factory else None
    for context in contexts:
        _logger.info(
            "Running once for repository '%s' (%s).",
            context.repo_id,
            context.display_name,
        )
        # 启动前门禁（FR-5）：任何 GitHub 侧动作（claim / 标签 / worktree）之前，
        # 先确认本轮会调用的 agent 在本机可执行。dry-run 同样检查——预览的用途
        # 就是"这次会不会跑起来"，配置指向没装的 CLI 时必须当场说破。
        assert_run_gate(context.config, agent_override=agent)
        github_client = github_client_factory(context.repo_path)

        workflow_issues: frozenset[int] = frozenset()
        if not dry_run:
            try:
                workflow_issues = process_resumable_workflows(
                    may_recover_check=lambda number: number == target_issue,
                    context=context,
                    github_client=github_client,
                    process_runner=process_runner,
                    content_generator=content_generator,
                )
            except Exception as exc:  # noqa: BLE001 - workflow failures remain isolated per run.
                _logger.error(
                    "Persisted workflow dispatch failed for repository '%s': %s",
                    context.repo_id,
                    exc,
                )
                # 无法确认已有执行归属，不能把读取失败当作可领取。
                aggregated_exit_code = 1
                continue

        # Phase 0: Asynchronous Issue-comment deliberation on Issues opted in
        # via ``agent/deliberate``. Skipped when no transcript runner factory
        # was injected so existing callers (tests, ad-hoc scripts) keep their
        # previous behaviour.
        if not dry_run and transcript_runner_factory is not None:
            from backend.core.use_cases.agent_runner_deliberation_issues import (
                dispatch_discussion_workflows,
            )

            dispatch_discussion_workflows(
                repo_path=context.repo_path,
                config=context.config,
                github_client=github_client,
                transcript_runner_factory=transcript_runner_factory,
                max_issues=max_deliberation_issues,
                stale_rounds_before_hint=context.config.deliberation.stale_rounds_before_hint,
                repo_id=context.repo_id,
            )

        if not dry_run:
            try:
                process_prd_rework_issues(
                    repo_id=context.repo_id,
                    repo_path=context.repo_path,
                    config=context.config,
                    github_client=github_client,
                    process_runner=process_runner,
                    content_generator=content_generator,
                    max_issues=max_prd_issues,
                )
            except Exception as exc:  # noqa: BLE001 - isolate PRD rework failures.
                _logger.error(
                    "PRD rework phase failed for repository '%s': %s",
                    context.repo_id,
                    exc,
                )
        try:
            repo_exit_code = run_once(
                repo_path=context.repo_path,
                config=context.config,
                dry_run=dry_run,
                agent=agent,
                max_issues=max_issues,
                github_client=github_client,
                process_runner=process_runner,
                content_generator=content_generator,
                run_history_store=run_history_store,
                loop_state_store=loop_state_store,
                run_trigger=run_trigger,
                repo_id=context.repo_id,
                target_issue=target_issue,
                prd_target=prd_target,
                takeover_requested=takeover_requested,
                publish_stage=publish_stage,
                aggregate_pr=aggregate_pr,
                progress_callback=progress_callback,
                log_base=context.log_base,
                workflow_issues=workflow_issues,
            )
            if repo_exit_code != 0:
                aggregated_exit_code = 1
        except Exception as exc:  # noqa: BLE001 - isolate per-repo failures.
            aggregated_exit_code = 1
            if _is_transient_network_error(exc):
                _logger.error(
                    "Repository '%s' run_once failed: %s\n%s",
                    context.repo_id,
                    exc,
                    _RECOVERY_MESSAGE,
                )
            else:
                _logger.error(
                    "Repository '%s' run_once failed: %s",
                    context.repo_id,
                    exc,
                )
    return aggregated_exit_code


def process_resumable_workflows(
    *,
    context: RepositoryRunContext,
    github_client: IGitHubClient,
    process_runner: IProcessRunner,
    content_generator: IContentGenerator | None,
    may_recover_check: Callable[[int], bool] | None = None,
) -> frozenset[int]:
    """推进到期的持久工作流并返回本轮仍归工作流调度的 Issue。

    Args:
        context: 本轮仓库配置和路径。
        github_client: 当前仓库的平台客户端。
        process_runner: 工作流使用的命令执行器。
        content_generator: 已装配的内容生成服务。
        may_recover_check: 核对本轮调度范围和本机执行槽。

    Returns:
        本轮应排除在普通队列和崩溃对账之外的 Issue 编号。
    """
    from backend.core.shared.models.workflow import WorkflowNodeState, WorkflowRunState
    from backend.core.use_cases.agent_runner_factory import (
        WorkflowRuntimeContext,
        create_workflow_execution_service,
        create_workflow_run_store,
    )
    from backend.core.use_cases.delivery_continuation import ORPHANED_DELIVERY, interrupted_delivery

    workflow_store = create_workflow_run_store()
    active_runs = workflow_store.list_active_runs(context.repo_id)
    released_issues: set[int] = set()
    for active_run in active_runs:
        child = getattr(active_run, "is_supervision_child", False)
        if child:
            # 父运行已失去认领且仅在监督交接处中断，才可核对其唯一变基子节点。
            if active_run.state != WorkflowRunState.RUNNING:
                continue
            parent = workflow_store.get_run(str(active_run.trigger_inputs["parent_run_id"]))
            if not (
                parent
                and parent.repository_id == active_run.repository_id
                and parent.issue_number == active_run.trigger_inputs.get("issue_number")
                and parent.workflow_id == "delivery"
                and parent.selection_source == "builtin_default"
                and parent.state == WorkflowRunState.NEEDS_RECONCILIATION
                and any(
                    entry.node_id == "supervise"
                    and entry.state == "needs_reconciliation"
                    and (entry.checkpoint or {}).get("reconciliation_reason") == ORPHANED_DELIVERY
                    and entry.inputs.get("supervision_run_id") == active_run.run_id
                    for entry in workflow_store.list_executions(parent.run_id)
                )
            ):
                continue
        if active_run.state is WorkflowRunState.NEEDS_RECONCILIATION:
            if active_run.issue_number is not None:
                try:
                    from backend.core.use_cases.agent_runner_issue_admission import (
                        _has_published_direct_pr_handoff,
                    )

                    if getattr(active_run, "workflow_id", None) == "delivery":
                        from backend.core.use_cases.issue_recovery import IssueRecovery
                        from backend.core.use_cases.supervision_receipt import SupervisionReceipt

                        if may_recover_check and not may_recover_check(active_run.issue_number):
                            continue
                        recovery = IssueRecovery(context, github_client, process_runner)
                        if SupervisionReceipt(recovery, workflow_store, active_run).reconcile():
                            continue
                    handoff_issue = github_client.get_issue(active_run.issue_number)
                    if _has_published_direct_pr_handoff(github_client, handoff_issue):
                        # 只释放经过可信同轮 PR 核验的交接候选；普通未知工具写入仍留在
                        # 工作流排除集合中，不允许队列把它当作新任务重新运行。
                        released_issues.add(active_run.issue_number)
                except Exception as exc:  # noqa: BLE001 - 对账不明时继续 fail-closed。
                    _logger.warning(
                        "Could not verify a direct PR handoff for Issue #%d: %s",
                        active_run.issue_number,
                        exc,
                    )
            continue
        # 在途调用的结果未知，不能只凭进程退出重新执行；已提交的后继待办可接续。
        if active_run.state is WorkflowRunState.RUNNING:
            running = [
                step
                for step in workflow_store.list_executions(active_run.run_id)
                if step.state is WorkflowNodeState.RUNNING
            ]
            if child:
                from backend.core.use_cases.backlog_ci_delivery import REBASE_ACTIONS

                if (
                    len(running) != 1
                    or running[0].node_id != "repair_pr"
                    or running[0].inputs.get("repair_action") not in REBASE_ACTIONS
                ):
                    continue
            if running:
                from backend.core.use_cases.interrupted_validation import (
                    is_validation_candidate,
                    recover_validation,
                )
                from backend.core.use_cases.issue_recovery import IssueRecovery

                number = active_run.issue_number
                if (
                    number
                    and may_recover_check is not None
                    and may_recover_check(number)
                    and is_validation_candidate(workflow_store, active_run)
                ):
                    try:
                        with github_client.issue_supervision_lock(number) as owns_issue:
                            if owns_issue:
                                recover_validation(
                                    IssueRecovery(context, github_client, process_runner),
                                    workflow_store,
                                    active_run,
                                    github_client.get_issue(number),
                                )
                                released_issues.add(number)
                    except Exception as exc:  # noqa: BLE001 - 归属不明时仅隔离这条任务。
                        _logger.info("保留 Issue #%d 的检查工作流：%s", number, exc)
                    continue
                # 仅在原进程的运行认领已失效时接手标记，不能重放不确定的外部动作。
                from backend.core.use_cases.issue_recovery import ORPHANED_SUPERVISION

                source = getattr(active_run, "selection_source", None)
                standalone = (
                    source == "publication_recovery" and active_run.workflow_id == "pr-supervision"
                )
                if (source == "builtin_default" or standalone) and workflow_store.claim_run(
                    active_run.run_id
                ):
                    try:
                        if workflow_store.get_run(active_run.run_id) != active_run:
                            continue
                        attempts = workflow_store.list_attempts(active_run.run_id)
                        for step in running:
                            attempt_id = next(
                                (
                                    attempt.attempt_id
                                    for attempt in attempts
                                    if attempt.execution_id == step.execution_id
                                    and attempt.state == "running"
                                ),
                                None,
                            )
                            workflow_store.mark_needs_reconciliation(
                                step.execution_id,
                                ORPHANED_SUPERVISION if standalone or child else ORPHANED_DELIVERY,
                                attempt_id=attempt_id,
                            )
                    finally:
                        workflow_store.release_run(active_run.run_id)
                continue
        if getattr(
            active_run, "selection_source", None
        ) == "builtin_default" and active_run.trigger_inputs.get("parent_run_id"):
            # 只有父节点能恢复子图使用的工作树、执行器和发布绑定。
            continue
        try:
            current_issue = (
                github_client.get_issue(active_run.issue_number)
                if active_run.issue_number is not None
                else None
            )
            if current_issue is not None and is_human_controlled(current_issue.labels):
                continue
            workflow_runtime = WorkflowRuntimeContext(
                repository_id=context.repo_id,
                repository_root=context.repo_path,
                config=context.config,
                issue=current_issue,
                github_client=(github_client if active_run.issue_number is not None else None),
                process_runner=process_runner,
                recovery_store=getattr(github_client, "recovery_store", None),
                content_generator=content_generator,
            )
            workflow_execution_service = create_workflow_execution_service(workflow_runtime)
            workflow_execution_service.process_run(
                active_run.run_id,
                context.repo_path,
                max_nodes=100,
            )
        except Exception:  # noqa: BLE001 - 单条运行失败时，其余工作流仍可调度。
            _logger.exception("Could not dispatch workflow run %s.", active_run.run_id)
    protected = {run.issue_number for run in active_runs if run.issue_number is not None}
    for active_run in active_runs:
        if getattr(active_run, "workflow_id", None) != "delivery" or not active_run.issue_number:
            continue
        current = workflow_store.get_run(active_run.run_id)
        if current and interrupted_delivery(workflow_store, current):
            # 仅放行到已有失联对账和仲裁入口；原运行仍占用工单，不能创建新图。
            protected.discard(active_run.issue_number)
    return frozenset(protected - released_issues)
