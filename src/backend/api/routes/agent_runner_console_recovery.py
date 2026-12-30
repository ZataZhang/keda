"""值守看板的任务恢复预览与安全取证。"""

import re
from typing import Annotated

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator

from backend.api.routes.agent_runner_console import _resolve_contexts
from backend.api.routes.agent_runner_console_issues import (
    _audit_issue_write,
    _resolve_enabled_context,
)
from backend.core.shared.security.visible_text import redact_sensitive_values
from backend.core.use_cases.agent_runner_factory import (
    create_github_client,
    create_process_runner,
    create_workflow_run_store,
)
from backend.core.use_cases.issue_recovery import (
    IssueRecovery,
    RecoveryPlanRuntime,
    build_recovery_plan,
)
from backend.core.use_cases.recovery_evidence import (
    EvidenceRecovery,
    EvidenceRecoveryConflict,
    RecoveryTakenOver,
)

router = APIRouter(tags=["agent-runner-console"])

_VISIBLE_FIELDS = frozenset(
    {
        "issue_number",
        "plan_id",
        "current_state",
        "trusted_progress",
        "recorded_commit",
        "observed_commit",
        "remote_commit",
        "reason",
        "action",
        "owner",
        "remaining_budget",
        "wait_condition",
        "impact",
        "safe",
        "skip_reason",
        "last_success",
    }
)


class RecoveryPreviewRequest(BaseModel):
    """只接受明确选中的工单，拒绝附带执行指令。"""

    model_config = ConfigDict(extra="forbid")
    issue_numbers: list[Annotated[int, Field(strict=True, gt=0)]] = Field(
        min_length=1, max_length=20
    )


@router.post("/agent-runner/console/repositories/{repo_id}/recovery-preview")
def preview_recovery(repo_id: str, request: RecoveryPreviewRequest) -> dict:
    """按选择顺序核对恢复计划，不认领、不写入、不派发。

    Args:
        repo_id: 已注册仓库标识。
        request: 同一仓库内明确选中的工单。

    Returns:
        去重后的计划摘要，无法核对的工单单独标明。
    """
    _, runtime = _resolve_recovery(repo_id)
    store = create_workflow_run_store()
    plans = []
    for number in dict.fromkeys(request.issue_numbers):
        try:
            plan = build_recovery_plan(store, repo_id, number, runtime)
            if plan.get("run_id"):
                steps = store.list_executions(plan["run_id"])
                success = next(
                    (step for step in reversed(steps) if step.state == "succeeded"), None
                )
                if success:
                    # 只在成功节点本身有提交证据时展示，不能用 PR 当前提交反推。
                    commit = success.outputs.get("commit_sha") or success.inputs.get("commit_sha")
                    plan["last_success"] = {
                        "node": redact_sensitive_values(success.node_id)[:80],
                        "commit": commit
                        if isinstance(commit, str) and re.fullmatch("[a-f0-9]{7,64}", commit)
                        else None,
                        "at": success.updated_at,
                    }
        except Exception:  # noqa: BLE001 - 不向浏览器暴露底层异常或阻断其余工单。
            plans.append({"issue_number": number, "safe": False, "reason": "尚未核实"})
            continue
        plans.append(
            {
                key: redact_sensitive_values(value) if isinstance(value, str) else value
                for key, value in plan.items()
                if key in _VISIBLE_FIELDS
            }
        )
    return {"repo_id": repo_id, "plans": plans}


def _resolve_recovery(repo_id: str):
    context = next((target for target in _resolve_contexts() if target.repo_id == repo_id), None)
    if context is None:
        raise HTTPException(status_code=404, detail="未找到可用的注册仓库")
    runner = create_process_runner()
    runtime = RecoveryPlanRuntime(
        context.repo_path, runner, context.config, create_github_client(context.repo_path, runner)
    )
    return IssueRecovery(context, runtime.client, runner), runtime


class RecoverySelection(BaseModel):
    """绑定预览时的工单和版本，不允许调用方指定派发方式。"""

    model_config = ConfigDict(extra="forbid")
    issue_number: int = Field(strict=True, gt=0)
    plan_id: str = Field(strict=True, min_length=24, max_length=24, pattern="^[0-9a-f]{24}$")


class RecoveryApplyRequest(BaseModel):
    """整批校验后再触及任何工单。"""

    model_config = ConfigDict(extra="forbid")
    plans: list[RecoverySelection] = Field(min_length=1, max_length=20)

    @field_validator("plans")
    @classmethod
    def unique_issues(cls, plans: list[RecoverySelection]) -> list[RecoverySelection]:
        """拒绝同一工单的多份计划。"""
        if len({plan.issue_number for plan in plans}) != len(plans):
            raise ValueError("请为每个工单选择唯一计划")
        return plans


@router.post("/agent-runner/console/repositories/{repo_id}/recovery-apply")
def apply_recovery(repo_id: str, request: RecoveryApplyRequest) -> dict:
    """按冻结选择逐项执行本地取证，不允许交回队列。

    Args:
        repo_id: 已启用的注册仓库。
        request: 用户明确确认的计划集合。

    Returns:
        原顺序的逐项回执，不含底层异常或远端原文。
    """
    context = _resolve_enabled_context(repo_id)
    runner = create_process_runner()
    recovery = IssueRecovery(context, create_github_client(context.repo_path, runner), runner)
    receipts = []
    for plan in request.plans:
        detail = "未能核实校验结果，请先查看回执。"
        try:
            detail = EvidenceRecovery(
                recovery, plan.issue_number, plan.plan_id, queue_review=False
            ).apply()
        except EvidenceRecoveryConflict as exc:
            status = "conflict"
            detail = (
                "任务已被人工接管，等待交还。"
                if isinstance(exc, RecoveryTakenOver)
                else "计划、执行权或证据状态已变化，请重新预览。"
            )
        except Exception:  # noqa: BLE001 - 结果未知，不泄露底层错误，也不重发。
            status = "unknown"
        else:
            status = "checked"
        _audit_issue_write(
            action="apply_recovery_plan",
            repo_id=repo_id,
            issue_number=plan.issue_number,
            detail=f"{plan.plan_id} {status}",
            result="accepted"
            if status == "checked"
            else "rejected"
            if status == "conflict"
            else "unknown",
        )
        receipts.append(
            {
                **plan.model_dump(),
                "status": status,
                "applied": status == "checked",
                "detail": detail,
            }
        )
    return {"repo_id": repo_id, "receipts": receipts}
