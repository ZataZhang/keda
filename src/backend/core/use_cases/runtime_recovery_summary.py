"""根据值守快照说明当前卡点，不读取远端或推断执行授权。"""

from backend.core.shared.models.agent_labels import is_human_controlled
from backend.core.shared.models.runtime_task import RuntimeTask, RuntimeTaskStatus
from backend.core.shared.security.visible_text import redact_sensitive_values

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
    if task.sync_error or status is RuntimeTaskStatus.DEFERRED:
        owner, reason, next_step = "unknown", "同步暂缓，当前状态尚未核实", "等待同步后复查"
    elif is_human_controlled(task.labels):
        owner, reason, next_step = "human", "人工已接管", "等待接管人交还"
    elif status is RuntimeTaskStatus.RUNNING:
        return None
    elif status is RuntimeTaskStatus.BLOCKED:
        owner, reason, next_step = "unknown", task.blocking_reason, "核对阻塞条件和恢复计划"
    elif status is RuntimeTaskStatus.FAILED:
        owner, reason, next_step = "unknown", task.failure_reason, "核对失败节点和恢复计划"
    elif status is RuntimeTaskStatus.WAITING and task.waiting_reason in _WAITING:
        owner, reason, next_step = _WAITING[task.waiting_reason]
    else:
        owner, reason, next_step = "unknown", None, "核对最新任务状态"
    return {
        "owner": owner,
        "reason": redact_sensitive_values(reason or "尚未核实")[:240],
        "next_step": next_step,
    }
