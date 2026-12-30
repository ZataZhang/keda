"""Tests for the GitHub CLI infrastructure adapter."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

from backend.core.shared.interfaces.agent_runner import (
    GitHubApiPermissionError,
    GitHubOperationOutcomeUnknownError,
    GitHubApiUnavailableError,
)
from backend.core.shared.models.agent_runner import CommandResult, LabelConfig
from backend.core.shared.models.runner_recovery import OperationState
from backend.core.use_cases.agent_runner_recovery import build_operation_intent
from backend.infrastructure.github_client import (
    GitHubCliClient,
    sanitize_github_body,
)
from backend.infrastructure.github_pr_ops import _request_rest_json
from backend.infrastructure.github_helpers import _github_command_write_hint
from backend.infrastructure.github_workflow_ops import (
    get_issue_label_actor_permission,
    sync_workflow_labels,
)
from backend.infrastructure.persistence.runner_recovery_store import SqliteRunnerRecoveryStore
from tests.conftest import FakeProcessRunner as _FakeProcessRunner


class FakeProcessRunner(_FakeProcessRunner):
    """模拟固定 Git remote 和空 Issue 响应的 GitHub CLI 假执行器。"""

    def __init__(self, responses: dict[tuple[str, ...], CommandResult] | None = None) -> None:
        super().__init__(responses)

    def run(self, command, *, cwd, check=True, **kwargs):  # type: ignore[override]
        if tuple(command) == ("git", "remote", "-v"):
            return CommandResult(
                command=tuple(command),
                return_code=0,
                stdout=(
                    "origin https://github.com/owner/repo.git (fetch)\n"
                    "origin https://github.com/owner/repo.git (push)\n"
                ),
                stderr="",
            )
        result = super().run(command, cwd=cwd, check=check, **kwargs)
        command_list = list(command)
        if (
            not result.stdout
            and command_list[:4] == ["gh", "api", "-X", "GET"]
            and len(command_list) > 4
        ):
            endpoint_parts = command_list[4].split("/")
            issue_number = endpoint_parts[-1]
            if "issues" in endpoint_parts and issue_number.isdigit():
                return CommandResult(
                    command=tuple(command),
                    return_code=0,
                    stdout=json.dumps(
                        {
                            "number": int(issue_number),
                            "title": "",
                            "html_url": f"https://github.com/owner/repo/issues/{issue_number}",
                            "labels": [],
                            "body": "",
                            "state": "open",
                        }
                    ),
                    stderr="",
                )
        return result


class _BodyCapturingRunner(FakeProcessRunner):
    """记录文件字段中正文内容的进程执行器。"""

    def __init__(self) -> None:
        super().__init__()
        self.body_files: list[str] = []

    def run(self, command, *, cwd, **kwargs):  # type: ignore[override]
        command_list = list(command)
        if "--body-file" in command_list:
            body_path = command_list[command_list.index("--body-file") + 1]
            self.body_files.append(Path(body_path).read_text(encoding="utf-8"))
        else:
            body_field = next(
                (token for token in command_list if token.startswith("body=@")),
                None,
            )
            if body_field is not None:
                self.body_files.append(
                    Path(body_field.removeprefix("body=@")).read_text(encoding="utf-8")
                )
        return super().run(command, cwd=cwd, **kwargs)


def test_sanitize_github_body_strips_request_breaking_control_characters() -> None:
    """Control characters that trigger GitHub's 400 must be removed."""
    raw_body = "ok\x00 line\x1b[31m colored\x07 bell\x7f del\ttab\nnewline\r"

    sanitized = sanitize_github_body(raw_body)

    assert "\x00" not in sanitized
    assert "\x1b" not in sanitized
    assert "\x07" not in sanitized
    assert "\x7f" not in sanitized
    # Tabs, newlines and carriage returns are valid Markdown and preserved.
    assert "\ttab" in sanitized
    assert "\nnewline" in sanitized
    assert sanitized.endswith("\r")


def test_sync_workflow_labels_creates_unique_sorted_labels(tmp_path: Path) -> None:
    """工作流标签按名称排序并去重后写入当前仓库。"""
    runner = FakeProcessRunner()
    github_client = GitHubCliClient(tmp_path, runner)

    sync_workflow_labels(
        github_client, ["kc:workflow/secure", "kc:workflow/standard", "kc:workflow/secure"]
    )

    create_calls = [call for call in runner.calls if call[:3] == ["gh", "label", "create"]]
    assert [call[3] for call in create_calls] == [
        "kc:workflow/secure",
        "kc:workflow/standard",
    ]
    assert all("--force" in call for call in create_calls)


@pytest.mark.parametrize("timestamp", ["2026-12-15T00:00:00Z", "2026-12-14T00:00:00Z", None])
def test_issue_workflow_label_permission_uses_latest_addition_event(
    tmp_path: Path, timestamp: str | None
) -> None:
    """授权检查按最近标签添加事件查询该操作者当前仓库权限。"""
    event_command = (
        "gh",
        "api",
        "--paginate",
        "--slurp",
        "repos/owner/repo/issues/17/events?per_page=100",
    )
    permission_command = (
        "gh",
        "api",
        "repos/owner/repo/collaborators/new-maintainer/permission",
    )
    runner = FakeProcessRunner(
        {
            event_command: CommandResult(
                command=event_command,
                return_code=0,
                stdout=json.dumps(
                    [
                        [
                            {
                                "event": "labeled",
                                "label": {"name": "kc:workflow/fast-fix"},
                                "created_at": "2026-12-14T00:00:00Z",
                                "actor": {"login": "old-maintainer"},
                            },
                            {
                                "event": "labeled",
                                "label": {"name": "kc:workflow/fast-fix"},
                                "created_at": timestamp,
                                "actor": {"login": "new-maintainer"},
                            },
                        ]
                    ]
                ),
                stderr="",
            ),
            permission_command: CommandResult(
                command=permission_command,
                return_code=0,
                stdout=json.dumps({"permission": "maintain"}),
                stderr="",
            ),
        }
    )
    github_client = GitHubCliClient(tmp_path, runner)

    result = get_issue_label_actor_permission(github_client, 17, "kc:workflow/fast-fix")

    if timestamp is None:
        assert result is None
        assert len(runner.calls) == 1
        return
    assert result == ("new-maintainer", "maintain")
    assert permission_command in [tuple(call) for call in runner.calls]


def test_sanitize_github_body_truncates_oversized_body_keeping_head_and_tail() -> None:
    """Oversized bodies are middle-truncated below GitHub's size limit."""
    raw_body = "H" * 50 + "M" * 100_000 + "T" * 50

    sanitized = sanitize_github_body(raw_body, max_length=2000)

    assert len(sanitized) <= 2000
    assert sanitized.startswith("H" * 50)
    assert sanitized.endswith("T" * 50)
    assert "truncated to fit GitHub's size limit" in sanitized


def test_comment_issue_sanitizes_body_before_posting(tmp_path: Path) -> None:
    """A failure comment with raw control characters must be scrubbed.

    Regression for Issue #84: agent CLI output embedded raw control bytes,
    so the GitHub comment endpoint got a 400 and the failure reason was never posted.
    """
    capturing_runner = _BodyCapturingRunner()
    github_client = GitHubCliClient(tmp_path, capturing_runner)

    github_client.comment_issue(84, "## Agent Runner Failed\x00\x1b bad bytes")

    assert capturing_runner.body_files == ["## Agent Runner Failed bad bytes"]


def test_journaled_draft_pr_create_uses_supplied_worktree_directory(tmp_path: Path) -> None:
    """账本包装的 Draft PR 命令必须在实际 Issue worktree 中运行。"""

    class CwdCapturingRunner(FakeProcessRunner):
        def __init__(self) -> None:
            super().__init__()
            self.cwd_by_command: list[tuple[tuple[str, ...], Path]] = []

        def run(self, command, *, cwd, check=True, **kwargs):  # type: ignore[override]
            command_tuple = tuple(command)
            self.cwd_by_command.append((command_tuple, cwd))
            if command_tuple == ("git", "rev-parse", "HEAD"):
                return CommandResult(command_tuple, 0, "a" * 40, "")
            if command_tuple == ("git", "branch", "--show-current"):
                return CommandResult(
                    command=command_tuple,
                    return_code=0,
                    stdout="issue-73\n",
                    stderr="",
                )
            if command_tuple[:3] == ("gh", "pr", "create"):
                return CommandResult(
                    command=command_tuple,
                    return_code=0,
                    stdout="https://github.com/owner/repo/pull/73\n",
                    stderr="",
                )
            return super().run(command, cwd=cwd, check=check, **kwargs)

    repository_path = tmp_path / "repository"
    worktree_path = tmp_path / "worktrees" / "issue-73"
    process_runner = CwdCapturingRunner()
    recovery_store = SqliteRunnerRecoveryStore(tmp_path / "runner.db")
    github_client = GitHubCliClient(
        repository_path,
        process_runner,
        recovery_store=recovery_store,
    )

    pull_request_url = github_client.create_draft_pr(
        title="[Agent] preserve the worktree branch",
        body="Recovery regression.",
        base_branch="main",
        cwd=worktree_path,
        issue_number=73,
    )

    create_call = next(
        cwd
        for command, cwd in process_runner.cwd_by_command
        if command[:3] == ("gh", "pr", "create")
    )
    assert create_call == worktree_path
    assert create_call != repository_path
    assert pull_request_url == "https://github.com/owner/repo/pull/73"


def test_journaled_draft_pr_permission_denial_keeps_typed_failure(tmp_path: Path) -> None:
    """明确的创建权限拒绝应记为已拒绝，并把权限异常交给发布层。"""

    class DeniedCreateRunner(FakeProcessRunner):
        def run(self, command, *, cwd, check=True, **kwargs):  # type: ignore[override]
            command_tuple = tuple(command)
            if command_tuple == ("git", "rev-parse", "HEAD"):
                return CommandResult(command_tuple, 0, "a" * 40, "")
            if command_tuple == ("git", "branch", "--show-current"):
                return CommandResult(command_tuple, 0, "issue-73\n", "")
            if command_tuple[:3] == ("gh", "pr", "create"):
                self.calls.append(list(command_tuple))
                return CommandResult(
                    command_tuple, 1, "", "HTTP 403: Resource not accessible by integration"
                )
            return super().run(command, cwd=cwd, check=check, **kwargs)

    process_runner = DeniedCreateRunner()
    recovery_store = SqliteRunnerRecoveryStore(tmp_path / "runner.db")
    github_client = GitHubCliClient(tmp_path, process_runner, recovery_store=recovery_store)

    with pytest.raises(GitHubApiPermissionError):
        github_client.create_draft_pr(
            title="[Agent] draft",
            body="Recovery regression.",
            base_branch="main",
            cwd=tmp_path,
            issue_number=73,
        )

    assert sum(command[:3] == ["gh", "pr", "create"] for command in process_runner.calls) == 1
    operation_intent = build_operation_intent(
        repository_id="owner/repo",
        issue_number=73,
        payload_revision=2,
        operation_kind="draft_pull_request_create",
        target="repos/owner/repo/pulls:issue-73:main",
        payload_text='["[Agent] draft","Recovery regression.","main","issue-73"]',
    )
    from backend.core.shared.models.runner_recovery_operations import draft_pr_key

    operation_record = recovery_store.get_operation(draft_pr_key(operation_intent, "a" * 40))
    assert operation_record is not None
    assert operation_record.state is OperationState.REJECTED


@pytest.mark.parametrize("remote_head", [None, "a" * 40, "b" * 40])
def test_journaled_draft_pr_reconciles_before_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, remote_head: str | None
) -> None:
    """Draft PR 创建遇断连记为 UNKNOWN 后，仅确认远端无 PR 时补发，提交变化时停止。"""
    monkeypatch.setattr("backend.infrastructure.github_pr_ops.time.sleep", lambda _s: None)
    monkeypatch.setattr(
        "backend.core.shared.models.runner_recovery_operations.time.sleep", lambda _s: None
    )

    class TransientDisconnectThenCreateRunner(FakeProcessRunner):
        def __init__(self) -> None:
            super().__init__()
            self.pr_create_attempts = 0

        def run(self, command, *, cwd, check=True, **kwargs):  # type: ignore[override]
            command_tuple = tuple(command)
            if command_tuple == ("git", "rev-parse", "HEAD"):
                return CommandResult(command_tuple, 0, "a" * 40, "")
            if command_tuple == ("git", "branch", "--show-current"):
                return CommandResult(command_tuple, 0, "issue-222\n", "")
            if command_tuple[:2] == ("gh", "api") and any(
                "repos/owner/repo/pulls?" in arg for arg in command_tuple
            ):
                if remote_head is not None:
                    remote_pr = {
                        "head": {"sha": remote_head},
                        "body": self.pr_body,
                        "html_url": "https://github.com/owner/repo/pull/222",
                    }
                    return CommandResult(command_tuple, 0, json.dumps([[remote_pr]]), "")
                return CommandResult(command_tuple, 0, "[]\n", "")
            if command_tuple[:3] == ("gh", "pr", "create"):
                self.pr_body = Path(
                    command_tuple[command_tuple.index("--body-file") + 1]
                ).read_text(encoding="utf-8")
                self.pr_create_attempts += 1
                if self.pr_create_attempts == 1:
                    return CommandResult(command_tuple, 1, "", "HTTP 502: Bad Gateway")
                return CommandResult(
                    command_tuple, 0, "https://github.com/owner/repo/pull/222\n", ""
                )
            return super().run(command, cwd=cwd, check=check, **kwargs)

    process_runner = TransientDisconnectThenCreateRunner()
    recovery_store = SqliteRunnerRecoveryStore(tmp_path / "runner.db")
    github_client = GitHubCliClient(tmp_path, process_runner, recovery_store=recovery_store)

    def create():
        return github_client.create_draft_pr(
            title="[Agent] fix #222",
            body="Draft PR body.",
            base_branch="main",
            cwd=tmp_path,
            issue_number=222,
        )

    if remote_head == "b" * 40:
        with pytest.raises(GitHubOperationOutcomeUnknownError):
            create()
        assert process_runner.pr_create_attempts == 1
        return
    assert create() == "https://github.com/owner/repo/pull/222"
    assert process_runner.pr_create_attempts == (2 if remote_head is None else 1)


def test_journaled_draft_pr_supersedes_prior_unknown_after_confirmed_absence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """旧 payload 的 UNKNOWN 记录在确认远端无 PR 后应被标记失效并放行新 Draft PR 创建。"""
    monkeypatch.setattr("backend.infrastructure.github_pr_ops.time.sleep", lambda _s: None)

    class EmptyRemoteThenCreateRunner(FakeProcessRunner):
        def run(self, command, *, cwd, check=True, **kwargs):  # type: ignore[override]
            command_tuple = tuple(command)
            if command_tuple == ("git", "rev-parse", "HEAD"):
                return CommandResult(command_tuple, 0, "a" * 40, "")
            if command_tuple == ("git", "branch", "--show-current"):
                return CommandResult(command_tuple, 0, "issue-222\n", "")
            if command_tuple[:2] == ("gh", "api") and any(
                "repos/owner/repo/pulls?" in arg for arg in command_tuple
            ):
                return CommandResult(command_tuple, 0, "[]\n", "")
            if command_tuple[:3] == ("gh", "pr", "create"):
                return CommandResult(
                    command_tuple, 0, "https://github.com/owner/repo/pull/223\n", ""
                )
            return super().run(command, cwd=cwd, check=check, **kwargs)

    recovery_store = SqliteRunnerRecoveryStore(tmp_path / "runner.db")
    prior_intent = build_operation_intent(
        repository_id="owner/repo",
        issue_number=222,
        operation_kind="draft_pull_request_create",
        target="repos/owner/repo/pulls:issue-222:main",
        payload_text='["[Agent] old title","Old body.","main","issue-222"]',
    )
    recovery_store.begin_operation(prior_intent)
    assert recovery_store.transition_operation(
        prior_intent.operation_key,
        [OperationState.PENDING],
        OperationState.IN_FLIGHT,
    )
    assert recovery_store.transition_operation(
        prior_intent.operation_key,
        [OperationState.IN_FLIGHT],
        OperationState.UNKNOWN,
        last_error="HTTP 502: Bad Gateway",
    )

    process_runner = EmptyRemoteThenCreateRunner()
    github_client = GitHubCliClient(tmp_path, process_runner, recovery_store=recovery_store)

    pr_url = github_client.create_draft_pr(
        title="[Agent] revised title",
        body="Revised body.",
        base_branch="main",
        cwd=tmp_path,
        issue_number=222,
    )

    assert pr_url == "https://github.com/owner/repo/pull/223"
    prior_record = recovery_store.get_operation(prior_intent.operation_key)
    assert prior_record is not None
    assert prior_record.state is OperationState.REJECTED


def test_journaled_comment_retries_when_gh_proves_request_was_not_sent(tmp_path: Path) -> None:
    """严格账本把 gh 非零返回诊断交给恢复分类器后可安全补发。"""

    class ConnectionRefusedThenSuccessRunner(_BodyCapturingRunner):
        def __init__(self) -> None:
            super().__init__()
            self.comment_attempts = 0

        def run(self, command, *, cwd, check=True, **kwargs):  # type: ignore[override]
            command_list = list(command)
            if (
                command_list[:4] == ["gh", "api", "-X", "POST"]
                and "repos/owner/repo/issues/84/comments" in command_list
            ):
                self.comment_attempts += 1
                if self.comment_attempts == 1:
                    return CommandResult(
                        command=tuple(command),
                        return_code=1,
                        stdout="",
                        stderr="dial tcp 127.0.0.1:443: connect: connection refused",
                    )
                return CommandResult(
                    command=tuple(command),
                    return_code=0,
                    stdout=json.dumps({"id": 91}),
                    stderr="",
                )
            return super().run(command, cwd=cwd, check=check, **kwargs)

    runner = ConnectionRefusedThenSuccessRunner()
    recovery_store = SqliteRunnerRecoveryStore(tmp_path / "runner.db")
    github_client = GitHubCliClient(
        tmp_path,
        runner,
        recovery_store=recovery_store,
    )

    github_client.comment_issue(84, "A recoverable report")

    operation_rows = recovery_store.list_unresolved_operations("repo:owner/repo:issue:84")
    assert runner.comment_attempts == 2
    assert operation_rows == []
    intent = build_operation_intent(
        repository_id="owner/repo",
        issue_number=84,
        operation_kind="issue_comment",
        target="repos/owner/repo/issues/84/comments",
        payload_text="A recoverable report",
    )
    confirmed_comment = recovery_store.get_operation(intent.operation_key)
    assert confirmed_comment is not None
    assert confirmed_comment.state is OperationState.CONFIRMED
    assert confirmed_comment.remote_reference == "91"


def test_edit_issue_comment_passes_body_as_gh_api_file_field(tmp_path: Path) -> None:
    """Editing a comment must read the body via ``gh api -F body=@<file>``.

    Regression for Issue #89: the field was built as ``body@<file>`` (missing the
    ``=``), so ``gh api`` rejected it with ``invalid key`` on every edit. Only the
    first write to a comment survived (that path creates via the Issue comments REST endpoint),
    so the in-place-edited attempt-history comment silently froze at its first row.
    """
    fake_runner = FakeProcessRunner()
    github_client = GitHubCliClient(tmp_path, fake_runner)

    github_client.edit_issue_comment(5029728609, "## Attempt History\n| body |")

    api_calls = [call for call in fake_runner.calls if "api" in call and "-F" in call]
    assert len(api_calls) == 1, fake_runner.calls
    argv = api_calls[0]
    assert "PATCH" in argv
    assert "repos/owner/repo/issues/comments/5029728609" in argv
    field_value = argv[argv.index("-F") + 1]
    # ``gh api`` reads a field value from a file only with the ``key=@file`` form;
    # the buggy ``key@file`` form is parsed as an invalid key and rejected.
    assert field_value.startswith("body=@"), field_value


def test_default_request_timeout_applies_to_gh_calls_and_call_timeout_overrides_it(
    tmp_path: Path,
) -> None:
    """租约客户端可为所有 gh 命令设置上限，单次显式超时仍优先。"""

    class TimeoutCapturingRunner:
        def __init__(self) -> None:
            self.timeouts: list[int | None] = []

        def run(self, command, *, cwd, check=True, timeout=None, **kwargs):  # type: ignore[no-untyped-def]
            self.timeouts.append(timeout)
            return CommandResult(
                command=tuple(command),
                return_code=0,
                stdout="",
                stderr="",
            )

    runner = TimeoutCapturingRunner()
    github_client = GitHubCliClient(
        tmp_path,
        runner,  # type: ignore[arg-type]
        request_timeout_seconds=5,
    )
    command = ["gh", "api", "-X", "PATCH", "repos/owner/repo/issues/comments/1"]

    github_client._run_with_retry(command, cwd=tmp_path)
    github_client._run_with_retry(command, cwd=tmp_path, timeout=2)

    assert runner.timeouts == [5, 2]


def test_delete_issue_comment_uses_comment_rest_endpoint(tmp_path: Path) -> None:
    """删除评论时只调用指定 comment 的 GitHub REST endpoint。"""
    fake_runner = FakeProcessRunner()
    github_client = GitHubCliClient(tmp_path, fake_runner)

    github_client.delete_issue_comment(5029728609)

    api_calls = [call for call in fake_runner.calls if "api" in call]
    assert len(api_calls) == 1, fake_runner.calls
    assert api_calls[0][api_calls[0].index("-X") + 1] == "DELETE"
    assert "repos/owner/repo/issues/comments/5029728609" in api_calls[0]


def test_list_issue_comments_requests_comments_field(tmp_path: Path) -> None:
    """Issue 评论读取应解析 REST 分页响应。"""
    command = (
        "gh",
        "api",
        "-X",
        "GET",
        "--paginate",
        "--slurp",
        "repos/owner/repo/issues/23/comments",
        "-F",
        "per_page=100",
    )
    fake_runner = FakeProcessRunner(
        responses={
            command: CommandResult(
                command=command,
                return_code=0,
                stdout=json.dumps(
                    [
                        [
                            {"id": 1, "body": "first"},
                            {"id": 2, "body": ""},
                            {"id": 3, "body": "second"},
                        ]
                    ]
                ),
                stderr="",
            )
        }
    )
    github_client = GitHubCliClient(tmp_path, fake_runner)

    comments = github_client.list_issue_comments(23)

    assert comments == ["first", "second"]
    assert fake_runner.calls == [
        list(command),
    ]


def test_strict_issue_comment_query_raises_on_gh_failure(tmp_path: Path) -> None:
    """快照扫描严格读取评论时，REST 请求失败不能伪装成空列表。"""
    command = (
        "gh",
        "api",
        "-X",
        "GET",
        "--paginate",
        "--slurp",
        "repos/owner/repo/issues/23/comments",
        "-F",
        "per_page=100",
    )
    fake_runner = FakeProcessRunner(
        responses={
            command: CommandResult(
                command=command,
                return_code=1,
                stdout="",
                stderr="GitHub unavailable",
            )
        }
    )
    github_client = GitHubCliClient(tmp_path, fake_runner)

    assert github_client.list_issue_comments(23) == []
    with pytest.raises(RuntimeError, match="Cannot read Issue #23 comments"):
        github_client.list_issue_comments(23, require_success=True)


@pytest.mark.parametrize(
    ("method_name", "state"),
    [("find_open_pr_by_head", "open"), ("find_merged_pr_by_head", "merged")],
)
def test_strict_pr_head_queries_raise_on_gh_failure(
    tmp_path: Path, method_name: str, state: str
) -> None:
    """严格 REST 查询 PR 状态时，API 失败不能伪装成 PR 不存在。"""
    query_state = "open" if state == "open" else "closed"
    command = (
        "gh",
        "api",
        "-X",
        "GET",
        f"repos/owner/repo/pulls?state={query_state}&head=owner%3Aissue-23",
        "-F",
        "per_page=100",
    )
    fake_runner = FakeProcessRunner(
        responses={
            command: CommandResult(
                command=command,
                return_code=1,
                stdout="",
                stderr="GitHub unavailable",
            )
        }
    )
    github_client = GitHubCliClient(tmp_path, fake_runner)
    github_client._owner_repo_cache = "owner/repo"

    with pytest.raises(RuntimeError):
        getattr(github_client, method_name)("issue-23", require_success=True)


@pytest.mark.parametrize(
    ("method_name", "state"),
    [("find_open_pr_by_head", "open"), ("find_merged_pr_by_head", "merged")],
)
def test_strict_pr_head_queries_reject_empty_success_response(
    tmp_path: Path, method_name: str, state: str
) -> None:
    """严格 PR 查询的空 stdout 不能被当成成功的无结果响应。"""
    query_state = "open" if state == "open" else "closed"
    command = (
        "gh",
        "api",
        "-X",
        "GET",
        f"repos/owner/repo/pulls?state={query_state}&head=owner%3Aissue-23",
        "-F",
        "per_page=100",
    )
    fake_runner = FakeProcessRunner(
        responses={
            command: CommandResult(
                command=command,
                return_code=0,
                stdout="",
                stderr="",
            )
        }
    )
    github_client = GitHubCliClient(tmp_path, fake_runner)
    github_client._owner_repo_cache = "owner/repo"

    with pytest.raises(RuntimeError, match="empty response"):
        getattr(github_client, method_name)("issue-23", require_success=True)


def test_list_pr_comments_requests_comments_field(tmp_path: Path) -> None:
    """PR conversation comment loading should use the REST comments endpoint."""
    command = (
        "gh",
        "api",
        "-X",
        "GET",
        "--paginate",
        "--slurp",
        "repos/owner/repo/issues/26/comments",
        "-F",
        "per_page=100",
    )
    fake_runner = FakeProcessRunner(
        responses={
            command: CommandResult(
                command=command,
                return_code=0,
                stdout=json.dumps([[{"body": "review"}, {"body": None}, {"body": "done"}]]),
                stderr="",
            )
        }
    )
    github_client = GitHubCliClient(tmp_path, fake_runner)
    github_client._owner_repo_cache = "owner/repo"

    comments = github_client.list_pr_comments(26)

    assert comments == ["review", "done"]
    assert fake_runner.calls == [list(command)]


def test_get_pull_request_context_uses_supported_rollup_field(
    tmp_path: Path,
) -> None:
    """PR context loading should combine REST PR data and check status endpoints."""
    pr_command = (
        "gh",
        "api",
        "-X",
        "GET",
        "repos/owner/repo/pulls?state=open&head=owner%3Aissue-28",
        "-F",
        "per_page=100",
    )
    check_runs_command = (
        "gh",
        "api",
        "-X",
        "GET",
        "--paginate",
        "--slurp",
        "repos/owner/repo/commits/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa/check-runs",
        "-F",
        "per_page=100",
    )
    statuses_command = (
        "gh",
        "api",
        "-X",
        "GET",
        "repos/owner/repo/commits/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa/status",
        "-F",
        "per_page=100",
    )
    fake_runner = FakeProcessRunner(
        responses={
            pr_command: CommandResult(
                command=pr_command,
                return_code=0,
                stdout=json.dumps(
                    [
                        {
                            "html_url": "https://github.com/example/repo/pull/28",
                            "number": 28,
                            "body": "",
                            "head": {
                                "ref": "issue-28",
                                "sha": "a" * 40,
                            },
                            "base": {"sha": "b" * 40},
                            "mergeable": False,
                            "draft": True,
                        }
                    ]
                ),
                stderr="",
            ),
            check_runs_command: CommandResult(
                command=check_runs_command,
                return_code=0,
                stdout=json.dumps(
                    [
                        {
                            "total_count": 1,
                            "check_runs": [
                                {
                                    "name": "lint",
                                    "status": "completed",
                                    "conclusion": "failure",
                                    "details_url": "https://checks.example/lint",
                                }
                            ],
                        }
                    ]
                ),
                stderr="",
            ),
            statuses_command: CommandResult(
                command=statuses_command,
                return_code=0,
                stdout=json.dumps(
                    {
                        "state": "success",
                        "total_count": 1,
                        "statuses": [{"context": "unit", "state": "success"}],
                    }
                ),
                stderr="",
            ),
        }
    )
    github_client = GitHubCliClient(tmp_path, fake_runner)
    github_client._owner_repo_cache = "owner/repo"

    pr_context = github_client.get_pull_request_context("issue-28")

    assert pr_context is not None
    assert pr_context.pr_url == "https://github.com/example/repo/pull/28"
    assert pr_context.is_draft is True
    assert pr_context.mergeable is False
    assert pr_context.checks_state == "FAILURE"
    assert pr_context.checks_summary == (
        "lint (status=COMPLETED, conclusion=FAILURE) https://checks.example/lint",
    )
    assert fake_runner.calls == [
        list(pr_command),
        list(check_runs_command),
        list(statuses_command),
    ]


def test_get_pull_request_context_empty_rollup_has_no_checks_state(
    tmp_path: Path,
) -> None:
    """Empty REST check endpoints should stay compatible with repositories without CI."""
    pr_command = (
        "gh",
        "api",
        "-X",
        "GET",
        "repos/owner/repo/pulls?state=open&head=owner%3Aissue-1",
        "-F",
        "per_page=100",
    )
    check_runs_command = (
        "gh",
        "api",
        "-X",
        "GET",
        "--paginate",
        "--slurp",
        "repos/owner/repo/commits/cccccccccccccccccccccccccccccccccccccccc/check-runs",
        "-F",
        "per_page=100",
    )
    statuses_command = (
        "gh",
        "api",
        "-X",
        "GET",
        "repos/owner/repo/commits/cccccccccccccccccccccccccccccccccccccccc/status",
        "-F",
        "per_page=100",
    )
    fake_runner = FakeProcessRunner(
        responses={
            pr_command: CommandResult(
                command=pr_command,
                return_code=0,
                stdout=json.dumps(
                    [
                        {
                            "html_url": "https://github.com/example/repo/pull/1",
                            "number": 1,
                            "body": "",
                            "head": {
                                "ref": "issue-1",
                                "sha": "c" * 40,
                            },
                            "base": {"sha": "d" * 40},
                            "mergeable": True,
                            "draft": False,
                        }
                    ]
                ),
                stderr="",
            ),
            check_runs_command: CommandResult(
                command=check_runs_command,
                return_code=0,
                stdout=json.dumps([{"total_count": 0, "check_runs": []}]),
                stderr="",
            ),
            statuses_command: CommandResult(
                command=statuses_command,
                return_code=0,
                stdout=json.dumps({"state": "pending", "total_count": 0, "statuses": []}),
                stderr="",
            ),
        }
    )
    github_client = GitHubCliClient(tmp_path, fake_runner)
    github_client._owner_repo_cache = "owner/repo"

    pr_context = github_client.get_pull_request_context("issue-1")

    assert pr_context is not None
    assert pr_context.mergeable is True
    assert pr_context.is_draft is False
    assert pr_context.checks_state is None
    assert pr_context.checks_summary == ()
    assert fake_runner.calls == [
        list(pr_command),
        list(check_runs_command),
        list(statuses_command),
    ]


def test_mark_pull_request_ready_uses_gh_pr_ready(tmp_path: Path) -> None:
    """GitHub adapter 使用 gh 的 Draft-to-Ready 命令。"""
    command = ("gh", "pr", "ready", "281")
    fake_runner = FakeProcessRunner(
        responses={command: CommandResult(command=command, return_code=0, stdout="", stderr="")}
    )
    github_client = GitHubCliClient(tmp_path, fake_runner)

    github_client.mark_pull_request_ready(281)

    assert fake_runner.calls == [list(command)]


def test_mark_pull_request_ready_raises_when_gh_rejects_transition(tmp_path: Path) -> None:
    """GitHub 拒绝 Ready 转换时 adapter 必须报告失败。"""
    command = ("gh", "pr", "ready", "281")
    fake_runner = FakeProcessRunner(
        responses={
            command: CommandResult(
                command=command,
                return_code=1,
                stdout="",
                stderr="GitHub unavailable",
            )
        }
    )
    github_client = GitHubCliClient(tmp_path, fake_runner)

    with pytest.raises(RuntimeError, match="gh pr ready failed for PR #281"):
        github_client.mark_pull_request_ready(281)


def test_edit_issue_labels_only_removes_attached_labels(tmp_path: Path) -> None:
    """标签更新不应请求 REST 删除 Issue 上不存在的标签。"""
    get_issue_command = (
        "gh",
        "api",
        "-X",
        "GET",
        "repos/owner/repo/issues/27",
    )
    add_label_command = (
        "gh",
        "api",
        "-X",
        "POST",
        "repos/owner/repo/issues/27/labels",
        "-f",
        "labels[]=agent/failed",
    )
    remove_label_command = (
        "gh",
        "api",
        "-X",
        "DELETE",
        "repos/owner/repo/issues/27/labels/agent%2Frunning",
    )
    fake_runner = FakeProcessRunner(
        responses={
            get_issue_command: CommandResult(
                command=get_issue_command,
                return_code=0,
                stdout=json.dumps(
                    {
                        "number": 27,
                        "state": "open",
                        "labels": [
                            {"name": "agent/running"},
                            {"name": "source/prd"},
                        ],
                    }
                ),
                stderr="",
            )
        }
    )
    github_client = GitHubCliClient(tmp_path, fake_runner)

    github_client.edit_issue_labels(
        27,
        add=["agent/failed"],
        remove=["agent/ready", "agent/running", "agent/supervising"],
    )

    assert fake_runner.calls == [
        list(get_issue_command),
        list(add_label_command),
        list(remove_label_command),
    ]


def test_edit_issue_labels_skips_noop_update(tmp_path: Path) -> None:
    """标签更新无变化时不应调用 REST 修改端点。"""
    get_issue_command = (
        "gh",
        "api",
        "-X",
        "GET",
        "repos/owner/repo/issues/27",
    )
    fake_runner = FakeProcessRunner(
        responses={
            get_issue_command: CommandResult(
                command=get_issue_command,
                return_code=0,
                stdout=json.dumps(
                    {"number": 27, "state": "open", "labels": [{"name": "agent/failed"}]}
                ),
                stderr="",
            )
        }
    )
    github_client = GitHubCliClient(tmp_path, fake_runner)

    github_client.edit_issue_labels(
        27,
        add=["agent/failed"],
        remove=["agent/ready", "agent/running"],
    )

    assert fake_runner.calls == [
        list(get_issue_command),
    ]


def test_list_review_candidate_issues_uses_or_label_semantics(
    tmp_path: Path,
) -> None:
    """Review candidate query must combine results across labels (OR semantics)."""
    supervising_command = (
        "gh",
        "api",
        "-X",
        "GET",
        "repos/owner/repo/issues",
        "-f",
        "state=open",
        "-F",
        "per_page=20",
        "-f",
        "labels=agent/supervising",
    )
    review_command = (
        "gh",
        "api",
        "-X",
        "GET",
        "repos/owner/repo/issues",
        "-f",
        "state=open",
        "-F",
        "per_page=20",
        "-f",
        "labels=agent/automated-review-passed",
    )
    fake_runner = FakeProcessRunner(
        responses={
            supervising_command: CommandResult(
                command=supervising_command,
                return_code=0,
                stdout=json.dumps(
                    [
                        {
                            "number": 90,
                            "title": "supervising only",
                            "url": "https://example/90",
                            "labels": [{"name": "agent/supervising"}],
                            "body": "",
                        },
                        {
                            "number": 92,
                            "title": "both labels",
                            "url": "https://example/92",
                            "labels": [
                                {"name": "agent/supervising"},
                                {"name": "agent/automated-review-passed"},
                            ],
                            "body": "",
                        },
                    ]
                ),
                stderr="",
            ),
            review_command: CommandResult(
                command=review_command,
                return_code=0,
                stdout=json.dumps(
                    [
                        {
                            "number": 91,
                            "title": "review only",
                            "url": "https://example/91",
                            "labels": [{"name": "agent/automated-review-passed"}],
                            "body": "",
                        },
                        {
                            "number": 92,
                            "title": "both labels",
                            "url": "https://example/92",
                            "labels": [
                                {"name": "agent/supervising"},
                                {"name": "agent/automated-review-passed"},
                            ],
                            "body": "",
                        },
                    ]
                ),
                stderr="",
            ),
        }
    )
    github_client = GitHubCliClient(tmp_path, fake_runner)

    candidates = github_client.list_review_candidate_issues(
        ["agent/supervising", "agent/automated-review-passed"], 20
    )

    candidate_numbers = {candidate.number for candidate in candidates}
    assert candidate_numbers == {90, 91, 92}
    # 92 must appear exactly once even though it matches both labels.
    assert len(candidates) == 3
    assert fake_runner.calls == [
        list(supervising_command),
        list(review_command),
    ]


def test_sync_labels_creates_rework_prd_label(tmp_path: Path) -> None:
    """sync_labels must register agent/rework-prd, the Issue->PRD trigger label.

    Regression: agent/rework-prd drives create_prd_from_issue, but it was
    missing from sync_labels' specs, so ``iar init`` / ``iar labels sync`` never
    created it and the Issue-driven PRD workflow could not be triggered.
    """
    fake_runner = FakeProcessRunner()
    github_client = GitHubCliClient(tmp_path, fake_runner)

    github_client.sync_labels(LabelConfig())

    created_labels = [
        call[call.index("create") + 1]
        for call in fake_runner.calls
        if call[:3] == ["gh", "label", "create"]
    ]
    assert "agent/rework-prd" in created_labels


def test_list_rework_prd_issues_filters_label(tmp_path: Path) -> None:
    """list_rework_prd_issues 应通过 REST 按给定标签和数量上限查询。"""
    command = (
        "gh",
        "api",
        "-X",
        "GET",
        "repos/owner/repo/issues",
        "-f",
        "state=open",
        "-F",
        "per_page=5",
        "-f",
        "labels=agent/rework-prd",
    )
    fake_runner = FakeProcessRunner(
        responses={
            command: CommandResult(
                command=command,
                return_code=0,
                stdout=json.dumps(
                    [
                        {
                            "number": 7,
                            "title": "Rework PRD",
                            "html_url": "https://example/7",
                            "labels": [{"name": "agent/rework-prd"}],
                            "body": "",
                            "state": "open",
                        }
                    ]
                ),
                stderr="",
            )
        }
    )
    github_client = GitHubCliClient(tmp_path, fake_runner)

    issues = github_client.list_rework_prd_issues("agent/rework-prd", 5)

    assert len(issues) == 1
    assert issues[0].number == 7
    assert fake_runner.calls == [
        list(command),
    ]


def test_edit_issue_body_writes_via_file(tmp_path: Path) -> None:
    """edit_issue_body 应通过 REST 文件字段提交正文。"""

    class CapturingRunner(FakeProcessRunner):
        def __init__(self) -> None:
            super().__init__()
            self.captured_body: str | None = None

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
        ):
            command_list = list(command)
            body_field = next(
                (token for token in command_list if token.startswith("body=@")),
                None,
            )
            if body_field is not None:
                body_file_path = Path(body_field.removeprefix("body=@"))
                self.captured_body = body_file_path.read_text(encoding="utf-8")
            return super().run(
                command_list,
                cwd=cwd,
                check=check,
                timeout=timeout,
                capture_output=capture_output,
                input_text=input_text,
                output_protocol=output_protocol,
            )

    runner = CapturingRunner()
    github_client = GitHubCliClient(tmp_path, runner)

    github_client.edit_issue_body(9, "New body text.")

    patch_call = next(
        call for call in runner.calls if call[:2] == ["gh", "api"] and "PATCH" in call
    )
    assert patch_call[:5] == ["gh", "api", "-X", "PATCH", "repos/owner/repo/issues/9"]
    assert any(token.startswith("body=@") for token in patch_call)
    assert runner.captured_body == "New body text."


class _FlakyProcessRunner(FakeProcessRunner):
    """Process runner that fails a fixed number of times before succeeding."""

    def __init__(self, fail_count: int, error_text: str) -> None:
        super().__init__()
        self.fail_count = fail_count
        self.error_text = error_text
        self.attempts = 0

    def run(self, command, *, cwd, check=True, **kwargs):  # type: ignore[override]
        self.attempts += 1
        if self.attempts <= self.fail_count:
            exc = subprocess.CalledProcessError(
                returncode=1,
                cmd=list(command),
                output="",
                stderr=self.error_text,
            )
            if check:
                raise exc
            return CommandResult(
                command=tuple(command),
                return_code=1,
                stdout="",
                stderr=self.error_text,
            )
        return CommandResult(
            command=tuple(command),
            return_code=0,
            stdout="https://github.com/org/repo/issues/42",
            stderr="",
        )


def test_create_issue_retries_on_transient_tls_timeout(tmp_path: Path) -> None:
    """create_issue should retry when gh fails with a TLS handshake timeout."""
    runner = _FlakyProcessRunner(
        fail_count=1,
        error_text='Post "https://api.github.com/graphql": net/http: TLS handshake timeout',
    )
    github_client = GitHubCliClient(tmp_path, runner)

    with patch("backend.infrastructure.github_client.time.sleep") as mock_sleep:
        issue_url = github_client.create_issue(title="title", body="body", labels=["type/feature"])

    assert issue_url == "https://github.com/org/repo/issues/42"
    assert runner.attempts == 2
    mock_sleep.assert_called_once()


def test_presence_issue_create_does_not_retry_ambiguous_write(tmp_path: Path) -> None:
    """状态板创建超时后交给上层回读，避免直接再发创建请求。"""
    runner = _FlakyProcessRunner(fail_count=1, error_text="read operation timed out")
    github_client = GitHubCliClient(tmp_path, runner)

    with pytest.raises(GitHubApiUnavailableError, match="read operation timed out"):
        github_client.create_issue(title="title", body="body", labels=["kedacode/presence"])

    assert runner.attempts == 1


def test_create_issue_does_not_retry_permanent_errors(tmp_path: Path) -> None:
    """create_issue should fail immediately on non-transient errors."""
    runner = _FlakyProcessRunner(
        fail_count=1,
        error_text="HTTP 401: Bad credentials",
    )
    github_client = GitHubCliClient(tmp_path, runner)

    with patch("backend.infrastructure.github_client.time.sleep") as mock_sleep:
        with pytest.raises(GitHubApiPermissionError):
            github_client.create_issue(title="title", body="body", labels=[])

    assert runner.attempts == 1
    mock_sleep.assert_not_called()


def test_create_issue_reports_unavailable_after_max_retries(tmp_path: Path) -> None:
    """create_issue should report a typed outage after retrying the maximum number of times."""
    runner = _FlakyProcessRunner(
        fail_count=10,
        error_text="net/http: TLS handshake timeout",
    )
    github_client = GitHubCliClient(tmp_path, runner)

    with patch("backend.infrastructure.github_client.time.sleep"):
        with pytest.raises(GitHubApiUnavailableError, match="TLS handshake timeout"):
            github_client.create_issue(title="title", body="body", labels=[])

    assert runner.attempts == 5


def test_create_issue_retries_on_read_operation_timed_out(tmp_path: Path) -> None:
    """连接建立后读响应超时（freshai#10 真实报错）应按瞬时错误重试。"""
    runner = _FlakyProcessRunner(
        fail_count=1,
        error_text="read tcp 192.168.0.105:59997->20.205.243.168:443: read: operation timed out",
    )
    github_client = GitHubCliClient(tmp_path, runner)

    with patch("backend.infrastructure.github_client.time.sleep"):
        issue_url = github_client.create_issue(title="title", body="body", labels=[])

    assert issue_url == "https://github.com/org/repo/issues/42"
    assert runner.attempts == 2


class _TimingOutProcessRunner(FakeProcessRunner):
    """前 ``fail_count`` 次抛 TimeoutExpired，并记录收到的超时参数。"""

    def __init__(self, fail_count: int) -> None:
        super().__init__()
        self.fail_count = fail_count
        self.timeouts: list[int | None] = []

    def run(self, command, *, cwd, check=True, timeout=None, **kwargs):  # type: ignore[override]
        self.timeouts.append(timeout)
        if len(self.timeouts) <= self.fail_count:
            raise subprocess.TimeoutExpired(cmd=list(command), timeout=timeout or 0)
        return CommandResult(command=tuple(command), return_code=0, stdout="{}", stderr="")


def test_gh_command_uses_default_timeout_and_retries_on_timeout(tmp_path: Path) -> None:
    """未指定超时的 gh 命令带默认时限；超时后重试而不是无限挂住。"""
    runner = _TimingOutProcessRunner(fail_count=1)
    github_client = GitHubCliClient(tmp_path, runner)  # type: ignore[arg-type]

    with patch("backend.infrastructure.github_client.time.sleep"):
        github_client._run_with_retry(["gh", "api", "repos/o/r/issues/10"], cwd=tmp_path)

    assert len(runner.timeouts) == 2
    assert all(1 <= timeout <= 120 for timeout in runner.timeouts)


def test_gh_command_timeout_exhaustion_raises_unavailable_error(tmp_path: Path) -> None:
    """超时重试耗尽后以 GitHubApiUnavailableError 上抛，供调用方延期处理。"""
    runner = _TimingOutProcessRunner(fail_count=10)
    github_client = GitHubCliClient(tmp_path, runner)  # type: ignore[arg-type]

    with patch("backend.infrastructure.github_client.time.sleep"):
        with pytest.raises(GitHubApiUnavailableError, match="timed out after 5 attempts"):
            github_client._run_with_retry(["gh", "api", "repos/o/r/issues/10"], cwd=tmp_path)

    assert len(runner.timeouts) == 5


def test_gh_command_retries_transient_result_when_check_is_false(tmp_path: Path) -> None:
    """REST 读取使用 check=False 时也要重试非零结果中的网络错误。"""
    runner = _FlakyProcessRunner(fail_count=2, error_text="unexpected EOF")
    github_client = GitHubCliClient(tmp_path, runner)

    with patch("backend.infrastructure.github_client.time.sleep"):
        result = github_client._run_with_retry(
            ["gh", "api", "repos/o/r/issues/10"],
            cwd=tmp_path,
            check=False,
        )

    assert result.return_code == 0
    assert runner.attempts == 3


def test_gh_retry_budget_exhausted_during_backoff_keeps_unavailable_type(
    tmp_path: Path,
) -> None:
    """最后一次退避跨过总预算时仍保留可延期的瞬时故障类型。"""
    runner = _FlakyProcessRunner(fail_count=1, error_text="unexpected EOF")
    github_client = GitHubCliClient(tmp_path, runner)
    clock_values = iter((100.0, 100.0, 100.0, 161.0))

    with (
        patch("backend.infrastructure.github_client.time.monotonic", side_effect=clock_values),
        patch("backend.infrastructure.github_client.time.sleep"),
        patch("backend.infrastructure.github_client._retry_delay_for_attempt", return_value=61.0),
        pytest.raises(GitHubApiUnavailableError, match="unexpected EOF"),
    ):
        github_client._run_with_retry(
            ["gh", "api", "repos/o/r/issues/10"], cwd=tmp_path, attempts=5
        )

    assert runner.attempts == 1


def test_gh_fast_exit_124_is_not_classified_as_transient(tmp_path: Path) -> None:
    """子进程快速主动返回 124 不能被当作网络超时。"""

    class ImmediateExitRunner(FakeProcessRunner):
        def run(self, command, *, cwd, check=True, **kwargs):  # type: ignore[override]
            raise subprocess.CalledProcessError(124, list(command), output="", stderr="")

    github_client = GitHubCliClient(tmp_path, ImmediateExitRunner())

    with (
        patch("backend.infrastructure.github_client.time.monotonic", return_value=100.0),
        pytest.raises(subprocess.CalledProcessError, match="exit status 124"),
    ):
        github_client._run_with_retry(["gh", "api", "repos/o/r/issues/10"], cwd=tmp_path)


def test_gh_actual_process_timeout_keeps_unavailable_type(tmp_path: Path) -> None:
    """模拟 watchdog 超时，保留重试和最终读取暂时不可用的分类。"""

    class TimeoutRunner(FakeProcessRunner):
        def run(self, command, *, cwd, check=True, **kwargs):  # type: ignore[override]
            raise subprocess.TimeoutExpired(command, timeout=kwargs.get("timeout", 1))

    github_client = GitHubCliClient(tmp_path, TimeoutRunner())
    with (
        patch("backend.infrastructure.github_client.time.sleep") as retry_wait,
        pytest.raises(GitHubApiUnavailableError, match="connection timed out") as error,
    ):
        github_client._run_with_retry(["gh", "api", "repos/o/r/issues/10"], cwd=tmp_path)
    retry_wait.assert_called()
    assert error.value.is_write is False


def test_gh_plain_124_near_deadline_is_not_inferred_to_be_timeout(tmp_path: Path) -> None:
    """普通 124 即使耗时接近时限也不能靠时长猜成 watchdog 超时。"""
    clock = {"now": 100.0}

    class SlowExitRunner(FakeProcessRunner):
        def run(self, command, *, cwd, check=True, **kwargs):  # type: ignore[override]
            clock["now"] = 158.0
            raise subprocess.CalledProcessError(124, list(command), output="", stderr="")

    github_client = GitHubCliClient(tmp_path, SlowExitRunner())
    with (
        patch(
            "backend.infrastructure.github_client.time.monotonic", side_effect=lambda: clock["now"]
        ),
        pytest.raises(subprocess.CalledProcessError, match="exit status 124"),
    ):
        github_client._run_with_retry(["gh", "api", "repos/o/r/issues/10"], cwd=tmp_path)


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        (["gh", "api", "-X", "GET", "repos/o/r/issues/10/comments", "-F", "per_page=100"], False),
        (["gh", "api", "repos/o/r/pulls", "-F", "title=draft"], True),
        (["gh", "api", "repos/o/r/pulls", "--input", "payload.json"], True),
        (["gh", "api", "-X", "PATCH", "repos/o/r/issues/10", "-f", "state=closed"], True),
        (["gh", "issue", "view", "10"], None),
    ],
)
def test_github_api_write_hint_uses_explicit_method(
    command: list[str], expected: bool | None
) -> None:
    """读取查询字段不能把 GET 误判成写入，非 API 命令保持未知。"""
    assert _github_command_write_hint(command) is expected


def test_create_issue_retries_on_client_closed_request(tmp_path: Path) -> None:
    """create_issue should retry on HTTP 499 (client/edge closed the connection)."""
    runner = _FlakyProcessRunner(
        fail_count=1,
        error_text='non-200 OK status code: 499  body: ""',
    )
    github_client = GitHubCliClient(tmp_path, runner)

    with patch("backend.infrastructure.github_client.time.sleep") as mock_sleep:
        issue_url = github_client.create_issue(title="title", body="body", labels=["type/feature"])

    assert issue_url == "https://github.com/org/repo/issues/42"
    assert runner.attempts == 2
    mock_sleep.assert_called_once()


def test_create_issue_retries_on_edge_whoa_there_400(tmp_path: Path) -> None:
    """create_issue should retry GitHub's generic edge 'Whoa there!' 400 page.

    This is the exact failure shape seen in production: a sanitized comment
    body still tripped GitHub's edge-level abuse/validation page, which
    permanently stranded the Issue in ``agent/failed`` because nothing
    retried it. Whether the underlying cause is transient (worth retrying)
    or a deterministic content issue, retrying is safe: it either recovers
    or falls through to the exact same failure after a couple of seconds.
    """
    runner = _FlakyProcessRunner(
        fail_count=1,
        error_text=(
            'non-200 OK status code: 400 Bad Request body: "\\r\\n<html>\\r\\n'
            "  <head>\\r\\n    <title>Bad request &middot; GitHub</title>\\r\\n"
            '  </head>\\r\\n  <body>\\r\\n    <div class=\\"c\\">\\r\\n'
            "      <h1>Whoa there!</h1>\\r\\n      <p>You have sent an invalid "
            'request.</p>\\r\\n    </div>\\r\\n  </body>\\r\\n</html>\\r\\n"'
        ),
    )
    github_client = GitHubCliClient(tmp_path, runner)

    with patch("backend.infrastructure.github_client.time.sleep") as mock_sleep:
        issue_url = github_client.create_issue(title="title", body="body", labels=["type/feature"])

    assert issue_url == "https://github.com/org/repo/issues/42"
    assert runner.attempts == 2
    mock_sleep.assert_called_once()


def test_create_issue_does_not_retry_structured_400(tmp_path: Path) -> None:
    """A normal structured 400 (real validation error) must not be retried.

    Negative control for the "Whoa there!" pattern above: a clean JSON-style
    API rejection is a deterministic client-side bug, not a transient edge
    error, and must still fail fast rather than being masked by retries.
    """
    runner = _FlakyProcessRunner(
        fail_count=1,
        error_text='non-200 OK status code: 400 Bad Request body: "{\\"message\\":\\"Validation Failed\\"}"',
    )
    github_client = GitHubCliClient(tmp_path, runner)

    with patch("backend.infrastructure.github_client.time.sleep") as mock_sleep:
        with pytest.raises(subprocess.CalledProcessError):
            github_client.create_issue(title="title", body="body", labels=[])

    assert runner.attempts == 1
    mock_sleep.assert_not_called()


def test_create_issue_creates_missing_label_and_retries(tmp_path: Path) -> None:
    """``gh issue create`` failure on a missing label should auto-create + retry.

    Real-world scenario: a freshly registered repository whose GitHub label
    set does not yet include the workflow labels (``type/feature`` etc.) makes
    Issue creation crash with gh's raw ``could not add label: ... not found``
    error. Instead of failing, iar should ``gh label create --force`` the
    missing labels and retry the create, mirroring ``edit_issue_labels``.
    """

    class _MissingCreateLabelRunner(FakeProcessRunner):
        """First ``gh issue create`` fails with a not-found stderr; the retry succeeds."""

        def __init__(self) -> None:
            super().__init__()
            self.create_attempts = 0

        def run(self, command, *, cwd, check=True, **kwargs):  # type: ignore[override]
            command_list = list(command)
            if command_list[:3] == ["gh", "issue", "create"]:
                self.create_attempts += 1
                if self.create_attempts == 1:
                    exc = subprocess.CalledProcessError(
                        returncode=1,
                        cmd=command_list,
                        output="",
                        stderr="could not add label: 'type/feature' not found",
                    )
                    if check:
                        raise exc
                result = super().run(command, cwd=cwd, check=check, **kwargs)
                return CommandResult(
                    command=result.command,
                    return_code=0,
                    stdout="https://github.com/org/repo/issues/42",
                    stderr="",
                )
            return super().run(command, cwd=cwd, check=check, **kwargs)

    fake_runner = _MissingCreateLabelRunner()
    github_client = GitHubCliClient(tmp_path, fake_runner)

    issue_url = github_client.create_issue(
        title="title",
        body="body",
        labels=["type/feature", "status/backlog", "source/prd"],
    )

    assert issue_url == "https://github.com/org/repo/issues/42"
    assert fake_runner.create_attempts == 2
    created_labels = [
        call[call.index("create") + 1]
        for call in fake_runner.calls
        if call[:3] == ["gh", "label", "create"]
    ]
    assert created_labels == ["type/feature", "status/backlog", "source/prd"]


def test_create_issue_does_not_create_label_on_unrelated_error(tmp_path: Path) -> None:
    """Non-missing-label failures must propagate without touching label state.

    A 401 auth failure must not be masked by the missing-label fallback:
    creating labels and retrying would hide the real cause.
    """
    runner = _FlakyProcessRunner(
        fail_count=1,
        error_text="HTTP 401: Bad credentials",
    )
    github_client = GitHubCliClient(tmp_path, runner)

    with patch("backend.infrastructure.github_client.time.sleep"):
        with pytest.raises(GitHubApiPermissionError):
            github_client.create_issue(title="title", body="body", labels=["type/feature"])

    assert not any(call[:3] == ["gh", "label", "create"] for call in runner.calls)


def test_list_pull_requests_for_issue_normalises_states(tmp_path: Path) -> None:
    """list_pull_requests_for_issue maps gh states to the 4-bucket view model."""
    command = (
        "gh",
        "pr",
        "list",
        "--repo",
        "owner/repo",
        "--search",
        "closes:#7 OR fixes:#7 OR resolves:#7 OR refs:#7",
        "--state",
        "all",
        "--limit",
        "100",
        "--json",
        "number,title,state,url,isDraft,mergedAt",
    )
    fake_runner = FakeProcessRunner(
        responses={
            command: CommandResult(
                command=command,
                return_code=0,
                stdout=json.dumps(
                    [
                        {
                            "number": 42,
                            "title": "merged PR",
                            "state": "MERGED",
                            "url": "https://example/pr/42",
                            "isDraft": False,
                            "mergedAt": "2026-05-01T00:00:00Z",
                        },
                        {
                            "number": 43,
                            "title": "draft PR",
                            "state": "OPEN",
                            "url": "https://example/pr/43",
                            "isDraft": True,
                            "mergedAt": "",
                        },
                        {
                            "number": 44,
                            "title": "closed PR",
                            "state": "CLOSED",
                            "url": "https://example/pr/44",
                            "isDraft": False,
                            "mergedAt": "",
                        },
                    ]
                ),
                stderr="",
            )
        }
    )
    github_client = GitHubCliClient(tmp_path, fake_runner)

    pulls = github_client.list_pull_requests_for_issue("owner/repo", 7)

    states = [pull.state for pull in pulls]
    # Open/draft sort before closed, merged last.
    assert states == ["draft", "closed", "merged"]
    assert pulls[0].is_draft is True
    assert pulls[-1].merged is True
    assert fake_runner.calls == [list(command)]


def test_list_pull_requests_for_issue_empty_when_no_prs(tmp_path: Path) -> None:
    """An empty gh response is reported as an empty list."""
    command = (
        "gh",
        "pr",
        "list",
        "--repo",
        "owner/repo",
        "--search",
        "closes:#7 OR fixes:#7 OR resolves:#7 OR refs:#7",
        "--state",
        "all",
        "--limit",
        "100",
        "--json",
        "number,title,state,url,isDraft,mergedAt",
    )
    fake_runner = FakeProcessRunner(
        responses={
            command: CommandResult(
                command=command,
                return_code=0,
                stdout="[]",
                stderr="",
            )
        }
    )
    github_client = GitHubCliClient(tmp_path, fake_runner)

    pulls = github_client.list_pull_requests_for_issue("owner/repo", 7)

    assert pulls == []
    assert fake_runner.calls == [list(command)]


def test_pull_request_rest_read_failure_preserves_read_only_recovery_semantics(
    tmp_path: Path,
) -> None:
    """PR REST 查询耗尽瞬时重试时仍明确标记为只读故障。"""
    runner = FakeProcessRunner()
    github_client = GitHubCliClient(tmp_path, runner)
    github_client._run_with_retry = lambda *_args, **_kwargs: CommandResult(
        command=("gh", "api"),
        return_code=1,
        stdout="",
        stderr="i/o timeout: injected pull request lookup outage",
    )

    with patch("backend.infrastructure.github_client.time.sleep"):
        with pytest.raises(GitHubApiUnavailableError) as captured:
            _request_rest_json(github_client, "repos/owner/repo/pulls?state=open")

    assert captured.value.is_write is False


def test_list_issues_by_label_omits_label_flag_when_none(tmp_path: Path) -> None:
    """label 为 None 时 REST 查询应省略 labels 参数。"""
    command_without_label = (
        "gh",
        "api",
        "-X",
        "GET",
        "repos/owner/repo/issues",
        "-f",
        "state=all",
        "-F",
        "per_page=100",
    )
    fake_runner = FakeProcessRunner(
        responses={
            command_without_label: CommandResult(
                command=command_without_label,
                return_code=0,
                stdout=json.dumps(
                    [
                        {
                            "number": 1,
                            "title": "all-issues",
                            "html_url": "https://example/1",
                            "labels": [],
                            "body": "",
                            "state": "OPEN",
                        }
                    ]
                ),
                stderr="",
            )
        }
    )
    github_client = GitHubCliClient(tmp_path, fake_runner)

    issues = github_client.list_issues_by_label(label=None, limit=100, state="all")

    assert len(issues) == 1
    assert issues[0].number == 1
    assert fake_runner.calls == [
        list(command_without_label),
    ]


def test_list_repository_items_reads_all_pages_and_includes_pull_requests(
    tmp_path: Path,
) -> None:
    """显式迁移使用完整 REST 分页，并保留 Issue 和 PR 正文。"""
    repository_items_command = (
        "gh",
        "api",
        "-X",
        "GET",
        "--paginate",
        "--slurp",
        "repos/owner/repo/issues",
        "-f",
        "state=all",
        "-F",
        "per_page=100",
    )
    fake_runner = FakeProcessRunner(
        responses={
            repository_items_command: CommandResult(
                command=repository_items_command,
                return_code=0,
                stdout=json.dumps(
                    [
                        [
                            {
                                "number": 12,
                                "title": "issue",
                                "html_url": "https://github.com/owner/repo/issues/12",
                                "labels": [],
                                "body": "issue body",
                                "state": "open",
                            }
                        ],
                        [
                            {
                                "number": 13,
                                "title": "pull request",
                                "html_url": "https://github.com/owner/repo/pull/13",
                                "labels": [],
                                "body": "pull request body",
                                "state": "closed",
                                "pull_request": {"url": "https://api.github.com/pulls/13"},
                            }
                        ],
                    ]
                ),
                stderr="",
            )
        }
    )
    github_client = GitHubCliClient(tmp_path, fake_runner)

    repository_items = github_client.list_repository_items(state="all")

    assert [repository_item.number for repository_item in repository_items] == [12, 13]
    assert [repository_item.body for repository_item in repository_items] == [
        "issue body",
        "pull request body",
    ]
    assert fake_runner.calls == [list(repository_items_command)]


def test_sync_labels_creates_verifier_passed_label(tmp_path: Path) -> None:
    """sync_labels must register validation/verifier-passed so post-PR verdicts can tag.

    Regression: when ``validation/verifier-passed`` was missing from the
    spec table, fresh repositories ran ``gh issue edit --add-label`` and
    GitHub rejected the call with ``'validation/verifier-passed' not
    found``, which surfaced as ``agent/failed`` during publication.
    """
    fake_runner = FakeProcessRunner()
    github_client = GitHubCliClient(tmp_path, fake_runner)

    github_client.sync_labels(LabelConfig())

    created_labels = [
        call[call.index("create") + 1]
        for call in fake_runner.calls
        if call[:3] == ["gh", "label", "create"]
    ]
    assert "validation/verifier-passed" in created_labels


def test_edit_issue_labels_creates_missing_label_and_retries(tmp_path: Path) -> None:
    """REST 标签更新遇到缺失标签时应先创建，再重试。

    新仓库未运行 ``labels sync``，缺少 ``validation/verifier-passed`` 时，验证通过后
    runner 仍应创建该标签并重试更新，而不是直接失败。
    """

    class _MissingLabelRunner(FakeProcessRunner):
        """首个 REST 标签添加请求返回缺失标签错误，其他请求成功。"""

        def __init__(self) -> None:
            super().__init__()
            self.edit_attempts = 0

        def run(self, command, *, cwd, check=True, **kwargs):  # type: ignore[override]
            command_list = list(command)
            if (
                command_list[:4] == ["gh", "api", "-X", "POST"]
                and command_list[4] == "repos/owner/repo/issues/24/labels"
            ):
                self.edit_attempts += 1
                if self.edit_attempts == 1:
                    exc = subprocess.CalledProcessError(
                        returncode=1,
                        cmd=command_list,
                        output="",
                        stderr=(
                            "failed to update "
                            "https://github.com/GetRichTogether/TransMaster/pull/24: "
                            "'validation/verifier-passed' not found"
                        ),
                    )
                    if check:
                        raise exc
            return super().run(command, cwd=cwd, check=check, **kwargs)

    fake_runner = _MissingLabelRunner()
    github_client = GitHubCliClient(tmp_path, fake_runner)

    github_client.edit_issue_labels(24, add=["validation/verifier-passed"])

    # Order: Issue read → label creation → REST label-add retry.
    # The first REST label-add raises before being recorded in
    # ``calls`` (the FakeProcessRunner subclass raises before delegating to
    # ``super().run``, mirroring how a real subprocess ``CalledProcessError``
    # surfaces).
    assert fake_runner.calls == [
        [
            "gh",
            "api",
            "-X",
            "GET",
            "repos/owner/repo/issues/24",
        ],
        [
            "gh",
            "label",
            "create",
            "validation/verifier-passed",
            "--force",
        ],
        [
            "gh",
            "api",
            "-X",
            "POST",
            "repos/owner/repo/issues/24/labels",
            "-f",
            "labels[]=validation/verifier-passed",
        ],
    ]
    assert fake_runner.edit_attempts == 2


def test_edit_issue_labels_defers_transient_unavailable_error(tmp_path: Path) -> None:
    """GitHub transport errors should retry and surface as unavailable, without label creation.

    We simulate a TLS timeout — transient infrastructure failure. The
    fallback must not attempt ``gh label create`` because that would mask
    the real cause and could even succeed on a non-existent label just to
    hide the underlying network failure.
    """

    class _TransientErrorRunner(FakeProcessRunner):
        """REST 标签添加请求因 TLS 错误抛出 CalledProcessError。"""

        def __init__(self) -> None:
            super().__init__()
            self.attempts = 0

        def run(self, command, *, cwd, check=True, **kwargs):  # type: ignore[override]
            command_list = list(command)
            if (
                command_list[:4] == ["gh", "api", "-X", "POST"]
                and command_list[4] == "repos/owner/repo/issues/24/labels"
            ):
                self.attempts += 1
                exc = subprocess.CalledProcessError(
                    returncode=1,
                    cmd=command_list,
                    output="",
                    stderr="Post https://api.github.com/repos/owner/repo/issues/24/labels: "
                    "net/http: TLS handshake timeout",
                )
                if check:
                    raise exc
            return super().run(command, cwd=cwd, check=check, **kwargs)

    fake_runner = _TransientErrorRunner()
    github_client = GitHubCliClient(tmp_path, fake_runner)

    with patch("backend.infrastructure.github_client.time.sleep"):
        with pytest.raises(GitHubApiUnavailableError, match="TLS handshake timeout"):
            github_client.edit_issue_labels(24, add=["validation/verifier-passed"])

    ensure_calls = [call for call in fake_runner.calls if call[:3] == ["gh", "label", "create"]]
    assert ensure_calls == []
    assert fake_runner.attempts == 5
    # The failed label add is not recorded because the fake raises before delegating.
    add_calls = [call for call in fake_runner.calls if call[:4] == ["gh", "api", "-X", "POST"]]
    assert add_calls == []


@pytest.mark.parametrize("use_recovery_store", [False, True])
def test_edit_issue_labels_treats_404_label_removal_as_idempotent(
    tmp_path: Path, use_recovery_store: bool
) -> None:
    """并发已先移除标签导致 DELETE 返回 HTTP 404 时，删标签应按幂等成功处理。"""
    from backend.infrastructure.persistence.runner_recovery_store import SqliteRunnerRecoveryStore

    get_issue_command = ("gh", "api", "-X", "GET", "repos/owner/repo/issues/508")

    class _ConcurrentDelete404Runner(FakeProcessRunner):
        """GET 返回标签仍存在，但随后 DELETE 返回 GitHub HTTP 404。"""

        def run(self, command, *, cwd, check=True, **kwargs):  # type: ignore[override]
            command_list = list(command)
            if (
                command_list[:4] == ["gh", "api", "-X", "DELETE"]
                and command_list[4] == "repos/owner/repo/issues/508/labels/agent%2Fsupervising"
            ):
                stderr_text = (
                    '{"message":"Label does not exist","status":"404"}\n'
                    "gh: Label does not exist (HTTP 404)"
                )
                if check:
                    raise subprocess.CalledProcessError(
                        returncode=1,
                        cmd=command_list,
                        output="",
                        stderr=stderr_text,
                    )
                return CommandResult(tuple(command_list), 1, "", stderr_text)
            return super().run(command, cwd=cwd, check=check, **kwargs)

    fake_runner = _ConcurrentDelete404Runner(
        responses={
            get_issue_command: CommandResult(
                command=get_issue_command,
                return_code=0,
                stdout=json.dumps(
                    {
                        "number": 508,
                        "state": "open",
                        "labels": [{"name": "agent/supervising"}],
                    }
                ),
                stderr="",
            )
        }
    )
    recovery_store = (
        SqliteRunnerRecoveryStore(tmp_path / "recovery.db") if use_recovery_store else None
    )
    github_client = GitHubCliClient(
        tmp_path,
        fake_runner,
        recovery_store=recovery_store,
    )

    github_client.edit_issue_labels(508, remove=["agent/supervising"])


def test_edit_issue_labels_still_raises_on_non_404_removal_error(tmp_path: Path) -> None:
    """删标签遇到非 404 错误（如 403/500）时不得被吞掉。"""
    get_issue_command = ("gh", "api", "-X", "GET", "repos/owner/repo/issues/508")

    class _DeleteForbiddenRunner(FakeProcessRunner):
        """DELETE 返回 403 权限不足错误。"""

        def run(self, command, *, cwd, check=True, **kwargs):  # type: ignore[override]
            command_list = list(command)
            if command_list[:4] == ["gh", "api", "-X", "DELETE"]:
                stderr_text = "gh: Resource not accessible by integration (HTTP 403)"
                if check:
                    raise subprocess.CalledProcessError(
                        returncode=1,
                        cmd=command_list,
                        output="",
                        stderr=stderr_text,
                    )
                return CommandResult(tuple(command_list), 1, "", stderr_text)
            return super().run(command, cwd=cwd, check=check, **kwargs)

    fake_runner = _DeleteForbiddenRunner(
        responses={
            get_issue_command: CommandResult(
                command=get_issue_command,
                return_code=0,
                stdout=json.dumps(
                    {
                        "number": 508,
                        "state": "open",
                        "labels": [{"name": "agent/supervising"}],
                    }
                ),
                stderr="",
            )
        }
    )
    github_client = GitHubCliClient(tmp_path, fake_runner)

    with pytest.raises(subprocess.CalledProcessError):
        github_client.edit_issue_labels(508, remove=["agent/supervising"])


@pytest.mark.parametrize("changed", [False, True])
def test_open_pr_list_without_mergeability_reads_bound_detail(tmp_path, changed):
    """开放列表缺少可合并性时，核对详情并拒绝读到并发更新的提交。"""
    client = GitHubCliClient(tmp_path, FakeProcessRunner())
    client._owner_repo_cache = "owner/repo"
    listed = {
        "state": "open",
        "number": 28,
        "head": {"ref": "feature", "sha": "a" * 40},
        "base": {"sha": "b" * 40},
        "html_url": "https://github.com/owner/repo/pull/28",
        "body": "",
        "draft": True,
    }
    detail = dict(listed, mergeable=False)
    if changed:
        detail["head"] = {"ref": "feature", "sha": "c" * 40}
    with (
        patch(
            "backend.infrastructure.github_pr_ops._request_rest_json",
            side_effect=[[listed], detail],
        ) as read,
        patch(
            "backend.infrastructure.github_pr_ops._load_rest_check_rollup",
            return_value=(None, (), None),
        ),
    ):
        if changed:
            with pytest.raises(RuntimeError, match="identity changed"):
                client.get_pull_request_context("feature", require_success=True)
        else:
            pr = client.get_pull_request_context("feature", require_success=True)
            assert pr.number == 28 and pr.mergeable is False
        assert read.call_args.args[1] == "repos/owner/repo/pulls/28"
