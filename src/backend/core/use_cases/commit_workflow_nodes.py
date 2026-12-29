"""提交阶段工作流（``commit-stages``）的显式节点类，跨节点交接状态写入 SQLite 输出。

与 :mod:`publication_workflow_nodes` 对称：把原本挤在 ``bind_commit_steps`` 内的
7 个嵌套闭包（``implement`` / ``check`` / ``prd`` / ``evidence`` / ``commit`` /
``verifier`` / ``repair``）拆为独立方法，节点间交接的重试失败摘要、门禁复验
标志、提交 SHA、独立复验结论与恢复预算统一通过 ``record_delivery_outputs`` 与
``read_latest_node_outputs`` / ``read_latest_retry_outputs`` 经 SQLite 传递。
"""

from __future__ import annotations

import subprocess
import time
from dataclasses import replace
from datetime import datetime, timezone
from types import ModuleType

from backend.core.shared.interfaces.runner_claim_guard import assert_active_runner_claim_owned
from backend.core.shared.models.agent_runner import (
    AgentCommitResult,
    CommandResult,
    FailureType,
)
from backend.core.shared.models.commit_recovery import CommitRecoveryPolicy
from backend.core.use_cases.agent_execution_request import AgentExecutionRequest
from backend.core.use_cases.agent_invocation_tracing import PHASE_FIX, PHASE_IMPLEMENTATION
from backend.core.use_cases.agent_runner_attempt_recording import (
    _AttemptRecordContext,
    _progress_fingerprint,
)
from backend.core.use_cases.agent_runner_check_result import CheckFailureSnapshot
from backend.core.use_cases.agent_runner_claim_lease import ClaimLeaseLost
from backend.core.use_cases.agent_runner_commit import describe_commit_failure
from backend.core.use_cases.agent_runner_delivery_closeout import _DeliveryCloseoutContext
from backend.core.use_cases.agent_runner_failure import (
    ForbiddenBlockedError,
    IssueBlockedDuringNoChangeError,
    is_recoverable_commit_request_error,
)
from backend.core.use_cases.agent_runner_feedback import (
    VerificationFailedError,
    format_prd_delivery_detail,
    format_prompt_result,
    failed_verification_results,
)
from backend.core.use_cases.agent_runner_prd_claim import PrdClaim
from backend.core.use_cases.agent_runner_progress_report import ProgressReport
from backend.core.use_cases.agent_runner_recovery_context import recovery_context, recovery_task
from backend.core.use_cases.agent_runner_session_store import AgentSessionScope
from backend.core.use_cases.agent_runner_structured_evidence import ValidationEvidenceError
from backend.core.use_cases.agent_runner_validation import (
    ValidationCommandFailure,
    format_validation_evidence_detail,
    format_validation_evidence_failure,
    resolve_issue_evidence_relpath,
)
from backend.core.use_cases.agent_runner_verdict import VerifierRedVerdictError
from backend.core.use_cases.delivery_node_record import CommitInputs, record_delivery_outputs
from backend.core.use_cases.invocation_node import runner_step
from backend.core.use_cases.run_agent_once import (
    AgentUnavailableError,
    AttemptPhaseTimer,
    MaxRetriesExceededError,
    PrdDeliveryError,
    ProviderCapacityError,
    UnrecoverableError,
    format_agent_execution_failure,
    format_recovery_failure_summary,
)
from backend.core.use_cases.verifier_led_repair import VerifierRepairCoordinator
from backend.core.use_cases.workflow_bound_steps import (
    DeliveryOperation,
    read_latest_node_outputs,
    read_latest_retry_outputs,
    serialize_verdict_outputs,
)
from backend.core.use_cases.workflow_commit_baseline import (
    _CommitLoopState,
    _commit_prd_context,
    _has_only_non_code_changes,
    _log_skipped_verifier_stage,
)


class CommitWorkflowNodes:
    """``commit-stages`` 冻结图的显式节点处理器。

    通过注入 ``ops``（即 ``run_agent_execution_loop`` 模块命名空间）保持全部既有
    测试的 monkeypatch 兼容；同时把跨节点交接字段写入 SQLite 节点输出。
    """

    def __init__(self, request: AgentExecutionRequest, ops: ModuleType) -> None:
        """初始化提交阶段节点上下文、状态容器与恢复起点。"""
        self._prompt_failure: str | None = None
        self.request = request
        self.ops = ops
        self.max_recovery_attempts = request.recovery_limit
        self.recovery_retry_delay_seconds = max(
            0, request.config.runner.recovery_retry_delay_seconds
        )
        (
            self.prd_relative_path,
            self.prd_baseline_content,
            self.prd_overrides,
            self.prd_preset_overrides,
        ) = _commit_prd_context(request)
        self.model_selection = ops.drop_model_selection_for_agent(
            request.selected_agent, request.model_selection
        )
        self.state = _CommitLoopState(max_recovery_attempts=self.max_recovery_attempts)
        self.repair_coordinator = VerifierRepairCoordinator.for_execution_request(request)
        self.snapshot = CommitInputs(request, bool(self.prd_relative_path))
        self.resumed_step = request.resume_step
        self.recovered_evidence = False
        if self.resumed_step:
            recovery = int(self.resumed_step.inputs["recovery_attempt"])
            self.state.attempt_index = recovery - int(self.resumed_step.node_id == "implement")
            if self.resumed_step.node_id == "implement":
                self.state.recovery_failure_type = str(
                    self.resumed_step.inputs.get("failure_type", self.state.recovery_failure_type)
                )
                self.state.recovery_failure_summary = (
                    "上次执行中断，请核对已有改动和验证记录后继续修复。"
                )
            else:
                self._begin_attempt()
                if self.resumed_step.node_id == "verifier":
                    self.snapshot.committed_sha = str(self.resumed_step.inputs["commit_sha"])

    def _begin_attempt(self) -> None:
        req = self.request
        self.state.attempt_phases = AttemptPhaseTimer()
        attempt_repo_id = req.repo_id or self.ops._resolve_repo_id(req.issue, req.worktree_path)
        self.state.attempt_record_context = _AttemptRecordContext(
            request=req,
            attempt_index=self.state.attempt_index,
            progress_history=(
                self.state.progress_history
                if self.state.attempt_index < self.max_recovery_attempts
                else None
            ),
            attempt_phases=self.state.attempt_phases,
            attempt_started_mono=time.monotonic(),
            attempt_started_iso=datetime.now(timezone.utc).isoformat(),
            attempt_results=self.state.attempt_results,
            repo_id=attempt_repo_id,
            effective_model_selection=self.model_selection,
        )

    def _record_retry_handoff(
        self, failure_type: str, failure_summary: str, *, prompt_failure: str | None = None
    ) -> None:
        """同步写入内存与 SQLite 节点输出，供下一轮 ``implement`` 节点读取。"""
        self._prompt_failure = prompt_failure
        self.state.recovery_failure_type = failure_type
        self.state.recovery_failure_summary = failure_summary
        record_delivery_outputs(
            failure_type=failure_type,
            recovery_failure_summary=failure_summary[:4000],
        )

    def _handoff_verification(
        self, failure_type: str, summary: str, results: list[CommandResult]
    ) -> None:
        # 仅向下一次调用传递摘录，历史输出仍用原有摘要。
        sections = [summary.split("\n", 1)[0]]
        sections.extend(
            format_prompt_result(result) for result in failed_verification_results(results)
        )
        self._record_retry_handoff(failure_type, summary, prompt_failure="\n\n".join(sections))

    def _no_commits(
        self,
        has_uncommitted: bool,
        results: list[CommandResult],
        outcome: str,
        report: ProgressReport | None = None,
    ) -> str:
        failure_type = self.ops._record_missing_commit(
            self.state.attempt_record_context, has_uncommitted, results, report
        )
        if self.state.attempt_index >= self.max_recovery_attempts:
            raise MaxRetriesExceededError(self.state.attempt_results)
        self._record_retry_handoff(failure_type.value, self.state.attempt_results[-1].detail)
        return outcome

    def stage_inputs(self, node_id: str) -> dict[str, object]:
        """构造调用前节点输入快照。"""
        retry_outputs = read_latest_retry_outputs() if node_id == "implement" else {}
        failure_type = str(retry_outputs.get("failure_type") or self.state.recovery_failure_type)
        return self.snapshot.for_node(node_id, self.state.attempt_index, failure_type)

    def implement(
        self, *, recovery_instructions: str, recovery_policy: dict[str, object]
    ) -> str | AgentCommitResult:
        """节点 ``implement``：执行首轮实现或基于 SQLite 失败摘要的修复。"""
        req = self.request
        ops = self.ops
        self.state.attempt_index += 1
        if self.state.attempt_index > 0:
            ops.emit_fix(req.issue, req.repo_id, self.state.attempt_index)
            ops.wait_before_recovery_attempt(
                req.issue.number,
                recovery_attempt=self.state.attempt_index,
                max_recovery_attempts=self.max_recovery_attempts,
                delay_seconds=self.recovery_retry_delay_seconds,
            )
            assert_active_runner_claim_owned()

        self._begin_attempt()
        self.state.agent_command_result = None
        resume_session_id = ops._attempt_resume_session_id(
            req, attempt_index=self.state.attempt_index
        )
        try:
            if self.state.attempt_index == 0:
                if req.prompt_override is not None:
                    with runner_step("implementation"), self.state.attempt_phases.measure("agent"):
                        self.state.agent_command_result = ops.run_agent_with_prompt_resilient(
                            req.selected_agent,
                            req.prompt_override + "\n\n" + recovery_instructions,
                            req.worktree_path,
                            req.process_runner,
                            config=req.config,
                            issue=req.issue,
                            transient_retry_attempts=req.config.runner.transient_retry_attempts,
                            transient_retry_delay_seconds=(
                                req.config.runner.transient_retry_delay_seconds
                            ),
                            timeout_seconds=req.config.runner.timeout_seconds,
                            inactivity_timeout_seconds=req.config.runner.inactivity_timeout_seconds,
                            model_selection=self.model_selection,
                            resume_session_id=resume_session_id,
                            invocation_phase=PHASE_IMPLEMENTATION,
                            invocation_attempt=self.state.attempt_index + 1,
                        )
                else:
                    from backend.core.use_cases.agent_runner_handoff import (
                        resolve_execution_handoff_context,
                    )

                    effective_agent, pending_handoffs_section = resolve_execution_handoff_context(
                        req.issue.number, req.selected_agent, req.github_client
                    )
                    with self.state.attempt_phases.measure("agent"):
                        self.state.agent_command_result = ops.run_agent(
                            effective_agent,
                            req.issue,
                            req.worktree_path,
                            req.config,
                            req.process_runner,
                            timeout_seconds=req.config.runner.timeout_seconds,
                            inactivity_timeout_seconds=req.config.runner.inactivity_timeout_seconds,
                            model_selection=self.model_selection,
                            resume_session_id=resume_session_id,
                            invocation_attempt=self.state.attempt_index + 1,
                            pending_handoffs_section=pending_handoffs_section,
                        )
            else:
                retry_outputs = read_latest_retry_outputs()
                has_current_evidence = self._prompt_failure is not None
                failure_summary = self._prompt_failure or str(
                    retry_outputs.get("recovery_failure_summary")
                    or self.state.recovery_failure_summary
                )
                focus, failure_summary = recovery_task(req, retry_outputs, failure_summary)
                self._prompt_failure = None
                failure_type = str(
                    retry_outputs.get("failure_type") or self.state.recovery_failure_type
                )
                # 同一次停滞只换一次会话，不提前耗尽可能在后续成功的恢复预算。
                policy = CommitRecoveryPolicy.model_validate(recovery_policy)
                if retry_outputs.get("prd_failure_streak") == policy.fresh_session_after:
                    resume_session_id = None
                    failure_summary = policy.stalled + "\n" + failure_summary
                    ops._logger.info(
                        "Issue #%d repeated PRD failure; starting a fresh session.",
                        req.issue.number,
                    )
                long_term_store, skill_store = ops._resolve_memory_stores(
                    req.worktree_path, req.config.memory
                )
                recovery_prompt = ops.build_recovery_prompt(
                    req.issue,
                    req.worktree_path,
                    recovery_attempt=self.state.attempt_index,
                    max_recovery_attempts=self.max_recovery_attempts,
                    failure_summary=failure_summary,
                    recovery_focus=focus,
                    recovery_policy=policy,
                    memory_config=req.config.memory,
                    failure_type=failure_type,
                    long_term_store=long_term_store,
                    skill_store=skill_store,
                    evidence_dir=resolve_issue_evidence_relpath(req.config, req.issue),
                )
                recovery_timeout = (
                    req.config.runner.recovery_timeout_seconds or req.config.runner.timeout_seconds
                )
                with runner_step("fix"), self.state.attempt_phases.measure("agent"):
                    self.state.agent_command_result = ops.run_agent_with_prompt_resilient(
                        req.selected_agent,
                        "\n\n".join(
                            (
                                recovery_prompt,
                                recovery_context(
                                    req,
                                    self.state.attempt_results,
                                    include_error_history=not has_current_evidence,
                                ),
                                recovery_instructions,
                            )
                        ),
                        req.worktree_path,
                        req.process_runner,
                        config=req.config,
                        issue=req.issue,
                        transient_retry_attempts=req.config.runner.transient_retry_attempts,
                        transient_retry_delay_seconds=(
                            req.config.runner.transient_retry_delay_seconds
                        ),
                        timeout_seconds=recovery_timeout,
                        inactivity_timeout_seconds=req.config.runner.inactivity_timeout_seconds,
                        model_selection=self.model_selection,
                        resume_session_id=resume_session_id,
                        invocation_phase=PHASE_FIX,
                        session_phase=PHASE_IMPLEMENTATION,
                        invocation_attempt=self.state.attempt_index + 1,
                    )
            if self.state.agent_command_result is not None:
                record_delivery_outputs(exit_code=self.state.agent_command_result.return_code)
        except (ClaimLeaseLost, AgentUnavailableError):
            raise
        except (
            RuntimeError,
            OSError,
            subprocess.CalledProcessError,
            subprocess.TimeoutExpired,
        ) as exc:
            failure_type_enum = ops.classify_failure(
                before_sha=req.before_sha,
                after_sha=req.before_sha,
                has_uncommitted=False,
                agent_result=CommandResult(("",), 0, "", ""),
                verification_results=[],
                exc=exc,
                detect_provider_errors=True,
            )
            self.state.attempt_phases.mark_failure_phase("agent")
            ops._record_attempt(
                self.state.attempt_record_context,
                failure_type=failure_type_enum,
                detail=format_agent_execution_failure(exc),
            )
            if failure_type_enum == FailureType.UNRECOVERABLE:
                raise UnrecoverableError(str(exc), self.state.attempt_results) from exc
            if failure_type_enum == FailureType.FORBIDDEN_BLOCKED:
                raise ForbiddenBlockedError(str(exc), self.state.attempt_results) from exc
            if failure_type_enum == FailureType.PROVIDER_CAPACITY:
                raise ProviderCapacityError(str(exc), self.state.attempt_results) from exc
            if self.state.attempt_index >= self.max_recovery_attempts:
                raise MaxRetriesExceededError(self.state.attempt_results) from exc
            self._record_retry_handoff(failure_type_enum.value, format_agent_execution_failure(exc))
            ops._logger.warning(
                "Agent command failed for Issue #%d; asking agent to recover (%d/%d).",
                req.issue.number,
                self.state.attempt_index + 1,
                self.max_recovery_attempts,
            )
            return "retry"
        return "passed"

    def check(
        self, *, empty_prd_attempts: int, stalled_after: int, no_progress_after: int
    ) -> str | AgentCommitResult:
        """节点 ``check``：检查无变更收敛与暂存前仓库验证命令。"""
        self.state.progress_history.stalled_after = no_progress_after
        self.state.check_history.stalled_after = stalled_after
        req = self.request
        ops = self.ops
        self.state.attempt_record_context = replace(
            self.state.attempt_record_context,
            token_usage=(
                self.state.agent_command_result.token_usage
                if self.state.agent_command_result is not None
                else None
            ),
        )
        if ops.get_head_sha(req.worktree_path, req.process_runner) == req.before_sha and (
            not ops.has_changes(req.worktree_path, req.process_runner)
        ):
            status_read_purpose = "closure" if self.prd_relative_path is None else "blocked status"
            try:
                latest_issue = req.github_client.get_issue(req.issue.number)
            except ClaimLeaseLost:
                raise
            except Exception as exc:  # noqa: BLE001 - 读取失败时必须 fail-closed
                ops._logger.warning(
                    "Could not confirm Issue #%d %s after a no-change run; "
                    "continuing normal recovery: %s",
                    req.issue.number,
                    status_read_purpose,
                    exc,
                )
            else:
                if ops.is_issue_newly_blocked(req.issue, latest_issue, req.config):
                    ops._logger.info(
                        "Issue #%d was moved to blocked during a clean no-change run; "
                        "handing off without recovery or publication.",
                        req.issue.number,
                    )
                    self.state.attempt_phases.mark_failure_phase("agent")
                    ops._record_attempt(
                        self.state.attempt_record_context,
                        failure_type=FailureType.NO_COMMITS,
                        detail=(
                            "Issue moved to blocked during a clean no-change run; "
                            "handing off to a human."
                        ),
                        recovered=self.state.attempt_index > 0,
                    )
                    raise IssueBlockedDuringNoChangeError(
                        req.issue.number, self.state.attempt_results
                    )
                if self.prd_relative_path is None and latest_issue.state.upper() == "CLOSED":
                    ops._record_attempt(
                        self.state.attempt_record_context,
                        failure_type=FailureType.SUCCESS,
                        detail="Issue closed during execution with no changes to publish.",
                        recovered=self.state.attempt_index > 0,
                    )
                    ops.mark_agent_session_complete(
                        req.worktree_path,
                        agent_name=req.selected_agent,
                        scope=AgentSessionScope(
                            issue_number=req.issue.number, phase=PHASE_IMPLEMENTATION
                        ),
                    )
                    ops._logger.info(
                        "Issue #%d closed without changes; skipping publication.", req.issue.number
                    )
                    return AgentCommitResult(
                        verification_results=[],
                        attempt_results=self.state.attempt_results,
                        verifier_verdict=None,
                        issue_closed_without_changes=True,
                    )

                report = ops.read_progress_report(self.state.agent_command_result)
                if report and latest_issue.state.upper() == "OPEN":
                    return self._no_commits(False, [], "retry", report)
                if (
                    self.state.attempt_index < empty_prd_attempts
                    and self.prd_relative_path
                    and latest_issue.state.upper() == "OPEN"
                ):
                    return self._no_commits(False, [], "no_output")

        if req.publish_stage.skips_review_and_repo_verification:
            record_delivery_outputs(skipped="direct")
            ops._logger.info(
                "Direct-pr track (PublishStage.DIRECT): skipping runner verification "
                "commands for Issue #%d at attempt %d; CI on the Draft PR is the gate.",
                req.issue.number,
                self.state.attempt_index + 1,
            )
            self.state.verification_results = []
        elif _has_only_non_code_changes(req.worktree_path, req.before_sha, req.process_runner):
            record_delivery_outputs(skipped="documentation_only")
            ops._logger.info(
                "Issue #%d attempt %d only modified Markdown documentation; "
                "skipping full runner verification commands.",
                req.issue.number,
                self.state.attempt_index + 1,
            )
            self.state.verification_results = []
        else:
            with self.state.attempt_phases.measure("verification"):
                ops.emit_verify(req.issue, req.repo_id)
                self.state.verification_results = ops.run_verification(
                    req.worktree_path, req.config, req.process_runner
                )
        self.state.final_verification_results = self.state.verification_results
        record_delivery_outputs(
            command_count=len(self.state.verification_results),
            exit_codes=[command.return_code for command in self.state.verification_results[:50]],
        )
        try:
            ops.ensure_verification_passed(self.state.verification_results)
        except VerificationFailedError as exc:
            ops._handle_external_check_failure(
                self.state.attempt_record_context, exc, "verification", self.state.check_history
            )
            self.state.attempt_phases.mark_failure_phase("verification")
            summary = format_recovery_failure_summary(
                "Verification before staging failed.", exc.verification_results
            )
            failure_type = ops._classify_and_record_gate_failure(
                self.state.attempt_record_context,
                detail=summary,
                verification_results=exc.verification_results,
                exc=None,
            )
            if self.state.attempt_index >= self.max_recovery_attempts:
                raise MaxRetriesExceededError(self.state.attempt_results) from exc
            self._handoff_verification(failure_type.value, summary, exc.verification_results)
            ops._logger.warning(
                "Verification failed for Issue #%d; asking agent to recover (%d/%d).",
                req.issue.number,
                self.state.attempt_index + 1,
                self.max_recovery_attempts,
            )
            return "retry"
        return "passed"

    def prd(self, *, implementation_instructions: str) -> str | AgentCommitResult:
        """节点 ``prd``：检查 PRD 交付并将 ``delivery_gates_revalidated`` 落盘。"""
        req = self.request
        ops = self.ops
        self.state.delivery_gates_revalidated = False
        try:
            with self.state.attempt_phases.measure("prd_delivery"):
                ops.ensure_prd_delivery_ready(
                    req.issue,
                    req.worktree_path,
                    req.process_runner,
                    prd_baseline_content=self.prd_baseline_content,
                    claim=PrdClaim(req, req.recovery_prd_source, implementation_instructions),
                )
        except PrdDeliveryError as exc:
            closeout_result = ops._attempt_delivery_closeout(
                _DeliveryCloseoutContext(
                    record=self.state.attempt_record_context,
                    gate_failure=exc,
                    prd_baseline_content=self.prd_baseline_content,
                ),
                prd_overrides=self.prd_overrides,
                prd_preset_overrides=self.prd_preset_overrides,
            )
            self.state.delivery_gates_revalidated = closeout_result.revalidated
            if not self.state.delivery_gates_revalidated:
                self.state.attempt_phases.mark_failure_phase("prd_delivery")
                failure_type = ops._classify_and_record_gate_failure(
                    self.state.attempt_record_context,
                    detail=format_prd_delivery_detail(str(exc)),
                    verification_results=self.state.verification_results,
                    exc=exc,
                )
                if self.state.attempt_index >= self.max_recovery_attempts:
                    raise MaxRetriesExceededError(self.state.attempt_results) from exc
                assert_active_runner_claim_owned()
                tree = _progress_fingerprint(self.state.attempt_record_context)
                streak = self.state.prd_history.observe_timing(
                    ("prd_delivery", self.state.attempt_index),
                    CheckFailureSnapshot(str(exc), tree) if tree else None,
                )
                record_delivery_outputs(
                    recovery_focus=exc.recovery_focus, prd_failure_streak=streak
                )
                summary = ops._render_prd_recovery_note(req, exc, closeout_result)
                self._record_retry_handoff(failure_type.value, summary)
                ops._logger.warning(
                    "PRD delivery check failed for Issue #%d; asking agent to recover (%d/%d).",
                    req.issue.number,
                    self.state.attempt_index + 1,
                    self.max_recovery_attempts,
                )
                return "retry"
        record_delivery_outputs(delivery_gates_revalidated=self.state.delivery_gates_revalidated)
        return "passed"

    def evidence(self) -> str | AgentCommitResult:
        """节点 ``evidence``：检查证据清单与脚本落点，读取 ``prd`` 复验标记。"""
        req = self.request
        ops = self.ops
        from backend.core.use_cases.recovery_evidence import has_recovered_evidence

        if self.resumed_step and has_recovered_evidence(req):
            record_delivery_outputs(reused_local_evidence=True)
            self.recovered_evidence = True
            self.resumed_step = None
            return "passed"
        evidence_gate_failure: ValidationEvidenceError | None = None
        evidence_closeout_note = ""
        prd_outputs = read_latest_node_outputs("prd")
        already_revalidated = bool(
            prd_outputs.get("delivery_gates_revalidated", self.state.delivery_gates_revalidated)
        )
        if req.publish_stage.skips_review_and_repo_verification:
            record_delivery_outputs(skipped="direct")
            ops._logger.info(
                "Direct-pr track (PublishStage.DIRECT): skipping the validation "
                "evidence gate for Issue #%d at attempt %d.",
                req.issue.number,
                self.state.attempt_index + 1,
            )
        elif already_revalidated:
            record_delivery_outputs(skipped="already_revalidated")
        else:
            try:
                with self.state.attempt_phases.measure("evidence"):
                    ops.ensure_validation_evidence_ready(
                        req.issue, req.worktree_path, req.config, req.process_runner
                    )
                    ops.ensure_no_misplaced_evidence_helpers(
                        req.worktree_path, req.config, req.process_runner
                    )
                ops.warn_legacy_evidence_helpers(req.worktree_path, req.config, req.process_runner)
            except ValidationEvidenceError as exc:
                evidence_closeout_result = ops._attempt_delivery_closeout(
                    _DeliveryCloseoutContext(
                        record=self.state.attempt_record_context,
                        gate_failure=exc,
                        prd_baseline_content=self.prd_baseline_content,
                    ),
                    prd_overrides=self.prd_overrides,
                    prd_preset_overrides=self.prd_preset_overrides,
                )
                if evidence_closeout_result.revalidated:
                    self.state.delivery_gates_revalidated = True
                else:
                    evidence_gate_failure = exc
                    evidence_closeout_note = ops._render_discarded_closeout_note(
                        evidence_closeout_result
                    )

        if evidence_gate_failure is not None:
            exc = evidence_gate_failure
            self.state.attempt_phases.mark_failure_phase("evidence")
            failure_type = ops._classify_and_record_gate_failure(
                self.state.attempt_record_context,
                detail=format_validation_evidence_detail(str(exc)),
                verification_results=self.state.verification_results,
                exc=exc,
            )
            if self.state.attempt_index >= self.max_recovery_attempts:
                raise MaxRetriesExceededError(self.state.attempt_results) from exc
            summary = (
                format_validation_evidence_failure(
                    str(exc), resolve_issue_evidence_relpath(req.config, req.issue)
                )
                + evidence_closeout_note
            )
            self._record_retry_handoff(failure_type.value, summary)
            ops._logger.warning(
                "Validation evidence check failed for Issue #%d; asking agent to recover (%d/%d).",
                req.issue.number,
                self.state.attempt_index + 1,
                self.max_recovery_attempts,
            )
            return "retry"
        return "passed"

    def commit(self, *, stalled_after: int) -> str | AgentCommitResult:
        """节点 ``commit``：执行受控提交代理并将 ``commit_sha`` 写入节点输出。"""
        self.state.check_history.stalled_after = stalled_after
        req = self.request
        ops = self.ops
        if ops.has_changes(req.worktree_path, req.process_runner):
            ops._logger.warning(
                "Agent left uncommitted changes for Issue #%d; runner processing commit request.",
                req.issue.number,
            )
            try:
                with self.state.attempt_phases.measure("commit"):
                    self.state.final_verification_results = ops.commit_requested_changes(
                        req.issue,
                        req.worktree_path,
                        req.config,
                        req.process_runner,
                        expected_branch=req.expected_branch,
                        publish_stage=req.publish_stage,
                    )
            except VerificationFailedError as exc:
                ops._handle_external_check_failure(
                    self.state.attempt_record_context, exc, "commit", self.state.check_history
                )
                ops.unstage_changes(req.worktree_path, req.process_runner)
                remaining_failure = self._try_fix_agent_after_staged_failure(exc)
                if remaining_failure is None:
                    ops._logger.info(
                        "Fix Agent repaired staged verification failure for "
                        "Issue #%d; runner committed the fix.",
                        req.issue.number,
                    )
                else:
                    self.state.attempt_phases.mark_failure_phase("commit")
                    summary = format_recovery_failure_summary(
                        "Verification after runner staged changes with git add -A failed.",
                        exc.verification_results,
                    )
                    failure_type = ops._classify_and_record_gate_failure(
                        self.state.attempt_record_context,
                        detail=summary,
                        verification_results=exc.verification_results,
                        exc=None,
                    )
                    if self.state.attempt_index >= self.max_recovery_attempts:
                        raise MaxRetriesExceededError(self.state.attempt_results) from exc
                    self._handoff_verification(
                        failure_type.value, summary, remaining_failure.verification_results
                    )
                    ops._logger.warning(
                        "Staged verification failed for Issue #%d; "
                        "asking agent to recover (%d/%d).",
                        req.issue.number,
                        self.state.attempt_index + 1,
                        self.max_recovery_attempts,
                    )
                    return "retry"
            except (RuntimeError, subprocess.CalledProcessError) as exc:
                return self._handle_commit_runtime_error(exc)

        after_sha = ops.get_head_sha(req.worktree_path, req.process_runner)
        if self.recovered_evidence and req.before_sha == after_sha:
            # 只有已存在的同版草稿才有可送审的提交；不能借恢复绕过无产物检查。
            from backend.core.use_cases.recovery_evidence import has_recovered_evidence
            from backend.core.use_cases.workflow_execution import WorkflowOutcomeUnknownError

            if not has_recovered_evidence(req, require_draft=True):
                raise WorkflowOutcomeUnknownError("缺少原草稿或已确认的证据，停止交付。")
            self.recovered_evidence = False
        elif req.before_sha == after_sha:
            return self._no_commits(
                ops.has_changes(req.worktree_path, req.process_runner),
                self.state.verification_results,
                "retry",
            )
        self.snapshot.committed_sha = after_sha
        record_delivery_outputs(commit_sha=after_sha)
        return "passed"

    def _try_fix_agent_after_staged_failure(
        self, exc: VerificationFailedError
    ) -> VerificationFailedError | None:
        req = self.request
        ops = self.ops
        if not req.config.runner.fix_agent_enabled:
            ops._logger.info(
                "Fix Agent disabled for Issue #%d; escalating staged "
                "verification failure to full recovery.",
                req.issue.number,
            )
            return exc
        try:
            ops.emit_fix(req.issue, req.repo_id, self.state.attempt_index + 1)
            fix_config = req.config.for_next_agent_stage()
            fix_agent_result = ops.run_fix_agent(
                ops.resolve_lifecycle_agent(
                    "fix",
                    fix_config,
                    issue=req.issue,
                    selected_agent=req.selected_agent,
                    prd_overrides=self.prd_overrides,
                    prd_preset_overrides=self.prd_preset_overrides,
                ),
                req.issue,
                req.worktree_path,
                fix_config,
                req.process_runner,
                verification_results=exc.verification_results,
                model_selection=(
                    ops.resolve_lifecycle_model_selection(
                        "fix",
                        fix_config,
                        issue=req.issue,
                        prd_preset_overrides=self.prd_preset_overrides,
                    )
                    or self.model_selection
                ),
            )
            ops._emit_agent_usage(
                req,
                "fix",
                ops.resolve_lifecycle_agent(
                    "fix",
                    fix_config,
                    issue=req.issue,
                    selected_agent=req.selected_agent,
                    prd_overrides=self.prd_overrides,
                ),
                fix_agent_result.token_usage,
            )
            if fix_agent_result.return_code != 0:
                raise RuntimeError(f"Fix Agent exited with code {fix_agent_result.return_code}")
            ops.emit_verify(req.issue, req.repo_id, after_fix=True)
            post_fix_verification = ops.run_verification(
                req.worktree_path, req.config, req.process_runner
            )
            if ops.failed_verification_results(post_fix_verification):
                raise VerificationFailedError(post_fix_verification)
            with self.state.attempt_phases.measure("commit"):
                self.state.final_verification_results = ops.commit_requested_changes(
                    req.issue,
                    req.worktree_path,
                    req.config,
                    req.process_runner,
                    expected_branch=req.expected_branch,
                    publish_stage=req.publish_stage,
                )
            return None
        except ClaimLeaseLost:
            raise
        except (RuntimeError, subprocess.CalledProcessError, VerificationFailedError) as fix_exc:
            if isinstance(fix_exc, (VerificationFailedError, subprocess.CalledProcessError)):
                ops._handle_external_check_failure(
                    self.state.attempt_record_context, fix_exc, "commit", self.state.check_history
                )
            ops._logger.warning("Fix Agent failed for Issue #%d: %s", req.issue.number, fix_exc)
            return fix_exc if isinstance(fix_exc, VerificationFailedError) else exc

    def _handle_commit_runtime_error(
        self, exc: RuntimeError | subprocess.CalledProcessError
    ) -> str:
        req = self.request
        ops = self.ops
        if isinstance(exc, subprocess.CalledProcessError):
            ops._handle_external_check_failure(
                self.state.attempt_record_context, exc, "commit", self.state.check_history
            )
        after_sha = ops.get_head_sha(req.worktree_path, req.process_runner)
        commit_detail = describe_commit_failure(req.worktree_path, self.prd_relative_path, exc)
        if self.state.attempt_index >= self.max_recovery_attempts or not (
            is_recoverable_commit_request_error(exc)
        ):
            self.state.attempt_phases.mark_failure_phase("commit")
            failure_type = ops.classify_failure(
                before_sha=req.before_sha,
                after_sha=after_sha,
                has_uncommitted=True,
                agent_result=CommandResult(("",), 0, "", ""),
                verification_results=self.state.final_verification_results,
                exc=exc,
            )
            ops._record_attempt(
                self.state.attempt_record_context,
                failure_type=failure_type,
                detail=commit_detail
                if failure_type == FailureType.UNCOMMITTED_CHANGES
                else str(exc),
            )
            if failure_type == FailureType.UNRECOVERABLE:
                raise UnrecoverableError(str(exc), self.state.attempt_results) from exc
            if failure_type == FailureType.FORBIDDEN_BLOCKED:
                raise ForbiddenBlockedError(str(exc), self.state.attempt_results) from exc
            if self.state.attempt_index >= self.max_recovery_attempts:
                raise MaxRetriesExceededError(self.state.attempt_results) from exc
            raise exc
        failure_type = ops.classify_failure(
            before_sha=req.before_sha,
            after_sha=after_sha,
            has_uncommitted=True,
            agent_result=CommandResult(("",), 0, "", ""),
            verification_results=self.state.final_verification_results,
            exc=None,
        )
        self.state.attempt_phases.mark_failure_phase("commit")
        ops._record_attempt(
            self.state.attempt_record_context, failure_type=failure_type, detail=commit_detail
        )
        if self.state.attempt_index >= self.max_recovery_attempts:
            raise MaxRetriesExceededError(self.state.attempt_results) from exc
        summary = "\n".join(
            [
                commit_detail,
                "Resolve any stated validation blocker before writing a valid commit request JSON.",
            ]
        )
        self._record_retry_handoff(failure_type.value, summary)
        ops._logger.warning(
            "Commit request failed for Issue #%d; asking agent to recover (%d/%d).",
            req.issue.number,
            self.state.attempt_index + 1,
            self.max_recovery_attempts,
        )
        return "retry"

    def verifier(self, *, stalled_after: int) -> str | AgentCommitResult:
        """节点 ``verifier``：固定提交复验，持久化完整结论与预算输出。"""
        req = self.request
        ops = self.ops
        if req.publish_stage.skips_rv_reexecution:
            record_delivery_outputs(skipped=req.publish_stage.value)
            self.state.verifier_verdict = None
            _log_skipped_verifier_stage(req.issue, req.publish_stage, self.state.attempt_index)
        else:
            current_failure_phase = "rv_reexec"
            try:
                from backend.core.use_cases.run_verifier_agent import run_verifier_gate
                from backend.core.use_cases.workflow_bound_steps import checkpoint_verifier

                if not (
                    self.resumed_step
                    and self.resumed_step.node_id == "verifier"
                    and self.state.attempt_index == self.resumed_step.inputs["recovery_attempt"]
                ):
                    with self.state.attempt_phases.measure("rv_reexec"):
                        ops._complete_validation_before_verifier(req)
                    checkpoint_verifier()
                if req.publish_stage.skips_independent_verification:
                    record_delivery_outputs(independent_review="skipped")
                    self.state.verifier_verdict = None
                    ops._logger.info(
                        "PRD auto-merge authorization: RV evidence and repository commands "
                        "passed for Issue #%d; skipping only the independent verifier.",
                        req.issue.number,
                    )
                else:
                    current_failure_phase = "verifier"
                    with self.state.attempt_phases.measure("verifier"):
                        self.state.verifier_verdict = run_verifier_gate(
                            req.issue,
                            req.worktree_path,
                            req.config,
                            req.process_runner,
                            req.selected_agent,
                            prd_overrides=self.prd_overrides,
                            prd_preset_overrides=self.prd_preset_overrides,
                            repo_id=req.repo_id,
                            reverify_constraints=self.repair_coordinator.reverify_constraints,
                        )
                if self.state.verifier_verdict is not None:
                    record_delivery_outputs(risk=self.state.verifier_verdict.risk)
                    ops._emit_agent_usage(
                        req,
                        "verify",
                        self.state.verifier_verdict.agent,
                        self.state.verifier_verdict.token_usage,
                    )
            except ValidationEvidenceError as exc:
                record_delivery_outputs(failed_phase=current_failure_phase)
                if (
                    current_failure_phase == "rv_reexec"
                    and isinstance(exc, ValidationCommandFailure)
                    and self.state.attempt_index < self.max_recovery_attempts
                ):
                    ops._observe_validation_progress(
                        self.state.attempt_record_context,
                        self.state.check_history,
                        exc,
                        stalled_after,
                    )
                self.state.attempt_phases.mark_failure_phase(current_failure_phase)
                failure_type = ops._classify_and_record_gate_failure(
                    self.state.attempt_record_context,
                    detail=format_validation_evidence_detail(str(exc)),
                    verification_results=self.state.final_verification_results,
                    exc=exc,
                )
                if self.state.attempt_index >= self.max_recovery_attempts:
                    raise MaxRetriesExceededError(self.state.attempt_results) from exc
                if isinstance(exc, VerifierRedVerdictError):
                    return self.repair_coordinator.route_red(exc)
                summary = format_validation_evidence_failure(
                    f"Failed phase: {current_failure_phase}\n"
                    f"HEAD: {ops.get_head_sha(req.worktree_path, req.process_runner)}\n{exc}",
                    resolve_issue_evidence_relpath(req.config, req.issue),
                )
                prompt_failure = None
                if isinstance(exc, ValidationCommandFailure) and exc.prompt_detail:
                    prompt_failure = summary.replace(str(exc), exc.prompt_detail, 1)
                self._record_retry_handoff(
                    failure_type.value, summary, prompt_failure=prompt_failure
                )
                ops._logger.warning(
                    "Validation failed for Issue #%d at committed HEAD; "
                    "asking agent to recover (%d/%d).",
                    req.issue.number,
                    self.state.attempt_index + 1,
                    self.max_recovery_attempts,
                )
                return "retry"

        ops._record_attempt(
            self.state.attempt_record_context,
            failure_type=FailureType.SUCCESS,
            detail="Agent produced commits and passed verification.",
            recovered=self.state.attempt_index > 0,
        )
        ops.mark_agent_session_complete(
            req.worktree_path,
            agent_name=req.selected_agent,
            scope=AgentSessionScope(issue_number=req.issue.number, phase=PHASE_IMPLEMENTATION),
        )
        repair_sha = read_latest_node_outputs("repair").get("new_head_sha")
        commit_sha = (
            str(repair_sha)
            if isinstance(repair_sha, str) and repair_sha
            else (
                self.snapshot.committed_sha
                or str(read_latest_node_outputs("commit").get("commit_sha") or "")
                or ops.get_head_sha(req.worktree_path, req.process_runner)
            )
        )
        record_delivery_outputs(
            recovery_attempts_used=max(0, self.state.attempt_index),
            max_recovery_attempts=self.max_recovery_attempts,
            commit_sha=commit_sha,
            **serialize_verdict_outputs(self.state.verifier_verdict),
        )
        return AgentCommitResult(
            self.state.final_verification_results,
            self.state.attempt_results,
            self.state.verifier_verdict,
        )

    def repair(self) -> str:
        """节点 ``repair``：执行判红后发现者定向修复并更新已提交 SHA。"""
        req = self.request
        self.state.attempt_index += 1
        self._begin_attempt()
        self.ops.emit_fix(req.issue, req.repo_id, self.state.attempt_index)
        assert_active_runner_claim_owned()
        outcome = self.repair_coordinator.run_repair()
        self.state.final_verification_results = outcome.verification_results
        self.snapshot.committed_sha = outcome.new_head_sha
        record_delivery_outputs(commit_sha=outcome.new_head_sha)
        return "passed"

    def as_operations(self) -> dict[str, DeliveryOperation]:
        """返回供 ``run_bound_steps("commit", ...)`` 绑定的节点映射。"""
        return {
            "implement": self.implement,
            "check": self.check,
            "prd": self.prd,
            "evidence": self.evidence,
            "commit": self.commit,
            "verifier": self.verifier,
            "repair": self.repair,
        }


__all__ = ["CommitWorkflowNodes"]
