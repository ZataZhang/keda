"""实现、检查、证据、受控提交与复验的单步操作。"""

from __future__ import annotations
from backend.core.use_cases.workflow_commit_baseline import (
    _commit_prd_context,
    _has_only_non_code_changes,
)

from collections.abc import Callable
import subprocess
from backend.core.use_cases.delivery_node_record import CommitInputs, record_delivery_outputs
import time
from dataclasses import replace
from datetime import datetime, timezone
from backend.core.shared.interfaces.runner_claim_guard import assert_active_runner_claim_owned
from backend.core.shared.models.agent_runner import (
    AgentCommitResult,
    AttemptResult,
    CommandResult,
    FailureType,
)
from backend.core.use_cases.invocation_node import runner_step
from backend.core.use_cases.workflow_bound_steps import (
    DeliveryOperation,
    run_commit_workflow as run_commit_workflow,
)
from backend.core.use_cases.agent_execution_request import (
    AgentExecutionRequest as AgentExecutionRequest,
    attempt_resume_session_id as _attempt_resume_session_id,
)
from backend.core.use_cases.agent_runner_check_result import CheckFailureHistory
from backend.core.use_cases.run_agent_once import (
    AttemptPhaseTimer,
    AgentUnavailableError,
    MaxRetriesExceededError,
    PrdDeliveryError,
    ProviderCapacityError,
    UnrecoverableError,
    _logger,
    _resolve_repo_id,
    build_recovery_prompt,
    classify_failure,
    commit_requested_changes,
    ensure_prd_delivery_ready,
    ensure_verification_passed,
    failed_verification_results,
    format_agent_execution_failure,
    format_recovery_failure_summary,
    get_head_sha,
    has_changes,
    run_agent,
    run_agent_with_prompt_resilient,
    run_fix_agent,
    run_verification,
    unstage_changes,
    wait_before_recovery_attempt,
)
from backend.core.use_cases.agent_invocation_tracing import PHASE_FIX, PHASE_IMPLEMENTATION
from backend.core.use_cases.agent_runner_progress_report import ProgressReport, read_progress_report
from backend.core.use_cases.agent_runner_claim_lease import ClaimLeaseLost
from backend.core.use_cases.agent_runner_attempt_recording import (
    _AttemptRecordContext,
    _classify_and_record_gate_failure,
    _emit_agent_usage,
    _handle_external_check_failure,
    _observe_validation_progress,
    _record_missing_commit,
    _record_attempt,
)
from backend.core.use_cases.agent_runner_delivery_closeout import (
    _DeliveryCloseoutContext,
    _attempt_delivery_closeout,
    _render_discarded_closeout_note,
    _render_prd_recovery_note,
)
from backend.core.use_cases.agent_runner_failure import (
    ForbiddenBlockedError,
    IssueBlockedDuringNoChangeError,
    is_recoverable_commit_request_error,
)
from backend.core.use_cases.agent_runner_workflow import is_issue_newly_blocked
from backend.core.use_cases.agent_runner_lifecycle_progress import (
    emit_execution_fix_progress as emit_fix,
    emit_execution_verification_progress as emit_verify,
    emit_pre_verifier_progress,
)
from backend.core.use_cases.agent_runner_memory import _resolve_memory_stores
from backend.core.use_cases.agent_runner_commit import describe_commit_failure
from backend.core.use_cases.agent_runner_feedback import (
    VerificationFailedError,
    format_prd_delivery_detail,
)
from backend.core.use_cases.agent_runner_structured_evidence import ValidationEvidenceError
from backend.core.use_cases.agent_runner_recovery_context import recovery_context
from backend.core.use_cases.agent_runner_session_store import (
    AgentSessionScope,
    mark_agent_session_complete,
)
from backend.core.use_cases.agent_runner_validation import (
    ValidationCommandFailure,
    ensure_no_misplaced_evidence_helpers,
    ensure_validation_commands_pass,
    ensure_validation_evidence_ready,
    format_validation_evidence_detail,
    format_validation_evidence_failure,
    resolve_issue_evidence_relpath,
    warn_legacy_evidence_helpers,
)
from backend.core.use_cases.lifecycle_agent_resolution import (
    resolve_lifecycle_agent,
    resolve_lifecycle_model_selection,
)
from backend.core.shared.models.publish_stage import PublishStage
from backend.core.use_cases.agent_runner_recovery import (
    persist_validation_stage_success,
    resolve_validation_stage_context,
)
from backend.core.use_cases.run_agent_once import drop_model_selection_for_agent


def _complete_validation_before_verifier(request: AgentExecutionRequest) -> None:
    """完成验证并在预 verifier 外部写入前严格保存阶段结果。"""
    validation_args = (request.issue, request.worktree_path, request.config, request.process_runner)
    ensure_validation_evidence_ready(*validation_args)
    emit_pre_verifier_progress(request.issue, request.repo_id)
    ensure_validation_commands_pass(*validation_args)
    if request.repo_id and request.config.runner.verification_commands:
        stage_context = resolve_validation_stage_context(
            repository_id=request.repo_id,
            issue_number=request.issue.number,
            worktree_path=request.worktree_path,
            config=request.config,
            process_runner=request.process_runner,
        )
        if stage_context is not None:
            persist_validation_stage_success(
                recovery_store=getattr(request.github_client, "recovery_store", None),
                stage_context=stage_context,
            )
    if request.before_verifier_callback is not None:
        request.before_verifier_callback()


def run_commit_with_diagnosis(request: AgentExecutionRequest) -> AgentCommitResult:
    """补齐原会话后，在诊断流程中执行提交图。"""
    from backend.core.use_cases.agent_recovery_diagnosis import execute_with_recovery_diagnosis

    if request.resume_session_id is None:
        request = replace(request, resume_session_id=request.latest_implementation_session())
    return execute_with_recovery_diagnosis(request, run_commit_workflow)


def bind_commit_steps(
    request: AgentExecutionRequest,
) -> tuple[dict[str, DeliveryOperation], Callable[[str], dict[str, object]]]:
    """绑定本次工作树的单步能力，图中的边负责恢复方向。

    Args:
        request: 已核实的提交基线、预算、执行器和暂存区上下文。

    Returns:
        阶段操作映射及调用前的输入快照提供器。
    """
    selected_agent = request.selected_agent
    issue = request.issue
    worktree_path = request.worktree_path
    config = request.config
    process_runner = request.process_runner
    before_sha = request.before_sha
    expected_branch = request.expected_branch
    prompt_override = request.prompt_override
    max_recovery_attempts = max(0, config.runner.max_recovery_attempts)
    recovery_retry_delay_seconds = max(0, config.runner.recovery_retry_delay_seconds)
    prd_relative_path, prd_baseline_content, prd_overrides, prd_preset_overrides = (
        _commit_prd_context(request)
    )
    # 实现阶段绑定的模型选择：显式换人（CLI --agent / 回退）时在此丢弃，保证 fix/closeout 继承有效选择。
    model_selection = drop_model_selection_for_agent(selected_agent, request.model_selection)
    publish_stage = request.publish_stage
    recovery_failure_summary = ""
    recovery_failure_type = "verification_failed"
    final_verification_results: list[CommandResult] = []
    attempt_results: list[AttemptResult] = []
    verifier_verdict = None  # set after the commit proxy fixes the reviewed tree
    pending_verifier_red_error = None
    active_reverify_constraints = None
    check_history = CheckFailureHistory()
    progress_history = CheckFailureHistory()

    attempt_index = -1
    attempt_phases = AttemptPhaseTimer()
    attempt_record_context: _AttemptRecordContext | None = None
    agent_command_result: CommandResult | None = None
    verification_results: list[CommandResult] = []
    delivery_gates_revalidated = False

    snapshot = CommitInputs(request, bool(prd_relative_path))

    def begin_attempt() -> None:
        nonlocal attempt_phases, attempt_record_context
        attempt_started_mono = time.monotonic()
        attempt_phases = AttemptPhaseTimer()
        attempt_started_iso = datetime.now(timezone.utc).isoformat()
        attempt_repo_id = request.repo_id or _resolve_repo_id(issue, worktree_path)
        attempt_record_context = _AttemptRecordContext(
            request=request,
            attempt_index=attempt_index,
            progress_history=progress_history if attempt_index < max_recovery_attempts else None,
            attempt_phases=attempt_phases,
            attempt_started_mono=attempt_started_mono,
            attempt_started_iso=attempt_started_iso,
            attempt_results=attempt_results,
            repo_id=attempt_repo_id,
            effective_model_selection=model_selection,
        )

    resumed_step = request.resume_step
    if resumed_step:
        recovery = int(resumed_step.inputs["recovery_attempt"])
        max_recovery_attempts = (
            min(max_recovery_attempts, int(resumed_step.inputs["max_recovery_attempts"]))
            - request.interruptions
        )
        attempt_index = recovery - int(resumed_step.node_id == "implement")
        if resumed_step.node_id == "implement":
            recovery_failure_type = str(
                resumed_step.inputs.get("failure_type", recovery_failure_type)
            )
            recovery_failure_summary = "上次执行中断，请核对已有改动和验证记录后继续修复。"
        else:
            begin_attempt()
            if resumed_step.node_id == "verifier":
                snapshot.committed_sha = str(resumed_step.inputs["commit_sha"])

    def stage_inputs(node_id: str) -> dict[str, object]:
        return snapshot.for_node(node_id, attempt_index, recovery_failure_type)

    def implement(*, recovery_instructions: str) -> str | AgentCommitResult:
        nonlocal \
            recovery_failure_type, \
            recovery_failure_summary, \
            attempt_index, \
            attempt_phases, \
            attempt_record_context, \
            agent_command_result
        attempt_index += 1
        if attempt_index > 0:
            emit_fix(request.issue, request.repo_id, attempt_index)
            wait_before_recovery_attempt(
                issue.number,
                recovery_attempt=attempt_index,
                max_recovery_attempts=max_recovery_attempts,
                delay_seconds=recovery_retry_delay_seconds,
            )
            assert_active_runner_claim_owned()

        begin_attempt()

        # Phase 1: 运行 agent 或 recovery prompt
        agent_command_result = None
        # 本轮要续传的会话（None = 全新会话）。声明了续传能力的 agent 才拿得到，
        # 其余一律 None，argv 与本特性之前逐字节一致。
        resume_session_id = _attempt_resume_session_id(request, attempt_index=attempt_index)
        try:
            if attempt_index == 0:
                if prompt_override is not None:
                    with runner_step("implementation"), attempt_phases.measure("agent"):
                        agent_command_result = run_agent_with_prompt_resilient(
                            selected_agent,
                            prompt_override + "\n\n" + recovery_instructions,
                            worktree_path,
                            process_runner,
                            config=config,
                            issue=issue,
                            transient_retry_attempts=(config.runner.transient_retry_attempts),
                            transient_retry_delay_seconds=(
                                config.runner.transient_retry_delay_seconds
                            ),
                            timeout_seconds=config.runner.timeout_seconds,
                            inactivity_timeout_seconds=config.runner.inactivity_timeout_seconds,
                            model_selection=model_selection,
                            resume_session_id=resume_session_id,
                            invocation_phase=PHASE_IMPLEMENTATION,
                            invocation_attempt=attempt_index + 1,
                        )
                else:
                    from backend.core.use_cases.agent_runner_handoff import (
                        resolve_execution_handoff_context,
                    )

                    effective_agent, pending_handoffs_section = resolve_execution_handoff_context(
                        issue.number, selected_agent, request.github_client
                    )
                    with attempt_phases.measure("agent"):
                        agent_command_result = run_agent(
                            effective_agent,
                            issue,
                            worktree_path,
                            config,
                            process_runner,
                            timeout_seconds=config.runner.timeout_seconds,
                            inactivity_timeout_seconds=config.runner.inactivity_timeout_seconds,
                            model_selection=model_selection,
                            resume_session_id=resume_session_id,
                            invocation_attempt=attempt_index + 1,
                            pending_handoffs_section=pending_handoffs_section,
                        )
            else:
                long_term_store, skill_store = _resolve_memory_stores(worktree_path, config.memory)
                recovery_prompt = build_recovery_prompt(
                    issue,
                    worktree_path,
                    recovery_attempt=attempt_index,
                    max_recovery_attempts=max_recovery_attempts,
                    failure_summary=recovery_failure_summary,
                    verification_results=final_verification_results,
                    memory_config=config.memory,
                    failure_type=recovery_failure_type,
                    long_term_store=long_term_store,
                    skill_store=skill_store,
                    evidence_dir=resolve_issue_evidence_relpath(config, issue),
                )
                recovery_timeout = (
                    config.runner.recovery_timeout_seconds or config.runner.timeout_seconds
                )
                with runner_step("fix"), attempt_phases.measure("agent"):
                    agent_command_result = run_agent_with_prompt_resilient(
                        selected_agent,
                        "\n\n".join(
                            (
                                recovery_prompt,
                                recovery_context(request, attempt_results),
                                recovery_instructions,
                            )
                        ),
                        worktree_path,
                        process_runner,
                        config=config,
                        issue=issue,
                        transient_retry_attempts=config.runner.transient_retry_attempts,
                        transient_retry_delay_seconds=(config.runner.transient_retry_delay_seconds),
                        timeout_seconds=recovery_timeout,
                        inactivity_timeout_seconds=config.runner.inactivity_timeout_seconds,
                        model_selection=model_selection,
                        resume_session_id=resume_session_id,
                        invocation_phase=PHASE_FIX,
                        session_phase=PHASE_IMPLEMENTATION,
                        invocation_attempt=attempt_index + 1,
                    )
            if agent_command_result is not None:
                record_delivery_outputs(exit_code=agent_command_result.return_code)
        except ClaimLeaseLost:
            # 认领已丢失时不得启动 recovery attempt；执行权已经交给新持有者。
            raise
        except AgentUnavailableError:
            # The agent CLI could not be launched; let the cross-agent fallback
            # skip to the next candidate instead of burning recovery attempts.
            raise
        except (
            RuntimeError,
            OSError,
            subprocess.CalledProcessError,
            subprocess.TimeoutExpired,
        ) as exc:
            failure_type = classify_failure(
                before_sha=before_sha,
                after_sha=before_sha,
                has_uncommitted=False,
                agent_result=CommandResult(("",), 0, "", ""),
                verification_results=[],
                exc=exc,
                detect_provider_errors=True,
            )
            attempt_phases.mark_failure_phase("agent")
            _record_attempt(
                attempt_record_context,
                failure_type=failure_type,
                detail=format_agent_execution_failure(exc),
            )
            if failure_type == FailureType.UNRECOVERABLE:
                raise UnrecoverableError(str(exc), attempt_results) from exc
            if failure_type == FailureType.FORBIDDEN_BLOCKED:
                raise ForbiddenBlockedError(str(exc), attempt_results) from exc
            if failure_type == FailureType.PROVIDER_CAPACITY:
                # The same provider will keep failing until its window resets;
                # escalate so the fallback chain can switch to another agent.
                raise ProviderCapacityError(str(exc), attempt_results) from exc
            if attempt_index >= max_recovery_attempts:
                raise MaxRetriesExceededError(attempt_results) from exc
            recovery_failure_summary = format_agent_execution_failure(exc)
            recovery_failure_type = failure_type.value
            recovery_failure_summary = format_agent_execution_failure(exc)
            _logger.warning(
                "Agent command failed for Issue #%d; asking agent to recover (%d/%d).",
                issue.number,
                attempt_index + 1,
                max_recovery_attempts,
            )
            return "retry"
        return "passed"

    def no_commits(
        has_uncommitted: bool,
        results: list[CommandResult],
        outcome: str,
        report: ProgressReport | None = None,
    ) -> str:
        nonlocal recovery_failure_type, recovery_failure_summary
        failure_type = _record_missing_commit(
            attempt_record_context, has_uncommitted, results, report
        )
        if attempt_index >= max_recovery_attempts:
            raise MaxRetriesExceededError(attempt_results)
        recovery_failure_type = failure_type.value
        recovery_failure_summary = attempt_results[-1].detail
        return outcome

    def check(*, empty_prd_attempts: int) -> str | AgentCommitResult:
        nonlocal \
            recovery_failure_type, \
            recovery_failure_summary, \
            attempt_record_context, \
            verification_results, \
            final_verification_results
        # Phase 1 成功结束：把 agent 自报的 token 用量回填进 attempt 记录上下文，
        # 供后续任何分支（成功或失败）记录 attempt 时一并落账。
        attempt_record_context = replace(
            attempt_record_context,
            token_usage=(
                agent_command_result.token_usage if agent_command_result is not None else None
            ),
        )

        # 无代码变更时重新读取 Issue 状态：无 PRD 的闭合 Issue 可正常收敛；若 Issue
        # 在本次执行期间转为 blocked，则作为人工交接结束，不进入 recovery 或 PR 发布。
        # 其余状态（含 GitHub 读取失败）仍走原 no-commit recovery。
        # has_changes 走 `git status --porcelain`，**含未跟踪文件**：留下任何未跟踪产物
        # （被 .gitignore 排除的 runner 文件除外）都不算「无改动」，仍按原流程失败。
        if get_head_sha(worktree_path, process_runner) == before_sha and not has_changes(
            worktree_path, process_runner
        ):
            status_read_purpose = "closure" if prd_relative_path is None else "blocked status"
            try:
                latest_issue = request.github_client.get_issue(issue.number)
            except ClaimLeaseLost:
                raise
            except Exception as exc:  # noqa: BLE001 - 读取失败时必须 fail-closed
                _logger.warning(
                    "Could not confirm Issue #%d %s after a no-change run; "
                    "continuing normal recovery: %s",
                    issue.number,
                    status_read_purpose,
                    exc,
                )
            else:
                if is_issue_newly_blocked(issue, latest_issue, config):
                    _logger.info(
                        "Issue #%d was moved to blocked during a clean no-change run; "
                        "handing off without recovery or publication.",
                        issue.number,
                    )
                    attempt_phases.mark_failure_phase("agent")
                    _record_attempt(
                        attempt_record_context,
                        failure_type=FailureType.NO_COMMITS,
                        detail=(
                            "Issue moved to blocked during a clean no-change run; "
                            "handing off to a human."
                        ),
                        recovered=attempt_index > 0,
                    )
                    raise IssueBlockedDuringNoChangeError(issue.number, attempt_results)
                if prd_relative_path is None and latest_issue.state.upper() == "CLOSED":
                    _record_attempt(
                        attempt_record_context,
                        failure_type=FailureType.SUCCESS,
                        detail="Issue closed during execution with no changes to publish.",
                        recovered=attempt_index > 0,
                    )
                    mark_agent_session_complete(
                        worktree_path,
                        agent_name=selected_agent,
                        scope=AgentSessionScope(
                            issue_number=issue.number,
                            phase=PHASE_IMPLEMENTATION,
                        ),
                    )
                    _logger.info(
                        "Issue #%d closed without changes; skipping publication.", issue.number
                    )
                    return AgentCommitResult(
                        verification_results=[],
                        attempt_results=attempt_results,
                        verifier_verdict=None,
                        issue_closed_without_changes=True,
                    )

                report = read_progress_report(agent_command_result)
                if report and latest_issue.state.upper() == "OPEN":
                    return no_commits(False, [], "retry", report)

                # 缺少交付物时由冻结图决定后继，不启动文档收尾。
                if (
                    attempt_index < empty_prd_attempts
                    and prd_relative_path
                    and latest_issue.state.upper() == "OPEN"
                ):
                    return no_commits(False, [], "no_output")

        # Phase 2: 验证 agent 产出的代码（staging 之前）
        # 直发档（--direct-pr）连 runner 自己的验证命令也不跑：结果恒为空，下面的
        # 失败分支自然不触发，门禁转移到 PR 上的 CI。
        if publish_stage.skips_review_and_repo_verification:
            record_delivery_outputs(skipped="direct")
            _logger.info(
                "Direct-pr track (PublishStage.DIRECT): skipping runner verification "
                "commands for Issue #%d at attempt %d; CI on the Draft PR is the gate.",
                issue.number,
                attempt_index + 1,
            )
            verification_results = []
        elif _has_only_non_code_changes(worktree_path, before_sha, process_runner):
            record_delivery_outputs(skipped="documentation_only")
            _logger.info(
                "Issue #%d attempt %d only modified Markdown documentation; "
                "skipping full runner verification commands.",
                issue.number,
                attempt_index + 1,
            )
            verification_results = []
        else:
            with attempt_phases.measure("verification"):
                emit_verify(request.issue, request.repo_id)
                verification_results = run_verification(worktree_path, config, process_runner)
        final_verification_results = verification_results
        record_delivery_outputs(
            command_count=len(verification_results),
            exit_codes=[command.return_code for command in verification_results[:50]],
        )
        try:
            ensure_verification_passed(verification_results)
        except VerificationFailedError as exc:
            _handle_external_check_failure(
                attempt_record_context, exc, "verification", check_history
            )
            attempt_phases.mark_failure_phase("verification")
            failure_type = _classify_and_record_gate_failure(
                attempt_record_context,
                detail=format_recovery_failure_summary(
                    "Verification before staging failed.",
                    exc.verification_results,
                ),
                verification_results=exc.verification_results,
                exc=None,
            )
            if attempt_index >= max_recovery_attempts:
                raise MaxRetriesExceededError(attempt_results) from exc
            recovery_failure_type = failure_type.value
            recovery_failure_summary = format_recovery_failure_summary(
                "Verification before staging failed.",
                exc.verification_results,
            )
            _logger.warning(
                "Verification failed for Issue #%d; asking agent to recover (%d/%d).",
                issue.number,
                attempt_index + 1,
                max_recovery_attempts,
            )
            return "retry"
        return "passed"

    def prd() -> str | AgentCommitResult:
        nonlocal recovery_failure_type, recovery_failure_summary, delivery_gates_revalidated
        # Phase 3: 检查 PRD 交付（归档已完成 PRD）
        # 收尾流程会整体重跑完整门禁链；重跑通过后 Phase 3.5 不必再跑一遍相同的
        # 三道门禁（RV 命令复跑在脏工作区下不走缓存，跑两遍是纯浪费）。
        delivery_gates_revalidated = False
        try:
            with attempt_phases.measure("prd_delivery"):
                ensure_prd_delivery_ready(
                    issue,
                    worktree_path,
                    process_runner,
                    prd_baseline_content=prd_baseline_content,
                )
        except PrdDeliveryError as exc:
            closeout_result = _attempt_delivery_closeout(
                _DeliveryCloseoutContext(
                    record=attempt_record_context,
                    gate_failure=exc,
                    prd_baseline_content=prd_baseline_content,
                ),
                prd_overrides=prd_overrides,
                prd_preset_overrides=prd_preset_overrides,
            )
            delivery_gates_revalidated = closeout_result.revalidated
            if not delivery_gates_revalidated:
                attempt_phases.mark_failure_phase("prd_delivery")
                failure_type = _classify_and_record_gate_failure(
                    attempt_record_context,
                    detail=format_prd_delivery_detail(str(exc)),
                    verification_results=verification_results,
                    exc=exc,
                )
                if attempt_index >= max_recovery_attempts:
                    raise MaxRetriesExceededError(attempt_results) from exc
                recovery_failure_summary = _render_prd_recovery_note(request, exc, closeout_result)
                recovery_failure_type = failure_type.value
                _logger.warning(
                    "PRD delivery check failed for Issue #%d; asking agent to recover (%d/%d).",
                    issue.number,
                    attempt_index + 1,
                    max_recovery_attempts,
                )
                return "retry"
        return "passed"

    def evidence() -> str | AgentCommitResult:
        nonlocal delivery_gates_revalidated
        nonlocal recovery_failure_type, recovery_failure_summary
        # Phase 3.5: 提交前检查证据与脚本位置。RV 命令留到 commit proxy 后
        # 对固定的代码树运行一次，避免在脏工作区反复执行。
        evidence_gate_failure: ValidationEvidenceError | None = None
        evidence_closeout_note = ""
        if publish_stage.skips_review_and_repo_verification:
            record_delivery_outputs(skipped="direct")
            # 直发档：即使 Issue 正文带了验收段，证据门禁也一并跳过（FR-15）。
            _logger.info(
                "Direct-pr track (PublishStage.DIRECT): skipping the validation "
                "evidence gate for Issue #%d at attempt %d.",
                issue.number,
                attempt_index + 1,
            )
        elif delivery_gates_revalidated:
            record_delivery_outputs(skipped="already_revalidated")
        else:
            try:
                with attempt_phases.measure("evidence"):
                    ensure_validation_evidence_ready(issue, worktree_path, config, process_runner)
                    ensure_no_misplaced_evidence_helpers(worktree_path, config, process_runner)
                # 存量违规只告警不阻塞：前瞻守卫只看本次变更，历史交付留在主干里的
                # 取证脚本否则永远不可见。
                warn_legacy_evidence_helpers(worktree_path, config, process_runner)
            except ValidationEvidenceError as exc:
                evidence_closeout_result = _attempt_delivery_closeout(
                    _DeliveryCloseoutContext(
                        record=attempt_record_context,
                        gate_failure=exc,
                        prd_baseline_content=prd_baseline_content,
                    ),
                    prd_overrides=prd_overrides,
                    prd_preset_overrides=prd_preset_overrides,
                )
                if evidence_closeout_result.revalidated:
                    delivery_gates_revalidated = True
                else:
                    evidence_gate_failure = exc
                    evidence_closeout_note = _render_discarded_closeout_note(
                        evidence_closeout_result
                    )

        if evidence_gate_failure is not None:
            exc = evidence_gate_failure
            attempt_phases.mark_failure_phase("evidence")
            failure_type = _classify_and_record_gate_failure(
                attempt_record_context,
                detail=format_validation_evidence_detail(str(exc)),
                verification_results=verification_results,
                exc=exc,
            )
            if attempt_index >= max_recovery_attempts:
                raise MaxRetriesExceededError(attempt_results) from exc
            recovery_failure_summary = format_validation_evidence_failure(
                str(exc), resolve_issue_evidence_relpath(config, issue)
            )
            recovery_failure_summary += evidence_closeout_note
            recovery_failure_type = failure_type.value
            _logger.warning(
                "Validation evidence check failed for Issue #%d; asking agent to recover (%d/%d).",
                issue.number,
                attempt_index + 1,
                max_recovery_attempts,
            )
            return "retry"
        return "passed"

    def commit() -> str | AgentCommitResult:
        nonlocal recovery_failure_type, recovery_failure_summary, final_verification_results
        # Phase 4: Commit proxy — agent 通过 commit-request 文件请求提交
        if has_changes(worktree_path, process_runner):
            _logger.warning(
                "Agent left uncommitted changes for Issue #%d; runner processing commit request.",
                issue.number,
            )
            try:
                with attempt_phases.measure("commit"):
                    final_verification_results = commit_requested_changes(
                        issue,
                        worktree_path,
                        config,
                        process_runner,
                        expected_branch=expected_branch,
                        publish_stage=publish_stage,
                    )
            except VerificationFailedError as exc:
                _handle_external_check_failure(attempt_record_context, exc, "commit", check_history)
                # staging 后验证失败：runner autofix 已在 commit_requested_changes
                # 内部尝试过。先 unstage，再交给 Fix Agent 处理简单局部失败。
                unstage_changes(worktree_path, process_runner)
                fix_succeeded = False
                if not config.runner.fix_agent_enabled:
                    _logger.info(
                        "Fix Agent disabled for Issue #%d; escalating staged "
                        "verification failure to full recovery.",
                        issue.number,
                    )
                else:
                    try:
                        emit_fix(request.issue, request.repo_id, attempt_index + 1)
                        fix_config = config.for_next_agent_stage()
                        fix_agent_result = run_fix_agent(
                            resolve_lifecycle_agent(
                                "fix",
                                fix_config,
                                issue=issue,
                                selected_agent=selected_agent,
                                prd_overrides=prd_overrides,
                                prd_preset_overrides=prd_preset_overrides,
                            ),
                            issue,
                            worktree_path,
                            fix_config,
                            process_runner,
                            verification_results=exc.verification_results,
                            # fix 未自绑时继承实现者绑定；不一致由 resilient 层丢弃并记日志。
                            model_selection=(
                                resolve_lifecycle_model_selection(
                                    "fix",
                                    fix_config,
                                    issue=issue,
                                    prd_preset_overrides=prd_preset_overrides,
                                )
                                or model_selection
                            ),
                        )
                        # 观测发射点的 agent 名与调用点同源（纯查找，幂等），
                        # 重解析一次以保持调用点内联形态（AST 守卫约定）。
                        _emit_agent_usage(
                            request,
                            "fix",
                            resolve_lifecycle_agent(
                                "fix",
                                fix_config,
                                issue=issue,
                                selected_agent=selected_agent,
                                prd_overrides=prd_overrides,
                            ),
                            fix_agent_result.token_usage,
                        )
                        if fix_agent_result.return_code != 0:
                            raise RuntimeError(
                                f"Fix Agent exited with code {fix_agent_result.return_code}"
                            )
                        emit_verify(request.issue, request.repo_id, after_fix=True)
                        post_fix_verification = run_verification(
                            worktree_path, config, process_runner
                        )
                        if failed_verification_results(post_fix_verification):
                            raise VerificationFailedError(post_fix_verification)
                        with attempt_phases.measure("commit"):
                            final_verification_results = commit_requested_changes(
                                issue,
                                worktree_path,
                                config,
                                process_runner,
                                expected_branch=expected_branch,
                                publish_stage=publish_stage,
                            )
                        fix_succeeded = True
                    except ClaimLeaseLost:
                        raise
                    except (
                        RuntimeError,
                        subprocess.CalledProcessError,
                        VerificationFailedError,
                    ) as fix_exc:
                        if isinstance(
                            fix_exc,
                            (VerificationFailedError, subprocess.CalledProcessError),
                        ):
                            _handle_external_check_failure(
                                attempt_record_context, fix_exc, "commit", check_history
                            )
                        _logger.warning(
                            "Fix Agent failed for Issue #%d: %s",
                            issue.number,
                            fix_exc,
                        )
                if fix_succeeded:
                    # Fix Agent repaired the failure and the runner committed it.
                    # 修复提交仍须通过后续交付验证。
                    _logger.info(
                        "Fix Agent repaired staged verification failure for "
                        "Issue #%d; runner committed the fix.",
                        issue.number,
                    )
                else:
                    attempt_phases.mark_failure_phase("commit")
                    failure_type = _classify_and_record_gate_failure(
                        attempt_record_context,
                        detail=format_recovery_failure_summary(
                            "Verification after runner staged changes with git add -A failed.",
                            exc.verification_results,
                        ),
                        verification_results=exc.verification_results,
                        exc=None,
                    )
                    if attempt_index >= max_recovery_attempts:
                        raise MaxRetriesExceededError(attempt_results) from exc
                    recovery_failure_type = failure_type.value
                    recovery_failure_summary = format_recovery_failure_summary(
                        "Verification after runner staged changes with git add -A failed.",
                        exc.verification_results,
                    )
                    _logger.warning(
                        "Staged verification failed for Issue #%d; "
                        "asking agent to recover (%d/%d).",
                        issue.number,
                        attempt_index + 1,
                        max_recovery_attempts,
                    )
                    return "retry"
            except (RuntimeError, subprocess.CalledProcessError) as exc:
                if isinstance(exc, subprocess.CalledProcessError):
                    _handle_external_check_failure(
                        attempt_record_context, exc, "commit", check_history
                    )
                after_sha = get_head_sha(worktree_path, process_runner)
                commit_detail = describe_commit_failure(worktree_path, prd_relative_path, exc)
                # 对于不可恢复的 commit 错误（如分支切换、无 commit request），
                # 或者已耗尽重试次数，直接失败。
                # CalledProcessError（如 pre-commit hook 失败）则视为可恢复。
                if (
                    attempt_index >= max_recovery_attempts
                    or not is_recoverable_commit_request_error(exc)
                ):
                    attempt_phases.mark_failure_phase("commit")
                    failure_type = classify_failure(
                        before_sha=before_sha,
                        after_sha=after_sha,
                        has_uncommitted=True,
                        agent_result=CommandResult(("",), 0, "", ""),
                        verification_results=final_verification_results,
                        exc=exc,
                    )
                    _record_attempt(
                        attempt_record_context,
                        failure_type=failure_type,
                        detail=commit_detail
                        if failure_type == FailureType.UNCOMMITTED_CHANGES
                        else str(exc),
                    )
                    if failure_type == FailureType.UNRECOVERABLE:
                        raise UnrecoverableError(str(exc), attempt_results) from exc
                    if failure_type == FailureType.FORBIDDEN_BLOCKED:
                        raise ForbiddenBlockedError(str(exc), attempt_results) from exc
                    if attempt_index >= max_recovery_attempts:
                        raise MaxRetriesExceededError(attempt_results) from exc
                    raise
                failure_type = classify_failure(
                    before_sha=before_sha,
                    after_sha=after_sha,
                    has_uncommitted=True,
                    agent_result=CommandResult(("",), 0, "", ""),
                    verification_results=final_verification_results,
                    exc=None,
                )
                attempt_phases.mark_failure_phase("commit")
                _record_attempt(
                    attempt_record_context,
                    failure_type=failure_type,
                    detail=commit_detail,
                )
                if attempt_index >= max_recovery_attempts:
                    raise MaxRetriesExceededError(attempt_results) from exc
                recovery_failure_type = failure_type.value
                recovery_failure_summary = "\n".join(
                    [
                        commit_detail,
                        "Resolve any stated validation blocker before writing a valid commit request JSON.",
                    ]
                )
                _logger.warning(
                    "Commit request failed for Issue #%d; asking agent to recover (%d/%d).",
                    issue.number,
                    attempt_index + 1,
                    max_recovery_attempts,
                )
                return "retry"

        # 提交代理结束后再判断。没有新提交时，禁止进入会写远端的验证回调。
        after_sha = get_head_sha(worktree_path, process_runner)
        if before_sha == after_sha:
            return no_commits(
                has_changes(worktree_path, process_runner), verification_results, "retry"
            )
        snapshot.committed_sha = after_sha
        record_delivery_outputs(commit_sha=after_sha)
        return "passed"

    def verifier(*, stalled_after: int) -> str | AgentCommitResult:
        nonlocal \
            recovery_failure_type, \
            recovery_failure_summary, \
            verifier_verdict, \
            pending_verifier_red_error
        # Phase 4.5: commit proxy 已固定代码树，先重验 RV，再做独立复验。
        # RED 仍回到同一条 bounded recovery 循环，避免把未提交工作树当作
        # builder SHA 对应的交付物。
        # FAST / DIRECT 跳过两道门禁；PRD_AUTO_MERGE 仍重跑证据与仓库命令，只跳过独立 verifier。
        # builder 失败 / 恢复循环照常。跳过必须留审计日志，来源记在档位解析日志里。
        if publish_stage.skips_rv_reexecution:
            record_delivery_outputs(skipped=publish_stage.value)
            verifier_verdict = None
            stage_name, source_note, annotation_name = (
                ("Fast-merge", "--fast-merge run flag", "fast-track")
                if publish_stage is PublishStage.FAST
                else (
                    "Direct-pr",
                    "--direct-pr run flag or the Issue direct-pr label",
                    "direct",
                )
            )
            _logger.info(
                "%s (%s): skipping rv_reexec and verifier gates for Issue #%d at attempt %d; "
                "the PR will carry the unverified %s annotation, and this Issue's publish "
                "stage resolution log records which entry point chose the tier.",
                stage_name,
                source_note,
                issue.number,
                attempt_index + 1,
                annotation_name,
            )
        else:
            current_failure_phase = "rv_reexec"
            try:
                from backend.core.use_cases.run_verifier_agent import run_verifier_gate
                from backend.core.use_cases.workflow_bound_steps import checkpoint_verifier

                if not (
                    resumed_step
                    and resumed_step.node_id == "verifier"
                    and attempt_index == resumed_step.inputs["recovery_attempt"]
                ):
                    with attempt_phases.measure("rv_reexec"):
                        _complete_validation_before_verifier(request)
                    checkpoint_verifier()
                if publish_stage.skips_independent_verification:
                    record_delivery_outputs(independent_review="skipped")
                    verifier_verdict = None
                    _logger.info(
                        "PRD auto-merge authorization: RV evidence and repository commands "
                        "passed for Issue #%d; skipping only the independent verifier.",
                        issue.number,
                    )
                else:
                    current_failure_phase = "verifier"
                    with attempt_phases.measure("verifier"):
                        verifier_verdict = run_verifier_gate(
                            issue,
                            worktree_path,
                            config,
                            process_runner,
                            selected_agent,
                            prd_overrides=prd_overrides,
                            prd_preset_overrides=prd_preset_overrides,
                            repo_id=request.repo_id,
                            reverify_constraints=active_reverify_constraints,
                        )
                if verifier_verdict is not None:
                    record_delivery_outputs(risk=verifier_verdict.risk)
                    _emit_agent_usage(
                        request, "verify", verifier_verdict.agent, verifier_verdict.token_usage
                    )
            except ValidationEvidenceError as exc:
                from backend.core.use_cases.agent_runner_verdict import VerifierRedVerdictError
                from backend.core.use_cases.verifier_led_repair import (
                    VerifierRedContext,
                    select_verifier_repair_actor,
                )

                record_delivery_outputs(failed_phase=current_failure_phase)
                if (
                    current_failure_phase == "rv_reexec"
                    and isinstance(exc, ValidationCommandFailure)
                    and attempt_index < max_recovery_attempts
                ):
                    _observe_validation_progress(
                        attempt_record_context, check_history, exc, stalled_after
                    )
                attempt_phases.mark_failure_phase(current_failure_phase)
                failure_type = _classify_and_record_gate_failure(
                    attempt_record_context,
                    detail=format_validation_evidence_detail(str(exc)),
                    verification_results=final_verification_results,
                    exc=exc,
                )
                if attempt_index >= max_recovery_attempts:
                    raise MaxRetriesExceededError(attempt_results) from exc
                if isinstance(exc, VerifierRedVerdictError):
                    red_context = VerifierRedContext(
                        issue=issue,
                        worktree_path=worktree_path,
                        config=config,
                        process_runner=process_runner,
                        expected_branch=expected_branch or "",
                        builder_agent=selected_agent,
                        red_error=exc,
                        stage_name="commit-stages",
                        publish_stage=publish_stage,
                        repo_id=request.repo_id,
                    )
                    actor_decision = select_verifier_repair_actor(red_context)
                    if not actor_decision.can_repair:
                        record_delivery_outputs(
                            repair_strategy=actor_decision.strategy,
                            stop_reason=actor_decision.reason,
                        )
                        raise
                    pending_verifier_red_error = exc
                    record_delivery_outputs(
                        repair_strategy=actor_decision.strategy,
                        failed_sha=exc.commit_sha,
                    )
                    _logger.warning(
                        "Independent verifier returned RED for Issue #%d at %s; "
                        "routing to verifier-led repair (%s, %d/%d).",
                        issue.number,
                        exc.commit_sha,
                        actor_decision.strategy,
                        attempt_index + 1,
                        max_recovery_attempts,
                    )
                    return "repair"
                recovery_failure_summary = format_validation_evidence_failure(
                    f"Failed phase: {current_failure_phase}\n"
                    f"HEAD: {get_head_sha(worktree_path, process_runner)}\n{exc}",
                    resolve_issue_evidence_relpath(config, issue),
                )
                recovery_failure_type = failure_type.value
                _logger.warning(
                    "Validation failed for Issue #%d at committed HEAD; "
                    "asking agent to recover (%d/%d).",
                    issue.number,
                    attempt_index + 1,
                    max_recovery_attempts,
                )
                return "retry"

        _record_attempt(
            attempt_record_context,
            failure_type=FailureType.SUCCESS,
            detail="Agent produced commits and passed verification.",
            recovered=attempt_index > 0,
        )
        mark_agent_session_complete(
            worktree_path,
            agent_name=selected_agent,
            scope=AgentSessionScope(
                issue_number=issue.number,
                phase=PHASE_IMPLEMENTATION,
            ),
        )
        record_delivery_outputs(
            recovery_attempts_used=max(0, attempt_index),
            max_recovery_attempts=max_recovery_attempts,
        )
        return AgentCommitResult(final_verification_results, attempt_results, verifier_verdict)

    def repair() -> str:
        nonlocal \
            attempt_index, \
            final_verification_results, \
            pending_verifier_red_error, \
            active_reverify_constraints
        from backend.core.use_cases.verifier_led_repair import (
            VerifierRedContext,
            run_verifier_led_repair,
        )

        if pending_verifier_red_error is None:
            raise ValidationEvidenceError("Missing verifier RED context for verifier-led repair.")
        red_error = pending_verifier_red_error
        pending_verifier_red_error = None
        attempt_index += 1
        begin_attempt()
        emit_fix(request.issue, request.repo_id, attempt_index)
        assert_active_runner_claim_owned()
        outcome = run_verifier_led_repair(
            VerifierRedContext(
                issue=issue,
                worktree_path=worktree_path,
                config=config,
                process_runner=process_runner,
                expected_branch=expected_branch or "",
                builder_agent=selected_agent,
                red_error=red_error,
                stage_name="commit-stages",
                publish_stage=publish_stage,
                repo_id=request.repo_id,
            )
        )
        record_delivery_outputs(
            repair_strategy=outcome.actor_decision.strategy,
            repair_agent=outcome.actor_decision.agent or "",
            repaired=outcome.repaired,
            evidence_only=outcome.evidence_only,
            new_head_sha=outcome.new_head_sha,
        )
        if not outcome.repaired:
            record_delivery_outputs(stop_reason=outcome.stop_reason or "repair_blocked")
            raise ValidationEvidenceError(
                f"Verifier-led repair stopped ({outcome.stop_reason or 'blocked'})."
            ) from red_error
        final_verification_results = outcome.verification_results
        snapshot.committed_sha = outcome.new_head_sha
        active_reverify_constraints = outcome.build_reverify_constraints(red_error)
        return "passed"

    return {
        "implement": implement,
        "check": check,
        "prd": prd,
        "evidence": evidence,
        "commit": commit,
        "verifier": verifier,
        "repair": repair,
    }, stage_inputs
