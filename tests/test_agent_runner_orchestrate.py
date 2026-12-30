"""Tests for agent runner orchestration, focusing on dependency gate filtering."""

from __future__ import annotations

from tests.support.agent_runner import confirm_legacy_workspace

import logging
import sqlite3
import subprocess
import threading
from pathlib import Path

import pytest

from backend.core.shared.interfaces.agent_runner import (
    GitHubApiPermissionError,
    GitHubApiRateLimitError,
)
from backend.core.shared.models.agent_runner import (
    AgentFallbackCandidate,
    AppConfig,
    AttemptResult,
    CommandResult,
    FailureType,
    GeneratedContentConfig,
    IssueSummary,
    LabelConfig,
    RunnerConfig,
    WorktreeConfig,
)
from backend.core.use_cases.agent_runner_events import format_event_marker
from backend.core.use_cases.agent_runner_check_result import CheckActionDirective
from backend.core.use_cases.agent_runner_failure import (
    AgentExecutionError,
    AgentUnavailableError,
    DependencyEnvironmentBlockedError,
    ForbiddenBlockedError,
    IssueBlockedDuringNoChangeError,
    MaxRetriesExceededError,
    ProviderCapacityError,
    RecoveryStalledError,
    UnrecoverableError,
)
from backend.core.use_cases.agent_runner_orchestrate import (
    _READY_DISCOVERY_LIMIT,
    _guard_blocked_issue_has_resolution,
    _mark_issue_blocked,
    _mark_issue_failed,
    _stamp_attempts_with_agent,
    process_prd_rework_issues,
    run_issue_with_agent_fallback,
    run_once,
)
from backend.core.use_cases.worktree_dependency_context import (
    OUTCOME_NOT_PREPARED,
    REASON_TOOL_MISSING,
    USER_ACTION_HOST_TOOLCHAIN,
    DependencyPreparationReport,
    FrontendProjectRecord,
    write_dependency_preparation_report,
)
from backend.infrastructure.persistence.runner_recovery_store import SqliteRunnerRecoveryStore
from backend.infrastructure.process_runner import SubprocessRunner
from tests.workflow_queue_support import stub_queue_implementation
from tests.conftest import FakeGitHubClient, FakeProcessRunner


def _make_ready_issue(number: int, title: str, body: str, labels: tuple[str, ...]) -> IssueSummary:
    return IssueSummary(
        number=number,
        title=title,
        url=f"https://github.com/example/repo/issues/{number}",
        body=body,
        labels=labels,
    )


def _make_blocked_issue(number: int) -> IssueSummary:
    return _make_ready_issue(number, f"Issue #{number}", "", ("agent/blocked",))


def test_rate_limited_failure_transition_stops_before_comments(monkeypatch) -> None:
    """失败标签限流时向恢复层报告，避免继续写评论。"""
    client = FakeGitHubClient()

    def throttle(*args, **kwargs):
        raise GitHubApiRateLimitError("rate limited")

    monkeypatch.setattr(client, "edit_issue_labels", throttle)
    with pytest.raises(GitHubApiRateLimitError):
        _mark_issue_failed(
            issue=_make_ready_issue(53, "Issue #53", "", ("agent/running",)),
            config=AppConfig(),
            github_client=client,
            exc=RuntimeError("verification failed"),
        )
    assert not any(call["method"] == "comment_issue" for call in client.calls)


def test_mark_issue_failed_comment_includes_recovery_guidance() -> None:
    """The failure comment posted to GitHub must tell the operator how to recover."""
    fake_client = FakeGitHubClient()
    issue = _make_ready_issue(53, "Issue #53", "PRD path: `tasks/example.md`", ("agent/running",))

    _mark_issue_failed(
        issue=issue,
        config=AppConfig(),
        github_client=fake_client,
        exc=RuntimeError("Pre-PR review did not approve after 2 attempt(s)"),
    )

    label_calls = [c for c in fake_client.calls if c["method"] == "edit_issue_labels"]
    assert len(label_calls) == 1
    assert "agent/failed" in label_calls[0]["add"]
    comment_calls = [c for c in fake_client.calls if c["method"] == "comment_issue"]
    assert len(comment_calls) == 1
    body = comment_calls[0]["body"]
    assert "## Agent Runner Failed" in body
    assert "### How To Recover" in body
    assert "gh issue edit 53 --add-label agent/ready --remove-label agent/failed" in body


def test_mark_issue_failed_falls_back_to_minimal_comment_on_rejection() -> None:
    """When GitHub rejects the full report, a minimal comment must still post.

    Regression for Issue #84: the full failure comment was rejected with a
    400, the best-effort handler swallowed it, and the failure reason never
    reached the Issue.
    """

    class _FirstCommentFailsClient(FakeGitHubClient):
        def __init__(self) -> None:
            super().__init__()
            self.comment_attempts = 0

        def comment_issue(self, issue_number: int, body: str) -> None:
            self.comment_attempts += 1
            if self.comment_attempts == 1:
                raise RuntimeError("non-200 OK status code: 400 Bad Request")
            super().comment_issue(issue_number, body)

    fake_client = _FirstCommentFailsClient()
    issue = _make_ready_issue(84, "Issue #84", "PRD path: `tasks/example.md`", ("agent/running",))

    _mark_issue_failed(
        issue=issue,
        config=AppConfig(),
        github_client=fake_client,
        exc=RuntimeError("Failed after 6 attempts."),
    )

    # Two attempts: the rejected full report, then the minimal fallback.
    assert fake_client.comment_attempts == 2
    posted = [c for c in fake_client.calls if c["method"] == "comment_issue"]
    assert len(posted) == 1
    body = posted[0]["body"]
    assert "## Agent Runner Failed" in body
    assert "Failed after 6 attempts." in body
    assert "gh issue edit 84 --add-label agent/ready --remove-label agent/failed" in body
    # The Issue is still transitioned to the failed state.


def test_mark_issue_failed_transition_failure_recovery_guidance() -> None:
    """A failed workflow transition to supervising should retry that transition."""
    fake_client = FakeGitHubClient()
    issue = _make_ready_issue(104, "Issue #104", "PRD path: `tasks/example.md`", ("agent/running",))
    exc = subprocess.CalledProcessError(
        returncode=1,
        cmd=[
            "gh",
            "issue",
            "edit",
            "104",
            "--add-label",
            "agent/supervising",
            "--remove-label",
            "agent/running",
        ],
    )

    _mark_issue_failed(
        issue=issue,
        config=AppConfig(),
        github_client=fake_client,
        exc=exc,
    )

    comment_calls = [c for c in fake_client.calls if c["method"] == "comment_issue"]
    assert len(comment_calls) == 1
    body = comment_calls[0]["body"]
    assert "## Agent Runner Failed" in body
    assert "### How To Recover" in body
    assert "gh issue edit 104 --add-label agent/supervising --remove-label agent/failed" in body
    assert "finished its work" in body
    assert "agent/ready" not in body
    label_calls = [c for c in fake_client.calls if c["method"] == "edit_issue_labels"]
    assert any("agent/failed" in c["add"] for c in label_calls)


def test_run_once_dry_run_skips_blocked_ready_issue() -> None:
    """Blocked ready Issues should be skipped and reported in dry-run mode."""
    fake_client = FakeGitHubClient()
    fake_client.list_ready_issues = lambda ready_label, limit: [
        _make_ready_issue(
            2,
            "Issue #2",
            "<!-- kc:depends-on #1 -->",
            ("agent/ready",),
        )
    ]
    fake_client._issue_states[1] = "OPEN"
    fake_runner = FakeProcessRunner()

    exit_code = run_once(
        repo_path=Path("."),
        config=AppConfig(),
        dry_run=True,
        agent="auto",
        max_issues=1,
        github_client=fake_client,
        process_runner=fake_runner,
    )

    assert exit_code == 0
    process_calls = [c for c in fake_client.calls if c["method"] == "edit_issue_labels"]
    assert len(process_calls) == 0


def test_run_once_dry_run_continues_after_dependency_blocked_ready_issue(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Blocked ready Issues must not starve later actionable ready Issues."""
    fake_client = FakeGitHubClient()
    ready_query_limits: list[int] = []

    def list_ready_issues(ready_label: str, limit: int) -> list[IssueSummary]:
        ready_query_limits.append(limit)
        return [
            _make_ready_issue(
                5,
                "Issue #5",
                "<!-- kc:depends-on #3 -->",
                ("agent/ready", "priority/P0"),
            ),
            _make_ready_issue(
                4,
                "Issue #4",
                "PRD path: `tasks/example.md`",
                ("agent/ready", "priority/P1"),
            ),
        ]

    fake_client.list_ready_issues = list_ready_issues
    fake_client._issue_states[3] = "OPEN"
    fake_runner = FakeProcessRunner()
    caplog.set_level(
        logging.INFO,
        logger="backend.core.use_cases.agent_runner_orchestrate",
    )

    exit_code = run_once(
        repo_path=Path("."),
        config=AppConfig(),
        dry_run=True,
        agent="auto",
        max_issues=1,
        github_client=fake_client,
        process_runner=fake_runner,
    )

    assert exit_code == 0
    assert ready_query_limits == [_READY_DISCOVERY_LIMIT]
    assert "Issue #5 blocked by dependencies" in caplog.text
    assert "would process Issue #4 (ready)" in caplog.text


def test_waiting_queue_allows_daemon_backoff() -> None:
    """全是上游未满足的任务时，不应持续按忙碌间隔轮询。"""
    from backend.core.shared.models.pass_activity import PassActivity

    github = FakeGitHubClient()
    github.list_ready_issues = lambda ready_label, limit: [
        _make_ready_issue(
            5, "等待", '<!-- kc:depends-on #3 mode="stack" -->', ("agent/ready", "agent/waiting")
        )
    ]
    activity = PassActivity()
    assert (
        run_once(
            repo_path=Path("."),
            config=AppConfig(),
            dry_run=True,
            agent="auto",
            max_issues=1,
            github_client=github,
            process_runner=FakeProcessRunner(),
            pass_activity=activity,
        )
        == 0
    )
    assert activity.ready_found == 0


def test_run_once_dry_run_stack_waiting_does_not_consume_quota(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """rv-5: a stack downstream waiting on its upstream branch must not take a slot."""
    fake_client = FakeGitHubClient()
    # No open/merged PR for issue-3, so the stack downstream stays waiting.
    fake_client.list_ready_issues = lambda ready_label, limit: [
        _make_ready_issue(
            5,
            "Issue #5",
            '<!-- kc:depends-on #3 mode="stack" -->',
            ("agent/ready", "priority/P0"),
        ),
        _make_ready_issue(
            4,
            "Issue #4",
            "PRD path: `tasks/example.md`",
            ("agent/ready", "priority/P1"),
        ),
    ]
    caplog.set_level(
        logging.INFO,
        logger="backend.core.use_cases.agent_runner_orchestrate",
    )

    exit_code = run_once(
        repo_path=Path("."),
        config=AppConfig(),
        dry_run=True,
        agent="auto",
        max_issues=1,
        github_client=fake_client,
        process_runner=FakeProcessRunner(),
    )

    # max_issues=1: only because the blocked stack downstream consumed no quota
    # does the later actionable Issue #4 still get selected this same pass.
    assert exit_code == 0
    assert "Issue #5 blocked by dependencies" in caplog.text
    assert "would process Issue #4 (ready)" in caplog.text


def test_run_once_dry_run_orders_ready_issues_by_priority_then_number(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """CLI use case candidate path orders labels consistently and reports the default."""
    fake_client = FakeGitHubClient()
    fake_client.list_ready_issues = lambda ready_label, limit: [
        _make_ready_issue(11, "P1 later", "", ("agent/ready", "priority/P1")),
        _make_ready_issue(10, "P1 first", "", ("agent/ready", "priority/P1")),
        _make_ready_issue(9, "Unset", "", ("agent/ready",)),
        _make_ready_issue(8, "P3", "", ("agent/ready", "priority/P3")),
        _make_ready_issue(7, "P0", "", ("agent/ready", "priority/P0")),
    ]
    caplog.set_level(logging.INFO, logger="backend.core.use_cases.agent_runner_orchestrate")

    assert (
        run_once(
            repo_path=Path("."),
            config=AppConfig(),
            dry_run=True,
            agent="auto",
            max_issues=5,
            github_client=fake_client,
            process_runner=FakeProcessRunner(),
        )
        == 0
    )

    selected_issue_numbers = [
        int(line.split("Issue #", 1)[1].split(" ", 1)[0])
        for line in caplog.text.splitlines()
        if "would process Issue #" in line
    ]
    assert selected_issue_numbers == [7, 10, 11, 8, 9]
    assert "priority=unset (after P3)" in caplog.text
    assert f"covers the {_READY_DISCOVERY_LIMIT} candidates" in caplog.text


def test_run_once_execution_uses_the_same_priority_order_as_dry_run(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The real execution selection path passes sorted issues to the worker."""
    from backend.core.use_cases import agent_runner_orchestration_runtime as runtime

    fake_client = FakeGitHubClient()
    fake_client.list_ready_issues = lambda ready_label, limit: [
        _make_ready_issue(11, "P1 later", "", ("agent/ready", "priority/P1")),
        _make_ready_issue(9, "Unset", "", ("agent/ready",)),
        _make_ready_issue(10, "P1 first", "", ("agent/ready", "priority/P1")),
        _make_ready_issue(8, "P3", "", ("agent/ready", "priority/P3")),
        _make_ready_issue(7, "P0", "", ("agent/ready", "priority/P0")),
    ]
    selected_issue_numbers: list[int] = []

    def capture_selected_issue(issue: IssueSummary, _issue_kind: str, **_kwargs: object) -> int:
        selected_issue_numbers.append(issue.number)
        return 0

    monkeypatch.setattr(runtime, "run_issue_workflow", capture_selected_issue)

    assert (
        run_once(
            repo_path=tmp_path,
            config=AppConfig(),
            dry_run=False,
            agent="auto",
            max_issues=5,
            github_client=fake_client,
            process_runner=_preflight_ok_runner(),
        )
        == 0
    )

    assert selected_issue_numbers == [7, 10, 11, 8, 9]


def test_run_once_unknown_machine_contract_performs_no_github_writes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Unknown Skill contract must fail before the runner mutates GitHub."""
    skill_path = tmp_path / "SKILL.md"
    skill_path.write_text("Machine-Contract-Version: 99\n", encoding="utf-8")
    monkeypatch.setenv("KEDACODE_PRD_SKILL_PATH", str(skill_path))
    fake_client = FakeGitHubClient()

    exit_code = run_once(
        repo_path=tmp_path,
        config=AppConfig(),
        dry_run=False,
        agent="auto",
        max_issues=1,
        github_client=fake_client,
        process_runner=_preflight_ok_runner(),
    )

    assert exit_code == 1
    assert fake_client.calls == []


def test_run_once_dry_run_processes_unblocked_ready_issue() -> None:
    """Ready Issues with satisfied dependencies should enter the process list."""
    fake_client = FakeGitHubClient()
    fake_client.list_ready_issues = lambda ready_label, limit: [
        _make_ready_issue(
            2,
            "Issue #2",
            "<!-- kc:depends-on #1 -->",
            ("agent/ready", "agent/waiting"),
        )
    ]
    fake_client._issue_states[1] = "CLOSED"
    fake_runner = FakeProcessRunner()

    exit_code = run_once(
        repo_path=Path("."),
        config=AppConfig(),
        dry_run=True,
        agent="auto",
        max_issues=1,
        github_client=fake_client,
        process_runner=fake_runner,
    )

    assert exit_code == 0
    # The only label mutation in dry-run should be the would-remove waiting log,
    # not an actual edit_issue_labels call.
    label_calls = [c for c in fake_client.calls if c["method"] == "edit_issue_labels"]
    assert len(label_calls) == 0


def test_run_once_no_marker_issue_unchanged() -> None:
    """Ready Issues without dependency markers should proceed as before."""
    fake_client = FakeGitHubClient()
    fake_client.list_ready_issues = lambda ready_label, limit: [
        _make_ready_issue(
            3,
            "Issue #3",
            "PRD path: `tasks/example.md`",
            ("agent/ready",),
        )
    ]
    fake_runner = FakeProcessRunner()

    exit_code = run_once(
        repo_path=Path("."),
        config=AppConfig(),
        dry_run=True,
        agent="auto",
        max_issues=1,
        github_client=fake_client,
        process_runner=fake_runner,
    )

    assert exit_code == 0
    label_calls = [c for c in fake_client.calls if c["method"] == "edit_issue_labels"]
    assert len(label_calls) == 0


def test_mark_issue_blocked_sets_blocked_label() -> None:
    """Forbidden path failures must mark the Issue as agent/blocked."""
    fake_client = FakeGitHubClient()
    issue = _make_ready_issue(42, "Issue #42", "", ("agent/running",))
    exc = ForbiddenBlockedError(
        "Refusing to publish forbidden paths: .env.example",
        [
            AttemptResult(
                attempt_number=1,
                failure_type=FailureType.FORBIDDEN_BLOCKED,
                recovered=False,
                detail="forbidden",
            )
        ],
    )

    _mark_issue_blocked(
        issue=issue,
        config=AppConfig(),
        github_client=fake_client,
        exc=exc,
    )

    label_calls = [c for c in fake_client.calls if c["method"] == "edit_issue_labels"]
    assert len(label_calls) == 1
    assert "agent/blocked" in label_calls[0]["add"]
    comment_calls = [c for c in fake_client.calls if c["method"] == "comment_issue"]
    assert len(comment_calls) == 1
    body = comment_calls[0]["body"]
    assert "## Agent Runner Blocked" in body
    assert "blocked_forbidden" in body
    assert ".env.example" in body
    assert "blocked-continue" in body


def _dependency_block_error() -> DependencyEnvironmentBlockedError:
    """构造一条「缺主机工具链」的依赖环境阻塞。"""
    return DependencyEnvironmentBlockedError(
        "Missing required executable(s): pnpm.",
        [
            FrontendProjectRecord(
                project_path="frontend",
                outcome=OUTCOME_NOT_PREPARED,
                reason=REASON_TOOL_MISSING,
                package_manager="pnpm",
                requires_user_action=USER_ACTION_HOST_TOOLCHAIN,
                detail="pnpm is not on PATH",
            )
        ],
    )


def test_mark_issue_blocked_uses_prepared_dependency_comment() -> None:
    """Dependency-environment blocks reuse the runner's own comment, not the forbidden template."""
    fake_client = FakeGitHubClient()
    issue = _make_ready_issue(43, "Issue #43", "", ("agent/running",))

    _mark_issue_blocked(
        issue=issue,
        config=AppConfig(),
        github_client=fake_client,
        exc=_dependency_block_error(),
    )

    label_calls = [c for c in fake_client.calls if c["method"] == "edit_issue_labels"]
    assert len(label_calls) == 1
    assert "agent/blocked" in label_calls[0]["add"]
    assert "agent/failed" not in label_calls[0].get("remove", [])
    comment_calls = [c for c in fake_client.calls if c["method"] == "comment_issue"]
    assert len(comment_calls) == 1
    body = comment_calls[0]["body"]
    assert "## Agent Runner Blocked" in body
    assert "blocked_dependency_environment" in body
    assert "Missing required executable(s): pnpm." in body
    assert "blocked_forbidden" not in body


def test_mark_issue_blocked_uses_no_change_handoff_comment() -> None:
    """干净 no-change 人工交接发布专用说明，不套用 forbidden-path 模板。"""
    fake_client = FakeGitHubClient()
    issue = _make_ready_issue(44, "Issue #44", "", ("agent/running",))

    _mark_issue_blocked(
        issue=issue,
        config=AppConfig(),
        github_client=fake_client,
        exc=IssueBlockedDuringNoChangeError(44, []),
    )

    label_calls = [call for call in fake_client.calls if call["method"] == "edit_issue_labels"]
    assert len(label_calls) == 1
    assert "agent/blocked" in label_calls[0]["add"]
    comment_calls = [call for call in fake_client.calls if call["method"] == "comment_issue"]
    assert len(comment_calls) == 1
    comment_body = comment_calls[0]["body"]
    assert "blocked_no_change_handoff" in comment_body
    assert "blocked-continue --issue 44" in comment_body
    assert "blocked_forbidden" not in comment_body


def test_guard_blocked_issue_has_resolution_finds_marker() -> None:
    """A blocked issue with a blocked_resolution_requested marker is detected."""
    fake_client = FakeGitHubClient()
    marker = format_event_marker(
        phase="blocked_resolution_requested", cycle=1, blocked_paths=(".env.example",)
    )
    fake_client.comment_issue(7, marker)
    issue = _make_blocked_issue(7)

    result = _guard_blocked_issue_has_resolution(issue, fake_client)
    assert result is not None
    assert result.phase == "blocked_resolution_requested"
    assert result.blocked_paths == (".env.example",)


def test_guard_blocked_issue_has_resolution_skips_without_marker() -> None:
    """A blocked issue without the marker returns None."""
    fake_client = FakeGitHubClient()
    issue = _make_blocked_issue(8)

    result = _guard_blocked_issue_has_resolution(issue, fake_client)
    assert result is None


def test_run_once_dry_run_lists_blocked_resolution() -> None:
    """Dry run should list a blocked issue with a resolution marker."""
    fake_client = FakeGitHubClient()
    fake_client.list_review_candidate_issues = lambda labels, limit: [_make_blocked_issue(5)]
    marker = format_event_marker(
        phase="blocked_resolution_requested", cycle=1, blocked_paths=(".env.example",)
    )
    fake_client.comment_issue(5, marker)
    fake_runner = FakeProcessRunner()

    exit_code = run_once(
        repo_path=Path("."),
        config=AppConfig(),
        dry_run=True,
        agent="auto",
        max_issues=1,
        github_client=fake_client,
        process_runner=fake_runner,
    )

    assert exit_code == 0
    # No actual label edits in dry run
    label_calls = [c for c in fake_client.calls if c["method"] == "edit_issue_labels"]
    assert len(label_calls) == 0


def test_acquire_blocked_claim_lock_atomic() -> None:
    """Only one process can acquire the blocked claim lock."""
    import tempfile

    from backend.core.use_cases.agent_runner_orchestrate import (
        _acquire_blocked_claim_lock,
        _release_blocked_claim_lock,
    )

    with tempfile.TemporaryDirectory() as temp_dir:
        lock_path = Path(temp_dir) / "blocked-claim.lock"

        # First acquire should succeed
        _acquire_blocked_claim_lock(lock_path, 99)
        assert lock_path.exists()

        # Second acquire from same process should succeed (re-entrant not needed but harmless)
        _release_blocked_claim_lock(lock_path)
        assert not lock_path.exists()

        # Acquire then simulate another process by writing a different PID
        _acquire_blocked_claim_lock(lock_path, 99)
        lock_path.write_text("999999\n", encoding="utf-8")

        # 999999 is almost certainly not running — lock should be stolen
        _acquire_blocked_claim_lock(lock_path, 99)
        assert "999999" not in lock_path.read_text(encoding="utf-8")

        _release_blocked_claim_lock(lock_path)


def test_worktree_needs_rebase_recovery_detects_rebase_and_detached(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Mid-rebase or detached-HEAD running worktrees must be flagged recoverable."""
    import backend.core.use_cases.agent_runner_orchestrate as orchestrate
    from backend.core.use_cases import agent_runner_worktree_probe as probe

    issue = _make_ready_issue(85, "Issue #85", "", ("agent/running",))
    monkeypatch.setattr(probe, "_find_worktree_path_for_issue", lambda *a, **k: tmp_path)

    def _probe() -> bool:
        return orchestrate._worktree_needs_rebase_recovery(
            issue=issue,
            repo_path=Path("."),
            config=AppConfig(),
            process_runner=FakeProcessRunner(),
        )

    # Active rebase metadata present → recoverable.
    monkeypatch.setattr(probe, "has_rebase_metadata", lambda *a, **k: True)
    monkeypatch.setattr(probe, "is_detached_head", lambda *a, **k: False)
    assert _probe() is True

    # Detached HEAD without rebase metadata → still recoverable.
    monkeypatch.setattr(probe, "has_rebase_metadata", lambda *a, **k: False)
    monkeypatch.setattr(probe, "is_detached_head", lambda *a, **k: True)
    assert _probe() is True

    # Healthy worktree on its branch → not a recovery candidate.
    monkeypatch.setattr(probe, "has_rebase_metadata", lambda *a, **k: False)
    monkeypatch.setattr(probe, "is_detached_head", lambda *a, **k: False)
    assert _probe() is False


def test_worktree_needs_rebase_recovery_missing_worktree_returns_false(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A missing worktree must not be treated as a rebase-recovery candidate."""
    import backend.core.use_cases.agent_runner_orchestrate as orchestrate
    from backend.core.use_cases import agent_runner_worktree_probe as probe

    issue = _make_ready_issue(85, "Issue #85", "", ("agent/running",))

    def _raise(*_args: object, **_kwargs: object) -> Path:
        raise FileNotFoundError("worktree path does not exist")

    monkeypatch.setattr(probe, "_find_worktree_path_for_issue", _raise)

    assert (
        orchestrate._worktree_needs_rebase_recovery(
            issue=issue,
            repo_path=Path("."),
            config=AppConfig(),
            process_runner=FakeProcessRunner(),
        )
        is False
    )


def test_run_once_routes_mid_rebase_running_issue_to_recovery(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A running Issue stuck mid-rebase must enter publish-recovery, not be skipped.

    Reproduces the daemon-died-mid-rebase bug: the clean-local-commit probe
    fails for a half-finished rebase (HEAD detached on base, dirty worktree),
    so without explicit rebase/detached detection the Issue would be skipped on
    every poll and never re-claimed.
    """
    import backend.core.use_cases.agent_runner_orchestrate as orchestrate

    running_label = AppConfig().labels.running
    running_issue = _make_ready_issue(85, "Issue #85", "PRD path: `tasks/x.md`", (running_label,))
    fake_client = FakeGitHubClient()
    fake_client.list_ready_issues = lambda ready_label, limit: []
    fake_client.list_review_candidate_issues = lambda labels, limit: (
        [running_issue] if running_label in labels else []
    )

    monkeypatch.setattr(
        orchestrate,
        "_has_existing_local_commit_ready_for_publish",
        lambda **_kwargs: False,
    )
    monkeypatch.setattr(orchestrate, "_worktree_needs_rebase_recovery", lambda **_kwargs: True)
    caplog.set_level(logging.INFO, logger="backend.core.use_cases.agent_runner_orchestrate")

    exit_code = run_once(
        repo_path=Path("."),
        config=AppConfig(),
        dry_run=True,
        agent="auto",
        max_issues=1,
        github_client=fake_client,
        process_runner=_preflight_ok_runner(),
    )

    assert exit_code == 0
    assert "would process Issue #85 (running_publish_recovery)" in caplog.text
    assert "Skipping Issue #85" not in caplog.text


def test_run_once_skips_running_issue_without_recoverable_state(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A running Issue with no commit and no rebase/detached state stays skipped."""
    import backend.core.use_cases.agent_runner_orchestrate as orchestrate

    running_label = AppConfig().labels.running
    running_issue = _make_ready_issue(85, "Issue #85", "PRD path: `tasks/x.md`", (running_label,))
    fake_client = FakeGitHubClient()
    fake_client.list_ready_issues = lambda ready_label, limit: []
    fake_client.list_review_candidate_issues = lambda labels, limit: (
        [running_issue] if running_label in labels else []
    )

    monkeypatch.setattr(
        orchestrate,
        "_has_existing_local_commit_ready_for_publish",
        lambda **_kwargs: False,
    )
    monkeypatch.setattr(orchestrate, "_worktree_needs_rebase_recovery", lambda **_kwargs: False)
    caplog.set_level(logging.INFO, logger="backend.core.use_cases.agent_runner_orchestrate")

    exit_code = run_once(
        repo_path=Path("."),
        config=AppConfig(),
        dry_run=True,
        agent="auto",
        max_issues=1,
        github_client=fake_client,
        process_runner=_preflight_ok_runner(),
    )

    assert exit_code == 0
    assert "Skipping Issue #85" in caplog.text
    assert "would process Issue #85" not in caplog.text


def test_running_publish_recovery_holds_worktree_lock_around_heal(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Recovery must acquire the worktree lock before healing and release it after.

    Guards against two runners concurrently rebasing/publishing the same
    worktree once mid-rebase Issues become reachable by the recovery path.
    """
    import backend.core.use_cases.agent_runner_issue_handlers as handlers
    import backend.core.use_cases.agent_runner_publication as publication

    events: list[str] = []
    issue = _make_ready_issue(85, "Issue #85", "", (AppConfig().labels.running,))

    monkeypatch.setattr(handlers, "choose_agent", lambda *a, **k: "claude")
    monkeypatch.setattr(handlers, "_find_worktree_path_for_issue", lambda *a, **k: tmp_path)
    monkeypatch.setattr(
        handlers,
        "_acquire_blocked_claim_lock",
        lambda lock_path, number: events.append("acquire"),
    )
    monkeypatch.setattr(
        handlers,
        "_release_blocked_claim_lock",
        lambda lock_path: events.append("release"),
    )
    monkeypatch.setattr(
        handlers,
        "_ensure_worktree_branch",
        lambda *a, **k: events.append("heal"),
    )
    monkeypatch.setattr(handlers, "_reuse_existing_local_commit", lambda *a, **k: object())
    monkeypatch.setattr(
        publication,
        "_finish_existing_commit_publication",
        lambda **k: events.append("publish"),
    )

    handlers.run_publication_recovery_graph(
        issue=issue,
        repo_path=Path("."),
        config=AppConfig(),
        agent="auto",
        github_client=FakeGitHubClient(),
        process_runner=FakeProcessRunner(),
    )

    # Heal and publish must happen strictly between acquire and release.
    assert events == ["acquire", "heal", "publish", "release"]


def _git(command: list[str], cwd: Path) -> None:
    """Run a git command in cwd, raising on failure."""
    subprocess.run(
        ["git", *command],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
    )


def _init_repo_with_remote(repo_path: Path, remote_path: Path) -> None:
    """Initialize a git repo (with tasks/pending/) pushed to a bare remote."""
    repo_path.mkdir(parents=True, exist_ok=True)
    _git(["init", "-b", "main"], repo_path)
    _git(["config", "user.name", "Test"], repo_path)
    _git(["config", "user.email", "test@example.com"], repo_path)
    (repo_path / "README.md").write_text("# repo\n", encoding="utf-8")
    pending_dir = repo_path / "tasks" / "pending"
    pending_dir.mkdir(parents=True)
    (pending_dir / ".gitkeep").write_text("", encoding="utf-8")
    archive_dir = repo_path / "tasks" / "archive"
    archive_dir.mkdir(parents=True)
    (archive_dir / ".gitkeep").write_text("", encoding="utf-8")
    _git(["add", "-A"], repo_path)
    _git(["commit", "-m", "init"], repo_path)
    remote_path.mkdir(parents=True, exist_ok=True)
    _git(["init", "--bare"], remote_path)
    _git(["remote", "add", "origin", str(remote_path)], repo_path)
    _git(["push", "-u", "origin", "main"], repo_path)


def _rework_config(worktree_path: Path) -> AppConfig:
    """Build a rework-prd config that resolves to a pre-created worktree.

    create_command is a no-op (the worktree already exists); path_command echoes
    the pre-created worktree path so create_or_reuse_worktree resolves to it.
    Generated content is disabled so the fallback PRD is used (no agent needed).
    """
    return AppConfig(
        labels=LabelConfig(rework_prd="agent/rework-prd"),
        worktree=WorktreeConfig(
            create_command="true",
            reuse_command="true",
            path_command=f"echo {worktree_path}",
        ),
        generated_content=GeneratedContentConfig(enabled=False),
    )


def test_process_prd_rework_issues_lands_pr_in_worktree(tmp_path: Path) -> None:
    """Real entry point: PRD lands on the issue-N branch + draft PR, main tree clean.

    Exercises the real worktree/commit/push machinery (real git + bare remote,
    fake gh) to prove: the PRD is written inside the issue-87 worktree, committed
    to the issue-87 branch, published via create_draft_pr, the main repo working
    tree gains no untracked PRD, and the PRD is visible on the branch to any
    downstream worktree (queue_ready safety).
    """
    repo_path = tmp_path / "repo"
    remote_path = tmp_path / "remote.git"
    _init_repo_with_remote(repo_path, remote_path)
    worktree_path = tmp_path / "worktrees" / "issue-87"
    worktree_path.parent.mkdir(parents=True)
    _git(["worktree", "add", "-b", "issue-87", str(worktree_path), "main"], repo_path)
    confirm_legacy_workspace(repo_path, worktree_path, 87)

    issue = _make_ready_issue(87, "Generate PRD", "Need a feature.", ("agent/rework-prd",))
    fake_client = FakeGitHubClient()
    fake_client.set_rework_prd_issues([issue])

    process_prd_rework_issues(
        repo_path=repo_path,
        config=_rework_config(worktree_path),
        github_client=fake_client,
        process_runner=SubprocessRunner(),
        content_generator=None,
        max_issues=1,
    )

    # PRD written inside the issue-87 worktree, not the main repo tree.
    prd_files = list((worktree_path / "tasks" / "pending").glob("*-prd-*.md"))
    assert len(prd_files) == 1
    assert prd_files[0].read_text(encoding="utf-8").startswith("# PRD: Generate PRD")
    relative_prd = prd_files[0].relative_to(worktree_path).as_posix()

    # Main repo working tree gains no untracked PRD file.
    main_status = subprocess.run(
        ["git", "status", "--porcelain"],
        cwd=repo_path,
        check=True,
        capture_output=True,
        text=True,
    )
    assert "tasks/pending" not in main_status.stdout

    # PRD is committed to the issue-87 branch (visible to any downstream worktree).
    branch_show = subprocess.run(
        ["git", "show", f"issue-87:{relative_prd}"],
        cwd=repo_path,
        check=True,
        capture_output=True,
        text=True,
    )
    assert branch_show.stdout.startswith("# PRD: Generate PRD")

    # Draft PR created via the GitHub client.
    pr_calls = [c for c in fake_client.calls if c["method"] == "create_draft_pr"]
    assert len(pr_calls) == 1

    # Labels switched; agent/ready kept.
    label_calls = [c for c in fake_client.calls if c["method"] == "edit_issue_labels"]
    assert len(label_calls) == 1
    assert "source/prd" in label_calls[0]["add"]
    assert "agent/ready" in label_calls[0]["add"]
    assert "agent/rework-prd" in label_calls[0]["remove"]

    # Success comment includes the draft PR link.
    comment_calls = [c for c in fake_client.calls if c["method"] == "comment_issue"]
    assert len(comment_calls) == 1
    assert "Draft PR:" in comment_calls[0]["body"]


def test_process_prd_rework_issues_failure_rollback(tmp_path: Path) -> None:
    """Worktree provisioning failure marks the issue failed without writing main tree."""
    issue = _make_ready_issue(88, "Issue #88", "", ("agent/rework-prd",))
    fake_client = FakeGitHubClient()
    fake_client.set_rework_prd_issues([issue])
    # path_command echoes a path that does not exist → create_or_reuse_worktree
    # raises FileNotFoundError before any PRD is generated.
    config = AppConfig(
        labels=LabelConfig(rework_prd="agent/rework-prd"),
        worktree=WorktreeConfig(
            create_command="true",
            reuse_command="true",
            path_command=f"echo {tmp_path / 'missing-worktree'}",
        ),
    )

    process_prd_rework_issues(
        repo_path=tmp_path,
        config=config,
        github_client=fake_client,
        process_runner=SubprocessRunner(),
        content_generator=None,
        max_issues=1,
    )

    # No PRD written anywhere under the main repo tree.
    assert not list(tmp_path.rglob("*-prd-*.md"))
    label_calls = [c for c in fake_client.calls if c["method"] == "edit_issue_labels"]
    failed_label_calls = [c for c in label_calls if "agent/failed" in c["add"]]
    assert len(failed_label_calls) == 1
    assert "agent/rework-prd" in failed_label_calls[0]["remove"]
    comment_calls = [c for c in fake_client.calls if c["method"] == "comment_issue"]
    assert len(comment_calls) == 1
    assert "PRD generation failed" in comment_calls[0]["body"]
    assert "agent/rework-prd" in comment_calls[0]["body"]


# ---------------------------------------------------------------------------
# Level 2 跨 agent fallback 链：切换 / 抑制 / 封顶 / 历史合并
# ---------------------------------------------------------------------------


def _agent_outcomes(
    outcomes: dict[str, object],
) -> tuple[object, list[str]]:
    """Build a ``process_for_agent`` callable from an ``{agent: outcome}`` map.

    ``outcome`` is ``None`` for success or an exception instance to raise. The
    returned ``calls`` list records the agents invoked, in order.
    """
    calls: list[str] = []

    def process_for_agent(*, agent: str, **kwargs: object) -> None:
        calls.append(agent)
        outcome = outcomes[agent]
        if isinstance(outcome, BaseException):
            raise outcome

    return process_for_agent, calls


def _fallback_issue(agent_label: str) -> IssueSummary:
    return _make_ready_issue(1, "T", "", (agent_label,))


def _preflight_ok_runner() -> FakeProcessRunner:
    """A runner whose ``git remote`` answers so run_once preflight passes."""
    return FakeProcessRunner(
        responses={
            ("git", "remote"): CommandResult(
                command=("git", "remote"), return_code=0, stdout="origin\n", stderr=""
            )
        }
    )


def _attempt(detail: str, failure_type: FailureType) -> AttemptResult:
    return AttemptResult(
        attempt_number=1,
        failure_type=failure_type,
        recovered=False,
        detail=detail,
        failure_phase="agent" if failure_type == FailureType.AGENT_ERROR else None,
    )


def test_fallback_success_uses_first_agent_without_switching() -> None:
    """A first-agent success returns immediately and never switches."""
    config = AppConfig(runner=RunnerConfig(agent_fallback_order=("claude", "codex")))
    process_for_agent, calls = _agent_outcomes({"claude": None})

    used_agent = run_issue_with_agent_fallback(
        issue=_fallback_issue("agent/claude"),
        config=config,
        agent="auto",
        process_for_agent=process_for_agent,
    )

    assert used_agent == "claude"
    assert calls == ["claude"]


def test_fallback_switches_on_provider_capacity() -> None:
    """A provider-capacity failure switches to the next agent."""
    config = AppConfig(runner=RunnerConfig(agent_fallback_order=("claude", "codex")))
    process_for_agent, calls = _agent_outcomes(
        {"claude": ProviderCapacityError("429 usage limit", []), "codex": None}
    )

    used_agent = run_issue_with_agent_fallback(
        issue=_fallback_issue("agent/claude"),
        config=config,
        agent="auto",
        process_for_agent=process_for_agent,
    )

    assert used_agent == "codex"
    assert calls == ["claude", "codex"]


@pytest.mark.parametrize(
    ("failure_type", "failure_phase"),
    [
        (FailureType.NO_COMMITS, "agent"),
        (FailureType.VERIFICATION_FAILED, "verification"),
        (FailureType.AGENT_ERROR, "commit"),
        (FailureType.AGENT_ERROR, None),
    ],
)
def test_fallback_keeps_agent_on_delivery_recovery_exhaustion(
    failure_type: FailureType,
    failure_phase: str | None,
) -> None:
    """交付恢复耗尽保留原异常，不启动备用执行器。"""
    config = AppConfig(runner=RunnerConfig(agent_fallback_order=("claude", "codex")))
    process_for_agent, calls = _agent_outcomes(
        {
            "claude": MaxRetriesExceededError(
                [
                    AttemptResult(
                        1, failure_type, False, "delivery failed", failure_phase=failure_phase
                    )
                ]
            ),
            "codex": None,
        }
    )

    with pytest.raises(MaxRetriesExceededError):
        run_issue_with_agent_fallback(
            issue=_fallback_issue("agent/claude"),
            config=config,
            agent="auto",
            process_for_agent=process_for_agent,
        )

    assert calls == ["claude"]


def test_fallback_keeps_agent_when_recovery_stalls() -> None:
    """重复检查失败不更换执行器。"""
    config = AppConfig(runner=RunnerConfig(agent_fallback_order=("claude", "codex")))
    process_for_agent, calls = _agent_outcomes(
        {
            "claude": RecoveryStalledError(
                CheckActionDirective(
                    block_type="recovery_stalled",
                    summary="The same check failed without worktree changes.",
                    next_action="Try another configured agent.",
                ),
                [_attempt("recovery stalled", FailureType.RECOVERY_STALLED)],
            ),
            "codex": None,
        }
    )

    with pytest.raises(RecoveryStalledError):
        run_issue_with_agent_fallback(
            issue=_fallback_issue("agent/claude"),
            config=config,
            agent="auto",
            process_for_agent=process_for_agent,
        )

    assert calls == ["claude"]


def test_fallback_switches_on_agent_execution_error() -> None:
    """An unclassified execution accident (e.g. a timeout) switches agents.

    Issue #190: review-stage timeouts surface as a general
    ``AgentExecutionError`` and must reach the cross-agent fallback instead of
    sinking the Issue.
    """
    config = AppConfig(runner=RunnerConfig(agent_fallback_order=("claude", "codex")))
    process_for_agent, calls = _agent_outcomes(
        {"claude": AgentExecutionError("reviewer timed out after 1800s", []), "codex": None}
    )

    used_agent = run_issue_with_agent_fallback(
        issue=_fallback_issue("agent/claude"),
        config=config,
        agent="auto",
        process_for_agent=process_for_agent,
    )

    assert used_agent == "codex"
    assert calls == ["claude", "codex"]


def test_fallback_does_not_switch_on_unrecoverable() -> None:
    """Unrecoverable failures propagate without trying other agents."""
    config = AppConfig(runner=RunnerConfig(agent_fallback_order=("claude", "codex")))
    process_for_agent, calls = _agent_outcomes(
        {"claude": UnrecoverableError("bad branch", []), "codex": None}
    )

    with pytest.raises(UnrecoverableError):
        run_issue_with_agent_fallback(
            issue=_fallback_issue("agent/claude"),
            config=config,
            agent="auto",
            process_for_agent=process_for_agent,
        )

    assert calls == ["claude"]


def test_fallback_does_not_switch_on_forbidden_blocked() -> None:
    """Forbidden-path blocks propagate without trying other agents."""
    config = AppConfig(runner=RunnerConfig(agent_fallback_order=("claude", "codex")))
    process_for_agent, calls = _agent_outcomes(
        {"claude": ForbiddenBlockedError("forbidden", []), "codex": None}
    )

    with pytest.raises(ForbiddenBlockedError):
        run_issue_with_agent_fallback(
            issue=_fallback_issue("agent/claude"),
            config=config,
            agent="auto",
            process_for_agent=process_for_agent,
        )

    assert calls == ["claude"]


def test_fallback_does_not_switch_on_dependency_blocked() -> None:
    """环境缺工具是主机事实，不是某个 agent 的能力问题：换人重跑没有意义。"""
    config = AppConfig(runner=RunnerConfig(agent_fallback_order=("claude", "codex")))
    process_for_agent, calls = _agent_outcomes({"claude": _dependency_block_error(), "codex": None})

    with pytest.raises(DependencyEnvironmentBlockedError):
        run_issue_with_agent_fallback(
            issue=_fallback_issue("agent/claude"),
            config=config,
            agent="auto",
            process_for_agent=process_for_agent,
        )

    assert calls == ["claude"]


def test_fallback_does_not_switch_on_no_change_blocked_handoff() -> None:
    """已明确转为 blocked 的 Issue 不应换 agent 重跑相同的人工阻塞。"""
    config = AppConfig(runner=RunnerConfig(agent_fallback_order=("claude", "codex")))
    process_for_agent, calls = _agent_outcomes(
        {
            "claude": IssueBlockedDuringNoChangeError(42, []),
            "codex": None,
        }
    )

    with pytest.raises(IssueBlockedDuringNoChangeError):
        run_issue_with_agent_fallback(
            issue=_fallback_issue("agent/claude"),
            config=config,
            agent="auto",
            process_for_agent=process_for_agent,
        )

    assert calls == ["claude"]


def test_fallback_skips_unavailable_agent() -> None:
    """An unavailable agent CLI is skipped to the next candidate."""
    config = AppConfig(runner=RunnerConfig(agent_fallback_order=("claude", "codex")))
    process_for_agent, calls = _agent_outcomes(
        {"claude": AgentUnavailableError("claude"), "codex": None}
    )

    used_agent = run_issue_with_agent_fallback(
        issue=_fallback_issue("agent/claude"),
        config=config,
        agent="auto",
        process_for_agent=process_for_agent,
    )

    assert used_agent == "codex"
    assert calls == ["claude", "codex"]


def test_fallback_respects_max_agent_switches() -> None:
    """``max_agent_switches`` caps how many agents are attempted."""
    config = AppConfig(
        runner=RunnerConfig(
            agent_fallback_order=("claude", "codex", "kimi"),
            max_agent_switches=1,
        )
    )
    process_for_agent, calls = _agent_outcomes(
        {
            "claude": MaxRetriesExceededError([_attempt("claude failed", FailureType.AGENT_ERROR)]),
            "codex": MaxRetriesExceededError([_attempt("codex failed", FailureType.AGENT_ERROR)]),
            "kimi": None,
        }
    )

    with pytest.raises(MaxRetriesExceededError):
        run_issue_with_agent_fallback(
            issue=_fallback_issue("agent/claude"),
            config=config,
            agent="auto",
            process_for_agent=process_for_agent,
        )

    # max_agent_switches=1 means at most 2 agents; kimi is never tried.
    assert calls == ["claude", "codex"]


def test_fallback_budget_counts_candidate_steps_not_agent_names() -> None:
    """候选步数预算：同一 agent 的两个预设各消耗一步，超预算的后续候选不再尝试。

    封顶发生在阶梯调用方，候选序列本身不设长度上限
    （见 :func:`resolve_agent_fallback_candidate_specs`），换人预算按 ``(agent, preset)``
    候选计、不按去重后的 agent 名计。
    """
    config = AppConfig(
        runner=RunnerConfig(
            agent_fallback_candidates=(
                AgentFallbackCandidate(agent="claude", preset="max"),
                AgentFallbackCandidate(agent="claude", preset="high"),
                AgentFallbackCandidate(agent="kimi"),
            ),
            max_agent_switches=2,
        )
    )
    tried: list[tuple[str, str | None]] = []

    def process_for_agent(*, agent: str, **kwargs: object) -> None:
        tried.append((agent, kwargs.get("fallback_preset")))
        raise MaxRetriesExceededError([_attempt(f"{agent} failed", FailureType.AGENT_ERROR)])

    with pytest.raises(MaxRetriesExceededError):
        run_issue_with_agent_fallback(
            issue=_fallback_issue("agent/claude"),
            config=config,
            agent="claude",
            process_for_agent=process_for_agent,
        )

    assert tried == [("claude", None), ("claude", "max"), ("claude", "high")]


def test_fallback_merges_attempt_history_with_agent_labels() -> None:
    """Exhausting the chain raises merged, agent-stamped attempt history."""
    config = AppConfig(runner=RunnerConfig(agent_fallback_order=("claude", "codex")))
    process_for_agent, _calls = _agent_outcomes(
        {
            "claude": MaxRetriesExceededError([_attempt("claude failed", FailureType.AGENT_ERROR)]),
            "codex": ProviderCapacityError(
                "codex at capacity",
                [_attempt("codex capacity", FailureType.PROVIDER_CAPACITY)],
            ),
        }
    )

    with pytest.raises(MaxRetriesExceededError) as exc_info:
        run_issue_with_agent_fallback(
            issue=_fallback_issue("agent/claude"),
            config=config,
            agent="auto",
            process_for_agent=process_for_agent,
        )

    attempts = exc_info.value.attempt_results
    assert [attempt.agent for attempt in attempts] == ["claude", "codex"]


def test_fallback_single_agent_reraises_with_agent_stamp() -> None:
    """With fallback disabled, the single agent's failure is stamped."""
    process_for_agent, calls = _agent_outcomes(
        {"codex": MaxRetriesExceededError([_attempt("no commits", FailureType.NO_COMMITS)])}
    )

    with pytest.raises(MaxRetriesExceededError) as exc_info:
        run_issue_with_agent_fallback(
            issue=_fallback_issue("agent/codex"),
            config=AppConfig(runner=RunnerConfig(agent_fallback_order=())),
            agent="auto",
            process_for_agent=process_for_agent,
        )

    assert calls == ["codex"]
    assert exc_info.value.attempt_results[0].agent == "codex"


def test_stamp_attempts_with_agent_preserves_existing_label() -> None:
    """Stamping fills empty agent labels but never overwrites existing ones."""
    pre_labeled = AttemptResult(1, FailureType.SUCCESS, False, "x", agent="claude")
    unlabeled = AttemptResult(2, FailureType.NO_COMMITS, False, "y")

    stamped = _stamp_attempts_with_agent([pre_labeled, unlabeled], "codex")

    assert stamped[0].agent == "claude"
    assert stamped[1].agent == "codex"


def test_persist_attempt_result_writes_to_sqlite_and_github(tmp_path: Path) -> None:
    """Each attempt is persisted to SQLite and rendered into a GitHub comment."""
    import sqlite3

    from backend.infrastructure.persistence.console_store import SqliteConsoleStore

    fake_client = FakeGitHubClient()
    # 必须用 tmp_path：硬编码的共享 /tmp 路径会残留 WAL -wal/-shm 边车文件，
    # 下次运行在首个 PRAGMA 上报 disk I/O error（独占 tmp_path 保证每次全新）。
    db_path = tmp_path / "attempt-records.db"
    store = SqliteConsoleStore(db_path)

    result = AttemptResult(
        attempt_number=1,
        failure_type=FailureType.NO_COMMITS,
        recovered=False,
        detail="No commits.",
        agent="claude",
        started_at="2026-06-26T10:00:00",
        finished_at="2026-06-26T10:00:05",
        duration_seconds=5.0,
    )

    from backend.core.use_cases.agent_runner_orchestrate import _persist_attempt_result

    _persist_attempt_result(
        result=result,
        attempt_results=[result],
        repo_id="test-repo",
        issue_number=42,
        github_client=fake_client,
        run_history_store=store,
    )

    # SQLite
    with sqlite3.connect(str(db_path)) as conn:
        rows = conn.execute(
            "SELECT repo_id, issue_number, agent, attempt_number, failure_type, "
            "recovered, detail, duration_seconds FROM attempt_records"
        ).fetchall()
    assert len(rows) == 1
    row = rows[0]
    assert row[0] == "test-repo"
    assert row[1] == 42
    assert row[2] == "claude"
    assert row[3] == 1
    assert row[4] == "no_commits"
    assert row[5] == 0
    assert row[6] == "No commits."
    assert row[7] == 5.0

    # GitHub: first attempt creates a new comment
    comment_calls = [c for c in fake_client.calls if c["method"] == "comment_issue"]
    assert len(comment_calls) == 1
    assert "<!-- kc:attempt-history -->" in comment_calls[0]["body"]
    assert "claude" in comment_calls[0]["body"]
    assert "5.0s" in comment_calls[0]["body"]


def test_persist_attempt_result_updates_existing_github_comment() -> None:
    """Subsequent attempts update the existing attempt-history comment."""
    fake_client = FakeGitHubClient()
    # Seed an existing attempt-history comment
    fake_client.comment_issue(42, "<!-- kc:attempt-history -->\nold body")
    fake_client.calls.clear()

    result = AttemptResult(
        attempt_number=2,
        failure_type=FailureType.SUCCESS,
        recovered=True,
        detail="Done.",
        agent="claude",
        started_at="",
        finished_at="",
        duration_seconds=3.0,
    )

    from backend.core.use_cases.agent_runner_orchestrate import _persist_attempt_result

    _persist_attempt_result(
        result=result,
        attempt_results=[result],
        repo_id="test-repo",
        issue_number=42,
        github_client=fake_client,
        run_history_store=None,
    )

    edit_calls = [c for c in fake_client.calls if c["method"] == "edit_issue_comment"]
    assert len(edit_calls) == 1
    assert "<!-- kc:attempt-history -->" in edit_calls[0]["body"]
    assert "Done." in edit_calls[0]["body"]
    comment_calls = [c for c in fake_client.calls if c["method"] == "comment_issue"]
    assert len(comment_calls) == 0


def _make_attempt_result(*, agent: str, attempt_number: int, detail: str) -> AttemptResult:
    """Build a failed attempt whose detail is unique enough to assert on."""
    return AttemptResult(
        attempt_number=attempt_number,
        failure_type=FailureType.AGENT_ERROR,
        recovered=False,
        detail=detail,
        agent=agent,
        started_at="2026-07-28T03:17:58+00:00",
        finished_at="2026-07-28T03:35:38+00:00",
        duration_seconds=1059.9,
    )


def _latest_history_body(fake_client: FakeGitHubClient) -> str:
    """Return the body of the most recent attempt-history comment write."""
    history_writes = [
        call
        for call in fake_client.calls
        if call["method"] in {"comment_issue", "edit_issue_comment"}
        and "<!-- kc:attempt-history -->" in call.get("body", "")
    ]
    return history_writes[-1]["body"]


def test_persist_attempt_result_keeps_earlier_agent_rows(tmp_path: Path) -> None:
    """A fallback agent's first attempt must not wipe the previous agent's rows.

    Reproduces the freshai#99 report: claude burned its recovery budget, the
    chain switched to kimi, and kimi's attempt 1 re-rendered the live comment
    from an empty in-memory list — erasing every claude row from the Issue.
    """
    from backend.core.use_cases.agent_runner_orchestrate import _persist_attempt_result
    from backend.infrastructure.persistence.console_store import SqliteConsoleStore

    fake_client = FakeGitHubClient()
    store = SqliteConsoleStore(tmp_path / "console.db")
    claude_attempts: list[AttemptResult] = []
    for attempt_number in (1, 2):
        claude_attempt = _make_attempt_result(
            agent="claude",
            attempt_number=attempt_number,
            detail=f"claude failed round {attempt_number}",
        )
        claude_attempts.append(claude_attempt)
        _persist_attempt_result(
            result=claude_attempt,
            attempt_results=list(claude_attempts),
            repo_id="freshai",
            issue_number=99,
            github_client=fake_client,
            run_history_store=store,
        )

    # 跨 agent fallback：kimi 接手时内存列表只有它自己的第 1 轮。
    kimi_attempt = _make_attempt_result(
        agent="kimi", attempt_number=1, detail="kimi failed round 1"
    )
    _persist_attempt_result(
        result=kimi_attempt,
        attempt_results=[kimi_attempt],
        repo_id="freshai",
        issue_number=99,
        github_client=fake_client,
        run_history_store=store,
    )

    latest_body = _latest_history_body(fake_client)
    assert "claude failed round 1" in latest_body
    assert "claude failed round 2" in latest_body
    assert "kimi failed round 1" in latest_body


def test_persist_attempt_result_keeps_rows_from_earlier_claim(tmp_path: Path) -> None:
    """A re-claim whose attempt numbering restarts extends the trail, not replaces it."""
    from backend.core.use_cases.agent_runner_orchestrate import _persist_attempt_result
    from backend.infrastructure.persistence.console_store import SqliteConsoleStore

    fake_client = FakeGitHubClient()
    store = SqliteConsoleStore(tmp_path / "console.db")
    first_claim_attempt = _make_attempt_result(
        agent="claude", attempt_number=1, detail="first claim failure"
    )
    _persist_attempt_result(
        result=first_claim_attempt,
        attempt_results=[first_claim_attempt],
        repo_id="freshai",
        issue_number=99,
        github_client=fake_client,
        run_history_store=store,
    )

    # 新进程重新 claim：内存列表又从 attempt 1 开始。
    second_claim_attempt = _make_attempt_result(
        agent="claude", attempt_number=1, detail="second claim failure"
    )
    _persist_attempt_result(
        result=second_claim_attempt,
        attempt_results=[second_claim_attempt],
        repo_id="freshai",
        issue_number=99,
        github_client=fake_client,
        run_history_store=store,
    )

    latest_body = _latest_history_body(fake_client)
    assert "first claim failure" in latest_body
    assert "second claim failure" in latest_body


def test_persist_attempt_result_notes_omitted_older_attempts(tmp_path: Path) -> None:
    """Beyond the row cap the comment keeps the latest rows and says so."""
    from backend.core.shared.interfaces.runner_console import AttemptRecord
    from backend.core.use_cases.agent_runner_orchestrate import _persist_attempt_result
    from backend.core.use_cases.agent_runner_run_history import ATTEMPT_HISTORY_MAX_ROWS
    from backend.infrastructure.persistence.console_store import SqliteConsoleStore

    fake_client = FakeGitHubClient()
    store = SqliteConsoleStore(tmp_path / "console.db")
    for attempt_number in range(1, ATTEMPT_HISTORY_MAX_ROWS + 1):
        store.append_attempt(
            AttemptRecord(
                repo_id="freshai",
                issue_number=99,
                agent="claude",
                attempt_number=attempt_number,
                failure_type="agent_error",
                recovered=False,
                detail=f"stored failure {attempt_number}",
                started_at="2026-07-28T03:17:58+00:00",
                finished_at="2026-07-28T03:35:38+00:00",
                duration_seconds=10.0,
            )
        )

    newest_attempt = _make_attempt_result(agent="kimi", attempt_number=1, detail="newest failure")
    _persist_attempt_result(
        result=newest_attempt,
        attempt_results=[newest_attempt],
        repo_id="freshai",
        issue_number=99,
        github_client=fake_client,
        run_history_store=store,
    )

    latest_body = _latest_history_body(fake_client)
    assert f"Older attempts omitted; showing the latest {ATTEMPT_HISTORY_MAX_ROWS}." in latest_body
    assert "stored failure 1 " not in latest_body
    assert "stored failure 2 " in latest_body
    assert "newest failure" in latest_body


def test_run_once_switches_agent_on_provider_capacity(monkeypatch) -> None:
    """run_once wires the fallback chain: capacity on agent 1 switches to agent 2."""

    fake_client = FakeGitHubClient()
    issue = _make_ready_issue(123, "Example", "", ("agent/ready", "agent/codex"))
    fake_client.list_ready_issues = lambda ready_label, limit: [issue]
    seen_agents: list[str] = []

    def _fake_implementation(*, agent: str, **_kwargs: object) -> None:
        seen_agents.append(agent)
        if agent == "codex":
            raise ProviderCapacityError(
                "429 usage limit",
                [_attempt("codex at capacity", FailureType.PROVIDER_CAPACITY)],
            )

    stub_queue_implementation(monkeypatch, _fake_implementation)
    config = AppConfig(runner=RunnerConfig(agent_fallback_order=("codex", "claude")))

    exit_code = run_once(
        repo_path=Path("."),
        config=config,
        dry_run=False,
        agent="auto",
        max_issues=1,
        github_client=fake_client,
        process_runner=_preflight_ok_runner(),
    )

    assert exit_code == 0
    assert seen_agents == ["codex", "claude"]


def test_run_once_marks_failed_with_merged_history_when_all_agents_fail(
    monkeypatch,
) -> None:
    """When every fallback agent fails, the comment merges per-agent history."""

    fake_client = FakeGitHubClient()
    issue = _make_ready_issue(123, "Example", "", ("agent/ready", "agent/codex"))
    fake_client.list_ready_issues = lambda ready_label, limit: [issue]

    def _fake_implementation(*, agent: str, **_kwargs: object) -> None:
        raise MaxRetriesExceededError(
            [_attempt(f"{agent} executor crashed", FailureType.AGENT_ERROR)]
        )

    stub_queue_implementation(monkeypatch, _fake_implementation)
    config = AppConfig(runner=RunnerConfig(agent_fallback_order=("codex", "claude")))

    exit_code = run_once(
        repo_path=Path("."),
        config=config,
        dry_run=False,
        agent="auto",
        max_issues=1,
        github_client=fake_client,
        process_runner=_preflight_ok_runner(),
    )

    assert exit_code == 1
    failed_calls = [
        c
        for c in fake_client.calls
        if c["method"] == "edit_issue_labels" and "agent/failed" in c.get("add", [])
    ]
    assert len(failed_calls) == 1
    failure_comment = [c for c in fake_client.calls if c["method"] == "comment_issue"][-1]["body"]
    assert "| codex |" in failure_comment
    assert "| claude |" in failure_comment


def _record_missing_pnpm_worktree(worktree_path: Path) -> None:
    """在指定 worktree 里落一份「pnpm 缺失、依赖未就绪」的准备诊断。"""
    write_dependency_preparation_report(
        worktree_path,
        DependencyPreparationReport(
            worktree_path=str(worktree_path),
            records=(
                FrontendProjectRecord(
                    project_path="frontend",
                    outcome=OUTCOME_NOT_PREPARED,
                    reason=REASON_TOOL_MISSING,
                    package_manager="pnpm",
                    requires_user_action=USER_ACTION_HOST_TOOLCHAIN,
                    detail="pnpm is not on PATH",
                ),
            ),
        ),
    )
    confirm_legacy_workspace(worktree_path.parent, worktree_path, 123)


def _missing_tool_error() -> FileNotFoundError:
    """复刻真实缺可执行文件时 subprocess 抛出的异常形状。"""
    launch_error = FileNotFoundError(2, "No such file or directory")
    launch_error.filename = "pnpm"
    return launch_error


def _run_issue_that_crashes_on_missing_pnpm(
    monkeypatch: pytest.MonkeyPatch,
    fake_client: FakeGitHubClient,
    tmp_path: Path,
) -> int:
    """走真实 run_once 派发：Agent 执行阶段缺 pnpm 可执行文件时的失败归属。

    让工作流实现节点抛出与 subprocess 一致的 :class:`FileNotFoundError`。
    """

    issue = _make_ready_issue(123, "Example", "", ("agent/ready", "agent/codex"))
    fake_client.list_ready_issues = lambda ready_label, limit: [issue]

    def _raise_missing_tool(*, agent: str, **_kwargs: object) -> None:
        del agent
        raise _missing_tool_error()

    stub_queue_implementation(monkeypatch, _raise_missing_tool)
    config = AppConfig(
        runner=RunnerConfig(agent_fallback_order=("codex",)),
        worktree=WorktreeConfig(path_command="echo wt-{issue_number}"),
    )
    process_runner = _preflight_ok_runner()
    process_runner.responses[("echo", "wt-123")] = CommandResult(
        command=("echo", "wt-123"), return_code=0, stdout="wt-123\n", stderr=""
    )

    return run_once(
        repo_path=tmp_path,
        config=config,
        dry_run=False,
        agent="auto",
        max_issues=1,
        github_client=fake_client,
        process_runner=process_runner,
    )


@pytest.mark.parametrize("recovery_store_unavailable", [False, True])
def test_run_once_preserves_permission_handoff_when_notification_fails(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, recovery_store_unavailable: bool
) -> None:
    """权限拒绝须停止执行并保留本地报告，即使 GitHub 评论失败。"""

    from backend.infrastructure.persistence.console_store import SqliteConsoleStore

    history = SqliteConsoleStore(tmp_path / "console.db")
    recovery_store_path = tmp_path / "runner.db"
    recovery_store = SqliteRunnerRecoveryStore(recovery_store_path)
    if recovery_store_unavailable:
        with sqlite3.connect(recovery_store_path) as database:
            database.execute(
                "CREATE TRIGGER reject_recovery_run BEFORE INSERT ON runner_recovery_runs "
                "BEGIN SELECT RAISE(ABORT, 'recovery store unavailable'); END"
            )
    fake_client = FakeGitHubClient()
    monkeypatch.setattr(fake_client, "recovery_store", recovery_store, raising=False)
    issue = _make_ready_issue(123, "Example", "", ("agent/ready", "agent/codex"))
    fake_client.list_ready_issues = lambda ready_label, limit: [issue]
    attempt_count = 0
    notification_bodies: list[str] = []

    def reject_publication(**_kwargs: object) -> None:
        nonlocal attempt_count
        attempt_count += 1
        raise GitHubApiPermissionError("GitHub API permission denied")

    def reject_notification(_issue_number: int, body: str) -> None:
        notification_bodies.append(body)
        raise OSError("GitHub notification unavailable")

    stub_queue_implementation(monkeypatch, reject_publication)
    monkeypatch.setattr(fake_client, "comment_issue", reject_notification)
    exit_code = run_once(
        repo_path=tmp_path,
        config=AppConfig(runner=RunnerConfig(agent_fallback_order=("codex",))),
        dry_run=False,
        agent="auto",
        max_issues=1,
        github_client=fake_client,
        process_runner=_preflight_ok_runner(),
        repo_id="owner/repo",
        run_history_store=history,
    )

    assert exit_code == 1
    assert attempt_count == 1
    recovery_run = recovery_store.get_run("repo:owner/repo:issue:123")
    report_path = tmp_path / ".agent-runner" / "recovery" / "issue-123.md"
    report_text = report_path.read_text(encoding="utf-8")
    if recovery_store_unavailable:
        assert recovery_run is None
        assert notification_bodies == []
        assert "未决写入状态未知" in report_text
        assert "无未决操作记录" not in report_text
        assert "再使用 `kc run --issue 123` 继续。" in report_text
    else:
        assert recovery_run is not None
        assert recovery_run.recovery_state == "needs_human"
        assert recovery_run.failure_category.value == "auth"
        assert notification_bodies == [report_text]
        [blocked_run] = history.list_recent_runs(repo_id="owner/repo")
        assert blocked_run.outcome == "blocked"
        assert blocked_run.error_summary == "GitHub API permission denied"
    assert all("agent/failed" not in labels for labels in _label_transitions(fake_client))


def _label_transitions(fake_client: FakeGitHubClient) -> list[set[str]]:
    """收集本轮对 Issue 做过的工作流标签迁移集合。"""
    return [
        set(call.get("add", []))
        for call in fake_client.calls
        if call["method"] == "edit_issue_labels"
    ]


def test_run_once_routes_dependency_environment_block_to_blocked(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """失败能归因到「主机缺 pnpm」时改判成可恢复的 agent/blocked，不是 agent/failed。

    回归护点：Issue #290 要求环境事实走等人决定的可恢复状态（``kc blocked-continue``
    可续），而 ``agent/failed`` 只表示 Agent/执行本身失败。
    """
    fake_client = FakeGitHubClient()
    _record_missing_pnpm_worktree(tmp_path / "wt-123")

    exit_code = _run_issue_that_crashes_on_missing_pnpm(monkeypatch, fake_client, tmp_path)

    assert exit_code == 1
    assert any("agent/blocked" in added for added in _label_transitions(fake_client))
    assert not any("agent/failed" in added for added in _label_transitions(fake_client))
    comment_bodies = [c["body"] for c in fake_client.calls if c["method"] == "comment_issue"]
    assert any("blocked_dependency_environment" in body for body in comment_bodies)
    assert any("Missing required executable(s): pnpm." in body for body in comment_bodies)


def test_run_once_keeps_failed_without_dependency_evidence(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """worktree 里没有依赖诊断可对账时，同样的异常仍是 agent/failed：判据不被稀释。"""
    fake_client = FakeGitHubClient()
    (tmp_path / "wt-123").mkdir(parents=True, exist_ok=True)

    exit_code = _run_issue_that_crashes_on_missing_pnpm(monkeypatch, fake_client, tmp_path)

    assert exit_code == 1
    assert not any("agent/blocked" in added for added in _label_transitions(fake_client))
    assert any("agent/failed" in added for added in _label_transitions(fake_client))


def test_run_once_parallel_runs_issues_concurrently(monkeypatch, tmp_path) -> None:
    """concurrency>1 claims up to `concurrency` issues and runs them in parallel.

    A barrier of width 3 only releases if all three workers reach it at once, so
    passing proves both the raised claim limit (max(max_issues, concurrency)) and
    real parallelism.
    """

    fake_client = FakeGitHubClient()
    issues = [_make_ready_issue(n, f"I{n}", "", ("agent/ready",)) for n in (1, 2, 3)]
    fake_client.list_ready_issues = lambda ready_label, limit: list(issues)
    barrier = threading.Barrier(3, timeout=5)
    reached: list[int] = []

    def _fake_implementation(*, agent: str, issue, **_kwargs: object) -> None:
        try:
            barrier.wait()
            reached.append(issue.number)
        except threading.BrokenBarrierError:  # pragma: no cover - failure path
            pass

    stub_queue_implementation(monkeypatch, _fake_implementation)

    exit_code = run_once(
        repo_path=tmp_path,
        config=AppConfig(),
        dry_run=False,
        agent="auto",
        max_issues=1,
        github_client=fake_client,
        process_runner=_preflight_ok_runner(),
        repo_id="testrepo",
        concurrency=3,
    )

    assert exit_code == 0
    assert sorted(reached) == [1, 2, 3]


def test_run_once_parallel_aggregates_exit_code(monkeypatch, tmp_path) -> None:
    """One failing issue makes the whole parallel pass return exit code 1."""

    fake_client = FakeGitHubClient()
    issues = [_make_ready_issue(n, f"I{n}", "", ("agent/ready",)) for n in (1, 2)]
    fake_client.list_ready_issues = lambda ready_label, limit: list(issues)

    def _fake_implementation(*, agent: str, issue, **_kwargs: object) -> None:
        if issue.number == 2:
            raise MaxRetriesExceededError([_attempt("boom", FailureType.NO_COMMITS)])

    stub_queue_implementation(monkeypatch, _fake_implementation)

    exit_code = run_once(
        repo_path=tmp_path,
        config=AppConfig(),
        dry_run=False,
        agent="auto",
        max_issues=2,
        github_client=fake_client,
        process_runner=_preflight_ok_runner(),
        repo_id="testrepo",
        concurrency=2,
    )

    assert exit_code == 1


def test_run_once_parallel_writes_per_issue_logs(monkeypatch, tmp_path) -> None:
    """Parallel passes write one log file per Issue under logs/agent-runner/issues."""

    fake_client = FakeGitHubClient()
    issues = [_make_ready_issue(n, f"I{n}", "", ("agent/ready",)) for n in (1, 2)]
    fake_client.list_ready_issues = lambda ready_label, limit: list(issues)

    def _fake_implementation(*, agent: str, issue, **_kwargs: object) -> None:
        return None

    stub_queue_implementation(monkeypatch, _fake_implementation)

    run_once(
        repo_path=tmp_path,
        config=AppConfig(),
        dry_run=False,
        agent="auto",
        max_issues=2,
        github_client=fake_client,
        process_runner=_preflight_ok_runner(),
        repo_id="testrepo",
        concurrency=2,
    )

    issue_log_dir = tmp_path / "logs" / "agent-runner" / "issues" / "testrepo"
    assert list(issue_log_dir.glob("issue-1-*.log"))
    assert list(issue_log_dir.glob("issue-2-*.log"))


def test_run_once_sequential_default_writes_per_issue_logs(monkeypatch, tmp_path) -> None:
    """concurrency<=1 的串行路径同样为每个 Issue 建立 per-Issue 日志文件。

    Issue #157：单次 ``iar run`` 的可见输出也要落到
    ``logs/agent-runner/issues/<repo_id>/``，供第二终端 / Console 按 Issue
    续读；原启动终端的可读输出经 console_sink 原样保留。
    """

    fake_client = FakeGitHubClient()
    issues = [_make_ready_issue(n, f"I{n}", "", ("agent/ready",)) for n in (1, 2)]
    fake_client.list_ready_issues = lambda ready_label, limit: list(issues)

    def _fake_implementation(*, agent: str, issue, **_kwargs: object) -> None:
        return None

    stub_queue_implementation(monkeypatch, _fake_implementation)

    run_once(
        repo_path=tmp_path,
        config=AppConfig(),
        dry_run=False,
        agent="auto",
        max_issues=2,
        github_client=fake_client,
        process_runner=_preflight_ok_runner(),
        repo_id="testrepo",
        concurrency=1,
    )

    issue_log_dir = tmp_path / "logs" / "agent-runner" / "issues" / "testrepo"
    # 每个 Issue 各自一份尝试日志（文件名含 Issue 编号与时间戳）。
    assert len(list(issue_log_dir.glob("issue-1-*.log"))) == 1
    assert len(list(issue_log_dir.glob("issue-2-*.log"))) == 1


def test_run_once_log_base_overrides_repo_path_logs(monkeypatch, tmp_path) -> None:
    """显式 ``log_base`` 时 per-Issue 日志落在该目录，而不是 ``repo_path/logs``。"""

    fake_client = FakeGitHubClient()
    issues = [_make_ready_issue(1, "I1", "", ("agent/ready",))]
    fake_client.list_ready_issues = lambda ready_label, limit: list(issues)
    stub_queue_implementation(monkeypatch, lambda **_kwargs: None)
    checkout_path = tmp_path / "checkout"
    checkout_path.mkdir()
    registered_logs = tmp_path / "registered" / "logs"

    run_once(
        repo_path=checkout_path,
        config=AppConfig(),
        dry_run=False,
        agent="auto",
        max_issues=1,
        github_client=fake_client,
        process_runner=_preflight_ok_runner(),
        repo_id="testrepo",
        log_base=registered_logs,
    )

    issue_log_dir = registered_logs / "agent-runner" / "issues" / "testrepo"
    assert len(list(issue_log_dir.glob("issue-1-*.log"))) == 1
    assert not (checkout_path / "logs").exists()


# ─────────────────────────────────────────────────────────────────────────────
# 统一并发上限：run_once 的 ready 认领闸门（PRD P1-FEAT-20261010-011714）
# ─────────────────────────────────────────────────────────────────────────────


def _dry_run_selected_issue_numbers(caplog: pytest.LogCaptureFixture) -> list[int]:
    """从 DRY RUN 汇总里取出本轮实际认领的 Issue 编号。"""
    return [
        int(line.split("Issue #", 1)[1].split(" ", 1)[0])
        for line in caplog.text.splitlines()
        if "would process Issue #" in line
    ]


def test_run_once_execution_ceiling_limits_new_ready_claims(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """生效上限 2、无在途 running → 本轮只认领 2 个新 ready（配额 3 用不满）。"""
    fake_client = FakeGitHubClient()
    fake_client.list_ready_issues = lambda ready_label, limit: [
        _make_ready_issue(n, f"I{n}", "", ("agent/ready",)) for n in (7, 8, 9)
    ]
    with caplog.at_level(logging.INFO):
        exit_code = run_once(
            repo_path=Path("."),
            config=AppConfig(),
            dry_run=True,
            agent="auto",
            max_issues=3,
            github_client=fake_client,
            process_runner=FakeProcessRunner(),
            execution_ceiling=2,
        )
    assert exit_code == 0
    assert "Concurrency ceiling: ceiling=2 running=0 ready_budget=2" in caplog.text
    assert _dry_run_selected_issue_numbers(caplog) == [7, 8]


def test_run_once_ceiling_saturated_by_running_claims_zero_new_ready(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """在途 running 已占满上限 → ready 通道零认领，但恢复通道保持原配额。

    认领预算 = max(0, ceiling − 在途数)；running / blocked 是恢复性处理，
    不新增并发，不受上限压低——否则卡住的在途 Issue 会因补位闸门饿死。
    """
    fake_client = FakeGitHubClient()
    fake_client.list_ready_issues = lambda ready_label, limit: [
        _make_ready_issue(7, "I7", "", ("agent/ready",))
    ]
    fake_client.set_list_issues_by_label_result(
        [
            _make_ready_issue(21, "R21", "", ("agent/running",)),
            _make_ready_issue(22, "R22", "", ("agent/running",)),
            _make_ready_issue(23, "R23", "", ("agent/running",)),
        ]
    )
    with caplog.at_level(logging.INFO):
        exit_code = run_once(
            repo_path=Path("."),
            config=AppConfig(),
            dry_run=True,
            agent="auto",
            max_issues=3,
            github_client=fake_client,
            process_runner=FakeProcessRunner(),
            execution_ceiling=2,
        )
    assert exit_code == 0
    assert "Concurrency ceiling: ceiling=2 running=at least 3 ready_budget=0" in caplog.text
    assert _dry_run_selected_issue_numbers(caplog) == []
    count_call = [call for call in fake_client.calls if call["method"] == "list_issues_by_label"]
    assert count_call[0]["state"] == "open"
    assert count_call[0]["limit"] == 3
    recovery_calls = [
        call for call in fake_client.calls if call["method"] == "list_review_candidate_issues"
    ]
    assert recovery_calls
    assert all(call["limit"] == 3 for call in recovery_calls)


@pytest.mark.parametrize(
    ("running_issues", "expected_issue_kinds"),
    [
        ([], [(8, "direct_pr_cleanup"), (9, "ready")]),
        (
            [_make_ready_issue(21, "Already running", "", ("agent/running",))],
            [(8, "direct_pr_cleanup")],
        ),
    ],
    ids=("cleanup-does-not-consume-ready-budget", "cleanup-survives-saturated-ceiling"),
)
def test_run_once_direct_pr_cleanup_bypasses_ready_claim_budget(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    running_issues: list[IssueSummary],
    expected_issue_kinds: list[tuple[int, str]],
) -> None:
    """Direct PR 收尾不消耗新认领预算；额度满时也照常进入收尾通道。"""
    from backend.core.use_cases import agent_runner_orchestration_runtime as runtime

    cleanup_issue = _make_ready_issue(
        8,
        "Published Direct PR handoff",
        "<!-- kc:depends-on #1 -->",
        ("agent/ready",),
    )
    regular_ready_issue = _make_ready_issue(9, "New work", "", ("agent/ready",))
    fake_client = FakeGitHubClient()
    fake_client.list_ready_issues = lambda ready_label, limit: [cleanup_issue, regular_ready_issue]
    fake_client.set_list_issues_by_label_result(running_issues)
    monkeypatch.setattr(
        runtime,
        "_has_published_direct_pr_handoff",
        lambda _github_client, issue: issue.number == cleanup_issue.number,
    )

    with caplog.at_level(logging.INFO):
        exit_code = run_once(
            repo_path=Path("."),
            config=AppConfig(),
            dry_run=True,
            agent="auto",
            max_issues=2,
            github_client=fake_client,
            process_runner=FakeProcessRunner(),
            concurrency=2,
            execution_ceiling=1,
        )

    assert exit_code == 0
    expected_running_count = len(running_issues)
    expected_ready_budget = 1 - expected_running_count
    assert (
        f"Concurrency ceiling: ceiling=1 running={expected_running_count} "
        f"ready_budget={expected_ready_budget}"
    ) in caplog.text
    actual_issue_kinds = [
        (issue_number, issue_kind)
        for issue_number, issue_kind in ((8, "direct_pr_cleanup"), (9, "ready"))
        if f"would process Issue #{issue_number} ({issue_kind})" in caplog.text
    ]
    assert actual_issue_kinds == expected_issue_kinds


def test_run_once_running_count_failure_claims_zero_fail_closed(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """在途数查询异常时 fail-closed：本轮零认领，daemon 不因此崩溃。"""
    fake_client = FakeGitHubClient()
    fake_client.list_ready_issues = lambda ready_label, limit: [
        _make_ready_issue(7, "I7", "", ("agent/ready",))
    ]

    def _boom(label: str, limit: int, state: str = "all") -> list[IssueSummary]:
        raise RuntimeError("gh unavailable")

    fake_client.list_issues_by_label = _boom
    with caplog.at_level(logging.INFO):
        exit_code = run_once(
            repo_path=Path("."),
            config=AppConfig(),
            dry_run=True,
            agent="auto",
            max_issues=2,
            github_client=fake_client,
            process_runner=FakeProcessRunner(),
            execution_ceiling=2,
        )
    assert exit_code == 0
    assert "claiming zero new Issues this pass (fail-closed)" in caplog.text
    assert _dry_run_selected_issue_numbers(caplog) == []


def test_run_once_running_count_failure_keeps_recovery_discovery(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """计数与标签候选查询同时失败时，用 open Issue 扫描继续运行恢复通道。"""
    from backend.core.use_cases import agent_runner_orchestrate as orchestrate

    running_label = AppConfig().labels.running
    running_issue = _make_ready_issue(21, "Running recovery", "", (running_label,))
    fake_client = FakeGitHubClient()
    fake_client.list_ready_issues = lambda ready_label, limit: [
        _make_ready_issue(7, "Ready", "", ("agent/ready",))
    ]

    def _fail_running_label_query(labels: list[str], limit: int) -> list[IssueSummary]:
        if running_label in labels:
            raise RuntimeError("running label query unavailable")
        return []

    def _running_count_fails(
        label: str | None, limit: int, state: str = "all"
    ) -> list[IssueSummary]:
        if label == running_label:
            raise RuntimeError("running count unavailable")
        if label is None and state == "open":
            return [running_issue]
        return []

    fake_client.list_review_candidate_issues = _fail_running_label_query
    fake_client.list_issues_by_label = _running_count_fails
    monkeypatch.setattr(
        orchestrate,
        "_has_existing_local_commit_ready_for_publish",
        lambda **_kwargs: False,
    )
    monkeypatch.setattr(orchestrate, "_worktree_needs_rebase_recovery", lambda **_kwargs: True)

    with caplog.at_level(logging.INFO):
        exit_code = run_once(
            repo_path=Path("."),
            config=AppConfig(),
            dry_run=True,
            agent="auto",
            max_issues=2,
            github_client=fake_client,
            process_runner=FakeProcessRunner(),
            execution_ceiling=2,
        )

    assert exit_code == 0
    assert "claiming zero new Issues this pass (fail-closed)" in caplog.text
    assert "retrying with a bounded open-Issue scan" in caplog.text
    assert "would process Issue #21 (running_publish_recovery)" in caplog.text
    assert _dry_run_selected_issue_numbers(caplog) == [21]


def test_run_once_without_ceiling_keeps_explicit_path_fully_exempt(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """不传 execution_ceiling（显式 run / --all-ready 默认）→ 不数在途、全量认领。

    人显式点名的路径保持既有语义：即便 GitHub 上有在途 running，也不挤占
    本轮配额；闸门只属于自动执行（daemon / 控制台全局开始）。
    """
    fake_client = FakeGitHubClient()
    fake_client.list_ready_issues = lambda ready_label, limit: [
        _make_ready_issue(n, f"I{n}", "", ("agent/ready",)) for n in (7, 8)
    ]
    fake_client.set_list_issues_by_label_result(
        [_make_ready_issue(21, "R21", "", ("agent/running",))]
    )
    with caplog.at_level(logging.INFO):
        run_once(
            repo_path=Path("."),
            config=AppConfig(),
            dry_run=True,
            agent="auto",
            max_issues=2,
            github_client=fake_client,
            process_runner=FakeProcessRunner(),
        )
    assert not [call for call in fake_client.calls if call["method"] == "list_issues_by_label"]
    assert _dry_run_selected_issue_numbers(caplog) == [7, 8]
