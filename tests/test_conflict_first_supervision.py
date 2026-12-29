"""验证冲突优先、真实 Git 变基、平台回读和受限的监督接续。"""

import subprocess
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from backend.core.shared.models.agent_runner import (
    AppConfig,
    IssueSummary,
    PullRequestContext,
    RepositoryRunContext,
)
from backend.core.use_cases import agent_runner_factory as factory
from backend.core.use_cases import pr_supervision_nodes as nodes
from backend.core.use_cases import pr_supervisor
from backend.core.use_cases import supervisor_ci_resume as resume
from backend.core.use_cases.agent_runner_events import (
    format_event_marker,
    parse_latest_pending_rework_marker,
)
from backend.core.use_cases.backlog_ci_delivery import count_ci_repair_rounds, count_rebase_rounds
from backend.core.use_cases.issue_workspace import resolve_issue_branch
from backend.core.use_cases.workflow_execution import WorkflowOutcomeUnknownError
from backend.engines.agent_runner.workflow_capability_supervision import WorkflowSupervisionMixin
from backend.infrastructure.process_runner import SubprocessRunner
from tests.conftest import FakeGitHubClient, FakeProcessRunner


@pytest.fixture
def target(tmp_path):
    config = AppConfig()
    github = FakeGitHubClient()
    github.set_issue_labels(42, [config.labels.supervising])
    issue = github.get_issue(42)
    branch = resolve_issue_branch(tmp_path, issue)
    pr = PullRequestContext(
        "https://github.com/example/repo/pull/7",
        branch,
        "a" * 40,
        "b" * 40,
        mergeable=False,
        checks_state="FAILURE",
        number=7,
        is_draft=True,
    )
    github.set_pr_context(branch, pr)
    return (
        github,
        pr,
        {
            "issue": issue,
            "worktree_path": tmp_path,
            "config": config,
            "github_client": github,
            "process_runner": FakeProcessRunner(),
            "pr_context": pr,
            "supervisor_agent": "codex",
        },
    )


def test_conflict_precedes_ci_and_survives_restart(target, monkeypatch):
    github, pr, inputs = target
    monkeypatch.setattr(nodes, "run_post_pr_supervisor_cycle", Mock(side_effect=AssertionError))
    monkeypatch.setattr(nodes, "execute_repair", Mock(side_effect=AssertionError))
    sync = Mock(return_value=[])
    monkeypatch.setattr(nodes, "execute_rebase", sync)
    monkeypatch.setattr(nodes, "get_head_sha", lambda *_: "c" * 40)
    for head in ("1" * 40, "2" * 40):
        github.comment_issue(
            42,
            format_event_marker(
                phase="post_pr_rework_requested",
                cycle=1,
                head_sha=head,
                action="repair_pr_branch",
                pr_branch=pr.branch,
            ),
        )
    decision = nodes.evaluate_pr_supervision_once(**inputs)
    assert decision.decision == "resolve_conflict"
    assert (
        nodes.execute_pr_rework_once(**inputs, decision=decision).pending_action
        == "resolve_conflict"
    )
    assert not nodes.execute_pr_rework_once(**inputs, decision=decision).applied
    assert nodes.execute_pr_rework_once(**inputs, decision=decision, resume_pending=True).applied
    comments = github.list_issue_comments(42)
    assert (count_ci_repair_rounds(comments), count_rebase_rounds(comments)) == (2, 1)
    assert parse_latest_pending_rework_marker(comments).action == "resolve_conflict"
    assert sync.call_count == 2
    for head in ("d" * 40, "e" * 40):
        inputs["pr_context"] = replace(pr, head_sha=head)
        outcome = nodes.execute_pr_rework_once(**inputs, decision=replace(decision, head_sha=head))
    assert not outcome.applied and "耗尽" in outcome.detail
    assert count_rebase_rounds(github.list_issue_comments(42)) == 2


@pytest.mark.parametrize(
    "mergeable,expected", [(True, "repaired"), (False, "blocked"), (None, "waiting")]
)
def test_recheck_does_not_replay_rebase(target, mergeable, expected, monkeypatch):
    github, pr, inputs = target
    monkeypatch.setattr(
        "backend.engines.agent_runner.workflow_capability_supervision.autopilot_hold_blocks",
        lambda **_: False,
    )
    adapter = WorkflowSupervisionMixin()
    adapter._runtime = SimpleNamespace(
        github_client=github, repository_id="repo", config=inputs["config"]
    )
    ctx = SimpleNamespace(
        inputs={"external_id": 7, "pr_branch": pr.branch, "head_sha": pr.head_sha},
        execution=SimpleNamespace(activation_index=1),
    )
    receipt = {
        "rebased_head": "c" * 40,
        "rebase_action": "resolve_conflict",
        "confirmation_deadline": "2030-01-01T00:00:00+00:00",
    }

    def confirm():
        return adapter._confirm_rebase(ctx, inputs["issue"], receipt)

    assert confirm().state == "waiting"
    github.set_pr_context(pr.branch, replace(pr, head_sha="other"))
    with pytest.raises(WorkflowOutcomeUnknownError):
        confirm()
    github.set_pr_context(pr.branch, replace(pr, head_sha="c" * 40, mergeable=mergeable))
    assert confirm().result == expected
    assert any(
        "phase=rebase_repair_complete" in body for body in github.list_issue_comments(42)
    ) is (mergeable is True)


@pytest.mark.parametrize("mode", ["safe", "observe", "off"])
def test_new_head_only_reopens_verified_conflict(target, monkeypatch, tmp_path, mode):
    github, pr, inputs = target
    config = inputs["config"]
    config = replace(config, daemon=replace(config.daemon, recovery_mode=mode))
    github.set_issue_labels(42, [config.labels.blocked])
    issue = github.get_issue(42)
    store = Mock()
    store.latest_issue_workflow.return_value = SimpleNamespace(
        workflow_id="pr-supervision",
        state="failed",
        is_supervision_child=True,
        current_commit=pr.head_sha,
        run_id="id",
        trigger_inputs={"pr_branch": pr.branch, "external_id": 7},
    )
    store.list_executions.return_value = [
        SimpleNamespace(
            node_id="repair_pr",
            result="blocked",
            inputs={"repair_action": "resolve_conflict"},
            outputs={"head_sha": pr.head_sha},
            checkpoint={},
        )
    ]
    monkeypatch.setattr(factory, "create_workflow_run_store", lambda: store)
    monkeypatch.setattr(resume, "autopilot_hold_blocks", lambda **_: False)
    github.comment_issue(
        42,
        format_event_marker(
            phase="post_pr_supervisor", cycle=3, head_sha=pr.head_sha, action="max_repair_exceeded"
        ),
    )
    recovery = resume.SupervisorCiResume(
        RepositoryRunContext("repo", "repo", tmp_path, config), github, FakeProcessRunner(), "auto"
    )
    for candidate in [
        replace(pr, mergeable=True),
        replace(pr, head_sha="c" * 40),
        replace(pr, head_sha="c" * 40, mergeable=None),
        replace(pr, number=8, head_sha="c" * 40, mergeable=True),
    ]:
        github.set_pr_context(pr.branch, candidate)
        assert recovery._cleared_conflict(issue) is None
    cleared = replace(pr, head_sha="c" * 40, mergeable=True)
    github.set_pr_context(pr.branch, cleared)
    assert recovery._cleared_conflict(issue) == (cleared if mode == "safe" else None)
    github.set_issue_labels(42, [config.labels.blocked, "human/taken-over"])
    assert recovery._resume(42, None, cleared) == 0
    assert config.labels.blocked in github.get_issue(42).labels


@pytest.mark.parametrize("raced", [True, False])
def test_real_rebase_preserves_concurrent_remote(tmp_path, monkeypatch, raced):
    repo = tmp_path / "repo"
    repo.mkdir()
    remote = tmp_path / "remote.git"

    def git(*args):
        return subprocess.check_output(["git", *args], cwd=repo, text=True).strip()

    git("init", "--bare", str(remote))
    git("init", "-b", "main")
    git("config", "user.name", "Test")
    git("config", "user.email", "test@example.org")
    git("remote", "add", "origin", str(remote))
    (repo / ".git/info/exclude").write_text(".agent-runner/\n", encoding="utf-8")
    shared = repo / "message"

    def commit(value):
        shared.write_text(value + "\n", encoding="utf-8")
        git("add", "message")
        git("commit", "-m", value)
        return git("rev-parse", "HEAD")

    commit("initial")
    git("switch", "-c", "issue-42")
    head = commit("branch")
    git("push", "origin", "issue-42")
    git("switch", "main")
    base = commit("base")
    git("push", "origin", "main")
    git("switch", "issue-42")
    runner = SubprocessRunner()

    def resolve(*args, **kwargs):
        assert pr_supervisor.matches_interrupted_rebase(repo, runner, "issue-42", head)
        assert not pr_supervisor.matches_interrupted_rebase(repo, runner, "other", head)
        shared.write_text("resolved\n", encoding="utf-8")
        request = repo / ".agent-runner/commit-request.json"
        request.parent.mkdir(exist_ok=True)
        request.write_text('{"commit_message":"fix: resolve conflict"}', encoding="utf-8")
        if raced:
            git("--git-dir", str(remote), "update-ref", "refs/heads/issue-42", base, head)

    monkeypatch.setattr(pr_supervisor, "run_agent_with_prompt", resolve)
    monkeypatch.setattr(pr_supervisor, "ensure_verification_passed_with_recovery", lambda **_: [])

    def execute():
        return pr_supervisor.execute_rebase(
            issue=IssueSummary(42, "t", "u", "b", ()),
            worktree_path=repo,
            config=AppConfig(),
            process_runner=runner,
            pr_branch="issue-42",
            expected_head=head,
            supervisor_agent="codex",
            github_client=FakeGitHubClient(),
        )

    if raced:
        with pytest.raises((RuntimeError, subprocess.CalledProcessError)):
            execute()
    else:
        execute()
    assert git("rev-parse", "HEAD^") == base
    assert shared.read_text(encoding="utf-8") == "resolved\n"
    assert git("ls-remote", "origin", "refs/heads/issue-42").split()[0] == (
        base if raced else git("rev-parse", "HEAD")
    )


@pytest.mark.parametrize(
    "action,expected", [("repair_pr_branch", "repair_ci"), ("rebase_pr_branch", "rebase")]
)
def test_base_requirement_is_evidence_for_supervisor(target, monkeypatch, action, expected):
    from backend.core.shared.models.agent_runner import SupervisorActionResult

    _, pr, inputs = target
    inputs["pr_context"] = replace(
        pr,
        mergeable=True,
        check_evidence="Update the PR branch with the latest main and rerun CI.",
    )
    supervisor = Mock(return_value=SupervisorActionResult(action))
    monkeypatch.setattr(nodes, "run_post_pr_supervisor_cycle", supervisor)
    assert nodes.evaluate_pr_supervision_once(**inputs).decision == expected
    supervisor.assert_called_once()


@pytest.mark.parametrize(
    ("base_ref", "encoded"), [("main", "main"), ("release/next", "release%2Fnext")]
)
def test_base_requirement_needs_matching_check_and_behind_comparison(
    monkeypatch, base_ref, encoded
):
    from backend.infrastructure import github_pr_ops as ops

    check = dict(
        head_sha="a",
        conclusion="failure",
        app={"slug": "github-actions"},
        id=45,
        output={"annotations_count": 1},
    )
    note = dict(
        annotation_level="failure",
        message="请同步目标分支后重新检查",
    )
    read = Mock(
        side_effect=[[note], {"status": "diverged"}, [note], {"status": "ahead"}, RuntimeError()]
    )
    monkeypatch.setattr(ops, "_request_rest_json", read)
    client = Mock()
    client._get_owner_repo.return_value = "example/repo"
    args = (client, [check], "a", {"ref": base_ref, "sha": "stale"})
    evidence = ops._failed_check_evidence(*args)
    assert "diverged" in evidence and note["message"] in evidence
    read.assert_called_with(client, f"repos/example/repo/compare/{encoded}...a")
    assert "ahead" in ops._failed_check_evidence(*args)
    assert ops._failed_check_evidence(*args) is None
    check["head_sha"] = "other"
    assert ops._failed_check_evidence(*args) is None
    assert read.call_count == 5


def test_supervisor_receives_comparison_without_changing_check_summary(target):
    _, pr, inputs = target
    evidence = '{"compare_status":"diverged","untrusted_annotations":["同步后重试"]}'
    observed = replace(pr, mergeable=True, check_evidence=evidence)
    prompt = pr_supervisor.build_supervisor_prompt(
        inputs["issue"],
        observed,
        inputs["config"],
        inputs["process_runner"],
        inputs["worktree_path"],
        [],
        [],
        pr.base_sha,
    )
    assert evidence in prompt
    assert "untrusted evidence" in prompt
    assert observed.checks_summary == pr.checks_summary
