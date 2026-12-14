"""Tests for guarding post-PR rework claims on running issues.

Covers ``_guard_running_issue_is_rework`` stale-head rejection and
``_process_running_rework`` blocking when the rework worktree is gone."""

from __future__ import annotations

from pathlib import Path

import pytest

from backend.core.shared.models.agent_runner import (
    AppConfig,
    CommandResult,
    IssueSummary,
    PullRequestContext,
    ReviewEventMarker,
    WorktreeConfig,
)
from backend.core.use_cases.agent_runner_events import format_event_marker
from tests.conftest import FakeGitHubClient, FakeProcessRunner


def test_guard_running_issue_is_rework_rejects_stale_head() -> None:
    """Rework marker whose head does not match the open PR must be ignored."""
    from backend.core.use_cases.agent_runner_orchestrate import (
        _guard_running_issue_is_rework,
    )

    config = AppConfig()
    issue = IssueSummary(
        number=1,
        title="T",
        url="U",
        body="B",
        labels=(config.labels.running,),
    )
    fake_client = FakeGitHubClient()
    fake_client._issue_comments[issue.number] = [
        "\n".join(
            [
                format_event_marker(
                    phase="post_pr_rework_requested",
                    cycle=1,
                    head_sha="old-sha",
                    pr_branch="issue-1",
                    action="repair_pr_branch",
                ),
                "",
                "## Agent Runner Post-PR Rework Requested",
            ]
        )
    ]
    fake_client._pr_contexts["issue-1"] = PullRequestContext(
        pr_url="https://github.com/example/repo/pull/1",
        branch="issue-1",
        head_sha="new-sha",
        base_sha="base-sha",
    )

    is_rework, marker = _guard_running_issue_is_rework(issue, config, fake_client)

    assert is_rework is False
    assert marker is None


def test_process_running_rework_blocks_when_worktree_missing(
    tmp_path: Path,
) -> None:
    """Missing rework worktree must transition Issue to blocked with recovery note."""
    from backend.core.use_cases.agent_runner_orchestrate import _process_running_rework

    config = AppConfig()
    issue = IssueSummary(
        number=1,
        title="T",
        url="U",
        body="B",
        labels=(config.labels.running,),
    )
    fake_client = FakeGitHubClient()
    fake_client._issue_labels[issue.number] = issue.labels
    missing_path = tmp_path / "missing-wt"
    fake_process_runner = FakeProcessRunner(
        responses={
            ("echo", str(missing_path)): CommandResult(
                command=("echo", str(missing_path)),
                return_code=0,
                stdout=f"{missing_path}\n",
                stderr="",
            )
        }
    )
    marker = ReviewEventMarker(
        version=1,
        phase="post_pr_rework_requested",
        cycle=1,
        head_sha="abc123",
        pr_branch="issue-1",
        action="repair_pr_branch",
    )

    _process_running_rework(
        issue=issue,
        repo_path=tmp_path,
        config=AppConfig(worktree=WorktreeConfig(path_command=f"echo {missing_path}")),
        agent="auto",
        github_client=fake_client,
        process_runner=fake_process_runner,
        marker=marker,
    )

    blocked_calls = [
        call
        for call in fake_client.calls
        if call["method"] == "edit_issue_labels" and config.labels.blocked in call.get("add", [])
    ]
    assert len(blocked_calls) == 1
    final_labels = set(fake_client._issue_labels[issue.number])
    workflow_labels = {
        config.labels.ready,
        config.labels.running,
        config.labels.supervising,
        config.labels.review,
        config.labels.failed,
        config.labels.blocked,
    }
    assert final_labels.intersection(workflow_labels) == {config.labels.blocked}
    comment_calls = [call for call in fake_client.calls if call["method"] == "comment_issue"]
    assert any(str(missing_path) in call["body"] for call in comment_calls)


def test_same_head_rework_completion_has_its_own_comment_identity() -> None:
    """同一 head 的旧完成记录不能吞掉新请求的完成评论。"""
    from backend.core.use_cases.agent_runner_events import (
        parse_latest_pending_rework_marker,
        rework_request_key,
    )
    from backend.core.use_cases.pr_supervisor_messages import (
        build_rebase_repair_complete_comment,
        build_rework_intent_comment,
    )

    completion_fields = {
        "action": "repair_pr_branch",
        "head_sha": "abc123",
        "verification_passed": True,
    }
    previous_completion = build_rebase_repair_complete_comment(**completion_fields)
    request = build_rework_intent_comment(
        action="repair_pr_branch", pr_branch="issue-1", head_sha="abc123"
    )
    comments = [previous_completion, request]
    pending = parse_latest_pending_rework_marker(comments)
    assert pending is not None
    completion = build_rebase_repair_complete_comment(
        **completion_fields, rework_request_key=rework_request_key(pending)
    )
    assert completion != previous_completion
    assert parse_latest_pending_rework_marker(comments + [completion]) is None
    assert parse_latest_pending_rework_marker(comments + ["unrelated comment"]) == pending


@pytest.mark.parametrize(
    ("action", "expected_outer_publications"),
    [("repair_pr_branch", 0), ("rebase_pr_branch", 1)],
)
def test_running_rework_publishes_repair_in_shared_path_and_keeps_rebase_refresh(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    action: str,
    expected_outer_publications: int,
) -> None:
    """running 修复不重复发布，rebase 仍保留原有外层刷新。"""
    import backend.core.use_cases.agent_runner_issue_handlers as issue_handlers

    config = AppConfig()
    issue = IssueSummary(
        number=1,
        title="T",
        url="U",
        body="B",
        labels=(config.labels.running,),
    )
    github_client = FakeGitHubClient()
    github_client._open_prs["issue-1"] = "https://github.com/example/repo/pull/1"
    process_runner = FakeProcessRunner()
    worktree_path = tmp_path / "issue-1"
    worktree_path.mkdir()
    publications: list[dict[str, object]] = []
    monkeypatch.setattr(issue_handlers, "arbitrate_first_claim", lambda **_kwargs: None)
    monkeypatch.setattr(
        issue_handlers, "_find_worktree_path_for_issue", lambda *_args: worktree_path
    )
    monkeypatch.setattr(issue_handlers, "_ensure_worktree_branch", lambda *_args: None)
    monkeypatch.setattr(issue_handlers, "get_current_branch", lambda *_args: "issue-1")
    monkeypatch.setattr(issue_handlers, "get_head_sha", lambda *_args: "repair-sha")
    monkeypatch.setattr(issue_handlers, "choose_agent", lambda *_args: "codex")
    monkeypatch.setattr(issue_handlers, "resolve_repair_agent", lambda *_args, **_kwargs: "codex")
    monkeypatch.setattr(issue_handlers, "_load_previous_findings", lambda *_args: ())
    monkeypatch.setattr(
        issue_handlers, "execute_repair", lambda **_kwargs: [CommandResult(("check",), 0, "", "")]
    )
    monkeypatch.setattr(
        issue_handlers, "execute_rebase", lambda **_kwargs: [CommandResult(("check",), 0, "", "")]
    )
    monkeypatch.setattr(issue_handlers, "transition_issue_workflow_state", lambda *_args: None)
    monkeypatch.setattr(
        issue_handlers,
        "publish_validation_evidence_best_effort",
        lambda **kwargs: publications.append(kwargs),
    )

    issue_handlers._process_running_rework(
        issue=issue,
        repo_path=tmp_path,
        config=config,
        agent="codex",
        github_client=github_client,
        process_runner=process_runner,
        marker=ReviewEventMarker(
            version=1,
            phase="post_pr_rework_requested",
            cycle=1,
            head_sha="repair-sha",
            pr_branch="issue-1",
            action=action,
        ),
        supervisor_owned=True,
    )

    assert len(publications) == expected_outer_publications
    if publications:
        assert publications[0]["head_sha"] == "repair-sha"
