"""工作流能力适配器共用的运行时依赖。"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from backend.core.shared.interfaces.agent_runner import (
    IContentGenerator,
    IGitHubClient,
    IProcessRunner,
)
from backend.core.shared.interfaces.runner_recovery import IRunnerRecoveryStore
from backend.core.shared.models.agent_runner import AppConfig, IssueSummary


@dataclass(frozen=True)
class WorkflowRuntimeContext:
    """一项工作流运行可复用的仓库与平台依赖。"""

    repository_id: str
    repository_root: Path
    config: AppConfig
    issue: IssueSummary
    github_client: IGitHubClient
    process_runner: IProcessRunner
    recovery_store: IRunnerRecoveryStore | None = None
    content_generator: IContentGenerator | None = None


def is_unknown_workflow_write(error: Exception) -> bool:
    """识别只能通过既有恢复账本核对的外部写入结果。"""
    return error.__class__.__name__ in {
        "GitHubOperationOutcomeUnknownError",
        "GitHubOperationInProgressError",
    }


__all__ = ["WorkflowRuntimeContext", "is_unknown_workflow_write"]
