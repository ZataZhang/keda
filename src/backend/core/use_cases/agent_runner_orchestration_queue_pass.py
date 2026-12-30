"""Agent Runner 的队列发现和单轮派发。"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from functools import partial

from backend.core.shared.models.agent_labels import is_human_controlled
from backend.core.shared.interfaces.runner_live_view import NoOpRunnerLiveView
from backend.core.use_cases import agent_runner_orchestration_runtime as runtime
from backend.core.use_cases.agent_runner_claim_lease import can_resume_running_issue
from backend.core.use_cases.agent_runner_batch_aggregate_queue import (
    AggregateQueueCompletionRequest,
    check_aggregate_candidate_shortfall,
    complete_aggregate_queue,
    log_aggregate_dry_run_preview,
)
from backend.core.use_cases.agent_runner_dependencies import (
    can_resume_delivery,
    clear_dependency_waiting,
    evaluate_dependencies,
    mark_dependency_waiting,
    parse_dependency_marker,
)
from backend.core.use_cases.agent_runner_lifecycle import (
    LifecycleEventType,
    parse_lifecycle_detail,
    record_lifecycle_event,
    resolve_lifecycle_prd_path,
)
from backend.core.use_cases.agent_runner_orchestrate import (
    _READY_DISCOVERY_LIMIT,
    IssueSummary,
    _guard_blocked_issue_has_resolution,
    _guard_running_issue_is_rework,
    _logger,
)
from backend.core.use_cases.agent_runner_orchestration_models import (
    RunOnceRequest,
)
from backend.core.use_cases.agent_runner_orchestration_routing import (
    issue_routing_context,
    _process_routed_issue,
)
from backend.core.use_cases.agent_runner_workflow import issue_matches_claim_authors
from backend.core.use_cases.agent_runner_queue import issue_priority, sort_ready_issues
from backend.core.use_cases.agent_runner_worktree_probe import _read_issue_worktree_head
from backend.core.use_cases.backlog_concurrency import count_live_running_issues
from backend.core.use_cases.run_target_admission import has_non_ready_workflow_label


def _is_same_head_blocked_in_history(
    request: RunOnceRequest,
    issue: IssueSummary,
    repo_id: str,
) -> bool:
    """判断最近一次同提交阻塞是否仍需等待人工介入。"""
    store = request.run_history_store
    if store is None:
        return False
    try:
        terminal_event = store.get_latest_lifecycle_terminal(
            repo_id=repo_id, issue_number=issue.number
        )
    except Exception:  # noqa: BLE001 - 旁路账本故障时保留原有恢复路径。
        _logger.debug("Could not read terminal history for Issue #%d", issue.number, exc_info=True)
        return False
    if terminal_event is None or terminal_event.event_type != LifecycleEventType.BLOCKED.value:
        return False
    blocked_head_sha = parse_lifecycle_detail(terminal_event.detail_json).get("head_sha")
    if not blocked_head_sha or blocked_head_sha != _read_issue_worktree_head(
        request.repo_path, issue, request.config, request.process_runner
    ):
        return False

    try:
        blocked_at = datetime.fromisoformat(terminal_event.occurred_at)
        resolution_comments = request.github_client.list_issue_comment_records(
            issue.number,
            trusted_only=True,
            require_success=True,
        )
        if (
            _guard_blocked_issue_has_resolution(
                issue,
                request.github_client,
                comments=[
                    comment.body
                    for comment in resolution_comments
                    if comment.updated_at > blocked_at
                ],
            )
            is not None
        ):
            return False
    except Exception:  # noqa: BLE001 - 无法确认解阻时保留最近的阻塞事实。
        _logger.debug("Could not confirm resolution for Issue #%d", issue.number, exc_info=True)
    return True


def run_queue_pass(request: RunOnceRequest) -> int:
    """执行一次轮询处理。

    调度入口在每次轮询间隔调用本函数。
    发现并处理 ready 和 running 状态的 Issue。

    Issue 发现逻辑：
    1. 扫描 ready 标签的 Issue，跳过依赖未满足的条目后最多处理
       ``max(max_issues, concurrency)`` 个
    2. 对 remaining 配额，从 running 标签 Issue 中筛选候选：
       - 有 rework 标记 → running_rework
       - 有已就绪的本地 commit → running_publish_recovery
       - 否则跳过

    并发处理：``concurrency <= 1`` 时逐个串行处理（与历史行为逐字节一致）；
    ``concurrency > 1`` 时用线程池同一轮并行处理多个 Issue，每个 Issue 的
    agent 输出经 ``output_view`` 与每 Issue 日志文件分流，互不交错。

    Args:
        request: 本轮调度配置、运行依赖和目标 Issue。

    Returns:
        退出码（0 成功，1 有 Issue 处理失败）
    """
    from backend.core.use_cases.run_agent_once import run_preflight_checks

    repo_path = request.repo_path
    config = request.config
    dry_run = request.dry_run
    agent = request.agent
    max_issues = request.max_issues
    github_client = request.github_client
    process_runner = request.process_runner
    run_history_store = request.run_history_store
    run_trigger = request.run_trigger
    repo_id = request.repo_id
    concurrency = request.concurrency
    output_view = request.output_view
    effective_repo_id = repo_id or repo_path.name

    if not dry_run:
        try:
            run_preflight_checks(repo_path, config, process_runner)
        except Exception as exc:  # noqa: BLE001 - report preflight failure cleanly.
            _logger.error("Agent runner preflight failed: %s", exc)
            return 1

    # Realistic Validation 软门禁：维护 review 阶段 Issue 的勾选状态
    # label、重置过期签收并清理已关闭 Issue 的证据分支。
    # 与 Issue 领取相互独立，失败不影响本轮处理。
    if not dry_run:

        def _on_validation(
            validation_issue: IssueSummary,
            event_type: LifecycleEventType,
            event_key: str,
            detail: dict,
        ) -> None:
            record_lifecycle_event(
                store=run_history_store,
                repo_id=effective_repo_id,
                prd_path=resolve_lifecycle_prd_path(validation_issue),
                issue_number=validation_issue.number,
                trigger=run_trigger,
                event_type=event_type,
                actor="validation_gate",
                event_key=event_key,
                detail=detail,
            )

        try:
            runtime.process_validation_gate(
                repo_id=request.repo_id,
                repo_path=repo_path,
                config=config,
                github_client=github_client,
                process_runner=process_runner,
                on_validation=_on_validation,
            )
        except Exception as gate_exc:  # noqa: BLE001 - gate must not break polling.
            _logger.error("Validation gate pass failed: %s", gate_exc)

    # 发现 ready Issue。并行时单轮领取上限抬到 max(max_issues, concurrency)，
    # 使单独一个 --concurrency N 即可领到并跑 N 个，无需另调 --max-issues。
    # 定向模式（target_issue 非 None）只保留目标 Issue：直接 get_issue 取最新
    # 状态，按标签决定它进入哪条候选通道；其余 ready/running/blocked Issue
    # 一律不动。
    effective_max_issues = max(max_issues, concurrency)
    # daemon 补位模式：本轮能接的 Issue 数 = 并行上限 − 本机在执行数；本机在执行的
    # Issue 在下面所有通道里都被跳过，保证同一个 Issue 只由一个线程推进。
    execution_slots = request.execution_slots
    in_flight_numbers: frozenset[int] = frozenset()
    if execution_slots is not None:
        in_flight_numbers = execution_slots.in_flight_issue_numbers()
        effective_max_issues = max(0, concurrency - len(in_flight_numbers))
    excluded_issue_numbers = in_flight_numbers | request.workflow_issues
    if request.target_issue in request.workflow_issues:
        _logger.info("Issue #%d already belongs to a persisted workflow.", request.target_issue)
        return 1
    ready_discovery_limit = max(effective_max_issues, _READY_DISCOVERY_LIMIT)
    target_issue_number = request.target_issue
    target_issue_summary: IssueSummary | None = None
    if target_issue_number is not None:
        try:
            target_issue_summary = github_client.get_issue(target_issue_number)
        except Exception as exc:  # noqa: BLE001 - 目标取不到即无候选可处理。
            _logger.error("Targeted Issue #%d could not be fetched: %s", target_issue_number, exc)
            return 1

    if (
        target_issue_summary is not None
        and config.labels.failed in target_issue_summary.labels
        and not dry_run
    ):
        from backend.core.use_cases.cross_repo_candidate_policy import is_cross_repo_stack

        target_decl = parse_dependency_marker(target_issue_summary.body)
        if is_cross_repo_stack(target_decl):
            assert target_decl is not None
            target_verdict = evaluate_dependencies(target_decl, github_client, config.labels)
            if not target_verdict.satisfied:
                from backend.core.use_cases.cross_repo_candidate_gates import (
                    reconcile_cross_repo_stack_pause,
                )

                reconcile_cross_repo_stack_pause(
                    repo_path, target_issue_summary, github_client, process_runner
                )
                github_client.edit_issue_labels(
                    target_issue_number,
                    add=[config.labels.ready, config.labels.waiting],
                    remove=[config.labels.failed, config.labels.running],
                )
                mark_dependency_waiting(
                    issue=github_client.get_issue(target_issue_number),
                    verdict=target_verdict,
                    github_client=github_client,
                    labels_config=config.labels,
                    dry_run=False,
                )
                _logger.info(
                    "Issue #%d cross-repo stack failed attempt paused on live dependency gate.",
                    target_issue_number,
                )
                return 0
            github_client.edit_issue_labels(
                target_issue_number,
                remove=[config.labels.failed],
                add=[config.labels.ready],
            )
            target_issue_summary = github_client.get_issue(target_issue_number)

    if target_issue_summary is not None:
        if is_human_controlled(target_issue_summary.labels):
            _logger.info("Issue #%d 已由人工接管。", target_issue_number)
            return 1
        # 显式定向不再要求就绪标记：人点名即准入，没标记的 Issue 直接进 ready 通道
        # （也正因为没标记，别的机器的守护进程不会来抢）。已经带有其他 durable
        # workflow 状态（review / failed / supervising 等）的目标仍按原通道处理，
        # 不被放宽成「当新任务重跑」。守护进程侧（无 target）判定逐字不变。
        ready_issues = (
            [target_issue_summary]
            if not has_non_ready_workflow_label(target_issue_summary.labels, config)
            else []
        )
    else:
        ready_issues = [
            issue
            for issue in github_client.list_ready_issues(config.labels.ready, ready_discovery_limit)
            if issue.number not in excluded_issue_numbers
            and not is_human_controlled(issue.labels)
            and issue_matches_claim_authors(issue, config, github_client=github_client)
        ]
        if request.pass_activity is not None:
            # 仅剩等待上游的任务时允许空闲退避，仍在每次轮询中重新计算依赖。
            request.pass_activity.ready_found = sum(
                config.labels.waiting not in issue.labels for issue in ready_issues
            )

    # 统一并发闸门：仅当调用方解析出生效上限且非定向模式时约束 ready 通道的
    # 新认领。running / blocked / cleanup 通道处理的是已在途或恢复性工作，
    # 不新增并发，保持原配额。计数失败按 fail-closed 处理：本轮不认领新 Issue，
    # 宁可不跑也不超发。
    ready_claim_budget = effective_max_issues
    running_count_failed = False
    live_running_count_for_budget = 0
    live_running_count: int | None = None
    if request.execution_ceiling is not None and target_issue_summary is None:
        ceiling = request.execution_ceiling
        try:
            live_running_count = count_live_running_issues(
                github_client,
                config.labels.running,
                ceiling,
            )
            # 标签更新有延迟：本机刚提交的 Issue 可能还没带上 running 标签。
            live_running_count_for_budget = max(live_running_count, len(in_flight_numbers))
        except Exception as count_exc:  # noqa: BLE001 - 计数失败即不认领（fail-closed）。
            _logger.warning(
                "Failed to count live '%s' Issues for the concurrency ceiling: %s; "
                "claiming zero new Issues this pass (fail-closed).",
                config.labels.running,
                count_exc,
            )
            running_count_failed = True
            live_running_count_for_budget = ceiling
        ready_claim_budget = min(
            effective_max_issues,
            max(0, ceiling - live_running_count_for_budget),
        )
        running_count_label = (
            "unknown"
            if live_running_count is None
            else (
                f"at least {live_running_count}"
                if live_running_count > ceiling
                else str(live_running_count)
            )
        )
        _logger.info(
            "Concurrency ceiling: ceiling=%d running=%s ready_budget=%d",
            ceiling,
            running_count_label,
            ready_claim_budget,
        )

    processed_count = 0
    ready_claimed_count = 0
    issues_to_process: list[tuple[IssueSummary, str]] = []

    probe_cache: dict = {}
    for issue in sort_ready_issues(ready_issues):
        if len(issues_to_process) >= effective_max_issues:
            break
        declaration = parse_dependency_marker(issue.body)
        if (
            "direct-pr" in issue.labels or declaration is not None
        ) and runtime._has_published_direct_pr_handoff(github_client, issue):
            issues_to_process.append((issue, "direct_pr_cleanup"))
            processed_count += 1
            continue
        if ready_claimed_count >= ready_claim_budget:
            continue
        if declaration is not None:
            verdict = evaluate_dependencies(
                declaration, github_client, config.labels, probe_cache=probe_cache
            )
            if not verdict.satisfied:
                if not dry_run:
                    from backend.core.use_cases.cross_repo_candidate_gates import (
                        reconcile_cross_repo_stack_pause,
                    )
                    from backend.core.use_cases.cross_repo_candidate_policy import (
                        is_cross_repo_stack,
                    )

                    if is_cross_repo_stack(declaration):
                        reconcile_cross_repo_stack_pause(
                            repo_path, issue, github_client, process_runner
                        )
                mark_dependency_waiting(
                    issue=issue,
                    verdict=verdict,
                    github_client=github_client,
                    labels_config=config.labels,
                    dry_run=dry_run,
                )
                if dry_run:
                    _logger.info(
                        "DRY RUN: Issue #%d blocked by dependencies: %s",
                        issue.number,
                        ", ".join(
                            f"{b.blocker_type}:{b.target}({b.current_state})"
                            for b in verdict.blockers
                        ),
                    )
                continue
            if request.pass_activity is not None and config.labels.waiting in issue.labels:
                request.pass_activity.ready_found += 1
            clear_dependency_waiting(
                issue=issue,
                github_client=github_client,
                labels_config=config.labels,
                dry_run=dry_run,
            )
        issues_to_process.append((issue, "ready"))
        processed_count += 1
        ready_claimed_count += 1

    # 发现 running Issue（使用剩余配额）；定向模式只考虑目标 Issue。
    remaining = effective_max_issues - processed_count
    if remaining > 0:
        if target_issue_summary is not None:
            running_candidates = (
                [target_issue_summary]
                if config.labels.running in target_issue_summary.labels
                else []
            )
        else:
            # 启用账本时扩大候选窗口，避免队首熔断长期挡住后续可恢复的 Issue。
            running_discovery_limit = (
                ready_discovery_limit if run_history_store is not None else remaining
            )
            try:
                running_candidates = github_client.list_review_candidate_issues(
                    [config.labels.running], running_discovery_limit + len(excluded_issue_numbers)
                )
            except Exception as discovery_exc:
                if not running_count_failed:
                    raise
                _logger.warning(
                    "Could not query '%s' recovery candidates after the running-count "
                    "failure (%s); retrying with a bounded open-Issue scan.",
                    config.labels.running,
                    discovery_exc,
                )
                try:
                    open_issues = github_client.list_issues_by_label(
                        None, _READY_DISCOVERY_LIMIT, state="open"
                    )
                    running_candidates = [
                        issue for issue in open_issues if config.labels.running in issue.labels
                    ][:running_discovery_limit]
                except Exception as fallback_exc:  # noqa: BLE001 - preserve the daemon pass.
                    _logger.warning(
                        "Could not discover in-flight '%s' recovery candidates after the "
                        "running-count failure (%s); skipping running recovery this pass.",
                        config.labels.running,
                        fallback_exc,
                    )
                    running_candidates = []
        from backend.core.use_cases.coordination_heartbeat import active_coordination_heartbeat

        heartbeat = active_coordination_heartbeat()
        for issue in running_candidates:
            if is_human_controlled(issue.labels) or issue.number in excluded_issue_numbers:
                continue
            if target_issue_summary is None and not issue_matches_claim_authors(
                issue, config, github_client=github_client
            ):
                continue
            if len(issues_to_process) >= effective_max_issues:
                break
            if _self_fence_waiting_for_lease(effective_repo_id, issue.number):
                _logger.info(
                    "Skipping Issue #%d: self-fenced claim is waiting for the full lease to expire.",
                    issue.number,
                )
                continue
            if heartbeat is not None and target_issue_summary is None:
                try:
                    if config.labels.human_review in issue.labels or not can_resume_running_issue(
                        github_client, issue.number, heartbeat.machine_id
                    ):
                        continue
                except Exception as exc:  # noqa: BLE001 - 归属不明时仅推迟当前任务。
                    _logger.warning("Cannot verify running Issue #%d: %s", issue.number, exc)
                    continue
            if runtime._has_published_direct_pr_handoff(github_client, issue):
                issues_to_process.append((issue, "direct_pr_cleanup"))
                continue
            if not can_resume_delivery(issue, github_client, config.labels):
                continue
            is_rework, marker = _guard_running_issue_is_rework(issue, config, github_client)
            if is_rework and marker is not None:
                issues_to_process.append((issue, "running_rework"))
            elif runtime._has_existing_local_commit_ready_for_publish(
                issue=issue,
                repo_path=repo_path,
                config=config,
                process_runner=process_runner,
            ) or runtime._worktree_needs_rebase_recovery(
                issue=issue,
                repo_path=repo_path,
                config=config,
                process_runner=process_runner,
            ):
                if target_issue_summary is None and _is_same_head_blocked_in_history(
                    request, issue, effective_repo_id
                ):
                    _logger.info(
                        "Skipping Issue #%d in %s: same-HEAD blocked history. "
                        "Waiting for a new commit, a resolution, or kc run --issue %d.",
                        issue.number,
                        effective_repo_id,
                        issue.number,
                    )
                    continue
                issues_to_process.append((issue, "running_publish_recovery"))
            else:
                _logger.info(
                    "Skipping Issue #%d with label %s: no rework marker, no clean "
                    "local commit ready to publish, and no recoverable "
                    "rebase/detached worktree.",
                    issue.number,
                    config.labels.running,
                )

    # 发现 blocked Issue（使用剩余配额）；定向模式只考虑目标 Issue。
    remaining = effective_max_issues - len(issues_to_process)
    if remaining > 0:
        if target_issue_summary is not None:
            blocked_candidates = (
                [target_issue_summary]
                if config.labels.blocked in target_issue_summary.labels
                else []
            )
        else:
            blocked_candidates = github_client.list_review_candidate_issues(
                [config.labels.blocked], remaining
            )
        for issue in blocked_candidates:
            if is_human_controlled(issue.labels) or issue.number in excluded_issue_numbers:
                continue
            if target_issue_summary is None and not issue_matches_claim_authors(
                issue, config, github_client=github_client
            ):
                continue
            marker = _guard_blocked_issue_has_resolution(issue, github_client)
            if marker is not None:
                issues_to_process.append((issue, "blocked_resolution"))
            elif runtime._has_published_direct_pr_handoff(github_client, issue):
                issues_to_process.append((issue, "direct_pr_cleanup"))
            else:
                _logger.info(
                    "Skipping Issue #%d with label %s: no blocked_resolution_requested marker.",
                    issue.number,
                    config.labels.blocked,
                )

    # Direct PR 的标签删除与最终轮次标记是两个远端写入。若进程在删除标签并切到
    # review 后退出，未完成的轮次只能从 review 队列找回；此通道只允许已发布同轮 PR
    # 的清理流程，不会重新进入实现或发布图。
    remaining = effective_max_issues - len(issues_to_process)
    if remaining > 0 and target_issue_summary is None:
        review_candidates = github_client.list_review_candidate_issues(
            list(dict.fromkeys((config.labels.review, config.labels.human_review))), remaining
        )
        for issue in review_candidates:
            if (
                is_human_controlled(issue.labels)
                or issue.number in excluded_issue_numbers
                or not issue_matches_claim_authors(issue, config, github_client=github_client)
            ):
                continue
            if len(issues_to_process) >= effective_max_issues:
                break
            if runtime._has_published_direct_pr_handoff(github_client, issue):
                issues_to_process.append((issue, "direct_pr_cleanup"))

    if request.aggregate_pr:
        candidate_shortfall_exit_code = check_aggregate_candidate_shortfall(len(issues_to_process))
        if candidate_shortfall_exit_code is not None:
            return candidate_shortfall_exit_code

    if not issues_to_process:
        _logger.info(
            "No open Issues found with label %s, eligible running rework, or blocked resolution.",
            config.labels.ready,
        )
        return 0

    # DRY RUN：仅列出将处理的 Issue，不实际处理（串行、零副作用）。
    if dry_run:
        if request.aggregate_pr:
            log_aggregate_dry_run_preview([issue for issue, _ in issues_to_process])
        # 定向模式的候选来自 get_issue（单个目标），不是 ready 列表的 limit 宽度，
        # 因此不能套用同一句「覆盖 N 个候选」的措辞。
        if target_issue_summary is not None:
            _logger.info(
                "DRY RUN: targeted mode covers Issue #%d only (no ready-list discovery).",
                target_issue_number,
            )
        else:
            _logger.info(
                "DRY RUN: ready Issue ordering covers the %d candidates returned by GitHub.",
                ready_discovery_limit,
            )
        for issue, issue_kind in issues_to_process:
            selected_agent = runtime.choose_agent(issue, config, agent)
            from backend.core.use_cases.workflow_selection import select_queue_workflow

            try:
                selection = select_queue_workflow(request, issue, issue_kind)
                workflow_preview = f" workflow={selection.definition.id} source={selection.source}"
            except Exception as selection_error:  # noqa: BLE001 - 预览明确显示冲突。
                workflow_preview = f" workflow-selection-error={selection_error}"
            _logger.info(
                "DRY RUN: would process Issue #%d (%s) with %s: %s [priority=%s]%s",
                issue.number,
                issue_kind,
                selected_agent,
                issue.title,
                issue_priority(issue) or "unset (after P3)",
                workflow_preview,
            )
            if issue_kind == "blocked_resolution":
                marker = _guard_blocked_issue_has_resolution(issue, github_client)
                if marker is None:
                    _logger.info(
                        "DRY RUN: Issue #%d blocked_resolution marker not found, skipping.",
                        issue.number,
                    )
        return 0

    # 串行（并行上限 1）时只有一个 Issue 在跑，它的输出同时镜像到启动终端；每个
    # Issue 的可见输出都落到 ``logs/agent-runner/issues/<repo_id>/`` 下的 per-Issue
    # 文件，行首带 ``[HH:MM:SS]``（Issue #223）。并行时输出分流到实时看板的独立列，
    # 互不交错。观测上下文绑在 contextvar 上，每个线程的调用身份天然隔离。
    is_serial = concurrency <= 1
    active_view = NoOpRunnerLiveView() if is_serial else (output_view or NoOpRunnerLiveView())
    routing = issue_routing_context(request, active_view, mirror=is_serial)
    process_routed = partial(_process_routed_issue, routing=routing)

    # daemon 补位模式：提交到常驻执行名单后立即返回，下一次轮询再清理与补位。
    # 实时看板随 daemon 进程存活，不在这里关闭。
    if execution_slots is not None:
        for issue, issue_kind in issues_to_process:
            execution_slots.submit(issue.number, partial(process_routed, (issue, issue_kind)))
        return 0

    if is_serial:
        results = [process_routed(item) for item in issues_to_process]
    else:
        try:
            with ThreadPoolExecutor(max_workers=concurrency) as pool:
                results = list(pool.map(process_routed, issues_to_process))
        finally:
            active_view.close()
    return complete_aggregate_queue(
        AggregateQueueCompletionRequest(
            run_request=request,
            issue_numbers=tuple(issue.number for issue, _ in issues_to_process),
            exit_codes=tuple(results),
        )
    )


def _self_fence_waiting_for_lease(repo_id: str, issue_number: int) -> bool:
    """本机已自停但完整租期未核销时，禁止运行中的 Issue 被提前接手。"""
    from backend.core.use_cases.coordination_heartbeat import active_coordination_heartbeat

    heartbeat = active_coordination_heartbeat()
    if heartbeat is None:
        return False
    return heartbeat.exited_self_fence(repo_id=repo_id, issue_number=issue_number) is not None
