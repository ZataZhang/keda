"""生命周期事件的进程内实时通知旁路。"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime

from backend.core.shared.interfaces.runner_console import PrdLifecycleEventRecord
from backend.core.shared.models.agent_runner import IssueSummary
from backend.core.shared.models.agent_runner_progress import RunProgressEvent

_logger = logging.getLogger(__name__)

_ProgressRecord = PrdLifecycleEventRecord | RunProgressEvent
_LIFECYCLE_PROGRESS_SINK: ContextVar[Callable[[_ProgressRecord], None] | None] = ContextVar(
    "kc_lifecycle_progress_sink", default=None
)


def has_lifecycle_progress_sink() -> bool:
    """判断当前上下文是否订阅了生命周期阶段事件。

    Returns:
        bool: 当前上下文存在实时订阅者时为真。
    """
    return _LIFECYCLE_PROGRESS_SINK.get() is not None


@contextmanager
def lifecycle_progress_scope(
    progress_sink: Callable[[_ProgressRecord], None] | None,
) -> Iterator[None]:
    """将生命周期阶段事件投递到当前 Issue 的可选实时通知端口。

    Args:
        progress_sink: 接收阶段事件的回调；为 ``None`` 时不启用实时通知。

    Yields:
        None: 退出作用域后恢复此前的通知回调。
    """
    sink_token = _LIFECYCLE_PROGRESS_SINK.set(progress_sink)
    try:
        yield
    finally:
        _LIFECYCLE_PROGRESS_SINK.reset(sink_token)


def emit_lifecycle_progress(event_record: PrdLifecycleEventRecord) -> None:
    """把一条生命周期事件送到当前实时订阅者，失败时只记日志。

    Args:
        event_record: runner 刚生成的生命周期事件。

    Returns:
        None: 失败仅记日志，不向执行流程抛出异常。
    """
    _notify_progress_sink(event_record)


def emit_run_progress(progress_event: RunProgressEvent) -> None:
    """把实现、验证和发布子阶段送入同一实时通知旁路。"""
    _notify_progress_sink(progress_event)


def emit_execution_verification_progress(
    issue: IssueSummary, repo_id: str | None, *, after_fix: bool = False
) -> None:
    """发送仓库验证阶段的前台进度。"""
    detail = (
        "自动修复已完成，正在重新运行失败的检查"
        if after_fix
        else "正在运行仓库验证命令；失败后 runner 会尝试自动修复"
    )
    _emit_execution_phase(issue, repo_id, phase="verification", detail=detail)


def emit_execution_fix_progress(
    issue: IssueSummary, repo_id: str | None, attempt_number: int
) -> None:
    """发送本地验证自动修复阶段的前台进度。"""
    _emit_execution_phase(
        issue,
        repo_id,
        phase="fix",
        detail=f"第 {attempt_number} 次自动修复正在处理本地检查失败；无需人工介入",
    )


def emit_pre_verifier_progress(issue: IssueSummary, repo_id: str | None) -> None:
    """发送提交前、独立 verifier 启动前的本地验证进度。"""
    _emit_execution_phase(
        issue,
        repo_id,
        phase="verification",
        detail="正在运行提交前验证；失败后会进入自动修复，无需人工介入",
    )


def _emit_execution_phase(
    issue: IssueSummary, repo_id: str | None, *, phase: str, detail: str
) -> None:
    """构造执行阶段事件并投递到进度旁路。"""
    emit_run_progress(
        RunProgressEvent(
            repo_id=repo_id or "unknown",
            issue_number=issue.number,
            lifecycle_event="subphase_started",
            phase=phase,
            status="running",
            occurred_at=datetime.now(UTC).isoformat(timespec="milliseconds"),
            detail=detail,
            needs_human=False,
        )
    )


def _notify_progress_sink(progress_record: _ProgressRecord) -> None:
    """通知当前调用方；旁路异常只记录日志。"""
    progress_sink = _LIFECYCLE_PROGRESS_SINK.get()
    if progress_sink is None:
        return
    try:
        progress_sink(progress_record)
    except Exception as exc:  # noqa: BLE001 - 进度输出不能阻断 runner。
        _logger.warning(
            "Failed to stream lifecycle progress for %s: %s",
            getattr(progress_record, "event_type", "run_subphase"),
            exc,
        )
