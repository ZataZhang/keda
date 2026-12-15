"""普通发布等待 CI 的接续回归。"""

from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock

import pytest

from backend.core.shared.models.agent_runner import (
    AppConfig,
    PullRequestContext,
    RepositoryRunContext,
)
from backend.core.use_cases import supervisor_ci_resume as resume
from backend.engines.agent_runner import workflow_capability_supervision as supervisor
from backend.core.use_cases import agent_runner_worktree_probe as probe
from backend.core.use_cases.agent_runner_events import format_event_marker
from backend.core.use_cases.daemon_execution_slots import DaemonExecutionSlots
from backend.core.use_cases.issue_workspace import resolve_issue_branch
from backend.core.use_cases.pr_supervision_nodes import PrSupervisionDecision
from tests.conftest import FakeGitHubClient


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
    if case in {"same", "later"}:
        client.comment_issue(
            601,
            format_event_marker(
                phase="post_pr_supervisor",
                cycle=3,
                action="wait_for_checks" if case == "same" else "approve_for_human_review",
                head_sha=pr.head_sha,
                checks_state="SUCCESS" if case == "same" else None,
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
def test_wait_for_checks_requires_new_evidence_after_resume(waiting, state):
    """同一提交的终态没有变化时不能在一次推进中反复触发监督。"""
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
        run=Mock(current_commit=pr.head_sha),
    )
    same = monitor._monitor_pull_request(context)
    assert same.state == "waiting"
    execution.checkpoint = same.checkpoint
    assert monitor._monitor_pull_request(context).state == "waiting"
    client.set_pr_context(pr.branch, replace(pr, checks_state="PENDING"))
    pending = monitor._monitor_pull_request(context)
    assert pending.state == "waiting"
    execution.checkpoint = pending.checkpoint
    client.set_pr_context(pr.branch, observed)
    assert monitor._monitor_pull_request(context).result == (
        "completed" if state == "SUCCESS" else "failed"
    )
