"""显式 Loop 分组的图约束、轮次重建与返工退出门槛。"""

from __future__ import annotations

import copy
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from backend.core.shared.models.workflow import (
    WorkflowCapability,
    WorkflowDefinition,
    WorkflowEdge,
    WorkflowLoop,
    WorkflowNode,
    WorkflowNodeExecution,
    WorkflowNodeState,
    WorkflowRun,
)

LOOP_CHECKPOINT_KEY = "workflow_loop"


@dataclass(frozen=True)
class WorkflowLoopReworkContext:
    """检查节点在选定返工边时的完整持久上下文。"""

    loop: WorkflowLoop
    execution: WorkflowNodeExecution
    outputs: Mapping[str, object]
    execution_history: Sequence[WorkflowNodeExecution]
    target_node: WorkflowNode
    workflow_run: WorkflowRun


@dataclass(frozen=True)
class WorkflowLoopReworkDecision:
    """返工边是否可分配，以及应随下一轮持久化的事实。"""

    allowed: bool
    exit_reason: str | None
    gaps: list[dict[str, object]]
    checkpoint: dict[str, object] | None = None


def validate_workflow_loops(
    definition: WorkflowDefinition,
    nodes_by_id: Mapping[str, WorkflowNode],
    capabilities: Mapping[str, WorkflowCapability],
) -> None:
    """校验分组唯一性、单入口、唯一回边、激活额度与重复副作用。

    Args:
        definition: 已解析的工作流定义。
        nodes_by_id: 按稳定 ID 索引的节点。
        capabilities: 当前能力目录。

    Returns:
        所有分组均合法时不返回内容。

    Raises:
        ValueError: 分组引用、图结构、额度或能力重放声明无效。
    """
    member_owners: dict[str, str] = {}
    loop_ids: set[str] = set()
    for workflow_loop in definition.loops:
        if workflow_loop.id in loop_ids:
            raise ValueError(f"Loop ID 重复：{workflow_loop.id}。")
        loop_ids.add(workflow_loop.id)
        for member_id in workflow_loop.members:
            if member_id not in nodes_by_id:
                raise ValueError(f"Loop {workflow_loop.id} 引用了不存在的组员 {member_id}。")
            if member_id in member_owners:
                raise ValueError(
                    f"Loop {workflow_loop.id} 与 {member_owners[member_id]} 的组员重叠：{member_id}。"
                )
            member_owners[member_id] = workflow_loop.id
        _validate_loop_references(workflow_loop, nodes_by_id)
        _validate_loop_capabilities(workflow_loop, nodes_by_id, capabilities)
        _validate_loop_edges(definition, workflow_loop, nodes_by_id)


def _validate_loop_references(
    workflow_loop: WorkflowLoop, nodes_by_id: Mapping[str, WorkflowNode]
) -> None:
    members = set(workflow_loop.members)
    for field_name, node_id in (
        ("入口", workflow_loop.entry),
        ("检查", workflow_loop.check),
        ("返工目标", workflow_loop.rework_target),
    ):
        if node_id not in members:
            raise ValueError(
                f"Loop {workflow_loop.id} 的{field_name}节点 {node_id} 不在 members 中。"
            )
    check_node = nodes_by_id[workflow_loop.check]
    if check_node.capability != "tool.completion_check":
        raise ValueError(f"Loop {workflow_loop.id} 的检查节点必须使用 tool.completion_check。")
    if workflow_loop.rework_target == workflow_loop.check:
        raise ValueError(f"Loop {workflow_loop.id} 的返工目标不能是检查节点自身。")


def _validate_loop_capabilities(
    workflow_loop: WorkflowLoop,
    nodes_by_id: Mapping[str, WorkflowNode],
    capabilities: Mapping[str, WorkflowCapability],
) -> None:
    for member_id in workflow_loop.members:
        capability = capabilities[nodes_by_id[member_id].capability]
        if not capability.repeatable:
            raise ValueError(f"Loop 组员 {member_id} 的能力 {capability.id} 不支持重复激活。")


def _validate_loop_edges(
    definition: WorkflowDefinition,
    workflow_loop: WorkflowLoop,
    nodes_by_id: Mapping[str, WorkflowNode],
) -> None:
    members = set(workflow_loop.members)
    successful_results_by_node = {
        member_id: _loop_success_results(nodes_by_id[member_id]) for member_id in members
    }
    external_entries = [
        edge for edge in definition.edges if edge.target in members and edge.source not in members
    ]
    if len(external_entries) > 1 or any(
        edge.target != workflow_loop.entry for edge in external_entries
    ):
        raise ValueError(f"Loop {workflow_loop.id} 只能从唯一入口 {workflow_loop.entry} 进入。")
    for entry_edge in external_entries:
        if _has_path(definition.edges, workflow_loop.check, entry_edge.source):
            raise ValueError(f"Loop {workflow_loop.id} 不允许其他重入路径。")

    external_exits = [
        edge for edge in definition.edges if edge.source in members and edge.target not in members
    ]
    if any(edge.source != workflow_loop.check for edge in external_exits):
        raise ValueError(f"Loop {workflow_loop.id} 的非检查节点不能绕过检查离开分组。")

    rework_edges = [
        edge
        for edge in definition.edges
        if edge.source == workflow_loop.check and edge.on_result == "failed"
    ]
    if len(rework_edges) != 1 or rework_edges[0].target != workflow_loop.rework_target:
        raise ValueError(f"Loop {workflow_loop.id} 必须声明唯一的检查 failed 返工边。")
    if not _has_path(
        definition.edges,
        workflow_loop.entry,
        workflow_loop.check,
        successful_results_by_node,
    ) or any(
        not _has_path(definition.edges, workflow_loop.entry, member_id) for member_id in members
    ):
        raise ValueError(
            f"Loop {workflow_loop.id} 的组员必须能从唯一入口到达，首轮必须沿成功结果到达检查。"
        )
    if not _has_path(
        definition.edges,
        workflow_loop.rework_target,
        workflow_loop.check,
        successful_results_by_node,
    ):
        raise ValueError(f"Loop {workflow_loop.id} 的返工目标必须沿成功结果回到检查节点。")

    reduced_edges = [edge for edge in definition.edges if edge != rework_edges[0]]
    if _members_have_cycle(reduced_edges, members):
        raise ValueError(f"Loop {workflow_loop.id} 除唯一返工边外不能包含其他回路。")
    internal_edges = [
        edge for edge in reduced_edges if edge.source in members and edge.target in members
    ]
    for member_id in workflow_loop.members:
        max_activations = nodes_by_id[member_id].max_activations
        if max_activations is None:
            raise ValueError(f"Loop 组员 {member_id} 必须声明正数 max_activations。")
        first_pass_count = 1 if _has_path(internal_edges, workflow_loop.entry, member_id) else 0
        rework_pass_count = (
            workflow_loop.max_iterations - 1
            if _has_path(internal_edges, workflow_loop.rework_target, member_id)
            else 0
        )
        required_count = max(1, first_pass_count + rework_pass_count)
        if max_activations < required_count:
            raise ValueError(
                f"Loop 组员 {member_id} 至少需要 {required_count} 次 max_activations。"
            )


def _loop_success_results(workflow_node: WorkflowNode) -> frozenset[str]:
    if workflow_node.capability == "tool.completion_check":
        return frozenset({"success"})
    if workflow_node.capability != "agent.lifecycle":
        return frozenset()
    role_name = workflow_node.parameters.get("role")
    if role_name in {"verifier", "review", "security_review"}:
        return frozenset({"approved"})
    if role_name in {"supervisor", "deliberate", "closeout"}:
        return frozenset({"ready"})
    if role_name == "content_generation":
        success_result = (
            "prd" if workflow_node.parameters.get("content_target") == "prd" else "issue"
        )
        return frozenset({success_result})
    return frozenset({"success"})


def _has_path(
    edges: Sequence[WorkflowEdge],
    source_id: str,
    target_id: str,
    allowed_results_by_source: Mapping[str, frozenset[str]] | None = None,
) -> bool:
    pending_node_ids = [source_id]
    visited_node_ids: set[str] = set()
    while pending_node_ids:
        current_node_id = pending_node_ids.pop()
        if current_node_id == target_id:
            return True
        if current_node_id in visited_node_ids:
            continue
        visited_node_ids.add(current_node_id)
        pending_node_ids.extend(
            edge.target
            for edge in edges
            if edge.source == current_node_id
            and (
                allowed_results_by_source is None
                or edge.on_result in allowed_results_by_source.get(current_node_id, frozenset())
            )
        )
    return False


def _members_have_cycle(edges: Sequence[object], members: set[str]) -> bool:
    adjacency: dict[str, list[str]] = {member_id: [] for member_id in members}
    for edge in edges:
        if edge.source in members and edge.target in members:
            adjacency[edge.source].append(edge.target)
    for member_id in members:
        pending_node_ids = list(adjacency[member_id])
        visited_node_ids: set[str] = set()
        while pending_node_ids:
            current_node_id = pending_node_ids.pop()
            if current_node_id == member_id:
                return True
            if current_node_id in visited_node_ids:
                continue
            visited_node_ids.add(current_node_id)
            pending_node_ids.extend(adjacency[current_node_id])
    return False


def loop_for_node(definition: WorkflowDefinition, node_id: str) -> WorkflowLoop | None:
    """返回节点所属的唯一显式分组。

    Args:
        definition: 当前运行冻结的工作流定义。
        node_id: 待查询的稳定节点 ID。

    Returns:
        节点所属分组；不属于任何显式分组时返回 None。
    """
    return next((loop for loop in definition.loops if node_id in loop.members), None)


def loop_iteration(workflow_loop: WorkflowLoop, execution: WorkflowNodeExecution) -> int | None:
    """从执行检查点重建轮次，缺字段时拒绝推断。

    Args:
        workflow_loop: 节点所属的显式分组。
        execution: 已持久化的节点激活。

    Returns:
        正数轮次；检查点缺失、分组不符或轮次无效时返回 None。
    """
    checkpoint = execution.checkpoint or {}
    loop_checkpoint = checkpoint.get(LOOP_CHECKPOINT_KEY)
    if (
        not isinstance(loop_checkpoint, Mapping)
        or loop_checkpoint.get("loop_id") != workflow_loop.id
    ):
        return None
    iteration = loop_checkpoint.get("iteration")
    return iteration if type(iteration) is int and iteration >= 1 else None


def initial_loop_checkpoint(workflow_loop: WorkflowLoop) -> dict[str, object]:
    """为作为整张图入口的 Loop entry 创建第一轮。

    Args:
        workflow_loop: 以当前节点作为入口的显式分组。

    Returns:
        不含来源执行和缺口的第一轮检查点。
    """
    return {
        "loop_id": workflow_loop.id,
        "iteration": 1,
        "source_execution_id": None,
        "gaps": [],
    }


def checkpoint_for_loop_edge(
    workflow_loop: WorkflowLoop,
    source_execution: WorkflowNodeExecution,
    target_node_id: str,
) -> dict[str, object] | None:
    """组内传播同一轮；只有从组外进入 entry 时创建第一轮。

    Args:
        workflow_loop: 目标节点所属的显式分组。
        source_execution: 触发当前连线的来源激活。
        target_node_id: 当前连线的目标节点 ID。

    Returns:
        可随目标激活保存的检查点；无法确认分组位置时返回 None。
    """
    if source_execution.node_id in workflow_loop.members:
        loop_checkpoint = (source_execution.checkpoint or {}).get(LOOP_CHECKPOINT_KEY)
        return copy.deepcopy(loop_checkpoint) if isinstance(loop_checkpoint, dict) else None
    if target_node_id == workflow_loop.entry:
        return {
            **initial_loop_checkpoint(workflow_loop),
            "source_execution_id": source_execution.execution_id,
        }
    return None


def evaluate_loop_rework(context: WorkflowLoopReworkContext) -> WorkflowLoopReworkDecision:
    """仅允许明确 incomplete 且仍有轮次、激活、预算和进展的检查返工。

    Args:
        context: 检查输出、当前激活、历史、返工目标和冻结运行预算。

    Returns:
        是否允许返工、退出原因、结构化缺口及下一轮检查点。
    """
    completion = context.outputs.get("completion")
    if not isinstance(completion, Mapping) or completion.get("verdict") != "incomplete":
        return WorkflowLoopReworkDecision(False, "invalid_verdict", [])
    raw_gaps = completion.get("gaps")
    if (
        not isinstance(raw_gaps, list)
        or not raw_gaps
        or any(not isinstance(gap, Mapping) for gap in raw_gaps)
    ):
        return WorkflowLoopReworkDecision(False, "invalid_gaps", [])
    gaps = [copy.deepcopy(dict(gap)) for gap in raw_gaps]
    iteration = loop_iteration(context.loop, context.execution)
    if iteration is None:
        return WorkflowLoopReworkDecision(False, "missing_iteration", gaps)
    if iteration >= context.loop.max_iterations:
        return WorkflowLoopReworkDecision(False, "max_iterations", gaps)
    next_activation = _next_activation(context.execution_history, context.target_node.id)
    if (
        context.target_node.max_activations is not None
        and next_activation > context.target_node.max_activations
    ):
        return WorkflowLoopReworkDecision(False, "activation_limit", gaps)
    if _run_budget_exhausted(context.workflow_run, context.execution_history):
        return WorkflowLoopReworkDecision(False, "run_budget", gaps)
    if _has_repeated_gaps(context, gaps):
        return WorkflowLoopReworkDecision(False, "no_progress", gaps)
    next_checkpoint = {
        "loop_id": context.loop.id,
        "iteration": iteration + 1,
        "source_execution_id": context.execution.execution_id,
        "gaps": copy.deepcopy(gaps),
    }
    return WorkflowLoopReworkDecision(True, None, gaps, next_checkpoint)


def loop_output(
    workflow_loop: WorkflowLoop,
    execution: WorkflowNodeExecution,
    gaps: Sequence[Mapping[str, object]],
    exit_reason: str | None,
) -> dict[str, object]:
    """生成可由 run-show 独立回读的分组计数与退出事实。

    Args:
        workflow_loop: 当前检查节点所属的显式分组。
        execution: 当前检查节点激活。
        gaps: 本轮检查产生的结构化缺口。
        exit_reason: 已确定的退出原因；继续返工前可为 None。

    Returns:
        包含分组 ID、轮次、来源执行、缺口和退出原因的输出。
    """
    return {
        "loop_id": workflow_loop.id,
        "iteration": loop_iteration(workflow_loop, execution),
        "source_execution_id": execution.execution_id,
        "gaps": copy.deepcopy(list(gaps)),
        "exit_reason": exit_reason,
    }


def initial_execution_checkpoint(
    definition: WorkflowDefinition, node_id: str
) -> dict[str, object] | None:
    """在根节点属于 Loop entry 时为首个待办固定第一轮。

    Args:
        definition: 新运行冻结的工作流定义。
        node_id: 根节点 ID。

    Returns:
        第一轮检查点；根节点不是分组入口时返回 None。
    """
    workflow_loop = loop_for_node(definition, node_id)
    if workflow_loop is None or workflow_loop.entry != node_id:
        return None
    return {LOOP_CHECKPOINT_KEY: initial_loop_checkpoint(workflow_loop)}


@dataclass(frozen=True)
class WorkflowSuccessorContext:
    """完成节点激活并规划直接后继所需的持久上下文。"""

    workflow_run: WorkflowRun
    execution: WorkflowNodeExecution
    node: WorkflowNode
    result: str
    attempt_error: str | None
    outputs: dict[str, object]
    checkpoint: dict[str, object] | None
    execution_history: Sequence[WorkflowNodeExecution]
    activation_counts: Mapping[str, int]
    input_resolver: Callable[..., dict[str, object]]
    execution_factory: Callable[..., WorkflowNodeExecution]


@dataclass(frozen=True)
class WorkflowSuccessorPlan:
    """节点完成事实、后继激活及激活额度停止标记。"""

    completed_execution: WorkflowNodeExecution
    successors: list[WorkflowNodeExecution]
    next_activation_limited: bool
    binding_failed: bool = False


def plan_workflow_successors(context: WorkflowSuccessorContext) -> WorkflowSuccessorPlan:
    """完成当前激活并规划后继，显式 Loop 同时应用返工门槛。

    Args:
        context: 冻结运行、当前结果、执行历史及输入和后继工厂。

    Returns:
        完成后的当前激活、待创建后继和激活额度停止标记。
    """
    active_loop = loop_for_node(context.workflow_run.frozen_definition, context.node.id)
    loop_exit_reason: str | None = None
    loop_gaps: list[dict[str, object]] = []
    if active_loop is not None and context.node.id == active_loop.check:
        loop_exit_reason = {
            "success": "complete",
            "blocked": "blocked",
            "needs_human": "needs_human",
        }.get(context.result)
    completed_execution = context.execution.model_copy(
        update={
            "state": (
                WorkflowNodeState.FAILED
                if context.result in {"failed", "blocked", "needs_human"}
                else WorkflowNodeState.SUCCEEDED
            ),
            "outputs": context.outputs,
            "result": context.result,
            "checkpoint": (
                context.checkpoint
                if context.checkpoint is not None
                else context.execution.checkpoint
            ),
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
    )
    completion_history = [
        previous_execution
        for previous_execution in context.execution_history
        if previous_execution.execution_id != context.execution.execution_id
    ] + [completed_execution]
    successors: list[WorkflowNodeExecution] = []
    next_activation_limited = False
    for edge in context.workflow_run.frozen_definition.edges:
        if edge.source != context.node.id or edge.on_result != context.result:
            continue
        target_node = next(
            workflow_node
            for workflow_node in context.workflow_run.frozen_definition.nodes
            if workflow_node.id == edge.target
        )
        target_loop = loop_for_node(context.workflow_run.frozen_definition, target_node.id)
        successor_loop_checkpoint: dict[str, object] | None = None
        is_rework_edge = bool(
            active_loop is not None
            and target_loop == active_loop
            and context.node.id == active_loop.check
            and context.result == "failed"
            and target_node.id == active_loop.rework_target
        )
        if is_rework_edge:
            assert active_loop is not None
            if context.attempt_error is not None:
                loop_exit_reason = "attempt_error"
                continue
            rework_decision = evaluate_loop_rework(
                WorkflowLoopReworkContext(
                    loop=active_loop,
                    execution=context.execution,
                    outputs=context.outputs,
                    execution_history=context.execution_history,
                    target_node=target_node,
                    workflow_run=context.workflow_run,
                )
            )
            loop_gaps = rework_decision.gaps
            if not rework_decision.allowed:
                loop_exit_reason = rework_decision.exit_reason
                continue
            successor_loop_checkpoint = rework_decision.checkpoint
            loop_exit_reason = "rework"
        elif target_loop is not None:
            successor_loop_checkpoint = checkpoint_for_loop_edge(
                target_loop, context.execution, target_node.id
            )
        activation_index = context.activation_counts.get(target_node.id, 0) + 1
        if (
            target_node.max_activations is not None
            and activation_index > target_node.max_activations
        ):
            next_activation_limited = True
            continue
        try:
            successor_inputs = context.input_resolver(
                target_node.inputs,
                executions=completion_history,
                previous_outputs=completed_execution.outputs,
            )
        except ValueError as exc:
            # 任一分支缺少输入时整批停止，避免部分后继先执行。
            stopped_execution = completed_execution.model_copy(
                update={"outputs": {**completed_execution.outputs, "error_summary": str(exc)}}
            )
            return WorkflowSuccessorPlan(stopped_execution, [], False, binding_failed=True)
        if (
            context.node.capability == "agent.lifecycle"
            and "repair_choice" in context.outputs
            and context.result in {"retry", "delegate", "repair_self"}
        ):
            successor_inputs["repair_source"] = context.execution.execution_id
        if is_rework_edge and successor_loop_checkpoint is not None:
            successor_inputs["loop"] = dict(successor_loop_checkpoint)
        successors.append(
            context.execution_factory(
                node_id=target_node.id,
                activation_index=activation_index,
                inputs=successor_inputs,
                checkpoint=(
                    {LOOP_CHECKPOINT_KEY: successor_loop_checkpoint}
                    if successor_loop_checkpoint is not None
                    else None
                ),
            )
        )
    if active_loop is not None and context.node.id == active_loop.check:
        if context.result == "failed" and loop_exit_reason is None:
            loop_exit_reason = "invalid_verdict"
        completed_execution = completed_execution.model_copy(
            update={
                "outputs": {
                    **context.outputs,
                    "loop": loop_output(
                        active_loop, context.execution, loop_gaps, loop_exit_reason
                    ),
                }
            }
        )
    return WorkflowSuccessorPlan(completed_execution, successors, next_activation_limited)


def _next_activation(executions: Sequence[WorkflowNodeExecution], node_id: str) -> int:
    return (
        max(
            (
                execution.activation_index
                for execution in executions
                if execution.node_id == node_id
            ),
            default=0,
        )
        + 1
    )


def _has_repeated_gaps(context: WorkflowLoopReworkContext, gaps: list[dict[str, object]]) -> bool:
    previous_checks = [
        execution
        for execution in context.execution_history
        if execution.execution_id != context.execution.execution_id
        and execution.node_id == context.loop.check
        and execution.state in {WorkflowNodeState.SUCCEEDED, WorkflowNodeState.FAILED}
    ]
    if not previous_checks:
        return False
    previous_completion = previous_checks[-1].outputs.get("completion")
    return isinstance(previous_completion, Mapping) and previous_completion.get("gaps") == gaps


def _run_budget_exhausted(
    workflow_run: WorkflowRun, execution_history: Sequence[WorkflowNodeExecution]
) -> bool:
    run_budget = workflow_run.frozen_definition.run_budget
    if run_budget is not None and run_budget.seconds is not None:
        started_at = datetime.fromisoformat(workflow_run.created_at.replace("Z", "+00:00"))
        deadline = started_at.astimezone(timezone.utc) + timedelta(seconds=run_budget.seconds)
        if datetime.now(timezone.utc) >= deadline:
            return True
    return any(
        isinstance(execution.outputs.get("goal"), Mapping)
        and bool(execution.outputs["goal"].get("stop_reasons"))
        for execution in execution_history
    )


__all__ = [
    "LOOP_CHECKPOINT_KEY",
    "WorkflowLoopReworkContext",
    "WorkflowLoopReworkDecision",
    "WorkflowSuccessorContext",
    "WorkflowSuccessorPlan",
    "checkpoint_for_loop_edge",
    "evaluate_loop_rework",
    "initial_execution_checkpoint",
    "loop_for_node",
    "loop_iteration",
    "loop_output",
    "plan_workflow_successors",
    "validate_workflow_loops",
]
