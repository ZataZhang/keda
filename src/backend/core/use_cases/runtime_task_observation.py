"""协调运行摘要中的历史终态与跨重试复用的生命周期会话。"""

from __future__ import annotations

import logging
from collections.abc import Collection, Mapping
from dataclasses import dataclass, replace
from datetime import datetime, timezone

from backend.core.shared.interfaces.runner_console import (
    IPrdLifecycleStore,
    IRunHistoryStore,
    PrdLifecycleRunRecord,
    RunRecord,
)
from backend.core.shared.models.runtime_task import RuntimeTask, RuntimeTaskStatus
from backend.core.use_cases.agent_runner_claim_lease import ClaimLease, classify_remote_lease
from backend.core.use_cases.agent_runner_lifecycle import (
    parse_lifecycle_detail,
    derive_current_phase,
    is_terminal_event,
)
from backend.core.shared.models.runner_recovery import RecoveryFailureCategory
from backend.core.shared.models.runner_recovery_policy import classify_recovery_failure
from backend.core.use_cases.monitor_snapshots import MonitorSnapshotOverview
from backend.core.use_cases.prd_invocation_detail import invocation_run_from_detail

SOURCE_PRD_LIFECYCLE = "prd_lifecycle"
_logger = logging.getLogger(__name__)


#: 当前 Issue 处于阻塞时，可作为直接原因展示的 PR 监督动作。
_BLOCKING_SUPERVISOR_ACTIONS = frozenset(
    {"request_human_input", "repair_pr_branch", "rebase_pr_branch", "resolve_conflict"}
)


def resolve_blocking_reason(
    issue_entry: Mapping[str, object], run_record: RunRecord | None
) -> str | None:
    """从监控快照和本地终态读取当前阻塞原因。

    Args:
        issue_entry: 当前阻塞任务的监控快照，含监督事件和恢复报告摘要。
        run_record: 最近一条运行记录，报告未送达时用于补充本机阻塞诊断。

    Returns:
        监督摘要、远端故障或本机阻塞原因，缺少匹配证据时返回空值。
    """
    timeline = issue_entry.get("timeline")
    if isinstance(timeline, list):
        for event_entry in reversed(timeline):
            if not isinstance(event_entry, dict):
                continue
            if event_entry.get("phase") != "post_pr_supervisor":
                continue
            if event_entry.get("action") in _BLOCKING_SUPERVISOR_ACTIONS:
                summary = event_entry.get("summary")
                if isinstance(summary, str) and summary.strip():
                    return summary.strip()
            break

    remote_failure_summary = issue_entry.get("latest_failure_summary")
    if isinstance(remote_failure_summary, str) and remote_failure_summary.strip():
        return remote_failure_summary.strip()
    return run_record.error_summary if run_record and run_record.outcome == "blocked" else None


@dataclass(frozen=True)
class RuntimeObservationContext:
    """一批任务共享的只读生命周期来源、参考时间与降级记录。"""

    lifecycle_store: IPrdLifecycleStore | None
    observed_issue_keys: Collection[tuple[str, int]]
    reference_time: datetime
    unavailable_sources: set[str]


def parse_runtime_timestamp(value: str | None) -> datetime | None:
    """把账本里的 ISO-8601 字符串解析成带时区时间；坏值返回 ``None``。

    Args:
        value: 账本存储的 ISO-8601 时间戳，可能为空、缺失时区或格式损坏。

    Returns:
        带 UTC 时区的时间；无法解析时返回 ``None``，调用方据此保留「未知」。
    """
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    if parsed.utcoffset() is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def resolve_issue_observation(
    snapshot: MonitorSnapshotOverview, issue_number: int
) -> tuple[str, str | None]:
    """按单条观察时间判断整仓错误是否仍适用于当前任务。

    Args:
        snapshot: 合并了单条观察的仓库快照。
        issue_number: 当前任务的 Issue 编号。

    Returns:
        最近观察时间与仍需展示的同步错误。同秒观察保留错误，避免误判顺序。
    """
    observed_at = snapshot.issue_observed_at.get(issue_number)
    timestamp = observed_at.isoformat(timespec="seconds") if observed_at else snapshot.scanned_at
    failure = snapshot.overview.get("sync_failure")
    if not isinstance(failure, Mapping):
        return timestamp, None
    failed_at = parse_runtime_timestamp(str(failure.get("failed_at") or ""))
    if observed_at and failed_at and observed_at.replace(microsecond=0) > failed_at:
        return timestamp, None
    return timestamp, str(failure.get("reason") or "")


def _deferred_task(task: RuntimeTask, detail: dict, now: datetime) -> RuntimeTask:
    """只解释本轮终态。旧监控快照可能漏掉最后几次续租，不能据此倒推时间。"""
    category = detail.get("failure_category")
    diagnostic = detail.get("error_summary")
    if not isinstance(diagnostic, str) or not diagnostic:
        diagnostic = task.last_error_summary or ""
    if not category:
        category = classify_recovery_failure(diagnostic_text=diagnostic).category
    limited = category == RecoveryFailureCategory.RATE_LIMITED
    reason = "GitHub API 限流" if limited else "GitHub API 暂不可用"
    deadlines = {}
    for key in ("resume_at", "lease_expires_at"):
        raw = detail.get(key)
        if not isinstance(raw, str):
            continue
        deadline = parse_runtime_timestamp(raw)
        if deadline and deadline > now:
            deadlines[key] = deadline
    retry_at = max(deadlines.values(), default=None)
    if retry_at and deadlines.get("lease_expires_at") == retry_at:
        reason += "，等待认领租约到期"
    elif retry_at and limited:
        reason += "，等待额度恢复"
    return replace(
        task,
        status=RuntimeTaskStatus.DEFERRED,
        status_reason=reason,
        retry_at=retry_at.isoformat() if retry_at else None,
        sync_error=task.sync_error or diagnostic or reason,
        last_observed_status=task.last_observed_status or RuntimeTaskStatus.RUNNING,
        last_observed_at=task.last_observed_at or task.finished_at,
        last_outcome="deferred",
    )


def reconcile_runtime_task(
    task: RuntimeTask,
    lifecycle_run: PrdLifecycleRunRecord | None,
    *,
    context: RuntimeObservationContext,
    latest_supervisor_action: str | None = None,
) -> RuntimeTask:
    """用新会话开始事件协调运行窗口，保留无法确认的状态。

    Args:
        task: 快照与运行账本组装的任务。
        lifecycle_run: 同一 Issue 最近的生命周期记录；它会跨重试复用。
        context: 生命周期读端、参考时间与读取失败披露。
        latest_supervisor_action: 时间线最近的 PR 后监督动作。

    Returns:
        运行窗口一致的摘要；已结束的监督运行若最近动作是等待检查，则归为等待。
    """
    if task.status not in {
        RuntimeTaskStatus.RUNNING,
        RuntimeTaskStatus.COMPLETED,
        RuntimeTaskStatus.DEFERRED,
        RuntimeTaskStatus.FAILED,
        RuntimeTaskStatus.UNKNOWN,
    }:
        return task
    lifecycle_events = []
    if lifecycle_run is not None and context.lifecycle_store is not None:
        try:
            lifecycle_events = context.lifecycle_store.list_lifecycle_events(
                run_id=lifecycle_run.run_id
            )
        except Exception as read_error:  # noqa: BLE001 - 单项读失败不影响其他摘要。
            _logger.warning(
                "Runtime lifecycle events unreadable for %s: %s", task.task_key, read_error
            )
            context.unavailable_sources.add(SOURCE_PRD_LIFECYCLE)

    recorded_finish = parse_runtime_timestamp(task.finished_at)
    session_starts = [
        (parsed_start, invocation_run_from_detail(event.detail_json))
        for event in lifecycle_events
        if event.event_type in {"started", "claimed"}
        if (parsed_start := parse_runtime_timestamp(event.occurred_at)) is not None
    ]
    # 生命周期 run 的 started_at 是 Issue 的首次开始时间，重试必须优先取新会话事件。
    session_start, invocation_run_id = (
        max(reversed(session_starts), key=lambda session: session[0])
        if session_starts
        else (parse_runtime_timestamp(lifecycle_run.started_at) if lifecycle_run else None, None)
    )
    session_events = [
        event
        for event in lifecycle_events
        if (event_time := parse_runtime_timestamp(event.occurred_at)) is not None
        and session_start is not None
        and event_time >= session_start
        and (
            invocation_run_id is None
            or invocation_run_from_detail(event.detail_json) == invocation_run_id
        )
    ]
    terminal_events = [event for event in session_events if is_terminal_event(event.event_type)]
    session_terminal = max(terminal_events, key=lambda event: event.occurred_at, default=None)
    if task.status in {
        RuntimeTaskStatus.DEFERRED,
        RuntimeTaskStatus.RUNNING,
        RuntimeTaskStatus.UNKNOWN,
    }:
        recorded_start = parse_runtime_timestamp(task.started_at)
        if (
            session_terminal is not None
            and session_terminal.event_type == "deferred"
            and (
                not task.invocation_run_id
                or invocation_run_from_detail(session_terminal.detail_json)
                == task.invocation_run_id
            )
            and (
                not recorded_start
                or parse_runtime_timestamp(session_terminal.occurred_at)
                >= recorded_start.replace(microsecond=0)
            )
        ):
            return _deferred_task(
                task, parse_lifecycle_detail(session_terminal.detail_json), context.reference_time
            )
        if task.status == RuntimeTaskStatus.DEFERRED:
            return _deferred_task(task, {}, context.reference_time)
    if (
        lifecycle_run is not None
        and (task.repo_id, task.issue_number) in context.observed_issue_keys
        and not lifecycle_run.finished_at
        and session_terminal is None
        and session_start is not None
        and (
            recorded_finish is None
            or session_start > recorded_finish
            or (
                session_start == recorded_finish
                and invocation_run_id is not None
                and invocation_run_id != task.invocation_run_id
            )
        )
        and (
            task.status is not RuntimeTaskStatus.FAILED
            or (
                recorded_finish is not None
                and session_start
                > (parse_runtime_timestamp(task.last_observed_at) or recorded_finish)
            )
        )
    ):
        session_phase = derive_current_phase(lifecycle_run, session_events).value
        return replace(
            task,
            status=RuntimeTaskStatus.RUNNING,
            status_reason="生命周期记录了未收口的执行会话",
            started_at=session_start.isoformat(timespec="seconds"),
            finished_at=None,
            invocation_run_id=invocation_run_id,
            duration_seconds=max(0.0, (context.reference_time - session_start).total_seconds()),
            last_outcome=None,
            last_error_summary=None,
            agent=None,
            preset=None,
            model=None,
            attempt_number=None,
            phase=session_phase
            if session_phase != "none"
            else (task.phase if not task.finished_at else None),
        )
    if task.status is RuntimeTaskStatus.RUNNING and lifecycle_run:
        terminal_finish = (
            parse_runtime_timestamp(session_terminal.occurred_at) if session_terminal else None
        )
        lifecycle_finish = terminal_finish or parse_runtime_timestamp(lifecycle_run.finished_at)
        if (
            lifecycle_finish is not None
            and session_start is not None
            and (recorded_finish is None or lifecycle_finish > recorded_finish)
        ):
            task = replace(
                task,
                started_at=session_start.isoformat(timespec="seconds"),
                finished_at=lifecycle_finish.isoformat(timespec="seconds"),
                invocation_run_id=invocation_run_id,
                last_outcome=(
                    derive_current_phase(lifecycle_run, [session_terminal]).value
                    if session_terminal
                    else lifecycle_run.outcome
                ),
                duration_seconds=max(0.0, (lifecycle_finish - session_start).total_seconds()),
                agent=None,
                preset=None,
                model=None,
                attempt_number=None,
                phase=derive_current_phase(lifecycle_run, session_events).value,
            )
    if task.status is RuntimeTaskStatus.RUNNING and task.finished_at:
        if task.last_outcome == "deferred":
            return _deferred_task(task, {}, context.reference_time)
        if (
            "agent/supervising" in task.labels
            and task.last_outcome == "completed"
            and SOURCE_PRD_LIFECYCLE not in context.unavailable_sources
        ):
            if latest_supervisor_action in {"ci_recheck", "ci_recheck_started"}:
                return replace(
                    task,
                    status=RuntimeTaskStatus.WAITING,
                    status_reason="CI 已通过，等待监督复核",
                    waiting_reason="ci_recheck",
                )
            if latest_supervisor_action == "wait_for_checks":
                return replace(
                    task,
                    status=RuntimeTaskStatus.WAITING,
                    status_reason="最近一轮 PR 监督正在等待 CI 检查结果",
                    waiting_reason="ci",
                )
            # 仓库扫描失败只代表快照过期，不能据此重试任务或认定旧修复仍在运行。
            if latest_supervisor_action is None or task.sync_error:
                return replace(
                    task,
                    status=RuntimeTaskStatus.WAITING,
                    status_reason=(
                        "上次执行已完成，等待同步确认 PR 监督进度"
                        if task.sync_error
                        else "PR 已创建，等待下一轮监督推进"
                    ),
                    waiting_reason="supervisor",
                )
            # 实现运行结束后监督继续复用 Issue 生命周期，未必另写 started / claimed。
            # 用本轮明确的审查阶段事件建立窗口，不能仅凭残留 supervising 标签推断。
            review_starts = [
                event_time
                for event in session_events
                if event.event_type in {"implementation_completed", "review_started"}
                if (event_time := parse_runtime_timestamp(event.occurred_at)) is not None
                and recorded_finish is not None
                and event_time >= recorded_finish
            ]
            if (
                lifecycle_run is not None
                and not lifecycle_run.finished_at
                and session_terminal is None
                and derive_current_phase(lifecycle_run, session_events).value == "reviewing"
                and review_starts
            ):
                review_start = max(review_starts)
                return replace(
                    task,
                    status_reason="实现已完成，PR 监督或修复阶段尚未收口；不代表进程存活",
                    started_at=review_start.isoformat(timespec="seconds"),
                    finished_at=None,
                    invocation_run_id=None,
                    duration_seconds=max(
                        0.0, (context.reference_time - review_start).total_seconds()
                    ),
                    last_outcome=None,
                    last_error_summary=None,
                    agent=None,
                    preset=None,
                    model=None,
                    attempt_number=None,
                    phase="reviewing",
                )
        return replace(
            task,
            status=RuntimeTaskStatus.UNKNOWN,
            status_reason="监控标签仍标记运行，但最近运行已结束；当前执行状态待核实",
        )
    return task


def reconcile_workflow_checks(
    tasks: list[RuntimeTask], store: IRunHistoryStore | None, unavailable: set[str]
) -> list[RuntimeTask]:
    """按本轮工作流事实纠正未收口会话，不推断退出时刻或改写工作流。

    Args:
        tasks: 已协调监控及生命周期的看板任务。
        store: 只读运行账本。
        unavailable: 本轮不可用的观测来源。

    Returns:
        按同仓库同工单的当前工作流纠正失败或待核对状态。
    """
    candidates = {
        index: (task.repo_id, task.issue_number, task.invocation_run_id.removeprefix("workflow:"))
        for index, task in enumerate(tasks)
        if task.status is RuntimeTaskStatus.RUNNING
        and not task.finished_at
        and task.executor_is_local is not False
        and task.invocation_run_id
        and task.invocation_run_id.startswith("workflow:")
    }
    queued_candidates = {
        index: (task.repo_id, task.issue_number)
        for index, task in enumerate(tasks)
        if task.status is RuntimeTaskStatus.WAITING
        and task.waiting_reason == "queued"
        and not task.sync_error
        and task.executor_is_local is not False
    }
    if (not candidates and not queued_candidates) or store is None:
        return tasks
    reason = "工作流执行结果待核对。请先检查工作树、提交和远端操作，避免重复执行。"
    reconciled = tasks.copy()
    if candidates:
        try:
            states = store.workflow_check_states([key[2] for key in candidates.values()])
        except Exception as exc:  # noqa: BLE001 - 工作流旁路读取不能中断整个看板。
            _logger.warning("读取工作流状态失败：%s", exc)
            unavailable.add("workflow_runs")
            states = {}
        for index, key in candidates.items():
            if key not in states:
                continue
            task = tasks[index]
            state, updated_at, workflow = states[key]
            role = "last_claim" if task.executor_role else None
            if state == "needs_reconciliation":
                reconciled[index] = replace(
                    task,
                    status=RuntimeTaskStatus.BLOCKED,
                    waiting_reason="needs_reconciliation",
                    status_reason=reason,
                    blocking_reason=reason,
                    duration_seconds=None,
                    phase=None,
                    executor_role=role,
                )
            elif state == "failed":
                start = parse_runtime_timestamp(task.started_at)
                finish = parse_runtime_timestamp(updated_at)
                if finish is None or (start and finish < start):
                    continue
                label = "PR 监督工作流" if workflow == "pr-supervision" else "工作流"
                failure = f"{label}执行失败，请查看时间线中的失败节点和日志。"
                reconciled[index] = replace(
                    task,
                    status=RuntimeTaskStatus.FAILED,
                    status_reason=failure,
                    last_error_summary=failure,
                    last_outcome="failed",
                    finished_at=updated_at,
                    duration_seconds=(finish - start).total_seconds() if start else None,
                    phase=None,
                    waiting_reason=None,
                    executor_role=role,
                )
    if queued_candidates:
        # claim 节点在切换 GitHub 标签前失败会留下 agent/ready，此时看板误判为待执行，
        # 需按同仓库同工单最新根工作流纠正为待核对并关联该轮时间线。
        try:
            pending_reconciliations = store.latest_issue_reconciliations(
                list(queued_candidates.values())
            )
        except Exception as exc:  # noqa: BLE001 - 工作流旁路读取不能中断整个看板。
            _logger.warning("读取待核对工作流失败：%s", exc)
            unavailable.add("workflow_runs")
            pending_reconciliations = {}
        try:
            handoffs = store.pending_recovery_handoffs()
        except Exception as exc:  # noqa: BLE001 - 恢复账本读取失败时保留工作流证据。
            _logger.warning("读取人工恢复记录失败：%s", exc)
            unavailable.add("runner_recovery_runs")
            handoffs = set()
        for index, issue_key in queued_candidates.items():
            if issue_key in handoffs and issue_key not in pending_reconciliations:
                message = "自动恢复已暂停，需人工核对本地恢复报告和未确认的外部操作。"
                reconciled[index] = replace(
                    tasks[index],
                    status=RuntimeTaskStatus.BLOCKED,
                    status_reason=message,
                    blocking_reason=message,
                    waiting_reason="needs_reconciliation",
                )
                continue
            if issue_key not in pending_reconciliations:
                continue
            task = reconciled[index]
            run_id, created_at, _updated_at = pending_reconciliations[issue_key]
            reconciled[index] = replace(
                task,
                status=RuntimeTaskStatus.BLOCKED,
                waiting_reason="needs_reconciliation",
                status_reason=reason,
                blocking_reason=reason,
                invocation_run_id=f"workflow:{run_id}",
                started_at=created_at,
                finished_at=None,
                duration_seconds=None,
                phase=None,
                executor_role="last_claim" if task.executor_role else None,
            )
    return reconciled


def reconcile_newer_claim(
    task: RuntimeTask, claim_holder: object, *, reference_time: datetime
) -> RuntimeTask:
    """用仍有效的新认领替换已结束的旧运行窗口。

    Args:
        task: 已协调生命周期和运行账本的任务摘要。
        claim_holder: 监控读取的可信认领，含服务器更新时间与租约 TTL。
        reference_time: 本次摘要的 UTC 参考时间。

    Returns:
        新认领开启独立窗口；有效租约显示运行，缺失或过期时说明待同步原因。
    """
    # 本机工作流失败后，同机也可能已重新认领，租约应与刚补齐的结束时间比较。
    failed_workflow = task.status is RuntimeTaskStatus.FAILED and (
        task.invocation_run_id or ""
    ).startswith("workflow:")
    if (
        (task.status is not RuntimeTaskStatus.UNKNOWN and not failed_workflow)
        or task.sync_error
        or not {"agent/running", "agent/supervising"}.intersection(task.labels)
        or not isinstance(claim_holder, Mapping)
    ):
        return task
    claim_start = parse_runtime_timestamp(claim_holder.get("claim_started_at"))
    previous_finish = parse_runtime_timestamp(task.finished_at)
    lease_update = parse_runtime_timestamp(claim_holder.get("lease_updated_at"))
    lease_ttl = claim_holder.get("lease_ttl_seconds")
    if (
        claim_start is None
        or previous_finish is None
        or claim_start <= previous_finish
        or claim_start > reference_time
    ):
        return task
    lease_known = (
        lease_update is not None
        and lease_update <= reference_time
        and type(lease_ttl) is int
        and lease_ttl > 0
    )
    interrupted = lease_known and (reference_time - lease_update).total_seconds() >= 2 * lease_ttl
    has_valid_lease = (
        lease_known
        and classify_remote_lease(
            updated_at=lease_update,
            lease=ClaimLease(str(claim_holder.get("machine_id") or ""), lease_ttl, lease_update),
            now=reference_time,
        ).state
        == "live"
    )
    return replace(
        task,
        status=RuntimeTaskStatus.RUNNING if has_valid_lease else RuntimeTaskStatus.WAITING,
        status_reason=(
            "旧运行结束后已有新的有效认领，正在执行新一轮任务"
            if has_valid_lease
            else "认领租约已过期一个完整租期，恢复前将重新核对执行权和工作树"
            if interrupted
            else "已观察到新一轮认领，但租约缺失或已过期，等待认领状态同步"
        ),
        waiting_reason=None if has_valid_lease else "interrupted" if interrupted else "claim_sync",
        started_at=claim_start.isoformat(timespec="seconds"),
        finished_at=None,
        duration_seconds=(
            max(0.0, (reference_time - claim_start).total_seconds()) if has_valid_lease else None
        ),
        invocation_run_id=None,
        last_outcome=None,
        last_error_summary=None,
        agent=None,
        preset=None,
        model=None,
        attempt_number=None,
        failure_stage=None,
        failure_reason=None,
        failed_executors=(),
        executor_role="running" if has_valid_lease else None,
    )
