"""把已注册仓库的 Issue 运行观测组装成 Dashboard / 桌面小窗共用的任务摘要。

设计约束：

- **只读复用**：任务身份与标签来自监控快照（:mod:`monitor_snapshots`），运行终态
  来自运行账本（``IRunHistoryStore``），阶段 / preset / 模型来自 attempt 账本，
  PRD 关联来自生命周期账本（``IPrdLifecycleStore``），最近流水线节点与未收口调用
  执行器来自既有 invocation 账本。本模块不打开 GitHub、不读日志文件、不算改动树，
  也不新增数据库表。
- **改动树触达读数不在这里**：唯一来源仍是现有
  ``GET /api/v1/agent-runner/backlog/prds/{encoded_path}/progress`` 契约，摘要只带
  ``prd_path``，由展示侧按需取数，避免第二份检测实现漂移。
- **降级如实披露**：任一来源读取失败时把来源名写进 ``unavailable_sources``，
  不把读取失败折叠成「没有任务」，也不把未知状态折算成零。
"""

from __future__ import annotations

import logging
import re
import socket
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from backend.core.shared.interfaces.runner_console import (
    AttemptRecord,
    IInvocationEventStore,
    InvocationEventRecord,
    IPrdLifecycleStore,
    IRunHistoryStore,
    PrdLifecycleRunRecord,
    RunRecord,
)
from backend.core.shared.models.runtime_task import (
    RUNTIME_TASK_MAX_ROWS,
    RUNTIME_TASK_WINDOW_SECONDS,
    RuntimeTask,
    RuntimeTaskStatus,
    RuntimeTaskSummary,
)
from backend.core.use_cases.agent_invocation_tracing import (
    OUTCOME_UNCLOSED,
    InvocationTimelineRow,
    build_invocation_timeline,
    resolve_invocation_store,
)
from backend.core.use_cases.agent_runner_evidence_media import EvidenceMedia
from backend.core.use_cases.coordination_heartbeat import current_machine_id
from backend.core.use_cases.monitor_snapshots import MonitorSnapshotOverview, SnapshotOverviewResult
from backend.core.use_cases.runtime_failure_diagnosis import (
    diagnose_runtime_failure,
    lifecycle_stage_for_invocation_phase,
)
from backend.core.use_cases.runtime_history_identity import (
    can_attach_runtime_history,
    select_runtime_history,
)
from backend.core.use_cases.runtime_local_resume import reconcile_local_resumes
from backend.core.use_cases.runtime_task_observation import (
    SOURCE_PRD_LIFECYCLE,
    RuntimeObservationContext,
    parse_runtime_timestamp,
    reconcile_runtime_task,
    reconcile_workflow_checks,
    reconcile_newer_claim,
    resolve_blocking_reason,
)

_logger = logging.getLogger(__name__)

#: 监控标签到生命周期分桶的唯一映射表。
#:
#: ``agent/review`` 归入 waiting：它表示「等人来评审」，与 ``agent/ready`` 一样
#: 不需要 Agent 继续动作，值守者要做的是等待而不是介入。
_LABEL_STATUS_MAP: dict[str, RuntimeTaskStatus] = {
    "agent/running": RuntimeTaskStatus.RUNNING,
    "agent/supervising": RuntimeTaskStatus.RUNNING,
    "agent/ready": RuntimeTaskStatus.WAITING,
    "agent/waiting": RuntimeTaskStatus.WAITING,
    "agent/review": RuntimeTaskStatus.WAITING,
    "human/awaiting-review": RuntimeTaskStatus.WAITING,
    "agent/automated-review-passed": RuntimeTaskStatus.WAITING,
    "agent/blocked": RuntimeTaskStatus.BLOCKED,
    "agent/failed": RuntimeTaskStatus.FAILED,
}

#: 运行账本只能证明交付结果；历史失败不能证明 Issue 当前仍然阻塞。
_OUTCOME_STATUS_MAP: dict[str, RuntimeTaskStatus] = {
    "completed": RuntimeTaskStatus.COMPLETED,
    "closed": RuntimeTaskStatus.CLOSED,
    "failed": RuntimeTaskStatus.FAILED,
    "deferred": RuntimeTaskStatus.DEFERRED,
}

#: ``unavailable_sources`` 的取值：前端据此把对应面板标为不可用。
SOURCE_MONITOR_SNAPSHOT = "monitor_snapshot"
SOURCE_RUN_HISTORY = "run_history"
SOURCE_ATTEMPT_LEDGER = "attempt_ledger"
SOURCE_INVOCATION_LEDGER = "invocation_ledger"

#: 快照同步状态里，「整体还不可信」的取值。``partial`` 仍可用（缺的仓库单独披露）。
_UNTRUSTED_SYNC_STATUSES = frozenset({"pending_first_sync"})

#: 运行账本一次扫描的最大行数：窗口内正常量级远小于此，超出即属历史复盘（Stats 页面）。
_RUN_SCAN_LIMIT = 1000


#: 认领机器标签只在这些分桶显示：运行中表示「谁在做」，失败 / 阻塞表示「最近谁做过」。
_EXECUTOR_VISIBLE_STATUSES = frozenset(
    {RuntimeTaskStatus.RUNNING, RuntimeTaskStatus.FAILED, RuntimeTaskStatus.BLOCKED}
)


@dataclass(frozen=True)
class LocalMachineIdentity:
    """判断认领是否来自本机所需的本机身份。

    Attributes:
        machine_id: 本机稳定机器编号；读不到时为 ``None``。
        host: 本机主机名，仅用于没有机器编号的旧版认领。
    """

    machine_id: str | None
    host: str


def _current_local_identity() -> LocalMachineIdentity:
    """读取本机机器编号与主机名；编号读取失败时如实返回 ``None``。"""
    try:
        machine_id = current_machine_id()
    except Exception as exc:  # noqa: BLE001 - 身份读不到只影响本机判断，不能让看板 500。
        _logger.warning("Runtime summary failed to read local machine id: %s", exc)
        machine_id = None
    return LocalMachineIdentity(machine_id=machine_id, host=socket.gethostname())


def _executor_fields(
    issue_entry: Mapping[str, Any],
    status: RuntimeTaskStatus,
    local_identity: Callable[[], LocalMachineIdentity],
) -> dict[str, Any]:
    """由快照里的认领持有者算出执行机器字段。

    判断规则与 ``is_local_claim`` 一致：有机器编号按编号比较，旧版认领回退主机名；
    区别是本机编号不可用时返回 ``None``（显示为未知），不默认判成远端或本机。
    """
    claim_holder = issue_entry.get("claim_holder")
    if status not in _EXECUTOR_VISIBLE_STATUSES or not isinstance(claim_holder, Mapping):
        return {}
    claim_host = claim_holder.get("host")
    if not isinstance(claim_host, str) or not claim_host:
        return {}
    identity = local_identity()
    claim_machine_id = claim_holder.get("machine_id")
    if isinstance(claim_machine_id, str) and claim_machine_id:
        executor_basis = "machine_id"
        executor_is_local = (
            claim_machine_id == identity.machine_id if identity.machine_id is not None else None
        )
    else:
        executor_basis = "hostname"
        executor_is_local = claim_host == identity.host
    return {
        "executor_host": claim_host,
        "executor_is_local": executor_is_local,
        "executor_basis": executor_basis,
        "executor_role": "running" if status is RuntimeTaskStatus.RUNNING else "last_claim",
    }


def _claim_started_at(issue_entry: Mapping[str, Any]) -> datetime | None:
    """返回快照认领持有者记录的认领开始时间。"""
    claim_holder = issue_entry.get("claim_holder")
    if not isinstance(claim_holder, Mapping):
        return None
    raw_started_at = claim_holder.get("claim_started_at")
    return parse_runtime_timestamp(raw_started_at) if isinstance(raw_started_at, str) else None


def _without_superseded_local_run(
    task: RuntimeTask, claim_started_at: datetime | None
) -> RuntimeTask:
    """其他机器的认领晚于本机最近运行时，清空本机运行字段。

    这些字段来自本机账本，属于更早的一轮；继续显示会把本机旧结果冒充成
    其他机器当前的进度。任一时间缺失时无法比较，保持原样。
    """
    local_started_at = parse_runtime_timestamp(task.started_at)
    if (
        task.executor_is_local is not False
        or claim_started_at is None
        or local_started_at is None
        or local_started_at >= claim_started_at
    ):
        return task
    return replace(
        task,
        local_run_superseded=True,
        invocation_run_id=None,
        agent=None,
        preset=None,
        model=None,
        attempt_number=None,
        started_at=None,
        finished_at=None,
        duration_seconds=None,
        last_outcome=None,
        last_error_summary=None,
        failure_stage=None,
        failure_reason=None,
        failed_executors=(),
        unclosed_invocation_executor=None,
        unclosed_invocation_model=None,
        pipeline_stage=None,
    )


def _is_before_runtime_window(started_at: str | None, window_start: datetime) -> bool:
    """判断账本记录是否早于运行看板的有效时间窗口。"""
    parsed_started_at = parse_runtime_timestamp(started_at)
    return parsed_started_at is not None and parsed_started_at < window_start


def status_for_labels(labels: Sequence[str]) -> RuntimeTaskStatus | None:
    """按监控标签推断生命周期分桶；没有已知状态标签时返回 ``None``。

    同时命中多个标签时取「最需要盯」的那个，避免一个 Issue 在标签切换窗口内
    被显示成较宽松的状态。
    """
    matched: RuntimeTaskStatus | None = None
    for label in labels:
        candidate = _LABEL_STATUS_MAP.get(label)
        if candidate is None:
            continue
        if matched is None or candidate.display_order < matched.display_order:
            matched = candidate
    return matched


def _overview_issues(overview_payload: Mapping[str, Any]) -> list[dict[str, Any]]:
    """从 per-repo overview payload 里取出可渲染的 Issue 条目列表。

    除队列标签扫到的 Issue 外，还把近期运行账本出现、但已关闭或移出队列的
    Issue（``tracked_issues``）一并纳入：它们的当前状态只能由监控快照补，
    否则运行看板只能显示「状态未知」。同号条目以队列结果为准。
    """
    entries: list[dict[str, Any]] = []
    seen_numbers: set[int] = set()
    for key in ("issues", "tracked_issues"):
        raw_entries = overview_payload.get(key)
        if not isinstance(raw_entries, list):
            continue
        for entry in raw_entries:
            if not isinstance(entry, dict):
                continue
            number = entry.get("number")
            if isinstance(number, int):
                if number in seen_numbers:
                    continue
                seen_numbers.add(number)
            entries.append(entry)
    return entries


def _has_runtime_evidence(
    issue_entry: Mapping[str, Any],
    *,
    run_record: RunRecord | None,
    lifecycle_run: PrdLifecycleRunRecord | None,
) -> bool:
    """判断 ``tracked_issues`` 条目是否有进入值守看板的执行证据。

    本地单 Issue 刷新会把未入队 Issue 写进 ``tracked_issues``；若直接展示，
    刚建好的 backlog Issue 会以「状态未知」占用活动任务列表。因此它必须命中
    生命周期标签、运行 / 生命周期记录、PR、认领、异常、失败摘要或执行工作区之一。
    """
    labels = issue_entry.get("labels")
    if isinstance(labels, (list, tuple)) and any(
        isinstance(label, str) and label in _LABEL_STATUS_MAP for label in labels
    ):
        return True
    worktree = issue_entry.get("worktree")
    return bool(
        run_record
        or lifecycle_run
        or issue_entry.get("pr")
        or issue_entry.get("claim_holder")
        or issue_entry.get("anomaly_types")
        or issue_entry.get("latest_failure_summary")
        or (isinstance(worktree, Mapping) and worktree.get("exists") is True)
    )


def _latest_run_by_issue(runs: Sequence[RunRecord]) -> dict[tuple[str, int], RunRecord]:
    """按 ``repo_id + issue_number`` 保留最近一次运行（``started_at`` 最晚）。"""
    latest: dict[tuple[str, int], RunRecord] = {}
    for run in runs:
        key = (run.repo_id, run.issue_number)
        current = latest.get(key)
        if current is None or run.started_at >= current.started_at:
            latest[key] = run
    return latest


def _latest_prd_path_by_issue(
    lifecycle_runs: Sequence[PrdLifecycleRunRecord],
) -> dict[tuple[str, int], str]:
    """按 ``repo_id + issue_number`` 取最近一次生命周期 run 的 PRD 路径。"""
    latest: dict[tuple[str, int], tuple[str, str]] = {}
    for lifecycle_run in lifecycle_runs:
        if lifecycle_run.issue_number is None or not lifecycle_run.prd_path:
            continue
        key = (lifecycle_run.repo_id, lifecycle_run.issue_number)
        current = latest.get(key)
        if current is None or lifecycle_run.started_at >= current[0]:
            latest[key] = (lifecycle_run.started_at, lifecycle_run.prd_path)
    return {key: value[1] for key, value in latest.items()}


def _latest_lifecycle_by_issue(
    lifecycle_runs: Sequence[PrdLifecycleRunRecord],
) -> dict[tuple[str, int], PrdLifecycleRunRecord]:
    """按 ``repo_id + issue_number`` 保留最近一次生命周期 run。"""
    latest: dict[tuple[str, int], PrdLifecycleRunRecord] = {}
    for lifecycle_run in lifecycle_runs:
        if lifecycle_run.issue_number is None:
            continue
        key = (lifecycle_run.repo_id, lifecycle_run.issue_number)
        current = latest.get(key)
        if current is None or lifecycle_run.started_at >= current.started_at:
            latest[key] = lifecycle_run
    return latest


def _timeline_phase(issue_entry: Mapping[str, Any]) -> str | None:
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


def _latest_timeline_action(issue_entry: Mapping[str, Any]) -> str | None:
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


def _snapshot_task(
    *,
    repo_snapshot: MonitorSnapshotOverview,
    repo_display_name: str,
    issue_entry: Mapping[str, Any],
    run_record: RunRecord | None,
    prd_path: str | None,
    local_identity: Callable[[], LocalMachineIdentity],
) -> RuntimeTask | None:
    """由监控快照条目 + 运行账本回落组装一条任务摘要。"""
    repo_id = repo_snapshot.repo_id
    snapshot_scanned_at = repo_snapshot.scanned_at
    raw_sync_failure = repo_snapshot.overview.get("sync_failure")
    sync_error = (
        str(raw_sync_failure.get("reason") or "") if isinstance(raw_sync_failure, Mapping) else None
    )
    issue_number = issue_entry.get("number")
    if not isinstance(issue_number, int):
        return None
    labels = tuple(label for label in (issue_entry.get("labels") or ()) if isinstance(label, str))
    snapshot_pr = issue_entry.get("pr")
    pr = snapshot_pr if isinstance(snapshot_pr, Mapping) else {}
    pr_url = pr.get("url")
    pr_number = pr.get("number")
    head_sha = pr.get("head_sha")
    pr_is_draft = pr.get("is_draft")
    raw_anomaly_types = issue_entry.get("anomaly_types")
    anomaly_types = (
        tuple(
            anomaly_type
            for anomaly_type in raw_anomaly_types
            if isinstance(anomaly_type, str)
            and (anomaly_type != "label_pr_mismatch" or pr_is_draft is False)
        )
        if isinstance(raw_anomaly_types, (list, tuple))
        else ()
    )
    pr_label_warning = None
    if "label_pr_mismatch" in anomaly_types:
        for anomaly_entry in issue_entry.get("anomalies") or ():
            if (
                isinstance(anomaly_entry, Mapping)
                and anomaly_entry.get("type") == "label_pr_mismatch"
            ):
                warning_message = anomaly_entry.get("message")
                if isinstance(warning_message, str) and warning_message:
                    pr_label_warning = warning_message
                    break
    issue_is_closed = str(issue_entry.get("state") or "").lower() == "closed"
    if issue_is_closed:
        status = RuntimeTaskStatus.CLOSED
        status_reason = "GitHub Issue 已关闭；关闭原因未记录"
    else:
        status = status_for_labels(labels)
        status_labels = tuple(
            label
            for label in labels
            if status is not None and _LABEL_STATUS_MAP.get(label) is status
        )
        status_reason = f"当前监控标签：{'、'.join(status_labels)}" if status_labels else None
        if status is None:
            if run_record is not None and run_record.outcome in _OUTCOME_STATUS_MAP:
                status = _OUTCOME_STATUS_MAP[run_record.outcome]
                status_reason = f"运行账本终态：{run_record.outcome}"
            else:
                status = RuntimeTaskStatus.UNKNOWN
                status_reason = "监控快照没有可判定的生命周期标签"

    blocking_reason = (
        resolve_blocking_reason(issue_entry, run_record)
        if status is RuntimeTaskStatus.BLOCKED
        else None
    )

    if (
        status is RuntimeTaskStatus.BLOCKED
        and _latest_timeline_action(issue_entry) == "request_human_input"
    ):
        status_reason = "需要人工介入"
    waiting_reason = None
    if status is RuntimeTaskStatus.WAITING:
        latest_action = _latest_timeline_action(issue_entry)
        if "agent/waiting" in labels:
            waiting_reason = "dependency"
            status_reason = "等待上游依赖满足后由 Runner 重新评估"
        elif "agent/ready" in labels:
            waiting_reason = "queued"
        elif latest_action in {"ci_recheck", "ci_recheck_started"}:
            waiting_reason = "ci_recheck"
            status_reason = "CI 已通过，等待监督复核"
        elif latest_action == "wait_for_checks":
            waiting_reason = "ci"
        elif "human/awaiting-review" in labels or latest_action == "approve_for_human_review":
            waiting_reason = "human_review"
        else:
            waiting_reason = "recheck"

    snapshot_time = parse_runtime_timestamp(snapshot_scanned_at)
    run_finished_at = parse_runtime_timestamp(run_record.finished_at) if run_record else None
    run_record_is_unobserved = bool(
        run_record
        and run_record.outcome == "deferred"
        and (snapshot_time is None or run_finished_at is None or snapshot_time <= run_finished_at)
    )
    if run_record_is_unobserved:
        sync_error = run_record.error_summary or "GitHub API 暂时不可用，任务将在后续轮询重试。"

    last_observed_status = status
    if sync_error:
        if not issue_is_closed and run_record_is_unobserved:
            status = RuntimeTaskStatus.DEFERRED
            status_reason = "GitHub 状态读取暂缓，恢复后会自动重试。"
        elif status_reason:
            status_reason = f"{status_reason}；当前同步失败，状态可能已过期。"
        else:
            status_reason = "当前同步失败，任务状态可能已过期。"

    last_error_summary = run_record.error_summary if run_record else None
    if not last_error_summary and status is RuntimeTaskStatus.FAILED:
        # 在其他机器上失败的 Issue 本机没有运行账本，失败原因只在 Issue 评论里。
        remote_failure_summary = issue_entry.get("latest_failure_summary")
        if isinstance(remote_failure_summary, str) and remote_failure_summary:
            last_error_summary = remote_failure_summary

    timeline = issue_entry.get("timeline")
    implementation_head = None
    if isinstance(timeline, list):
        for entry in reversed(timeline):
            if isinstance(entry, dict) and entry.get("phase") == "implementation_complete":
                revision = entry.get("head_sha")
                if isinstance(revision, str) and re.fullmatch("[a-f0-9]{7,64}", revision):
                    implementation_head = revision
                break
    used, limit = issue_entry.get("repair_used"), issue_entry.get("repair_limit")
    if (
        status is RuntimeTaskStatus.BLOCKED
        and type(used) is int
        and type(limit) is int
        and used >= limit > 0
        and _timeline_phase(issue_entry) in {"post_pr_supervisor", "post_pr_rework_requested"}
    ):
        blocking_reason = f"监督修复额度已用完（{used}/{limit}）。" + (
            blocking_reason or "请人工核对当前 PR 和失败检查，决定是否继续修复。"
        )
    title = issue_entry.get("title")
    url = issue_entry.get("url")
    return RuntimeTask(
        implementation_head=implementation_head,
        repo_id=repo_id,
        issue_number=issue_number,
        repo_display_name=repo_display_name,
        issue_title=title if isinstance(title, str) and title else None,
        issue_url=url if isinstance(url, str) and url else None,
        pr_url=pr_url if isinstance(pr_url, str) and pr_url else None,
        pr_number=pr_number if isinstance(pr_number, int) else None,
        head_sha=head_sha if isinstance(head_sha, str) else None,
        pr_is_draft=pr_is_draft if isinstance(pr_is_draft, bool) else None,
        pr_label_warning=pr_label_warning,
        status=status,
        status_reason=status_reason,
        blocking_reason=blocking_reason,
        sync_error=sync_error,
        last_observed_status=(
            last_observed_status
            if sync_error and last_observed_status is not RuntimeTaskStatus.UNKNOWN
            else None
        ),
        last_observed_at=snapshot_scanned_at,
        dependency_issues=tuple(
            number
            for number in issue_entry.get("dependency_issues", ())
            if isinstance(number, int) and not isinstance(number, bool) and number > 0
        ),
        dependency_sequence=issue_entry.get("dependency_sequence")
        if issue_entry.get("dependency_sequence") in ("via-main", "stack")
        else None,
        waiting_reason=waiting_reason,
        phase=_timeline_phase(issue_entry),
        agent=run_record.agent if run_record else None,
        invocation_run_id=run_record.invocation_run_id if run_record else None,
        started_at=run_record.started_at if run_record else None,
        finished_at=run_record.finished_at if run_record else None,
        duration_seconds=run_record.duration_seconds if run_record else None,
        last_outcome=run_record.outcome if run_record else None,
        last_error_summary=last_error_summary,
        prd_path=prd_path,
        published_prd_url=issue_entry.get("published_prd_url"),
        labels=labels,
        label_colors=issue_entry.get("label_colors") or {},
        anomaly_types=anomaly_types,
        **_executor_fields(issue_entry, status, local_identity),
    )


def _run_record_task(run_record: RunRecord, prd_path: str | None) -> RuntimeTask:
    """快照里没有、但运行账本里有的 Issue：状态取账本终态，其余字段保持未知。"""
    status = _OUTCOME_STATUS_MAP.get(run_record.outcome, RuntimeTaskStatus.UNKNOWN)
    return RuntimeTask(
        repo_id=run_record.repo_id,
        issue_number=run_record.issue_number,
        repo_display_name=None,
        issue_title=run_record.issue_title,
        issue_url=run_record.issue_url,
        status=status,
        status_reason=(
            "GitHub API 暂不可用，任务已暂缓并等待自动重试。"
            if status is RuntimeTaskStatus.DEFERRED
            else f"运行账本终态：{run_record.outcome}"
            if status is not RuntimeTaskStatus.UNKNOWN
            else f"缺少当前 Issue 状态；上次运行结果：{run_record.outcome}"
        ),
        sync_error=(run_record.error_summary if run_record.outcome == "deferred" else None),
        agent=run_record.agent,
        invocation_run_id=run_record.invocation_run_id,
        started_at=run_record.started_at,
        finished_at=run_record.finished_at,
        duration_seconds=run_record.duration_seconds,
        last_outcome=run_record.outcome,
        last_error_summary=run_record.error_summary,
        prd_path=prd_path,
    )


def _attempt_record_task(
    lifecycle_run: PrdLifecycleRunRecord, attempt: AttemptRecord | None
) -> RuntimeTask:
    """生命周期账本里仍在进行、但运行账本尚未收口的任务。

    运行记录在 run 结束才写入，未收口的 lifecycle run 可补充进行中的记录；
    账本未收口本身不证明进程存活。
    """
    return RuntimeTask(
        repo_id=lifecycle_run.repo_id,
        issue_number=int(lifecycle_run.issue_number or 0),
        status=RuntimeTaskStatus.UNKNOWN,
        status_reason="缺少 GitHub Issue 当前状态，生命周期账本尚未收口",
        phase=attempt.failure_phase if attempt else None,
        agent=attempt.agent if attempt else None,
        preset=attempt.preset if attempt else None,
        model=attempt.model if attempt else None,
        attempt_number=attempt.attempt_number if attempt else None,
        started_at=(attempt.started_at if attempt else lifecycle_run.started_at),
        prd_path=lifecycle_run.prd_path,
    )


def _enrich_from_attempt(
    task: RuntimeTask,
    *,
    run_history_store: IRunHistoryStore,
    unavailable_sources: set[str],
    reference_time: datetime,
) -> RuntimeTask:
    """用最新 attempt 记录补齐阶段 / preset / 模型，并为运行中的任务推算耗时。

    耗时只由「attempt 开始时间 → 参考时间」得到，不从日志字节数或运行时长
    伪造任何百分比。
    """
    try:
        attempts = run_history_store.list_issue_attempts(
            repo_id=task.repo_id, issue_number=task.issue_number, limit=1
        )
    except Exception as exc:  # noqa: BLE001 - attempt 账本读失败只降级该字段。
        _logger.warning(
            "Runtime summary failed to read attempt ledger for %s#%d: %s",
            task.repo_id,
            task.issue_number,
            exc,
        )
        unavailable_sources.add(SOURCE_ATTEMPT_LEDGER)
        return task
    if not attempts:
        return task
    latest_attempt = attempts[-1]
    attempt_start = parse_runtime_timestamp(latest_attempt.started_at)
    run_start = parse_runtime_timestamp(task.started_at)
    run_finish = parse_runtime_timestamp(task.finished_at)
    # 不把别轮 attempt 的阶段与模型拼到本轮运行上。
    if (
        attempt_start is None
        or (run_start and attempt_start < run_start)
        or (run_finish and attempt_start > run_finish)
    ):
        return task
    started_at = task.started_at or latest_attempt.started_at
    duration_seconds = task.duration_seconds
    if task.status is RuntimeTaskStatus.RUNNING and not task.finished_at:
        parsed_start = parse_runtime_timestamp(started_at)
        if parsed_start is not None:
            duration_seconds = max(0.0, (reference_time - parsed_start).total_seconds())
    return replace(
        task,
        phase=latest_attempt.failure_phase or task.phase,
        agent=task.agent or latest_attempt.agent,
        preset=latest_attempt.preset,
        model=latest_attempt.model,
        attempt_number=latest_attempt.attempt_number,
        started_at=started_at,
        duration_seconds=duration_seconds,
    )


def _latest_mapped_pipeline_stage(rows: Sequence[InvocationTimelineRow]) -> str | None:
    """从最近一次调用向前找第一个能映射到流水线节点的阶段。

    内容生成等非流水线调用可能排在本轮最后一条；它们不应清空本轮此前已经
    记录的实现、修复等阶段，因此这里只跳过不可映射的调用，而不是取最后一行。

    Args:
        rows: 本轮运行窗口内的调用时间线，按开始顺序排列。

    Returns:
        最近一个可映射的流水线节点键；本轮没有任何可映射调用时为 ``None``。
    """
    for row in reversed(rows):
        stage = lifecycle_stage_for_invocation_phase(row.phase)
        if stage is not None:
            return stage
    return None


def _enrich_from_latest_invocation(
    task: RuntimeTask,
    *,
    invocation_store: IInvocationEventStore | None,
    unavailable_sources: set[str],
) -> RuntimeTask:
    """从最近调用补出六阶段节点；未收口调用只补执行器信息，不推测进程存活。"""
    if not task.started_at:
        return task
    session_started_at = parse_runtime_timestamp(task.started_at)
    if session_started_at is None:
        return task
    if invocation_store is None:
        unavailable_sources.add(SOURCE_INVOCATION_LEDGER)
        return task

    try:
        if task.invocation_run_id is not None:
            invocation_events = invocation_store.list_invocation_events(
                run_id=task.invocation_run_id
            )
        else:
            invocation_events = invocation_store.list_issue_invocation_events(
                repo_id=task.repo_id,
                issue_number=task.issue_number,
            )
    except Exception as exc:  # noqa: BLE001 - 调用账本读失败只降级阶段与执行器字段。
        _logger.warning(
            "Runtime summary failed to read invocation ledger for %s#%d: %s",
            task.repo_id,
            task.issue_number,
            exc,
        )
        unavailable_sources.add(SOURCE_INVOCATION_LEDGER)
        return task

    session_finished_at = parse_runtime_timestamp(task.finished_at)
    session_events: list[InvocationEventRecord] = []
    for event in invocation_events:
        if (event.repo_id, event.issue_number) != (task.repo_id, task.issue_number):
            continue
        if task.invocation_run_id is not None:
            session_events.append(event)
            continue
        event_time = parse_runtime_timestamp(event.occurred_at)
        if event_time is None or event_time < session_started_at:
            continue
        if session_finished_at is not None and event_time > session_finished_at:
            continue
        session_events.append(event)
    invocation_rows = build_invocation_timeline(session_events)
    latest_invocation = invocation_rows[-1] if invocation_rows else None
    if latest_invocation is None:
        return task

    task_updates: dict[str, str | None] = {
        "pipeline_stage": _latest_mapped_pipeline_stage(invocation_rows)
    }
    if task.status is RuntimeTaskStatus.RUNNING and latest_invocation.outcome == OUTCOME_UNCLOSED:
        task_updates.update(
            unclosed_invocation_executor=latest_invocation.executor,
            unclosed_invocation_model=latest_invocation.requested_model,
        )
    return replace(task, **task_updates)


def _enrich_from_failed_invocation(
    task: RuntimeTask,
    *,
    invocation_store: IInvocationEventStore | None,
    unavailable_sources: set[str],
) -> RuntimeTask:
    """把失败调用账本压缩成失败阶段、执行器与可操作原因。"""
    if (
        task.status is not RuntimeTaskStatus.FAILED
        or task.last_outcome != "failed"
        or not task.started_at
        or not task.finished_at
    ):
        return task
    if invocation_store is None:
        unavailable_sources.add(SOURCE_INVOCATION_LEDGER)
        return task
    try:
        events = invocation_store.list_issue_invocation_events(
            repo_id=task.repo_id,
            issue_number=task.issue_number,
        )
    except Exception as exc:  # noqa: BLE001 - 调用账本失败只降级失败阶段说明。
        _logger.warning(
            "Runtime summary failed to read failed invocation ledger for %s#%d: %s",
            task.repo_id,
            task.issue_number,
            exc,
        )
        unavailable_sources.add(SOURCE_INVOCATION_LEDGER)
        return task
    diagnosis = diagnose_runtime_failure(
        started_at=task.started_at,
        finished_at=task.finished_at,
        outcome=task.last_outcome,
        error_summary=task.last_error_summary,
        run_agent=task.agent,
        invocation_events=events,
    )
    if diagnosis is None:
        return task
    return replace(
        task,
        pipeline_stage=diagnosis.stage,
        failure_stage=diagnosis.stage,
        failure_reason=diagnosis.reason,
        failed_executors=diagnosis.failed_executors,
    )


def _task_sort_key(task: RuntimeTask) -> tuple[int, float, str, int]:
    """看板排序键：状态优先级 → 开始时间倒序 → 仓库 → Issue 编号。"""
    parsed_start = parse_runtime_timestamp(task.started_at)
    # 越新的运行越靠前；无时间戳的任务排在同状态末尾。
    recency = -parsed_start.timestamp() if parsed_start else float("inf")
    return (task.status.display_order, recency, task.repo_id, task.issue_number)


def _with_evidence_flags(task: RuntimeTask, media: EvidenceMedia | None) -> RuntimeTask:
    """把本地或证据分支上的证据解析结果投影成任务行标记。

    Args:
        task: 原始任务行。
        media: 该任务解析到的证据；没有证据时为 None。

    Returns:
        RuntimeTask: 带证据可用性标记的任务行。
    """
    return replace(
        task,
        evidence_video_available=bool(media and media.video_path is not None),
        evidence_page_available=bool(media and (media.page_path is not None or media.page_ref)),
    )


def build_runtime_task_summary(
    *,
    snapshot_overview: SnapshotOverviewResult,
    run_history_store: IRunHistoryStore | None,
    prd_lifecycle_store: IPrdLifecycleStore | None,
    enabled_repo_ids: Sequence[str],
    now: datetime | None = None,
    max_rows: int = RUNTIME_TASK_MAX_ROWS,
    evidence_media: Callable[[RuntimeTask], EvidenceMedia | None] | None = None,
    local_identity: LocalMachineIdentity | None = None,
    repository_paths: Mapping[str, Path] | None = None,
) -> RuntimeTaskSummary:
    """组装运行态任务摘要。

    Args:
        repository_paths: 注册仓库路径，用于核对本机续跑工作树锁。
        snapshot_overview: 按当前 registry 过滤后的监控快照读路径结果。
        run_history_store: 运行、尝试与调用账本，缺失时披露来源不可用。
        prd_lifecycle_store: PRD 生命周期账本，缺失时披露来源不可用。
        enabled_repo_ids: 仅逐仓读取已注册且启用的仓库，隔离已注销仓库的历史。
        now: 计算时间窗和耗时的参考时间。
        max_rows: 摘要行数上限，超出时置 truncated。
        evidence_media: 本机证据入口查询，缺失时隐藏入口。
        local_identity: 区分本机和远端认领的机器编号与主机名。

    Returns:
        任务摘要及不可用来源。改动树仍通过 PRD progress 接口查询。
    """
    reference_time = (now or datetime.now(UTC)).astimezone(UTC)
    # 只有遇到带认领的条目才读取本机身份，避免无认领时也去碰机器身份文件。
    resolved_identities: list[LocalMachineIdentity] = [local_identity] if local_identity else []

    def effective_identity() -> LocalMachineIdentity:
        if not resolved_identities:
            resolved_identities.append(_current_local_identity())
        return resolved_identities[0]

    unavailable_sources: set[str] = set()
    allowed_repo_ids = set(enabled_repo_ids)

    runs: list[RunRecord] = []
    if run_history_store is None:
        unavailable_sources.add(SOURCE_RUN_HISTORY)
    else:
        try:
            for repo_id in allowed_repo_ids:
                runs.extend(
                    run_history_store.list_recent_runs(repo_id=repo_id, limit=_RUN_SCAN_LIMIT)
                )
        except Exception as exc:  # noqa: BLE001 - 单个来源读失败不得让整个摘要 500。
            _logger.warning("Runtime summary failed to read run history: %s", exc)
            unavailable_sources.add(SOURCE_RUN_HISTORY)
            runs = []

    lifecycle_runs: list[PrdLifecycleRunRecord] = []
    if prd_lifecycle_store is None:
        unavailable_sources.add(SOURCE_PRD_LIFECYCLE)
    else:
        try:
            lifecycle_runs = [
                run
                for run in prd_lifecycle_store.list_lifecycle_runs()
                if run.repo_id in allowed_repo_ids
            ]
        except Exception as exc:  # noqa: BLE001 - 旧库缺表时降级披露而非报错。
            _logger.warning("Runtime summary failed to read PRD lifecycle ledger: %s", exc)
            unavailable_sources.add(SOURCE_PRD_LIFECYCLE)

    if snapshot_overview.sync_status in _UNTRUSTED_SYNC_STATUSES:
        unavailable_sources.add(SOURCE_MONITOR_SNAPSHOT)

    current_issue_urls = {
        (repo_snapshot.repo_id, issue_entry["number"]): issue_entry["url"]
        for repo_snapshot in snapshot_overview.repositories
        for issue_entry in _overview_issues(repo_snapshot.overview)
        if isinstance(issue_entry.get("number"), int) and isinstance(issue_entry.get("url"), str)
    }
    matched_history = select_runtime_history(
        current_issue_urls=current_issue_urls,
        runs=runs,
        lifecycle_runs=lifecycle_runs,
        lifecycle_store=prd_lifecycle_store,
    )
    if matched_history.lifecycle_unavailable:
        unavailable_sources.add(SOURCE_PRD_LIFECYCLE)
    runs_by_issue = _latest_run_by_issue(matched_history.runs)
    prd_path_by_issue = _latest_prd_path_by_issue(matched_history.lifecycle_runs)
    lifecycle_by_issue = _latest_lifecycle_by_issue(matched_history.lifecycle_runs)
    window_start = reference_time - timedelta(seconds=RUNTIME_TASK_WINDOW_SECONDS)

    tasks: list[RuntimeTask] = []
    seen_keys: set[tuple[str, int]] = set()
    closed_with_merged_pr: set[tuple[str, int]] = set()
    latest_actions_by_issue: dict[tuple[str, int], str | None] = {}
    claim_holders_by_issue: dict[tuple[str, int], object] = {}
    claim_started_at_by_issue: dict[tuple[str, int], datetime | None] = {}

    for repo_snapshot in snapshot_overview.repositories:
        display_name = str(repo_snapshot.overview.get("display_name") or repo_snapshot.repo_id)
        queue_issue_numbers = {
            entry.get("number")
            for entry in repo_snapshot.overview.get("issues") or ()
            if isinstance(entry, Mapping) and isinstance(entry.get("number"), int)
        }
        for issue_entry in _overview_issues(repo_snapshot.overview):
            issue_number = issue_entry.get("number")
            if not isinstance(issue_number, int):
                continue
            key = (repo_snapshot.repo_id, issue_number)
            run_record = runs_by_issue.get(key)
            lifecycle_run = lifecycle_by_issue.get(key)
            if issue_number not in queue_issue_numbers and not _has_runtime_evidence(
                issue_entry, run_record=run_record, lifecycle_run=lifecycle_run
            ):
                continue
            task = _snapshot_task(
                repo_snapshot=repo_snapshot,
                repo_display_name=display_name,
                issue_entry=issue_entry,
                run_record=run_record,
                prd_path=prd_path_by_issue.get(key),
                local_identity=effective_identity,
            )
            if task is None:
                continue
            seen_keys.add(key)
            pr_snapshot = issue_entry.get("pr")
            if (
                task.status is RuntimeTaskStatus.CLOSED
                and isinstance(pr_snapshot, Mapping)
                and pr_snapshot.get("merged") is True
            ):
                closed_with_merged_pr.add(key)
            latest_actions_by_issue[key] = _latest_timeline_action(issue_entry)
            claim_holders_by_issue[key] = issue_entry.get("claim_holder")
            claim_started_at_by_issue[key] = _claim_started_at(issue_entry)
            tasks.append(task)

    for key, run_record in runs_by_issue.items():
        # 快照里没有、运行账本里有的 Issue：快照过期或已脱离监控标签，
        # 仍列出最近七天的记录并把身份交给账本，未知字段保持未知。
        if key in seen_keys:
            continue
        if _is_before_runtime_window(run_record.started_at, window_start):
            continue
        seen_keys.add(key)
        tasks.append(_run_record_task(run_record, prd_path_by_issue.get(key)))

    for key, lifecycle_run in lifecycle_by_issue.items():
        # 未收口的近期 lifecycle run 可补充运行账本缺少的任务；旧记录不能永久冒充运行中。
        if key in seen_keys or lifecycle_run.finished_at:
            continue
        if _is_before_runtime_window(lifecycle_run.started_at, window_start):
            continue
        seen_keys.add(key)
        tasks.append(_attempt_record_task(lifecycle_run, None))

    observation_context = RuntimeObservationContext(
        lifecycle_store=prd_lifecycle_store,
        observed_issue_keys=latest_actions_by_issue.keys(),
        reference_time=reference_time,
        unavailable_sources=unavailable_sources,
    )
    tasks = [
        reconcile_runtime_task(
            task,
            lifecycle_by_issue.get((task.repo_id, task.issue_number)),
            context=observation_context,
            latest_supervisor_action=latest_actions_by_issue.get((task.repo_id, task.issue_number)),
        )
        for task in tasks
    ]

    tasks = [
        replace(
            task,
            status=RuntimeTaskStatus.COMPLETED,
            status_reason=(
                "GitHub Issue 已关闭，关联 PR 已合并"
                + (
                    "；执行记录未收口"
                    if lifecycle_by_issue.get(key) and not lifecycle_by_issue[key].finished_at
                    else ""
                )
                + ("；当前同步失败，状态可能已过期" if task.sync_error else "")
            ),
        )
        if (key := (task.repo_id, task.issue_number)) in closed_with_merged_pr
        else task
        for task in tasks
    ]

    if run_history_store is not None:
        tasks = [
            _enrich_from_attempt(
                task,
                run_history_store=run_history_store,
                unavailable_sources=unavailable_sources,
                reference_time=reference_time,
            )
            if can_attach_runtime_history(task, matched_history.conflicting_keys)
            else task
            for task in tasks
        ]

    # 账本只记 repo_id，展示名来自快照：补齐后前端不必再猜是哪个仓库。
    display_names = {
        entry.repo_id: str(entry.overview.get("display_name") or entry.repo_id)
        for entry in snapshot_overview.repositories
    }
    tasks = [
        replace(task, repo_display_name=display_names[task.repo_id])
        if task.repo_display_name is None and task.repo_id in display_names
        else task
        for task in tasks
    ]

    if evidence_media is not None:
        tasks = [
            _with_evidence_flags(
                task,
                evidence_media(task)
                if can_attach_runtime_history(task, matched_history.conflicting_keys)
                else None,
            )
            for task in tasks
        ]

    tasks = reconcile_workflow_checks(tasks, run_history_store, unavailable_sources)
    tasks = [
        reconcile_newer_claim(
            task,
            claim_holders_by_issue.get((task.repo_id, task.issue_number)),
            reference_time=reference_time,
        )
        for task in tasks
    ]
    tasks = reconcile_local_resumes(tasks, run_history_store, repository_paths, observation_context)
    tasks.sort(key=_task_sort_key)
    truncated = len(tasks) > max_rows
    visible_tasks = tuple(tasks[:max_rows])
    invocation_store = resolve_invocation_store(run_history_store)
    visible_tasks = tuple(
        _enrich_from_failed_invocation(
            _enrich_from_latest_invocation(
                task,
                invocation_store=invocation_store,
                unavailable_sources=unavailable_sources,
            ),
            invocation_store=invocation_store,
            unavailable_sources=unavailable_sources,
        )
        for task in visible_tasks
    )
    # 必须在所有本机账本补齐之后执行，否则被清空的字段会被后续补齐重新填回。
    visible_tasks = tuple(
        _without_superseded_local_run(
            task, claim_started_at_by_issue.get((task.repo_id, task.issue_number))
        )
        for task in visible_tasks
    )

    status_counts = {status.value: 0 for status in RuntimeTaskStatus}
    for task in visible_tasks:
        status_counts[task.status.value] += 1

    return RuntimeTaskSummary(
        generated_at=reference_time.isoformat(timespec="seconds"),
        tasks=visible_tasks,
        status_counts=status_counts,
        unavailable_sources=tuple(sorted(unavailable_sources)),
        missing_repo_ids=snapshot_overview.missing_repo_ids,
        sync_status=snapshot_overview.sync_status,
        scanned_at=snapshot_overview.scanned_at,
        truncated=truncated,
    )


__all__ = [
    "SOURCE_ATTEMPT_LEDGER",
    "SOURCE_INVOCATION_LEDGER",
    "SOURCE_MONITOR_SNAPSHOT",
    "SOURCE_PRD_LIFECYCLE",
    "SOURCE_RUN_HISTORY",
    "LocalMachineIdentity",
    "build_runtime_task_summary",
    "parse_runtime_timestamp",
    "status_for_labels",
]
