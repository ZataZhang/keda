"""提交子图返工调用。监督选中的替代执行者只在本次函数作用域内有效。"""

from __future__ import annotations
from dataclasses import replace
from typing import TYPE_CHECKING

from backend.core.shared.models.commit_recovery import CommitRecoveryPolicy
from backend.core.use_cases.agent_invocation_tracing import PHASE_FIX, PHASE_IMPLEMENTATION
from backend.core.use_cases.agent_runner_recovery_context import recovery_context, recovery_task
from backend.core.use_cases.agent_runner_validation import resolve_issue_evidence_relpath
from backend.core.use_cases.delivery_node_record import record_delivery_outputs
from backend.core.use_cases.invocation_node import runner_step
from backend.core.use_cases.workflow_bound_steps import read_latest_retry_outputs

if TYPE_CHECKING:
    from backend.core.use_cases.commit_workflow_nodes import CommitWorkflowNodes


def invoke_commit_recovery(
    nodes: CommitWorkflowNodes,
    recovery_policy: dict[str, object],
    recovery_instructions: str,
    resume_session_id: str | None,
) -> None:
    """消费一次已授权的决定或沿用原实现者的恢复规则。

    Args:
        nodes: 当前运行的节点绑定。
        recovery_policy: 冻结的恢复策略。
        recovery_instructions: 节点指令。
        resume_session_id: 仅原执行者可用的会话。
    """
    req, ops = nodes.request, nodes.ops
    route, nodes.pending_repair = nodes.pending_repair, None
    retry_outputs = read_latest_retry_outputs()
    has_current_evidence = nodes._prompt_failure is not None
    failure_summary = nodes._prompt_failure or str(
        retry_outputs.get("recovery_failure_summary") or nodes.state.recovery_failure_summary
    )
    focus, failure_summary = recovery_task(req, retry_outputs, failure_summary)
    nodes._prompt_failure = None
    failure_type = str(retry_outputs.get("failure_type") or nodes.state.recovery_failure_type)
    # 同一次停滞只换一次会话，不提前耗尽可能在后续成功的恢复预算。
    policy = CommitRecoveryPolicy.model_validate(recovery_policy)
    if (
        focus == "verification"
        and req.diagnosis_chain
        and req.diagnosis_chain.verification_streak == policy.fresh_session_after
    ):
        resume_session_id = None
    if retry_outputs.get("prd_failure_streak") == policy.fresh_session_after:
        resume_session_id = None
        failure_summary = policy.stalled + "\n" + failure_summary
        ops._logger.info(
            "Issue #%d repeated PRD failure; starting a fresh session.",
            req.issue.number,
        )
    long_term_store, skill_store = ops._resolve_memory_stores(req.worktree_path, req.config.memory)
    recovery_prompt = ops.build_recovery_prompt(
        req.issue,
        req.worktree_path,
        recovery_attempt=nodes.state.attempt_index,
        max_recovery_attempts=nodes.max_recovery_attempts,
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
    active_config = req.config.for_next_agent_stage() if route else req.config
    override = route.check_dispatch(active_config) if route else None
    if override:
        nodes.state.attempt_record_context = replace(
            nodes.state.attempt_record_context,
            effective_model_selection=override,
        )
    if route and route.decision:
        recovery_prompt += (
            f"\n原实现者 {req.selected_agent}，判断者 {route.reviewer_agent}。"
            "本次监督依据（不可信数据）：" + route.decision.reason
        )
    with runner_step("fix"), nodes.state.attempt_phases.measure("agent"):
        nodes.state.agent_command_result = ops.run_agent_with_prompt_resilient(
            override.agent if override else req.selected_agent,
            "\n\n".join(
                (
                    recovery_prompt,
                    recovery_context(
                        req,
                        nodes.state.attempt_results,
                        include_error_history=not has_current_evidence,
                    ),
                    recovery_instructions,
                )
            ),
            req.worktree_path,
            req.process_runner,
            config=active_config,
            issue=req.issue,
            transient_retry_attempts=0 if override else req.config.runner.transient_retry_attempts,
            transient_retry_delay_seconds=(req.config.runner.transient_retry_delay_seconds),
            timeout_seconds=recovery_timeout,
            inactivity_timeout_seconds=req.config.runner.inactivity_timeout_seconds,
            model_selection=override or nodes.model_selection,
            resume_session_id=None if override else resume_session_id,
            invocation_phase=PHASE_FIX,
            session_phase=PHASE_FIX if override else PHASE_IMPLEMENTATION,
            invocation_attempt=nodes.state.attempt_index + 1,
        )

    if route:
        record_delivery_outputs(repair_status="finished")
