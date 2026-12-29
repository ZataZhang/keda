"""Tests for the Agent Runner monitoring use case and API endpoints.

Covers PRD Issue #30 scenarios 1-8 (backend behaviour). Frontend Playwright
smoke is exercised separately.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from backend.api.routes.agent_runner import (
    _serialize_monitoring,
)
from backend.core.shared.models.agent_runner import (
    AppConfig,
    CommandResult,
    IssueSummary,
    PullRequestContext,
)
from backend.core.use_cases.agent_runner_events import parse_latest_failure_summary
from backend.core.use_cases.agent_runner_monitor import (
    Anomaly,
    AnomalyDetectionContext,
    EventTimelineEntry,
    MonitoringResult,
    RepositoryMonitoringOverview,
    build_issue_snapshot,
    build_overview,
    build_repository_overview,
    detect_anomalies,
    parse_event_timeline,
)
from tests.conftest import FakeGitHubClient, FakeProcessRunner

# ─────────────────────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────────────────────


def _marker(
    *,
    phase: str,
    cycle: int = 1,
    head: str = "abc123",
    pr_branch: str = "issue-10",
    action: str | None = None,
    checks_state: str | None = None,
    mergeable: bool | None = None,
) -> str:
    """Format an kc:event comment body matching the official schema."""
    parts = [
        "version=1",
        f"phase={phase}",
        f"cycle={cycle}",
    ]
    if head:
        parts.append(f"head={head}")
    if pr_branch:
        parts.append(f"pr_branch={pr_branch}")
    if action:
        parts.append(f"action={action}")
    if checks_state:
        parts.append(f"checks_state={checks_state}")
    if mergeable is not None:
        parts.append(f"mergeable={'true' if mergeable else 'false'}")
    return f"<!-- kc:event {' '.join(parts)} -->"


def _make_issue(
    number: int,
    *,
    title: str = "Test Issue",
    labels: tuple[str, ...] = (),
    url: str | None = None,
) -> IssueSummary:
    return IssueSummary(
        number=number,
        title=title,
        url=url or f"https://github.com/example/repo/issues/{number}",
        body="",
        labels=labels,
    )


@dataclass(frozen=True)
class _MarkerSnapshot:
    """详情查找用的最小快照替身：只携带可区分的仓库标记。"""

    number: int
    title: str


class _CollidingIssueClient:
    """在编号 7 上「撞号」的仓库 GitHub 替身：只实现详情查找调用到的方法。"""

    def __init__(self, title: str) -> None:
        self._title = title
        self.queried = False

    def list_review_candidate_issues(
        self,
        labels: Sequence[str],
        limit: int,
    ) -> list[IssueSummary]:
        """记录本仓库被查询过，并返回与别的仓库同编号的 Issue。"""
        self.queried = True
        return [_make_issue(7, title=self._title, labels=tuple(labels[:1]))]


# ─────────────────────────────────────────────────────────────────────────────
# Scenario: parse_event_timeline
# ─────────────────────────────────────────────────────────────────────────────


_REMOTE_REVIEW_FAILURE_COMMENT = (
    "## Agent Runner Review Failed\n\n```text\n"
    "Command '['kc', 'worktree', 'path', '--branch', 'issue-366']' returned non-zero "
    "exit status 1.\n\n--- stderr/stdout ---\nTraceback (most recent call last):\n"
    '  File "/Users/x/.local/bin/kc", line 4, in <module>\n'
    "ModuleNotFoundError: No module named 'requests'\n```\n"
)


def test_parse_latest_failure_summary_uses_last_line_of_traceback() -> None:
    """另一台机器发出的失败评论：摘要取标题加堆栈最后一行，即错误本身。"""
    comments = [
        "## Agent Runner Failed\n\n```text\nold failure\n```\n",
        "## Agent Runner Claimed\n\n- Host: `mac`\n",
        _REMOTE_REVIEW_FAILURE_COMMENT,
    ]

    assert parse_latest_failure_summary(comments) == (
        "Agent Runner Review Failed: ModuleNotFoundError: No module named 'requests'"
    )


def test_parse_latest_failure_summary_skips_trailing_git_hints() -> None:
    """git push 被拒时堆栈后面跟着 hint 行：摘要取 error 行而不是最后一条 hint。"""
    push_failure_comment = (
        "## Agent Runner Failed\n\n```text\n"
        "Command '['git', 'push', 'origin', 'issue-366']' returned non-zero exit status 1.\n"
        " ! [rejected]          issue-366 -> issue-366 (non-fast-forward)\n"
        "error: failed to push some refs to 'origin'\n"
        "hint: Updates were rejected because the tip of your current branch is behind\n"
        "hint: See the 'Note about fast-forwards' in 'git push --help' for details.\n```\n"
    )

    assert parse_latest_failure_summary([push_failure_comment]) == (
        "Agent Runner Failed: error: failed to push some refs to 'origin'"
    )


def test_parse_latest_failure_summary_without_code_block_and_absent() -> None:
    """没有代码块时取标题后的首行；没有失败评论时返回 None。"""
    plain_failure_comment = "## Agent Runner Merge Queue Failed\n\nrebase conflict on main\n"

    assert parse_latest_failure_summary([plain_failure_comment]) == (
        "Agent Runner Merge Queue Failed: rebase conflict on main"
    )
    assert parse_latest_failure_summary(["## Agent Runner Claimed\n", "LGTM"]) is None


def test_build_issue_snapshot_records_latest_failure_summary() -> None:
    """快照携带失败摘要，供运行看板在本机无运行账本时显示失败原因。"""
    from backend.core.shared.models.agent_runner import WorktreeConfig

    missing_worktree = "/missing/issue-366"
    runner = FakeProcessRunner(
        responses={
            ("echo", missing_worktree): CommandResult(
                command=("echo", missing_worktree),
                return_code=0,
                stdout=f"{missing_worktree}\n",
                stderr="",
            ),
        }
    )
    snapshot = build_issue_snapshot(
        issue=_make_issue(366, labels=("agent/failed",)),
        config=AppConfig(worktree=WorktreeConfig(path_command=f"echo {missing_worktree}")),
        github_client=FakeGitHubClient(),
        process_runner=runner,
        repo_path=Path("/tmp/does-not-matter"),
        comments=[_REMOTE_REVIEW_FAILURE_COMMENT],
    )

    assert snapshot.latest_failure_summary is not None
    assert snapshot.latest_failure_summary.endswith("No module named 'requests'")


def test_parse_event_timeline_orders_markers_oldest_first() -> None:
    """Timeline parser must surface all markers in chronological order."""
    comments = [
        _marker(phase="claimed"),
        "non-marker comment",
        _marker(phase="implementation_complete", cycle=2),
        _marker(phase="pre_pr_review", cycle=3, checks_state="SUCCESS"),
        _marker(phase="draft_pr_created", cycle=4),
        _marker(phase="post_pr_supervisor", cycle=5, action="approve"),
    ]
    timeline = parse_event_timeline(comments)

    assert [entry.phase for entry in timeline] == [
        "claimed",
        "implementation_complete",
        "pre_pr_review",
        "draft_pr_created",
        "post_pr_supervisor",
    ]
    assert [entry.cycle for entry in timeline] == [1, 2, 3, 4, 5]
    assert timeline[2].checks_state == "SUCCESS"
    assert timeline[4].action == "approve"


def test_parse_event_timeline_handles_multiple_markers_per_comment() -> None:
    """A single comment with two markers must produce two entries."""
    body = (
        "Lead text\n"
        + _marker(phase="claimed")
        + "\nMiddle\n"
        + _marker(phase="implementation_complete", cycle=2)
    )
    timeline = parse_event_timeline([body])
    assert [entry.phase for entry in timeline] == [
        "claimed",
        "implementation_complete",
    ]


# ─────────────────────────────────────────────────────────────────────────────
# Scenario: anomaly detection rules
# ─────────────────────────────────────────────────────────────────────────────


def _ctx(
    *,
    primary_label: str = "agent/supervising",
    labels: tuple[str, ...] = (),
    pr_context: PullRequestContext | None = None,
    worktree_dirty: bool = False,
    worktree_exists: bool = True,
    latest_event_phase: str | None = None,
    latest_event_mergeable: bool | None = None,
) -> AnomalyDetectionContext:
    from backend.core.use_cases.agent_runner_monitor import WorktreeStatus

    worktree = WorktreeStatus(
        exists=worktree_exists,
        is_clean=not worktree_dirty,
        branch="issue-1",
        head_sha="deadbeef",
    )
    latest_event = None
    if latest_event_phase is not None:
        from backend.core.shared.models.agent_runner import ReviewEventMarker

        latest_event = ReviewEventMarker(
            version=1,
            phase=latest_event_phase,
            cycle=1,
            head_sha="deadbeef",
            mergeable=latest_event_mergeable,
        )
    return AnomalyDetectionContext(
        issue=_make_issue(1, labels=labels or (primary_label,)),
        labels=labels or (primary_label,),
        primary_label=primary_label,
        pr_context=pr_context,
        worktree=worktree,
        latest_event=latest_event,
        config=AppConfig(),
    )


@pytest.mark.parametrize("is_draft", [True, None, False])
def test_detect_anomalies_label_pr_mismatch(is_draft: bool | None) -> None:
    """同一运行标签下，只有明确的非草稿 PR 才触发标签不一致。"""
    anomalies = detect_anomalies(
        _ctx(
            primary_label="agent/running",
            pr_context=PullRequestContext(
                pr_url="https://github.com/example/repo/pull/22",
                branch="issue-1",
                head_sha="x",
                base_sha="y",
                mergeable=True,
                is_draft=is_draft,
            ),
        )
    )
    if is_draft is not False:
        assert not anomalies
        return
    warning = next(a for a in anomalies if a.type == "label_pr_mismatch")
    assert warning.severity == "warning"
    assert warning.message == "PR #22 已转为 Ready，Issue 当前标签仍为「运行中」（agent/running）。"


def test_detect_anomalies_pr_dirty_in_review() -> None:
    """PR mergeable=false while label is review must produce an error anomaly."""
    anomalies = detect_anomalies(
        _ctx(
            primary_label="agent/automated-review-passed",
            pr_context=PullRequestContext(
                pr_url="https://github.com/example/repo/pull/26",
                branch="issue-1",
                head_sha="x",
                base_sha="y",
                mergeable=False,
            ),
        )
    )
    error = next(a for a in anomalies if a.type == "pr_dirty_in_review")
    assert error.severity == "error"
    assert "kc daemon status" in error.suggested_cli


def test_detect_anomalies_dirty_worktree_mismatch() -> None:
    """Dirty worktree with non-running label must be flagged."""
    anomalies = detect_anomalies(
        _ctx(
            primary_label="agent/supervising",
            worktree_dirty=True,
        )
    )
    warning = next(a for a in anomalies if a.type == "dirty_worktree_mismatch")
    assert warning.severity == "warning"
    assert "uncommitted" in warning.message.lower()


def test_detect_anomalies_event_label_mismatch() -> None:
    """Latest event phase implies supervising but label is review."""
    anomalies = detect_anomalies(
        _ctx(
            primary_label="agent/automated-review-passed",
            latest_event_phase="draft_pr_created",
        )
    )
    assert any(a.type == "event_label_mismatch" for a in anomalies)


def test_detect_anomalies_clean_state() -> None:
    """No anomalies when label/PR/event/worktree are all consistent."""
    anomalies = detect_anomalies(
        _ctx(
            primary_label="agent/supervising",
            pr_context=PullRequestContext(
                pr_url="https://github.com/example/repo/pull/10",
                branch="issue-1",
                head_sha="x",
                base_sha="y",
                mergeable=True,
            ),
            latest_event_phase="post_pr_supervisor",
        )
    )
    assert anomalies == ()


# ─────────────────────────────────────────────────────────────────────────────
# Scenario: build_issue_snapshot
# ─────────────────────────────────────────────────────────────────────────────


def test_build_issue_snapshot_collects_timeline_pr_and_worktree() -> None:
    """Snapshot must merge comments, PR context, and worktree status."""
    worktree_path = Path("/tmp/wt-issue-19")
    worktree_path.mkdir()
    try:
        from backend.core.shared.models.agent_runner import WorktreeConfig

        config = AppConfig(
            worktree=WorktreeConfig(
                path_command=f"echo {worktree_path}",
            )
        )
        client = FakeGitHubClient()
        client._issue_comments[19] = [
            _marker(phase="claimed", cycle=1, pr_branch="issue-19"),
            _marker(phase="implementation_complete", cycle=2, pr_branch="issue-19"),
            _marker(
                phase="pre_pr_review",
                cycle=3,
                pr_branch="issue-19",
                checks_state="SUCCESS",
            ),
            _marker(phase="draft_pr_created", cycle=4, pr_branch="issue-19"),
            _marker(phase="post_pr_supervisor", cycle=5, pr_branch="issue-19"),
            _marker(
                phase="post_pr_rework_requested",
                cycle=6,
                pr_branch="issue-19",
                action="rebase_pr_branch",
            ),
        ]
        client._pr_contexts["issue-19"] = PullRequestContext(
            pr_url="https://github.com/example/repo/pull/20",
            branch="issue-19",
            head_sha="abc123",
            base_sha="def456",
            mergeable=False,
        )

        runner = FakeProcessRunner(
            responses={
                ("echo", str(worktree_path)): CommandResult(
                    command=("echo", str(worktree_path)),
                    return_code=0,
                    stdout=f"{worktree_path}\n",
                    stderr="",
                ),
                ("git", "branch", "--show-current"): CommandResult(
                    command=("git", "branch", "--show-current"),
                    return_code=0,
                    stdout="issue-19\n",
                    stderr="",
                ),
                ("git", "rev-parse", "HEAD"): CommandResult(
                    command=("git", "rev-parse", "HEAD"),
                    return_code=0,
                    stdout="abc123\n",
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
        issue = _make_issue(19, labels=("agent/automated-review-passed", "source/prd"))
        snapshot = build_issue_snapshot(
            issue=issue,
            config=config,
            github_client=client,
            process_runner=runner,
            repo_path=Path("/tmp/does-not-matter"),
        )
    finally:
        worktree_path.rmdir()

    assert [entry.phase for entry in snapshot.timeline] == [
        "claimed",
        "implementation_complete",
        "pre_pr_review",
        "draft_pr_created",
        "post_pr_supervisor",
        "post_pr_rework_requested",
    ]
    assert snapshot.pr is not None
    assert snapshot.pr["number"] == 20
    assert snapshot.pr["mergeable"] is False
    assert snapshot.worktree.exists is True
    assert snapshot.worktree.branch == "issue-19"
    assert snapshot.worktree.is_clean is True
    types = {a.type for a in snapshot.anomalies}
    assert "pr_dirty_in_review" in types
    assert "event_label_mismatch" in types
    assert "kc labels sync" in snapshot.suggested_cli_commands
    assert "kc daemon status" in snapshot.suggested_cli_commands


def test_build_issue_snapshot_falls_back_to_merged_pr() -> None:
    """开放 Issue 的 PR 已合并时，监控仍保留 PR 身份与链接。"""
    from backend.core.shared.models.agent_runner import WorktreeConfig

    missing_worktree = "/missing/issue-122"
    config = AppConfig(worktree=WorktreeConfig(path_command=f"echo {missing_worktree}"))
    client = FakeGitHubClient()
    client._issue_comments[122] = [
        _marker(
            phase="post_pr_supervisor",
            pr_branch="issue-122",
            action="approve_for_human_review",
        )
    ]
    merged_pr_url = "https://github.com/example/repo/pull/123"
    client._merged_prs["issue-122"] = merged_pr_url
    client._pr_contexts["merged-fixture"] = PullRequestContext(
        pr_url=merged_pr_url,
        branch="issue-122",
        head_sha="abc123",
        base_sha="def456",
        mergeable=None,
        number=123,
        is_draft=False,
    )
    runner = FakeProcessRunner(
        responses={
            ("echo", missing_worktree): CommandResult(
                command=("echo", missing_worktree),
                return_code=0,
                stdout=f"{missing_worktree}\n",
                stderr="",
            ),
        }
    )

    snapshot = build_issue_snapshot(
        issue=_make_issue(122, labels=("agent/automated-review-passed",)),
        config=config,
        github_client=client,
        process_runner=runner,
        repo_path=Path("/tmp/does-not-matter"),
    )

    assert snapshot.pr is not None
    assert snapshot.pr["number"] == 123
    assert snapshot.pr["url"] == merged_pr_url
    assert snapshot.pr["head_sha"] == "abc123"
    called_methods = [call["method"] for call in client.calls]
    assert "find_merged_pr_by_head" in called_methods
    assert "get_pull_request_context_by_number" in called_methods


# ─────────────────────────────────────────────────────────────────────────────
# Scenario: build_repository_overview aggregates anomaly counts
# ─────────────────────────────────────────────────────────────────────────────


def test_build_repository_overview_aggregates_anomaly_counts(
    tmp_path: Path,
) -> None:
    """Anomaly counts must roll up by severity across Issues."""
    from backend.core.shared.models.agent_runner import WorktreeConfig

    dirty_worktree = tmp_path / "issue-32"
    dirty_worktree.mkdir()
    (dirty_worktree / "M").write_text("foo", encoding="utf-8")
    try:
        config = AppConfig(
            worktree=WorktreeConfig(
                path_command=f"echo {dirty_worktree}",
            )
        )
        client = FakeGitHubClient()
        test_issues = [
            _make_issue(30, labels=("agent/failed",)),
            _make_issue(31, labels=("agent/automated-review-passed",)),
            _make_issue(32, labels=("agent/supervising",)),
            _make_issue(33, labels=("agent/running",)),
        ]
        # Patch the FakeGitHubClient to surface our prebuilt issues for any label.
        client.list_ready_issues = lambda ready_label, limit: list(test_issues)  # type: ignore[method-assign]
        client._pr_contexts["issue-30"] = PullRequestContext(
            pr_url="https://example/30",
            branch="issue-30",
            head_sha="x",
            base_sha="y",
            mergeable=True,
        )
        client._pr_contexts["issue-31"] = PullRequestContext(
            pr_url="https://example/31",
            branch="issue-31",
            head_sha="x",
            base_sha="y",
            mergeable=False,
        )
        client._pr_contexts["issue-32"] = PullRequestContext(
            pr_url="https://example/32",
            branch="issue-32",
            head_sha="x",
            base_sha="y",
            mergeable=True,
        )
        # 30 has draft_pr_created marker implying supervising.
        client._issue_comments[30] = [
            _marker(phase="draft_pr_created", cycle=1, pr_branch="issue-30")
        ]
        # 31 / 32 carry a non-marker comment with the PR branch so the
        # snapshot resolution can locate the PR context without setting
        # a latest kc:event marker (which would skew anomaly totals).
        client._issue_comments[31] = ["PR Branch: `issue-31`"]
        client._issue_comments[32] = ["PR Branch: `issue-32`"]

        runner = FakeProcessRunner(
            responses={
                ("echo", str(dirty_worktree)): CommandResult(
                    command=("echo", str(dirty_worktree)),
                    return_code=0,
                    stdout=f"{dirty_worktree}\n",
                    stderr="",
                ),
                ("git", "branch", "--show-current"): CommandResult(
                    command=("git", "branch", "--show-current"),
                    return_code=0,
                    stdout="issue-32\n",
                    stderr="",
                ),
                ("git", "rev-parse", "HEAD"): CommandResult(
                    command=("git", "rev-parse", "HEAD"),
                    return_code=0,
                    stdout="abc\n",
                    stderr="",
                ),
                ("git", "status", "--porcelain"): CommandResult(
                    command=("git", "status", "--porcelain"),
                    return_code=0,
                    stdout=" M tasks/pending/foo.md\n",
                    stderr="",
                ),
            }
        )
        overview = build_repository_overview(
            repo_id="zata/keda-test",
            display_name="Keda Test",
            enabled=True,
            config=config,
            github_client=client,
            process_runner=runner,
            repo_path=tmp_path,
        )
    finally:
        (dirty_worktree / "M").unlink()
        dirty_worktree.rmdir()

    assert overview.anomaly_count == 3
    assert overview.anomaly_summary == {"warning": 2, "error": 1}
    flagged = {issue.number for issue in overview.issues if issue.has_anomaly}
    assert flagged == {30, 31, 32}


def test_build_repository_overview_tracks_closed_issue_state(tmp_path: Path) -> None:
    """运行账本里的已关闭 Issue 进入 tracked_issues，且不污染队列与异常统计。"""
    config = AppConfig()
    client = FakeGitHubClient()
    client._issue_states[42] = "CLOSED"
    client.set_issue_labels(42, ("agent/failed",))

    overview = build_repository_overview(
        repo_id="zata/keda-test",
        display_name="Keda Test",
        enabled=True,
        config=config,
        github_client=client,
        process_runner=FakeProcessRunner(),
        repo_path=tmp_path,
        tracked_issue_numbers=[42],
    )

    assert overview.issues == ()
    assert [snapshot.number for snapshot in overview.tracked_issues] == [42]
    tracked = overview.tracked_issues[0]
    assert tracked.state == "CLOSED"
    assert tracked.anomaly_types == ()
    assert overview.anomaly_count == 0


def test_tracked_issue_read_failure_does_not_block_repository_snapshot(
    tmp_path: Path,
) -> None:
    """补扫单条历史 Issue 失败只丢该行，不能把整仓快照判为不完整。"""
    config = AppConfig()
    client = FakeGitHubClient()
    client.close_issue(42)
    client.set_issue_labels(42, ("agent/failed",))

    class _GoneIssueClient(FakeGitHubClient):
        """模拟已删除 Issue 的永久 404。"""

        def get_issue(self, issue_number: int) -> IssueSummary:
            if issue_number == 141:
                raise RuntimeError("Failed to fetch Issue #141: gh: Not Found (HTTP 404)")
            return super().get_issue(issue_number)

    overview = build_repository_overview(
        repo_id="zata/keda-test",
        display_name="Keda Test",
        enabled=True,
        config=config,
        github_client=_GoneIssueClient(),
        process_runner=FakeProcessRunner(),
        repo_path=tmp_path,
        tracked_issue_numbers=[141, 42],
    )

    assert overview.sync_error is None
    assert [snapshot.number for snapshot in overview.tracked_issues] == [42]


# ─────────────────────────────────────────────────────────────────────────────
# Scenario: build_overview iterates over configured repositories
# ─────────────────────────────────────────────────────────────────────────────


def test_build_overview_returns_repositories_collection(
    tmp_path: Path,
) -> None:
    """build_overview must produce a MonitoringResult for each repository context."""
    config = AppConfig()
    client = FakeGitHubClient()
    client._ready_issues = [_make_issue(11, labels=("agent/supervising",))]

    class _Repo:
        def __init__(self) -> None:
            self.repo_id = "r1"
            self.display_name = "Repo One"
            self.repo_path = tmp_path
            self.config = config

    overview = build_overview(
        repositories=[_Repo()],
        github_client_factory=lambda _path: client,
        process_runner=FakeProcessRunner(),
    )
    assert len(overview.repositories) == 1
    assert overview.repositories[0].repo_id == "r1"


# ─────────────────────────────────────────────────────────────────────────────
# Scenario: _serialize_monitoring round-trips dataclasses
# ─────────────────────────────────────────────────────────────────────────────


def test_serialize_monitoring_converts_nested_dataclasses() -> None:
    """JSON serializer must descend into nested dataclasses and tuples."""
    snapshot = _make_issue(7, labels=("agent/supervising",))
    payload = {
        "issue": snapshot,
        "timeline": (
            EventTimelineEntry(
                phase="claimed",
                cycle=1,
                comment_index=0,
                raw_marker="<!-- kc:event ... -->",
            ),
        ),
        "anomaly": Anomaly(
            type="label_pr_mismatch",
            severity="warning",
            message="boom",
            suggested_cli=("iar labels sync",),
        ),
    }
    result = _serialize_monitoring(payload)
    assert isinstance(result, dict)
    assert result["issue"]["number"] == 7
    assert result["timeline"][0]["phase"] == "claimed"
    assert result["anomaly"]["suggested_cli"] == ["iar labels sync"]


# ─────────────────────────────────────────────────────────────────────────────
# Scenario: API endpoints delegate to the use case
# ─────────────────────────────────────────────────────────────────────────────


def test_api_overview_returns_serialized_payload(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The /overview endpoint must surface a structured monitoring payload."""
    from backend.api.routes import agent_runner as agent_runner_routes

    # The module warms a background cache on import; clear it so this test
    # actually exercises the patched _build_overview_response.
    agent_runner_routes._OVERVIEW_CACHE.clear()

    captured: dict[str, Any] = {}

    def _fake_build_overview_response(repo_ids: list[str] | None = None) -> dict:
        captured["called"] = True
        captured["repo_ids"] = repo_ids
        return {
            "repositories": [
                {
                    "repo_id": "zata/keda-test",
                    "display_name": "Keda Test",
                    "enabled": True,
                    "base_branch": "main",
                    "remote": "origin",
                    "health": {
                        "gh_available": True,
                        "repo_path_exists": True,
                        "publish_remote_exists": True,
                    },
                    "queue_counts": {
                        "ready": 1,
                        "running": 0,
                        "supervising": 0,
                        "review": 0,
                        "failed": 0,
                        "blocked": 0,
                    },
                    "labels": {
                        "ready": "agent/ready",
                        "running": "agent/running",
                        "supervising": "agent/supervising",
                        "review": "agent/automated-review-passed",
                        "failed": "agent/failed",
                        "blocked": "agent/blocked",
                    },
                    "issues": [],
                    "anomaly_count": 0,
                    "anomaly_summary": {"warning": 0, "error": 0},
                    "scanned_at": "2026-05-24T00:00:00+00:00",
                }
            ],
            "scanned_at": "2026-05-24T00:00:00+00:00",
        }

    monkeypatch.setattr(
        "backend.api.routes.agent_runner._build_overview_response",
        _fake_build_overview_response,
    )
    from backend.api.app import app

    client = TestClient(app)
    response = client.get("/api/v1/agent-runner/overview")
    assert response.status_code == 200
    body = response.json()
    assert captured.get("called") is True
    # No repo_ids filter on the request -> builder invoked with None.
    assert captured.get("repo_ids") is None
    assert body["repositories"][0]["repo_id"] == "zata/keda-test"


def test_api_overview_serializes_real_monitoring_payload(monkeypatch: pytest.MonkeyPatch) -> None:
    """真实 overview 路由把监控结果中的元组序列化为 JSON 数组。"""
    from backend.api.app import app
    from backend.api.response_cache import TTLResponseCache
    from backend.api.routes import agent_runner as agent_runner_routes

    overview = MonitoringResult(
        repositories=(
            RepositoryMonitoringOverview(
                repo_id="repo-a",
                display_name="Repo A",
                enabled=True,
                base_branch="main",
                remote="origin",
                health={},
                queue_counts={},
                labels={},
                issues=(),
                anomaly_count=0,
                anomaly_summary={},
            ),
        ),
        scanned_at="2026-12-07T00:00:00+00:00",
    )
    monkeypatch.setattr(agent_runner_routes, "_OVERVIEW_CACHE", TTLResponseCache(ttl_seconds=30))
    monkeypatch.setattr(agent_runner_routes, "load_fresh_agent_runner_settings", lambda: object())
    monkeypatch.setattr(
        agent_runner_routes,
        "resolve_repository_targets_with_diagnostics",
        lambda _settings: ([], []),
    )
    monkeypatch.setattr(agent_runner_routes, "_get_monitoring_dependencies", lambda: (None, None))
    monkeypatch.setattr(agent_runner_routes, "build_overview", lambda **_kwargs: overview)

    response = TestClient(app).get("/api/v1/agent-runner/overview")

    assert response.status_code == 200
    assert response.json()["repositories"][0]["repo_id"] == "repo-a"
    assert response.json()["repositories"][0]["issues"] == []
    assert response.json()["unreachable_repositories"] == []


def test_api_issue_detail_returns_404_when_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Unknown Issue numbers must return 404, not crash."""

    def _fake_build_issue_detail_response(issue_number: int, repo_id: str | None = None) -> dict:
        from fastapi import HTTPException

        raise HTTPException(
            status_code=404,
            detail=f"Issue #{issue_number} not found in monitored repositories.",
        )

    monkeypatch.setattr(
        "backend.api.routes.agent_runner._build_issue_detail_response",
        _fake_build_issue_detail_response,
    )
    from backend.api.app import app

    client = TestClient(app)
    response = client.get("/api/v1/agent-runner/issues/999999")
    assert response.status_code == 404


def test_api_issue_detail_scopes_lookup_to_repo_id(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """撞号 Issue 必须按 ``repo_id`` 取值，不能答成「第一个带该编号的仓库」的快照。

    面板的标签读写与动作端点都以点击的仓库为准；详情若不限定仓库，就会显示另一个
    仓库的 PR / worktree / 异常，把操作员引到错误的仓库上。
    """
    import backend.api.routes.agent_runner as agent_runner_routes
    from backend.api.app import app
    from backend.core.shared.models.agent_runner import RepositoryRunContext

    contexts = {
        repo_id: RepositoryRunContext(
            repo_id=repo_id,
            display_name=repo_id,
            repo_path=tmp_path / repo_id,
            config=AppConfig(),
        )
        for repo_id in ("repo-a", "repo-b")
    }
    clients: dict[str, _CollidingIssueClient] = {
        "repo-a": _CollidingIssueClient("from repo-a"),
        "repo-b": _CollidingIssueClient("from repo-b"),
    }

    def _factory_name(repo_path: Path) -> str:
        """把 repo_path 反查成 repo_id，供逐仓库断言「谁被查询过」。"""
        return next(repo_id for repo_id, ctx in contexts.items() if ctx.repo_path == repo_path)

    agent_runner_routes._OVERVIEW_CACHE.clear()
    monkeypatch.setattr(agent_runner_routes, "load_fresh_agent_runner_settings", lambda: object())
    monkeypatch.setattr(
        agent_runner_routes,
        "resolve_repository_targets_with_diagnostics",
        lambda settings: (list(contexts.values()), []),
    )
    monkeypatch.setattr(
        agent_runner_routes,
        "_get_monitoring_dependencies",
        lambda: (lambda repo_path: clients[_factory_name(repo_path)], FakeProcessRunner()),
    )
    snapshot_titles: list[str] = []

    def _fake_build_issue_snapshot(**kwargs: Any) -> _MarkerSnapshot:
        issue: IssueSummary = kwargs["issue"]
        snapshot_titles.append(issue.title)
        return _MarkerSnapshot(number=issue.number, title=issue.title)

    monkeypatch.setattr(agent_runner_routes, "build_issue_snapshot", _fake_build_issue_snapshot)

    http = TestClient(app)
    scoped = http.get("/api/v1/agent-runner/issues/7?repo_id=repo-b")
    assert scoped.status_code == 200, scoped.text
    assert scoped.json()["title"] == "from repo-b"
    # 限定仓库后只查询该仓库：撞号仓库连列 Issue 的机会都没有。
    assert clients["repo-b"].queried is True
    assert clients["repo-a"].queried is False

    clients["repo-a"].queried = clients["repo-b"].queried = False
    unscoped = http.get("/api/v1/agent-runner/issues/7")
    assert unscoped.status_code == 200, unscoped.text
    # 不带 repo_id 保留既有的跨仓库查找（CLI 与其它消费方零变化）。
    assert unscoped.json()["title"] == "from repo-a"
    assert clients["repo-a"].queried is True

    clients["repo-a"].queried = clients["repo-b"].queried = False
    unknown_repo = http.get("/api/v1/agent-runner/issues/7?repo_id=repo-ghost")
    assert unknown_repo.status_code == 404
    assert "repo-ghost" in unknown_repo.json()["detail"]
    assert clients["repo-a"].queried is False
    assert clients["repo-b"].queried is False
    assert snapshot_titles == ["from repo-b", "from repo-a"]


def test_api_issue_detail_rejects_invalid_number() -> None:
    """Non-positive issue numbers must be rejected with 400."""
    from backend.api.app import app

    client = TestClient(app)
    response = client.get("/api/v1/agent-runner/issues/0")
    assert response.status_code == 400


def test_latest_blocked_reason_supersedes_old_worktree_failure() -> None:
    """更新的阻塞原因覆盖旧分支错误，且不会把恢复命令当成摘要。"""
    old_failure = "## Agent Runner Failed\n\n```text\nexpected issue-150\n```"
    blocked_comment = (
        "## Agent Runner Blocked\n\n- Block type: `pre_pr_review_repair`\n"
        "- Reason: 真实入口验证未完成。\n需要隔离沙箱和独立 verifier。\n"
        "- Next action: Resolve blockers.\n\n```bash\nkc blocked-continue --issue 150\n```"
    )
    assert parse_latest_failure_summary([old_failure, blocked_comment]) == (
        "真实入口验证未完成。\n需要隔离沙箱和独立 verifier。"
    )
    assert parse_latest_failure_summary([blocked_comment, old_failure]) == (
        "Agent Runner Failed: expected issue-150"
    )


def test_monitor_retains_declared_dependencies() -> None:
    """监控快照与轻量历史快照都保留 Issue 声明的上游编号。"""
    from dataclasses import replace

    from backend.core.use_cases.agent_runner_monitor import _minimal_issue_snapshot

    dependency_issue = replace(
        _make_issue(199, labels=("agent/waiting",)),
        body='<!-- kc:depends-on #198 mode="stack" -->',
    )
    snapshot = _minimal_issue_snapshot(dependency_issue, config=AppConfig())
    assert snapshot.dependency_issues == (198,)
    assert snapshot.dependency_sequence == "stack"


@pytest.mark.parametrize(
    "scenario",
    [
        {
            "primary_label": "agent/automated-review-passed",
            "has_pr": True,
            "pr_dirty": True,
            "worktree_dirty": False,
            "event_label_mismatch": False,
        },
        {
            "primary_label": "agent/blocked",
            "has_pr": True,
            "pr_dirty": False,
            "worktree_dirty": True,
            "event_label_mismatch": True,
        },
        {
            "primary_label": "agent/ready",
            "has_pr": False,
            "pr_dirty": False,
            "worktree_dirty": True,
            "event_label_mismatch": False,
        },
        {
            "primary_label": "agent/failed",
            "has_pr": False,
            "pr_dirty": False,
            "worktree_dirty": True,
            "event_label_mismatch": False,
        },
        {
            "primary_label": "agent/supervising",
            "has_pr": True,
            "pr_dirty": False,
            "worktree_dirty": False,
            "event_label_mismatch": False,
        },
    ],
)
def test_suggested_cli_commands_resolve_to_registered_commands(
    scenario: dict[str, Any],
) -> None:
    """建议命令必须能在真实 CLI 命令树里解析到，避免把已下线入口推给用户。"""
    from backend.api.cli_schema import build_command_schema
    from backend.api.cli_typer_app import app as cli_app
    from backend.core.use_cases.agent_runner_monitor import _derive_suggested_cli

    registered_paths = {
        tuple(command["path"]) for command in build_command_schema(cli_app)["commands"]
    }
    for command in _derive_suggested_cli(issue_number=42, **scenario):
        tokens = command.split()[1:]
        assert tokens and tokens[0] != "kc", f"建议命令缺少 kc 前缀：{command}"
        matched = (tokens[0],) in registered_paths or (
            len(tokens) > 1
            and not tokens[1].startswith("-")
            and (tokens[0], tokens[1]) in registered_paths
        )
        assert matched, f"{command} 不是已注册的 kc 命令"


def test_build_issue_snapshot_falls_back_to_scoped_pr_and_worktree(tmp_path: Path) -> None:
    """首轮创建 Draft PR 后在发评论前失败时，监控仍应按 scoped 分支查到 PR 和真实 worktree。"""
    from unittest.mock import MagicMock

    from backend.core.shared.models.agent_runner import (
        AppConfig,
        CommandResult,
        IssueSummary,
        PullRequestContext,
        WorktreeConfig,
    )
    from backend.core.use_cases.agent_runner_monitor import build_issue_snapshot

    scoped_branch = "kc/acme/demo-app/issue-229"
    worktree_dir = tmp_path / ".kc-worktrees" / scoped_branch
    worktree_dir.mkdir(parents=True)

    issue = IssueSummary(
        number=229,
        title="feat(admin): batch MCP grants",
        url="https://github.com/acme/demo-app/issues/229",
        body="",
        labels=("agent/ready",),
    )
    pr_context = PullRequestContext(
        pr_url="https://github.com/acme/demo-app/pull/231",
        branch=scoped_branch,
        head_sha="c8bd9b29",
        base_sha="c65119d8",
        mergeable=True,
        number=231,
        is_draft=True,
    )

    github_client = MagicMock()
    github_client.list_issue_comments.return_value = ["## Agent Runner Claimed\n"]
    github_client.get_pull_request_context.side_effect = lambda branch, **_kwargs: (
        pr_context if branch == scoped_branch else None
    )

    seen_commands: list[list[str]] = []

    def _run_process(command: list[str], cwd: Path, check: bool = True) -> CommandResult:
        seen_commands.append(list(command))
        if command[:3] == ["kc", "worktree", "path"]:
            assert command == ["kc", "worktree", "path", "--branch", scoped_branch]
            return CommandResult(
                command=command, return_code=0, stdout=f"{worktree_dir}\n", stderr=""
            )
        if command == ["git", "branch", "--show-current"]:
            return CommandResult(
                command=command, return_code=0, stdout=f"{scoped_branch}\n", stderr=""
            )
        if command == ["git", "rev-parse", "HEAD"]:
            return CommandResult(command=command, return_code=0, stdout="c8bd9b29\n", stderr="")
        if command == ["git", "status", "--porcelain"]:
            return CommandResult(command=command, return_code=0, stdout="", stderr="")
        raise AssertionError(f"Unexpected command: {command}")

    process_runner = MagicMock()
    process_runner.run.side_effect = _run_process
    config = AppConfig(
        worktree=WorktreeConfig(path_command="kc worktree path --branch issue-{issue_number}")
    )

    snapshot = build_issue_snapshot(
        issue=issue,
        config=config,
        github_client=github_client,
        process_runner=process_runner,
        repo_path=tmp_path,
    )

    assert snapshot.pr is not None
    assert snapshot.pr["number"] == 231
    assert snapshot.pr["branch"] == scoped_branch
    assert snapshot.worktree.exists is True
    assert snapshot.worktree.path == str(worktree_dir)
    assert snapshot.worktree.branch == scoped_branch

    # 负控：0 评论的新 Issue 不触发回退 PR 查询，避免额外 GitHub API 开销。
    fresh_github = MagicMock()
    fresh_github.list_issue_comments.return_value = []
    fresh_snapshot = build_issue_snapshot(
        issue=issue,
        config=config,
        github_client=fresh_github,
        process_runner=process_runner,
        repo_path=tmp_path,
    )
    assert fresh_snapshot.pr is None
    fresh_github.get_pull_request_context.assert_not_called()


def test_failure_count_uses_exception_and_stops_at_new_claim():
    from backend.core.use_cases.agent_runner_events import parse_latest_failure_summary

    failure = "## Agent Runner Failed\n```text\nFailed after 6 attempts.\n```\n```text\nE   ValueError: Example 启动配置认证未配置。\nerror: recipe failed\n```"
    assert "认证未配置" in parse_latest_failure_summary([failure])
    assert parse_latest_failure_summary([failure, "## Agent Runner Claimed"]) is None
    stale = '## Stale Attempt Reconciled\n<!-- kc:reconcile hash="afe75f30816e47a8" seq="12" -->\n| Disposition | mark-failed |\nThe remote claim lease expired and the recovery budget is exhausted.'
    assert "租约过期" in parse_latest_failure_summary([failure, stale])
    assert parse_latest_failure_summary([failure, stale.replace("mark-failed", "requeue")]) is None
