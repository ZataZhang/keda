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
from backend.core.use_cases.agent_runner_supervisor import _supervision_graph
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
    graph = _supervision_graph()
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
