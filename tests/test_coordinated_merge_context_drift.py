"""普通队列等待期间保持受控 PR 身份。"""

from dataclasses import replace

import pytest

from backend.core.shared.models.agent_runner import (
    AppConfig,
    AutopilotConfig,
    IssueSummary,
    PullRequestContext,
)
from backend.core.use_cases import agent_runner_merge_queue as queue
from backend.core.use_cases.coordinated_merge_queue_guard import OrdinaryQueueMember
from tests.conftest import FakeGitHubClient, FakeProcessRunner


@pytest.mark.parametrize(
    "drift_phase",
    [
        "none",
        "after_rebase",
        "after_rebase_missing",
        "after_ready",
        "after_checks",
        "node_changed",
        "node_changed_after_checks",
        "node_unreadable",
    ],
)
def test_queue_stops_when_refreshed_pr_context_changes(monkeypatch, tmp_path, drift_phase):
    """当前 PR 上下文改变或不可确认时不能合并原预留成员。"""
    issue = IssueSummary(
        number=1,
        title="fixture",
        body="",
        labels=(),
        url="https://github.com/example/repo/issues/1",
    )
    original = PullRequestContext(
        pr_url="https://github.com/example/repo/pull/11",
        branch="topic",
        head_sha="a" * 40,
        base_sha="b" * 40,
        mergeable=True,
        checks_state="SUCCESS",
        number=11,
        is_draft=drift_phase == "after_ready",
    )
    changed = replace(original, pr_url="https://github.com/example/repo/pull/12", number=12)
    github = FakeGitHubClient()
    github._issue_comments[1] = ["PR Branch: `topic`"]
    after_rebase = (
        None
        if drift_phase == "after_rebase_missing"
        else changed
        if drift_phase == "after_rebase"
        else original
    )
    contexts = iter((original, after_rebase))
    monkeypatch.setattr(
        github, "get_pull_request_context", lambda *_args, **_kwargs: next(contexts)
    )
    metadata_reads = 0

    def metadata(_pr_number):
        nonlocal metadata_reads
        metadata_reads += 1
        if drift_phase == "node_unreadable" and metadata_reads > 1:
            raise RuntimeError("repository metadata unavailable")
        changed_node = (drift_phase == "node_changed" and metadata_reads > 1) or (
            drift_phase == "node_changed_after_checks" and metadata_reads > 2
        )
        node = "other-node" if changed_node else "node-1"
        return {
            "repository": "example/repo",
            "repository_node_id": node,
            "base_repository_node_id": node,
        }

    monkeypatch.setattr(github, "get_coordinated_merge_metadata", metadata)
    monkeypatch.setattr(queue, "autopilot_hold_blocks", lambda **_: False)
    monkeypatch.setattr(queue, "create_or_reuse_worktree", lambda *_args: tmp_path)
    monkeypatch.setattr(queue, "execute_rebase", lambda **_kwargs: [])
    monkeypatch.setattr(queue, "run_verification", lambda *_args: [])
    monkeypatch.setattr(queue, "_diff_paths", lambda *_args: (["src/example.py"], False))
    monkeypatch.setattr(queue, "merge_authorization_skip_action", lambda *_args: None)
    monkeypatch.setattr(
        queue,
        "ensure_pull_request_ready",
        lambda _request: replace(changed, is_draft=False),
    )
    latest = replace(changed if drift_phase == "after_checks" else original, is_draft=False)
    monkeypatch.setattr(queue, "_wait_for_checks_green", lambda *_args, **_kwargs: (True, latest))
    config = AppConfig(
        autopilot=AutopilotConfig(require_verifier_pass=False, auto_sign_off=False),
    )
    outcome = queue._process_one(
        repo_path=tmp_path,
        config=config,
        issue=issue,
        github_client=github,
        process_runner=FakeProcessRunner(),
        supervisor_agent="auto",
        coordination_member=OrdinaryQueueMember("example/repo", "node-1", 1, 11),
    )
    merges = [call for call in github.calls if call.get("method") == "merge_pull_request"]
    if drift_phase == "none":
        assert outcome.action == "merged" and len(merges) == 1
    else:
        assert outcome.action == "skipped_coordination_hold"
        assert not merges
