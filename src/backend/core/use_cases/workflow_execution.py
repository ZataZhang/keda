"""快照工作流运行、调度节点并保存可接续的执行事实。"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Callable, Mapping, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Literal, Protocol

from backend.core.shared.interfaces.agent_runner import (
    GitHubApiPermissionError,
    GitHubApiUnavailableError,
)
from backend.core.shared.interfaces.workflow import IWorkflowRunStore
from backend.core.shared.models.workflow import (
    WorkflowCapability,
    WorkflowDefinition,
    WorkflowNode,
    WorkflowNodeExecution,
    WorkflowNodeKind,
    WorkflowNodeState,
    WorkflowRun,
    WorkflowRunState,
    WorkflowWaitingCheckpoint,
)
from backend.core.shared.security.visible_text import redact_sensitive_values
from backend.core.use_cases.workflow_budget import (
    effective_workflow_deadline as _effective_deadline,
    parse_workflow_datetime as _parse_aware_datetime,
    workflow_activation_counts as _activation_counts,
    workflow_deadline_has_passed as _deadline_has_passed,
)
from backend.core.use_cases.workflow_definitions import validate_workflow_definition
from backend.core.use_cases.workflow_invocations import trace_workflow_attempt


class WorkflowOutcomeUnknownError(RuntimeError):
    """外部动作可能已执行，但本地无法确认结果。"""


class WorkflowResumeBlockedError(RuntimeError):
    """当前活动执行无法在不重复未知副作用的前提下安全续跑。"""


class WorkflowRunClaimedError(RuntimeError):
    """另一个存活的本机进程正在推进同一个工作流运行。"""


@dataclass(frozen=True)
class WorkflowExecutionContext:
    """单次节点激活的解析上下文。"""

    run: WorkflowRun
    execution: WorkflowNodeExecution
    node: WorkflowNode
    inputs: dict[str, object]
    repository_root: Path
    attempt_index: int
    execution_history: tuple[WorkflowNodeExecution, ...] = ()
    explicit_resume: bool = False
    ownership_version: int = 1
    failed_attempts: int = 0
    guard_operation_start: Callable[[str, int], AbstractContextManager[None]] | None = None
    checkpoint_verifier: Callable[[], None] | None = None
    cancel_check: Callable[[], bool] | None = None

    def remaining_seconds(self) -> int | None:
        """沿用激活截止时间，避免启动子进程时重置已消耗的预算。"""
        deadline = _effective_deadline(self.node, self.execution)
        if deadline is None:
            return None
        seconds = (deadline - datetime.now(timezone.utc)).total_seconds()
        if seconds <= 0:
            raise TimeoutError("节点执行预算已耗尽。")
        return max(1, int(seconds))


@dataclass(frozen=True)
class WorkflowExecutionOutcome:
    """能力调用返回的已知结果、等待位置或未知外部事实。"""

    result: str
    outputs: dict[str, object]
    state: Literal["completed", "waiting", "unknown"] = "completed"
    checkpoint: dict[str, object] | None = None
    resume_after: str | None = None
    deadline: str | None = None
    current_commit: str | None = None
    attempt_error: str | None = None


@dataclass(frozen=True)
class WorkflowInvocationPlan:
    """持久记录后即可执行的一次能力调用。"""

    execute: Callable[[], WorkflowExecutionOutcome]
    effective_agent_config: dict[str, object] | None = None
    invocation_id: str | None = None
    retry_transient_reads: bool = False
    reconcile_unknown_writes: bool = False
    recorded_inputs: dict[str, object] | None = None
    failure_outputs: dict[str, object] | None = None
    intent_checkpoint: dict[str, object] | None = None


class IWorkflowCapabilityExecutor(Protocol):
    """构造一个尚未产生副作用的能力调用计划。"""

    def prepare(self, context: WorkflowExecutionContext) -> WorkflowInvocationPlan:
        """解析实际配置与输入，再返回可执行计划。"""


class WorkflowExecutionService:
    """在严格运行存储上推进冻结定义中的可执行节点。"""

    def __init__(
        self,
        store: IWorkflowRunStore,
        capabilities: Mapping[str, WorkflowCapability],
        executors: Mapping[str, IWorkflowCapabilityExecutor],
        *,
        invocation_store: object | None = None,
    ) -> None:
        """绑定严格存储、能力描述目录与代码执行适配器。"""
        self._store = store
        self._capabilities = capabilities
        self._executors = executors
        self._invocation_store = invocation_store

    def start_run(
        self,
        *,
        repository_id: str,
        issue_number: int | None = None,
        workflow_definition: WorkflowDefinition,
        trigger_inputs: dict[str, object],
        selection_source: str = "unknown",
        explicit_invocation_overrides: dict[str, object] | None = None,
        current_commit: str | None = None,
    ) -> WorkflowRun:
        """校验定义并原子保存冻结版本和入口节点。"""
        validate_workflow_definition(workflow_definition, self._capabilities)
        now = _utc_now()
        invocation_overrides = dict(explicit_invocation_overrides or {})
        if selection_source != "unknown":
            invocation_overrides["workflow_selection_source"] = selection_source
        workflow_run = WorkflowRun(
            run_id=str(uuid.uuid4()),
            repository_id=repository_id,
            issue_number=issue_number,
            workflow_id=workflow_definition.id,
            selection_source=selection_source,
            revision=workflow_definition.revision,
            definition_digest=_definition_digest(workflow_definition),
            frozen_definition=workflow_definition,
            trigger_inputs=trigger_inputs,
            explicit_invocation_overrides=invocation_overrides,
            state=WorkflowRunState.PENDING,
            created_at=now,
            updated_at=now,
            current_commit=current_commit,
        )
        incoming_node_ids = {edge.target for edge in workflow_definition.edges}
        initial_executions = [
            _new_execution(
                run_id=workflow_run.run_id,
                node_id=workflow_node.id,
                activation_index=1,
                inputs=_resolve_bindings(
                    workflow_node.inputs,
                    trigger_inputs=trigger_inputs,
                    executions=(),
                ),
            )
            for workflow_node in workflow_definition.nodes
            if workflow_node.id not in incoming_node_ids
        ]
        return self._store.create_run(workflow_run, initial_executions)

    def cancel_run(self, run_id: str, *, reason: str = "操作员接管并取消自动续跑。") -> WorkflowRun:
        """记录人工接管决定，后续自动恢复不会分配新调用。"""
        return self._store.cancel_run(run_id, reason=reason)

    def reopen_delivery(self, run: WorkflowRun) -> None:
        """持有原运行认领后，新建一次返工激活，旧节点的失败结果保持不变。"""
        history = self._store.list_executions(run.run_id)
        if (
            not history
            or history[-1].state != WorkflowNodeState.FAILED
            or history[-1].node_id != "implement"
        ):
            raise WorkflowResumeBlockedError("交付失败位置已变化，不能开始新一轮实现。")
        self._store.reopen_delivery(
            run,
            _new_execution(
                run_id=run.run_id,
                node_id="claim",
                activation_index=_activation_counts(history).get("claim", 0) + 1,
                inputs={},
            ),
        )

    def process_run(
        self,
        run_id: str,
        repository_root: Path,
        *,
        max_nodes: int = 100,
        force_waiting: bool = False,
        explicit_resume: bool = False,
        owner_run_id: str | None = None,
        fail_if_claimed: bool = False,
        before_dispatch: Callable[[], None] | None = None,
        propagate_failure: bool = False,
    ) -> WorkflowRun:
        """在同机单运行认领内推进工作流，等待节点到期后可由后台接续。"""
        if max_nodes < 1:
            raise ValueError("max_nodes 必须为正数。")
        workflow_run = self._store.get_run(run_id)
        if workflow_run is None:
            raise FileNotFoundError(f"找不到工作流运行：{run_id}。")
        if workflow_run.state is WorkflowRunState.CANCELLED:
            return workflow_run
        if (
            workflow_run.is_supervision_child
            and owner_run_id != workflow_run.trigger_inputs["parent_run_id"]
        ):
            raise WorkflowResumeBlockedError(
                f"请恢复交付主运行 {workflow_run.trigger_inputs['parent_run_id']}。"
            )
        if (
            workflow_run.selection_source == "builtin_default"
            and workflow_run.workflow_id in {"commit-stages", "publication", "diagnosis"}
            and workflow_run.trigger_inputs.get("parent_run_id")
            and owner_run_id != workflow_run.trigger_inputs["parent_run_id"]
        ):
            raise WorkflowResumeBlockedError("内置交付子图只能由原主工作流接续。")
        if not self._store.claim_run(run_id):
            if fail_if_claimed:
                raise WorkflowRunClaimedError(f"工作流运行 {run_id} 正由另一个本机进程推进。")
            return workflow_run
        try:
            if before_dispatch is not None:
                before_dispatch()
            if explicit_resume:
                self._prepare_explicit_resume_claimed(workflow_run)
            return self._process_claimed_run(
                run_id,
                repository_root,
                max_nodes=max_nodes,
                explicit_resume=explicit_resume,
                force_waiting=force_waiting,
                propagate_failure=propagate_failure,
            )
        finally:
            self._store.release_run(run_id)

    def submit_human_review(
        self,
        run_id: str,
        repository_root: Path,
        *,
        decision: Literal["approved", "rework"],
        feedback: str | None = None,
    ) -> WorkflowRun:
        """接受等待中的通用人工响应并继续推进该运行。"""
        if decision not in {"approved", "rework"}:
            raise ValueError("decision 只接受 approved 或 rework。")
        if not self._store.claim_run(run_id):
            raise WorkflowRunClaimedError(f"工作流运行 {run_id} 正由另一个本机进程推进。")
        try:
            workflow_run = self._store.get_run(run_id)
            if workflow_run is None:
                raise FileNotFoundError(f"找不到工作流运行：{run_id}。")
            waiting_execution = next(
                (
                    execution
                    for execution in self._store.list_executions(run_id)
                    if execution.state is WorkflowNodeState.WAITING
                    and execution.result == "waiting"
                    and next(
                        node
                        for node in workflow_run.frozen_definition.nodes
                        if node.id == execution.node_id
                    ).capability
                    == "wait.human_review"
                ),
                None,
            )
            if waiting_execution is None:
                raise ValueError("该运行当前没有等待人工响应的 wait.human_review 节点。")
            if not self._store.requeue_interrupted_execution(
                waiting_execution.execution_id,
                allowed_states=(WorkflowNodeState.WAITING.value,),
                reason="已收到人工审阅响应。",
            ):
                raise WorkflowRunClaimedError("人工等待节点状态已变化，请重新查询运行。")
            active_execution = self._store.claim_next_execution(run_id)
            if active_execution is None:
                raise RuntimeError("无法认领刚刚重新排队的人工等待节点。")
            review_node = next(
                node
                for node in workflow_run.frozen_definition.nodes
                if node.id == active_execution.node_id
            )
            self._record_outcome(
                workflow_run,
                active_execution,
                review_node,
                WorkflowExecutionOutcome(
                    result=decision,
                    outputs={
                        **active_execution.outputs,
                        "decision": decision,
                        "feedback": feedback or "",
                    },
                ),
                attempt_id=None,
            )
            return self._process_claimed_run(
                run_id,
                repository_root,
                max_nodes=100,
                force_waiting=False,
            )
        finally:
            self._store.release_run(run_id)

    def _process_claimed_run(
        self,
        run_id: str,
        repository_root: Path,
        *,
        max_nodes: int,
        force_waiting: bool,
        explicit_resume: bool = False,
        propagate_failure: bool = False,
    ) -> WorkflowRun:
        """运行已由当前进程认领的工作流节点。"""
        for _node_number in range(max_nodes):
            workflow_run = self._store.get_run(run_id)
            if workflow_run is None:
                raise FileNotFoundError(f"找不到工作流运行：{run_id}。")
            if workflow_run.state in {
                WorkflowRunState.SUCCEEDED,
                WorkflowRunState.FAILED,
                WorkflowRunState.CANCELLED,
                WorkflowRunState.NEEDS_RECONCILIATION,
            }:
                return workflow_run
            execution = self._store.claim_next_execution(run_id, force_waiting=force_waiting)
            force_waiting = False
            if execution is None:
                return workflow_run
            node = next(
                (
                    workflow_node
                    for workflow_node in workflow_run.frozen_definition.nodes
                    if workflow_node.id == execution.node_id
                ),
                None,
            )
            if node is None:
                raise RuntimeError(f"冻结定义缺少执行节点 {execution.node_id}。")
            # 监督子图拥有 CI 期限，主节点须接收其超时终态，避免遗留等待中的子运行。
            if node.capability != "delivery.supervise":
                goal_precheck = self._goal_budget_precheck(workflow_run, execution, node)
                if goal_precheck is not None:
                    self._record_outcome(
                        workflow_run, execution, node, goal_precheck, attempt_id=None
                    )
                    continue
                if _deadline_has_passed(
                    _effective_deadline(node, execution, workflow_run=workflow_run)
                ):
                    self._record_outcome(
                        workflow_run,
                        execution,
                        node,
                        WorkflowExecutionOutcome(
                            result="failed",
                            outputs={
                                "error_summary": (f"节点 {node.id} 超过其持久等待或执行预算期限。")
                            },
                        ),
                        attempt_id=None,
                    )
                    continue
            executor = self._executors.get(node.capability)
            if executor is None:
                if node.capability.startswith("delivery."):
                    self._store.mark_needs_reconciliation(
                        execution.execution_id,
                        "原执行进程已退出，需核对工作树、分支及远端写入结果。",
                    )
                    continue
                self._finish_without_executor(workflow_run, execution, node)
                continue
            known_executions = self._store.list_executions(run_id)
            resolved_inputs = _resolve_bindings(
                node.inputs,
                trigger_inputs=workflow_run.trigger_inputs,
                executions=known_executions,
                previous_outputs=execution.inputs,
                saved_inputs=execution.inputs,
            )
            fingerprint = _stable_digest(resolved_inputs)
            execution = self._store.record_execution_inputs(
                execution.execution_id,
                resolved_inputs,
                fingerprint,
            )
            prior_attempts = [
                attempt
                for attempt in self._store.list_attempts(run_id)
                if attempt.execution_id == execution.execution_id
            ]
            context = WorkflowExecutionContext(
                run=workflow_run,
                execution=execution,
                node=node,
                inputs=resolved_inputs,
                repository_root=repository_root,
                attempt_index=len(prior_attempts) + 1,
                failed_attempts=sum(prior.state == "failed" for prior in prior_attempts),
                execution_history=tuple(known_executions),
                checkpoint_verifier=lambda key=execution.execution_id: self._store.checkpoint_verifier(
                    key
                ),
                explicit_resume=explicit_resume,
                ownership_version=self._store.claim_version(run_id),
                cancel_check=lambda: (
                    (current_run := self._store.get_run(run_id)) is not None
                    and current_run.state is WorkflowRunState.CANCELLED
                ),
                guard_operation_start=self._store.guard_operation_start,
            )
            try:
                plan = executor.prepare(context)
            except Exception as exc:  # noqa: BLE001 - configuration failure has no side effect.
                failed_attempt = self._store.start_attempt(execution.execution_id, None, None)
                self._store.finish_attempt(failed_attempt.attempt_id, "failed", str(exc))
                self._handle_execution_failure(workflow_run, execution, node, str(exc))
                if (
                    propagate_failure
                    and self._store.get_run(run_id).state == WorkflowRunState.FAILED
                ):
                    raise
                continue
            if plan.recorded_inputs:
                snapshot = {**plan.recorded_inputs, **resolved_inputs}
                execution = self._store.record_execution_inputs(
                    execution.execution_id, snapshot, _stable_digest(snapshot)
                )
            attempt = self._store.start_attempt(
                execution.execution_id,
                plan.effective_agent_config,
                plan.invocation_id,
            )
            if plan.intent_checkpoint is not None:
                self._store.record_operation_intent(
                    execution.execution_id, attempt.attempt_id, plan.intent_checkpoint
                )
            try:
                with trace_workflow_attempt(workflow_run, attempt, node.id, self._invocation_store):
                    outcome = plan.execute()
            except KeyboardInterrupt:
                self._store.mark_needs_reconciliation(
                    execution.execution_id,
                    "用户中断了正在执行的操作，请核对工作树和远端结果。",
                    attempt_id=attempt.attempt_id,
                )
                raise
            except WorkflowOutcomeUnknownError as exc:
                current_run = self._store.get_run(run_id)
                if current_run is not None and current_run.state is WorkflowRunState.CANCELLED:
                    return current_run
                deferred = (
                    plan.reconcile_unknown_writes
                    and not _has_exception_cause(exc, GitHubApiPermissionError)
                    and self._defer_recovery_checkpoint(
                        workflow_run,
                        execution,
                        node,
                        attempt.attempt_id,
                        str(exc),
                        checkpoint_kind="reconcile_runner_external_operation",
                    )
                )
                if not deferred:
                    self._store.mark_needs_reconciliation(
                        execution.execution_id,
                        str(exc),
                        attempt_id=attempt.attempt_id,
                    )
                continue
            except Exception as exc:  # noqa: BLE001 - retry policy is persisted per node.
                summary = str(exc)
                if plan.failure_outputs is not None:
                    summary = redact_sensitive_values(summary)[:1024] or type(exc).__name__
                    execution = execution.model_copy(update={"outputs": plan.failure_outputs})
                deferred = (
                    plan.retry_transient_reads
                    and isinstance(exc, GitHubApiUnavailableError)
                    and exc.is_write is False
                    and self._defer_recovery_checkpoint(
                        workflow_run, execution, node, attempt.attempt_id, summary
                    )
                )
                if not deferred:
                    self._store.finish_attempt(attempt.attempt_id, "failed", summary)
                    self._handle_execution_failure(workflow_run, execution, node, summary)
                if (
                    propagate_failure
                    and self._store.get_run(run_id).state == WorkflowRunState.FAILED
                ):
                    raise
                continue
            self._record_outcome(workflow_run, execution, node, outcome, attempt.attempt_id)
        return self._store.get_run(run_id) or _missing_run(run_id)

    def _goal_budget_precheck(
        self,
        workflow_run: WorkflowRun,
        execution: WorkflowNodeExecution,
        node: WorkflowNode,
    ) -> WorkflowExecutionOutcome | None:
        """在创建新尝试前核对 Goal 限额，并保留等待前的证据与缺口。"""
        from backend.core.use_cases.workflow_budget import (
            GoalBudgetContext,
            evaluate_goal_checkpoint,
            goal_output,
            initialize_goal_checkpoint,
            workflow_goal,
        )

        if workflow_goal(node) is None:
            return None
        checkpoint_root = dict(execution.checkpoint or {})
        stored_checkpoint = checkpoint_root.get("goal_budget")
        budget_context = GoalBudgetContext(
            run=workflow_run,
            node=node,
            execution=execution,
            ownership_version=self._store.claim_version(workflow_run.run_id),
            execution_history=tuple(self._store.list_executions(workflow_run.run_id)),
        )
        decision = (
            evaluate_goal_checkpoint(budget_context, stored_checkpoint)
            if isinstance(stored_checkpoint, dict)
            else evaluate_goal_checkpoint(
                budget_context, initialize_goal_checkpoint(budget_context)
            )
        )
        if not decision.stop_reasons:
            return None
        checkpoint_root["goal_budget"] = decision.checkpoint
        first_stop_reason = decision.stop_reasons[0]
        return WorkflowExecutionOutcome(
            result="failed",
            outputs={
                **execution.outputs,
                "goal": goal_output(decision),
                "success": False,
                "ready": False,
                "failed": True,
                "needs_human": False,
                "error_summary": (
                    f"Goal 已达到 {first_stop_reason} 上限；"
                    f"全部停止原因={list(decision.stop_reasons)}。"
                ),
            },
            checkpoint=checkpoint_root,
        )

    def _prepare_explicit_resume_claimed(self, workflow_run: WorkflowRun) -> None:
        """已持有运行认领时预检并重排可安全核对的中断工具节点。"""
        run_id = workflow_run.run_id
        node_by_id = {
            workflow_node.id: workflow_node
            for workflow_node in workflow_run.frozen_definition.nodes
        }
        interrupted_executions = [
            execution
            for execution in self._store.list_executions(run_id)
            if execution.state
            in {
                WorkflowNodeState.RUNNING,
                WorkflowNodeState.NEEDS_RECONCILIATION,
            }
        ]
        resumable_executions: list[WorkflowNodeExecution] = []
        for execution in interrupted_executions:
            if (
                workflow_run.selection_source == "builtin_default"
                and workflow_run.workflow_id in {"delivery", "blocked"}
                and execution.node_id != "supervise"
            ):
                raise WorkflowResumeBlockedError(
                    "内置交付必须先核实工单认领、工作树及原子图，请从工单恢复入口接续。"
                )
            node = node_by_id.get(execution.node_id)
            if node is None:
                raise WorkflowResumeBlockedError(
                    f"冻结定义缺少活动节点 {execution.node_id}，不能安全续跑。"
                )
            if node.kind is WorkflowNodeKind.AGENT:
                raise WorkflowResumeBlockedError(
                    f"Agent 节点 {node.id} 的结果尚未核实。请先核对 Agent 会话和工作树，再决定是否重试。"
                )
            operation = (execution.checkpoint or {}).get("operation")
            if node.capability == "tool.command" and not (
                isinstance(operation, dict)
                and operation.get("status") == "in_flight"
                and isinstance(operation.get("operation_id"), str)
                and isinstance(node.parameters.get("reconcile_argv"), list)
            ):
                if execution.state is WorkflowNodeState.RUNNING:
                    self._store.mark_needs_reconciliation(
                        execution.execution_id,
                        "旧命令缺少可核对的操作身份和只读回执查询，禁止重放。",
                    )
                continue
            resumable_executions.append(execution)
        for execution in resumable_executions:
            requeued = self._store.requeue_interrupted_execution(
                execution.execution_id,
                allowed_states=[
                    execution.state.value,
                ],
                reason="操作员显式恢复；能力适配器将先读取已保存的目标与外部恢复账本。",
            )
            if not requeued:
                continue

    def _record_outcome(
        self,
        workflow_run: WorkflowRun,
        execution: WorkflowNodeExecution,
        node: WorkflowNode,
        outcome: WorkflowExecutionOutcome,
        attempt_id: str | None,
    ) -> None:
        """记录一次已返回的节点结果，并同事务创建后续节点。"""
        capability = self._capabilities[node.capability]
        if outcome.result not in capability.outputs:
            if attempt_id is not None:
                self._store.finish_attempt(
                    attempt_id,
                    "failed",
                    f"能力返回了未声明的结果 {outcome.result}。",
                )
            self._handle_execution_failure(
                workflow_run,
                execution,
                node,
                f"能力 {node.capability} 返回未声明结果 {outcome.result}。",
            )
            return
        checkpoint = outcome.checkpoint
        if (
            checkpoint is not None
            and attempt_id is not None
            and (outcome.state == "completed" or "goal_budget" in checkpoint)
        ):
            checkpoint = {**checkpoint, "last_attempt_id": attempt_id}
            if "goal_budget" in checkpoint:
                checkpoint["goal_budget"] = {
                    **checkpoint["goal_budget"],
                    "last_attempt_id": attempt_id,
                }
        outputs = _goal_outputs_with_attempt(outcome.outputs, attempt_id)
        if outcome.state == "unknown":
            self._store.mark_needs_reconciliation(
                execution.execution_id,
                outcome.attempt_error or "外部结果未知。",
                attempt_id=attempt_id,
                outputs=outputs,
                checkpoint=checkpoint,
            )
            return
        if outcome.state == "waiting":
            if checkpoint is None or outcome.resume_after is None or outcome.deadline is None:
                if attempt_id is not None:
                    self._store.finish_attempt(
                        attempt_id,
                        "failed",
                        "waiting 结果必须带 checkpoint、resume_after 和 deadline。",
                    )
                self._handle_execution_failure(
                    workflow_run,
                    execution,
                    node,
                    "waiting 结果必须带 checkpoint、resume_after 和 deadline。",
                )
                return
            try:
                resume_after = _parse_aware_datetime(
                    outcome.resume_after, field_name="resume_after"
                )
                deadline = _effective_deadline(
                    node, execution, outcome.deadline, workflow_run=workflow_run
                )
            except ValueError as exc:
                if attempt_id is not None:
                    self._store.finish_attempt(attempt_id, "failed", str(exc))
                self._handle_execution_failure(workflow_run, execution, node, str(exc))
                return
            if _deadline_has_passed(deadline):
                self._record_outcome(
                    workflow_run,
                    execution,
                    node,
                    WorkflowExecutionOutcome(
                        result="failed",
                        outputs={
                            **outcome.outputs,
                            "error_summary": f"节点 {node.id} 的等待预算已耗尽。",
                        },
                        checkpoint=checkpoint,
                        attempt_error=outcome.attempt_error,
                    ),
                    attempt_id=attempt_id,
                )
                return
            resume_after = min(resume_after, deadline)
            self._store.save_waiting_checkpoint(
                WorkflowWaitingCheckpoint(
                    execution_id=execution.execution_id,
                    checkpoint=checkpoint,
                    resume_after=resume_after.isoformat(),
                    deadline=deadline.isoformat(),
                    result=outcome.result,
                    outputs=outputs,
                    attempt_id=attempt_id,
                    attempt_state="failed" if outcome.attempt_error else "succeeded",
                    error_summary=outcome.attempt_error,
                )
            )
            return

        execution_history = list(self._store.list_executions(workflow_run.run_id))
        activation_counts = _activation_counts(execution_history)
        successors: list[WorkflowNodeExecution] = []
        next_activation_limited = False
        completed_execution = execution.model_copy(
            update={
                "state": (
                    WorkflowNodeState.FAILED
                    if outcome.result in {"failed", "blocked", "needs_human"}
                    else WorkflowNodeState.SUCCEEDED
                ),
                "outputs": outputs,
                "result": outcome.result,
                "checkpoint": checkpoint if checkpoint is not None else execution.checkpoint,
                "updated_at": _utc_now(),
            }
        )
        completion_history = [
            existing_execution
            for existing_execution in execution_history
            if existing_execution.execution_id != execution.execution_id
        ] + [completed_execution]
        for edge in workflow_run.frozen_definition.edges:
            if edge.source != node.id or edge.on_result != outcome.result:
                continue
            target_node = next(
                workflow_node
                for workflow_node in workflow_run.frozen_definition.nodes
                if workflow_node.id == edge.target
            )
            activation_index = activation_counts.get(target_node.id, 0) + 1
            if (
                target_node.max_activations is not None
                and activation_index > target_node.max_activations
            ):
                next_activation_limited = True
                continue
            try:
                successor_inputs = _resolve_bindings(
                    target_node.inputs,
                    trigger_inputs=workflow_run.trigger_inputs,
                    executions=completion_history,
                    previous_outputs=completed_execution.outputs,
                )
            except ValueError as exc:
                stopped_execution = completed_execution.model_copy(
                    update={
                        "outputs": {
                            **completed_execution.outputs,
                            "error_summary": str(exc),
                        }
                    }
                )
                self._store.finish_execution(
                    stopped_execution,
                    (),
                    WorkflowRunState.FAILED,
                    current_commit=outcome.current_commit,
                    attempt_id=attempt_id,
                )
                return
            successors.append(
                _new_execution(
                    run_id=workflow_run.run_id,
                    node_id=target_node.id,
                    activation_index=activation_index,
                    inputs=successor_inputs,
                )
            )

        existing_work = [
            existing_execution
            for existing_execution in execution_history
            if existing_execution.execution_id != execution.execution_id
            and existing_execution.state in {WorkflowNodeState.PENDING, WorkflowNodeState.WAITING}
        ]
        if next_activation_limited:
            run_state = WorkflowRunState.FAILED
        elif successors or existing_work:
            run_state = (
                WorkflowRunState.WAITING
                if not successors
                and existing_work
                and all(item.state is WorkflowNodeState.WAITING for item in existing_work)
                else WorkflowRunState.RUNNING
            )
        elif outcome.result in {"failed", "blocked", "needs_human"}:
            run_state = WorkflowRunState.FAILED
        else:
            run_state = WorkflowRunState.SUCCEEDED
        self._store.finish_execution(
            completed_execution,
            successors,
            run_state,
            current_commit=outcome.current_commit,
            attempt_error=outcome.attempt_error,
            attempt_id=attempt_id,
        )

    def _handle_execution_failure(
        self,
        workflow_run: WorkflowRun,
        execution: WorkflowNodeExecution,
        node: WorkflowNode,
        error_summary: str,
    ) -> None:
        """Agent 激活按预算重试；未声明安全策略的工具直接走 failed 分支。"""
        attempt_count = len(
            [
                attempt
                for attempt in self._store.list_attempts(workflow_run.run_id)
                if attempt.execution_id == execution.execution_id
            ]
        )
        if node.kind is not WorkflowNodeKind.TOOL and attempt_count <= node.retry_budget:
            self._store.retry_execution(execution.execution_id)
            return
        self._finish_known_failure(workflow_run, execution, node, error_summary)

    def _defer_recovery_checkpoint(
        self,
        workflow_run: WorkflowRun,
        execution: WorkflowNodeExecution,
        node: WorkflowNode,
        attempt_id: str,
        error_summary: str,
        *,
        checkpoint_kind: str = "transient_read_retry",
    ) -> bool:
        """将有明确重试许可的只读瞬时故障写入同一激活的等待事务。"""
        attempt_count = sum(
            attempt.execution_id == execution.execution_id
            for attempt in self._store.list_attempts(workflow_run.run_id)
        )
        if attempt_count > node.retry_budget:
            return False
        now = datetime.now(timezone.utc)
        deadline = _effective_deadline(node, execution, workflow_run=workflow_run)
        if deadline is None:
            started_at = _parse_aware_datetime(
                execution.created_at, field_name="execution.created_at"
            )
            deadline = started_at + timedelta(seconds=30 * 60)
        if now >= deadline:
            return False
        resume_after = min(now + timedelta(seconds=5), deadline)
        self._store.save_waiting_checkpoint(
            WorkflowWaitingCheckpoint(
                execution_id=execution.execution_id,
                checkpoint={"kind": checkpoint_kind, "error_summary": error_summary},
                resume_after=resume_after.isoformat(),
                deadline=deadline.isoformat(),
                result="waiting",
                outputs={"error_summary": error_summary},
                attempt_id=attempt_id,
                attempt_state="failed",
                error_summary=error_summary,
            )
        )
        return True

    def _finish_without_executor(
        self,
        workflow_run: WorkflowRun,
        execution: WorkflowNodeExecution,
        node: WorkflowNode,
    ) -> None:
        """将未实现适配器显式转成失败分支。"""
        self._finish_known_failure(
            workflow_run,
            execution,
            node,
            f"能力 {node.capability} 尚无执行适配器。",
        )

    def _finish_known_failure(
        self,
        workflow_run: WorkflowRun,
        execution: WorkflowNodeExecution,
        node: WorkflowNode,
        error_summary: str,
    ) -> None:
        """以失败分支推进，或将没有失败分支的能力标为终态失败。"""
        capability = self._capabilities[node.capability]
        if "failed" in capability.outputs:
            self._record_outcome(
                workflow_run,
                execution,
                node,
                WorkflowExecutionOutcome(
                    result="failed",
                    outputs={**execution.outputs, "error_summary": error_summary},
                ),
                attempt_id=None,
            )
            return
        failed_execution = execution.model_copy(
            update={
                "state": WorkflowNodeState.FAILED,
                "outputs": {"error_summary": error_summary},
                "result": "failed",
                "updated_at": _utc_now(),
            }
        )
        self._store.finish_execution(failed_execution, (), WorkflowRunState.FAILED)


def _goal_outputs_with_attempt(
    outputs: Mapping[str, object], attempt_id: str | None
) -> dict[str, object]:
    """让机读 Goal 摘要与当前保存的真实尝试保持一致。"""
    updated_outputs = dict(outputs)
    goal_summary = updated_outputs.get("goal")
    if attempt_id is not None and isinstance(goal_summary, Mapping):
        updated_outputs["goal"] = {**goal_summary, "last_attempt_id": attempt_id}
    return updated_outputs


def _resolve_bindings(
    bindings: Mapping[str, object],
    *,
    trigger_inputs: Mapping[str, object],
    executions: Sequence[WorkflowNodeExecution],
    previous_outputs: Mapping[str, object] | None = None,
    saved_inputs: Mapping[str, object] | None = None,
) -> dict[str, object]:
    """将 trigger 和上游节点输出引用解析成实际节点输入。"""
    latest_outputs: dict[str, dict[str, object]] = {}
    for execution in executions:
        if execution.state in {
            WorkflowNodeState.SUCCEEDED,
            WorkflowNodeState.FAILED,
        }:
            latest_outputs[execution.node_id] = execution.outputs

    def resolve(
        value: object,
        binding_name: str | None = None,
        saved_value: object | None = None,
    ) -> object:
        if isinstance(value, Mapping):
            if value == {"source": "previous"}:
                # 调度时绑定触发边的输出，执行或重启后只读取该次激活已保存的输入。
                if saved_value is not None:
                    return saved_value
                if not binding_name or not previous_outputs or binding_name not in previous_outputs:
                    raise ValueError(f"当前上游节点未产生所需输出 {binding_name}。")
                return previous_outputs[binding_name]
            if value == {"source": "trigger"}:
                if saved_value is not None:
                    return saved_value
                if binding_name is not None and binding_name in trigger_inputs:
                    return trigger_inputs[binding_name]
                return dict(trigger_inputs)
            if set(value) == {"node", "output"}:
                if saved_value is not None:
                    return saved_value
                source_node_id = str(value["node"])
                output_name = str(value["output"])
                source_outputs = latest_outputs.get(source_node_id, {})
                if output_name not in source_outputs:
                    raise ValueError(f"上游节点 {source_node_id} 未产生所需输出 {output_name}。")
                return source_outputs[output_name]
            saved_mapping = saved_value if isinstance(saved_value, Mapping) else {}
            return {
                str(key): resolve(
                    child_value,
                    str(key),
                    saved_mapping.get(key) if saved_mapping else None,
                )
                for key, child_value in value.items()
            }
        if isinstance(value, list):
            saved_items = saved_value if isinstance(saved_value, list) else []
            return [
                resolve(
                    child_value,
                    binding_name,
                    saved_items[child_index] if child_index < len(saved_items) else None,
                )
                for child_index, child_value in enumerate(value)
            ]
        return value

    saved_mapping = saved_inputs or {}
    return {
        binding_name: resolve(
            binding_value,
            binding_name,
            saved_mapping.get(binding_name) if binding_name in saved_mapping else None,
        )
        for binding_name, binding_value in bindings.items()
    }


def _new_execution(
    *,
    run_id: str,
    node_id: str,
    activation_index: int,
    inputs: dict[str, object],
) -> WorkflowNodeExecution:
    """生成不与同一运行中其他激活冲突的初始节点记录。"""
    now = _utc_now()
    return WorkflowNodeExecution(
        execution_id=str(uuid.uuid4()),
        run_id=run_id,
        node_id=node_id,
        activation_index=activation_index,
        state=WorkflowNodeState.PENDING,
        input_fingerprint=_stable_digest(inputs),
        inputs=inputs,
        outputs={},
        result=None,
        checkpoint=None,
        resume_after=None,
        deadline=None,
        created_at=now,
        updated_at=now,
    )


def _stable_digest(value: object) -> str:
    """计算任意 JSON 输入的规范化 SHA-256。"""
    canonical_json = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical_json.encode("utf-8")).hexdigest()


def _definition_digest(definition: WorkflowDefinition) -> str:
    """冻结摘要同时包含 revision 和实际定义正文。"""
    return _stable_digest(definition.model_dump(mode="json"))


def _has_exception_cause(error: BaseException, cause_type: type[BaseException]) -> bool:
    """沿异常链检查是否包含需要立即停止的明确拒绝。"""
    current: BaseException | None = error
    seen: set[int] = set()
    while current is not None and id(current) not in seen:
        if isinstance(current, cause_type):
            return True
        seen.add(id(current))
        current = current.__cause__
    return False


def _utc_now() -> str:
    """返回带 UTC 偏移的机器时间戳。"""
    return datetime.now(timezone.utc).isoformat()


def _missing_run(run_id: str) -> WorkflowRun:
    """在并发删除时产生明确错误，不返回空状态。"""
    raise FileNotFoundError(f"找不到工作流运行：{run_id}。")


__all__ = [
    "IWorkflowCapabilityExecutor",
    "WorkflowExecutionContext",
    "WorkflowExecutionOutcome",
    "WorkflowExecutionService",
    "WorkflowInvocationPlan",
    "WorkflowOutcomeUnknownError",
]
