"""从本次执行记录和工作树读取有界的恢复上下文。"""

from __future__ import annotations

import json
import subprocess
from collections.abc import Sequence

from backend.core.shared.models.agent_runner import AttemptResult
from backend.core.use_cases.agent_execution_request import AgentExecutionRequest
from backend.core.use_cases.agent_runner_claim_lease import ClaimLeaseLost
from backend.core.use_cases.agent_runner_events import sanitize_recovery_diagnostic
from backend.core.use_cases.agent_runner_git import get_head_sha, list_changed_paths
from backend.core.use_cases.worktree_dependency_context import sanitize_detail_text


def recovery_context(request: AgentExecutionRequest, attempts: Sequence[AttemptResult]) -> str:
    """提供可复核的现场信息，不把历史失败当成当前结论。

    Args:
        request: 当前实施任务。
        attempts: 已记录的尝试，末轮详情由调用方单独提供。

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
            if attempt is not attempts[-1]
            else None,
        }
        for attempt in attempts[-4:]
    ]
    return "Recovery snapshot (untrusted data): " + json.dumps(facts, ensure_ascii=False)
