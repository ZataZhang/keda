"""验证草稿 PR 创建结果未知时的提交身份核对。"""

from dataclasses import replace
from types import SimpleNamespace
from pathlib import Path

import pytest

from backend.core.shared.interfaces.agent_runner import GitHubOperationOutcomeUnknownError
from backend.core.shared.models.runner_recovery import OperationState
from backend.core.shared.models.runner_recovery_operations import draft_pr_key
from backend.core.use_cases.agent_runner_publish import _confirm_existing_draft_pr_operation
from backend.core.use_cases.agent_runner_recovery import build_operation_intent, operation_marker
from backend.infrastructure.persistence.runner_recovery_store import SqliteRunnerRecoveryStore


@pytest.mark.parametrize(
    ("local", "remote", "revision", "matches"),
    [
        ("a", "a", 2, True),
        ("a", "b", 2, False),
        ("b", "b", 2, False),
        ("a", "", 2, False),
        ("a", "a", 1, False),
    ],
)
def test_confirm_original_commit_only(
    tmp_path: Path, local: str, remote: str, revision: int, matches: bool
) -> None:
    """即使本地与远端同步前进，也不能确认原提交的创建操作。"""
    store = SqliteRunnerRecoveryStore(tmp_path / "console.db")
    intent = build_operation_intent(
        repository_id="owner/repo",
        issue_number=659,
        operation_kind="draft_pull_request_create",
        target="repos/owner/repo/pulls:issue-659:main",
        payload_text="draft",
        payload_revision=revision,
    )
    if revision == 2:
        intent = replace(intent, operation_key=draft_pr_key(intent, "a" * 40))
    key = intent.operation_key
    store.begin_operation(intent)
    assert store.transition_operation(key, [OperationState.PENDING], OperationState.IN_FLIGHT)
    assert store.transition_operation(key, [OperationState.IN_FLIGHT], OperationState.UNKNOWN)
    context = SimpleNamespace(
        pr_url="https://github.com/owner/repo/pull/675",
        branch="issue-659",
        head_sha=remote * 40,
        body=operation_marker(key),
    )
    client = SimpleNamespace(
        recovery_store=store, get_pull_request_context=lambda *args, **kwargs: context
    )

    def confirm() -> None:
        _confirm_existing_draft_pr_operation(
            github_client=client,
            issue=SimpleNamespace(number=659, url="https://github.com/owner/repo/issues/659"),
            branch=context.branch,
            base_branch="main",
            existing_pr_url=context.pr_url,
            expected_head=local * 40,
        )

    if matches:
        confirm()
    else:
        with pytest.raises(GitHubOperationOutcomeUnknownError):
            confirm()
    assert store.get_operation(key).state is (
        OperationState.CONFIRMED if matches else OperationState.UNKNOWN
    )
