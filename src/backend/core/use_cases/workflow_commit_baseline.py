"""提交图的 PRD 输入基线与纯文档变更识别。"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from backend.core.shared.interfaces.agent_runner import IProcessRunner
from backend.core.shared.models.agent_runner import (
    AttemptResult,
    CommandResult,
    IssueSummary,
)
from backend.core.shared.models.publish_stage import PublishStage
from backend.core.use_cases.agent_execution_request import (
    AgentExecutionRequest as AgentExecutionRequest,
)
from backend.core.use_cases.agent_runner_check_result import CheckFailureHistory
from backend.core.use_cases.agent_runner_prompt_handoffs import resolve_runner_prd_reference
from backend.core.use_cases.lifecycle_agent_resolution import (
    PRD_OVERRIDE_BLOCK_PRESETS,
    effective_prd_overrides,
    effective_prd_preset_overrides,
    parse_prd_lifecycle_overrides,
)
from backend.core.use_cases.run_agent_once import (
    AttemptPhaseTimer,
    _logger,
    extract_prd_path,
    get_head_sha,
)


@dataclass
class _CommitLoopState:
    """提交子图单次运行的结构化节点状态，替代嵌套闭包间的 ``nonlocal`` 变量。"""

    max_recovery_attempts: int
    recovery_failure_summary: str = ""
    recovery_failure_type: str = "verification_failed"
    final_verification_results: list[CommandResult] = field(default_factory=list)
    attempt_results: list[AttemptResult] = field(default_factory=list)
    verifier_verdict: object | None = None
    check_history: CheckFailureHistory = field(default_factory=CheckFailureHistory)
    prd_history: CheckFailureHistory = field(default_factory=CheckFailureHistory)
    progress_history: CheckFailureHistory = field(default_factory=CheckFailureHistory)
    attempt_index: int = -1
    attempt_phases: AttemptPhaseTimer = field(default_factory=AttemptPhaseTimer)
    attempt_record_context: object | None = None
    agent_command_result: CommandResult | None = None
    verification_results: list[CommandResult] = field(default_factory=list)
    delivery_gates_revalidated: bool = False


def _log_skipped_verifier_stage(
    issue: IssueSummary, publish_stage: PublishStage, attempt_index: int
) -> None:
    """记录快速通道或直发档跳过提交后复验门禁的审计日志。"""
    stage_name, source_note, annotation_name = (
        ("Fast-merge", "--fast-merge run flag", "fast-track")
        if publish_stage is PublishStage.FAST
        else ("Direct-pr", "--direct-pr run flag or the Issue direct-pr label", "direct")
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


def _commit_prd_context(request: AgentExecutionRequest):
    """读取提交前的 PRD 基线与随工单传入的执行器覆盖。"""
    worktree_path = request.worktree_path
    issue = request.issue
    prd_relative_path = extract_prd_path(issue.body)
    if prd_relative_path:
        prd_relative_path = resolve_runner_prd_reference(worktree_path, prd_relative_path)
    prd_baseline_content = (
        (worktree_path / prd_relative_path).read_text(encoding="utf-8")
        if prd_relative_path is not None and (worktree_path / prd_relative_path).exists()
        else None
    )
    # PRD 文件头部 lifecycle_agents 覆盖块（PRD 级，最高优先级）。优先用 Issue 上
    # 已回填的那份（编排入口从 PRD 解析）；缺失时回退到就地解析上面读出的文本。
    prd_overrides = effective_prd_overrides(issue, None)
    if not prd_overrides and prd_baseline_content is not None:
        prd_overrides = parse_prd_lifecycle_overrides(
            prd_baseline_content, prd_path=prd_relative_path
        )
    # PRD 头部 lifecycle_presets 覆盖块（阶段 -> 预设，PRD 级）；合并/回退同上面一套。
    prd_preset_overrides = effective_prd_preset_overrides(issue, None)
    if not prd_preset_overrides and prd_baseline_content is not None:
        prd_preset_overrides = parse_prd_lifecycle_overrides(
            prd_baseline_content,
            prd_path=prd_relative_path,
            block_name=PRD_OVERRIDE_BLOCK_PRESETS,
        )
    return prd_relative_path, prd_baseline_content, prd_overrides, prd_preset_overrides


def _has_only_non_code_changes(
    worktree_path: Path,
    before_sha: str,
    process_runner: IProcessRunner,
) -> bool:
    """判断本轮工作区与提交是否仅包含纯 Markdown 文档改动（无代码/配置变更）。"""
    changed_paths: set[str] = set()
    try:
        status_result = process_runner.run(
            ["git", "status", "--porcelain"],
            cwd=worktree_path,
            check=False,
        )
        if status_result.return_code != 0:
            return False
        for raw_line in status_result.stdout.splitlines():
            if len(raw_line) < 4:
                continue
            path_part = raw_line[3:].strip()
            if " -> " in path_part:
                path_part = path_part.split(" -> ", 1)[1].strip()
            if path_part:
                changed_paths.add(path_part)
        current_sha = get_head_sha(worktree_path, process_runner)
        if current_sha != before_sha:
            diff_result = process_runner.run(
                ["git", "diff", "--name-only", f"{before_sha}..{current_sha}"],
                cwd=worktree_path,
                check=False,
            )
            if diff_result.return_code != 0:
                return False
            for raw_line in diff_result.stdout.splitlines():
                stripped = raw_line.strip()
                if stripped:
                    changed_paths.add(stripped)
    except Exception:  # noqa: BLE001 - 无法确定改动范围时保守执行完整验证。
        return False
    return bool(changed_paths) and all(path.lower().endswith(".md") for path in changed_paths)
