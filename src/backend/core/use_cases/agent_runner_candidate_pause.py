"""在候选来源不可用或发生漂移时暂停跨仓 Stack 任务。"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from backend.core.shared.interfaces.agent_runner import IGitHubClient, IProcessRunner
from backend.core.shared.models.agent_runner import AppConfig, DependencyVerdict, IssueSummary
from backend.core.use_cases.agent_runner_dependencies import (
    evaluate_dependencies,
    mark_dependency_waiting,
    parse_dependency_marker,
)
from backend.core.use_cases.cross_repo_candidate_gates import reconcile_cross_repo_stack_pause
from backend.core.use_cases.cross_repo_candidate_policy import is_cross_repo_stack


@dataclass(frozen=True)
class CandidatePauseRequest:
    """暂停候选任务并将其恢复到 waiting 所需的上下文。"""

    repo_path: Path
    issue: IssueSummary
    github_client: IGitHubClient
    process_runner: IProcessRunner
    config: AppConfig


def pause_cross_repo_stack(request: CandidatePauseRequest, verdict: DependencyVerdict) -> None:
    """清理本任务候选资源并把 Issue 标记为等待依赖恢复。"""
    issue = request.issue
    github_client = request.github_client
    labels = request.config.labels
    reconcile_cross_repo_stack_pause(
        request.repo_path, issue, github_client, request.process_runner
    )
    github_client.edit_issue_labels(
        issue.number,
        add=[labels.ready, labels.waiting],
        remove=[labels.running, labels.failed, labels.supervising],
    )
    mark_dependency_waiting(
        issue=github_client.get_issue(issue.number),
        verdict=verdict,
        github_client=github_client,
        labels_config=labels,
        dry_run=False,
    )


def pause_if_cross_repo_dependency_lost(request: CandidatePauseRequest) -> bool:
    """复核声明；候选依赖不满足时暂停任务并返回 ``True``。"""
    github_client = request.github_client
    issue = github_client.get_issue(request.issue.number)
    declaration = parse_dependency_marker(issue.body)
    if not is_cross_repo_stack(declaration):
        return False
    verdict = evaluate_dependencies(declaration, github_client, request.config.labels)
    if verdict.satisfied:
        return False
    pause_cross_repo_stack(request, verdict)
    return True
