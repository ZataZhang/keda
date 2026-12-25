"""工作流 Agent 会话控制请求、真实回执与恢复编排。"""

from __future__ import annotations

from typing import Callable, Protocol


from backend.core.shared.models.workflow import WorkflowRun
from backend.core.shared.models.workflow_control import (
    WorkflowControlAction,
    WorkflowControlConflictError,
    WorkflowControlOutcome,
    WorkflowControlReceipt,
    WorkflowControlRegistration,
    WorkflowControlRequest,
    WorkflowControlStatus,
)
from backend.core.shared.security.visible_text import redact_sensitive_values


class IWorkflowControlExecutor(Protocol):
    """按真实执行器和版本声明能力并投递单个控制动作。"""

    def capability(self, registration: WorkflowControlRegistration) -> dict[str, str]:
        """返回当前动作的 verified/unsupported/unknown、mode 和 reason。"""

    def dispatch(self, registration: WorkflowControlRegistration) -> WorkflowControlOutcome:
        """只投递登记过的请求并读取真实执行器回执。"""


class WorkflowControlService:
    """校验目标、去重、能力并完成控制回执与显式恢复。"""

    def __init__(
        self,
        store: object,
        executor: IWorkflowControlExecutor,
        *,
        repository_id: str,
        resume: Callable[[str], WorkflowRun],
    ) -> None:
        """绑定严格存储、执行器适配器、仓库范围及原工作流恢复入口。"""
        self._store = store
        self._executor = executor
        self._repository_id = repository_id
        self._resume = resume

    def execute(self, request: WorkflowControlRequest, *, run_id: str) -> WorkflowControlReceipt:
        """登记并至多投递一次控制动作；重复请求只读取首次回执。"""
        registration = self._store.register_workflow_control(
            request, run_id=run_id, repository_id=self._repository_id
        )
        if not registration.deliver:
            return registration.receipt
        receipt = registration.receipt
        if request.action is WorkflowControlAction.CANCEL:
            try:
                self._store.cancel_run(run_id, reason=f"操作者 {request.operator} 请求取消。")
            except (FileNotFoundError, RuntimeError) as exc:
                return self._complete(receipt, "unknown", str(exc))
            return self._complete(receipt, "applied", "运行已取消，自动与手动续做均已关闭。")
        capability = self._executor.capability(registration)
        if capability.get("status") != "verified":
            reason = capability.get("reason") or "当前执行器未验证该控制动作。"
            return self._complete(
                receipt,
                "rejected",
                f"{reason} 动作={request.action.value}，mode={capability.get('mode', 'none')}。",
            )
        try:
            outcome = self._executor.dispatch(registration)
        except Exception as exc:  # noqa: BLE001 - 回执丢失或协议失败只能记 unknown。
            outcome = WorkflowControlOutcome(
                status="unknown", detail=f"控制回执未确认（{type(exc).__name__}）。"
            )
        completed = self._complete(receipt, outcome.status, outcome.detail, outcome.child_thread_id)
        if (
            request.action is WorkflowControlAction.RESUME
            and completed.status is WorkflowControlStatus.APPLIED
        ):
            self._resume(run_id)
        return completed

    def _complete(
        self,
        receipt: WorkflowControlReceipt,
        status: str,
        detail: str,
        child_thread_id: str | None = None,
    ) -> WorkflowControlReceipt:
        """脱敏保存真实结果；能力拒绝不计外部投递。"""
        safe_detail = redact_sensitive_values(detail)[:2000]
        return self._store.complete_workflow_control(
            receipt.receipt_id,
            status=status,
            detail=safe_detail,
            child_thread_id=child_thread_id,
        )


__all__ = [
    "IWorkflowControlExecutor",
    "WorkflowControlAction",
    "WorkflowControlConflictError",
    "WorkflowControlOutcome",
    "WorkflowControlReceipt",
    "WorkflowControlRegistration",
    "WorkflowControlRequest",
    "WorkflowControlService",
    "WorkflowControlStatus",
]
