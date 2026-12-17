"""Agent Runner 监控面板的 PR 分支提取与只读查询辅助函数。"""

from __future__ import annotations

import re

from backend.core.shared.interfaces.agent_runner import IGitHubClient
from backend.core.shared.models.agent_runner import IssueSummary, PullRequestContext
from backend.core.shared.models.pull_request_url import parse_pull_request_number
from backend.core.use_cases.agent_runner_events import parse_latest_event_marker
from backend.core.use_cases.issue_workspace import issue_branch_name


def _lookup_pr_context(
    issue: IssueSummary,
    github_client: IGitHubClient,
    comments: list[str] | None = None,
    *,
    require_success: bool = False,
) -> PullRequestContext | None:
    """查找关联 Issue 的开放 PR；开放 PR 不存在时回退到已合并 PR。

    Args:
        issue: 目标 Issue 摘要。
        github_client: 只读 GitHub 客户端。
        comments: 预先读取的 Issue 评论正文列表；为空时按需读取。
        require_success: 为真时远端查询失败抛异常而非静默降级。

    Returns:
        命中的开放或已合并 PR 上下文，未找到时返回 ``None``。
    """
    if comments is None:
        if require_success:
            comments = github_client.list_issue_comments(issue.number, require_success=True)
        else:
            comments = github_client.list_issue_comments(issue.number)
    pr_branch = _extract_pr_branch_from_issue(
        issue, github_client, comments, require_success=require_success
    )
    if pr_branch is None:
        # 首轮在发布评论前断网/失败时，评论中尚无 PR Branch 记录，但 Draft PR 可能已创建；
        # 仅在已有评论活动且存在完整远端身份时回退按标准分支查询开放 PR，避免无谓消耗新工单配额。
        if not comments or not issue.url:
            return None
        fallback_branch = issue_branch_name(issue)
        if require_success:
            return github_client.get_pull_request_context(fallback_branch, require_success=True)
        return github_client.get_pull_request_context(fallback_branch)
    if require_success:
        pr_context = github_client.get_pull_request_context(pr_branch, require_success=True)
    else:
        pr_context = github_client.get_pull_request_context(pr_branch)
    if pr_context is not None:
        return pr_context
    if require_success:
        has_open_pr = github_client.find_open_pr_by_head(pr_branch, require_success=True)
    else:
        has_open_pr = github_client.find_open_pr_by_head(pr_branch)
    if has_open_pr:
        # 只记录 PR 存在，草稿状态保持未知。
        return PullRequestContext(
            pr_url="",
            branch=pr_branch,
            head_sha="",
            base_sha="",
            mergeable=None,
        )
    merged_pr_url = github_client.find_merged_pr_by_head(pr_branch, require_success=require_success)
    if not merged_pr_url:
        return None
    merged_pr_number = parse_pull_request_number(merged_pr_url)
    if merged_pr_number is not None:
        merged_pr_context = github_client.get_pull_request_context_by_number(
            merged_pr_number, require_success=require_success
        )
        if merged_pr_context is not None:
            return merged_pr_context
    return PullRequestContext(
        pr_url=merged_pr_url,
        branch=pr_branch,
        head_sha="",
        base_sha="",
        mergeable=None,
        number=merged_pr_number,
        is_draft=False,
    )


def _extract_pr_branch_from_issue(
    issue: IssueSummary,
    github_client: IGitHubClient,
    comments: list[str] | None = None,
    *,
    require_success: bool = False,
) -> str | None:
    """解析与 Issue 关联的 PR 分支。

    Args:
        issue: 目标 Issue 摘要。
        github_client: 只读 GitHub 客户端。
        comments: 预先读取的 Issue 评论正文列表；为空时按需读取。
        require_success: 为真时远端查询失败抛异常而非静默降级。

    Returns:
        提取到的 PR 分支名，未找到时返回 ``None``。
    """
    if comments is None:
        if require_success:
            comments = github_client.list_issue_comments(issue.number, require_success=True)
        else:
            comments = github_client.list_issue_comments(issue.number)
    for comment_body in reversed(comments):
        marker = parse_latest_event_marker([comment_body])
        if marker is not None and marker.pr_branch:
            return marker.pr_branch
        for branch_pattern in (
            r"PR Branch:\s*`([^`]+)`",
            r"Branch:\s*`([^`]+)`",
        ):
            branch_match = re.search(branch_pattern, comment_body)
            if branch_match:
                return branch_match.group(1)
    return None
