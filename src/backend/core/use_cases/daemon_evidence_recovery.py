"""守护进程只在原交付、工作树与授权均有效时复查本地证据。"""

from __future__ import annotations

import logging
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta

from backend.core.use_cases import agent_runner_factory as factory
from backend.core.use_cases.agent_runner_dependencies import (
    evaluate_dependencies,
    parse_dependency_marker,
)
from backend.core.use_cases.delivery_continuation import DeliveryContinuation, interrupted_delivery
from backend.core.use_cases.issue_recovery import (
    IssueRecovery,
    RecoveryPlanRuntime,
    build_recovery_plan,
)
from backend.core.use_cases.recovery_evidence import (
    EvidenceRecovery,
    EvidenceRecoveryConflict,
    daemon_allowance,
)

_logger = logging.getLogger(__name__)


def _has_budget(continuation: DeliveryContinuation, configured: int) -> bool:
    """只接收可从冻结图重建剩余次数与截止时间的内置取证步骤。"""
    inputs = continuation.step.inputs
    used = inputs.get("recovery_attempt")
    maximum = inputs.get("max_recovery_attempts")
    if type(used) is not int or type(maximum) is not int or used < 0:
        return False
    # 修复轮次达到上限才会生成终态证据失败。原认证契约允许此时仅复查本地材料，
    # 不再调用实现器。自动复查本身按原交付单独受持久化的一次上限约束。
    if used > min(configured, maximum) or not inputs.get("local_recovery_contract"):
        return False
    now = datetime.now(UTC)
    for run in (continuation.root, continuation.child):
        budget = run.frozen_definition.run_budget
        if budget:
            if budget.tokens is not None or budget.max_turns is not None:
                return False
            if (
                budget.seconds
                and datetime.fromisoformat(run.created_at) + timedelta(seconds=budget.seconds)
                <= now
            ):
                return False
    return (
        not continuation.step.deadline or datetime.fromisoformat(continuation.step.deadline) > now
    )


@dataclass(frozen=True)
class DaemonEvidenceRecovery:
    """由工作流状态和回执控制本次本地取证，不调用模型或推进队列。"""

    recovery: IssueRecovery
    issue_number: int
    plan_id: str = ""
    run_id: str = ""

    def authorize(self, continuation: DeliveryContinuation) -> None:
        """在执行锁内重新读取仓库模式、上游和剩余额度。"""
        context = self.recovery.context
        settings = factory.load_fresh_agent_runner_settings()
        (current,) = factory.resolve_repository_targets(settings, repo_id=context.repo_id)
        if (
            current.repo_path.resolve() != context.repo_path.resolve()
            or current.config.daemon.recovery_mode != "safe"
            or current.config != context.config
            or not _has_budget(continuation, current.config.runner.max_recovery_attempts)
        ):
            raise EvidenceRecoveryConflict("仓库配置或剩余额度不允许自动复查。")
        dependency = parse_dependency_marker(
            str(continuation.child.trigger_inputs.get("body") or "")
        )
        if (
            dependency
            and not evaluate_dependencies(
                dependency, self.recovery.client, current.config.labels
            ).satisfied
        ):
            raise EvidenceRecoveryConflict("上游依赖尚未就绪。")

    def prepare(self) -> DaemonEvidenceRecovery | None:
        """等待和已消耗额度的任务不占执行槽。"""
        context = self.recovery.context
        try:
            store = factory.create_workflow_run_store()
            root = store.latest_issue_workflow(context.repo_id, self.issue_number)
            continuation = interrupted_delivery(store, root) if root else None
            if not root or not continuation or not continuation.resumes_evidence:
                return None
            ledger = factory.create_runner_recovery_store()
            if ledger.get_operation(daemon_allowance(continuation).operation_key) is not None:
                _logger.info(
                    "Recovery repo=%s issue=%d wait=allowance_exhausted dispatched=false",
                    context.repo_id,
                    self.issue_number,
                )
                return None
            self.authorize(continuation)
            runtime = RecoveryPlanRuntime(
                context.repo_path,
                self.recovery.runner,
                context.config,
                self.recovery.client,
                require_manifest=True,
            )
            plan = build_recovery_plan(store, context.repo_id, self.issue_number, runtime)
            if (
                not plan.get("safe")
                or plan.get("run_id") != root.run_id
                or not plan.get("operation_key")
            ):
                return None
            receipt = ledger.get_operation(plan["operation_key"])
            if receipt:
                return None
            return replace(self, plan_id=str(plan["plan_id"]), run_id=root.run_id)
        except Exception as exc:  # noqa: BLE001 - 读取失败让行，不能扩大授权。
            _logger.info(
                "Recovery repo=%s issue=%s wait=%s dispatched=false",
                context.repo_id,
                self.issue_number,
                type(exc).__name__,
            )
            return None

    def run(self) -> int:
        """在调度槽内按原执行身份复查；无进展、已有回执和失败均不重放。"""
        context = self.recovery.context
        number = self.issue_number
        try:
            EvidenceRecovery(self.recovery, number, self.plan_id, authorize=self.authorize).apply()
            _logger.info(
                "Recovery repo=%s issue=%d run=%s plan=%s action=resume_evidence result=checked model_calls=0",
                context.repo_id,
                number,
                self.run_id,
                self.plan_id,
            )
            return 0
        except Exception as exc:  # noqa: BLE001 - 保护同一轮其他任务，不输出上游正文。
            _logger.warning(
                "Recovery repo=%s issue=%d result=stopped error=%s",
                context.repo_id,
                number,
                type(exc).__name__,
            )
            return 1
