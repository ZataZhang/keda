"""Agent Runner 发布评论的 Markdown 格式。"""

from __future__ import annotations

from backend.core.shared.models.agent_runner import (
    AttemptResult,
    CommandResult,
)
from backend.core.use_cases.agent_runner_events import format_event_marker
from backend.core.use_cases.run_agent_once import (
    format_attempt_history,
)


def build_implementation_complete_comment(
    *,
    agent: str,
    branch: str,
    head_sha: str,
    verification_results: list[CommandResult],
    attempt_results: list[AttemptResult] | None = None,
) -> str:
    """构建 Agent 实现完成后的 Issue 评论。

    Args:
        agent: 执行的 AI Agent 名称（codex/claude/auto）
        branch: 功能分支名
        head_sha: 实现完成后的 HEAD commit SHA
        verification_results: 验证命令的执行结果列表
        attempt_results: Agent 尝试历史（用于恢复路径显示）

    Returns:
        格式化的 Markdown 评论文本，包含事件标记和验证结果摘要
    """

    marker = format_event_marker(
        phase="implementation_complete",
        cycle=1,
        head_sha=head_sha,
    )
    verification_lines = "\n".join(
        f"- `{' '.join(result.command)}`: exit {result.return_code}"
        for result in verification_results
    )
    lines = [
        marker,
        "",
        "## Agent Runner Implementation Complete",
        "",
        f"- Agent: `{agent}`",
        f"- Branch: `{branch}`",
        f"- Head SHA: `{head_sha}`",
        "",
        "Verification:",
        verification_lines,
    ]
    if attempt_results:
        lines.append("")
        lines.append(format_attempt_history(attempt_results))
    return "\n".join(lines)


def build_draft_pr_created_comment(
    *,
    pr_url: str,
    branch: str,
    head_sha: str,
) -> str:
    """构建 Draft PR 创建后的 Issue 评论。

    Args:
        pr_url: 生成的 Draft PR 链接
        branch: 功能分支名
        head_sha: PR 头部的 commit SHA

    Returns:
        格式化的 Markdown 评论文本
    """
    marker = format_event_marker(
        phase="draft_pr_created",
        cycle=1,
        head_sha=head_sha,
        pr_branch=branch,
    )
    return "\n".join(
        [
            marker,
            "",
            "## Agent Runner Draft PR Created",
            "",
            f"- Branch: `{branch}`",
            f"- Draft PR: {pr_url}",
            f"- Head SHA: `{head_sha}`",
        ]
    )
