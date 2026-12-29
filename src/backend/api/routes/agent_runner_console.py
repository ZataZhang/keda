"""Agent Runner 管理终端（Operations Console）写操作与统计 API。

只读监控端点保留在 ``routes/agent_runner.py``；本路由承载全部
console 能力：托管进程启停与日志、白名单动作、完成度统计、审计
与仓库 registry 管理。

安全边界：本机单用户部署。所有写操作只能映射到硬编码白名单动作
枚举，后端从枚举构建 argv，永不接受请求方传入的原始命令字符串。
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import cast

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, FiniteFloat

from backend.api.backlog_sync import wake_backlog_scheduler
from backend.api.cli_update_check import detect_upgrade_command
from backend.api.console_source_version import read_console_source_version
from backend.api.monitor_sync import wake_monitor_scheduler
from backend.api.response_cache import TTLResponseCache
from backend.api.routes.agent_runner_console_takeover import build_issue_action_response
from backend.api.serialization import serialize_api_value as _serialize
from backend.api.version_info import resolve_keda_version
from backend.core.shared.interfaces.console_model_pricing import IConsoleModelPricingStore
from backend.core.shared.interfaces.runner_console import (
    MONITOR_SYNC_INTERVAL_MAX_SECONDS,
    MONITOR_SYNC_INTERVAL_MIN_SECONDS,
    IMonitorSnapshotStore,
    RunnerProcessKind,
)
from backend.core.shared.models.agent_runner import RepositoryRunContext
from backend.core.shared.models.console_pricing import ModelTokenPricing
from backend.core.use_cases.agent_runner_factory import (
    create_console_store,
    create_github_api_budget,
    create_github_client,
    create_process_runner,
    create_process_supervisor,
    create_registry_editor,
    load_fresh_agent_runner_settings,
    resolve_console_spawn_cwd,
    resolve_repository_targets_with_diagnostics,
)
from backend.core.use_cases.agent_runner_lifecycle import build_prd_lifecycle_stats
from backend.core.use_cases.agent_runner_repository_local import discover_repositories
from backend.core.use_cases.console_actions import (
    ConsoleActionError,
    execute_issue_action,
    execute_repository_action,
)
from backend.core.use_cases.console_context import resolve_console_context
from backend.core.use_cases.console_model_pricing import (
    get_model_pricing_settings,
    update_model_pricing_settings,
)
from backend.core.use_cases.console_processes import (
    ConsoleProcessError,
    start_runner_process,
    stop_repository_persistent_processes,
    stop_runner_process,
    tail_runner_log,
)
from backend.core.use_cases.console_stats import (
    build_agent_performance_stats,
    build_completion_stats_overview,
    build_repository_issue_status,
    build_run_history_trend,
)
from backend.core.use_cases.issue_cost_stats import (
    IssueCostQuery,
    build_issue_cost_ledger,
)
from backend.core.use_cases.issue_logs import (
    DEFAULT_TAIL_BYTES,
    create_issue_log_reader,
    read_issue_log,
)
from backend.core.use_cases.monitor_snapshots import (
    get_monitor_settings,
    update_monitor_settings,
)
from backend.core.use_cases.repository_browse import browse_directories
from backend.core.use_cases.repository_registry import (
    RegistryValidationError,
    add_registry_repository,
    list_registry_repositories,
    remove_registry_repository,
    set_registry_repository_enabled,
)

_logger = logging.getLogger(__name__)

router = APIRouter(tags=["agent-runner-console"])


def _resolve_contexts():
    # registry 写回后必须即时生效，因此每次重新加载 settings。
    settings = load_fresh_agent_runner_settings()
    contexts, _failures = resolve_repository_targets_with_diagnostics(settings)
    return contexts


# ─────────────────────────────────────────────────────────────────────────────
# 托管进程
# ─────────────────────────────────────────────────────────────────────────────


class StartProcessRequest(BaseModel):
    """启动托管进程的请求体。"""

    repo_id: str = Field(min_length=1)
    kind: RunnerProcessKind


@router.get("/agent-runner/console/processes")
def list_console_processes() -> dict:
    """列出全部托管进程（含已退出的历史记录）。"""
    supervisor = create_process_supervisor()
    return {"processes": [_serialize(r) for r in supervisor.list_processes()]}


@router.post("/agent-runner/console/processes", status_code=201)
def start_console_process(request: StartProcessRequest) -> dict:
    """为目标仓库启动一个白名单类型的 runner 进程。"""
    settings = load_fresh_agent_runner_settings()
    contexts = _resolve_contexts()
    try:
        spawn_cwd = resolve_console_spawn_cwd(request.repo_id, contexts)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    try:
        record = start_runner_process(
            repo_id=request.repo_id,
            kind=request.kind,
            contexts=contexts,
            supervisor=create_process_supervisor(),
            runner_command=settings.console.runner_command,
            spawn_cwd=spawn_cwd,
        )
    except ConsoleProcessError as exc:
        status_code = 409 if "already exists" in str(exc) else 400
        raise HTTPException(status_code=status_code, detail=str(exc)) from exc
    _audit_process_action(
        action=f"start_{request.kind.value}",
        repo_id=request.repo_id,
        detail=f"Spawned process {record.process_id}.",
    )
    return _serialize(record)


@router.post("/agent-runner/console/processes/{process_id}/stop")
def stop_console_process(process_id: str) -> dict:
    """停止一个托管进程（SIGTERM，超时升级 SIGKILL）。"""
    settings = load_fresh_agent_runner_settings()
    try:
        record = stop_runner_process(
            process_id=process_id,
            supervisor=create_process_supervisor(),
            stop_timeout_seconds=settings.console.stop_timeout_seconds,
        )
    except ConsoleProcessError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    _audit_process_action(
        action="stop_process",
        repo_id=record.repo_id,
        detail=f"Process {process_id} -> {record.status}.",
    )
    return _serialize(record)


@router.get("/agent-runner/console/processes/{process_id}/logs")
def read_console_process_log(process_id: str, offset: int = 0) -> dict:
    """从指定偏移续读托管进程日志。"""
    try:
        chunk = tail_runner_log(
            process_id=process_id,
            offset=offset,
            supervisor=create_process_supervisor(),
        )
    except ConsoleProcessError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return _serialize(chunk)


# ─────────────────────────────────────────────────────────────────────────────
# Issue 实时输出（只读，按仓库 + Issue 号）
# ─────────────────────────────────────────────────────────────────────────────


def _issue_log_repo_path_resolver(
    contexts: Sequence[RepositoryRunContext],
) -> Callable[[str], Path | None]:
    """把已解析的仓库上下文列表适配为 Issue 日志读取器的解析回调。"""
    by_repo_id = {context.repo_id: context.repo_path for context in contexts}
    return by_repo_id.get


@router.get("/agent-runner/console/repositories/{repo_id}/issues/{issue_number}/logs")
def read_console_issue_log(
    repo_id: str,
    issue_number: int,
    offset: int = 0,
    attempt_id: str | None = None,
    max_bytes: int = DEFAULT_TAIL_BYTES,
    tail: bool = False,
) -> dict:
    """按仓库 + Issue 号续读该 Issue 的 Agent 可见输出。

    与托管进程日志端点刻意分开：Issue 日志不属于托管进程 registry，读取
    范围被限制在该注册仓库的固定日志子树内，不接受客户端传入的文件路径。
    ``tail=true`` 时忽略 ``offset``，返回末尾 ``max_bytes`` 字节的窗口，
    ``next_offset`` 对齐到文件末尾，便于前端「先尾部后增量」。
    """
    if issue_number <= 0:
        raise HTTPException(status_code=400, detail="issue_number must be a positive integer.")
    if offset < 0:
        raise HTTPException(status_code=400, detail="offset must be non-negative.")
    contexts = _resolve_contexts()
    known_repo_ids = {context.repo_id for context in contexts}
    if repo_id not in known_repo_ids:
        raise HTTPException(
            status_code=404,
            detail=f"Repository '{repo_id}' is not registered or not enabled.",
        )
    reader = create_issue_log_reader(_issue_log_repo_path_resolver(contexts))
    # 上限收敛：单次读取不得超过默认尾部窗口，避免客户端用大 max_bytes
    # 一次拉走整份日志。
    bounded_max_bytes = min(max(max_bytes, 1), DEFAULT_TAIL_BYTES)
    selection = read_issue_log(
        reader=reader,
        repo_id=repo_id,
        issue_number=issue_number,
        attempt_id=attempt_id,
        offset=offset,
        max_bytes=bounded_max_bytes,
        tail=tail,
    )
    return {
        "repo_id": repo_id,
        "issue_number": issue_number,
        "status": selection.status.value,
        "attempt_id": selection.attempt_id,
        "latest_attempt_id": selection.latest_attempt_id,
        "content": selection.content,
        "next_offset": selection.next_offset,
        "eof": selection.eof,
    }


def _audit_process_action(*, action: str, repo_id: str, detail: str) -> None:
    """进程启停的审计落库（best effort）。"""
    from datetime import datetime

    from backend.core.shared.interfaces.runner_console import AuditEntry

    try:
        create_console_store().append_audit(
            AuditEntry(
                occurred_at=datetime.now(UTC).isoformat(timespec="seconds"),
                actor="console",
                action=action,
                repo_id=repo_id,
                issue_number=None,
                params_json="{}",
                result="accepted",
                detail=detail,
            )
        )
    except Exception as exc:  # noqa: BLE001 - audit must not break the action.
        _logger.warning("Failed to audit process action %s: %s", action, exc)


# ─────────────────────────────────────────────────────────────────────────────
# 白名单动作
# ─────────────────────────────────────────────────────────────────────────────


class RepositoryActionRequest(BaseModel):
    """仓库级动作请求体（run_once）。"""

    action: str = Field(min_length=1)


class IssueActionRequest(BaseModel):
    """Issue 级动作请求体（失败重试 / 继续 / 发布恢复 / verifier 接管）。"""

    plan_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{24}$")
    action: str = Field(min_length=1)
    # 绑定长度上限由 handler 校验（见 :func:`_validate_issue_action_bindings`），不写进
    # pydantic ``max_length``：接管契约把畸形/过期绑定统一承诺为 400（docs/guides/
    # agent-runner.md 的 take_over_verifier 段），模型层截断会被 FastAPI 变成 422。
    run_id: str | None = None
    head_sha: str | None = None
    lifecycle_stage: str | None = Field(default=None, max_length=64)
    executor: str | None = Field(default=None, max_length=64)


#: 绑定字段长度上限（与 run id / git SHA 的实际产生格式同级），超出即畸形请求。
_MAX_TAKEOVER_RUN_ID_LENGTH = 128
_MAX_TAKEOVER_HEAD_SHA_LENGTH = 64


def _validate_issue_action_bindings(request: IssueActionRequest) -> None:
    """把超长绑定挡在文档承诺的 400 里，同时保留进入存储前的长度护栏。

    Args:
        request: 已解析的 Issue 级动作请求体。

    Raises:
        HTTPException: 任一绑定字段超长（400，与缺绑定同一路径）。
    """
    binding_candidates: tuple[tuple[str, str | None, int], ...] = (
        ("run_id", request.run_id, _MAX_TAKEOVER_RUN_ID_LENGTH),
        ("head_sha", request.head_sha, _MAX_TAKEOVER_HEAD_SHA_LENGTH),
    )
    violations: list[str] = [
        f"{field_name} must be at most {max_length} characters."
        for field_name, field_value, max_length in binding_candidates
        if isinstance(field_value, str) and len(field_value) > max_length
    ]
    if violations:
        raise HTTPException(status_code=400, detail=" ".join(violations))


@router.post("/agent-runner/console/repositories/{repo_id}/actions")
def execute_console_repository_action(repo_id: str, request: RepositoryActionRequest) -> dict:
    """执行仓库级白名单动作。"""
    settings = load_fresh_agent_runner_settings()
    contexts = _resolve_contexts()
    try:
        spawn_cwd = resolve_console_spawn_cwd(repo_id, contexts)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    try:
        action_result = execute_repository_action(
            action=request.action,
            repo_id=repo_id,
            contexts=contexts,
            supervisor=create_process_supervisor(),
            store=create_console_store(),
            runner_command=settings.console.runner_command,
            spawn_cwd=spawn_cwd,
        )
    except ConsoleActionError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _serialize(action_result)


@router.post("/agent-runner/console/repositories/{repo_id}/issues/{issue_number}/actions")
def execute_console_issue_action(
    repo_id: str, issue_number: int, request: IssueActionRequest
) -> dict:
    """执行 Issue 级白名单动作。"""
    _validate_issue_action_bindings(request)
    if request.action == "apply_recovery_plan":
        from backend.api.routes.agent_runner_console_recovery import (
            RecoveryApplyRequest,
            apply_recovery,
        )

        if (
            not request.plan_id
            or issue_number <= 0
            or request.model_fields_set != {"action", "plan_id"}
        ):
            raise HTTPException(status_code=400, detail="请仅提交已预览的计划编号。")
        receipt = apply_recovery(
            repo_id,
            RecoveryApplyRequest(
                plans=[{"issue_number": issue_number, "plan_id": request.plan_id}]
            ),
        )["receipts"][0]
        if receipt["status"] == "conflict":
            raise HTTPException(status_code=409, detail=receipt["detail"])
        return receipt
    if request.plan_id is not None:
        raise HTTPException(status_code=400, detail="该动作不接受恢复计划。")
    settings = load_fresh_agent_runner_settings()
    contexts = _resolve_contexts()
    try:
        spawn_cwd = resolve_console_spawn_cwd(repo_id, contexts)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    process_runner = create_process_runner()
    heartbeat = None
    if request.action == "recover_failed_publish":
        from backend.api.cli_coordination import start_coordination_heartbeat

        heartbeat = start_coordination_heartbeat(
            contexts=contexts,
            github_client_factory=create_github_client,
            process_runner=process_runner,
            role="recover",
        )
    try:
        action_result = execute_issue_action(
            action=request.action,
            repo_id=repo_id,
            issue_number=issue_number,
            contexts=contexts,
            github_client_factory=create_github_client,
            supervisor=create_process_supervisor(),
            store=create_console_store(),
            runner_command=settings.console.runner_command,
            spawn_cwd=spawn_cwd,
            process_runner=process_runner,
            run_id=request.run_id,
            head_sha=request.head_sha,
            lifecycle_stage=request.lifecycle_stage,
            executor=request.executor,
        )
    except ConsoleActionError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    finally:
        if heartbeat is not None:
            heartbeat.stop()
    return build_issue_action_response(
        _serialize(action_result), action_result.takeover_http_status
    )


# ─────────────────────────────────────────────────────────────────────────────
# 统计与审计
# ─────────────────────────────────────────────────────────────────────────────

#: 完成度采用独立的两分钟缓存，避免每次监控同步都重查历史 Issue。
_STATS_CACHE_TTL_SECONDS = 120
_STATS_CACHE = TTLResponseCache(ttl_seconds=_STATS_CACHE_TTL_SECONDS)


@router.get("/agent-runner/console/stats/overview")
def get_console_stats_overview() -> dict:
    """各仓库的实时完成度统计（GitHub 口径，TTL 内直接返回缓存）。"""
    stats = _STATS_CACHE.get_or_build(
        "overview",
        lambda: build_completion_stats_overview(
            contexts=_resolve_contexts(),
            github_client_factory=create_github_client,
        ),
    )
    return {"repositories": [_serialize(entry) for entry in stats]}


@router.get("/agent-runner/console/stats/history")
def get_console_stats_history(repo_id: str | None = None, days: int = 30) -> dict:
    """本地运行历史的按天趋势（SQLite 口径）。"""
    trend = build_run_history_trend(store=create_console_store(), repo_id=repo_id, days=days)
    return {
        "repo_id": repo_id,
        "days": days,
        "trend": [_serialize(entry) for entry in trend],
    }


def _resolve_stats_period(
    *, start_date: date | None, end_date: date | None, days: int
) -> tuple[int, datetime | None]:
    """解析 Stats 诊断端点的天数窗口或显式 UTC 日期窗口。"""
    if (start_date is None) != (end_date is None):
        raise HTTPException(
            status_code=422,
            detail="start_date 和 end_date 必须同时提供。",
        )
    if start_date is None or end_date is None:
        return min(max(days, 1), 365), None
    if end_date < start_date:
        raise HTTPException(status_code=422, detail="end_date 不能早于 start_date。")
    window_days = (end_date - start_date).days + 1
    if window_days > 365:
        raise HTTPException(status_code=422, detail="统计区间最多为 365 天。")
    window_end = datetime.combine(end_date + timedelta(days=1), time.min, tzinfo=UTC)
    return window_days, window_end


@router.get("/agent-runner/console/stats/issues")
def get_console_issue_cost_stats(
    repo_id: str | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
    include_github: bool = True,
) -> dict:
    """组合 GitHub 当前状态与本地 Issue 执行及调用账本。"""
    if (start_date is None) != (end_date is None):
        raise HTTPException(
            status_code=422,
            detail="start_date 和 end_date 必须同时提供。",
        )
    if start_date is None or end_date is None:
        current_utc_date = datetime.now(UTC).date()
        end_date = current_utc_date
        start_date = current_utc_date - timedelta(days=29)
    if end_date < start_date:
        raise HTTPException(status_code=422, detail="end_date 不能早于 start_date。")
    if (end_date - start_date).days >= 365:
        raise HTTPException(status_code=422, detail="统计区间最多为 365 天。")

    start_at = datetime.combine(start_date, time.min, tzinfo=UTC)
    before_at = datetime.combine(end_date + timedelta(days=1), time.min, tzinfo=UTC)
    contexts = [
        context for context in _resolve_contexts() if repo_id is None or context.repo_id == repo_id
    ]
    ledger = build_issue_cost_ledger(
        store=create_console_store(),
        query=IssueCostQuery(repo_id=repo_id, start_at=start_at, before_at=before_at),
    )
    ledger_by_issue = {(entry.repo_id, entry.issue_number): entry for entry in ledger.entries}
    repositories = []
    for context in contexts:
        issue_status = None
        issue_status_error = None
        if include_github:
            try:
                issue_status = build_repository_issue_status(
                    context=context,
                    github_client=create_github_client(context.repo_path),
                )
            except Exception as exc:  # noqa: BLE001 - one repo lookup must not hide other repos.
                issue_status_error = str(exc)
            else:
                issue_status_error = issue_status.error

        tracked_issue_by_number = (
            {issue.issue_number: issue for issue in issue_status.issues}
            if issue_status is not None
            else {}
        )
        repository_history = {
            issue_number: history_entry
            for (history_repo_id, issue_number), history_entry in ledger_by_issue.items()
            if history_repo_id == context.repo_id
        }
        issue_numbers = sorted(
            set(tracked_issue_by_number) | set(repository_history),
            key=lambda issue_number: (
                repository_history[issue_number].executions[-1].started_at
                if issue_number in repository_history
                and repository_history[issue_number].executions
                else "",
                issue_number,
            ),
            reverse=True,
        )
        issue_rows = []
        status_counts = {
            "blocked": 0,
            "failed": 0,
            "in_progress": 0,
            "completed": 0,
        }
        for issue_number in issue_numbers:
            tracked_issue = tracked_issue_by_number.get(issue_number)
            history_entry = repository_history.get(issue_number)
            current_status = (
                tracked_issue.current_status if tracked_issue is not None else "unknown"
            )
            status_filters = (
                tracked_issue.status_filters if tracked_issue is not None else ("unknown",)
            )
            for status_filter in status_filters:
                if status_filter in status_counts:
                    status_counts[status_filter] += 1
            issue_rows.append(
                {
                    "repo_id": context.repo_id,
                    "repository_name": context.display_name,
                    "issue_number": issue_number,
                    "title": (
                        tracked_issue.title
                        if tracked_issue is not None
                        else (history_entry.issue_title if history_entry is not None else "")
                    ),
                    "issue_url": (
                        tracked_issue.issue_url
                        if tracked_issue is not None
                        else (history_entry.issue_url if history_entry is not None else None)
                    ),
                    "github_state": (
                        tracked_issue.github_state if tracked_issue is not None else "unknown"
                    ),
                    "current_status": current_status,
                    "status_filters": list(status_filters),
                    "period_run_count": (
                        len(history_entry.executions) if history_entry is not None else 0
                    ),
                    "totals": (
                        _serialize(history_entry.totals)
                        if history_entry is not None
                        else {
                            "input_tokens": 0,
                            "output_tokens": 0,
                            "cache_read_input_tokens": 0,
                            "cache_creation_input_tokens": 0,
                            "total_tokens": 0,
                            "usage_count": 0,
                        }
                    ),
                    "model_usage": (
                        _serialize(history_entry.model_usage) if history_entry is not None else []
                    ),
                    "executions": (
                        _serialize(history_entry.executions) if history_entry is not None else []
                    ),
                    "missing_usage_count": (
                        history_entry.missing_usage_count if history_entry is not None else 0
                    ),
                    "period_data_available": bool(
                        history_entry is not None and history_entry.executions
                    ),
                    "truncated": bool(history_entry and history_entry.truncated),
                }
            )
        repositories.append(
            {
                "repo_id": context.repo_id,
                "display_name": context.display_name,
                "github_available": include_github and issue_status_error is None,
                "github_error": issue_status_error,
                "github_truncated": bool(issue_status and issue_status.truncated),
                "issue_count": len(tracked_issue_by_number),
                "status_counts": status_counts,
                "issues": issue_rows,
                "unlinked_invocation_count": ledger.unlinked_counts_by_repo.get(context.repo_id, 0),
                "unlinked_missing_usage_count": ledger.unlinked_missing_usage_by_repo.get(
                    context.repo_id, 0
                ),
                "unlinked_model_usage": _serialize(
                    ledger.unlinked_by_repo.get(context.repo_id, ())
                ),
            }
        )
    return {
        "repo_id": repo_id,
        "start_date": start_date.isoformat(),
        "end_date": end_date.isoformat(),
        "repositories": repositories,
        "unlinked_invocation_count": ledger.unlinked_invocation_count,
        "truncated_run_history": ledger.truncated_run_history,
    }


@router.get("/agent-runner/console/stats/agent-performance")
def get_console_agent_performance_stats(
    repo_id: str | None = None,
    days: int = 30,
    start_date: date | None = None,
    end_date: date | None = None,
) -> dict:
    """按 attempt 与 run 最终结果返回 Agent 执行表现统计。

    ``days`` 会由 core 截断到 1–365 天，与其他 Stats 统计端点一致。
    """
    window_days, window_end = _resolve_stats_period(
        start_date=start_date,
        end_date=end_date,
        days=days,
    )
    stats = build_agent_performance_stats(
        store=create_console_store(),
        repo_id=repo_id,
        days=window_days,
        reference_now=window_end,
    )
    return _serialize(stats)


@router.get("/agent-runner/console/stats/prd-lifecycle")
def get_console_prd_lifecycle_stats(
    repo_id: str | None = None,
    days: int = 30,
    start_date: date | None = None,
    end_date: date | None = None,
) -> dict:
    """PRD 维度端到端统计（平均值 / 中位数 / P90 / 阻塞时长 / 阶段瓶颈 / 明细）。

    与 ``stats/history``（单次 runner 调用口径）刻意分开：本端点是完整 PRD
    生命周期口径，进行中记录与无法关联 PRD 的旧记录都明确披露、不进入完成
    分位数。窗口与仓库过滤语义与既有 Stats 页面一致（7/30/90 天）。
    """
    window_days, window_end = _resolve_stats_period(
        start_date=start_date,
        end_date=end_date,
        days=days,
    )
    stats = build_prd_lifecycle_stats(
        store=create_console_store(),
        repo_id=repo_id,
        days=window_days,
        now=window_end,
    )
    return _serialize(stats)


class ModelTokenPricingRequest(BaseModel):
    """单个模型的 USD / 百万 token 价格配置。"""

    model_id: str = Field(min_length=1, max_length=200)
    input_usd_per_million: FiniteFloat = Field(ge=0)
    output_usd_per_million: FiniteFloat = Field(ge=0)
    cache_read_usd_per_million: FiniteFloat = Field(ge=0)
    cache_creation_usd_per_million: FiniteFloat = Field(ge=0)


class UpdateModelPricingRequest(BaseModel):
    """整体替换模型价格清单的请求体。"""

    models: list[ModelTokenPricingRequest] = Field(max_length=100)


@router.get("/agent-runner/console/model-pricing")
def get_console_model_pricing() -> dict:
    """读取本机持久化的模型 token 价格设置。"""
    pricing_store = cast(IConsoleModelPricingStore, create_console_store())
    try:
        settings = get_model_pricing_settings(pricing_store)
    except ValueError as exc:
        raise HTTPException(status_code=500, detail=f"模型价格设置读取失败: {exc}") from exc
    return _serialize(settings)


@router.put("/agent-runner/console/model-pricing")
def update_console_model_pricing(request: UpdateModelPricingRequest) -> dict:
    """校验并保存本机模型 token 价格设置。"""
    pricing_store = cast(IConsoleModelPricingStore, create_console_store())
    try:
        settings = update_model_pricing_settings(
            pricing_store,
            models=[
                ModelTokenPricing(
                    model_id=model_price.model_id,
                    input_usd_per_million=model_price.input_usd_per_million,
                    output_usd_per_million=model_price.output_usd_per_million,
                    cache_read_usd_per_million=model_price.cache_read_usd_per_million,
                    cache_creation_usd_per_million=(model_price.cache_creation_usd_per_million),
                )
                for model_price in request.models
            ],
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"模型价格设置保存失败: {exc}") from exc
    return _serialize(settings)


@router.get("/agent-runner/console/audit")
def list_console_audit(limit: int = 100) -> dict:
    """倒序列出最近的审计条目。"""
    bounded_limit = min(max(limit, 1), 500)
    audits = create_console_store().list_recent_audits(limit=bounded_limit)
    return {"audits": [_serialize(entry) for entry in audits]}


# ─────────────────────────────────────────────────────────────────────────────
# 仓库 registry 管理
# ─────────────────────────────────────────────────────────────────────────────


class AddRepositoryRequest(BaseModel):
    """新增 registry 仓库条目的请求体。"""

    repo_id: str = Field(min_length=1)
    path: str = Field(min_length=1)
    display_name: str | None = None


class SetRepositoryEnabledRequest(BaseModel):
    """启停 registry 仓库条目的请求体。"""

    enabled: bool


class BatchAddRepositoryItem(BaseModel):
    """批量添加接口中的单个仓库项。"""

    repo_id: str = Field(min_length=1)
    path: str = Field(min_length=1)
    display_name: str | None = None


class BatchAddRepositoriesRequest(BaseModel):
    """批量添加 registry 仓库条目的请求体。"""

    repositories: list[BatchAddRepositoryItem]


@router.get("/agent-runner/console/context")
def get_console_context() -> dict:
    """返回 console 进程 cwd 匹配到的 registry 仓库。

    这是面板首屏默认仓库的事实来源：在哪个仓库目录敲 ``kc console``，前端就
    优先选中哪个仓库。cwd 匹配不上是正常状态（不在 git 仓库 / 未登记 / 停用），
    由 ``status`` 字段表达，因此不返回 4xx。
    """
    return _serialize(resolve_console_context(Path.cwd()))


@router.get("/agent-runner/console/version")
def get_console_version() -> dict:
    """返回后端当前运行的 KedaCode 版本。

    管理终端的「有新版本」提示要与自身版本比对：最新版本由前端查 PyPI 取得，
    而**当前**版本必须来自后端运行时——构建期注入会与实际安装的包漂移
    （``just console-sync`` 本地构建与已安装 wheel 未必同版本）。
    """
    plan = detect_upgrade_command()
    return {
        "version": resolve_keda_version(),
        "upgrade_command": plan.display if plan else None,
        "source": read_console_source_version(),
    }


@router.get("/agent-runner/repositories")
def list_console_repositories() -> dict:
    """列出 registry 的全部仓库条目（含路径存在性）。"""
    entries = list_registry_repositories(create_registry_editor())
    return {"repositories": [_serialize(entry) for entry in entries]}


@router.get("/agent-runner/repositories/browse")
def browse_console_directories(path: str | None = None) -> dict:
    """只读列举本机子目录，供控制台「选取仓库路径」使用。

    ``path`` 缺省时从用户主目录开始。只返回目录名与路径，不返回任何文件内容。
    """
    target_path = Path(path) if path else Path.home()
    try:
        result = browse_directories(path=target_path, editor=create_registry_editor())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _serialize(result)


@router.get("/agent-runner/repositories/discover")
def discover_console_repositories(scan_root: str) -> dict:
    """扫描本地目录，发现已初始化 KedaCode 的 git 仓库候选。"""
    try:
        entries = discover_repositories(
            scan_root=Path(scan_root),
            editor=create_registry_editor(),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"repositories": [_serialize(entry) for entry in entries]}


@router.post("/agent-runner/repositories", status_code=201)
def add_console_repository(request: AddRepositoryRequest) -> dict:
    """新增一个 registry 仓库条目（校验路径存在且为 git 仓库）。"""
    try:
        entry = add_registry_repository(
            editor=create_registry_editor(),
            repo_id=request.repo_id,
            path=request.path,
            display_name=request.display_name,
        )
    except RegistryValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    _audit_process_action(
        action="registry_add",
        repo_id=request.repo_id,
        detail=f"Added repository at {entry.path}.",
    )
    return _serialize(entry)


@router.post("/agent-runner/repositories/batch", status_code=201)
def batch_add_console_repositories(request: BatchAddRepositoriesRequest) -> dict:
    """批量添加 registry 仓库条目，已存在的 ID 自动跳过。"""
    editor = create_registry_editor()
    added: list[dict] = []
    skipped: list[str] = []
    errors: list[dict] = []

    for item in request.repositories:
        try:
            entry = add_registry_repository(
                editor=editor,
                repo_id=item.repo_id,
                path=item.path,
                display_name=item.display_name,
            )
        except RegistryValidationError as exc:
            error_message = str(exc)
            if "already exists" in error_message:
                skipped.append(item.repo_id)
                continue
            errors.append({"repo_id": item.repo_id, "detail": error_message})
            continue
        added.append(_serialize(entry))
        _audit_process_action(
            action="registry_add",
            repo_id=item.repo_id,
            detail=f"Added repository at {entry.path}.",
        )

    return {"added": added, "skipped": skipped, "errors": errors}


@router.patch("/agent-runner/repositories/{repo_id}")
def set_console_repository_enabled(repo_id: str, request: SetRepositoryEnabledRequest) -> dict:
    """启用或停用一个 registry 仓库条目。"""
    try:
        set_registry_repository_enabled(
            editor=create_registry_editor(),
            repo_id=repo_id,
            enabled=request.enabled,
        )
    except RegistryValidationError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    _audit_process_action(
        action="registry_set_enabled",
        repo_id=repo_id,
        detail=f"enabled={request.enabled}",
    )
    return {"repo_id": repo_id, "enabled": request.enabled}


@router.delete("/agent-runner/repositories/{repo_id}")
def remove_console_repository(repo_id: str) -> dict:
    """移除 registry 条目：先停常驻进程，再从 config.toml 删除条目。

    只移除注册。本地仓库目录（托管克隆与开发工作区）始终保留，只能由人工
    在外部删除。
    """
    editor = create_registry_editor()
    registered_ids = {entry.repo_id for entry in list_registry_repositories(editor)}
    if repo_id not in registered_ids:
        raise HTTPException(status_code=404, detail=f"Repository '{repo_id}' is not registered.")

    settings = load_fresh_agent_runner_settings()
    stop_result = stop_repository_persistent_processes(
        repo_id=repo_id,
        supervisor=create_process_supervisor(),
        stop_timeout_seconds=settings.console.stop_timeout_seconds,
    )
    try:
        removed_entry = remove_registry_repository(editor=editor, repo_id=repo_id)
    except RegistryValidationError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    _audit_process_action(
        action="registry_remove",
        repo_id=repo_id,
        detail=(
            f"Removed registry entry for {removed_entry.path}; "
            f"stopped {len(stop_result.stopped)} process(es), "
            f"{len(stop_result.failures)} stop failure(s)."
        ),
    )
    return {
        "repo_id": repo_id,
        "path": removed_entry.path,
        "stopped_processes": [record.process_id for record in stop_result.stopped],
        "stop_failures": [
            {"process_id": process_id, "detail": failure_detail}
            for process_id, failure_detail in stop_result.failures
        ],
    }


# ─────────────────────────────────────────────────────────────────────────────
# 监控同步设置（dashboard 本地快照的后台同步开关与节奏）
# ─────────────────────────────────────────────────────────────────────────────


class UpdateMonitorSettingsRequest(BaseModel):
    """更新全局监控同步设置的请求体。

    两个字段都必填：设置是"整体覆盖"语义，省略其中一个会被默认值静默改写，
    客户端必须显式给出开关与间隔。
    """

    sync_enabled: bool
    # 下限 5 分钟是配额约束：每轮同步会逐个 PRD 查 3~5 次 GitHub REST，再密就会
    # 挤占 daemon 与 kc 共用的 5000 次/小时额度。
    sync_interval_seconds: int = Field(
        ge=MONITOR_SYNC_INTERVAL_MIN_SECONDS,
        le=MONITOR_SYNC_INTERVAL_MAX_SECONDS,
    )


@router.get("/agent-runner/console/monitor/settings")
def get_console_monitor_settings() -> dict:
    """读取全局监控同步设置；无记录时回落到配置里的静态默认值。"""
    store = cast(IMonitorSnapshotStore, create_console_store())
    default_interval_seconds = (
        load_fresh_agent_runner_settings().console.monitor_sync_interval_seconds
    )
    settings = get_monitor_settings(store, default_interval_seconds=default_interval_seconds)
    snapshot = create_github_api_budget().snapshot()
    return {**_serialize(settings), **({"github_budget": snapshot} if snapshot else {})}


@router.patch("/agent-runner/console/monitor/settings")
def update_console_monitor_settings(request: UpdateMonitorSettingsRequest) -> dict:
    """保存全局同步设置并立即唤醒两条后台调度器重算等待时间。

    这份设置同时约束 dashboard 与 Backlog 的后台刷新节奏，因此两条循环都要
    唤醒：只唤醒 dashboard 的话，Backlog 仍会按旧间隔等待，用户看到的
    "已关闭周期刷新"要等到下一圈才生效。
    """
    store = cast(IMonitorSnapshotStore, create_console_store())
    try:
        settings = update_monitor_settings(
            store,
            sync_enabled=request.sync_enabled,
            sync_interval_seconds=request.sync_interval_seconds,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"保存同步设置失败: {exc}") from exc
    wake_monitor_scheduler()
    wake_backlog_scheduler()
    return _serialize(settings)
