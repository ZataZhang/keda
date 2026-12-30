"""编排运行期间的旁路生命周期事件。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from collections.abc import Callable
from typing import Any

from backend.core.shared.models.agent_runner import IssueSummary, TokenUsage
from backend.core.shared.models.runner_recovery import RecoveryRunRecord
from backend.core.use_cases.agent_runner_lifecycle import (
    LifecycleEventType,
    record_lifecycle_event,
    record_lifecycle_terminal,
)


@dataclass(frozen=True)
class LifecycleEventContext:
    """编排生命周期事件共用的仓库与 Issue 标识。"""

    store: Any
    repo_id: str
    prd_path: Path | None
    issue_number: int
    trigger: str


@dataclass(frozen=True)
class InterruptionEventRequest:
    """记录一次阻塞或暂缓终态所需的调用上下文。"""

    context: LifecycleEventContext
    repo_path: Path
    issue: IssueSummary
    agent: str
    started_at: datetime
    reason: str
    event: LifecycleEventType = LifecycleEventType.BLOCKED
    head_sha: str | None = None
    recovery: RecoveryRunRecord | None = None
    claim_throttled: bool = False
    claim_unverified: bool = False
    heartbeat_provider: Callable[[], Any | None] | None = None
    append_run_record: Callable[..., None] | None = None


def record_started_and_claimed(
    context: LifecycleEventContext, occurred_at: str, detail: dict[str, Any]
) -> None:
    """记录本轮启动与认领事件。"""
    for event_type in (LifecycleEventType.STARTED, LifecycleEventType.CLAIMED):
        record_lifecycle_event(
            store=context.store,
            repo_id=context.repo_id,
            prd_path=context.prd_path,
            issue_number=context.issue_number,
            trigger=context.trigger,
            event_type=event_type,
            actor="runner",
            occurred_at=occurred_at,
            detail=detail,
        )


def record_agent_usage(
    context: LifecycleEventContext, flow: str, agent_name: str, usage: TokenUsage
) -> None:
    """记录非 attempt 主体的 Agent token 用量旁路事件。"""
    record_lifecycle_event(
        store=context.store,
        repo_id=context.repo_id,
        prd_path=context.prd_path,
        issue_number=context.issue_number,
        trigger=context.trigger,
        event_type=LifecycleEventType.AGENT_TOKEN_USAGE,
        actor="runner",
        event_key=f"agent-token-usage:{flow}:{datetime.now(UTC).isoformat()}",
        detail={
            "flow": flow,
            "agent": agent_name,
            "token_usage": {
                "input_tokens": usage.input_tokens,
                "output_tokens": usage.output_tokens,
                "cache_read_input_tokens": usage.cache_read_input_tokens,
                "cache_creation_input_tokens": usage.cache_creation_input_tokens,
            },
        },
    )


def record_interruption(request: InterruptionEventRequest) -> None:
    """同步本轮暂缓或阻塞终态，并追加一次运行记录。"""
    context = request.context
    detail: dict[str, Any] = {"error_summary": request.reason, "head_sha": request.head_sha}
    recovery = request.recovery
    if request.event == LifecycleEventType.DEFERRED and recovery:
        expiry = None
        if request.claim_throttled or request.claim_unverified:
            heartbeat = request.heartbeat_provider() if request.heartbeat_provider else None
            if heartbeat is not None:
                expiry = heartbeat.estimated_lease_expiry(context.repo_id, request.issue.number)
        detail.update(recovery.deferred_detail(expiry))
    record_lifecycle_terminal(
        store=context.store,
        repo_id=context.repo_id,
        prd_path=context.prd_path,
        issue_number=request.issue.number,
        trigger=context.trigger,
        event_type=request.event,
        outcome=request.event.value,
        actor="runner",
        event_key=f"{request.event.value}:{request.started_at.isoformat()}",
        detail=detail,
    )
    if request.append_run_record is not None:
        request.append_run_record(
            run_history_store=context.store,
            repo_id=context.repo_id,
            repo_path=request.repo_path,
            issue=request.issue,
            trigger=context.trigger,
            agent=request.agent,
            outcome=request.event.value,
            error_summary=request.reason,
            started_at=request.started_at,
        )


def record_failed_run(request: InterruptionEventRequest) -> None:
    """记录普通执行失败终态和运行历史。"""
    context = request.context
    record_lifecycle_terminal(
        store=context.store,
        repo_id=context.repo_id,
        prd_path=context.prd_path,
        issue_number=request.issue.number,
        trigger=context.trigger,
        event_type=LifecycleEventType.FAILED,
        outcome="failed",
        actor="runner",
        detail={"error_summary": request.reason},
    )
    if request.append_run_record is not None:
        request.append_run_record(
            run_history_store=context.store,
            repo_id=context.repo_id,
            repo_path=request.repo_path,
            issue=request.issue,
            trigger=context.trigger,
            agent=request.agent,
            outcome="failed",
            error_summary=request.reason,
            started_at=request.started_at,
        )
