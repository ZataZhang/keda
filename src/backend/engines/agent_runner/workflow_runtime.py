"""工作流能力适配器共用的运行时依赖。"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from backend.core.shared.interfaces.agent_runner import (
    GitHubOperationInProgressError,
    GitHubOperationOutcomeUnknownError,
    IContentGenerator,
    IGitHubClient,
    IProcessRunner,
)
from backend.core.shared.interfaces.runner_recovery import IRunnerRecoveryStore
from backend.core.shared.models.agent_model_preset import (
    AgentModelPreset,
    ModelSelection,
    resolve_model_selection,
)
from backend.core.shared.models.agent_runner import AppConfig, IssueSummary, PullRequestContext


@dataclass(frozen=True)
class WorkflowRuntimeContext:
    """一项工作流运行可复用的仓库与平台依赖。"""

    repository_id: str
    repository_root: Path
    config: AppConfig
    issue: IssueSummary | None
    github_client: IGitHubClient | None
    process_runner: IProcessRunner
    recovery_store: IRunnerRecoveryStore | None = None
    content_generator: IContentGenerator | None = None
    on_claimed: Callable[[], None] | None = None
    supervision_locked: bool = False
    published_pr: PullRequestContext | None = None
    recovered_execution_id: str | None = None


def restore_workflow_implementation_preset(
    config: AppConfig, invocation_overrides: dict[str, object]
) -> AppConfig:
    """按持久运行快照恢复一次性实现预设，并兼容旧的仅保存旗标的记录。

    Args:
        config: 当前阶段读到的仓库配置。
        invocation_overrides: 本次工作流持久保存的命令行覆盖。

    Returns:
        已恢复一次性绑定的阶段配置。
    """
    frozen_preset = invocation_overrides.get("resolved_preset")
    if isinstance(frozen_preset, dict):
        preset = AgentModelPreset(**frozen_preset)
    else:
        preset_name = invocation_overrides.get("preset")
        if not isinstance(preset_name, str) or not preset_name:
            return config
        model_name = invocation_overrides.get("model")
        reasoning_effort = invocation_overrides.get("reasoning_effort")
        selection = resolve_model_selection(
            preset_name,
            config,
            model_override=model_name if isinstance(model_name, str) else None,
            effort_override=reasoning_effort if isinstance(reasoning_effort, str) else None,
        )
        preset = AgentModelPreset(
            agent=selection.agent,
            model=selection.model,
            reasoning_effort=selection.reasoning_effort,
        )
    return config.with_one_shot_model_preset(preset, anchored_stage="implementation")


def is_unknown_workflow_write(error: Exception) -> bool:
    """识别只能通过既有恢复账本核对的外部写入结果。"""
    cause: BaseException | None = error
    while cause is not None:
        if isinstance(cause, (GitHubOperationOutcomeUnknownError, GitHubOperationInProgressError)):
            return True
        cause = cause.__cause__
    return False


__all__ = ["WorkflowRuntimeContext", "is_unknown_workflow_write"]


def workflow_model_selection(config_snapshot: dict[str, object]) -> ModelSelection | None:
    """从持久化的有效配置重建实际模型选择。"""
    agent_name = config_snapshot.get("agent")
    model_name = config_snapshot.get("model")
    effort_name = config_snapshot.get("reasoning_effort")
    preset_name = config_snapshot.get("preset")
    if not isinstance(agent_name, str):
        return None
    if model_name is None and effort_name is None:
        return None
    return ModelSelection(
        agent=agent_name,
        model=model_name if isinstance(model_name, str) else None,
        reasoning_effort=effort_name if isinstance(effort_name, str) else None,
        preset_name=preset_name if isinstance(preset_name, str) else "",
    )
