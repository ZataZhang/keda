"""发布恢复用例：用于恢复此前失败的发布（publish）流程。

当 Agent 已经在本地 worktree 完成提交（commit），但后续的推送（push）或
建 PR 环节失败时，本模块负责在不重新运行 Agent、不重新提交、不改动工作树
内容的前提下，安全地把已有提交推送到远端并创建/复用草稿 PR，从而完成发布。
"""

from __future__ import annotations

import logging
import re
from pathlib import Path

from backend.core.shared.models.agent_labels import is_human_controlled
from backend.core.shared.interfaces.agent_runner import (
    IContentGenerator,
    IGitHubClient,
    IProcessRunner,
)
from backend.core.shared.models.publish_stage import PublishStage
from backend.core.use_cases.agent_runner_claim_lease import ClaimLeaseLost
from backend.core.use_cases.agent_runner_local_commit_reuse import (
    _count_local_commits_since_base,
    unfinished_commit,
)
from backend.core.use_cases.coordination_heartbeat import active_coordination_heartbeat
from backend.core.shared.models.agent_runner import (
    AppConfig,
    IssueSummary,
    PublishFailureCategory,
    PublishRecoveryRequest,
    PublishRecoveryResult,
)
from backend.core.use_cases.agent_runner_failure import (
    build_publish_failure_comment_body,
)
from backend.core.use_cases.agent_runner_publish import PushChangesError, push_changes
from backend.core.use_cases.agent_runner_validation import (
    publish_validation_evidence_best_effort,
)
from backend.core.use_cases.worktree_path_output import parse_worktree_path_stdout
from backend.core.use_cases.issue_workspace import resolve_issue_branch, validate_issue_workspace

_logger = logging.getLogger(__name__)

__all__ = [
    "PublishRecoveryError",
    "resolve_existing_worktree",
    "validate_worktree_clean",
    "validate_branch_safety",
    "recover_publish_issue",
    "build_recovery_success_comment",
]


class PublishRecoveryError(RuntimeError):
    """发布恢复流程的基础异常类型。

    当恢复流程因任意安全校验失败或外部命令出错而无法继续时抛出，
    上层调用方可统一捕获该异常类型来处理恢复失败。
    """

    def __init__(
        self,
        message: str,
        *,
        worktree_path: Path | None = None,
        failure_category: str = "unknown",
    ) -> None:
        """记录发布恢复失败及其分类。

        Args:
            message: 失败描述。
            worktree_path: 恢复所针对的 worktree 路径。
            failure_category: 失败分类，默认 ``unknown``。
        """
        super().__init__(message)
        self.worktree_path = worktree_path
        self.failure_category = failure_category


def resolve_existing_worktree(
    repo_path: Path,
    issue_number: int | IssueSummary,
    config: AppConfig,
    process_runner: IProcessRunner,
) -> Path:
    """解析已存在的 Issue 工作树（worktree）路径，且不会创建新的工作树。

    恢复流程依赖一个已经存在、且包含本地提交的工作树，因此这里只做“解析 +
    校验存在性”，绝不在缺失时新建，以免覆盖或干扰用户已有的工作进度。

    Args:
        repo_path (Path): 主仓库路径。
        issue_number (int | IssueSummary): 带完整远端身份的任务；整数仅兼容旧离线调用。
        config (AppConfig): 应用配置。
        process_runner (IProcessRunner): 用于执行命令的进程执行器。

    Returns:
        Path: 解析后的工作树绝对路径。

    Raises:
        PublishRecoveryError: 当工作树路径无法解析、不存在，或不是合法的
            git 工作树时抛出。
    """
    from backend.core.use_cases.run_agent_once import format_command

    issue = None if isinstance(issue_number, int) else issue_number
    target_number = issue_number if isinstance(issue_number, int) else issue_number.number

    # 通过配置中的 path_command 模板（注入 issue_number）计算工作树路径，
    # 复用与正常发布流程相同的路径推导逻辑，保证两条路径一致。
    path_result = process_runner.run(
        format_command(
            config.worktree.path_command,
            issue_number=target_number,
            issue_branch=resolve_issue_branch(repo_path, issue) if issue else None,
        ),
        cwd=repo_path,
    )
    try:
        worktree_path = parse_worktree_path_stdout(path_result.stdout).resolve()
    except ValueError as exc:
        raise PublishRecoveryError(
            f"Could not resolve Issue worktree: path_command produced no usable output ({exc})."
        ) from exc

    if not worktree_path.exists():
        raise PublishRecoveryError(
            f"Issue worktree does not exist: {worktree_path}. "
            f"Recovery requires an existing worktree with a local commit."
        )

    # 路径存在并不代表它就是有效的 git 工作树，需再用 git rev-parse 确认，
    # 防止误把普通目录当作工作树继续后续的 git 操作。check=False 以便手动判错。
    git_dir_result = process_runner.run(
        ["git", "rev-parse", "--git-dir"],
        cwd=worktree_path,
        check=False,
    )
    if git_dir_result.return_code != 0:
        raise PublishRecoveryError(f"Path is not a valid git worktree: {worktree_path}")

    if issue is not None:
        validate_issue_workspace(worktree_path, issue)
    return worktree_path


def validate_worktree_clean(
    worktree_path: Path,
    process_runner: IProcessRunner,
) -> None:
    """校验工作树没有未提交的改动（保持干净状态）。

    恢复流程的契约是“只发布已有提交、不产生新提交”。若工作树存在未提交改动，
    说明状态不符合预期（可能 Agent 仍在运行或用户手动改动），此时贸然推送可能
    遗漏或混入未提交内容，因此必须拒绝。

    Args:
        worktree_path (Path): 工作树路径。
        process_runner (IProcessRunner): 用于执行命令的进程执行器。

    Raises:
        PublishRecoveryError: 当工作树存在未提交改动时抛出。
    """
    # --porcelain 输出稳定且易于机器解析：非空即代表存在未暂存/未提交改动。
    status_result = process_runner.run(
        ["git", "status", "--porcelain"],
        cwd=worktree_path,
    )
    if status_result.stdout.strip():
        raise PublishRecoveryError(
            f"Worktree has uncommitted changes. "
            f"Recovery requires a clean worktree with an existing commit. "
            f"Path: {worktree_path}"
        )


def validate_branch_safety(
    *,
    worktree_path: Path,
    issue_number: int,
    config: AppConfig,
    process_runner: IProcessRunner,
    expected_branch: str | None = None,
) -> str:
    """校验发布恢复时的分支安全性，确认当前分支可以安全推送。

    该函数是恢复流程的关键“护栏”，依次拦截三类危险场景：游离 HEAD、误用基线
    分支、以及分支与目标 Issue 不匹配，避免把提交推送到错误的分支上。

    Args:
        worktree_path (Path): 工作树路径。
        issue_number (int): GitHub Issue 编号。
        config (AppConfig): 应用配置。
        process_runner (IProcessRunner): 用于执行命令的进程执行器。
        expected_branch (str | None): 调用方显式指定的期望分支名；若提供，则当前
            分支必须与之完全一致。

    Returns:
        str: 校验通过后的当前分支名。

    Raises:
        PublishRecoveryError: 当处于游离 HEAD、当前为基线分支，或分支与期望/
            Issue 编号不匹配时抛出。
    """
    branch_result = process_runner.run(
        ["git", "branch", "--show-current"],
        cwd=worktree_path,
    )
    current_branch = branch_result.stdout.strip()

    # 游离 HEAD（detached HEAD）下没有可推送的分支名，无法安全发布。
    if not current_branch:
        raise PublishRecoveryError(
            "Cannot recover from detached HEAD state. Checkout a valid branch first."
        )

    # 严禁从基线分支（如 main）直接发布，否则会把 Issue 提交污染主干。
    if current_branch == config.git.base_branch:
        raise PublishRecoveryError(
            f"Refusing to publish from base branch '{config.git.base_branch}'. "
            f"Switch to the issue branch and retry."
        )

    # 若调用方显式指定了期望分支，则采用“精确匹配”这一最严格的确认方式，
    # 通过后直接返回，跳过下面基于命名约定的启发式校验。
    if expected_branch is not None:
        if current_branch != expected_branch:
            raise PublishRecoveryError(
                f"Current branch '{current_branch}' does not match "
                f"expected branch '{expected_branch}'. "
                f"Use --branch to confirm the current branch."
            )
        return current_branch

    # 未显式指定分支时，退而用命名约定做启发式校验：分支名应包含对应的 Issue
    # 编号作为完整 token 或路径 segment，避免 issue-421 被错误匹配到 Issue #42。
    issue_number_token = str(issue_number)
    branch_segments = re.split(r"[-_/]+", current_branch)
    branch_matches_issue = any(segment == issue_number_token for segment in branch_segments)

    if not branch_matches_issue:
        raise PublishRecoveryError(
            f"Branch '{current_branch}' does not appear to reference "
            f"Issue #{issue_number}. "
            f"Use --branch to explicitly confirm the current branch."
        )

    return current_branch


def _build_recovery_failure_comment(
    *,
    issue_number: int,
    failure_category: str,
    worktree_path: Path | None,
    exc: BaseException,
) -> str:
    """构建发布恢复失败后写入 Issue 的评论正文。"""
    return build_publish_failure_comment_body(
        header="## Agent Runner Publish Recovery Failed",
        intro="The publish recovery command failed.",
        action_intro="To retry publishing without re-running the agent:",
        issue_number=issue_number,
        failure_category=failure_category,
        worktree_path=worktree_path,
        exc=exc,
    )


def _create_recovery_draft_pr(
    *,
    issue_number: int,
    branch: str,
    recovered_issue: IssueSummary | None,
    worktree_path: Path,
    config: AppConfig,
    github_client: IGitHubClient,
    process_runner: IProcessRunner,
    content_generator: IContentGenerator | None,
    publish_stage: PublishStage,
) -> str:
    """为恢复流程创建 Draft PR，失败时评论 Issue 并抛出 ``PublishRecoveryError``。

    复用正常发布用例 :func:`create_draft_pr`，使恢复正文保留契约锚点与验证清单。
    入口已要求 fresh Issue 可读，标签 DIRECT 通过持久检查点传入档位。保留内部
    无元数据兜底分支供旧调用兼容，但公开恢复入口不会在 fresh 读取失败时调用它。

    Args:
        issue_number (int): GitHub Issue 编号。
        branch (str): 已推送的分支名（用于失败评论）。
        recovered_issue (IssueSummary | None): 已加载的 Issue；为 ``None`` 时走
            确定性兜底。
        worktree_path (Path): 工作树路径。
        config (AppConfig): 应用配置（含 ``generated_content`` 设置）。
        github_client (IGitHubClient): GitHub API 客户端。
        process_runner (IProcessRunner): 进程执行器。
        content_generator (IContentGenerator | None): 内容生成器；``None`` 时正常
            发布用例会退回其配置的 template / fallback 正文。
        publish_stage: 已按当前 Issue 标签解析的发布档位。

    Returns:
        str: 新建 PR 的 URL。

    Raises:
        PublishRecoveryError: 当 PR 创建失败时抛出（此前已写入失败评论）。
    """
    try:
        if recovered_issue is not None:
            from backend.core.use_cases.agent_runner_publish import create_draft_pr

            _, pr_url = create_draft_pr(
                issue=recovered_issue,
                worktree_path=worktree_path,
                config=config,
                github_client=github_client,
                process_runner=process_runner,
                content_generator=content_generator,
                publish_stage=publish_stage,
            )
            return pr_url

        # Issue 元数据不可得：没有正文/标题上下文可供生成，退回极简正文，
        # 保证发布仍能完成并带上 Closes 锚点。
        return github_client.create_draft_pr(
            title=f"[Agent] Issue #{issue_number}",
            body=f"Closes #{issue_number}\n\nRecovered by issue-agent-runner.\n",
            base_branch=config.git.base_branch,
            cwd=worktree_path,
            issue_number=issue_number,
        )
    except ClaimLeaseLost:
        raise
    except Exception as create_exc:  # noqa: BLE001
        exc = PublishRecoveryError(
            f"Failed to create draft PR for branch '{branch}': {create_exc}",
            worktree_path=worktree_path,
            failure_category=PublishFailureCategory.PR_CREATE.value,
        )
        github_client.comment_issue(
            issue_number,
            _build_recovery_failure_comment(
                issue_number=issue_number,
                failure_category=PublishFailureCategory.PR_CREATE.value,
                worktree_path=worktree_path,
                exc=exc,
            ),
        )
        raise exc


def _recover_publish_issue_owned(
    *,
    request: PublishRecoveryRequest,
    repo_path: Path,
    config: AppConfig,
    github_client: IGitHubClient,
    process_runner: IProcessRunner,
    content_generator: IContentGenerator | None = None,
    repo_id: str | None = None,
) -> PublishRecoveryResult:
    """恢复某个 Issue 此前失败的发布（publish）操作。

    本函数为“已存在本地提交”的任务安全地续做发布，整个过程不会运行 Agent、
    不会创建提交、也不会改动工作树内容；它只做校验、推送已有提交并创建/复用 PR。
    当 post-PR supervisor 启用时，恢复后的 PR 会先进入 ``agent/supervising``，
    运行现有 supervisor repair loop，只有 supervisor approve 后才进入
    ``agent/automated-review-passed``。当 supervisor 禁用时，保留直接进入 ``agent/automated-review-passed`` 的 fallback。

    fresh Issue 读取失败时不推送、不创建 PR。NORMAL 保留既有发布与监督流程；标签
    DIRECT 先取得认领归属并持久化选择，认领会切换 workflow 标签，但直发标签只有
    同轮 PR 成功后才消费。候选/PR 关联、标签消费与 workflow 交接分步恢复，失败不
    宣称完整成功。已关联的成功 PR 优先只补交接，当前正文新增 PRD/依赖不阻塞这段
    清理；新的 DIRECT 工作仍检查 fresh 正文准入与依赖。DIRECT 跳过 inline supervisor，
    原 supervising workflow 与后台 review 行为保持。

    Args:
        request (PublishRecoveryRequest): 恢复请求，含 Issue 编号与可选分支。
        repo_path (Path): 主仓库路径。
        config (AppConfig): 应用配置。
        github_client (IGitHubClient): 用于 GitHub API 操作的客户端。
        process_runner (IProcessRunner): 用于执行 Git 命令的进程执行器。
        content_generator (IContentGenerator | None): 可选的内容生成器。新建 PR 时
            交给正常发布用例生成正文（LLM 正文 + contract anchors + checklist）；
            为 ``None`` 时退回配置的 template / fallback 正文。
        repo_id (str | None): 稳定仓库标识（Issue #278），透传给 PR 后监督循环
            做人工接管闸门（``autopilot_hold``）检查；``None`` 时闸门按 Issue
            编号兜底并 fail closed（读不到状态一律按有闸门处理）。

    Returns:
        PublishRecoveryResult: 包含分支名、HEAD SHA、PR 链接及是否复用 PR 的结果。

    Raises:
        PublishRecoveryError: 当任一安全校验失败或推送失败，导致无法安全恢复时抛出。
    """
    from backend.core.use_cases.agent_runner_git import has_changes
    from backend.core.use_cases.agent_runner_supervisor import (
        start_published_pr_supervision,
    )
    from backend.core.use_cases.run_agent_once import (
        get_head_sha,
        list_git_remotes,
    )

    issue_number = request.issue_number

    # 第一步：解析已存在的工作树（不创建）。
    worktree_path = resolve_existing_worktree(
        repo_path, github_client.get_issue(issue_number), config, process_runner
    )

    # 第二步：确认工作树干净，保证只发布已有提交。
    validate_worktree_clean(worktree_path, process_runner)

    # 第三步：分支安全护栏，拒绝游离 HEAD / 基线分支 / 不匹配分支。
    branch = validate_branch_safety(
        worktree_path=worktree_path,
        issue_number=issue_number,
        config=config,
        process_runner=process_runner,
        expected_branch=request.expected_branch,
    )

    # 在任何推送/远端操作之前先记录 HEAD SHA，作为本次发布提交的稳定标识，
    # 后续用于评论与返回结果。
    head_sha = get_head_sha(worktree_path, process_runner)

    from backend.core.use_cases.agent_runner_claim_arbitration import arbitrate_first_claim
    from backend.core.use_cases.agent_runner_direct_pr_label import (
        resolve_publish_stage,
        ensure_direct_pr_admission,
        ensure_prd_auto_merge_admission,
        ensure_direct_pr_dependencies_ready,
        consume_label_after_publication,
        DirectPrLabelPublicationRequest,
    )
    from backend.core.use_cases.agent_runner_direct_pr_round import (
        DirectPrPublicationCandidate,
        save_direct_pr_selection,
        prepare_direct_pr_publication,
        complete_direct_pr_round,
    )
    from backend.core.use_cases.agent_runner_issue_handlers import _resume_direct_pr_handoff
    from backend.core.use_cases.agent_runner_publish import validate_safe_changes
    from backend.core.use_cases.agent_runner_workflow import transition_issue_workflow_state

    try:
        recovered_issue = github_client.get_issue(issue_number)
        stage_decision = resolve_publish_stage(
            requested_stage=PublishStage.NORMAL,
            issue=recovered_issue,
            config=config,
            github_client=github_client,
        )
        recovered_issue = stage_decision.issue
        if stage_decision.publish_stage is PublishStage.DIRECT:
            claim_bid = arbitrate_first_claim(
                issue_number=issue_number,
                github_client=github_client,
                config=config,
                selected_agent=config.runner.default_agent,
            )
            stage_decision = resolve_publish_stage(
                requested_stage=PublishStage.NORMAL,
                issue=recovered_issue,
                config=config,
                github_client=github_client,
            )
            recovered_issue = stage_decision.issue
            if _resume_direct_pr_handoff(
                github_client,
                stage_decision,
                DirectPrPublicationCandidate(branch, head_sha),
                config,
            ):
                pr_context = github_client.get_pull_request_context(branch)
                if pr_context is None:
                    raise RuntimeError("Confirmed Direct PR context disappeared after cleanup.")
                return PublishRecoveryResult(
                    issue_number=issue_number,
                    branch=branch,
                    head_sha=head_sha,
                    pr_url=pr_context.pr_url,
                    pr_reused=True,
                    supervisor_action="direct_pr_cleanup",
                )
            ensure_direct_pr_admission(decision=stage_decision)
            ensure_direct_pr_dependencies_ready(stage_decision, config, github_client)
            if stage_decision.direct_pr_label is not None:
                save_direct_pr_selection(
                    github_client,
                    recovered_issue,
                    stage_decision.direct_pr_label,
                    claim_comment_id=claim_bid.comment_id,
                )
        else:
            ensure_prd_auto_merge_admission(decision=stage_decision)
        validate_safe_changes(worktree_path, config, process_runner)
    except Exception as policy_exc:
        raise PublishRecoveryError(
            f"Publish recovery admission or Direct PR handoff failed: {policy_exc}",
            worktree_path=worktree_path,
        ) from policy_exc

    # 推送前校验配置的远端是否真实存在，提前给出可读的报错与可用远端列表，
    # 避免 git push 因远端不存在而产生晦涩的失败信息。
    remote_names = list_git_remotes(worktree_path, process_runner)
    configured_remote = config.git.remote
    if configured_remote not in remote_names:
        available_text = ", ".join(remote_names) if remote_names else "(none)"
        raise PublishRecoveryError(
            f"Configured git remote '{configured_remote}' does not exist. "
            f"Available remotes: {available_text}. "
            f"Update [agent_runner.git].remote in config.toml.",
            worktree_path=worktree_path,
            failure_category=PublishFailureCategory.PUSH.value,
        )

    # 恢复没有本轮提交前的 SHA。仅落后于基线的分支也会有不同的 HEAD。
    if _count_local_commits_since_base(worktree_path, config, process_runner) <= 0:
        raise PublishRecoveryError(
            f"Cannot confirm any commits ahead of {configured_remote}/{config.git.base_branch}. "
            "Check the base ref and Issue delivery requirements before publishing.",
            worktree_path=worktree_path,
        )

    pending = unfinished_commit(recovered_issue, worktree_path, process_runner)
    if pending is not None:
        raise PublishRecoveryError(
            f"Cannot publish a {pending.value}. Resume implementation for Issue #{issue_number}.",
            worktree_path=worktree_path,
        )

    # 第四步：将分支推送到配置的远端（-u 建立上游跟踪）。
    _logger.info(
        "Pushing branch '%s' to remote '%s' for Issue #%d",
        branch,
        configured_remote,
        issue_number,
    )
    heartbeat = active_coordination_heartbeat()
    if heartbeat is not None:
        heartbeat.assert_claim_owned(github_client=github_client, issue_number=issue_number)
    try:
        push_changes(
            issue=recovered_issue,
            worktree_path=worktree_path,
            config=config,
            process_runner=process_runner,
            github_client=github_client,
            expected_branch=branch,
        )
    except PushChangesError as push_error:
        exc = PublishRecoveryError(
            f"Failed to push branch '{branch}' to remote '{configured_remote}'. {push_error}",
            worktree_path=worktree_path,
            failure_category=PublishFailureCategory.PUSH.value,
        )
        github_client.comment_issue(
            issue_number,
            _build_recovery_failure_comment(
                issue_number=issue_number,
                failure_category=PublishFailureCategory.PUSH.value,
                worktree_path=worktree_path,
                exc=exc,
            ),
        )
        raise exc

    if stage_decision.publish_stage is PublishStage.DIRECT:
        prepare_direct_pr_publication(
            github_client, recovered_issue, DirectPrPublicationCandidate(branch, head_sha)
        )

    # 第五步：查找该分支是否已有处于 open 状态的 PR。恢复场景下 PR 可能在上次
    # 失败前已创建，复用可避免产生重复 PR。
    try:
        existing_pr_url = github_client.find_open_pr_by_head(branch)
    except Exception as lookup_exc:  # noqa: BLE001
        exc = PublishRecoveryError(
            f"Failed to look up open PR for branch '{branch}': {lookup_exc}",
            worktree_path=worktree_path,
            failure_category=PublishFailureCategory.PR_LOOKUP.value,
        )
        github_client.comment_issue(
            issue_number,
            _build_recovery_failure_comment(
                issue_number=issue_number,
                failure_category=PublishFailureCategory.PR_LOOKUP.value,
                worktree_path=worktree_path,
                exc=exc,
            ),
        )
        raise exc

    pr_reused = existing_pr_url is not None

    if existing_pr_url:
        pr_url = existing_pr_url
        _logger.info(
            "Reusing existing PR for Issue #%d: %s",
            issue_number,
            pr_url,
        )
    else:
        # 不存在可复用 PR 时创建草稿 PR；正文构建复用正常发布用例，避免恢复路径
        # 产出只有 "Recovered by issue-agent-runner." 的极简正文（见 helper）。
        _logger.info("Creating draft PR for Issue #%d", issue_number)
        pr_url = _create_recovery_draft_pr(
            issue_number=issue_number,
            branch=branch,
            recovered_issue=recovered_issue,
            worktree_path=worktree_path,
            config=config,
            github_client=github_client,
            process_runner=process_runner,
            content_generator=content_generator,
            publish_stage=stage_decision.publish_stage,
        )

    # 第 5.5 步：上传验证证据并发 PR 证据评论（要求验证且证据存在时）。
    # best-effort：见 publish_validation_evidence_best_effort docstring。
    if recovered_issue is not None:
        publish_validation_evidence_best_effort(
            issue=recovered_issue,
            worktree_path=worktree_path,
            config=config,
            github_client=github_client,
            process_runner=process_runner,
            pr_url=pr_url,
            head_sha=head_sha,
        )

    consume_label_after_publication(
        DirectPrLabelPublicationRequest(
            github_client=github_client,
            issue_number=issue_number,
            direct_pr_label=stage_decision.direct_pr_label,
            candidate=DirectPrPublicationCandidate(branch=branch, head=head_sha),
            pr_url=pr_url,
        )
    )

    # 第六步：推送与 PR 均成功后，写入恢复成功评论。
    success_comment = build_recovery_success_comment(
        branch=branch,
        head_sha=head_sha,
        pr_url=pr_url,
        pr_reused=pr_reused,
    )
    try:
        github_client.comment_issue(issue_number, success_comment)
    except Exception as comment_exc:  # noqa: BLE001
        exc = PublishRecoveryError(
            f"Failed to post recovery success comment: {comment_exc}",
            worktree_path=worktree_path,
            failure_category=PublishFailureCategory.COMMENT_UPDATE.value,
        )
        raise exc

    # 第七步：DIRECT 直接进入 review；其他档位按 supervisor 配置决定标签流转。
    supervisor_action: str | None = None
    if stage_decision.publish_stage is PublishStage.DIRECT:
        transition_issue_workflow_state(github_client, issue_number, config, config.labels.review)
        complete_direct_pr_round(github_client, recovered_issue)
        supervisor_action = "direct_pr_supervisor_skipped"
    elif config.post_pr_supervisor.enabled:
        # 成功恢复后先进入 supervising，运行 supervisor。
        try:
            github_client.edit_issue_labels(
                issue_number,
                add=[config.labels.supervising],
                remove=[
                    config.labels.failed,
                    config.labels.running,
                    config.labels.ready,
                    config.labels.review,
                ],
            )
        except Exception as label_exc:  # noqa: BLE001
            exc = PublishRecoveryError(
                f"Failed to update labels to supervising: {label_exc}",
                worktree_path=worktree_path,
                failure_category=PublishFailureCategory.LABEL_UPDATE.value,
            )
            raise exc

        # 获取 Issue context 和 PR context 以运行 supervisor。
        try:
            issue = github_client.get_issue(issue_number)
        except Exception as get_issue_exc:  # noqa: BLE001
            exc = PublishRecoveryError(
                f"Failed to fetch Issue #{issue_number} for supervisor: {get_issue_exc}",
                worktree_path=worktree_path,
                failure_category=PublishFailureCategory.UNKNOWN.value,
            )
            raise exc

        pr_context = github_client.get_pull_request_context(branch)
        if pr_context is None:
            _logger.warning(
                "Deferring post-PR supervisor for Issue #%d branch %s: "
                "complete PR context is unavailable.",
                issue_number,
                branch,
            )
            supervisor_action = "deferred_pr_context_unavailable"
        else:
            supervisor_config = config.post_pr_supervisor
            supervisor_agent = (
                config.runner.default_agent
                if supervisor_config.supervisor_agent == "auto"
                else supervisor_config.supervisor_agent
            )
            # ``runner.default_agent`` 本身也可能是 "auto"；与 choose_agent 的
            # 最终兜底保持一致（auto -> claude），避免把 "auto" 当成真实 agent 名。
            if supervisor_agent == "auto":
                supervisor_agent = "claude"
            # 在运行 supervisor 前再次确认工作树干净（只读 supervisor 的契约）。
            if has_changes(worktree_path, process_runner):
                dirty_exc = PublishRecoveryError(
                    "Worktree has uncommitted changes before supervisor cycle. "
                    "Recovery requires a clean worktree.",
                    worktree_path=worktree_path,
                    failure_category=PublishFailureCategory.UNKNOWN.value,
                )
                github_client.comment_issue(
                    issue_number,
                    _build_recovery_failure_comment(
                        issue_number=issue_number,
                        failure_category=PublishFailureCategory.UNKNOWN.value,
                        worktree_path=worktree_path,
                        exc=dirty_exc,
                    ),
                )
                raise dirty_exc

            start_published_pr_supervision(
                issue=issue,
                worktree_path=worktree_path,
                config=config,
                github_client=github_client,
                process_runner=process_runner,
                pr_context=pr_context,
                supervisor_agent=supervisor_agent,
                # 发布恢复路径不知道本次实现者是哪个 agent（Issue 此刻可能已经换了
                # 几轮 agent），因此显式留空：`repair_agent = "executor"` 会按 Issue
                # 标签回落，并在日志里写明来源（PRD D-03）。
                executor_agent=None,
                repo_id=repo_id,
            )
            supervisor_action = "supervisor_completed"
    else:
        # Supervisor 禁用时直接进入 review（fallback）。
        try:
            transition_issue_workflow_state(
                github_client,
                issue_number,
                config,
                config.labels.review,
            )
        except Exception as label_exc:  # noqa: BLE001
            exc = PublishRecoveryError(
                f"Failed to update labels to review: {label_exc}",
                worktree_path=worktree_path,
                failure_category=PublishFailureCategory.LABEL_UPDATE.value,
            )
            raise exc
        supervisor_action = "supervisor_disabled_fallback"

    _logger.info(
        "Publish recovery complete for Issue #%d: branch=%s, pr=%s, reused=%s, "
        "supervisor_action=%s",
        issue_number,
        branch,
        pr_url,
        pr_reused,
        supervisor_action,
    )

    return PublishRecoveryResult(
        issue_number=issue_number,
        branch=branch,
        head_sha=head_sha,
        pr_url=pr_url,
        pr_reused=pr_reused,
        supervisor_action=supervisor_action,
    )


def build_recovery_success_comment(
    *,
    branch: str,
    head_sha: str,
    pr_url: str,
    pr_reused: bool,
) -> str:
    """构建发布恢复成功后写入 Issue 的评论正文。

    评论包含 ``kc:event`` marker，工作流监督节点可通过该 marker 解析出
    PR branch 上下文。

    Args:
        branch (str): 已推送的分支名。
        head_sha (str): 提交的 HEAD SHA。
        pr_url (str): PR 链接（新建或复用）。
        pr_reused (bool): 是否复用了已存在的 PR。

    Returns:
        str: Markdown 格式的评论正文。
    """
    from backend.core.use_cases.agent_runner_events import format_event_marker

    marker = format_event_marker(
        phase="publish_recovered",
        cycle=1,
        head_sha=head_sha,
        pr_branch=branch,
    )
    # 复用与新建在文案上区分开，方便人工在 Issue 中快速识别 PR 来源。
    reuse_status = "reused" if pr_reused else "created"
    return "\n".join(
        [
            marker,
            "",
            "## Agent Runner Publish Recovered",
            "",
            f"- Branch: `{branch}`",
            f"- HEAD SHA: `{head_sha}`",
            f"- Draft PR ({reuse_status}): {pr_url}",
        ]
    )


def recover_publish_issue(
    *,
    request: PublishRecoveryRequest,
    repo_path: Path,
    config: AppConfig,
    github_client: IGitHubClient,
    process_runner: IProcessRunner,
    content_generator: IContentGenerator | None = None,
    repo_id: str | None = None,
) -> PublishRecoveryResult:
    """持有本机监督锁及现有工作树锁时恢复发布。

    Args:
        request: 恢复目标与可选分支。
        repo_path: 主仓库路径。
        config: 应用配置。
        github_client: GitHub 端口。
        process_runner: 进程执行器。
        content_generator: 可选内容生成器。
        repo_id: 稳定仓库标识（Issue #278），用于 PR 后监督的人工接管闸门。

    Returns:
        发布结果，保留原 NORMAL 恢复与监督行为。

    Raises:
        PublishRecoveryError: 发布或交接失败。
        RuntimeError: 本机监督权或工作树已被其他执行者持有。
    """
    from backend.core.use_cases.agent_runner_blocked_claim import (
        _acquire_blocked_claim_lock,
        _release_blocked_claim_lock,
        worktree_claim_lock_path,
    )

    with github_client.issue_supervision_lock(request.issue_number) as owns_supervision:
        if not owns_supervision:
            raise RuntimeError(f"Issue #{request.issue_number} already has a local supervisor.")
        try:
            recovery_issue = github_client.get_issue(request.issue_number)
        except Exception as exc:  # noqa: BLE001 - 保持发布恢复入口的统一失败类型。
            raise PublishRecoveryError(
                f"Could not read Issue #{request.issue_number}: {exc}"
            ) from exc
        from backend.core.shared.models.agent_runner import RepositoryRunContext
        from backend.core.use_cases.agent_runner_issue_control import autopilot_hold_blocks
        from backend.core.use_cases.agent_runner_workflow import (
            workflow_state_labels,
            LEGACY_REVIEW_LABEL,
        )
        from backend.core.use_cases.issue_recovery import IssueRecovery
        from backend.core.use_cases.agent_runner_factory import create_workflow_run_store

        if is_human_controlled(recovery_issue.labels):
            raise PublishRecoveryError("Issue 已由人工接管，请先交还 Keda。")
        labels = set(recovery_issue.labels).intersection(workflow_state_labels(config))
        if request.supervision_run_id and labels != {config.labels.supervising}:
            raise PublishRecoveryError("监督状态已变化，已取消自动恢复。")
        reviewed = labels in ({config.labels.review}, {LEGACY_REVIEW_LABEL})
        if recovery_issue.state.lower() == "closed" or (repo_id and reviewed):
            return PublishRecoveryResult(
                request.issue_number, "", "", "", False, detail="任务已关闭或移交审核，无需恢复。"
            )
        if repo_id and labels in ({config.labels.running}, {config.labels.ready}):
            from backend.core.use_cases.interrupted_validation import (
                is_validation_candidate,
                recover_validation,
            )

            workflow_store = create_workflow_run_store()
            current = workflow_store.latest_issue_workflow(repo_id, request.issue_number)
            if current and is_validation_candidate(workflow_store, current):
                if request.expected_branch and request.expected_branch != resolve_issue_branch(
                    repo_path, recovery_issue
                ):
                    raise PublishRecoveryError("恢复分支与原工单分支不一致。")
                try:
                    return recover_validation(
                        IssueRecovery(
                            RepositoryRunContext(repo_id, repo_id, repo_path, config),
                            github_client,
                            process_runner,
                        ),
                        workflow_store,
                        current,
                        recovery_issue,
                    )
                except Exception as exc:
                    raise PublishRecoveryError(str(exc), failure_category="resume") from exc
        if labels == {config.labels.ready}:
            return PublishRecoveryResult(
                request.issue_number, "", "", "", False, detail="任务已经排队，无需重复恢复。"
            )
        if len(labels) > 1 or config.labels.blocked in labels:
            raise PublishRecoveryError("任务状态冲突或已阻塞，请先核对状态。")
        routed = bool(labels.intersection({config.labels.running, config.labels.supervising}))
        if labels == {config.labels.running}:
            from backend.core.use_cases.agent_runner_direct_pr_round import (
                has_readonly_direct_pr_cleanup,
            )

            if has_readonly_direct_pr_cleanup(github_client, recovery_issue):
                routed = False
        if routed and not repo_id:
            raise PublishRecoveryError("恢复执行需要明确的仓库标识。")
        if repo_id and autopilot_hold_blocks(repo_id=repo_id, issue_number=request.issue_number):
            raise PublishRecoveryError("任务已由人工接管，停止自动恢复。")
        retry_implementation = False
        if repo_id:
            store = create_workflow_run_store()
            from backend.core.use_cases.delivery_continuation import interrupted_delivery

            latest = store.latest_issue_workflow(repo_id, request.issue_number)
            continuation = interrupted_delivery(store, latest) if latest else None
            retry_failed_evidence = bool(
                latest
                and continuation
                and continuation.resumes_evidence
                and labels == {config.labels.failed}
                and latest == store.latest_issue_workflow(repo_id, request.issue_number)
            )
            if any(
                run.issue_number == request.issue_number
                and not (
                    routed
                    and labels == {config.labels.running}
                    and latest == run
                    and continuation is not None
                )
                and not (retry_failed_evidence and latest == run)
                and not (
                    labels == {config.labels.supervising}
                    and latest
                    and latest.workflow_id == "pr-supervision"
                    and (
                        (latest == run and latest.selection_source == "publication_recovery")
                        or (
                            latest.is_supervision_child
                            and latest.state == "needs_reconciliation"
                            and run.run_id
                            in {latest.run_id, latest.trigger_inputs.get("parent_run_id")}
                        )
                    )
                    and run.state == "needs_reconciliation"
                )
                for run in store.list_active_runs(repo_id)
            ):
                raise PublishRecoveryError("已有活动工作流或未核对的外部操作，请先检查原运行。")
            if (
                latest
                and latest.workflow_id == "pr-supervision"
                and config.labels.supervising not in labels
            ):
                if labels != {config.labels.failed} or latest.state != "failed":
                    raise PublishRecoveryError(
                        "原 PR 已进入监督，当前标签不匹配，停止恢复以免再次发布。"
                    )
                # 失败监督只能回到原节点，禁止落入发布或实现重跑。
                routed = True
            if (
                latest
                and labels == {config.labels.failed}
                and latest.workflow_id == "delivery"
                and latest.state in {"failed", "needs_reconciliation"}
            ):
                failed_steps = [
                    step for step in store.list_executions(latest.run_id) if step.state == "failed"
                ]
                retry_implementation = retry_failed_evidence or (
                    latest.selection_source == "builtin_default"
                    and bool(failed_steps)
                    and failed_steps[-1].node_id == "implement"
                )
                if not retry_implementation and not any(
                    step.node_id in {"publish", "existing"} for step in failed_steps
                ):
                    raise PublishRecoveryError("上次交付未进入发布阶段，请核对失败节点。")
                routed = routed or retry_implementation
        worktree_path = resolve_existing_worktree(repo_path, recovery_issue, config, process_runner)
        lock_path = worktree_claim_lock_path(worktree_path)
        _acquire_blocked_claim_lock(lock_path, request.issue_number)
        try:
            if request.expected_plan_id:
                if not repo_id:
                    raise PublishRecoveryError("计划确认需要明确的仓库标识。")
                from backend.core.use_cases.issue_recovery import (
                    RecoveryPlanRuntime,
                    build_recovery_plan,
                )

                fresh_plan = build_recovery_plan(
                    create_workflow_run_store(),
                    repo_id,
                    request.issue_number,
                    RecoveryPlanRuntime(repo_path, process_runner, config, github_client),
                )
                if fresh_plan.get("plan_id") != request.expected_plan_id:
                    raise PublishRecoveryError(
                        "工作树或恢复事实在确认前已变化；请重新诊断后再申请计划。",
                        failure_category="resume",
                    )
            if routed and repo_id:
                recovery = IssueRecovery(
                    RepositoryRunContext(repo_id, repo_id, repo_path, config),
                    github_client,
                    process_runner,
                )
                try:
                    if request.expected_branch:
                        validate_branch_safety(
                            worktree_path=worktree_path,
                            issue_number=request.issue_number,
                            config=config,
                            process_runner=process_runner,
                            expected_branch=request.expected_branch,
                        )
                    if config.labels.running in labels or retry_implementation:
                        return recovery.recover_running(recovery_issue)
                    return recovery.resume_supervision(
                        recovery_issue, worktree_path, request.supervision_run_id
                    )
                except Exception as exc:
                    raise PublishRecoveryError(str(exc), failure_category="resume") from exc
            return _recover_publish_issue_owned(
                request=request,
                repo_path=repo_path,
                config=config,
                github_client=github_client,
                process_runner=process_runner,
                content_generator=content_generator,
                repo_id=repo_id,
            )
        finally:
            from backend.core.use_cases.monitor_issue_refresh import (
                trigger_bound_monitor_issue_refresh,
            )

            trigger_bound_monitor_issue_refresh(github_client, request.issue_number)
            _release_blocked_claim_lock(lock_path)
