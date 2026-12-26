"""显式工作流分组的结构校验、轮次记账与有界返工回归。"""

from __future__ import annotations

from pathlib import Path

import pytest

from backend.core.shared.models.workflow import (
    WorkflowDefinition,
    WorkflowRunState,
)
from backend.core.use_cases.workflow_definitions import (
    WorkflowDefinitionError,
    validate_workflow_definition,
)
from backend.core.use_cases.workflow_execution import (
    WorkflowExecutionOutcome,
    WorkflowExecutionService,
    WorkflowInvocationPlan,
)
from backend.engines.agent_runner.workflow_capabilities import workflow_capability_catalog
from backend.infrastructure.persistence.console_store_workflows import SqliteWorkflowRunStore


class _AgentExecutor:
    """记录结构化返工输入并提供可核对的本地基线。"""

    def __init__(self) -> None:
        self.rework_inputs: list[dict[str, object]] = []

    def prepare(self, context) -> WorkflowInvocationPlan:
        if context.node.id == "revise":
            self.rework_inputs.append(dict(context.inputs))
        return WorkflowInvocationPlan(
            execute=lambda: WorkflowExecutionOutcome(
                result="success",
                outputs={
                    "baseline_ref": {
                        "producer_execution_id": context.execution.execution_id,
                        "head": None,
                        "files": {},
                    }
                },
            )
        )


class _ReviewExecutor:
    """按受控序列返回检查结论或执行故障。"""

    def __init__(self, outcomes: list[WorkflowExecutionOutcome | Exception]) -> None:
        self._outcomes = outcomes
        self.call_count = 0

    def prepare(self, _context) -> WorkflowInvocationPlan:
        def execute() -> WorkflowExecutionOutcome:
            outcome = self._outcomes[self.call_count]
            self.call_count += 1
            if isinstance(outcome, Exception):
                raise outcome
            return outcome

        return WorkflowInvocationPlan(execute=execute)


class _CommandExecutor:
    """以无外部副作用的替身记录循环外命令激活。"""

    def __init__(self) -> None:
        self.node_ids: list[str] = []

    def prepare(self, context) -> WorkflowInvocationPlan:
        def execute() -> WorkflowExecutionOutcome:
            self.node_ids.append(context.node.id)
            return WorkflowExecutionOutcome(
                result="succeeded",
                outputs={
                    "baseline_ref": {
                        "producer_execution_id": context.execution.execution_id,
                        "head": None,
                        "files": {},
                    }
                },
            )

        return WorkflowInvocationPlan(execute=execute)


def _review_outcome(
    verdict: str,
    *,
    gaps: list[dict[str, object]] | None = None,
) -> WorkflowExecutionOutcome:
    result_by_verdict = {
        "complete": "success",
        "incomplete": "failed",
        "blocked": "needs_human",
        "unknown": "unknown",
    }
    result = result_by_verdict[verdict]
    return WorkflowExecutionOutcome(
        result=result,
        outputs={
            "completion": {
                "verdict": verdict,
                "gaps": gaps
                if gaps is not None
                else (
                    [{"id": "sources", "status": "incomplete", "summary": "缺少来源"}]
                    if verdict == "incomplete"
                    else []
                ),
            }
        },
        state="unknown" if result == "unknown" else "completed",
    )


def _loop_definition(*, max_iterations: int = 2) -> WorkflowDefinition:
    return WorkflowDefinition.model_validate(
        {
            "schema_version": 1,
            "id": "goal-demo",
            "revision": "loop-revision-1",
            "trigger": "local",
            "nodes": [
                {
                    "id": "collect",
                    "name": "收集",
                    "kind": "tool",
                    "capability": "tool.command",
                    "parameters": {"argv": ["collect"]},
                },
                {
                    "id": "draft",
                    "name": "撰写",
                    "kind": "agent",
                    "capability": "agent.lifecycle",
                    "parameters": {"role": "implementation"},
                    "max_activations": 1,
                },
                {
                    "id": "review",
                    "name": "复核",
                    "kind": "tool",
                    "capability": "tool.completion_check",
                    "inputs": {"baseline_ref": {"source": "previous"}},
                    "parameters": {
                        "checks": [
                            {
                                "id": "sources",
                                "type": "file",
                                "path": "sources.md",
                                "rule": "exists",
                            }
                        ]
                    },
                    "max_activations": max_iterations,
                },
                {
                    "id": "revise",
                    "name": "修订",
                    "kind": "agent",
                    "capability": "agent.lifecycle",
                    "parameters": {"role": "implementation"},
                    "max_activations": max_iterations - 1,
                },
                {
                    "id": "deliver",
                    "name": "交付",
                    "kind": "tool",
                    "capability": "tool.command",
                    "parameters": {"argv": ["deliver"]},
                },
            ],
            "edges": [
                {"source": "collect", "on_result": "succeeded", "target": "draft"},
                {"source": "draft", "on_result": "success", "target": "review"},
                {"source": "review", "on_result": "success", "target": "deliver"},
                {"source": "review", "on_result": "failed", "target": "revise"},
                {"source": "revise", "on_result": "success", "target": "review"},
            ],
            "loops": [
                {
                    "id": "writing-review",
                    "members": ["draft", "review", "revise"],
                    "entry": "draft",
                    "check": "review",
                    "rework_target": "revise",
                    "max_iterations": max_iterations,
                }
            ],
        }
    )


def _run_loop(
    repository_root: Path,
    review_outcomes: list[WorkflowExecutionOutcome | Exception],
    *,
    max_iterations: int = 2,
    max_nodes: int = 100,
    workflow_definition: WorkflowDefinition | None = None,
) -> tuple[object, SqliteWorkflowRunStore, _AgentExecutor, _CommandExecutor]:
    capabilities = workflow_capability_catalog()
    store = SqliteWorkflowRunStore(repository_root / "loop.db")
    agent_executor = _AgentExecutor()
    command_executor = _CommandExecutor()
    review_executor = _ReviewExecutor(review_outcomes)
    service = WorkflowExecutionService(
        store,
        capabilities,
        {
            "agent.lifecycle": agent_executor,
            "tool.command": command_executor,
            "tool.completion_check": review_executor,
        },
    )
    workflow_run = service.start_run(
        repository_id="sandbox",
        workflow_definition=workflow_definition or _loop_definition(max_iterations=max_iterations),
        trigger_inputs={},
    )
    final_run = service.process_run(workflow_run.run_id, repository_root, max_nodes=max_nodes)
    return final_run, store, agent_executor, command_executor


def _activation_counts(store: SqliteWorkflowRunStore, run_id: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    for execution in store.list_executions(run_id):
        counts[execution.node_id] = counts.get(execution.node_id, 0) + 1
    return counts


def test_incomplete_then_complete_repeats_only_revise_and_review(tmp_path: Path) -> None:
    """首轮缺件、次轮完成时只返工一次并保留两轮来源与缺口。"""
    final_run, store, agent_executor, command_executor = _run_loop(
        tmp_path, [_review_outcome("incomplete"), _review_outcome("complete")]
    )

    assert final_run.state is WorkflowRunState.SUCCEEDED
    assert _activation_counts(store, final_run.run_id) == {
        "collect": 1,
        "draft": 1,
        "review": 2,
        "revise": 1,
        "deliver": 1,
    }
    assert command_executor.node_ids == ["collect", "deliver"]
    executions = store.list_executions(final_run.run_id)
    revise_execution = next(execution for execution in executions if execution.node_id == "revise")
    first_review = next(
        execution
        for execution in executions
        if execution.node_id == "review" and execution.activation_index == 1
    )
    loop_input = agent_executor.rework_inputs[0]["loop"]
    assert loop_input == {
        "loop_id": "writing-review",
        "iteration": 2,
        "source_execution_id": first_review.execution_id,
        "gaps": [{"id": "sources", "status": "incomplete", "summary": "缺少来源"}],
    }
    assert revise_execution.checkpoint["workflow_loop"]["iteration"] == 2
    assert first_review.outputs["loop"]["exit_reason"] == "rework"
    second_review = next(
        execution
        for execution in executions
        if execution.node_id == "review" and execution.activation_index == 2
    )
    assert second_review.checkpoint["workflow_loop"]["iteration"] == 2
    assert second_review.outputs["loop"]["exit_reason"] == "complete"


def test_first_complete_skips_rework(tmp_path: Path) -> None:
    """第一轮完成直接走成功出口，不创建修订激活。"""
    final_run, store, agent_executor, _command_executor = _run_loop(
        tmp_path, [_review_outcome("complete")]
    )

    assert final_run.state is WorkflowRunState.SUCCEEDED
    assert _activation_counts(store, final_run.run_id)["review"] == 1
    assert "revise" not in _activation_counts(store, final_run.run_id)
    assert agent_executor.rework_inputs == []


def test_iteration_limit_preserves_gaps_without_delivery(tmp_path: Path) -> None:
    """第二轮仍缺件时保留缺口并停在上限，不交付也不进入第三轮。"""
    final_run, store, agent_executor, command_executor = _run_loop(
        tmp_path, [_review_outcome("incomplete"), _review_outcome("incomplete")]
    )

    assert final_run.state is WorkflowRunState.FAILED
    assert _activation_counts(store, final_run.run_id) == {
        "collect": 1,
        "draft": 1,
        "review": 2,
        "revise": 1,
    }
    assert command_executor.node_ids == ["collect"]
    assert len(agent_executor.rework_inputs) == 1
    last_review = store.list_executions(final_run.run_id)[-1]
    assert last_review.outputs["loop"]["exit_reason"] == "max_iterations"
    assert last_review.outputs["loop"]["gaps"][0]["id"] == "sources"


@pytest.mark.parametrize(
    ("review_outcome", "expected_state", "expected_result"),
    [
        (_review_outcome("blocked"), WorkflowRunState.FAILED, "needs_human"),
        (_review_outcome("unknown"), WorkflowRunState.NEEDS_RECONCILIATION, None),
        (
            WorkflowExecutionOutcome(result="failed", outputs={}),
            WorkflowRunState.FAILED,
            "failed",
        ),
        (
            WorkflowExecutionOutcome(
                result="failed", outputs={"completion": {"verdict": "complete", "gaps": []}}
            ),
            WorkflowRunState.FAILED,
            "failed",
        ),
        (_review_outcome("incomplete", gaps=[]), WorkflowRunState.FAILED, "failed"),
        (
            WorkflowExecutionOutcome(
                result="failed",
                outputs=_review_outcome("incomplete").outputs,
                attempt_error="review command crashed",
            ),
            WorkflowRunState.FAILED,
            "failed",
        ),
        (RuntimeError("review service unavailable"), WorkflowRunState.FAILED, "failed"),
    ],
)
def test_non_incomplete_and_system_failures_never_rework(
    tmp_path: Path,
    review_outcome: WorkflowExecutionOutcome | Exception,
    expected_state: WorkflowRunState,
    expected_result: str | None,
) -> None:
    """缺 verdict、矛盾结论、人工等待、未知结果和命令异常都禁止借道返工。"""
    final_run, store, agent_executor, command_executor = _run_loop(tmp_path, [review_outcome])

    assert final_run.state is expected_state
    assert "revise" not in _activation_counts(store, final_run.run_id)
    assert agent_executor.rework_inputs == []
    assert command_executor.node_ids == ["collect"]
    review_execution = next(
        execution
        for execution in store.list_executions(final_run.run_id)
        if execution.node_id == "review"
    )
    assert review_execution.result == expected_result


def test_repeated_gaps_stop_without_consuming_third_iteration(tmp_path: Path) -> None:
    """相同缺口没有进展时立即停止，即使仍声明了第三轮额度。"""
    final_run, store, agent_executor, _command_executor = _run_loop(
        tmp_path,
        [_review_outcome("incomplete"), _review_outcome("incomplete")],
        max_iterations=3,
    )

    assert final_run.state is WorkflowRunState.FAILED
    assert _activation_counts(store, final_run.run_id)["review"] == 2
    assert len(agent_executor.rework_inputs) == 1
    last_review = store.list_executions(final_run.run_id)[-1]
    assert last_review.outputs["loop"]["exit_reason"] == "no_progress"


def test_restart_uses_frozen_definition_and_existing_reservation(tmp_path: Path) -> None:
    """首轮提交返工后换进程并更新定义，旧运行不漂移也不重复分配同轮。"""
    final_run, store, agent_executor, command_executor = _run_loop(
        tmp_path,
        [_review_outcome("incomplete"), _review_outcome("complete")],
        max_nodes=3,
    )
    assert final_run.state is WorkflowRunState.RUNNING
    assert _activation_counts(store, final_run.run_id)["revise"] == 1
    original_revision = final_run.revision

    changed_definition = _loop_definition().model_copy(
        update={"revision": "loop-revision-2", "trigger": "changed"}
    )
    capabilities = workflow_capability_catalog()
    resumed_service = WorkflowExecutionService(
        SqliteWorkflowRunStore(tmp_path / "loop.db"),
        capabilities,
        {
            "agent.lifecycle": agent_executor,
            "tool.command": command_executor,
            "tool.completion_check": _ReviewExecutor([_review_outcome("complete")]),
        },
    )
    resumed_service.start_run(
        repository_id="sandbox",
        workflow_definition=changed_definition,
        trigger_inputs={},
    )
    resumed_run = resumed_service.process_run(final_run.run_id, tmp_path)
    repeated_run = resumed_service.process_run(final_run.run_id, tmp_path)

    assert resumed_run.state is WorkflowRunState.SUCCEEDED
    assert repeated_run.revision == original_revision
    assert resumed_run.frozen_definition.trigger == "local"
    assert _activation_counts(store, final_run.run_id) == {
        "collect": 1,
        "draft": 1,
        "review": 2,
        "revise": 1,
        "deliver": 1,
    }
    assert command_executor.node_ids == ["collect", "deliver"]


@pytest.mark.parametrize(
    ("mutation", "expected_message"),
    [
        ({"max_iterations": 0}, "max_iterations"),
        ({"entry": "revise"}, "入口"),
        ({"check": "draft"}, "检查"),
        ({"rework_target": "deliver"}, "返工目标"),
    ],
)
def test_loop_shape_is_validated(mutation: dict[str, object], expected_message: str) -> None:
    """分组字段必须指向符合职责的既有节点并使用正数上限。"""
    definition_payload = _loop_definition().model_dump(mode="json")
    definition_payload["loops"][0].update(mutation)
    if expected_message == "max_iterations":
        with pytest.raises(ValueError, match=expected_message):
            WorkflowDefinition.model_validate(definition_payload)
        return
    with pytest.raises(WorkflowDefinitionError, match=expected_message):
        validate_workflow_definition(
            WorkflowDefinition.model_validate(definition_payload), workflow_capability_catalog()
        )


@pytest.mark.parametrize(
    ("source_node", "expected_message"),
    [("draft", "首轮必须沿成功结果"), ("revise", "返工目标必须沿成功结果")],
)
def test_loop_requires_success_result_path_to_check(
    source_node: str, expected_message: str
) -> None:
    """入口和返工目标都不能只靠失败结果到达检查。"""
    definition_payload = _loop_definition().model_dump(mode="json")
    draft_review_edge = next(
        edge
        for edge in definition_payload["edges"]
        if edge["source"] == source_node and edge["target"] == "review"
    )
    draft_review_edge["on_result"] = "failed"

    with pytest.raises(WorkflowDefinitionError, match=expected_message):
        validate_workflow_definition(
            WorkflowDefinition.model_validate(definition_payload), workflow_capability_catalog()
        )


def test_entry_rework_target_reserves_one_activation_per_iteration() -> None:
    """入口兼任返工目标时，激活额度必须覆盖所有轮次。"""
    definition_payload = _loop_definition().model_dump(mode="json")
    definition_payload["loops"][0]["rework_target"] = "draft"
    definition_payload["loops"][0]["members"].remove("revise")
    definition_payload["nodes"] = [
        node for node in definition_payload["nodes"] if node["id"] != "revise"
    ]
    definition_payload["edges"] = [
        edge
        for edge in definition_payload["edges"]
        if edge["source"] != "revise"
        and not (edge["source"] == "review" and edge["on_result"] == "failed")
    ]
    definition_payload["edges"].append(
        {"source": "review", "on_result": "failed", "target": "draft"}
    )

    with pytest.raises(WorkflowDefinitionError, match="至少需要 2"):
        validate_workflow_definition(
            WorkflowDefinition.model_validate(definition_payload), workflow_capability_catalog()
        )

    draft_node = next(node for node in definition_payload["nodes"] if node["id"] == "draft")
    draft_node["max_activations"] = 2
    validate_workflow_definition(
        WorkflowDefinition.model_validate(definition_payload), workflow_capability_catalog()
    )


def test_rework_path_member_requires_activation_budget_per_rework(tmp_path: Path) -> None:
    """返工回路上的中间组员按每个返工段一次预留激活额度。"""
    definition_payload = _loop_definition(max_iterations=3).model_dump(mode="json")
    definition_payload["nodes"].append(
        {
            "id": "polish",
            "name": "润色",
            "kind": "agent",
            "capability": "agent.lifecycle",
            "parameters": {"role": "implementation"},
            "max_activations": 1,
        }
    )
    definition_payload["loops"][0]["members"].append("polish")
    definition_payload["edges"] = [
        edge for edge in definition_payload["edges"] if edge["source"] != "revise"
    ]
    definition_payload["edges"].extend(
        [
            {"source": "revise", "on_result": "success", "target": "polish"},
            {"source": "polish", "on_result": "success", "target": "review"},
        ]
    )

    with pytest.raises(WorkflowDefinitionError, match="polish 至少需要 2"):
        validate_workflow_definition(
            WorkflowDefinition.model_validate(definition_payload), workflow_capability_catalog()
        )

    polish_node = next(node for node in definition_payload["nodes"] if node["id"] == "polish")
    polish_node["max_activations"] = 2
    definition = WorkflowDefinition.model_validate(definition_payload)
    validate_workflow_definition(definition, workflow_capability_catalog())

    final_run, store, _, _ = _run_loop(
        tmp_path,
        [
            _review_outcome(
                "incomplete",
                gaps=[{"id": "sources", "status": "incomplete", "summary": "gap-1"}],
            ),
            _review_outcome(
                "incomplete",
                gaps=[{"id": "sources", "status": "incomplete", "summary": "gap-2"}],
            ),
            _review_outcome(
                "incomplete",
                gaps=[{"id": "sources", "status": "incomplete", "summary": "gap-3"}],
            ),
        ],
        workflow_definition=definition,
    )
    assert final_run.state is WorkflowRunState.FAILED
    assert _activation_counts(store, final_run.run_id) == {
        "collect": 1,
        "draft": 1,
        "review": 3,
        "revise": 2,
        "polish": 2,
    }
    last_review = max(
        (
            execution
            for execution in store.list_executions(final_run.run_id)
            if execution.node_id == "review"
        ),
        key=lambda execution: execution.activation_index,
    )
    assert last_review.outputs["loop"]["exit_reason"] == "max_iterations"


def test_shared_member_counts_first_and_rework_pass_activations(tmp_path: Path) -> None:
    """首轮与返工共同经过的组员必须同时具备两段激活额度。"""
    definition_payload = _loop_definition().model_dump(mode="json")
    definition_payload["nodes"].append(
        {
            "id": "mid",
            "name": "整理",
            "kind": "agent",
            "capability": "agent.lifecycle",
            "parameters": {"role": "implementation"},
            "max_activations": 1,
        }
    )
    definition_payload["loops"][0]["members"].append("mid")
    definition_payload["edges"] = [
        edge
        for edge in definition_payload["edges"]
        if not (edge["source"] in {"draft", "revise"} and edge["target"] == "review")
    ]
    definition_payload["edges"].extend(
        [
            {"source": "draft", "on_result": "success", "target": "mid"},
            {"source": "mid", "on_result": "success", "target": "review"},
            {"source": "revise", "on_result": "success", "target": "mid"},
        ]
    )

    with pytest.raises(WorkflowDefinitionError, match="mid 至少需要 2"):
        validate_workflow_definition(
            WorkflowDefinition.model_validate(definition_payload), workflow_capability_catalog()
        )

    mid_node = next(node for node in definition_payload["nodes"] if node["id"] == "mid")
    mid_node["max_activations"] = 2
    definition = WorkflowDefinition.model_validate(definition_payload)
    validate_workflow_definition(definition, workflow_capability_catalog())

    final_run, store, _, _ = _run_loop(
        tmp_path,
        [
            _review_outcome(
                "incomplete",
                gaps=[{"id": "sources", "status": "incomplete", "summary": "gap-1"}],
            ),
            _review_outcome(
                "incomplete",
                gaps=[{"id": "sources", "status": "incomplete", "summary": "gap-2"}],
            ),
        ],
        workflow_definition=definition,
    )
    assert final_run.state is WorkflowRunState.FAILED
    assert _activation_counts(store, final_run.run_id) == {
        "collect": 1,
        "draft": 1,
        "mid": 2,
        "review": 2,
        "revise": 1,
    }
    last_review = max(
        (
            execution
            for execution in store.list_executions(final_run.run_id)
            if execution.node_id == "review"
        ),
        key=lambda execution: execution.activation_index,
    )
    assert last_review.outputs["loop"]["exit_reason"] == "max_iterations"


def test_rework_target_on_first_round_path_counts_initial_activation() -> None:
    """返工目标若也在首轮成功路径上，还需为首轮预留一次激活。"""
    definition_payload = _loop_definition().model_dump(mode="json")
    definition_payload["edges"] = [
        edge
        for edge in definition_payload["edges"]
        if not (edge["source"] in {"draft", "revise"} and edge["target"] == "review")
    ]
    definition_payload["edges"].extend(
        [
            {"source": "draft", "on_result": "success", "target": "revise"},
            {"source": "revise", "on_result": "success", "target": "review"},
        ]
    )

    with pytest.raises(WorkflowDefinitionError, match="revise 至少需要 2"):
        validate_workflow_definition(
            WorkflowDefinition.model_validate(definition_payload), workflow_capability_catalog()
        )

    revise_node = next(node for node in definition_payload["nodes"] if node["id"] == "revise")
    revise_node["max_activations"] = 2
    validate_workflow_definition(
        WorkflowDefinition.model_validate(definition_payload), workflow_capability_catalog()
    )


def test_loop_rejects_unsupported_side_effects_and_alternate_reentry() -> None:
    """显式分组拒绝不可重放命令、绕过入口和第二条返工路径。"""
    command_member_payload = _loop_definition().model_dump(mode="json")
    revise_node = next(node for node in command_member_payload["nodes"] if node["id"] == "revise")
    revise_node.update(
        {"kind": "tool", "capability": "tool.command", "parameters": {"argv": ["revise"]}}
    )
    command_member_payload["edges"] = [
        edge if edge["source"] != "revise" else {**edge, "on_result": "succeeded"}
        for edge in command_member_payload["edges"]
    ]
    with pytest.raises(WorkflowDefinitionError, match="不支持重复激活"):
        validate_workflow_definition(
            WorkflowDefinition.model_validate(command_member_payload),
            workflow_capability_catalog(),
        )

    alternate_entry_payload = _loop_definition().model_dump(mode="json")
    alternate_entry_payload["nodes"].append(
        {
            "id": "outside",
            "name": "旁路",
            "kind": "tool",
            "capability": "tool.command",
            "parameters": {"argv": ["outside"]},
        }
    )
    alternate_entry_payload["edges"].append(
        {"source": "outside", "on_result": "succeeded", "target": "revise"}
    )
    with pytest.raises(WorkflowDefinitionError, match="唯一入口"):
        validate_workflow_definition(
            WorkflowDefinition.model_validate(alternate_entry_payload),
            workflow_capability_catalog(),
        )


def test_loop_rejects_member_unreachable_from_entry() -> None:
    """组员不得绕过入口独立激活，即使其能力本身允许重复执行。"""
    unreachable_payload = _loop_definition().model_dump(mode="json")
    unreachable_payload["nodes"].append(
        {
            "id": "orphan",
            "name": "独立写入",
            "kind": "agent",
            "capability": "agent.lifecycle",
            "parameters": {"role": "implementation"},
            "max_activations": 1,
        }
    )
    unreachable_payload["loops"][0]["members"].append("orphan")

    with pytest.raises(WorkflowDefinitionError, match="唯一入口"):
        validate_workflow_definition(
            WorkflowDefinition.model_validate(unreachable_payload), workflow_capability_catalog()
        )


def test_loop_rejects_overlap_and_requires_finite_sufficient_activations() -> None:
    """组间不得交叠，检查和返工节点必须有足够且有限的激活额度。"""
    overlap_payload = _loop_definition().model_dump(mode="json")
    overlap_payload["loops"].append(
        {
            "id": "overlap",
            "members": ["review"],
            "entry": "review",
            "check": "review",
            "rework_target": "review",
            "max_iterations": 2,
        }
    )
    with pytest.raises(WorkflowDefinitionError, match="重叠"):
        validate_workflow_definition(
            WorkflowDefinition.model_validate(overlap_payload), workflow_capability_catalog()
        )

    insufficient_payload = _loop_definition().model_dump(mode="json")
    review_node = next(node for node in insufficient_payload["nodes"] if node["id"] == "review")
    review_node["max_activations"] = 1
    with pytest.raises(WorkflowDefinitionError, match="至少需要 2"):
        validate_workflow_definition(
            WorkflowDefinition.model_validate(insufficient_payload),
            workflow_capability_catalog(),
        )


def test_legacy_bounded_cycle_keeps_original_semantics() -> None:
    """未声明 loops 的旧图不启用 verdict 门槛或分组记账。"""
    legacy_payload = _loop_definition().model_dump(mode="json")
    del legacy_payload["loops"]
    legacy_definition = WorkflowDefinition.model_validate(legacy_payload)
    validate_workflow_definition(legacy_definition, workflow_capability_catalog())

    assert legacy_definition.loops == ()
