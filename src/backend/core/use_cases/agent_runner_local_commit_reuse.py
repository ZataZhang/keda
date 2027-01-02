"""Agent Runner 恢复发布时对既有本地提交的检查与复用。"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

from backend.core.use_cases.agent_runner_prd_claim import PrdClaim
from backend.core.shared.interfaces.agent_runner import (
    IProcessRunner,
)
from backend.core.shared.interfaces.runner_recovery import IRunnerRecoveryStore
from backend.core.shared.models.agent_runner import (
    AgentCommitResult,
    AppConfig,
    AttemptResult,
    CommandResult,
    FailureType,
    IssueSummary,
)
from backend.core.shared.models.publish_stage import PublishStage
from backend.core.use_cases.agent_runner_commit import WIP_CHECKPOINT_PREFIX
from backend.core.use_cases.agent_runner_recovery import (
    find_reusable_validation_stage,
    persist_validation_stage_success,
    resolve_validation_stage_context,
)
from backend.core.use_cases.agent_runner_validation import (
    ensure_validation_evidence_ready,
)
from backend.core.use_cases.issue_prd_publication import parse_prd_publication_metadata
from backend.core.use_cases.run_agent_once import (
    ensure_prd_delivery_ready,
    ensure_verification_passed,
    get_head_sha,
    has_changes,
    run_verification,
)

_logger = logging.getLogger("backend.core.use_cases.agent_runner_publication")


class UnfinishedCommit(Enum):
    """仍需执行器接手的提交，不能作为完成品恢复发布。"""

    CHECKPOINT = "WIP checkpoint"
    PRD = "initial PRD publication"


class CheckpointNeedsContinuation(RuntimeError):
    """要求下一候选在已有快照上续作，保留原始失败上下文。"""


def unfinished_commit(
    issue: IssueSummary, worktree_path: Path, process_runner: IProcessRunner
) -> UnfinishedCommit | None:
    """识别任务分支上最近一次非合并提交的用途。

    同步主线不会完成任务。沿第一父提交查找，避免主线提交遮住快照，
    也避免已被后续实现取代的旧快照永久阻止恢复。

    Args:
        issue: 提供初始 PRD 发布时记录的提交标识。
        worktree_path: 任务工作树。
        process_runner: Git 命令执行器。

    Returns:
        已知的未完成类型。其他提交仍须走原有交付检查。
    """
    revision = process_runner.run(
        ["git", "log", "-1", "--first-parent", "--no-merges", "--format=%H%x00%s", "HEAD"],
        cwd=worktree_path,
    )
    commit_sha, _, subject = revision.stdout.partition("\x00")
    if subject.startswith(WIP_CHECKPOINT_PREFIX):
        return UnfinishedCommit.CHECKPOINT
    publication = parse_prd_publication_metadata(issue.body)
    if (
        publication is not None
        and publication.state == "published"
        and publication.commit_sha
        and commit_sha.startswith(publication.commit_sha)
    ):
        return UnfinishedCommit.PRD
    return None


def _count_local_commits_since_base(
    worktree_path: Path,
    config: AppConfig,
    process_runner: IProcessRunner,
) -> int:
    """计算 worktree 相对于远程 base 分支的本地提交数量。

    使用 git rev-list --count 计算 base..HEAD 之间的提交数。

    Args:
        worktree_path: worktree 目录
        config: 应用配置
        process_runner: 进程运行器

    Returns:
        本地提交数量
    """
    base_ref_name = f"{config.git.remote}/{config.git.base_branch}"
    ahead_result = process_runner.run(
        ["git", "rev-list", "--count", f"{base_ref_name}..HEAD"],
        cwd=worktree_path,
        check=False,
    )
    if ahead_result.return_code != 0:
        return 0
    try:
        return int(ahead_result.stdout.strip() or "0")
    except ValueError:
        return 0


def _reuse_existing_local_commit(
    issue: IssueSummary,
    worktree_path: Path,
    config: AppConfig,
    process_runner: IProcessRunner,
    repo_id: str | None = None,
    recovery_store: IRunnerRecoveryStore | None = None,
) -> AgentCommitResult | None:
    """检查并复用 worktree 中已有的本地提交。

    用于恢复路径：当 worktree 已存在干净的本地 commit 时，
    直接复用而不重新调用 Agent。

    复用条件：
    1. 有超过 base 分支的本地提交
    2. 工作区没有未提交的变更
    3. 验证通过
    4. PRD 交付物就绪

    Args:
        issue: Issue 对象
        worktree_path: worktree 目录
        config: 应用配置
        process_runner: 进程运行器

    Returns:
        包含验证结果的 AgentCommitResult，或 None（不满足复用条件）
    """
    return _reuse_local_commit(
        LocalCommitReuseRequest(
            issue,
            worktree_path,
            config,
            process_runner,
            repo_id=repo_id,
            recovery_store=recovery_store,
        )
    )


@dataclass(frozen=True)
class LocalCommitReuseRequest:
    """已有提交复用的档位与机械安全检查上下文。"""

    issue: IssueSummary
    worktree_path: Path
    config: AppConfig
    process_runner: IProcessRunner
    publish_stage: PublishStage = PublishStage.NORMAL
    repo_id: str | None = None
    recovery_store: IRunnerRecoveryStore | None = None


def _reuse_local_commit(request: LocalCommitReuseRequest) -> AgentCommitResult | None:
    """DIRECT 只跳验证，保留有提交、干净工作树和禁改路径检查。"""
    issue = request.issue
    worktree_path = request.worktree_path
    config = request.config
    process_runner = request.process_runner
    local_commit_count = _count_local_commits_since_base(worktree_path, config, process_runner)
    if local_commit_count <= 0 or has_changes(worktree_path, process_runner):
        return None

    from backend.core.use_cases.agent_runner_publish import validate_safe_changes

    validate_safe_changes(worktree_path, config, process_runner)
    pending = unfinished_commit(issue, worktree_path, process_runner)
    if pending is UnfinishedCommit.PRD:
        return None
    if pending is UnfinishedCommit.CHECKPOINT:
        raise CheckpointNeedsContinuation(
            "The prior executor saved a WIP checkpoint. Continue the unfinished work."
        )
    verification_results: list[CommandResult] = []
    if not request.publish_stage.skips_review_and_repo_verification:
        stage_context = (
            resolve_validation_stage_context(
                repository_id=request.repo_id,
                issue_number=issue.number,
                worktree_path=worktree_path,
                config=config,
                process_runner=process_runner,
            )
            if request.repo_id
            else None
        )
        reusable_stage = find_reusable_validation_stage(
            recovery_store=request.recovery_store,
            stage_context=stage_context,
        )
        if reusable_stage is not None:
            verification_results = [
                CommandResult(
                    command=("kc-recovery-cache", repr(validation_command)),
                    return_code=0,
                    stdout=(
                        "Reused a passed validation result because the Git tree, base SHA, "
                        "and validation contract still match."
                    ),
                    stderr="",
                )
                for validation_command in config.runner.verification_commands
            ]
        else:
            verification_results = run_verification(worktree_path, config, process_runner)
            ensure_verification_passed(verification_results)
        from backend.core.use_cases.agent_runner_prd_claim import claim_prd_snapshot

        baseline, source = claim_prd_snapshot(request)
        ensure_prd_delivery_ready(
            issue,
            worktree_path,
            process_runner,
            prd_baseline_content=baseline,
            claim=PrdClaim(request, source, routing=None),
        )
        ensure_validation_evidence_ready(issue, worktree_path, config)

    # 二次检查：验证后可能有新变更
    if has_changes(worktree_path, process_runner):
        return None

    if (
        not request.publish_stage.skips_review_and_repo_verification
        and request.repo_id
        and verification_results
    ):
        current_stage_context = resolve_validation_stage_context(
            repository_id=request.repo_id,
            issue_number=issue.number,
            worktree_path=worktree_path,
            config=config,
            process_runner=process_runner,
        )
        if reusable_stage and current_stage_context != stage_context:
            raise RuntimeError("复验期间代码树、base 或环境变化，拒绝沿用旧验证。")
        if current_stage_context == stage_context and reusable_stage is None:
            persist_validation_stage_success(
                recovery_store=request.recovery_store,
                stage_context=current_stage_context,
            )

    base_ref_name = f"{config.git.remote}/{config.git.base_branch}"
    head_sha = get_head_sha(worktree_path, process_runner)
    _logger.info(
        "Reusing %d existing local commit(s) for Issue #%d at %s.",
        local_commit_count,
        issue.number,
        head_sha,
    )
    return AgentCommitResult(
        verification_results=verification_results,
        attempt_results=[
            AttemptResult(
                attempt_number=1,
                failure_type=FailureType.SUCCESS,
                recovered=True,
                detail=(
                    f"Reused {local_commit_count} existing local commit(s) "
                    f"already ahead of {base_ref_name}; agent was not invoked."
                ),
            )
        ],
    )
