"""绑定内置交付、恢复和返修图的工单操作。"""

from __future__ import annotations

import logging
from collections.abc import Callable
from contextlib import ExitStack
from dataclasses import dataclass, replace
from functools import partial
from pathlib import Path

from backend.core.shared.interfaces.agent_runner import (
    IContentGenerator,
    IGitHubClient,
    IProcessRunner,
)
from backend.core.shared.models.agent_runner import (
    AgentCommitResult,
    AppConfig,
    AttemptResult,
    CommandResult,
    IssueSummary,
    ReviewEventMarker,
    TokenUsage,
)
from backend.core.shared.models.publish_stage import PublishStage
from backend.core.use_cases.agent_execution_request import AgentExecutionRequest
from backend.core.use_cases.agent_onboarding import assert_run_gate
from backend.core.use_cases.agent_runner_blocked_claim import (
    _acquire_blocked_claim_lock,
    _release_blocked_claim_lock,
    worktree_claim_lock_path,
)
from backend.core.use_cases.agent_runner_claim_arbitration import (
    ClaimArbitrationLost,
    ClaimBid,
    arbitrate_first_claim,
)
from backend.core.use_cases.agent_runner_direct_pr_label import (
    PublishStageDecision,
    PublishStageSelection,
    PublishStageSelectionRequest,
    resolve_claim_publish_stage,
)
from backend.core.use_cases.agent_runner_direct_pr_round import (
    DirectPrPublicationCandidate,
    reset_unstarted_direct_pr_selection,
)
from backend.core.use_cases.agent_runner_failure_handoff import (
    _read_previous_failure_context,
    _record_failure_handoff,
)
from backend.core.use_cases.agent_runner_git import (
    get_current_branch,
    has_changes,
)
from backend.core.use_cases.agent_runner_issue_blocked_resolution import (
    _guard_blocked_issue_has_resolution,
)
from backend.core.use_cases.agent_runner_issue_snapshot import (
    IssueSnapshotRequest,
    record_issue_input_snapshot,
)
from backend.core.use_cases.agent_runner_local_commit_reuse import CheckpointNeedsContinuation
from backend.core.use_cases.agent_runner_publication import (
    LocalCommitReuseRequest,
    PreVerifierDraftPublicationRequest,
    _finish_existing_commit_publication,
    _finish_implementation_publication,
    _reuse_existing_local_commit,
    _reuse_local_commit,
    publish_draft_pr_before_verifier,
)
from backend.core.use_cases.agent_runner_recovery_selection import (
    DirectPrHandoffRequest,
    RecoverySelectionRequest,
    admit_claimed_selection,
    finish_direct_pr_handoff,
    resolve_recovery_selection,
)
from backend.core.use_cases.agent_runner_validation import (
    ValidationEvidenceError,
)
from backend.core.use_cases.agent_runner_workflow import (
    claim_blocked_issue,
    transition_issue_workflow_state,
)
from backend.core.use_cases.agent_runner_worktree_branch import _ensure_worktree_branch
from backend.core.use_cases.agent_runner_worktree_probe import _find_worktree_path_for_issue
from backend.core.use_cases.issue_workspace import resolve_issue_branch
from backend.core.use_cases.run_agent_once import (
    choose_agent,
    create_or_reuse_worktree,
    get_head_sha,
    resolve_implementation_model_selection,
)
from backend.core.use_cases.workflow_bound_steps import (
    DeliveryTarget,
    failed_delivery_for_rework,
    run_bound_steps,
)
from backend.core.use_cases.workflow_rework import run_rework_graph
from backend.core.use_cases.workflow_selection import WorkflowSelection

_logger = logging.getLogger(__name__)


def _adopt_fresh_issue_snapshot(
    fresh_issue: IssueSummary,
    previous_issue: IssueSummary,
) -> IssueSummary:
    """采用认领后的新鲜 Issue 快照，但保留随 Issue 流动的本地覆盖字段。

    fresh 读取的目的是刷新标签 / 状态 / 正文，**不是**丢掉本地附加的覆盖：
    PRD 级 ``lifecycle_agents`` / ``lifecycle_presets`` 覆盖与一次性显式执行器
    覆盖（Console「换执行器续跑」）都随 Issue 流动。直接整体赋值会让 review /
    supervisor / verifier 这类按覆盖字段选执行器的阶段静默丢绑定——一次性覆盖
    尤其致命：用户选的执行器会被阶段预设绑定遮蔽，等于没选。

    Args:
        fresh_issue: 认领后从 GitHub fresh 读取的 Issue 快照。
        previous_issue: 认领前携带本地覆盖字段的 Issue。

    Returns:
        带新鲜标签 / 状态、且保留本地覆盖字段的 Issue。
    """
    return replace(
        fresh_issue,
        lifecycle_overrides=previous_issue.lifecycle_overrides,
        lifecycle_preset_overrides=previous_issue.lifecycle_preset_overrides,
        explicit_executor_overrides=previous_issue.explicit_executor_overrides,
    )


def _skip_publication_for_closed_no_change(
    issue: IssueSummary,
    commit_result: AgentCommitResult,
) -> bool:
    """当执行循环确认 Issue 无变更收敛时跳过 PR 发布。"""
    if not commit_result.issue_closed_without_changes:
        return False
    _logger.info(
        "Issue #%d was closed during execution without changes; skipping publication.",
        issue.number,
    )
    return True


__all__ = [
    "_guard_blocked_issue_has_resolution",
    "run_blocked_graph",
    "run_delivery_graph",
    "run_publication_recovery_graph",
    "run_rework_graph",
]

# 在被派发前由 ``agent_runner_orchestrate._orchestration_runtime_module``
# 从 orchestrate 的命名空间同步过来的执行侧协作者：git 读取、worktree 供给与分支
# 对齐、agent 选择、发布与 blocked claim。测试与集成方仍在
# ``agent_runner_orchestrate`` 上替换它们（与
# ``agent_runner_orchestration_runtime.RUNTIME_DEPENDENCY_NAMES`` 同一套机制，
# 保持单一补丁中枢，避免同一处替换要打两个模块）。
RUNTIME_DEPENDENCY_NAMES = (
    "_acquire_blocked_claim_lock",
    "_ensure_worktree_branch",
    "_find_worktree_path_for_issue",
    "_finish_existing_commit_publication",
    "_finish_implementation_publication",
    "_release_blocked_claim_lock",
    "_reuse_existing_local_commit",
    "arbitrate_first_claim",
    "publish_draft_pr_before_verifier",
    "choose_agent",
    "create_or_reuse_worktree",
    "get_current_branch",
    "get_head_sha",
)


def _resume_direct_pr_handoff(
    github_client: IGitHubClient,
    decision: PublishStageDecision,
    candidate: DirectPrPublicationCandidate,
    config: AppConfig,
) -> bool:
    """已发布轮次只补标签与 workflow 交接，不启动 builder 或新的门禁。"""
    return finish_direct_pr_handoff(
        DirectPrHandoffRequest(
            github_client,
            decision,
            candidate,
            lambda: transition_issue_workflow_state(
                github_client, decision.issue.number, config, config.labels.review
            ),
        )
    )


def _implement_in_owned_worktree(
    *, request: AgentExecutionRequest, agent: str, selection_issue: IssueSummary
) -> tuple[AgentCommitResult, str]:
    """候选只接手已认领的实现工作树，不重新认领、建树或发布。"""
    from backend.core.use_cases.agent_runner_orchestrate import run_issue_with_agent_fallback
    from backend.core.use_cases.run_agent_execution_loop import run_commit_with_diagnosis

    result: AgentCommitResult | None = None

    def implement(
        *,
        agent: str,
        config: AppConfig = request.config,
        fallback_preset: str | None = None,
        **_callbacks: object,
    ) -> None:
        nonlocal result
        selection = request.model_selection
        if fallback_preset or agent != request.selected_agent:
            selection = resolve_implementation_model_selection(
                agent, config, issue=request.issue, fallback_preset=fallback_preset
            )
        candidate = replace(request, selected_agent=agent, config=config, model_selection=selection)
        result = run_commit_with_diagnosis(request=candidate)

    if request.resume_step:
        # 第一次续跑只能交给原执行器；诊断或回退不能在同一次接续里隐式新建提交子图。
        from backend.core.use_cases.run_agent_execution_loop import run_commit_workflow

        resumed = replace(request, resume_session_id=request.latest_implementation_session())
        return run_commit_workflow(resumed), request.selected_agent

    used = run_issue_with_agent_fallback(
        issue=selection_issue,
        config=request.config,
        agent=agent,
        process_for_agent=implement,
        on_attempt_recorded=request.on_attempt_recorded,
        on_agent_usage=request.on_agent_usage,
    )
    if result is None:
        raise RuntimeError("实现阶段没有返回提交或关闭结论。")
    return result, used


@dataclass(frozen=True)
class _VerifiedDelivery:
    """由交付图产生的已核验提交与本轮发布授权。"""

    selected_agent: str
    commit_result: AgentCommitResult
    direct_pr_label: str | None
    repo_id: str | None


def _publish_delivery(
    draft: PreVerifierDraftPublicationRequest, verified: _VerifiedDelivery, *, recovered: bool
) -> str:
    """所有入口都从同一工作树与档位上下文发布。"""
    finish = (
        _finish_existing_commit_publication if recovered else _finish_implementation_publication
    )
    finish(
        issue=draft.issue,
        worktree_path=draft.worktree_path,
        config=draft.config,
        selected_agent=verified.selected_agent,
        github_client=draft.github_client,
        process_runner=draft.process_runner,
        expected_branch=draft.expected_branch,
        commit_result=verified.commit_result,
        content_generator=draft.content_generator,
        publish_stage=draft.publish_stage,
        direct_pr_label=verified.direct_pr_label,
        repo_id=verified.repo_id,
    )
    return "passed"


def _claim_recovery(
    selection: PublishStageSelectionRequest,
    target: DeliveryTarget,
    process_runner: IProcessRunner,
    *,
    agent: str,
    cleanup_only: bool = False,
    existing_bid: ClaimBid | None = None,
) -> PublishStageDecision | None:
    """先核对已发布的直发轮次，再为确需继续的工作仲裁认领。"""
    if not target.expected_branch:
        raise ValueError("恢复交付需要已核对的分支。")
    return resolve_recovery_selection(
        RecoverySelectionRequest(
            selection=selection,
            claim=lambda: existing_bid
            or arbitrate_first_claim(
                issue_number=selection.issue.number,
                github_client=selection.github_client,
                config=selection.config,
                selected_agent=agent,
            ),
            candidate=lambda: DirectPrPublicationCandidate(
                target.expected_branch, get_head_sha(target.worktree_path, process_runner)
            ),
            handoff=lambda decision, candidate: _resume_direct_pr_handoff(
                selection.github_client, decision, candidate, selection.config
            ),
            cleanup_only=cleanup_only,
        )
    )


def run_blocked_graph(
    *,
    issue: IssueSummary,
    repo_path: Path,
    config: AppConfig,
    agent: str,
    fallback_preset: str | None = None,
    github_client: IGitHubClient,
    process_runner: IProcessRunner,
    content_generator: IContentGenerator | None = None,
    marker: ReviewEventMarker,
    on_claimed: Callable[[], None] | None = None,
    on_attempt_recorded: Callable[[AttemptResult, list[AttemptResult]], None] | None = None,
    on_agent_usage: Callable[[str, str, TokenUsage], None] | None = None,
    publish_stage: PublishStage = PublishStage.NORMAL,
    stage_selection: PublishStageSelection | None = None,
    repo_id: str | None = None,
) -> str:
    """处理带 blocked_resolution marker 的 blocked Issue。

    在现有 worktree 上发送 continuation prompt，让 Agent 继续完成剩余任务。

    Args:
        issue: Issue 对象
        repo_path: 仓库根目录
        config: 应用配置
        agent: Agent 覆盖
        fallback_preset: 回退链条轮到本候选时携带的预设名（由
            :func:`run_issue_with_agent_fallback` 注入）；``None`` 表示沿用
            implementation 阶段绑定。
        github_client: GitHub 客户端
        process_runner: 进程运行器
        content_generator: 可选的 AI 内容生成器
        on_claimed: 工作树和工单均认领成功后登记本次执行。
        marker: blocked_resolution_requested 事件标记
        repo_id: 稳定的仓库 registry id，用于短期记忆分区。
        publish_stage: 发布档位：FAST / DIRECT 跳过 Phase 4.5 的 RV 重跑与 verifier；
            PRD_AUTO_MERGE 保留 RV 重跑、只跳 verifier；DIRECT 再跳过审核 agent 与仓内验证命令。
    """
    from backend.core.use_cases.agent_runner_issue_control import (
        VerifierCancelledByHumanError,
        finalize_verifier_takeover,
    )
    from backend.core.use_cases.agent_runner_publish import validate_safe_changes
    from backend.core.use_cases.run_agent_once import build_blocked_continuation_prompt

    selection_issue = issue
    selected_agent = choose_agent(issue, config, agent)
    # implementation 阶段绑定的模型选择：换人（CLI --agent 显式指定 / 回退链
    # 换候选）在 drop 里丢弃并记日志，模型 flag 绝不跨 CLI 注入；回退链条轮到
    # 携带 preset 的候选时改按该候选预设解析（单一入口见 core helper）。
    implementation_model_selection = resolve_implementation_model_selection(
        selected_agent,
        config,
        issue=issue,
        fallback_preset=fallback_preset,
    )

    # 定位 worktree 并确认分支
    worktree_path = _find_worktree_path_for_issue(repo_path, issue, config, process_runner)
    expected_branch = resolve_issue_branch(repo_path, issue, worktree_path=worktree_path)
    # 原子锁：防止多个 runner 同时处理同一个 blocked Issue 的 worktree
    lock_path = worktree_claim_lock_path(worktree_path)
    _acquire_blocked_claim_lock(lock_path, issue.number)
    try:
        _ensure_worktree_branch(worktree_path, expected_branch, issue, config, process_runner)
        current_branch = get_current_branch(worktree_path, process_runner)
        if current_branch != expected_branch:
            raise RuntimeError(
                f"Blocked resolution aborted: on branch {current_branch}, expected {expected_branch}"
            )

        stage_decision = None
        pre_verifier_publication = None
        continuation_prompt = ""
        before_sha = ""

        def claim() -> str:
            nonlocal stage_decision, issue, publish_stage
            blocked_claim = claim_blocked_issue(github_client, issue.number, config, selected_agent)
            if blocked_claim is None:
                raise ClaimArbitrationLost("解除阻塞时工单已由其他执行器接手或不再可执行。")
            snapshot, bid = blocked_claim
            issue = _adopt_fresh_issue_snapshot(snapshot, issue)
            if on_claimed is not None:
                on_claimed()
            target = DeliveryTarget(issue, worktree_path, repo_id, current_branch)
            stage_decision = _claim_recovery(
                PublishStageSelectionRequest(
                    publish_stage, issue, config, github_client, stage_selection
                ),
                target,
                process_runner,
                agent=selected_agent,
                existing_bid=bid,
                cleanup_only=False,
            )
            if stage_decision is None:
                return "closed"
            issue = _adopt_fresh_issue_snapshot(stage_decision.issue, issue)
            publish_stage = stage_decision.publish_stage
            return "passed"

        def prepare() -> str:
            nonlocal pre_verifier_publication, continuation_prompt, before_sha
            pre_verifier_publication = PreVerifierDraftPublicationRequest(
                issue=issue,
                worktree_path=worktree_path,
                config=config,
                github_client=github_client,
                process_runner=process_runner,
                expected_branch=current_branch,
                publish_stage=publish_stage,
                content_generator=content_generator,
            )
            # worktree 必须是 clean 的
            if has_changes(worktree_path, process_runner):
                raise RuntimeError(
                    "Blocked resolution aborted: worktree has uncommitted changes. "
                    "Please commit or stash them before continuing."
                )

            # 再次检查无 forbidden paths
            validate_safe_changes(worktree_path, config, process_runner)

            # 构建并发送 continuation prompt
            continuation_prompt = build_blocked_continuation_prompt(
                issue,
                worktree_path,
                marker.blocked_paths,
                issue_comments=github_client.list_issue_comments(issue.number),
            )
            before_sha = get_head_sha(worktree_path, process_runner)
            return "passed"

        commit_result = None

        def implement() -> str:
            nonlocal selected_agent, commit_result
            try:
                commit_result, selected_agent = _implement_in_owned_worktree(
                    selection_issue=selection_issue,
                    agent=agent,
                    request=AgentExecutionRequest(
                        selected_agent=selected_agent,
                        issue=issue,
                        worktree_path=worktree_path,
                        config=config,
                        process_runner=process_runner,
                        before_sha=before_sha,
                        expected_branch=current_branch,
                        prompt_override=continuation_prompt,
                        on_attempt_recorded=on_attempt_recorded,
                        on_agent_usage=on_agent_usage,
                        before_verifier_callback=partial(
                            publish_draft_pr_before_verifier, pre_verifier_publication
                        ),
                        model_selection=implementation_model_selection,
                        publish_stage=publish_stage,
                        repo_id=repo_id,
                        github_client=github_client,
                    ),
                )
            except VerifierCancelledByHumanError:
                # 人工接管（Issue #278）：解阻续作路径与首跑同样交班——verifier
                # 进程树已回收、控制行已落闸，收敛 GitHub 事实后正常返回。
                finalize_verifier_takeover(
                    repo_id=repo_id,
                    issue=issue,
                    config=config,
                    github_client=github_client,
                    expected_branch=current_branch,
                )
                _logger.info(
                    "Issue #%d: verifier during blocked resolution taken over by a human.",
                    issue.number,
                )
                return "closed"

            if _skip_publication_for_closed_no_change(issue, commit_result):
                return "closed"

            # 完成发布流程
            return "passed"

        def publish() -> str:
            return _publish_delivery(
                pre_verifier_publication,
                _VerifiedDelivery(
                    selected_agent, commit_result, stage_decision.direct_pr_label, repo_id
                ),
                recovered=False,
            )

        target = DeliveryTarget(issue, worktree_path, repo_id, current_branch)
        rework = failed_delivery_for_rework(target)
        operations = {
            "claim": claim,
            "prepare": prepare,
            "implement": implement,
            "publish": publish,
        }
        if rework:
            # 解除阻塞已核对保留的工作树，必须先落实人工指令，不能直接发布旧提交。
            operations.update(reuse=lambda: "passed", existing=lambda: "failed")
        run_bound_steps(
            "delivery" if rework else "blocked", operations, request=replace(target, rework=rework)
        )

    finally:
        _release_blocked_claim_lock(lock_path)
    return selected_agent


def run_delivery_graph(
    *,
    selection: WorkflowSelection | None = None,
    prd_target: bool = False,
    publish_stage: PublishStage = PublishStage.NORMAL,
    stage_selection: PublishStageSelection | None = None,
    issue: IssueSummary,
    repo_path: Path,
    config: AppConfig,
    agent: str,
    fallback_preset: str | None = None,
    github_client: IGitHubClient,
    process_runner: IProcessRunner,
    on_claimed: Callable[[], None] | None = None,
    content_generator: IContentGenerator | None = None,
    on_attempt_recorded: Callable[[AttemptResult, list[AttemptResult]], None] | None = None,
    on_agent_usage: Callable[[str, str, TokenUsage], None] | None = None,
    repo_id: str | None = None,
) -> str:
    """处理 ready 状态的 Issue（完整实现路径）。

    ready Issue 是新 claim 的 Issue，需要完整处理：
    1. 标记为 running 并评论声明
    2. 创建或复用 worktree
    3. 检查是否有已存在的本地 commit（恢复路径）
    4. 如无本地 commit 则运行 Agent 实现
    5. 完成发布流程

    Args:
        publish_stage: 调用侧请求的发布档位。FAST / DIRECT 在 builder 提交后不重跑
            rv_reexec 且不启动独立 verifier；PRD_AUTO_MERGE 保留 rv_reexec、只跳 verifier。
            Issue 上的发布选择标签会在认领后决定有效档位。
        issue: Issue 对象
        repo_path: 仓库根目录
        config: 应用配置
        agent: Agent 覆盖（auto/codex/claude）
        github_client: GitHub 客户端
        process_runner: 进程运行器
        content_generator: 可选的 AI 内容生成器
        repo_id: 稳定的仓库 registry id，用于短期记忆分区。
    """
    from backend.core.use_cases.agent_runner_issue_control import (
        VerifierCancelledByHumanError,
        finalize_verifier_takeover,
    )
    from backend.core.use_cases.run_agent_once import (
        MaxRetriesExceededError,
        PrdDeliveryError,
        ProviderCapacityError,
        VerificationFailedError,
        build_progress_continuation_prompt,
        checkpoint_uncommitted_progress,
    )

    selection_issue = issue
    selected_agent = choose_agent(issue, config, agent)
    # implementation 阶段绑定的模型选择：换人（CLI --agent 显式指定 / 回退链
    # 换候选）在 drop 里丢弃并记日志，模型 flag 绝不跨 CLI 注入；回退链条轮到
    # 携带 preset 的候选时改按该候选预设解析（单一入口见 core helper）。
    implementation_model_selection = resolve_implementation_model_selection(
        selected_agent,
        config,
        issue=issue,
        fallback_preset=fallback_preset,
    )
    # 启动前门禁（FR-5）：在投递认领标记、建 worktree 之前确认配置层解析出的阶段
    # agent 在本机可执行。配置指向没装的 CLI 是配置错误，必须在 GitHub 上留下认领
    # 痕迹之前停下。后续候选只接手实现阶段。
    assert_run_gate(config)

    from backend.core.use_cases.agent_runner_factory import create_workflow_run_store
    from backend.core.use_cases.delivery_continuation import interrupted_delivery
    from backend.core.use_cases.workflow_execution import WorkflowOutcomeUnknownError

    store = create_workflow_run_store()
    previous = store.latest_issue_workflow(repo_id, issue.number) if repo_id else None
    continuation = interrupted_delivery(store, previous) if previous else None
    claim_bid = None
    stage_decision = None
    worktree_path = repo_path
    before_sha = ""
    expected_branch = ""
    local_commit_reuse_request = None
    pre_verifier_publication = None
    commit_result = None
    continuation_prompt: str | None = None

    def claim() -> str:
        nonlocal claim_bid, stage_decision
        if selection is not None and not prd_target:
            fresh = github_client.get_issue(issue.number)
            if fresh.state.upper() != "OPEN" or any(
                label.startswith("kc:workflow/") for label in fresh.labels
            ):
                raise ClaimArbitrationLost("工单状态或工作流标签已变化，本次不认领。")
        # 步骤 1: 声明 Issue —— 真 CAS：先投递认领标记，回读后确认最早认领者才切 running。
        # 落败方不碰标签、worktree 或 agent，由派发层按 skip 处理。
        claim_bid = arbitrate_first_claim(
            issue_number=issue.number,
            github_client=github_client,
            config=config,
            selected_agent=selected_agent,
            on_won=on_claimed,
        )

        # 档位决定在认领之后做：只有赢家需要确立档位，落败方（ClaimArbitrationLost 已在
        # 上面抛出）不会因一次只读解析去碰标签。Issue 上的直发标签把「这次要直发」这个
        # 选择带给任何认领方，准入规则与 CLI 入口同源于 core。
        if stage_selection is None or stage_selection.decision is None:
            reset_unstarted_direct_pr_selection(github_client, issue)
        stage_decision = resolve_claim_publish_stage(
            PublishStageSelectionRequest(
                publish_stage, issue, config, github_client, stage_selection
            )
        )
        return "passed"

    def prepare() -> str:
        nonlocal \
            worktree_path, \
            before_sha, \
            expected_branch, \
            issue, \
            publish_stage, \
            local_commit_reuse_request, \
            pre_verifier_publication
        # 步骤 2: 准备 worktree
        worktree_path = create_or_reuse_worktree(repo_path, issue, config, process_runner)
        before_sha = get_head_sha(worktree_path, process_runner)
        expected_branch = get_current_branch(worktree_path, process_runner)

        # 认领成功、工作目录就绪后、Agent 启动前：留存任务输入快照（只追加、失败只告警）。
        record_issue_input_snapshot(
            IssueSnapshotRequest(
                issue=issue,
                repo_id=repo_id or repo_path.name,
                worktree_path=worktree_path,
                config=config,
                process_runner=process_runner,
            )
        )

        if _resume_direct_pr_handoff(
            github_client,
            stage_decision,
            DirectPrPublicationCandidate(expected_branch, before_sha),
            config,
        ):
            return "closed"
        admit_claimed_selection(
            PublishStageSelectionRequest(
                publish_stage, issue, config, github_client, stage_selection
            ),
            stage_decision,
            claim_bid.comment_id,
        )
        issue = _adopt_fresh_issue_snapshot(stage_decision.issue, issue)
        publish_stage = stage_decision.publish_stage
        local_commit_reuse_request = LocalCommitReuseRequest(
            issue,
            worktree_path,
            config,
            process_runner,
            publish_stage,
            repo_id or repo_path.name,
            getattr(github_client, "recovery_store", None),
        )
        pre_verifier_publication = PreVerifierDraftPublicationRequest.from_local_commit_reuse(
            local_commit_reuse_request,
            github_client,
            expected_branch,
            content_generator,
        )
        return "passed"

    def reuse() -> str:
        nonlocal commit_result, continuation_prompt
        # 步骤 3: 检查恢复路径
        #
        # 已有本地提交分三种情况：
        # - 完全达到交付标准 → 直接发布，不调用 agent。
        # - 存在提交但门禁未过（上一次 claim 的 WIP checkpoint / 部分进度）→ 不硬失败，
        #   在已提交进度上重跑 agent 续作（continuation prompt）。
        # - 无本地提交 → 全新实现。
        continuation_prompt = None
        try:
            if publish_stage is PublishStage.DIRECT:
                commit_result = _reuse_local_commit(local_commit_reuse_request)
            else:
                commit_result = _reuse_existing_local_commit(
                    issue,
                    worktree_path,
                    config,
                    process_runner,
                    local_commit_reuse_request.repo_id,
                    local_commit_reuse_request.recovery_store,
                )
        except (
            CheckpointNeedsContinuation,
            VerificationFailedError,
            PrdDeliveryError,
            ValidationEvidenceError,
        ) as exc:
            _logger.info(
                "Issue #%d has partial local commits not yet delivery-ready (%s); "
                "re-running agent to continue from committed progress.",
                issue.number,
                exc.__class__.__name__,
            )
            commit_result = None
            verification_results: list[CommandResult] | None = None
            failure_summary = str(exc)
            if isinstance(exc, VerificationFailedError):
                verification_results = exc.verification_results
            continuation_prompt = build_progress_continuation_prompt(
                issue,
                worktree_path,
                failure_summary=failure_summary,
                verification_results=verification_results,
                previous_failure_context=_read_previous_failure_context(issue, github_client),
            )
        return "reuse" if commit_result is not None else "passed"

    def existing() -> str:
        # 有已存在的本地 commit 且已达交付标准 → 恢复路径
        publish_draft_pr_before_verifier(pre_verifier_publication)
        return _publish_delivery(
            pre_verifier_publication,
            _VerifiedDelivery(
                selected_agent, commit_result, stage_decision.direct_pr_label, repo_id
            ),
            recovered=True,
        )

    def commit_request() -> AgentExecutionRequest:
        return AgentExecutionRequest(
            selected_agent=selected_agent,
            issue=issue,
            worktree_path=worktree_path,
            config=config,
            process_runner=process_runner,
            before_sha=before_sha,
            expected_branch=expected_branch,
            prompt_override=continuation_prompt,
            on_attempt_recorded=on_attempt_recorded,
            on_agent_usage=on_agent_usage,
            before_verifier_callback=partial(
                publish_draft_pr_before_verifier, pre_verifier_publication
            ),
            model_selection=implementation_model_selection,
            publish_stage=publish_stage,
            repo_id=repo_id,
            resume_step=continuation.step if continuation else None,
            interruptions=continuation.interruptions if continuation else 0,
            github_client=github_client,
        )

    def reconnect() -> None:
        """只重建进程内绑定和执行权，不重新建树、探测复用或执行上游节点。"""
        nonlocal worktree_path, expected_branch, before_sha, issue, pre_verifier_publication
        from backend.core.shared.interfaces.runner_claim_guard import (
            assert_active_runner_claim_owned,
        )
        from backend.core.use_cases.agent_runner_factory import load_delivery_steps
        from backend.core.use_cases.workflow_definitions import with_workflow_revision

        assert continuation and previous
        fresh = github_client.get_issue(issue.number)
        if (
            config.labels.ready not in fresh.labels
            or config.labels.running in fresh.labels
            or continuation.child.frozen_definition
            != with_workflow_revision(load_delivery_steps("commit"))
            or store.latest_issue_workflow(repo_id, issue.number) != previous
            or interrupted_delivery(store, previous) != continuation
            or publish_stage != PublishStage.NORMAL
        ):
            raise WorkflowOutcomeUnknownError("工单已被接管或交付定义发生变化。")
        issue = _adopt_fresh_issue_snapshot(fresh, issue)
        worktree_path = _find_worktree_path_for_issue(repo_path, issue, config, process_runner)
        lock_path = worktree_claim_lock_path(worktree_path)
        _acquire_blocked_claim_lock(lock_path, issue.number)
        locks.callback(_release_blocked_claim_lock, lock_path)
        expected_branch = resolve_issue_branch(repo_path, issue, worktree_path=worktree_path)
        before_sha = continuation.child.current_commit or ""
        continuation.validate_workspace(commit_request())
        from backend.core.use_cases.agent_runner_factory import create_console_store
        from backend.core.use_cases.workflow_invocations import trace_workflow_run

        with trace_workflow_run(previous, create_console_store()):
            claim()
        if stage_decision.publish_stage != publish_stage:
            raise WorkflowOutcomeUnknownError("恢复时发布档位已变化。")
        admit_claimed_selection(
            PublishStageSelectionRequest(
                publish_stage, issue, config, github_client, stage_selection
            ),
            stage_decision,
            claim_bid.comment_id,
        )
        issue = _adopt_fresh_issue_snapshot(stage_decision.issue, issue)
        continuation.validate_workspace(commit_request())
        pre_verifier_publication = PreVerifierDraftPublicationRequest(
            issue=issue,
            worktree_path=worktree_path,
            config=config,
            github_client=github_client,
            process_runner=process_runner,
            expected_branch=expected_branch,
            publish_stage=publish_stage,
            content_generator=content_generator,
        )
        assert_active_runner_claim_owned()
        store.retry_failed_steps([continuation.entry, continuation.step])

    def implement() -> str:
        nonlocal selected_agent, commit_result
        # 步骤 4: 无可发布的本地 commit → Agent 执行（首跑，或在 checkpoint 上续作）。
        #
        # 失败前把 agent 的在途进度提交成 WIP checkpoint，使其能被下一次 claim 复用、
        # 继续推进；否则体量较大的 PRD 会在每次 claim 从零开始、永远收敛不了。
        try:
            commit_result, selected_agent = _implement_in_owned_worktree(
                selection_issue=selection_issue,
                agent=agent,
                request=commit_request(),
            )
        except VerifierCancelledByHumanError:
            # 人工接管（Issue #278）：verifier 进程树已回收、控制行已落闸，交班
            # 收敛 GitHub 侧事实后**正常返回**——不 checkpoint、不写失败交接、
            # 也不进换 agent 回退：人被接管不是一次可由下一个 agent 修复的失败。
            finalize_verifier_takeover(
                repo_id=repo_id,
                issue=issue,
                config=config,
                github_client=github_client,
                expected_branch=expected_branch,
            )
            _logger.info(
                "Issue #%d: independent verifier taken over by a human; run handed off "
                "to manual review.",
                issue.number,
            )
            return "closed"
        except (
            MaxRetriesExceededError,
            ProviderCapacityError,
            KeyboardInterrupt,
        ) as in_flight_failure_exc:
            # 切换 agent 前、或被 Ctrl-C / SIGINT 优雅打断时,先把在途进度 checkpoint：
            # 让 fallback 链上的下一个 agent、或重新 claim 时能在已提交进度上续作,而不是
            # 从零重来。KeyboardInterrupt 同样 checkpoint 后再抛出,让中断照常退出。
            # best-effort：checkpoint 自身异常不得掩盖原始失败/中断（禁改路径已被
            # checkpoint 内部隔离,不再整块放弃）。
            checkpoint_sha: str | None = None
            try:
                checkpoint_sha = checkpoint_uncommitted_progress(
                    issue,
                    worktree_path,
                    config,
                    process_runner,
                    expected_branch=expected_branch,
                )
            except Exception as checkpoint_exc:  # noqa: BLE001 - 不能掩盖原始失败
                _logger.warning(
                    "Failed to checkpoint in-progress work for Issue #%d: %s",
                    issue.number,
                    checkpoint_exc,
                )
            else:
                if checkpoint_sha is not None:
                    _logger.info(
                        "Checkpointed in-progress work for Issue #%d at %s "
                        "for the next claim to continue.",
                        issue.number,
                        checkpoint_sha,
                    )

            # 交接只属于"这一轮没通过验收"，所以显式收窄到 MaxRetriesExceededError：
            # ProviderCapacityError 是限流/容量，不代表本轮工作未通过；KeyboardInterrupt
            # 是用户主动中断，且它根本没有 attempt_results。挂在整个 except 元组上会让
            # 一次 Ctrl-C 发出一条假的失败结论、甚至一个 Draft PR，并因访问
            # attempt_results 抛 AttributeError 把用户的中断变成一条假故障。
            if isinstance(in_flight_failure_exc, MaxRetriesExceededError):
                _record_failure_handoff(
                    issue=issue,
                    worktree_path=worktree_path,
                    config=config,
                    github_client=github_client,
                    process_runner=process_runner,
                    failure_exc=in_flight_failure_exc,
                    checkpoint_sha=checkpoint_sha,
                    expected_branch=expected_branch,
                    content_generator=content_generator,
                )
            raise

        if _skip_publication_for_closed_no_change(issue, commit_result):
            return "closed"

        # 步骤 5: 完成发布流程
        return "passed"

    def publish() -> str:
        return _publish_delivery(
            pre_verifier_publication,
            _VerifiedDelivery(
                selected_agent, commit_result, stage_decision.direct_pr_label, repo_id
            ),
            recovered=False,
        )

    with ExitStack() as locks:
        run_bound_steps(
            "delivery",
            {
                "claim": claim,
                "prepare": prepare,
                "reuse": reuse,
                "existing": existing,
                "implement": implement,
                "publish": publish,
            },
            request=DeliveryTarget(
                issue,
                repo_path,
                repo_id,
                prd_target=prd_target,
                definition=selection.definition if selection else None,
                rework=failed_delivery_for_rework(DeliveryTarget(issue, repo_path, repo_id))
                if previous and previous.state == "failed"
                else None,
                continuation=continuation,
                reconnect=reconnect if continuation else None,
            ),
        )
    return selected_agent


def run_publication_recovery_graph(
    *,
    issue: IssueSummary,
    repo_path: Path,
    config: AppConfig,
    agent: str,
    github_client: IGitHubClient,
    process_runner: IProcessRunner,
    content_generator: IContentGenerator | None = None,
    publish_stage: PublishStage = PublishStage.NORMAL,
    stage_selection: PublishStageSelection | None = None,
    cleanup_only: bool = False,
    on_claimed: Callable[[], None] | None = None,
    repo_id: str | None = None,
    **kwargs: object,
) -> None:
    """恢复 running Issue 的发布流程。

    用于 runner 重启后发现 running Issue 已有本地 commit 的情况。
    通过复用已有 commit 来完成发布，无需重新运行 Agent。

    Args:
        issue: Issue 对象
        repo_path: 仓库根目录
        config: 应用配置
        agent: Agent 覆盖
        github_client: GitHub 客户端
        process_runner: 进程运行器
        content_generator: 可选的 AI 内容生成器
        publish_stage: 发布档位：FAST / DIRECT 跳过发布前的最终 RV / verifier 复核；
            PRD_AUTO_MERGE 仍重跑 RV，只跳过 verifier。
        on_claimed: 恢复图成功取得执行权后登记本次执行。
        cleanup_only: 仅补既有 PR 交接；关联失效时拒绝转成普通发布。
        repo_id: 稳定仓库标识（Issue #278），透传给恢复发布路径做 verdict
            发布守卫与 PR 后监督的人工接管闸门检查。
    """
    selected_agent = choose_agent(issue, config, agent)

    # 定位 worktree 并确认分支
    worktree_path = _find_worktree_path_for_issue(repo_path, issue, config, process_runner)
    expected_branch = resolve_issue_branch(repo_path, issue, worktree_path=worktree_path)

    # 原子锁：恢复路径会对 worktree 做 rebase 治愈与发布等写操作，必须与其他
    # runner（含 blocked 恢复）在同一 worktree 上互斥，否则并发 git 操作会互相
    # 破坏一个本就脆弱的 mid-rebase 工作区。锁被活进程持有时抛
    # BlockedWorktreeClaimedError，由 run_once 调度循环记日志后跳过。
    lock_path = worktree_claim_lock_path(worktree_path)
    _acquire_blocked_claim_lock(lock_path, issue.number)
    try:
        stage_decision = None
        commit_result = None

        def claim() -> str:
            nonlocal stage_decision, issue, publish_stage
            _ensure_worktree_branch(worktree_path, expected_branch, issue, config, process_runner)

            # 共享恢复选择先交接已发布轮次，再对新工作应用 fresh 准入。
            target = DeliveryTarget(issue, worktree_path, repo_id, expected_branch)
            stage_decision = _claim_recovery(
                PublishStageSelectionRequest(
                    publish_stage, issue, config, github_client, stage_selection
                ),
                target,
                process_runner,
                agent=selected_agent,
                cleanup_only=cleanup_only,
            )
            if on_claimed is not None:
                on_claimed()
            if stage_decision is None:
                return "closed"
            issue = _adopt_fresh_issue_snapshot(stage_decision.issue, issue)
            publish_stage = stage_decision.publish_stage
            return "passed"

        def reuse() -> str:
            nonlocal commit_result
            local_commit_reuse_request = LocalCommitReuseRequest(
                issue,
                worktree_path,
                config,
                process_runner,
                publish_stage,
                repo_id or repo_path.name,
                getattr(github_client, "recovery_store", None),
            )
            # 检查是否有可复用的本地 commit
            if publish_stage is PublishStage.DIRECT:
                commit_result = _reuse_local_commit(local_commit_reuse_request)
            else:
                commit_result = _reuse_existing_local_commit(
                    issue,
                    worktree_path,
                    config,
                    process_runner,
                    local_commit_reuse_request.repo_id,
                    local_commit_reuse_request.recovery_store,
                )
            if commit_result is None:
                raise RuntimeError(
                    f"Issue #{issue.number} has no clean local commit ready for publication."
                )

            # 完成发布流程（恢复路径）
            return "passed"

        def publish() -> str:
            return _publish_delivery(
                PreVerifierDraftPublicationRequest(
                    issue,
                    worktree_path,
                    config,
                    github_client,
                    process_runner,
                    expected_branch,
                    publish_stage,
                    content_generator,
                ),
                _VerifiedDelivery(
                    selected_agent, commit_result, stage_decision.direct_pr_label, repo_id
                ),
                recovered=True,
            )

        run_bound_steps(
            "recovery",
            {"claim": claim, "reuse": reuse, "publish": publish},
            request=DeliveryTarget(issue, worktree_path, repo_id, expected_branch),
        )

    finally:
        _release_blocked_claim_lock(lock_path)
