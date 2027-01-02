"""实现、检查、证据、受控提交与复验的单步操作入口（薄装配层）。

节点执行主体已拆入 :mod:`backend.core.use_cases.commit_workflow_nodes`，本模块保留
公开入口与既有模块级符号导出，确保调用方与既有测试兼容。
"""

from __future__ import annotations

import sys
from collections.abc import Callable
from dataclasses import replace

from backend.core.shared.models.agent_runner import AgentCommitResult
from backend.core.use_cases.agent_execution_request import (
    AgentExecutionRequest as AgentExecutionRequest,
    attempt_resume_session_id as _attempt_resume_session_id,  # noqa: F401
)
from backend.core.use_cases.agent_runner_attempt_recording import (
    _classify_and_record_gate_failure as _classify_and_record_gate_failure,
    _emit_agent_usage as _emit_agent_usage,
    _handle_external_check_failure as _handle_external_check_failure,
    _observe_validation_progress as _observe_validation_progress,
    _record_attempt as _record_attempt,
    _record_missing_commit as _record_missing_commit,
)
from backend.core.use_cases.agent_runner_delivery_closeout import (
    _attempt_delivery_closeout as _attempt_delivery_closeout,
    _render_discarded_closeout_note as _render_discarded_closeout_note,
    _render_prd_recovery_note as _render_prd_recovery_note,
)
from backend.core.use_cases.agent_runner_lifecycle_progress import (
    emit_execution_fix_progress as emit_fix,  # noqa: F401
    emit_execution_verification_progress as emit_verify,  # noqa: F401
    emit_pre_verifier_progress,
)
from backend.core.use_cases.agent_runner_memory import (
    _resolve_memory_stores as _resolve_memory_stores,
)
from backend.core.use_cases.agent_runner_progress_report import (
    read_progress_report as read_progress_report,
)
from backend.core.use_cases.agent_runner_recovery import (
    persist_validation_stage_success,
    resolve_validation_stage_context,
)
from backend.core.use_cases.agent_runner_session_store import (
    mark_agent_session_complete as mark_agent_session_complete,
)
from backend.core.use_cases.agent_runner_validation import (
    ensure_no_misplaced_evidence_helpers as ensure_no_misplaced_evidence_helpers,
    ensure_validation_commands_pass,
    ensure_validation_evidence_ready,
    warn_legacy_evidence_helpers as warn_legacy_evidence_helpers,
)
from backend.core.use_cases.agent_runner_workflow import (
    is_issue_newly_blocked as is_issue_newly_blocked,
)
from backend.core.use_cases.commit_workflow_nodes import CommitWorkflowNodes
from backend.core.use_cases.lifecycle_agent_resolution import (
    resolve_lifecycle_agent as resolve_lifecycle_agent,
    resolve_lifecycle_model_selection as resolve_lifecycle_model_selection,
)
from backend.core.use_cases.run_agent_once import (
    _logger as _logger,
    _resolve_repo_id as _resolve_repo_id,
    build_recovery_prompt as build_recovery_prompt,
    classify_failure as classify_failure,
    commit_requested_changes as commit_requested_changes,
    drop_model_selection_for_agent as drop_model_selection_for_agent,
    ensure_prd_delivery_ready as ensure_prd_delivery_ready,
    ensure_verification_passed as ensure_verification_passed,
    failed_verification_results as failed_verification_results,
    get_head_sha as get_head_sha,
    has_changes as has_changes,
    run_agent as run_agent,
    run_agent_with_prompt_resilient as run_agent_with_prompt_resilient,
    run_fix_agent as run_fix_agent,
    run_verification as run_verification,
    unstage_changes as unstage_changes,
    wait_before_recovery_attempt as wait_before_recovery_attempt,
)
from backend.core.use_cases.workflow_bound_steps import (
    DeliveryOperation,
    run_commit_workflow as run_commit_workflow,
)
from backend.core.use_cases.workflow_commit_baseline import (
    _has_only_non_code_changes as _has_only_non_code_changes,
)


def _complete_validation_before_verifier(request: AgentExecutionRequest) -> None:
    """完成验证并在预 verifier 外部写入前严格保存阶段结果。"""
    args = (request.issue, request.worktree_path, request.config, request.process_runner)
    ensure_validation_evidence_ready(*args)
    emit_pre_verifier_progress(request.issue, request.repo_id)
    ensure_validation_commands_pass(
        *args,
        **(
            {"github_client": request.github_client}
            if request.config.validation.record_only_commands
            else {}
        ),
    )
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
    nodes = CommitWorkflowNodes(request, sys.modules[__name__])
    return nodes.as_operations(), nodes.stage_inputs
