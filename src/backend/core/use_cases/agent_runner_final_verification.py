"""在发布前将 RV 与独立复核结论绑定到最终提交。"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

from backend.core.shared.interfaces.agent_runner import IGitHubClient, IProcessRunner
from backend.core.shared.models.agent_runner import AppConfig, IssueSummary
from backend.core.shared.models.publish_stage import PublishStage
from backend.core.use_cases.agent_runner_structured_evidence import ValidationEvidenceError
from backend.core.use_cases.agent_runner_validation import (
    ensure_no_misplaced_evidence_helpers,
    ensure_validation_commands_pass,
    ensure_validation_evidence_ready,
    resolve_issue_evidence_dir,
)
from backend.core.use_cases.run_agent_once import get_head_sha, has_changes
from backend.core.use_cases.run_verifier_agent import (
    ValidationVerdict,
    VerifierReverifyConstraints,
    check_visual_review_scope,
    run_verifier_gate,
)

_logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class FinalVerificationRequest:
    """发布前复核需要的提交和运行上下文。"""

    issue: IssueSummary
    worktree_path: Path
    config: AppConfig
    process_runner: IProcessRunner
    selected_agent: str
    verified_sha: str | None
    verifier_verdict: ValidationVerdict | None
    #: 兼容旧调用面的快速通道布尔。唯一事实源是 :attr:`publish_stage`，本字段在
    #: ``__post_init__`` 里归一化为该档位的派生视图（不会出现矛盾组合）。
    fast_merge: bool | None = None
    #: 发布档位：``FAST`` / ``DIRECT`` 不再重跑 RV 与独立 verifier；``PRD_AUTO_MERGE``
    #: 保留 RV 重跑，只跳过独立 verifier。
    publish_stage: PublishStage = PublishStage.NORMAL
    #: 稳定仓库标识（Issue #278）：既用于 verdict 发布前的 merged/HEAD 复核与过期
    #: 结论落闸，也用于给 HEAD 变化后的 verifier 重跑开放人工接管窗口；``None``
    #: （未带 ``--repo-id`` 的手工运行）时复核照常、落闸与接管窗口都跳过。
    repo_id: str | None = None
    github_client: IGitHubClient | None = None
    #: 修复后定向独立复验的身份隔离与聚焦上下文；普通首验时为 ``None``。
    reverify_constraints: VerifierReverifyConstraints | None = None
    #: 同 SHA 纯证据补充或显式重验时强制执行最终复核，不因 ``final_sha == verified_sha`` 短路。
    force_reverify: bool = False

    def __post_init__(self) -> None:
        """把 ``fast_merge`` 布尔收进 :attr:`publish_stage`，并回填其派生视图。"""
        if self.fast_merge and self.publish_stage is PublishStage.NORMAL:
            object.__setattr__(self, "publish_stage", PublishStage.FAST)
        object.__setattr__(self, "fast_merge", self.publish_stage is PublishStage.FAST)


def ensure_final_verifier_verdict(request: FinalVerificationRequest) -> ValidationVerdict | None:
    """复用同一提交的结论；review 改动提交后重新执行 RV 与 verifier。

    Args:
        request: 包含初次复核提交、结论和最终工作树的上下文。

    Returns:
        与当前提交绑定的独立复核结论；无需复核时返回 ``None``。

    Raises:
        ValidationEvidenceError: 最终工作树未提交或 RV / 独立复核失败。
        VerifierUnavailableError: 强制视觉审查无法核实本次提交。
        VerifierCancelledByHumanError: 重跑的独立 verifier 被人工接管终止
            （Issue #278）；无 verdict，调用方必须停止发布并交班。
    """
    if has_changes(request.worktree_path, request.process_runner):
        raise ValidationEvidenceError(
            "Final verification requires a clean committed worktree after pre-PR review."
        )
    final_sha = get_head_sha(request.worktree_path, request.process_runner)
    reuse_verdict = final_sha == request.verified_sha and not request.force_reverify
    # 常规复验由 run_verifier_gate 检查。缓存和快速路径也须按当前配置核对范围。
    if reuse_verdict or request.publish_stage.skips_independent_verification:
        check_visual_review_scope(
            request.worktree_path,
            request.config,
            request.process_runner,
            skipped=request.publish_stage.skips_independent_verification,
            issue_body=request.issue.body,
            evidence_dir=resolve_issue_evidence_dir(
                request.worktree_path, request.config, request.issue
            ),
        )
    if request.publish_stage.skips_rv_reexecution:
        # 旁路档位的审计日志：跳过的是验证门禁，不是提交完整性前提（上方 clean-tree
        # 检查照常）。档位来源可能是 CLI 旗标，也可能是 Issue 上的直发标签，因此这里
        # 只声明档位，来源记在认领时的 publish stage resolution 日志里。
        stage_name = "Fast-merge" if request.publish_stage is PublishStage.FAST else "Direct-pr"
        _logger.info(
            "%s: skipping final RV/verifier re-check for Issue #%d at %s; the PR will "
            "carry the unverified annotation (see this Issue's publish stage resolution "
            "log for the origin).",
            stage_name,
            request.issue.number,
            final_sha,
        )
        return request.verifier_verdict
    if reuse_verdict:
        return request.verifier_verdict

    _logger.info(
        "Final HEAD changed after verification for Issue #%d (%s -> %s); "
        "re-running RV and independent verifier before creating the PR.",
        request.issue.number,
        request.verified_sha or "unverified",
        final_sha,
    )
    ensure_validation_evidence_ready(
        request.issue, request.worktree_path, request.config, request.process_runner
    )
    ensure_no_misplaced_evidence_helpers(
        request.worktree_path, request.config, request.process_runner
    )
    ensure_validation_commands_pass(
        request.issue,
        request.worktree_path,
        request.config,
        request.process_runner,
        **(
            {"github_client": request.github_client}
            if request.config.validation.record_only_commands
            else {}
        ),
    )
    if request.publish_stage.skips_independent_verification:
        _logger.info(
            "PRD auto-merge authorization: final RV evidence and repository commands "
            "passed for Issue #%d at %s; skipping only the independent verifier.",
            request.issue.number,
            final_sha,
        )
        return None
    final_verdict = run_verifier_gate(
        request.issue,
        request.worktree_path,
        request.config,
        request.process_runner,
        request.selected_agent,
        repo_id=request.repo_id,
        reverify_constraints=request.reverify_constraints,
    )
    if (
        has_changes(request.worktree_path, request.process_runner)
        or get_head_sha(request.worktree_path, request.process_runner) != final_sha
    ):
        raise ValidationEvidenceError(
            "Final RV or verifier changed the committed code tree; the result is stale."
        )
    return final_verdict


def persist_verified_stage_before_publication(
    *,
    issue: IssueSummary,
    worktree_path: Path,
    config: AppConfig,
    process_runner: IProcessRunner,
    commit_result: object,
    publish_stage: PublishStage,
    repo_id: str | None,
    github_client: object,
) -> None:
    """在任何发布写入前严格保存通过验证的阶段前提。"""
    from backend.core.use_cases.agent_runner_recovery import (
        persist_validation_stage_success,
        resolve_validation_stage_context,
    )

    verification_results = getattr(commit_result, "verification_results", ())
    if (
        publish_stage.skips_review_and_repo_verification
        or not repo_id
        or not config.runner.verification_commands
        or len(verification_results) != len(config.runner.verification_commands)
        or any(result.return_code != 0 for result in verification_results)
    ):
        return
    recovery_store = getattr(github_client, "recovery_store", None)
    if recovery_store is None:
        return
    stage_context = resolve_validation_stage_context(
        repository_id=repo_id,
        issue_number=issue.number,
        worktree_path=worktree_path,
        config=config,
        process_runner=process_runner,
    )
    persist_validation_stage_success(
        recovery_store=recovery_store,
        stage_context=stage_context,
    )
