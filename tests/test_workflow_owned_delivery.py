"""工作树交付的停机、互斥及归属恢复测试。"""

from dataclasses import replace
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


def test_needs_reconciliation_run_releases_only_verified_direct_handoff(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """未知工作流仍隔离；可信未完成直发交接可进入 cleanup-only 队列。"""
    store = SqliteWorkflowRunStore(tmp_path / "runs.db")
    monkeypatch.setattr(agent_runner_factory, "create_workflow_run_store", lambda: store)
    graph = builtin_delivery_definition()
    service = WorkflowExecutionService(store, _delivery_capabilities(graph), {})
    run = service.start_run(
        repository_id="fixture",
        issue_number=42,
        workflow_definition=graph,
        trigger_inputs={"issue_number": 42},
        selection_source="builtin_default",
    )
    claim = store.claim_next_execution(run.run_id)
    assert claim
    attempt = store.start_attempt(claim.execution_id, None, None)
    store.mark_needs_reconciliation(
        claim.execution_id,
        "主图成功后交接结果未知。",
        attempt_id=attempt.attempt_id,
    )

    class _GitHub:
        def get_issue(self, _issue_number: int):
            return make_ready_issue()

    monkeypatch.setattr(
        "backend.core.use_cases.agent_runner_issue_admission._has_published_direct_pr_handoff",
        lambda _client, _issue: True,
    )
    recovered_issues = process_resumable_workflows(
        context=SimpleNamespace(repo_id="fixture", repo_path=tmp_path, config=None),
        github_client=_GitHub(),
        process_runner=object(),
        content_generator=None,
    )
    assert recovered_issues == frozenset()
    assert store.get_run(run.run_id).state is WorkflowRunState.NEEDS_RECONCILIATION

    operations = {
        "claim": lambda: "closed",
        "reuse": lambda: pytest.fail("Cleanup-only recovery must not inspect/reuse a commit."),
        "publish": lambda: pytest.fail("Cleanup-only recovery must not publish."),
    }
    issue = replace(make_ready_issue(), number=42)
    with pytest.raises(WorkflowIssueActiveError):
        run_bound_steps(
            "recovery",
            operations,
            request=DeliveryTarget(issue, tmp_path, "fixture"),
        )

    run_bound_steps(
        "recovery",
        operations,
        request=DeliveryTarget(issue, tmp_path, "fixture", cleanup_only=True),
    )
    runs = store.list_runs()
    assert len(runs) == 2
    cleanup_run = next(saved_run for saved_run in runs if saved_run.run_id != run.run_id)
    assert cleanup_run.state is WorkflowRunState.SUCCEEDED
    assert cleanup_run.trigger_inputs["direct_pr_cleanup_only"] is True
    assert store.get_run(run.run_id).state is WorkflowRunState.NEEDS_RECONCILIATION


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
            {
                "push": interrupt,
                "review": forbidden,
                "final_verify": forbidden,
                "repair": forbidden,
                "publish": forbidden,
            },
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


@pytest.mark.parametrize(
    "overrides",
    [
        {"implement": {"recovery_policy": {"max_repairs": True}}},
        {"implement": {"recovery_policy": {"max_interruptions": -1}}},
        {"implement": {"recovery_policy": {"fresh_session_after": 0}}},
        {"implement": {"recovery_policy": {"missing_key": "unknown"}}},
        {"prd": {"implementation_instructions": "  "}},
        {"prd": {"repair_decision": {"actions": ["pass", "delegate"]}}},
        {"prd": {"capability": "tool.command"}},
        {"evidence": {"writes_remote": True}},
        {"edges": []},
    ],
)
def test_commit_override_rejects_invalid_policy(tmp_path, monkeypatch, overrides):
    """本机只读参数入口拒绝改图、写权限与非法阈值，不影响其他图。"""
    import json

    from backend.core.shared.models.product_identity import state_home

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    path = state_home() / "workflow-overrides" / "commit-stages.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(overrides), encoding="utf-8")
    with pytest.raises(ValueError):
        agent_runner_factory.load_delivery_steps("commit")
    assert agent_runner_factory.load_delivery_steps("delivery").id == "delivery"


@pytest.mark.parametrize(
    "policy",
    [
        {"max_rounds": 0},
        {"max_rounds": True},
        {"wait_seconds": -1},
        {"stalled_after": 0},
        {"allow_switch": "yes"},
        {"command": "git push"},
    ],
)
def test_invalid_diagnosis_policy_rejected(tmp_path, monkeypatch, policy):
    """本机策略只接受受控的类型和预算。"""
    import json
    from backend.core.shared.models.product_identity import state_home

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    path = state_home() / "workflow-overrides" / "diagnosis.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"diagnose": {"policy": policy}}), encoding="utf-8")
    with pytest.raises(ValueError):
        agent_runner_factory.load_delivery_steps("diagnosis")
    path.write_text('{"diagnose":{"policy":{"max_rounds":2}}}', encoding="utf-8")
    assert (
        agent_runner_factory.load_delivery_steps("diagnosis")
        .nodes[0]
        .parameters["policy"]["max_rounds"]
        == 2
    )


def test_claim_blocker_survives_terminal_failure(tmp_path, monkeypatch):
    """无失败出边时也要保留认领失败来源，后续节点不得执行。"""
    from backend.core.use_cases.agent_runner_prd_activity import PrdActivityConflictError
    from backend.core.use_cases.delivery_node_record import record_delivery_outputs

    store = SqliteWorkflowRunStore(tmp_path / "runs.db")
    monkeypatch.setattr(agent_runner_factory, "create_workflow_run_store", lambda: store)

    def locked():
        record_delivery_outputs(framework_blocker="activity_lock")
        raise PrdActivityConflictError("busy")

    with pytest.raises(PrdActivityConflictError):
        run_bound_steps(
            "delivery",
            {
                "claim": locked,
                **dict.fromkeys(
                    ("prepare", "reuse", "existing", "implement", "publish"), pytest.fail
                ),
            },
            request=DeliveryTarget(make_ready_issue(), tmp_path, "fixture"),
        )
    (run,) = store.list_runs()
    (step,) = store.list_executions(run.run_id)
    assert step.outputs["framework_blocker"] == "activity_lock"
    assert step.outputs["delivery_tracking_version"] == 1


@pytest.mark.parametrize("action", ["repair_self", "delegate"])
def test_prd_repair_single_activation_preserves_original_session(tmp_path, monkeypatch, action):
    """替代执行者只占本轮，后续验证失败仍回原执行者与原会话。"""
    from backend.core.shared.models.agent_model_preset import AgentModelPreset, ModelSelection
    from backend.core.shared.models.agent_runner import AppConfig, CommandResult
    from backend.core.shared.models.commit_recovery import commit_parameters
    from backend.core.use_cases import run_agent_execution_loop as ops, prd_repair
    from backend.core.use_cases.commit_workflow_nodes import CommitWorkflowNodes
    from backend.core.use_cases.prd_findings import parse_review
    from backend.core.use_cases.repair_decision import RepairPolicy
    from tests.conftest import FakeProcessRunner

    config = AppConfig(agent_presets={"peer": AgentModelPreset("claude", "peer-model")})
    original = ModelSelection("codex", "original")
    req = ops.AgentExecutionRequest(
        selected_agent="codex",
        issue=make_ready_issue(),
        worktree_path=tmp_path,
        github_client=None,
        config=config,
        process_runner=FakeProcessRunner(),
        before_sha="before",
        expected_branch="topic",
        model_selection=original,
    )
    nodes = CommitWorkflowNodes(req, ops)
    nodes.state.attempt_index = 0
    route = prd_repair.PrdRepair(
        req,
        RepairPolicy(actions=["pass", "delegate", "repair_self", "retry"], delegates=["peer"]),
        2,
    )
    monkeypatch.setattr(prd_repair, "worktree_change_fingerprint", lambda *_: "unchanged")
    monkeypatch.setattr(prd_repair, "get_current_branch", lambda *_: "topic")
    route.prepare(ModelSelection("codex", "reviewer"))
    target = ',"target":"peer"' if action == "delegate" else ""
    route.accept(
        parse_review(
            'UNKNOWN {"action":"'
            + action
            + '","reason":"fix","gap":"edit","next":"fix"'
            + target
            + "}"
        )
    )
    nodes.pending_repair = route
    monkeypatch.setattr(ops, "_attempt_resume_session_id", lambda *a, **kw: "original-session")
    monkeypatch.setattr(ops, "wait_before_recovery_attempt", lambda *a, **kw: None)
    calls = []

    def invoke(name, *args, **kw):
        calls.append(
            (name, kw["model_selection"].model, kw["resume_session_id"], kw["session_phase"])
        )
        return CommandResult(("fixture",), 0, "", "")

    monkeypatch.setattr(ops, "run_agent_with_prompt_resilient", invoke)
    params = commit_parameters(
        agent_runner_factory.load_delivery_steps("commit"), "delivery.implement"
    )
    for _ in range(2):
        nodes.implement(**params)
    expected = ("claude", "peer-model") if action == "delegate" else ("codex", "reviewer")
    assert calls == [
        (*expected, None, "fix"),
        ("codex", "original", "original-session", "implementation"),
    ]
    assert req.selected_agent == "codex" and nodes.model_selection == original


def test_legacy_repair_rechecks_revocation_before_writing(tmp_path, monkeypatch):
    """旧 UNKNOWN 保持原会话路径，但不能使用已被撤销的写权限。"""
    from backend.core.shared.models.agent_model_preset import ModelSelection
    from backend.core.shared.models.agent_runner import AppConfig
    from backend.core.use_cases import prd_repair
    from backend.core.use_cases.agent_execution_request import AgentExecutionRequest
    from backend.core.use_cases.prd_findings import parse_review
    from backend.core.use_cases.repair_decision import RepairPolicy, RepairRejected
    from tests.conftest import FakeProcessRunner

    config = AppConfig(lifecycle_config_loader=lambda: AppConfig(agents={}))
    request = AgentExecutionRequest(
        "codex", make_ready_issue(), tmp_path, config, FakeProcessRunner(), "before", "topic", None
    )
    route = prd_repair.PrdRepair(request, RepairPolicy(actions=["pass", "retry"]), 1)
    monkeypatch.setattr(prd_repair, "worktree_change_fingerprint", lambda *_: "unchanged")
    route.prepare(ModelSelection("codex"))
    route.accept(parse_review("UNKNOWN"))
    assert route.decision is None and route.selected.agent == "codex"
    with pytest.raises(RepairRejected, match="写入授权"):
        route.check_dispatch(config.for_next_agent_stage())
