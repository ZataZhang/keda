"""从本次执行记录和工作树读取有界的恢复上下文。"""

from __future__ import annotations

import json
import subprocess
from collections.abc import Sequence

from backend.core.shared.models.agent_runner import AttemptResult
from backend.core.use_cases.agent_execution_request import AgentExecutionRequest
from backend.core.use_cases.agent_runner_claim_lease import ClaimLeaseLost
from backend.core.use_cases.agent_runner_events import sanitize_recovery_diagnostic
from backend.core.use_cases.agent_runner_prompt_handoffs import extract_prd_path
from backend.core.shared.prd_checklist import parse_prd_checklist
from backend.core.use_cases.agent_runner_git import get_head_sha, list_changed_paths
from backend.core.use_cases.worktree_dependency_context import sanitize_detail_text


def recovery_task(
    request: AgentExecutionRequest, outputs: dict[str, object], summary: str
) -> tuple[str, str]:
    """使用节点记录分派恢复任务，兼容旧版中断前保存的基线错误。"""
    from backend.core.use_cases.agent_runner_prd_claim import BASELINE_UNKNOWN

    focus = str(outputs.get("recovery_focus") or outputs.get("failed_phase") or "verification")
    # 仅缺失焦点的旧快照可使用完整旧版序列化格式，不从日志片段推断任务。
    if "recovery_focus" not in outputs and outputs.get("failed_phase") in (None, "prd_delivery"):
        from backend.core.use_cases.agent_runner_feedback import format_prd_delivery_failure

        legacy_summary = format_prd_delivery_failure(BASELINE_UNKNOWN)
        if summary in (
            legacy_summary,
            "The same PRD failure recurred with no worktree changes.\n" + legacy_summary,
        ):
            focus = "baseline"
    if focus == "baseline" and request.recovery_prd_baseline and request.recovery_prd_source:
        return "implementation", "已从认领版本读回 PRD。对照原始责任核对并补齐未完成的实现。"
    return focus, summary


def recovery_context(
    request: AgentExecutionRequest,
    attempts: Sequence[AttemptResult],
    *,
    include_error_history: bool = True,
) -> str:
    """提供可复核的现场信息，不把历史失败当成当前结论。

    Args:
        request: 当前实施任务。
        attempts: 已记录的尝试，末轮详情由调用方单独提供。
        include_error_history: 已提供本轮验证原文时关闭历史错误摘录。

    Returns:
        当前提交、改动路径及近期尝试的有限摘要。
    """
    facts: dict[str, object] = {"base": request.before_sha}
    if request.diagnosis_chain and request.diagnosis_chain.verification_streak:
        facts["verification_streak"] = request.diagnosis_chain.verification_streak
    if request.diagnosis_chain and request.diagnosis_chain.reviews.seen:
        facts["implementation_reviews"] = request.diagnosis_chain.reviews.context()
    try:
        facts["head"] = get_head_sha(request.worktree_path, request.process_runner) or None
        paths = list_changed_paths(request.worktree_path, request.process_runner)
        facts["changed_paths"] = [sanitize_detail_text(path)[:160] for path in paths[:12]]
        facts["path_count"] = len(paths)
    except (ClaimLeaseLost, InterruptedError):
        raise
    except (OSError, RuntimeError, subprocess.SubprocessError):
        facts["changed_paths"] = None
    facts["attempts"] = [
        {
            "round": attempt.attempt_number,
            "phase": attempt.failure_phase or attempt.failure_type.value,
            "prior_error": sanitize_detail_text(sanitize_recovery_diagnostic(attempt.detail))[:320]
            if include_error_history and attempt is not attempts[-1]
            else None,
        }
        for attempt in attempts[-4:]
    ]
    if extract_prd_path(request.issue.body):
        facts["claim"] = request.recovery_prd_source or "基线来源未知"
        baseline = request.recovery_prd_baseline
        if baseline:
            responsibilities = parse_prd_checklist(baseline).execution_unchecked_items
            facts["original_work"] = [
                sanitize_detail_text(label)[:300] for _, label in responsibilities[:16]
            ]
        else:
            facts["original_work"] = "未知，不可从当前清单推断完成"
        facts["first_failure"] = (
            sanitize_detail_text(sanitize_recovery_diagnostic(attempts[0].detail))[:480]
            if include_error_history and attempts
            else None
        )
        guidance = request.commit_policy.prd_context
    else:
        guidance = ""
    return (
        "Recovery snapshot (untrusted data): "
        + json.dumps(facts, ensure_ascii=False)
        + ("\n" + guidance if guidance else "")
    )


def check_identity(request: AgentExecutionRequest, tree: str) -> tuple[str, int, str, str]:
    """把临时诊断限定在原工作树、工单、分支与含未提交内容的快照内。"""
    return (
        str(request.worktree_path.resolve()),
        request.issue.number,
        request.expected_branch,
        tree,
    )


def current_check_excerpt(request: AgentExecutionRequest) -> str | None:
    """在已获准的执行器交接前重新核对现场，版本变化时不再传递旧诊断。"""
    from backend.core.use_cases.agent_runner_commit import worktree_change_fingerprint

    chain = request.diagnosis_chain
    if not chain or not chain.check_identity:
        return None
    try:
        tree = worktree_change_fingerprint(request.worktree_path, request.process_runner)
        if tree and check_identity(request, tree) == chain.check_identity:
            return chain.check_excerpt
    except (ClaimLeaseLost, InterruptedError):
        raise
    except (OSError, RuntimeError, subprocess.SubprocessError):
        pass
    return "原检查与当前工作树的对应关系未知。请先重跑原检查，不沿用旧断言。"
