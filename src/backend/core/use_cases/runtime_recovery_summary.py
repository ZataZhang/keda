"""根据值守快照说明当前卡点，不读取远端或推断执行授权。"""

from collections.abc import Mapping
from typing import Any

from backend.core.shared.models.agent_labels import is_human_controlled
from backend.core.shared.models.runtime_task import RuntimeTask, RuntimeTaskStatus
from backend.core.shared.security.visible_text import redact_sensitive_values
from backend.core.use_cases.agent_runner_events import is_attempt_count

_WAITING = {
    "dependency": ("upstream", "等待上游依赖满足", "由 Runner 复查依赖"),
    "queued": ("runner", "已排队", "等待可用执行位"),
    "ci": ("ci", "等待 CI 结果", "等待检查完成"),
    "ci_recheck": ("runner", "CI 已通过", "等待监督复核"),
    "human_review": ("human", "等待人工审阅", "核对交付证据"),
    "claim_sync": ("runner", "等待认领同步", "等待同步后复查"),
    "interrupted": ("unknown", "运行中断", "核对执行权和检查点"),
    "recheck": ("runner", "等待复查", "等待下一轮检查"),
}


def runtime_recovery_summary(task: RuntimeTask) -> dict[str, str] | None:
    """从当前状态生成列表提示，避免历史成功掩盖后续阻塞。

    Args:
        task: 已完成状态对账的看板任务。

    Returns:
        当前责任方、原因和下一步，正常运行或已收口时为空。
    """
    status = task.status
    if status in {RuntimeTaskStatus.CLOSED, RuntimeTaskStatus.COMPLETED}:
        return None
    if status is RuntimeTaskStatus.DEFERRED and not is_human_controlled(task.labels):
        owner, reason, next_step = "runner", task.status_reason, "等待后续轮询自动重试"
    elif task.sync_error and status is RuntimeTaskStatus.BLOCKED and task.blocking_reason:
        owner, reason, next_step = (
            "unknown",
            f"同步暂缓，上次记录的阻塞原因：{task.blocking_reason}",
            "同步此任务后复查",
        )
    elif task.sync_error or status is RuntimeTaskStatus.DEFERRED:
        owner, reason, next_step = "unknown", "同步暂缓，当前状态尚未核实", "等待同步后复查"
    elif is_human_controlled(task.labels):
        owner, reason, next_step = "human", "人工已接管", "等待接管人交还"
    elif status is RuntimeTaskStatus.RUNNING:
        return None
    elif status is RuntimeTaskStatus.BLOCKED:
        owner, reason, next_step = "unknown", task.blocking_reason, "核对阻塞条件和恢复计划"
        if reason and task.last_outcome == "failed" and task.phase != "post_pr_supervisor":
            reason = f"上次失败：{reason}"
            next_step = "查看 Issue 最新交接，核对当前阻塞条件"
    elif status is RuntimeTaskStatus.FAILED:
        reason = task.failure_reason or task.last_error_summary
        owner, next_step = "unknown", "核对失败节点和恢复计划"
        if task.failure_type == "stale_attempt":
            owner, next_step = "human", "确认旧执行已停止，核对工作树和远端提交后再接续"
        elif task.failure_type == "environment_blocked":
            owner, next_step = "human", "核实并修复验证环境后重跑检查"
        elif task.failure_type == "human_action_required":
            owner, next_step = "human", "核对检查要求的人工操作"
        elif task.phase == "prd_delivery":
            next_step = "核对实现、验证证据和验收清单后继续交付"
        elif is_attempt_count(reason):
            reason = f"执行失败，只有尝试次数记录（{reason}）"
    elif status is RuntimeTaskStatus.WAITING and task.waiting_reason in _WAITING:
        owner, reason, next_step = _WAITING[task.waiting_reason]
    else:
        owner, reason, next_step = "unknown", None, "核对最新任务状态"
    return {
        "owner": owner,
        "reason": redact_sensitive_values(reason or "尚未核实")[:240],
        "next_step": next_step,
    }


def timeline_phase(issue_entry: Mapping[str, Any]) -> str | None:
    """取 Issue 监控时间线里最后一个阶段名；没有条目时返回 ``None``。"""
    timeline = issue_entry.get("timeline")
    if not isinstance(timeline, list):
        return None
    for entry in reversed(timeline):
        if isinstance(entry, dict):
            phase = entry.get("phase")
            if isinstance(phase, str) and phase:
                return phase
    return None


def latest_timeline_action(issue_entry: Mapping[str, Any]) -> str | None:
    """取最近动作，结合相同提交的最新检查状态区分等待 CI 和监督复核。"""
    timeline = issue_entry.get("timeline")
    if not isinstance(timeline, list):
        return None
    for entry in reversed(timeline):
        if isinstance(entry, dict):
            action = entry.get("action")
            if action == "wait_for_checks":
                checks_state = entry.get("checks_state")
                pr = issue_entry.get("pr")
                if (
                    isinstance(pr, Mapping)
                    and pr.get("head_sha")
                    and pr["head_sha"] == entry.get("head_sha")
                ):
                    checks_state = pr.get("checks_state") or checks_state
                if checks_state == "SUCCESS":
                    return "ci_recheck"
            if isinstance(action, str) and action:
                return action
    return None
