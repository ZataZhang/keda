"""Publishing and safety validation for the agent runner."""

from __future__ import annotations

from dataclasses import dataclass, replace
from backend.core.shared.models.runner_recovery_operations import draft_pr_key
from datetime import UTC, datetime
from fnmatch import fnmatch
from pathlib import Path
from urllib.parse import urlparse

from backend.core.shared.interfaces.agent_runner import (
    GitHubApiPermissionError,
    GitHubApiRateLimitError,
    GitHubApiUnavailableError,
    GitHubOperationOutcomeUnknownError,
    IContentGenerator,
    IGitHubClient,
    IProcessRunner,
)
from backend.core.shared.interfaces.runner_claim_guard import assert_active_runner_claim_owned
from backend.core.use_cases.agent_runner_claim_lease import ClaimLeaseLost
from backend.core.shared.interfaces.runner_recovery import IRunnerRecoveryStore
from backend.core.shared.models.agent_runner import AppConfig, GeneratedPrContent, IssueSummary
from backend.core.shared.models.agent_runner_progress import RunProgressEvent
from backend.core.shared.models.publish_stage import PublishStage
from backend.core.shared.models.runner_recovery import (
    OperationIntent,
    OperationRecord,
    OperationState,
)
from backend.core.use_cases.agent_runner_dependencies import (
    format_direct_pr_marker,
    format_fast_merge_marker,
    format_prd_auto_merge_marker,
)
from backend.core.use_cases.agent_runner_feedback import (
    assert_prd_archived_for_publish,
)
from backend.core.use_cases.agent_runner_git import (
    get_current_branch,
    get_head_sha,
    list_changed_paths,
    list_git_remotes,
)
from backend.core.use_cases.coordination_heartbeat import active_coordination_heartbeat
from backend.core.use_cases.agent_runner_pr_body_contract import (
    append_missing_contract_anchors,
    build_contract_annotation_block,
    find_pr_body_contract_violations,
    with_pr_body_contract,
)
from backend.core.use_cases.agent_runner_pr_fallback import build_pr_fallback_body
from backend.core.use_cases.agent_runner_recovery import build_operation_intent, operation_marker
from backend.core.use_cases.agent_runner_validation import (
    build_validation_checklist_block,
    ensure_no_evidence_paths_in_changes,
    extract_realistic_validation_items,
    resolve_issue_evidence_relpath,
    validation_required,
)
from backend.core.use_cases.generated_content import (
    _parse_pr_markdown_output,
    _strip_markdown_preamble,
    build_pr_context,
    ensure_pr_closing_anchor,
    generate_pr_content,
)
from backend.core.use_cases.agent_runner_lifecycle_progress import emit_run_progress
from backend.core.use_cases.generated_prd_content import ensure_prd_machine_contract_available
from backend.core.use_cases.lifecycle_agent_resolution import effective_prd_overrides
from backend.core.use_cases.agent_runner_recovery import execute_journaled_write


class DraftPRCreationError(RuntimeError):
    """Raised when draft PR creation fails after a successful push."""

    pass


class PushChangesError(RuntimeError):
    """Raised when pushing the branch to remote fails."""

    pass


__all__ = [
    "DraftPRCreationError",
    "PushChangesError",
    "create_draft_pr",
    "is_forbidden_path",
    "publish_changes",
    "push_changes",
    "run_preflight_checks",
    "validate_publish_remote",
    "validate_safe_changes",
]


def is_forbidden_path(changed_path_text: str, config: AppConfig) -> bool:
    """Whether a changed path matches a forbidden pattern without an exception.

    Matches both the full repo-relative path and its basename against
    ``config.safety.forbidden_path_patterns`` and
    ``config.safety.forbidden_path_exceptions`` (fnmatch), so a pattern like
    ``.env`` blocks ``.env`` anywhere in the tree unless an exception matches.
    """
    matches_forbidden_pattern = any(
        _is_path_matching_pattern(
            changed_path_text=changed_path_text,
            path_pattern=forbidden_pattern,
        )
        for forbidden_pattern in config.safety.forbidden_path_patterns
    )
    matches_forbidden_exception = any(
        _is_path_matching_pattern(
            changed_path_text=changed_path_text,
            path_pattern=exception_pattern,
        )
        for exception_pattern in config.safety.forbidden_path_exceptions
    )
    return matches_forbidden_pattern and not matches_forbidden_exception


def _is_path_matching_pattern(
    *,
    changed_path_text: str,
    path_pattern: str,
) -> bool:
    """判断仓库相对路径或文件名是否匹配给定通配模式。"""
    changed_path_name = Path(changed_path_text).name
    return fnmatch(changed_path_text, path_pattern) or fnmatch(
        changed_path_name,
        path_pattern,
    )


def validate_safe_changes(
    worktree_path: Path,
    config: AppConfig,
    process_runner: IProcessRunner,
) -> None:
    """Refuse to publish changes to configured forbidden paths."""
    blocked_paths = [
        changed_path_text
        for changed_path_text in list_changed_paths(worktree_path, process_runner)
        if is_forbidden_path(changed_path_text, config)
    ]
    if blocked_paths:
        blocked_paths_text = ", ".join(sorted(set(blocked_paths)))
        raise RuntimeError(f"Refusing to publish forbidden paths: {blocked_paths_text}")


def validate_publish_remote(
    worktree_path: Path,
    config: AppConfig,
    process_runner: IProcessRunner,
) -> str:
    """Return the configured publish remote after confirming it exists."""
    remote_names = list_git_remotes(worktree_path, process_runner)
    configured_remote_name = config.git.remote
    if configured_remote_name in remote_names:
        return configured_remote_name

    available_remotes_text = ", ".join(remote_names) if remote_names else "(none)"
    raise RuntimeError(
        "Configured git remote "
        f"'{configured_remote_name}' does not exist. "
        f"Available remotes: {available_remotes_text}. "
        "Update [agent_runner.git].remote in .kedacode.toml or config.toml before publishing."
    )


def run_preflight_checks(
    repo_path: Path,
    config: AppConfig,
    process_runner: IProcessRunner,
) -> None:
    """Validate runner configuration before claiming any Issue.

    除发布远端校验外，还预检 prd skill 的 Machine Contract：KedaCode 的 prompt 只持有
    契约指针，skill 缺失或主版本不符时执行 agent 拿不到格式约定，必须在开跑前
    fail fast（报错含 ``kc init`` 修复指引）。
    """
    validate_publish_remote(repo_path, config, process_runner)
    ensure_prd_machine_contract_available()


def _validate_branch_for_publish(
    worktree_path: Path,
    process_runner: IProcessRunner,
    *,
    expected_branch: str | None,
    issue: IssueSummary,
) -> str:
    """Resolve the current branch and verify it matches ``expected_branch``.

    Shared by :func:`push_changes` and :func:`create_draft_pr` to keep the
    branch drift guard consistent with the legacy :func:`publish_changes`
    behavior.
    """
    branch = get_current_branch(worktree_path, process_runner)
    if not branch:
        raise RuntimeError("Refusing to publish: worktree is in detached HEAD state.")
    if expected_branch is not None and branch != expected_branch:
        raise RuntimeError(
            f"Refusing to publish from unexpected branch: {branch} (expected {expected_branch})"
        )
    return branch


@dataclass(frozen=True)
class CrossRepoPublishGateContext:
    """跨仓 Stack 推送/建 PR 前统一交付门禁上下文。"""

    issue: IssueSummary
    worktree_path: Path
    config: AppConfig
    process_runner: IProcessRunner
    github_client: IGitHubClient | None = None


def _ensure_cross_repo_stack_delivery_before_publish(
    gate_context: CrossRepoPublishGateContext,
) -> None:
    """跨仓 Stack 只有正式来源重验通过后才允许推送远端分支或创建/更新 PR。

    作为最底层出口校验，覆盖正常发布、WIP checkpoint 草稿 PR、预 PR 评审修复与
    supervisor 修复等所有调用 ``push_changes`` / ``create_draft_pr`` 的路径。
    """
    from backend.core.use_cases.agent_runner_dependencies import parse_dependency_marker
    from backend.core.use_cases.cross_repo_candidate_policy import is_cross_repo_stack

    if not is_cross_repo_stack(parse_dependency_marker(gate_context.issue.body)):
        return
    from backend.core.use_cases.cross_repo_candidate_store import CandidateStore
    from backend.core.use_cases.upstream_delivery import recheck_publication

    requirement = CandidateStore().load_requirement(gate_context.worktree_path)
    main_repo = Path(requirement.get("repo_path") or str(gate_context.worktree_path))
    client = gate_context.github_client
    if client is None:
        from backend.core.use_cases.agent_runner_factory import create_github_client

        client = create_github_client(main_repo, gate_context.process_runner)
    recheck_publication(
        gate_context.issue,
        client,
        gate_context.config.labels,
        worktree_path=gate_context.worktree_path,
        process_runner=gate_context.process_runner,
        config=gate_context.config,
    )


def push_changes(
    issue: IssueSummary,
    worktree_path: Path,
    config: AppConfig,
    process_runner: IProcessRunner,
    *,
    github_client: IGitHubClient | None = None,
    expected_branch: str | None = None,
    require_prd_archived: bool = True,
) -> str:
    """Push the current branch to the configured remote.

    Pre-push safety checks (PRD archive assertion, forbidden path scan, evidence
    path exclusion, remote validation) are run in the same order as the legacy
    :func:`publish_changes` so the on-disk guarantees are unchanged.

    Args:
        issue: Issue being published (used for PRD archive assertions).
        worktree_path: Agent worktree path.
        config: Agent Runner configuration.
        process_runner: Command runner.
        expected_branch: Optional explicit branch to publish from. When set, the
            worktree's current branch must match or the call is rejected.
        require_prd_archived: When ``True`` (default), enforce the canonical
            PRD delivery gate before pushing: the PRD must already be archived
            (open Human-Confirmed items are fine — they are answered on the PR).
            Only the exhausted-retries Draft PR and PRD rework proposals pass
            ``False``; neither archives the PRD.

    Returns:
        The branch that was pushed.

    Raises:
        RuntimeError: If a safety check fails or ``git push`` exits non-zero.
    """
    branch = _validate_branch_for_publish(
        worktree_path,
        process_runner,
        expected_branch=expected_branch,
        issue=issue,
    )
    _ensure_cross_repo_stack_delivery_before_publish(
        CrossRepoPublishGateContext(issue, worktree_path, config, process_runner, github_client)
    )
    if require_prd_archived:
        assert_prd_archived_for_publish(issue, worktree_path)
    validate_safe_changes(worktree_path, config, process_runner)
    ensure_no_evidence_paths_in_changes(worktree_path, config, process_runner)
    publish_remote_name = validate_publish_remote(worktree_path, config, process_runner)
    heartbeat = active_coordination_heartbeat()
    if heartbeat is not None:
        if github_client is None:
            raise RuntimeError(
                f"Issue #{issue.number} has no GitHub client for the claim ownership check."
            )
        heartbeat.assert_claim_owned(github_client=github_client, issue_number=issue.number)
    recovery_store = getattr(github_client, "recovery_store", None)
    if recovery_store is None:
        try:
            process_runner.run(
                ["git", "push", "-u", publish_remote_name, branch], cwd=worktree_path
            )
        except (RuntimeError, OSError) as exc:
            raise PushChangesError(str(exc)) from exc
        return branch

    head_result = process_runner.run(["git", "rev-parse", "HEAD"], cwd=worktree_path, check=False)
    expected_head = head_result.stdout.strip()
    if head_result.return_code != 0 or not expected_head:
        raise RuntimeError("Cannot determine the commit to publish.")

    def read_remote_ref() -> str | None:
        result = process_runner.run(
            [
                "git",
                "ls-remote",
                "--heads",
                publish_remote_name,
                f"refs/heads/{branch}",
            ],
            cwd=worktree_path,
            check=False,
            timeout=30,
        )
        if result.return_code != 0:
            detail = result.stderr.strip() or result.stdout.strip()
            raise RuntimeError(f"Cannot reconcile remote branch {branch}: {detail}")
        output_lines = result.stdout.splitlines()
        if not output_lines:
            return None
        remote_sha, remote_ref = output_lines[0].split(maxsplit=1)
        if remote_ref != f"refs/heads/{branch}":
            raise RuntimeError(f"Remote returned an unexpected ref while reconciling {branch}.")
        return remote_sha

    def is_fast_forwardable(remote_sha: str | None) -> bool:
        if remote_sha is None:
            return True
        if remote_sha == expected_head:
            return False
        ancestry = process_runner.run(
            ["git", "merge-base", "--is-ancestor", remote_sha, expected_head],
            cwd=worktree_path,
            check=False,
        )
        return ancestry.return_code == 0

    def reconcile_push() -> str | None:
        remote_sha = read_remote_ref()
        if remote_sha == expected_head:
            return f"refs/heads/{branch}@{remote_sha}"
        if is_fast_forwardable(remote_sha):
            return None
        raise RuntimeError(
            f"Remote branch {branch} advanced to {remote_sha}; it is not an ancestor "
            f"of the expected commit {expected_head}. Manual reconciliation is required."
        )

    def send_push() -> str | None:
        result = process_runner.run(
            ["git", "push", "-u", publish_remote_name, branch],
            cwd=worktree_path,
            check=False,
            timeout=120,
        )
        if result.return_code != 0:
            raise RuntimeError(result.stderr.strip() or result.stdout.strip() or "git push failed.")
        return f"refs/heads/{branch}@{expected_head}"

    def can_retry_push() -> bool:
        return is_fast_forwardable(read_remote_ref())

    try:
        repository_id = worktree_path.resolve().as_posix()
        get_owner_repo = getattr(github_client, "_get_owner_repo", None)
        if callable(get_owner_repo):
            repository_id = get_owner_repo()
        intent: OperationIntent = build_operation_intent(
            repository_id=repository_id,
            issue_number=issue.number,
            operation_kind="git_push",
            target=f"{publish_remote_name}:refs/heads/{branch}",
            payload_text=expected_head,
        )
        execute_journaled_write(
            recovery_store=recovery_store,
            intent=intent,
            send=send_push,
            reconcile=reconcile_push,
            safe_to_retry_after_confirmed_absence=True,
            can_retry_after_absence=can_retry_push,
        )
    except (RuntimeError, OSError) as exc:
        if isinstance(exc, GitHubApiUnavailableError):
            raise
        raise PushChangesError(str(exc)) from exc
    return branch


def _format_publish_stage_annotation(
    issue_number: int,
    publish_stage: PublishStage,
) -> str | None:
    """渲染发布档位的自我声明段（marker + 人读说明）。

    旁路档位在 PR 正文里留下各自的 marker，让 reviewer 与下游机器判定都能区分
    「跳了哪一层」；默认档位不产生任何标注。

    Args:
        issue_number: 本次发布针对的 Issue 编号。
        publish_stage: 本次运行的发布档位。

    Returns:
        自我声明段落文本；``PublishStage.NORMAL`` 时返回 ``None``。
    """
    if publish_stage is PublishStage.FAST:
        marker = format_fast_merge_marker(issue_number)
        human_note = (
            "> **快速通道发布**：本 PR 经快速通道发布，未经过自动化验证门禁，合并前请人工验证。"
        )
    elif publish_stage is PublishStage.DIRECT:
        marker = format_direct_pr_marker(issue_number)
        human_note = (
            "> **直发档发布**：本 PR 经直发档发布（来自 ``--direct-pr`` 旗标或 Issue 上的 "
            "``direct-pr`` 标签），runner 侧未运行审核 Agent 与仓库验证命令，"
            "质量门禁转移到本 PR 上的 CI；合并前请确认 CI 变绿并人工验证。"
        )
    elif publish_stage is PublishStage.PRD_AUTO_MERGE:
        marker = format_prd_auto_merge_marker(issue_number)
        human_note = (
            "> **PRD 自动合并**：该 PRD 显式授权自动合并；仓库验证命令、PR checks 与分支保护照常，"
            "仅跳过独立 verifier。"
        )
    else:
        return None
    return "\n".join([marker, "", human_note])


def _load_implementer_pr_summary(
    worktree_path: Path,
    *,
    issue: IssueSummary,
    fallback_title: str,
) -> GeneratedPrContent | None:
    """读取实现 Agent 写入的本地摘要；缺失或空内容时返回 ``None``。"""
    summary_path = worktree_path / ".kedacode" / "draft-pr-summary.md"
    try:
        raw_summary = summary_path.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return None
    summary_text = _strip_markdown_preamble(raw_summary)
    if not summary_text.strip():
        return None
    parsed_title, parsed_body = _parse_pr_markdown_output(summary_text)
    if not parsed_body.strip():
        return None
    return GeneratedPrContent(
        title=(parsed_title or fallback_title)[:256],
        body=ensure_pr_closing_anchor(parsed_body, issue.number),
        source="implementer_summary",
    )


def _emit_publication_progress(
    issue: IssueSummary,
    *,
    phase: str,
    detail: str,
    next_action: str | None = None,
) -> None:
    """把 Draft PR 发布边界透传给前台进度流。"""
    issue_url_parts = [part for part in urlparse(issue.url).path.split("/") if part]
    repo_id = "/".join(issue_url_parts[:2]) or "unknown"
    emit_run_progress(
        RunProgressEvent(
            repo_id=repo_id,
            issue_number=issue.number,
            lifecycle_event=(
                "draft_pr_published" if phase == "draft_pr_published" else "publish_started"
            ),
            phase=phase,
            status="completed" if phase == "draft_pr_published" else "running",
            occurred_at=datetime.now(UTC).isoformat(timespec="milliseconds"),
            detail=detail,
            next_action=next_action,
            needs_human=False,
        )
    )


def create_draft_pr(
    issue: IssueSummary,
    worktree_path: Path,
    config: AppConfig,
    github_client: IGitHubClient,
    process_runner: IProcessRunner,
    *,
    expected_branch: str | None = None,
    content_generator: IContentGenerator | None = None,
    prepared_content: GeneratedPrContent | None = None,
    publish_stage: PublishStage = PublishStage.NORMAL,
) -> tuple[str, str]:
    """Create a draft PR for the current branch, or reuse an existing open PR.

    Assumes the branch has already been pushed by :func:`push_changes`. Performs
    the same branch guard, PR lookup, generated content, and validation
    checklist logic as the legacy :func:`publish_changes` so the resulting PR
    text and behaviour are unchanged.

    Args:
        issue: Issue being published.
        worktree_path: Agent worktree path.
        config: Agent Runner configuration.
        github_client: GitHub client used for PR lookup and creation.
        process_runner: Command runner.
        expected_branch: Optional explicit branch to verify before creating the
            PR. When set, the worktree's current branch must match.
        prepared_content: 工作流内容节点已生成的标题、正文及来源。
        content_generator: Optional AI content generator for PR title/body.
        publish_stage: 发布档位。``FAST``（``kc run --fast-merge``）在正文末尾注入
            ``kc:fast-merge`` 自我声明 marker 与人读未验证标注；``DIRECT``
            （``kc run --direct-pr`` 旗标，或认领后从 Issue ``direct-pr`` 标签解析出的
            直发档）注入同族的 ``kc:direct-pr`` marker 与直发说明——marker 只声明档位，
            不区分来源；``NORMAL`` 不注入任何档位标注。

    Returns:
        ``(branch, pr_url)`` tuple.

    Raises:
        DraftPRCreationError: If the PR lookup or creation step fails.
    """
    branch = _validate_branch_for_publish(
        worktree_path,
        process_runner,
        expected_branch=expected_branch,
        issue=issue,
    )
    _ensure_cross_repo_stack_delivery_before_publish(
        CrossRepoPublishGateContext(issue, worktree_path, config, process_runner, github_client)
    )
    heartbeat = active_coordination_heartbeat()
    if heartbeat is not None:
        heartbeat.assert_claim_owned(github_client=github_client, issue_number=issue.number)
    _emit_publication_progress(
        issue,
        phase="publish_pr",
        detail="正在检查现有 Draft PR；没有可复用结果时会继续创建",
    )

    # 标签直发先持久化当前轮次候选，历史同 head PR 不能被新标签复用。
    from backend.core.use_cases.agent_runner_direct_pr_round import (
        DirectPrPublicationCandidate,
        associated_direct_pr,
        prepare_direct_pr_publication,
        read_direct_pr_round,
    )

    direct_round = read_direct_pr_round(github_client, issue)
    active_direct_round = (
        direct_round is not None
        and not direct_round.handoff_complete
        and not direct_round.abandoned
    )
    direct_candidate = DirectPrPublicationCandidate(
        branch=branch, head=get_head_sha(worktree_path, process_runner)
    )
    if active_direct_round:
        if publish_stage is not PublishStage.DIRECT:
            raise DraftPRCreationError(
                "An unfinished DIRECT round cannot be published as NORMAL/FAST."
            )
        associated_url = prepare_direct_pr_publication(github_client, issue, direct_candidate)
        if associated_url is not None:
            _emit_publication_progress(
                issue,
                phase="draft_pr_published",
                detail="已复用当前直发轮次关联的 Draft PR",
                next_action=(
                    "Draft PR 已发布；等待 PR checks 或后台监督推进，"
                    "如需人工接管可执行 `gh pr view`。"
                ),
            )
            return branch, associated_url

    try:
        existing_pr_url = github_client.find_open_pr_by_head(branch)
    except (ClaimLeaseLost, GitHubApiPermissionError, GitHubApiRateLimitError):
        raise
    except GitHubApiUnavailableError as exc:
        if _list_unresolved_draft_pr_operations(
            github_client, issue, branch, config.git.base_branch
        ):
            raise GitHubOperationOutcomeUnknownError(
                f"Issue #{issue.number} cannot check the unresolved Draft PR creation: {exc}"
            ) from exc
        raise
    except Exception as exc:
        if _list_unresolved_draft_pr_operations(
            github_client, issue, branch, config.git.base_branch
        ):
            raise GitHubOperationOutcomeUnknownError(
                f"Issue #{issue.number} cannot check the unresolved Draft PR creation: {exc}"
            ) from exc
        raise DraftPRCreationError(str(exc)) from exc
    if existing_pr_url is not None:
        _confirm_existing_draft_pr_operation(
            github_client=github_client,
            issue=issue,
            branch=branch,
            base_branch=config.git.base_branch,
            existing_pr_url=existing_pr_url,
            expected_head=direct_candidate.head,
        )
        _emit_publication_progress(
            issue,
            phase="draft_pr_published",
            detail="已找到并复用当前分支的 Draft PR",
            next_action=(
                "Draft PR 已发布；等待 PR checks 或后台监督推进，"
                "如需人工接管可执行 `gh pr view`。"
            ),
        )
        return branch, existing_pr_url

    fallback_title = f"[Agent] {issue.title}"
    fallback_context = build_pr_context(
        issue=issue,
        branch=branch,
        base_branch=config.git.base_branch,
        worktree_path=worktree_path,
        process_runner=process_runner,
        target_config=config.generated_content.draft_pr,
    )
    fallback_body = build_pr_fallback_body(
        fallback_context,
        resolve_issue_evidence_relpath(config, issue),
        worktree_path,
        process_runner,
    )

    gc_config = config.generated_content
    # PRD 级 ``content_generation`` 覆盖：该 Issue 引用的 PRD 文件头部声明的 agent
    # 高于矩阵 / 既有配置派生的 ``lifecycle_default_agent``（target 级显式 agent 仍更优先）。
    prd_content_generation_agent = effective_prd_overrides(issue).get("content_generation")
    if prd_content_generation_agent:
        gc_config = replace(gc_config, lifecycle_default_agent=prd_content_generation_agent)
    pr_title = fallback_title
    pr_body = fallback_body
    is_agent_authored_body = False
    generated = prepared_content or _load_implementer_pr_summary(
        worktree_path,
        issue=issue,
        fallback_title=fallback_title,
    )
    if generated is None and gc_config.enabled:
        gc_context = fallback_context
        # content_generation 阶段绑定的模型选择（发布路径按配置绑定解析；
        # 预设整体决定该阶段 agent 与模型，未绑定为 None 时零变化）。
        from backend.core.use_cases.lifecycle_agent_resolution import (
            resolve_lifecycle_model_selection,
        )

        generated = generate_pr_content(
            config=with_pr_body_contract(gc_config, issue.body),
            context=gc_context,
            fallback_title=fallback_title,
            fallback_body=fallback_body,
            generator=content_generator,
            cwd=worktree_path,
            model_selection=resolve_lifecycle_model_selection(
                "content_generation", config, issue=issue
            ),
        )
    if generated is not None:
        pr_title = generated.title
        pr_body = generated.body
        is_agent_authored_body = generated.source == "agent"
        if gc_config.draft_pr.enabled and generated.source not in {"agent", "implementer_summary"}:
            pr_body = (
                f"{pr_body}\n\n"
                f"<!-- kc: draft-pr-source={generated.source};"
                f" reason=agent-timeout-or-no-output -->"
            )

    pr_body = ensure_pr_closing_anchor(pr_body, issue.number)

    # 确定性正文（fallback / body_template）没有 agent 可教，契约锚点由代码补齐；
    # agent 撰写的正文缺锚点则交给下面的软门标注，暴露"agent 无视教学"。
    if not is_agent_authored_body:
        pr_body = append_missing_contract_anchors(pr_body, issue.body)

    if validation_required(issue.body, config):
        validation_checklist_items = extract_realistic_validation_items(issue.body)
        if validation_checklist_items:
            checklist_block = build_validation_checklist_block(validation_checklist_items)
            pr_body = f"{pr_body.rstrip()}\n\n{checklist_block}\n"

    # prd skill 发布契约软门：缺锚点不阻断发布，改为在正文末尾追加显式标注，
    # 供人工审阅与合并队列硬门（parse 该 marker）消费。
    contract_violations = find_pr_body_contract_violations(pr_body, issue.body)
    if contract_violations:
        contract_block = build_contract_annotation_block(contract_violations)
        pr_body = f"{pr_body.rstrip()}\n\n{contract_block}\n"

    # 档位自我声明：机器可读 marker + 人读说明，避免未验证 PR 混入正常证据链。
    stage_annotation = _format_publish_stage_annotation(issue.number, publish_stage)
    if stage_annotation is not None:
        pr_body = f"{pr_body.rstrip()}\n\n{stage_annotation}\n"

    try:
        pr_url = github_client.create_draft_pr(
            title=pr_title,
            body=pr_body,
            base_branch=config.git.base_branch,
            cwd=worktree_path,
            issue_number=issue.number,
        )
    except (ClaimLeaseLost, GitHubApiRateLimitError, GitHubApiUnavailableError):
        raise
    except Exception as exc:
        raise DraftPRCreationError(str(exc)) from exc
    if active_direct_round:
        # 创建请求在途时可能已经自停，不能再用后续的关联读取错误覆盖失权。
        assert_active_runner_claim_owned()
        persisted_round = read_direct_pr_round(github_client, issue)
        if persisted_round is None:
            raise DraftPRCreationError(
                "Direct PR was created but its publication checkpoint disappeared."
            )
        confirmed_url = associated_direct_pr(github_client, persisted_round, direct_candidate)
        if confirmed_url != pr_url:
            raise DraftPRCreationError(
                "Direct PR was created but its current-round association is pending."
            )
    _emit_publication_progress(
        issue,
        phase="draft_pr_published",
        detail="Draft PR 已创建并确认",
        next_action=(
            "Draft PR 已发布；等待 PR checks 或后台监督推进，" "如需人工接管可执行 `gh pr view`。"
        ),
    )
    return branch, pr_url


def _list_unresolved_draft_pr_operations(
    github_client: IGitHubClient,
    issue: IssueSummary,
    branch: str,
    base_branch: str,
) -> list[OperationRecord]:
    """定位与 Issue 和 head/base 匹配的未决远端创建。"""
    recovery_store = getattr(github_client, "recovery_store", None)
    if not isinstance(recovery_store, IRunnerRecoveryStore):
        return []
    issue_path_parts = [part for part in urlparse(issue.url).path.split("/") if part]
    if len(issue_path_parts) < 4 or issue_path_parts[-2] != "issues":
        return []
    repository_id = "/".join(issue_path_parts[-4:-2])
    run_key = f"repo:{repository_id}:issue:{issue.number}"
    expected_target = f"repos/{repository_id}/pulls:{branch}:{base_branch}"
    unresolved_records = recovery_store.list_unresolved_operations(run_key)
    return [
        record
        for record in unresolved_records
        if record.intent.operation_kind == "draft_pull_request_create"
        and record.intent.target == expected_target
        and record.state in {OperationState.UNKNOWN, OperationState.IN_FLIGHT}
    ]


def _confirm_existing_draft_pr_operation(
    *,
    github_client: IGitHubClient,
    issue: IssueSummary,
    branch: str,
    base_branch: str,
    existing_pr_url: str,
    expected_head: str,
) -> None:
    """核对远端地址、分支、操作标记和原始提交后确认未决创建。"""
    recovery_store = getattr(github_client, "recovery_store", None)
    if not isinstance(recovery_store, IRunnerRecoveryStore):
        return
    matching_records = _list_unresolved_draft_pr_operations(
        github_client, issue, branch, base_branch
    )
    if not matching_records:
        return
    if len(matching_records) != 1:
        raise GitHubOperationOutcomeUnknownError(
            f"Issue #{issue.number} has multiple unresolved Draft PR operations for {branch}."
        )
    try:
        pull_request_context = github_client.get_pull_request_context(branch, require_success=True)
    except ClaimLeaseLost:
        raise
    except Exception as exc:
        raise GitHubOperationOutcomeUnknownError(
            f"Issue #{issue.number} cannot confirm the existing Draft PR: {exc}"
        ) from exc
    if (
        pull_request_context is None
        or not expected_head
        or pull_request_context.branch != branch
        or pull_request_context.head_sha != expected_head
        or draft_pr_key(matching_records[0].intent, expected_head)
        != matching_records[0].intent.operation_key
        or pull_request_context.pr_url != existing_pr_url
        or operation_marker(matching_records[0].intent.operation_key)
        not in pull_request_context.body
    ):
        raise GitHubOperationOutcomeUnknownError(
            f"Issue #{issue.number} has an existing PR but its unresolved creation operation "
            "cannot be matched safely."
        )
    confirmed = recovery_store.transition_operation(
        matching_records[0].intent.operation_key,
        [matching_records[0].state],
        OperationState.CONFIRMED,
        remote_reference=pull_request_context.pr_url,
    )
    if not confirmed:
        current_record = recovery_store.get_operation(matching_records[0].intent.operation_key)
        if current_record is None or current_record.state is not OperationState.CONFIRMED:
            raise GitHubOperationOutcomeUnknownError(
                f"Issue #{issue.number} found its Draft PR but could not confirm the operation ledger."
            )


def publish_changes(
    issue: IssueSummary,
    worktree_path: Path,
    config: AppConfig,
    github_client: IGitHubClient,
    process_runner: IProcessRunner,
    *,
    expected_branch: str | None = None,
    content_generator: IContentGenerator | None = None,
    require_prd_archived: bool = True,
) -> tuple[str, str]:
    """Compatibility wrapper that pushes then creates a draft PR in one call.

    New flows should call :func:`push_changes` and :func:`create_draft_pr`
    independently so the publish gate (PR creation) can be ordered around the
    pre-PR review. This wrapper is retained for call sites that legitimately
    need the combined behaviour (e.g. PRD rework publication that is not gated
    by pre-PR review).
    """
    push_changes(
        issue,
        worktree_path,
        config,
        process_runner,
        github_client=github_client,
        expected_branch=expected_branch,
        require_prd_archived=require_prd_archived,
    )
    return create_draft_pr(
        issue,
        worktree_path,
        config,
        github_client,
        process_runner,
        expected_branch=expected_branch,
        content_generator=content_generator,
    )
