"""崩溃对账：给 daemon 硬中断遗留的 ``agent/running`` 僵尸 attempt 一个明确终态。

SIGKILL / 崩溃 / 关机不会把 Issue 从 ``agent/running`` 退回，而 daemon 只认领
``agent/ready``，于是任务永久卡死、无人接手。本模块在 daemon 每轮开头（Phase -1）
扫描 ``agent/running`` Issue，把"归属进程已死（或 claim 超 TTL）"的僵尸交给
:func:`backend.core.use_cases.agent_runner_failure.decide_stale_attempt_disposition`
判定三出口之一——**续传恢复** / **重新入队** / **判失败**——每个出口都在 Issue
comment 里留下一条可审计的对账记录。

现有证据：本机活跃 attempt 状态（认领标记、PID 存活和托管停止记录）、Issue
label、Issue comment 的 attempt 历史、worktree 文件状态。**不引入第二状态源**
（无库表、无租约表、无心跳文件）；恢复预算复用
``runner.max_recovery_attempts``（FR-6），不新增预算键。

幂等（PRD FR-5）：对账 comment 携带 content-hash 隐藏标记，同一判定重放不再写
评论；label 变更走"读-检查-写"CAS，Issue 已被别的通路推进时本轮空转。跨机认领、
无 claim marker、进程仍存活且未过 TTL 的 Issue 一律保守不触碰（与既有 reclaim
同源同规则）。

残余窗口：评论写入没有 CAS，去重本身是"读-检查-写"。写前再读一次线程把窗口压到
"这一读与那一写"之间；两台机器的 Phase -1 恰好在此重叠时仍可能各留一条同 hash 的
对账评论——标签侧由 CAS 保证只有一边推进，多出的评论只是审计噪声。
"""

from __future__ import annotations

import hashlib
import logging
import socket
from contextlib import nullcontext
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from backend.core.shared.models.agent_labels import is_human_controlled
from backend.core.shared.interfaces.agent_runner import IGitHubClient, IProcessRunner
from backend.core.shared.models.agent_runner import AppConfig, IssueSummary
from backend.core.use_cases.agent_runner_failure import ATTEMPT_HISTORY_HEADING
from backend.core.use_cases.agent_runner_events import parse_latest_pending_rework_marker
from backend.core.use_cases.agent_runner_reclaim import (
    ClaimMarkerDetail,
    classify_claim_staleness,
    is_pid_alive,
    parse_claim_marker_detail,
    parse_claim_session,
)
from backend.core.use_cases.agent_runner_stale_attempt import (
    StaleAttemptDecision,
    StaleAttemptDisposition,
    StaleAttemptEvidence,
    StaleAttemptReport,
    decide_stale_attempt_disposition,
    format_stale_attempt_comment,
    parse_reconcile_marker,
)
from backend.core.use_cases.agent_runner_session_store import load_agent_session_record
from backend.core.use_cases.agent_runner_claim_lease import (
    ClaimLease,
    ClaimLeaseLost,
    classify_remote_lease,
    is_local_claim,
    latest_claim_record,
)
from backend.core.use_cases.coordination_heartbeat import active_coordination_heartbeat
from backend.core.use_cases.agent_runner_blocked_claim import (
    read_claim_owner_pid,
    worktree_claim_lock_path,
)
from backend.core.use_cases.agent_runner_worktree_probe import _find_worktree_path_for_issue
from backend.core.use_cases.agent_runner_workflow import transition_issue_workflow_state

_logger = logging.getLogger(__name__)

#: 对账依据里 worktree 失败原因的最大长度（GitHub comment 可读性护栏）。
_WORKTREE_DETAIL_MAX_CHARS = 200


@dataclass(frozen=True)
class ReconcileOutcome:
    """单个 Issue 的一轮对账结果（daemon 日志与测试断言用）。

    Attributes:
        issue_number: 被对账的 Issue 编号。
        disposition: 判定出的处置出口。
        applied: 是否真的执行了评论 + label 变更（重放去重或 label 已变时为 ``False``）。
        reason: 人类可读的判定原因。
    """

    issue_number: int
    disposition: StaleAttemptDisposition
    applied: bool
    reason: str


@dataclass(frozen=True)
class _ReconcilePass:
    """一轮对账的共享上下文（避免实现细节里到处透传七个参数）。"""

    repo_path: Path
    config: AppConfig
    github_client: IGitHubClient
    process_runner: IProcessRunner
    host: str
    now: datetime
    pid_alive: Callable[[int], bool]
    ttl_seconds: int | None
    machine_id: str | None
    repo_id: str | None
    run_history_store: object | None
    invocation_run: str | None = None
    claim_comment_id: int | None = None
    confirm_recovery: Callable[[], None] | None = None


def reconcile_stale_attempts(
    *,
    repo_path: Path,
    config: AppConfig,
    github_client: IGitHubClient,
    process_runner: IProcessRunner,
    limit: int = 50,
    host: str | None = None,
    pid_alive: Callable[[int], bool] = is_pid_alive,
    ttl_seconds: int | None = None,
    now: datetime | None = None,
    exclude_issue_numbers: frozenset[int] = frozenset(),
    machine_id: str | None = None,
    issue_number: int | None = None,
    repo_id: str | None = None,
    run_history_store: object | None = None,
    confirm_recovery: Callable[[], None] | None = None,
) -> list[ReconcileOutcome]:
    """对账本仓库 ``agent/running`` 僵尸 attempt，逐个给出明确终态。

    Args:
        repo_path: 仓库根目录（worktree 路径解析的锚点）。
        config: 该仓库的合并后配置（label、agent 注册表、恢复预算）。
        github_client: 目标仓库的 GitHub 客户端。
        process_runner: worktree 现场探测用的进程执行器。
        limit: 单轮最多检查的 running Issue 数。
        host: 本机名覆盖（测试注入）；默认 ``socket.gethostname()``。
        pid_alive: 进程存活探针（测试注入）。
        ttl_seconds: claim 老化阈值；``None`` 表示只认"PID 已死"。
        now: 当前时间（测试可注入）；默认 UTC now。
        exclude_issue_numbers: 本机 daemon 正在执行的 Issue。它们由执行线程推进，
            长任务的认领可能超过 TTL，必须整体跳过，否则会被当成僵尸放回队列再领一次。

    Returns:
        本轮产生判定的 Issue 结果列表（含被去重跳过的空转轮次）。
    """
    pass_context = _ReconcilePass(
        repo_path=repo_path,
        config=config,
        github_client=github_client,
        process_runner=process_runner,
        host=host if host is not None else socket.gethostname(),
        now=now if now is not None else datetime.now(timezone.utc),
        pid_alive=pid_alive,
        ttl_seconds=ttl_seconds,
        machine_id=machine_id,
        repo_id=repo_id,
        run_history_store=run_history_store,
        confirm_recovery=confirm_recovery,
    )
    outcomes: list[ReconcileOutcome] = []
    issue_candidates = (
        [github_client.get_issue(issue_number)]
        if issue_number is not None
        else github_client.list_issues_by_label(config.labels.running, limit)
    )
    _discard_inactive_fences(pass_context, issue_candidates, issue_number, exclude_issue_numbers)
    for issue in issue_candidates:
        if is_human_controlled(issue.labels):
            continue
        if issue_number is not None and config.labels.running not in issue.labels:
            continue
        if issue.state.upper() != "OPEN" or issue.number in exclude_issue_numbers:
            continue
        try:
            # 显式 recover 在入口已持有同一把监督锁，后台扫描不能越过本机执行者。
            lock = (
                nullcontext(True)
                if confirm_recovery
                else github_client.issue_supervision_lock(issue.number)
            )
            with lock as owns_issue:
                if not owns_issue:
                    continue
                outcome = _reconcile_one_issue(pass_context, issue)
        except ClaimLeaseLost as exc:
            _logger.info("Issue #%d: %s", issue.number, exc)
            continue
        except Exception as exc:  # noqa: BLE001 - 单个 Issue 对账失败不得中断整轮扫描。
            _logger.error("Reconcile pass failed for Issue #%d: %s", issue.number, exc)
            continue
        if outcome is not None:
            outcomes.append(outcome)
    return outcomes


def _discard_inactive_fences(
    context: _ReconcilePass,
    candidates: list[IssueSummary],
    target: int | None,
    excluded: frozenset[int],
) -> None:
    """列表可能被截断，只有直接读回关闭或移除 running 才撤销旧记录。"""
    heartbeat = active_coordination_heartbeat()
    if heartbeat is None or context.repo_id is None:
        return
    running = {
        issue.number
        for issue in candidates
        if issue.state.upper() == "OPEN" and context.config.labels.running in issue.labels
    }
    for fence in heartbeat.exited_self_fences(context.repo_id):
        if target is not None and target != fence.issue_number:
            continue
        if fence.issue_number in running or fence.issue_number in excluded:
            continue
        try:
            fresh = context.github_client.get_issue(fence.issue_number)
        except Exception as exc:  # noqa: BLE001 - 读失败时保留自停事实，留待下轮确认。
            _logger.warning("Cannot confirm fenced Issue #%d: %s", fence.issue_number, exc)
            continue
        if fresh.state.upper() == "CLOSED" or (
            fresh.state.upper() == "OPEN" and context.config.labels.running not in fresh.labels
        ):
            heartbeat.consume_exited_self_fence(
                repo_id=context.repo_id,
                issue_number=fence.issue_number,
                comment_id=fence.comment_id,
            )


def _has_live_recovery_owner(worktree_path: Path, pid_alive: Callable[[int], bool]) -> bool:
    """读取旧版续跑锁，正在创建或暂时无法读取时保守延后一轮。"""
    try:
        owner = read_claim_owner_pid(worktree_claim_lock_path(worktree_path))
    except FileNotFoundError:
        return False
    except (ValueError, OSError, IndexError):
        return True
    return owner > 0 and pid_alive(owner)


def _managed_stop(context: _ReconcilePass, claim: ClaimMarkerDetail, lease: ClaimLease) -> bool:
    """只承认同一仓库和机器、在认领仍有效时被托管器正常停止的进程。"""
    from backend.core.use_cases.agent_runner_factory import create_process_supervisor

    if (
        not context.repo_id
        or not context.machine_id
        or lease.machine_id != context.machine_id
        or not claim.started_at
    ):
        return False
    try:
        for record in create_process_supervisor().list_processes():
            if (
                record.repo_id != context.repo_id
                or record.pid != claim.pid
                or record.kind != "daemon"
                or record.status != "stopped"
                or not record.stopped_at
            ):
                continue
            stopped = datetime.fromisoformat(record.stopped_at)
            if (
                datetime.fromisoformat(record.started_at) <= claim.started_at <= lease.renewed_at
                and 0 <= (stopped - lease.renewed_at).total_seconds() < lease.ttl_seconds
                and stopped <= context.now
            ):
                return True
    except (OSError, RuntimeError, ValueError, TypeError) as exc:
        _logger.warning("Cannot confirm managed daemon stop: %s", exc)
    return False


def _reconcile_one_issue(
    pass_context: _ReconcilePass,
    issue: IssueSummary,
) -> ReconcileOutcome | None:
    """对单个 running Issue 走一遍"取证 → 判定 → 幂等执行"。

    Returns:
        该 Issue 的对账结果；**未形成僵尸判定**（无 marker、跨机认领、进程仍存活）
        时返回 ``None``，调用方据此不记录任何动作。
    """
    comments = list(pass_context.github_client.list_issue_comments(issue.number))

    def latest_trusted():
        return latest_claim_record(
            pass_context.github_client.list_issue_comment_records(
                issue.number,
                trusted_only=True,
                body_contains="<!-- kc:claim ",
                require_success=True,
            )
        )

    heartbeat = active_coordination_heartbeat()
    fence = (
        heartbeat.exited_self_fence(repo_id=pass_context.repo_id, issue_number=issue.number)
        if heartbeat is not None and pass_context.repo_id is not None
        else None
    )
    latest_record = latest_trusted()
    # 远端接手后仍可能保留 running。仅核销读取前的旧记录，避免误删并发产生的自停。
    if heartbeat and fence and latest_record and latest_record[0].comment_id > fence.comment_id:
        heartbeat.consume_exited_self_fence(
            repo_id=fence.repo_id, issue_number=issue.number, comment_id=fence.comment_id
        )
    claim = latest_record[1] if latest_record is not None else _latest_claim_detail(comments)
    if claim is None:
        # 拿不到归属信息就无法证明它死了，保守跳过（与既有 reclaim 同一护栏）。
        return None
    claim_record = latest_record[0] if latest_record is not None else None
    if claim_record is not None:
        pass_context = replace(
            pass_context,
            invocation_run=parse_claim_session(claim_record.body),
            claim_comment_id=claim_record.comment_id,
        )
    lease = latest_record[2] if latest_record is not None else None
    remote_machine_id: str | None = None
    remote_last_renewed_at: str | None = None
    remote_lease_ttl_seconds: int | None = None
    local_claim = is_local_claim(
        claim_host=claim.host,
        lease=lease,
        machine_id=pass_context.machine_id,
        host=pass_context.host,
    )
    if local_claim:
        stale_reason = classify_claim_staleness(
            claim_pid=claim.pid,
            claim_started_at=claim.started_at,
            effective_now=pass_context.now,
            ttl_seconds=pass_context.ttl_seconds,
            pid_alive=pass_context.pid_alive,
        )
        if stale_reason is None:
            stale_reason = _self_fenced_stale_reason(
                pass_context,
                issue_number=issue.number,
                comment_id=None if claim_record is None else claim_record.comment_id,
                lease=lease,
                updated_at=None if claim_record is None else claim_record.updated_at,
            )
        if stale_reason is None:
            return None
        remote_lease_expired = False
    else:
        if claim_record is None or lease is None:
            return None
        lease_status = classify_remote_lease(
            updated_at=claim_record.updated_at,
            lease=lease,
            now=pass_context.now,
        )
        if lease_status.state != "expired":
            return None
        stale_reason = "remote_lease_expired"
        remote_lease_expired = True
        remote_machine_id = lease.machine_id
        remote_last_renewed_at = lease.renewed_at.astimezone(timezone.utc).isoformat()
        remote_lease_ttl_seconds = lease.ttl_seconds

    # 兼容旧版手动续跑：只有工作树锁，未登记监督锁和新认领。
    probe = _probe_worktree(pass_context, issue)
    worktree_path = probe[2]
    original_confirmation = pass_context.confirm_recovery
    if (
        not original_confirmation
        and worktree_path
        and _has_live_recovery_owner(worktree_path, pass_context.pid_alive)
    ):
        return None

    def confirm_stale_claim() -> None:
        if original_confirmation:
            original_confirmation()
        fresh = pass_context.github_client.get_issue(issue.number)
        if (
            is_human_controlled(fresh.labels)
            or fresh.state.upper() != "OPEN"
            or pass_context.config.labels.running not in fresh.labels
        ):
            raise ClaimLeaseLost("工单状态已改变，停止旧认领对账。")
        latest = latest_trusted()
        if claim_record is None and latest is None:
            bodies = pass_context.github_client.list_issue_comments(issue.number)
            if _latest_claim_detail(list(bodies)) == claim:
                return
        elif claim_record and latest:
            current = latest[0]
            unchanged = (
                current.comment_id == claim_record.comment_id and current.body == claim_record.body
            )
            if unchanged and (
                not remote_lease_expired or current.updated_at == claim_record.updated_at
            ):
                return
        raise ClaimLeaseLost("已换人认领或续租，停止旧认领对账。")

    pass_context = replace(pass_context, confirm_recovery=confirm_stale_claim)
    evidence = _collect_stale_attempt_evidence(
        pass_context,
        issue,
        claim,
        comments,
        probe=probe,
        remote_lease_expired=remote_lease_expired,
    )
    if stale_reason == "self_fenced":
        pending_handoff = _pending_direct_pr_handoff(pass_context, issue)
        if pending_handoff is None:
            # 读不到关联 PR 时不能改标签或重新入队，下一轮对账再试。
            _logger.warning(
                "Issue #%d self-fence expired but the Direct PR read failed; "
                "leaving labels unchanged.",
                issue.number,
            )
            return None
        if pending_handoff:
            # 已发布的直发轮次只补交接。这里消费自停记录，但不把 Issue 打回 ready，
            # 避免完整租期结束后再派一次实现者。
            _consume_self_fence(pass_context, issue.number, claim_record)
            _logger.info(
                "Issue #%d self-fence expired with a pending Direct PR "
                "(reason=self_fenced); leaving labels for handoff only.",
                issue.number,
            )
            return None

    # 仅使用本机已排空、完整租期届满且认领 ID 匹配的限流事实。
    if stale_reason == "self_fenced" and fence and fence.throttled:
        stale_reason = "github_rate_limit"
        evidence = replace(evidence, throttled=True)
    elif stale_reason == "dead_pid" and lease and _managed_stop(pass_context, claim, lease):
        stale_reason = "managed_stop"
        evidence = replace(evidence, managed_stop=True)
    decision = decide_stale_attempt_disposition(evidence)
    if (
        decision.disposition in {StaleAttemptDisposition.REENQUEUE, StaleAttemptDisposition.RESUME}
        and not decision.pending_rework
        and pass_context.repo_id
        and not remote_lease_expired
    ):
        from backend.core.use_cases.delivery_requeue import (
            DeliveryRequeueProbe,
            reconcile_delivery_requeue,
        )

        recovery_probe = DeliveryRequeueProbe(
            claim, worktree_path, decision.disposition == StaleAttemptDisposition.RESUME
        )
        if reconcile_delivery_requeue(pass_context, issue, recovery_probe):
            decision = replace(
                decision,
                disposition=StaleAttemptDisposition.RESUME,
                reason="原审核会话、已推送提交和远端草稿一致，重新认领后接续原节点。",
            )
    dedupe_hash = _reconcile_content_hash(
        issue_number=issue.number,
        claim=claim,
        decision=decision,
        machine_id=remote_machine_id,
    )
    if _marker_hash_present(comments, dedupe_hash):
        # 这个结论已经写过 comment：不再重复留痕，但**仍然**走一次落账，因为上一轮
        # 可能是「comment 写成功、label 变更失败」——只跳过评论就能让僵尸永远停在
        # agent/running。label 侧由 CAS 保证：Issue 已不在 running 时本轮空转。
        _logger.info(
            "Issue #%d reconcile comment already recorded (hash=%s, disposition=%s); "
            "re-applying the label transition only.",
            issue.number,
            dedupe_hash,
            decision.disposition.value,
        )
        outcome = _apply_disposition(
            pass_context,
            issue=issue,
            claim=claim,
            decision=decision,
            stale_reason=stale_reason,
            dedupe_hash=dedupe_hash,
            stale_attempt_seq=evidence.stale_attempt_count,
            attempt_history_excerpt=None,
            skip_comment=True,
            remote_machine_id=remote_machine_id,
            remote_last_renewed_at=remote_last_renewed_at,
            remote_lease_ttl_seconds=remote_lease_ttl_seconds,
        )
    else:
        outcome = _apply_disposition(
            pass_context,
            issue=issue,
            claim=claim,
            decision=decision,
            stale_reason=stale_reason,
            dedupe_hash=dedupe_hash,
            stale_attempt_seq=0
            if evidence.throttled or evidence.managed_stop
            else evidence.stale_attempt_count + 1,
            attempt_history_excerpt=_latest_attempt_history_excerpt(comments),
            remote_machine_id=remote_machine_id,
            remote_last_renewed_at=remote_last_renewed_at,
            remote_lease_ttl_seconds=remote_lease_ttl_seconds,
        )
    if outcome.applied:
        # 重放只补标签时也要核销自停。待返工仍保持 running，围栏不消掉队列会永远跳过。
        _consume_self_fence(pass_context, issue.number, claim_record)
        _logger.info(
            "Reconciled stale Issue #%d (claim pid %d on %s, reason=%s) as %s.",
            issue.number,
            claim.pid,
            claim.host,
            stale_reason,
            decision.disposition.value,
        )
    return outcome


def _pending_direct_pr_handoff(pass_context: _ReconcilePass, issue: IssueSummary) -> bool | None:
    """自停时若同轮 PR 已发布，后续只允许补交接。

    Returns:
        True 表示只补交接，False 表示没有待交接的 PR，None 表示这次没读到、现场保持不变。
    """
    from backend.core.use_cases.agent_runner_direct_pr_round import has_readonly_direct_pr_cleanup

    try:
        return has_readonly_direct_pr_cleanup(pass_context.github_client, issue)
    except Exception as exc:  # noqa: BLE001 - 读不到 PR 时不得改写成重新入队。
        _logger.warning(
            "Issue #%d direct PR handoff could not be confirmed during reconcile: %s",
            issue.number,
            exc,
        )
        return None


def _consume_self_fence(
    pass_context: _ReconcilePass,
    issue_number: int,
    claim_record: object,
) -> None:
    """完整租期已过后核销本机自停记录，避免下一轮重复接手。"""
    heartbeat = active_coordination_heartbeat()
    comment_id = getattr(claim_record, "comment_id", None)
    if heartbeat is None or pass_context.repo_id is None or comment_id is None:
        return
    heartbeat.consume_exited_self_fence(
        repo_id=pass_context.repo_id,
        issue_number=issue_number,
        comment_id=comment_id,
    )


def _self_fenced_stale_reason(
    pass_context: _ReconcilePass,
    *,
    issue_number: int,
    comment_id: int | None,
    lease: ClaimLease | None,
    updated_at: datetime | None,
) -> str | None:
    """本机进程仍在时，只用已退出且完整租期已过的同一条认领代替 PID 死亡。"""
    if pass_context.repo_id is None or comment_id is None or lease is None or updated_at is None:
        return None
    heartbeat = active_coordination_heartbeat()
    if heartbeat is None:
        return None
    fence = heartbeat.exited_self_fence(repo_id=pass_context.repo_id, issue_number=issue_number)
    if fence is None:
        return None
    if fence.comment_id != comment_id or fence.machine_id != pass_context.machine_id:
        return None
    lease_status = classify_remote_lease(updated_at=updated_at, lease=lease, now=pass_context.now)
    if lease_status.state != "expired":
        return None
    return "self_fenced"


def _latest_claim_detail(comments: list[str]) -> ClaimMarkerDetail | None:
    """从评论尾部向前找出最近一次 claim 标记的完整归属信息。"""
    for comment_body in reversed(comments):
        parsed = parse_claim_marker_detail(comment_body)
        if parsed is not None:
            return parsed
    return None


def _collect_stale_attempt_evidence(
    pass_context: _ReconcilePass,
    issue: IssueSummary,
    claim: ClaimMarkerDetail,
    comments: list[str],
    *,
    probe: tuple[bool, str, Path | None],
    remote_lease_expired: bool = False,
) -> StaleAttemptEvidence:
    """把四类证据源汇成判定输入快照（取证侧只做读取，不做决策）。"""
    if remote_lease_expired:
        return StaleAttemptEvidence(
            worktree_resolvable=True,
            worktree_detail="remote attempt state is unavailable on this machine",
            claim_agent=claim.agent,
            resume_capable=False,
            session_id=None,
            stale_attempt_count=_count_reconcile_dispositions(comments),
            max_recovery_attempts=max(0, pass_context.config.runner.max_recovery_attempts),
            pending_rework=parse_latest_pending_rework_marker(comments) is not None,
            remote_lease_expired=True,
        )
    worktree_resolvable, worktree_detail, worktree_path = probe
    resume_capable, session_id = _probe_session_resume(
        pass_context,
        claim_agent=claim.agent,
        worktree_path=worktree_path,
        issue_number=issue.number,
    )
    return StaleAttemptEvidence(
        worktree_resolvable=worktree_resolvable,
        worktree_detail=worktree_detail,
        claim_agent=claim.agent,
        resume_capable=resume_capable,
        session_id=session_id,
        stale_attempt_count=_count_reconcile_dispositions(comments),
        max_recovery_attempts=max(0, pass_context.config.runner.max_recovery_attempts),
        pending_rework=parse_latest_pending_rework_marker(comments) is not None,
    )


def _probe_worktree(
    pass_context: _ReconcilePass,
    issue: IssueSummary,
) -> tuple[bool, str, Path | None]:
    """探测 worktree 现场是否可解析（路径可得即可判定"完整"）。

    Returns:
        ``(可解析, 不可解析原因, worktree 路径)``；路径在不可解析时为 ``None``。
    """
    try:
        worktree_path = _find_worktree_path_for_issue(
            pass_context.repo_path,
            issue,
            pass_context.config,
            pass_context.process_runner,
        )
    except FileNotFoundError as exc:
        return False, _truncate_detail(str(exc)), None
    except Exception as exc:  # noqa: BLE001 - 探测异常一律归为"现场不可解析"，交由判失败出口。
        return False, _truncate_detail(f"{type(exc).__name__}: {exc}"), None
    # 路径存在但 ``.git`` 指针没了 = 现场还在、却不再是可用的 git 工作树：
    # 这种僵尸放回 ready 只会让下一轮在一个坏目录上白跑一次（PRD rv-2 要避免的
    # 正是"盲目重试"），因此与"路径不存在"同归不可解析。
    if worktree_path is not None and not (worktree_path / ".git").exists():
        return (
            False,
            _truncate_detail(
                f"worktree has no .git entry, so it is not a usable git worktree: {worktree_path}"
            ),
            None,
        )
    return True, "", worktree_path


def _probe_session_resume(
    pass_context: _ReconcilePass,
    *,
    claim_agent: str | None,
    worktree_path: Path | None,
    issue_number: int,
) -> tuple[bool, str | None]:
    """查该 agent 是否声明了续传能力，以及是否留有本 Issue 的未完成会话。

    implementation 会话按 agent 分文件，worktree 却可能被复用到别的 Issue
    （分支名换号重用、手工挪动）：拿别人的会话续传比不续更糟，因此编号不匹配一律按
    "无会话"处理。领取侧
    成功完成的记录与超时续跑预算已耗尽的 session 不会作为恢复会话；领取侧
    :func:`backend.core.use_cases.agent_runner_session_store.resolve_resumable_session_id`
    使用相同判据。
    """
    if claim_agent is None or worktree_path is None:
        return False, None
    agent_spec = pass_context.config.agents.get(claim_agent)
    if agent_spec is None or not agent_spec.supports_resume:
        return False, None
    record = load_agent_session_record(worktree_path, claim_agent)
    if record is None or (record.issue_number is not None and record.issue_number != issue_number):
        return True, None
    timeout_resume_attempts = max(0, pass_context.config.runner.timeout_resume_attempts)
    if not record.resume_eligible or (
        timeout_resume_attempts and record.timeout_resume_count >= timeout_resume_attempts
    ):
        return True, None
    return True, record.session_id


def _count_reconcile_dispositions(comments: list[str]) -> int:
    """从 comment 历史里数出该 Issue 已被对账处置的次数（按去重标记的唯一 hash 计）。"""
    recorded_hashes: set[str] = set()
    for comment_body in comments:
        marker = parse_reconcile_marker(comment_body)
        if marker is not None and marker[1] != 0:
            recorded_hashes.add(marker[0])
    return len(recorded_hashes)


def _latest_attempt_history_excerpt(comments: list[str]) -> str | None:
    """取最近一条 Attempt History 评论正文作为对账记录的摘录。"""
    for comment_body in reversed(comments):
        if ATTEMPT_HISTORY_HEADING in comment_body:
            visible_lines = [
                line for line in comment_body.splitlines() if not line.startswith("<!--")
            ]
            return "\n".join(visible_lines).strip()
    return None


def _reconcile_content_hash(
    *,
    issue_number: int,
    claim: ClaimMarkerDetail,
    decision: StaleAttemptDecision,
    machine_id: str | None = None,
) -> str:
    """把本次判定的输入折成一个 16 位 content hash（FR-5 去重键）。

    同一僵尸（同一 claim）、同一结论与返工状态 → 同一 hash → 重放不再写评论。**不把对账
    次数折进来**：comment 写成功但 label 变更失败时，下一轮次数已经 +1，若参与
    hash 就会把同一次中断再写一遍。现场、结论或返工状态变化（例如人工补了
    session 记录后改判续传）则 hash 变化，允许留下新的对账记录。
    """
    hash_source = "|".join(
        (
            str(issue_number),
            claim.host,
            str(claim.pid),
            claim.started_at.isoformat() if claim.started_at is not None else "",
            claim.agent or "",
            machine_id or "",
            decision.disposition.value,
            str(decision.pending_rework),
        )
    )
    return hashlib.sha256(hash_source.encode("utf-8")).hexdigest()[:16]


def _marker_hash_present(comments: list[str], dedupe_hash: str) -> bool:
    """该结论是否已经写过（重放检测）。"""
    return any(
        marker is not None and marker[0] == dedupe_hash
        for marker in map(parse_reconcile_marker, comments)
    )


def _apply_disposition(
    pass_context: _ReconcilePass,
    *,
    issue: IssueSummary,
    claim: ClaimMarkerDetail,
    decision: StaleAttemptDecision,
    stale_reason: str,
    dedupe_hash: str,
    stale_attempt_seq: int,
    attempt_history_excerpt: str | None,
    skip_comment: bool = False,
    remote_machine_id: str | None = None,
    remote_last_renewed_at: str | None = None,
    remote_lease_ttl_seconds: int | None = None,
) -> ReconcileOutcome:
    """执行处置出口：先写对账 comment，再改 label（PRD §6.4 顺序）。

    ``skip_comment=True`` 用于重放：同一结论的 comment 已在 Issue 上，只补做 label
    变更，不再重复留痕（FR-5）。

    label 变更沿用"读-检查-写"CAS：Issue 已不在 ``agent/running`` 就说明别的通路
    推进了它，本轮空转并如实报告 ``applied=False``。
    """
    if decision.disposition is StaleAttemptDisposition.SKIP:
        return ReconcileOutcome(
            issue_number=issue.number,
            disposition=decision.disposition,
            applied=False,
            reason=decision.reason,
        )
    github_client = pass_context.github_client
    config = pass_context.config
    if decision.disposition is StaleAttemptDisposition.FAIL:
        target_label = config.labels.failed
    elif decision.pending_rework:
        target_label = config.labels.running
    else:
        target_label = config.labels.ready
    issue_before = github_client.get_issue(issue.number)
    if is_human_controlled(issue_before.labels) or config.labels.running not in issue_before.labels:
        return ReconcileOutcome(
            issue_number=issue.number,
            disposition=decision.disposition,
            applied=False,
            reason=f"{stale_reason}: {decision.reason} (no longer agent/running)",
        )

    if not skip_comment:
        # 取证用的评论快照可能已经过时：GitHub 评论没有 CAS，两台 daemon 的 Phase -1
        # 轮询重叠时都会判成同一条结论。写之前再读一次，别人已经留痕就只补 label。
        if _marker_hash_present(list(github_client.list_issue_comments(issue.number)), dedupe_hash):
            _logger.info(
                "Issue #%d reconcile comment landed during this pass (hash=%s); "
                "applying the label transition only.",
                issue.number,
                dedupe_hash,
            )
            skip_comment = True

    if pass_context.confirm_recovery:
        pass_context.confirm_recovery()
    if not skip_comment:
        comment_body = format_stale_attempt_comment(
            StaleAttemptReport(
                issue_number=issue.number,
                claim=claim,
                decision=decision,
                dedupe_hash=dedupe_hash,
                stale_attempt_seq=stale_attempt_seq,
                stale_reason=stale_reason,
                attempt_history_excerpt=attempt_history_excerpt,
                remote_machine_id=remote_machine_id,
                remote_last_renewed_at=remote_last_renewed_at,
                remote_lease_ttl_seconds=remote_lease_ttl_seconds,
            )
        )
        github_client.comment_issue(issue.number, comment_body)
    if pass_context.confirm_recovery:
        pass_context.confirm_recovery()
    if (
        stale_reason in {"dead_pid", "managed_stop"}
        and pass_context.invocation_run
        and pass_context.repo_id
    ):
        close_session = getattr(pass_context.run_history_store, "close_interrupted_session", None)
        if close_session is not None:
            close_session(
                run_id=f"{pass_context.repo_id}#{issue.number}",
                invocation_run=pass_context.invocation_run,
                detected_at=pass_context.now.isoformat(),
            )
    transition_issue_workflow_state(github_client, issue.number, config, target_label)
    reason_suffix = " (comment already recorded)" if skip_comment else ""
    return ReconcileOutcome(
        issue_number=issue.number,
        disposition=decision.disposition,
        applied=True,
        reason=f"{stale_reason}: {decision.reason}{reason_suffix}",
    )


def _truncate_detail(detail_text: str) -> str:
    """把 worktree 探测的失败原因压到可读长度。"""
    collapsed = " ".join(detail_text.split())
    if len(collapsed) <= _WORKTREE_DETAIL_MAX_CHARS:
        return collapsed
    return collapsed[: _WORKTREE_DETAIL_MAX_CHARS - 1] + "…"


__all__ = ["ReconcileOutcome", "reconcile_stale_attempts"]
