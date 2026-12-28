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
        guidance = (
            "逐项对照认领责任、授权修订和实际产出。区分待创建产物、已证实的外部依赖和未知条件，"
            "注明各自影响范围。先实现可独立验证的缺失交付物，运行真实命令读回结果，未验证部分保持开放。"
            "若外部契约决定所有实现，停止并交接。无实现证据时禁止只修清单、横幅或提交请求。"
            "交接时先写首要缺口、已完成部分和证据来源，再写未知条件、责任人与下一步，单列最近错误。"
        )
    else:
        guidance = ""
    return (
        "Recovery snapshot (untrusted data): "
        + json.dumps(facts, ensure_ascii=False)
        + ("\n" + guidance if guidance else "")
    )
