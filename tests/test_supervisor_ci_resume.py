"""普通发布等待 CI 的接续回归。"""

from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock

import pytest

from backend.core.shared.models.agent_runner import (
    AppConfig,
    CommandResult,
    PullRequestContext,
    RepositoryRunContext,
)
from backend.core.use_cases import supervisor_ci_resume as resume
from backend.engines.agent_runner import workflow_capability_supervision as supervisor
from backend.core.use_cases import agent_runner_worktree_probe as probe
from backend.core.use_cases.agent_runner_events import (
    format_event_marker,
    parse_latest_event_marker,
)
from backend.core.use_cases.daemon_execution_slots import DaemonExecutionSlots
from backend.core.use_cases.issue_workspace import resolve_issue_branch
from backend.core.use_cases.pr_supervision_nodes import PrSupervisionDecision
from tests.conftest import FakeGitHubClient, FakeProcessRunner
from backend.core.use_cases import agent_runner_factory, pr_supervision_nodes, pr_supervisor
from backend.core.use_cases.agent_runner_supervisor import supervision_graph
from backend.core.use_cases.workflow_execution import (
    WorkflowExecutionService,
    WorkflowExecutionOutcome,
    WorkflowInvocationPlan,
)
from backend.engines.agent_runner.workflow_capabilities import workflow_capability_catalog
from backend.infrastructure.persistence.console_store_workflows import SqliteWorkflowRunStore


@pytest.fixture
def waiting(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """模拟 #601 的旧评论，初次快照缺少 checks_state。"""
    config = AppConfig()
    client = FakeGitHubClient()
    client.set_issue_labels(601, [config.labels.supervising])
    issue = client.get_issue(601)
    client.set_list_issues_by_label_result([issue])
    branch = resolve_issue_branch(tmp_path, issue)
    pr = PullRequestContext(
        "https://github.com/example/repo/pull/604",
        branch,
        "a" * 40,
        "b" * 40,
        checks_state="SUCCESS",
        number=604,
    )
    client.set_pr_context(branch, pr)
    client.comment_issue(
        601,
        format_event_marker(
            phase="post_pr_supervisor", cycle=2, action="wait_for_checks", head_sha=pr.head_sha
        ),
    )
    context = RepositoryRunContext("example", "Example", tmp_path, config)
    monkeypatch.setattr(probe, "_find_worktree_path_for_issue", lambda *_: tmp_path)
    monkeypatch.setattr(resume, "autopilot_hold_blocks", lambda **_: False)
    monkeypatch.setattr(resume, "get_current_branch", lambda *_: branch)
    monkeypatch.setattr(resume, "get_head_sha", lambda *_: pr.head_sha)
    monkeypatch.setattr(resume, "has_changes", lambda *_: False)
    evaluate = Mock(
        return_value=PrSupervisionDecision(
            decision=supervisor.DECISION_APPROVED,
            summary="ok",
            head_sha=pr.head_sha,
            pr_branch=branch,
        )
    )
    monkeypatch.setattr(supervisor, "evaluate_pr_supervision_once", evaluate)
    slots = Mock(spec=DaemonExecutionSlots)
    slots.in_flight_issue_numbers.return_value = frozenset()
    return resume.SupervisorCiResume(context, client, Mock(), "auto"), client, pr, slots, evaluate


@pytest.mark.parametrize("state", ["SUCCESS", "FAILURE"])
def test_new_ci_evidence_resumes_supervision_once(waiting, state):
    """检查变化只触发监督，是否推进由监督结果决定。"""
    recovery, client, pr, slots, evaluate = waiting
    client.set_pr_context(pr.branch, replace(pr, checks_state=state))
    if state == "FAILURE":
        evaluate.return_value = replace(evaluate.return_value, decision=supervisor.DECISION_BLOCKED)
    recovery.schedule(slots, 1, frozenset())
    slots.submit.assert_called_once()
    number, callback = slots.submit.call_args.args
    assert number == 601
    assert callback() == 0
    assert callback() == 0
    evaluate.assert_called_once()
    assert evaluate.call_args.kwargs["pr_context"].checks_state == state
    labels = recovery.context.config.labels
    assert (labels.review if state == "SUCCESS" else labels.blocked) in client.get_issue(601).labels


@pytest.mark.parametrize(
    "case",
    [
        "pending",
        "unknown",
        "stale",
        "same",
        "busy",
        "workflow",
        "later",
        "held",
        "dirty",
        "moved",
        "closed",
        "lost_lock",
        "changed_event",
    ],
)
def test_resume_skips_unsafe_or_unchanged_candidates(waiting, case, monkeypatch):
    """锁前过滤无变化的任务，锁内复查并发变化。"""
    recovery, client, pr, slots, evaluate = waiting
    if case in {"pending", "unknown"}:
        client.set_pr_context(
            pr.branch, replace(pr, checks_state="PENDING" if case == "pending" else None)
        )
    if case == "stale":
        client.set_pr_context(pr.branch, replace(pr, head_sha="c" * 40))
    if case == "same":
        client.set_pr_context(pr.branch, replace(pr, checks_state="FAILURE"))
    if case in {"same", "later"}:
        client.comment_issue(
            601,
            format_event_marker(
                phase="post_pr_supervisor",
                cycle=3,
                action="wait_for_checks" if case == "same" else "approve_for_human_review",
                head_sha=pr.head_sha,
                checks_state="FAILURE" if case == "same" else None,
            ),
        )
    if case == "busy":
        slots.in_flight_issue_numbers.return_value = frozenset({601})
    recovery.schedule(slots, 1, frozenset({601}) if case == "workflow" else frozenset())
    if case in {"held", "dirty", "moved", "closed", "lost_lock", "changed_event"}:
        from contextlib import nullcontext

        monkeypatch.setattr(resume, "autopilot_hold_blocks", lambda **_: case == "held")
        monkeypatch.setattr(resume, "has_changes", lambda *_: case == "dirty")
        if case == "moved":
            client.set_pr_context(pr.branch, replace(pr, head_sha="c" * 40))
        if case == "closed":
            monkeypatch.setattr(
                client,
                "get_issue",
                Mock(return_value=replace(client.get_issue(601), state="CLOSED")),
            )
        if case == "lost_lock":
            monkeypatch.setattr(client, "issue_supervision_lock", lambda _: nullcontext(False))
        if case == "changed_event":
            client.comment_issue(
                601,
                format_event_marker(
                    phase="post_pr_supervisor",
                    cycle=3,
                    action="request_human_input",
                    head_sha=pr.head_sha,
                ),
            )
        assert slots.submit.call_args.args[1]() == 0
    else:
        slots.submit.assert_not_called()
    evaluate.assert_not_called()


@pytest.mark.parametrize("state", ["SUCCESS", "FAILURE"])
def test_wait_for_checks_defers_then_rechecks_only_success(waiting, state):
    """相同成功允许下一轮复核，相同失败需要看到状态变化。"""
    recovery, client, pr, _, evaluate = waiting
    observed = replace(pr, checks_state=state)
    client.set_pr_context(pr.branch, observed)
    evaluate.return_value = replace(
        evaluate.return_value, decision=supervisor.DECISION_WAIT_FOR_CHECKS
    )
    monitor = supervisor.WorkflowSupervisionMixin()
    monitor._runtime = Mock(
        published_pr=observed,
        github_client=client,
        config=recovery.context.config,
        issue=client.get_issue(601),
        repository_root=recovery.context.repo_path,
        repository_id="example",
        supervision_locked=True,
    )
    decision = monitor._supervise_pull_request(
        Mock(
            inputs={"external_id": pr.number, "builder_agent": "codex"},
            run=Mock(
                current_commit=pr.head_sha,
                selection_source="publication_recovery",
                trigger_inputs={"supervisor_agent": "codex"},
            ),
            execution=Mock(activation_index=1),
        )
    )
    previous = Mock(execution_id="supervision", result=decision.result, outputs=decision.outputs)
    monitor._runtime.published_pr = None
    execution = Mock(execution_id="poll", checkpoint=None)
    context = Mock(
        inputs={"external_id": pr.number},
        execution=execution,
        execution_history=(previous, execution),
        node=Mock(id="wait_for_ci"),
        run=Mock(
            current_commit=pr.head_sha,
            frozen_definition=Mock(
                edges=(Mock(source="wait_for_ci", on_result="unchanged_success", target="recheck"),)
            ),
        ),
    )
    same = monitor._monitor_pull_request(context)
    assert same.state == "waiting"
    execution.checkpoint = same.checkpoint
    resumed = monitor._monitor_pull_request(context)
    if state == "SUCCESS":
        assert resumed.result == "unchanged_success"
    else:
        assert resumed.state == "waiting"
    context.run.frozen_definition.edges = ()
    assert monitor._monitor_pull_request(context).state == "waiting"
    client.set_pr_context(pr.branch, replace(pr, checks_state="PENDING"))
    pending = monitor._monitor_pull_request(context)
    assert pending.state == "waiting"
    execution.checkpoint = pending.checkpoint
    conflict = replace(pr, checks_state="PENDING", mergeable=False, checks_summary=())
    client.set_pr_context(pr.branch, conflict)
    context.run.workflow_id = "custom"
    assert monitor._monitor_pull_request(context).state == "waiting"
    context.run.workflow_id = "pr-supervision"
    wake = monitor._monitor_pull_request(context)
    assert wake.result == "completed" and wake.outputs["checks_state"] == "pending"
    client.set_pr_context(pr.branch, replace(conflict, mergeable=None))
    assert monitor._monitor_pull_request(context).state == "waiting"
    client.set_pr_context(pr.branch, observed)
    assert monitor._monitor_pull_request(context).result == (
        "completed" if state == "SUCCESS" else "failed"
    )


@pytest.mark.parametrize("reply", ["wait_for_checks", "approve_for_human_review", "interrupted"])
def test_success_recheck_is_shared_and_bounded(waiting, monkeypatch, reply):
    """从 #601 的事件走 daemon 和真实监督节点，重建调度器后不能重复付费。"""
    recovery, client, pr, slots, _ = waiting
    store = SqliteWorkflowRunStore(recovery.context.repo_path / "recheck.db")
    monkeypatch.setattr(agent_runner_factory, "create_workflow_run_store", lambda: store)
    client._remote_base_sha = pr.base_sha
    recovery = replace(recovery, process_runner=FakeProcessRunner())
    monkeypatch.setattr(
        supervisor,
        "evaluate_pr_supervision_once",
        pr_supervision_nodes.evaluate_pr_supervision_once,
    )
    monkeypatch.setattr(pr_supervision_nodes, "autopilot_hold_blocks", lambda **_: False)
    monkeypatch.setattr(pr_supervision_nodes, "has_changes", lambda *_: False)
    monkeypatch.setattr(supervisor, "autopilot_hold_blocks", lambda **_: False)
    client.comment_issue(
        601,
        format_event_marker(
            phase="post_pr_supervisor",
            cycle=1,
            head_sha=pr.head_sha,
            action="ci_recheck_started" if reply == "interrupted" else "wait_for_checks",
            checks_state="SUCCESS",
        ),
    )
    agent = Mock(
        return_value=CommandResult(
            command=(),
            return_code=0,
            stdout='{"action":"' + reply + '","summary":"missing sign-off"}',
            stderr="",
        )
    )
    monkeypatch.setattr(pr_supervisor, "run_agent_with_prompt", agent)
    recovery.schedule(slots, 1, frozenset())
    callback = slots.submit.call_args.args[1]
    assert callback() == 0
    assert callback() == 0
    replace(recovery).schedule(slots, 1, frozenset())
    slots.submit.assert_called_once()
    runs = store.list_runs(repository_id="example")
    assert len(runs) == 1
    steps = store.list_executions(runs[0].run_id)
    expected = ["handoff", "supervisor" if reply == "interrupted" else "recheck"]
    if reply == "wait_for_checks":
        expected.append("human_input")
        assert steps[-2].result == "wait_for_checks"
    assert [step.node_id for step in steps] == expected
    comments = client.list_issue_comments(601)
    assert sum("action=ci_recheck_started" in body for body in comments) == 1
    marker = parse_latest_event_marker(comments)
    assert marker is not None
    if reply == "interrupted":
        agent.assert_not_called()
    else:
        agent.assert_called_once()
        assert "One-time CI recheck" in agent.call_args.args[1]
    labels = recovery.context.config.labels
    if reply == "approve_for_human_review":
        assert marker.action == reply
        assert labels.review in client.get_issue(601).labels
    else:
        assert marker.action == "request_human_input"
        assert labels.blocked in client.get_issue(601).labels
        assert "需要人工介入" in comments[-1]
        if reply == "wait_for_checks":
            assert "missing sign-off" in comments[-1]


def test_recheck_repair_uses_triggering_decision_after_restart(tmp_path):
    """两轮判定结果不同，跨进程接续修复必须使用复核输出。"""
    graph = supervision_graph()
    db_path = tmp_path / "review.db"
    review = Mock()

    def plan(result, **outputs):
        return WorkflowInvocationPlan(
            execute=lambda: WorkflowExecutionOutcome(result=result, outputs=outputs)
        )

    review.prepare.side_effect = [
        plan("wait_for_checks", summary="旧结论"),
        plan(
            "repair_review",
            summary="本轮问题",
            head_sha="abc",
            external_id=604,
            repair_action="repair_pr_branch",
            repair_scope="code_review",
            findings=[],
            pr_branch="issue-601",
            builder_agent="codex",
        ),
    ]
    handoff, checks, repair = Mock(), Mock(), Mock()
    handoff.prepare.return_value = plan("confirmed")
    checks.prepare.return_value = plan("unchanged_success")
    repair.prepare.return_value = plan("blocked")
    executors = {
        "runner.pr_handoff": handoff,
        "runner.post_pr_supervisor": review,
        "runner.monitor_ci": checks,
        "runner.repair_pr": repair,
    }

    def engine():
        return WorkflowExecutionService(
            SqliteWorkflowRunStore(db_path), workflow_capability_catalog(), executors
        )

    service = engine()
    run = service.start_run(
        repository_id="example",
        issue_number=601,
        workflow_definition=graph,
        trigger_inputs={"issue_number": 601, "external_id": 604, "builder_agent": "codex"},
    )
    service.process_run(run.run_id, tmp_path, max_nodes=4)
    repair.prepare.assert_not_called()
    engine().process_run(run.run_id, tmp_path)
    repair.prepare.assert_called_once()
    assert repair.prepare.call_args.args[0].inputs["summary"] == "本轮问题"
    assert [
        step.node_id for step in SqliteWorkflowRunStore(db_path).list_executions(run.run_id)
    ] == ["handoff", "supervisor", "wait_for_ci", "recheck", "repair_pr"]


@pytest.mark.parametrize(
    ("reuse", "expired", "conflict", "lost_receipt"),
    [
        (False, False, False, False),
        (True, False, False, False),
        (False, True, False, False),
        (False, False, True, False),
        (False, False, False, True),
        (False, True, False, True),
    ],
)
def test_delivery_owns_wait_and_resumes_once(
    waiting, tmp_path, monkeypatch, reuse, expired, conflict, lost_receipt
):
    """两种发布路径都只恢复原监督子图，不再执行发布。"""
    import sqlite3
    from backend.core.use_cases.agent_runner_supervisor import start_published_pr_supervision
    from backend.core.use_cases.run_agent_repositories_once import process_resumable_workflows
    from backend.core.use_cases.workflow_bound_steps import (
        DeliveryTarget,
        bind_publication,
        run_bound_steps,
    )
    from backend.engines.agent_runner.workflow_capability_executors import WorkflowCapabilityAdapter

    recovery, client, pr, _, evaluate = waiting
    context = recovery.context
    issue = client.get_issue(601)
    from backend.infrastructure.persistence.console_store import SqliteConsoleStore

    db = tmp_path / "delivery.db"
    store = SqliteWorkflowRunStore(db)
    monkeypatch.setattr(
        agent_runner_factory, "create_workflow_run_store", lambda: SqliteWorkflowRunStore(db)
    )
    monkeypatch.setattr(agent_runner_factory, "create_console_store", lambda: None)
    monkeypatch.setattr(WorkflowCapabilityAdapter, "_worktree", lambda self: tmp_path)
    monkeypatch.setattr(supervisor, "get_head_sha", lambda *_: pr.head_sha)
    monkeypatch.setattr(supervisor, "has_changes", lambda *_: False)
    pending_pr = replace(pr, checks_state="PENDING")
    client.set_pr_context(pr.branch, pending_pr)
    evaluate.side_effect = [
        replace(evaluate.return_value, decision=supervisor.DECISION_WAIT_FOR_CHECKS),
        replace(evaluate.return_value, decision=supervisor.DECISION_BLOCKED)
        if expired
        else evaluate.return_value,
    ]
    if conflict:
        pending_pr = replace(pr, mergeable=False, checks_state="FAILURE")
        client.set_pr_context(pr.branch, pending_pr)
        pr = replace(pr, head_sha="c" * 40, mergeable=True)
        evaluate.side_effect = [
            replace(evaluate.return_value, decision="resolve_conflict"),
            replace(evaluate.return_value, head_sha=pr.head_sha),
        ]
        repair = Mock(
            return_value=pr_supervision_nodes.PrReworkOutcome(
                True, pr.head_sha, "已推送", "resolve_conflict"
            )
        )
        monkeypatch.setattr(supervisor, "execute_pr_rework_once", repair)
        monkeypatch.setattr(supervisor, "autopilot_hold_blocks", lambda **_: False)
    published = []

    def publish():
        published.append(pr.number)
        bind_publication(
            lambda parent: start_published_pr_supervision(
                issue=issue,
                worktree_path=tmp_path,
                config=context.config,
                github_client=client,
                process_runner=recovery.process_runner,
                pr_context=pending_pr,
                supervisor_agent="codex",
                repo_id=context.repo_id,
                delivery_run_id=parent,
            )
        )
        return "passed"

    run_bound_steps(
        "delivery",
        {
            "claim": lambda: "passed",
            "prepare": lambda: "passed",
            "reuse": lambda: "reuse" if reuse else "passed",
            "existing": publish,
            "implement": lambda: "passed",
            "publish": publish,
        },
        request=DeliveryTarget(issue, tmp_path, context.repo_id),
    )
    active = store.list_active_runs(context.repo_id)
    assert len(active) == 2
    parent, child = sorted(active, key=lambda run: run.workflow_id)
    assert parent.state == child.state == "waiting"
    history = SqliteConsoleStore(db)

    def polling_steps():
        return [
            step
            for step in history.workflow_steps(context.repo_id, 601, parent.run_id)
            if step["node_id"] in {"supervise", "repair_pr" if conflict else "wait_for_ci"}
        ]

    assert len(polling_steps()) == 2
    assert all(step["state"] == "waiting" and not step["finished_at"] for step in polling_steps())
    assert parent.issue_number == 601 and child.is_supervision_child
    from backend.core.use_cases.workflow_execution import WorkflowResumeBlockedError

    with pytest.raises(WorkflowResumeBlockedError, match=parent.run_id):
        WorkflowExecutionService(store, {}, {}).process_run(
            child.run_id, tmp_path, explicit_resume=True
        )
    assert store.workflow_children([parent.run_id]) == {
        (context.repo_id, 601, parent.run_id): [child.run_id]
    }
    assert store.list_executions(parent.run_id)[-1].checkpoint == {
        "supervision_run_id": child.run_id
    }

    def tick():
        return process_resumable_workflows(
            context=context,
            github_client=client,
            process_runner=recovery.process_runner,
            content_generator=None,
        )

    client.set_pr_context(pr.branch, pr)
    assert tick() == {601}
    assert evaluate.call_count == 1
    with sqlite3.connect(db) as connection:
        if expired:
            connection.execute(
                "UPDATE workflow_node_executions SET deadline='2000-01-01T00:00:00+00:00' WHERE state='waiting'"
            )
        connection.execute(
            "UPDATE workflow_node_executions SET resume_after='2000-01-01T00:00:00+00:00' WHERE state='waiting'"
        )
    if lost_receipt:
        from backend.core.use_cases import delivery_supervision, issue_recovery, recover_publish
        from backend.core.use_cases.delivery_supervision import DeliverySupervision

        advance = DeliverySupervision._advance

        def stop_after_child(self, execution):
            advance(self, execution)
            raise SystemExit(17)

        with monkeypatch.context() as crash:
            crash.setattr(delivery_supervision.DeliverySupervision, "_advance", stop_after_child)
            with pytest.raises(SystemExit):
                tick()
        assert store.get_run(child.run_id).state == ("failed" if expired else "succeeded")
        assert store.get_run(parent.run_id).state == "running"
        assert tick() == {601}
        assert store.get_run(parent.run_id).state == "needs_reconciliation"
        monkeypatch.setattr(agent_runner_factory, "create_console_store", lambda: history)
        monkeypatch.setattr(issue_recovery.IssueRecovery, "check_owner", lambda *_: 123)
        monkeypatch.setattr(recover_publish, "resolve_existing_worktree", lambda *_: tmp_path)
        monkeypatch.setattr(issue_recovery, "get_current_branch", lambda *_: pr.branch)
        monkeypatch.setattr(issue_recovery, "get_head_sha", lambda *_: pr.head_sha)
        monkeypatch.setattr(issue_recovery, "has_changes", lambda *_: False)
        client.set_pr_context(pr.branch, replace(pr, head_sha="e" * 40))
        assert tick() == {601}
        assert store.get_run(parent.run_id).state == "needs_reconciliation"
        client.set_pr_context(pr.branch, pr)
        assert store.claim_run(child.run_id)
        assert tick() == {601}
        assert store.get_run(parent.run_id).state == "needs_reconciliation"
        store.release_run(child.run_id)
    assert tick() == {601}
    assert not tick()
    expected = "failed" if expired else "succeeded"
    assert store.get_run(parent.run_id).state == store.get_run(child.run_id).state == expected
    # CI 等待超时沿冻结图的 failed 边交回监督判定，父运行接收最终结论。
    checks = next(
        step
        for step in store.list_executions(child.run_id)
        if step.node_id == ("repair_pr" if conflict else "wait_for_ci")
    )
    if conflict:
        repair.assert_called_once()
        assert checks.result == "repaired"
    else:
        assert checks.result == ("failed" if expired else "completed")
    assert len(polling_steps()) == 2
    assert published == [604] and evaluate.call_count == 2


@pytest.mark.parametrize(
    "mode",
    [
        "legacy",
        "child",
        "live",
        "changed",
        "ordinary",
        "ordinary_child",
        "rebase_child",
        "ordinary_review",
        "ordinary_changed",
        "ordinary_live",
        "review",
        "orphan",
        "dirty",
        "moved",
        "leased",
    ],
)
def test_recover_original_supervision(waiting, tmp_path, monkeypatch, mode):
    """从丢失租约的原节点接续，保留审核意见且不重复登记修复。"""
    from datetime import datetime, timedelta, timezone
    from backend.core.use_cases import (
        issue_recovery,
        recover_publish,
        agent_runner_claim_arbitration,
    )
    from backend.core.use_cases.agent_runner_claim_lease import with_claim_lease, ClaimLeaseLost
    from backend.core.use_cases.agent_runner_reclaim import format_claim_marker
    from backend.core.use_cases.agent_runner_supervisor import start_published_pr_supervision
    from backend.core.use_cases.workflow_bound_steps import (
        DeliveryTarget,
        bind_publication,
        run_bound_steps,
    )
    from backend.engines.agent_runner.workflow_capability_executors import WorkflowCapabilityAdapter

    recovery, client, pr, slots, evaluate = waiting
    context = recovery.context
    store = SqliteWorkflowRunStore(tmp_path / "recover.db")
    # 生产工厂每次打开同一数据库的新实例，认领令牌只属于持锁实例。
    monkeypatch.setattr(
        agent_runner_factory,
        "create_workflow_run_store",
        lambda: SqliteWorkflowRunStore(tmp_path / "recover.db"),
    )
    from backend.infrastructure.persistence.console_store import SqliteConsoleStore

    history = SqliteConsoleStore(tmp_path / "history.db")
    monkeypatch.setattr(agent_runner_factory, "create_console_store", lambda: history)
    monkeypatch.setattr(recover_publish, "resolve_existing_worktree", lambda *_: tmp_path)
    monkeypatch.setattr(WorkflowCapabilityAdapter, "_worktree", lambda self: tmp_path)
    for module in (issue_recovery, supervisor, pr_supervision_nodes):
        monkeypatch.setattr(module, "get_head_sha", lambda *_: pr.head_sha, raising=False)
        monkeypatch.setattr(module, "has_changes", lambda *_: False, raising=False)
    monkeypatch.setattr(issue_recovery, "get_current_branch", lambda *_: pr.branch)
    issue = client.get_issue(601)
    old = datetime.now(timezone.utc) - timedelta(hours=1)
    client.comment_issue(
        601,
        with_claim_lease(
            format_claim_marker("old", 88, started_at=old),
            machine_id="old",
            ttl_seconds=300,
            renewed_at=old,
        ),
    )
    if mode not in {"live", "ordinary_live"}:
        client._issue_comment_updated_at[client.list_issue_comment_entries(601)[-1][0]] = old
    heartbeat = Mock(machine_id="local")
    heartbeat.prepare_claim_comment.side_effect = lambda base_comment, config: (
        with_claim_lease(
            base_comment, machine_id="local", ttl_seconds=300, renewed_at=datetime.now(timezone.utc)
        ),
        300,
    )
    for module in (issue_recovery, agent_runner_claim_arbitration):
        monkeypatch.setattr(module, "active_coordination_heartbeat", lambda: heartbeat)
    monkeypatch.setattr(agent_runner_claim_arbitration, "current_machine_id", lambda: "local")
    lost = ClaimLeaseLost("Issue #601 claim lease was lost while its agent was running.")
    failure = RuntimeError("普通失败") if mode.startswith("ordinary") else lost
    review_failure = mode in {"review", "ordinary_review"}
    repair = Mock(side_effect=[failure, []])
    if mode == "rebase_child":
        monkeypatch.setattr(pr_supervision_nodes, "execute_rebase", repair)
    else:
        monkeypatch.setattr(pr_supervision_nodes, "execute_repair", repair)
    evaluate.side_effect = [
        failure
        if review_failure
        else replace(
            evaluate.return_value,
            decision="resolve_conflict"
            if mode == "rebase_child"
            else supervisor.DECISION_REPAIR_REVIEW,
            summary="原审核意见",
        ),
        evaluate.return_value,
    ]

    def launch(parent=None):
        start_published_pr_supervision(
            issue=issue,
            worktree_path=tmp_path,
            config=context.config,
            github_client=client,
            process_runner=recovery.process_runner,
            pr_context=pr,
            supervisor_agent="codex",
            executor_agent="codex",
            repo_id=context.repo_id,
            delivery_run_id=parent,
        )

    def publish():
        bind_publication(launch)
        return "passed"

    with pytest.raises(RuntimeError, match="lease was lost|普通失败"):
        if mode in {"child", "rebase_child", "ordinary_child", "ordinary_review"}:
            run_bound_steps(
                "delivery",
                {
                    key: publish if key == "publish" else lambda: "passed"
                    for key in ("claim", "prepare", "reuse", "existing", "implement", "publish")
                },
                request=DeliveryTarget(issue, tmp_path, context.repo_id),
            )
        else:
            launch()
    run = store.latest_issue_workflow(context.repo_id, 601)
    assert run.state == "failed"
    if mode in {"changed", "ordinary_changed"}:
        client.set_pr_context(pr.branch, replace(pr, head_sha="c" * 40))
    recovery.schedule(slots, 1, frozenset())
    if mode.startswith("ordinary"):
        callback = slots.submit.call_args.args[1]
        if mode in {"ordinary_live", "ordinary_changed"}:
            assert callback() == 1
            assert context.config.labels.supervising in client.get_issue(601).labels
            heartbeat.register_claim.assert_not_called()
            return
        assert callback() == 0
        assert context.config.labels.failed in client.get_issue(601).labels
        assert repair.call_count == (0 if review_failure else 1)
        assert store.get_run(run.run_id).state == "failed"
        assert callback() == 1
        heartbeat.register_claim.assert_not_called()
        recover_publish.recover_publish_issue(
            request=recover_publish.PublishRecoveryRequest(601),
            repo_path=context.repo_path,
            config=context.config,
            github_client=client,
            process_runner=recovery.process_runner,
            repo_id=context.repo_id,
        )
        assert store.get_run(run.run_id).state in {"waiting", "succeeded"}
        assert repair.call_count == (0 if review_failure else 2)
        assert evaluate.call_count == 2
        return
    slots.submit.assert_called_once()
    callback = slots.submit.call_args.args[1]
    if mode in {"live", "changed"}:
        assert callback() == 1
        assert len(store.list_attempts(run.run_id)) == 3
        heartbeat.register_claim.assert_not_called()
        return
    interrupted = mode in {"rebase_child", "orphan", "dirty", "moved", "leased"}
    if interrupted:
        from backend.core.use_cases.run_agent_repositories_once import process_resumable_workflows
        from backend.core.use_cases.agent_invocation_tracing import active_invocation_trace_context

        def interrupt(**kwargs):
            trace = active_invocation_trace_context()
            assert trace.run_id == f"workflow:{run.run_id}"
            assert "issue-601-" in trace.log_locator
            raise SystemExit(17)

        repair.side_effect = interrupt
        with pytest.raises(SystemExit):
            callback()
        assert store.claim_run(run.run_id)

        def scan():
            return process_resumable_workflows(
                context=context,
                github_client=client,
                process_runner=recovery.process_runner,
                content_generator=None,
            )

        assert scan() == {601}
        assert store.get_run(run.run_id).state == "running"
        store.release_run(run.run_id)
        assert scan() == {601}
        assert store.get_run(run.run_id).state == "needs_reconciliation"
        assert store.list_attempts(run.run_id)[-1].state == "unknown"
        if mode != "leased":
            client._issue_comment_updated_at[client.list_issue_comment_entries(601)[-1][0]] = old
        if mode == "dirty":
            monkeypatch.setattr(issue_recovery, "has_changes", lambda *_: True)
        if mode == "moved":
            client.set_pr_context(pr.branch, replace(pr, head_sha="c" * 40))
        slots.submit.reset_mock()
        recovery.schedule(slots, 1, scan())
        slots.submit.assert_called_once()
        callback = slots.submit.call_args.args[1]
        repair.side_effect = [[]]
        if mode == "rebase_child":

            def pushed(**kwargs):
                monkeypatch.setattr(pr_supervision_nodes, "get_head_sha", lambda *_: "e" * 40)
                monkeypatch.setattr(supervisor, "get_head_sha", lambda *_: "e" * 40)
                client.set_pr_context(pr.branch, replace(pr, head_sha="e" * 40, mergeable=True))
                return []

            repair.side_effect = pushed
        elif mode != "orphan":
            assert callback() == 1
            assert store.get_run(run.run_id).state == "needs_reconciliation"
            assert repair.call_count == 2
            return
    assert callback() == 0
    logs = list((tmp_path / "logs/agent-runner/issues/example").glob("issue-601-*.log"))
    assert "接续 Issue #601" in logs[-1].read_text(encoding="utf-8")
    assert store.get_run(run.run_id).state in {"waiting", "succeeded"}
    assert len(store.list_runs(repository_id=context.repo_id)) == (
        2 if mode in {"child", "rebase_child"} else 1
    )
    assert repair.call_count == (0 if mode == "review" else 2 + int(interrupted))
    assert sum("post_pr_rework_requested" in body for body in client.list_issue_comments(601)) == (
        0 if mode == "review" else 1
    )
    assert any(attempt.attempt_index == 2 for attempt in store.list_attempts(run.run_id))
    assert callback() == 1
    assert heartbeat.register_claim.call_count == 1 + int(interrupted)


@pytest.mark.parametrize(
    ("machine", "alive", "accepted"),
    [("local", False, True), ("local", True, False), ("remote", False, False)],
)
def test_explicit_supervision_owner(waiting, monkeypatch, machine, alive, accepted):
    """只有同机且已退出的进程可在租约到期前显式接续。"""
    from datetime import datetime, timezone
    from backend.core.use_cases import issue_recovery
    from backend.core.use_cases.agent_runner_claim_lease import with_claim_lease
    from backend.core.use_cases.agent_runner_reclaim import format_claim_marker

    recovery, client, *_ = waiting
    now = datetime.now(timezone.utc)
    client.comment_issue(
        601,
        with_claim_lease(
            format_claim_marker("same-host", 88, started_at=now),
            machine_id=machine,
            ttl_seconds=300,
            renewed_at=now,
        ),
    )
    monkeypatch.setattr(issue_recovery, "current_machine_id", lambda: "local")
    monkeypatch.setattr(issue_recovery, "is_pid_alive", lambda pid: alive)
    policy = issue_recovery.IssueRecovery(recovery.context, client, recovery.process_runner)
    issue = client.get_issue(601)
    with pytest.raises(RuntimeError):
        policy.check_owner(issue)
    if accepted:
        assert (
            policy.check_owner(issue, local_supervision=True)
            == client.list_issue_comment_entries(601)[-1][0]
        )
    else:
        with pytest.raises(RuntimeError):
            policy.check_owner(issue, local_supervision=True)


def test_repeated_repairs_reuse_published_worktree(waiting, tmp_path, monkeypatch):
    """交接后的两轮修复沿用原工作树，每轮复核都读取新的远端提交。"""
    from backend.core.use_cases.agent_runner_supervisor import start_published_pr_supervision
    from backend.engines.agent_runner import workflow_capability_executors as executors

    recovery, client, pr, _, evaluate = waiting
    monkeypatch.setattr(
        agent_runner_factory,
        "create_workflow_run_store",
        lambda: SqliteWorkflowRunStore(tmp_path / "supervision.db"),
    )
    monkeypatch.setattr(agent_runner_factory, "create_console_store", lambda: None)
    create = Mock(side_effect=AssertionError("不应在已交接的工作树内再次创建工作树"))
    monkeypatch.setattr(executors, "create_or_reuse_worktree", create)
    monkeypatch.setattr(supervisor, "has_changes", lambda *_: False)
    monkeypatch.setattr(supervisor, "get_current_branch", lambda *_: pr.branch)
    heads = [pr.head_sha, "c" * 40, "d" * 40]
    monkeypatch.setattr(
        supervisor, "get_head_sha", lambda *_: client.get_pull_request_context(pr.branch).head_sha
    )
    evaluate.side_effect = [
        replace(evaluate.return_value, head_sha=head, decision=supervisor.DECISION_REPAIR_REVIEW)
        for head in heads[:-1]
    ] + [replace(evaluate.return_value, head_sha=heads[-1])]

    def repair(**kwargs):
        assert kwargs["worktree_path"] == tmp_path
        next_head = heads[heads.index(kwargs["pr_context"].head_sha) + 1]
        client.set_pr_context(pr.branch, replace(pr, head_sha=next_head))
        return pr_supervision_nodes.PrReworkOutcome(True, next_head, "修复已推送")

    monkeypatch.setattr(supervisor, "execute_pr_rework_once", repair)
    start_published_pr_supervision(
        issue=client.get_issue(601),
        worktree_path=tmp_path,
        config=recovery.context.config,
        github_client=client,
        process_runner=recovery.process_runner,
        pr_context=pr,
        supervisor_agent="codex",
        executor_agent="codex",
        repo_id="example",
    )
    create.assert_not_called()
    assert [call.kwargs["pr_context"].head_sha for call in evaluate.call_args_list] == heads


def test_handoff_stops_if_worktree_branch_changed(waiting, tmp_path, monkeypatch):
    """已交接目录被切换到其他分支后不能继续复核或写入。"""
    _, _, pr, _, _ = waiting
    monitor = supervisor.WorkflowSupervisionMixin()
    monitor._runtime = Mock(published_pr=pr, repository_root=tmp_path)
    monkeypatch.setattr(supervisor, "get_current_branch", lambda *_: "other-branch")
    with pytest.raises(RuntimeError, match="偏离交接"):
        monitor._supervision_worktree()


def test_mergeability_wait_binds_original_pr(waiting):
    """同一分支和提交重开为另一个 PR 时不能接走原确认请求。"""
    from backend.core.use_cases.agent_runner_events import parse_latest_event_marker

    recovery, client, pr, *_ = waiting
    marker = parse_latest_event_marker(
        [
            format_event_marker(
                phase="post_pr_supervisor",
                action="wait_for_mergeability",
                cycle=1,
                pr_number=pr.number,
                head_sha=pr.head_sha,
            )
        ]
    )
    issue = client.get_issue(601)
    for number, mergeable in [(pr.number, None), (pr.number + 1, True), (pr.number, True)]:
        current = replace(pr, number=number, mergeable=mergeable)
        client.set_pr_context(pr.branch, current)
        assert recovery._ready_pr(issue, marker) == (
            current if number == pr.number and mergeable else None
        )
