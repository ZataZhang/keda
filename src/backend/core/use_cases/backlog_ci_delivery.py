"""Backlog CI/CD 交付尾段用例：状态投影与单次手动修复。

职责边界（刻意保守）：

- **读**：从 GitHub PR context 与既有 ``kc:event`` marker 投影出只读的
  :class:`BacklogCiDelivery`；不持久化派生视图，每次调用 fresh 读取。
- **写**：单次手动修复复用既有 ``post_pr_rework_requested`` rework 意图评论 +
  既有 run 侧 ``execute_repair``（上限 / worktree / 禁止路径门禁全部沿用）。

不做的事：不新增 CI 轮询线程、数据库表或第二套 repair 实现；不根据
``checks_state`` 聚合状态映射动作（Agent-led CI 决策契约）。

**已下线的策略开关**：仓库级 ``post_pr_supervisor.auto_repair_ci`` 与单 PRD
``kc:ci-auto-repair-policy`` 标记已随工作流节点化一并移除——是否修复 PR
完全由工作流里是否连了修复节点决定。本模块只保留轮数计数与显式手动修复入口。
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import TYPE_CHECKING, Literal

from backend.core.shared.models.agent_runner import PullRequestContext
from backend.core.shared.models.backlog import (
    BacklogCiDelivery,
    CiCheckProblem,
    CiDeliveryStatus,
)
from backend.core.use_cases.agent_runner_events import (
    iter_event_markers,
)

if TYPE_CHECKING:
    from backend.core.shared.interfaces.agent_runner import IGitHubClient
    from backend.core.shared.models.agent_runner import AppConfig, IssueSummary

_REWORK_PHASE = "post_pr_rework_requested"
_REPAIR_ACTION = "repair_pr_branch"
REBASE_ACTIONS = frozenset({"resolve_conflict", "rebase_pr_branch"})


def count_rebase_rounds(comments: list[str]) -> int:
    """同一提交上的冲突处理和基线同步共用一个持久轮次。"""
    return len(
        {
            marker.head_sha
            for marker in iter_event_markers(comments)
            if marker.phase == _REWORK_PHASE and marker.action in REBASE_ACTIONS
        }
    )


class BacklogCiPolicyError(ValueError):
    """CI 自动修复策略读取/写回失败（仓库缺失、Issue 缺失或值非法）。"""


def count_ci_repair_rounds(comments: list[str]) -> int:
    """统计已发生的自动修复轮数。

    轮次事实源是既有 ``post_pr_rework_requested`` marker 且 ``action`` 为
    ``repair_pr_branch`` 的评论次数；每个新 head SHA 一轮，不去重（同一 head
    的重复 marker 由写侧幂等保证不产生）。
    """
    return sum(
        1
        for marker in iter_event_markers(comments)
        if marker.phase == _REWORK_PHASE and marker.action == _REPAIR_ACTION
    )


def _has_repair_request_for_head(
    comments: list[str], head_sha: str, action: str = _REPAIR_ACTION
) -> bool:
    """判断同一 head 是否已有修复意图，供手动与自动入口共同幂等。"""
    return any(
        marker.phase == _REWORK_PHASE
        and (
            marker.action in REBASE_ACTIONS if action in REBASE_ACTIONS else marker.action == action
        )
        and marker.head_sha == head_sha
        for marker in iter_event_markers(comments)
    )


def _status_from_checks(
    pr_context: PullRequestContext | None,
) -> tuple[CiDeliveryStatus, str | None]:
    """把 PR context 的原始 checks 观察映射为聚合状态（不映射动作）。"""
    if pr_context is None:
        return CiDeliveryStatus.NO_PR, None
    checks_state = pr_context.checks_state
    if checks_state is None or str(checks_state).upper() == "UNKNOWN":
        return CiDeliveryStatus.UNAVAILABLE, None
    normalized = str(checks_state).upper()
    if normalized == "SUCCESS":
        return CiDeliveryStatus.SUCCESS, None
    if normalized == "FAILURE":
        return CiDeliveryStatus.FAILURE, None
    if normalized == "PENDING":
        return CiDeliveryStatus.PENDING, None
    # 未知状态降级为不可用，按未验证呈现，不伪造通过或失败。
    return CiDeliveryStatus.UNAVAILABLE, None


def build_ci_delivery(
    *,
    prd_path: str,
    issue_number: int | None,
    comments: list[str],
    pr_context: PullRequestContext | None,
    max_rounds: int,
    pr_url: str | None = None,
) -> BacklogCiDelivery:
    """从 PR context 与 marker 投影 CI/CD 交付尾段（每次 fresh 调用）。

    Args:
        prd_path: PRD 仓库相对路径（投影身份，不作存储键）。
        issue_number: 对应 GitHub Issue 编号；无 Issue 的 PRD 只能 inherit。
        comments: 该 Issue 的评论正文列表（含事件与策略 marker）。
        pr_context: 最新 PR context；``None`` 表示尚无 PR 或获取失败。
        max_rounds: 修复轮数上限（复用 ``max_repair_attempts``）。
        pr_url: GitHub PR 链接（问题卡跳转用）。

    Returns:
        只读投影。``status=NO_PR`` 时轮次/问题为空。
    """
    round_count = count_ci_repair_rounds(comments)
    status, _unused = _status_from_checks(pr_context)
    head_sha = pr_context.head_sha if pr_context is not None else None
    checks_summary = pr_context.checks_summary if pr_context is not None else ()
    problems: tuple[CiCheckProblem, ...] = ()
    if status is CiDeliveryStatus.FAILURE and checks_summary:
        # 问题卡以 GitHub checks_summary 为输入：只呈递原始摘要行，不推断
        # job 名、日志细节或根因；信息不足时保持汇总文本原样。
        problems = tuple(
            CiCheckProblem(name=line, summary=line, url=pr_url, round_number=round_count)
            for line in checks_summary
            if line.strip()
        )
    exhausted = round_count >= max_rounds
    exhausted_reason = (
        f"修复轮数已达上限（{round_count}/{max_rounds}）；自动修复停止，问题保留待人处理。"
        if exhausted
        else None
    )
    return BacklogCiDelivery(
        prd_path=prd_path,
        issue_number=issue_number,
        status=status,
        checks_state=pr_context.checks_state if pr_context is not None else None,
        checks_summary=checks_summary,
        pr_url=pr_url if pr_url else (pr_context.pr_url if pr_context is not None else None),
        head_sha=head_sha,
        round_count=round_count,
        max_rounds=max_rounds,
        problems=problems,
        exhausted=exhausted,
        exhausted_reason=exhausted_reason,
        last_synced_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
    )


def request_manual_ci_repair(
    *,
    issue: IssueSummary,
    pr_context: PullRequestContext,
    config: AppConfig,
    github_client: IGitHubClient,
) -> tuple[bool, str]:
    """显式请求一次修复（问题卡 / ``kc backlog ci repair`` 共用语义）。

    服务端 fresh 解析当前 PR head 并以 ``head SHA + action`` 为幂等键：同一
    失败轮次的重复请求零新增副作用。修复本身仍由既有 run 侧
    ``execute_repair`` 执行，保留上限、worktree 与禁止路径门禁。

    Returns:
        ``(requested, detail)``：``requested=False`` 表示幂等跳过或被拒绝。
    """
    from backend.core.use_cases.agent_runner_workflow import transition_issue_workflow_state
    from backend.core.use_cases.pr_supervisor_messages import build_rework_intent_comment

    comments = github_client.list_issue_comments(issue.number)
    if _has_repair_request_for_head(comments, pr_context.head_sha):
        return False, (
            f"当前 head {pr_context.head_sha[:12]} 的修复请求已存在（幂等跳过，不新增副作用）。"
        )
    round_count = count_ci_repair_rounds(comments)
    max_rounds = max(0, config.post_pr_supervisor.max_repair_attempts)
    if round_count >= max_rounds:
        return False, (
            f"修复轮数已耗尽（{round_count}/{max_rounds}）；请先人工处理或调高 "
            "post_pr_supervisor.max_repair_attempts。"
        )
    github_client.comment_issue(
        issue.number,
        build_rework_intent_comment(
            action=_REPAIR_ACTION,
            pr_branch=pr_context.branch,
            head_sha=pr_context.head_sha,
        ),
    )
    transition_issue_workflow_state(github_client, issue.number, config, config.labels.running)
    return True, f"已请求一次修复（第 {round_count + 1} 轮，head {pr_context.head_sha[:12]}）。"


def enqueue_approved_auto_repair(
    *,
    issue: IssueSummary,
    pr_context: PullRequestContext,
    config: AppConfig,
    github_client: IGitHubClient,
    pr_branch: str,
    action: str = _REPAIR_ACTION,
    execution_owner: Literal["runner", "supervisor"] = "runner",
) -> tuple[bool, str]:
    """写入修复意图并切到对应执行阶段。

    同一 head SHA 的同类返工 marker 已存在时零新增副作用（daemon 重入、页面重试
    或崩溃恢复都不会重复修复同一轮）。
    """
    from backend.core.use_cases.agent_runner_workflow import transition_issue_workflow_state
    from backend.core.use_cases.pr_supervisor_messages import build_rework_intent_comment

    comments = github_client.list_issue_comments(issue.number, require_success=True)
    if _has_repair_request_for_head(comments, pr_context.head_sha, action):
        return False, "同一 head 的修复请求已存在；跳过重复排队。"
    github_client.comment_issue(
        issue.number,
        build_rework_intent_comment(
            action=action,
            pr_branch=pr_branch,
            head_sha=pr_context.head_sha,
            execution_owner=execution_owner,
        ),
    )
    target_label = (
        config.labels.supervising if execution_owner == "supervisor" else config.labels.running
    )
    transition_issue_workflow_state(github_client, issue.number, config, target_label)
    detail = (
        "已在 supervising 阶段启动自动修复。"
        if execution_owner == "supervisor"
        else "已排队自动修复（post_pr_rework_requested）。"
    )
    return True, detail


# 供 API/CLI 层把 dataclass 投影序列化时保持字段命名一致（复用 _serialize）。
__all__ = [
    "BacklogCiPolicyError",
    "build_ci_delivery",
    "count_ci_repair_rounds",
    "enqueue_approved_auto_repair",
    "request_manual_ci_repair",
]
