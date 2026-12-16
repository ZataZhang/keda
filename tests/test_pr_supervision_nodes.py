"""单次 PR 监督判定、修复防重与工作流适配测试。"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from backend.core.shared.models.agent_runner import (
    AppConfig,
    IssueSummary,
    PostPrSupervisorConfig,
    PullRequestContext,
    SupervisorActionResult,
)
from backend.core.use_cases.agent_runner_events import format_event_marker
from backend.core.use_cases import pr_supervision_nodes
from backend.core.use_cases.pr_supervision_nodes import (
    DECISION_APPROVED,
    DECISION_REPAIR_CI,
    PrSupervisionDecision,
    evaluate_pr_supervision_once,
    execute_pr_rework_once,
    map_supervisor_action_to_decision,
)
from backend.engines.agent_runner.workflow_capability_executors import (
    WorkflowCapabilityAdapter,
)
from tests.conftest import FakeGitHubClient, FakeProcessRunner


def _issue(config: AppConfig) -> IssueSummary:
    return IssueSummary(
        number=1,
        title="T",
        url="U",
        body="B",
        labels=(config.labels.supervising,),
    )


def _pr_context(config: AppConfig, *, checks_state: str = "FAILURE") -> PullRequestContext:
    del config
    return PullRequestContext(
        pr_url="https://github.com/example/repo/pull/7",
        branch="issue-1",
        head_sha="abc123",
        base_sha="base-sha-1",
        checks_state=checks_state,
        number=7,
    )


def test_map_supervisor_action_to_decision_distinguishes_repair_scope() -> None:
    assert map_supervisor_action_to_decision(
        SupervisorActionResult(action="approve_for_human_review")
    ) == (DECISION_APPROVED)
    assert (
        map_supervisor_action_to_decision(
            SupervisorActionResult(action="repair_pr_branch", repair_scope="code_review")
        )
        == "repair_review"
    )
    assert (
        map_supervisor_action_to_decision(
            SupervisorActionResult(action="repair_pr_branch", repair_scope="ci")
        )
        == DECISION_REPAIR_CI
    )


def test_evaluate_pr_supervision_once_only_returns_decision(tmp_path: Path) -> None:
    config = AppConfig()
    issue = _issue(config)
    github = FakeGitHubClient()
    with (
        patch.object(pr_supervision_nodes, "autopilot_hold_blocks", return_value=False),
        patch.object(pr_supervision_nodes, "has_changes", return_value=False),
        patch.object(
            pr_supervision_nodes,
            "run_post_pr_supervisor_cycle",
            return_value=SupervisorActionResult(action="repair_pr_branch"),
        ),
        patch.object(pr_supervision_nodes, "execute_repair") as repair,
    ):
        decision = evaluate_pr_supervision_once(
            issue=issue,
            worktree_path=tmp_path,
            config=config,
            github_client=github,
            process_runner=FakeProcessRunner(),
            pr_context=_pr_context(config),
            supervisor_agent="claude",
        )

    assert decision.decision == DECISION_REPAIR_CI
    assert decision.head_sha == "abc123"
    repair.assert_not_called()


def test_evaluate_pr_supervision_once_restores_auto_stash(tmp_path: Path) -> None:
    config = AppConfig()
    runner = FakeProcessRunner()
    with (
        patch.object(pr_supervision_nodes, "autopilot_hold_blocks", return_value=False),
        patch.object(pr_supervision_nodes, "has_changes", side_effect=[True, False]),
        patch.object(pr_supervision_nodes, "stash_worktree_changes", return_value=True),
        patch.object(
            pr_supervision_nodes,
            "run_post_pr_supervisor_cycle",
            return_value=SupervisorActionResult(action="approve_for_human_review"),
        ),
    ):
        decision = evaluate_pr_supervision_once(
            issue=_issue(config),
            worktree_path=tmp_path,
            config=config,
            github_client=FakeGitHubClient(),
            process_runner=runner,
            pr_context=_pr_context(config, checks_state="SUCCESS"),
            supervisor_agent="claude",
        )

    assert decision.decision == DECISION_APPROVED
    assert ["git", "stash", "pop"] in runner.calls


def test_evaluate_pr_supervision_once_blocks_when_stash_fails(tmp_path: Path) -> None:
    config = AppConfig()
    github = FakeGitHubClient()
    with (
        patch.object(pr_supervision_nodes, "autopilot_hold_blocks", return_value=False),
        patch.object(pr_supervision_nodes, "has_changes", return_value=True),
        patch.object(pr_supervision_nodes, "stash_worktree_changes", return_value=False),
        patch.object(pr_supervision_nodes, "run_post_pr_supervisor_cycle") as cycle,
    ):
        decision = evaluate_pr_supervision_once(
            issue=_issue(config),
            worktree_path=tmp_path,
            config=config,
            github_client=github,
            process_runner=FakeProcessRunner(),
            pr_context=_pr_context(config),
            supervisor_agent="claude",
        )

    assert decision.decision == "blocked"
    cycle.assert_not_called()
    assert any("Could not auto-stash" in comment for comment in github.list_issue_comments(1))


def _rework_decision(config: AppConfig) -> PrSupervisionDecision:
    del config
    return PrSupervisionDecision(
        decision=DECISION_REPAIR_CI,
        head_sha="abc123",
        pr_branch="issue-1",
        summary="CI failed",
    )


def test_execute_pr_rework_once_deduplicates_same_head(tmp_path: Path) -> None:
    config = AppConfig()
    github = FakeGitHubClient()
    github.comment_issue(
        1,
        format_event_marker(
            phase="post_pr_rework_requested",
            cycle=1,
            head_sha="abc123",
            pr_branch="issue-1",
            action="repair_pr_branch",
        ),
    )
    comments_before = github.list_issue_comments(1)
    with patch.object(pr_supervision_nodes, "execute_repair") as repair:
        outcome = execute_pr_rework_once(
            issue=_issue(config),
            worktree_path=tmp_path,
            config=config,
            github_client=github,
            process_runner=FakeProcessRunner(),
            pr_context=_pr_context(config),
            decision=_rework_decision(config),
            supervisor_agent="claude",
        )

    assert outcome.applied is False
    assert "同一 head" in outcome.detail
    assert github.list_issue_comments(1) == comments_before
    repair.assert_not_called()


def test_execute_pr_rework_once_enforces_shared_budget(tmp_path: Path) -> None:
    config = AppConfig(post_pr_supervisor=PostPrSupervisorConfig(max_repair_attempts=1))
    github = FakeGitHubClient()
    github.comment_issue(
        1,
        format_event_marker(
            phase="post_pr_rework_requested",
            cycle=1,
            head_sha="def456",
            pr_branch="issue-1",
            action="repair_pr_branch",
        ),
    )
    with patch.object(pr_supervision_nodes, "execute_repair") as repair:
        outcome = execute_pr_rework_once(
            issue=_issue(config),
            worktree_path=tmp_path,
            config=config,
            github_client=github,
            process_runner=FakeProcessRunner(),
            pr_context=_pr_context(config),
            decision=_rework_decision(config),
            supervisor_agent="claude",
        )

    assert outcome.applied is False
    assert "耗尽" in outcome.detail
    repair.assert_not_called()
    assert any("max_repair_exceeded" in comment for comment in github.list_issue_comments(1))


def test_workflow_supervisor_without_repair_edge_blocks_real_adapter(tmp_path: Path) -> None:
    """真实能力适配器在无修复边时写回 blocked，且不调用修复（rv-2）。"""
    config = AppConfig()
    issue = _issue(config)
    github = FakeGitHubClient()
    github.set_issue_labels(issue.number, issue.labels)
    github.set_pr_context("issue-1", _pr_context(config))
    runtime = SimpleNamespace(
        supervision_locked=False,
        published_pr=None,
        config=config,
        issue=issue,
        repository_id="owner/repo",
        repository_root=tmp_path,
        github_client=github,
        process_runner=FakeProcessRunner(),
    )
    adapter = WorkflowCapabilityAdapter("runner.post_pr_supervisor", runtime)
    definition = SimpleNamespace(edges=())
    context = SimpleNamespace(
        node=SimpleNamespace(id="supervisor", parameters={}),
        execution=SimpleNamespace(activation_index=1),
        run=SimpleNamespace(
            frozen_definition=definition,
            selection_source="manual",
            current_commit=None,
            trigger_inputs={},
        ),
        inputs={"external_id": 7, "builder_agent": "codex"},
    )
    with (
        patch(
            "backend.engines.agent_runner.workflow_capability_supervision.attach_prd_lifecycle_overrides",
            return_value=issue,
        ),
        patch(
            "backend.engines.agent_runner.workflow_capability_supervision.resolve_issue_branch",
            return_value="issue-1",
        ),
        patch(
            "backend.engines.agent_runner.workflow_capability_supervision.get_head_sha",
            return_value="abc123",
        ),
        patch(
            "backend.engines.agent_runner.workflow_capability_supervision.has_changes",
            return_value=False,
        ),
        patch(
            "backend.engines.agent_runner.workflow_capability_supervision.evaluate_pr_supervision_once",
            return_value=_rework_decision(config),
        ),
        patch(
            "backend.engines.agent_runner.workflow_capability_supervision.execute_pr_rework_once"
        ) as repair,
        patch.object(adapter, "_worktree", return_value=tmp_path),
    ):
        outcome = adapter._supervise_pull_request(context)

    assert outcome.result == "blocked"
    assert github.get_issue(1).labels == (config.labels.blocked,)
    assert any("Auto Repair Not Wired" in comment for comment in github.list_issue_comments(1))
    repair.assert_not_called()


@pytest.mark.parametrize("action", ["rebase_pr_branch", "resolve_conflict"])
def test_repair_action_mapping_preserves_non_ci_actions(action: str) -> None:
    from backend.engines.agent_runner.workflow_capability_supervision import (
        _DECISION_BY_REPAIR_ACTION,
    )

    assert _DECISION_BY_REPAIR_ACTION[action] in {"rebase", "resolve_conflict"}
