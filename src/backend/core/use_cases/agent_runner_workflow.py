"""Agent Runner workflow state helpers.

提供 phase-agnostic 的 workflow label 互斥转换和 marker history 判断，
供 CI rework recovery、forbidden blocked resolution 等后续恢复任务复用。
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from backend.core.shared.interfaces.agent_runner import IGitHubClient
from backend.core.shared.models.agent_labels import is_human_controlled
from backend.core.shared.models.agent_runner import AppConfig, IssueSummary, ReviewEventMarker
from backend.core.use_cases.agent_runner_events import _parse_event_marker
from backend.core.use_cases.agent_runner_merge_authorization import can_auto_merge_issue

if TYPE_CHECKING:
    from backend.core.use_cases.agent_runner_claim_arbitration import ClaimBid

LEGACY_REVIEW_LABEL = "agent/review"


def workflow_state_labels(config: AppConfig) -> list[str]:
    """返回所有 durable workflow state labels。

    这些标签代表 Issue 的生命周期状态，状态切换时会从当前 labels 中
    移除其他 workflow labels，只保留目标标签。人工待办标签是独立维度，不在此集合中。
    """
    return [
        config.labels.ready,
        config.labels.running,
        config.labels.supervising,
        config.labels.review,
        LEGACY_REVIEW_LABEL,
        config.labels.failed,
        config.labels.blocked,
    ]


def is_issue_newly_blocked(
    issue_snapshot: IssueSummary,
    current_issue: IssueSummary,
    config: AppConfig,
) -> bool:
    """判断 open Issue 是否在本次执行开始后进入 blocked 状态。

    Args:
        issue_snapshot: 本次执行开始时读取的 Issue。
        current_issue: 刚从 GitHub 重新读取的 Issue。
        config: 当前运行配置。

    Returns:
        Issue 仍 open、当前带 blocked 标签且执行前没有该标签时返回 True。
    """
    return (
        current_issue.state.upper() == "OPEN"
        and config.labels.blocked in current_issue.labels
        and config.labels.blocked not in issue_snapshot.labels
    )


def issue_requires_human_review(issue: IssueSummary, config: AppConfig) -> bool:
    """判断自动审查通过后是否仍需要人工处理。

    Args:
        issue: 待判断的 GitHub Issue。
        config: 当前运行配置。

    Returns:
        未获自动合并授权时返回 True。
    """
    return not can_auto_merge_issue(issue, config)


def issue_matches_claim_authors(
    issue: IssueSummary,
    config: AppConfig,
    *,
    github_client: IGitHubClient | None = None,
) -> bool:
    """判断 Issue 是否命中当前 runner 配置的 ``claim_authors`` 归属白名单。

    默认 ``("@me",)`` 会自动解析当前托管客户端已登录账号，归属优先级为：
    1. Issue 已设置 ``assignees`` 时，以 ``assignees`` 为唯一归属依据（把他人发起的
       Issue 指派给自己后，由本机接管全流程，原发起人机器自动退出不再抢单）；
    2. Issue 未设置 ``assignees`` 时，回退到发起人 ``author``（默认谁提的谁的机器领）。

    配置为 ``("*",)`` 或空元组时放开不限制；若仅配置了 ``"@me"`` 但客户端无法提供
    登录身份（如单测替身），保守回退为放行。

    Args:
        issue: 待筛选的 GitHub/Gitea Issue。
        config: 当前仓库生效运行配置。
        github_client: 用于解析 ``"@me"`` 的托管客户端。

    Returns:
        允许自动认领/监督返回 ``True``，否则返回 ``False``。
    """
    normalized_entries = [
        entry.strip().lower() for entry in config.runner.claim_authors if entry.strip()
    ]
    if not normalized_entries or "*" in normalized_entries:
        return True
    allowed_logins = {entry for entry in normalized_entries if entry != "@me"}
    if "@me" in normalized_entries:
        viewer_login = (
            github_client.get_authenticated_login() if github_client is not None else None
        )
        if viewer_login and viewer_login.strip():
            allowed_logins.add(viewer_login.strip().lower())
        elif not allowed_logins:
            return True
    normalized_assignees = [
        assignee.strip().lower() for assignee in issue.assignees if assignee.strip()
    ]
    if normalized_assignees:
        return any(assignee in allowed_logins for assignee in normalized_assignees)
    return bool(issue.author and issue.author.strip().lower() in allowed_logins)


def build_transition_labels(
    current_labels: tuple[str, ...],
    config: AppConfig,
    target_label: str,
    *,
    human_review_required: bool = False,
) -> list[str]:
    """计算状态切换后的 labels 列表。

    规则：
    - 添加 target_label
    - 移除所有其他 durable workflow labels
    - 根据目标状态更新人工待办标签
    - 保留其他非 workflow labels（如 agent routing labels、type labels）

    Args:
        current_labels: 当前 Issue 的所有 labels
        config: 应用配置
        target_label: 目标 workflow state label
        human_review_required: 目标为自动审查通过时，是否仍需人工处理

    Returns:
        切换后应设置的完整 labels 列表
    """
    durable = set(workflow_state_labels(config))
    preserved = [
        label
        for label in current_labels
        if label not in durable and label != config.labels.human_review
    ]
    if target_label not in preserved:
        preserved.append(target_label)
    if target_label == config.labels.review and human_review_required:
        preserved.append(config.labels.human_review)
    return preserved


def transition_issue_workflow_state(
    github_client: IGitHubClient,
    issue_number: int,
    config: AppConfig,
    target_label: str,
    *,
    claim_holder: dict[str, str | int | None] | None = None,
) -> tuple[bool, list[str]]:
    """将 Issue 切换到目标 workflow state，保持 label 互斥。

    先读取当前 labels，计算应保留的非 workflow labels，然后执行更新。

    Args:
        github_client: GitHub 客户端
        issue_number: Issue 编号
        config: 应用配置
        target_label: 目标 workflow state label
        claim_holder: 本轮已确认的认领机器信息，随状态写入本地监控快照。

    Returns:
        (是否成功, 最终 labels 列表)。成功时返回更新后的 labels。
    """
    issue = github_client.get_issue(issue_number)
    if is_human_controlled(issue.labels):
        from backend.core.use_cases.agent_runner_claim_lease import ClaimLeaseLost

        raise ClaimLeaseLost(f"Issue #{issue_number} 已由人工接管，停止状态写回。")
    human_review_required = target_label == config.labels.review and issue_requires_human_review(
        issue, config
    )
    new_labels = build_transition_labels(
        issue.labels,
        config,
        target_label,
        human_review_required=human_review_required,
    )
    if set(new_labels) != set(issue.labels):
        github_client.edit_issue_labels(
            issue_number,
            add=new_labels,
            remove=[label for label in issue.labels if label not in new_labels],
        )
    from backend.core.use_cases.monitor_issue_refresh import record_transitioned_monitor_issue

    record_transitioned_monitor_issue(issue, new_labels, claim_holder=claim_holder)
    return True, new_labels


def synchronize_human_review_label(
    github_client: IGitHubClient,
    issue: IssueSummary,
    config: AppConfig,
) -> bool:
    """策略需要人工处理时，确保自动审查通过的 Issue 带人工待办标签。

    Args:
        github_client: 用于读取和更新 Issue 标签的 GitHub 客户端。
        issue: review 候选 Issue。
        config: 当前运行配置。

    Returns:
        本次是否新增了人工待办标签。
    """
    current_issue = github_client.get_issue(issue.number)
    if (
        is_human_controlled(current_issue.labels)
        or current_issue.state.upper() != "OPEN"
        or config.labels.review not in current_issue.labels
    ):
        return False

    label_present = config.labels.human_review in current_issue.labels
    label_required = issue_requires_human_review(current_issue, config)
    # 已存在的人工待办也可能来自 PRD 的 Human-Confirmed hold；自动合并授权
    # 不代表这类显式人工验收已完成，因此这里只补标签，不按策略清除已有标签。
    if not label_required or label_present:
        return False

    github_client.edit_issue_labels(
        issue.number,
        add=[config.labels.human_review],
    )
    return True


def find_latest_unconsumed_marker(
    comments: list[str],
    phase: str,
    completion_phases: set[str],
) -> ReviewEventMarker | None:
    """查找最近的、尚未被完成事件消费的指定 phase marker。

    从评论列表倒序扫描 event markers。如果找到目标 phase，则检查其后
    是否出现了 completion phases 中的任一 phase；若出现，则视为已消费。

    Args:
        comments: Issue 评论正文列表（按时间顺序）
        phase: 目标 marker phase（如 ``post_pr_rework_requested``）
        completion_phases: 表示消费完成的 phase 集合

    Returns:
        未消费的 marker，或 None
    """
    has_later_completion = False
    for comment_body in reversed(comments):
        marker = _parse_event_marker(comment_body)
        if marker is None:
            continue
        if marker.phase == phase:
            if has_later_completion:
                return None
            return marker
        if marker.phase in completion_phases:
            has_later_completion = True
    return None


@dataclass(frozen=True)
class BlockedClaim:
    """解除阻塞的执行器及其在仲裁胜出后、切换标签前的准入检查。"""

    agent: str
    on_won: Callable[[], None] | None = None


def claim_blocked_issue(
    github_client: IGitHubClient,
    issue_number: int,
    config: AppConfig,
    claim: BlockedClaim,
) -> tuple[IssueSummary, ClaimBid] | None:
    """持锁后仲裁解除阻塞，返回最新工单和同一次认领的凭据。

    Args:
        github_client: 工单端口。
        issue_number: 工单编号。
        config: 当前仓库配置。
        claim: 实际执行器及认领准入检查。

    Returns:
        赢家的工单快照及投标；标签已改变时返回空。

    Raises:
        ClaimArbitrationLost: 无法证明本进程赢得认领。
    """
    from backend.core.use_cases.agent_runner_claim_arbitration import arbitrate_first_claim

    before = github_client.get_issue(issue_number)
    if (
        is_human_controlled(before.labels)
        or before.state.upper() != "OPEN"
        or config.labels.blocked not in before.labels
        or config.labels.running in before.labels
        or not can_claim_cross_repository_issue(before, github_client, config, before)
    ):
        return None
    bid = arbitrate_first_claim(
        issue_number=issue_number,
        github_client=github_client,
        config=config,
        selected_agent=claim.agent,
        on_won=claim.on_won,
    )
    after = github_client.get_issue(issue_number)
    if (
        after.state.upper() == "OPEN"
        and config.labels.running in after.labels
        and config.labels.blocked not in after.labels
    ):
        return after, bid
    return None


def can_claim_cross_repository_issue(
    queued: IssueSummary,
    github_client: IGitHubClient,
    config: AppConfig,
    fresh: IssueSummary | None = None,
) -> bool:
    """在写入认领评论前核对跨仓依赖和当前执行授权。

    Args:
        queued: 排队时的工单快照。
        github_client: 当前仓库的读取端口。
        config: 工作流标签配置。
        fresh: 同一领取步骤中已回读的工单。

    Returns:
        依赖声明有变时暂停领取。跨仓工单还需确认队列授权未变且证据仍有效。
    """
    from backend.core.use_cases.agent_runner_dependencies import (
        evaluate_dependencies,
        parse_dependency_marker,
    )

    current = fresh if fresh is not None else github_client.get_issue(queued.number)
    if current.number != queued.number or current.state.upper() != "OPEN":
        return False
    if is_human_controlled(current.labels):
        return False
    declared = parse_dependency_marker(queued.body)
    if parse_dependency_marker(current.body) != declared:
        return False
    if declared is None:
        return True
    if declared.has_unsupported_references:
        return False
    if not declared.references:
        return True

    states = set(workflow_state_labels(config))
    return (
        config.labels.running not in current.labels
        and states.intersection(current.labels) == states.intersection(queued.labels)
        and evaluate_dependencies(declared, github_client, config.labels).satisfied
    )
