"""Issue 工作流选择与来源授权。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING
from pathlib import Path

from backend.core.shared.interfaces.agent_runner import IGitHubClient
from backend.core.shared.models.agent_runner import AppConfig, IssueSummary
from backend.core.shared.models.workflow import WorkflowDefinition, WorkflowRun
from backend.core.use_cases.workflow_definitions import WorkflowDefinitionService
from backend.core.use_cases.workflow_bound_steps import builtin_delivery_definition

if TYPE_CHECKING:
    from backend.core.use_cases.agent_runner_orchestration_models import RunOnceRequest
    from backend.core.use_cases.agent_runner_factory import WorkflowRuntimeContext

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
    manual_id: str | None = None,
    prd_target: bool = False,
) -> WorkflowSelection:
    """按显式选择、工单覆盖、仓库默认和内置模板解析新 Issue 的持久工作流。

    Args:
        repository_root: 目标仓库根目录。
        config: 已合并的仓库配置。
        issue: 从 GitHub 读取的当前工单。
        github_client: 当前仓库 GitHub 客户端。
        definition_service: 工作流定义读取与验证服务。
        manual_id: 本次明确指定的工作流。
        prd_target: PRD 定向入口只使用内置交付模板。

    Returns:
        已验证的定义与来源。

    Raises:
        ValueError: 标签冲突、标签未经授权或配置的定义无效。
    """
    if prd_target:
        return WorkflowSelection(builtin_delivery_definition(), "builtin_default")
    if manual_id is not None:
        definition = definition_service.validate(repository_root, manual_id)
        _require_issue_entry(definition, issue.number)
        return WorkflowSelection(definition, "manual")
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
        return WorkflowSelection(builtin_delivery_definition(), "builtin_default")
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


def recovery_workflow(issue_kind: str) -> WorkflowSelection:
    """已认领任务只能从已核实的恢复场景进入，未知场景拒绝发布。"""
    names = {
        "running_publish_recovery": "recovery",
        "direct_pr_cleanup": "recovery",
        "blocked_resolution": "blocked",
        "running_rework": "rework",
    }
    if issue_kind not in names:
        raise ValueError(f"未知工单恢复场景：{issue_kind}")
    return WorkflowSelection(builtin_delivery_definition(names[issue_kind]), "builtin_default")


def select_queue_workflow(
    request: RunOnceRequest, issue: IssueSummary, issue_kind: str = "ready"
) -> WorkflowSelection:
    """预览与实际调度共用队列选择和参数冲突判定。

    Args:
        request: 已解析的队列请求。
        issue: 当前工单快照。

    Returns:
        完成定义校验和入口约束检查的选择。
    """
    from backend.core.use_cases.agent_runner_factory import create_workflow_definition_service
    from backend.core.shared.models.publish_stage import PublishStage

    if issue_kind != "ready":
        return recovery_workflow(issue_kind)

    selection = resolve_issue_workflow(
        repository_root=request.repo_path,
        config=request.config,
        issue=issue,
        github_client=request.github_client,
        definition_service=create_workflow_definition_service(),
        prd_target=request.prd_target,
    )
    if selection.source != "builtin_default" and (
        request.aggregate_pr
        or request.takeover_requested
        or request.publish_stage != PublishStage.NORMAL
    ):
        raise ValueError(
            f"Issue #{issue.number} 选择的工作流 {selection.definition.id} "
            "不能与聚合发布、发布旁路或接管同时使用。"
        )
    return selection


def start_selected_issue_workflow(
    runtime: WorkflowRuntimeContext,
    selection: WorkflowSelection,
    invocation_overrides: dict[str, object] | None = None,
    *,
    prd_target: bool = False,
) -> WorkflowRun:
    """从同一入口冻结工单、选择和调用覆盖，再推进持久运行。

    Args:
        runtime: 已完成准入检查的工单运行环境。
        selection: 经校验的工作流与来源。
        invocation_overrides: 此次执行的显式配置。
        prd_target: 是否由 PRD 路径定向启动。

    Returns:
        首次推进后的持久运行。
    """
    from backend.core.use_cases.agent_runner_factory import create_workflow_execution_service

    issue = runtime.issue
    if issue is None:
        raise ValueError("启动工单工作流需要 Issue。")
    commit_result = runtime.process_runner.run(
        ["git", "rev-parse", "HEAD"], cwd=runtime.repository_root, check=False
    )
    service = create_workflow_execution_service(runtime)
    workflow_run = service.start_run(
        repository_id=runtime.repository_id,
        issue_number=issue.number,
        workflow_definition=selection.definition,
        trigger_inputs={
            "issue_number": issue.number,
            "title": issue.title,
            "body": issue.body,
            "url": issue.url,
            "labels": list(issue.labels),
            "prd_target": prd_target,
        },
        selection_source=selection.source,
        explicit_invocation_overrides=invocation_overrides,
        current_commit=commit_result.stdout.strip() if commit_result.return_code == 0 else None,
    )
    return service.process_run(
        workflow_run.run_id,
        runtime.repository_root,
        propagate_failure=runtime.on_claimed is not None,
    )


__all__ = ["WorkflowSelection", "resolve_issue_workflow", "start_selected_issue_workflow"]
