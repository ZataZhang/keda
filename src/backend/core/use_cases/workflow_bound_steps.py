"""将已持有工作树的交付步骤绑定到同一个持久工作流引擎。"""

from __future__ import annotations

from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Annotated

from pydantic import NonNegativeInt, PositiveInt, StringConstraints, TypeAdapter

from backend.core.shared.interfaces.workflow import IWorkflowRunStore
from backend.core.shared.models.agent_runner import AgentCommitResult, IssueSummary
from backend.core.shared.models.commit_recovery import (
    CommitRecoveryPolicy,
    DiagnosisPolicy,
    NodeInstruction,
)
from backend.core.shared.models.workflow import (
    WorkflowCapability,
    WorkflowDefinition,
    WorkflowRun,
    WorkflowRunState,
    matches_delivery_definition,
)
from backend.core.use_cases.agent_execution_request import AgentExecutionRequest
from backend.core.use_cases.agent_runner_check_result import LEGACY_STALLED_AFTER
from backend.core.use_cases.delivery_continuation import (
    DeliveryContinuation,
    execution_identity,
    workspace_identity,
)
from backend.core.use_cases.delivery_node_record import capture_delivery_outputs
from backend.core.use_cases.delivery_supervision import SUPERVISION_CAPABILITY, DeliverySupervision
from backend.core.use_cases.repair_decision import RepairPolicy
from backend.core.use_cases.workflow_agent_policy import agent_policy_parameters
from backend.core.use_cases.workflow_execution import (
    WorkflowExecutionContext,
    WorkflowExecutionOutcome,
    WorkflowInvocationPlan,
    WorkflowOutcomeUnknownError,
)
from backend.core.use_cases.workflow_recovery_policy import (
    CHILD_BINDINGS,
    active_session_observer,
    interruption_policy,
    local_recovery_policy,
    recovery_contract,
    recovery_policy_for_step,
)


@dataclass
class _DeliveryScope:
    """只有顶层运行持有工单，子图通过根运行和父节点追溯。"""

    run_id: str
    issue_number: int | None
    is_delivery: bool
    continuation: DeliveryContinuation | None = None
    execution_id: str | None = None
    checkpoint_verifier: Callable[[], None] | None = None
    supervision_run_id: str | None = None
    supervision: DeliverySupervision | None = None
    handoffs: list[Callable[[str | None], None]] = field(default_factory=list)


_active_delivery: ContextVar[_DeliveryScope | None] = ContextVar("active_delivery", default=None)
_active_graph_run_id: ContextVar[str | None] = ContextVar("active_graph_run_id", default=None)


def active_workflow_run_id() -> str | None:
    """返回当前正在执行的子图运行 ID，供节点读取同运行内已持久化输出。"""
    return _active_graph_run_id.get()


def _find_latest_execution_outputs(
    predicate: Callable[[object], bool],
    *,
    run_id: str | None = None,
) -> dict[str, object]:
    """按逆序扫描指定运行的历史激活，返回首个满足条件的节点输出字典。"""
    from backend.core.use_cases.agent_runner_factory import create_workflow_run_store

    target_run_id = run_id or _active_graph_run_id.get()
    if not target_run_id:
        return {}
    store = create_workflow_run_store()
    for step in reversed(store.list_executions(target_run_id)):
        if step.outputs and predicate(step):
            return dict(step.outputs)
    return {}


def read_latest_node_outputs(
    node_id: str,
    *,
    run_id: str | None = None,
) -> dict[str, object]:
    """从工作流存储读取指定节点最近一次已完成激活的持久化输出字典。"""
    return _find_latest_execution_outputs(
        lambda step: getattr(step, "node_id", None) == node_id, run_id=run_id
    )


def read_latest_retry_outputs(*, run_id: str | None = None) -> dict[str, object]:
    """从当前运行历史读取最近一次退回重试节点的持久化失败摘要与类型。"""
    return _find_latest_execution_outputs(
        lambda step: (
            getattr(step, "result", None) in {"retry", "no_output"}
            and (
                "recovery_failure_summary" in getattr(step, "outputs", {})
                or "failure_type" in getattr(step, "outputs", {})
            )
        ),
        run_id=run_id,
    )


def serialize_verdict_outputs(verdict: object | None) -> dict[str, object]:
    """把独立复验结论序列化为工作流节点持久化输出字段（commit 与 publication 共用）。"""
    if verdict is None:
        return {"verdict_present": False}
    return {
        "verdict_present": True,
        "verdict_risk": getattr(verdict, "risk", ""),
        "verdict_findings": getattr(verdict, "findings", ""),
        "verdict_marker_found": bool(getattr(verdict, "marker_found", True)),
        "verdict_agent": getattr(verdict, "agent", ""),
        "verdict_input_sha": getattr(verdict, "verifier_input_sha", None),
        "verdict_run_id": getattr(verdict, "verifier_run_id", None),
    }


def deserialize_verdict_outputs(outputs: dict[str, object]) -> object | None:
    """从工作流节点持久化输出字典重建独立复验结论。"""
    from backend.core.use_cases.agent_runner_verdict import ValidationVerdict

    if not outputs.get("verdict_present") and "risk" not in outputs:
        return None
    risk = outputs.get("verdict_risk") or outputs.get("risk")
    if not isinstance(risk, str) or risk not in {"green", "yellow", "red"}:
        return None
    return ValidationVerdict(
        risk=risk,
        findings=str(outputs.get("verdict_findings") or ""),
        marker_found=bool(outputs.get("verdict_marker_found", True)),
        agent=str(outputs.get("verdict_agent") or ""),
        verifier_input_sha=(
            str(outputs["verdict_input_sha"])
            if isinstance(outputs.get("verdict_input_sha"), str)
            else None
        ),
        verifier_run_id=(
            str(outputs["verdict_run_id"])
            if isinstance(outputs.get("verdict_run_id"), str)
            else None
        ),
    )


def _find_latest_commit_stage_run(
    store: object,
    *,
    repository_id: str,
    issue_number: int,
) -> tuple[WorkflowRun | None, str | None]:
    """查找本轮交付关联的最近一次 ``commit-stages`` 子图及其父运行 ID。"""
    scope = _active_delivery.get()
    parent_run_id = scope.run_id if scope and scope.is_delivery else None
    if parent_run_id is None and hasattr(store, "latest_issue_workflow"):
        latest = store.latest_issue_workflow(repository_id, issue_number)
        if latest is not None and latest.workflow_id == "delivery":
            parent_run_id = latest.run_id
    if not hasattr(store, "list_runs"):
        return None, parent_run_id
    commit_runs = store.list_runs(
        repository_id=repository_id,
        workflow_id="commit-stages",
        limit=50,
    )
    for run in commit_runs:
        if parent_run_id is not None:
            if run.trigger_inputs.get("parent_run_id") == parent_run_id:
                return run, parent_run_id
        elif run.trigger_inputs.get("issue_number") == issue_number:
            return run, parent_run_id
    return None, parent_run_id


def read_latest_commit_verdict(
    *,
    repository_id: str,
    issue_number: int,
) -> object | None:
    """从最近一次关联的 commit-stages 节点输出重建独立 verifier 结论。"""
    from backend.core.use_cases.agent_runner_factory import create_workflow_run_store

    store = create_workflow_run_store()
    matched, _parent_run_id = _find_latest_commit_stage_run(
        store, repository_id=repository_id, issue_number=issue_number
    )
    if matched is None:
        return None
    outputs = read_latest_node_outputs("verifier", run_id=matched.run_id)
    return deserialize_verdict_outputs(outputs)


@dataclass(frozen=True)
class DeliveryRecoveryBudget:
    """从持久工作流节点记录汇总的交付恢复预算（跨阶段与重启不重置）。"""

    used_attempts: int
    max_attempts: int
    publication_repairs_used: int = 0

    def remaining_for_publication(self, stage_cap: int) -> int:
        """返回发布阶段当前仍可执行的定向修复次数。"""
        remaining_total = max(0, self.max_attempts - self.used_attempts)
        remaining_stage = max(0, max(0, stage_cap) - self.publication_repairs_used)
        return min(remaining_total, remaining_stage)


def _extract_commit_stage_budget(
    executions: tuple[object, ...] | list[object],
) -> tuple[int, int | None]:
    """从 commit-stages 节点历史提取已用修复次数与冻结上限。"""
    used = 0
    frozen_max: int | None = None
    for step in reversed(executions):
        outputs = getattr(step, "outputs", {}) or {}
        if type(outputs.get("recovery_attempts_used")) is int:
            used = max(used, int(outputs["recovery_attempts_used"]))
        if frozen_max is None and type(outputs.get("max_recovery_attempts")) is int:
            frozen_max = int(outputs["max_recovery_attempts"])
        inputs = getattr(step, "inputs", {}) or {}
        if type(inputs.get("recovery_attempt")) is int:
            used = max(used, int(inputs["recovery_attempt"]))
        if frozen_max is None and type(inputs.get("max_recovery_attempts")) is int:
            frozen_max = int(inputs["max_recovery_attempts"])
    return used, frozen_max


def resolve_delivery_recovery_budget(
    *,
    repository_id: str,
    issue_number: int,
    default_max_attempts: int,
) -> DeliveryRecoveryBudget:
    """从持久工作流存储汇总本轮交付的恢复预算，而非依赖进程内内存字段。

    优先按当前活动的 ``delivery`` 主运行（``parent_run_id``）关联同一轮的
    ``commit-stages`` 与 ``publication`` 子图；进程重启或独立恢复发布时，
    按同仓库、同工单最近一次 ``commit-stages`` 节点输出与后续 ``publication``
    的 ``repair`` 节点记录对账，确保重启不重置额度。
    """
    from backend.core.use_cases.agent_runner_factory import create_workflow_run_store

    store = create_workflow_run_store()
    commit_used = 0
    frozen_max: int | None = None
    commit_created_at: str | None = None
    matched_commit, parent_run_id = _find_latest_commit_stage_run(
        store, repository_id=repository_id, issue_number=issue_number
    )
    if matched_commit is not None:
        commit_created_at = matched_commit.created_at
        commit_used, frozen_max = _extract_commit_stage_budget(
            list(store.list_executions(matched_commit.run_id))
        )

    publication_repairs = 0
    if hasattr(store, "list_runs"):
        publication_runs = store.list_runs(
            repository_id=repository_id,
            workflow_id="publication",
            limit=50,
        )
        for run in publication_runs:
            run_parent = run.trigger_inputs.get("parent_run_id")
            run_issue = run.trigger_inputs.get("issue_number")
            if parent_run_id is not None:
                if run_parent != parent_run_id:
                    continue
            else:
                if run_issue != issue_number:
                    continue
                if commit_created_at is not None and run.created_at < commit_created_at:
                    continue
            publication_repairs += sum(
                1 for step in store.list_executions(run.run_id) if step.node_id == "repair"
            )

    effective_max = max(0, default_max_attempts if frozen_max is None else frozen_max)
    return DeliveryRecoveryBudget(
        used_attempts=max(0, commit_used + publication_repairs),
        max_attempts=effective_max,
        publication_repairs_used=max(0, publication_repairs),
    )


def checkpoint_verifier() -> None:
    """仅对持久交付图记录已完成的验证前置操作。"""
    scope = _active_delivery.get()
    if scope and scope.checkpoint_verifier:
        scope.checkpoint_verifier()


def bind_supervision(parent_id: str, child_id: str, executor: DeliverySupervision) -> None:
    """将本次发布的监督运行交给主图的后继节点。"""
    scope = _active_delivery.get()
    if not scope or not scope.is_delivery or scope.run_id != parent_id or scope.supervision:
        raise WorkflowOutcomeUnknownError("监督交接缺少唯一的交付主运行。")
    scope.supervision_run_id = child_id
    scope.supervision = executor


def bind_publication(handoff: Callable[[str | None], None]) -> None:
    """主图直接绑定监督子图，旧恢复入口仍在交还工单后接手。"""
    scope = _active_delivery.get()
    if scope is None:
        handoff(None)
    elif scope.is_delivery:
        handoff(scope.run_id)
    else:
        scope.handoffs.append(handoff)


@dataclass(frozen=True)
class DeliveryTarget:
    """受控工作树及所属任务。"""

    issue: IssueSummary | None
    worktree_path: Path
    repo_id: str | None
    expected_branch: str | None = None
    before_sha: str | None = None
    prd_target: bool = False
    definition: WorkflowDefinition | None = None
    batch_members: tuple[int, ...] = ()
    cleanup_only: bool = False
    continuation: DeliveryContinuation | None = None
    reconnect: Callable[[], None] | None = None
    rework: WorkflowRun | None = None
    continuation_store: IWorkflowRunStore | None = None


# 兼容未写入停滞参数的旧冻结图，只在执行时补值，不回写快照。
_LEGACY_NODE_DEFAULTS = {
    ("commit-stages", "delivery.prd"): {"repair_decision": None},
    ("commit-stages", "delivery.check"): {
        "stalled_after": LEGACY_STALLED_AFTER,
        "no_progress_after": 2,
    },
    ("commit-stages", "delivery.commit"): {"stalled_after": LEGACY_STALLED_AFTER},
}

# 同名私有能力会用于不同阶段图。这里只声明参数契约，策略值来自冻结定义。
_INSTRUCTIONS = TypeAdapter(Annotated[str, StringConstraints(pattern=r"\S")])
_STAGE_PARAMETERS = {
    ("commit-stages", "delivery.implement"): {
        "recovery_instructions": _INSTRUCTIONS,
        "recovery_policy": TypeAdapter(CommitRecoveryPolicy),
    },
    ("commit-stages", "delivery.prd"): {
        "implementation_instructions": TypeAdapter(NodeInstruction),
        "repair_decision": TypeAdapter(RepairPolicy),
    },
    ("commit-stages", "delivery.check"): {
        "empty_prd_attempts": TypeAdapter(NonNegativeInt),
        "no_progress_after": TypeAdapter(PositiveInt),
        "stalled_after": TypeAdapter(PositiveInt),
    },
    ("commit-stages", "delivery.commit"): {"stalled_after": TypeAdapter(PositiveInt)},
    ("commit-stages", "delivery.verifier"): {"stalled_after": TypeAdapter(PositiveInt)},
    ("publication", "delivery.final_verify"): {"max_repair_attempts": TypeAdapter(NonNegativeInt)},
    ("diagnosis", "delivery.diagnose"): {
        "instructions": _INSTRUCTIONS,
        "policy": TypeAdapter(DiagnosisPolicy),
    },
}
DeliveryOperation = Callable[..., str | AgentCommitResult]


@dataclass
class BoundDeliverySteps:
    """每次运行独占的工作树操作。注册表不暴露给仓库自定义图。"""

    operations: dict[str, DeliveryOperation]
    result: AgentCommitResult | None = None
    implementation_config: dict[str, object] | None = None

    stage_inputs: Callable[[str], dict[str, object]] | None = None

    def prepare(self, context: WorkflowExecutionContext) -> WorkflowInvocationPlan:
        """为持有租约的本次运行绑定一个操作。"""
        scope = _active_delivery.get()
        if context.node.capability == SUPERVISION_CAPABILITY.id:
            if scope is None or scope.supervision is None:
                raise WorkflowOutcomeUnknownError("缺少已绑定的监督运行。")
            return scope.supervision.prepare(context)
        operation = self.operations[context.node.id]
        inputs = {
            key: context.run.trigger_inputs[key]
            for key in ("issue_number", "branch")
            if context.run.trigger_inputs.get(key) is not None
        }
        if context.run.current_commit:
            inputs["baseline_sha"] = context.run.current_commit
        if self.stage_inputs:
            inputs.update(self.stage_inputs(context.node.id))
        outputs: dict[str, object] = {}
        if context.run.workflow_id == "delivery" and context.node.id == "claim":
            outputs["delivery_tracking_version"] = 1

        def execute() -> WorkflowExecutionOutcome:
            from backend.core.shared.interfaces.runner_claim_guard import (
                assert_active_runner_claim_owned,
            )
            from backend.engines.agent_runner.workflow_runtime import is_unknown_workflow_write

            assert_active_runner_claim_owned()
            if scope:
                if context.run.run_id == scope.run_id:
                    scope.execution_id = context.execution.execution_id
                scope.checkpoint_verifier = (
                    context.checkpoint_verifier if context.node.id == "verifier" else None
                )
            policy = interruption_policy(context.run.frozen_definition, context.node.id)
            session_token = active_session_observer.set(
                context.session_observer
                if policy.strategy in {"resume", "resume_or_retry"}
                else None
            )
            run_token = _active_graph_run_id.set(context.run.run_id)
            try:
                with capture_delivery_outputs(outputs):
                    parameters = {
                        **_LEGACY_NODE_DEFAULTS.get(
                            (context.run.workflow_id, context.node.capability), {}
                        ),
                        **context.node.parameters,
                    }
                    parameters.pop("execution_policy", None)
                    outcome = operation(**parameters)
            except Exception as exc:
                from backend.core.use_cases.agent_runner_claim_lease import ClaimLeaseLost

                if isinstance(exc, ClaimLeaseLost):
                    outputs["framework_blocker"] = "lease_lost"
                if is_unknown_workflow_write(exc):
                    raise WorkflowOutcomeUnknownError(str(exc)) from exc
                raise
            finally:
                _active_graph_run_id.reset(run_token)
                active_session_observer.reset(session_token)
            if isinstance(outcome, AgentCommitResult):
                self.result = outcome
                outcome = "closed" if outcome.issue_closed_without_changes else "verified"
            if (
                scope
                and scope.run_id == context.run.run_id
                and scope.supervision_run_id
                and context.node.id in {"publish", "existing"}
                and outcome == "passed"
            ):
                outputs["supervision_run_id"] = scope.supervision_run_id
                outcome = "supervise"
            outputs["decision"] = outcome
            return WorkflowExecutionOutcome(result=outcome, outputs=outputs)

        return WorkflowInvocationPlan(
            execute=execute,
            recorded_inputs=inputs,
            failure_outputs=outputs,
            effective_agent_config=(
                {**inputs["repair_selected"], "role": "fix"}
                if "repair_selected" in inputs
                else self.implementation_config
            )
            if context.node.id == "implement"
            else None,
        )


def _delivery_capabilities(graph: WorkflowDefinition) -> dict[str, WorkflowCapability]:
    """私有能力仅由程序绑定，仓库定义不可直接引用。"""
    capabilities = {
        node.capability: WorkflowCapability(
            id=node.capability,
            version="1",
            name=node.name,
            kind=node.kind,
            description=node.name,
            recovery=interruption_policy(graph, node.id).strategy
            if any(bound == graph.id for bound, _ in CHILD_BINDINGS.values())
            else "reconcile_owned_worktree",
            local_recovery=local_recovery_policy(node),
            parameters=agent_policy_parameters(node.kind, node.capability),
            outputs={
                key: key
                for key in ("passed", "retry", "repair", "verified", "closed", "reuse", "failed")
            },
        )
        for node in graph.nodes
    }
    for node in graph.nodes:
        schema = _STAGE_PARAMETERS.get((graph.id, node.capability), {})
        for key, adapter in schema.items():
            if key not in node.parameters and key in _LEGACY_NODE_DEFAULTS.get(
                (graph.id, node.capability), {}
            ):
                continue
            adapter.validate_python(node.parameters.get(key), strict=True)
            capabilities[node.capability].parameters[key] = {
                **adapter.json_schema(),
                "required": True,
            }
    if "delivery.check" in capabilities:
        capabilities["delivery.check"].outputs["no_output"] = "缺少实现产物"
    if "delivery.diagnose" in capabilities:
        from backend.core.use_cases.agent_recovery_diagnosis import RECOVERY_ACTIONS

        capabilities["delivery.diagnose"].outputs.update(
            dict.fromkeys(RECOVERY_ACTIONS, "诊断决定")
        )
    if SUPERVISION_CAPABILITY.id in capabilities:
        capabilities[SUPERVISION_CAPABILITY.id] = SUPERVISION_CAPABILITY
        for key in ("delivery.existing", "delivery.publish"):
            capabilities[key] = capabilities[key].model_copy(
                update={
                    "outputs": {
                        **capabilities[key].outputs,
                        "supervise": "接续监督",
                        "supervision_run_id": "监督运行编号",
                    }
                }
            )
    return capabilities


def builtin_delivery_definition(name: str = "delivery") -> WorkflowDefinition:
    """只从安装包解析默认入口。预览和运行使用同一个带摘要的定义。"""
    from backend.core.use_cases.agent_runner_factory import load_delivery_steps
    from backend.core.use_cases.workflow_definitions import (
        validate_workflow_definition,
        with_workflow_revision,
    )

    graph = load_delivery_steps(name)
    validate_workflow_definition(graph, _delivery_capabilities(graph))
    expected_nodes = {
        "delivery": {"claim", "prepare", "reuse", "existing", "implement", "publish", "supervise"},
        "blocked": {"claim", "prepare", "implement", "publish"},
        "recovery": {"claim", "reuse", "publish"},
        "rework": {"prepare", "repair", "handoff"},
    }
    if (
        graph.id != name
        or {node.id for node in graph.nodes} != expected_nodes[name]
        or any(node.capability != "delivery." + node.id for node in graph.nodes)
    ):
        raise ValueError("内置交付图缺少必要步骤或能力不匹配。")
    return with_workflow_revision(graph)


def failed_delivery_for_rework(request: DeliveryTarget) -> WorkflowRun | None:
    """只对同一远端工单最近的实现失败开启返工，不回放发布、监督及已终止的旧轮次。"""
    from backend.core.use_cases.agent_runner_factory import create_workflow_run_store

    if not request.repo_id or not request.issue or not request.issue.url:
        return None
    store = create_workflow_run_store()
    run = store.latest_issue_workflow(request.repo_id, request.issue.number)
    if (
        not run
        or run.state != "failed"
        or run.selection_source != "builtin_default"
        or run.workflow_id != "delivery"
        or run.trigger_inputs.get("url") != request.issue.url
    ):
        return None
    history = store.list_executions(run.run_id)
    if not history or history[-1].node_id != "implement" or history[-1].state != "failed":
        return None
    return run


def run_bound_steps(
    name: str,
    operations: dict[str, DeliveryOperation],
    *,
    request: AgentExecutionRequest | DeliveryTarget,
    stage_inputs: Callable[[str], dict[str, object]] | None = None,
) -> AgentCommitResult | None:
    """执行受信任的工作树阶段，节点、尝试与结果使用标准运行存储。

    Args:
        name: 随包阶段图名称。
        operations: 本轮已持有工作树的能力。
        request: 受控执行上下文。
        stage_inputs: 调用前由节点提供的安全输入快照。

    Returns:
        最近一次验证通过的提交，或者没有提交的终态。
    """
    from backend.core.use_cases.agent_runner_factory import load_delivery_steps

    graph = None
    if isinstance(request, AgentExecutionRequest):
        if name == "commit":
            graph = request.commit_definition
        elif name == "diagnosis" and request.diagnosis_chain:
            graph = request.diagnosis_chain.definition
    if graph is None:
        graph = load_delivery_steps(name)
        if (
            name == "diagnosis"
            and isinstance(request, AgentExecutionRequest)
            and request.diagnosis_chain
        ):
            request.diagnosis_chain.definition = graph
    if isinstance(request, DeliveryTarget) and request.definition is not None:
        if request.definition != builtin_delivery_definition(name):
            raise ValueError("内置图在选定后发生变化，已停止认领。")
        graph = request.definition
    if {
        node.id for node in graph.nodes if node.capability != SUPERVISION_CAPABILITY.id
    } != operations.keys():
        raise ValueError(f"内置工作流 {name} 的步骤与执行器不匹配。")
    binding = BoundDeliverySteps(operations, stage_inputs=stage_inputs)
    if isinstance(request, AgentExecutionRequest):
        if name == "commit" and stage_inputs:
            from backend.core.use_cases.agent_runner_commit import worktree_change_fingerprint

            def commit_inputs(node: str) -> dict[str, object]:
                inputs = stage_inputs(node)
                policy = recovery_policy_for_step(graph, node)
                if policy and not request.publish_stage.skips_review_and_repo_verification:
                    inputs["local_recovery_contract"] = recovery_contract(policy, request.config)
                if node == "check":
                    from backend.core.use_cases.agent_runner_git import get_head_sha

                    inputs["checked_head"] = get_head_sha(
                        request.worktree_path, request.process_runner
                    )
                    inputs["worktree_digest"] = worktree_change_fingerprint(
                        request.worktree_path, request.process_runner
                    )
                return inputs

            binding.stage_inputs = commit_inputs
        binding.implementation_config = {
            **(asdict(request.model_selection) if request.model_selection else {}),
            "agent": request.selected_agent,
            "role": "implementation",
        }
    return execute_bound_graph(graph, binding, request)


def execute_bound_graph(
    graph: WorkflowDefinition,
    binding: BoundDeliverySteps,
    request: AgentExecutionRequest | DeliveryTarget,
) -> AgentCommitResult | None:
    """在持久引擎内执行可信定义，未确认的工作树结果必须先核对。"""
    from backend.core.use_cases.agent_runner_factory import create_workflow_engine
    from backend.core.use_cases.workflow_definitions import with_workflow_revision

    capabilities = _delivery_capabilities(graph)
    # 认领令牌只保存在持有者实例中，接续回调和父图调度必须共用该实例。
    service = create_workflow_engine(
        capabilities,
        dict.fromkeys(capabilities, binding),
        store=request.continuation_store if isinstance(request, DeliveryTarget) else None,
    )
    parent = _active_delivery.get()
    issue = request.issue
    if issue is None:
        if graph.id != "aggregate" or parent or not isinstance(request, DeliveryTarget):
            raise ValueError("该内置图缺少所属工单。")
        issue_number = None
        trigger_inputs = {"issue_numbers": list(request.batch_members)}
    else:
        issue_number = issue.number
        if parent and (
            parent.issue_number != issue_number
            or graph.id not in {"commit-stages", "diagnosis", "publication"}
        ):
            raise RuntimeError("禁止在交付子图中重新认领或跨工单执行。")
        trigger_inputs = {
            **(
                {"parent_run_id": parent.run_id, "parent_execution_id": parent.execution_id}
                if parent
                else {}
            ),
            **(
                {
                    "agent": request.selected_agent,
                    "worktree": workspace_identity(request.worktree_path),
                    "execution_identity": execution_identity(request),
                }
                if isinstance(request, AgentExecutionRequest)
                else {}
            ),
            "issue_number": issue_number,
            "branch": request.expected_branch,
            "prd_target": isinstance(request, DeliveryTarget) and request.prd_target,
            "body": issue.body,
            "title": issue.title,
            "url": issue.url,
            "labels": list(issue.labels),
            **(
                {"direct_pr_cleanup_only": True}
                if graph.id == "recovery"
                and isinstance(request, DeliveryTarget)
                and request.cleanup_only
                else {}
            ),
        }
    from backend.core.use_cases.agent_runner_factory import create_workflow_run_store

    reconnect = None
    if isinstance(request, DeliveryTarget) and request.continuation:
        run = request.continuation.root
        reconnect = request.reconnect
        if not reconnect or parent or not matches_delivery_definition(run.frozen_definition, graph):
            raise WorkflowOutcomeUnknownError("主工作流定义不匹配，暂停接续。")
    elif isinstance(request, DeliveryTarget) and request.rework:
        run = request.rework
        if parent or not matches_delivery_definition(run.frozen_definition, graph):
            raise WorkflowOutcomeUnknownError("原交付工作流定义已变化，停止返工。")

        def reconnect() -> None:
            service.reopen_delivery(run)
    elif parent and parent.continuation:
        store = create_workflow_run_store()
        step = parent.continuation.step
        parent.continuation = None
        run = store.get_run(step.run_id)
        if (
            not run
            or graph.id != run.workflow_id
            or not matches_delivery_definition(run.frozen_definition, graph)
            or run.trigger_inputs.get("parent_run_id") != parent.run_id
            or run.trigger_inputs.get("parent_execution_id") != parent.execution_id
        ):
            raise WorkflowOutcomeUnknownError("交付子图与原节点不匹配。")

        def reconnect() -> None:
            pending = [
                node for node in store.list_executions(step.run_id) if node.state == "pending"
            ]
            if len(pending) != 1 or pending[0].execution_id != step.execution_id:
                raise WorkflowOutcomeUnknownError("原子图节点已变化，停止接续。")
    elif isinstance(request, AgentExecutionRequest) and request.resume_step:
        raise WorkflowOutcomeUnknownError("缺少原交付入口，不能独立重放子图。")
    else:
        run = service.start_run(
            repository_id=request.repo_id or request.worktree_path.name,
            issue_number=None if parent else issue_number,
            workflow_definition=with_workflow_revision(graph),
            trigger_inputs=trigger_inputs,
            selection_source="builtin_default",
            current_commit=request.before_sha,
        )
    scope = parent or _DeliveryScope(run.run_id, issue_number, graph.id == "delivery")
    if not parent and isinstance(request, DeliveryTarget):
        scope.continuation = request.continuation
    token = _active_delivery.set(scope)
    try:
        finished = service.process_run(
            run.run_id,
            request.worktree_path,
            max_nodes=10000,
            propagate_failure=True,
            before_dispatch=reconnect,
            fail_if_claimed=True,
            owner_run_id=parent.run_id if parent else None,
        )
    finally:
        _active_delivery.reset(token)
    if (
        scope.run_id == run.run_id
        and scope.supervision_run_id
        and finished.state == WorkflowRunState.WAITING
    ):
        return binding.result
    if finished.state != WorkflowRunState.SUCCEEDED:
        raise WorkflowOutcomeUnknownError(
            f"工作流 {finished.run_id} 尚未完成，请核对工作树和发布结果。"
        )
    if not parent:
        for handoff in scope.handoffs:
            handoff(None)
    return binding.result


def run_commit_workflow(request: AgentExecutionRequest) -> AgentCommitResult:
    """使用工作流推进提交前的各个阶段，返回通过验证的提交。

    Args:
        request: 已取得执行权的任务输入和仓库依赖。

    Returns:
        交付或无变更关闭的记录。
    """
    from backend.core.use_cases.run_agent_execution_loop import bind_commit_steps
    from backend.core.use_cases.run_agent_once import MaxRetriesExceededError

    def prepare() -> str:
        if not request.expected_branch:
            raise ValueError("受控提交需要明确目标分支。")
        return "passed"

    request = request.bind_commit_definition()
    operations, stage_inputs = bind_commit_steps(request)
    stages = {"prepare": prepare, **operations}
    result = run_bound_steps("commit", stages, request=request, stage_inputs=stage_inputs)
    if not isinstance(result, AgentCommitResult):
        raise MaxRetriesExceededError([])
    return result
