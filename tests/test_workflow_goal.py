"""自定义 Goal 节点的配置、执行与交付边界。"""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from backend.core.shared.models.agent_runner_config import AppConfig
from backend.core.shared.models.agent_runner_execution import CommandResult, TokenUsage
from backend.core.shared.models.agent_spec import BUILTIN_AGENT_SPECS
from backend.core.shared.models.workflow import WorkflowDefinition, WorkflowNode
from backend.core.shared.models.workflow_goal import WorkflowGoal
from backend.core.use_cases.workflow_definitions import (
    WorkflowDefinitionError,
    validate_workflow_definition,
)
from backend.core.use_cases.workflow_execution import (
    WorkflowExecutionContext,
    WorkflowOutcomeUnknownError,
)
from backend.engines.agent_runner.workflow_capabilities import workflow_capability_catalog
from backend.engines.agent_runner.workflow_capability_executors import WorkflowCapabilityAdapter
from backend.infrastructure.codex_goal import CodexGoalSession, fingerprint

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

    def __init__(self, stages, **limits):
        super().__init__(
            None,
            {
                "goal": WorkflowGoal(**GOAL, **limits).model_dump(),
                "timeout": 2,
                "model": "test-model",
                "effort": "low",
                "prompt": "生成报告",
            },
        )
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
            result(thread={"id": "t"}, model=params["model"])
        elif method == "thread/goal/set" and params["status"] == "paused":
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
    adapter, context = adapter_context(tmp_path, runner)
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
    adapter, context = adapter_context(tmp_path, runner)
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
    assert WorkflowGoal(**GOAL).strategy == "native"
    for strategy in ("auto", "native", "managed"):
        validate(node(goal={**GOAL, "strategy": strategy}))
    with pytest.raises(WorkflowDefinitionError, match="Goal"):
        validate(node(goal={**GOAL, "strategy": "automatic"}))
    validate(node(goal={"objective": "检查提交", "checks": [{"id": "head", "type": "git"}]}))


def test_auto_selects_native_without_calling_managed_driver(tmp_path, monkeypatch):
    from backend.engines.agent_runner import workflow_capability_executors as adapters

    monkeypatch.chdir(tmp_path)
    runner = Mock()
    adapter, context = adapter_context(tmp_path, runner)
    context = replace(context, node=node(goal={**GOAL, "strategy": "auto"}))
    report = Replay([[("a", "complete", "ok")]]).run()
    Path("report.md").unlink()
    report["usage"] = {"inputTokens": 30, "cachedInputTokens": 12, "outputTokens": 4}
    runner.run.return_value = CommandResult(("codex",), 0, json.dumps(report), "")
    allow_goal_version(runner)
    managed = Mock()
    monkeypatch.setattr(adapters, "run_standalone_goal", managed)

    outcome = adapter.prepare(context).execute()

    assert outcome.result == "success"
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
    assert '"gaps"' in prompts[1]

    Path(tmp_path, "report.md").unlink()
    with pytest.raises(WorkflowOutcomeUnknownError, match="不同的会话身份"):
        run_standalone_goal(resumed_context, effective, dependencies)
