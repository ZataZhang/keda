"""将已发布的 PR 接入持久监督图，沿用交付模板的监督和修复边。"""

from __future__ import annotations

import logging
from pathlib import Path

from backend.core.shared.interfaces.agent_runner import IGitHubClient, IProcessRunner
from backend.core.shared.models.agent_runner import AppConfig, IssueSummary, PullRequestContext
from backend.core.shared.models.workflow import (
    WorkflowDefinition,
    WorkflowEdge,
    WorkflowNode,
    WorkflowNodeKind,
    WorkflowRunState,
)


def supervision_graph() -> WorkflowDefinition:
    """PR 已完成发布，只导入交付模板中的后续节点和连接。"""
    from backend.core.use_cases.agent_runner_factory import create_workflow_definition_service

    template = create_workflow_definition_service().builtin("delivery")
    # 只投影发布后的子图，复核和人工交接沿用模板选择的目标。
    retained = {"wait_for_ci"}
    pending = list(retained)
    while pending:
        source = pending.pop()
        for edge in template.edges:
            if edge.source == source and edge.target != "publish" and edge.target not in retained:
                retained.add(edge.target)
                pending.append(edge.target)
    entry = WorkflowNode(
        id="handoff",
        name="接续已发布的 PR",
        kind=WorkflowNodeKind.TOOL,
        capability="runner.pr_handoff",
        inputs={"issue_number": {"source": "trigger"}},
    )
    nodes = [entry]
    for node in template.nodes:
        if node.id in retained:
            if node.capability in {"runner.post_pr_supervisor", "runner.monitor_ci"}:
                node = node.model_copy(
                    update={"inputs": {key: {"source": "trigger"} for key in node.inputs}}
                )
            if node.capability == "runner.repair_pr":
                # 默认两轮同步、两轮代码修复，另留一次明确报告耗尽。
                node = node.model_copy(update={"max_activations": max(node.max_activations, 5)})
            nodes.append(node)
    return WorkflowDefinition(
        id="pr-supervision",
        revision=template.revision,
        trigger="published_pr",
        nodes=tuple(nodes),
        edges=(
            WorkflowEdge(source="handoff", on_result="confirmed", target="supervisor"),
            *(
                edge.model_copy(update={"source": "handoff"})
                for edge in template.edges
                if edge.source == "wait_for_ci" and edge.on_result == "unchanged_success"
            ),
            *(
                edge
                for edge in template.edges
                if edge.source in retained and edge.target in retained
            ),
        ),
    )


def start_published_pr_supervision(
    *,
    issue: IssueSummary,
    worktree_path: Path,
    config: AppConfig,
    github_client: IGitHubClient,
    process_runner: IProcessRunner,
    pr_context: PullRequestContext,
    supervisor_agent: str,
    executor_agent: str | None = None,
    repo_id: str | None = None,
    delivery_run_id: str | None = None,
) -> None:
    """只为已核实的发布结果建图，禁止重新执行构建和发布。

    Args:
        issue: 当前工单。
        worktree_path: 已核对的工单工作树。
        config: 当前仓库配置。
        github_client: 远端工单端口。
        process_runner: 进程执行端口。
        pr_context: 已核对的 PR 身份及提交。
        supervisor_agent: 指定监督者。
        executor_agent: 原实现者。
        repo_id: 仓库标识。
        delivery_run_id: 首次交接的交付运行编号，独立恢复时可为空。
    """
    from backend.core.use_cases.agent_runner_factory import (
        WorkflowRuntimeContext,
        create_workflow_execution_service,
        create_workflow_run_store,
    )

    pr_number = pr_context.number or int(pr_context.pr_url.rstrip("/").rsplit("/", 1)[-1])
    if delivery_run_id:
        parent = create_workflow_run_store().get_run(delivery_run_id)
        if (
            not parent
            or parent.workflow_id != "delivery"
            or parent.selection_source != "builtin_default"
            or parent.issue_number != issue.number
            or (repo_id and parent.repository_id != repo_id)
        ):
            raise ValueError("监督交接与交付主运行不匹配。")
        repo_id = parent.repository_id
    runtime = WorkflowRuntimeContext(
        repository_id=repo_id or worktree_path.name,
        repository_root=worktree_path,
        issue=issue,
        config=config,
        github_client=github_client,
        process_runner=process_runner,
        recovery_store=getattr(github_client, "recovery_store", None),
        supervision_locked=delivery_run_id is None,
        published_pr=pr_context,
    )
    service = create_workflow_execution_service(runtime)
    run = service.start_run(
        repository_id=runtime.repository_id,
        issue_number=None if delivery_run_id else issue.number,
        workflow_definition=supervision_graph(),
        selection_source="builtin_default" if delivery_run_id else "publication_recovery",
        trigger_inputs={
            "issue_number": issue.number,
            "external_id": pr_number,
            "builder_agent": executor_agent,
            "pr_branch": pr_context.branch,
            # 修复提交会推进 current_commit，保留监督接手时的发布版本供时间线关联。
            "published_head": pr_context.head_sha,
            **({"parent_run_id": delivery_run_id} if delivery_run_id else {}),
            "supervisor_agent": supervisor_agent,
        },
        current_commit=pr_context.head_sha,
    )
    if delivery_run_id:
        from backend.core.use_cases.delivery_supervision import DeliverySupervision
        from backend.core.use_cases.workflow_bound_steps import bind_supervision

        bind_supervision(delivery_run_id, run.run_id, DeliverySupervision(runtime))
        return
    completed = service.process_run(run.run_id, worktree_path, propagate_failure=True)
    if completed.state == WorkflowRunState.NEEDS_RECONCILIATION:
        logging.getLogger(__name__).warning(
            "PR #%d 发布状态待核对，运行 %s。", pr_number, run.run_id
        )
