"""按队列标签收集监控候选工单。"""

from __future__ import annotations

import logging

from backend.core.shared.models.agent_labels import HUMAN_TAKEN_OVER
from backend.core.shared.interfaces.agent_runner import IGitHubClient
from backend.core.shared.models.agent_runner import AppConfig, IssueSummary

_logger = logging.getLogger(__name__)


def collect_queue_issues(
    *,
    config: AppConfig,
    github_client: IGitHubClient,
    limit_per_label: int = 30,
    scan_errors: list[str] | None = None,
) -> list[IssueSummary]:
    """按标签分别查询并去重，单个标签失败时保留其他查询结果。"""
    seen_numbers: set[int] = set()
    collected: list[IssueSummary] = []
    queue_labels = (
        config.labels.ready,
        config.labels.waiting,
        config.labels.running,
        config.labels.supervising,
        config.labels.review,
        config.labels.failed,
        config.labels.blocked,
        HUMAN_TAKEN_OVER,
    )
    for label in queue_labels:
        try:
            issues = github_client.list_ready_issues(label, limit_per_label)
        except Exception as exc:  # noqa: BLE001 - keep monitoring resilient.
            _logger.info("Queue scan failed for label %s: %s", label, exc)
            if scan_errors is not None:
                scan_errors.append(f"标签 {label}：{exc}")
            continue
        for issue in issues:
            if issue.number in seen_numbers:
                continue
            seen_numbers.add(issue.number)
            collected.append(issue)
    return collected
