"""解除禁改路径或修复阻塞后，从保留的工作树继续执行。"""

from __future__ import annotations

from backend.core.shared.models.agent_labels import is_human_controlled
from backend.core.use_cases.issue_workspace import resolve_issue_branch

import logging
from pathlib import Path

from backend.core.shared.interfaces.agent_runner import IGitHubClient, IProcessRunner
from backend.core.shared.models.agent_runner import AppConfig, IssueSummary
from backend.core.use_cases.agent_runner_events import (
    _parse_event_marker,
    format_event_marker,
)
from backend.core.use_cases.agent_runner_git import get_current_branch, has_changes
from backend.core.use_cases.agent_runner_orchestrate import (
    _find_worktree_path_for_issue,
    refresh_runtime_dependencies,
)
from backend.core.use_cases.agent_runner_publish import validate_safe_changes
from backend.core.shared.interfaces.runner_console import IRunHistoryStore
from backend.core.shared.interfaces.runner_live_view import NoOpRunnerLiveView
from backend.core.use_cases.agent_runner_orchestration_models import RunOnceRequest
from backend.core.use_cases.agent_runner_orchestration_routing import (
    _process_routed_issue,
    issue_routing_context,
)

_logger = logging.getLogger(__name__)


class BlockedContinueError(RuntimeError):
    """Raised when blocked-continue validation fails."""

    pass


def blocked_continue_issue(
    *,
    issue_number: int,
    repo_path: Path,
    config: AppConfig,
    agent: str,
    github_client: IGitHubClient,
    process_runner: IProcessRunner,
    repo_id: str | None = None,
    run_history_store: IRunHistoryStore | None = None,
) -> bool:
    """操作员解除阻塞后，从已有进度继续执行 Issue。

    流程如下：
    1. 检查 worktree 是否干净，并确认禁止路径已处理。
    2. 写入 ``blocked_resolution_requested`` 标记评论。
    3. 通过队列共用的单工单入口取得互斥锁，仲裁认领并记录执行。

    Args:
        issue_number: GitHub Issue 编号。
        repo_path: 仓库根目录。
        run_history_store: 与队列共享的生命周期和执行历史存储。
        repo_id: 用于划分短期记忆目录的 registry 仓库标识。
        config: 应用配置。
        agent: Agent 覆盖值。
        github_client: GitHub 客户端。
        process_runner: 进程运行器。

    Returns:
        当前进程认领并启动处理时返回 ``True``；其他 runner 已认领时返回 ``False``。

    Raises:
        BlockedContinueError: worktree 校验失败。
    """
    issue = github_client.get_issue(issue_number)
    if is_human_controlled(issue.labels):
        raise BlockedContinueError("Issue 已由人工接管，请先交还 Keda。")
    if config.labels.blocked not in issue.labels:
        raise BlockedContinueError(
            f"Issue #{issue_number} does not have label {config.labels.blocked}."
        )

    # Validate worktree
    try:
        worktree_path = _find_worktree_path_for_issue(repo_path, issue, config, process_runner)
    except Exception as exc:
        raise BlockedContinueError(
            f"Could not locate worktree for Issue #{issue_number}: {exc}"
        ) from exc

    current_branch = get_current_branch(worktree_path, process_runner)
    expected_branch = resolve_issue_branch(repo_path, issue, worktree_path=worktree_path)
    if current_branch != expected_branch:
        raise BlockedContinueError(
            f"Worktree is on branch {current_branch}, expected {expected_branch}."
        )

    if has_changes(worktree_path, process_runner):
        raise BlockedContinueError(
            "Worktree has uncommitted changes. Please commit or stash them first."
        )

    try:
        validate_safe_changes(worktree_path, config, process_runner)
    except RuntimeError as exc:
        raise BlockedContinueError(
            f"Forbidden paths are still present in the worktree: {exc}"
        ) from exc

    # Extract blocked paths from the original blocked comment for the marker
    blocked_paths = _extract_blocked_paths_from_comments(issue, github_client)

    # Write blocked_resolution_requested marker
    marker = format_event_marker(
        phase="blocked_resolution_requested",
        cycle=1,
        blocked_paths=blocked_paths,
    )
    github_client.comment_issue(issue_number, marker)
    _logger.info("Wrote blocked_resolution_requested marker for Issue #%d.", issue_number)

    refresh_runtime_dependencies()
    view = _ContinuationView()
    request = RunOnceRequest(
        repo_path=repo_path,
        repo_id=repo_id,
        config=config,
        agent=agent,
        dry_run=False,
        max_issues=1,
        target_issue=issue_number,
        github_client=github_client,
        process_runner=process_runner,
        run_history_store=run_history_store,
        run_trigger="blocked_continue",
    )
    result = _process_routed_issue(
        (issue, "blocked_resolution"),
        routing=issue_routing_context(request, view, mirror=True),
    )
    if result:
        raise BlockedContinueError(
            f"Issue #{issue_number} continuation failed: {view.detail or view.status}"
        )
    return view.status == "completed"


class _ContinuationView(NoOpRunnerLiveView):
    """区分执行成功与竞争跳过，两者在批量入口中退出码均为零。"""

    status = "skipped"
    detail = ""

    def log(self, message: str) -> None:
        """保留交付流程返回的具体阻塞原因。"""
        self.detail = message

    def update_status(self, issue_number: int, status: str) -> None:
        """保留本次定向执行的最后状态。"""
        self.status = status


def _extract_blocked_paths_from_comments(
    issue: IssueSummary,
    github_client: IGitHubClient,
) -> tuple[str, ...]:
    """Extract blocked paths from the latest blocked failure comment.

    优先从 ``kc:event`` marker 的 ``blocked_paths`` 字段提取结构化数据；
    若 marker 不存在，则降级为从 Markdown 正文中解析 ``Blocked paths:``
    列表。
    """
    comments = github_client.list_issue_comments(issue.number)
    # 优先：从最新的 event marker 提取结构化 blocked_paths
    for comment_body in reversed(comments):
        marker = _parse_event_marker(comment_body)
        if marker is not None and marker.blocked_paths:
            return marker.blocked_paths
    # 降级：从 Markdown 正文反向推断
    for comment_body in reversed(comments):
        if "Blocked paths:" in comment_body:
            paths: list[str] = []
            for line in comment_body.splitlines():
                stripped = line.strip()
                if stripped.startswith("- `") and stripped.endswith("`"):
                    path = stripped[3:-1]
                    if path:
                        paths.append(path)
            return tuple(paths)
    return ()
