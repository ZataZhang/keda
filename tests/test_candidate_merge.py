"""跨仓 Stack 交付须将正式复验提交一直绑定到远端合并请求。"""

from types import SimpleNamespace

import pytest

from backend.core.use_cases import agent_runner_merge_queue as merge_queue_module
from backend.infrastructure import github_pr_ops
from tests.conftest import FakeGitHubClient, FakeProcessRunner
from tests.test_agent_runner_merge_queue import (
    _git_state_responses,
    _make_config,
    _make_issue,
    _make_pr_context,
    worktree_path as worktree_path,
)


@pytest.mark.usefixtures("worktree_path")
@pytest.mark.parametrize("latest_head", ["abc1234", "changed"])
def test_formal_verification_pins_merge_head(tmp_path, monkeypatch, latest_head):
    """等待检查后若头提交不同则跳过，一致时将正式复验提交交给远端核对。"""
    from backend.core.use_cases import upstream_delivery

    github = FakeGitHubClient()
    branch = "issue-74"
    context = _make_pr_context(branch=branch, number=74)
    github.set_pr_context(branch, context)
    github._issue_comments[74] = [f"PR Branch: `{branch}`"]
    monkeypatch.setattr(
        upstream_delivery, "recheck_publication", lambda *args, **kwargs: context.head_sha
    )
    latest = _make_pr_context(branch=branch, number=74, head_sha=latest_head)
    monkeypatch.setattr(
        merge_queue_module, "_wait_for_checks_green", lambda *args, **kwargs: (True, latest)
    )
    merged = []
    monkeypatch.setattr(
        github, "merge_pull_request", lambda number, **kwargs: merged.append((number, kwargs))
    )
    outcome = merge_queue_module._process_one(
        repo_path=tmp_path,
        config=_make_config(require_verifier_pass=False, auto_sign_off=False),
        issue=_make_issue(number=74, labels=("agent/automated-review-passed",)),
        github_client=github,
        process_runner=FakeProcessRunner(responses=_git_state_responses(branch, context.head_sha)),
        supervisor_agent="auto",
    )
    if latest_head != context.head_sha:
        assert outcome.action == "skipped_stack_pending"
        assert not merged
    else:
        assert outcome.action == "merged"
        assert merged == [(74, {"method": "squash", "expected_head": context.head_sha})]


def test_remote_merge_requires_verified_sha(monkeypatch):
    """在读取 checks 和向 GitHub 发出写请求之间仍要求远端核对 SHA。"""
    commands = []
    client = SimpleNamespace(_get_owner_repo=lambda: "org/beta")
    monkeypatch.setattr(
        github_pr_ops,
        "send_github_write_command",
        lambda client, command, **kwargs: commands.append(command),
    )
    github_pr_ops.merge_pull_request(client, 74, expected_head="f" * 40)
    assert commands == [["gh", "pr", "merge", "74", "--squash", "--match-head-commit", "f" * 40]]
