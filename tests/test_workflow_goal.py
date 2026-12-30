"""自定义 Goal 节点的配置、执行与交付边界。"""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from backend.core.shared.models.agent_model_preset import AgentModelPreset
from backend.core.shared.models.agent_runner_config import AppConfig
from backend.core.shared.models.agent_runner_execution import CommandResult, TokenUsage
from backend.core.shared.models.agent_spec import BUILTIN_AGENT_SPECS
from backend.core.shared.models.workflow import (
    WorkflowDefinition,
    WorkflowEdge,
    WorkflowNode,
    WorkflowRunBudget,
)
from backend.core.shared.models.workflow_goal import WorkflowGoal
from backend.core.use_cases.workflow_definitions import (
    WorkflowDefinitionError,
    validate_workflow_definition,
)
from backend.core.use_cases.workflow_execution import (
    WorkflowExecutionContext,
    WorkflowExecutionService,
    WorkflowOutcomeUnknownError,
)
from backend.engines.agent_runner.workflow_capabilities import workflow_capability_catalog
from backend.engines.agent_runner.workflow_capability_executors import WorkflowCapabilityAdapter
from backend.infrastructure.codex_goal import CodexGoalSession, fingerprint
from backend.infrastructure.persistence.console_store_workflows import SqliteWorkflowRunStore

GOAL = {"objective": "生成本次报告", "expected_outputs": ["report.md"]}


def node(**changes):
    return WorkflowNode(
        id="write",
        kind="agent",
        name="写报告",
        capability="agent.lifecycle",
        parameters={"role": "writer", "agent": "codex", "goal": GOAL, **changes},
    )


def validate(candidate):
    validate_workflow_definition(
        WorkflowDefinition(id="demo", revision="pending", trigger="manual", nodes=(candidate,)),
        workflow_capability_catalog(),
    )


@pytest.mark.parametrize(
    "invalid",
    [
        None,
        {},
        dict(GOAL, objective=" "),
        dict(GOAL, max_turns=True),
        dict(GOAL, max_turns=21),
        dict(GOAL, token_budget=0),
        dict(GOAL, extra="x"),
        *[
            dict(GOAL, expected_outputs=names)
            for names in (
                [],
                ["../file"],
                ["/etc/passwd"],
                ["C:\\bad"],
                ["."],
                [".git/config"],
                ["{{inputs.file}}"],
                ["x", "x"],
            )
        ],
    ],
)
def test_invalid_goal_rejected_at_apply(invalid):
    with pytest.raises(WorkflowDefinitionError, match="Goal"):
        validate(node(goal=invalid))


def test_optional_goal_and_role_guard():
    validate(node())
    validate(node().model_copy(update={"parameters": {"role": "writer"}}))
    for candidate in (
        node(role="verifier"),
        node(role="planner"),
        node().model_copy(update={"retry_budget": 1}),
    ):
        with pytest.raises(WorkflowDefinitionError, match="Goal"):
            validate(candidate)


def test_fingerprint_rejects_empty_and_external_paths(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    target = repo / "report.md"
    target.touch()
    assert fingerprint(repo, "report.md") is None
    target.write_text("x", encoding="utf-8")
    before = fingerprint(repo, "report.md")
    assert before
    target.write_text("y", encoding="utf-8")
    assert fingerprint(repo, "report.md") != before
    target.unlink()
    outside = tmp_path / "outside"
    outside.write_text("x", encoding="utf-8")
    target.symlink_to(outside)
    assert fingerprint(repo, "report.md") is None


class Replay(CodexGoalSession):
    """按真实 stdio 方法及通知结构回放，用文件写入区分声明与交付。"""

    def __init__(self, stages, *, request=None, **limits):
        super().__init__(
            None,
            request
            or {
                "goal": WorkflowGoal(**GOAL, **limits).model_dump(),
                "timeout": 2,
                "model": "test-model",
                "effort": "low",
                "prompt": "生成报告",
            },
        )
        self.thread_usage = None
        self.start_before_pause_ack = None
        self.stages = iter(stages)
        self.calls = []
        self.snapshot = None

    def _read(self):
        pass

    def _send(self, packet):
        method = packet["method"]
        params = packet.get("params", {})
        self.calls.append((method, params))

        def result(**fields):
            self.packets.put({"id": packet["id"], "result": fields})

        def event(name, **fields):
            self.packets.put({"method": name, "params": {"threadId": "t", **fields}})

        if method == "initialize":
            result()
        elif method == "initialized":
            return
        elif method == "thread/start":
            assert params["sandbox"] == "workspace-write"
            assert params["approvalPolicy"] == "never"
            result(thread={"id": "t"}, model=params["model"])
        elif method == "thread/goal/set" and params["status"] == "paused":
            if self.start_before_pause_ack:
                event("turn/started", turn={"id": self.start_before_pause_ack})
            self.snapshot["status"] = "paused"
            event("thread/goal/updated", goal=self.snapshot.copy())
            result(goal=self.snapshot.copy())
        elif method == "thread/goal/set":
            self.snapshot = {
                "objective": params["objective"],
                "status": "active",
                "threadId": "t",
                "tokensUsed": 0,
            }
            event("thread/goal/updated", goal=self.snapshot.copy())
            result(goal=self.snapshot.copy())
            for turn_id, state, content in next(self.stages):
                event("turn/started", turn={"id": turn_id})
                if content is not None:
                    Path("report.md").write_text(content, encoding="utf-8")
                if state == "disconnected":
                    self.packets.put(None)
                    return
                if state == "timeout":
                    return
                if state == "mismatch":
                    event("turn/completed", turn={"id": "unexpected", "status": "completed"})
                    return
                event(
                    "item/completed",
                    turnId=turn_id,
                    item={
                        "type": "agentMessage",
                        "text": "EARLY_STOP" if state == "active" else "KC_RESULT: success",
                    },
                )
                if self.thread_usage:
                    event("thread/tokenUsage/updated", tokenUsage={"total": self.thread_usage})
                self.snapshot.update(status=state, tokensUsed=100)
                event("thread/goal/updated", goal=self.snapshot.copy())
                event("turn/completed", turn={"id": turn_id, "status": "completed"})
        elif method == "thread/goal/get":
            result(goal=self.snapshot.copy())
        elif method == "turn/interrupt":
            result()
        else:
            pytest.fail(f"意外的 RPC {method}")


def test_native_continuation_never_sends_extra_start(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    session = Replay([[("a", "active", None), ("b", "complete", "ok")]])
    report = session.run()
    assert report["reason"] == "complete" and report["verified_outputs"] == ["report.md"]
    assert len(report["turns"]) == 2 and not report["corrected"]
    assert [name for name, _ in session.calls].count("thread/goal/set") == 1
    assert Path("report.md").read_text(encoding="utf-8") == "ok"


@pytest.mark.parametrize(
    ("replacement", "reason"),
    [("final", "complete"), ("old", "missing_outputs"), ("", "missing_outputs")],
)
def test_one_correction_for_stale_outputs_preserves_budget(
    tmp_path, monkeypatch, replacement, reason
):
    monkeypatch.chdir(tmp_path)
    Path("report.md").write_text("old", encoding="utf-8")
    session = Replay(
        [[("a", "complete", "old")], [("b", "complete", replacement)]], token_budget=500
    )
    report = session.run()
    assert report["reason"] == reason and report["corrected"] and report["tokens_used"] == 200
    starts = [params for name, params in session.calls if name == "thread/goal/set"]
    assert [params["tokenBudget"] for params in starts] == [500, 400]
    assert "report.md" in starts[-1]["objective"] and starts[-1]["threadId"] == "t"
    assert session.request["prompt"] not in starts[-1]["objective"]
    correction = json.loads(starts[-1]["objective"].splitlines()[-1])
    assert correction["remaining_budget"]["turns"] == 3
    assert correction["remaining_budget"]["tokens"] == 400


@pytest.mark.parametrize(
    ("state", "reason"),
    [
        ("active", "turn_limit"),
        ("blocked", "blocked"),
        ("budgetLimited", "budgetLimited"),
        ("paused", "paused"),
        ("mismatch", "turn_mismatch"),
        ("disconnected", "disconnected"),
    ],
)
def test_non_terminal_or_conflicting_state_cannot_succeed(tmp_path, monkeypatch, state, reason):
    monkeypatch.chdir(tmp_path)
    session = Replay([[("a", state, "ok")]], max_turns=1)
    assert session.run()["reason"] == reason


def test_limit_and_no_remaining_tokens_never_reactivate(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for limits in ({"max_turns": 1}, {"token_budget": 100}):
        report = Replay([[("a", "complete", None)]], **limits).run()
        assert report["reason"] == "missing_outputs" and not report["corrected"]


def test_native_cumulative_usage_limits_correction(tmp_path, monkeypatch):
    """线程累计消耗比目标计量更高时，两栏不能相加或忽略。"""
    monkeypatch.chdir(tmp_path)
    session = Replay([[("a", "complete", None)], [("b", "complete", None)]], token_budget=500)
    session.thread_usage = {"inputTokens": 170, "outputTokens": 30}
    session.request["deadline"] = "2099-01-01T00:00:00+00:00"
    assert session.run()["reason"] == "missing_outputs"
    correction = [params for method, params in session.calls if method == "thread/goal/set"][-1]
    assert correction["tokenBudget"] == 300
    assert json.loads(correction["objective"].splitlines()[-1])["remaining_budget"] == {
        "turns": 3,
        "tokens": 300,
        "deadline": session.request["deadline"],
    }
    exhausted = Replay([[("a", "active", None)]], token_budget=200)
    exhausted.thread_usage = session.thread_usage
    report = exhausted.run()
    assert report["reason"] == "budgetLimited" and report["status"] == "paused"
    assert len(report["turns"]) == 1 and not report["corrected"]


def adapter_context(root, runner, agent="codex"):
    runtime = SimpleNamespace(
        issue=None, config=AppConfig(), process_runner=runner, github_client=None
    )
    agent_node = node(agent=agent)
    context = WorkflowExecutionContext(
        run=SimpleNamespace(
            issue_number=None,
            trigger_inputs={"id": 42},
            explicit_invocation_overrides={},
            run_id="run",
            created_at="2099-01-01T00:00:00+00:00",
            frozen_definition=SimpleNamespace(run_budget=None),
        ),
        node=agent_node,
        repository_root=root,
        execution=SimpleNamespace(
            execution_id="e",
            deadline=None,
            checkpoint=None,
            created_at="2099-01-01T00:00:00+00:00",
        ),
        inputs={},
        attempt_index=1,
    )
    return WorkflowCapabilityAdapter("agent.lifecycle", runtime), context


def native_adapter_context(root, runner):
    """用回放模拟已具备硬限轮的原生入口，保留原生适配器回归覆盖。"""
    adapter, context = adapter_context(root, runner)
    spec = adapter._runtime.config.agents["codex"]
    adapter._runtime.config.agents["codex"] = replace(
        spec,
        goal_capabilities=tuple(
            replace(cap, status="verified", reason="", evidence="原生硬限轮回放")
            if cap.driver == "native"
            else cap
            for cap in spec.goal_capabilities
        ),
    )
    return adapter, context


def allow_goal_version(runner, agent="codex", version="0.179.0"):
    def run(command, *args, **kwargs):
        if list(command) == [agent, "--version"]:
            return CommandResult((agent,), 0, f"{agent} {version}", "")
        if "input_text" in kwargs:
            Path(kwargs["cwd"], "report.md").write_text("ok", encoding="utf-8")
        return runner.run.return_value

    runner.run.side_effect = run


def test_unsupported_profile_cannot_fall_back(tmp_path):
    runner = Mock()
    adapter, context = adapter_context(tmp_path, runner, "dsh")
    context = replace(context, node=node(agent="dsh", goal=dict(GOAL, strategy="native")))
    with pytest.raises(ValueError, match="没有已验证驱动"):
        adapter.prepare(context)
    adapter, context = adapter_context(tmp_path, runner)
    adapter._runtime.config.agents["codex"] = replace(BUILTIN_AGENT_SPECS["codex"], profiles={})
    with pytest.raises(ValueError, match="没有已验证驱动"):
        adapter.prepare(context)
    runner.run.assert_not_called()


def test_agent_adapter_routes_usage_and_unknown_outcome(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    runner = Mock()
    adapter, context = native_adapter_context(tmp_path, runner)
    report = Replay([[("a", "complete", "ok")]]).run()
    Path("report.md").unlink()
    report["usage"] = {"inputTokens": 30, "cachedInputTokens": 12, "outputTokens": 4}
    runner.run.return_value = CommandResult(("codex",), 0, json.dumps(report), "")
    allow_goal_version(runner)
    plan = adapter.prepare(context)
    outcome = plan.execute()
    assert outcome.result == "success", outcome.outputs
    totals = outcome.outputs["invocation_usage"]["totals"]
    assert totals["total_tokens"] == 34 and totals["input_tokens"] == 18
    request = json.loads(runner.run.call_args.kwargs["input_text"])
    assert "生成本次报告" in request["prompt"] and "42" in request["prompt"]
    assert runner.run.call_args.kwargs["cwd"] == tmp_path
    for malformed in (
        "broken",
        json.dumps(dict(report, verified_outputs=[])),
        json.dumps(dict(report, reason="disconnected")),
    ):
        runner.run.return_value = CommandResult(("codex",), 0, malformed, "")
        with pytest.raises(WorkflowOutcomeUnknownError):
            plan.execute()


@pytest.mark.parametrize("prior_turns", [0, 2])
def test_native_run_budget_limits_actual_session(tmp_path, monkeypatch, prior_turns):
    """运行额度只剩一轮时，原生线程不得尝试补件。"""
    monkeypatch.chdir(tmp_path)
    runner = Mock()
    adapter, context = native_adapter_context(tmp_path, runner)
    started = datetime.now(timezone.utc) - timedelta(seconds=60)
    context.run.created_at = started.isoformat()
    context.run.frozen_definition.run_budget = WorkflowRunBudget(
        seconds=120, max_turns=prior_turns + 1, tokens=30000
    )
    if prior_turns:
        previous = SimpleNamespace(
            execution_id="previous",
            outputs={"goal": {"turn_count": prior_turns, "usage": {"total_tokens": 12000}}},
        )
        context = replace(context, execution_history=(previous,))
    expected_tokens = 18000 if prior_turns else 30000
    if prior_turns:
        context.node.parameters["execution_policy"] = {"timeout_seconds": 15}
    allow_goal_version(runner)
    plan = adapter.prepare(context)

    def run_native(command, **options):
        if command[0] == "git":
            return CommandResult(("git",), 0, "base", "")
        request = json.loads(options["input_text"])
        assert request["goal"]["max_turns"] == 1
        assert request["goal"]["token_budget"] == expected_tokens
        assert 0 < request["timeout"] <= 60
        if prior_turns:
            assert request["timeout"] == 15
        instruction = json.loads(request["prompt"].split("本轮 Goal：")[1].splitlines()[0])
        assert instruction["remaining_turns"] == 1
        assert instruction["remaining_token_budget"] == expected_tokens
        assert instruction["deadline"] == (started + timedelta(seconds=120)).isoformat()
        session = Replay([[("a", "complete", None)]], request=request)
        report = session.run()
        assert not report["corrected"]
        report["usage"] = {"inputTokens": 90, "outputTokens": 10}
        return CommandResult(tuple(command), 0, json.dumps(report), "")

    runner.run.side_effect = run_native
    outcome = plan.execute()
    assert outcome.result == "failed"
    assert outcome.outputs["goal"]["stop_reasons"] == ["max_turns"]


def test_native_over_limit_start_is_recorded_and_interrupted(tmp_path, monkeypatch):
    """回放服务已抢先开轮的反例，验证止损和留痕，不能据此判定轮数上限生效。"""
    monkeypatch.chdir(tmp_path)
    session = Replay([[("a", "active", None)]], max_turns=1, token_budget=30000)
    session.thread_usage = {"inputTokens": 35000, "outputTokens": 616}
    # 暂停应答前收到第二轮 started，无完成回执。不能抹掉或改记为已中断。
    session.start_before_pause_ack = "b"
    report = session.run()
    assert report["turns"] == [
        {"id": "a", "status": "completed"},
        {"id": "b", "status": "started"},
    ]
    assert report["reason"] == "budgetLimited" and not report["corrected"]
    assert report["usage"] == session.thread_usage
    assert session.calls[-2][1]["status"] == "paused"
    assert session.calls[-1] == ("turn/interrupt", {"threadId": "t", "turnId": "b"})


def test_native_over_limit_completion_cannot_succeed(tmp_path, monkeypatch):
    """即使返回文件与成功声明，也拒绝超过剩余轮次的报告。"""
    monkeypatch.chdir(tmp_path)
    runner = Mock()
    adapter, context = native_adapter_context(tmp_path, runner)
    context.run.frozen_definition.run_budget = WorkflowRunBudget(max_turns=1)
    allow_goal_version(runner)
    report = Replay([[("a", "active", None), ("b", "complete", "ok")]]).run()
    Path("report.md").unlink()
    report["usage"] = {"inputTokens": 90, "outputTokens": 10}
    runner.run.return_value = CommandResult(("codex",), 0, json.dumps(report), "")
    with pytest.raises(WorkflowOutcomeUnknownError, match="完成声明"):
        adapter.prepare(context).execute()


def test_timeout_pauses_then_interrupts(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    session = Replay([[("a", "timeout", None)]])
    import time

    session.deadline = time.monotonic() + 0.15
    report = session.run()
    assert report["reason"] == "timeout" and report["status"] == "paused"
    assert session.calls[-2][1]["status"] == "paused"
    assert session.calls[-1] == ("turn/interrupt", {"threadId": "t", "turnId": "a"})


def test_issue_goal_uses_worktree_and_commits_only_after_success(tmp_path, monkeypatch):
    from backend.engines.agent_runner import workflow_capability_executors as adapters

    runner = Mock()
    adapter, context = native_adapter_context(tmp_path, runner)
    adapter._runtime.issue = SimpleNamespace(
        number=42, body="", url="https://github.com/example/demo/issues/42"
    )
    adapter._runtime.repository_root = tmp_path
    context.run.issue_number = 42
    root = tmp_path / "isolated"
    root.mkdir()
    monkeypatch.setattr(adapter, "_worktree", lambda: root)
    monkeypatch.setattr(adapter, "_agent_revision", lambda path: ("commit", "tree"))
    commit = Mock()
    monkeypatch.setattr(adapters, "_commit_if_requested", commit)
    monkeypatch.chdir(root)
    allow_goal_version(runner)
    for state in ("blocked", "complete"):
        report = Replay([[("a", state, state)]]).run()
        Path("report.md").unlink()
        report["usage"] = {"inputTokens": 30, "cachedInputTokens": 12, "outputTokens": 4}
        runner.run.return_value = CommandResult(("codex",), 0, json.dumps(report), "")
        outcome = adapter.prepare(context).execute()
        assert runner.run.call_args.kwargs["cwd"] == root
        if state == "blocked":
            assert outcome.result == "needs_human"
            commit.assert_not_called()
        else:
            assert outcome.result == "success" and outcome.current_commit == "commit"
            commit.assert_called_once()


def test_goal_strategy_defaults_and_rejects_unknown_values():
    assert WorkflowGoal(**GOAL).strategy == "auto"
    for strategy in ("auto", "native", "managed"):
        validate(node(goal={**GOAL, "strategy": strategy}))
    with pytest.raises(WorkflowDefinitionError, match="Goal"):
        validate(node(goal={**GOAL, "strategy": "automatic"}))
    validate(node(goal={"objective": "检查提交", "checks": [{"id": "head", "type": "git"}]}))


def test_auto_selects_native_without_calling_managed_driver(tmp_path, monkeypatch):
    from backend.engines.agent_runner import workflow_capability_executors as adapters

    monkeypatch.chdir(tmp_path)
    runner = Mock()
    adapter, context = native_adapter_context(tmp_path, runner)
    context = replace(context, node=node(goal={**GOAL, "strategy": "auto"}))
    report = Replay([[("a", "complete", "ok")]]).run()
    Path("report.md").unlink()
    report["usage"] = {"inputTokens": 30, "cachedInputTokens": 12, "outputTokens": 4}
    runner.run.return_value = CommandResult(("codex",), 0, json.dumps(report), "")
    allow_goal_version(runner)
    managed = Mock()
    monkeypatch.setattr(adapters, "run_standalone_goal", managed)

    plan = adapter.prepare(context)
    selected = plan.effective_agent_config["goal"]
    assert selected["selected_driver"] == "native"
    assert "driver=native" in selected["selection_reason"]
    assert "version=0.179.0" in selected["selection_reason"]
    assert selected["capabilities"]["native"]["run_profile"]["read_only"] is False
    outcome = plan.execute()

    assert outcome.result == "success"
    assert outcome.outputs["goal"]["selection_reason"] == selected["selection_reason"]
    assert outcome.outputs["goal"]["driver"] == "native"
    assert outcome.outputs["goal"]["requested_strategy"] == "auto"
    managed.assert_not_called()


def test_auto_uses_verified_managed_driver_when_native_is_absent(tmp_path, monkeypatch):
    from backend.core.use_cases.workflow_execution import WorkflowExecutionOutcome
    from backend.engines.agent_runner import workflow_capability_executors as adapters

    runner = Mock()
    allow_goal_version(runner, "dsh", "0.2.2-rc.5")
    adapter, context = adapter_context(tmp_path, runner, "dsh")
    context = replace(context, node=node(agent="dsh", goal={**GOAL, "strategy": "auto"}))
    managed = Mock(
        return_value=WorkflowExecutionOutcome(result="failed", outputs={"goal": {"turn_count": 1}})
    )
    monkeypatch.setattr(adapters, "run_standalone_goal", managed)

    outcome = adapter.prepare(context).execute()

    assert outcome.outputs["goal"]["driver"] == "managed"
    assert managed.call_count == 1
    assert runner.run.call_count == 1
    assert runner.run.call_args.args[0] == ["dsh", "--version"]


def test_declared_resume_without_goal_evidence_has_zero_calls(tmp_path):
    runner = Mock()
    adapter, context = adapter_context(tmp_path, runner, "kimi")
    context = replace(context, node=node(agent="kimi", goal={**GOAL, "strategy": "managed"}))

    with pytest.raises(ValueError, match="没有已验证驱动.*managed"):
        adapter.prepare(context)
    runner.run.assert_not_called()


def test_managed_continuation_sends_only_gaps_and_rechecks_identity(tmp_path, monkeypatch):
    from backend.engines.agent_runner import workflow_local_capabilities as local
    from backend.engines.agent_runner.workflow_local_capabilities import (
        StandaloneAgentDependencies,
        run_standalone_goal,
    )

    runner = Mock()
    runner.run.return_value = CommandResult(("git",), 0, "base\n", "")
    adapter, context = adapter_context(tmp_path, runner, "dsh")
    context = replace(context, node=node(agent="dsh", goal={**GOAL, "strategy": "managed"}))
    prompts = []
    invocation_options = []
    returned_session_ids = iter(("session-1", "session-1", "session-2"))

    def invoke(*args, **kwargs):
        prompts.append(args[1])
        invocation_options.append(kwargs)
        call_number = len(prompts)
        if call_number == 2:
            Path(tmp_path, "report.md").write_text("completed", encoding="utf-8")
        return CommandResult(
            ("dsh",),
            0,
            "KC_RESULT: success",
            "",
            token_usage=TokenUsage(input_tokens=10, output_tokens=5),
            session_id=next(returned_session_ids),
        )

    monkeypatch.setattr(local, "run_agent_with_prompt", invoke)
    dependencies = StandaloneAgentDependencies(
        config=adapter._runtime.config,
        process_runner=runner,
        goal_mode=True,
    )
    effective = {"role": "writer", "agent": "dsh"}
    first = run_standalone_goal(context, effective, dependencies)
    assert first.result == "waiting"
    assert first.outputs["goal"]["session_id"] == "session-1"
    assert "42" in prompts[0]
    instruction = json.loads(prompts[0].split("本轮 Goal：")[1].splitlines()[0])
    assert instruction["objective"] == GOAL["objective"]
    assert instruction["expected_outputs"] == GOAL["expected_outputs"]
    assert instruction["allowed_actions"] == "仅在当前工作树读取并写入完成目标所需的普通文件"
    assert instruction["remaining_turns"] == 4 and instruction["remaining_token_budget"] == 90000

    resumed_context = replace(
        context,
        execution=SimpleNamespace(**{**vars(context.execution), "checkpoint": first.checkpoint}),
        attempt_index=2,
    )
    second = run_standalone_goal(resumed_context, effective, dependencies)
    assert second.result == "success"
    assert invocation_options[1]["resume_session_id"] == "session-1"
    assert '"id": 42' not in prompts[1]
    assert "首轮目标和材料已在会话中" in prompts[1]
    assert json.loads(prompts[1].split("\n", 1)[1]) == {
        "gaps": first.outputs["goal"]["gaps"],
        "remaining_budget": {
            "turns": 3,
            "tokens": 89985,
            "deadline": first.outputs["goal"]["deadline"],
        },
    }

    Path(tmp_path, "report.md").unlink()
    with pytest.raises(WorkflowOutcomeUnknownError, match="不同的会话身份"):
        run_standalone_goal(resumed_context, effective, dependencies)


@pytest.mark.parametrize("failure", ["return", "exception"])
def test_managed_resume_rejection_never_restarts(tmp_path, failure):
    """真实命令构造和进程边界均不得把缺口交给新会话。"""
    from backend.infrastructure.process_runner import CommandFailedError

    runner = Mock(supports_browser_host=False)
    adapter, context = adapter_context(tmp_path, runner, "dsh")
    context = replace(context, node=node(agent="dsh", goal={**GOAL, "strategy": "auto"}))
    calls = []

    def invoke(command, **options):
        if command == ["dsh", "--version"]:
            return CommandResult(("dsh",), 0, "0.2.2-rc.5", "")
        if command[0] == "git":
            return CommandResult(("git",), 0, "base", "")
        calls.append((command, options["input_text"]))
        if len(calls) == 1:
            return CommandResult(
                ("dsh",),
                0,
                "计划",
                "",
                session_id="session-1",
                token_usage=TokenUsage(input_tokens=10, output_tokens=5),
            )
        if failure == "exception":
            raise CommandFailedError(7, command)
        return CommandResult(("dsh",), 7, "", "no such session")

    runner.run.side_effect = invoke
    first = adapter.prepare(context).execute()
    assert first.result == "waiting"
    resumed = replace(
        context,
        execution=SimpleNamespace(**{**vars(context.execution), "checkpoint": first.checkpoint}),
        attempt_index=2,
    )
    with pytest.raises(WorkflowOutcomeUnknownError):
        adapter.prepare(resumed).execute()
    assert len(calls) == 2
    command, prompt = calls[1]
    assert command[command.index("--session-id") + 1] == "session-1"
    assert json.loads(prompt.split("\n", 1)[1])["remaining_budget"]["tokens"] == 89985
    # 下一阶段若重新加载了不同的入口，即便名字和版本相同也不能沿用此会话。
    adapter._runtime.config.agents["dsh"] = replace(BUILTIN_AGENT_SPECS["dsh"], bin="/other/dsh")
    with pytest.raises(ValueError, match="续传配置"):
        adapter.prepare(resumed)
    assert len(calls) == 2


@pytest.mark.parametrize("template", ["model_args", "reasoning_effort_args"])
def test_managed_rejects_unverified_preset_template_before_start(tmp_path, template):
    runner = Mock()
    allow_goal_version(runner)
    adapter, context = adapter_context(tmp_path, runner)
    config = adapter._runtime.config
    config.agent_presets["selected"] = AgentModelPreset(
        agent="codex",
        model="test-model",
        reasoning_effort="high" if template != "model_args" else None,
    )
    config.agents["codex"] = replace(config.agents["codex"], **{template: ("--model", "other")})
    context = replace(context, node=node(preset="selected", goal=dict(GOAL, strategy="managed")))
    with pytest.raises(ValueError, match="managed=unsupported.*" + template):
        adapter.prepare(context)
    runner.run.assert_not_called()


@pytest.mark.parametrize("change_before_execute", [False, True])
def test_managed_rejects_changed_model_template_after_waiting(tmp_path, change_before_execute):
    runner = Mock(supports_browser_host=False)
    adapter, context = adapter_context(tmp_path, runner)
    config = adapter._runtime.config
    config.agent_presets["selected"] = AgentModelPreset(agent="codex", model="test-model")
    context = replace(context, node=node(preset="selected", goal=dict(GOAL, strategy="managed")))
    allow_goal_version(runner)
    runner.run.return_value = CommandResult(
        ("codex",),
        0,
        "计划",
        "",
        session_id="session-1",
        token_usage=TokenUsage(input_tokens=10, output_tokens=5),
    )
    plan = adapter.prepare(context)
    verified = plan.effective_agent_config["goal"]["capabilities"]["managed"]
    assert verified["model_args"] == ["--model", "{model}"]
    changed_spec = replace(config.agents["codex"], model_args=("--model", "other"))
    if change_before_execute:
        config.agents["codex"] = changed_spec
    first = plan.execute()
    assert first.result == "waiting"
    assert first.checkpoint["goal_binding"]["model_args"] == verified["model_args"]
    assert first.checkpoint["goal_selection_reason"] == first.outputs["goal"]["selection_reason"]
    (model_command,) = [
        call.kwargs["command"]
        for call in runner.run.call_args_list
        if "--model" in call.kwargs.get("command", ())
    ]
    assert model_command[model_command.index("--model") + 1] == "test-model"
    before_resume = runner.run.call_count
    context.execution.checkpoint = first.checkpoint
    if not change_before_execute:
        config.agents["codex"] = changed_spec
    with pytest.raises(ValueError, match="续传配置"):
        adapter.prepare(replace(context, attempt_index=2))
    assert runner.run.call_count == before_resume


@pytest.mark.parametrize("signal", ["needs_human", "failed"])
def test_managed_stop_signal_prevents_resume_and_successor(tmp_path, signal):
    """首轮缺件，续传明确要求停止，不得再调用或激活成功后继。"""
    runner = Mock(supports_browser_host=False)
    adapter, _ = adapter_context(tmp_path, runner, "dsh")
    calls = []

    def invoke(command, **options):
        if command == ["dsh", "--version"]:
            return CommandResult(tuple(command), 0, "0.2.2-rc.5", "")
        if command[0] == "git":
            return CommandResult(tuple(command), 0, "base", "")
        calls.append(command)
        return CommandResult(
            tuple(command),
            0,
            "计划" if len(calls) == 1 else f"无法安全继续\nKC_RESULT: {signal}",
            "",
            session_id="session-1",
            token_usage=TokenUsage(input_tokens=10, output_tokens=5),
        )

    runner.run.side_effect = invoke
    store = SqliteWorkflowRunStore(tmp_path / "goal.db")
    service = WorkflowExecutionService(
        store, workflow_capability_catalog(), {"agent.lifecycle": adapter}
    )
    definition = WorkflowDefinition(
        id="goal-stop",
        revision="test",
        trigger="local",
        nodes=(
            node(agent="dsh", goal=dict(GOAL, strategy="managed", no_progress_turns=4)),
            node().model_copy(update={"id": "next"}),
        ),
        edges=(WorkflowEdge(source="write", on_result="success", target="next"),),
        run_budget=WorkflowRunBudget(tokens=30000, max_turns=4),
    )
    run = service.start_run(
        repository_id="local", workflow_definition=definition, trigger_inputs={}
    )
    service.process_run(run.run_id, tmp_path)
    (execution,) = store.list_executions(run.run_id)
    assert len(calls) == 2
    assert execution.result == signal
    assert execution.outputs["goal"]["stop_reason"] == "agent_stopped"
    assert execution.outputs[signal] and not execution.outputs["success"]
    assert execution.outputs["goal"]["usage"]["total_tokens"] == 30
    assert execution.outputs["completion"]["verdict"] == "incomplete"
    prompts = [
        call.kwargs["input_text"]
        for call in runner.run.call_args_list
        if "input_text" in call.kwargs
    ]
    assert '"remaining_token_budget": 30000' in prompts[0]
    assert json.loads(prompts[1].splitlines()[-1])["remaining_budget"]["tokens"] == 29985


@pytest.mark.parametrize("strategy", [None, "auto", "managed", "native"])
def test_codex_turn_limit_admission(tmp_path, strategy):
    """未支持硬限轮的原生驱动不能启动，自动模式只选择托管。"""
    runner = Mock()
    adapter, context = adapter_context(tmp_path, runner)
    if strategy:
        context = replace(context, node=node(goal=dict(GOAL, strategy=strategy)))
    allow_goal_version(runner)
    if strategy == "native":
        with pytest.raises(ValueError, match="native=unsupported.*max_turns"):
            adapter.prepare(context)
        runner.run.assert_not_called()
        return
    choice = adapter.prepare(context).effective_agent_config["goal"]
    assert choice["selected_driver"] == "managed"
    assert choice["strategy"] == (strategy or "auto")
    if strategy != "managed":
        assert "max_turns" in choice["selection_reason"]
