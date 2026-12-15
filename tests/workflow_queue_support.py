"""队列测试使用真实工作流、SQLite 和选人逻辑，仅替换认领及实现的外部调用。"""

from __future__ import annotations

from collections.abc import Callable

import pytest

from backend.core.use_cases.workflow_definitions import WorkflowDefinitionService
from backend.core.use_cases.workflow_execution import WorkflowExecutionOutcome
from backend.engines.agent_runner.workflow_capability_executors import WorkflowCapabilityAdapter


def stub_queue_implementation(monkeypatch: pytest.MonkeyPatch, invoke: Callable[..., None]) -> None:
    """以认领与实现两个节点验证队列行为，避免触碰外部仓库。"""
    from backend.core.use_cases import workflow_selection

    original = WorkflowDefinitionService.builtin

    def reduced_graph(service, template_id):
        definition = original(service, template_id)
        assert template_id == "delivery"
        return definition.model_copy(
            update={
                "nodes": tuple(
                    node.model_copy(update={"retry_budget": 0})
                    for node in definition.nodes
                    if node.id in {"claim", "implement"}
                ),
                "edges": tuple(edge for edge in definition.edges if edge.source == "claim"),
            }
        )

    def claim(adapter, _context):
        if adapter._runtime.on_claimed:
            adapter._runtime.on_claimed()
        return WorkflowExecutionOutcome(result="claimed", outputs={})

    def implement(adapter, _context, settings, _config):
        invoke(issue=adapter._runtime.issue, agent=settings["agent"])
        return WorkflowExecutionOutcome(result="success", outputs={"effective_agent": settings})

    from backend.core.use_cases.agent_runner_factory import create_workflow_definition_service

    def select_test_graph(request, issue, issue_kind):
        return workflow_selection.WorkflowSelection(
            reduced_graph(create_workflow_definition_service(), "delivery"), "repository_default"
        )

    monkeypatch.setattr(workflow_selection, "select_queue_workflow", select_test_graph)
    monkeypatch.setattr(WorkflowCapabilityAdapter, "_claim_issue", claim)
    monkeypatch.setattr(WorkflowCapabilityAdapter, "_run_agent", implement)
