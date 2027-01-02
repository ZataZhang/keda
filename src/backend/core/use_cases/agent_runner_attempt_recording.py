"""Agent 执行循环里的 attempt 记录与失败分类。

从 :mod:`backend.core.use_cases.run_agent_execution_loop` 拆分而来：单文件非空行
有 CI 硬上限，而主循环要保留的是状态机本身——每条失败分支都要重复的"记一条
attempt + 通知增量持久化 + 写短期记忆"样板搬到这里集中承载，行为不变。
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, NoReturn

from backend.core.shared.interfaces.runner_claim_guard import assert_active_runner_claim_owned
from backend.core.shared.models.agent_model_preset import ModelSelection
from backend.core.shared.models.agent_runner import (
    AttemptResult,
    CommandResult,
    FailureType,
    TokenUsage,
)
from backend.core.use_cases.agent_runner_check_result import (
    CheckActionDirective,
    CheckFailureInput,
    CheckFailureHistory,
    CheckFailureSnapshot,
    assess_check_failure,
)
from backend.core.use_cases.agent_runner_claim_lease import ClaimLeaseLost
from backend.core.use_cases.agent_runner_commit import worktree_change_fingerprint
from backend.core.use_cases.agent_runner_failure import (
    HumanActionRequiredError,
    MaxRetriesExceededError,
    RecoveryStalledError,
)
from backend.core.use_cases.agent_runner_progress_report import ProgressReport
from backend.core.use_cases.agent_runner_memory import _persist_short_term_memory
from backend.core.use_cases.run_agent_once import (
    AttemptPhaseTimer,
    _append_attempt_and_notify,
    _logger,
    _make_attempt_result,
    classify_failure,
    get_head_sha,
    VerificationFailedError,
)

if TYPE_CHECKING:
    from backend.core.use_cases.agent_runner_validation import ValidationCommandFailure
    from backend.core.use_cases.run_agent_execution_loop import AgentExecutionRequest


@dataclass(frozen=True)
class _AttemptRecordContext:
    """一次 attempt 的记录上下文。

    执行循环里每个失败分支都要"记一条 attempt + 通知增量持久化 + 写短期记忆"，
    这三步共用同一组 attempt 级状态；逐个参数展开会在每个分支复制一段二十多行的
    样板，因此收敛成一个上下文对象由 :func:`_record_attempt` 消费。
    """

    request: AgentExecutionRequest
    attempt_index: int
    attempt_phases: AttemptPhaseTimer
    attempt_started_mono: float
    attempt_started_iso: str
    attempt_results: list[AttemptResult]
    repo_id: str
    #: Phase 1 agent 调用自报的 token 用量；调用失败（无结果对象）时为 None。
    token_usage: TokenUsage | None = None
    progress_history: CheckFailureHistory | None = None
    #: 本 attempt 生效的模型选择（已按执行 agent 校验；绑定被丢弃后为 ``None``）。
    effective_model_selection: ModelSelection | None = None


def _emit_agent_usage(
    request: AgentExecutionRequest,
    flow: str,
    agent_name: str,
    usage: TokenUsage | None,
) -> None:
    """旁路发出一次非 attempt 主体的 agent 调用用量；任何失败都不阻断主流程。"""
    if request.on_agent_usage is None or usage is None:
        return
    try:
        request.on_agent_usage(flow, agent_name, usage)
    except Exception:  # noqa: BLE001 - observation must not break the main flow.
        _logger.warning("Agent usage observation callback failed (flow=%s).", flow, exc_info=True)


def _record_attempt(
    context: _AttemptRecordContext,
    *,
    failure_type: FailureType,
    detail: str,
    recovered: bool = False,
) -> AttemptResult:
    """记一条 attempt，通知增量持久化回调，并写入短期记忆。

    Args:
        context: 当前 attempt 的记录上下文。
        failure_type: 本次 attempt 的分类结果。
        detail: 写进 attempt 历史与 Issue 评论的诊断文本。
        recovered: 本次 attempt 是否从先前的失败中恢复。

    Returns:
        刚刚记录的 :class:`AttemptResult`。
    """
    from backend.core.use_cases.delivery_node_record import record_delivery_outputs

    if failure_type != FailureType.SUCCESS:
        record_delivery_outputs(
            failure_type=failure_type.value, failed_phase=context.attempt_phases.failure_phase
        )
    effective_selection = context.effective_model_selection
    attempt_result_with_failure_phase = replace(
        _make_attempt_result(
            attempt_number=context.attempt_index + 1,
            failure_type=failure_type,
            recovered=recovered,
            detail=detail,
            agent=effective_selection.agent
            if effective_selection
            else context.request.selected_agent,
            started_mono=context.attempt_started_mono,
            started_iso=context.attempt_started_iso,
            phase_durations=context.attempt_phases.snapshot(),
            token_usage=context.token_usage,
            preset=(effective_selection.preset_name if effective_selection is not None else ""),
            model=effective_selection.model if effective_selection is not None else "",
        ),
        failure_phase=context.attempt_phases.failure_phase,
    )
    _append_attempt_and_notify(
        context.attempt_results,
        attempt_result_with_failure_phase,
        context.request.on_attempt_recorded,
    )
    recorded_attempt = context.attempt_results[-1]
    _persist_short_term_memory(
        config=context.request.config,
        issue=context.request.issue,
        worktree_path=context.request.worktree_path,
        attempt=recorded_attempt,
        repo_id=context.repo_id,
    )
    return recorded_attempt


def _classify_and_record_gate_failure(
    context: _AttemptRecordContext,
    *,
    detail: str,
    verification_results: list[CommandResult],
    exc: BaseException | None,
) -> FailureType:
    """给一次"代码已在 worktree、尚未提交"的失败分类并记一条 attempt。

    Phase 2 验证、Phase 3 PRD 交付、Phase 3.5 证据门禁、Phase 4 暂存后验证四处的
    失败形状完全一致（读一次 HEAD、按未提交状态分类、记一条 attempt），差别只在
    诊断文本与传给分类器的上下文，因此共用本函数而不是各写一遍。

    Args:
        context: 当前 attempt 的记录上下文。
        detail: 写进 attempt 历史的诊断文本。
        verification_results: 传给分类器的验证结果。
        exc: 触发本次失败的异常；``None`` 表示失败由验证结果本身表达。

    Returns:
        分类结果，供调用方决定 recovery 措辞与升级路径。
    """
    request = context.request
    failure_type = classify_failure(
        before_sha=request.before_sha,
        after_sha=get_head_sha(request.worktree_path, request.process_runner),
        has_uncommitted=False,
        agent_result=CommandResult(("",), 0, "", ""),
        verification_results=verification_results,
        exc=exc,
    )
    _record_attempt(context, failure_type=failure_type, detail=detail)
    return failure_type


def _record_human_action_required(
    context: _AttemptRecordContext,
    directive: CheckActionDirective,
    failure_phase: str,
) -> NoReturn:
    """记录需要人工介入的尝试，并终止自动恢复。

    Args:
        context: 当前 attempt 的记录上下文。
        directive: 检查协议或无进展判定给出的阻塞说明。
        failure_phase: 发生阻塞的生命周期阶段。
    """
    context.attempt_phases.mark_failure_phase(failure_phase)
    _record_attempt(
        context,
        failure_type=(
            FailureType.ENVIRONMENT_BLOCKED
            if directive.block_type == "environment_blocked"
            else FailureType.HUMAN_ACTION_REQUIRED
        ),
        detail=f"Human action required ({directive.block_type}): {directive.summary}",
    )
    raise HumanActionRequiredError(
        context.request.issue.number,
        directive,
        context.attempt_results,
    )


def _progress_fingerprint(context: _AttemptRecordContext) -> str | None:
    """读取失败时保留原预算，禁止把缺少指纹视为没有进展。"""
    try:
        return worktree_change_fingerprint(
            context.request.worktree_path, context.request.process_runner
        )
    except ClaimLeaseLost:
        raise
    except Exception as exc:  # noqa: BLE001 - 进度诊断不可替代原检查结果。
        _logger.warning("Unable to fingerprint the worktree for recovery: %s", exc)
        return None


def observe_prd_progress(
    context: _AttemptRecordContext,
    history: CheckFailureHistory,
    failure: Exception,
    *,
    decided: bool = False,
) -> int:
    """保留普通门禁返工，只在同一工作树重复失败时提前交给诊断图。"""
    tree = _progress_fingerprint(context)
    streak = history.observe_timing(
        ("prd_delivery", context.attempt_index),
        CheckFailureSnapshot(str(failure), tree) if tree else None,
    )
    threshold = context.request.commit_policy.diagnose_after
    if (
        not decided
        and context.request.diagnosis_chain
        and threshold is not None
        and streak >= threshold
    ):
        raise RecoveryStalledError(
            CheckActionDirective(
                "recovery_stalled",
                f"PRD 门禁连续 {streak} 次没有新进展。",
                "核实最新实现与交付证据。",
            ),
            context.attempt_results,
        ) from failure
    return streak


def _handle_external_check_failure(
    context: _AttemptRecordContext,
    failure: subprocess.CalledProcessError | VerificationFailedError,
    failure_phase: str,
    history: CheckFailureHistory,
) -> None:
    """处理检查异常，并在相同失败且工作树无变化时转人工。

    Args:
        context: 当前 attempt 的记录上下文。
        failure: 验证结果异常或子进程命令异常。
        failure_phase: 当前检查所在的生命周期阶段。
        history: 本轮执行独占的失败快照和连续失败次数。
    """
    # 检查执行期间可能已被接管，先停止旧执行，避免继续诊断或启动修复。
    assert_active_runner_claim_owned()
    failure_input: CheckFailureInput = (
        failure.verification_results if isinstance(failure, VerificationFailedError) else failure
    )
    assessment = assess_check_failure(
        failure_input,
        worktree_fingerprint=_progress_fingerprint(context),
        history=history,
        position=(failure_phase, context.attempt_index),
    )
    chain = context.request.diagnosis_chain
    if chain and failure_phase == "verification":
        chain.observe_verification(assessment.normalized)
        if (
            isinstance(failure, VerificationFailedError)
            and assessment.snapshot.worktree_fingerprint
        ):
            from backend.core.use_cases.agent_runner_feedback import (
                failed_verification_results,
                format_prompt_result,
            )
            from backend.core.use_cases.agent_runner_recovery_context import check_identity

            failed = failed_verification_results(failure.verification_results)
            if failed:
                chain.check_identity = check_identity(
                    context.request, assessment.snapshot.worktree_fingerprint
                )
                chain.check_excerpt = format_prompt_result(failed[0])[:24000]
    if assessment.directive is not None:
        if assessment.directive.block_type == "recovery_stalled":
            _record_recovery_stalled(context, assessment.directive, failure_phase)
        _record_human_action_required(context, assessment.directive, failure_phase)


def _check_agent_progress(context: _AttemptRecordContext, report: ProgressReport | None) -> None:
    """连续没有新证据达到节点阈值时提前诊断，不靠改写下一步重置预算。"""
    assert_active_runner_claim_owned()
    if report and report.kind == FailureType.HUMAN_ACTION_REQUIRED:
        directive = CheckActionDirective(report.kind.value, report.detail, report.next_action)
        _record_human_action_required(context, directive, "agent")
    if context.progress_history is None:
        return
    tree = _progress_fingerprint(context)
    if tree is None:
        return
    snapshot = CheckFailureSnapshot(report.evidence if report else "", tree)
    streak = context.progress_history.observe_timing(("agent", context.attempt_index), snapshot)
    if streak >= context.progress_history.stalled_after:
        if not report:
            # 空输出仍走原耗尽交接，保留失败上下文和未提交工作检查。
            context.attempt_phases.mark_failure_phase("agent")
            _record_attempt(
                context,
                failure_type=FailureType.NO_COMMITS,
                detail=f"Agent produced no git commits. 连续 {streak} 次没有新的检查证据，提前诊断。",
            )
            raise MaxRetriesExceededError(context.attempt_results)
        directive = CheckActionDirective("recovery_stalled", report.detail, report.next_action)
        _record_recovery_stalled(context, directive, "agent")


def _record_missing_commit(
    context: _AttemptRecordContext,
    has_uncommitted: bool,
    results: list[CommandResult],
    report: ProgressReport | None = None,
) -> FailureType:
    """按原基线记录无产出或提交代理处理后仍无提交的尝试。"""
    if report is not None:
        _check_agent_progress(context, report)
        context.attempt_phases.mark_failure_phase("agent")
        _record_attempt(context, failure_type=report.kind, detail=report.detail)
        return report.kind
    before_sha = context.request.before_sha
    failure_type = classify_failure(
        before_sha=before_sha,
        after_sha=before_sha,
        has_uncommitted=has_uncommitted,
        agent_result=CommandResult(("",), 0, "", ""),
        verification_results=results,
        exc=None,
    )
    if not has_uncommitted and failure_type == FailureType.NO_COMMITS:
        _check_agent_progress(context, None)
    context.attempt_phases.mark_failure_phase("agent")
    _record_attempt(
        context,
        failure_type=failure_type,
        detail="Agent produced no git commits.",
    )
    return failure_type


def _observe_validation_progress(
    context: _AttemptRecordContext,
    history: CheckFailureHistory,
    failure: ValidationCommandFailure,
    stalled_after: int,
) -> None:
    """按复验节点的连续失败阈值进入停滞诊断，输入发生变化时重新计数。"""
    assert_active_runner_claim_owned()
    phase = "rv_reexec"
    streak = history.observe_timing((phase, context.attempt_index), failure.progress_snapshot)
    if streak >= stalled_after:
        directive = CheckActionDirective(
            "recovery_stalled",
            f"相同验收项连续 {streak} 次{'超时' if failure.only_timeouts else '以相同输出失败'}，代码和验收脚本未变化。",
            "核对服务可用性和验收命令的退出条件，按最新证据选择恢复路径。",
        )
        _record_recovery_stalled(context, directive, phase, str(failure))


def _record_recovery_stalled(
    context: _AttemptRecordContext,
    directive: CheckActionDirective,
    failure_phase: str,
    failure_detail: str = "",
) -> NoReturn:
    """记录当前 Agent 无进展并交给编排层尝试备用 Agent。

    Args:
        context: 当前 attempt 的记录上下文。
        directive: 相同检查失败的停滞说明。
        failure_phase: 发生停滞的生命周期阶段。
        failure_detail: 供恢复诊断检查的原始门禁详情。
    """
    context.attempt_phases.mark_failure_phase(failure_phase)
    _record_attempt(
        context,
        failure_type=FailureType.RECOVERY_STALLED,
        detail=f"Recovery stalled ({directive.block_type}): {directive.summary}"
        + (f"\n{failure_detail}" if failure_detail else ""),
    )
    raise RecoveryStalledError(directive, context.attempt_results)
