"""工作树交付的停机、互斥及归属恢复测试。"""

from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.core.shared.interfaces.workflow import WorkflowIssueActiveError
from backend.core.shared.models.workflow import WorkflowRunState
from backend.core.use_cases import agent_runner_factory
from backend.core.use_cases.run_agent_repositories_once import process_resumable_workflows
from backend.core.use_cases.workflow_bound_steps import (
    DeliveryTarget,
    run_bound_steps,
    builtin_delivery_definition,
    _delivery_capabilities,
)
from backend.core.use_cases.workflow_execution import WorkflowExecutionService
from backend.infrastructure.persistence.console_store_workflows import SqliteWorkflowRunStore
from tests.support.agent_runner import make_ready_issue


def test_orphaned_delivery_is_not_replayed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """持有进程退出后只允许核对，不能新建第二次认领。"""
    store = SqliteWorkflowRunStore(tmp_path / "runs.db")
    monkeypatch.setattr(agent_runner_factory, "create_workflow_run_store", lambda: store)
    graph = builtin_delivery_definition()
    service = WorkflowExecutionService(store, _delivery_capabilities(graph), {})

    def start():
        return service.start_run(
            repository_id="fixture",
            issue_number=42,
            workflow_definition=graph,
            trigger_inputs={"issue_number": 42},
            selection_source="builtin_default",
        )

    run = start()
    assert store.claim_run(run.run_id)
    claim = store.claim_next_execution(run.run_id)
    assert claim
    store.start_attempt(claim.execution_id, None, None)

    def poll():
        return process_resumable_workflows(
            context=SimpleNamespace(repo_id="fixture", repo_path=tmp_path, config=None),
            github_client=object(),
            process_runner=object(),
            content_generator=None,
        )

    assert poll() == {42}
    assert store.get_run(run.run_id).state == WorkflowRunState.RUNNING
    store.release_run(run.run_id)
    assert poll() == {42}
    assert store.get_run(run.run_id).state == WorkflowRunState.NEEDS_RECONCILIATION
    assert [attempt.state for attempt in store.list_attempts(run.run_id)] == ["unknown"]
    with pytest.raises(WorkflowIssueActiveError):
        start()


def test_owned_graph_interrupt_does_not_publish(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """键盘中断必须停止后继操作并留下可核对的运行。"""
    store = SqliteWorkflowRunStore(tmp_path / "runs.db")
    monkeypatch.setattr(agent_runner_factory, "create_workflow_run_store", lambda: store)

    def interrupt():
        raise KeyboardInterrupt()

    def forbidden():
        pytest.fail("中断后不应进入复审或发布")

    with pytest.raises(KeyboardInterrupt):
        run_bound_steps(
            "publication",
            {"push": interrupt, "review": forbidden, "publish": forbidden},
            request=DeliveryTarget(make_ready_issue(), tmp_path, "fixture"),
        )
    (run,) = store.list_runs()
    assert run.state == WorkflowRunState.NEEDS_RECONCILIATION
    assert [step.node_id for step in store.list_executions(run.run_id)] == ["push"]


@pytest.mark.parametrize(
    ("stage", "node_id", "invalid"),
    [
        ("commit", "check", -1),
        ("commit", "verifier", 0),
        ("commit", "verifier", True),
        ("commit", "implement", "  "),
        ("diagnosis", "diagnose", None),
    ],
)
def test_invalid_stage_parameter_rejected_before_execution(stage, node_id, invalid):
    """类型和取值范围由能力契约约束，缺失策略时不能静默回退。"""
    graph = agent_runner_factory.load_delivery_steps(stage)
    node = next(node for node in graph.nodes if node.id == node_id)
    if invalid is None:
        node.parameters.clear()
    else:
        node.parameters[next(iter(node.parameters))] = invalid
    with pytest.raises(ValueError):
        _delivery_capabilities(graph)
