"""Agent Runner 单 Issue 的输出与执行上下文路由。"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from backend.core.shared.interfaces.agent_runner import IGitHubClient, IProcessRunner
from backend.core.shared.interfaces.loop_memory import LoopMemoryView
from backend.core.shared.interfaces.loop_scheduler import ILoopStateStore
from backend.core.shared.interfaces.runner_console import (
    IRunHistoryStore,
    PrdLifecycleEventRecord,
)
from backend.core.shared.interfaces.runner_live_view import IRunnerLiveView
from backend.core.shared.models.agent_runner import IssueSummary
from backend.core.shared.models.agent_runner_progress import RunProgressEvent
from backend.core.use_cases.agent_invocation_tracing import (
    bound_invocation_trace_context,
    build_invocation_trace_context,
)
from backend.core.use_cases.agent_runner_lifecycle_progress import lifecycle_progress_scope
from backend.core.use_cases.loop_memory import (
    bound_loop_memory_view,
    register_active_loop_memory_run,
)
from backend.core.use_cases.agent_runner_output_routing import (
    _OutputRoutedProcessRunner,
    issue_output_routing,
)

_logger = logging.getLogger("backend.core.use_cases.agent_runner_orchestration_runtime")


@dataclass(frozen=True)
class _IssueRoutingContext:
    """单个 Issue 执行时的输出路由与观测上下文（同一轮内所有 Issue 共用）。"""

    effective_repo_id: str
    log_base: Path
    output_view: IRunnerLiveView
    console_sink: Callable[[str], None] | None
    github_client: IGitHubClient
    process_runner: IProcessRunner
    run_history_store: IRunHistoryStore | None
    progress_callback: Callable[[RunProgressEvent], None] | None
    process_kwargs: dict[str, Any]
    process_issue: Callable[..., int]


def _mirror_to_console(chunk: str) -> None:
    """把串行执行的 Issue 输出镜像到启动终端。"""
    print(chunk, end="", flush=True)


def _process_routed_issue(
    issue_and_kind: tuple[IssueSummary, str],
    *,
    routing: _IssueRoutingContext,
) -> int:
    """在输出路由与观测上下文里处理一个 Issue；路由自身的异常按失败返回。"""
    issue, issue_kind = issue_and_kind
    try:
        # 持锁到执行线程收尾，包含发布后监督异常时写入的终态。
        with routing.github_client.issue_supervision_lock(issue.number) as owns_issue:
            if not owns_issue:
                _logger.info(
                    "Issue #%d already has a local workflow owner; skipping.", issue.number
                )
                return 0
            with issue_output_routing(
                repo_id=routing.effective_repo_id,
                issue_number=issue.number,
                log_base=routing.log_base,
                output_view=routing.output_view,
                console_sink=routing.console_sink,
            ) as sink:
                scoped_runner = _OutputRoutedProcessRunner(routing.process_runner, sink)

                def emit_issue_progress(
                    progress_record: PrdLifecycleEventRecord | RunProgressEvent,
                ) -> None:
                    if routing.progress_callback is None:
                        return
                    if isinstance(progress_record, RunProgressEvent):
                        routing.progress_callback(progress_record)
                        return
                    progress_detail_by_event = {
                        "started": "正在开始实现 Issue；当前由 Agent 自动处理中",
                        "claimed": "已取得 Issue 执行权，准备开始实现",
                        "attempt": "实现 Agent 正在处理当前 Issue",
                        "retry": "上一步失败，runner 正在准备自动修复或重试",
                        "recovered": "自动恢复完成，继续执行后续检查",
                        "validation_started": "正在运行仓库验证命令",
                        "validation_failed": "本地检查失败，runner 正准备自动修复",
                        "validation_passed": "本地检查通过，继续交付流程",
                        "review_started": "正在进行独立审查",
                        "review_passed": "独立审查通过",
                        "implementation_completed": "本次 Issue 处理已完成",
                        "blocked": "任务遇到阻塞，需要人工检查",
                        "deferred": "任务已延期，等待外部条件恢复",
                        "failed": "任务失败，需检查原因并决定后续处理",
                    }
                    routing.progress_callback(
                        RunProgressEvent(
                            repo_id=routing.effective_repo_id,
                            issue_number=issue.number,
                            lifecycle_event=progress_record.event_type,
                            phase=progress_record.phase,
                            status=progress_record.status,
                            occurred_at=progress_record.occurred_at,
                            detail=progress_detail_by_event.get(
                                progress_record.event_type,
                                "Issue 生命周期状态已更新",
                            ),
                            needs_human=progress_record.status in {"blocked", "deferred"},
                        )
                    )

                progress_sink = (
                    emit_issue_progress if routing.progress_callback is not None else None
                )
                trace_context = build_invocation_trace_context(
                    repo_id=routing.effective_repo_id,
                    issue_number=issue.number,
                    run_history_store=routing.run_history_store,
                )
                loop_view: LoopMemoryView | None = None
                process_kwargs = dict(routing.process_kwargs)
                for internal_option in ("prd_target", "takeover_requested", "aggregate_pr"):
                    process_kwargs.pop(internal_option, None)
                loop_state_store = process_kwargs.pop("loop_state_store", None)
                app_config = process_kwargs.get("config")
                memory_store = routing.run_history_store
                if (
                    trace_context is not None
                    and isinstance(loop_state_store, ILoopStateStore)
                    and memory_store is not None
                    and all(
                        callable(getattr(memory_store, name, None))
                        for name in (
                            "ensure_loop_memory_scope",
                            "get_loop_memory_view",
                            "register_loop_memory_run",
                        )
                    )
                    and getattr(getattr(app_config, "memory", None), "enabled", False)
                ):
                    try:
                        registered = register_active_loop_memory_run(
                            store=memory_store,  # type: ignore[arg-type]
                            loop_state_store=loop_state_store,
                            repo_id=routing.effective_repo_id,
                            issue_number=issue.number,
                            issue_url=issue.url,
                            run_id=trace_context.run_id,
                            started_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                            memory_enabled=True,
                        )
                        if registered is not None:
                            _, loop_view = registered
                    except Exception as memory_exc:  # noqa: BLE001 - 记忆是交付旁路。
                        _logger.warning(
                            "Loop memory pre-registration failed for Issue #%d: %s",
                            issue.number,
                            memory_exc,
                        )
                with bound_invocation_trace_context(trace_context):
                    with bound_loop_memory_view(loop_view):
                        with lifecycle_progress_scope(progress_sink):
                            if issue_kind == "ready" and not routing.process_kwargs.get(
                                "prd_target"
                            ):
                                from backend.core.use_cases.agent_runner_factory import (
                                    create_workflow_definition_service,
                                )
                                from backend.core.use_cases.workflow_selection import (
                                    resolve_issue_workflow,
                                    start_selected_issue_workflow,
                                )

                                try:
                                    workflow_selection = resolve_issue_workflow(
                                        repository_root=Path(routing.process_kwargs["repo_path"]),
                                        config=process_kwargs["config"],
                                        issue=issue,
                                        github_client=routing.github_client,
                                        definition_service=create_workflow_definition_service(),
                                    )
                                except (ValueError, FileNotFoundError) as exc:
                                    _logger.error(
                                        "Workflow selection failed for Issue #%d: %s",
                                        issue.number,
                                        exc,
                                    )
                                    return 1
                                if workflow_selection is not None:
                                    publish_stage = routing.process_kwargs.get("publish_stage")
                                    publish_stage_value = getattr(
                                        publish_stage, "value", publish_stage
                                    )
                                    if (
                                        routing.process_kwargs.get("aggregate_pr")
                                        or routing.process_kwargs.get("takeover_requested")
                                        or publish_stage_value != "normal"
                                    ):
                                        _logger.error(
                                            "Issue #%d selected workflow %s, which cannot be "
                                            "combined with aggregate, publish bypass, or takeover options.",
                                            issue.number,
                                            workflow_selection.definition.id,
                                        )
                                        return 1
                                    commit_result = scoped_runner.run(
                                        ["git", "rev-parse", "HEAD"],
                                        cwd=Path(routing.process_kwargs["repo_path"]),
                                        check=False,
                                    )
                                    current_commit = (
                                        commit_result.stdout.strip()
                                        if commit_result.return_code == 0
                                        else None
                                    )
                                    return start_selected_issue_workflow(
                                        repository_id=routing.effective_repo_id,
                                        repository_root=Path(routing.process_kwargs["repo_path"]),
                                        config=process_kwargs["config"],
                                        issue=issue,
                                        github_client=routing.github_client,
                                        process_runner=scoped_runner,
                                        content_generator=process_kwargs.get("content_generator"),
                                        current_commit=current_commit,
                                        selection=workflow_selection,
                                    )
                            return routing.process_issue(
                                issue,
                                issue_kind,
                                github_client=routing.github_client,
                                process_runner=scoped_runner,
                                output_view=routing.output_view,
                                **process_kwargs,
                            )
    except Exception as exc:  # noqa: BLE001 - 单个 Issue 的 I/O 不应中断本轮。
        _logger.error("Output routing failed for Issue #%d: %s", issue.number, exc)
        return 1
