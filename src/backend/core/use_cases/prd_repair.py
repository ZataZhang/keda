"""提交子图的单轮 PRD 决定与写入前复核，不复用 verifier 的修复输出。"""

from __future__ import annotations

from dataclasses import asdict, dataclass

from backend.core.shared.interfaces.runner_claim_guard import assert_active_runner_claim_owned
from backend.core.shared.models.agent_model_preset import ModelSelection
from backend.core.shared.models.agent_runner import AppConfig
from backend.core.use_cases.agent_execution_request import AgentExecutionRequest
from backend.core.use_cases.agent_runner_check_result import CheckActionDirective
from backend.core.use_cases.agent_runner_commit import worktree_change_fingerprint
from backend.core.use_cases.agent_runner_events import sanitize_recovery_diagnostic
from backend.core.use_cases.agent_runner_failure import HumanActionRequiredError
from backend.core.use_cases.agent_runner_git import get_current_branch
from backend.core.use_cases.delivery_node_record import record_delivery_outputs
from backend.core.use_cases.prd_findings import PrdReview
from backend.core.use_cases.repair_decision import (
    RepairActors,
    RepairDecision,
    RepairMenu,
    RepairPolicy,
    RepairRejected,
)


@dataclass
class PrdRepair:
    """只有主检查持有这个对象。下一次实现激活消费后立即丢弃。"""

    request: AgentExecutionRequest
    policy: RepairPolicy
    remaining: int
    menu: RepairMenu | None = None
    decision: RepairDecision | None = None
    selected: ModelSelection | None = None
    digest: str = ""
    reviewer_agent: str = ""

    def prepare(self, reviewer: ModelSelection) -> str:
        """在完成监督身份解析后注入本轮真实菜单。

        Args:
            reviewer: 本次只读监督实际使用的执行身份。
        Returns:
            追加到现有检查调用的约束。
        """
        req = self.request
        self.reviewer_agent = reviewer.agent
        original = req.model_selection
        if not original or original.agent != req.selected_agent:
            original = ModelSelection(req.selected_agent)
        self.menu = RepairActors(reviewer, original, req.issue).menu(
            self.policy, req.config, self.remaining
        )
        self.digest = worktree_change_fingerprint(req.worktree_path, req.process_runner)
        record_delivery_outputs(
            repair_reviewer=asdict(reviewer),
            repair_remaining=self.remaining,
            repair_options=list(self.menu.actions),
            repair_original=asdict(original),
        )
        return self.menu.instruction() + (
            "通过仍仅回复已核实的文件路径。失败的动作字段放在 UNKNOWN 后的同一个 JSON 顶层，"
            "保留 gap 和 next。没有可用写入选项时不得请求派发。"
        )

    def accept(self, review: PrdReview) -> None:
        """只接受本次核实给出的合法决定，拒绝时不进入普通恢复。

        Args:
            review: 已按旧版或新版协议解析的回复。
        Raises:
            RepairRejected: 协议错误或无授权。
            HumanActionRequiredError: 明确等待维护者决定。
        """
        if review.status == "invalid":
            record_delivery_outputs(repair_status="rejected", repair_error=review.error)
            raise RepairRejected(review.error)
        decision = review.decision
        if decision is None:
            if self.remaining > 0 and self.menu:
                self.selected = self.menu.candidates.get("retry")
                if not self.selected:
                    record_delivery_outputs(
                        repair_status="rejected", repair_error="旧协议返工未获授权"
                    )
                    raise RepairRejected("旧协议返工未获授权")
            return
        record_delivery_outputs(repair_action=decision.action, repair_reason=decision.reason)
        if self.menu is None:
            raise RepairRejected("未能核实本次监督身份")
        try:
            self.selected = self.menu.authorize(decision, self.request.config)
        except RepairRejected as exc:
            record_delivery_outputs(
                repair_status="exhausted" if not self.remaining else "rejected",
                repair_error=str(exc),
            )
            raise
        if decision.action == "blocked":
            record_delivery_outputs(
                repair_status="blocked", repair_next=review.findings[0].next_step
            )
            raise HumanActionRequiredError(
                self.request.issue.number,
                CheckActionDirective(
                    "human_action_required",
                    sanitize_recovery_diagnostic(decision.reason),
                    sanitize_recovery_diagnostic(review.findings[0].next_step),
                ),
                [],
            )
        self.decision = decision
        assert self.selected
        record_delivery_outputs(repair_status="authorized", repair_selected=asdict(self.selected))

    def check_dispatch(self, active_config: AppConfig) -> ModelSelection | None:
        """派发时复核认领、内容和授权，普通返工保留原会话。

        Args:
            active_config: 本次派发前刷新后的配置。
        Returns:
            仅自修与委派返回临时身份。
        Raises:
            RepairRejected: 任务或执行者已变化。
        """
        req = self.request
        assert self.menu and self.selected
        assert_active_runner_claim_owned()
        # 旧回复没有模型动作，仅在派发时按原执行者复查权限。
        choice = self.decision or RepairDecision("retry", "旧协议返工")
        try:
            current = self.menu.authorize(choice, active_config)
        except RepairRejected as exc:
            record_delivery_outputs(repair_status="rejected", repair_error=str(exc))
            raise
        if (
            current != self.selected
            or self.remaining <= 0
            or get_current_branch(req.worktree_path, req.process_runner) != req.expected_branch
            or worktree_change_fingerprint(req.worktree_path, req.process_runner) != self.digest
        ):
            record_delivery_outputs(repair_status="rejected")
            raise RepairRejected("修复授权或工作树已变化，暂停派发")
        record_delivery_outputs(
            repair_action=choice.action if self.decision else None,
            repair_status="dispatching",
            repair_remaining=self.remaining - 1,
        )
        return None if choice.action == "retry" else self.selected


def restore_executor_retry(request: AgentExecutionRequest) -> PrdRepair:
    """核对紧邻的监督授权，仅重建原执行者的同轮返工。

    Args:
        request: 已绑定原中断节点的请求。

    Returns:
        派发前仍须复查权限和工作树的返工决定。

    Raises:
        WorkflowOutcomeUnknownError: 原授权、身份、轮次或当前权限无法核实。
    """
    from backend.core.use_cases.agent_runner_factory import create_workflow_run_store
    from backend.core.use_cases.workflow_execution import WorkflowOutcomeUnknownError

    step = request.resume_step
    if not step or step.node_id != "implement" or step.inputs.get("repair_action") != "retry":
        raise WorkflowOutcomeUnknownError("仅支持原实现者继续返工。")
    history = create_workflow_run_store().list_executions(step.run_id)
    if len(history) < 2 or history[-1].execution_id != step.execution_id:
        raise WorkflowOutcomeUnknownError("返工节点已被替换。")
    review = history[-2]
    outputs = review.outputs
    inputs = step.inputs
    attempt = inputs.get("recovery_attempt")
    remaining = inputs.get("repair_remaining")
    original = request.model_selection or ModelSelection(request.selected_agent)
    if (
        review.node_id != "prd"
        or review.state != "succeeded"
        or review.result != "retry"
        or outputs.get("repair_status") != "authorized"
        or outputs.get("repair_action") != "retry"
        or outputs.get("repair_original") != asdict(original)
        or outputs.get("repair_selected") != asdict(original)
        or inputs.get("repair_selected") != asdict(original)
        or original.agent != request.selected_agent
        or inputs.get("phase") != "fix"
        or type(attempt) is not int
        or not 1 <= attempt <= request.recovery_limit
        or review.inputs.get("recovery_attempt") != attempt - 1
        or type(remaining) is not int
        or remaining != inputs["max_recovery_attempts"] - attempt
        or outputs.get("repair_remaining") != remaining + 1
    ):
        raise WorkflowOutcomeUnknownError("原返工授权、执行者或轮次不匹配。")
    graph = request.bind_commit_definition().commit_definition
    assert graph is not None
    policy = next(
        (
            node.parameters.get("repair_decision")
            for node in graph.nodes
            if node.capability == "delivery.prd"
        ),
        None,
    )
    try:
        reviewer = ModelSelection(**outputs["repair_reviewer"])
        route = PrdRepair(request, RepairPolicy.model_validate(policy), remaining + 1)
        route.reviewer_agent = reviewer.agent
        route.menu = RepairActors(reviewer, original, request.issue).menu(
            route.policy, request.config, route.remaining
        )
        route.decision = RepairDecision("retry", "继续中断的原轮次，先核对已有改动和验证记录。")
        route.selected = route.menu.authorize(route.decision, request.config)
    except (KeyError, TypeError, ValueError) as exc:
        raise WorkflowOutcomeUnknownError("无法重新确认原执行者的返工权限。") from exc
    route.digest = worktree_change_fingerprint(request.worktree_path, request.process_runner)
    return route
