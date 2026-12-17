"""验证未决草稿创建的提交绑定与跨进程对账。"""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.core.shared.interfaces.agent_runner import GitHubOperationOutcomeUnknownError
from backend.core.shared.models.agent_runner import CommandResult
from backend.core.shared.models.runner_recovery import OperationState
from backend.core.shared.models.runner_recovery_operations import (
    build_operation_intent,
    operation_marker,
)
from backend.core.use_cases.agent_runner_publish import _confirm_existing_draft_pr_operation
from backend.infrastructure.github_client import GitHubCliClient
from backend.infrastructure.persistence.runner_recovery_store import SqliteRunnerRecoveryStore
from tests.test_github_client import FakeProcessRunner


@pytest.fixture
def store(tmp_path: Path) -> SqliteRunnerRecoveryStore:
    """用独立数据库验证真实持久化行为。"""
    return SqliteRunnerRecoveryStore(tmp_path / "runner.db")


@pytest.mark.parametrize("original_sha", [None, "b" * 40])
def test_existing_pr_requires_original_head(
    store: SqliteRunnerRecoveryStore, original_sha: str | None
) -> None:
    """缺失原始提交或远端发生变化时，不能仅凭标记确认。"""
    intent = build_operation_intent(
        repository_id="owner/repo",
        issue_number=73,
        operation_kind="draft_pull_request_create",
        target="repos/owner/repo/pulls:topic:main",
        payload_text="draft",
        draft_head_sha=original_sha,
    )
    store.begin_operation(intent)
    assert store.transition_operation(
        intent.operation_key, [OperationState.PENDING], OperationState.UNKNOWN
    )
    context = SimpleNamespace(
        pr_url="https://github.com/owner/repo/pull/74",
        body=operation_marker(intent.operation_key),
        head_sha="a" * 40,
    )
    client = SimpleNamespace(
        recovery_store=store, get_pull_request_context=lambda *args, **kwargs: context
    )
    with pytest.raises(GitHubOperationOutcomeUnknownError):
        _confirm_existing_draft_pr_operation(
            github_client=client,
            issue=SimpleNamespace(number=73, url="https://github.com/owner/repo/issues/73"),
            branch="topic",
            base_branch="main",
            existing_pr_url=context.pr_url,
        )
    assert store.get_operation(intent.operation_key).state is OperationState.UNKNOWN


@pytest.mark.parametrize("remote_sha", ["a" * 40, "b" * 40, None])
@pytest.mark.parametrize("changed_body", [False, True])
def test_draft_marker_requires_bound_commit(
    tmp_path: Path, store: SqliteRunnerRecoveryStore, remote_sha: str | None, changed_body: bool
) -> None:
    """原载荷和变更后的载荷都必须核对原始提交，不能再次发送。"""
    intent = build_operation_intent(
        repository_id="owner/repo",
        issue_number=73,
        operation_kind="draft_pull_request_create",
        target="repos/owner/repo/pulls:topic:main",
        payload_text='["title","body","main","topic"]',
        draft_head_sha="a" * 40,
    )
    store.begin_operation(intent)
    assert store.transition_operation(
        intent.operation_key, [OperationState.PENDING], OperationState.UNKNOWN
    )
    url = "https://github.com/owner/repo/pull/74"
    remote = {
        "body": operation_marker(intent.operation_key),
        "html_url": url,
        "head": {"sha": remote_sha},
    }

    class RemoteRunner(FakeProcessRunner):
        def run(self, command, *, cwd, check=True, **kwargs):
            if tuple(command) == ("git", "branch", "--show-current"):
                return CommandResult(tuple(command), 0, "topic", "")
            if tuple(command[:2]) == ("gh", "api"):
                assert "--paginate" in command
                return CommandResult(tuple(command), 0, json.dumps([[remote]]), "")
            assert tuple(command[:3]) != ("gh", "pr", "create")
            return super().run(command, cwd=cwd, check=check, **kwargs)

    client = GitHubCliClient(tmp_path, RemoteRunner(), recovery_store=store)

    def reconcile() -> str:
        return client.create_draft_pr(
            title="title",
            body="edited" if changed_body else "body",
            base_branch="main",
            cwd=tmp_path,
            issue_number=73,
        )

    if remote_sha == "a" * 40:
        assert reconcile() == url
        assert store.get_operation(intent.operation_key).state is OperationState.CONFIRMED
    else:
        with pytest.raises(GitHubOperationOutcomeUnknownError, match="head"):
            reconcile()
        assert store.get_operation(intent.operation_key).state is OperationState.UNKNOWN
