"""在实际诊断工作流中核对结构化动作、预算、证据和认领边界。"""

import json
from dataclasses import replace

import pytest

from backend.core.shared.models.agent_runner import AgentCommitResult, RunnerConfig
from backend.core.use_cases import agent_recovery_diagnosis as diagnosis
from backend.core.use_cases import run_agent_execution_loop as execution_loop
from tests import test_agent_recovery_diagnosis as recovery_cases

request_context = recovery_cases.request_context


@pytest.fixture
def diagnosis_graph(request_context, monkeypatch):
    """保留真实路由、参数冻结和 SQLite 记录，仅替换外部调用。"""
    from backend.core.use_cases import agent_runner_factory
    from backend.infrastructure.persistence.console_store_workflows import SqliteWorkflowRunStore

    store = SqliteWorkflowRunStore(request_context.worktree_path / "rounds.db")
    graph = agent_runner_factory.load_delivery_steps("diagnosis").model_copy(deep=True)
    monkeypatch.setattr(agent_runner_factory, "create_workflow_run_store", lambda: store)
    original = agent_runner_factory.load_delivery_steps
    monkeypatch.setattr(
        agent_runner_factory,
        "load_delivery_steps",
        lambda name: graph.model_copy(deep=True) if name == "diagnosis" else original(name),
    )
    return graph, store


def _route_reply(action="continue", **changes):
    payload = dict(
        action=action,
        reason="缺少实现",
        evidence="tests/export.py",
        next_action="补齐导出路径",
        failure_type="implementation_gap",
        target_node="implement",
        has_progress=True,
    )
    return json.dumps({**payload, **changes}, ensure_ascii=False)


@pytest.mark.parametrize("limit,expected", [(1, 2), (3, 4)])
def test_frozen_rounds_with_new_failures(
    request_context, diagnosis_graph, monkeypatch, limit, expected
):
    """只调整图参数，三处新缺口能逐一修复，额度小的运行提前停止。"""
    graph, store = diagnosis_graph
    policy = graph.nodes[0].parameters["policy"]
    policy["max_rounds"] = limit
    prompts = []
    calls = []

    def review(request, prompt):
        prompts.append(prompt)
        assert f'"remaining_rounds": {limit - len(prompts)}' in prompt
        policy["max_rounds"] = 1
        return _route_reply()

    def execute(request):
        calls.append(request)
        if len(calls) > 1:
            assert request.config.runner.max_recovery_attempts == 0
            assert "补齐导出路径" in request.prompt_override
        if len(calls) == 4:
            return AgentCommitResult([], [])
        exc = recovery_cases._failure()
        phase = ["verification", "prd_delivery", "evidence"][len(calls) - 1]
        exc.attempt_results[0] = replace(exc.attempt_results[0], failure_phase=phase)
        raise exc

    monkeypatch.setattr(diagnosis, "readonly_supervisor", review)
    if limit == 1:
        with pytest.raises(diagnosis.DiagnosedRecoveryError):
            diagnosis.execute_with_recovery_diagnosis(request_context, execute)
    else:
        result = diagnosis.execute_with_recovery_diagnosis(request_context, execute)
        assert len(result.attempt_results) == 3
    assert len(calls) == expected
    assert len(prompts) == limit
    runs = store.list_runs()
    assert len(runs) == limit
    for run in runs:
        steps = store.list_executions(run.run_id)
        assert [step.node_id for step in steps] == ["diagnose", "continue"]
        assert steps[0].outputs["target_node"] == "implement"
        assert steps[0].outputs["failure_type"] == "implementation_gap"


@pytest.mark.parametrize("action,expected", [("continue", 3), ("switch", 1), ("wait", 1)])
def test_no_progress_or_disallowed_route_stops(
    request_context, diagnosis_graph, monkeypatch, action, expected
):
    graph, _ = diagnosis_graph
    graph.nodes[0].parameters["policy"].update(
        max_rounds=5, stalled_after=2, allow_switch=False, wait_seconds=0
    )
    calls = []

    def execute(request):
        calls.append(request)
        raise recovery_cases._failure()

    monkeypatch.setattr(diagnosis, "readonly_supervisor", lambda *_: _route_reply(action))
    with pytest.raises(diagnosis.DiagnosedRecoveryError) as caught:
        diagnosis.execute_with_recovery_diagnosis(request_context, execute)
    assert caught.value.decision.action == "uncertain"
    assert len(calls) == expected
    assert len(caught.value.attempt_results) == expected


@pytest.mark.parametrize(
    "changes",
    [
        {"has_progress": "yes"},
        {"target_node": "publish"},
        {"failure_type": "custom"},
        {"target_node": []},
    ],
)
def test_invalid_route_does_not_grant_execution(changes):
    assert diagnosis.parse_recovery_decision(_route_reply(**changes)).action == "uncertain"


def test_wait_checks_ownership_before_retry(request_context, diagnosis_graph, monkeypatch):
    from backend.core.use_cases import agent_runner_attempt

    graph, _ = diagnosis_graph
    graph.nodes[0].parameters["policy"]["wait_seconds"] = 7
    waited = []
    monkeypatch.setattr(
        diagnosis,
        "readonly_supervisor",
        lambda *_: _route_reply("wait", failure_type="environment"),
    )
    monkeypatch.setattr(
        agent_runner_attempt,
        "wait_before_recovery_attempt",
        lambda *a, **kw: waited.append(kw["delay_seconds"]),
    )

    def check():
        if waited:
            raise diagnosis.ClaimLeaseLost("lost")

    monkeypatch.setattr(diagnosis, "assert_active_runner_claim_owned", check)

    def execute(request):
        assert not waited
        raise recovery_cases._failure()

    with pytest.raises(diagnosis.ClaimLeaseLost):
        diagnosis.execute_with_recovery_diagnosis(request_context, execute)
    assert waited == [7]


def test_switch_keeps_used_rounds_and_new_evidence(request_context, diagnosis_graph, monkeypatch):
    """更换候选后延续同一诊断预算，不能再拿到新的一轮。"""
    from backend.core.use_cases.agent_runner_issue_handlers import _implement_in_owned_worktree

    graph, store = diagnosis_graph
    graph.nodes[0].parameters["policy"]["max_rounds"] = 2
    request = replace(
        request_context,
        config=replace(
            request_context.config,
            runner=RunnerConfig(agent_fallback_order=("codex", "claude"), max_recovery_attempts=1),
        ),
    )
    agents = []

    def execute(candidate):
        agents.append(candidate.selected_agent)
        raise recovery_cases._failure()

    answers = iter([_route_reply("switch"), _route_reply()])
    monkeypatch.setattr(execution_loop, "run_commit_workflow", execute)
    monkeypatch.setattr(diagnosis, "readonly_supervisor", lambda *_: next(answers))
    with pytest.raises(diagnosis.DiagnosedRecoveryError) as failure:
        _implement_in_owned_worktree(request=request, agent="codex", selection_issue=request.issue)
    assert agents == ["codex", "claude", "claude"]
    assert len(failure.value.attempt_results) == 3
    assert sorted(
        store.list_executions(run.run_id)[0].outputs["diagnosis_round"] for run in store.list_runs()
    ) == [1, 2]


def test_recovery_routes_cannot_invent_progress_with_changed_messages(
    request_context, diagnosis_graph, monkeypatch
):
    """即使错误文案和模型结论变化，同一工作树与阶段也受停滞阈值约束。"""
    graph, store = diagnosis_graph
    graph.nodes[0].parameters["policy"]["stalled_after"] = 1
    responses = iter(["错误 A", "Failure B"])

    def execute(request):
        failure = recovery_cases._failure()
        failure.attempt_results[0] = replace(failure.attempt_results[0], detail=next(responses))
        raise failure

    monkeypatch.setattr(diagnosis, "readonly_supervisor", lambda *_: _route_reply())
    with pytest.raises(diagnosis.DiagnosedRecoveryError) as caught:
        diagnosis.execute_with_recovery_diagnosis(request_context, execute)
    assert "未证实新进展" in caught.value.decision.reason
    assert len(store.list_runs()) == 2


def test_misdirected_edge_cannot_switch_executor(request_context, diagnosis_graph, monkeypatch):
    """即使图把继续与换人接反，也不能执行模型未授权的动作。"""
    graph, _ = diagnosis_graph
    edges = tuple(
        edge.model_copy(
            update={
                "target": {"continue": "switch", "switch": "continue"}.get(edge.target, edge.target)
            }
        )
        for edge in graph.edges
    )
    from backend.core.use_cases.delivery_diagnosis import DiagnosisChain

    request = replace(
        request_context,
        diagnosis_chain=DiagnosisChain(definition=graph.model_copy(update={"edges": edges})),
    )
    monkeypatch.setattr(diagnosis, "readonly_supervisor", lambda *_: _route_reply())
    with pytest.raises(ValueError, match="连线不一致"):
        diagnosis.diagnose_delivery_recovery(request, recovery_cases._failure())


def test_diagnosis_receives_pr_context_but_cannot_skip_checks(
    request_context, diagnosis_graph, monkeypatch
):
    from backend.core.shared.models.agent_runner import PullRequestContext

    branch = request_context.expected_branch
    request_context.github_client.set_pr_context(
        branch,
        PullRequestContext(
            "https://example.test/pull/9",
            branch,
            "head",
            "base",
            mergeable=False,
            checks_state="FAILURE",
            checks_summary=("CI job failed",),
        ),
    )

    def inspect(request, prompt):
        assert '"mergeable": false' in prompt and "CI job failed" in prompt
        return _route_reply(recoverable=False)

    monkeypatch.setattr(diagnosis, "readonly_supervisor", inspect)
    assert (
        diagnosis.diagnose_delivery_recovery(request_context, recovery_cases._failure()).action
        == "uncertain"
    )


@pytest.mark.parametrize("scenario", ["stalled", "changed", "third_pass", "new_assertion", "wait"])
def test_repeated_check_across_diagnosis(request_context, diagnosis_graph, monkeypatch, scenario):
    """跨提交图保留第三次确认，之后未修改则停滞，有修改则必须重新验证。"""
    from backend.core.shared.models.agent_runner import CommandResult, FailureType
    from backend.core.use_cases.agent_runner_failure import RecoveryStalledError
    from backend.core.use_cases.commit_workflow_nodes import CommitWorkflowNodes

    graph, _ = diagnosis_graph
    graph.nodes[0].parameters["policy"].update(max_rounds=3, stalled_after=4)
    checks = []
    requests = []
    monkeypatch.setattr(
        diagnosis,
        "readonly_supervisor",
        lambda *_: (
            _route_reply("wait", failure_type="environment")
            if scenario == "wait" and len(checks) == 3
            else _route_reply(failure_type="check_failure", session_strategy="resume")
        ),
    )
    monkeypatch.setattr(
        "backend.core.use_cases.agent_runner_attempt.wait_before_recovery_attempt",
        lambda *args, **kwargs: None,
    )
    monkeypatch.setattr(type(request_context), "latest_implementation_session", lambda _: "old")
    monkeypatch.setattr(execution_loop, "get_head_sha", lambda *_: "before")
    monkeypatch.setattr(execution_loop, "has_changes", lambda *_: True)
    monkeypatch.setattr(
        "backend.core.use_cases.agent_runner_attempt_recording.worktree_change_fingerprint",
        lambda *_: "modified" if scenario == "changed" and len(requests) == 4 else "original",
    )

    def verify(*_):
        checks.append(1)
        output = (
            f"FAILED tests/test_cancel.py::test_stop - assert False\n1 failed in {len(checks)}.00s"
        )
        if scenario == "new_assertion" and len(checks) == 3:
            output = output.replace("assert False", "assert 1 == 2")
        passing_round = 3 if scenario == "third_pass" else 4
        return [CommandResult(("just", "test"), int(len(checks) < passing_round), output, "")]

    monkeypatch.setattr(execution_loop, "run_verification", verify)

    def execute(request):
        requests.append(request)
        nodes = CommitWorkflowNodes(request, execution_loop)
        nodes.state.attempt_index = nodes.max_recovery_attempts
        nodes._begin_attempt()
        nodes.state.agent_command_result = CommandResult(("codex",), 0, "", "")
        assert nodes.check(empty_prd_attempts=0, stalled_after=3, no_progress_after=3) == "passed"
        return AgentCommitResult([], [])

    if scenario != "stalled":
        diagnosis.execute_with_recovery_diagnosis(request_context, execute)
        assert len(checks) == (3 if scenario == "third_pass" else 4)
    else:
        with pytest.raises(RecoveryStalledError) as stopped:
            diagnosis.execute_with_recovery_diagnosis(request_context, execute)
        assert len(checks) == 3
        assert stopped.value.attempt_results[0].failure_type == FailureType.VERIFICATION_FAILED
        assert "本轮未重跑" in stopped.value.attempt_results[-1].detail
    assert requests[1].resume_session_id == "old"
    assert requests[2].resume_session_id is None
    assert "verification_streak" in requests[2].prompt_override
    assert "补齐导出路径" in requests[2].prompt_override


@pytest.mark.parametrize(
    "change,progress",
    [
        ("removed", True),
        ("reordered", False),
        ("renamed", False),
        ("truncated", False),
        ("command", False),
    ],
)
def test_failure_set_requires_strict_reduction(request_context, change, progress, monkeypatch):
    """同一工作树按实际失败项判断，单独换文案或命令不延长预算。"""
    from backend.core.shared.models.agent_runner import CommandResult
    from backend.core.use_cases.agent_runner_check_result import (
        CheckFailureHistory,
        assess_check_failure,
    )
    from backend.core.use_cases.delivery_diagnosis import DiagnosisChain

    monkeypatch.setattr(
        "backend.core.use_cases.agent_runner_commit.worktree_change_fingerprint", lambda *_: "same"
    )
    chain = DiagnosisChain()
    history = CheckFailureHistory()
    cases = {"removed": "a", "reordered": "ba", "renamed": "c", "truncated": "a", "command": "a"}[
        change
    ]
    for index, names in enumerate(("ab", cases)):
        command = ("pytest", "-x") if index and change == "command" else ("pytest",)
        output = "".join(f"FAILED test_k.py::test_{name} - assert False\n" for name in names)
        if not index or change != "truncated":
            output += f"{len(names)} failed in {index}.20s"
        assessment = assess_check_failure(
            [CommandResult(command, 1, output, "")],
            worktree_fingerprint="same",
            history=history,
            position=("verification", index),
        )
        chain.observe_verification(assessment.normalized, assessment.failed_cases)
        chain.observe(request_context, "verification")
    assert chain.fewer_failures is progress
    assert chain.changed is progress
