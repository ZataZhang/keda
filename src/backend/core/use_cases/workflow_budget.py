"""Goal 轮次、绝对预算、进展指纹与可去重用量判定。"""

from __future__ import annotations

import copy
import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from backend.core.shared.models.workflow import (
    WorkflowGoal,
    WorkflowNode,
    WorkflowNodeExecution,
    WorkflowRun,
)

GOAL_CHECKPOINT_VERSION = 1
_DEFAULT_GOAL_SECONDS = 900


@dataclass(frozen=True)
class GoalBudgetContext:
    """一次 Goal 激活及其所属运行的冻结预算上下文。"""

    run: WorkflowRun
    node: WorkflowNode
    execution: WorkflowNodeExecution
    ownership_version: int
    execution_history: Sequence[WorkflowNodeExecution] = ()


@dataclass(frozen=True)
class GoalTurnObservation:
    """一次真实 Agent 调用后取得的完成证据、实际轮次和计量事实。"""

    completion: Mapping[str, object]
    invocation_usage: Mapping[str, object] | None
    event_id: str
    session_id: str | None
    observed_turns: int = 1


@dataclass(frozen=True)
class GoalBudgetDecision:
    """一轮结束后的新检查点与首个/全部停止原因。"""

    checkpoint: dict[str, object]
    stop_reasons: tuple[str, ...]
    needs_reconciliation: bool = False

    @property
    def can_continue(self) -> bool:
        """只有没有命中限制且计量可信时才允许追加轮次。"""
        return not self.stop_reasons and not self.needs_reconciliation


def workflow_goal(node: WorkflowNode) -> WorkflowGoal | None:
    """读取节点的 Goal 配置；未声明时保留原单次语义。"""
    raw_goal = node.parameters.get("goal")
    if raw_goal is None:
        return None
    return WorkflowGoal.model_validate(raw_goal)


def initialize_goal_checkpoint(context: GoalBudgetContext) -> dict[str, object]:
    """按运行与节点中更早的约束创建永不后延的绝对期限。"""
    started_at = _aware_datetime(context.execution.created_at, "execution.created_at")
    candidate_deadlines = [
        started_at + timedelta(seconds=context.node.budget_seconds or _DEFAULT_GOAL_SECONDS)
    ]
    run_budget = context.run.frozen_definition.run_budget
    if run_budget is not None and run_budget.seconds is not None:
        run_started_at = _aware_datetime(context.run.created_at, "run.created_at")
        candidate_deadlines.append(run_started_at + timedelta(seconds=run_budget.seconds))
    return {
        "version": GOAL_CHECKPOINT_VERSION,
        "run_id": context.run.run_id,
        "execution_id": context.execution.execution_id,
        "ownership_version": context.ownership_version,
        "started_at": started_at.isoformat(),
        "deadline": min(candidate_deadlines).isoformat(),
        "turn_count": 0,
        "no_progress_count": 0,
        "progress_fingerprint": None,
        "last_gaps": [],
        "last_attempt_id": None,
        "session_id": None,
        "usage": {"lanes": {}, "total_tokens": 0, "event_ids": []},
        "stop_reasons": [],
    }


def record_goal_turn(
    context: GoalBudgetContext,
    checkpoint: Mapping[str, object],
    observation: GoalTurnObservation,
) -> GoalBudgetDecision:
    """持久计算一轮后的用量、进展和按固定顺序排列的停止原因。"""
    goal = workflow_goal(context.node)
    if goal is None:
        raise ValueError("只有声明 goal 的节点可以记录 Goal 轮次。")
    updated_checkpoint = copy.deepcopy(dict(checkpoint))
    if updated_checkpoint.get("version") != GOAL_CHECKPOINT_VERSION:
        raise ValueError("Goal checkpoint 版本不受支持，必须人工核对。")
    updated_checkpoint["ownership_version"] = context.ownership_version
    existing_usage = updated_checkpoint.get("usage", {})
    existing_event_ids = (
        existing_usage.get("event_ids", []) if isinstance(existing_usage, Mapping) else []
    )
    if observation.event_id in existing_event_ids:
        existing_reasons = tuple(updated_checkpoint.get("stop_reasons", []))
        return GoalBudgetDecision(updated_checkpoint, existing_reasons)
    if type(observation.observed_turns) is not int or observation.observed_turns < 1:
        raise ValueError("Goal 实际轮次必须是正整数。")
    updated_checkpoint["turn_count"] = (
        int(updated_checkpoint.get("turn_count", 0)) + observation.observed_turns
    )
    updated_checkpoint["last_gaps"] = list(observation.completion.get("gaps", []))
    updated_checkpoint["session_id"] = observation.session_id
    _record_progress(updated_checkpoint, observation.completion)
    run_budget = context.run.frozen_definition.run_budget
    token_budget_declared = goal.token_budget is not None or (
        run_budget is not None and run_budget.tokens is not None
    )
    usage_status = _record_usage(
        updated_checkpoint, observation, token_budget_declared=token_budget_declared
    )
    decision = evaluate_goal_checkpoint(context, updated_checkpoint)
    return GoalBudgetDecision(
        checkpoint=decision.checkpoint,
        stop_reasons=decision.stop_reasons,
        needs_reconciliation=usage_status != "ok",
    )


def evaluate_goal_checkpoint(
    context: GoalBudgetContext, checkpoint: Mapping[str, object]
) -> GoalBudgetDecision:
    """在不发起新调用的前提下核对现有检查点的全部预算限制。"""
    goal = workflow_goal(context.node)
    if goal is None:
        raise ValueError("只有声明 goal 的节点可以核对 Goal 预算。")
    updated_checkpoint = copy.deepcopy(dict(checkpoint))
    if updated_checkpoint.get("version") != GOAL_CHECKPOINT_VERSION:
        raise ValueError("Goal checkpoint 版本不受支持，必须人工核对。")
    updated_checkpoint["ownership_version"] = context.ownership_version
    stop_reasons = _limit_reasons(context, updated_checkpoint, goal)
    updated_checkpoint["stop_reasons"] = list(stop_reasons)
    updated_checkpoint["first_stop_reason"] = stop_reasons[0] if stop_reasons else None
    return GoalBudgetDecision(updated_checkpoint, stop_reasons)


def goal_output(decision: GoalBudgetDecision) -> dict[str, object]:
    """返回运行详情中稳定、可机读的 Goal 预算与缺口摘要。"""
    checkpoint = decision.checkpoint
    return {
        "turn_count": checkpoint["turn_count"],
        "no_progress_count": checkpoint["no_progress_count"],
        "deadline": checkpoint["deadline"],
        "usage": copy.deepcopy(checkpoint["usage"]),
        "gaps": copy.deepcopy(checkpoint["last_gaps"]),
        "stop_reasons": list(decision.stop_reasons),
        "first_stop_reason": decision.stop_reasons[0] if decision.stop_reasons else None,
        "session_id": checkpoint.get("session_id"),
        "last_attempt_id": checkpoint.get("last_attempt_id"),
    }


def _record_progress(checkpoint: dict[str, object], completion: Mapping[str, object]) -> None:
    verdict = completion.get("verdict")
    if verdict == "complete":
        checkpoint["no_progress_count"] = 0
        checkpoint["progress_fingerprint"] = _progress_digest(completion)
        return
    progress_fingerprint = _progress_digest(completion)
    if checkpoint.get("progress_fingerprint") == progress_fingerprint:
        checkpoint["no_progress_count"] = int(checkpoint.get("no_progress_count", 0)) + 1
    else:
        checkpoint["no_progress_count"] = 1
    checkpoint["progress_fingerprint"] = progress_fingerprint


def _progress_digest(completion: Mapping[str, object]) -> str:
    evidence_position = {
        "verdict": completion.get("verdict"),
        "checks": [
            {
                "id": check.get("id"),
                "status": check.get("status"),
                "source": check.get("source"),
                "summary": check.get("summary"),
            }
            for check in completion.get("checks", [])
            if isinstance(check, Mapping)
        ],
        "cursor": completion.get("cursor"),
    }
    canonical_position = json.dumps(
        evidence_position, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(canonical_position.encode("utf-8")).hexdigest()


def _record_usage(
    checkpoint: dict[str, object],
    observation: GoalTurnObservation,
    *,
    token_budget_declared: bool,
) -> str:
    usage = checkpoint.setdefault("usage", {"lanes": {}, "total_tokens": 0, "event_ids": []})
    if not isinstance(usage, dict):
        return "invalid_checkpoint"
    event_ids = usage.setdefault("event_ids", [])
    lanes = usage.setdefault("lanes", {})
    if not isinstance(event_ids, list) or not isinstance(lanes, dict):
        return "invalid_checkpoint"
    if observation.event_id in event_ids:
        return "ok"
    invocation_usage = observation.invocation_usage
    if invocation_usage is None:
        return "missing" if token_budget_declared else "ok"
    totals = invocation_usage.get("totals")
    if not isinstance(totals, Mapping) or type(totals.get("total_tokens")) is not int:
        return "invalid" if token_budget_declared else "ok"
    reported_total = int(totals["total_tokens"])
    if reported_total < 0:
        return "invalid"
    measurement = str(invocation_usage.get("measurement") or "delta")
    source = str(invocation_usage.get("source") or "managed")
    lane_key = f"{source}:{observation.session_id or observation.event_id}"
    lane = lanes.setdefault(
        lane_key,
        {"source": source, "measurement": measurement, "high_water": 0, "total_tokens": 0},
    )
    if not isinstance(lane, dict) or lane.get("measurement") != measurement:
        return "invalid"
    if measurement == "cumulative":
        if reported_total < int(lane.get("high_water", 0)):
            return "regressed"
        lane["high_water"] = reported_total
        lane["total_tokens"] = reported_total
    elif measurement == "delta":
        lane["total_tokens"] = int(lane.get("total_tokens", 0)) + reported_total
        lane["high_water"] = lane["total_tokens"]
    else:
        return "invalid"
    event_ids.append(observation.event_id)
    goal_lanes = [
        lane_value
        for lane_value in lanes.values()
        if isinstance(lane_value, dict) and lane_value.get("source") == "goal"
    ]
    usage["total_tokens"] = sum(int(lane_value.get("total_tokens", 0)) for lane_value in goal_lanes)
    return "ok"


@dataclass(frozen=True)
class GoalRemainingBudget:
    """当前调用可用的轮次、token 与不可后延的绝对期限。"""

    turns: int
    tokens: int
    deadline: datetime

    def timeout_seconds(self, runner_limit: int) -> int:
        """在启动进程前扣除准备耗时，并核对可用额度。

        Args:
            runner_limit: 执行器的单次时限。

        Returns:
            本次进程可使用的秒数。

        Raises:
            TimeoutError: 已无可用时间、轮次或 token。
            ValueError: 执行器时限无效。
        """
        if runner_limit <= 0:
            raise ValueError("Goal 需要正数执行时限。")
        seconds = (self.deadline - datetime.now(timezone.utc)).total_seconds()
        if seconds <= 0 or self.turns <= 0 or self.tokens <= 0:
            raise TimeoutError("Goal 执行预算已耗尽。")
        return min(runner_limit, max(1, int(seconds)))


def remaining_goal_budget(
    context: GoalBudgetContext, checkpoint: Mapping[str, object], goal: WorkflowGoal
) -> GoalRemainingBudget:
    """为调用前检查、实际驱动和提示词计算同一份余额。

    Args:
        context: 当前激活与运行历史。
        checkpoint: 已冻结期限及本次激活已记账的消耗。
        goal: 当前节点的目标配置。

    Returns:
        同时满足节点和运行限制的剩余额度。

    Raises:
        ValueError: 检查点期限无法核对。
    """
    deadline = effective_workflow_deadline(
        context.node, context.execution, str(checkpoint["deadline"]), workflow_run=context.run
    )
    if deadline is None:
        raise ValueError("Goal 检查点缺少期限。")
    current_usage = checkpoint.get("usage", {})
    current_tokens = (
        int(current_usage.get("total_tokens", 0)) if isinstance(current_usage, Mapping) else 0
    )
    prior_tokens, prior_turns = _prior_goal_totals(context)
    current_turns = int(checkpoint.get("turn_count", 0))
    run_budget = context.run.frozen_definition.run_budget
    turns = goal.max_turns - current_turns
    token_limit = goal.token_budget
    if run_budget is not None:
        if run_budget.max_turns is not None:
            turns = min(turns, run_budget.max_turns - prior_turns - current_turns)
        if run_budget.tokens is not None:
            token_limit = min(token_limit, run_budget.tokens - prior_tokens)
    # 节点不扣上游消耗，运行总额扣除其他节点已用额度。
    tokens = token_limit - current_tokens
    return GoalRemainingBudget(turns=turns, tokens=tokens, deadline=deadline)


def _limit_reasons(
    context: GoalBudgetContext, checkpoint: Mapping[str, object], goal: WorkflowGoal
) -> tuple[str, ...]:
    reasons: list[str] = []
    remaining = remaining_goal_budget(context, checkpoint, goal)
    if workflow_deadline_has_passed(remaining.deadline):
        reasons.append("seconds")
    if remaining.tokens <= 0:
        reasons.append("tokens")
    if remaining.turns <= 0:
        reasons.append("max_turns")
    if int(checkpoint.get("no_progress_count", 0)) >= goal.no_progress_turns:
        reasons.append("no_progress")
    return tuple(reasons)


def _prior_goal_totals(context: GoalBudgetContext) -> tuple[int, int]:
    total_tokens = 0
    total_turns = 0
    for previous_execution in context.execution_history:
        if previous_execution.execution_id == context.execution.execution_id:
            continue
        previous_goal = previous_execution.outputs.get("goal")
        if not isinstance(previous_goal, Mapping):
            continue
        total_turns += int(previous_goal.get("turn_count", 0))
        previous_usage = previous_goal.get("usage")
        if isinstance(previous_usage, Mapping):
            total_tokens += int(previous_usage.get("total_tokens", 0))
    return total_tokens, total_turns


def _aware_datetime(value: str, field_name: str) -> datetime:
    try:
        parsed_datetime = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (AttributeError, ValueError) as exc:
        raise ValueError(f"{field_name} 不是有效的 ISO 时间。") from exc
    if parsed_datetime.tzinfo is None:
        raise ValueError(f"{field_name} 必须包含时区偏移。")
    return parsed_datetime.astimezone(timezone.utc)


def effective_workflow_deadline(
    node: WorkflowNode,
    execution: WorkflowNodeExecution,
    declared_deadline: str | None = None,
    *,
    workflow_run: WorkflowRun | None = None,
) -> datetime | None:
    """计算运行、节点声明与激活预算中最早的 UTC 期限。"""
    candidate_deadlines: list[datetime] = []
    prior_deadline = None if node.capability == "delivery.supervise" else execution.deadline
    for deadline_text in (prior_deadline, declared_deadline):
        if deadline_text is not None:
            candidate_deadlines.append(
                parse_workflow_datetime(deadline_text, field_name="deadline")
            )
    if node.budget_seconds is not None:
        activation_started_at = parse_workflow_datetime(
            execution.created_at, field_name="execution.created_at"
        )
        candidate_deadlines.append(activation_started_at + timedelta(seconds=node.budget_seconds))
    run_budget = workflow_run.frozen_definition.run_budget if workflow_run is not None else None
    if run_budget is not None and run_budget.seconds is not None:
        run_started_at = parse_workflow_datetime(
            workflow_run.created_at, field_name="run.created_at"
        )
        candidate_deadlines.append(run_started_at + timedelta(seconds=run_budget.seconds))
    return min(candidate_deadlines) if candidate_deadlines else None


def parse_workflow_datetime(value: str | None, *, field_name: str) -> datetime:
    """解析带时区的 ISO 时间，拒绝无法安全比较的墙钟值。"""
    if not isinstance(value, str) or not value:
        raise ValueError(f"工作流 {field_name} 必须是带时区的 ISO 时间。")
    try:
        parsed_datetime = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"工作流 {field_name} 不是有效的 ISO 时间。") from exc
    if parsed_datetime.tzinfo is None:
        raise ValueError(f"工作流 {field_name} 必须包含时区偏移。")
    return parsed_datetime.astimezone(timezone.utc)


def workflow_deadline_has_passed(deadline: datetime | None) -> bool:
    """检查持久期限是否已经到达。"""
    return deadline is not None and datetime.now(timezone.utc) >= deadline


def workflow_activation_counts(executions: Sequence[WorkflowNodeExecution]) -> dict[str, int]:
    """返回每个节点已经持久化的最大激活序号。"""
    counts: dict[str, int] = {}
    for execution in executions:
        counts[execution.node_id] = max(
            counts.get(execution.node_id, 0), execution.activation_index
        )
    return counts


__all__ = [
    "GOAL_CHECKPOINT_VERSION",
    "GoalBudgetContext",
    "GoalBudgetDecision",
    "GoalRemainingBudget",
    "GoalTurnObservation",
    "effective_workflow_deadline",
    "evaluate_goal_checkpoint",
    "goal_output",
    "initialize_goal_checkpoint",
    "parse_workflow_datetime",
    "record_goal_turn",
    "remaining_goal_budget",
    "workflow_activation_counts",
    "workflow_deadline_has_passed",
    "workflow_goal",
]
