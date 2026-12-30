"""Tests for progress checkpointing and cross-claim continuation.

进度落盘：失败时 checkpoint + 跨 claim 在已提交进度上续作。"""

from __future__ import annotations

from pathlib import Path

import pytest

from backend.core.shared.models.agent_runner import (
    AppConfig,
    CommandResult,
    IssueSummary,
)
from backend.infrastructure.process_runner import SubprocessRunner
from tests.conftest import FakeGitHubClient, FakeProcessRunner
from tests.support.agent_runner import (
    config_with_review_disabled,
    git_remote_command,
    git_remote_result,
    init_git_repo,
    make_prd_issue,
    make_ready_issue,
    run_git,
    worktree_path_response,
    write_complete_prd,
)


def _checkpoint_issue() -> IssueSummary:
    return IssueSummary(
        number=84,
        title="Big feature",
        url="https://github.com/example/repo/issues/84",
        body="PRD path: `tasks/pending/example.md`",
        labels=("agent/running",),
    )


def test_checkpoint_uncommitted_progress_commits_and_returns_sha(
    tmp_path: Path,
) -> None:
    """有未提交改动时应 git add -A + --no-verify commit，并返回新 SHA。"""
    from backend.core.use_cases.run_agent_once import checkpoint_uncommitted_progress

    runner = FakeProcessRunner(
        responses={
            ("git", "status", "--porcelain"): CommandResult(
                ("git", "status", "--porcelain"), 0, " M src/feature.py\n", ""
            ),
            ("git", "status", "--porcelain", "-z"): CommandResult(
                ("git", "status", "--porcelain", "-z"), 0, " M src/feature.py\0", ""
            ),
            ("git", "branch", "--show-current"): CommandResult(
                ("git", "branch", "--show-current"), 0, "issue-84\n", ""
            ),
            ("git", "rev-parse", "HEAD"): CommandResult(
                ("git", "rev-parse", "HEAD"), 0, "checkpoint-sha\n", ""
            ),
        }
    )

    result_sha = checkpoint_uncommitted_progress(
        _checkpoint_issue(),
        tmp_path,
        AppConfig(),
        runner,
        expected_branch="issue-84",
    )

    assert result_sha == "checkpoint-sha"
    commands = [tuple(call) for call in runner.calls]
    # Only the safe path is staged (explicitly), never a blanket ``git add -A``.
    assert ("git", "add", "--", "src/feature.py") in commands
    assert ("git", "add", "-A") not in commands
    commit_calls = [c for c in commands if c[:2] == ("git", "commit")]
    assert len(commit_calls) == 1
    assert "--no-verify" in commit_calls[0]
    assert any("[Agent][WIP] Issue #84 checkpoint" in token for token in commit_calls[0])


def test_checkpoint_uncommitted_progress_returns_none_when_clean(
    tmp_path: Path,
) -> None:
    """工作区干净时不提交、返回 None。"""
    from backend.core.use_cases.run_agent_once import checkpoint_uncommitted_progress

    runner = FakeProcessRunner()  # git status --porcelain → 空 → 无改动

    result_sha = checkpoint_uncommitted_progress(
        _checkpoint_issue(),
        tmp_path,
        AppConfig(),
        runner,
        expected_branch="issue-84",
    )

    assert result_sha is None
    assert not [c for c in runner.calls if tuple(c)[:2] == ("git", "commit")]


def test_checkpoint_uncommitted_progress_returns_none_on_branch_mismatch(
    tmp_path: Path,
) -> None:
    """分支与期望不符时拒绝提交（防止误提交到非 Issue 分支）。"""
    from backend.core.use_cases.run_agent_once import checkpoint_uncommitted_progress

    runner = FakeProcessRunner(
        responses={
            ("git", "status", "--porcelain"): CommandResult(
                ("git", "status", "--porcelain"), 0, " M src/feature.py\n", ""
            ),
            ("git", "branch", "--show-current"): CommandResult(
                ("git", "branch", "--show-current"), 0, "main\n", ""
            ),
        }
    )

    result_sha = checkpoint_uncommitted_progress(
        _checkpoint_issue(),
        tmp_path,
        AppConfig(),
        runner,
        expected_branch="issue-84",
    )

    assert result_sha is None
    assert not [c for c in runner.calls if tuple(c)[:2] == ("git", "commit")]


def test_checkpoint_uncommitted_progress_returns_none_when_all_forbidden(
    tmp_path: Path,
) -> None:
    """全是禁改路径时无可安全提交的内容,返回 None 且不提交、不抛错。"""
    from backend.core.use_cases.run_agent_once import checkpoint_uncommitted_progress

    runner = FakeProcessRunner(
        responses={
            ("git", "status", "--porcelain"): CommandResult(
                ("git", "status", "--porcelain"), 0, " M .env\n", ""
            ),
            ("git", "branch", "--show-current"): CommandResult(
                ("git", "branch", "--show-current"), 0, "issue-84\n", ""
            ),
            ("git", "status", "--porcelain", "-z"): CommandResult(
                ("git", "status", "--porcelain", "-z"), 0, " M .env\0", ""
            ),
        }
    )

    result_sha = checkpoint_uncommitted_progress(
        _checkpoint_issue(),
        tmp_path,
        AppConfig(),
        runner,
        expected_branch="issue-84",
    )

    assert result_sha is None
    assert not [c for c in runner.calls if tuple(c)[:2] == ("git", "commit")]


def test_checkpoint_uncommitted_progress_excludes_forbidden_but_keeps_safe(
    tmp_path: Path,
) -> None:
    """混合改动时只 checkpoint 安全文件,禁改文件被排除、绝不进历史。"""
    from backend.core.use_cases.run_agent_once import checkpoint_uncommitted_progress

    runner = FakeProcessRunner(
        responses={
            ("git", "status", "--porcelain"): CommandResult(
                ("git", "status", "--porcelain"), 0, " M src/feature.py\n M .env\n", ""
            ),
            ("git", "status", "--porcelain", "-z"): CommandResult(
                ("git", "status", "--porcelain", "-z"),
                0,
                " M src/feature.py\0 M .env\0",
                "",
            ),
            ("git", "branch", "--show-current"): CommandResult(
                ("git", "branch", "--show-current"), 0, "issue-84\n", ""
            ),
            ("git", "rev-parse", "HEAD"): CommandResult(
                ("git", "rev-parse", "HEAD"), 0, "checkpoint-sha\n", ""
            ),
        }
    )

    result_sha = checkpoint_uncommitted_progress(
        _checkpoint_issue(),
        tmp_path,
        AppConfig(),
        runner,
        expected_branch="issue-84",
    )

    assert result_sha == "checkpoint-sha"
    commands = [tuple(call) for call in runner.calls]
    # The safe path is staged; the forbidden path is never added.
    assert ("git", "add", "--", "src/feature.py") in commands
    add_calls = [c for c in commands if c[:2] == ("git", "add")]
    assert all(".env" not in token for call in add_calls for token in call)
    assert [c for c in commands if c[:2] == ("git", "commit")]


def test_checkpoint_uncommitted_progress_survives_archived_prd(tmp_path: Path) -> None:
    """PRD 归档之后仍必须 checkpoint 成功（真实 git，回归 exit 128）。

    ``ensure_prd_delivery_ready`` 用 ``git mv`` 把 PRD 从 ``tasks/pending/`` 移到
    ``tasks/archive/``；此后 ``git status`` 仍会报告源路径（作为重命名的一端），
    但它在工作区和 index 里都已不存在。旧实现把它塞进 ``git add --`` 的 pathspec，
    整条命令以 ``fatal: pathspec ... did not match any files`` (exit 128) 失败，
    连 agent 的在途代码一起丢掉——而这正是归档后才失败的尝试（如 RV 证据门禁）最
    需要保住的续作点。
    """
    from backend.core.use_cases.run_agent_once import (
        checkpoint_uncommitted_progress,
        ensure_prd_delivery_ready,
        list_changed_paths,
    )

    worktree_path = init_git_repo(tmp_path / "issue-84")
    write_complete_prd(worktree_path, "tasks/pending/example.md")
    (worktree_path / "tasks" / "archive").mkdir(parents=True, exist_ok=True)
    run_git(worktree_path, "add", "-A")
    run_git(worktree_path, "commit", "-m", "seed pending PRD")
    run_git(worktree_path, "checkout", "-b", "issue-84")
    # agent 的在途产出：交付门禁尚未全部满足，但代码改动必须被保住。
    (worktree_path / "src").mkdir()
    (worktree_path / "src" / "feature.py").write_text("value = 1\n", encoding="utf-8")

    issue = _checkpoint_issue()
    subprocess_runner = SubprocessRunner()
    ensure_prd_delivery_ready(issue, worktree_path, subprocess_runner)
    # 前置条件：源路径确实仍出现在 status 里，否则这个回归测试没有守住任何东西。
    assert "tasks/pending/example.md" in list_changed_paths(worktree_path, subprocess_runner)

    checkpoint_sha = checkpoint_uncommitted_progress(
        issue,
        worktree_path,
        AppConfig(),
        subprocess_runner,
        expected_branch="issue-84",
    )

    assert checkpoint_sha is not None
    committed_paths = run_git(worktree_path, "show", "--name-only", "--format=", "HEAD").split()
    assert "src/feature.py" in committed_paths
    # 归档移动本身已在 index 中，checkpoint 会照常带上它：没有内容被丢掉。
    assert "tasks/archive/example.md" in committed_paths
    assert not run_git(worktree_path, "status", "--porcelain").strip()


def test_run_delivery_graph_continues_from_partial_commit(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """已有部分提交但门禁未过时，应重跑 agent 续作（带 continuation prompt），不硬失败。"""
    from backend.core.shared.models.agent_runner import AgentCommitResult
    from backend.core.use_cases import agent_runner_issue_handlers as handlers
    from backend.core.use_cases import agent_runner_publication as publication
    from backend.core.use_cases import agent_runner_publish as publish
    from backend.core.use_cases import run_agent_execution_loop
    from backend.core.use_cases.run_agent_once import PrdDeliveryError

    issue = make_prd_issue("tasks/pending/example.md")
    worktree_path = tmp_path / "issue-123"
    worktree_path.mkdir()

    def _raise_not_ready(*_args: object, **_kwargs: object) -> None:
        raise PrdDeliveryError("Acceptance Checklist has unchecked items")

    monkeypatch.setattr(handlers, "_reuse_existing_local_commit", _raise_not_ready)
    monkeypatch.setattr(handlers, "create_or_reuse_worktree", lambda *a, **k: worktree_path)
    monkeypatch.setattr(handlers, "get_head_sha", lambda *a, **k: "partial-sha")
    monkeypatch.setattr(handlers, "get_current_branch", lambda *a, **k: "issue-123")
    monkeypatch.setattr(publish, "get_current_branch", lambda *a, **k: "issue-123")

    captured: dict[str, object] = {}

    def _fake_run_commit_workflow(**kwargs: object) -> AgentCommitResult:
        captured["called"] = True
        captured["prompt_override"] = getattr(kwargs.get("request"), "prompt_override", None)
        return AgentCommitResult(verification_results=[], attempt_results=[])

    monkeypatch.setattr(
        run_agent_execution_loop, "run_commit_with_diagnosis", _fake_run_commit_workflow
    )

    finish_called: dict[str, bool] = {}

    def _fake_finish(**_kwargs: object) -> None:
        finish_called["yes"] = True

    monkeypatch.setattr(publication, "_finish_implementation_publication", _fake_finish)

    handlers.run_delivery_graph(
        issue=issue,
        repo_path=Path("."),
        config=config_with_review_disabled(worktree_path),
        agent="auto",
        github_client=FakeGitHubClient(),
        process_runner=FakeProcessRunner(),
    )

    assert captured.get("called") is True
    continuation_prompt = captured.get("prompt_override")
    assert isinstance(continuation_prompt, str)
    assert "already contains committed progress" in continuation_prompt
    assert finish_called.get("yes") is True


def test_run_delivery_graph_checkpoints_on_failure(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """run_commit_workflow 耗尽重试时，应 checkpoint 在途进度后再抛出。"""
    from backend.core.use_cases import agent_runner_issue_handlers as handlers
    from backend.core.use_cases import run_agent_execution_loop, run_agent_once
    from backend.core.use_cases.run_agent_once import MaxRetriesExceededError

    issue = make_prd_issue("tasks/pending/example.md")
    worktree_path = tmp_path / "issue-123"
    worktree_path.mkdir()

    monkeypatch.setattr(handlers, "_reuse_existing_local_commit", lambda *a, **k: None)
    monkeypatch.setattr(handlers, "create_or_reuse_worktree", lambda *a, **k: worktree_path)
    monkeypatch.setattr(handlers, "get_head_sha", lambda *a, **k: "before-sha")
    monkeypatch.setattr(handlers, "get_current_branch", lambda *a, **k: "issue-123")

    def _raise_max(**_kwargs: object) -> None:
        raise MaxRetriesExceededError([])

    monkeypatch.setattr(run_agent_execution_loop, "run_commit_with_diagnosis", _raise_max)

    checkpoint_called: dict[str, object] = {}

    def _fake_checkpoint(
        _issue: object,
        _worktree: object,
        _config: object,
        _runner: object,
        *,
        expected_branch: str,
    ) -> str:
        checkpoint_called["branch"] = expected_branch
        return "wip-sha"

    monkeypatch.setattr(run_agent_once, "checkpoint_uncommitted_progress", _fake_checkpoint)

    with pytest.raises(MaxRetriesExceededError):
        handlers.run_delivery_graph(
            issue=issue,
            repo_path=Path("."),
            config=config_with_review_disabled(worktree_path),
            agent="auto",
            github_client=FakeGitHubClient(),
            process_runner=FakeProcessRunner(),
        )

    assert checkpoint_called.get("branch") == "issue-123"


def test_run_once_reuses_existing_clean_local_commit(tmp_path: Path) -> None:
    """Runner should publish an existing clean commit without invoking the agent."""
    fake_client = FakeGitHubClient()
    issue = make_ready_issue()
    fake_client.list_ready_issues = lambda ready_label, limit: [issue]
    worktree_path = tmp_path / "issue-123"
    worktree_path.mkdir()

    class _ExistingCommitRunner(FakeProcessRunner):
        def run(
            self,
            command,
            *,
            cwd,
            check=True,
            timeout=None,
            inactivity_timeout=None,
            capture_output=True,
            label=None,
            output_protocol=None,
        ):
            command_tuple = tuple(command)
            self.calls.append(list(command))
            if command_tuple in self.responses:
                return self.responses[command_tuple]
            if command_tuple[:1] == ("codex",):
                raise AssertionError("agent should not be invoked")
            if command_tuple == ("git", "rev-parse", "HEAD"):
                return CommandResult(command_tuple, 0, "existing-sha\n", "")
            if command_tuple == ("git", "branch", "--show-current"):
                return CommandResult(command_tuple, 0, "issue-123\n", "")
            if command_tuple == ("git", "status", "--porcelain"):
                return CommandResult(command_tuple, 0, "", "")
            if command_tuple == (
                "git",
                "rev-list",
                "--count",
                "origin/main..HEAD",
            ):
                return CommandResult(command_tuple, 0, "1\n", "")
            return CommandResult(command_tuple, 0, "", "")

    fake_runner = _ExistingCommitRunner()
    path_command, path_result = worktree_path_response(worktree_path)
    fake_runner.responses = {
        path_command: path_result,
        git_remote_command(): git_remote_result("origin"),
    }
    config = config_with_review_disabled(worktree_path)

    from backend.core.use_cases.agent_runner_orchestrate import run_once

    exit_code = run_once(
        repo_path=tmp_path,
        config=config,
        dry_run=False,
        agent="auto",
        max_issues=1,
        github_client=fake_client,
        process_runner=fake_runner,
    )

    assert exit_code == 0
    commands = [tuple(command) for command in fake_runner.calls]
    assert not [command for command in commands if command[:1] == ("codex",)]
    assert ("git", "push", "-u", "origin", "issue-123") in commands
    comment_calls = [c for c in fake_client.calls if c["method"] == "comment_issue"]
    implementation_comment = [
        c for c in comment_calls if "Implementation Complete" in c.get("body", "")
    ]
    assert len(implementation_comment) == 1
    assert "Reused 1 existing local commit" in implementation_comment[0]["body"]


def test_run_once_recovers_running_issue_with_existing_local_commit(
    tmp_path: Path,
) -> None:
    """Running Issues with clean local commits should resume publish without agent."""
    fake_client = FakeGitHubClient()
    issue = IssueSummary(
        number=123,
        title="Example",
        url="https://github.com/example/repo/issues/123",
        body="Example body",
        labels=("agent/running", "agent/codex"),
    )
    fake_client.list_ready_issues = lambda ready_label, limit: []
    fake_client.list_review_candidate_issues = lambda labels, limit: [issue]
    worktree_path = tmp_path / "issue-123"
    worktree_path.mkdir()

    class _RunningRecoveryRunner(FakeProcessRunner):
        def run(
            self,
            command,
            *,
            cwd,
            check=True,
            timeout=None,
            inactivity_timeout=None,
            capture_output=True,
            label=None,
            output_protocol=None,
        ):
            command_tuple = tuple(command)
            self.calls.append(list(command))
            if command_tuple in self.responses:
                return self.responses[command_tuple]
            if command_tuple[:1] == ("codex",):
                raise AssertionError("agent should not be invoked")
            if command_tuple == ("git", "rev-parse", "HEAD"):
                return CommandResult(command_tuple, 0, "existing-sha\n", "")
            if command_tuple == ("git", "branch", "--show-current"):
                return CommandResult(command_tuple, 0, "issue-123\n", "")
            if command_tuple == ("git", "status", "--porcelain"):
                return CommandResult(command_tuple, 0, "", "")
            if command_tuple == (
                "git",
                "rev-list",
                "--count",
                "origin/main..HEAD",
            ):
                return CommandResult(command_tuple, 0, "1\n", "")
            return CommandResult(command_tuple, 0, "", "")

    fake_runner = _RunningRecoveryRunner()
    path_command, path_result = worktree_path_response(worktree_path)
    fake_runner.responses = {
        path_command: path_result,
        git_remote_command(): git_remote_result("origin"),
    }
    config = config_with_review_disabled(worktree_path)

    from backend.core.use_cases.agent_runner_orchestrate import run_once

    exit_code = run_once(
        repo_path=tmp_path,
        config=config,
        dry_run=False,
        agent="auto",
        max_issues=1,
        github_client=fake_client,
        process_runner=fake_runner,
    )

    assert exit_code == 0
    commands = [tuple(command) for command in fake_runner.calls]
    assert not [command for command in commands if command[:1] == ("codex",)]
    assert ("git", "push", "-u", "origin", "issue-123") in commands
    label_calls = [c for c in fake_client.calls if c["method"] == "edit_issue_labels"]
    assert any(config.labels.review in c.get("add", []) for c in label_calls)


def test_next_claim_reflows_latest_handoff_record_into_continuation_prompt(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """rv-2 真实链路：Issue 评论 → marker 解析 → latest-wins → 截断 → continuation prompt。

    本 PRD 的主要收益跨的就是这条 claim 边界，所以取证必须走 ``run_delivery_graph``
    的真实入口，而不是直接调用 prompt 构造函数：上一轮耗尽时写下的交接记录，要能被
    接手的新 claim 从 Issue 上读回并注入 prompt；同时过期记录与 agent 的 claim 评论
    都不能混进来。
    """
    from backend.core.shared.models.agent_runner import AgentCommitResult
    from backend.core.use_cases import agent_runner_issue_handlers as handlers
    from backend.core.use_cases import agent_runner_publication as publication
    from backend.core.use_cases import agent_runner_publish as publish
    from backend.core.use_cases import run_agent_execution_loop
    from backend.core.use_cases.run_agent_once import PrdDeliveryError

    issue = make_prd_issue("tasks/pending/example.md")
    worktree_path = tmp_path / "issue-123"
    worktree_path.mkdir()

    latest_handoff = "\n".join(
        [
            "<!-- kc:failure-context checkpoint=a1b2c3d4 attempts=3 verifier=red "
            "evidence=tasks/evidence/example -->",
            "## Agent Runner Handoff — Recovery Budget Exhausted",
            "- Checkpoint commit: `a1b2c3d4`",
            "rv-3 not satisfied: the PRD detail panel stays blank.",
        ]
    )
    stale_handoff = (
        "<!-- kc:failure-context checkpoint=deadbee attempts=9 verifier=red -->\n"
        "rv-1 not satisfied: the legacy export path was never wired."
    )

    fake_client = FakeGitHubClient()
    # 顺序即时间序：过期记录在前，最近一条在后，另有人类评论夹在中间。
    fake_client.comment_issue(issue.number, stale_handoff)
    fake_client.comment_issue(issue.number, "human: 先放一放，等我确认")
    fake_client.comment_issue(issue.number, latest_handoff)

    def _raise_not_ready(*_args: object, **_kwargs: object) -> None:
        raise PrdDeliveryError("Acceptance Checklist has unchecked items")

    monkeypatch.setattr(handlers, "_reuse_existing_local_commit", _raise_not_ready)
    monkeypatch.setattr(handlers, "create_or_reuse_worktree", lambda *a, **k: worktree_path)
    monkeypatch.setattr(handlers, "get_head_sha", lambda *a, **k: "partial-sha")
    monkeypatch.setattr(handlers, "get_current_branch", lambda *a, **k: "issue-123")
    monkeypatch.setattr(publish, "get_current_branch", lambda *a, **k: "issue-123")

    captured: dict[str, object] = {}

    def _fake_run_commit_workflow(**kwargs: object) -> AgentCommitResult:
        captured["prompt_override"] = getattr(kwargs.get("request"), "prompt_override", None)
        return AgentCommitResult(verification_results=[], attempt_results=[])

    monkeypatch.setattr(
        run_agent_execution_loop, "run_commit_with_diagnosis", _fake_run_commit_workflow
    )
    monkeypatch.setattr(publication, "_finish_implementation_publication", lambda **k: None)

    handlers.run_delivery_graph(
        issue=issue,
        repo_path=Path("."),
        config=config_with_review_disabled(worktree_path),
        agent="auto",
        github_client=fake_client,
        process_runner=FakeProcessRunner(),
    )

    continuation_prompt = captured["prompt_override"]
    assert isinstance(continuation_prompt, str)
    assert "rv-3 not satisfied: the PRD detail panel stays blank." in continuation_prompt
    assert "Checkpoint commit: `a1b2c3d4`" in continuation_prompt
    # 限量：过期记录的关键断言不得出现。
    assert "rv-1 not satisfied" not in continuation_prompt
    assert "the legacy export path was never wired" not in continuation_prompt


def test_next_claim_without_any_handoff_record_continues_without_context(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Issue 上从未写过交接记录时，续作照常进行、不报错，prompt 里也不伪造上下文。"""
    from backend.core.shared.models.agent_runner import AgentCommitResult
    from backend.core.use_cases import agent_runner_issue_handlers as handlers
    from backend.core.use_cases import agent_runner_publication as publication
    from backend.core.use_cases import agent_runner_publish as publish
    from backend.core.use_cases import run_agent_execution_loop
    from backend.core.use_cases.run_agent_once import PrdDeliveryError

    issue = make_prd_issue("tasks/pending/example.md")
    worktree_path = tmp_path / "issue-123"
    worktree_path.mkdir()

    fake_client = FakeGitHubClient()
    fake_client.comment_issue(issue.number, "human: 加油")

    def _raise_not_ready(*_args: object, **_kwargs: object) -> None:
        raise PrdDeliveryError("Acceptance Checklist has unchecked items")

    monkeypatch.setattr(handlers, "_reuse_existing_local_commit", _raise_not_ready)
    monkeypatch.setattr(handlers, "create_or_reuse_worktree", lambda *a, **k: worktree_path)
    monkeypatch.setattr(handlers, "get_head_sha", lambda *a, **k: "partial-sha")
    monkeypatch.setattr(handlers, "get_current_branch", lambda *a, **k: "issue-123")
    monkeypatch.setattr(publish, "get_current_branch", lambda *a, **k: "issue-123")

    captured: dict[str, object] = {}

    def _fake_run_commit_workflow(**kwargs: object) -> AgentCommitResult:
        captured["prompt_override"] = getattr(kwargs.get("request"), "prompt_override", None)
        return AgentCommitResult(verification_results=[], attempt_results=[])

    monkeypatch.setattr(
        run_agent_execution_loop, "run_commit_with_diagnosis", _fake_run_commit_workflow
    )
    monkeypatch.setattr(publication, "_finish_implementation_publication", lambda **k: None)

    handlers.run_delivery_graph(
        issue=issue,
        repo_path=Path("."),
        config=config_with_review_disabled(worktree_path),
        agent="auto",
        github_client=fake_client,
        process_runner=FakeProcessRunner(),
    )

    continuation_prompt = captured["prompt_override"]
    assert isinstance(continuation_prompt, str)
    assert "already contains committed progress" in continuation_prompt
    assert "Recovery Budget Exhausted" not in continuation_prompt
    assert "handoff record" not in continuation_prompt.lower()
