"""Goal 预算、唯一执行者与外部写入安全恢复的核心回归。"""

from __future__ import annotations

import sqlite3
import sys
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace

import json
import os
import signal
import socket
import subprocess
from unittest.mock import Mock

import pytest

from backend.core.shared.models.agent_runner import AppConfig
from backend.core.shared.models.agent_runner_execution import CommandResult, TokenUsage
from backend.core.shared.models.workflow import (
    WorkflowCapability,
    WorkflowDefinition,
    WorkflowGoal,
    WorkflowNode,
    WorkflowNodeExecution,
    WorkflowNodeKind,
    WorkflowNodeState,
    WorkflowRun,
    WorkflowRunBudget,
    WorkflowRunState,
)
from backend.core.use_cases.workflow_budget import (
    GoalBudgetContext,
    GoalTurnObservation,
    initialize_goal_checkpoint,
    record_goal_turn,
)
from backend.core.use_cases.workflow_definitions import (
    WorkflowDefinitionError,
    validate_workflow_definition,
)
from backend.core.use_cases.workflow_execution import (
    WorkflowExecutionContext,
    WorkflowExecutionOutcome,
    WorkflowExecutionService,
    WorkflowInvocationPlan,
    WorkflowOutcomeUnknownError,
)
from backend.engines.agent_runner.workflow_capabilities import workflow_capability_catalog
from backend.engines.agent_runner.workflow_local_capabilities import (
    StandaloneAgentDependencies,
    _operation_writer_state_path,
    run_local_command,
    run_standalone_goal,
)
from backend.infrastructure.persistence.console_store_workflows import SqliteWorkflowRunStore
from backend.infrastructure.process_runner import SubprocessRunner

_NOW = "2099-01-01T00:00:00+00:00"


def _goal_context(
    *,
    goal: WorkflowGoal | None = None,
    run_budget: WorkflowRunBudget | None = None,
) -> GoalBudgetContext:
    selected_goal = goal or WorkflowGoal(
        objective="写出周报", expected_outputs=("reports/weekly.md",), no_progress_turns=10
    )
    node = WorkflowNode(
        id="write",
        name="撰写",
        kind=WorkflowNodeKind.AGENT,
        capability="agent.lifecycle",
        parameters={"role": "implementation", "goal": selected_goal.model_dump(mode="json")},
    )
    definition = WorkflowDefinition(
        id="goal-demo",
        revision="revision-1",
        trigger="manual",
        run_budget=run_budget,
        nodes=(node,),
    )
    run = WorkflowRun(
        run_id="run-1",
        repository_id="repo-1",
        workflow_id=definition.id,
        revision=definition.revision,
        definition_digest="digest",
        frozen_definition=definition,
        state=WorkflowRunState.RUNNING,
        created_at=_NOW,
        updated_at=_NOW,
    )
    execution = WorkflowNodeExecution(
        execution_id="execution-1",
        run_id=run.run_id,
        node_id=node.id,
        activation_index=1,
        state=WorkflowNodeState.RUNNING,
        input_fingerprint="input",
        created_at=_NOW,
        updated_at=_NOW,
    )
    return GoalBudgetContext(run, node, execution, ownership_version=1)


def _completion(*, complete: bool = False, summary: str = "缺少周报") -> dict[str, object]:
    status = "complete" if complete else "incomplete"
    check = {"id": "report", "status": status, "source": "file:weekly", "summary": summary}
    return {
        "verdict": status,
        "checks": [check],
        "gaps": [] if complete else [check],
    }


def _observation(
    event_id: str,
    *,
    complete: bool = False,
    summary: str = "缺少周报",
    total_tokens: int = 100,
    session_id: str = "session-1",
) -> GoalTurnObservation:
    return GoalTurnObservation(
        completion=_completion(complete=complete, summary=summary),
        invocation_usage={
            "source": "goal",
            "measurement": "cumulative",
            "totals": {"total_tokens": total_tokens},
        },
        event_id=event_id,
        session_id=session_id,
    )


def test_goal_allows_one_gap_then_finishes_immediately() -> None:
    """首轮缺件保留一次补做机会，第二轮证据完整后不再追加。"""
    context = _goal_context(goal=WorkflowGoal(objective="写周报", expected_outputs=("weekly.md",)))
    initial_checkpoint = initialize_goal_checkpoint(context)
    first_turn = record_goal_turn(context, initial_checkpoint, _observation("turn-1"))
    assert first_turn.can_continue
    assert first_turn.checkpoint["turn_count"] == 1
    assert first_turn.checkpoint["no_progress_count"] == 1

    second_turn = record_goal_turn(
        context,
        first_turn.checkpoint,
        _observation("turn-2", complete=True, total_tokens=140),
    )
    assert second_turn.can_continue
    assert second_turn.checkpoint["turn_count"] == 2
    assert second_turn.checkpoint["no_progress_count"] == 0
    assert second_turn.checkpoint["usage"]["total_tokens"] == 140


def test_same_evidence_stops_after_two_turns_but_changed_gap_can_continue() -> None:
    """回复措辞不参与进展；同一证据缺口连续两轮才停止。"""
    context = _goal_context(
        goal=WorkflowGoal(objective="写周报", expected_outputs=("weekly.md",), no_progress_turns=2)
    )
    first_turn = record_goal_turn(
        context, initialize_goal_checkpoint(context), _observation("turn-1")
    )
    changed_gap = record_goal_turn(
        context, first_turn.checkpoint, _observation("turn-2", summary="缺少来源")
    )
    assert changed_gap.checkpoint["no_progress_count"] == 1
    repeated_gap = record_goal_turn(
        context, changed_gap.checkpoint, _observation("turn-3", summary="缺少来源")
    )
    assert repeated_gap.stop_reasons == ("no_progress",)
    assert repeated_gap.checkpoint["turn_count"] == 3


def test_time_token_and_turn_limits_stop_another_invocation() -> None:
    """时间、token 和轮次各自产生明确首个停止原因。"""
    expired_context = _goal_context()
    expired_checkpoint = initialize_goal_checkpoint(expired_context)
    expired_checkpoint["deadline"] = "2000-01-01T00:00:00+00:00"
    expired_turn = record_goal_turn(
        expired_context, expired_checkpoint, _observation("expired-turn")
    )
    assert expired_turn.stop_reasons[0] == "seconds"

    token_context = _goal_context(
        goal=WorkflowGoal(objective="写周报", expected_outputs=("weekly.md",), token_budget=100)
    )
    token_turn = record_goal_turn(
        token_context, initialize_goal_checkpoint(token_context), _observation("token-turn")
    )
    assert token_turn.stop_reasons[0] == "tokens"

    turn_context = _goal_context(
        goal=WorkflowGoal(objective="写周报", expected_outputs=("weekly.md",), max_turns=1)
    )
    limited_turn = record_goal_turn(
        turn_context, initialize_goal_checkpoint(turn_context), _observation("only-turn")
    )
    assert limited_turn.stop_reasons == ("max_turns",)


def test_prior_goal_usage_only_consumes_run_level_token_budget() -> None:
    """前一 Goal 的用量只计入运行总额度，不占用后一 Goal 的本地额度。"""

    def context_with_prior_tokens(
        run_budget: WorkflowRunBudget | None,
    ) -> GoalBudgetContext:
        context = _goal_context(
            goal=WorkflowGoal(
                objective="写周报", expected_outputs=("weekly.md",), token_budget=100
            ),
            run_budget=run_budget,
        )
        previous_execution = context.execution.model_copy(
            update={
                "execution_id": "previous-execution",
                "outputs": {"goal": {"turn_count": 1, "usage": {"total_tokens": 100}}},
            }
        )
        return GoalBudgetContext(
            context.run,
            context.node,
            context.execution,
            context.ownership_version,
            (previous_execution,),
        )

    local_context = context_with_prior_tokens(None)
    local_turn = record_goal_turn(
        local_context,
        initialize_goal_checkpoint(local_context),
        _observation("local-first-turn", total_tokens=0),
    )
    assert local_turn.can_continue

    run_context = context_with_prior_tokens(WorkflowRunBudget(tokens=100))
    run_turn = record_goal_turn(
        run_context,
        initialize_goal_checkpoint(run_context),
        _observation("run-first-turn", total_tokens=0),
    )
    assert run_turn.stop_reasons == ("tokens",)


def test_duplicate_cumulative_usage_and_restart_preserve_high_water() -> None:
    """同一事件与相同累计值不重复扣减，重启后的更新保留期限和高水位。"""
    context = _goal_context()
    initial_checkpoint = initialize_goal_checkpoint(context)
    original_deadline = initial_checkpoint["deadline"]
    first_turn = record_goal_turn(context, initial_checkpoint, _observation("turn-1"))
    duplicate_event = record_goal_turn(context, first_turn.checkpoint, _observation("turn-1"))
    repeated_cumulative = record_goal_turn(context, first_turn.checkpoint, _observation("turn-2"))
    restarted_update = record_goal_turn(
        context,
        repeated_cumulative.checkpoint,
        _observation("turn-3", total_tokens=140),
    )
    assert duplicate_event.checkpoint["turn_count"] == 1
    assert duplicate_event.checkpoint["usage"]["total_tokens"] == 100
    assert repeated_cumulative.checkpoint["usage"]["total_tokens"] == 100
    assert restarted_update.checkpoint["usage"]["total_tokens"] == 140
    assert restarted_update.checkpoint["deadline"] == original_deadline
    assert restarted_update.checkpoint["started_at"] == initial_checkpoint["started_at"]

    regressed = record_goal_turn(
        context, restarted_update.checkpoint, _observation("turn-4", total_tokens=90)
    )
    assert regressed.needs_reconciliation


@pytest.mark.parametrize(
    ("output_count", "check_id", "error"),
    [
        (0, None, "至少需要一项"),
        (33, None, "1 到 32"),
        (32, "head", "1 到 32"),
        (1, "expected-output-1", "唯一"),
        (31, "head", None),
    ],
)
def test_goal_definition_requires_real_completion_conditions(
    output_count: int, check_id: str | None, error: str | None, tmp_path: Path
) -> None:
    """保存定义和消费旧快照都校验合并条件，拒绝时不能调用 Agent。"""
    if output_count > 32:
        with pytest.raises(ValueError, match="at most 32"):
            WorkflowGoal(
                objective="交付周报", expected_outputs=tuple(map(str, range(output_count)))
            )
        return
    goal = WorkflowGoal(
        objective="交付周报",
        expected_outputs=tuple(f"report-{index}.md" for index in range(output_count)),
        checks=({"id": check_id, "type": "git"},) if check_id else (),
        max_turns=1,
    )
    budget = _goal_context(goal=goal)
    definition = budget.run.frozen_definition
    if error is None:
        validate_workflow_definition(definition, workflow_capability_catalog())
        return
    with pytest.raises(WorkflowDefinitionError, match=error):
        validate_workflow_definition(definition, workflow_capability_catalog())
    process_runner = Mock()
    with pytest.raises(ValueError, match=error):
        run_standalone_goal(
            WorkflowExecutionContext(
                run=budget.run,
                node=budget.node,
                execution=budget.execution,
                inputs={},
                repository_root=tmp_path,
                attempt_index=1,
            ),
            {"role": "implementation", "agent": "fixture"},
            StandaloneAgentDependencies(AppConfig(), process_runner, goal_mode=True),
        )
    process_runner.run.assert_not_called()


@pytest.mark.parametrize(
    "failure_site",
    [
        "workflow_completion_capabilities.run_goal_completion",
        "workflow_local_capabilities.extract_agent_response_text",
        "workflow_local_capabilities.workflow_usage_output",
    ],
)
def test_goal_postprocessing_error_preserves_turn(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure_site: str
) -> None:
    """调用后异常即使有剩余轮次和重试额度也只落账一次，未知证据不派发。"""
    agent = Mock(
        return_value=CommandResult(
            command=("fixture",),
            return_code=0,
            stdout="KC_RESULT: success",
            stderr="",
            session_id="weekly",
            token_usage=TokenUsage(input_tokens=90, output_tokens=10),
        )
    )
    monkeypatch.setattr(
        "backend.engines.agent_runner.workflow_local_capabilities.run_agent_with_prompt", agent
    )
    fault = Mock(side_effect=RuntimeError("private details"))
    monkeypatch.setattr(f"backend.engines.agent_runner.{failure_site}", fault)
    budget = _goal_context()
    node = budget.node  # Goal 禁止整次重放，异常仍须保留已发生的调用。
    definition = budget.run.frozen_definition.model_copy(update={"nodes": (node,)})
    dependencies = StandaloneAgentDependencies(AppConfig(), SubprocessRunner(), goal_mode=True)

    class _Executor:
        def prepare(self, context: WorkflowExecutionContext) -> WorkflowInvocationPlan:
            return WorkflowInvocationPlan(
                execute=lambda: run_standalone_goal(
                    context, {"role": "implementation", "agent": "fixture"}, dependencies
                )
            )

    database = tmp_path / "postprocessing.db"
    service = WorkflowExecutionService(
        SqliteWorkflowRunStore(database),
        workflow_capability_catalog(),
        {node.capability: _Executor()},
    )
    run = service.start_run(
        repository_id="repo-1", workflow_definition=definition, trigger_inputs={}
    )
    service.process_run(run.run_id, tmp_path)
    agent.assert_called_once()
    fault.assert_called_once()
    fresh = SqliteWorkflowRunStore(database)
    assert fresh.get_run(run.run_id).state is WorkflowRunState.NEEDS_RECONCILIATION
    (attempt,) = fresh.list_attempts(run.run_id)
    (execution,) = fresh.list_executions(run.run_id)
    assert attempt.state == "unknown" and "private details" not in attempt.error_summary
    assert execution.outputs["completion"]["verdict"] == "unknown"
    assert execution.outputs["completion"]["baseline_ref"] == execution.checkpoint["baseline_ref"]
    goal = execution.outputs["goal"]
    checkpoint = execution.checkpoint["goal_budget"]
    assert goal["last_attempt_id"] == checkpoint["last_attempt_id"] == attempt.attempt_id
    assert goal["turn_count"] == checkpoint["turn_count"] == 1
    assert goal["session_id"] == "weekly" and not goal["stop_reasons"]
    assert goal["usage"] == checkpoint["usage"]
    if failure_site.endswith("workflow_usage_output"):
        assert execution.outputs["invocation_usage"] is None
        assert not goal["usage"]["event_ids"]
    else:
        assert goal["usage"]["total_tokens"] == 100
        assert len(goal["usage"]["event_ids"]) == 1


def _tool_definition() -> WorkflowDefinition:
    return WorkflowDefinition(
        id="write-once",
        revision="revision-1",
        trigger="manual",
        nodes=(
            WorkflowNode(
                id="write",
                name="写入",
                kind=WorkflowNodeKind.TOOL,
                capability="tool.command",
                parameters={"argv": ["unused"]},
            ),
        ),
    )


def _tool_capability() -> WorkflowCapability:
    return workflow_capability_catalog()["tool.command"]


@pytest.mark.parametrize("ownership", ["released", "claimed", "released_again"])
def test_released_writer_cannot_commit_after_new_owner_claim(
    tmp_path: Path, ownership: str
) -> None:
    """运行认领重新分配后，旧实例的完成事务失败且不能创建后继。"""
    store = SqliteWorkflowRunStore(tmp_path / "ownership.db")
    service = WorkflowExecutionService(store, {"tool.command": _tool_capability()}, {})
    run = service.start_run(
        repository_id="repo-1", workflow_definition=_tool_definition(), trigger_inputs={}
    )
    assert store.claim_run(run.run_id)
    assert store.claim_version(run.run_id) == 1
    execution = store.claim_next_execution(run.run_id)
    assert execution is not None
    attempt = store.start_attempt(
        execution.execution_id, effective_agent_config=None, invocation_id=None
    )
    store.release_run(run.run_id)

    second_store = SqliteWorkflowRunStore(tmp_path / "ownership.db")
    if ownership != "released":
        assert second_store.claim_run(run.run_id)
        assert second_store.claim_version(run.run_id) == 2
        if ownership == "released_again":
            second_store.release_run(run.run_id)
    before = second_store.get_run(run.run_id)
    successor = execution.model_copy(
        update={"execution_id": "next", "node_id": "accept", "state": WorkflowNodeState.PENDING}
    )
    stale_execution = execution.model_copy(
        update={"state": WorkflowNodeState.SUCCEEDED, "result": "succeeded"}
    )
    with pytest.raises(RuntimeError, match="认领"):
        store.finish_execution(
            stale_execution, (successor,), WorkflowRunState.SUCCEEDED, attempt_id=attempt.attempt_id
        )
    assert second_store.get_run(run.run_id) == before
    assert tuple(second_store.list_attempts(run.run_id)) == (attempt,)
    assert tuple(second_store.list_executions(run.run_id)) == (execution,)
    assert second_store.get_run(run.run_id).state is WorkflowRunState.RUNNING
    assert len(second_store.list_executions(run.run_id)) == 1
    second_store.release_run(run.run_id)


def test_operation_launch_checks_claim_version_and_manual_takeover(tmp_path: Path) -> None:
    """同一实例重新认领也不能沿用旧授权，独立连接取消后当前版本也不能启动。"""
    database = tmp_path / "launch.db"
    store = SqliteWorkflowRunStore(database)
    service = WorkflowExecutionService(store, {"tool.command": _tool_capability()}, {})
    run = service.start_run(
        repository_id="repo-1", workflow_definition=_tool_definition(), trigger_inputs={}
    )
    assert store.claim_run(run.run_id)
    execution = store.claim_next_execution(run.run_id)
    assert execution is not None
    old_version = store.claim_version(run.run_id)
    store.release_run(run.run_id)
    assert store.claim_run(run.run_id)
    current_version = store.claim_version(run.run_id)
    with (
        pytest.raises(RuntimeError, match="认领"),
        store.guard_operation_start(execution.execution_id, old_version),
    ):
        pytest.fail("旧版本进入写入窗口")
    with store.guard_operation_start(execution.execution_id, current_version):
        assert current_version > old_version
    SqliteWorkflowRunStore(database).cancel_run(run.run_id, reason="人工接管")
    with (
        pytest.raises(RuntimeError, match="取消"),
        store.guard_operation_start(execution.execution_id, current_version),
    ):
        pytest.fail("接管后进入写入窗口")
    store.release_run(run.run_id)


def test_nested_run_claims_on_shared_store_keep_distinct_tokens(tmp_path: Path) -> None:
    """同一存储实例嵌套认领父子运行时，子运行释放不清空父运行令牌。"""
    store = SqliteWorkflowRunStore(tmp_path / "nested-claims.db")
    service = WorkflowExecutionService(store, {"tool.command": _tool_capability()}, {})
    parent_run = service.start_run(
        repository_id="repo-1", workflow_definition=_tool_definition(), trigger_inputs={}
    )
    child_run = service.start_run(
        repository_id="repo-1", workflow_definition=_tool_definition(), trigger_inputs={}
    )

    assert store.claim_run(parent_run.run_id)
    parent_version = store.claim_version(parent_run.run_id)
    assert store.claim_run(child_run.run_id)
    store.release_run(child_run.run_id)

    assert store.claim_version(parent_run.run_id) == parent_version
    assert store.claim_next_execution(parent_run.run_id) is not None
    store.release_run(parent_run.run_id)

    claim_rows = (
        sqlite3.connect(str(tmp_path / "nested-claims.db"))
        .execute("SELECT run_id, owner_pid, owner_token, claim_version FROM workflow_run_claims")
        .fetchall()
    )
    claim_by_run = {row[0]: row for row in claim_rows}
    assert claim_by_run[parent_run.run_id][1:3] == (0, "")
    assert claim_by_run[parent_run.run_id][3] == parent_version

    assert store.claim_run(parent_run.run_id)
    assert store.claim_version(parent_run.run_id) == parent_version + 1
    store.release_run(parent_run.run_id)


def test_cancelled_run_has_no_automatic_continuation(tmp_path: Path) -> None:
    """人工取消优先于显式恢复，执行器不会收到新调用。"""
    calls: list[int] = []

    class _Executor:
        def prepare(self, _context: object) -> WorkflowInvocationPlan:
            return WorkflowInvocationPlan(
                execute=lambda: calls.append(1)
                or WorkflowExecutionOutcome(result="succeeded", outputs={})
            )

    store = SqliteWorkflowRunStore(tmp_path / "cancel.db")
    service = WorkflowExecutionService(
        store, {"tool.command": _tool_capability()}, {"tool.command": _Executor()}
    )
    run = service.start_run(
        repository_id="repo-1", workflow_definition=_tool_definition(), trigger_inputs={}
    )
    cancelled = service.cancel_run(run.run_id)
    resumed = service.process_run(run.run_id, tmp_path, explicit_resume=True)
    assert cancelled.state is WorkflowRunState.CANCELLED
    assert resumed.state is WorkflowRunState.CANCELLED
    assert calls == []
    assert store.list_executions(run.run_id)[0].checkpoint["manual_takeover"] is True


def _operation_context(
    repository_root: Path,
    *,
    writer_script: Path,
    query_script: Path,
    receipt_path: Path,
    marker_path: Path,
) -> SimpleNamespace:
    operation_id = "execution-1:write"
    node = WorkflowNode(
        id="write",
        name="写入",
        kind=WorkflowNodeKind.TOOL,
        capability="tool.command",
        parameters={
            "argv": [sys.executable, str(writer_script), str(marker_path), "{{operation_id}}"],
            "reconcile_argv": [
                sys.executable,
                str(query_script),
                str(receipt_path),
                "{{operation_id}}",
            ],
        },
    )
    return SimpleNamespace(
        node=node,
        inputs={},
        repository_root=repository_root,
        ownership_version=1,
        guard_operation_start=lambda _execution_id, _version: nullcontext(),
        execution=SimpleNamespace(
            execution_id="execution-1",
            checkpoint={
                "operation": {
                    "version": 1,
                    "operation_id": operation_id,
                    "status": "in_flight",
                }
            },
        ),
    )


def test_committed_receipt_skips_writer_and_only_records_completion(tmp_path: Path) -> None:
    """独立回执已提交时不再调用写入脚本，并保留操作确认位置。"""
    receipt_path = tmp_path / "receipt.json"
    marker_path = tmp_path / "writer-called.txt"
    writer_script = tmp_path / "writer.py"
    query_script = tmp_path / "query.py"
    writer_script.write_text(
        "from pathlib import Path; import sys; Path(sys.argv[1]).write_text('called', encoding='utf-8')",
        encoding="utf-8",
    )
    query_script.write_text(
        "import json, sys; print(json.dumps({'operation_id': sys.argv[2], 'status': 'committed'}))",
        encoding="utf-8",
    )
    receipt_path.write_text("{}", encoding="utf-8")
    context = _operation_context(
        tmp_path,
        writer_script=writer_script,
        query_script=query_script,
        receipt_path=receipt_path,
        marker_path=marker_path,
    )

    original = {"captured_at": "2026-12-21T00:00:00+00:00", "files": {}}
    context.execution.checkpoint["operation"]["baseline_ref"] = original
    outcome = run_local_command(context, SubprocessRunner())

    assert outcome.outputs["baseline_ref"] == original
    assert outcome.checkpoint["operation"]["baseline_ref"] == original
    assert outcome.result == "succeeded"
    assert outcome.outputs["recovered_without_replay"] is True
    assert outcome.outputs["operation_id"] == "execution-1:write"
    assert outcome.checkpoint["operation"]["status"] == "confirmed"
    assert not marker_path.exists()


def test_unreadable_receipt_never_replays_writer(tmp_path: Path) -> None:
    """回执与操作身份不匹配时失败闭合，写入脚本保持零调用。"""
    marker_path = tmp_path / "writer-called.txt"
    writer_script = tmp_path / "writer.py"
    query_script = tmp_path / "query.py"
    writer_script.write_text(
        "from pathlib import Path; import sys; Path(sys.argv[1]).write_text('called', encoding='utf-8')",
        encoding="utf-8",
    )
    query_script.write_text(
        "import json; print(json.dumps({'operation_id': 'other', 'status': 'committed'}))",
        encoding="utf-8",
    )
    context = _operation_context(
        tmp_path,
        writer_script=writer_script,
        query_script=query_script,
        receipt_path=tmp_path / "unused.json",
        marker_path=marker_path,
    )

    with pytest.raises(WorkflowOutcomeUnknownError, match="身份或状态"):
        run_local_command(context, SubprocessRunner())
    assert not marker_path.exists()


def _missing_receipt_context(tmp_path: Path) -> tuple[SimpleNamespace, Path]:
    """构造带 missing 只读回执的 in-flight 操作上下文。"""
    marker_path = tmp_path / "writer-called.txt"
    writer_script = tmp_path / "writer.py"
    query_script = tmp_path / "query.py"
    writer_script.write_text(
        "from pathlib import Path; import sys; Path(sys.argv[1]).write_text('called', encoding='utf-8')",
        encoding="utf-8",
    )
    query_script.write_text(
        "import json, sys; print(json.dumps({'operation_id': sys.argv[2], 'status': 'missing'}))",
        encoding="utf-8",
    )
    context = _operation_context(
        tmp_path,
        writer_script=writer_script,
        query_script=query_script,
        receipt_path=tmp_path / "receipt.json",
        marker_path=marker_path,
    )
    return context, marker_path


@pytest.mark.skipif(os.name != "posix", reason="写入进程组静止核对仅在 POSIX 上提供")
def test_missing_receipt_replay_requires_original_writer_group_settled(tmp_path: Path) -> None:
    """旧写入进程组仍存活时禁止重放，静止后同一操作只补写一次。"""
    context, marker_path = _missing_receipt_context(tmp_path)
    sleeper = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(30)"], process_group=0
    )
    state_path = _operation_writer_state_path(tmp_path, "execution-1:write")
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(
        json.dumps(
            {
                "operation_id": "execution-1:write",
                "pid": sleeper.pid,
                "host": socket.gethostname(),
            }
        ),
        encoding="utf-8",
    )
    try:
        with pytest.raises(WorkflowOutcomeUnknownError, match="仍存活"):
            run_local_command(context, SubprocessRunner())
        assert not marker_path.exists()
    finally:
        os.killpg(sleeper.pid, signal.SIGKILL)
        sleeper.wait(timeout=10)

    outcome = run_local_command(context, SubprocessRunner())

    assert outcome.result == "succeeded"
    assert marker_path.read_text(encoding="utf-8") == "called"


@pytest.mark.parametrize("identity_bytes", [None, b"[]", b"\xff"])
def test_missing_writer_identity_blocks_missing_receipt_replay(
    tmp_path: Path, identity_bytes: bytes | None
) -> None:
    """写入进程身份缺失或损坏时只读核对，不自动重放。"""
    context, marker_path = _missing_receipt_context(tmp_path)
    if identity_bytes is not None:
        state_path = _operation_writer_state_path(tmp_path, "execution-1:write")
        state_path.parent.mkdir(parents=True, exist_ok=True)
        state_path.write_bytes(identity_bytes)

    with pytest.raises(WorkflowOutcomeUnknownError, match="进程身份"):
        run_local_command(context, SubprocessRunner())
    assert not marker_path.exists()


def test_legacy_claim_rows_gain_versioned_identity_without_data_loss(tmp_path: Path) -> None:
    """旧认领表原地补齐身份，已有 host/pid/time 事实保持不变。"""
    database_path = tmp_path / "legacy-claims.db"
    with sqlite3.connect(database_path) as connection:
        connection.execute(
            "CREATE TABLE workflow_run_claims ("
            "run_id TEXT PRIMARY KEY, owner_host TEXT NOT NULL, owner_pid INTEGER NOT NULL, "
            "claimed_at TEXT NOT NULL)"
        )
        connection.execute(
            "INSERT INTO workflow_run_claims VALUES ('legacy-run', 'old-host', 123, 'old-time')"
        )

    SqliteWorkflowRunStore(database_path)

    with sqlite3.connect(database_path) as connection:
        claim_row = connection.execute(
            "SELECT owner_host, owner_pid, claimed_at, owner_token, claim_version "
            "FROM workflow_run_claims WHERE run_id = 'legacy-run'"
        ).fetchone()
    assert claim_row == (
        "old-host",
        123,
        "old-time",
        "legacy:old-host:123:old-time",
        1,
    )
