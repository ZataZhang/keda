"""Tests for the post-PR supervisor cycle."""

from __future__ import annotations

import json
import subprocess
from dataclasses import replace
from pathlib import Path

import pytest

from backend.core.shared.interfaces.agent_runner import IProcessRunner
from backend.core.shared.models.agent_runner import (
    AppConfig,
    CommandResult,
    FindingDetail,
    IssueSummary,
    PostPrSupervisorConfig,
    PullRequestContext,
    RunnerConfig,
    SupervisorActionResult,
)
from backend.core.use_cases.agent_runner_events import parse_latest_event_marker
from backend.core.use_cases.pr_supervisor import (
    _build_layered_diff,
    _ensure_rebase_context_matches_pr_branch,
    _load_previous_findings,
    _persist_findings,
    build_conflict_resolution_prompt,
    build_supervisor_prompt,
    contains_supervisor_decision,
    execute_rebase,
    execute_repair,
    guard_supervisor_action_for_pr_state,
    parse_supervisor_action,
    run_post_pr_supervisor_cycle,
)
from backend.core.use_cases.pr_supervisor_messages import build_rework_intent_comment
from tests.conftest import FakeGitHubClient, FakeProcessRunner


def _noop_run_agent(
    agent_name,
    prompt,
    worktree_path,
    process_runner,
    *,
    config=None,
    capture_output=False,
    timeout_seconds=None,
    inactivity_timeout_seconds=None,
    issue=None,
    profile=None,
    model_selection=None,
    invocation_phase=None,
    invocation_attempt=None,
):
    """替换 ``run_agent_with_prompt`` 的空实现：不拉起进程，返回干净结果。"""
    return CommandResult(command=("noop",), return_code=0, stdout="", stderr="")


def test_parse_supervisor_action_approve() -> None:
    """Parser should extract approve action from JSON."""
    text = '```json\n{"action": "approve_for_human_review", "summary": "looks good"}\n```'
    result = parse_supervisor_action(text)
    assert result.action == "approve_for_human_review"
    assert result.summary == "looks good"


def test_parse_supervisor_action_repair() -> None:
    """Parser should extract repair action."""
    text = '{"action": "repair_pr_branch", "summary": "fix typo", "findings_high": 1}'
    result = parse_supervisor_action(text)
    assert result.action == "repair_pr_branch"
    assert result.findings_counts.get("high") == 1


def test_parse_supervisor_action_translates_code_reviewer_changes_requested() -> None:
    """A code-reviewer verdict should drive repair instead of failing the Issue."""
    text = (
        "```json\n"
        "{\n"
        '  "verdict": "changes_requested",\n'
        '  "summary": "Capability policy is not wired to the HTTP path.",\n'
        '  "findings": [{"severity": "medium", "title": "Missing policy"}]\n'
        "}\n"
        "```"
    )

    result = parse_supervisor_action(text)

    assert result.action == "repair_pr_branch"
    assert result.summary == "Capability policy is not wired to the HTTP path."
    assert result.findings_counts == {"high": 0, "medium": 1, "low": 0}


def test_parse_supervisor_action_translates_code_reviewer_approval() -> None:
    """A code-reviewer approval should remain eligible for the PR state guard."""
    text = '```json\n{"verdict": "approved", "summary": "No findings."}\n```'

    result = parse_supervisor_action(text)

    assert result.action == "approve_for_human_review"
    assert result.summary == "No findings."


def test_parse_supervisor_action_invalid_marks_failed() -> None:
    """Invalid action should fail closed instead of requesting vague human input."""
    text = '{"action": "unknown_action"}'
    result = parse_supervisor_action(text)
    assert result.action == "mark_failed"
    assert "unknown or missing action" in result.summary


def test_parse_supervisor_action_unparseable_marks_failed() -> None:
    """Unparseable supervisor output should not become an empty blocked request."""
    result = parse_supervisor_action("not json")
    assert result.action == "mark_failed"
    assert "not parseable JSON" in result.summary


def test_parse_supervisor_action_empty_human_input_marks_failed() -> None:
    """Human-input requests need an actionable reason before blocking an Issue."""
    text = '{"action": "request_human_input", "summary": ""}'
    result = parse_supervisor_action(text)
    assert result.action == "mark_failed"
    assert "without a summary" in result.summary


def test_contains_supervisor_decision_detects_json_block() -> None:
    """A markdown JSON block with an action field counts as a decision."""
    text = '```json\n{"action": "approve_for_human_review", "summary": "ok"}\n```'
    assert contains_supervisor_decision(text) is True


def test_contains_supervisor_decision_detects_bare_json() -> None:
    """A bare JSON object with an action field counts as a decision."""
    text = 'Some preamble {"action": "mark_failed", "summary": "bad"} trailing'
    assert contains_supervisor_decision(text) is True


def test_contains_supervisor_decision_detects_code_reviewer_verdict() -> None:
    """A parseable code-reviewer verdict is recoverable supervisor output."""
    text = (
        "```json\n"
        '{"verdict": "changes_requested", "summary": "Fix it.", '
        '"findings": [{"severity": "medium", "title": "Missing policy"}]}\n'
        "```"
    )

    assert contains_supervisor_decision(text) is True


def test_contains_supervisor_decision_rejects_crash_output() -> None:
    """Infrastructure crash output without JSON must not count as a decision."""
    assert contains_supervisor_decision("API Error: 400 Invalid request Error") is False
    assert contains_supervisor_decision("") is False
    assert contains_supervisor_decision('{"action": broken json') is False


def test_supervisor_action_gate_blocks_conflicting_pr_approval() -> None:
    """Conflicting PRs should request rebase instead of human review."""
    action_result = SupervisorActionResult(
        action="approve_for_human_review",
        summary="LGTM",
    )
    pr_context = PullRequestContext(
        pr_url="https://github.com/example/repo/pull/1",
        branch="issue-1",
        head_sha="abc123",
        base_sha="def456",
        mergeable=False,
    )

    gated_result = guard_supervisor_action_for_pr_state(action_result, pr_context)

    assert gated_result.action == "rebase_pr_branch"
    assert "mergeability gate" in gated_result.summary


def test_supervisor_action_gate_keeps_approval_when_checks_fail() -> None:
    """FAILURE checks must not rewrite an agent approval into repair.

    Agent-led CI 决策契约：checks_state 是观察事实而非动作指令，真实执行
    失败与未执行/基础设施不可用由 Agent 依据摘要与 PRD 要求区分。
    """
    action_result = SupervisorActionResult(
        action="approve_for_human_review",
        summary="Local verification passed; remote CI unverified.",
    )
    pr_context = PullRequestContext(
        pr_url="https://github.com/example/repo/pull/1",
        branch="issue-1",
        head_sha="abc123",
        base_sha="def456",
        mergeable=True,
        checks_state="FAILURE",
        checks_summary=("lint (conclusion=FAILURE)",),
    )

    gated_result = guard_supervisor_action_for_pr_state(action_result, pr_context)

    assert gated_result.action == "approve_for_human_review"
    assert gated_result.summary == "Local verification passed; remote CI unverified."


def test_supervisor_action_gate_keeps_approval_for_sign_off_only_failure() -> None:
    """Sign-off-only FAILURE must not rewrite the agent action either."""
    action_result = SupervisorActionResult(
        action="approve_for_human_review",
        summary="LGTM",
    )
    pr_context = PullRequestContext(
        pr_url="https://github.com/example/repo/pull/1",
        branch="issue-1",
        head_sha="abc123",
        base_sha="def456",
        mergeable=True,
        checks_state="FAILURE",
        checks_summary=("Realistic Validation sign-off (status=COMPLETED, conclusion=FAILURE)",),
    )

    gated_result = guard_supervisor_action_for_pr_state(action_result, pr_context)

    assert gated_result.action == "approve_for_human_review"
    assert gated_result.summary == "LGTM"


def test_supervisor_action_gate_keeps_approval_when_sign_off_and_other_checks_fail() -> None:
    """Mixed sign-off plus real check failure must not trigger any rewrite."""
    action_result = SupervisorActionResult(
        action="approve_for_human_review",
        summary="LGTM",
    )
    pr_context = PullRequestContext(
        pr_url="https://github.com/example/repo/pull/1",
        branch="issue-1",
        head_sha="abc123",
        base_sha="def456",
        mergeable=True,
        checks_state="FAILURE",
        checks_summary=(
            "Realistic Validation sign-off (status=COMPLETED, conclusion=FAILURE)",
            "lint (conclusion=FAILURE)",
        ),
    )

    gated_result = guard_supervisor_action_for_pr_state(action_result, pr_context)

    assert gated_result.action == "approve_for_human_review"
    assert gated_result.summary == "LGTM"


def test_supervisor_action_gate_keeps_repair_under_failed_checks() -> None:
    """A real executed-failure repair decision from the agent must pass through."""
    action_result = SupervisorActionResult(
        action="repair_pr_branch",
        summary="Fix the failing lint rule.",
    )
    pr_context = PullRequestContext(
        pr_url="https://github.com/example/repo/pull/1",
        branch="issue-1",
        head_sha="abc123",
        base_sha="def456",
        mergeable=True,
        checks_state="FAILURE",
        checks_summary=("lint (conclusion=FAILURE)",),
    )

    gated_result = guard_supervisor_action_for_pr_state(action_result, pr_context)

    assert gated_result.action == "repair_pr_branch"
    assert gated_result.summary == "Fix the failing lint rule."


def test_supervisor_action_gate_keeps_human_input_for_sign_off_only() -> None:
    """Human-input requests must survive sign-off-only failures (no rewrite).

    旧的 sign-off gate 守卫会把 request_human_input 强制改写成 approve；
    Agent-led 契约下平台不再按 checks 状态代选动作。
    """
    action_result = SupervisorActionResult(
        action="request_human_input",
        summary="Checks are failing; needs a human to look.",
    )
    pr_context = PullRequestContext(
        pr_url="https://github.com/example/repo/pull/76",
        branch="issue-72",
        head_sha="abc123",
        base_sha="def456",
        mergeable=True,
        checks_state="FAILURE",
        checks_summary=("Realistic Validation sign-off (status=COMPLETED, conclusion=FAILURE)",),
    )

    gated_result = guard_supervisor_action_for_pr_state(action_result, pr_context)

    assert gated_result.action == "request_human_input"
    assert gated_result.summary == "Checks are failing; needs a human to look."


def test_supervisor_action_gate_keeps_human_input_with_other_failed_checks() -> None:
    """Human-input requests must survive when a real check fails alongside the gate."""
    action_result = SupervisorActionResult(
        action="request_human_input",
        summary="Lint is broken and the fix is unclear.",
    )
    pr_context = PullRequestContext(
        pr_url="https://github.com/example/repo/pull/1",
        branch="issue-1",
        head_sha="abc123",
        base_sha="def456",
        mergeable=True,
        checks_state="FAILURE",
        checks_summary=(
            "Realistic Validation sign-off (status=COMPLETED, conclusion=FAILURE)",
            "lint (conclusion=FAILURE)",
        ),
    )

    gated_result = guard_supervisor_action_for_pr_state(action_result, pr_context)

    assert gated_result.action == "request_human_input"
    assert gated_result.summary == "Lint is broken and the fix is unclear."


def test_supervisor_action_gate_rebases_human_input_when_not_mergeable() -> None:
    """A conflicting PR must be rebased, not parked in blocked where the
    review poll never scans it again (real case: Issue #53 / PR #70)."""
    action_result = SupervisorActionResult(
        action="request_human_input",
        summary="PR has conflicts that need a decision.",
    )
    pr_context = PullRequestContext(
        pr_url="https://github.com/example/repo/pull/70",
        branch="issue-53",
        head_sha="abc123",
        base_sha="def456",
        mergeable=False,
        checks_state="FAILURE",
        checks_summary=("Realistic Validation sign-off (status=COMPLETED, conclusion=FAILURE)",),
    )

    gated_result = guard_supervisor_action_for_pr_state(action_result, pr_context)

    assert gated_result.action == "rebase_pr_branch"
    assert "mergeability gate" in gated_result.summary
    assert "PR has conflicts that need a decision." in gated_result.summary


def test_supervisor_action_gate_rebases_wait_for_checks_when_not_mergeable() -> None:
    """Waiting on checks cannot resolve a conflict; the context-unchanged skip
    would otherwise leave the Issue in supervising forever."""
    action_result = SupervisorActionResult(
        action="wait_for_checks",
        summary="Checks still running.",
    )
    pr_context = PullRequestContext(
        pr_url="https://github.com/example/repo/pull/1",
        branch="issue-1",
        head_sha="abc123",
        base_sha="def456",
        mergeable=False,
        checks_state="PENDING",
        checks_summary=("ci/build (status=IN_PROGRESS)",),
    )

    gated_result = guard_supervisor_action_for_pr_state(action_result, pr_context)

    assert gated_result.action == "rebase_pr_branch"
    assert "mergeability gate" in gated_result.summary


def test_supervisor_action_gate_keeps_mark_failed_when_not_mergeable() -> None:
    """mark_failed is a terminal escalation (also the infra-crash fallback);
    rewriting it to rebase would create pointless rework during outages."""
    action_result = SupervisorActionResult(
        action="mark_failed",
        summary="Supervisor agent infrastructure failure: exit 1.",
    )
    pr_context = PullRequestContext(
        pr_url="https://github.com/example/repo/pull/1",
        branch="issue-1",
        head_sha="abc123",
        base_sha="def456",
        mergeable=False,
    )

    gated_result = guard_supervisor_action_for_pr_state(action_result, pr_context)

    assert gated_result.action == "mark_failed"
    assert gated_result.summary == "Supervisor agent infrastructure failure: exit 1."


def test_supervisor_action_gate_prioritizes_rebase_when_not_mergeable() -> None:
    """普通代码修复不能同步基线，冲突时改走变基。"""
    pr_context = PullRequestContext(
        pr_url="https://github.com/example/repo/pull/1",
        branch="issue-1",
        head_sha="abc123",
        base_sha="def456",
        mergeable=False,
    )

    for action in ("repair_pr_branch", "rebase_pr_branch", "resolve_conflict"):
        action_result = SupervisorActionResult(action=action, summary="Fixing.")
        gated_result = guard_supervisor_action_for_pr_state(action_result, pr_context)
        assert gated_result.action == (
            "rebase_pr_branch" if action == "repair_pr_branch" else action
        )
        assert "Fixing." in gated_result.summary


def test_supervisor_action_gate_keeps_human_input_when_checks_pass() -> None:
    """When checks pass, a human-input request is about something else; keep it."""
    action_result = SupervisorActionResult(
        action="request_human_input",
        summary="Requirement ambiguity needs a product decision.",
    )
    pr_context = PullRequestContext(
        pr_url="https://github.com/example/repo/pull/1",
        branch="issue-1",
        head_sha="abc123",
        base_sha="def456",
        mergeable=True,
        checks_state="SUCCESS",
        checks_summary=(),
    )

    gated_result = guard_supervisor_action_for_pr_state(action_result, pr_context)

    assert gated_result.action == "request_human_input"
    assert gated_result.summary == "Requirement ambiguity needs a product decision."


def test_supervisor_action_gate_keeps_approval_when_checks_pending() -> None:
    """Pending checks must not rewrite an agent approval into wait_for_checks.

    PRD 行为样例：Agent 依据可见事实先交人审并披露 CI 仍在运行时，平台
    保留 approve_for_human_review；更高层验收/合并门禁仍按原规则生效。
    """
    action_result = SupervisorActionResult(
        action="approve_for_human_review",
        summary="LGTM",
    )
    pr_context = PullRequestContext(
        pr_url="https://github.com/example/repo/pull/1",
        branch="issue-1",
        head_sha="abc123",
        base_sha="def456",
        mergeable=True,
        checks_state="PENDING",
        checks_summary=("ci/build (status=IN_PROGRESS)",),
    )

    gated_result = guard_supervisor_action_for_pr_state(action_result, pr_context)

    assert gated_result.action == "approve_for_human_review"
    assert gated_result.summary == "LGTM"


def test_supervisor_action_gate_keeps_approval_when_checks_success() -> None:
    """SUCCESS checks must not rewrite any legal agent action (FR-3)."""
    pr_context = PullRequestContext(
        pr_url="https://github.com/example/repo/pull/1",
        branch="issue-1",
        head_sha="abc123",
        base_sha="def456",
        mergeable=True,
        checks_state="SUCCESS",
        checks_summary=(),
    )

    for action in (
        "approve_for_human_review",
        "repair_pr_branch",
        "wait_for_checks",
        "request_human_input",
    ):
        action_result = SupervisorActionResult(action=action, summary="Agent decision.")
        gated_result = guard_supervisor_action_for_pr_state(action_result, pr_context)
        assert gated_result.action == action
        assert gated_result.summary == "Agent decision."


def test_build_rework_intent_comment_has_marker() -> None:
    """Rework intent comment should include an kc:event marker."""
    body = build_rework_intent_comment(
        action="repair_pr_branch",
        pr_branch="issue-42",
        head_sha="abc123",
    )
    assert "<!-- kc:event" in body
    assert "phase=post_pr_rework_requested" in body
    assert "pr_branch=issue-42" in body
    assert "head=abc123" in body
    assert "Action: repair_pr_branch" in body


def test_build_supervisor_prompt_includes_context() -> None:
    """Supervisor prompt should include PR context and verification."""
    issue = IssueSummary(
        number=1,
        title="Test",
        url="https://github.com/example/repo/issues/1",
        body="Do something.",
        labels=(),
    )
    pr_context = PullRequestContext(
        pr_url="https://github.com/example/repo/pull/1",
        branch="issue-1",
        head_sha="abc123",
        base_sha="def456",
        checks_state="SUCCESS",
    )
    fake_runner = FakeProcessRunner(
        responses={
            ("git", "diff", "main...abc123"): CommandResult(
                command=("git", "diff", "main...abc123"),
                return_code=0,
                stdout="+line\n",
                stderr="",
            ),
        }
    )
    config = AppConfig()
    prompt = build_supervisor_prompt(
        issue=issue,
        pr_context=pr_context,
        config=config,
        process_runner=fake_runner,
        worktree_path=Path("."),
        issue_comments=[],
        pr_comments=[],
        base_sha_remote="remote-sha",
    )
    assert "Post-PR Supervisor Review for Issue #1" in prompt
    assert "Checks state: SUCCESS" in prompt
    assert "Do not wait solely for successful jobs" in prompt
    assert "Skipped checks can also be green" in prompt
    assert "issue-1" in prompt
    assert "abc123" in prompt
    assert "remote-sha" in prompt
    assert "+line" in prompt
    assert "wait_for_checks" in prompt
    assert "Plain-Issue human review handoff:" in prompt
    assert "tasks/evidence/issue-1/human-review-checklist.md" in prompt
    assert "advisory only, not an acceptance gate" in prompt
    assert (
        "never return `repair_pr_branch` solely to create/refresh it or fix its wording/status"
        in prompt
    )
    assert "pending local commit" in prompt
    assert "Follow the Issue's explicit delivery requirements" in prompt
    assert "Treat live PR URL/status, Head SHA, and remote CI results as external" in prompt
    assert (
        "do not return `repair_pr_branch` solely because a PR body, handoff checklist, or "
        "doc cites an earlier SHA or pre-commit status."
    ) in prompt


def test_build_supervisor_prompt_requires_ci_execution_distinction() -> None:
    """Prompt must require distinguishing executed failures from not-run CI.

    Agent-led CI 决策契约（rv-1）：prompt 提供原始 checks 事实与 PRD 要求，
    要求 Agent 区分已执行失败、未运行/基础设施不可用与证据不足，并如实
    保留未验证项；不再包含 sign-off-only 直接要求 approve 的固定规则。
    """
    issue = IssueSummary(
        number=72,
        title="Test",
        url="https://github.com/example/repo/issues/72",
        body=(
            "Canonical PRD: `tasks/pending/example.md`\n"
            "Acceptance: remote CI must be unverified-disclosed if not run."
        ),
        labels=(),
    )
    pr_context = PullRequestContext(
        pr_url="https://github.com/example/repo/pull/76",
        branch="issue-72",
        head_sha="abc123",
        base_sha="def456",
        checks_state="FAILURE",
        checks_summary=("ci/build (status=COMPLETED, conclusion=FAILURE)",),
    )
    prompt = build_supervisor_prompt(
        issue=issue,
        pr_context=pr_context,
        config=AppConfig(),
        process_runner=FakeProcessRunner(),
        worktree_path=Path("."),
        issue_comments=[],
        pr_comments=[],
        base_sha_remote="remote-sha",
    )
    # 原始 checks 事实进入 prompt（FR-1）
    assert "Checks state: FAILURE" in prompt
    assert "ci/build (status=COMPLETED, conclusion=FAILURE)" in prompt
    # 决策指导：区分已执行失败 / 未运行 / 证据不足（FR-2）
    assert "Checks decision rules:" in prompt
    assert "actually executed and failed" in prompt
    assert "never ran" in prompt
    assert "insufficient information" in prompt
    # 未运行/未验证必须如实披露，不得当作通过（FR-4/FR-5）
    assert "did not run and is unverified" in prompt
    assert "Never describe unexecuted or unverified CI as passed" in prompt
    # 旧 sign-off-only 动作特例已移除
    assert "intentional manual gate" not in prompt
    assert "approve_for_human_review instead of request_human_input" not in prompt


def test_execute_rebase_safety_checks() -> None:
    """Rebase should validate branch and HEAD before proceeding."""
    fake_runner = FakeProcessRunner(
        responses={
            ("git", "rev-parse", "HEAD"): CommandResult(
                command=("git", "rev-parse", "HEAD"),
                return_code=0,
                stdout="wrong-sha\n",
                stderr="",
            ),
        }
    )
    issue = IssueSummary(number=1, title="T", url="U", body="B", labels=())
    config = AppConfig()
    with pytest.raises(RuntimeError, match="HEAD wrong-sha does not match expected"):
        execute_rebase(
            issue=issue,
            worktree_path=Path("."),
            config=config,
            process_runner=fake_runner,
            pr_branch="issue-1",
            expected_head="abc123",
            supervisor_agent="codex",
        )


def test_execute_rebase_fetches_and_rebases_safely() -> None:
    """Rebase should fetch, rebase, verify, and force-with-lease push."""
    fake_runner = FakeProcessRunner(
        responses={
            ("git", "rev-parse", "HEAD"): CommandResult(
                command=("git", "rev-parse", "HEAD"),
                return_code=0,
                stdout="abc123\n",
                stderr="",
            ),
            ("git", "branch", "--show-current"): CommandResult(
                command=("git", "branch", "--show-current"),
                return_code=0,
                stdout="issue-1\n",
                stderr="",
            ),
            ("git", "fetch", "origin", "main"): CommandResult(
                command=("git", "fetch", "origin", "main"),
                return_code=0,
                stdout="",
                stderr="",
            ),
            ("git", "rebase", "origin/main"): CommandResult(
                command=("git", "rebase", "origin/main"),
                return_code=0,
                stdout="",
                stderr="",
            ),
            ("git", "status", "--porcelain"): CommandResult(
                command=("git", "status", "--porcelain"),
                return_code=0,
                stdout="",
                stderr="",
            ),
            ("git", "push", "--force-with-lease", "origin", "issue-1"): CommandResult(
                command=("git", "push", "--force-with-lease", "origin", "issue-1"),
                return_code=0,
                stdout="",
                stderr="",
            ),
        }
    )
    issue = IssueSummary(number=1, title="T", url="U", body="B", labels=())
    config = AppConfig()
    execute_rebase(
        issue=issue,
        worktree_path=Path("."),
        config=config,
        process_runner=fake_runner,
        pr_branch="issue-1",
        expected_head="abc123",
        supervisor_agent="codex",
    )
    commands = [tuple(c) for c in fake_runner.calls]
    assert ("git", "fetch", "origin", "main") in commands
    assert ("git", "rebase", "origin/main") in commands
    assert ("git", "push", "--force-with-lease", "origin", "issue-1") in commands
    # Should NOT push the base branch
    assert ("git", "push", "origin", "main") not in commands


def test_execute_rebase_aborts_on_conflict() -> None:
    """Rebase should abort and raise when conflicts occur."""
    fake_runner = FakeProcessRunner(
        responses={
            ("git", "rev-parse", "HEAD"): CommandResult(
                command=("git", "rev-parse", "HEAD"),
                return_code=0,
                stdout="abc123\n",
                stderr="",
            ),
            ("git", "branch", "--show-current"): CommandResult(
                command=("git", "branch", "--show-current"),
                return_code=0,
                stdout="issue-1\n",
                stderr="",
            ),
            ("git", "fetch", "origin", "main"): CommandResult(
                command=("git", "fetch", "origin", "main"),
                return_code=0,
                stdout="",
                stderr="",
            ),
            ("git", "rebase", "origin/main"): CommandResult(
                command=("git", "rebase", "origin/main"),
                return_code=1,
                stdout="",
                stderr="CONFLICT (content): Merge conflict in file.py\n",
            ),
            ("git", "rebase", "--abort"): CommandResult(
                command=("git", "rebase", "--abort"),
                return_code=0,
                stdout="",
                stderr="",
            ),
        }
    )
    from backend.core.shared.models.agent_runner import PostPrSupervisorConfig

    issue = IssueSummary(number=1, title="T", url="U", body="B", labels=())
    config = AppConfig(post_pr_supervisor=PostPrSupervisorConfig(max_repair_attempts=0))
    with pytest.raises(RuntimeError, match="exhausted"):
        execute_rebase(
            issue=issue,
            worktree_path=Path("."),
            config=config,
            process_runner=fake_runner,
            pr_branch="issue-1",
            expected_head="abc123",
            supervisor_agent="codex",
        )
    commands = [tuple(c) for c in fake_runner.calls]
    assert ("git", "rebase", "--abort") in commands


def test_execute_repair_runs_agent_and_commits() -> None:
    """Repair should run agent, commit changes, verify, and push."""
    import json

    issue = IssueSummary(number=1, title="T", url="U", body="B", labels=())
    worktree_path = Path("/tmp/fake-repair")
    worktree_path.mkdir(parents=True, exist_ok=True)
    request_path = worktree_path / ".agent-runner" / "commit-request.json"
    request_path.parent.mkdir(parents=True, exist_ok=True)
    request_path.write_text(
        json.dumps({"commit_message": "repair commit"}),
        encoding="utf-8",
    )

    fake_runner = FakeProcessRunner(
        responses={
            ("git", "rev-parse", "HEAD"): CommandResult(
                command=("git", "rev-parse", "HEAD"),
                return_code=0,
                stdout="abc123\n",
                stderr="",
            ),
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
            ("git", "add", "-A"): CommandResult(
                command=("git", "add", "-A"),
                return_code=0,
                stdout="",
                stderr="",
            ),
            ("git", "commit", "-m", "repair commit"): CommandResult(
                command=("git", "commit", "-m", "repair commit"),
                return_code=0,
                stdout="",
                stderr="",
            ),
            ("git", "push", "origin", "issue-1"): CommandResult(
                command=("git", "push", "origin", "issue-1"),
                return_code=0,
                stdout="",
                stderr="",
            ),
        }
    )
    from backend.core.shared.models.agent_runner import RunnerConfig

    config = AppConfig(
        runner=RunnerConfig(verification_commands=("just test",)),
    )

    execute_repair(
        issue=issue,
        worktree_path=worktree_path,
        config=config,
        process_runner=fake_runner,
        pr_branch="issue-1",
        expected_head="abc123",
        repair_agent="codex",
    )
    commands = [tuple(c) for c in fake_runner.calls]
    assert ("git", "commit", "-m", "repair commit") in commands
    assert ("git", "push", "origin", "issue-1") in commands


def test_execute_repair_treats_empty_commit_request_as_verified_noop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """空提交请求应重跑验证并继续，不应让 post-PR repair 直接失败。"""
    issue = IssueSummary(number=1, title="T", url="U", body="B", labels=())
    worktree_path = tmp_path / "empty-repair"
    worktree_path.mkdir()
    request_path = worktree_path / ".agent-runner" / "commit-request.json"
    request_path.parent.mkdir()
    request_path.write_text(
        json.dumps({"commit_message": "update PR metadata"}),
        encoding="utf-8",
    )
    fake_runner = FakeProcessRunner(
        responses={
            ("git", "rev-parse", "HEAD"): CommandResult(
                command=("git", "rev-parse", "HEAD"),
                return_code=0,
                stdout="abc123\n",
                stderr="",
            ),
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
            ("git", "push", "origin", "issue-1"): CommandResult(
                command=("git", "push", "origin", "issue-1"),
                return_code=0,
                stdout="",
                stderr="",
            ),
        }
    )
    agent_calls: list[str] = []
    verification_calls: list[Path] = []
    verification_results = [
        CommandResult(command=("just", "test"), return_code=0, stdout="ok", stderr="")
    ]

    def _record_repair_agent(
        agent_name: str,
        prompt: str,
        checked_worktree_path: Path,
        process_runner: FakeProcessRunner,
        **agent_options: object,
    ) -> CommandResult:
        del agent_name, prompt, checked_worktree_path, process_runner, agent_options
        agent_calls.append("called")
        return CommandResult(command=("noop",), return_code=0, stdout="", stderr="")

    def _record_verification(
        checked_worktree_path: Path, config: AppConfig, process_runner: FakeProcessRunner
    ) -> list[CommandResult]:
        del config, process_runner
        verification_calls.append(checked_worktree_path)
        return verification_results

    monkeypatch.setattr(
        "backend.core.use_cases.pr_supervisor_repair.run_agent_with_prompt",
        _record_repair_agent,
    )
    monkeypatch.setattr(
        "backend.core.use_cases.pr_supervisor_repair.run_verification",
        _record_verification,
    )

    result = execute_repair(
        issue=issue,
        worktree_path=worktree_path,
        config=AppConfig(runner=RunnerConfig(verification_commands=())),
        process_runner=fake_runner,
        pr_branch="issue-1",
        expected_head="abc123",
        repair_agent="codex",
    )

    commands = [tuple(command) for command in fake_runner.calls]
    assert agent_calls == ["called"]
    assert verification_calls == [worktree_path]
    assert result == verification_results
    assert not request_path.exists()
    assert ("git", "push", "origin", "issue-1") in commands
    assert not any(command[:2] == ("git", "commit") for command in commands)


def test_execute_repair_rejects_uncommitted_changes_without_request(
    tmp_path: Path,
) -> None:
    """Repair must not push old HEAD when the agent edits without a commit request."""
    issue = IssueSummary(number=1, title="T", url="U", body="B", labels=())
    worktree_path = tmp_path / "fake-repair"
    worktree_path.mkdir()
    fake_runner = FakeProcessRunner(
        responses={
            ("git", "rev-parse", "HEAD"): CommandResult(
                command=("git", "rev-parse", "HEAD"),
                return_code=0,
                stdout="abc123\n",
                stderr="",
            ),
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
        }
    )

    with pytest.raises(RuntimeError, match="without writing"):
        execute_repair(
            issue=issue,
            worktree_path=worktree_path,
            config=AppConfig(),
            process_runner=fake_runner,
            pr_branch="issue-1",
            expected_head="abc123",
            repair_agent="codex",
        )

    commands = [tuple(c) for c in fake_runner.calls]
    assert ("git", "push", "origin", "issue-1") not in commands


def test_execute_repair_uses_configured_agent_and_passes_findings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """修复执行者按入参解析，且共享修复提示词里带着本轮 findings。"""
    issue = IssueSummary(number=1, title="T", url="U", body="B", labels=())
    worktree_path = tmp_path / "repair-findings"
    worktree_path.mkdir()
    request_path = worktree_path / ".agent-runner" / "commit-request.json"
    request_path.parent.mkdir(parents=True, exist_ok=True)
    request_path.write_text(
        json.dumps({"commit_message": "repair commit"}),
        encoding="utf-8",
    )

    fake_runner = FakeProcessRunner(
        responses={
            ("git", "rev-parse", "HEAD"): CommandResult(
                command=("git", "rev-parse", "HEAD"), return_code=0, stdout="abc123\n", stderr=""
            ),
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
            ("git", "commit", "-m", "repair commit"): CommandResult(
                command=("git", "commit", "-m", "repair commit"),
                return_code=0,
                stdout="",
                stderr="",
            ),
        }
    )
    recorded_calls: list[dict[str, object]] = []

    def _record_run_agent(agent_name, prompt, worktree, process_runner, **kwargs):
        recorded_calls.append({"agent_name": agent_name, "prompt": prompt})
        return CommandResult(command=("noop",), return_code=0, stdout="", stderr="")

    monkeypatch.setattr(
        "backend.core.use_cases.pr_supervisor_repair.run_agent_with_prompt",
        _record_run_agent,
    )

    execute_repair(
        issue=issue,
        worktree_path=worktree_path,
        config=AppConfig(runner=RunnerConfig(verification_commands=("just test",))),
        process_runner=fake_runner,
        pr_branch="issue-1",
        expected_head="abc123",
        repair_agent="claude",
        findings=(
            FindingDetail(severity="high", title="Prompt finding title", file="a.py", line=7),
        ),
    )

    assert recorded_calls[0]["agent_name"] == "claude"
    assert "Prompt finding title" in str(recorded_calls[0]["prompt"])
    assert ("git", "commit", "-m", "repair commit") in [tuple(c) for c in fake_runner.calls]


def test_run_post_pr_supervisor_cycle_writes_comment() -> None:
    """Supervisor cycle should write a result comment to the Issue."""
    issue = IssueSummary(number=1, title="T", url="U", body="B", labels=())
    fake_client = FakeGitHubClient()
    fake_client._remote_base_sha = "def456"
    fake_runner = FakeProcessRunner()
    pr_context = PullRequestContext(
        pr_url="https://github.com/example/repo/pull/1",
        branch="issue-1",
        head_sha="abc123",
        base_sha="def456",
    )

    run_post_pr_supervisor_cycle(
        issue=issue,
        worktree_path=Path("."),
        config=AppConfig(),
        github_client=fake_client,
        process_runner=fake_runner,
        pr_context=pr_context,
        supervisor_agent="codex",
        cycle=1,
    )

    comment_calls = [c for c in fake_client.calls if c["method"] == "comment_issue"]
    assert len(comment_calls) == 1
    assert "<!-- kc:event" in comment_calls[0]["body"]
    assert "phase=post_pr_supervisor" in comment_calls[0]["body"]
    marker = parse_latest_event_marker([comment_calls[0]["body"]])
    assert marker is not None
    assert marker.base_sha == "def456"
    assert marker.issue_comments_count == 1
    # 空 stdout 触发 fail-closed；最终 action 必须随 marker 记录，
    # 供下一轮 review pass 识别 mark_failed 结局
    assert marker.action == "mark_failed"


def test_run_post_pr_supervisor_cycle_parses_action() -> None:
    """Supervisor cycle should parse agent output into an action result."""
    issue = IssueSummary(number=1, title="T", url="U", body="B", labels=())
    fake_client = FakeGitHubClient()

    class _ActionRunner(FakeProcessRunner):
        def __init__(self) -> None:
            super().__init__()
            self.agent_capture_output: list[bool] = []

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
            if tuple(command)[:1] == ("codex",):
                self.calls.append(list(command))
                self.agent_capture_output.append(capture_output)
                return CommandResult(
                    command=tuple(command),
                    return_code=0,
                    stdout=('{"action": "approve_for_human_review", "summary": "LGTM"}')
                    if capture_output
                    else "",
                    stderr="",
                )
            return super().run(
                command,
                cwd=cwd,
                check=check,
                timeout=timeout,
                capture_output=capture_output,
            )

    fake_runner = _ActionRunner()
    pr_context = PullRequestContext(
        pr_url="https://github.com/example/repo/pull/1",
        branch="issue-1",
        head_sha="abc123",
        base_sha="def456",
    )

    result = run_post_pr_supervisor_cycle(
        issue=issue,
        worktree_path=Path("."),
        config=AppConfig(),
        github_client=fake_client,
        process_runner=fake_runner,
        pr_context=pr_context,
        supervisor_agent="codex",
        cycle=1,
    )

    assert result.action == "approve_for_human_review"
    assert result.summary == "LGTM"
    assert fake_runner.agent_capture_output == [True]


class _CrashingAgentRunner(FakeProcessRunner):
    """Fake runner whose agent invocations crash a configurable number of times."""

    def __init__(
        self,
        *,
        crash_count: int,
        crash_stdout: str = "API Error: 400 Invalid request Error",
        success_stdout: str = ('{"action": "approve_for_human_review", "summary": "LGTM"}'),
    ) -> None:
        super().__init__()
        self.crash_count = crash_count
        self.crash_stdout = crash_stdout
        self.success_stdout = success_stdout
        self.agent_attempts = 0

    def run(
        self,
        command,
        *,
        cwd,
        check=True,
        timeout=None,
        capture_output=True,
        input_text: str | None = None,
        label=None,
        output_protocol=None,
        attempt_key: str | None = None,
    ):
        if tuple(command)[:1] == ("codex",):
            self.calls.append(list(command))
            self.agent_attempts += 1
            if self.agent_attempts <= self.crash_count:
                raise subprocess.CalledProcessError(
                    returncode=1,
                    cmd=list(command),
                    output=self.crash_stdout,
                    stderr="",
                )
            return CommandResult(
                command=tuple(command),
                return_code=0,
                stdout=self.success_stdout if capture_output else "",
                stderr="",
            )
        return super().run(
            command,
            cwd=cwd,
            check=check,
            timeout=timeout,
            capture_output=capture_output,
            input_text=input_text,
        )


def _make_supervised_pr_context() -> PullRequestContext:
    return PullRequestContext(
        pr_url="https://github.com/example/repo/pull/1",
        branch="issue-1",
        head_sha="abc123",
        base_sha="def456",
    )


def _patch_supervisor_sleep(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Replace the supervisor backoff sleep and record requested delays."""
    sleep_delays: list[int] = []
    monkeypatch.setattr(
        "backend.core.use_cases.pr_supervisor.time.sleep",
        lambda seconds: sleep_delays.append(seconds),
    )
    return sleep_delays


def test_run_post_pr_supervisor_cycle_retries_after_agent_crash(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An agent crash without a JSON decision should retry within the cycle."""
    issue = IssueSummary(number=1, title="T", url="U", body="B", labels=())
    fake_client = FakeGitHubClient()
    fake_runner = _CrashingAgentRunner(crash_count=1)
    sleep_delays = _patch_supervisor_sleep(monkeypatch)

    result = run_post_pr_supervisor_cycle(
        issue=issue,
        worktree_path=Path("."),
        config=AppConfig(),
        github_client=fake_client,
        process_runner=fake_runner,
        pr_context=_make_supervised_pr_context(),
        supervisor_agent="codex",
        cycle=1,
    )

    assert result.action == "approve_for_human_review"
    assert result.summary == "LGTM"
    assert fake_runner.agent_attempts == 2
    assert sleep_delays == [30]


def test_run_post_pr_supervisor_cycle_marks_failed_after_crash_retries(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Exhausted crash retries should mark failed with an infrastructure reason."""
    issue = IssueSummary(number=1, title="T", url="U", body="B", labels=())
    fake_client = FakeGitHubClient()
    fake_runner = _CrashingAgentRunner(crash_count=10)
    sleep_delays = _patch_supervisor_sleep(monkeypatch)
    # 关掉跨 agent 回退，聚焦"同 agent 重试预算耗尽即 mark_failed"这一条语义；
    # 换人行为由 test_run_post_pr_supervisor_cycle_advances_* 覆盖。
    config = AppConfig(runner=RunnerConfig(agent_fallback_order=()))

    result = run_post_pr_supervisor_cycle(
        issue=issue,
        worktree_path=Path("."),
        config=config,
        github_client=fake_client,
        process_runner=fake_runner,
        pr_context=_make_supervised_pr_context(),
        supervisor_agent="codex",
        cycle=1,
    )

    assert result.action == "mark_failed"
    assert "infrastructure failure" in result.summary
    # 默认 max_agent_crash_retries=5：首次执行 + 5 次重试 = 6 次尝试
    assert fake_runner.agent_attempts == 6
    # 指数退避从 30s 翻倍；最后一次尝试失败后不再等待
    assert sleep_delays == [30, 60, 120, 240, 480]


def test_run_post_pr_supervisor_cycle_crash_backoff_caps_at_max(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Backoff delays must double from the initial value and cap at the maximum."""
    issue = IssueSummary(number=1, title="T", url="U", body="B", labels=())
    fake_client = FakeGitHubClient()
    fake_runner = _CrashingAgentRunner(crash_count=10)
    sleep_delays = _patch_supervisor_sleep(monkeypatch)
    # 单候选，隔离退避/封顶语义（换人不影响本用例的 codex 退避序列）。
    config = AppConfig(runner=RunnerConfig(agent_fallback_order=()))
    config = replace(
        config,
        post_pr_supervisor=replace(
            config.post_pr_supervisor,
            max_agent_crash_retries=7,
        ),
    )

    result = run_post_pr_supervisor_cycle(
        issue=issue,
        worktree_path=Path("."),
        config=config,
        github_client=fake_client,
        process_runner=fake_runner,
        pr_context=_make_supervised_pr_context(),
        supervisor_agent="codex",
        cycle=1,
    )

    assert result.action == "mark_failed"
    assert fake_runner.agent_attempts == 8
    # 30 * 2**6 = 1920 超出上限，被封顶为 600
    assert sleep_delays == [30, 60, 120, 240, 480, 600, 600]


def test_run_post_pr_supervisor_cycle_uses_decision_from_crashed_agent() -> None:
    """A non-zero exit that still printed a JSON decision must use it, no retry."""
    issue = IssueSummary(number=1, title="T", url="U", body="B", labels=())
    fake_client = FakeGitHubClient()
    fake_runner = _CrashingAgentRunner(
        crash_count=10,
        crash_stdout=('```json\n{"action": "wait_for_checks", "summary": "checks pending"}\n```'),
    )

    result = run_post_pr_supervisor_cycle(
        issue=issue,
        worktree_path=Path("."),
        config=AppConfig(),
        github_client=fake_client,
        process_runner=fake_runner,
        pr_context=_make_supervised_pr_context(),
        supervisor_agent="codex",
        cycle=1,
    )

    assert result.action == "wait_for_checks"
    assert fake_runner.agent_attempts == 1


def test_run_post_pr_supervisor_cycle_clean_exit_garbage_fails_without_retry() -> None:
    """A clean agent exit with unparseable output keeps fail-closed, no retry."""
    issue = IssueSummary(number=1, title="T", url="U", body="B", labels=())
    fake_client = FakeGitHubClient()
    fake_runner = _CrashingAgentRunner(
        crash_count=0,
        success_stdout="I could not decide, sorry.",
    )

    result = run_post_pr_supervisor_cycle(
        issue=issue,
        worktree_path=Path("."),
        config=AppConfig(),
        github_client=fake_client,
        process_runner=fake_runner,
        pr_context=_make_supervised_pr_context(),
        supervisor_agent="codex",
        cycle=1,
    )

    assert result.action == "mark_failed"
    assert "not parseable JSON" in result.summary
    assert fake_runner.agent_attempts == 1


def test_build_conflict_resolution_prompt_includes_context() -> None:
    """Conflict resolution prompt should include issue, branch, head, and files."""
    issue = IssueSummary(
        number=42,
        title="Fix bug",
        url="https://github.com/example/repo/issues/42",
        body="B",
        labels=(),
    )
    prompt = build_conflict_resolution_prompt(
        issue=issue,
        pr_branch="issue-42",
        expected_head="abc123",
        conflicted_files=["src/a.py", "src/b.py"],
    )
    assert "Issue #42: Fix bug" in prompt
    assert "issue-42" in prompt
    assert "abc123" in prompt
    assert "src/a.py" in prompt
    assert "src/b.py" in prompt
    assert ".agent-runner/commit-request.json" in prompt


def test_execute_rebase_resolves_conflict_via_agent(tmp_path: Path) -> None:
    """Rebase conflict should be resolved by agent, then continue, verify, and push."""
    import json

    issue = IssueSummary(number=1, title="T", url="U", body="B", labels=())
    worktree_path = tmp_path / "wt"
    worktree_path.mkdir()
    request_path = worktree_path / ".agent-runner" / "commit-request.json"
    request_path.parent.mkdir(parents=True, exist_ok=True)
    request_path.write_text(
        json.dumps({"commit_message": "resolve conflict"}),
        encoding="utf-8",
    )

    fake_runner = FakeProcessRunner(
        responses={
            ("git", "rev-parse", "HEAD"): CommandResult(
                command=("git", "rev-parse", "HEAD"),
                return_code=0,
                stdout="abc123\n",
                stderr="",
            ),
            ("git", "branch", "--show-current"): CommandResult(
                command=("git", "branch", "--show-current"),
                return_code=0,
                stdout="issue-1\n",
                stderr="",
            ),
            ("git", "fetch", "origin", "main"): CommandResult(
                command=("git", "fetch", "origin", "main"),
                return_code=0,
                stdout="",
                stderr="",
            ),
            ("git", "rebase", "origin/main"): CommandResult(
                command=("git", "rebase", "origin/main"),
                return_code=1,
                stdout="",
                stderr="CONFLICT",
            ),
            ("git", "diff", "--name-only", "--diff-filter=U"): CommandResult(
                command=("git", "diff", "--name-only", "--diff-filter=U"),
                return_code=0,
                stdout="file.py\n",
                stderr="",
            ),
            ("git", "status", "--porcelain"): CommandResult(
                command=("git", "status", "--porcelain"),
                return_code=0,
                stdout=" M file.py\n",
                stderr="",
            ),
            ("git", "-c", "core.editor=true", "rebase", "--continue"): CommandResult(
                command=("git", "-c", "core.editor=true", "rebase", "--continue"),
                return_code=0,
                stdout="",
                stderr="",
            ),
            ("git", "push", "--force-with-lease", "origin", "issue-1"): CommandResult(
                command=("git", "push", "--force-with-lease", "origin", "issue-1"),
                return_code=0,
                stdout="",
                stderr="",
            ),
        }
    )
    config = AppConfig()
    execute_rebase(
        issue=issue,
        worktree_path=worktree_path,
        config=config,
        process_runner=fake_runner,
        pr_branch="issue-1",
        expected_head="abc123",
        supervisor_agent="codex",
    )
    commands = [tuple(c) for c in fake_runner.calls]
    assert ("git", "-c", "core.editor=true", "rebase", "--continue") in commands
    assert ("git", "push", "--force-with-lease", "origin", "issue-1") in commands


def test_execute_rebase_conflict_exhaustion(tmp_path: Path) -> None:
    """Rebase conflict resolution should exhaust and abort after max attempts."""
    issue = IssueSummary(number=1, title="T", url="U", body="B", labels=())
    worktree_path = tmp_path / "wt"
    worktree_path.mkdir()

    fake_runner = FakeProcessRunner(
        responses={
            ("git", "rev-parse", "HEAD"): CommandResult(
                command=("git", "rev-parse", "HEAD"),
                return_code=0,
                stdout="abc123\n",
                stderr="",
            ),
            ("git", "branch", "--show-current"): CommandResult(
                command=("git", "branch", "--show-current"),
                return_code=0,
                stdout="issue-1\n",
                stderr="",
            ),
            ("git", "fetch", "origin", "main"): CommandResult(
                command=("git", "fetch", "origin", "main"),
                return_code=0,
                stdout="",
                stderr="",
            ),
            ("git", "rebase", "origin/main"): CommandResult(
                command=("git", "rebase", "origin/main"),
                return_code=1,
                stdout="",
                stderr="CONFLICT",
            ),
            ("git", "diff", "--name-only", "--diff-filter=U"): CommandResult(
                command=("git", "diff", "--name-only", "--diff-filter=U"),
                return_code=0,
                stdout="file.py\n",
                stderr="",
            ),
            ("git", "status", "--porcelain"): CommandResult(
                command=("git", "status", "--porcelain"),
                return_code=0,
                stdout="",
                stderr="",
            ),
            ("git", "-c", "core.editor=true", "rebase", "--continue"): CommandResult(
                command=("git", "-c", "core.editor=true", "rebase", "--continue"),
                return_code=1,
                stdout="",
                stderr="still conflicted",
            ),
            ("git", "rebase", "--abort"): CommandResult(
                command=("git", "rebase", "--abort"),
                return_code=0,
                stdout="",
                stderr="",
            ),
        }
    )
    from backend.core.shared.models.agent_runner import PostPrSupervisorConfig

    config = AppConfig(post_pr_supervisor=PostPrSupervisorConfig(max_repair_attempts=2))
    with pytest.raises(RuntimeError, match="exhausted"):
        execute_rebase(
            issue=issue,
            worktree_path=worktree_path,
            config=config,
            process_runner=fake_runner,
            pr_branch="issue-1",
            expected_head="abc123",
            supervisor_agent="codex",
        )
    commands = [tuple(c) for c in fake_runner.calls]
    assert ("git", "rebase", "--abort") in commands
    assert commands.count(("git", "-c", "core.editor=true", "rebase", "--continue")) == 2


def test_execute_rebase_conflict_agent_no_commit_request(tmp_path: Path) -> None:
    """Agent that changes files without writing commit request should raise immediately."""
    issue = IssueSummary(number=1, title="T", url="U", body="B", labels=())
    worktree_path = tmp_path / "wt"
    worktree_path.mkdir()

    fake_runner = FakeProcessRunner(
        responses={
            ("git", "rev-parse", "HEAD"): CommandResult(
                command=("git", "rev-parse", "HEAD"),
                return_code=0,
                stdout="abc123\n",
                stderr="",
            ),
            ("git", "branch", "--show-current"): CommandResult(
                command=("git", "branch", "--show-current"),
                return_code=0,
                stdout="issue-1\n",
                stderr="",
            ),
            ("git", "fetch", "origin", "main"): CommandResult(
                command=("git", "fetch", "origin", "main"),
                return_code=0,
                stdout="",
                stderr="",
            ),
            ("git", "rebase", "origin/main"): CommandResult(
                command=("git", "rebase", "origin/main"),
                return_code=1,
                stdout="",
                stderr="CONFLICT",
            ),
            ("git", "diff", "--name-only", "--diff-filter=U"): CommandResult(
                command=("git", "diff", "--name-only", "--diff-filter=U"),
                return_code=0,
                stdout="file.py\n",
                stderr="",
            ),
            ("git", "status", "--porcelain"): CommandResult(
                command=("git", "status", "--porcelain"),
                return_code=0,
                stdout=" M file.py\n",
                stderr="",
            ),
        }
    )
    config = AppConfig()
    with pytest.raises(RuntimeError, match="without writing"):
        execute_rebase(
            issue=issue,
            worktree_path=worktree_path,
            config=config,
            process_runner=fake_runner,
            pr_branch="issue-1",
            expected_head="abc123",
            supervisor_agent="codex",
        )
    commands = [tuple(c) for c in fake_runner.calls]
    assert ("git", "rebase", "--abort") not in commands
    assert ("git", "-c", "core.editor=true", "rebase", "--continue") not in commands


def test_dirty_worktree_before_supervisor_stash_fails_blocked(tmp_path: Path) -> None:
    """When auto-stash fails, dirty worktree still moves the Issue to blocked."""
    from backend.core.use_cases.agent_runner_supervisor import (
        start_published_pr_supervision,
    )

    issue = IssueSummary(number=1, title="T", url="U", body="B", labels=())
    worktree_path = tmp_path / "wt"
    worktree_path.mkdir()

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
                "kc: auto-stash before supervisor cycle 1",
            ): CommandResult(
                command=(
                    "git",
                    "stash",
                    "push",
                    "-u",
                    "-m",
                    "kc: auto-stash before supervisor cycle 1",
                ),
                return_code=1,
                stdout="",
                stderr="stash failed",
            ),
        }
    )
    fake_client = FakeGitHubClient()
    pr_context = PullRequestContext(
        pr_url="https://github.com/example/repo/pull/1",
        branch="issue-1",
        head_sha="abc123",
        base_sha="def456",
    )
    config = AppConfig()
    fake_client._issue_labels[issue.number] = ("agent/supervising",)

    start_published_pr_supervision(
        issue=issue,
        worktree_path=worktree_path,
        config=config,
        github_client=fake_client,
        process_runner=fake_runner,
        pr_context=pr_context,
        supervisor_agent="codex",
    )

    # Should move to blocked, not review
    blocked_calls = [
        c
        for c in fake_client.calls
        if c["method"] == "edit_issue_labels" and config.labels.blocked in c.get("add", [])
    ]
    assert len(blocked_calls) == 1
    assert config.labels.supervising in blocked_calls[0]["remove"]

    comment_calls = [c for c in fake_client.calls if c["method"] == "comment_issue"]
    assert len(comment_calls) == 1
    assert "dirty_worktree_before_supervisor" in comment_calls[0]["body"]


def test_dirty_worktree_before_supervisor_auto_stash_and_approve(
    tmp_path: Path,
) -> None:
    """Dirty worktree is auto-stashed, supervisor approves, and changes are restored."""
    from backend.core.use_cases.agent_runner_supervisor import (
        start_published_pr_supervision,
    )

    issue = IssueSummary(number=1, title="T", url="U", body="B", labels=())
    worktree_path = tmp_path / "wt"
    worktree_path.mkdir()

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
            inactivity_timeout: int | None = None,
            attempt_key: str | None = None,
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
            if command_tuple[:1] == ("codex",):
                return CommandResult(
                    command_tuple,
                    0,
                    '{"action": "approve_for_human_review", "summary": "LGTM"}',
                    "",
                )
            return super().run(
                command,
                cwd=cwd,
                check=check,
                timeout=timeout,
                capture_output=capture_output,
            )

    fake_runner = _StashThenApproveRunner()
    fake_client = FakeGitHubClient()
    pr_context = PullRequestContext(
        pr_url="https://github.com/example/repo/pull/1",
        branch="issue-1",
        head_sha="abc123",
        base_sha="def456",
    )
    config = AppConfig()
    fake_client._issue_labels[issue.number] = ("agent/supervising",)

    start_published_pr_supervision(
        issue=issue,
        worktree_path=worktree_path,
        config=config,
        github_client=fake_client,
        process_runner=fake_runner,
        pr_context=pr_context,
        supervisor_agent="codex",
    )

    review_calls = [
        c
        for c in fake_client.calls
        if c["method"] == "edit_issue_labels" and config.labels.review in c.get("add", [])
    ]
    assert len(review_calls) == 1
    assert config.labels.supervising in review_calls[0]["remove"]

    comment_calls = [c for c in fake_client.calls if c["method"] == "comment_issue"]
    assert any("dirty_worktree_auto_stashed" in c["body"] for c in comment_calls)
    assert any("approve_for_human_review" in c["body"] for c in comment_calls)

    # Stash and pop should both have been invoked
    commands = [tuple(c) for c in fake_runner.calls]
    assert (
        "git",
        "stash",
        "push",
        "-u",
        "-m",
        "kc: auto-stash before supervisor cycle 1",
    ) in commands
    assert ("git", "stash", "pop") in commands


def test_dirty_worktree_after_approve_blocks_review(tmp_path: Path) -> None:
    """Read-only supervisor leaving uncommitted changes must not enter review."""
    from backend.core.use_cases.agent_runner_supervisor import (
        start_published_pr_supervision,
    )

    issue = IssueSummary(number=1, title="T", url="U", body="B", labels=())
    worktree_path = tmp_path / "wt"
    worktree_path.mkdir()

    class _DirtyAfterApproveRunner(FakeProcessRunner):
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
            inactivity_timeout: int | None = None,
            attempt_key: str | None = None,
        ):
            command_tuple = tuple(command)
            self.calls.append(list(command))
            if command_tuple == ("git", "status", "--porcelain"):
                self._status_calls += 1
                # First call (before supervisor): clean
                # Second call (after approve): dirty
                stdout = "" if self._status_calls == 1 else " M file.py\n"
                return CommandResult(command_tuple, 0, stdout, "")
            if command_tuple[:1] == ("codex",):
                return CommandResult(
                    command_tuple,
                    0,
                    '{"action": "approve_for_human_review", "summary": "LGTM"}',
                    "",
                )
            return super().run(
                command,
                cwd=cwd,
                check=check,
                timeout=timeout,
                capture_output=capture_output,
            )

    fake_runner = _DirtyAfterApproveRunner()
    fake_client = FakeGitHubClient()
    pr_context = PullRequestContext(
        pr_url="https://github.com/example/repo/pull/1",
        branch="issue-1",
        head_sha="abc123",
        base_sha="def456",
    )
    config = AppConfig()
    fake_client._issue_labels[issue.number] = ("agent/supervising",)

    start_published_pr_supervision(
        issue=issue,
        worktree_path=worktree_path,
        config=config,
        github_client=fake_client,
        process_runner=fake_runner,
        pr_context=pr_context,
        supervisor_agent="codex",
    )

    # Should move to blocked, not review
    blocked_calls = [
        c
        for c in fake_client.calls
        if c["method"] == "edit_issue_labels" and config.labels.blocked in c.get("add", [])
    ]
    assert len(blocked_calls) == 1
    assert config.labels.supervising in blocked_calls[0]["remove"]

    comment_calls = [c for c in fake_client.calls if c["method"] == "comment_issue"]
    assert len(comment_calls) == 2  # supervisor result + dirty guard
    assert any("dirty_read_only_supervisor" in c["body"] for c in comment_calls)


def test_supervisor_loop_waits_for_pending_checks_once(tmp_path: Path) -> None:
    """An agent-chosen wait_for_checks keeps supervising and writes one audit comment."""
    from backend.core.use_cases.agent_runner_supervisor import (
        start_published_pr_supervision,
    )

    issue = IssueSummary(
        number=1,
        title="T",
        url="U",
        body="B",
        labels=("agent/supervising",),
    )
    worktree_path = tmp_path / "wt"
    worktree_path.mkdir()

    class _WaitRunner(FakeProcessRunner):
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
            inactivity_timeout: int | None = None,
            attempt_key: str | None = None,
        ):
            command_tuple = tuple(command)
            self.calls.append(list(command))
            if command_tuple == ("git", "status", "--porcelain"):
                return CommandResult(command_tuple, 0, "", "")
            if command_tuple[:1] == ("codex",):
                return CommandResult(
                    command_tuple,
                    0,
                    '{"action": "wait_for_checks", "summary": "checks still running"}',
                    "",
                )
            return super().run(
                command,
                cwd=cwd,
                check=check,
                timeout=timeout,
                capture_output=capture_output,
            )

    fake_runner = _WaitRunner()
    fake_client = FakeGitHubClient()
    fake_client._issue_labels[issue.number] = issue.labels
    pr_context = PullRequestContext(
        pr_url="https://github.com/example/repo/pull/1",
        branch="issue-1",
        head_sha="abc123",
        base_sha="def456",
        checks_state="PENDING",
        checks_summary=("ci/build (status=IN_PROGRESS)",),
    )

    start_published_pr_supervision(
        issue=issue,
        worktree_path=worktree_path,
        config=AppConfig(),
        github_client=fake_client,
        process_runner=fake_runner,
        pr_context=pr_context,
        supervisor_agent="codex",
    )

    comment_calls = [c for c in fake_client.calls if c["method"] == "comment_issue"]
    assert len(comment_calls) == 1
    assert "Action: wait_for_checks" in comment_calls[0]["body"]
    assert "checks still running" in comment_calls[0]["body"]

    label_calls = [c for c in fake_client.calls if c["method"] == "edit_issue_labels"]
    assert label_calls == []


def test_supervisor_loop_keeps_agent_approval_under_failed_checks(tmp_path: Path) -> None:
    """FAILURE checks must not stop an agent approval from entering review.

    rv-2 端到端接线：agent JSON 决策 -> 生产守卫 -> review_once/repair loop
    动作分发，全程不得按 checks 状态改写。
    """
    from backend.core.use_cases.agent_runner_supervisor import (
        start_published_pr_supervision,
    )

    issue = IssueSummary(
        number=1,
        title="T",
        url="U",
        body="B",
        labels=("agent/supervising",),
    )
    worktree_path = tmp_path / "wt"
    worktree_path.mkdir()

    class _ApproveRunner(FakeProcessRunner):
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
            inactivity_timeout: int | None = None,
            attempt_key: str | None = None,
        ):
            command_tuple = tuple(command)
            self.calls.append(list(command))
            if command_tuple == ("git", "status", "--porcelain"):
                return CommandResult(command_tuple, 0, "", "")
            if command_tuple[:1] == ("codex",):
                return CommandResult(
                    command_tuple,
                    0,
                    '{"action": "approve_for_human_review", '
                    '"summary": "remote CI did not run; unverified"}',
                    "",
                )
            return super().run(
                command,
                cwd=cwd,
                check=check,
                timeout=timeout,
                capture_output=capture_output,
            )

    fake_runner = _ApproveRunner()
    fake_client = FakeGitHubClient()
    fake_client._issue_labels[issue.number] = issue.labels
    pr_context = PullRequestContext(
        pr_url="https://github.com/example/repo/pull/1",
        branch="issue-1",
        head_sha="abc123",
        base_sha="def456",
        mergeable=True,
        checks_state="FAILURE",
        checks_summary=("ci/build (status=COMPLETED, conclusion=FAILURE)",),
    )

    start_published_pr_supervision(
        issue=issue,
        worktree_path=worktree_path,
        config=AppConfig(),
        github_client=fake_client,
        process_runner=fake_runner,
        pr_context=pr_context,
        supervisor_agent="codex",
    )

    review_calls = [
        c
        for c in fake_client.calls
        if c["method"] == "edit_issue_labels" and AppConfig().labels.review in c.get("add", [])
    ]
    assert len(review_calls) == 1
    comment_calls = [c for c in fake_client.calls if c["method"] == "comment_issue"]
    assert any("Action: approve_for_human_review" in c["body"] for c in comment_calls)


def test_supervisor_loop_keeps_agent_approval_under_pending_checks(tmp_path: Path) -> None:
    """PENDING checks must not rewrite an agent approval into wait_for_checks."""
    from backend.core.use_cases.agent_runner_supervisor import (
        start_published_pr_supervision,
    )

    issue = IssueSummary(
        number=1,
        title="T",
        url="U",
        body="B",
        labels=("agent/supervising",),
    )
    worktree_path = tmp_path / "wt"
    worktree_path.mkdir()

    class _ApproveRunner(FakeProcessRunner):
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
            inactivity_timeout: int | None = None,
            attempt_key: str | None = None,
        ):
            command_tuple = tuple(command)
            self.calls.append(list(command))
            if command_tuple == ("git", "status", "--porcelain"):
                return CommandResult(command_tuple, 0, "", "")
            if command_tuple[:1] == ("codex",):
                return CommandResult(
                    command_tuple,
                    0,
                    '{"action": "approve_for_human_review", "summary": "LGTM"}',
                    "",
                )
            return super().run(
                command,
                cwd=cwd,
                check=check,
                timeout=timeout,
                capture_output=capture_output,
            )

    fake_runner = _ApproveRunner()
    fake_client = FakeGitHubClient()
    fake_client._issue_labels[issue.number] = issue.labels
    pr_context = PullRequestContext(
        pr_url="https://github.com/example/repo/pull/1",
        branch="issue-1",
        head_sha="abc123",
        base_sha="def456",
        mergeable=True,
        checks_state="PENDING",
        checks_summary=("ci/build (status=IN_PROGRESS)",),
    )

    start_published_pr_supervision(
        issue=issue,
        worktree_path=worktree_path,
        config=AppConfig(),
        github_client=fake_client,
        process_runner=fake_runner,
        pr_context=pr_context,
        supervisor_agent="codex",
    )

    review_calls = [
        c
        for c in fake_client.calls
        if c["method"] == "edit_issue_labels" and AppConfig().labels.review in c.get("add", [])
    ]
    assert len(review_calls) == 1


def test_execute_rebase_allows_detached_head_when_active_rebase_target_matches(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Detached HEAD during rebase is allowed when metadata confirms target branch."""
    import json

    issue = IssueSummary(number=1, title="T", url="U", body="B", labels=())
    worktree_path = tmp_path / "wt"
    worktree_path.mkdir()
    request_path = worktree_path / ".agent-runner" / "commit-request.json"
    request_path.parent.mkdir(parents=True, exist_ok=True)
    request_path.write_text(
        json.dumps({"commit_message": "resolve conflict"}),
        encoding="utf-8",
    )

    rebase_merge_dir = worktree_path / ".git" / "rebase-merge"
    rebase_merge_dir.mkdir(parents=True, exist_ok=True)
    head_name_path = rebase_merge_dir / "head-name"
    head_name_path.write_text("refs/heads/issue-1", encoding="utf-8")

    class _DetachedHeadRunner(FakeProcessRunner):
        def __init__(self, worktree_path: Path, responses: dict) -> None:
            super().__init__(responses=responses)
            self._worktree_path = worktree_path
            self._branch_show_current_calls = 0

        def run(
            self,
            command,
            *,
            cwd,
            check=True,
            timeout=None,
            capture_output=True,
            input_text=None,
            output_protocol=None,
            attempt_key: str | None = None,
        ):
            command_tuple = tuple(command)
            if command_tuple == ("git", "branch", "--show-current"):
                self._branch_show_current_calls += 1
                self.calls.append(list(command))
                self.input_texts.append(input_text)
                if self._branch_show_current_calls == 1:
                    return CommandResult(command_tuple, 0, "issue-1\n", "")
                return CommandResult(command_tuple, 0, "", "")

            if command_tuple == (
                "git",
                "rev-parse",
                "--git-path",
                "rebase-merge/head-name",
            ):
                self.calls.append(list(command))
                self.input_texts.append(input_text)
                head_name_path = self._worktree_path / ".git" / "rebase-merge" / "head-name"
                return CommandResult(command_tuple, 0, str(head_name_path) + "\n", "")

            return super().run(
                command,
                cwd=cwd,
                check=check,
                timeout=timeout,
                capture_output=capture_output,
                input_text=input_text,
            )

    fake_runner = _DetachedHeadRunner(
        worktree_path=worktree_path,
        responses={
            ("git", "rev-parse", "HEAD"): CommandResult(
                command=("git", "rev-parse", "HEAD"),
                return_code=0,
                stdout="abc123\n",
                stderr="",
            ),
            ("git", "fetch", "origin", "main"): CommandResult(
                command=("git", "fetch", "origin", "main"),
                return_code=0,
                stdout="",
                stderr="",
            ),
            ("git", "rebase", "origin/main"): CommandResult(
                command=("git", "rebase", "origin/main"),
                return_code=1,
                stdout="",
                stderr="CONFLICT (content): Merge conflict in file.py\n",
            ),
            ("git", "diff", "--name-only", "--diff-filter=U"): CommandResult(
                command=("git", "diff", "--name-only", "--diff-filter=U"),
                return_code=0,
                stdout="file.py\n",
                stderr="",
            ),
            ("git", "status", "--porcelain"): CommandResult(
                command=("git", "status", "--porcelain"),
                return_code=0,
                stdout=" M file.py\n",
                stderr="",
            ),
            ("git", "add", "-A"): CommandResult(
                command=("git", "add", "-A"),
                return_code=0,
                stdout="",
                stderr="",
            ),
            ("git", "-c", "core.editor=true", "rebase", "--continue"): CommandResult(
                command=("git", "-c", "core.editor=true", "rebase", "--continue"),
                return_code=0,
                stdout="",
                stderr="",
            ),
            ("git", "push", "--force-with-lease", "origin", "issue-1"): CommandResult(
                command=("git", "push", "--force-with-lease", "origin", "issue-1"),
                return_code=0,
                stdout="",
                stderr="",
            ),
        },
    )

    monkeypatch.setattr(
        "backend.core.use_cases.pr_supervisor.run_agent_with_prompt",
        _noop_run_agent,
    )

    config = AppConfig(
        post_pr_supervisor=PostPrSupervisorConfig(max_repair_attempts=1),
        runner=RunnerConfig(verification_commands=()),
    )
    execute_rebase(
        issue=issue,
        worktree_path=worktree_path,
        config=config,
        process_runner=fake_runner,
        pr_branch="issue-1",
        expected_head="abc123",
        supervisor_agent="codex",
    )
    commands = [tuple(c) for c in fake_runner.calls]
    assert ("git", "-c", "core.editor=true", "rebase", "--continue") in commands
    assert ("git", "push", "--force-with-lease", "origin", "issue-1") in commands
    assert ("git", "commit", "-m", "resolve conflict") not in commands
    assert ("git", "rebase", "--abort") not in commands


def test_execute_rebase_rejects_mismatched_active_rebase_target(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Detached HEAD with mismatched rebase metadata must raise immediately."""
    import json

    issue = IssueSummary(number=1, title="T", url="U", body="B", labels=())
    worktree_path = tmp_path / "wt"
    worktree_path.mkdir()
    request_path = worktree_path / ".agent-runner" / "commit-request.json"
    request_path.parent.mkdir(parents=True, exist_ok=True)
    request_path.write_text(
        json.dumps({"commit_message": "resolve conflict"}),
        encoding="utf-8",
    )

    rebase_merge_dir = worktree_path / ".git" / "rebase-merge"
    rebase_merge_dir.mkdir(parents=True, exist_ok=True)
    head_name_path = rebase_merge_dir / "head-name"
    head_name_path.write_text("refs/heads/issue-99", encoding="utf-8")

    class _MismatchedRunner(FakeProcessRunner):
        def __init__(self, worktree_path: Path, responses: dict) -> None:
            super().__init__(responses=responses)
            self._worktree_path = worktree_path
            self._branch_show_current_calls = 0

        def run(
            self,
            command,
            *,
            cwd,
            check=True,
            timeout=None,
            capture_output=True,
            input_text=None,
            output_protocol=None,
            attempt_key: str | None = None,
        ):
            command_tuple = tuple(command)
            if command_tuple == ("git", "branch", "--show-current"):
                self._branch_show_current_calls += 1
                self.calls.append(list(command))
                self.input_texts.append(input_text)
                if self._branch_show_current_calls == 1:
                    return CommandResult(command_tuple, 0, "issue-1\n", "")
                return CommandResult(command_tuple, 0, "", "")

            if command_tuple == (
                "git",
                "rev-parse",
                "--git-path",
                "rebase-merge/head-name",
            ):
                self.calls.append(list(command))
                self.input_texts.append(input_text)
                head_name_path = self._worktree_path / ".git" / "rebase-merge" / "head-name"
                return CommandResult(command_tuple, 0, str(head_name_path) + "\n", "")

            return super().run(
                command,
                cwd=cwd,
                check=check,
                timeout=timeout,
                capture_output=capture_output,
                input_text=input_text,
            )

    fake_runner = _MismatchedRunner(
        worktree_path=worktree_path,
        responses={
            ("git", "rev-parse", "HEAD"): CommandResult(
                command=("git", "rev-parse", "HEAD"),
                return_code=0,
                stdout="abc123\n",
                stderr="",
            ),
            ("git", "fetch", "origin", "main"): CommandResult(
                command=("git", "fetch", "origin", "main"),
                return_code=0,
                stdout="",
                stderr="",
            ),
            ("git", "rebase", "origin/main"): CommandResult(
                command=("git", "rebase", "origin/main"),
                return_code=1,
                stdout="",
                stderr="CONFLICT (content): Merge conflict in file.py\n",
            ),
            ("git", "diff", "--name-only", "--diff-filter=U"): CommandResult(
                command=("git", "diff", "--name-only", "--diff-filter=U"),
                return_code=0,
                stdout="file.py\n",
                stderr="",
            ),
        },
    )

    monkeypatch.setattr(
        "backend.core.use_cases.pr_supervisor.run_agent_with_prompt",
        _noop_run_agent,
    )

    config = AppConfig(
        post_pr_supervisor=PostPrSupervisorConfig(max_repair_attempts=1),
        runner=RunnerConfig(verification_commands=()),
    )
    with pytest.raises(
        RuntimeError,
        match="active rebase target 'issue-99' does not match expected PR branch 'issue-1'",
    ):
        execute_rebase(
            issue=issue,
            worktree_path=worktree_path,
            config=config,
            process_runner=fake_runner,
            pr_branch="issue-1",
            expected_head="abc123",
            supervisor_agent="codex",
        )
    commands = [tuple(c) for c in fake_runner.calls]
    assert ("git", "add", "-A") not in commands
    assert ("git", "-c", "core.editor=true", "rebase", "--continue") not in commands
    assert ("git", "push", "--force-with-lease", "origin", "issue-1") not in commands
    assert ("git", "rebase", "--abort") not in commands


def test_execute_rebase_rejects_unknown_active_rebase_target(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Detached HEAD with no rebase metadata must raise immediately."""
    import json

    issue = IssueSummary(number=1, title="T", url="U", body="B", labels=())
    worktree_path = tmp_path / "wt"
    worktree_path.mkdir()
    request_path = worktree_path / ".agent-runner" / "commit-request.json"
    request_path.parent.mkdir(parents=True, exist_ok=True)
    request_path.write_text(
        json.dumps({"commit_message": "resolve conflict"}),
        encoding="utf-8",
    )

    class _UnknownTargetRunner(FakeProcessRunner):
        def __init__(self, worktree_path: Path, responses: dict) -> None:
            super().__init__(responses=responses)
            self._worktree_path = worktree_path
            self._branch_show_current_calls = 0

        def run(
            self,
            command,
            *,
            cwd,
            check=True,
            timeout=None,
            capture_output=True,
            input_text=None,
            output_protocol=None,
            attempt_key: str | None = None,
        ):
            command_tuple = tuple(command)
            if command_tuple == ("git", "branch", "--show-current"):
                self._branch_show_current_calls += 1
                self.calls.append(list(command))
                self.input_texts.append(input_text)
                if self._branch_show_current_calls == 1:
                    return CommandResult(command_tuple, 0, "issue-1\n", "")
                return CommandResult(command_tuple, 0, "", "")

            if command_tuple == (
                "git",
                "rev-parse",
                "--git-path",
                "rebase-merge/head-name",
            ):
                self.calls.append(list(command))
                self.input_texts.append(input_text)
                nonexistent_path = self._worktree_path / ".git" / "rebase-merge" / "head-name"
                return CommandResult(command_tuple, 0, str(nonexistent_path) + "\n", "")

            if command_tuple == (
                "git",
                "rev-parse",
                "--git-path",
                "rebase-apply/head-name",
            ):
                self.calls.append(list(command))
                self.input_texts.append(input_text)
                nonexistent_path = self._worktree_path / ".git" / "rebase-apply" / "head-name"
                return CommandResult(command_tuple, 0, str(nonexistent_path) + "\n", "")

            return super().run(
                command,
                cwd=cwd,
                check=check,
                timeout=timeout,
                capture_output=capture_output,
                input_text=input_text,
            )

    fake_runner = _UnknownTargetRunner(
        worktree_path=worktree_path,
        responses={
            ("git", "rev-parse", "HEAD"): CommandResult(
                command=("git", "rev-parse", "HEAD"),
                return_code=0,
                stdout="abc123\n",
                stderr="",
            ),
            ("git", "fetch", "origin", "main"): CommandResult(
                command=("git", "fetch", "origin", "main"),
                return_code=0,
                stdout="",
                stderr="",
            ),
            ("git", "rebase", "origin/main"): CommandResult(
                command=("git", "rebase", "origin/main"),
                return_code=1,
                stdout="",
                stderr="CONFLICT (content): Merge conflict in file.py\n",
            ),
            ("git", "diff", "--name-only", "--diff-filter=U"): CommandResult(
                command=("git", "diff", "--name-only", "--diff-filter=U"),
                return_code=0,
                stdout="file.py\n",
                stderr="",
            ),
        },
    )

    monkeypatch.setattr(
        "backend.core.use_cases.pr_supervisor.run_agent_with_prompt",
        _noop_run_agent,
    )

    config = AppConfig(
        post_pr_supervisor=PostPrSupervisorConfig(max_repair_attempts=1),
        runner=RunnerConfig(verification_commands=()),
    )
    with pytest.raises(
        RuntimeError,
        match="current branch is empty and active rebase target cannot be confirmed",
    ):
        execute_rebase(
            issue=issue,
            worktree_path=worktree_path,
            config=config,
            process_runner=fake_runner,
            pr_branch="issue-1",
            expected_head="abc123",
            supervisor_agent="codex",
        )
    commands = [tuple(c) for c in fake_runner.calls]
    assert ("git", "add", "-A") not in commands
    assert ("git", "-c", "core.editor=true", "rebase", "--continue") not in commands
    assert ("git", "push", "--force-with-lease", "origin", "issue-1") not in commands
    assert ("git", "rebase", "--abort") not in commands


def test_execute_rebase_conflict_path_does_not_run_git_commit(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Rebase conflict resolution must use --continue, never git commit."""
    import json

    issue = IssueSummary(number=1, title="T", url="U", body="B", labels=())
    worktree_path = tmp_path / "wt"
    worktree_path.mkdir()
    request_path = worktree_path / ".agent-runner" / "commit-request.json"
    request_path.parent.mkdir(parents=True, exist_ok=True)
    request_path.write_text(
        json.dumps({"commit_message": "resolve conflict"}),
        encoding="utf-8",
    )

    fake_runner = FakeProcessRunner(
        responses={
            ("git", "rev-parse", "HEAD"): CommandResult(
                command=("git", "rev-parse", "HEAD"),
                return_code=0,
                stdout="abc123\n",
                stderr="",
            ),
            ("git", "branch", "--show-current"): CommandResult(
                command=("git", "branch", "--show-current"),
                return_code=0,
                stdout="issue-1\n",
                stderr="",
            ),
            ("git", "fetch", "origin", "main"): CommandResult(
                command=("git", "fetch", "origin", "main"),
                return_code=0,
                stdout="",
                stderr="",
            ),
            ("git", "rebase", "origin/main"): CommandResult(
                command=("git", "rebase", "origin/main"),
                return_code=1,
                stdout="",
                stderr="CONFLICT",
            ),
            ("git", "diff", "--name-only", "--diff-filter=U"): CommandResult(
                command=("git", "diff", "--name-only", "--diff-filter=U"),
                return_code=0,
                stdout="file.py\n",
                stderr="",
            ),
            ("git", "status", "--porcelain"): CommandResult(
                command=("git", "status", "--porcelain"),
                return_code=0,
                stdout=" M file.py\n",
                stderr="",
            ),
            ("git", "add", "-A"): CommandResult(
                command=("git", "add", "-A"),
                return_code=0,
                stdout="",
                stderr="",
            ),
            ("git", "-c", "core.editor=true", "rebase", "--continue"): CommandResult(
                command=("git", "-c", "core.editor=true", "rebase", "--continue"),
                return_code=0,
                stdout="",
                stderr="",
            ),
            ("git", "push", "--force-with-lease", "origin", "issue-1"): CommandResult(
                command=("git", "push", "--force-with-lease", "origin", "issue-1"),
                return_code=0,
                stdout="",
                stderr="",
            ),
        }
    )

    monkeypatch.setattr(
        "backend.core.use_cases.pr_supervisor.run_agent_with_prompt",
        _noop_run_agent,
    )

    config = AppConfig(
        post_pr_supervisor=PostPrSupervisorConfig(max_repair_attempts=1),
        runner=RunnerConfig(verification_commands=()),
    )
    execute_rebase(
        issue=issue,
        worktree_path=worktree_path,
        config=config,
        process_runner=fake_runner,
        pr_branch="issue-1",
        expected_head="abc123",
        supervisor_agent="codex",
    )
    commands = [tuple(c) for c in fake_runner.calls]
    assert ("git", "-c", "core.editor=true", "rebase", "--continue") in commands
    assert ("git", "push", "--force-with-lease", "origin", "issue-1") in commands
    assert not any(c[:2] == ("git", "commit") for c in commands)


@pytest.mark.parametrize(
    ("use_empty_resolution", "expected_file_content"),
    [
        (False, "resolved content"),
        (True, "main updated content"),
    ],
)
def test_execute_rebase_real_git_conflict_allows_detached_head(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    use_empty_resolution: bool,
    expected_file_content: str,
) -> None:
    """真实 Git rebase 冲突可在普通修复或空修复请求后继续。"""
    import json
    import subprocess

    from backend.infrastructure.process_runner import SubprocessRunner

    repo_path = tmp_path / "repo"
    repo_path.mkdir()

    subprocess.run(
        ["git", "init", "-b", "main"],
        cwd=repo_path,
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "config", "user.name", "Test"],
        cwd=repo_path,
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "config", "user.email", "test@example.com"],
        cwd=repo_path,
        check=True,
        capture_output=True,
    )
    # CI environments may not have an editor configured; rebase --continue
    # should reuse the original commit message without prompting.
    subprocess.run(
        ["git", "config", "core.editor", "true"],
        cwd=repo_path,
        check=True,
        capture_output=True,
    )

    shared_file = repo_path / "shared.txt"
    shared_file.write_text("base content", encoding="utf-8")
    subprocess.run(
        ["git", "add", "shared.txt"],
        cwd=repo_path,
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "commit", "-m", "initial"],
        cwd=repo_path,
        check=True,
        capture_output=True,
    )

    subprocess.run(
        ["git", "checkout", "-b", "issue-73"],
        cwd=repo_path,
        check=True,
        capture_output=True,
    )
    shared_file.write_text("pr content", encoding="utf-8")
    subprocess.run(
        ["git", "add", "shared.txt"],
        cwd=repo_path,
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "commit", "-m", "pr commit"],
        cwd=repo_path,
        check=True,
        capture_output=True,
    )

    subprocess.run(
        ["git", "checkout", "main"],
        cwd=repo_path,
        check=True,
        capture_output=True,
    )
    shared_file.write_text("main updated content", encoding="utf-8")
    subprocess.run(
        ["git", "add", "shared.txt"],
        cwd=repo_path,
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "commit", "-m", "main update"],
        cwd=repo_path,
        check=True,
        capture_output=True,
    )

    subprocess.run(
        ["git", "checkout", "issue-73"],
        cwd=repo_path,
        check=True,
        capture_output=True,
    )
    rebase_result = subprocess.run(
        ["git", "rebase", "main"],
        cwd=repo_path,
        check=False,
        capture_output=True,
        text=True,
    )
    assert rebase_result.returncode != 0, "Expected rebase to conflict"

    branch_result = subprocess.run(
        ["git", "branch", "--show-current"],
        cwd=repo_path,
        check=True,
        capture_output=True,
        text=True,
    )
    assert branch_result.stdout.strip() == "", "Expected detached HEAD during rebase"

    request_path = repo_path / ".agent-runner" / "commit-request.json"

    def resolve_conflict_and_write_empty_or_normal_request(
        _agent_name: str,
        _prompt: str,
        agent_worktree_path: Path,
        _process_runner: IProcessRunner,
        **_kwargs: object,
    ) -> CommandResult:
        if use_empty_resolution:
            subprocess.run(
                ["git", "checkout", "--ours", "shared.txt"],
                cwd=agent_worktree_path,
                check=True,
                capture_output=True,
            )
        else:
            shared_file.write_text("resolved content", encoding="utf-8")
        subprocess.run(
            ["git", "add", "shared.txt"],
            cwd=agent_worktree_path,
            check=True,
            capture_output=True,
        )
        request_path.parent.mkdir(parents=True, exist_ok=True)
        request_path.write_text(
            json.dumps({"commit_message": "resolve conflict"}),
            encoding="utf-8",
        )
        return CommandResult(command=("noop",), return_code=0, stdout="", stderr="")

    head_result = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=repo_path,
        check=True,
        capture_output=True,
        text=True,
    )
    expected_head = head_result.stdout.strip()

    # 宿主或 AI 会话可能注入 GIT_EDITOR=false，其优先级高于 git -c core.editor=true。
    monkeypatch.delenv("GIT_EDITOR", raising=False)
    monkeypatch.delenv("GIT_SEQUENCE_EDITOR", raising=False)
    monkeypatch.setattr(
        "backend.core.use_cases.pr_supervisor.run_agent_with_prompt",
        resolve_conflict_and_write_empty_or_normal_request,
    )

    class _NoOpFetchRebasePushRunner:
        def __init__(self, delegate: SubprocessRunner) -> None:
            self._delegate = delegate

        def run(
            self,
            command,
            *,
            cwd,
            check=True,
            timeout=None,
            capture_output=True,
            input_text=None,
            output_protocol=None,
            attempt_key: str | None = None,
        ):
            cmd = list(command)
            if (
                len(cmd) >= 4
                and cmd[0] == "git"
                and cmd[1] == "fetch"
                and cmd[2] == "origin"
                and cmd[3] == "main"
            ):
                return CommandResult(tuple(cmd), 0, "", "")
            # The real rebase state is already set up manually above.
            # execute_rebase must not run a second 'git rebase origin/main'
            # while a rebase is in progress, because Git aborts the active
            # rebase on some versions/platforms when the upstream is invalid.
            # Return a synthetic conflict so the conflict recovery loop runs.
            if len(cmd) >= 3 and cmd[0] == "git" and cmd[1] == "rebase" and cmd[2] == "origin/main":
                return CommandResult(
                    tuple(cmd),
                    1,
                    "CONFLICT (content): Merge conflict in shared.txt",
                    "",
                )
            if (
                len(cmd) >= 5
                and cmd[0] == "git"
                and cmd[1] == "push"
                and cmd[2] == "--force-with-lease"
                and cmd[3] == "origin"
                and cmd[4] == "issue-73"
            ):
                return CommandResult(tuple(cmd), 0, "", "")
            return self._delegate.run(
                command,
                cwd=cwd,
                check=check,
                timeout=timeout,
                capture_output=capture_output,
                input_text=input_text,
            )

    process_runner = _NoOpFetchRebasePushRunner(SubprocessRunner())

    config = AppConfig(
        post_pr_supervisor=PostPrSupervisorConfig(max_repair_attempts=1),
        runner=RunnerConfig(verification_commands=("true",)),
    )

    issue = IssueSummary(number=73, title="T", url="U", body="B", labels=())
    execute_rebase(
        issue=issue,
        worktree_path=repo_path,
        config=config,
        process_runner=process_runner,
        pr_branch="issue-73",
        expected_head=expected_head,
        supervisor_agent="codex",
    )

    assert shared_file.read_text(encoding="utf-8") == expected_file_content
    assert not request_path.exists()

    branch_after = subprocess.run(
        ["git", "branch", "--show-current"],
        cwd=repo_path,
        check=True,
        capture_output=True,
        text=True,
    )
    assert branch_after.stdout.strip() == "issue-73"

    log_result = subprocess.run(
        ["git", "log", "--oneline", "issue-73"],
        cwd=repo_path,
        check=True,
        capture_output=True,
        text=True,
    )
    assert "main update" in log_result.stdout
    assert ("pr commit" in log_result.stdout) == (not use_empty_resolution)


def test_ensure_rebase_context_rejects_mismatched_target(tmp_path: Path) -> None:
    """_ensure_rebase_context_matches_pr_branch should raise for wrong target."""
    worktree_path = tmp_path / "wt"
    worktree_path.mkdir()
    rebase_merge_dir = worktree_path / ".git" / "rebase-merge"
    rebase_merge_dir.mkdir(parents=True, exist_ok=True)
    head_name_path = rebase_merge_dir / "head-name"
    head_name_path.write_text("refs/heads/issue-99", encoding="utf-8")

    fake_runner = FakeProcessRunner(
        responses={
            ("git", "branch", "--show-current"): CommandResult(
                command=("git", "branch", "--show-current"),
                return_code=0,
                stdout="",
                stderr="",
            ),
            (
                "git",
                "rev-parse",
                "--git-path",
                "rebase-merge/head-name",
            ): CommandResult(
                command=("git", "rev-parse", "--git-path", "rebase-merge/head-name"),
                return_code=0,
                stdout=str(head_name_path) + "\n",
                stderr="",
            ),
        }
    )
    with pytest.raises(
        RuntimeError,
        match="active rebase target 'issue-99' does not match expected PR branch 'issue-1'",
    ):
        _ensure_rebase_context_matches_pr_branch(
            worktree_path=worktree_path,
            process_runner=fake_runner,
            pr_branch="issue-1",
        )


def _long_pr_diff() -> str:
    """5 个关键文件 + 10 个测试文件、总长约 15000 字符的 PR diff（rv-4 规模）。"""
    file_chunks: list[str] = []
    for index in range(5):
        file_path = f"src/backend/core/use_cases/mod_{index}.py"
        file_chunks.append(
            "\n".join(
                [
                    f"diff --git a/{file_path} b/{file_path}",
                    f"--- a/{file_path}",
                    f"+++ b/{file_path}",
                    f"+CORE-{index}-" + "A" * 900,
                ]
            )
        )
    for index in range(10):
        file_path = f"tests/test_mod_{index}.py"
        file_chunks.append(
            "\n".join(
                [
                    f"diff --git a/{file_path} b/{file_path}",
                    f"--- a/{file_path}",
                    f"+++ b/{file_path}",
                    f"+TEST-{index}-" + "B" * 900,
                ]
            )
        )
    return "\n".join(file_chunks)


def _prompt_issue() -> IssueSummary:
    return IssueSummary(
        number=1,
        title="Test",
        url="https://github.com/example/repo/issues/1",
        body="Do something.",
        labels=(),
    )


def _prompt_pr_context() -> PullRequestContext:
    return PullRequestContext(
        pr_url="https://github.com/example/repo/pull/1",
        branch="issue-1",
        head_sha="abc123",
        base_sha="def456",
    )


def test_build_layered_diff_includes_full_key_files_and_truncates_rest() -> None:
    """关键路径文件 diff 全量保留，其余按字符预算截断（补丁 3 / FR-6, FR-7）。"""
    layered_diff_text = _build_layered_diff(_long_pr_diff(), ("src/backend/core/",), 6000)
    for index in range(5):
        assert f"CORE-{index}-" + "A" * 900 in layered_diff_text
    assert "--- Key files (full diff) ---" in layered_diff_text
    assert "--- Other files (truncated to 6000 chars) ---" in layered_diff_text
    # 负控：非关键文件超预算的部分被截掉
    assert "TEST-9-" + "B" * 900 not in layered_diff_text


def test_build_supervisor_prompt_includes_layered_diff_for_key_paths() -> None:
    """配置 key_paths 后，大 PR 的关键文件全量进入 supervisor prompt（rv-4）。"""
    diff_text = _long_pr_diff()
    runner = FakeProcessRunner(
        responses={
            ("git", "diff", "main...abc123"): CommandResult(
                command=("git", "diff", "main...abc123"),
                return_code=0,
                stdout=diff_text,
                stderr="",
            )
        }
    )
    config = AppConfig(
        post_pr_supervisor=PostPrSupervisorConfig(
            key_paths=("src/backend/core/",), max_diff_chars=2000
        )
    )
    prompt = build_supervisor_prompt(
        issue=_prompt_issue(),
        pr_context=_prompt_pr_context(),
        config=config,
        process_runner=runner,
        worktree_path=Path("."),
        issue_comments=[],
        pr_comments=[],
        base_sha_remote="remote-sha",
    )
    assert "--- Key files (full diff) ---" in prompt
    assert "CORE-4-" + "A" * 900 in prompt

    # 负控：key_paths 为空时退化为整体截断，关键文件同样被截掉
    legacy_prompt = build_supervisor_prompt(
        issue=_prompt_issue(),
        pr_context=_prompt_pr_context(),
        config=AppConfig(post_pr_supervisor=PostPrSupervisorConfig(max_diff_chars=2000)),
        process_runner=FakeProcessRunner(
            responses={
                ("git", "diff", "main...abc123"): CommandResult(
                    command=("git", "diff", "main...abc123"),
                    return_code=0,
                    stdout=diff_text,
                    stderr="",
                )
            }
        ),
        worktree_path=Path("."),
        issue_comments=[],
        pr_comments=[],
        base_sha_remote="remote-sha",
    )
    assert "Key files" not in legacy_prompt
    assert "CORE-4-" + "A" * 900 not in legacy_prompt


def test_build_supervisor_prompt_includes_previous_unresolved_findings() -> None:
    """cycle N 的 prompt 注入 cycles 1..N-1 未解决 findings（rv-5 / FR-9）。"""
    previous_findings = (
        FindingDetail(
            severity="high",
            title="Missing error handling",
            file="src/backend/core/use_cases/foo.py",
            line=42,
            cycle_reported=1,
        ),
    )
    prompt = build_supervisor_prompt(
        issue=_prompt_issue(),
        pr_context=_prompt_pr_context(),
        config=AppConfig(),
        process_runner=FakeProcessRunner(),
        worktree_path=Path("."),
        issue_comments=[],
        pr_comments=[],
        base_sha_remote="remote-sha",
        previous_findings=previous_findings,
    )
    assert "Previous unresolved findings from cycles 1..1:" in prompt
    assert "[high] src/backend/core/use_cases/foo.py:42" in prompt
    assert "Missing error handling" in prompt

    # 负控：无累积 finding 时不出现该段
    clean_prompt = build_supervisor_prompt(
        issue=_prompt_issue(),
        pr_context=_prompt_pr_context(),
        config=AppConfig(),
        process_runner=FakeProcessRunner(),
        worktree_path=Path("."),
        issue_comments=[],
        pr_comments=[],
        base_sha_remote="remote-sha",
    )
    assert "Previous unresolved" not in clean_prompt


@pytest.mark.parametrize("legacy_directory", [None, ".iar", ".iar/state"])
def test_supervisor_finding_tracker_persists_and_loads_findings(
    tmp_path: Path, legacy_directory: str | None
) -> None:
    """finding artifact 写入后可读回；resolved 的 finding 从累积列表移除（FR-10）。"""
    config = AppConfig()
    if legacy_directory is not None:
        (tmp_path / legacy_directory).mkdir(parents=True)
    open_finding = FindingDetail(
        severity="high",
        title="Missing error handling",
        file="src/backend/core/use_cases/foo.py",
        line=42,
    )
    _persist_findings(tmp_path, config, 42, 1, (open_finding,))

    state_directory = ".iar" if legacy_directory is not None else ".kedacode"
    artifact_path = tmp_path / state_directory / "state" / "issue-42" / "findings.json"
    assert artifact_path.is_file()
    if legacy_directory is not None:
        assert not (tmp_path / ".kedacode").exists()
    loaded_findings = _load_previous_findings(tmp_path, config, 42)
    assert len(loaded_findings) == 1
    assert loaded_findings[0].title == "Missing error handling"
    assert loaded_findings[0].cycle_reported == 1

    # 同 key 重复报告不新增条目；标记 resolved 后出列
    _persist_findings(tmp_path, config, 42, 2, (replace(open_finding, description="still open"),))
    assert len(_load_previous_findings(tmp_path, config, 42)) == 1
    _persist_findings(tmp_path, config, 42, 3, (replace(open_finding, status="resolved"),))
    assert _load_previous_findings(tmp_path, config, 42) == ()


def test_parse_supervisor_action_extracts_findings() -> None:
    """LLM 输出 findings[] 时被解析；旧输出（无该字段）静默空 list（FR-11）。"""
    text = (
        "```json\n"
        '{"action": "repair_pr_branch", "summary": "fix it", '
        '"findings": [{"severity": "high", "title": "Missing error handling", '
        '"file": "src/foo.py", "line": 42, "status": "open"}]}\n'
        "```"
    )
    result = parse_supervisor_action(text)
    assert result.action == "repair_pr_branch"
    assert len(result.findings_detail) == 1
    assert result.findings_detail[0].title == "Missing error handling"
    assert result.findings_detail[0].severity == "high"

    legacy_result = parse_supervisor_action(
        '{"action": "approve_for_human_review", "summary": "ok"}'
    )
    assert legacy_result.findings_detail == ()


class _SupervisorDispatchRunner(FakeProcessRunner):
    """按 agent 分派的假 runner：``crashing`` 里的 agent 抛基础设施错误，其余回 decision JSON。"""

    _AGENT_BINS = ("codex", "claude", "kimi", "qoder", "codebuddy", "pi", "opencode")

    def __init__(
        self,
        *,
        crashing: set[str],
        decision_stdout: str,
        crash_output: str = "API Error: 400 Invalid request Error",
    ) -> None:
        super().__init__()
        self._crashing = crashing
        self._decision_stdout = decision_stdout
        self._crash_output = crash_output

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
        agent = command_tuple[0] if command_tuple else ""
        if agent in self._crashing:
            self.calls.append(list(command))
            raise subprocess.CalledProcessError(
                returncode=1,
                cmd=list(command),
                output=self._crash_output,
                stderr="",
            )
        if agent in self._AGENT_BINS:
            self.calls.append(list(command))
            return CommandResult(
                command=command_tuple,
                return_code=0,
                stdout=self._decision_stdout,
                stderr="",
            )
        return super().run(
            command,
            cwd=cwd,
            check=check,
            timeout=timeout,
            capture_output=capture_output,
        )


def _supervisor_agent_calls(runner: FakeProcessRunner) -> list[str]:
    bins = _SupervisorDispatchRunner._AGENT_BINS
    return [call[0] for call in runner.calls if call and call[0] in bins]


def test_run_post_pr_supervisor_cycle_advances_to_next_candidate_after_crash_budget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """同 agent 崩溃重试预算耗尽后顺延下一个候选，而不是直接 mark_failed。"""
    issue = IssueSummary(number=1, title="T", url="U", body="B", labels=())
    runner = _SupervisorDispatchRunner(
        crashing={"codex"},
        decision_stdout='{"action": "approve_for_human_review", "summary": "LGTM"}',
    )
    _patch_supervisor_sleep(monkeypatch)
    config = AppConfig(post_pr_supervisor=PostPrSupervisorConfig(max_agent_crash_retries=1))

    result = run_post_pr_supervisor_cycle(
        issue=issue,
        worktree_path=Path("."),
        config=config,
        github_client=FakeGitHubClient(),
        process_runner=runner,
        pr_context=_make_supervised_pr_context(),
        supervisor_agent="codex",
        cycle=1,
    )

    assert result.action == "approve_for_human_review"
    assert result.summary == "LGTM"
    # codex 用满 2 次尝试预算后才换 claude。
    assert _supervisor_agent_calls(runner) == ["codex", "codex", "claude"]


def test_run_post_pr_supervisor_cycle_stops_last_candidate_on_quota_without_crash_retries(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """末位候选明确报额度耗尽后只调用一次并报告实际调用数。"""
    issue = IssueSummary(number=1, title="T", url="U", body="B", labels=())
    runner = _SupervisorDispatchRunner(
        crashing={"kimi", "claude"},
        decision_stdout="{}",
        crash_output="mcode exec failed: The run failed: 已达到 Token Plan 用量上限 (2056)",
    )
    _patch_supervisor_sleep(monkeypatch)
    config = AppConfig(
        runner=RunnerConfig(agent_fallback_order=("claude",), max_agent_switches=1),
        post_pr_supervisor=PostPrSupervisorConfig(max_agent_crash_retries=5),
    )

    result = run_post_pr_supervisor_cycle(
        issue=issue,
        worktree_path=Path("."),
        config=config,
        github_client=FakeGitHubClient(),
        process_runner=runner,
        pr_context=_make_supervised_pr_context(),
        supervisor_agent="kimi",
        cycle=1,
    )

    assert result.action == "mark_failed"
    assert "provider quota exhausted" in result.summary
    assert "1 actual invocation(s) on that candidate" in result.summary
    assert "2 invocation(s) across the candidate chain" in result.summary
    assert _supervisor_agent_calls(runner) == ["kimi", "claude"]


def test_run_post_pr_supervisor_cycle_excludes_builder_from_candidates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """回退候选排除本次 builder，保证监督独立性。"""
    issue = IssueSummary(number=1, title="T", url="U", body="B", labels=())
    runner = _SupervisorDispatchRunner(
        crashing={"kimi"},
        decision_stdout='{"action": "approve_for_human_review", "summary": "LGTM"}',
    )
    _patch_supervisor_sleep(monkeypatch)
    config = AppConfig(post_pr_supervisor=PostPrSupervisorConfig(max_agent_crash_retries=0))

    result = run_post_pr_supervisor_cycle(
        issue=issue,
        worktree_path=Path("."),
        config=config,
        github_client=FakeGitHubClient(),
        process_runner=runner,
        pr_context=_make_supervised_pr_context(),
        supervisor_agent="kimi",
        builder_agent="claude",
        cycle=1,
    )

    assert result.action == "approve_for_human_review"
    # 候选 = kimi（首选）+ codex（claude 因是 builder 被排除）。
    assert _supervisor_agent_calls(runner) == ["kimi", "codex"]
    assert "claude" not in _supervisor_agent_calls(runner)


def test_run_post_pr_supervisor_cycle_does_not_switch_on_semantic_mark_failed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """agent 正常退出给出的真实 mark_failed 不触发换人。"""
    issue = IssueSummary(number=1, title="T", url="U", body="B", labels=())
    runner = _SupervisorDispatchRunner(
        crashing=set(),
        decision_stdout='{"action": "mark_failed", "summary": "real defect"}',
    )
    _patch_supervisor_sleep(monkeypatch)

    result = run_post_pr_supervisor_cycle(
        issue=issue,
        worktree_path=Path("."),
        config=AppConfig(),
        github_client=FakeGitHubClient(),
        process_runner=runner,
        pr_context=_make_supervised_pr_context(),
        supervisor_agent="codex",
        cycle=1,
    )

    assert result.action == "mark_failed"
    assert _supervisor_agent_calls(runner) == ["codex"]


def test_run_post_pr_supervisor_cycle_drops_model_binding_on_switch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """换到另一个 agent 时丢弃模型/推理档绑定（各 CLI 模型命名空间不同）。"""
    from backend.core.shared.models.agent_model_preset import ModelSelection

    issue = IssueSummary(number=1, title="T", url="U", body="B", labels=())
    runner = _SupervisorDispatchRunner(
        crashing={"codex"},
        decision_stdout='{"action": "approve_for_human_review", "summary": "LGTM"}',
    )
    _patch_supervisor_sleep(monkeypatch)
    config = AppConfig(post_pr_supervisor=PostPrSupervisorConfig(max_agent_crash_retries=0))

    run_post_pr_supervisor_cycle(
        issue=issue,
        worktree_path=Path("."),
        config=config,
        github_client=FakeGitHubClient(),
        process_runner=runner,
        pr_context=_make_supervised_pr_context(),
        supervisor_agent="codex",
        # codex 只声明了 model_args（无 reasoning_effort_args），故绑定只用 model。
        model_selection=ModelSelection(agent="codex", model="gpt-5-codex"),
        cycle=1,
    )

    codex_calls = [call for call in runner.calls if call and call[0] == "codex"]
    claude_calls = [call for call in runner.calls if call and call[0] == "claude"]
    # codex 作为绑定 agent 带 --model；换到 claude 后被丢弃。
    assert codex_calls and "--model" in codex_calls[0]
    assert claude_calls
    assert "--model" not in claude_calls[0]


@pytest.mark.parametrize(
    "scope_value, expected_scope",
    [
        ("code_review", "code_review"),
        ("ci", "ci"),
        ("unknown", "ci"),
        (None, "ci"),
    ],
)
def test_parse_supervisor_repair_scope(scope_value: str | None, expected_scope: str) -> None:
    """修复范围须明确声明，旧输出与未知范围保守归入 CI 策略。"""
    decision_json = json.dumps(
        {
            "action": "repair_pr_branch",
            "summary": "repair",
            "repair_scope": scope_value,
        }
    )
    assert parse_supervisor_action(decision_json).repair_scope == expected_scope


def test_previous_findings_section_includes_convergence_rule() -> None:
    """复审轮次应明确收敛规则，聚焦验证历史问题与修复回归。"""
    from backend.core.shared.models.agent_runner import FindingDetail
    from backend.core.use_cases.pr_supervisor_findings import _build_previous_findings_section

    section = "\n".join(
        _build_previous_findings_section(
            (
                FindingDetail(
                    severity="high",
                    title="Privacy leak",
                    file="src/memory.py",
                    line=42,
                    status="open",
                    cycle_reported=1,
                ),
            )
        )
    )
    assert "Convergence rule for re-review cycles" in section
    assert "status: resolved" in section
    assert "Do not keep expanding review scope over untouched code." in section


def test_supervisor_prompt_guides_pending_checks_and_rebase_boundary(tmp_path: Path) -> None:
    """Supervisor 提示词应区分 PENDING 检查等待与 rebase_pr_branch 职责边界。"""
    issue = IssueSummary(
        number=198,
        title="Memory",
        url="https://example/198",
        body="Body",
        labels=(),
    )
    pr_context = PullRequestContext(
        pr_url="https://example/pull/201",
        branch="issue-198",
        head_sha="abc123",
        base_sha="def456",
        checks_state="PENDING",
        checks_summary=("Validate Template (status=QUEUED)",),
    )
    prompt = build_supervisor_prompt(
        issue=issue,
        pr_context=pr_context,
        worktree_path=tmp_path,
        config=AppConfig(runner=RunnerConfig(verification_commands=())),
        process_runner=FakeProcessRunner(),
        issue_comments=(),
        pr_comments=(),
        base_sha_remote="def456",
    )
    assert "`Checks state` is `PENDING`" in prompt
    assert "`wait_for_checks` (without consuming a repair attempt)" in prompt
    assert "return `rebase_pr_branch` instead of asking `repair_pr_branch` to merge main" in prompt
