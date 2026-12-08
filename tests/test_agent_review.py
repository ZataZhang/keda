"""Tests for the pre-push AI review gate."""

from __future__ import annotations

import json as _json
import subprocess
from pathlib import Path

import pytest

from backend.core.shared.models.agent_runner import (
    AppConfig,
    CommandResult,
    IssueSummary,
    PrePrReviewConfig,
    RunnerConfig,
)
from backend.core.use_cases.agent_review import (
    build_review_packet,
    parse_reviewer_decision,
    run_pre_pr_review,
)
from backend.core.use_cases.agent_review_comment import (
    build_pre_pr_review_result_comment,
)
from backend.core.use_cases.agent_runner_events import (
    format_event_marker,
    parse_latest_event_marker,
    parse_latest_pending_rework_marker,
)
from backend.core.use_cases.agent_runner_failure import (
    AgentExecutionError,
    HumanActionRequiredError,
    ProviderCapacityError,
)
from backend.infrastructure.process_runner import CommandFailedError
from tests.conftest import FakeGitHubClient, FakeProcessRunner


def test_format_event_marker_basic() -> None:
    """Marker should contain phase, cycle, and version."""
    marker = format_event_marker(phase="implementation_complete", cycle=1)
    assert "version=1" in marker
    assert "phase=implementation_complete" in marker
    assert "cycle=1" in marker


def test_format_event_marker_with_optional_fields() -> None:
    """Marker should include optional fields when provided."""
    marker = format_event_marker(
        phase="pre_pr_review",
        cycle=2,
        head_sha="abc123",
        base_sha="def456",
        pr_branch="issue-42",
        action="repair_pr_branch",
    )
    assert "head=abc123" in marker
    assert "base=def456" in marker
    assert "pr_branch=issue-42" in marker
    assert "action=repair_pr_branch" in marker


def test_parse_latest_event_marker_finds_latest() -> None:
    """Parser should return the most recent marker."""
    comments = [
        "<!-- kc:event version=1 phase=old cycle=1 head=aaa -->",
        "some text",
        "<!-- kc:event version=1 phase=new cycle=2 head=bbb action=rebase_pr_branch -->",
    ]
    marker = parse_latest_event_marker(comments)
    assert marker is not None
    assert marker.phase == "new"
    assert marker.cycle == 2
    assert marker.head_sha == "bbb"
    assert marker.action == "rebase_pr_branch"


def test_parse_latest_event_marker_returns_none_when_missing() -> None:
    """Parser should return None when no marker exists."""
    assert parse_latest_event_marker(["no marker here"]) is None


def test_parse_pending_rework_marker_ignores_later_observer_marker() -> None:
    """A later supervisor marker must not hide a queued rework request."""
    comments = [
        format_event_marker(
            phase="post_pr_rework_requested",
            cycle=1,
            head_sha="abc123",
            pr_branch="issue-1",
            action="repair_pr_branch",
        ),
        format_event_marker(
            phase="post_pr_supervisor",
            cycle=2,
            head_sha="abc123",
            checks_state="FAILURE",
            mergeable=True,
        ),
    ]

    latest_marker = parse_latest_event_marker(comments)
    pending_marker = parse_latest_pending_rework_marker(comments)

    assert latest_marker is not None
    assert latest_marker.phase == "post_pr_supervisor"
    assert pending_marker is not None
    assert pending_marker.phase == "post_pr_rework_requested"
    assert pending_marker.pr_branch == "issue-1"
    assert pending_marker.action == "repair_pr_branch"


def test_parse_pending_rework_marker_stops_after_completion() -> None:
    """A completed rework request should not be reprocessed."""
    comments = [
        format_event_marker(
            phase="post_pr_rework_requested",
            cycle=1,
            head_sha="abc123",
            pr_branch="issue-1",
            action="rebase_pr_branch",
        ),
        format_event_marker(
            phase="rebase_repair_complete",
            cycle=1,
            head_sha="def456",
        ),
        format_event_marker(
            phase="post_pr_supervisor",
            cycle=2,
            head_sha="def456",
        ),
    ]

    assert parse_latest_pending_rework_marker(comments) is None


def test_parse_event_marker_with_new_fields() -> None:
    """Parser should extract new optional fields from marker."""
    comment = (
        "<!-- kc:event version=1 phase=post_pr_supervisor cycle=3 "
        "head=abc123 base=def456 checks_state=FAILURE mergeable=true "
        "issue_comments_count=5 pr_comments_count=2 -->"
    )
    from backend.core.shared.models.agent_runner import ReviewEventMarker

    marker = parse_latest_event_marker([comment])
    assert marker is not None
    assert isinstance(marker, ReviewEventMarker)
    assert marker.checks_state == "FAILURE"
    assert marker.mergeable is True
    assert marker.issue_comments_count == 5
    assert marker.pr_comments_count == 2


def test_parse_event_marker_backward_compatible() -> None:
    """Old markers without new fields should parse without error."""
    comment = "<!-- kc:event version=1 phase=post_pr_supervisor cycle=1 head=abc123 -->"
    from backend.core.shared.models.agent_runner import ReviewEventMarker

    marker = parse_latest_event_marker([comment])
    assert marker is not None
    assert isinstance(marker, ReviewEventMarker)
    assert marker.checks_state is None
    assert marker.mergeable is None
    assert marker.issue_comments_count is None
    assert marker.pr_comments_count is None


def test_format_event_marker_with_new_fields() -> None:
    """Formatter should include new fields when provided."""
    marker = format_event_marker(
        phase="post_pr_supervisor",
        cycle=1,
        checks_state="PENDING",
        mergeable=False,
        issue_comments_count=3,
        pr_comments_count=1,
    )
    assert "checks_state=PENDING" in marker
    assert "mergeable=false" in marker
    assert "issue_comments_count=3" in marker
    assert "pr_comments_count=1" in marker


def test_context_changed_wide_detects_all_dimensions() -> None:
    """_context_changed_wide should detect changes in all six dimensions."""
    from dataclasses import replace

    from backend.core.shared.models.agent_runner import (
        PullRequestContext,
        ReviewEventMarker,
    )
    from backend.core.use_cases.review_once import _context_changed_wide

    pr_context = PullRequestContext(
        pr_url="https://github.com/example/repo/pull/1",
        branch="issue-1",
        head_sha="abc123",
        base_sha="def456",
        checks_state="PENDING",
        mergeable=True,
    )
    marker = ReviewEventMarker(
        version=1,
        phase="post_pr_supervisor",
        cycle=1,
        head_sha="abc123",
        base_sha="def456",
        checks_state="PENDING",
        mergeable=True,
        issue_comments_count=2,
        pr_comments_count=1,
    )
    # No change
    assert _context_changed_wide(pr_context, marker, "def456", 2, 1) is False

    # head_sha changed
    assert (
        _context_changed_wide(pr_context, replace(marker, head_sha="different"), "def456", 2, 1)
        is True
    )

    # base_sha changed
    assert (
        _context_changed_wide(pr_context, replace(marker, base_sha="different"), "def456", 2, 1)
        is True
    )

    # checks_state changed
    assert (
        _context_changed_wide(pr_context, replace(marker, checks_state="FAILURE"), "def456", 2, 1)
        is True
    )

    # mergeable changed
    assert (
        _context_changed_wide(pr_context, replace(marker, mergeable=False), "def456", 2, 1) is True
    )

    # issue_comments_count changed
    assert _context_changed_wide(pr_context, marker, "def456", 3, 1) is True

    # pr_comments_count changed
    assert _context_changed_wide(pr_context, marker, "def456", 2, 2) is True


def test_context_changed_wide_wakes_wait_for_checks_from_none_checks_state() -> None:
    """上一轮 wait_for_checks 且 checks_state 为空时，CI 进入终态应唤醒下一轮监督。"""
    from dataclasses import replace

    from backend.core.shared.models.agent_runner import (
        PullRequestContext,
        ReviewEventMarker,
    )
    from backend.core.use_cases.review_once import _context_changed_wide

    base_pr_context = PullRequestContext(
        pr_url="https://github.com/example/repo/pull/1",
        branch="issue-1",
        head_sha="abc123",
        base_sha="def456",
        checks_state=None,
        mergeable=True,
    )
    wait_marker = ReviewEventMarker(
        version=1,
        phase="post_pr_supervisor",
        cycle=2,
        head_sha="abc123",
        base_sha="def456",
        action="wait_for_checks",
        checks_state=None,
        mergeable=True,
        issue_comments_count=2,
        pr_comments_count=1,
    )

    assert _context_changed_wide(base_pr_context, wait_marker, "def456", 2, 1) is False
    assert (
        _context_changed_wide(
            replace(base_pr_context, checks_state="PENDING"),
            wait_marker,
            "def456",
            2,
            1,
        )
        is False
    )
    assert (
        _context_changed_wide(
            replace(base_pr_context, checks_state="FAILURE"),
            wait_marker,
            "def456",
            2,
            1,
        )
        is True
    )
    assert (
        _context_changed_wide(
            replace(base_pr_context, checks_state="SUCCESS"),
            wait_marker,
            "def456",
            2,
            1,
        )
        is True
    )


def test_build_review_packet_includes_diff_and_verification() -> None:
    """Review packet should contain diff and verification results."""
    issue = IssueSummary(
        number=1,
        title="Test",
        url="https://github.com/example/repo/issues/1",
        body="PRD path: `tasks/test.md`\n\nDo something.",
        labels=(),
    )
    fake_runner = FakeProcessRunner(
        responses={
            ("git", "diff", "main...abc123"): CommandResult(
                command=("git", "diff", "main...abc123"),
                return_code=0,
                stdout="+added line\n",
                stderr="",
            ),
            ("git", "status", "--short"): CommandResult(
                command=("git", "status", "--short"),
                return_code=0,
                stdout=" M file.py\n",
                stderr="",
            ),
        }
    )
    config = AppConfig()
    verification_results = [
        CommandResult(
            command=("just", "test"),
            return_code=0,
            stdout="ok",
            stderr="",
        )
    ]
    packet = build_review_packet(
        issue=issue,
        worktree_path=Path("."),
        config=config,
        process_runner=fake_runner,
        verification_results=verification_results,
        head_sha="abc123",
    )
    assert "Pre-PR Review for Issue #1" in packet
    assert "tasks/test.md" in packet
    assert "+added line" in packet
    assert "M file.py" in packet
    assert "`just test`: exit 0" in packet
    assert "apply the `code-reviewer` skill" in packet
    assert "requested behavior through its normal entry point" in packet
    assert "focused check to verify the affected route before finishing" in packet
    assert "Prepare the code patch even when you cannot run a platform-specific check" in packet
    assert "`summary` and `repairs`" in packet
    assert "exhausted feasible approaches to a concrete blocker" in packet
    assert "Do NOT report missing downstream runner stages" in packet
    assert "running the independent verifier after a review patch" in packet
    assert "Never add a blocked repair entry for downstream runner stages" in packet
    assert "- verdict: one of" not in packet


def test_build_review_packet_lists_files_outside_truncated_preview() -> None:
    """干净工作树的长 diff 仍给审查者列出全部变更文件，并说明如何读取完整补丁。"""
    diff_content = (
        "diff --git a/long.py b/long.py\n+"
        + "a" * 8500
        + '\ndiff --git "a/late 中文.py" "b/late 中文.py"\n+late_change\n'
    )
    diff_command = ("git", "diff", "main...abc123")
    files_command = (
        "git",
        "-c",
        "core.quotepath=false",
        "diff",
        "--name-status",
        "main...abc123",
        "--",
    )
    fake_runner = FakeProcessRunner(
        responses={
            diff_command: CommandResult(
                command=diff_command, return_code=0, stdout=diff_content, stderr=""
            ),
            files_command: CommandResult(
                command=files_command,
                return_code=0,
                stdout="M\tlong.py\nA\tlate 中文.py\n",
                stderr="",
            ),
        }
    )

    packet = build_review_packet(
        issue=IssueSummary(number=1, title="Long review", url="", body="", labels=()),
        worktree_path=Path("."),
        config=AppConfig(),
        process_runner=fake_runner,
        verification_results=[],
        head_sha="abc123",
    )

    assert "Worktree status:" in packet
    assert "(no uncommitted changes)" in packet
    assert "A\tlate 中文.py" in packet
    assert "late_change" not in packet
    assert "This committed diff preview is truncated" in packet
    assert "git --no-pager diff main...abc123 --" in packet


def _build_review_packet_for_prd(worktree_path: Path, prd_relative_path: str) -> str:
    """Build a minimal review packet for an Issue whose body records ``prd_relative_path``."""
    issue = IssueSummary(
        number=99,
        title="Knowledge scope",
        url="https://github.com/example/repo/issues/99",
        body=f"PRD path: `{prd_relative_path}`",
        labels=(),
    )
    return build_review_packet(
        issue=issue,
        worktree_path=worktree_path,
        config=AppConfig(),
        process_runner=FakeProcessRunner(),
        verification_results=[],
        head_sha="abc123",
    )


def test_build_review_packet_points_at_archived_prd_and_forbids_rollback(
    tmp_path: Path,
) -> None:
    """runner 归档后，review packet 必须指向 archive 路径并禁止回滚。

    freshai Issue #99 的死锁路径：``ensure_prd_delivery_ready`` 在 pre-PR review
    之前把 PRD ``git mv`` 到 ``tasks/archive/``，但 Issue body 永远停留在
    ``tasks/pending/`` 原始路径。packet 照抄 Issue body 时，reviewer 看到
    「canonical 路径文件不存在 + diff 里有归档移动」，把归档判成越权改动并回滚，
    随后撞上推送前的 ``assert_prd_archived_for_publish``，每轮来回搬运、永不收敛。
    """
    pending_relative_path = "tasks/pending/P1-FEAT-20260724-164500-knowledge-search-scope.md"
    archive_relative_path = "tasks/archive/P1-FEAT-20260724-164500-knowledge-search-scope.md"
    (tmp_path / "tasks" / "archive").mkdir(parents=True)
    (tmp_path / archive_relative_path).write_text("# PRD\n", encoding="utf-8")

    packet = _build_review_packet_for_prd(tmp_path, pending_relative_path)

    assert f"Canonical PRD: `{archive_relative_path}`" in packet
    assert "the runner already archived it" in packet
    assert "never move it back to `tasks/pending/`" in packet


def test_build_review_packet_keeps_pending_path_before_archiving(tmp_path: Path) -> None:
    """PRD 尚未归档时，packet 仍指向 pending 路径，但同样声明归档归属规则。"""
    pending_relative_path = "tasks/pending/P1-FEAT-20260724-164500-knowledge-search-scope.md"
    (tmp_path / "tasks" / "pending").mkdir(parents=True)
    (tmp_path / pending_relative_path).write_text("# PRD\n", encoding="utf-8")

    packet = _build_review_packet_for_prd(tmp_path, pending_relative_path)

    assert f"Canonical PRD: `{pending_relative_path}`" in packet
    assert "the runner already archived it" not in packet
    assert "never `git mv` it into" in packet


def test_build_review_packet_uses_configured_template() -> None:
    """When ``review_prompt_template`` is configured it overrides the default."""
    issue = IssueSummary(
        number=2,
        title="Custom",
        url="https://github.com/example/repo/issues/2",
        body="Just review me.",
        labels=(),
    )
    fake_runner = FakeProcessRunner(
        responses={
            ("git", "diff", "main...deadbeef"): CommandResult(
                command=("git", "diff", "main...deadbeef"),
                return_code=0,
                stdout="",
                stderr="",
            ),
            ("git", "status", "--short"): CommandResult(
                command=("git", "status", "--short"),
                return_code=0,
                stdout="",
                stderr="",
            ),
        }
    )
    config = AppConfig(
        pre_pr_review=PrePrReviewConfig(
            review_prompt_template=("Custom rule A", "Custom rule B"),
        )
    )
    packet = build_review_packet(
        issue=issue,
        worktree_path=Path("."),
        config=config,
        process_runner=fake_runner,
        verification_results=[],
        head_sha="deadbeef",
    )
    assert "Custom rule A" in packet
    assert "Custom rule B" in packet
    # The embedded default should NOT be appended when an override is present.
    assert "call the `code-reviewer` skill" not in packet


def test_build_pre_pr_review_result_comment_structure() -> None:
    """Result comment should contain marker and human-readable fields."""
    body = build_pre_pr_review_result_comment(
        verdict="approved",
        reviewer="codex",
        head_before="abc123",
        head_after="def456",
        verification_passed=True,
        findings_high=1,
        findings_medium=2,
        findings_low=3,
        action_summary="reviewer approved without changes",
        cycle=1,
        findings_critical=0,
    )
    assert "<!-- kc:event" in body
    assert "phase=pre_pr_review" in body
    assert "Verdict: approved" in body
    assert "Reviewer: codex" in body
    assert "Head Before: `abc123`" in body
    assert "Head After: `def456`" in body
    assert "Verification: passed" in body
    assert "Findings: 0 critical, 1 high, 2 medium, 3 low" in body


def test_build_pre_pr_review_result_comment_renders_findings_table() -> None:
    """The findings markdown table must render every captured finding."""
    from backend.core.shared.models.agent_runner import ReviewFinding

    body = build_pre_pr_review_result_comment(
        verdict="changes requested",
        reviewer="codex",
        head_before="abc123",
        head_after="def456",
        verification_passed=False,
        findings_high=1,
        findings_medium=0,
        findings_low=0,
        findings_critical=1,
        action_summary="reviewer reported findings but produced no commit request",
        cycle=2,
        findings=(
            ReviewFinding(
                category="code",
                severity="critical",
                file="src/backend/foo.py",
                line=42,
                title="dangerous",
                description="boom",
                recommendation="fix it",
            ),
            ReviewFinding(
                category="docs",
                severity="high",
                title="outdated",
            ),
        ),
    )
    assert "### Findings" in body
    assert "| Severity | Category | File | Line | Title | Recommendation |" in body
    assert "critical" in body
    assert "src/backend/foo.py" in body
    assert "outdated" in body


def test_parse_reviewer_decision_from_json() -> None:
    """Reviewer parser should extract verdict and finding counts."""
    result = parse_reviewer_decision(
        '```json\n{"verdict": "changes_requested", "summary": "fix", '
        '"findings_high": 1, "findings_medium": 2, "findings_low": 3}\n```'
    )

    assert result.verdict == "changes_requested"
    assert result.summary == "fix"
    assert result.findings_high == 1
    assert result.findings_medium == 2
    assert result.findings_low == 3


def test_parse_reviewer_decision_with_string_array_findings() -> None:
    """Findings as string arrays must not break verdict parsing."""
    result = parse_reviewer_decision(
        "```json\n"
        "{\n"
        '"verdict": "approved",\n'
        '"summary": "ok",\n'
        '"findings_medium": [\n'
        '"first finding",\n'
        '"last finding without trailing comma"\n'
        "]\n"
        "}\n"
        "```"
    )

    assert result.verdict == "approved"
    assert result.parseable is True


def test_parse_reviewer_decision_falls_back_to_quoted_text_verdict() -> None:
    """Corrupted JSON with a quoted verdict should still be rescued."""
    result = parse_reviewer_decision(
        '```json{"verdict": "approved","findings_medium": ["only",]}```'
    )

    assert result.verdict == "approved"
    assert result.parseable is True


def test_parse_reviewer_decision_extracts_findings_array() -> None:
    """Findings JSON array is parsed into structured ``ReviewFinding`` objects."""
    result = parse_reviewer_decision(
        "```json\n"
        "{\n"
        '  "verdict": "changes_requested",\n'
        '  "summary": "needs work",\n'
        '  "findings": [\n'
        '    {"category": "code", "severity": "high", '
        '"file": "src/foo.py", "line": 12, '
        '"title": "off-by-one", '
        '"description": "loop bound", '
        '"recommendation": "use < len"},\n'
        '    {"category": "docs", "severity": "medium", '
        '"title": "missing comment"}\n'
        "  ]\n"
        "}\n"
        "```"
    )

    assert result.verdict == "changes_requested"
    assert len(result.findings) == 2
    assert result.findings[0].category == "code"
    assert result.findings[0].severity == "high"
    assert result.findings[0].file == "src/foo.py"
    assert result.findings[0].line == 12
    assert result.findings[1].category == "docs"
    # Counts must be derived from the parsed findings, not from the agent's
    # self-reported numbers.
    assert result.findings_high == 1
    assert result.findings_medium == 1
    assert result.findings_low == 0


def test_parse_reviewer_decision_overrides_approved_when_findings_present() -> None:
    """``verdict=approved`` with findings is downgraded to changes_requested."""
    result = parse_reviewer_decision(
        "```json\n"
        "{\n"
        '  "verdict": "approved",\n'
        '  "summary": "looks good",\n'
        '  "findings": [\n'
        '    {"severity": "low", "title": "minor nit"}'
        "  ]\n"
        "}\n"
        "```"
    )

    assert result.verdict == "changes_requested"
    assert len(result.findings) == 1
    assert result.findings_low == 1


def test_parse_reviewer_decision_counts_critical_findings() -> None:
    """Critical severity counts must be exposed for the comment and counts line."""
    result = parse_reviewer_decision(
        "```json\n"
        "{\n"
        '  "verdict": "changes_requested",\n'
        '  "findings": [\n'
        '    {"severity": "critical", "title": "data loss"},\n'
        '    {"severity": "critical", "title": "auth bypass"},'
        "  ]\n"
        "}\n"
        "```"
    )

    assert result.findings_critical == 2
    assert result.findings_high == 0


def test_run_pre_pr_review_skips_when_disabled() -> None:
    """If pre-PR review is disabled, return immediately."""

    issue = IssueSummary(number=1, title="T", url="U", body="B", labels=())
    fake_client = FakeGitHubClient()
    fake_runner = FakeProcessRunner()
    config = AppConfig(pre_pr_review=PrePrReviewConfig(enabled=False))

    final_sha, verification = run_pre_pr_review(
        issue=issue,
        worktree_path=Path("."),
        config=config,
        github_client=fake_client,
        process_runner=fake_runner,
        selected_agent="codex",
        head_sha_before="abc123",
        expected_branch="issue-1",
        verification_results=[],
    )
    assert final_sha == "abc123"
    assert verification == []
    comment_calls = [c for c in fake_client.calls if c["method"] == "comment_issue"]
    assert len(comment_calls) == 0


def test_run_pre_pr_review_runs_agent_and_approves_when_no_changes(
    tmp_path: Path,
) -> None:
    """Pre-PR reviewer that makes no changes should write an approved comment."""
    issue = IssueSummary(number=1, title="T", url="U", body="B", labels=())
    fake_client = FakeGitHubClient()

    class _ApprovingRunner(FakeProcessRunner):
        def run(
            self,
            command,
            *,
            cwd,
            check=True,
            timeout=None,
            capture_output=True,
            label=None,
            output_protocol=None,
            attempt_key: str | None = None,
        ):
            command_tuple = tuple(command)
            if command_tuple[:1] == ("codex",):
                self.calls.append(list(command))
                return CommandResult(
                    command=command_tuple,
                    return_code=0,
                    stdout='{"verdict": "approved", "summary": "LGTM"}',
                    stderr="",
                )
            return super().run(
                command,
                cwd=cwd,
                check=check,
                timeout=timeout,
                capture_output=capture_output,
            )

    fake_runner = _ApprovingRunner()
    config = AppConfig(pre_pr_review=PrePrReviewConfig(enabled=True, max_attempts=1))
    worktree_path = tmp_path / "issue-1"
    worktree_path.mkdir()

    final_sha, verification = run_pre_pr_review(
        issue=issue,
        worktree_path=worktree_path,
        config=config,
        github_client=fake_client,
        process_runner=fake_runner,
        selected_agent="codex",
        head_sha_before="abc123",
        expected_branch="issue-1",
        verification_results=[],
    )
    assert final_sha == "abc123"
    comment_calls = [c for c in fake_client.calls if c["method"] == "comment_issue"]
    assert len(comment_calls) == 1
    assert "Verdict: approved" in comment_calls[0]["body"]


def test_run_pre_pr_review_commits_reviewer_changes(tmp_path: Path) -> None:
    """If reviewer writes a commit request, runner should commit and verify."""
    import json

    issue = IssueSummary(number=1, title="T", url="U", body="B", labels=())
    fake_client = FakeGitHubClient()
    worktree_path = tmp_path / "fake-worktree"
    worktree_path.mkdir(parents=True, exist_ok=True)
    request_path = worktree_path / ".agent-runner" / "commit-request.json"
    request_path.parent.mkdir(parents=True, exist_ok=True)
    request_path.write_text(
        json.dumps({"commit_message": "reviewer fix"}),
        encoding="utf-8",
    )

    class _PatchThenApproveRunner(FakeProcessRunner):
        def __init__(self) -> None:
            super().__init__(
                responses={
                    ("git", "branch", "--show-current"): CommandResult(
                        command=("git", "branch", "--show-current"),
                        return_code=0,
                        stdout="issue-1\n",
                        stderr="",
                    ),
                    ("git", "status", "--porcelain"): CommandResult(
                        command=("git", "status", "--porcelain"),
                        return_code=0,
                        stdout=" M file.py\n",
                        stderr="",
                    ),
                    ("git", "rev-parse", "HEAD"): CommandResult(
                        command=("git", "rev-parse", "HEAD"),
                        return_code=0,
                        stdout="after-sha\n",
                        stderr="",
                    ),
                }
            )
            self._review_calls = 0

        def run(
            self,
            command,
            *,
            cwd,
            check=True,
            timeout=None,
            capture_output=True,
            label=None,
            output_protocol=None,
            attempt_key: str | None = None,
        ):
            command_tuple = tuple(command)
            if command_tuple[:1] == ("codex",):
                self.calls.append(list(command))
                self._review_calls += 1
                verdict = "changes_requested" if self._review_calls == 1 else "approved"
                return CommandResult(
                    command=command_tuple,
                    return_code=0,
                    stdout=f'{{"verdict": "{verdict}", "summary": "done"}}',
                    stderr="",
                )
            return super().run(
                command,
                cwd=cwd,
                check=check,
                timeout=timeout,
                capture_output=capture_output,
            )

    fake_runner = _PatchThenApproveRunner()
    from backend.core.shared.models.agent_runner import RunnerConfig

    config = AppConfig(
        pre_pr_review=PrePrReviewConfig(enabled=True, max_attempts=2),
        runner=RunnerConfig(verification_commands=("just test",)),
    )

    final_sha, verification = run_pre_pr_review(
        issue=issue,
        worktree_path=worktree_path,
        config=config,
        github_client=fake_client,
        process_runner=fake_runner,
        selected_agent="codex",
        head_sha_before="before-sha",
        expected_branch="issue-1",
        verification_results=[],
    )
    assert final_sha == "after-sha"
    comment_calls = [c for c in fake_client.calls if c["method"] == "comment_issue"]
    assert len(comment_calls) == 2
    assert "reviewer patched" in comment_calls[0]["body"]
    assert "Verdict: approved" in comment_calls[1]["body"]


class _PatchingReviewRunner(FakeProcessRunner):
    """Fake runner: reviewer returns a fixed verdict and git commands succeed."""

    def __init__(self, verdict: str) -> None:
        super().__init__(
            responses={
                ("git", "branch", "--show-current"): CommandResult(
                    command=("git", "branch", "--show-current"),
                    return_code=0,
                    stdout="issue-1\n",
                    stderr="",
                ),
                ("git", "status", "--porcelain"): CommandResult(
                    command=("git", "status", "--porcelain"),
                    return_code=0,
                    stdout=" M file.py\n",
                    stderr="",
                ),
                ("git", "rev-parse", "HEAD"): CommandResult(
                    command=("git", "rev-parse", "HEAD"),
                    return_code=0,
                    stdout="after-sha\n",
                    stderr="",
                ),
            }
        )
        self._verdict = verdict

    def run(
        self,
        command,
        *,
        cwd,
        check=True,
        timeout=None,
        capture_output=True,
        label=None,
        output_protocol=None,
        attempt_key: str | None = None,
    ):
        command_tuple = tuple(command)
        if command_tuple[:1] == ("codex",):
            self.calls.append(list(command))
            return CommandResult(
                command=command_tuple,
                return_code=0,
                stdout=f'{{"verdict": "{self._verdict}", "summary": "done"}}',
                stderr="",
            )
        return super().run(
            command,
            cwd=cwd,
            check=check,
            timeout=timeout,
            capture_output=capture_output,
        )


def _write_commit_request(worktree_path: Path) -> None:
    import json

    request_path = worktree_path / ".agent-runner" / "commit-request.json"
    request_path.parent.mkdir(parents=True, exist_ok=True)
    request_path.write_text(
        json.dumps({"commit_message": "reviewer fix"}),
        encoding="utf-8",
    )


def test_run_pre_pr_review_approved_with_patch_converges(tmp_path: Path) -> None:
    """Approved verdict plus a committed patch must converge in the same cycle."""
    issue = IssueSummary(number=1, title="T", url="U", body="B", labels=())
    fake_client = FakeGitHubClient()
    worktree_path = tmp_path / "fake-worktree"
    worktree_path.mkdir(parents=True, exist_ok=True)
    _write_commit_request(worktree_path)

    fake_runner = _PatchingReviewRunner("approved")
    from backend.core.shared.models.agent_runner import RunnerConfig

    config = AppConfig(
        pre_pr_review=PrePrReviewConfig(enabled=True, max_attempts=1),
        runner=RunnerConfig(verification_commands=("just test",)),
    )

    final_sha, _verification = run_pre_pr_review(
        issue=issue,
        worktree_path=worktree_path,
        config=config,
        github_client=fake_client,
        process_runner=fake_runner,
        selected_agent="codex",
        head_sha_before="before-sha",
        expected_branch="issue-1",
        verification_results=[],
    )
    assert final_sha == "after-sha"
    comment_calls = [c for c in fake_client.calls if c["method"] == "comment_issue"]
    assert len(comment_calls) == 1
    assert "Verdict: approved" in comment_calls[0]["body"]
    assert "reviewer approved and runner committed follow-up patch" in comment_calls[0]["body"]


def test_run_pre_pr_review_patched_soft_fail_reports_last_cycle_summary(
    tmp_path: Path,
) -> None:
    """旧版输出仍要求修改时，保留补丁并停止正常发布。"""
    issue = IssueSummary(number=1, title="T", url="U", body="B", labels=())
    fake_client = FakeGitHubClient()
    worktree_path = tmp_path / "fake-worktree"
    worktree_path.mkdir(parents=True, exist_ok=True)
    _write_commit_request(worktree_path)

    fake_runner = _PatchingReviewRunner("changes_requested")
    from backend.core.shared.models.agent_runner import RunnerConfig

    config = AppConfig(
        pre_pr_review=PrePrReviewConfig(enabled=True, max_attempts=1),
        runner=RunnerConfig(verification_commands=("just test",)),
    )

    with pytest.raises(RuntimeError, match="did not approve"):
        run_pre_pr_review(
            issue=issue,
            worktree_path=worktree_path,
            config=config,
            github_client=fake_client,
            process_runner=fake_runner,
            selected_agent="codex",
            head_sha_before="before-sha",
            expected_branch="issue-1",
            verification_results=[],
        )
    comment_calls = [c for c in fake_client.calls if c["method"] == "comment_issue"]
    assert len(comment_calls) == 1
    assert "reviewer patched and runner committed follow-up changes" in (comment_calls[0]["body"])


def test_run_pre_pr_review_empty_commit_request_with_approval_converges(
    tmp_path: Path,
) -> None:
    """Reviewer writing a commit request with no diff must not hard-fail.

    A reviewer that signals a commit but produces no actual file changes is a
    benign no-op (e.g. the suggested change matches the current state). When the
    reviewer's real verdict is ``approved`` the gate should converge instead of
    raising ``Pre-PR review repair failed``.
    """
    import json

    issue = IssueSummary(number=1, title="T", url="U", body="B", labels=())
    fake_client = FakeGitHubClient()
    worktree_path = tmp_path / "issue-1"
    worktree_path.mkdir(parents=True, exist_ok=True)
    request_path = worktree_path / ".agent-runner" / "commit-request.json"
    request_path.parent.mkdir(parents=True, exist_ok=True)
    request_path.write_text(
        json.dumps({"commit_message": "noop"}),
        encoding="utf-8",
    )

    class _EmptyCommitApproveRunner(FakeProcessRunner):
        def __init__(self) -> None:
            super().__init__(
                responses={
                    ("git", "branch", "--show-current"): CommandResult(
                        command=("git", "branch", "--show-current"),
                        return_code=0,
                        stdout="issue-1\n",
                        stderr="",
                    ),
                    # 空工作树：移除 commit-request 后没有任何改动可提交
                    ("git", "status", "--porcelain"): CommandResult(
                        command=("git", "status", "--porcelain"),
                        return_code=0,
                        stdout="",
                        stderr="",
                    ),
                }
            )

        def run(
            self,
            command,
            *,
            cwd,
            check=True,
            timeout=None,
            capture_output=True,
            label=None,
            output_protocol=None,
            attempt_key: str | None = None,
        ):
            command_tuple = tuple(command)
            if command_tuple[:1] == ("codex",):
                self.calls.append(list(command))
                return CommandResult(
                    command=command_tuple,
                    return_code=0,
                    stdout='{"verdict": "approved", "summary": "all good"}',
                    stderr="",
                )
            return super().run(
                command,
                cwd=cwd,
                check=check,
                timeout=timeout,
                capture_output=capture_output,
            )

    config = AppConfig(pre_pr_review=PrePrReviewConfig(enabled=True, max_attempts=1))

    final_sha, _verification = run_pre_pr_review(
        issue=issue,
        worktree_path=worktree_path,
        config=config,
        github_client=fake_client,
        process_runner=_EmptyCommitApproveRunner(),
        selected_agent="codex",
        head_sha_before="before-sha",
        expected_branch="issue-1",
        verification_results=[],
    )

    # head 未推进，且循环正常收敛而非硬失败
    assert final_sha == "before-sha"
    # 残留的 commit-request 应被清理，避免污染后续轮次
    assert not request_path.exists()
    comment_calls = [c for c in fake_client.calls if c["method"] == "comment_issue"]
    assert len(comment_calls) == 1
    assert "Verdict: approved" in comment_calls[0]["body"]
    assert "empty commit request" in comment_calls[0]["body"]


def test_run_pre_pr_review_uses_commit_request_verdict_when_stdout_unparseable(
    tmp_path: Path,
) -> None:
    """Commit-request verdict metadata should recover unparseable reviewer stdout."""
    import json

    issue = IssueSummary(number=1, title="T", url="U", body="B", labels=())
    fake_client = FakeGitHubClient()
    worktree_path = tmp_path / "issue-1"
    worktree_path.mkdir(parents=True, exist_ok=True)
    request_path = worktree_path / ".agent-runner" / "commit-request.json"
    request_path.parent.mkdir(parents=True, exist_ok=True)
    request_path.write_text(
        json.dumps(
            {
                "commit_message": "noop",
                "verdict": "approved",
                "summary": "approved via request metadata",
            }
        ),
        encoding="utf-8",
    )

    class _UnparseableApproveRunner(FakeProcessRunner):
        def __init__(self) -> None:
            super().__init__(
                responses={
                    ("git", "branch", "--show-current"): CommandResult(
                        command=("git", "branch", "--show-current"),
                        return_code=0,
                        stdout="issue-1\n",
                        stderr="",
                    ),
                    ("git", "status", "--porcelain"): CommandResult(
                        command=("git", "status", "--porcelain"),
                        return_code=0,
                        stdout="",
                        stderr="",
                    ),
                }
            )

        def run(
            self,
            command,
            *,
            cwd,
            check=True,
            timeout=None,
            capture_output=True,
            label=None,
            output_protocol=None,
            attempt_key: str | None = None,
        ):
            command_tuple = tuple(command)
            if command_tuple[:1] == ("codex",):
                self.calls.append(list(command))
                return CommandResult(
                    command=command_tuple,
                    return_code=0,
                    stdout="I wrote a no-op commit request.",
                    stderr="",
                )
            return super().run(
                command,
                cwd=cwd,
                check=check,
                timeout=timeout,
                capture_output=capture_output,
            )

    config = AppConfig(pre_pr_review=PrePrReviewConfig(enabled=True, max_attempts=1))

    final_sha, _verification = run_pre_pr_review(
        issue=issue,
        worktree_path=worktree_path,
        config=config,
        github_client=fake_client,
        process_runner=_UnparseableApproveRunner(),
        selected_agent="codex",
        head_sha_before="before-sha",
        expected_branch="issue-1",
        verification_results=[],
    )

    assert final_sha == "before-sha"
    assert not request_path.exists()
    comment_calls = [c for c in fake_client.calls if c["method"] == "comment_issue"]
    assert len(comment_calls) == 1
    assert "Verdict: approved" in comment_calls[0]["body"]
    assert "empty commit request" in comment_calls[0]["body"]


def test_run_pre_pr_review_empty_commit_request_changes_requested_soft_fails(
    tmp_path: Path,
) -> None:
    """An empty commit request with a changes_requested verdict soft-fails.

    The runner must NOT raise the hard ``Pre-PR review repair failed`` error
    (the bug seen on Issue #5); it should fall through to the regular
    "did not approve after N attempts" path with an accurate action summary.
    """
    import json

    issue = IssueSummary(number=1, title="T", url="U", body="B", labels=())
    fake_client = FakeGitHubClient()
    worktree_path = tmp_path / "issue-1"
    worktree_path.mkdir(parents=True, exist_ok=True)
    request_path = worktree_path / ".agent-runner" / "commit-request.json"
    request_path.parent.mkdir(parents=True, exist_ok=True)
    request_path.write_text(
        json.dumps({"commit_message": "noop"}),
        encoding="utf-8",
    )

    class _EmptyCommitChangesRunner(FakeProcessRunner):
        def __init__(self) -> None:
            super().__init__(
                responses={
                    ("git", "branch", "--show-current"): CommandResult(
                        command=("git", "branch", "--show-current"),
                        return_code=0,
                        stdout="issue-1\n",
                        stderr="",
                    ),
                    ("git", "status", "--porcelain"): CommandResult(
                        command=("git", "status", "--porcelain"),
                        return_code=0,
                        stdout="",
                        stderr="",
                    ),
                }
            )

        def run(
            self,
            command,
            *,
            cwd,
            check=True,
            timeout=None,
            capture_output=True,
            label=None,
            output_protocol=None,
            attempt_key: str | None = None,
        ):
            command_tuple = tuple(command)
            if command_tuple[:1] == ("codex",):
                self.calls.append(list(command))
                return CommandResult(
                    command=command_tuple,
                    return_code=0,
                    stdout=('{"verdict": "changes_requested", "summary": "still off"}'),
                    stderr="",
                )
            return super().run(
                command,
                cwd=cwd,
                check=check,
                timeout=timeout,
                capture_output=capture_output,
            )

    config = AppConfig(pre_pr_review=PrePrReviewConfig(enabled=True, max_attempts=1))

    with pytest.raises(RuntimeError, match="did not approve") as exc_info:
        run_pre_pr_review(
            issue=issue,
            worktree_path=worktree_path,
            config=config,
            github_client=fake_client,
            process_runner=_EmptyCommitChangesRunner(),
            selected_agent="codex",
            head_sha_before="before-sha",
            expected_branch="issue-1",
            verification_results=[],
        )

    # 关键：不能是 "repair failed" 硬失败
    assert "repair failed" not in str(exc_info.value)
    comment_calls = [c for c in fake_client.calls if c["method"] == "comment_issue"]
    assert len(comment_calls) == 1
    assert "Verdict: changes requested" in comment_calls[0]["body"]
    assert "produced no committable diff" in comment_calls[0]["body"]


def test_run_pre_pr_review_rejects_changes_requested_without_commit_request(
    tmp_path: Path,
) -> None:
    """Changes requested in stdout without a commit request should not pass review."""
    issue = IssueSummary(number=1, title="T", url="U", body="B", labels=())
    fake_client = FakeGitHubClient()

    class _ChangesRequestedRunner(FakeProcessRunner):
        def run(
            self,
            command,
            *,
            cwd,
            check=True,
            timeout=None,
            capture_output=True,
            label=None,
            output_protocol=None,
            attempt_key: str | None = None,
        ):
            command_tuple = tuple(command)
            if command_tuple[:1] == ("codex",):
                self.calls.append(list(command))
                return CommandResult(
                    command=command_tuple,
                    return_code=0,
                    stdout=('{"verdict": "changes_requested", ' '"summary": "missing tests"}'),
                    stderr="",
                )
            return super().run(
                command,
                cwd=cwd,
                check=check,
                timeout=timeout,
                capture_output=capture_output,
            )

    config = AppConfig(pre_pr_review=PrePrReviewConfig(enabled=True, max_attempts=1))

    with pytest.raises(RuntimeError, match="did not approve"):
        run_pre_pr_review(
            issue=issue,
            worktree_path=tmp_path,
            config=config,
            github_client=fake_client,
            process_runner=_ChangesRequestedRunner(),
            selected_agent="codex",
            head_sha_before="before-sha",
            expected_branch="issue-1",
            verification_results=[],
        )

    comment_calls = [c for c in fake_client.calls if c["method"] == "comment_issue"]
    assert len(comment_calls) == 1
    assert "Verdict: changes requested" in comment_calls[0]["body"]
    assert "reviewer requested changes without a commit request" in comment_calls[0]["body"]


def test_run_pre_pr_review_passes_configured_timeout(tmp_path: Path) -> None:
    """Pre-PR review should pass its configured timeout to the reviewer agent."""
    issue = IssueSummary(number=1, title="T", url="U", body="B", labels=())
    fake_client = FakeGitHubClient()

    class _RecordingTimeoutRunner(FakeProcessRunner):
        def __init__(self) -> None:
            super().__init__()
            self.agent_timeouts: list[int | None] = []

        def run(
            self,
            command,
            *,
            cwd,
            check=True,
            timeout=None,
            capture_output=True,
            label=None,
            output_protocol=None,
            attempt_key: str | None = None,
        ):
            command_tuple = tuple(command)
            if command_tuple[:1] == ("codex",):
                self.calls.append(list(command))
                self.agent_timeouts.append(timeout)
                return CommandResult(
                    command=command_tuple,
                    return_code=0,
                    stdout='{"verdict": "approved", "summary": "ok"}',
                    stderr="",
                )
            return super().run(
                command,
                cwd=cwd,
                check=check,
                timeout=timeout,
                capture_output=capture_output,
            )

    fake_runner = _RecordingTimeoutRunner()
    config = AppConfig(
        pre_pr_review=PrePrReviewConfig(
            enabled=True,
            max_attempts=1,
            timeout_seconds=42,
        )
    )

    final_sha, _verification = run_pre_pr_review(
        issue=issue,
        worktree_path=tmp_path,
        config=config,
        github_client=fake_client,
        process_runner=fake_runner,
        selected_agent="codex",
        head_sha_before="before-sha",
        expected_branch="issue-1",
        verification_results=[],
    )

    assert final_sha == "before-sha"
    assert fake_runner.agent_timeouts == [42]


def test_run_pre_pr_review_soft_fails_with_findings_on_last_cycle(
    tmp_path: Path,
) -> None:
    """Final cycle with findings and no commit request soft-fails with findings rendered."""
    issue = IssueSummary(number=1, title="T", url="U", body="B", labels=())
    fake_client = FakeGitHubClient()

    class _FindingsOnlyRunner(FakeProcessRunner):
        def run(
            self,
            command,
            *,
            cwd,
            check=True,
            timeout=None,
            capture_output=True,
            label=None,
            output_protocol=None,
            attempt_key: str | None = None,
        ):
            command_tuple = tuple(command)
            if command_tuple[:1] == ("codex",):
                self.calls.append(list(command))
                return CommandResult(
                    command=command_tuple,
                    return_code=0,
                    stdout=(
                        "```json\n"
                        "{\n"
                        '  "verdict": "changes_requested",\n'
                        '  "summary": "needs work",\n'
                        '  "findings": [\n'
                        '    {"severity": "high", '
                        '"category": "code", '
                        '"title": "missing tests"}\n'
                        "  ]\n"
                        "}\n"
                        "```"
                    ),
                    stderr="",
                )
            return super().run(
                command,
                cwd=cwd,
                check=check,
                timeout=timeout,
                capture_output=capture_output,
            )

    config = AppConfig(
        pre_pr_review=PrePrReviewConfig(
            enabled=True, max_attempts=1, commit_request_reminder_attempts=0
        )
    )

    with pytest.raises(RuntimeError, match="did not approve"):
        run_pre_pr_review(
            issue=issue,
            worktree_path=tmp_path,
            config=config,
            github_client=fake_client,
            process_runner=_FindingsOnlyRunner(),
            selected_agent="codex",
            head_sha_before="before-sha",
            expected_branch="issue-1",
            verification_results=[],
        )

    comment_calls = [c for c in fake_client.calls if c["method"] == "comment_issue"]
    assert len(comment_calls) == 1
    body = comment_calls[0]["body"]
    assert "Verdict: changes requested" in body
    assert "missing tests" in body
    assert "reviewer reported findings but produced no commit request" in body


@pytest.mark.parametrize("first_request_is_empty", [False, True], ids=["missing", "empty"])
def test_run_pre_pr_review_reminds_reviewer_then_commits(
    tmp_path: Path,
    first_request_is_empty: bool,
) -> None:
    """审核只报问题或写出空请求时，同轮继续修复和提交实际补丁。"""
    import json

    issue = IssueSummary(number=1, title="T", url="U", body="B", labels=())
    fake_client = FakeGitHubClient()
    worktree_path = tmp_path / "fake-worktree"
    worktree_path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q"], cwd=worktree_path, check=True)

    class _ReminderThenPatchRunner(FakeProcessRunner):
        def __init__(self) -> None:
            super().__init__(
                responses={
                    ("git", "branch", "--show-current"): CommandResult(
                        command=("git", "branch", "--show-current"),
                        return_code=0,
                        stdout="issue-1\n",
                        stderr="",
                    ),
                    ("git", "status", "--porcelain"): CommandResult(
                        command=("git", "status", "--porcelain"),
                        return_code=0,
                        stdout=" M file.py\n",
                        stderr="",
                    ),
                    ("git", "rev-parse", "HEAD"): CommandResult(
                        command=("git", "rev-parse", "HEAD"),
                        return_code=0,
                        stdout="after-sha\n",
                        stderr="",
                    ),
                }
            )
            self._review_calls = 0
            self.last_prompt = ""

        def run(
            self,
            command,
            *,
            cwd,
            check=True,
            timeout=None,
            capture_output=True,
            label=None,
            output_protocol=None,
            attempt_key: str | None = None,
        ):
            command_tuple = tuple(command)
            if command_tuple[:1] == ("codex",):
                self.calls.append(list(command))
                self._review_calls += 1
                self.last_prompt = " ".join(command)
                if self._review_calls == 1:
                    if first_request_is_empty:
                        _write_commit_request(cwd)
                    return CommandResult(
                        command=command_tuple,
                        return_code=0,
                        stdout=(
                            "```json\n"
                            "{\n"
                            '  "verdict": "changes_requested",\n'
                            '  "summary": "needs work",\n'
                            '  "findings": [\n'
                            '    {"severity": "high", "category": "code", '
                            '"title": "missing tests"}\n'
                            "  ]\n"
                            "}\n"
                            "```"
                        ),
                        stderr="",
                    )
                # Second call: write commit request and return approved.
                request_path = cwd / ".agent-runner" / "commit-request.json"
                assert not request_path.exists()
                request_path.parent.mkdir(parents=True, exist_ok=True)
                request_path.write_text(
                    json.dumps({"commit_message": "reviewer fix"}),
                    encoding="utf-8",
                )
                return CommandResult(
                    command=command_tuple,
                    return_code=0,
                    stdout='{"verdict": "approved", "summary": "fixed"}',
                    stderr="",
                )
            if command_tuple[:4] == ("git", "status", "--porcelain", "--"):
                status_result = subprocess.run(
                    command, cwd=cwd, check=True, capture_output=True, text=True
                )
                return CommandResult(
                    command=command_tuple,
                    return_code=status_result.returncode,
                    stdout=status_result.stdout,
                    stderr=status_result.stderr,
                )
            return super().run(
                command,
                cwd=cwd,
                check=check,
                timeout=timeout,
                capture_output=capture_output,
            )

    fake_runner = _ReminderThenPatchRunner()
    from backend.core.shared.models.agent_runner import RunnerConfig

    config = AppConfig(
        pre_pr_review=PrePrReviewConfig(enabled=True, max_attempts=1),
        runner=RunnerConfig(verification_commands=("just test",)),
    )

    final_sha, _verification = run_pre_pr_review(
        issue=issue,
        worktree_path=worktree_path,
        config=config,
        github_client=fake_client,
        process_runner=fake_runner,
        selected_agent="codex",
        head_sha_before="before-sha",
        expected_branch="issue-1",
        verification_results=[],
    )
    assert final_sha == "after-sha"
    assert fake_runner._review_calls == 2
    assert "REMINDER #1" in fake_runner.last_prompt
    assert "missing tests" in fake_runner.last_prompt
    comment_calls = [c for c in fake_client.calls if c["method"] == "comment_issue"]
    assert len(comment_calls) == 1
    assert "Verdict: approved" in comment_calls[0]["body"]
    assert "reviewer approved and runner committed follow-up patch" in comment_calls[0]["body"]


def test_run_pre_pr_review_zero_reminder_attempts_fails_fast(
    tmp_path: Path,
) -> None:
    """commit_request_reminder_attempts=0 disables the inner re-prompt."""
    issue = IssueSummary(number=1, title="T", url="U", body="B", labels=())
    fake_client = FakeGitHubClient()

    class _FindingsOnlyNoRetryRunner(FakeProcessRunner):
        def run(
            self,
            command,
            *,
            cwd,
            check=True,
            timeout=None,
            capture_output=True,
            label=None,
            output_protocol=None,
            attempt_key: str | None = None,
        ):
            command_tuple = tuple(command)
            if command_tuple[:1] == ("codex",):
                self.calls.append(list(command))
                return CommandResult(
                    command=command_tuple,
                    return_code=0,
                    stdout=(
                        "```json\n"
                        "{\n"
                        '  "verdict": "changes_requested",\n'
                        '  "summary": "needs work",\n'
                        '  "findings": [\n'
                        '    {"severity": "high", "category": "code", '
                        '"title": "missing tests"}\n'
                        "  ]\n"
                        "}\n"
                        "```"
                    ),
                    stderr="",
                )
            return super().run(
                command,
                cwd=cwd,
                check=check,
                timeout=timeout,
                capture_output=capture_output,
            )

    fake_runner = _FindingsOnlyNoRetryRunner()
    config = AppConfig(
        pre_pr_review=PrePrReviewConfig(
            enabled=True, max_attempts=1, commit_request_reminder_attempts=0
        )
    )

    with pytest.raises(RuntimeError, match="did not approve"):
        run_pre_pr_review(
            issue=issue,
            worktree_path=tmp_path,
            config=config,
            github_client=fake_client,
            process_runner=fake_runner,
            selected_agent="codex",
            head_sha_before="before-sha",
            expected_branch="issue-1",
            verification_results=[],
        )

    codex_calls = [c for c in fake_runner.calls if c and c[0] == "codex"]
    assert len(codex_calls) == 1
    comment_calls = [c for c in fake_client.calls if c["method"] == "comment_issue"]
    assert len(comment_calls) == 1
    assert "reviewer reported findings but produced no commit request" in comment_calls[0]["body"]


def test_run_pre_pr_review_last_cycle_partial_patch_preserves_findings(
    tmp_path: Path,
) -> None:
    """最后一轮有补丁且检查通过时，未修问题仍阻止正常发布。"""
    issue = IssueSummary(number=1, title="T", url="U", body="B", labels=())
    fake_client = FakeGitHubClient()
    worktree_path = tmp_path / "fake-worktree"
    worktree_path.mkdir(parents=True, exist_ok=True)
    _write_commit_request(worktree_path)

    class _FinalPatchReviewer(FakeProcessRunner):
        def __init__(self) -> None:
            patch_status_command = (
                "git",
                "status",
                "--porcelain",
                "--",
                ".",
                ":(exclude,literal).agent-runner/commit-request.json",
            )
            super().__init__(
                responses={
                    ("git", "branch", "--show-current"): CommandResult(
                        command=("git", "branch", "--show-current"),
                        return_code=0,
                        stdout="issue-1\n",
                        stderr="",
                    ),
                    ("git", "status", "--porcelain"): CommandResult(
                        command=("git", "status", "--porcelain"),
                        return_code=0,
                        stdout=" M file.py\n",
                        stderr="",
                    ),
                    patch_status_command: CommandResult(
                        command=patch_status_command,
                        return_code=0,
                        stdout=" M file.py\n",
                        stderr="",
                    ),
                    ("git", "rev-parse", "HEAD"): CommandResult(
                        command=("git", "rev-parse", "HEAD"),
                        return_code=0,
                        stdout="after-sha\n",
                        stderr="",
                    ),
                }
            )

        def run(
            self,
            command,
            *,
            cwd,
            check=True,
            timeout=None,
            capture_output=True,
            label=None,
            output_protocol=None,
            attempt_key: str | None = None,
        ):
            command_tuple = tuple(command)
            if command_tuple[:1] == ("codex",):
                self.calls.append(list(command))
                return CommandResult(
                    command=command_tuple,
                    return_code=0,
                    stdout=(
                        "```json\n"
                        "{\n"
                        '  "verdict": "changes_requested",\n'
                        '  "findings": [\n'
                        '    {"severity": "medium", '
                        '"title": "naming"}\n'
                        "  ]\n"
                        "}\n"
                        "```"
                    ),
                    stderr="",
                )
            return super().run(
                command,
                cwd=cwd,
                check=check,
                timeout=timeout,
                capture_output=capture_output,
            )

    config = AppConfig(pre_pr_review=PrePrReviewConfig(enabled=True, max_attempts=1))

    with pytest.raises(RuntimeError, match="did not approve"):
        run_pre_pr_review(
            issue=issue,
            worktree_path=worktree_path,
            config=config,
            github_client=fake_client,
            process_runner=_FinalPatchReviewer(),
            selected_agent="codex",
            head_sha_before="before-sha",
            expected_branch="issue-1",
            verification_results=[],
        )
    comment_calls = [c for c in fake_client.calls if c["method"] == "comment_issue"]
    assert len(comment_calls) == 1
    assert "reviewer patched and runner committed follow-up changes" in (comment_calls[0]["body"])


# ---------------------------------------------------------------------------
# Pre-PR review 错误韧性：瞬时重试（Level 1）与供应商容量升级（Level 2 触发）
# ---------------------------------------------------------------------------


def _socket_command_error(command: list[str]) -> CommandFailedError:
    return CommandFailedError(
        1,
        command,
        output=("[agent error] API Error: The socket connection was closed " "unexpectedly."),
        stderr="",
    )


def test_run_pre_pr_review_retries_transient_reviewer_error(tmp_path: Path) -> None:
    """A transient reviewer error is retried in place and then approves.

    Regression guard for the Issue #15 failure mode: a single socket drop during
    review must no longer fail the Issue.
    """
    issue = IssueSummary(number=1, title="T", url="U", body="B", labels=())
    fake_client = FakeGitHubClient()

    class _TransientThenApproveRunner(FakeProcessRunner):
        def __init__(self) -> None:
            super().__init__()
            self._reviewer_calls = 0

        def run(
            self,
            command,
            *,
            cwd,
            check=True,
            timeout=None,
            capture_output=True,
            label=None,
            output_protocol=None,
            attempt_key: str | None = None,
        ):
            command_tuple = tuple(command)
            if command_tuple[:1] == ("codex",):
                self.calls.append(list(command))
                self._reviewer_calls += 1
                if self._reviewer_calls == 1:
                    raise _socket_command_error(list(command))
                return CommandResult(
                    command=command_tuple,
                    return_code=0,
                    stdout='{"verdict": "approved", "summary": "LGTM"}',
                    stderr="",
                )
            return super().run(
                command,
                cwd=cwd,
                check=check,
                timeout=timeout,
                capture_output=capture_output,
            )

    fake_runner = _TransientThenApproveRunner()
    config = AppConfig(
        pre_pr_review=PrePrReviewConfig(enabled=True, max_attempts=1),
        runner=RunnerConfig(transient_retry_attempts=2, transient_retry_delay_seconds=0),
    )
    worktree_path = tmp_path / "issue-1"
    worktree_path.mkdir()

    final_sha, _verification = run_pre_pr_review(
        issue=issue,
        worktree_path=worktree_path,
        config=config,
        github_client=fake_client,
        process_runner=fake_runner,
        selected_agent="codex",
        head_sha_before="abc123",
        expected_branch="issue-1",
        verification_results=[],
    )

    assert final_sha == "abc123"
    reviewer_calls = [c for c in fake_runner.calls if c[:1] == ["codex"]]
    assert len(reviewer_calls) == 2  # one transient failure + one success
    comment_calls = [c for c in fake_client.calls if c["method"] == "comment_issue"]
    assert "Verdict: approved" in comment_calls[0]["body"]


def test_run_pre_pr_review_escalates_provider_capacity(tmp_path: Path) -> None:
    """A reviewer provider-capacity error escalates so the chain can switch."""
    issue = IssueSummary(number=1, title="T", url="U", body="B", labels=())
    fake_client = FakeGitHubClient()

    class _CapacityRunner(FakeProcessRunner):
        def run(
            self,
            command,
            *,
            cwd,
            check=True,
            timeout=None,
            capture_output=True,
            label=None,
            output_protocol=None,
            attempt_key: str | None = None,
        ):
            command_tuple = tuple(command)
            if command_tuple[:1] == ("codex",):
                self.calls.append(list(command))
                raise CommandFailedError(
                    1,
                    list(command),
                    output="API Error: Request rejected (429) usage limit reached",
                    stderr="",
                )
            return super().run(
                command,
                cwd=cwd,
                check=check,
                timeout=timeout,
                capture_output=capture_output,
            )

    fake_runner = _CapacityRunner()
    # 关掉跨 agent 回退，聚焦"单候选耗尽即上抛"这一条语义；
    # 换人行为由 test_run_pre_pr_review_switches_reviewer_* 覆盖。
    config = AppConfig(
        pre_pr_review=PrePrReviewConfig(enabled=True, max_attempts=1),
        runner=RunnerConfig(
            transient_retry_attempts=2,
            transient_retry_delay_seconds=0,
            agent_fallback_order=(),
        ),
    )
    worktree_path = tmp_path / "issue-1"
    worktree_path.mkdir()

    with pytest.raises(ProviderCapacityError):
        run_pre_pr_review(
            issue=issue,
            worktree_path=worktree_path,
            config=config,
            github_client=fake_client,
            process_runner=fake_runner,
            selected_agent="codex",
            head_sha_before="abc123",
            expected_branch="issue-1",
            verification_results=[],
        )

    # Capacity is not retried in place: exactly one reviewer invocation.
    reviewer_calls = [c for c in fake_runner.calls if c[:1] == ["codex"]]
    assert len(reviewer_calls) == 1


@pytest.mark.parametrize("worktree_name", ["issue-1", "issue-529"])
def test_run_pre_pr_review_escalates_on_reviewer_timeout(
    tmp_path: Path, worktree_name: str
) -> None:
    """A reviewer wall-clock timeout escalates instead of failing the Issue.

    Regression guard for Issue #190: a timeout surfaces as
    ``subprocess.TimeoutExpired`` (not ``CalledProcessError``), so the review
    call site used to let it escape every except clause and sink the Issue to
    ``agent/failed`` with no cross-agent fallback.
    """
    issue = IssueSummary(number=1, title="T", url="U", body="B", labels=())
    fake_client = FakeGitHubClient()

    class _TimeoutRunner(FakeProcessRunner):
        def run(
            self,
            command,
            *,
            cwd,
            check=True,
            timeout=None,
            capture_output=True,
            label=None,
            output_protocol=None,
            attempt_key: str | None = None,
        ):
            command_tuple = tuple(command)
            if command_tuple[:1] == ("codex",):
                self.calls.append(list(command))
                raise subprocess.TimeoutExpired(cmd=list(command), timeout=1800)
            return super().run(
                command,
                cwd=cwd,
                check=check,
                timeout=timeout,
                capture_output=capture_output,
            )

    fake_runner = _TimeoutRunner()
    # 关掉跨 agent 回退，聚焦"单候选超时即上抛"；换人由 switches_reviewer 覆盖。
    config = AppConfig(
        pre_pr_review=PrePrReviewConfig(enabled=True, max_attempts=1),
        runner=RunnerConfig(
            transient_retry_attempts=2,
            transient_retry_delay_seconds=0,
            agent_fallback_order=(),
        ),
    )
    worktree_path = tmp_path / worktree_name
    worktree_path.mkdir()

    with pytest.raises(AgentExecutionError):
        run_pre_pr_review(
            issue=issue,
            worktree_path=worktree_path,
            config=config,
            github_client=fake_client,
            process_runner=fake_runner,
            selected_agent="codex",
            head_sha_before="abc123",
            expected_branch="issue-1",
            verification_results=[],
        )


def test_build_review_packet_includes_previous_commit_failure() -> None:
    """提供 previous_commit_failure 时，其命令与输出应出现在评审包内。"""
    issue = IssueSummary(
        number=7,
        title="Feed failure back",
        url="https://github.com/example/repo/issues/7",
        body="Do something.",
        labels=(),
    )
    fake_runner = FakeProcessRunner(
        responses={
            ("git", "diff", "main...abc123"): CommandResult(
                command=("git", "diff", "main...abc123"),
                return_code=0,
                stdout="+added line\n",
                stderr="",
            ),
            ("git", "status", "--short"): CommandResult(
                command=("git", "status", "--short"),
                return_code=0,
                stdout=" M settings/page.tsx\n",
                stderr="",
            ),
        }
    )
    packet = build_review_packet(
        issue=issue,
        worktree_path=Path("."),
        config=AppConfig(),
        process_runner=fake_runner,
        verification_results=[],
        head_sha="abc123",
        previous_commit_failure=(
            "Command failed: bash -lc 'just lint --reuse'\n"
            "jscpd found duplication that touches changed lines of candidate files:"
        ),
    )
    assert "Previous reviewer patch was REJECTED by the commit gate" in packet
    assert "do NOT resubmit the same patch" in packet
    assert "just lint --reuse" in packet
    assert "jscpd found duplication" in packet


def test_run_pre_pr_review_feeds_commit_failure_to_next_cycle(tmp_path: Path) -> None:
    """提交门禁失败时应 unstage，并把失败输出投喂给下一轮 reviewer。"""
    import json

    issue = IssueSummary(number=1, title="T", url="U", body="B", labels=())
    fake_client = FakeGitHubClient()
    worktree_path = tmp_path / "fake-worktree"
    worktree_path.mkdir(parents=True, exist_ok=True)

    class _CommitAlwaysFailsRunner(FakeProcessRunner):
        def __init__(self) -> None:
            super().__init__(
                responses={
                    ("git", "branch", "--show-current"): CommandResult(
                        command=("git", "branch", "--show-current"),
                        return_code=0,
                        stdout="issue-1\n",
                        stderr="",
                    ),
                    ("git", "status", "--porcelain"): CommandResult(
                        command=("git", "status", "--porcelain"),
                        return_code=0,
                        stdout=" M settings/page.tsx\n",
                        stderr="",
                    ),
                    # pre_commit_verification_command 复跑失败（jscpd 重复）
                    ("just", "lint", "--reuse"): CommandResult(
                        command=("bash", "-lc", "just lint --reuse"),
                        return_code=1,
                        stdout="jscpd found duplication that touches changed lines of candidate files:",
                        stderr="",
                    ),
                }
            )
            self.review_prompts: list[str] = []

        def run(
            self,
            command,
            *,
            cwd,
            check=True,
            timeout=None,
            capture_output=True,
            label=None,
            output_protocol=None,
            attempt_key: str | None = None,
        ):
            command_tuple = tuple(command)
            if command_tuple[:1] == ("codex",):
                self.calls.append(list(command))
                self.review_prompts.append(" ".join(command))
                # 每轮都写一份 commit-request，触发提交代理走到失败的门禁
                request_path = cwd / ".agent-runner" / "commit-request.json"
                request_path.parent.mkdir(parents=True, exist_ok=True)
                request_path.write_text(
                    json.dumps({"commit_message": "reviewer fix"}),
                    encoding="utf-8",
                )
                return CommandResult(
                    command=command_tuple,
                    return_code=0,
                    stdout='{"verdict": "changes_requested", "summary": "needs work"}',
                    stderr="",
                )
            return super().run(
                command,
                cwd=cwd,
                check=check,
                timeout=timeout,
                capture_output=capture_output,
            )

    fake_runner = _CommitAlwaysFailsRunner()
    config = AppConfig(
        pre_pr_review=PrePrReviewConfig(enabled=True, max_attempts=2),
        runner=RunnerConfig(
            verification_commands=("just test",),
            pre_commit_verification_command="just lint --reuse",
        ),
    )

    # 轮次用尽仍卡在提交门禁 → 转 blocked 交人判断，而不是 agent/failed
    with pytest.raises(HumanActionRequiredError) as blocked_info:
        run_pre_pr_review(
            issue=issue,
            worktree_path=worktree_path,
            config=config,
            github_client=fake_client,
            process_runner=fake_runner,
            selected_agent="codex",
            head_sha_before="before-sha",
            expected_branch="issue-1",
            verification_results=[],
        )
    assert blocked_info.value.directive.block_type == "pre_pr_review_commit_gate"
    assert "jscpd found duplication" in blocked_info.value.directive.summary
    assert "kc blocked-continue 1" in blocked_info.value.directive.next_action

    # 失败补丁被 unstage（git reset --mixed）
    assert ["git", "reset", "--mixed"] in fake_runner.calls
    # 两轮 reviewer；第二轮的提示词包含上一轮的门禁失败输出
    assert len(fake_runner.review_prompts) == 2
    assert "jscpd found duplication" not in fake_runner.review_prompts[0]
    assert "jscpd found duplication" in fake_runner.review_prompts[1]
    assert "just lint --reuse" in fake_runner.review_prompts[1]


class _SplitRepairRunner(FakeProcessRunner):
    """假 runner：reviewer 与 repairer 是两个不同可执行文件。

    ``codex`` 扮演只读审核者，``claude`` 扮演修复者；两者的提交请求都由测试
    显式控制，用来验证"审核者的补丁被丢弃、只有修复者的补丁会提交"。
    """

    def __init__(self, worktree_path: Path) -> None:
        super().__init__(
            responses={
                ("git", "branch", "--show-current"): CommandResult(
                    command=("git", "branch", "--show-current"),
                    return_code=0,
                    stdout="issue-1\n",
                    stderr="",
                ),
                ("git", "rev-parse", "HEAD"): CommandResult(
                    command=("git", "rev-parse", "HEAD"),
                    return_code=0,
                    stdout="after-sha\n",
                    stderr="",
                ),
            }
        )
        self.worktree_path = worktree_path
        # 让工作树在审核者跑起来之前保持干净、之后变脏：用来观察"审核者只读却改
        # 了文件"这条评论是否真的会出现。
        self.reviewer_has_run = False
        # 被拉起的 agent 可执行文件顺序，以及各自收到的提示词
        self.agent_bin_sequence: list[str] = []
        self.reviewer_prompts: list[str] = []
        self.repairer_prompts: list[str] = []
        self.reviewer_verdicts: list[str] = ["changes_requested"]
        self.reviewer_request_message: str | None = None
        self.repairer_request_message: str | None = None
        self.finding_title = "Split-mode finding title"

    @property
    def request_path(self) -> Path:
        return self.worktree_path / ".agent-runner" / "commit-request.json"

    def _write_commit_request(self, commit_message: str) -> None:
        self.request_path.parent.mkdir(parents=True, exist_ok=True)
        self.request_path.write_text(
            _json.dumps({"commit_message": commit_message}),
            encoding="utf-8",
        )

    def run(  # type: ignore[override]
        self,
        command,
        *,
        cwd,
        check=True,
        timeout=None,
        inactivity_timeout=None,
        capture_output=True,
        input_text=None,
        label=None,
        output_sink=None,
        output_protocol=None,
        attempt_key: str | None = None,
    ) -> CommandResult:
        agent_bin = tuple(command)[0]
        if agent_bin not in ("codex", "claude"):
            if tuple(command[:2]) == ("git", "status"):
                # 审核者跑过之后工作树变脏，模拟"只读审核者其实改了文件"。
                stdout = " M file.py\n" if self.reviewer_has_run else ""
                self.calls.append(list(command))
                return CommandResult(
                    command=tuple(command), return_code=0, stdout=stdout, stderr=""
                )
            return super().run(
                command,
                cwd=cwd,
                check=check,
                timeout=timeout,
                inactivity_timeout=inactivity_timeout,
                capture_output=capture_output,
                input_text=input_text,
                label=label,
                output_sink=output_sink,
                output_protocol=output_protocol,
            )
        self.calls.append(list(command))
        self.input_texts.append(input_text)
        self.agent_bin_sequence.append(agent_bin)
        if agent_bin == "codex":
            self.reviewer_has_run = True
            # codex 的 deliberate 用途走 stdin 投递，提示词不在 argv 里。
            self.reviewer_prompts.append(input_text or "")
            if self.reviewer_request_message is not None:
                self._write_commit_request(self.reviewer_request_message)
            reviewer_index = min(
                sum(1 for bin_name in self.agent_bin_sequence if bin_name == "codex") - 1,
                len(self.reviewer_verdicts) - 1,
            )
            verdict = self.reviewer_verdicts[reviewer_index]
            findings = (
                '[{"category": "code", "severity": "high", "file": "a.py", "line": 3, '
                f'"title": "{self.finding_title}", "description": "d", '
                '"recommendation": "r"}]'
                if verdict == "changes_requested"
                else "[]"
            )
            stdout = f'{{"verdict": "{verdict}", "summary": "s", "findings": {findings}}}'
        else:
            # claude 的 run 用途经 stdin 投递，提示词不在 argv 里。
            self.repairer_prompts.append(input_text or "")
            if self.repairer_request_message is not None:
                self._write_commit_request(self.repairer_request_message)
            stdout = '{"verdict": "approved", "summary": "fixed"}'
        return CommandResult(command=tuple(command), return_code=0, stdout=stdout, stderr="")


def _split_mode_config(**pre_pr_overrides: object) -> AppConfig:
    """构造审-修分工的测试配置：审核者 codex、修复者 claude。"""
    review_settings: dict[str, object] = {
        "enabled": True,
        "review_agent": "codex",
        "repair_agent": "claude",
        "commit_request_reminder_attempts": 0,
    }
    review_settings.update(pre_pr_overrides)
    return AppConfig(
        pre_pr_review=PrePrReviewConfig(**review_settings),  # type: ignore[arg-type]
        runner=RunnerConfig(verification_commands=()),
    )


def _issue_comment_bodies(fake_client: FakeGitHubClient) -> list[str]:
    """返回假 GitHub 客户端记录的所有 Issue 评论正文。"""
    return [call["body"] for call in fake_client.calls if call["method"] == "comment_issue"]


def test_run_pre_pr_review_split_mode_discards_reviewer_patch(tmp_path: Path) -> None:
    """审-修分工：审核者越权写出的提交请求被丢弃，不触发任何提交。"""
    issue = IssueSummary(number=1, title="T", url="U", body="B", labels=())
    fake_client = FakeGitHubClient()
    worktree_path = tmp_path / "split-worktree"
    worktree_path.mkdir(parents=True)
    fake_runner = _SplitRepairRunner(worktree_path)
    fake_runner.reviewer_request_message = "reviewer-illegal-patch"
    # 修复者这一轮没产出补丁，逼出"审核者补丁不得被提交"的断言
    fake_runner.repairer_request_message = None

    with pytest.raises(RuntimeError, match="did not approve"):
        run_pre_pr_review(
            issue=issue,
            worktree_path=worktree_path,
            config=_split_mode_config(max_attempts=1),
            github_client=fake_client,
            process_runner=fake_runner,
            selected_agent="codex",
            head_sha_before="before-sha",
            expected_branch="issue-1",
            verification_results=[],
        )

    assert fake_runner.agent_bin_sequence[0] == "codex"
    assert "claude" in fake_runner.agent_bin_sequence
    # 审核者写出的 commit-request 已被删除，且没有任何提交发生
    assert not fake_runner.request_path.exists()
    assert [call for call in fake_runner.calls if tuple(call[:2]) == ("git", "commit")] == []
    comment_bodies = _issue_comment_bodies(fake_client)
    assert any("discarded" in body for body in comment_bodies)
    assert any(
        "- Reviewer: codex" in body and "- Repairer: claude" in body for body in comment_bodies
    )


def test_run_pre_pr_review_split_mode_repairer_applies_findings(tmp_path: Path) -> None:
    """审-修分工：审核者只出 findings，修复者按清单改代码并触发提交。"""
    issue = IssueSummary(number=1, title="T", url="U", body="B", labels=())
    fake_client = FakeGitHubClient()
    worktree_path = tmp_path / "split-worktree"
    worktree_path.mkdir(parents=True)
    fake_runner = _SplitRepairRunner(worktree_path)
    fake_runner.reviewer_verdicts = ["changes_requested", "approved"]
    fake_runner.repairer_request_message = "repairer-fix"

    final_sha, _verification = run_pre_pr_review(
        issue=issue,
        worktree_path=worktree_path,
        config=_split_mode_config(max_attempts=2, commit_request_reminder_attempts=1),
        github_client=fake_client,
        process_runner=fake_runner,
        selected_agent="codex",
        head_sha_before="before-sha",
        expected_branch="issue-1",
        verification_results=[],
    )

    assert final_sha == "after-sha"
    assert fake_runner.agent_bin_sequence == ["codex", "claude", "codex"]
    # 只有修复者的提交请求触发了提交
    commit_calls = [call for call in fake_runner.calls if tuple(call[:2]) == ("git", "commit")]
    assert commit_calls == [["git", "commit", "-m", "repairer-fix"]]
    # 审核者拿到只读约束，修复者拿到本轮 findings 清单
    assert "Read-only review mode" in fake_runner.reviewer_prompts[0]
    assert "Repair findings in this worktree" not in fake_runner.reviewer_prompts[0]
    assert fake_runner.finding_title in fake_runner.repairer_prompts[0]
    # 评论里点名本轮谁审、谁修
    assert any(
        "- Reviewer: codex" in body and "- Repairer: claude" in body
        for body in _issue_comment_bodies(fake_client)
    )


def test_run_pre_pr_review_split_mode_names_reviewer_file_edits(tmp_path: Path) -> None:
    """审-修分工：只读审核者仍然改了文件时，评论要点名这些改动并入本轮提交。"""
    issue = IssueSummary(number=1, title="T", url="U", body="B", labels=())
    fake_client = FakeGitHubClient()
    worktree_path = tmp_path / "split-worktree"
    worktree_path.mkdir(parents=True)
    fake_runner = _SplitRepairRunner(worktree_path)
    fake_runner.reviewer_verdicts = ["changes_requested", "approved"]
    fake_runner.repairer_request_message = "repairer-fix"

    final_sha, _verification = run_pre_pr_review(
        issue=issue,
        worktree_path=worktree_path,
        config=_split_mode_config(max_attempts=2),
        github_client=fake_client,
        process_runner=fake_runner,
        selected_agent="codex",
        head_sha_before="before-sha",
        expected_branch="issue-1",
        verification_results=[],
    )

    assert final_sha == "after-sha"
    assert any(
        "carried into this cycle's repair commit" in body
        for body in _issue_comment_bodies(fake_client)
    )


def test_run_pre_pr_review_rejects_unregistered_repair_agent(tmp_path: Path) -> None:
    """未注册的 repair_agent 在阶段开始前 fail-fast 并指名该 agent。"""
    from backend.core.use_cases.agent_invocation import UnknownAgentError

    issue = IssueSummary(number=1, title="T", url="U", body="B", labels=())
    worktree_path = tmp_path / "split-worktree"
    worktree_path.mkdir(parents=True)
    fake_runner = _SplitRepairRunner(worktree_path)

    with pytest.raises(UnknownAgentError, match="ghost-agent"):
        run_pre_pr_review(
            issue=issue,
            worktree_path=worktree_path,
            config=_split_mode_config(repair_agent="ghost-agent"),
            github_client=FakeGitHubClient(),
            process_runner=fake_runner,
            selected_agent="codex",
            head_sha_before="before-sha",
            expected_branch="issue-1",
            verification_results=[],
        )

    assert fake_runner.agent_bin_sequence == []


def test_resolve_reviewer_agent_never_falls_back_to_codex() -> None:
    """allow_same_agent=False 时审核者从注册表派生，而不是硬编码 codex。"""
    from backend.core.use_cases.run_agent_once import resolve_reviewer_agent

    issue = IssueSummary(number=1, title="T", url="U", body="B", labels=())
    config = AppConfig(
        pre_pr_review=PrePrReviewConfig(enabled=True, review_agent="auto", allow_same_agent=False)
    )

    assert resolve_reviewer_agent(issue, config, "codex") == "claude"
    # 显式配置的 review_agent 仍然优先
    explicit_config = AppConfig(
        pre_pr_review=PrePrReviewConfig(enabled=True, review_agent="kimi", allow_same_agent=False)
    )
    assert resolve_reviewer_agent(issue, explicit_config, "codex") == "kimi"


class _ReviewerFallbackRunner(FakeProcessRunner):
    """按 agent 分派的假 runner：``failing`` 里的 agent 抛额度错误，其余返回 verdict。"""

    _AGENT_BINS = ("codex", "claude", "kimi", "qoder", "codebuddy", "pi", "opencode")

    def __init__(self, *, failing: set[str], verdict_json: str) -> None:
        super().__init__()
        self._failing = failing
        self._verdict_json = verdict_json

    def run(
        self,
        command,
        *,
        cwd,
        check=True,
        timeout=None,
        capture_output=True,
        input_text=None,
        label=None,
        output_protocol=None,
        attempt_key: str | None = None,
    ):  # type: ignore[override]
        command_tuple = tuple(command)
        agent_name = command_tuple[0] if command_tuple else ""
        if agent_name in self._failing:
            self.calls.append(list(command))
            raise CommandFailedError(
                1,
                list(command),
                output="API Error: Request rejected (429) usage limit reached",
                stderr="",
            )
        if agent_name in self._AGENT_BINS:
            self.calls.append(list(command))
            return CommandResult(
                command=command_tuple,
                return_code=0,
                stdout=self._verdict_json,
                stderr="",
            )
        return super().run(
            command,
            cwd=cwd,
            check=check,
            timeout=timeout,
            capture_output=capture_output,
        )


def _reviewer_calls(runner: FakeProcessRunner) -> list[str]:
    """只取 agent 调用的 argv[0]，过滤掉 git 等宿主命令。"""
    agent_bins = _ReviewerFallbackRunner._AGENT_BINS
    return [call[0] for call in runner.calls if call and call[0] in agent_bins]


def _run_review_with_config(config: AppConfig, tmp_path: Path, runner: FakeProcessRunner):
    issue = IssueSummary(number=1, title="T", url="U", body="B", labels=())
    worktree_path = tmp_path / "issue-1"
    worktree_path.mkdir()
    return run_pre_pr_review(
        issue=issue,
        worktree_path=worktree_path,
        config=config,
        github_client=FakeGitHubClient(),
        process_runner=runner,
        selected_agent="codex",
        head_sha_before="abc123",
        expected_branch="issue-1",
        verification_results=[],
    )


def test_run_pre_pr_review_switches_reviewer_when_primary_cannot_run(tmp_path: Path) -> None:
    """主审核者额度耗尽时顺延下一个候选，而不是判死整个 Issue。"""
    runner = _ReviewerFallbackRunner(
        failing={"codex"},
        verdict_json='{"verdict": "approved", "summary": "LGTM", "findings": []}',
    )
    config = AppConfig(
        pre_pr_review=PrePrReviewConfig(enabled=True, max_attempts=1),
        runner=RunnerConfig(
            transient_retry_attempts=2,
            transient_retry_delay_seconds=0,
            agent_fallback_order=("claude", "kimi", "codex"),
            max_agent_switches=2,
        ),
    )

    _run_review_with_config(config, tmp_path, runner)

    # codex 跑不起来一次即换，claude 接手后批准；不重锤 codex。
    assert _reviewer_calls(runner) == ["codex", "claude"]


def test_run_pre_pr_review_does_not_switch_on_changes_requested(tmp_path: Path) -> None:
    """审核者给出的真实判定（changes_requested）不触发换人。"""
    runner = _ReviewerFallbackRunner(
        failing=set(),
        verdict_json='{"verdict": "changes_requested", "summary": "nope", "findings": []}',
    )
    config = AppConfig(
        pre_pr_review=PrePrReviewConfig(enabled=True, max_attempts=1),
        runner=RunnerConfig(
            transient_retry_attempts=2,
            transient_retry_delay_seconds=0,
            agent_fallback_order=("claude", "kimi", "codex"),
            max_agent_switches=2,
        ),
    )

    with pytest.raises(RuntimeError):
        _run_review_with_config(config, tmp_path, runner)

    # 语义判定绝不换人：只调用首选审核者。
    assert _reviewer_calls(runner) == ["codex"]


def test_run_pre_pr_review_raises_after_all_reviewer_candidates_fail(tmp_path: Path) -> None:
    """所有候选都跑不起来时保持今日行为：上抛 ProviderCapacityError 交给外层阶梯。"""
    runner = _ReviewerFallbackRunner(
        failing={"codex", "claude", "kimi"},
        verdict_json='{"verdict": "approved", "summary": "LGTM", "findings": []}',
    )
    config = AppConfig(
        pre_pr_review=PrePrReviewConfig(enabled=True, max_attempts=1),
        runner=RunnerConfig(
            transient_retry_attempts=2,
            transient_retry_delay_seconds=0,
            agent_fallback_order=("claude", "kimi", "codex"),
            max_agent_switches=2,
        ),
    )

    with pytest.raises(ProviderCapacityError):
        _run_review_with_config(config, tmp_path, runner)

    assert _reviewer_calls(runner) == ["codex", "claude", "kimi"]
