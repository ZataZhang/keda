"""Tests for review_once post-PR review polling."""

from __future__ import annotations

from tests.support.agent_runner import confirm_legacy_workspace

import logging
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from backend.infrastructure import github_client as github_client_module
from backend.core.shared.models.agent_runner import (
    AppConfig,
    AutopilotConfig,
    CommandResult,
    IssueSummary,
    PostPrSupervisorConfig,
    PullRequestContext,
    SupervisorActionResult,
)
from backend.core.use_cases.agent_runner_events import (
    format_event_marker,
    parse_latest_pending_rework_marker,
)
from backend.core.use_cases.agent_runner_workflow import workflow_state_labels
from backend.core.use_cases.pr_supervisor import build_supervisor_result_comment
from backend.core.use_cases.review_once import (
    _process_review_candidate,
    review_once,
)
from tests.conftest import FakeGitHubClient, FakeProcessRunner
from tests.support.agent_runner import default_worktree_path_response


def test_review_once_skips_owned_issue_and_rechecks_stale_candidates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """发布线程持锁时值守不启动；释放后也不使用过期的待监督标签。"""
    monkeypatch.setattr(github_client_module, "state_home", lambda: tmp_path)
    monkeypatch.setattr(
        github_client_module.GitHubCliClient, "_get_owner_repo", lambda self: "Example/Repo"
    )
    publisher = github_client_module.GitHubCliClient(tmp_path / "publisher")
    poller = github_client_module.GitHubCliClient(tmp_path / "poller")
    client = FakeGitHubClient()
    config = AppConfig(autopilot=AutopilotConfig(enabled=False))
    candidate = IssueSummary(
        number=1, title="Issue", url="u", body="", labels=(config.labels.supervising,)
    )
    client.list_review_candidate_issues = lambda labels, limit: [candidate]
    client.issue_supervision_lock = poller.issue_supervision_lock
    client.set_issue_labels(candidate.number, candidate.labels)

    def _poll() -> int:
        return review_once(
            repo_path=tmp_path,
            config=config,
            dry_run=False,
            agent="auto",
            max_issues=1,
            github_client=client,
            process_runner=FakeProcessRunner(),
        )

    with patch("backend.core.use_cases.review_once._process_review_candidate") as review_candidate:
        with ThreadPoolExecutor(max_workers=1) as executor:
            with publisher.issue_supervision_lock(candidate.number) as owns_supervision:
                assert owns_supervision
                assert executor.submit(_poll).result(timeout=5) == 0
                assert not any(call["method"] == "get_issue" for call in client.calls)
                review_candidate.assert_not_called()
        client.set_issue_labels(candidate.number, (config.labels.failed,))
        assert _poll() == 0
        review_candidate.assert_not_called()
        assert not any(call["method"] == "edit_issue_labels" for call in client.calls)


def _marker_comment(
    *,
    head_sha: str = "abc123",
    base_sha: str = "def456",
    action: str | None = None,
    checks_state: str = "PENDING",
    mergeable: bool = True,
    issue_comments_count: int = 1,
    pr_comments_count: int = 0,
) -> str:
    action_part = f"action={action} " if action else ""
    return (
        "<!-- kc:event version=1 phase=post_pr_supervisor cycle=1 "
        f"head={head_sha} base={base_sha} pr_branch=issue-1 "
        f"{action_part}"
        f"checks_state={checks_state} mergeable={'true' if mergeable else 'false'} "
        f"issue_comments_count={issue_comments_count} pr_comments_count={pr_comments_count} -->"
    )


def _make_pr_context(**kwargs: object) -> PullRequestContext:
    defaults: dict[str, object] = {
        "pr_url": "https://github.com/example/repo/pull/1",
        "branch": "issue-1",
        "head_sha": "abc123",
        "base_sha": "def456",
        "checks_state": "PENDING",
        "mergeable": True,
    }
    defaults.update(kwargs)
    return PullRequestContext(**defaults)  # type: ignore[arg-type]


def _supervisor_approve() -> MagicMock:
    """Return a mock supervisor action result for approve."""
    mock = MagicMock()
    mock.action = "approve_for_human_review"
    mock.summary = "LGTM"
    mock.findings_counts = {}
    mock.verification_status = ""
    mock.head_sha = None
    return mock


def test_review_once_detects_checks_state_change_and_triggers_supervisor() -> None:
    """checks_state change should trigger supervisor cycle."""
    issue = IssueSummary(
        number=1,
        title="T",
        url="U",
        body="B",
        labels=("agent/supervising",),
    )
    client = FakeGitHubClient()
    client._remote_base_sha = "def456"
    client._issue_labels[issue.number] = issue.labels
    client._issue_comments[1] = [
        _marker_comment(checks_state="PENDING", issue_comments_count=1, pr_comments_count=0)
    ]
    client._pr_contexts["issue-1"] = _make_pr_context(checks_state="FAILURE")

    with (
        patch(
            "backend.core.use_cases.review_once.create_or_reuse_worktree",
            return_value=Path("."),
        ),
        patch(
            "backend.core.use_cases.review_once.resolve_supervisor_agent",
            return_value="codex",
        ),
        patch(
            "backend.core.use_cases.review_once.run_post_pr_supervisor_cycle",
            return_value=_supervisor_approve(),
        ) as mock_cycle,
    ):
        _process_review_candidate(
            issue=issue,
            repo_path=Path("."),
            config=AppConfig(autopilot=AutopilotConfig(enabled=False)),
            agent="auto",
            github_client=client,
            process_runner=FakeProcessRunner(),
        )

    assert mock_cycle.called is True
    label_calls = [c for c in client.calls if c["method"] == "edit_issue_labels"]
    # Agent-led CI 决策契约：FAILURE 不再改写 approve，Issue 进入 review。
    assert len(label_calls) == 1
    assert label_calls[0]["add"] == [
        "agent/automated-review-passed",
        "human/awaiting-review",
    ]
    assert label_calls[0]["remove"] == ["agent/supervising"]


def test_review_once_detects_new_issue_comments_and_triggers_supervisor() -> None:
    """New issue comments should trigger supervisor cycle."""
    issue = IssueSummary(
        number=1,
        title="T",
        url="U",
        body="B",
        labels=("agent/supervising",),
    )
    client = FakeGitHubClient()
    client._remote_base_sha = "def456"
    client._issue_labels[issue.number] = issue.labels
    client._issue_comments[1] = [
        _marker_comment(issue_comments_count=1, pr_comments_count=0),
        "new comment",
    ]
    client._pr_contexts["issue-1"] = _make_pr_context()

    with (
        patch(
            "backend.core.use_cases.review_once.create_or_reuse_worktree",
            return_value=Path("."),
        ),
        patch(
            "backend.core.use_cases.review_once.resolve_supervisor_agent",
            return_value="codex",
        ),
        patch(
            "backend.core.use_cases.review_once.run_post_pr_supervisor_cycle",
            return_value=_supervisor_approve(),
        ) as mock_cycle,
    ):
        _process_review_candidate(
            issue=issue,
            repo_path=Path("."),
            config=AppConfig(),
            agent="auto",
            github_client=client,
            process_runner=FakeProcessRunner(),
        )

    assert mock_cycle.called is True


def test_review_once_detects_new_pr_comments_and_triggers_supervisor() -> None:
    """New PR comments should trigger supervisor cycle."""
    issue = IssueSummary(
        number=1,
        title="T",
        url="U",
        body="B",
        labels=("agent/supervising",),
    )
    client = FakeGitHubClient()
    client._remote_base_sha = "def456"
    client._issue_labels[issue.number] = issue.labels
    client._issue_comments[1] = [_marker_comment(issue_comments_count=1, pr_comments_count=1)]
    client._pr_contexts["issue-1"] = _make_pr_context()
    client._pr_comments[1] = ["new pr comment", "another"]

    with (
        patch(
            "backend.core.use_cases.review_once.create_or_reuse_worktree",
            return_value=Path("."),
        ),
        patch(
            "backend.core.use_cases.review_once.resolve_supervisor_agent",
            return_value="codex",
        ),
        patch(
            "backend.core.use_cases.review_once.run_post_pr_supervisor_cycle",
            return_value=_supervisor_approve(),
        ) as mock_cycle,
    ):
        _process_review_candidate(
            issue=issue,
            repo_path=Path("."),
            config=AppConfig(),
            agent="auto",
            github_client=client,
            process_runner=FakeProcessRunner(),
        )

    assert mock_cycle.called is True


def test_review_once_detects_mergeable_change_and_triggers_supervisor() -> None:
    """mergeable change should trigger supervisor cycle."""
    issue = IssueSummary(
        number=1,
        title="T",
        url="U",
        body="B",
        labels=("agent/supervising",),
    )
    client = FakeGitHubClient()
    client._remote_base_sha = "def456"
    client._issue_labels[issue.number] = issue.labels
    client._issue_comments[1] = [
        _marker_comment(mergeable=True, issue_comments_count=1, pr_comments_count=0)
    ]
    client._pr_contexts["issue-1"] = _make_pr_context(mergeable=False)

    with (
        patch(
            "backend.core.use_cases.review_once.create_or_reuse_worktree",
            return_value=Path("."),
        ),
        patch(
            "backend.core.use_cases.review_once.resolve_supervisor_agent",
            return_value="codex",
        ),
        patch(
            "backend.core.use_cases.review_once.run_post_pr_supervisor_cycle",
            return_value=_supervisor_approve(),
        ) as mock_cycle,
    ):
        _process_review_candidate(
            issue=issue,
            repo_path=Path("."),
            config=AppConfig(),
            agent="auto",
            github_client=client,
            process_runner=FakeProcessRunner(),
        )

    assert mock_cycle.called is True


def test_review_once_blocks_conflicting_pr_approval() -> None:
    """Conflicting PRs must not be moved into human review after approval."""
    issue = IssueSummary(
        number=1,
        title="T",
        url="U",
        body="B",
        labels=("agent/automated-review-passed",),
    )
    client = FakeGitHubClient()
    client._remote_base_sha = "def456"
    client._issue_labels[issue.number] = issue.labels
    client._issue_comments[1] = [
        _marker_comment(mergeable=True, issue_comments_count=1, pr_comments_count=0)
    ]
    client._pr_contexts["issue-1"] = _make_pr_context(mergeable=False)
    fake_runner = FakeProcessRunner(
        responses={
            ("git", "rev-parse", "HEAD"): CommandResult(
                command=("git", "rev-parse", "HEAD"),
                return_code=0,
                stdout="abc123\n",
                stderr="",
            )
        }
    )

    with (
        patch(
            "backend.core.use_cases.review_once.create_or_reuse_worktree",
            return_value=Path("."),
        ),
        patch(
            "backend.core.use_cases.review_once.resolve_supervisor_agent",
            return_value="codex",
        ),
        patch(
            "backend.core.use_cases.review_once.run_post_pr_supervisor_cycle",
            return_value=_supervisor_approve(),
        ),
        patch("backend.core.use_cases.review_once._process_running_rework") as process_rework,
    ):
        outcome = _process_review_candidate(
            issue=issue,
            repo_path=Path("."),
            config=AppConfig(),
            agent="auto",
            github_client=client,
            process_runner=fake_runner,
        )

    assert outcome == "processed_supervisor_rework"
    assert process_rework.call_args.kwargs["supervisor_owned"] is True
    label_calls = [c for c in client.calls if c["method"] == "edit_issue_labels"]
    assert not any("agent/running" in call["add"] for call in label_calls)
    assert any("agent/supervising" in call["add"] for call in label_calls)
    assert not any(call["add"] == ["agent/automated-review-passed"] for call in label_calls)
    comment_calls = [c for c in client.calls if c["method"] == "comment_issue"]
    assert "Action: rebase_pr_branch" in comment_calls[-1]["body"]
    assert "stays in `agent/supervising`" in comment_calls[-1]["body"]


def test_review_once_defers_when_full_open_pr_context_is_unavailable() -> None:
    """Open PR lookup without full context must not permit supervisor approval."""
    issue = IssueSummary(
        number=1,
        title="T",
        url="U",
        body="B",
        labels=("agent/automated-review-passed",),
    )
    client = FakeGitHubClient()
    client._issue_comments[1] = [
        format_event_marker(
            phase="draft_pr_created",
            cycle=1,
            head_sha="abc123",
            pr_branch="issue-1",
        )
    ]
    client._pr_contexts["issue-1"] = None
    client._open_prs["issue-1"] = "https://github.com/example/repo/pull/1"

    with patch(
        "backend.core.use_cases.review_once.run_post_pr_supervisor_cycle",
        return_value=_supervisor_approve(),
    ) as mock_cycle:
        outcome = _process_review_candidate(
            issue=issue,
            repo_path=Path("."),
            config=AppConfig(autopilot=AutopilotConfig(enabled=False)),
            agent="auto",
            github_client=client,
            process_runner=FakeProcessRunner(),
        )

    assert outcome == "deferred_pr_context_unavailable"
    assert mock_cycle.called is False
    assert not any(call["method"] == "edit_issue_labels" for call in client.calls)


def test_review_once_logs_supervisor_rebase_outcome(caplog) -> None:
    """Polling logs should distinguish completed supervisor rework from approval."""
    config = AppConfig()
    issue = IssueSummary(
        number=1,
        title="T",
        url="U",
        body="B",
        labels=(config.labels.review,),
    )
    client = FakeGitHubClient()
    client.list_review_candidate_issues = lambda labels, limit: [issue]
    client.set_issue_labels(issue.number, issue.labels)
    client._remote_base_sha = "def456"
    client._issue_comments[1] = [
        _marker_comment(mergeable=True, issue_comments_count=1, pr_comments_count=0)
    ]
    client._pr_contexts["issue-1"] = _make_pr_context(mergeable=False)
    fake_runner = FakeProcessRunner(
        responses={
            ("git", "rev-parse", "HEAD"): CommandResult(
                command=("git", "rev-parse", "HEAD"),
                return_code=0,
                stdout="abc123\n",
                stderr="",
            )
        }
    )

    with (
        patch(
            "backend.core.use_cases.review_once.create_or_reuse_worktree",
            return_value=Path("."),
        ),
        patch(
            "backend.core.use_cases.review_once.resolve_supervisor_agent",
            return_value="codex",
        ),
        patch(
            "backend.core.use_cases.review_once.run_post_pr_supervisor_cycle",
            return_value=_supervisor_approve(),
        ),
        patch("backend.core.use_cases.review_once._process_running_rework"),
        caplog.at_level(logging.INFO),
    ):
        exit_code = review_once(
            repo_path=Path("."),
            config=config,
            dry_run=False,
            agent="auto",
            max_issues=1,
            github_client=client,
            process_runner=fake_runner,
        )

    assert exit_code == 0
    assert "processed_supervisor_rework" in caplog.text
    assert "Reviewed Issue" not in caplog.text


def test_review_once_skips_when_no_context_change() -> None:
    """When context is unchanged, supervisor cycle should not run."""
    issue = IssueSummary(
        number=1,
        title="T",
        url="U",
        body="B",
        labels=("agent/supervising",),
    )
    client = FakeGitHubClient()
    client._remote_base_sha = "def456"
    client._issue_labels[issue.number] = issue.labels
    client._issue_comments[1] = [_marker_comment(issue_comments_count=1, pr_comments_count=1)]
    client._pr_contexts["issue-1"] = _make_pr_context()
    client._pr_comments[1] = ["one"]

    with (
        patch(
            "backend.core.use_cases.review_once.create_or_reuse_worktree",
            return_value=Path("."),
        ),
        patch(
            "backend.core.use_cases.review_once.resolve_supervisor_agent",
            return_value="codex",
        ),
        patch(
            "backend.core.use_cases.review_once.run_post_pr_supervisor_cycle",
            return_value=_supervisor_approve(),
        ) as mock_cycle,
    ):
        _process_review_candidate(
            issue=issue,
            repo_path=Path("."),
            config=AppConfig(),
            agent="auto",
            github_client=client,
            process_runner=FakeProcessRunner(),
        )

    assert mock_cycle.called is False
    label_calls = [c for c in client.calls if c["method"] == "edit_issue_labels"]
    assert len(label_calls) == 0


def test_review_once_skips_after_supervisor_writes_its_own_comment() -> None:
    """Supervisor result comments must not retrigger the next review pass."""
    issue = IssueSummary(
        number=1,
        title="T",
        url="U",
        body="B",
        labels=("agent/automated-review-passed",),
    )
    client = FakeGitHubClient()
    client._remote_base_sha = "def456"
    client._issue_labels[issue.number] = issue.labels
    client._issue_comments[1] = [
        "\n".join(
            [
                format_event_marker(
                    phase="draft_pr_created",
                    cycle=1,
                    head_sha="abc123",
                    pr_branch="issue-1",
                ),
                "",
                "## Agent Runner Draft PR Created",
                "",
                "- Branch: `issue-1`",
            ]
        ),
        build_supervisor_result_comment(
            action="approve_for_human_review",
            supervisor="codex",
            summary="LGTM",
            findings_counts={},
            verification_status="passed",
            head_sha="abc123",
            cycle=1,
            base_sha="def456",
            checks_state="PENDING",
            mergeable=True,
            issue_comments_count=2,
            pr_comments_count=1,
        ),
    ]
    client._pr_contexts["issue-1"] = _make_pr_context()
    client._pr_comments[1] = ["one"]

    with patch(
        "backend.core.use_cases.review_once.run_post_pr_supervisor_cycle",
        return_value=_supervisor_approve(),
    ) as mock_cycle:
        outcome = _process_review_candidate(
            issue=issue,
            repo_path=Path("."),
            config=AppConfig(),
            agent="auto",
            github_client=client,
            process_runner=FakeProcessRunner(),
        )

    assert outcome == "skipped_context_unchanged"
    assert mock_cycle.called is False
    label_calls = [c for c in client.calls if c["method"] == "edit_issue_labels"]
    assert len(label_calls) == 0


def test_review_once_reruns_supervisor_after_mark_failed_marker() -> None:
    """A mark_failed marker must not suppress re-supervision of the same context.

    mark_failed 没有产出有效评审结论（如 agent 基础设施崩溃重试耗尽）；
    人工把 label 拨回 supervising 即是明确的重试请求。
    """
    issue = IssueSummary(
        number=1,
        title="T",
        url="U",
        body="B",
        labels=("agent/supervising",),
    )
    client = FakeGitHubClient()
    client._remote_base_sha = "def456"
    client._issue_labels[issue.number] = issue.labels
    client._issue_comments[1] = [
        _marker_comment(action="mark_failed", issue_comments_count=1, pr_comments_count=0)
    ]
    # PR 上下文与 marker 完全一致：没有 mark_failed 放行的话本应被去重跳过
    client._pr_contexts["issue-1"] = _make_pr_context()

    with (
        patch(
            "backend.core.use_cases.review_once.create_or_reuse_worktree",
            return_value=Path("."),
        ),
        patch(
            "backend.core.use_cases.review_once.resolve_supervisor_agent",
            return_value="codex",
        ),
        patch(
            "backend.core.use_cases.review_once.run_post_pr_supervisor_cycle",
            return_value=_supervisor_approve(),
        ) as mock_cycle,
    ):
        outcome = _process_review_candidate(
            issue=issue,
            repo_path=Path("."),
            config=AppConfig(),
            agent="auto",
            github_client=client,
            process_runner=FakeProcessRunner(),
        )

    assert outcome != "skipped_context_unchanged"
    assert mock_cycle.called is True


def test_review_once_reconciles_stale_supervising_label_after_approve() -> None:
    """上下文未变且最新 action 已 approve 时，不重跑 agent 但修正滞留的 supervising 标签。"""
    issue = IssueSummary(
        number=1,
        title="T",
        url="U",
        body="B",
        labels=("agent/supervising",),
    )
    client = FakeGitHubClient()
    client._remote_base_sha = "def456"
    client._issue_labels[issue.number] = issue.labels
    client._issue_comments[1] = [
        _marker_comment(
            action="approve_for_human_review",
            issue_comments_count=1,
            pr_comments_count=0,
        )
    ]
    client._pr_contexts["issue-1"] = _make_pr_context()

    with patch(
        "backend.core.use_cases.review_once.run_post_pr_supervisor_cycle",
        return_value=_supervisor_approve(),
    ) as mock_cycle:
        outcome = _process_review_candidate(
            issue=issue,
            repo_path=Path("."),
            config=AppConfig(autopilot=AutopilotConfig(enabled=False)),
            agent="auto",
            github_client=client,
            process_runner=FakeProcessRunner(),
        )

    assert outcome == "skipped_context_unchanged_reconciled"
    assert mock_cycle.called is False
    label_calls = [call for call in client.calls if call["method"] == "edit_issue_labels"]
    assert len(label_calls) == 1
    assert label_calls[0]["add"] == [
        "agent/automated-review-passed",
        "human/awaiting-review",
    ]
    assert label_calls[0]["remove"] == ["agent/supervising"]


def test_review_once_moves_review_label_to_supervising_on_change() -> None:
    """Issue with review label should be moved to supervising before supervisor runs."""
    issue = IssueSummary(
        number=1,
        title="T",
        url="U",
        body="B",
        labels=("agent/automated-review-passed",),
    )
    client = FakeGitHubClient()
    client._remote_base_sha = "def456"
    client._issue_labels[issue.number] = issue.labels
    client._issue_comments[1] = [_marker_comment(issue_comments_count=1, pr_comments_count=0)]
    client._pr_contexts["issue-1"] = _make_pr_context(checks_state="FAILURE")

    with (
        patch(
            "backend.core.use_cases.review_once.create_or_reuse_worktree",
            return_value=Path("."),
        ),
        patch(
            "backend.core.use_cases.review_once.resolve_supervisor_agent",
            return_value="codex",
        ),
        patch(
            "backend.core.use_cases.review_once.run_post_pr_supervisor_cycle",
            return_value=_supervisor_approve(),
        ) as mock_cycle,
    ):
        _process_review_candidate(
            issue=issue,
            repo_path=Path("."),
            config=AppConfig(),
            agent="auto",
            github_client=client,
            process_runner=FakeProcessRunner(),
        )

    assert mock_cycle.called is True
    label_calls = [c for c in client.calls if c["method"] == "edit_issue_labels"]
    # First label call must be review -> supervising (before supervisor)
    assert label_calls[0]["add"] == ["agent/supervising"]
    assert label_calls[0]["remove"] == ["agent/automated-review-passed"]


def test_review_once_recovers_branch_from_draft_pr_comment(tmp_path: Path) -> None:
    """Review polling should use the original Draft PR branch comment."""
    confirm_legacy_workspace(tmp_path, tmp_path, 23)
    config = AppConfig()
    issue = IssueSummary(
        number=23,
        title="Feature",
        url="https://github.com/example/repo/issues/23",
        body="Do the work.",
        labels=(config.labels.review,),
    )
    fake_client = FakeGitHubClient()
    fake_client.list_review_candidate_issues = lambda labels, limit: [issue]
    fake_client._issue_labels[issue.number] = issue.labels
    fake_client._issue_comments[issue.number] = [
        "\n".join(
            [
                format_event_marker(
                    phase="draft_pr_created",
                    cycle=1,
                    head_sha="abc123",
                    pr_branch="issue-23",
                ),
                "",
                "## Agent Runner Draft PR Created",
                "",
                "- Branch: `issue-23`",
                "- Draft PR: https://github.com/example/repo/pull/23",
                "- Head SHA: `abc123`",
            ]
        ),
        "\n".join(
            [
                format_event_marker(
                    phase="post_pr_supervisor",
                    cycle=2,
                    head_sha="abc123",
                    base_sha="remote-base-sha",
                ),
                "",
                "## Agent Runner Post-PR Supervisor",
                "",
                "- Action: approve_for_human_review",
            ]
        ),
    ]
    fake_client._pr_contexts["issue-23"] = PullRequestContext(
        pr_url="https://github.com/example/repo/pull/23",
        branch="issue-23",
        head_sha="abc123",
        base_sha="remote-base-sha",
    )

    exit_code = review_once(
        repo_path=tmp_path,
        config=config,
        dry_run=False,
        agent="auto",
        max_issues=1,
        github_client=fake_client,
        process_runner=FakeProcessRunner(
            responses={
                **default_worktree_path_response(issue.number),
                ("git", "branch", "--show-current"): CommandResult(
                    ("git", "branch", "--show-current"), 0, "issue-23\n", ""
                ),
            }
        ),
    )

    assert exit_code == 0
    assert {
        "method": "get_pull_request_context",
        "branch": "issue-23",
    } in fake_client.calls
    assert not any(call["method"] == "find_open_pr_by_head" for call in fake_client.calls)


def test_review_once_consults_takeover_gate_with_the_registry_repo_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """接管闸门按调用方给的注册表 repo_id 查询，绝不拿目录名当键（FR-5）。

    控制行由 runner 用注册表 repo_id 登记；若 review_once 用 ``repo_path.name``
    去查，查不到行就等于"没有闸门"，一个正在被人工接管的 Issue 会重新进入监督
    流程与合并队列。调用方没给 repo_id 时传 ``None``，由闸门自己兜底并 fail closed。
    """
    from backend.core.use_cases import review_once as review_module

    config = AppConfig()
    issue = IssueSummary(
        number=23,
        title="Feature",
        url="https://github.com/example/repo/issues/23",
        body="Do the work.",
        labels=(config.labels.review,),
    )
    fake_client = FakeGitHubClient()
    fake_client.list_review_candidate_issues = lambda labels, limit: [issue]
    queried_repo_ids: list[str | None] = []
    fake_client.set_issue_labels(issue.number, issue.labels)

    def _record_gate(*, repo_id: str | None, issue_number: int) -> bool:
        queried_repo_ids.append(repo_id)
        return True

    monkeypatch.setattr(review_module, "autopilot_hold_blocks", _record_gate)

    review_module.review_once(
        repo_path=tmp_path,
        config=config,
        dry_run=False,
        agent="auto",
        max_issues=1,
        github_client=fake_client,
        process_runner=FakeProcessRunner(),
        repo_id="registry/repo-a",
    )
    assert queried_repo_ids == ["registry/repo-a"]

    queried_repo_ids.clear()
    review_module.review_once(
        repo_path=tmp_path,
        config=config,
        dry_run=False,
        agent="auto",
        max_issues=1,
        github_client=fake_client,
        process_runner=FakeProcessRunner(),
    )
    assert queried_repo_ids == [None]


def test_review_once_cleans_dirty_workflow_labels() -> None:
    """Transition helper must leave exactly one durable workflow label."""
    config = AppConfig()
    issue = IssueSummary(
        number=1,
        title="T",
        url="U",
        body="B",
        labels=(
            config.labels.review,
            config.labels.running,
            config.labels.failed,
            config.labels.agent_labels["codex"],
        ),
    )
    client = FakeGitHubClient()
    client._issue_labels[issue.number] = issue.labels
    client._remote_base_sha = "def456"
    client._issue_comments[1] = [_marker_comment(issue_comments_count=1, pr_comments_count=0)]
    client._pr_contexts["issue-1"] = _make_pr_context(checks_state="SUCCESS")
    client._pr_comments[1] = ["new pr comment"]

    with (
        patch(
            "backend.core.use_cases.review_once.create_or_reuse_worktree",
            return_value=Path("."),
        ),
        patch(
            "backend.core.use_cases.review_once.resolve_supervisor_agent",
            return_value="codex",
        ),
        patch(
            "backend.core.use_cases.review_once.run_post_pr_supervisor_cycle",
            return_value=_supervisor_approve(),
        ),
    ):
        _process_review_candidate(
            issue=issue,
            repo_path=Path("."),
            config=config,
            agent="auto",
            github_client=client,
            process_runner=FakeProcessRunner(),
        )

    final_labels = set(client._issue_labels[issue.number])
    workflow_labels = set(workflow_state_labels(config))
    assert final_labels.intersection(workflow_labels) == {config.labels.review}
    assert config.labels.agent_labels["codex"] in final_labels


def test_review_once_waits_for_pending_checks() -> None:
    """An agent-chosen wait must keep the Issue in supervising, not move to review."""
    config = AppConfig()
    issue = IssueSummary(
        number=1,
        title="T",
        url="U",
        body="B",
        labels=(config.labels.supervising,),
    )
    client = FakeGitHubClient()
    client._issue_labels[issue.number] = issue.labels
    client._remote_base_sha = "def456"
    client._issue_comments[1] = [
        _marker_comment(checks_state="PENDING", issue_comments_count=1, pr_comments_count=0)
    ]
    client._pr_contexts["issue-1"] = _make_pr_context(checks_state="PENDING")
    client._pr_comments[1] = ["new pr comment"]
    agent_wait = _supervisor_approve()
    agent_wait.action = "wait_for_checks"

    with (
        patch(
            "backend.core.use_cases.review_once.create_or_reuse_worktree",
            return_value=Path("."),
        ),
        patch(
            "backend.core.use_cases.review_once.resolve_supervisor_agent",
            return_value="codex",
        ),
        patch(
            "backend.core.use_cases.review_once.run_post_pr_supervisor_cycle",
            return_value=agent_wait,
        ),
    ):
        outcome = _process_review_candidate(
            issue=issue,
            repo_path=Path("."),
            config=config,
            agent="auto",
            github_client=client,
            process_runner=FakeProcessRunner(),
        )

    assert outcome == "waiting_for_checks"
    final_labels = set(client._issue_labels[issue.number])
    workflow_labels = set(workflow_state_labels(config))
    assert final_labels.intersection(workflow_labels) == {config.labels.supervising}


def test_review_once_keeps_agent_approval_under_pending_checks() -> None:
    """PENDING checks must not rewrite an agent approval into wait_for_checks.

    Agent-led CI 决策契约：PENDING 是观察事实而非动作指令，平台保留
    approve_for_human_review，既有更高层验收/合并门禁仍按原规则生效。
    """
    config = AppConfig()
    issue = IssueSummary(
        number=1,
        title="T",
        url="U",
        body="B",
        labels=(config.labels.supervising,),
    )
    client = FakeGitHubClient()
    client._issue_labels[issue.number] = issue.labels
    client._remote_base_sha = "def456"
    client._issue_comments[1] = [
        _marker_comment(checks_state="PENDING", issue_comments_count=1, pr_comments_count=0)
    ]
    client._pr_contexts["issue-1"] = _make_pr_context(checks_state="PENDING")
    client._pr_comments[1] = ["new pr comment"]

    with (
        patch(
            "backend.core.use_cases.review_once.create_or_reuse_worktree",
            return_value=Path("."),
        ),
        patch(
            "backend.core.use_cases.review_once.resolve_supervisor_agent",
            return_value="codex",
        ),
        patch(
            "backend.core.use_cases.review_once.run_post_pr_supervisor_cycle",
            return_value=_supervisor_approve(),
        ),
    ):
        outcome = _process_review_candidate(
            issue=issue,
            repo_path=Path("."),
            config=config,
            agent="auto",
            github_client=client,
            process_runner=FakeProcessRunner(),
        )

    assert outcome == "approved_for_human_review"
    final_labels = set(client._issue_labels[issue.number])
    workflow_labels = set(workflow_state_labels(config))
    assert final_labels.intersection(workflow_labels) == {config.labels.review}


def test_review_once_skips_running_issue_with_pending_rework() -> None:
    """Review must not overwrite a pending rework marker on a running Issue."""
    config = AppConfig()
    issue = IssueSummary(
        number=1,
        title="T",
        url="U",
        body="B",
        labels=(config.labels.running, config.labels.review),
    )
    client = FakeGitHubClient()
    client._issue_labels[issue.number] = issue.labels
    client._remote_base_sha = "def456"
    client._issue_comments[1] = [
        "\n".join(
            [
                format_event_marker(
                    phase="post_pr_rework_requested",
                    cycle=1,
                    head_sha="abc123",
                    pr_branch="issue-1",
                    action="repair_pr_branch",
                ),
                "",
                "## Agent Runner Post-PR Rework Requested",
            ]
        )
    ]
    client._pr_contexts["issue-1"] = _make_pr_context()

    with patch(
        "backend.core.use_cases.review_once.run_post_pr_supervisor_cycle",
        return_value=_supervisor_approve(),
    ) as mock_cycle:
        outcome = _process_review_candidate(
            issue=issue,
            repo_path=Path("."),
            config=config,
            agent="auto",
            github_client=client,
            process_runner=FakeProcessRunner(),
        )

    assert outcome == "skipped_pending_rework"
    assert mock_cycle.called is False
    assert not any(call["method"] == "edit_issue_labels" for call in client.calls)


def test_review_once_auto_stashes_dirty_worktree_and_approves() -> None:
    """Dirty worktree is auto-stashed before review supervisor and restored on approve."""
    issue = IssueSummary(
        number=1,
        title="T",
        url="U",
        body="B",
        labels=("agent/supervising",),
    )
    client = FakeGitHubClient()
    client._remote_base_sha = "def456"
    client._issue_labels[issue.number] = issue.labels
    client._issue_comments[1] = [
        _marker_comment(issue_comments_count=1, pr_comments_count=0),
        "another comment",
    ]
    client._pr_contexts["issue-1"] = _make_pr_context(checks_state="SUCCESS")

    class _StashThenApproveRunner(FakeProcessRunner):
        def __init__(self) -> None:
            super().__init__()
            self._status_calls = 0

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
        ):
            command_tuple = tuple(command)
            self.calls.append(list(command))
            if command_tuple == ("git", "status", "--porcelain"):
                self._status_calls += 1
                # Before stash: dirty; after stash (and after pop): clean
                stdout = " M file.py\n" if self._status_calls == 1 else ""
                return CommandResult(command_tuple, 0, stdout, "")
            if command_tuple == ("git", "stash", "pop"):
                return CommandResult(command_tuple, 0, "", "")
            return super().run(
                command,
                cwd=cwd,
                check=check,
                timeout=timeout,
                capture_output=capture_output,
            )

    fake_runner = _StashThenApproveRunner()

    with (
        patch(
            "backend.core.use_cases.review_once.create_or_reuse_worktree",
            return_value=Path("."),
        ),
        patch(
            "backend.core.use_cases.review_once.resolve_supervisor_agent",
            return_value="codex",
        ),
        patch(
            "backend.core.use_cases.review_once.run_post_pr_supervisor_cycle",
            return_value=_supervisor_approve(),
        ) as mock_cycle,
    ):
        outcome = _process_review_candidate(
            issue=issue,
            repo_path=Path("."),
            config=AppConfig(autopilot=AutopilotConfig(enabled=False)),
            agent="auto",
            github_client=client,
            process_runner=fake_runner,
        )

    assert outcome == "approved_for_human_review"
    assert mock_cycle.called is True
    commands = [tuple(c) for c in fake_runner.calls]
    assert (
        "git",
        "stash",
        "push",
        "-u",
        "-m",
        "kc: auto-stash before supervisor cycle 2",
    ) in commands
    assert ("git", "stash", "pop") in commands
    label_calls = [c for c in client.calls if c["method"] == "edit_issue_labels"]
    assert len(label_calls) == 1
    assert label_calls[0]["add"] == [
        "agent/automated-review-passed",
        "human/awaiting-review",
    ]


def test_review_once_dirty_worktree_stash_fails_blocked() -> None:
    """When auto-stash fails, review still blocks the Issue."""
    issue = IssueSummary(
        number=1,
        title="T",
        url="U",
        body="B",
        labels=("agent/supervising",),
    )
    client = FakeGitHubClient()
    client._remote_base_sha = "def456"
    client._issue_labels[issue.number] = issue.labels
    client._issue_comments[1] = [
        _marker_comment(issue_comments_count=1, pr_comments_count=0),
        "another comment",
    ]
    client._pr_contexts["issue-1"] = _make_pr_context(checks_state="SUCCESS")

    fake_runner = FakeProcessRunner(
        responses={
            ("git", "status", "--porcelain"): CommandResult(
                command=("git", "status", "--porcelain"),
                return_code=0,
                stdout=" M file.py\n",
                stderr="",
            ),
            (
                "git",
                "stash",
                "push",
                "-u",
                "-m",
                "kc: auto-stash before supervisor cycle 2",
            ): CommandResult(
                command=(
                    "git",
                    "stash",
                    "push",
                    "-u",
                    "-m",
                    "kc: auto-stash before supervisor cycle 2",
                ),
                return_code=1,
                stdout="",
                stderr="stash failed",
            ),
        }
    )

    with (
        patch(
            "backend.core.use_cases.review_once.create_or_reuse_worktree",
            return_value=Path("."),
        ),
        patch(
            "backend.core.use_cases.review_once.resolve_supervisor_agent",
            return_value="codex",
        ),
        patch(
            "backend.core.use_cases.review_once.run_post_pr_supervisor_cycle",
            return_value=_supervisor_approve(),
        ) as mock_cycle,
    ):
        outcome = _process_review_candidate(
            issue=issue,
            repo_path=Path("."),
            config=AppConfig(),
            agent="auto",
            github_client=client,
            process_runner=fake_runner,
        )

    assert outcome == "blocked_dirty_worktree_before_supervisor"
    assert mock_cycle.called is False
    label_calls = [c for c in client.calls if c["method"] == "edit_issue_labels"]
    assert len(label_calls) == 1
    assert label_calls[0]["add"] == ["agent/blocked"]
    comment_calls = [c for c in client.calls if c["method"] == "comment_issue"]
    assert any("Could not auto-stash" in c["body"] for c in comment_calls)


def test_resolve_supervisor_agent_precedence() -> None:
    """iar review 的 supervisor 解析：命令行 > 配置 > Issue 标签路由。

    修复前该入口只按 Issue 标签走，配置里显式写的 supervisor_agent 被静默忽略。
    """
    from backend.core.use_cases.run_agent_once import resolve_supervisor_agent

    issue = IssueSummary(number=1, title="T", url="U", body="B", labels=("agent/codex",))
    configured = AppConfig(
        post_pr_supervisor=PostPrSupervisorConfig(supervisor_agent="kimi"),
    )

    # 命令行 --agent 优先于配置
    assert resolve_supervisor_agent(issue, configured, "claude") == "claude"
    # 配置优先于 Issue 标签
    assert resolve_supervisor_agent(issue, configured, "auto") == "kimi"
    # 未显式配置时回落到 Issue 标签路由
    assert resolve_supervisor_agent(issue, AppConfig(), "auto") == "codex"
    # 发布路径传本次实现者作为回落，保持既有行为
    assert resolve_supervisor_agent(issue, AppConfig(), "auto", fallback_agent="pi") == "pi"


def test_code_review_repair_runs_inside_supervising_when_ci_policy_disabled() -> None:
    """CI 开关关闭时仍允许纯代码审查修复，并保持在 supervising 生命周期。"""
    config = AppConfig()
    issue = IssueSummary(
        number=1, title="T", url="U", body="B", labels=(config.labels.supervising,)
    )
    client = FakeGitHubClient()
    client._issue_labels[1] = issue.labels
    client._remote_base_sha = "def456"
    client._issue_comments[1] = [_marker_comment(), "new reviewer finding"]
    client._pr_contexts["issue-1"] = _make_pr_context(checks_state="SUCCESS")
    with (
        patch(
            "backend.core.use_cases.review_once.create_or_reuse_worktree", return_value=Path(".")
        ),
        patch("backend.core.use_cases.review_once.resolve_supervisor_agent", return_value="codex"),
        patch(
            "backend.core.use_cases.review_once.run_post_pr_supervisor_cycle",
            return_value=SupervisorActionResult(
                action="repair_pr_branch", repair_scope="code_review"
            ),
        ),
        patch("backend.core.use_cases.review_once._process_running_rework") as process_rework,
    ):
        outcome = _process_review_candidate(
            issue=issue,
            repo_path=Path("."),
            config=config,
            agent="auto",
            github_client=client,
            process_runner=FakeProcessRunner(),
        )
    assert outcome == "processed_supervisor_rework"
    process_rework.assert_called_once()
    assert process_rework.call_args.kwargs["supervisor_owned"] is True
    assert config.labels.running not in client._issue_labels[1]
    assert config.labels.supervising in client._issue_labels[1]
    assert any("post_pr_rework_requested" in comment for comment in client.list_issue_comments(1))


def test_policy_blocked_ci_repair_moves_issue_to_blocked_with_reason() -> None:
    """CI 修复被策略拒绝时转 blocked 并评论原因，不留在 supervising 被永久跳过。"""
    config = AppConfig()
    issue = IssueSummary(
        number=1, title="T", url="U", body="B", labels=(config.labels.supervising,)
    )
    client = FakeGitHubClient()
    client._issue_labels[1] = issue.labels
    client._remote_base_sha = "def456"
    client._issue_comments[1] = [_marker_comment(), "new reviewer finding"]
    client._pr_contexts["issue-1"] = _make_pr_context(checks_state="FAILURE")
    with (
        patch(
            "backend.core.use_cases.review_once.create_or_reuse_worktree", return_value=Path(".")
        ),
        patch("backend.core.use_cases.review_once.resolve_supervisor_agent", return_value="codex"),
        patch(
            "backend.core.use_cases.review_once.run_post_pr_supervisor_cycle",
            return_value=SupervisorActionResult(action="repair_pr_branch", repair_scope="ci"),
        ),
        patch("backend.core.use_cases.review_once._process_running_rework") as process_rework,
    ):
        outcome = _process_review_candidate(
            issue=issue,
            repo_path=Path("."),
            config=config,
            agent="auto",
            github_client=client,
            process_runner=FakeProcessRunner(),
        )
    assert outcome == "blocked_ci_repair_policy"
    process_rework.assert_not_called()
    assert config.labels.blocked in client._issue_labels[1]
    assert config.labels.supervising not in client._issue_labels[1]
    comments = client.list_issue_comments(1)
    assert any("Auto Repair Stopped" in comment for comment in comments)
    assert not any("post_pr_rework_requested" in comment for comment in comments)


def test_review_once_resumes_pending_supervisor_rework_without_new_review(tmp_path: Path) -> None:
    """supervising 下的 pending marker 会在中断后续跑，不会重新请求评审。"""
    config = AppConfig()
    issue = IssueSummary(
        number=1, title="T", url="U", body="B", labels=(config.labels.supervising,)
    )
    client = FakeGitHubClient()
    client._issue_labels[1] = issue.labels
    client._issue_comments[1] = [
        format_event_marker(
            phase="post_pr_rework_requested",
            cycle=1,
            head_sha="abc123",
            pr_branch="issue-1",
            action="repair_pr_branch",
        )
    ]
    client._pr_contexts["issue-1"] = _make_pr_context(head_sha="abc123")

    with (
        patch("backend.core.use_cases.review_once.resolve_supervisor_agent", return_value="codex"),
        patch("backend.core.use_cases.review_once.run_post_pr_supervisor_cycle") as run_cycle,
        patch("backend.core.use_cases.review_once._process_running_rework") as process_rework,
    ):
        outcome = _process_review_candidate(
            issue=issue,
            repo_path=tmp_path,
            config=config,
            agent="auto",
            github_client=client,
            process_runner=FakeProcessRunner(),
        )

    assert outcome == "processed_supervisor_rework"
    assert process_rework.call_args.kwargs["supervisor_owned"] is True
    assert process_rework.call_args.kwargs["marker"].action == "repair_pr_branch"
    run_cycle.assert_not_called()
    issue_logs = list((tmp_path / "logs").rglob("issue-1-*.log"))
    assert len(issue_logs) == 1
    assert issue_logs[0].read_text(encoding="utf-8").endswith("[kc-attempt-end]\n")
    assert not any(
        call["method"] == "edit_issue_labels" and config.labels.running in call["add"]
        for call in client.calls
    )


def test_review_once_replaces_stale_rework_with_review_of_current_head() -> None:
    """PR head 漂移后应消费旧 marker，并重新评审当前 head。"""
    config = AppConfig()
    issue = IssueSummary(
        number=1, title="T", url="U", body="B", labels=(config.labels.supervising,)
    )
    client = FakeGitHubClient()
    client._issue_labels[1] = issue.labels
    client._issue_comments[1] = [
        format_event_marker(
            phase="post_pr_rework_requested",
            cycle=1,
            head_sha="a11111",
            pr_branch="issue-1",
            action="repair_pr_branch",
        )
    ]
    client._pr_contexts["issue-1"] = _make_pr_context(head_sha="b22222")

    with (
        patch(
            "backend.core.use_cases.review_once.create_or_reuse_worktree",
            return_value=Path("."),
        ),
        patch("backend.core.use_cases.review_once.resolve_supervisor_agent", return_value="codex"),
        patch(
            "backend.core.use_cases.review_once.run_post_pr_supervisor_cycle",
            return_value=SupervisorActionResult(action="wait_for_checks"),
        ) as run_cycle,
        patch("backend.core.use_cases.review_once._process_running_rework") as process_rework,
    ):
        outcome = _process_review_candidate(
            issue=issue,
            repo_path=Path("."),
            config=config,
            agent="auto",
            github_client=client,
            process_runner=FakeProcessRunner(),
        )

    comments = client.list_issue_comments(1)
    assert outcome == "waiting_for_checks"
    assert process_rework.called is False
    run_cycle.assert_called_once()
    assert parse_latest_pending_rework_marker(comments) is None
    assert any("Post-PR Rework Superseded" in comment for comment in comments)


@pytest.mark.parametrize("phase", ("rebase_repair_complete", "post_pr_rework_superseded"))
def test_review_once_runs_supervisor_after_rework_terminal_marker(phase: str) -> None:
    """修复完成或旧请求作废的 marker 后必须继续评审当前 PR。"""
    config = AppConfig()
    issue = IssueSummary(
        number=1, title="T", url="U", body="B", labels=(config.labels.supervising,)
    )
    client = FakeGitHubClient()
    client._issue_labels[1] = issue.labels
    client._remote_base_sha = "def456"
    client._issue_comments[1] = [
        format_event_marker(
            phase="draft_pr_created",
            cycle=1,
            head_sha="abc123",
            pr_branch="issue-1",
        ),
        format_event_marker(
            phase=phase,
            cycle=1,
            head_sha="abc123",
            pr_branch="issue-1",
        ),
    ]
    client._pr_contexts["issue-1"] = _make_pr_context(head_sha="abc123")

    with (
        patch(
            "backend.core.use_cases.review_once.create_or_reuse_worktree",
            return_value=Path("."),
        ),
        patch("backend.core.use_cases.review_once.resolve_supervisor_agent", return_value="codex"),
        patch(
            "backend.core.use_cases.review_once.run_post_pr_supervisor_cycle",
            return_value=SupervisorActionResult(action="wait_for_checks"),
        ) as run_cycle,
    ):
        outcome = _process_review_candidate(
            issue=issue,
            repo_path=Path("."),
            config=config,
            agent="auto",
            github_client=client,
            process_runner=FakeProcessRunner(),
        )

    assert outcome == "waiting_for_checks"
    run_cycle.assert_called_once()


def test_execute_supervisor_rework_clears_claim_guard_on_failure() -> None:
    """返工异常退出时必须清理当前线程的认领守卫，避免污染 daemon 后续任务。"""
    from backend.core.shared.interfaces.runner_claim_guard import (
        assert_active_runner_claim_owned,
        set_active_runner_claim_guard,
    )
    from backend.core.shared.models.agent_runner import ReviewEventMarker
    from backend.core.use_cases.agent_runner_claim_lease import ClaimLeaseLost
    from backend.core.use_cases.review_once import _execute_supervisor_rework

    config = AppConfig()
    issue = IssueSummary(
        number=563, title="T", url="U", body="B", labels=(config.labels.supervising,)
    )
    client = FakeGitHubClient()
    marker = ReviewEventMarker(
        version=1,
        phase="pending_rework",
        cycle=1,
        head_sha="abc123",
        pr_branch="issue-563",
    )

    def _fail_with_leaked_guard(**_: object) -> None:
        def _stale_guard() -> None:
            raise ClaimLeaseLost("Issue #563 claim lease was lost; refusing delivery.")

        set_active_runner_claim_guard(_stale_guard)
        raise ClaimLeaseLost("Issue #563 claim lease was lost; refusing delivery.")

    with (
        patch(
            "backend.core.use_cases.review_once._process_running_rework",
            side_effect=_fail_with_leaked_guard,
        ),
        pytest.raises(ClaimLeaseLost),
    ):
        _execute_supervisor_rework(
            issue=issue,
            repo_path=Path("."),
            config=config,
            supervisor_agent="codex",
            github_client=client,
            process_runner=FakeProcessRunner(),
            marker=marker,
        )

    assert_active_runner_claim_owned()
