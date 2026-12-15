"""Issue 工作流选择与来源授权。"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from backend.core.shared.interfaces.agent_runner import (
    IContentGenerator,
    IGitHubClient,
    IProcessRunner,
)
from backend.core.shared.models.agent_runner import AppConfig, IssueSummary
from backend.core.shared.models.workflow import WorkflowDefinition
from backend.core.use_cases.workflow_definitions import WorkflowDefinitionService

_WORKFLOW_LABEL_PREFIX = "kc:workflow/"
_WRITE_PERMISSIONS = frozenset({"admin", "maintain", "write"})


@dataclass(frozen=True)
class WorkflowSelection:
    """一次新运行解析出的工作流与来源。"""

    definition: WorkflowDefinition
    source: str


def resolve_issue_workflow(
    *,
    repository_root: Path,
    config: AppConfig,
    issue: IssueSummary,
    github_client: IGitHubClient,
    definition_service: WorkflowDefinitionService,
) -> WorkflowSelection | None:
    """按工单覆盖、仓库默认顺序解析新 Issue 的持久工作流。

    Args:
        repository_root: 目标仓库根目录。
        config: 已合并的仓库配置。
        issue: 从 GitHub 读取的当前工单。
        github_client: 当前仓库 GitHub 客户端。
        definition_service: 工作流定义读取与验证服务。

    Returns:
        命中时返回定义与来源；无配置时返回 ``None``，由调用方沿用原生命周期。

    Raises:
        ValueError: 标签冲突、标签未经授权或配置的定义无效。
    """
    workflow_labels = sorted(
        label for label in issue.labels if label.startswith(_WORKFLOW_LABEL_PREFIX)
    )
    if len(workflow_labels) > 1:
        raise ValueError(
            f"Issue #{issue.number} 存在多个工作流覆盖标签：{', '.join(workflow_labels)}；"
            "请只保留一个后重试。"
        )
    if workflow_labels:
        label_name = workflow_labels[0]
        workflow_id = label_name.removeprefix(_WORKFLOW_LABEL_PREFIX)
        if not workflow_id:
            raise ValueError(f"Issue #{issue.number} 的工作流覆盖标签缺少 ID：{label_name}。")
        actor_permission = github_client.get_issue_label_actor_permission(issue.number, label_name)
        if actor_permission is None:
            raise ValueError(
                f"无法核实 Issue #{issue.number} 的 {label_name} 标签添加者；"
                "请由有仓库写权限的维护者重新设置该标签。"
            )
        actor, permission = actor_permission
        if permission not in _WRITE_PERMISSIONS:
            raise ValueError(
                f"Issue #{issue.number} 的 {label_name} 标签由 {actor} 添加，"
                f"但无法确认其仓库写权限（{permission}）；请由维护者重新设置标签。"
            )
        definition = definition_service.validate(repository_root, workflow_id)
        _require_issue_entry(definition, issue.number)
        return WorkflowSelection(definition=definition, source="issue_label")

    default_workflow_id = getattr(config, "default_workflow_id", None)
    if default_workflow_id is None:
        return None
    definition = definition_service.validate(repository_root, default_workflow_id)
    _require_issue_entry(definition, issue.number)
    return WorkflowSelection(definition=definition, source="repository_default")


def _require_issue_entry(definition: WorkflowDefinition, issue_number: int | None = None) -> None:
    """确保 Issue 自动启动的工作流从现有认领能力开始。"""
    incoming_node_ids = {edge.target for edge in definition.edges}
    entry_nodes = [node for node in definition.nodes if node.id not in incoming_node_ids]
    if len(entry_nodes) != 1 or entry_nodes[0].capability != "runner.claim":
        issue_context = f"Issue #{issue_number} 选择的" if issue_number is not None else "所选"
        raise ValueError(
            f"{issue_context}工作流 {definition.id} 必须以唯一的 "
            "runner.claim 入口开始；请修复该定义后重试。"
        )


def start_selected_issue_workflow(
    *,
    repository_id: str,
    repository_root: Path,
    config: AppConfig,
    issue: IssueSummary,
    github_client: IGitHubClient,
    process_runner: IProcessRunner,
    content_generator: IContentGenerator | None,
    current_commit: str | None,
    selection: WorkflowSelection,
) -> int:
    """冻结选择并推进 Issue 绑定的持久工作流。"""
    from backend.core.use_cases.agent_runner_factory import (
        WorkflowRuntimeContext,
        create_runner_recovery_store,
        create_workflow_execution_service,
    )
    from backend.core.shared.models.workflow import WorkflowRunState

    runtime_context = WorkflowRuntimeContext(
        repository_id=repository_id,
        repository_root=repository_root,
        config=config,
        issue=issue,
        github_client=github_client,
        process_runner=process_runner,
        recovery_store=create_runner_recovery_store(),
        content_generator=content_generator,
    )
    execution_service = create_workflow_execution_service(runtime_context)
    workflow_run = execution_service.start_run(
        repository_id=repository_id,
        issue_number=issue.number,
        workflow_definition=selection.definition,
        trigger_inputs={
            "issue_number": issue.number,
            "title": issue.title,
            "body": issue.body,
            "url": issue.url,
            "labels": list(issue.labels),
        },
        selection_source=selection.source,
        explicit_invocation_overrides={"workflow_selection_source": selection.source},
        current_commit=current_commit,
    )
    completed_run = execution_service.process_run(workflow_run.run_id, repository_root)
    if completed_run.state in {
        WorkflowRunState.SUCCEEDED,
        WorkflowRunState.WAITING,
        WorkflowRunState.PENDING,
        WorkflowRunState.RUNNING,
    }:
        return 0
    return 1


__all__ = ["WorkflowSelection", "resolve_issue_workflow", "start_selected_issue_workflow"]
